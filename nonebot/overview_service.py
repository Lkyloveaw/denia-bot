"""Read-only aggregation for the dashboard overview.

The dashboard process must not import NoneBot or write bot state.  This module
only reads the same files the bot already owns, and returns a sectioned payload
where every zone can fail independently.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import app_version
ROOT = Path(__file__).resolve().parent
CACHE_SECONDS = 5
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

    payload = {
        'today': {
            'ok': messages is not None,
            'error': None if messages is not None else 'db_unavailable',
            'messages': messages,
            'replies': replies,
            'tokens': tokens,
            'tasks_pending': None,
            'tasks_running': None,
            'subscriptions_due': None,
            'alerts': None,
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


def _server_view(server: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(server, dict) or not server:
        return _error('status_disabled')
    cpu = server.get('cpu') if isinstance(server.get('cpu'), dict) else {}
    memory = server.get('memory') if isinstance(server.get('memory'), dict) else {}
    disks = server.get('disks') if isinstance(server.get('disks'), list) else []
    disk = disks[0] if disks and isinstance(disks[0], dict) else {}
    return {
        'ok': True,
        'enabled': True,
        'cpu': _percent(cpu),
        'memory': _percent(memory),
        'disk': _percent(disk),
        'load': server.get('load') if isinstance(server.get('load'), str) else None,
        'uptime': server.get('uptime') if isinstance(server.get('uptime'), (int, float)) else None,
        'temp': _number(cpu.get('temp')),
    }


def snapshot(
    *,
    root: Path = ROOT,
    now: float | None = None,
    bot: dict[str, Any] | None = None,
    server: dict[str, Any] | None = None,
) -> dict[str, Any]:
    moment = time.time() if now is None else now
    files = _file_snapshot(root, moment)
    bot_view = _bot_view(bot, moment)
    server_view = _server_view(server)
    errors = list(files['errors'])
    if not bot_view['ok']:
        errors.append('monitor_unavailable')
    if not server_view['ok']:
        errors.append(str(server_view.get('error') or 'status_unavailable'))
    return {
        'generated_at': int(moment),
        'cache_ttl': CACHE_SECONDS,
        'bot': bot_view,
        'today': files['today'],
        'recent': files['recent'],
        'server': server_view,
        'errors': sorted(set(errors)),
    }
