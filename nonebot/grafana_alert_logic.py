"""Grafana Alertmanager 告警轮询的纯逻辑：解析、格式化与状态机。

不依赖 NoneBot / httpx / 文件系统，方便单测。接线层见
``plugins/grafana_alert.py``。

状态语义：

- 按 ``fingerprint`` 记录每条告警的首次发现与最后一次成功通知时间；
- 同一 fingerprint 只通知一次，距上次成功通知达到重复间隔后再次提醒；
- 只有连续 ``resolve_confirmations``（默认 2）次**成功**轮询都看不到某条
  firing 告警，才判定它已恢复并生成一次恢复通知；
- 轮询失败（网络错误、HTTP 非 2xx、响应解析失败）不会推进恢复计数；
- 通知先进入 ``pending`` 队列，发送成功后才记入 ``last_notified`` 并出队，
  因此 QQ 发送失败时告警不会丢失，下一轮继续重试；
- 恢复后再次 firing 会重新走首次通知流程。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_AT_QQS = ''
DEFAULT_REPEAT_SECONDS = 14400
DEFAULT_MAX_CHARS = 1200
RESOLVE_CONFIRMATIONS = 2
RESOLVED_RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_STATE_ALERTS = 500
STATE_VERSION = 1
CST = timezone(timedelta(hours=8))

_ISO_FRACTION = re.compile(r'(\.\d{6})\d+')
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_LONG_BLANK = re.compile(r'\n{3,}')


class AlertParseError(ValueError):
    """告警接口响应无法解析；调用方应视为轮询失败而不是空列表。"""


def parse_at_qqs(value: Any) -> list[str]:
    """解析 ``GRAFANA_ALERT_AT_QQS``，只保留数字 QQ 号并去重（忽略 @全体）。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value]
    else:
        raw_items = re.split(r'[,，;；\s]+', str(value))
    result: list[str] = []
    for item in raw_items:
        qq = item.strip()
        if qq.isdigit() and qq not in result:
            result.append(qq)
    return result


def _clean_text(value: Any, *, limit: int | None = None) -> str:
    if value is None:
        return ''
    text = str(value).replace('\r\n', '\n').replace('\r', '\n')
    text = _CONTROL.sub('', text)
    text = _LONG_BLANK.sub('\n\n', text).strip()
    if limit is not None and len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + '…'
    return text


def fingerprint_for(alertname: str, labels: dict[str, Any]) -> str:
    """当响应缺少 fingerprint 时，用 alertname + 排序后的 labels 计算稳定哈希。"""
    clean_labels = sorted((str(key), str(value)) for key, value in (labels or {}).items())
    payload = json.dumps(
        {'alertname': str(alertname or ''), 'labels': clean_labels},
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
    )
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _parse_timestamp(value: Any) -> float | None:
    """解析 Alertmanager 的 RFC3339 时间或 epoch 秒；无效时间返回 None。"""
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number <= 0:
            return None
        # 兼容毫秒时间戳
        if number > 10_000_000_000:
            number /= 1000.0
        return number
    text = str(value).strip()
    if not text or text.startswith('0001-01-01'):
        return None
    text = _ISO_FRACTION.sub(r'\1', text)
    if text.endswith(('Z', 'z')):
        text = text[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def format_cst(value: Any) -> str:
    """把时间戳/RFC3339 转成北京时间文本；无法解析时返回空串。"""
    ts = _parse_timestamp(value)
    if ts is None:
        return ''
    try:
        moment = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(CST)
    except (OverflowError, OSError, ValueError):
        return ''
    return moment.strftime('%Y-%m-%d %H:%M:%S CST')


def _normalize_labels(value: Any, field: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AlertParseError(f'{field} 不是对象')
    return {str(key): str(item) for key, item in value.items() if item is not None}


def _normalize_alert(item: dict[str, Any]) -> dict[str, Any]:
    labels = _normalize_labels(item.get('labels'), 'labels')
    annotations = _normalize_labels(item.get('annotations'), 'annotations')
    alertname = _clean_text(
        labels.get('alertname') or item.get('alertname') or annotations.get('alertname') or 'unknown'
    ) or 'unknown'
    fingerprint = _clean_text(item.get('fingerprint'))
    if not fingerprint:
        fingerprint = fingerprint_for(alertname, labels)
    status = item.get('status')
    if isinstance(status, dict):
        state = _clean_text(status.get('state'))
    elif status is None:
        state = ''
    else:
        state = _clean_text(status)
    starts_at = _clean_text(item.get('startsAt') or item.get('starts_at'))
    ends_at = _clean_text(item.get('endsAt') or item.get('ends_at'))
    generator_url = _clean_text(item.get('generatorURL') or item.get('generator_url'))
    severity = _clean_text(
        labels.get('severity') or annotations.get('severity') or item.get('severity') or 'unknown'
    ) or 'unknown'
    instance = _clean_text(
        labels.get('instance')
        or labels.get('host')
        or labels.get('nodename')
        or labels.get('pod')
        or item.get('instance')
        or ''
    )
    summary = _clean_text(
        annotations.get('summary') or annotations.get('title') or item.get('summary') or ''
    )
    description = _clean_text(
        annotations.get('description')
        or annotations.get('message')
        or annotations.get('details')
        or item.get('description')
        or ''
    )
    return {
        'fingerprint': fingerprint,
        'labels': labels,
        'annotations': annotations,
        'alertname': alertname,
        'severity': severity,
        'instance': instance,
        'summary': summary,
        'description': description,
        'startsAt': starts_at,
        'endsAt': ends_at,
        'starts_at_ts': _parse_timestamp(starts_at)
        if _parse_timestamp(starts_at) is not None
        else _parse_timestamp(item.get('starts_at_ts')),
        'ends_at_ts': _parse_timestamp(ends_at)
        if _parse_timestamp(ends_at) is not None
        else _parse_timestamp(item.get('ends_at_ts')),
        'status': copy.deepcopy(status) if isinstance(status, (dict, list)) else status,
        'state': state,
        'generatorURL': generator_url,
    }


def parse_alerts(payload: Any) -> list[dict[str, Any]]:
    """解析 Grafana Alertmanager v2 ``/api/v2/alerts`` 响应。

    标准响应是 JSON 数组；也兼容包一层 ``{"alerts": [...]}`` /
    ``{"data": [...]}`` 的代理响应。非数组或字段类型错误抛
    :class:`AlertParseError`，避免被误当成「当前没有告警」而误报恢复。
    """
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = None
        for key in ('alerts', 'data'):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        if items is None:
            raise AlertParseError('响应不是告警数组')
    else:
        raise AlertParseError('响应不是告警数组')
    alerts: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise AlertParseError('告警条目不是对象')
        alerts.append(_normalize_alert(item))
    return alerts


def _coerce_alert(alert: Any) -> dict[str, Any] | None:
    if not isinstance(alert, dict):
        return None
    try:
        return _normalize_alert(alert)
    except AlertParseError:
        return None


def truncate_text(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """按字符数截断，保证返回长度不超过 ``max_chars``。"""
    limit = max(0, int(max_chars))
    if limit == 0:
        return ''
    if len(text) <= limit:
        return text
    if limit == 1:
        return '…'
    return text[: limit - 1].rstrip() + '…'


def format_alert_text(
    alert: dict[str, Any],
    kind: str = 'firing',
    *,
    resolved_at: Any = None,
    observed_at: Any = None,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> str:
    """把单条告警格式化为纯文本（不含 @ 段）。"""
    alert = alert if isinstance(alert, dict) else {}
    labels = alert.get('labels') if isinstance(alert.get('labels'), dict) else {}
    annotations = alert.get('annotations') if isinstance(alert.get('annotations'), dict) else {}
    status_label = 'resolved' if str(kind).lower() == 'resolved' else 'firing'
    alertname = _clean_text(alert.get('alertname') or labels.get('alertname') or 'unknown', limit=160) or 'unknown'
    severity = _clean_text(alert.get('severity') or labels.get('severity') or 'unknown', limit=60) or 'unknown'
    instance = _clean_text(
        alert.get('instance')
        or labels.get('instance')
        or labels.get('host')
        or labels.get('nodename')
        or labels.get('pod')
        or '',
        limit=200,
    )
    summary = _clean_text(
        alert.get('summary') or annotations.get('summary') or annotations.get('title') or '',
        limit=300,
    )
    description = _clean_text(
        alert.get('description')
        or annotations.get('description')
        or annotations.get('message')
        or annotations.get('details')
        or '',
        limit=500,
    )
    link = _clean_text(alert.get('generatorURL') or alert.get('generator_url') or '', limit=300)

    starts_ts = alert.get('starts_at_ts')
    if starts_ts is None:
        starts_ts = _parse_timestamp(alert.get('startsAt'))
    start_text = format_cst(starts_ts) if starts_ts is not None else ''
    if status_label == 'resolved':
        time_source = resolved_at if resolved_at is not None else observed_at
        time_text = format_cst(time_source) or start_text or '-'
    else:
        time_text = start_text or format_cst(observed_at) or '-'

    lines = [
        f'【Grafana 告警】[{status_label}]',
        f'告警名称: {alertname}',
        f'严重级别: {severity}',
        f'时间: {time_text}',
    ]
    if status_label == 'resolved' and start_text:
        lines.append(f'开始时间: {start_text}')
    if instance:
        lines.append(f'实例: {instance}')
    if summary:
        lines.append(f'摘要: {summary}')
    if description:
        lines.append(f'详情: {description}')
    if link:
        lines.append(f'链接: {link}')
    return truncate_text('\n'.join(lines), max_chars)


def build_message_parts(text: str, at_qqs: Any = DEFAULT_AT_QQS) -> list[dict[str, Any]]:
    """构造 OneBot 消息段：开头每个 QQ 一个 at 段 + 空格，然后整段纯文本。"""
    qqs = parse_at_qqs(at_qqs)
    parts: list[dict[str, Any]] = []
    for qq in qqs:
        parts.append({'type': 'at', 'data': {'qq': qq}})
        parts.append({'type': 'text', 'data': {'text': ' '}})
    parts.append({'type': 'text', 'data': {'text': str(text)}})
    return parts


def build_notification_parts(
    notification: dict[str, Any],
    *,
    at_qqs: Any = DEFAULT_AT_QQS,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[dict[str, Any]]:
    """把状态机里的 pending 通知转成 OneBot 消息段列表。"""
    notification = notification if isinstance(notification, dict) else {}
    alert = notification.get('alert') if isinstance(notification.get('alert'), dict) else {}
    kind = str(notification.get('kind') or 'firing')
    created_at = notification.get('created_at')
    resolved_at = created_at if kind == 'resolved' else None
    text = format_alert_text(
        alert,
        kind=kind,
        resolved_at=resolved_at,
        observed_at=created_at,
        max_chars=max_chars,
    )
    return build_message_parts(text, at_qqs)


def new_state() -> dict[str, Any]:
    return {'version': STATE_VERSION, 'alerts': {}, 'pending': []}


def _number(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_state(raw: Any) -> dict[str, Any]:
    """清洗从磁盘读取的状态；损坏或旧格式尽量降级而不是崩溃。"""
    if not isinstance(raw, dict):
        return new_state()
    source_alerts = raw.get('alerts') if isinstance(raw.get('alerts'), dict) else {}
    alerts: dict[str, dict[str, Any]] = {}
    for key, entry in source_alerts.items():
        if not isinstance(entry, dict):
            continue
        fingerprint = str(key)
        if not fingerprint:
            continue
        alert = entry.get('alert') if isinstance(entry.get('alert'), dict) else {}
        alerts[fingerprint] = {
            'status': 'resolved' if entry.get('status') == 'resolved' else 'firing',
            'alert': copy.deepcopy(alert),
            'first_seen': _number(entry.get('first_seen'), 0.0) or 0.0,
            'last_notified': _number(entry.get('last_notified')),
            'missing_polls': max(0, int(_number(entry.get('missing_polls'), 0.0) or 0)),
            'resolved_at': _number(entry.get('resolved_at')),
            'resolved_notified_at': _number(entry.get('resolved_notified_at')),
        }
    pending: list[dict[str, Any]] = []
    for item in raw.get('pending') if isinstance(raw.get('pending'), list) else []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get('kind') or '')
        if kind not in ('firing', 'repeat', 'resolved'):
            continue
        fingerprint = str(item.get('fingerprint') or '')
        if not fingerprint:
            continue
        alert = item.get('alert') if isinstance(item.get('alert'), dict) else {}
        pending.append({
            'kind': kind,
            'fingerprint': fingerprint,
            'alert': copy.deepcopy(alert),
            'first_seen': _number(item.get('first_seen'), 0.0) or 0.0,
            'created_at': _number(item.get('created_at'), 0.0) or 0.0,
        })
    return {'version': STATE_VERSION, 'alerts': alerts, 'pending': pending}


def _copy_state(state: Any) -> dict[str, Any]:
    return normalize_state(copy.deepcopy(state))


def prune_state(
    state: dict[str, Any],
    now: float,
    *,
    retention_seconds: float = RESOLVED_RETENTION_SECONDS,
    max_alerts: int = MAX_STATE_ALERTS,
) -> dict[str, Any]:
    """清理过期已恢复条目并限制状态规模，避免状态文件无限增长。

    仍处于 ``pending`` 的条目不会被丢弃；超过上限时优先删除最旧的、非 pending
    的已恢复条目，其次才删除其他旧条目。
    """
    state = _copy_state(state)
    now = float(now)
    try:
        retention = float(retention_seconds)
    except (TypeError, ValueError):
        retention = float(RESOLVED_RETENTION_SECONDS)
    if not math.isfinite(retention) or retention <= 0:
        retention = float(RESOLVED_RETENTION_SECONDS)
    try:
        cap = max(1, int(max_alerts))
    except (TypeError, ValueError):
        cap = MAX_STATE_ALERTS
    entries = state['alerts']
    pending_fps = {
        str(item.get('fingerprint') or '') for item in state.get('pending') or []
    }
    for fingerprint, entry in list(entries.items()):
        if entry.get('status') != 'resolved' or fingerprint in pending_fps:
            continue
        stamp = entry.get('resolved_notified_at')
        if stamp is None:
            stamp = entry.get('resolved_at')
        if stamp is None:
            stamp = entry.get('first_seen') or 0.0
        try:
            age = now - float(stamp)
        except (TypeError, ValueError):
            age = retention
        if age >= retention:
            entries.pop(fingerprint, None)
    if len(entries) > cap:
        def drop_order(item: tuple[str, dict[str, Any]]) -> tuple[int, int, float]:
            fingerprint, entry = item
            pending = 1 if fingerprint in pending_fps else 0
            resolved = 0 if entry.get('status') == 'resolved' else 1
            stamp = entry.get('resolved_at')
            if stamp is None:
                stamp = entry.get('resolved_notified_at')
            if stamp is None:
                stamp = entry.get('last_notified')
            if stamp is None:
                stamp = entry.get('first_seen') or 0.0
            return (pending, resolved, float(stamp or 0.0))

        for fingerprint, _entry in sorted(entries.items(), key=drop_order)[: len(entries) - cap]:
            entries.pop(fingerprint, None)
    return state


def _has_pending(state: dict[str, Any], kind: str, fingerprint: str) -> bool:
    return any(
        item.get('kind') == kind and item.get('fingerprint') == fingerprint
        for item in state.get('pending') or []
    )


def _add_pending(
    state: dict[str, Any],
    kind: str,
    fingerprint: str,
    alert: dict[str, Any],
    *,
    first_seen: float,
    created_at: float,
) -> None:
    if _has_pending(state, kind, fingerprint):
        return
    state['pending'].append({
        'kind': kind,
        'fingerprint': fingerprint,
        'alert': copy.deepcopy(alert),
        'first_seen': first_seen,
        'created_at': created_at,
    })


def process_poll(
    state: dict[str, Any],
    alerts: list[dict[str, Any]],
    now: float,
    *,
    repeat_seconds: float = DEFAULT_REPEAT_SECONDS,
    resolve_confirmations: int = RESOLVE_CONFIRMATIONS,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """处理一次**成功**轮询，返回 (新状态, 当前待发送通知列表)。"""
    state = _copy_state(state)
    now = float(now)
    try:
        repeat_seconds = float(repeat_seconds)
    except (TypeError, ValueError):
        repeat_seconds = float(DEFAULT_REPEAT_SECONDS)
    if not math.isfinite(repeat_seconds) or repeat_seconds < 1.0:
        repeat_seconds = float(DEFAULT_REPEAT_SECONDS)
    try:
        confirmations = max(1, int(resolve_confirmations))
    except (TypeError, ValueError):
        confirmations = RESOLVE_CONFIRMATIONS

    active: dict[str, dict[str, Any]] = {}
    for item in alerts or []:
        alert = _coerce_alert(item)
        if alert is not None:
            active[alert['fingerprint']] = alert

    entries = state['alerts']
    ordered = sorted(active.values(), key=lambda a: (str(a.get('alertname') or ''), a['fingerprint']))
    for alert in ordered:
        fingerprint = alert['fingerprint']
        entry = entries.get(fingerprint)
        if entry is None or entry.get('status') != 'firing':
            # 新告警，或恢复后再次 firing：清掉同一 fingerprint 的旧待发通知并重新通知。
            state['pending'] = [
                item for item in state['pending'] if item.get('fingerprint') != fingerprint
            ]
            entry = {
                'status': 'firing',
                'alert': alert,
                'first_seen': now,
                'last_notified': None,
                'missing_polls': 0,
                'resolved_at': None,
                'resolved_notified_at': None,
            }
            entries[fingerprint] = entry
            _add_pending(
                state, 'firing', fingerprint, alert,
                first_seen=now, created_at=now,
            )
            continue

        entry['alert'] = alert
        entry['missing_polls'] = 0
        last_notified = entry.get('last_notified')
        if last_notified is None:
            if not _has_pending(state, 'firing', fingerprint) and not _has_pending(state, 'repeat', fingerprint):
                _add_pending(
                    state, 'firing', fingerprint, alert,
                    first_seen=float(entry.get('first_seen') or now), created_at=now,
                )
        elif now - float(last_notified) >= repeat_seconds:
            if not _has_pending(state, 'firing', fingerprint) and not _has_pending(state, 'repeat', fingerprint):
                _add_pending(
                    state, 'repeat', fingerprint, alert,
                    first_seen=float(entry.get('first_seen') or now), created_at=now,
                )

    for fingerprint in sorted(entries):
        entry = entries[fingerprint]
        if entry.get('status') != 'firing' or fingerprint in active:
            continue
        entry['missing_polls'] = int(entry.get('missing_polls') or 0) + 1
        if entry['missing_polls'] >= confirmations:
            entry['status'] = 'resolved'
            entry['resolved_at'] = now
            alert = entry.get('alert') if isinstance(entry.get('alert'), dict) else {}
            _add_pending(
                state, 'resolved', fingerprint, alert,
                first_seen=float(entry.get('first_seen') or now), created_at=now,
            )

    state = prune_state(state, now)
    notifications = [copy.deepcopy(item) for item in state['pending']]
    return state, notifications


def handle_poll_error(state: dict[str, Any]) -> dict[str, Any]:
    """轮询失败：不推进恢复计数；已有 pending 通知保留待重试。"""
    state = _copy_state(state)
    for entry in state['alerts'].values():
        if entry.get('status') == 'firing':
            entry['missing_polls'] = 0
    return state


def pending_notifications(state: dict[str, Any]) -> list[dict[str, Any]]:
    state = _copy_state(state)
    return [copy.deepcopy(item) for item in state['pending']]


def mark_notification_sent(
    state: dict[str, Any],
    notification: dict[str, Any],
    sent_at: float | None = None,
) -> dict[str, Any]:
    """发送成功后调用：出队，并更新最后通知时间/恢复通知时间。"""
    state = _copy_state(state)
    if not isinstance(notification, dict):
        return state
    kind = str(notification.get('kind') or '')
    fingerprint = str(notification.get('fingerprint') or '')
    match_index = None
    for index, item in enumerate(state['pending']):
        if item.get('kind') == kind and item.get('fingerprint') == fingerprint:
            match_index = index
            break
    if match_index is None:
        return state
    state['pending'].pop(match_index)
    sent = _number(sent_at)
    if sent is None:
        sent = _number(notification.get('created_at'), 0.0) or 0.0
    entry = state['alerts'].get(fingerprint)
    if entry is not None:
        if kind in ('firing', 'repeat'):
            entry['last_notified'] = sent
        elif kind == 'resolved':
            entry['resolved_notified_at'] = sent
    return state
