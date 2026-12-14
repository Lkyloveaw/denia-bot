"""Read-only unified subscription view.

Aggregates weather pushes, Bilibili subscriptions, game-event subscriptions,
Epic free-game state and disaster-warning config into one normalized list. Each
source is read independently and only through read-only handles: this module
never writes a plugin store, never starts a scheduler and never fabricates a
timestamp, target or delivery.

Data shape::

    snapshot() -> {
        'items': [{id, kind, scope, enabled, next_due, last_delivery,
                   failure, title, source_url}, ...],
        'errors': [{'kind': str, 'reason': str}, ...],
        'generated_at': ISO-8601,
    }

A broken source contributes no items and one error entry for its kind; other
sources keep working.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import game_accounts

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / 'data'
KINDS = ('weather', 'bilibili', 'game_event', 'epic_free', 'disaster')
_KIND_ORDER = {kind: index for index, kind in enumerate(KINDS)}

BEIJING = timezone(timedelta(hours=8))
_CLOCK = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d')
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_SESSION = re.compile(r'(group|private):[1-9][0-9]{0,19}')
_UID = re.compile(r'[1-9][0-9]{0,19}')
_IDENT = re.compile(r'[1-9][0-9]{0,19}')

EPIC_SOURCE_URL = 'https://store.epicgames.com/zh-CN/free-games'


class SourceError(RuntimeError):
    """A single source could not be read; the reason is user-facing."""


# ---------------------------------------------------------------------------
# normalization helpers


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    cleaned = ''.join(
        char for char in value
        if char in '\n\t' or not (ord(char) < 32 or ord(char) == 127)
    )
    return cleaned.strip()[:limit]


def _iso_epoch(value: Any) -> str | None:
    """Epoch seconds -> UTC ISO; anything missing/non-finite -> None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        moment = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if moment != moment or moment in (float('inf'), float('-inf')) or moment <= 0:
        return None
    try:
        return datetime.fromtimestamp(moment, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _iso_text(value: Any) -> str | None:
    """Validate an ISO-8601 string and return its canonical form."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith(('Z', 'z')):
        raw = raw[:-1] + '+00:00'
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.isoformat()


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ('1', 'true', 'yes', 'on'):
            return True
        if text in ('0', 'false', 'no', 'off'):
            return False
    return default


def _safe_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not re.match(r'^https?://[^\s]+$', url) or len(url) > 500:
        return None
    return url


def _scope(*parts: str) -> str | None:
    values = [str(part or '').strip() for part in parts]
    if not all(values):
        return None
    return ':'.join(values)


def _session_scope(kind: Any, target: Any) -> str | None:
    kind_text = str(kind or '').strip()
    target_text = str(target or '').strip()
    if not _SESSION.fullmatch(f'{kind_text}:{target_text}'):
        return None
    return f'{kind_text}:{target_text}'


def _bot_scope(bot: Any, kind: Any, target: Any) -> str | None:
    bot_text = str(bot or '').strip()
    if not _IDENT.fullmatch(bot_text):
        return None
    session = _session_scope(kind, target)
    if session is None:
        return None
    return f'{bot_text}:{session}'


def _item(
    *,
    id: str,
    kind: str,
    scope: str,
    enabled: bool,
    next_due: str | None = None,
    last_delivery: str | None = None,
    failure: str | None = None,
    title: str | None = None,
    source_url: str | None = None,
) -> dict[str, Any]:
    return {
        'id': id,
        'kind': kind,
        'scope': scope,
        'enabled': bool(enabled),
        'next_due': next_due,
        'last_delivery': last_delivery,
        'failure': failure,
        'title': title,
        'source_url': source_url,
    }


def _readonly(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA query_only=ON')
    return connection


def _read_json(path: Path, reason: str) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        raise SourceError(reason) from exc


# ---------------------------------------------------------------------------
# weather


def _weather_due(clock: str, now: float) -> str | None:
    if not _CLOCK.fullmatch(clock):
        return None
    hour, minute = (int(part) for part in clock.split(':'))
    current = datetime.fromtimestamp(now, BEIJING)
    due = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= current:
        due += timedelta(days=1)
    return due.isoformat()


def _weather_last(last_date: Any, clock: str) -> str | None:
    """The weather store records only a date; pair it with the configured clock.

    This is an explicit derivation from stored config, not a fabricated send
    time: ``claim_push`` writes ``last_date`` when that day's scheduled push is
    claimed, and the clock is the schedule recorded for the same row.
    """
    if not isinstance(last_date, str) or not _DATE.fullmatch(last_date):
        return None
    if not _CLOCK.fullmatch(clock):
        return None
    try:
        hour, minute = (int(part) for part in clock.split(':'))
        moment = datetime.strptime(last_date, '%Y-%m-%d').replace(
            hour=hour, minute=minute, tzinfo=BEIJING)
    except ValueError:
        return None
    return moment.isoformat()


def _weather_items(root: Path, now: float) -> list[dict[str, Any]]:
    path = root / 'weather.sqlite3'
    if not path.exists():
        return []
    try:
        connection = _readonly(path)
    except sqlite3.Error as exc:
        raise SourceError('天气推送数据库暂不可读') from exc
    try:
        pushes = connection.execute(
            'SELECT id,kind,target,city,clock,last_date FROM pushes ORDER BY id'
        ).fetchall()
        row = connection.execute(
            "SELECT value FROM config WHERE name='key'"
        ).fetchone()
    except sqlite3.Error as exc:
        raise SourceError('天气推送数据库结构不兼容') from exc
    finally:
        connection.close()

    configured = bool(row and str(row['value'] or '').strip())
    items: list[dict[str, Any]] = []
    for push in pushes:
        try:
            push_id = int(push['id'])
        except (TypeError, ValueError):
            continue
        scope = _session_scope(push['kind'], push['target'])
        if push_id <= 0 or scope is None:
            continue
        clock = str(push['clock'] or '')
        city = _text(push['city'], 40)
        failure = None
        if not configured:
            failure = '天气 API Key 未配置'
        if not _CLOCK.fullmatch(clock):
            failure = '推送时间格式无效'
        items.append(_item(
            id=f'weather:{push_id}',
            kind='weather',
            scope=scope,
            enabled=configured,
            next_due=_weather_due(clock, now),
            last_delivery=_weather_last(push['last_date'], clock),
            failure=failure,
            title=f'{city} 天气推送' if city else '天气推送',
            source_url=None,
        ))
    return items


# ---------------------------------------------------------------------------
# bilibili


def _bilibili_state_path(root: Path) -> Path:
    # Prefer the store under the requested data directory. A custom
    # BILI_STATE_FILE (env or .env) is resolved by the Bilibili panel, which
    # already mirrors plugin configuration; use it when the default is absent.
    default = root / 'bilibili_dynamic' / 'state.sqlite3'
    if default.exists():
        return default
    try:
        import bilibili_panel
        resolved = bilibili_panel.state_path(root.parent)
    except Exception:  # pragma: no cover - fall back to the default location
        resolved = None
    if resolved is not None and resolved.exists():
        return resolved
    return default


def _bilibili_items(root: Path, now: float) -> list[dict[str, Any]]:
    path = _bilibili_state_path(root)
    if not path.exists():
        return []
    try:
        connection = _readonly(path)
    except sqlite3.Error as exc:
        raise SourceError('B站订阅状态库暂不可读') from exc
    try:
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version == 0:
            raise SourceError('B站订阅状态库尚未初始化')
        if version != 31:
            raise SourceError('B站订阅状态库版本不受支持，请同步升级')
        meta = {
            row['key']: row['value']
            for row in connection.execute(
                "SELECT key,value FROM meta WHERE key IN ('source_stop','source_stop_until')"
            )
        }
        try:
            stop_until = float(meta.get('source_stop_until', '0'))
        except (TypeError, ValueError):
            stop_until = 0.0
        source_stopped = (str(meta.get('source_stop', '0')) == '1'
                          and (stop_until <= 0 or stop_until > now))
        rows = connection.execute(
            'SELECT id,bot,kind,target,uid,name,last_error FROM subscriptions ORDER BY id'
        ).fetchall()
        sent = {
            row['sub_id']: row['last_ts']
            for row in connection.execute(
                "SELECT sub_id,MAX(pub_ts) AS last_ts FROM deliveries "
                "WHERE status='sent' GROUP BY sub_id"
            )
        }
    except SourceError:
        raise
    except sqlite3.Error as exc:
        raise SourceError('B站订阅数据暂不可读') from exc
    finally:
        connection.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        try:
            sub_id = int(row['id'])
        except (TypeError, ValueError):
            continue
        scope = _bot_scope(row['bot'], row['kind'], row['target'])
        if sub_id <= 0 or scope is None:
            continue
        uid = str(row['uid'] or '').strip()
        name = _text(row['name'], 80)
        error_code = _text(row['last_error'], 40)
        items.append(_item(
            id=f'bilibili:{sub_id}',
            kind='bilibili',
            scope=scope,
            enabled=not source_stopped,
            next_due=None,
            last_delivery=_iso_epoch(sent.get(sub_id)),
            failure=error_code or None,
            title=name or (f'UP {uid}' if uid else 'B站动态订阅'),
            source_url=(
                f'https://space.bilibili.com/{uid}'
                if _UID.fullmatch(uid) else None
            ),
        ))
    return items


# ---------------------------------------------------------------------------
# game events


def _game_settings(connection: sqlite3.Connection) -> dict[str, Any]:
    try:
        row = connection.execute(
            "SELECT data FROM meta WHERE key='settings'"
        ).fetchone()
        value = json.loads(row['data']) if row else {}
    except (sqlite3.Error, ValueError, TypeError):
        value = {}
    return value if isinstance(value, dict) else {}


def _game_items(root: Path, now: float) -> list[dict[str, Any]]:
    path = root / 'game_events.sqlite3'
    if not path.exists():
        return []
    try:
        connection = _readonly(path)
    except sqlite3.Error as exc:
        raise SourceError('游戏活动数据库暂不可读') from exc
    try:
        settings = _game_settings(connection)
        rows = connection.execute(
            'SELECT id,bot_id,kind,target_id,data FROM subscriptions ORDER BY rowid'
        ).fetchall()
        sent = {
            (row['bot_id'], row['kind'], row['target_id']): row['last_ts']
            for row in connection.execute(
                "SELECT bot_id,kind,target_id,MAX(at) AS last_ts FROM deliveries "
                "WHERE status='success' GROUP BY bot_id,kind,target_id"
            )
        }
    except sqlite3.Error as exc:
        raise SourceError('游戏活动数据暂不可读') from exc
    finally:
        connection.close()

    global_enabled = _bool(settings.get('enabled'), True)
    group_enabled = _bool(settings.get('group_enabled'), True)
    private_enabled = _bool(settings.get('private_enabled'), True)
    accounts = game_accounts.load_accounts()
    items: list[dict[str, Any]] = []
    for row in rows:
        try:
            data = json.loads(row['data'])
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        scope = _bot_scope(row['bot_id'], row['kind'], row['target_id'])
        sub_id = str(row['id'] or '').strip()
        if not sub_id or scope is None:
            continue
        games = data.get('games') if isinstance(data.get('games'), list) else []
        games = [game for game in games if isinstance(game, str) and game]
        enabled = (
            _bool(data.get('enabled'), True)
            and global_enabled
            and (group_enabled if row['kind'] == 'group' else private_enabled)
        )
        failure = '未选择游戏' if not games else None
        # A subscription may cover several games; there is no single source
        # URL then. Only one game with exactly one verified official account
        # has an unambiguous link.
        source_url = (
            game_accounts.space_url_for_game(games[0], accounts)
            if len(games) == 1 else None
        )
        items.append(_item(
            id=f'game_event:{sub_id}',
            kind='game_event',
            scope=scope,
            enabled=enabled,
            next_due=None,
            last_delivery=_iso_epoch(sent.get(
                (row['bot_id'], row['kind'], row['target_id']))),
            failure=failure,
            title=f'游戏活动 · {len(games)} 个游戏' if games else '游戏活动提醒',
            source_url=source_url,
        ))
    return items


# ---------------------------------------------------------------------------
# Epic free games


def _epic_items(root: Path, now: float) -> list[dict[str, Any]]:
    config_path = root / 'epic_free.json'
    state_path = root / 'epic_free_state.json'
    if config_path.exists():
        raw = _read_json(config_path, 'Epic 配置无法解析')
        if not isinstance(raw, dict):
            raise SourceError('Epic 配置格式无效')
        try:
            import epic_free_config
            config = epic_free_config.read(config_path)
        except Exception as exc:  # pragma: no cover - defensive
            raise SourceError('Epic 配置读取失败') from exc
    else:
        config = {
            'targets': [], 'push_enabled': True,
        }
    state: dict[str, Any] = {'targets': {}}
    if state_path.exists():
        raw_state = _read_json(state_path, 'Epic 推送状态无法解析')
        if not isinstance(raw_state, dict):
            raise SourceError('Epic 推送状态格式无效')
        targets = raw_state.get('targets')
        state = {'targets': targets if isinstance(targets, dict) else {}}

    targets = config.get('targets') if isinstance(config.get('targets'), list) else []
    enabled = _bool(config.get('push_enabled'), True)
    items: list[dict[str, Any]] = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        kind = str(target.get('kind') or '').strip()
        ident = str(target.get('id') or '').strip()
        scope = _session_scope(kind, ident)
        if scope is None:
            continue
        entry = state['targets'].get(ident)
        entry = entry if isinstance(entry, dict) else {}
        items.append(_item(
            id=f'epic_free:{scope}',
            kind='epic_free',
            scope=scope,
            enabled=enabled,
            next_due=None,
            last_delivery=_iso_text(entry.get('last_sent_at')),
            failure=None,
            title='Epic 免费游戏',
            source_url=EPIC_SOURCE_URL,
        ))
    return items


# ---------------------------------------------------------------------------
# disaster warnings


def _disaster_items(root: Path, now: float) -> list[dict[str, Any]]:
    path = root / 'disaster_warning.json'
    if path.exists():
        raw = _read_json(path, '灾害预警配置无法解析')
        if not isinstance(raw, dict):
            raise SourceError('灾害预警配置格式无效')
        try:
            import disaster_config
            config = disaster_config.load_config(path)
        except (OSError, ValueError, TypeError) as exc:
            raise SourceError('灾害预警配置读取失败') from exc
    else:
        config = {'enabled': True, 'push': {'enabled': True, 'group_id': '', 'owner_id': ''}}

    push = config.get('push') if isinstance(config.get('push'), dict) else {}
    enabled = _bool(config.get('enabled'), True) and _bool(push.get('enabled'), True)
    items: list[dict[str, Any]] = []
    group_id = str(push.get('group_id') or '').strip()
    owner_id = str(push.get('owner_id') or '').strip()
    for kind, target in (('group', group_id), ('private', owner_id)):
        scope = _session_scope(kind, target)
        if scope is None:
            continue
        items.append(_item(
            id=f'disaster:{scope}',
            kind='disaster',
            scope=scope,
            enabled=enabled,
            next_due=None,
            last_delivery=None,
            failure=None,
            title='灾害预警',
            source_url=None,
        ))
    return items


# ---------------------------------------------------------------------------
# public snapshot


_READERS: tuple[tuple[str, Callable[[Path, float], list[dict[str, Any]]]], ...] = (
    ('weather', _weather_items),
    ('bilibili', _bilibili_items),
    ('game_event', _game_items),
    ('epic_free', _epic_items),
    ('disaster', _disaster_items),
)


def snapshot(
    *, data_dir: Path | str | None = None, now: float | None = None
) -> dict[str, Any]:
    """Return the unified read-only view; each source degrades on its own."""
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    moment = time.time() if now is None else float(now)
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for kind, reader in _READERS:
        try:
            items.extend(reader(root, moment))
        except SourceError as exc:
            errors.append({'kind': kind, 'reason': str(exc)})
        except Exception as exc:  # noqa: BLE001 - a source must never break the view
            log.warning('subscription source %s failed: %s', kind, type(exc).__name__)
            errors.append({'kind': kind, 'reason': f'{kind} 数据暂不可用'})
    items.sort(key=lambda item: (_KIND_ORDER[item['kind']], item['id']))
    errors.sort(key=lambda error: _KIND_ORDER[error['kind']])
    return {
        'items': items,
        'errors': errors,
        'generated_at': _iso_epoch(moment),
    }
