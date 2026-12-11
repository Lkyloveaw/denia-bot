"""Configurable morning/evening/weekly briefs built from the read-only view.

The brief reuses the T4 primitives instead of scraping stores again:

* :func:`subscription_service.snapshot` supplies the normalized items, source
  errors and timestamps.
* :func:`summary_service.summarize` supplies 3–5 model bullets, one paragraph
  and the source list. When the model is unavailable the brief falls back to a
  deterministic raw item list with an explicit fallback flag; no summary text
  is invented.

Dedupe and baseline state are per period kind (``morning`` / ``evening`` /
``weekly``). The first run for a kind records a baseline and reports no history
as new. The period key includes the local date (or ISO week for the weekly
review), so one key is delivered at most once. Quiet hours consume the period
with a ``skipped_quiet`` mark instead of retrying every loop.

Two small JSON files live beside the plugins, never at caller-supplied paths::

    data/briefing_settings.json   validated user settings
    data/briefing_state.json      per-period baseline, seen ids and send marks
    data/briefing_trigger.json    cross-process "send once" request (panel -> bot)

The bot process and the dashboard process share these files. Writes go through
a temporary file plus :func:`os.replace`, and the process-local lock serializes
read-modify-write cycles inside one process.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import subscription_service
import summary_service

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / 'data'
SETTINGS_NAME = 'briefing_settings.json'
STATE_NAME = 'briefing_state.json'
TRIGGER_NAME = 'briefing_trigger.json'
SCHEMA_VERSION = 1

BEIJING = timezone(timedelta(hours=8))
PERIODS = ('morning', 'evening', 'weekly')
PERIOD_TITLES = {
    'morning': '早间简报',
    'evening': '晚间简报',
    'weekly': '每周回顾',
}
KINDS = tuple(subscription_service.KINDS)
KIND_LABELS = {
    'weather': '天气推送',
    'bilibili': 'B站动态',
    'game_event': '游戏活动',
    'epic_free': 'Epic 免费游戏',
    'disaster': '灾害预警',
    'subscription': '订阅数据',
}
_STATUSES = {
    'sending', 'sent', 'fallback', 'partial', 'failed',
    'skipped_quiet', 'skipped_stale',
}
MAX_TARGETS = 20
MAX_SOURCES = 50
MAX_ITEMS = 200
MAX_SEEN = 1000
CLOCK_RE = re.compile(r'([01]?\d|2[0-3]):([0-5]\d)')
_MAX_TARGET = re.compile(r'[1-9][0-9]{0,19}')

DEFAULT_SETTINGS: dict[str, Any] = {
    'schema_version': SCHEMA_VERSION,
    'enabled': False,
    'morning_time': '08:00',
    'evening_time': '20:00',
    'weekly_day': 7,
    'weekly_time': '20:30',
    'quiet_start': '23:00',
    'quiet_end': '08:00',
    'targets': [],
    'include_kinds': list(KINDS),
}


class SettingsError(ValueError):
    """Settings are missing an expected shape or contain an invalid value."""


# ---------------------------------------------------------------------------
# small helpers


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    cleaned = ''.join(
        char for char in value
        if char in '\n\t' or not (ord(char) < 32 or ord(char) == 127)
    )
    return cleaned.strip()[:limit]


def _safe_url(value: Any) -> str | None:
    text = _text(value, 500)
    if not re.match(r'^https?://[^\s]+$', text, re.I):
        return None
    return text


def _local(now: Any = None) -> datetime:
    if isinstance(now, datetime):
        return now.astimezone(BEIJING) if now.tzinfo else now.replace(tzinfo=BEIJING)
    if now is None:
        return datetime.now(BEIJING)
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise ValueError('时间戳格式无效')
    try:
        return datetime.fromtimestamp(float(now), BEIJING)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError('时间戳格式无效') from exc


def _iso(moment: datetime) -> str:
    return moment.astimezone(BEIJING).isoformat()


def _clock(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise SettingsError(f'{label}须为 HH:MM 格式')
    match = CLOCK_RE.fullmatch(value.strip())
    if match is None:
        raise SettingsError(f'{label}须为 HH:MM 格式')
    return f'{int(match.group(1)):02d}:{match.group(2)}'


def _minutes(clock: str) -> int:
    hour, minute = (int(part) for part in clock.split(':'))
    return hour * 60 + minute


def _item_signature(item: dict[str, Any]) -> str:
    raw = json.dumps([
        item.get('kind'), item.get('enabled'), item.get('next_due'),
        item.get('last_delivery'), item.get('failure'), item.get('title'),
        item.get('source_url'),
    ], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def _display_time(value: Any) -> str:
    text = _text(value, 40)
    if not text:
        return '未知'
    try:
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M')


# ---------------------------------------------------------------------------
# settings


def default_settings() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_SETTINGS)


def settings_path(data_dir: Path | str | None = None) -> Path:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    return root / SETTINGS_NAME


def state_path(data_dir: Path | str | None = None) -> Path:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    return root / STATE_NAME


def trigger_path(data_dir: Path | str | None = None) -> Path:
    root = Path(data_dir) if data_dir is not None else DATA_DIR
    return root / TRIGGER_NAME


def _target(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise SettingsError('发送目标格式无效')
    unknown = set(value) - {'kind', 'id'}
    if unknown:
        raise SettingsError('发送目标包含未知字段')
    kind = value.get('kind')
    if kind not in ('group', 'private'):
        raise SettingsError('发送目标类型须为 group 或 private')
    ident = value.get('id')
    if not isinstance(ident, str) or _MAX_TARGET.fullmatch(ident.strip()) is None:
        raise SettingsError('发送目标账号须为 1–20 位正十进制数字')
    return {'kind': kind, 'id': ident.strip()}


def validate_settings(raw: Any) -> dict[str, Any]:
    """Return a normalized copy, merging missing keys with the defaults."""
    if not isinstance(raw, dict):
        raise SettingsError('简报设置须为对象')
    unknown = sorted(set(raw) - set(DEFAULT_SETTINGS))
    if unknown:
        raise SettingsError('包含未知字段：' + '、'.join(unknown))
    merged = {**default_settings(), **raw}
    version = merged.get('schema_version')
    if type(version) is not int or version != SCHEMA_VERSION:
        raise SettingsError('简报设置版本不受支持')

    enabled = merged.get('enabled')
    if type(enabled) is not bool:
        raise SettingsError('启用开关须为布尔值')

    normalized = {
        'schema_version': SCHEMA_VERSION,
        'enabled': enabled,
        'morning_time': _clock(merged.get('morning_time'), '早间简报时间'),
        'evening_time': _clock(merged.get('evening_time'), '晚间简报时间'),
        'weekly_time': _clock(merged.get('weekly_time'), '每周回顾时间'),
        'quiet_start': _clock(merged.get('quiet_start'), '静默开始时间'),
        'quiet_end': _clock(merged.get('quiet_end'), '静默结束时间'),
    }

    weekly_day = merged.get('weekly_day')
    if type(weekly_day) is not int or not 1 <= weekly_day <= 7:
        raise SettingsError('每周回顾日期须为 1–7（周一至周日）')
    normalized['weekly_day'] = weekly_day

    targets = merged.get('targets')
    if not isinstance(targets, list) or len(targets) > MAX_TARGETS:
        raise SettingsError(f'发送目标须为最多 {MAX_TARGETS} 项的列表')
    cleaned_targets: list[dict[str, str]] = []
    seen_targets: set[tuple[str, str]] = set()
    for value in targets:
        target = _target(value)
        key = (target['kind'], target['id'])
        if key in seen_targets:
            raise SettingsError('发送目标重复')
        seen_targets.add(key)
        cleaned_targets.append(target)
    normalized['targets'] = cleaned_targets

    kinds = merged.get('include_kinds')
    if not isinstance(kinds, list) or not kinds or len(kinds) > len(KINDS):
        raise SettingsError('包含来源须为至少 1 项、最多 5 项的列表')
    cleaned_kinds: list[str] = []
    for kind in kinds:
        if not isinstance(kind, str) or kind not in KINDS:
            raise SettingsError('包含来源含无效值')
        if kind in cleaned_kinds:
            raise SettingsError('包含来源重复')
        cleaned_kinds.append(kind)
    normalized['include_kinds'] = [
        kind for kind in KINDS if kind in cleaned_kinds
    ]
    return normalized


def _read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        raise SettingsError(f'{label}无法解析') from exc


def read_settings(data_dir: Path | str | None = None) -> dict[str, Any]:
    path = settings_path(data_dir)
    if not path.exists():
        return default_settings()
    return validate_settings(_read_json(path, '简报设置文件'))


def _write_json(path: Path, document: Any) -> None:
    """Atomic JSON write; the temporary name stays inside the target folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp'
    )
    try:
        with open(temporary, 'w', encoding='utf-8') as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except (FileNotFoundError, OSError):
            pass


_LOCK = threading.RLock()


def save_settings(
    raw: Any, *, data_dir: Path | str | None = None
) -> dict[str, Any]:
    normalized = validate_settings(raw)
    with _LOCK:
        _write_json(settings_path(data_dir), normalized)
    return copy.deepcopy(normalized)


# ---------------------------------------------------------------------------
# state


def _default_state() -> dict[str, Any]:
    return {
        'schema_version': SCHEMA_VERSION,
        'periods': {kind: {} for kind in PERIODS},
    }


def _clean_entry(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    entry: dict[str, Any] = {}
    for key in ('last_key', 'last_status', 'last_at', 'last_error', 'baseline_at'):
        text = _text(value.get(key), 200)
        if text:
            entry[key] = text
    seen = value.get('seen')
    if isinstance(seen, dict):
        entry['seen'] = {
            str(key)[:200]: str(signature)[:64]
            for key, signature in list(seen.items())[:MAX_SEEN]
            if isinstance(key, str) and isinstance(signature, str)
        }
    return entry


def read_state(data_dir: Path | str | None = None) -> dict[str, Any]:
    path = state_path(data_dir)
    state = _default_state()
    if not path.exists():
        return state
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, UnicodeError):
        log.warning('briefing state is unreadable; starting from an empty baseline')
        return state
    if not isinstance(raw, dict) or raw.get('schema_version') != SCHEMA_VERSION:
        log.warning('briefing state schema is incompatible; starting from an empty baseline')
        return state
    periods = raw.get('periods')
    if isinstance(periods, dict):
        for kind in PERIODS:
            state['periods'][kind] = _clean_entry(periods.get(kind))
    return state


def _save_state(state: dict[str, Any], data_dir: Path | str | None) -> None:
    _write_json(state_path(data_dir), state)


def last_sends(data_dir: Path | str | None = None) -> dict[str, dict[str, Any]]:
    state = read_state(data_dir)
    result: dict[str, dict[str, Any]] = {}
    for kind in PERIODS:
        entry = state['periods'].get(kind) or {}
        result[kind] = {
            'last_key': entry.get('last_key'),
            'last_status': entry.get('last_status'),
            'last_at': entry.get('last_at'),
            'last_error': entry.get('last_error'),
            'baseline_at': entry.get('baseline_at'),
        }
    return result


def settings_view(
    *, data_dir: Path | str | None = None, now: Any = None
) -> dict[str, Any]:
    return {
        'settings': read_settings(data_dir),
        'last_sends': last_sends(data_dir),
        'now': _iso(_local(now)),
    }


# ---------------------------------------------------------------------------
# periods and quiet hours


def period_key(kind: str, now: Any = None) -> str:
    if kind not in PERIODS:
        raise ValueError('简报类型无效')
    moment = _local(now)
    if kind == 'weekly':
        iso = moment.isocalendar()
        return f'{iso.year}-W{iso.week:02d}'
    return moment.strftime('%Y-%m-%d')


def _scheduled(settings: dict[str, Any], kind: str, day: datetime) -> datetime:
    if kind == 'morning':
        clock = settings['morning_time']
    elif kind == 'evening':
        clock = settings['evening_time']
    elif kind == 'weekly':
        clock = settings['weekly_time']
    else:
        raise ValueError('简报类型无效')
    hour, minute = (int(part) for part in _clock(clock, '简报时间').split(':'))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def in_quiet_hours(settings: dict[str, Any], now: Any = None) -> bool:
    moment = _local(now)
    start = _minutes(_clock(settings.get('quiet_start'), '静默开始时间'))
    end = _minutes(_clock(settings.get('quiet_end'), '静默结束时间'))
    if start == end:
        return False
    current = moment.hour * 60 + moment.minute
    if start < end:
        return start <= current < end
    return current >= start or current < end


def due_plan(settings: dict[str, Any], now: Any = None) -> dict[str, Any] | None:
    """Return the latest scheduled period that has started today.

    Earlier periods on the same day are reported as ``superseded`` and should
    be marked so they are not delivered as stale catch-up (for example a
    morning brief after a 21:00 restart).
    """
    moment = _local(now)
    candidates: list[tuple[datetime, str]] = []
    for kind in ('morning', 'evening'):
        scheduled = _scheduled(settings, kind, moment)
        if scheduled <= moment:
            candidates.append((scheduled, kind))
    if moment.isoweekday() == settings['weekly_day']:
        scheduled = _scheduled(settings, 'weekly', moment)
        if scheduled <= moment:
            candidates.append((scheduled, 'weekly'))
    if not candidates:
        return None
    candidates.sort()
    scheduled, kind = candidates[-1]
    return {
        'kind': kind,
        'period_key': period_key(kind, moment),
        'scheduled_at': scheduled.isoformat(),
        'superseded': [
            {'kind': other, 'period_key': period_key(other, moment)}
            for _, other in candidates[:-1]
        ],
    }


def next_period(settings: dict[str, Any], now: Any = None) -> tuple[str, str]:
    """Next upcoming period kind and its scheduled local ISO timestamp."""
    moment = _local(now)
    for offset in range(0, 8):
        day = moment + timedelta(days=offset)
        candidates: list[tuple[datetime, str]] = []
        for kind in ('morning', 'evening'):
            scheduled = _scheduled(settings, kind, day)
            if scheduled > moment:
                candidates.append((scheduled, kind))
        if day.isoweekday() == settings['weekly_day']:
            scheduled = _scheduled(settings, 'weekly', day)
            if scheduled > moment:
                candidates.append((scheduled, 'weekly'))
        if candidates:
            scheduled, kind = min(candidates)
            return kind, scheduled.isoformat()
    # The loop above always finds tomorrow's morning, so this is defensive.
    return 'morning', _scheduled(settings, 'morning', moment + timedelta(days=1)).isoformat()


def claim_period(
    kind: str,
    key: str,
    *,
    data_dir: Path | str | None = None,
    now: Any = None,
    status: str = 'sending',
) -> bool:
    """Atomically claim a period key; False when it was already claimed."""
    if kind not in PERIODS:
        raise ValueError('简报类型无效')
    if not isinstance(key, str) or not key.strip():
        raise ValueError('简报周期无效')
    if status not in _STATUSES:
        raise ValueError('简报状态无效')
    with _LOCK:
        state = read_state(data_dir)
        entry = state['periods'].setdefault(kind, {})
        if entry.get('last_key') == key:
            return False
        entry.update({
            'last_key': key,
            'last_status': status,
            'last_at': _iso(_local(now)),
            'last_error': None,
        })
        _save_state(state, data_dir)
        return True


def skip_period(
    kind: str,
    key: str,
    *,
    reason: str,
    data_dir: Path | str | None = None,
    now: Any = None,
) -> bool:
    if reason not in ('quiet', 'stale'):
        raise ValueError('跳过原因无效')
    return claim_period(
        kind, key, data_dir=data_dir, now=now, status=f'skipped_{reason}'
    )


def finish_period(
    kind: str,
    key: str,
    *,
    status: str,
    data_dir: Path | str | None = None,
    now: Any = None,
    seen: dict[str, str] | None = None,
    baseline_at: str | None = None,
    error: str | None = None,
) -> bool:
    """Finalize a claimed period; only successful deliveries update ``seen``."""
    if kind not in PERIODS:
        raise ValueError('简报类型无效')
    if status not in _STATUSES - {'sending'}:
        raise ValueError('简报状态无效')
    with _LOCK:
        state = read_state(data_dir)
        entry = state['periods'].setdefault(kind, {})
        if entry.get('last_key') not in (None, key):
            return False
        entry['last_key'] = key
        entry['last_status'] = status
        entry['last_at'] = _iso(_local(now))
        entry['last_error'] = _text(error, 300) or None
        if status in ('sent', 'fallback', 'partial') and isinstance(seen, dict):
            entry['seen'] = {
                str(item_id)[:200]: str(signature)[:64]
                for item_id, signature in list(seen.items())[:MAX_SEEN]
                if isinstance(item_id, str) and isinstance(signature, str)
            }
            if baseline_at:
                entry['baseline_at'] = _text(baseline_at, 40) or entry.get('baseline_at')
        _save_state(state, data_dir)
        return True


# ---------------------------------------------------------------------------
# deterministic fallback and sources


def _normalized_item(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    item_id = _text(value.get('id'), 200)
    kind = _text(value.get('kind'), 40)
    if not item_id or kind not in KINDS:
        return None
    scope = _text(value.get('scope'), 80)
    return {
        'id': item_id,
        'kind': kind,
        'scope': scope,
        'enabled': bool(value.get('enabled')),
        'next_due': _text(value.get('next_due'), 40) or None,
        'last_delivery': _text(value.get('last_delivery'), 40) or None,
        'failure': _text(value.get('failure'), 120) or None,
        'title': _text(value.get('title'), 120) or None,
        'source_url': _safe_url(value.get('source_url')),
    }


def _sources(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for item in items[:MAX_SOURCES]:
        result.append({
            'id': item['id'],
            'kind': item['kind'],
            'title': item.get('title'),
            'source_url': item.get('source_url'),
        })
    return result


def _kind_names(kinds: list[str]) -> str:
    return '、'.join(KIND_LABELS.get(kind, kind) for kind in kinds) or '无'


def _fallback_bullets(
    items: list[dict[str, Any]], errors: list[dict[str, str]]
) -> list[str]:
    bullets: list[str] = []
    for item in items[:5]:
        bits = [f'{KIND_LABELS.get(item["kind"], item["kind"])}：{item.get("title") or item["id"]}']
        bits.append('已启用' if item.get('enabled') else '已停用')
        if item.get('failure'):
            bits.append(f'异常：{item["failure"]}')
        elif item.get('next_due'):
            bits.append(f'下次：{_display_time(item["next_due"])}')
        elif item.get('last_delivery'):
            bits.append(f'最近投递：{_display_time(item["last_delivery"])}')
        bullets.append('，'.join(bits))

    if not items:
        bullets.append('当前没有可用的订阅条目。')
        if errors:
            bullets.append('部分来源不可用：' + '；'.join(
                f'{KIND_LABELS.get(error["kind"], error["kind"])}（{error["reason"]}）'
                for error in errors[:3]
            ))
        else:
            bullets.append('已选来源当前没有内容。')
        bullets.append('可在面板的简报设置中调整来源或发送目标。')
        return bullets[:5]

    enabled = sum(1 for item in items if item.get('enabled'))
    kinds = sorted({item['kind'] for item in items}, key=KINDS.index)
    extras = [
        f'共 {len(items)} 条订阅，{enabled} 条已启用，覆盖 {len(kinds)} 类来源。',
        '包含来源：' + _kind_names(kinds) + '。',
        (
            '部分来源暂不可用：' + '；'.join(
                f'{KIND_LABELS.get(error["kind"], error["kind"])}（{error["reason"]}）'
                for error in errors[:3]
            )
            if errors
            else '所有已选来源均可用。'
        ),
    ]
    for line in extras:
        if len(bullets) >= 3:
            break
        if line not in bullets:
            bullets.append(line)
    if len(bullets) < 3:
        bullets.append('本简报未包含模型生成的摘要内容。')
    return bullets[:5]


def _valid_summary(summary: Any) -> tuple[list[str], str, str | None] | None:
    if not isinstance(summary, dict) or summary.get('fallback'):
        return None
    bullets_raw = summary.get('bullets')
    if not isinstance(bullets_raw, list):
        return None
    bullets = [
        _text(value, 200)
        for value in bullets_raw
        if isinstance(value, str) and _text(value, 200)
    ]
    if not 3 <= len(bullets) <= 5:
        return None
    paragraph = _text(summary.get('paragraph'), 1200)
    if not paragraph:
        return None
    return bullets, paragraph, _text(summary.get('model'), 80) or None


# ---------------------------------------------------------------------------
# brief construction


async def _snapshot(
    data_dir: Path | str | None, moment: datetime
) -> dict[str, Any]:
    try:
        value = await asyncio.to_thread(
            subscription_service.snapshot,
            data_dir=data_dir,
            now=moment.timestamp(),
        )
    except Exception as exc:  # noqa: BLE001 - the brief must still degrade
        log.warning('briefing snapshot failed: %s', type(exc).__name__)
        return {
            'items': [],
            'errors': [{'kind': 'subscription', 'reason': '订阅数据暂不可用'}],
            'generated_at': _iso(moment),
        }
    return value if isinstance(value, dict) else {
        'items': [],
        'errors': [{'kind': 'subscription', 'reason': '订阅数据格式无效'}],
        'generated_at': _iso(moment),
    }


def _snapshot_errors(snapshot: dict[str, Any], allowed: set[str]) -> list[dict[str, str]]:
    raw = snapshot.get('errors')
    result: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return result
    for value in raw[:20]:
        if not isinstance(value, dict):
            continue
        kind = _text(value.get('kind'), 40)
        reason = _text(value.get('reason'), 160)
        if not kind or not reason or (kind not in allowed and kind != 'subscription'):
            continue
        result.append({'kind': kind, 'reason': reason})
    return result


async def build_brief(
    *,
    kind: str,
    data_dir: Path | str | None = None,
    now: Any = None,
    settings: dict[str, Any] | None = None,
    state_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one brief without claiming or sending it."""
    if kind not in PERIODS:
        raise ValueError('简报类型无效')
    config = read_settings(data_dir) if settings is None else validate_settings(settings)
    moment = _local(now)
    key = period_key(kind, moment)
    state = state_doc if isinstance(state_doc, dict) else read_state(data_dir)
    entry = (state.get('periods') or {}).get(kind)
    entry = entry if isinstance(entry, dict) else {}
    seen = entry.get('seen') if isinstance(entry.get('seen'), dict) else None
    baseline = seen is None

    snapshot = await _snapshot(data_dir, moment)
    allowed = set(config['include_kinds'])
    raw_items = snapshot.get('items')
    all_items = [
        item for item in (
            _normalized_item(value)
            for value in (raw_items if isinstance(raw_items, list) else [])
        )
        if item is not None
    ]
    items = [item for item in all_items if item['kind'] in allowed]
    errors = _snapshot_errors(snapshot, allowed)
    new_ids = (
        []
        if baseline
        else [item['id'] for item in items if item['id'] not in seen]
    )
    seen_next = {
        item['id']: _item_signature(item) for item in all_items
    }
    sources = _sources(items)

    summary: dict[str, Any] | None = None
    fallback_reason: str | None = None
    if items:
        try:
            summary = await summary_service.summarize(
                refresh=False, data_dir=data_dir, now=moment
            )
        except summary_service.SummaryThrottled as exc:
            fallback_reason = str(exc) or '摘要刷新过于频繁'
        except asyncio.TimeoutError:
            fallback_reason = '模型请求超时'
        except Exception as exc:  # noqa: BLE001 - never fabricate a summary
            log.warning('briefing summary failed: %s', type(exc).__name__)
            fallback_reason = '摘要生成失败'

    warning: str | None = None
    if isinstance(summary, dict):
        warning = _text(summary.get('warning'), 300) or None
    if summary is not None and len(allowed) < len(KINDS):
        note = '模型摘要覆盖全部订阅来源；简报条目与来源列表已按「包含来源」过滤。'
        warning = '；'.join(part for part in (warning, note) if part)

    if not items:
        bullets = _fallback_bullets(items, errors)
        paragraph = '当前没有可用的订阅条目。'
        if errors:
            paragraph += '部分来源暂不可用：' + '；'.join(
                f'{KIND_LABELS.get(error["kind"], error["kind"])}（{error["reason"]}）'
                for error in errors[:3]
            )
        paragraph += ' 简报仅列出实际读取到的来源，未生成摘要内容。'
        model = None
        fallback = False
        error: str | None = None
    else:
        valid = _valid_summary(summary)
        if valid is not None:
            bullets, paragraph, model = valid
            fallback = False
            error = None
        else:
            reason = (
                fallback_reason
                or (
                    _text(summary.get('error'), 160)
                    if isinstance(summary, dict) else ''
                )
                or '模型摘要不可用'
            )
            enabled = sum(1 for item in items if item.get('enabled'))
            bullets = _fallback_bullets(items, errors)
            paragraph = (
                f'AI 摘要暂不可用（{reason}）。以下为原始订阅条目与来源，'
                f'未生成任何摘要内容。共 {len(items)} 条订阅，'
                f'其中 {enabled} 条已启用。'
            )
            model = None
            fallback = True
            error = reason

    return {
        'period': kind,
        'period_key': key,
        'title': PERIOD_TITLES[kind],
        'generated_at': _iso(moment),
        'model': model,
        'bullets': bullets,
        'paragraph': paragraph,
        'fallback': fallback,
        'error': error,
        'sources': sources,
        'items': items[:MAX_ITEMS],
        'items_truncated': len(items) > MAX_ITEMS,
        'errors': errors,
        'new_ids': new_ids,
        'baseline': baseline,
        'baseline_at': entry.get('baseline_at'),
        'include_kinds': list(config['include_kinds']),
        'warning': warning,
        'targets': copy.deepcopy(config['targets']),
        'quiet': in_quiet_hours(config, moment),
        'seen_next': seen_next,
    }


def _public(brief: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in brief.items() if key != 'seen_next'}


async def preview(
    *, data_dir: Path | str | None = None, now: Any = None
) -> dict[str, Any]:
    """Read-only preview of the next period; never claims or records state."""
    config = read_settings(data_dir)
    moment = _local(now)
    state = read_state(data_dir)
    plan = due_plan(config, moment)
    if plan is not None:
        entry = (state.get('periods') or {}).get(plan['kind']) or {}
        if entry.get('last_key') == plan['period_key']:
            plan = None
    if plan is not None:
        kind = plan['kind']
        next_due_at = plan['scheduled_at']
    else:
        kind, next_due_at = next_period(config, moment)
    brief = await build_brief(
        kind=kind,
        data_dir=data_dir,
        now=moment,
        settings=config,
        state_doc=state,
    )
    brief['enabled'] = bool(config['enabled'])
    brief['quiet'] = in_quiet_hours(config, moment)
    brief['next_due_at'] = next_due_at
    brief['would_send'] = bool(
        config['enabled']
        and config['targets']
        and plan is not None
        and not brief['quiet']
    )
    return _public(brief)


# ---------------------------------------------------------------------------
# cross-process manual send request


def request_send(
    *,
    kind: str | None = None,
    data_dir: Path | str | None = None,
    now: Any = None,
) -> dict[str, Any]:
    """Queue one explicit admin send for the bot process."""
    config = read_settings(data_dir)
    if not config['targets']:
        raise SettingsError('尚未配置发送目标')
    if kind is not None and kind not in PERIODS:
        raise SettingsError('简报类型无效')
    request = {
        'schema_version': SCHEMA_VERSION,
        'request_id': secrets.token_hex(8),
        'requested_at': _iso(_local(now)),
        'kind': kind,
    }
    with _LOCK:
        _write_json(trigger_path(data_dir), request)
    return request


def take_send_request(
    *, data_dir: Path | str | None = None
) -> dict[str, Any] | None:
    """Atomically consume a queued request; invalid files are dropped."""
    path = trigger_path(data_dir)
    with _LOCK:
        staging = path.with_name(
            f'{path.name}.{os.getpid()}.{secrets.token_hex(4)}.take'
        )
        try:
            os.replace(path, staging)
        except (FileNotFoundError, OSError):
            return None
        try:
            try:
                raw = json.loads(staging.read_text(encoding='utf-8'))
            except (OSError, ValueError, UnicodeError):
                log.warning('briefing send request is unreadable; dropping it')
                return None
            if (
                not isinstance(raw, dict)
                or raw.get('schema_version') != SCHEMA_VERSION
                or not isinstance(raw.get('request_id'), str)
                or (raw.get('kind') is not None and raw.get('kind') not in PERIODS)
            ):
                log.warning('briefing send request is invalid; dropping it')
                return None
            return {
                'request_id': raw['request_id'][:64],
                'requested_at': _text(raw.get('requested_at'), 40) or None,
                'kind': raw.get('kind'),
            }
        finally:
            try:
                staging.unlink()
            except (FileNotFoundError, OSError):
                pass


# ---------------------------------------------------------------------------
# OneBot-neutral text


def format_text(brief: dict[str, Any]) -> str:
    """Render a brief as plain text for OneBot or the preview command."""
    title = _text(brief.get('title'), 40) or PERIOD_TITLES.get(
        str(brief.get('period')), '简报'
    )
    lines = [f'【{title}】{_text(brief.get("period_key"), 20)}']
    bullets = brief.get('bullets') if isinstance(brief.get('bullets'), list) else []
    for bullet in bullets:
        text = _text(bullet, 400)
        if text:
            lines.append(f'• {text}')
    paragraph = _text(brief.get('paragraph'), 1600)
    if paragraph:
        lines.append('')
        lines.append(paragraph)

    sources = brief.get('sources') if isinstance(brief.get('sources'), list) else []
    if sources:
        lines.append('')
        lines.append('来源：')
        for source in sources[:10]:
            if not isinstance(source, dict):
                continue
            label = _text(source.get('title'), 120) or _text(source.get('id'), 120)
            url = _safe_url(source.get('source_url'))
            lines.append(f'- {label}：{url}' if url else f'- {label}')
        if len(sources) > 10:
            lines.append(f'- 另有 {len(sources) - 10} 个来源未展开')

    errors = brief.get('errors') if isinstance(brief.get('errors'), list) else []
    if errors:
        lines.append('')
        lines.append('部分来源不可用：' + '；'.join(
            f'{KIND_LABELS.get(str(error.get("kind")), str(error.get("kind")))}'
            f'（{_text(error.get("reason"), 160)}）'
            for error in errors[:5]
            if isinstance(error, dict)
        ))

    lines.append('')
    footer = f'生成：{_display_time(brief.get("generated_at"))}'
    model = _text(brief.get('model'), 80)
    if model:
        footer += f' · 模型：{model}'
    elif brief.get('fallback'):
        footer += ' · AI 摘要不可用，已降级为原文列表'
    lines.append(footer)
    if brief.get('baseline'):
        lines.append('首期简报：已建立基线，不把历史条目当作新增。')
    return '\n'.join(lines)
