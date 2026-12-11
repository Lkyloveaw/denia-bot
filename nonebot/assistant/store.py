"""SQLite persistence for assistant tasks, events, warmup settings and sends.

The dashboard and the bot may both open this database, so every connection uses
WAL, a busy timeout and short explicit transactions.  A task leaves ``queued``
through a conditional update inside ``BEGIN IMMEDIATE``: two workers can race
for it, but only one transition succeeds.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[1] / 'data' / 'assistant.sqlite3'
SCHEMA_VERSION = 3
STATUSES = ('queued', 'running', 'done', 'failed', 'cancelled')
TERMINAL = frozenset(('done', 'failed', 'cancelled'))
DEFAULT_WARMUP = {
    'enabled': False,
    'groups': [],
    'private': False,
    'quiet_start': '23:00',
    'quiet_end': '08:00',
    'daily_cap': 30,
    'probability': 0.0,
}
_GROUP_ID = re.compile(r'^[0-9]{1,20}$')
_CLOCK = re.compile(r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$')
_TASK_COLUMNS = (
    'id,created_at,updated_at,status,tool,prompt,args,result,error,actor,attachments'
)
_EVENT_LIMIT = 1000
_ATTACHMENT_FIELDS = (('name', 120), ('kind', 32), ('url', 2000))
_ATTACHMENTS_DDL = (
    "ALTER TABLE assistant_tasks ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'"
)
_CREATED_INDEX_DDL = (
    'CREATE INDEX IF NOT EXISTS idx_assistant_tasks_created '
    'ON assistant_tasks(created_at)'
)

_WARMUP_SEND_DDL = (
    """
    CREATE TABLE IF NOT EXISTS assistant_warmup_sends (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        day TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('group','private')),
        target TEXT NOT NULL,
        ok INTEGER NOT NULL,
        error TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_assistant_warmup_sends_day
        ON assistant_warmup_sends(day, kind, target)
    """,
)

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS assistant_tasks (
        id TEXT PRIMARY KEY,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued','running','done','failed','cancelled')),
        tool TEXT NOT NULL,
        prompt TEXT NOT NULL DEFAULT '',
        args TEXT NOT NULL DEFAULT '{}',
        result TEXT,
        error TEXT NOT NULL DEFAULT '',
        actor TEXT NOT NULL DEFAULT '',
        attachments TEXT NOT NULL DEFAULT '[]'
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_assistant_tasks_status_created
        ON assistant_tasks(status, created_at, id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_assistant_tasks_created
        ON assistant_tasks(created_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES assistant_tasks(id) ON DELETE CASCADE,
        at REAL NOT NULL,
        stage TEXT NOT NULL,
        tool TEXT NOT NULL,
        ok INTEGER NOT NULL,
        error TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        duration REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_assistant_events_task
        ON assistant_events(task_id, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_warmup (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        data TEXT NOT NULL
    )
    """,
    *_WARMUP_SEND_DDL,
)


class TaskNotFound(LookupError):
    """The requested task id does not exist."""


class TaskConflict(RuntimeError):
    """The task already reached a terminal state."""


class StoreUnavailable(RuntimeError):
    """The database exists but uses an unsupported schema."""


def validate_warmup(value) -> dict:
    """Validate and normalise a complete warmup configuration."""
    if not isinstance(value, dict):
        raise ValueError('暖场配置须为对象')
    unknown = set(value) - set(DEFAULT_WARMUP)
    if unknown:
        raise ValueError('暖场配置包含未知字段')
    config = {**DEFAULT_WARMUP, **value}
    for key in ('enabled', 'private'):
        if type(config[key]) is not bool:
            raise ValueError(f'{key} 必须为布尔值')
    groups = config['groups']
    if not isinstance(groups, list) or len(groups) > 100:
        raise ValueError('groups 须为最多 100 项的群号列表')
    clean_groups = []
    for item in groups:
        if not isinstance(item, str) or not _GROUP_ID.fullmatch(item) or not any(char != '0' for char in item):
            raise ValueError('groups 包含无效群号')
        if item not in clean_groups:
            clean_groups.append(item)
    config['groups'] = clean_groups
    for key in ('quiet_start', 'quiet_end'):
        if not isinstance(config[key], str) or not _CLOCK.fullmatch(config[key]):
            raise ValueError(f'{key} 须为 HH:MM')
    cap = config['daily_cap']
    if type(cap) is not int or not 1 <= cap <= 500:
        raise ValueError('daily_cap 须为 1 到 500 的整数')
    probability = config['probability']
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        raise ValueError('probability 须为 0 到 1 的数字')
    if not 0 <= probability <= 1:
        raise ValueError('probability 须在 0 到 1 之间')
    config['probability'] = float(probability)
    return config


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _loads(raw, fallback, context=''):
    if raw is None:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError) as error:
        where = f' ({context})' if context else ''
        logger.warning('assistant stored JSON is corrupt%s: %s', where, error)
        return fallback


def _attachment_url(url: str) -> bool:
    if not url or any(char <= ' ' or char == '\\' for char in url):
        return False
    if url.startswith('/api/'):
        return True
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ('http', 'https') and bool(parts.netloc)


def validate_attachments(value) -> list[dict]:
    """Validate attachment references; raise ``ValueError`` with a usable reason."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError('附件须为数组')
    cleaned = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise ValueError(f'附件 {index} 须为对象')
        entry = {}
        for key, limit in _ATTACHMENT_FIELDS:
            raw = item.get(key)
            if not isinstance(raw, str):
                raise ValueError(f'附件 {index} 缺少有效的 {key}')
            text = raw.strip()
            if not text:
                raise ValueError(f'附件 {index} 的 {key} 不能为空')
            if len(text) > limit:
                raise ValueError(f'附件 {index} 的 {key} 过长（最多 {limit} 字符）')
            entry[key] = text
        if not _attachment_url(entry['url']):
            raise ValueError(f'附件 {index} 的链接须为 http(s) 或 /api/ 地址')
        cleaned.append(entry)
    return cleaned


def _stored_attachments(raw, task_id='') -> list[dict]:
    context = f'task {task_id} attachments' if task_id else 'task attachments'
    value = _loads(raw, [], context)
    if not isinstance(value, list):
        logger.warning('assistant stored attachments are not a list (%s)', context)
        return []
    try:
        return validate_attachments(value)
    except ValueError as error:
        logger.warning('assistant stored attachments are invalid (%s): %s', context, error)
        return []


def _task(row) -> dict:
    return {
        'id': row['id'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'status': row['status'],
        'tool': row['tool'],
        'prompt': row['prompt'],
        'args': _loads(row['args'], {}, f"task {row['id']} args"),
        'result': _loads(row['result'], None, f"task {row['id']} result"),
        'error': row['error'],
        'actor': row['actor'],
        'attachments': _stored_attachments(row['attachments'], row['id']),
    }


def _event(row) -> dict:
    return {
        'id': row['id'],
        'task_id': row['task_id'],
        'at': row['at'],
        'stage': row['stage'],
        'tool': row['tool'],
        'ok': bool(row['ok']),
        'error': row['error'],
        'detail': row['detail'],
        'duration': row['duration'],
    }


def _positive_int(value, message: str) -> int:
    if isinstance(value, bool):
        raise ValueError(message)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(message) from None
    if number < 0:
        raise ValueError(message)
    return number


class Store:
    """One short-lived connection per operation; safe across workers and threads."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=5000')
            db.execute('PRAGMA journal_mode=WAL').fetchone()
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA foreign_keys=ON')
            self._ensure_schema(db)
        except Exception:
            db.close()
            raise
        return db

    @staticmethod
    def _add_attachments_column(db: sqlite3.Connection) -> None:
        columns = {
            row['name'] for row in db.execute('PRAGMA table_info(assistant_tasks)')
        }
        if 'attachments' not in columns:
            db.execute(_ATTACHMENTS_DDL)

    @classmethod
    def _ensure_schema(cls, db: sqlite3.Connection) -> None:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version not in (0, 1, 2):
            raise StoreUnavailable(f'不支持的schema_version: {version}')
        db.execute('BEGIN IMMEDIATE')
        try:
            # Another process may have initialised the file while we waited.
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                for statement in _DDL:
                    db.execute(statement)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            elif version in (1, 2):
                if version == 1:
                    for statement in _WARMUP_SEND_DDL:
                        db.execute(statement)
                cls._add_attachments_column(db)
                db.execute(_CREATED_INDEX_DDL)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            elif version != SCHEMA_VERSION:
                raise StoreUnavailable(f'不支持的schema_version: {version}')
            db.execute('COMMIT')
        except Exception:
            try:
                db.execute('ROLLBACK')
            except sqlite3.Error:
                pass
            raise

    @contextmanager
    def _session(self, *, write=False):
        db = self._connect()
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            if write:
                db.execute('COMMIT')
        except Exception:
            if write:
                try:
                    db.execute('ROLLBACK')
                except sqlite3.Error:
                    pass
            raise
        finally:
            db.close()

    @staticmethod
    def _insert_event(db, task_id, at, stage, tool, ok, error='', detail='', duration=0.0) -> None:
        db.execute(
            'INSERT INTO assistant_events(task_id,at,stage,tool,ok,error,detail,duration) '
            'VALUES(?,?,?,?,?,?,?,?)',
            (task_id, at, stage, tool, 1 if ok else 0, error, detail, duration),
        )

    def create_task(self, *, task_id, tool, args, prompt, actor) -> dict:
        now = time.time()
        with self._session(write=True) as db:
            db.execute(
                'INSERT INTO assistant_tasks(' + _TASK_COLUMNS + ') '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (
                    task_id, now, now, 'queued', tool, prompt, _json(args),
                    None, '', actor, '[]',
                ),
            )
            self._insert_event(db, task_id, now, 'queued', tool, True)
            row = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
        return _task(row)

    def list_tasks(self, limit=50, status='') -> list[dict]:
        if isinstance(limit, bool):
            raise ValueError('limit 须为整数')
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise ValueError('limit 须为整数') from None
        if not 1 <= limit <= 200:
            raise ValueError('limit 须在 1 到 200 之间')
        if status is None:
            status = ''
        if status not in ('', *STATUSES):
            raise ValueError('未知任务状态')
        sql = f'SELECT {_TASK_COLUMNS} FROM assistant_tasks'
        params = ()
        if status:
            sql += ' WHERE status=?'
            params = (status,)
        sql += ' ORDER BY created_at DESC, rowid DESC LIMIT ?'
        with self._session() as db:
            rows = db.execute(sql, (*params, limit)).fetchall()
        return [_task(row) for row in rows]

    def get_task(self, task_id: str) -> dict | None:
        with self._session() as db:
            row = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
        return _task(row) if row is not None else None

    def claim_next(self) -> dict | None:
        """Atomically move the oldest queued task to ``running``."""
        with self._session(write=True) as db:
            row = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks '
                "WHERE status='queued' ORDER BY created_at, rowid LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            now = time.time()
            changed = db.execute(
                "UPDATE assistant_tasks SET status='running', updated_at=? "
                "WHERE id=? AND status='queued'",
                (now, row['id']),
            ).rowcount
            if changed != 1:
                return None
            self._insert_event(db, row['id'], now, 'running', row['tool'], True)
            current = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (row['id'],)
            ).fetchone()
        return _task(current)

    def finish_task(
        self, task_id: str, status: str, *, result=None, attachments=None,
        error='', duration=0.0,
    ) -> dict:
        if status not in ('done', 'failed'):
            raise ValueError('任务只能以 done 或 failed 结束')
        attachments = validate_attachments(attachments)
        now = time.time()
        with self._session(write=True) as db:
            row = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
            if row is None:
                raise TaskNotFound(task_id)
            if row['status'] != 'running':
                # A concurrent cancel wins; keep the terminal/cancelled state.
                return _task(row)
            changed = db.execute(
                'UPDATE assistant_tasks SET status=?, updated_at=?, result=?, '
                "attachments=?, error=? WHERE id=? AND status='running'",
                (
                    status, now, None if result is None else _json(result),
                    _json(attachments), error, task_id,
                ),
            ).rowcount
            if not changed:
                current = db.execute(
                    f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
                ).fetchone()
                return _task(current)
            self._insert_event(
                db, task_id, now, status, row['tool'], status == 'done', error, '', duration
            )
            current = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
        return _task(current)

    def cancel_task(self, task_id: str) -> dict:
        now = time.time()
        with self._session(write=True) as db:
            row = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
            if row is None:
                raise TaskNotFound(task_id)
            if row['status'] in TERMINAL:
                raise TaskConflict('任务已结束')
            changed = db.execute(
                "UPDATE assistant_tasks SET status='cancelled', updated_at=? "
                "WHERE id=? AND status IN ('queued','running')",
                (now, task_id),
            ).rowcount
            if not changed:
                current = db.execute(
                    f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
                ).fetchone()
                return _task(current)
            self._insert_event(db, task_id, now, 'cancelled', row['tool'], True)
            current = db.execute(
                f'SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE id=?', (task_id,)
            ).fetchone()
        return _task(current)

    def recover_running(self) -> int:
        """Fail tasks left running by a previous process; never invents success."""
        if not self.path.exists():
            return 0
        now = time.time()
        recovered = 0
        with self._session(write=True) as db:
            rows = db.execute(
                f"SELECT {_TASK_COLUMNS} FROM assistant_tasks WHERE status='running'"
            ).fetchall()
            for row in rows:
                changed = db.execute(
                    "UPDATE assistant_tasks SET status='failed', updated_at=?, error=? "
                    "WHERE id=? AND status='running'",
                    (now, '进程中断，任务未完成', row['id']),
                ).rowcount
                if changed:
                    self._insert_event(
                        db, row['id'], now, 'failed', row['tool'], False,
                        '进程中断，任务未完成', '', 0.0,
                    )
                    recovered += 1
        return recovered

    def counts(self) -> dict:
        with self._session() as db:
            rows = db.execute(
                'SELECT status, COUNT(*) AS total FROM assistant_tasks GROUP BY status'
            ).fetchall()
        totals = {status: 0 for status in STATUSES}
        for row in rows:
            if row['status'] in totals:
                totals[row['status']] = row['total']
        return totals

    def count_status(self, status: str) -> int:
        if status not in STATUSES:
            raise ValueError('未知任务状态')
        with self._session() as db:
            row = db.execute(
                'SELECT COUNT(*) FROM assistant_tasks WHERE status=?', (status,)
            ).fetchone()
        return int(row[0])

    def count_created_since(self, ts) -> int:
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            raise ValueError('时间起点须为数字')
        with self._session() as db:
            row = db.execute(
                'SELECT COUNT(*) FROM assistant_tasks WHERE created_at>=?', (float(ts),)
            ).fetchone()
        return int(row[0])

    def events(self, task_id=None, since=0) -> list[dict]:
        if task_id is not None and not isinstance(task_id, str):
            raise ValueError('task_id 须为字符串')
        since = _positive_int(since, 'since 须为非负整数')
        clauses = []
        params = []
        if task_id:
            clauses.append('task_id=?')
            params.append(task_id)
        if since:
            clauses.append('id>?')
            params.append(since)
        sql = 'SELECT id,task_id,at,stage,tool,ok,error,detail,duration FROM assistant_events'
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY id LIMIT ?'
        with self._session() as db:
            rows = db.execute(sql, (*params, _EVENT_LIMIT)).fetchall()
        return [_event(row) for row in rows]

    def warmup(self) -> dict:
        with self._session() as db:
            row = db.execute('SELECT data FROM assistant_warmup WHERE id=1').fetchone()
        if row is None:
            return validate_warmup({})
        try:
            return validate_warmup(json.loads(row['data']))
        except (TypeError, ValueError) as error:
            logger.warning('assistant warmup config is invalid; using defaults: %s', error)
            return validate_warmup({})

    def save_warmup(self, config) -> dict:
        config = validate_warmup(config)
        with self._session(write=True) as db:
            db.execute(
                'INSERT INTO assistant_warmup(id,data) VALUES(1,?) '
                'ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                (_json(config),),
            )
        return config

    def warmup_sent_today(self, day: str) -> int:
        with self._session() as db:
            row = db.execute(
                'SELECT COUNT(*) FROM assistant_warmup_sends WHERE day=? AND ok=1', (day,)
            ).fetchone()
        return int(row[0])

    def warmup_attempted_targets(self, day: str) -> set[tuple[str, str]]:
        with self._session() as db:
            rows = db.execute(
                'SELECT kind, target FROM assistant_warmup_sends WHERE day=?', (day,)
            ).fetchall()
        return {(row['kind'], row['target']) for row in rows}

    def record_warmup_send(
        self, *, day: str, target: str, kind: str, ok: bool, error: str = ''
    ) -> None:
        if kind not in ('group', 'private'):
            raise ValueError('kind 须为 group 或 private')
        if not isinstance(day, str) or not day:
            raise ValueError('day 须为非空字符串')
        if not isinstance(target, str) or not target:
            raise ValueError('target 须为非空字符串')
        error = '' if error is None else str(error)[:500]
        with self._session(write=True) as db:
            db.execute(
                'INSERT INTO assistant_warmup_sends(at,day,kind,target,ok,error) '
                'VALUES(?,?,?,?,?,?)',
                (time.time(), day, kind, target, 1 if ok else 0, error),
            )
