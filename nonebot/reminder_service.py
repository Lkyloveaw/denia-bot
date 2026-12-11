"""持久化提醒：一次性/每日/每周，按用户时区与安静时段投递。

设计要点：

- SQLite 单文件 ``data/reminders.sqlite3``，WAL，``PRAGMA user_version`` 记录 schema。
- 每个操作一条短连接；写操作显式 ``BEGIN IMMEDIATE``。
- 到期领取用 ``BEGIN IMMEDIATE`` 内的条件 UPDATE，两个进程同时领取也只有
  一个能成功；``claimed_at`` 同时是租约，进程崩溃后超时可被重新领取。
- 安静时段内不发送：领取前把到期时间挪到下一个允许时刻，仍保持 pending。
- 发送失败记录 ``attempts``/``last_error``，最多 3 次后退回 failed；重试有
  延迟，避免每 30 秒一次的调度器刷屏。
- 修改/取消默认只能由所有者操作；面板显式传 ``admin=True`` 才能管理全部。

本模块不 import nonebot，聊天插件和 FastAPI 面板共用它。
"""
from __future__ import annotations

import math
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DATA_DIR = Path(__file__).resolve().parent / 'data'
DEFAULT_PATH = DATA_DIR / 'reminders.sqlite3'
SCHEMA_VERSION = 1

DEFAULT_TIMEZONE = 'Asia/Shanghai'
TIMEZONES_HINT = '时区须为 IANA 名称，例如 Asia/Shanghai、UTC'
MAX_TEXT = 500
MAX_ATTEMPTS = 3
RETRY_SECONDS = 300.0
CLAIM_LEASE = 120.0
MAX_CLAIM = 200
MAX_LIST = 200
MAX_EPOCH = 32_503_680_000.0  # 3000-01-01 UTC；再远 Windows 的时间格式化会失败

STATUSES = ('pending', 'done', 'cancelled', 'failed')
REPEATS = ('none', 'daily', 'weekly')

_OWNER = re.compile(r'[1-9][0-9]{0,19}')
_SCOPE = re.compile(r'(private|group):([1-9][0-9]{0,19})')
_CLOCK = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
_NUMERIC = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?')

_UNSET = object()


class ReminderError(ValueError):
    """用户可见的提醒错误（校验、状态冲突等）。"""


class ReminderNotFound(ReminderError):
    """提醒不存在。"""


class ReminderDenied(ReminderError):
    """提醒不属于当前用户。"""


# ---------------------------------------------------------------------------
# validation helpers


def _now(value: Any) -> float:
    if value is None:
        return time.time()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReminderError('时间戳无效')
    try:
        moment = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ReminderError('时间戳无效') from None
    if not math.isfinite(moment) or moment <= 0:
        raise ReminderError('时间戳无效')
    return moment


def _owner(value: Any) -> str:
    if isinstance(value, bool):
        raise ReminderError('提醒所有者须为有效账号')
    if isinstance(value, int):
        if value <= 0:
            raise ReminderError('提醒所有者须为有效账号')
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ReminderError('提醒所有者须为有效账号')
    if not _OWNER.fullmatch(text):
        raise ReminderError('提醒所有者须为有效账号')
    return text


def _scope(value: Any) -> str:
    if not isinstance(value, str):
        raise ReminderError('提醒范围须为 private:号码 或 group:号码')
    text = value.strip()
    if not _SCOPE.fullmatch(text):
        raise ReminderError('提醒范围须为 private:号码 或 group:号码')
    return text


def _reminder_id(value: Any) -> int:
    if isinstance(value, bool):
        raise ReminderError('提醒编号无效')
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise ReminderError('提醒编号无效')
    if number <= 0 or number > 2**63 - 1:
        raise ReminderError('提醒编号无效')
    return number


def _timezone(value: Any) -> ZoneInfo:
    if value is None:
        value = DEFAULT_TIMEZONE
    if not isinstance(value, str):
        raise ReminderError(TIMEZONES_HINT)
    key = value.strip()
    if (
        not key
        or len(key) > 64
        or key.startswith(('/', '\\'))
        or '\\' in key
        or '..' in key
        or '\x00' in key
    ):
        raise ReminderError(TIMEZONES_HINT)
    try:
        return ZoneInfo(key)
    except (ValueError, KeyError):
        raise ReminderError(TIMEZONES_HINT) from None


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise ReminderError('提醒内容须为文本')
    cleaned = value.strip()
    if not cleaned:
        raise ReminderError('提醒内容不能为空')
    if len(cleaned) > MAX_TEXT:
        raise ReminderError(f'提醒内容最多 {MAX_TEXT} 字')
    if any((ord(char) < 32 and char not in '\n\t') or ord(char) == 127 for char in cleaned):
        raise ReminderError('提醒内容包含无效字符')
    return cleaned


def _quiet_time(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ReminderError('安静时段须为 HH:MM')
    text = value.strip()
    if not _CLOCK.fullmatch(text):
        raise ReminderError('安静时段须为 HH:MM')
    return text


def _quiet_pair(start: Any, end: Any) -> tuple[str | None, str | None]:
    start = _quiet_time(start)
    end = _quiet_time(end)
    if (start is None) != (end is None):
        raise ReminderError('安静时段需同时设置开始和结束')
    if start is not None and start == end:
        return None, None
    return start, end


def _repeat(value: Any) -> str:
    if value is None:
        return 'none'
    if not isinstance(value, str) or value.strip() not in REPEATS:
        raise ReminderError('重复方式须为 none、daily 或 weekly')
    return value.strip()


def _status(value: Any) -> str:
    if not isinstance(value, str) or value.strip() not in STATUSES:
        raise ReminderError('提醒状态须为 pending、done、cancelled 或 failed')
    return value.strip()


def _due_at(value: Any, zone: ZoneInfo, *, now: float) -> float:
    if isinstance(value, bool) or value is None:
        raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳')
    moment: float
    if isinstance(value, (int, float)):
        try:
            moment = float(value)
        except OverflowError:
            raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳') from None
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳')
        if _NUMERIC.fullmatch(raw):
            try:
                moment = float(raw)
            except (ValueError, OverflowError):
                raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳') from None
        else:
            normalized = raw[:-1] + '+00:00' if raw.endswith(('Z', 'z')) else raw
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                raise ReminderError('提醒时间格式无效，请使用 ISO-8601 或时间戳') from None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=zone)
            try:
                moment = parsed.timestamp()
            except (OverflowError, OSError, ValueError):
                raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳') from None
    else:
        raise ReminderError('提醒时间无效，请使用 ISO-8601 或时间戳')
    if not math.isfinite(moment) or moment > MAX_EPOCH:
        raise ReminderError('提醒时间无效或太远，最晚到 3000 年')
    if moment <= now:
        raise ReminderError('提醒时间必须在未来')
    return float(moment)


def _clock_minutes(value: str) -> int:
    hour, minute = (int(part) for part in value.split(':'))
    return hour * 60 + minute


def _in_quiet(due_at: float, zone: ZoneInfo, start: str, end: str) -> bool:
    if start == end:
        return False
    local = datetime.fromtimestamp(due_at, zone)
    minutes = local.hour * 60 + local.minute
    begin = _clock_minutes(start)
    finish = _clock_minutes(end)
    if begin < finish:
        return begin <= minutes < finish
    return minutes >= begin or minutes < finish


def _next_allowed(due_at: float, zone: ZoneInfo, start: str, end: str) -> float:
    """第一个不早于 due 的、处于允许时段内的时刻。"""
    local = datetime.fromtimestamp(due_at, zone)
    minutes = local.hour * 60 + local.minute
    begin = _clock_minutes(start)
    finish = _clock_minutes(end)
    day = local.date()
    if begin < finish:
        candidate = datetime.combine(day, datetime.min.time(), tzinfo=zone).replace(
            hour=finish // 60, minute=finish % 60)
    elif minutes >= begin:
        next_day = day + timedelta(days=1)
        candidate = datetime.combine(next_day, datetime.min.time(), tzinfo=zone).replace(
            hour=finish // 60, minute=finish % 60)
    else:
        candidate = datetime.combine(day, datetime.min.time(), tzinfo=zone).replace(
            hour=finish // 60, minute=finish % 60)
    moment = candidate.timestamp()
    if moment <= due_at:
        # Same-day window edge (or a DST fold): the next allowed moment is a day out.
        moment = (candidate + timedelta(days=1)).timestamp()
    return float(moment)


def _next_repeat(due_at: float, repeat: str, zone: ZoneInfo, now: float) -> float:
    days = 1 if repeat == 'daily' else 7
    if repeat == 'none':
        return due_at
    candidate = datetime.fromtimestamp(due_at, zone)
    for _ in range(10_000):
        candidate = candidate + timedelta(days=days)
        moment = candidate.timestamp()
        if moment > now:
            return float(moment)
    return float(due_at + days * 86400)


def _error_text(value: Any) -> str:
    text = ' '.join(str(value or '').split())
    return text[:300] or '发送失败'


def _public(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data.pop('claimed_at', None)
    data.pop('anchor_at', None)
    due = float(data['due_at'])
    data['due_at'] = due
    try:
        data['due_at_iso'] = datetime.fromtimestamp(due, timezone.utc).isoformat()
    except (OSError, OverflowError, ValueError):
        data['due_at_iso'] = ''
    data['attempts'] = int(data['attempts'])
    data['owner_id'] = str(data['owner_id'])
    data['text'] = str(data['text'])
    data['timezone'] = str(data['timezone'])
    data['quiet_start'] = data['quiet_start'] or None
    data['quiet_end'] = data['quiet_end'] or None
    return data


_DDL = (
    'CREATE TABLE reminders ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'owner_id TEXT NOT NULL,'
    'scope TEXT NOT NULL,'
    'text TEXT NOT NULL,'
    'due_at REAL NOT NULL,'
    'anchor_at REAL NOT NULL,'
    'timezone TEXT NOT NULL,'
    'quiet_start TEXT,'
    'quiet_end TEXT,'
    'repeat TEXT NOT NULL,'
    'status TEXT NOT NULL,'
    'created_at REAL NOT NULL,'
    'updated_at REAL NOT NULL,'
    'last_error TEXT NOT NULL DEFAULT \'\','
    'attempts INTEGER NOT NULL DEFAULT 0,'
    'claimed_at REAL,'
    "CHECK(status IN ('pending','done','cancelled','failed')),"
    "CHECK(repeat IN ('none','daily','weekly'))"
    ')',
    'CREATE INDEX reminders_due ON reminders(status, due_at)',
    'CREATE INDEX reminders_owner ON reminders(owner_id, scope, status)',
)


class ReminderService:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH

    # -- connections ------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=5000')
            db.execute('PRAGMA journal_mode=WAL').fetchone()
            db.execute('PRAGMA synchronous=NORMAL')
            self._ensure_schema(db)
        except Exception:
            db.close()
            raise
        return db

    @staticmethod
    def _ensure_schema(db: sqlite3.Connection) -> None:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version != 0:
            raise ReminderError(f'不支持的schema_version: {version}')
        db.execute('BEGIN IMMEDIATE')
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                for statement in _DDL:
                    db.execute(statement)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            elif version != SCHEMA_VERSION:
                raise ReminderError(f'不支持的schema_version: {version}')
            db.execute('COMMIT')
        except Exception:
            try:
                db.execute('ROLLBACK')
            except sqlite3.Error:
                pass
            raise

    @contextmanager
    def _session(self, *, write: bool = False):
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

    # -- CRUD -------------------------------------------------------------
    def create(
        self,
        *,
        owner_id: Any,
        scope: Any,
        text: Any,
        due_at: Any,
        timezone: Any = DEFAULT_TIMEZONE,
        quiet_start: Any = None,
        quiet_end: Any = None,
        repeat: Any = 'none',
        now: Any = None,
    ) -> dict[str, Any]:
        moment = _now(now)
        owner = _owner(owner_id)
        target = _scope(scope)
        body = _text(text)
        zone = _timezone(timezone)
        due = _due_at(due_at, zone, now=moment)
        quiet_start, quiet_end = _quiet_pair(quiet_start, quiet_end)
        repeat = _repeat(repeat)
        with self._session(write=True) as db:
            cursor = db.execute(
                'INSERT INTO reminders('
                'owner_id,scope,text,due_at,anchor_at,timezone,quiet_start,quiet_end,'
                'repeat,status,created_at,updated_at,last_error,attempts) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    owner, target, body, due, due, zone.key, quiet_start,
                    quiet_end, repeat, 'pending', moment, moment, '', 0,
                ),
            )
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (cursor.lastrowid,)
            ).fetchone()
        return _public(row)

    def list(
        self,
        *,
        owner_id: Any = None,
        scope: Any = None,
        status: Any = None,
        admin: bool = False,
        limit: int = MAX_LIST,
    ) -> list[dict[str, Any]]:
        owner = None if owner_id is None else _owner(owner_id)
        target = None if scope is None else _scope(scope)
        wanted = None if status is None else _status(status)
        if not admin and owner is None:
            raise ReminderDenied('缺少提醒所有者')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ReminderError('列表数量须在 1 到 500 之间')
        clauses: list[str] = []
        params: list[Any] = []
        if owner is not None:
            clauses.append('owner_id=?')
            params.append(owner)
        if target is not None:
            clauses.append('scope=?')
            params.append(target)
        if wanted is not None:
            clauses.append('status=?')
            params.append(wanted)
        sql = 'SELECT * FROM reminders'
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += " ORDER BY (status='pending') DESC, due_at ASC, id ASC LIMIT ?"
        params.append(limit)
        with self._session() as db:
            rows = db.execute(sql, params).fetchall()
        return [_public(row) for row in rows]

    def get(self, reminder_id: Any) -> dict[str, Any]:
        number = _reminder_id(reminder_id)
        with self._session() as db:
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
        if row is None:
            raise ReminderNotFound('提醒不存在')
        return _public(row)

    def edit(
        self,
        reminder_id: Any,
        *,
        owner_id: Any = None,
        admin: bool = False,
        text: Any = _UNSET,
        due_at: Any = _UNSET,
        timezone: Any = _UNSET,
        quiet_start: Any = _UNSET,
        quiet_end: Any = _UNSET,
        repeat: Any = _UNSET,
        now: Any = None,
    ) -> dict[str, Any]:
        number = _reminder_id(reminder_id)
        moment = _now(now)
        with self._session(write=True) as db:
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
            if row is None:
                raise ReminderNotFound('提醒不存在')
            if not admin:
                if owner_id is None:
                    raise ReminderDenied('只能修改自己的提醒')
                if row['owner_id'] != _owner(owner_id):
                    raise ReminderDenied('只能修改自己的提醒')
            if row['status'] != 'pending':
                raise ReminderError('已结束的提醒不能修改')

            new_text = row['text'] if text is _UNSET else _text(text)
            zone = _timezone(row['timezone'] if timezone is _UNSET else timezone)
            new_due = (
                float(row['due_at'])
                if due_at is _UNSET
                else _due_at(due_at, zone, now=moment)
            )
            if quiet_start is _UNSET and quiet_end is _UNSET:
                new_quiet_start = row['quiet_start'] or None
                new_quiet_end = row['quiet_end'] or None
            else:
                start = row['quiet_start'] if quiet_start is _UNSET else quiet_start
                end = row['quiet_end'] if quiet_end is _UNSET else quiet_end
                new_quiet_start, new_quiet_end = _quiet_pair(start, end)
            new_repeat = row['repeat'] if repeat is _UNSET else _repeat(repeat)
            new_anchor = new_due if due_at is not _UNSET else float(row['anchor_at'])

            cursor = db.execute(
                'UPDATE reminders SET text=?,due_at=?,anchor_at=?,timezone=?,'
                'quiet_start=?,quiet_end=?,repeat=?,updated_at=? '
                'WHERE id=? AND status=?',
                (
                    new_text, new_due, new_anchor, zone.key, new_quiet_start,
                    new_quiet_end, new_repeat, moment, number, 'pending',
                ),
            )
            if cursor.rowcount != 1:
                raise ReminderError('提醒状态已变化，请刷新后重试')
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
        return _public(row)

    def cancel(
        self,
        reminder_id: Any,
        *,
        owner_id: Any = None,
        admin: bool = False,
        now: Any = None,
    ) -> dict[str, Any]:
        number = _reminder_id(reminder_id)
        moment = _now(now)
        with self._session(write=True) as db:
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
            if row is None:
                raise ReminderNotFound('提醒不存在')
            if not admin:
                if owner_id is None:
                    raise ReminderDenied('只能取消自己的提醒')
                if row['owner_id'] != _owner(owner_id):
                    raise ReminderDenied('只能取消自己的提醒')
            if row['status'] == 'cancelled':
                return _public(row)
            if row['status'] != 'pending':
                raise ReminderError('提醒已结束，无法取消')
            db.execute(
                'UPDATE reminders SET status=?,claimed_at=NULL,updated_at=? '
                'WHERE id=? AND status=?',
                ('cancelled', moment, number, 'pending'),
            )
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
        return _public(row)

    # -- delivery lifecycle ----------------------------------------------
    @staticmethod
    def _defer_quiet(db: sqlite3.Connection, now: float) -> int:
        rows = db.execute(
            'SELECT * FROM reminders WHERE status=? AND due_at<=?',
            ('pending', now),
        ).fetchall()
        changed = 0
        for row in rows:
            start = row['quiet_start']
            end = row['quiet_end']
            if not start or not end:
                continue
            try:
                zone = ZoneInfo(row['timezone'])
            except (ValueError, KeyError):
                continue
            if not _in_quiet(float(row['due_at']), zone, start, end):
                continue
            next_due = _next_allowed(float(row['due_at']), zone, start, end)
            if next_due <= float(row['due_at']):
                continue
            db.execute(
                'UPDATE reminders SET due_at=?,updated_at=? WHERE id=? AND status=?',
                (next_due, now, row['id'], 'pending'),
            )
            changed += 1
        return changed

    def reschedule_after_quiet(self, now: Any = None) -> int:
        """把当前处于安静时段的到期提醒移到下一个允许时刻，返回移动条数。"""
        moment = _now(now)
        with self._session(write=True) as db:
            return self._defer_quiet(db, moment)

    def claim_due(self, now: Any = None, *, lease: Any = CLAIM_LEASE) -> list[dict[str, Any]]:
        moment = _now(now)
        if isinstance(lease, bool) or not isinstance(lease, (int, float)):
            raise ReminderError('领取租约无效')
        lease = float(lease)
        if not math.isfinite(lease) or lease <= 0:
            raise ReminderError('领取租约无效')
        claimed: list[dict[str, Any]] = []
        with self._session(write=True) as db:
            self._defer_quiet(db, moment)
            rows = db.execute(
                'SELECT * FROM reminders WHERE status=? AND due_at<=? '
                'AND (claimed_at IS NULL OR claimed_at<=?) '
                'ORDER BY due_at ASC, id ASC LIMIT ?',
                ('pending', moment, moment - lease, MAX_CLAIM),
            ).fetchall()
            for row in rows:
                cursor = db.execute(
                    'UPDATE reminders SET claimed_at=?,updated_at=? WHERE id=? '
                    'AND status=? AND due_at<=? '
                    'AND (claimed_at IS NULL OR claimed_at<=?)',
                    (moment, moment, row['id'], 'pending', moment, moment - lease),
                )
                if cursor.rowcount != 1:
                    continue
                data = dict(row)
                data['claimed_at'] = moment
                data['updated_at'] = moment
                claimed.append(_public(data))
        return claimed

    def mark_done(self, reminder_id: Any, *, now: Any = None) -> dict[str, Any]:
        number = _reminder_id(reminder_id)
        moment = _now(now)
        with self._session(write=True) as db:
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
            if row is None:
                raise ReminderNotFound('提醒不存在')
            if row['status'] == 'done':
                return _public(row)
            if row['status'] != 'pending':
                raise ReminderError('提醒已结束')
            if row['repeat'] == 'none':
                db.execute(
                    'UPDATE reminders SET status=?,claimed_at=NULL,updated_at=?,'
                    'last_error=?,attempts=? WHERE id=?',
                    ('done', moment, '', int(row['attempts']), number),
                )
            else:
                zone = _timezone(row['timezone'])
                next_due = _next_repeat(
                    float(row['anchor_at']), row['repeat'], zone, moment)
                db.execute(
                    'UPDATE reminders SET due_at=?,anchor_at=?,status=?,'
                    'claimed_at=NULL,updated_at=?,last_error=?,attempts=0 '
                    'WHERE id=?',
                    (next_due, next_due, 'pending', moment, '', number),
                )
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
        return _public(row)

    def mark_failed(
        self,
        reminder_id: Any,
        error: Any,
        *,
        now: Any = None,
        max_attempts: Any = MAX_ATTEMPTS,
    ) -> dict[str, Any]:
        number = _reminder_id(reminder_id)
        moment = _now(now)
        if (
            isinstance(max_attempts, bool)
            or not isinstance(max_attempts, int)
            or not 1 <= max_attempts <= 10
        ):
            raise ReminderError('重试次数须在 1 到 10 之间')
        detail = _error_text(error)
        with self._session(write=True) as db:
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
            if row is None:
                raise ReminderNotFound('提醒不存在')
            if row['status'] != 'pending':
                raise ReminderError('提醒已结束')
            attempts = int(row['attempts']) + 1
            if attempts >= max_attempts:
                db.execute(
                    'UPDATE reminders SET attempts=?,last_error=?,status=?,'
                    'claimed_at=NULL,updated_at=? WHERE id=?',
                    (attempts, detail, 'failed', moment, number),
                )
            else:
                retry_at = moment + RETRY_SECONDS * attempts
                db.execute(
                    'UPDATE reminders SET attempts=?,last_error=?,due_at=?,'
                    'claimed_at=NULL,updated_at=? WHERE id=?',
                    (attempts, detail, retry_at, moment, number),
                )
            row = db.execute(
                'SELECT * FROM reminders WHERE id=?', (number,)
            ).fetchone()
        return _public(row)

