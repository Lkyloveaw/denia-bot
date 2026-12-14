"""Read-only unified content timeline across Bilibili posts and game events.

The timeline never writes a plugin store and never fabricates a post body or a
time. Bilibili posts come from the delivery ledger (``status != 'baseline'``);
game events come from cached ``game_events.sqlite3`` snapshots. Weather, Epic
free games and disaster warnings have no honest content history, so they are
deliberately absent from this view.

Response shape::

    timeline(...) -> {
        'items': [{id, source, kind, raw_id, account_id, account_name,
                   account_url, title, excerpt, url, published_at,
                   starts_at, ends_at, sort_at, sessions, delivery_status,
                   official, game_id}, ...],
        'next_cursor': str | None,
        'has_more': bool,
        'generated_at': ISO-8601,
        'errors': [{'source': str, 'reason': str}, ...],
    }

Items are deduplicated by ``(source, raw_id)`` before filtering and
pagination. The cursor is an opaque base64url payload of
``[sort_at, source, raw_id]`` and pages are ordered by
``(sort_at desc, source asc, raw_id asc)``.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import game_accounts
import game_event_logic
import subscription_service

log = logging.getLogger(__name__)

SOURCES = ('bilibili', 'game_event')
BILIBILI_STATE_VERSION = 31

# Per-source work bounds. Anything larger is truncated and reported instead of
# loading an unbounded ledger into memory.
BILIBILI_ROW_CAP = 1000
GAME_SNAPSHOT_CAP = 200
GAME_EVENT_CAP = 2000

DELIVERY_STATUS_ORDER = (
    'pending', 'retry', 'sending', 'failed', 'unknown', 'sent', 'skipped',
)

_IDENT = re.compile(r'[1-9][0-9]{0,19}')
_RAW_ID = re.compile(r'[A-Za-z0-9_-]{1,100}')
_GAME_ID = re.compile(r'[A-Za-z0-9_-]{1,40}')
_SESSION_SCOPE = re.compile(r'[1-9][0-9]{0,19}:(?:group|private):[1-9][0-9]{0,19}')
_WHITESPACE = re.compile(r'\s+')
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')

_BILIBILI_SQL = (
    'SELECT d.dynamic_id,d.pub_ts,d.payload,d.status,'
    's.bot,s.kind,s.target,s.uid,s.name '
    'FROM deliveries d JOIN subscriptions s ON s.id=d.sub_id '
    "WHERE d.status<>'baseline' "
    'ORDER BY d.pub_ts DESC,d.dynamic_id ASC,s.id ASC LIMIT ?'
)


class _SourceUnavailable(RuntimeError):
    """One source cannot be read; the timeline keeps the other source."""


# ---------------------------------------------------------------------------
# sanitizing helpers


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    return _WHITESPACE.sub(' ', _CONTROL.sub('', value)).strip()[:limit]


def _safe_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > 500 or _CONTROL.search(url):
        return None
    if not re.match(r'^https?://[^\s]+$', url):
        return None
    return url


def _iso_epoch(value: Any) -> str | None:
    """Epoch seconds -> UTC ISO; anything missing/non-finite -> None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        moment = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(moment) or moment <= 0:
        return None
    try:
        return datetime.fromtimestamp(moment, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _number(value: Any) -> float | None:
    """Accept epoch seconds (or milliseconds) from a snapshot event."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str) and re.fullmatch(
                r'[-+]?\d+(?:\.\d+)?', value.strip()):
            number = float(value)
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    if abs(number) >= 100_000_000_000:
        number /= 1000
    return number


def _iso_ts(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith(('Z', 'z')):
        raw = raw[:-1] + '+00:00'
    try:
        moment = datetime.fromisoformat(raw)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _scope(bot: Any, kind: Any, target: Any) -> str | None:
    bot_text = str(bot or '').strip()
    kind_text = str(kind or '').strip()
    target_text = str(target or '').strip()
    if not _IDENT.fullmatch(bot_text):
        return None
    if not re.fullmatch(r'(?:group|private):[1-9][0-9]{0,19}', f'{kind_text}:{target_text}'):
        return None
    return f'{bot_text}:{kind_text}:{target_text}'


def _readonly(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA query_only=ON')
    return connection


def _choose_status(statuses: Iterable[str]) -> str | None:
    values = {status for status in statuses if status}
    for status in DELIVERY_STATUS_ORDER:
        if status in values:
            return status
    return sorted(values)[0] if values else None


# ---------------------------------------------------------------------------
# Bilibili


def _payload_text(payload: Any) -> tuple[str, str]:
    """Return (title, excerpt) from a queued delivery payload, if any."""
    if not isinstance(payload, str) or not payload:
        return '', ''
    try:
        data = json.loads(payload)
    except (ValueError, TypeError, UnicodeError):
        return '', ''
    if not isinstance(data, dict):
        return '', ''
    title = _text(data.get('title'), 200)
    text = data.get('text')
    excerpt = _text(text, 300)
    if not title and isinstance(text, str):
        for line in text.splitlines():
            candidate = _text(line, 200)
            if candidate:
                title = candidate
                break
    return title, excerpt


def _bilibili_items(
    root: Path,
    accounts_by_uid: dict[str, dict[str, str]],
    errors: list[dict[str, str]],
) -> list[dict[str, Any]]:
    path = subscription_service._bilibili_state_path(root)
    if not path.exists():
        return []
    try:
        connection = _readonly(path)
    except sqlite3.Error as exc:
        errors.append({'source': 'bilibili', 'reason': 'B站订阅状态库暂不可读'})
        log.warning('timeline bilibili store failed: %s', type(exc).__name__)
        return []
    try:
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version == 0:
            raise _SourceUnavailable('B站订阅状态库尚未初始化')
        if version != BILIBILI_STATE_VERSION:
            raise _SourceUnavailable('B站订阅状态库版本不受支持')
        rows = connection.execute(_BILIBILI_SQL, (BILIBILI_ROW_CAP + 1,)).fetchall()
    except _SourceUnavailable as exc:
        errors.append({'source': 'bilibili', 'reason': str(exc)})
        return []
    except sqlite3.Error as exc:
        errors.append({'source': 'bilibili', 'reason': 'B站订阅数据暂不可读'})
        log.warning('timeline bilibili schema failed: %s', type(exc).__name__)
        return []
    finally:
        connection.close()

    truncated = len(rows) > BILIBILI_ROW_CAP
    if truncated:
        rows = rows[:BILIBILI_ROW_CAP]
        errors.append({
            'source': 'bilibili',
            'reason': f'B站动态超过 {BILIBILI_ROW_CAP} 条读取上限，已截断',
        })

    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        dynamic_id = str(row['dynamic_id'] or '').strip()
        if not _IDENT.fullmatch(dynamic_id):
            continue
        published_at = _iso_epoch(row['pub_ts'])
        if published_at is None:
            continue
        uid = str(row['uid'] or '').strip()
        if not _IDENT.fullmatch(uid):
            continue
        scope = _scope(row['bot'], row['kind'], row['target'])
        if scope is None:
            continue
        status = _text(row['status'], 40)
        title, excerpt = _payload_text(row['payload'])
        name = _text(row['name'], 80)

        record = records.get(dynamic_id)
        if record is None:
            record = {
                'dynamic_id': dynamic_id,
                'uid': uid,
                'name': name,
                'published_at': published_at,
                'title': '',
                'excerpt': '',
                'sessions': set(),
                'statuses': set(),
            }
            records[dynamic_id] = record
        record['sessions'].add(scope)
        if status:
            record['statuses'].add(status)
        if name and not record['name']:
            record['name'] = name
        if title and not record['title']:
            record['title'] = title
        if excerpt and not record['excerpt']:
            record['excerpt'] = excerpt

    items: list[dict[str, Any]] = []
    for record in records.values():
        info = accounts_by_uid.get(record['uid'])
        account_name = (
            record['name']
            or (info.get('name') if info else '')
            or f"UP {record['uid']}"
        )
        items.append({
            'id': f"bilibili:post:{record['dynamic_id']}",
            'source': 'bilibili',
            'kind': 'post',
            'raw_id': record['dynamic_id'],
            'account_id': record['uid'],
            'account_name': account_name,
            'account_url': f"https://space.bilibili.com/{record['uid']}",
            'title': record['title'] or f'{account_name}动态',
            'excerpt': record['excerpt'],
            'url': f"https://t.bilibili.com/{record['dynamic_id']}",
            'published_at': record['published_at'],
            'starts_at': None,
            'ends_at': None,
            'sort_at': record['published_at'],
            'sessions': sorted(record['sessions']),
            'delivery_status': _choose_status(record['statuses']),
            'official': info is not None,
            'game_id': info.get('game_id') if info else None,
        })
    return items


# ---------------------------------------------------------------------------
# game events


def _game_sessions(rows: Iterable[sqlite3.Row]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for row in rows:
        try:
            data = json.loads(row['data'])
        except (ValueError, TypeError, UnicodeError):
            continue
        if not isinstance(data, dict):
            continue
        games = data.get('games')
        if not isinstance(games, list):
            continue
        scope = _scope(row['bot_id'], row['kind'], row['target_id'])
        if scope is None:
            continue
        for game_id in games:
            if isinstance(game_id, str) and _GAME_ID.fullmatch(game_id):
                result.setdefault(game_id, set()).add(scope)
    return result


def _game_items(
    root: Path,
    accounts: dict[str, list[dict[str, str]]],
    errors: list[dict[str, str]],
) -> list[dict[str, Any]]:
    path = root / 'game_events.sqlite3'
    if not path.exists():
        return []
    try:
        connection = _readonly(path)
    except sqlite3.Error as exc:
        errors.append({'source': 'game_event', 'reason': '游戏活动数据库暂不可读'})
        log.warning('timeline game store failed: %s', type(exc).__name__)
        return []
    try:
        subscriptions = connection.execute(
            'SELECT bot_id,kind,target_id,data FROM subscriptions ORDER BY rowid'
        ).fetchall()
        snapshots = connection.execute(
            'SELECT data FROM snapshots ORDER BY game_id LIMIT ?',
            (GAME_SNAPSHOT_CAP + 1,),
        ).fetchall()
    except sqlite3.Error as exc:
        errors.append({'source': 'game_event', 'reason': '游戏活动数据暂不可读'})
        log.warning('timeline game schema failed: %s', type(exc).__name__)
        return []
    finally:
        connection.close()

    truncated = len(snapshots) > GAME_SNAPSHOT_CAP
    if truncated:
        snapshots = snapshots[:GAME_SNAPSHOT_CAP]
    sessions = _game_sessions(subscriptions)

    records: dict[str, dict[str, Any]] = {}
    scanned = 0
    malformed = 0
    stop = False
    for row in snapshots:
        if stop:
            break
        try:
            snapshot = json.loads(row['data'])
        except (ValueError, TypeError, UnicodeError):
            malformed += 1
            continue
        if not isinstance(snapshot, dict):
            malformed += 1
            continue
        snapshot_game = _text(snapshot.get('game_id'), 40)
        activities = snapshot.get('activities')
        if not isinstance(activities, list):
            continue
        for event in activities:
            if not isinstance(event, dict):
                continue
            scanned += 1
            if scanned > GAME_EVENT_CAP:
                truncated = True
                stop = True
                break
            game_id = _text(event.get('game_id'), 40) or snapshot_game
            if not game_id or not _GAME_ID.fullmatch(game_id):
                continue
            raw_id = _text(event.get('uid'), 100)
            if not raw_id or not _RAW_ID.fullmatch(raw_id):
                continue
            name = _text(event.get('name'), 200)
            if not name:
                continue
            start = _number(event.get('start'))
            end = _number(event.get('end'))
            starts_at = _iso_epoch(start)
            ends_at = _iso_epoch(end)
            sort_at = starts_at or ends_at
            if sort_at is None:
                continue
            mapped = accounts.get(game_id) or []
            mapped_url = mapped[0]['space_url'] if len(mapped) == 1 else None
            # The verified mapping only supplies the account homepage; a URL on
            # the event itself is the sole possible original-content link.
            url = _safe_url(event.get('url'))
            session_list = sorted(sessions.get(game_id, ()))
            record = records.get(raw_id)
            if record is not None:
                record['sessions'] = sorted(
                    set(record['sessions']) | set(session_list))
                if not record['url'] and url:
                    record['url'] = url
                continue
            records[raw_id] = {
                'id': f'game_event:event:{game_id}:{raw_id}',
                'source': 'game_event',
                'kind': 'event',
                'raw_id': raw_id,
                'account_id': game_id,
                'account_name': (
                    game_event_logic.GAMES.get(game_id, {}).get('name') or game_id
                ),
                'account_url': mapped_url,
                'title': name,
                'excerpt': _text(event.get('description'), 300),
                'url': url,
                'published_at': None,
                'starts_at': starts_at,
                'ends_at': ends_at,
                'sort_at': sort_at,
                'sessions': session_list,
                'delivery_status': None,
                'official': bool(mapped),
                'game_id': game_id,
            }

    if truncated:
        errors.append({
            'source': 'game_event',
            'reason': '游戏活动数据超过读取上限，已截断',
        })
    if malformed:
        errors.append({
            'source': 'game_event',
            'reason': '游戏活动缓存包含无法解析的数据',
        })
    return list(records.values())


# ---------------------------------------------------------------------------
# filtering, ordering and pagination


def _dedupe(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for item in items:
        key = (item['source'], item['raw_id'])
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
            continue
        existing['sessions'] = sorted(
            set(existing.get('sessions') or ()) | set(item.get('sessions') or ()))
        existing['delivery_status'] = _choose_status([
            existing.get('delivery_status') or '', item.get('delivery_status') or '',
        ])
        if not existing.get('url') and item.get('url'):
            existing['url'] = item['url']
    return list(merged.values())


def _source_filter(value: Any) -> str | None:
    if value is None:
        return None
    if value not in SOURCES:
        raise ValueError('source 须为 bilibili 或 game_event')
    return value


def _account_filter(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('account 须为字符串')
    text = value.strip()
    if not text or len(text) > 64 or any(char.isspace() for char in text):
        raise ValueError('account 参数无效')
    return text


def _session_filter(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SESSION_SCOPE.fullmatch(value.strip()):
        raise ValueError('session 须为 bot:group:号码 或 bot:private:号码')
    return value.strip()


def _time_filter(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    if isinstance(value, bool):
        raise ValueError(f'{name} 须为 ISO 时间或 Unix 时间戳')
    try:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                raise ValueError
            if re.fullmatch(r'[-+]?\d+(?:\.\d+)?', text):
                number = float(text)
            else:
                raw = text[:-1] + '+00:00' if text.endswith(('Z', 'z')) else text
                moment = datetime.fromisoformat(raw)
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                return moment.timestamp()
        else:
            raise ValueError
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError(f'{name} 须为 ISO 时间或 Unix 时间戳') from exc
    if not math.isfinite(number):
        raise ValueError(f'{name} 须为 ISO 时间或 Unix 时间戳')
    return number


def _limit(value: Any) -> int:
    if value is None:
        return 20
    if isinstance(value, bool):
        raise ValueError('limit 须为 1–100 的整数')
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r'\d{1,4}', value.strip()):
        number = int(value.strip())
    else:
        raise ValueError('limit 须为 1–100 的整数')
    if not 1 <= number <= 100:
        raise ValueError('limit 须为 1–100 的整数')
    return number


def _encode_cursor(item: dict[str, Any]) -> str:
    payload = json.dumps(
        [item['sort_at'], item['source'], item['raw_id']],
        ensure_ascii=False, separators=(',', ':'),
    ).encode('utf-8')
    return base64.urlsafe_b64encode(payload).decode('ascii').rstrip('=')


def _cursor_key(cursor: Any) -> tuple[float, str, str] | None:
    if cursor is None:
        return None
    if not isinstance(cursor, str) or not cursor.strip() or len(cursor.strip()) > 500:
        raise ValueError('cursor 无效')
    text = cursor.strip()
    try:
        raw = base64.b64decode(
            text + '=' * (-len(text) % 4), altchars=b'-_', validate=True)
        data = json.loads(raw.decode('utf-8'))
    except (binascii.Error, ValueError, TypeError, UnicodeError) as exc:
        raise ValueError('cursor 无效') from exc
    if not isinstance(data, list) or len(data) != 3:
        raise ValueError('cursor 无效')
    sort_at, source, raw_id = data
    if not isinstance(sort_at, str) or not isinstance(source, str):
        raise ValueError('cursor 无效')
    if not isinstance(raw_id, str) or not _RAW_ID.fullmatch(raw_id):
        raise ValueError('cursor 无效')
    if source not in SOURCES:
        raise ValueError('cursor 无效')
    moment = _iso_ts(sort_at)
    if moment is None:
        raise ValueError('cursor 无效')
    return (-moment, source, raw_id)


def _sort_key(item: dict[str, Any]) -> tuple[float, str, str]:
    moment = _iso_ts(item.get('sort_at'))
    # All items are built with a valid sort_at; the fallback keeps the view
    # deterministic if a malformed item ever slips through.
    return (-(moment if moment is not None else 0.0), item['source'], item['raw_id'])


def _matches(
    item: dict[str, Any],
    *,
    account: str | None,
    session: str | None,
    since: float | None,
    until: float | None,
) -> bool:
    if account is not None and item.get('account_id') != account:
        return False
    if session is not None and session not in (item.get('sessions') or ()):
        return False
    if since is None and until is None:
        return True
    moment = _iso_ts(item.get('sort_at'))
    if moment is None:
        return False
    if since is not None and moment < since:
        return False
    if until is not None and moment > until:
        return False
    return True


# ---------------------------------------------------------------------------
# public entry point


def timeline(
    *,
    data_dir: Path | str | None = None,
    now: Any = None,
    source: str | None = None,
    account: str | None = None,
    session: str | None = None,
    since: Any = None,
    until: Any = None,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Return one filtered page of the unified read-only content timeline.

    Invalid filters and malformed cursors raise :class:`ValueError`; callers
    map that to HTTP 400. A missing store is empty, a broken store contributes
    one error for that source while the other source keeps working.
    """
    root = Path(data_dir) if data_dir is not None else subscription_service.DATA_DIR
    if now is None:
        moment = time.time()
    elif isinstance(now, datetime):
        moment = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).timestamp()
    else:
        moment = float(now)
    source_name = _source_filter(source)
    account_id = _account_filter(account)
    session_scope = _session_filter(session)
    since_ts = _time_filter(since, 'since')
    until_ts = _time_filter(until, 'until')
    if since_ts is not None and until_ts is not None and since_ts > until_ts:
        raise ValueError('since 不能晚于 until')
    page_limit = _limit(limit)
    before = _cursor_key(cursor)

    accounts = game_accounts.load_accounts()
    by_uid = game_accounts.index_by_uid(accounts)
    errors: list[dict[str, str]] = []
    items: list[dict[str, Any]] = []
    if source_name in (None, 'bilibili'):
        items.extend(_bilibili_items(root, by_uid, errors))
    if source_name in (None, 'game_event'):
        items.extend(_game_items(root, accounts, errors))

    items = _dedupe(items)
    items = [
        item for item in items
        if _matches(
            item,
            account=account_id,
            session=session_scope,
            since=since_ts,
            until=until_ts,
        )
    ]
    items.sort(key=_sort_key)
    if before is not None:
        items = [item for item in items if _sort_key(item) > before]

    page = items[:page_limit]
    has_more = len(items) > page_limit
    return {
        'items': page,
        'next_cursor': _encode_cursor(page[-1]) if has_more and page else None,
        'has_more': has_more,
        'generated_at': _iso_epoch(moment),
        'errors': errors,
    }
