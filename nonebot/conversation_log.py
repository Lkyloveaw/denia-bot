"""Read-only conversation history for the dashboard.

The dashboard runs outside the bot process, so it only ever opens the bot's
SQLite database with ``mode=ro``.  Missing, empty or corrupt databases degrade
to an ``available: false`` payload instead of raising.

数据库路径优先按 ``SQLALCHEMY_DATABASE_URL``（仅 ``sqlite:///``）解析，否则使用
``nonebot/data/db.sqlite3``；URL 本身不会出现在任何响应里。``muicebot_msg`` 没有
Bot 账号列，因此 ``account`` 参数只在表结构确实带账号列时过滤，否则返回
``account_filter.available = false`` 并说明原因。``assistant_events`` 存在独立的
助手数据库，跨库归属不可靠，所以这里不做插件/助手归属推断。
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import log_viewer
import private_env

DEFAULT_PATH = Path(__file__).resolve().parent / 'data' / 'db.sqlite3'
PACKAGE_ROOT = Path(__file__).resolve().parent
MAX_LIMIT = 200
ATTRIBUTION_REASON = 'attribution_not_recorded'
ACCOUNT_UNAVAILABLE_REASON = 'account_not_recorded'
ATTRIBUTION_MESSAGE = (
    'muicebot_msg 没有插件归属列，assistant_events 位于独立的 assistant.sqlite3；'
    '跨库无法可靠关联，因此这里不推断插件或助手归属。'
)

_TABLE = 'muicebot_msg'
_REQUIRED_COLUMNS = frozenset({'id', 'time', 'userid', 'groupid', 'message', 'respond', 'profile'})
_PRIVATE_GROUP = '-1'
_PROFILE_SQL = (
    f'SELECT DISTINCT profile FROM {_TABLE} '
    "WHERE profile IS NOT NULL AND profile <> '' ORDER BY profile"
)
_DB_TIME_FORMAT = '%Y.%m.%d %H:%M:%S'
_EPOCH = re.compile(r'^[+-]?\d+(?:\.\d+)?$')
_ACCOUNT_COLUMNS = ('account', 'bot_id', 'bot')


def resolve_database_path() -> Path:
    """按 ``SQLALCHEMY_DATABASE_URL``（sqlite）解析只读数据库路径。

    只接受 sqlite URL；非 sqlite、内存库或空配置都回退到默认路径，且绝不把
    URL 内容返回给调用方。
    """
    try:
        url = private_env.get_private('SQLALCHEMY_DATABASE_URL').strip()
    except Exception:
        return DEFAULT_PATH
    if not url or not url.lower().startswith('sqlite'):
        return DEFAULT_PATH
    text = url.split('?', 1)[0].split('#', 1)[0]
    scheme, separator, rest = text.partition('://')
    dialect = scheme.lower()
    if not separator or (dialect != 'sqlite' and not dialect.startswith('sqlite+')):
        return DEFAULT_PATH
    raw = unquote(rest).strip()
    # SQLAlchemy: sqlite:///<relative>（一个前导斜杠）与 sqlite:////<abs>（两个）。
    if raw.startswith('//'):
        raw = raw[1:]
    elif raw.startswith('/'):
        raw = raw[1:]
    if not raw or raw == ':memory:':
        return DEFAULT_PATH
    path = Path(raw)
    if not path.is_absolute():
        path = PACKAGE_ROOT / path
    return path


def _target(path) -> Path:
    return resolve_database_path() if path is None else Path(path)


def _db_time(value: Any, label: str) -> str | None:
    """把 epoch 秒或 ISO-8601 转成 ``muicebot_msg.time`` 的本地文本格式。"""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    moment = None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            moment = datetime.fromtimestamp(float(value))
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError(f'{label}时间超出范围') from exc
    else:
        text = str(value).strip()
        if _EPOCH.match(text):
            try:
                moment = datetime.fromtimestamp(float(text))
            except (OverflowError, OSError, ValueError) as exc:
                raise ValueError(f'{label}时间超出范围') from exc
        else:
            if text.endswith(('Z', 'z')):
                text = text[:-1] + '+00:00'
            try:
                moment = datetime.fromisoformat(text)
            except ValueError as exc:
                try:
                    moment = datetime.strptime(text, _DB_TIME_FORMAT)
                except ValueError:
                    raise ValueError(
                        f'{label}时间格式无效，请使用 ISO-8601、epoch 秒或 YYYY.MM.DD hh:mm:ss'
                    ) from exc
            if moment.tzinfo is not None:
                moment = moment.astimezone().replace(tzinfo=None)
    return moment.strftime(_DB_TIME_FORMAT)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True, timeout=2)


def _profiles(con: sqlite3.Connection) -> list[str]:
    return [str(row[0]) for row in con.execute(_PROFILE_SQL)]


def _probe(path: Path) -> tuple[str | None, list[str], set[str]]:
    """Return ``(reason, profiles, columns)``; ``reason`` is None when usable."""
    if not path.is_file():
        return 'db_unavailable', [], set()
    try:
        con = _connect(path)
    except sqlite3.Error:
        return 'db_unavailable', [], set()
    try:
        table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_TABLE,)
        ).fetchone()
        if table is None:
            return 'schema_mismatch', [], set()
        columns = {str(row[1]) for row in con.execute(f'PRAGMA table_info({_TABLE})')}
        if not _REQUIRED_COLUMNS <= columns:
            return 'schema_mismatch', [], columns
        return None, _profiles(con), columns
    except sqlite3.Error:
        return 'db_unavailable', [], set()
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
    target = _target(path)
    reason, profiles, _columns = _probe(target)
    return {'available': reason is None, 'reason': reason, 'profiles': profiles}


def query(
    *,
    path=None,
    limit: int = 50,
    before=None,
    profile=None,
    scope=None,
    keyword=None,
    since=None,
    until=None,
    account=None,
) -> dict:
    """Read one page of conversation history ordered by ``time DESC, id DESC``.

    ``since``/``until`` 接受 epoch 秒或 ISO-8601；非法输入抛 ``ValueError``（面板
    映射为 400）。``account`` 只在表结构带账号列时过滤，否则返回明确的不可用原因。
    """
    if scope not in (None, 'group', 'private'):
        raise ValueError('会话范围无效')
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, MAX_LIMIT))

    since_db = _db_time(since, '起始')
    until_db = _db_time(until, '结束')
    if since_db and until_db and since_db > until_db:
        raise ValueError('起始时间不能晚于结束时间')

    target = _target(path)
    reason, profiles, columns = _probe(target)
    result = {
        'available': reason is None,
        'reason': reason,
        'items': [],
        'next_before': None,
        'profiles': profiles,
        'limit': limit,
        'attribution': {
            'available': False,
            'reason': ATTRIBUTION_REASON,
            'message': ATTRIBUTION_MESSAGE,
        },
    }
    if reason is not None:
        return result

    clauses: list[str] = []
    values: list[Any] = []
    if since_db:
        clauses.append('time >= ?')
        values.append(since_db)
    if until_db:
        clauses.append('time <= ?')
        values.append(until_db)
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
    if account is not None and str(account).strip():
        column = next((name for name in _ACCOUNT_COLUMNS if name in columns), None)
        if column is None:
            result['account_filter'] = {
                'requested': str(account).strip(),
                'available': False,
                'reason': ACCOUNT_UNAVAILABLE_REASON,
                'message': '沟通数据库没有 Bot 账号列，无法按账号筛选；结果未做归属推断。',
            }
        else:
            clauses.append(f'{column} = ?')
            values.append(str(account).strip())
            result['account_filter'] = {
                'requested': str(account).strip(),
                'available': True,
                'reason': None,
                'column': column,
            }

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
