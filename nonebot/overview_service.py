"""Read-only aggregation for the dashboard overview.

The dashboard process must not import NoneBot or write bot state.  This module
only reads the same files the bot already owns, and returns a sectioned payload
where every zone can fail independently.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import app_version
import subscription_service

ROOT = Path(__file__).resolve().parent
CACHE_SECONDS = 5
SUBSCRIPTIONS_WINDOW_SECONDS = 24 * 60 * 60
ALERTS_WINDOW_SECONDS = 24 * 60 * 60
_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def _error(code: str) -> dict[str, Any]:
    return {'ok': False, 'error': code}


def _number(value: Any) -> float | None:
    return round(float(value), 1) if isinstance(value, (int, float)) else None


def _percent(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, dict):
        for key in ('percent', 'used_percent', 'usage'):
            if key in value:
                return _number(value[key])
    return None


def _today_messages(root: Path, today: str) -> tuple[int | None, int | None]:
    database = root / 'data' / 'db.sqlite3'
    if not database.is_file():
        raise FileNotFoundError('db_unavailable')
    uri = f'file:{database.as_posix()}?mode=ro'
    con = sqlite3.connect(uri, uri=True, timeout=2)
    try:
        row = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(CASE WHEN respond <> '' THEN 1 ELSE 0 END), 0) "
            'FROM muicebot_msg WHERE time LIKE ?',
            (f'{today}%',),
        ).fetchone()
    except sqlite3.Error as exc:
        raise ValueError('db_unavailable') from exc
    finally:
        con.close()
    if not row:
        return 0, 0
    return int(row[0]), int(row[1])


def _today_tokens(root: Path) -> int | None:
    ledger = root / 'data' / 'token-usage.json'
    if not ledger.is_file():
        return None
    from token_logic import TokenLedger

    summary = TokenLedger(ledger).summary(days=1)
    totals = summary.get('totals') if isinstance(summary, dict) else None
    today = totals.get('today') if isinstance(totals, dict) else None
    return int(today) if isinstance(today, (int, float)) else None


def _assistant_counts(root: Path) -> tuple[int, int]:
    """Read queued/running task counts straight from the assistant database.

    The dashboard must not import ``assistant.store``: that module creates and
    migrates the schema on open.  A missing or broken database raises, and the
    caller reports ``tasks_unavailable`` instead of fabricating zero tasks.
    """
    database = root / 'data' / 'assistant.sqlite3'
    if not database.is_file():
        raise FileNotFoundError('tasks_unavailable')
    try:
        con = sqlite3.connect(f'file:{database.as_posix()}?mode=ro', uri=True, timeout=2)
    except sqlite3.Error as exc:
        raise ValueError('tasks_unavailable') from exc
    try:
        rows = con.execute(
            "SELECT status, COUNT(*) FROM assistant_tasks "
            "WHERE status IN ('queued', 'running') GROUP BY status"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ValueError('tasks_unavailable') from exc
    finally:
        con.close()
    counts = {str(status): int(total) for status, total in rows}
    return counts.get('queued', 0), counts.get('running', 0)


def _due_timestamp(value: Any) -> float | None:
    """Parse an ISO-8601 ``next_due`` into an absolute epoch timestamp.

    Subscription sources normalise timestamps to ISO with an explicit offset
    (weather uses ``+08:00``); naive values are treated as UTC, matching the
    subscription service's own normalisation.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(('Z', 'z')):
        text = text[:-1] + '+00:00'
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        return moment.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _subscriptions_due(root: Path, now: float) -> tuple[int | None, str | None]:
    """Count enabled subscriptions due in ``(now, now + 24h]``.

    ``next_due`` values are absolute timestamps; the source offset decides the
    displayed wall clock (weather is Beijing time).  Only enabled items with a
    parseable future timestamp count, so rows that merely record a failure are
    never treated as due.  Returns ``(count, error_code)``; ``None`` means the
    whole source is unavailable.
    """
    try:
        view = subscription_service.snapshot(data_dir=root / 'data', now=now)
    except Exception:  # noqa: BLE001 - one bad snapshot must not break the overview
        return None, 'subscriptions_unavailable'
    if not isinstance(view, dict):
        return None, 'subscriptions_unavailable'
    raw_items = view.get('items')
    if not isinstance(raw_items, list):
        return None, 'subscriptions_unavailable'
    raw_errors = view.get('errors')
    items = [item for item in raw_items if isinstance(item, dict)]
    errors = raw_errors if isinstance(raw_errors, list) else []
    if errors and len(errors) >= len(subscription_service.KINDS) and not items:
        return None, 'subscriptions_unavailable'

    edge = float(now) + SUBSCRIPTIONS_WINDOW_SECONDS
    due = 0
    for item in items:
        if item.get('enabled') is not True:
            continue
        when = _due_timestamp(item.get('next_due'))
        if when is not None and float(now) < when <= edge:
            due += 1
    return due, ('subscriptions_partial' if errors else None)


def _alerts_last_day(root: Path, now: float) -> int:
    """Count distinct ``(kind, title)`` alert rows from the last 24 hours.

    Recovery rows are not alerts and are excluded.  Repeats of the same kind
    and title collapse to one alert, so a flapping resource does not inflate
    the count.  A missing or broken database raises; an existing empty table is
    a healthy zero.
    """
    database = root / 'data' / 'statuscard.sqlite3'
    if not database.is_file():
        raise FileNotFoundError('alerts_unavailable')
    try:
        con = sqlite3.connect(f'file:{database.as_posix()}?mode=ro', uri=True, timeout=2)
    except sqlite3.Error as exc:
        raise ValueError('alerts_unavailable') from exc
    try:
        rows = con.execute(
            'SELECT kind, title FROM events WHERE ts >= ?',
            (float(now) - ALERTS_WINDOW_SECONDS,),
        ).fetchall()
    except sqlite3.Error as exc:
        raise ValueError('alerts_unavailable') from exc
    finally:
        con.close()

    seen: set[tuple[str, str]] = set()
    for kind, title in rows:
        name = kind.strip() if isinstance(kind, str) else ''
        label = title.strip() if isinstance(title, str) else ''
        if not name or name == 'recovery' or not label:
            continue
        seen.add((name, label))
    return len(seen)


def _recent_events(root: Path, limit: int = 8) -> list[dict[str, Any]]:
    """Read the status card's event log without touching message content.

    The status store is optional: if the status plugin never ran, the overview
    simply has no recent actions.  Rows are already limited to operational
    events (alerts, recoveries, report runs), never chat messages.
    """
    database = root / 'data' / 'statuscard.sqlite3'
    if not database.is_file():
        return []
    try:
        con = sqlite3.connect(f'file:{database.as_posix()}?mode=ro', uri=True, timeout=2)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            'SELECT ts, kind, title, detail, resolved_ts FROM events '
            'ORDER BY ts DESC, id DESC LIMIT ?',
            (limit,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    recent: list[dict[str, Any]] = []
    for ts, kind, title, detail, resolved_ts in rows:
        if not isinstance(ts, (int, float)) or not isinstance(title, str) or not title.strip():
            continue
        text = detail.strip() if isinstance(detail, str) else ''
        if resolved_ts:
            text = f'{text} · 已恢复' if text else '已恢复'
        recent.append(
            {
                'at': int(ts),
                'kind': kind.strip() if isinstance(kind, str) and kind.strip() else 'status',
                'title': title.strip()[:200],
                'detail': text[:300],
                'href': '#/status',
            }
        )
    return recent


def _file_snapshot(root: Path, now: float) -> dict[str, Any]:
    key = (str(root.resolve()), int(now // CACHE_SECONDS))
    cached = _CACHE.get(key)
    if cached is not None:
        return cached

    errors: list[str] = []
    today = time.strftime('%Y.%m.%d', time.localtime(now))
    messages: int | None = None
    replies: int | None = None
    tokens: int | None = None
    tasks_pending: int | None = None
    tasks_running: int | None = None
    subscriptions_due: int | None = None
    alerts: int | None = None
    try:
        messages, replies = _today_messages(root, today)
    except (FileNotFoundError, ValueError):
        errors.append('db_unavailable')
    try:
        tokens = _today_tokens(root)
        if tokens is None:
            errors.append('token_unavailable')
    except (OSError, ValueError, TypeError):
        tokens = None
        errors.append('token_unavailable')
    try:
        tasks_pending, tasks_running = _assistant_counts(root)
    except (FileNotFoundError, ValueError):
        errors.append('tasks_unavailable')
    try:
        subscriptions_due, subscription_error = _subscriptions_due(root, now)
        if subscription_error:
            errors.append(subscription_error)
    except (OSError, ValueError, TypeError):
        subscriptions_due = None
        errors.append('subscriptions_unavailable')
    try:
        alerts = _alerts_last_day(root, now)
    except (FileNotFoundError, ValueError):
        errors.append('alerts_unavailable')

    payload = {
        'today': {
            'ok': messages is not None,
            'error': None if messages is not None else 'db_unavailable',
            'messages': messages,
            'replies': replies,
            'tokens': tokens,
            'tasks_pending': tasks_pending,
            'tasks_running': tasks_running,
            'subscriptions_due': subscriptions_due,
            'alerts': alerts,
        },
        'recent': _recent_events(root),
        'errors': errors,
    }
    _CACHE.clear()
    _CACHE[key] = payload
    return payload


def _bot_view(bot: dict[str, Any] | None, now: float) -> dict[str, Any]:
    if not isinstance(bot, dict):
        return _error('monitor_unavailable')
    started = bot.get('started_at')
    uptime = round(now - started, 0) if isinstance(started, (int, float)) else None
    return {
        'ok': True,
        'connected': bool(bot.get('connected')),
        'pid': bot.get('pid') if isinstance(bot.get('pid'), int) else None,
        'uptime': uptime,
        'version': app_version.VERSION,
        'started_at': started if isinstance(started, (int, float)) else None,
    }


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _llm_view(llm: dict[str, Any] | None) -> dict[str, Any] | None:
    """Normalise ``LLMQuality.summary()``; ``None`` means no usable samples.

    ``ok`` is the number of successful calls (matching the status page), not a
    boolean.  A blank summary (``total == 0``) is reported as ``None`` so the
    panel shows ``暂无样本`` instead of a fabricated zero latency.
    """
    if not isinstance(llm, dict):
        return None
    total = _count(llm.get('total'))
    if total is None or total <= 0:
        return None
    ok = _count(llm.get('ok')) or 0
    fail = _count(llm.get('fail'))
    if fail is None:
        fail = max(0, total - ok)
    p95 = _number(llm.get('p95_ms')) if ok > 0 else None
    average = _number(llm.get('avg_ms')) if ok > 0 else None
    return {'ok': ok, 'total': total, 'fail': fail, 'p95_ms': p95, 'avg_ms': average}


def _rate_view(rate: dict[str, Any] | None) -> dict[str, Any] | None:
    """Normalise ``status_logic.message_rate()``; ``None`` means not sampled."""
    if not isinstance(rate, dict):
        return None
    total = _number(rate.get('total_per_min'))
    if total is None:
        return None
    return {
        'total_per_min': total,
        'recv_per_min': _number(rate.get('recv_per_min')),
        'sent_per_min': _number(rate.get('sent_per_min')),
        'window_seconds': _number(rate.get('window_seconds')),
        'samples': _count(rate.get('samples')),
    }


def _server_view(
    server: dict[str, Any] | None,
    llm: dict[str, Any] | None = None,
    rate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Server section; live sampling and status-store metrics fail independently.

    If live metrics are unavailable but the status store still yields LLM or
    message-rate data, the section stays ``ok`` and only the live fields are
    ``None``.  ``status_disabled`` is still listed in the top-level errors so
    the source failure is visible without hiding the readable metrics.
    """
    live = isinstance(server, dict) and bool(server)
    llm_view = _llm_view(llm)
    rate_view = _rate_view(rate)
    if not live and llm_view is None and rate_view is None:
        return {**_error('status_disabled'), 'llm': None, 'rate': None}
    source = server if live else {}
    cpu = source.get('cpu') if isinstance(source.get('cpu'), dict) else {}
    memory = source.get('memory') if isinstance(source.get('memory'), dict) else {}
    disks = source.get('disks') if isinstance(source.get('disks'), list) else []
    disk = disks[0] if disks and isinstance(disks[0], dict) else {}
    return {
        'ok': True,
        'enabled': live,
        'error': None if live else 'status_disabled',
        'cpu': _percent(cpu),
        'memory': _percent(memory),
        'disk': _percent(disk),
        'load': source.get('load') if isinstance(source.get('load'), str) else None,
        'uptime': source.get('uptime') if isinstance(source.get('uptime'), (int, float)) else None,
        'temp': _number(cpu.get('temp')),
        'llm': llm_view,
        'rate': rate_view,
    }


def snapshot(
    *,
    root: Path = ROOT,
    now: float | None = None,
    bot: dict[str, Any] | None = None,
    server: dict[str, Any] | None = None,
    llm: dict[str, Any] | None = None,
    rate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    moment = time.time() if now is None else now
    files = _file_snapshot(root, moment)
    bot_view = _bot_view(bot, moment)
    server_view = _server_view(server, llm, rate)
    errors = list(files['errors'])
    if not bot_view['ok']:
        errors.append('monitor_unavailable')
    server_error = server_view.get('error')
    if server_error:
        errors.append(str(server_error))
    return {
        'generated_at': int(moment),
        'cache_ttl': CACHE_SECONDS,
        'bot': bot_view,
        'today': files['today'],
        'recent': files['recent'],
        'server': server_view,
        'errors': sorted(set(errors)),
    }
