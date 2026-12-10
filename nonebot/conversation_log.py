"""Read-only conversation history for the dashboard.

The dashboard runs outside the bot process, so it only ever opens the bot's
SQLite database with ``mode=ro``.  Missing, empty or corrupt databases degrade
to an ``available: false`` payload instead of raising.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import log_viewer

DEFAULT_PATH = Path(__file__).resolve().parent / 'data' / 'db.sqlite3'
MAX_LIMIT = 200

_TABLE = 'muicebot_msg'
_REQUIRED_COLUMNS = frozenset({'id', 'time', 'userid', 'groupid', 'message', 'respond', 'profile'})
_PRIVATE_GROUP = '-1'
_PROFILE_SQL = (
    f'SELECT DISTINCT profile FROM {_TABLE} '
    "WHERE profile IS NOT NULL AND profile <> '' ORDER BY profile"
)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True, timeout=2)


def _profiles(con: sqlite3.Connection) -> list[str]:
    return [str(row[0]) for row in con.execute(_PROFILE_SQL)]


def _probe(path: Path) -> tuple[str | None, list[str]]:
    """Return ``(reason, profiles)``; ``reason`` is None for a usable database."""
    if not path.is_file():
        return 'db_unavailable', []
    try:
        con = _connect(path)
    except sqlite3.Error:
        return 'db_unavailable', []
    try:
        table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_TABLE,)
        ).fetchone()
        if table is None:
            return 'schema_mismatch', []
        columns = {str(row[1]) for row in con.execute(f'PRAGMA table_info({_TABLE})')}
        if not _REQUIRED_COLUMNS <= columns:
            return 'schema_mismatch', []
        return None, _profiles(con)
    except sqlite3.Error:
        return 'db_unavailable', []
    finally:
        con.close()


def _text(value: Any) -> str:
    return '' if value is None else str(value)


def _escape_like(value: str) -> str:
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _item(row: tuple[Any, ...]) -> dict:
    groupid = _text(row[3])
    try:
        item_id = int(row[0])
    except (TypeError, ValueError):
        item_id = 0
    return {
        'id': item_id,
        'time': _text(row[1]),
        'userid': _text(row[2]),
        'groupid': groupid,
        'message': log_viewer.mask_secrets(_text(row[4])),
        'respond': log_viewer.mask_secrets(_text(row[5])),
        'profile': _text(row[6]),
        'scope': 'private' if groupid == _PRIVATE_GROUP else 'group',
    }


def available(path=None) -> dict:
    """Describe whether the conversation database can be queried."""
    target = DEFAULT_PATH if path is None else Path(path)
    reason, profiles = _probe(target)
    return {'available': reason is None, 'reason': reason, 'profiles': profiles}


def query(
    *,
    path=None,
    limit: int = 50,
    before=None,
    profile=None,
    scope=None,
    keyword=None,
) -> dict:
    """Read one page of conversation history ordered by ``time DESC, id DESC``."""
    if scope not in (None, 'group', 'private'):
        raise ValueError('会话范围无效')
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, MAX_LIMIT))

    target = DEFAULT_PATH if path is None else Path(path)
    reason, profiles = _probe(target)
    result = {
        'available': reason is None,
        'reason': reason,
        'items': [],
        'next_before': None,
        'profiles': profiles,
        'limit': limit,
    }
    if reason is not None:
        return result

    clauses: list[str] = []
    values: list[Any] = []
    if before is not None:
        text = str(before).strip()
        if '|' in text:
            time_part, id_part = text.rsplit('|', 1)
            try:
                cursor_id = int(id_part)
            except (TypeError, ValueError):
                cursor_id = None
            if time_part and cursor_id is not None:
                clauses.append('(time < ? OR (time = ? AND id < ?))')
                values.extend((time_part, time_part, cursor_id))
        else:
            try:
                cursor = int(text)
            except (TypeError, ValueError):
                cursor = None
            if cursor is not None:
                clauses.append('id < ?')
                values.append(cursor)
    if profile:
        clauses.append('profile = ?')
        values.append(str(profile))
    if scope == 'group':
        clauses.append('groupid <> ?')
        values.append(_PRIVATE_GROUP)
    elif scope == 'private':
        clauses.append('groupid = ?')
        values.append(_PRIVATE_GROUP)
    if keyword:
        pattern = f'%{_escape_like(str(keyword))}%'
        clauses.append("(message LIKE ? ESCAPE '\\' OR respond LIKE ? ESCAPE '\\')")
        values.extend((pattern, pattern))

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    sql = (
        'SELECT id, time, userid, groupid, message, respond, profile '
        f'FROM {_TABLE}{where} ORDER BY time DESC, id DESC LIMIT ?'
    )
    try:
        con = _connect(target)
    except sqlite3.Error:
        result['available'] = False
        result['reason'] = 'db_unavailable'
        return result
    try:
        rows = con.execute(sql, [*values, limit]).fetchall()
    except sqlite3.Error:
        result['available'] = False
        result['reason'] = 'db_unavailable'
        return result
    finally:
        con.close()

    items = [_item(row) for row in rows]
    result['items'] = items
    if len(items) == limit:
        result['next_before'] = f"{items[-1]['time']}|{items[-1]['id']}"
    return result
