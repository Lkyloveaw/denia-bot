"""Course/schedule storage, ICS/XLSX/PDF import and reminder claims.

All state lives in ``nonebot/data/schedule.sqlite3`` and every public value is
returned as a plain dictionary with local-time ISO labels; no filesystem path
is ever exposed.  Imports are strict and bounded, run fully in memory and never
touch the network.  Recurring ICS events are expanded deterministically and
bounded per series (at most 500 instances and 366 days after DTSTART);
unsupported recurrence shapes are skipped with explicit warnings instead of
being mis-imported as a single event.  Text-based PDFs are parsed line by line
under hard page/text caps; scanned or image-only PDFs fail explicitly instead
of producing fabricated events.  Reminder claims are transactional so two
workers can never send the same reminder twice.
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import secrets
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

try:  # 可选依赖：XLSX 导入
    import openpyxl as _openpyxl
except Exception:  # 可选依赖缺失或加载失败时降级
    _openpyxl = None

try:  # 可选依赖：PDF 文本导入
    import pypdf as _pypdf
except Exception:  # 可选依赖缺失或加载失败时降级
    _pypdf = None

DEFAULT_ROOT = Path(__file__).resolve().parent
DEFAULT_TIMEZONE = 'Asia/Shanghai'
try:
    DEFAULT_TZ = ZoneInfo(DEFAULT_TIMEZONE)
except Exception:  # Windows 缺少 tzdata 时仍可按固定偏移工作
    DEFAULT_TZ = timezone(timedelta(hours=8))

SCHEMA_VERSION = 1
MAX_EVENTS = 2000
MAX_IMPORT_EVENTS = 500
MAX_RECURRENCE_OCCURRENCES = 500
MAX_RECURRENCE_HORIZON_DAYS = 366
MAX_ICS_BYTES = 1_000_000
MAX_XLSX_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_BYTES = MAX_XLSX_BYTES
MAX_XLSX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_XLSX_ROWS = 500
MAX_XLSX_COLUMNS = 10
MAX_PDF_PAGES = 20
MAX_PDF_TEXT = 1_000_000
MAX_TITLE = 120
MAX_LOCATION = 120
MAX_SOURCE_ID = 200
MAX_OWNER = 40
MAX_REMIND_MINUTES = 7 * 24 * 60
MAX_EVENT_SPAN_DAYS = 366
REMINDER_CLAIM_TTL = 300
MIN_TIMESTAMP = 946684800      # 2000-01-01T00:00:00Z
MAX_TIMESTAMP = 4102444800     # 2100-01-01T00:00:00Z

WEEKDAY_LABELS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

_ID_RE = re.compile(r'^[a-f0-9]{16}$')
_SCOPE_RE = re.compile(r'^(panel|group:[1-9][0-9]{0,19}|private:[1-9][0-9]{0,19})$')
_CONTROL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_ESC_RE = re.compile(r'\\([\\;,nN])')
_PDF_DATE_RE = re.compile(r'\d{4}[-/]\d{2}[-/]\d{2}')
_PDF_TIME_RE = re.compile(r'\d{2}:\d{2}')
_PDF_LINE_RE = re.compile(
    r'^(?P<date>\d{4}[-/]\d{2}[-/]\d{2})\s+'
    r'(?P<start>\d{2}:\d{2})\s+'
    r'(?P<end>\d{2}:\d{2})\s+'
    r'(?P<rest>.+)$'
)

_HEADER_ALIASES = {
    'date': {'日期', 'date'},
    'start': {'开始', '开始时间', 'start'},
    'end': {'结束', '结束时间', 'end'},
    'title': {'标题', '课程', 'title'},
    'location': {'地点', '教室', 'location'},
    'remind': {'提醒', '提醒分钟', 'remind', 'remind_minutes'},
}
_REQUIRED_HEADERS = ('date', 'start', 'end', 'title')

_DDL = (
    'CREATE TABLE events ('
    'id TEXT PRIMARY KEY, scope TEXT NOT NULL, owner TEXT NOT NULL, '
    'title TEXT NOT NULL, start_ts REAL NOT NULL, end_ts REAL NOT NULL, '
    'location TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL, '
    'remind_minutes INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)',
    "CREATE UNIQUE INDEX events_source ON events(source, source_id) WHERE source_id <> ''",
    'CREATE INDEX events_start ON events(start_ts)',
    'CREATE TABLE reminders ('
    'event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE, '
    'fire_at REAL NOT NULL, claimed_at REAL, sent_at REAL)',
)


class ScheduleError(ValueError):
    """Base validation error carrying the HTTP status the panel should use."""

    status = 400


class ScheduleNotFound(ScheduleError):
    status = 404


class ScheduleTooLarge(ScheduleError):
    status = 413


class ScheduleUnsupported(ScheduleError):
    status = 415


class ScheduleUnavailable(ScheduleError):
    status = 503


class ScheduleImportError(ScheduleError):
    """Malformed or unsupported import content."""


def size_label(value: int) -> str:
    if value >= 1024 * 1024:
        return f'{value / (1024 * 1024):.0f} MB'
    if value >= 1024:
        return f'{value / 1024:.0f} KB'
    return f'{value} 字节'


def format_availability():
    """Return supported import formats plus an explicit reason when disabled."""
    xlsx_available = _openpyxl is not None
    pdf_available = _pypdf is not None
    return [
        {'format': 'manual', 'label': '手动录入', 'available': True, 'reason': None},
        {
            'format': 'ics',
            'label': 'iCalendar（.ics，支持重复日程）',
            'available': True,
            'reason': None,
        },
        {
            'format': 'xlsx',
            'label': 'Excel（.xlsx）',
            'available': xlsx_available,
            'reason': None if xlsx_available else '未安装 openpyxl，无法导入 Excel 文件',
        },
        {
            'format': 'pdf',
            'label': 'PDF（.pdf，按文本行解析）',
            'available': pdf_available,
            'reason': None if pdf_available else '未安装 pypdf，无法导入 PDF 文件',
        },
    ]


def _zone(name: str | None):
    if not name:
        return DEFAULT_TZ
    cleaned = str(name).strip().strip('"').lstrip('/')
    if cleaned.upper() in ('UTC', 'GMT', 'Z'):
        return timezone.utc
    if cleaned == DEFAULT_TIMEZONE:
        return DEFAULT_TZ
    try:
        return ZoneInfo(cleaned)
    except Exception as exc:
        raise ScheduleImportError(f'无法识别时区：{cleaned[:60]}') from exc


def _iso(ts: float, tz=DEFAULT_TZ) -> str:
    return datetime.fromtimestamp(ts, tz).isoformat(timespec='seconds')


def _label(ts: float, tz=DEFAULT_TZ) -> str:
    return datetime.fromtimestamp(ts, tz).strftime('%H:%M')


def _clean_text(value, label: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ScheduleError(f'{label}必须为文本')
    value = _CONTROL_RE.sub(' ', value)
    value = re.sub(r'\s+', ' ', value).strip()
    if required and not value:
        raise ScheduleError(f'请填写{label}')
    if len(value) > limit:
        raise ScheduleError(f'{label}最多 {limit} 个字符')
    return value


def _scope(value) -> str:
    if value is None or value == '':
        return 'panel'
    if not isinstance(value, str) or not _SCOPE_RE.fullmatch(value):
        raise ScheduleError('日程范围无效，仅支持 panel、group:号码 或 private:号码')
    return value


def _owner(value) -> str:
    if value is None or value == '':
        return 'admin'
    return _clean_text(value, '所有者', MAX_OWNER)


def _reminder_minutes(value) -> int:
    if value is None or value == '':
        return 0
    if type(value) is not int:
        raise ScheduleError(f'提醒分钟必须为 0–{MAX_REMIND_MINUTES} 的整数')
    if not 0 <= value <= MAX_REMIND_MINUTES:
        raise ScheduleError(f'提醒分钟必须为 0–{MAX_REMIND_MINUTES} 的整数')
    return value


def _timestamp(value, label: str, tz) -> float:
    if isinstance(value, bool) or value is None:
        raise ScheduleError(f'{label}时间无效')
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=tz)
        result = parsed.astimezone(tz).timestamp()
        if not MIN_TIMESTAMP <= result <= MAX_TIMESTAMP:
            raise ScheduleError(f'{label}时间超出支持范围')
        return result
    if isinstance(value, date):
        result = datetime.combine(value, dtime.min, tzinfo=tz).timestamp()
        if not MIN_TIMESTAMP <= result <= MAX_TIMESTAMP:
            raise ScheduleError(f'{label}时间超出支持范围')
        return result
    if isinstance(value, (int, float)):
        result = float(value)
        if not math.isfinite(result) or not MIN_TIMESTAMP <= result <= MAX_TIMESTAMP:
            raise ScheduleError(f'{label}时间超出支持范围')
        return result
    if not isinstance(value, str):
        raise ScheduleError(f'{label}时间无效')
    text = value.strip()
    if not text:
        raise ScheduleError(f'{label}时间无效')
    if text.endswith(('Z', 'z')):
        text = text[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ScheduleError(f'{label}时间格式无效，请使用 ISO 日期时间') from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    parsed = parsed.astimezone(tz)
    epoch = parsed.timestamp()
    if not MIN_TIMESTAMP <= epoch <= MAX_TIMESTAMP:
        raise ScheduleError(f'{label}时间超出支持范围')
    return epoch


def _validate_payload(data, *, tz, source: str, source_id: str = '') -> dict:
    if not isinstance(data, dict):
        raise ScheduleError('请求格式无效')
    title = _clean_text(data.get('title'), '标题', MAX_TITLE, required=True)
    start_ts = _timestamp(data.get('start'), '开始', tz)
    end_ts = _timestamp(data.get('end'), '结束', tz)
    if end_ts <= start_ts:
        raise ScheduleError('结束时间必须晚于开始时间')
    if end_ts - start_ts > MAX_EVENT_SPAN_DAYS * 86400:
        raise ScheduleError(f'单个日程最长 {MAX_EVENT_SPAN_DAYS} 天')
    location = _clean_text(data.get('location'), '地点', MAX_LOCATION)
    remind_minutes = _reminder_minutes(data.get('remind_minutes'))
    return {
        'scope': _scope(data.get('scope')),
        'owner': _owner(data.get('owner')),
        'title': title,
        'start_ts': start_ts,
        'end_ts': end_ts,
        'location': location,
        'source': source,
        'source_id': source_id[:MAX_SOURCE_ID],
        'remind_minutes': remind_minutes,
    }


def _split_outside_quotes(text: str, separator: str) -> list[str]:
    parts, current, quoted = [], [], False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == separator and not quoted:
            parts.append(''.join(current))
            current = []
        else:
            current.append(char)
    parts.append(''.join(current))
    return parts


def _split_property(line: str) -> tuple[str, dict, str]:
    head, value = None, ''
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ':' and not quoted:
            head, value = line[:index], line[index + 1:]
            break
    if head is None:
        raise ScheduleImportError('ICS 格式无效：属性缺少冒号')
    tokens = _split_outside_quotes(head, ';')
    name = tokens[0].strip().upper()
    if not name:
        raise ScheduleImportError('ICS 格式无效：属性名为空')
    params: dict[str, str] = {}
    for token in tokens[1:]:
        if '=' not in token:
            raise ScheduleImportError('ICS 格式无效：参数缺少等号')
        key, raw = token.split('=', 1)
        params[key.strip().upper()] = raw.strip().strip('"')
    return name, params, value


def _unfold_ics(text: str) -> list[str]:
    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    lines: list[str] = []
    for line in normalized.split('\n'):
        if line.startswith((' ', '\t')):
            if not lines:
                raise ScheduleImportError('ICS 格式无效：续行缺少前一行')
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return [line for line in lines if line.strip()]


def _ics_text(value: str) -> str:
    def replace(match):
        token = match.group(1)
        if token in ('n', 'N'):
            return ' '
        return {'\\': '\\', ';': ';', ',': ','}.get(token, token)

    return re.sub(r'\s+', ' ', _ESC_RE.sub(replace, value)).strip()


def _parse_ical_time(value: str, params: dict, fallback_tz):
    raw = str(value).strip()
    is_date = params.get('VALUE', '').upper() == 'DATE' or bool(re.fullmatch(r'\d{8}', raw))
    if is_date:
        if not re.fullmatch(r'\d{8}', raw):
            raise ScheduleImportError('ICS 全天日期格式无效')
        try:
            parsed_date = datetime.strptime(raw, '%Y%m%d').date()
        except ValueError as exc:
            raise ScheduleImportError('ICS 全天日期格式无效') from exc
        return 'date', parsed_date, fallback_tz
    normalized = raw[:-1] + 'Z' if raw.endswith(('z', 'Z')) else raw.replace('t', 'T')
    if normalized.endswith('Z'):
        zone = timezone.utc
        normalized = normalized[:-1]
    else:
        zone = _zone(params.get('TZID')) if params.get('TZID') else fallback_tz
    fmt = '%Y%m%dT%H%M%S' if re.fullmatch(r'\d{8}T\d{6}', normalized) else (
        '%Y%m%dT%H%M' if re.fullmatch(r'\d{8}T\d{4}', normalized) else None)
    if fmt is None:
        raise ScheduleImportError('ICS 日期时间格式无效')
    try:
        parsed = datetime.strptime(normalized, fmt).replace(tzinfo=zone)
    except ValueError as exc:
        raise ScheduleImportError('ICS 日期时间格式无效') from exc
    return 'time', parsed, zone


class _UnsupportedRecurrence(ValueError):
    """Valid iCalendar recurrence that this bounded expander cannot represent."""


_WEEKDAY_INDEX = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}
_RRULE_KEYS = frozenset({'FREQ', 'INTERVAL', 'COUNT', 'UNTIL', 'BYDAY', 'WKST'})
_SERIES_SUFFIX_RESERVE = 12  # '#' plus a 10-digit epoch, with headroom


def _parse_byday(value: str) -> list[int]:
    days: list[int] = []
    for token in str(value).upper().split(','):
        token = token.strip()
        match = re.fullmatch(r'([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)', token)
        if not match:
            raise ScheduleImportError(f'RRULE BYDAY 格式无效：{token[:20]}')
        if match.group(1):
            raise _UnsupportedRecurrence('RRULE 的序号 BYDAY 暂不支持')
        index = _WEEKDAY_INDEX[match.group(2)]
        if index not in days:
            days.append(index)
    if not days:
        raise ScheduleImportError('RRULE BYDAY 格式无效')
    return sorted(days)


def _parse_rrule(value: str, start_zone) -> dict:
    parts: dict[str, str] = {}
    for token in str(value).split(';'):
        token = token.strip()
        if not token:
            continue
        if '=' not in token:
            raise ScheduleImportError('RRULE 格式无效：属性缺少等号')
        key, raw = token.split('=', 1)
        key, raw = key.strip().upper(), raw.strip()
        if not key or not raw:
            raise ScheduleImportError('RRULE 格式无效：属性为空')
        if key in parts:
            raise ScheduleImportError(f'RRULE 格式无效：重复的 {key}')
        parts[key] = raw
    unsupported = sorted(key for key in parts if key not in _RRULE_KEYS)
    if unsupported:
        raise _UnsupportedRecurrence(f'RRULE 的 {"、".join(unsupported)} 暂不支持')
    if 'FREQ' not in parts:
        raise ScheduleImportError('RRULE 缺少 FREQ')
    freq = parts['FREQ'].upper()
    if freq not in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'):
        raise ScheduleImportError(f'不支持的 RRULE 频率：{parts["FREQ"][:20]}')
    interval = 1
    if 'INTERVAL' in parts:
        text = parts['INTERVAL']
        if not text.isdigit() or len(text) > 10:
            raise ScheduleImportError('RRULE INTERVAL 必须为不小于 1 的整数')
        interval = int(text)
        if interval < 1:
            raise ScheduleImportError('RRULE INTERVAL 必须为不小于 1 的整数')
    count = None
    if 'COUNT' in parts:
        if 'UNTIL' in parts:
            raise ScheduleImportError('RRULE 不能同时指定 COUNT 和 UNTIL')
        text = parts['COUNT']
        if not text.isdigit() or len(text) > 10:
            raise ScheduleImportError('RRULE COUNT 必须为不小于 1 的整数')
        count = int(text)
        if count < 1:
            raise ScheduleImportError('RRULE COUNT 必须为不小于 1 的整数')
        if count > MAX_RECURRENCE_OCCURRENCES:
            raise ScheduleImportError(
                f'RRULE COUNT 不能超过 {MAX_RECURRENCE_OCCURRENCES}')
    until = None
    if 'UNTIL' in parts:
        try:
            until = _parse_ical_time(parts['UNTIL'], {}, start_zone)
        except ScheduleImportError as exc:
            raise ScheduleImportError('RRULE UNTIL 格式无效') from exc
    byday = None
    if 'BYDAY' in parts:
        if freq != 'WEEKLY':
            raise _UnsupportedRecurrence(f'RRULE FREQ={freq} 暂不支持 BYDAY')
        byday = _parse_byday(parts['BYDAY'])
    wkst = 0
    if 'WKST' in parts:
        text = parts['WKST'].upper()
        if text not in _WEEKDAY_INDEX:
            raise ScheduleImportError(f'RRULE WKST 格式无效：{parts["WKST"][:20]}')
        wkst = _WEEKDAY_INDEX[text]
    return {
        'freq': freq,
        'interval': interval,
        'count': count,
        'until': until,
        'byday': byday,
        'wkst': wkst,
    }


def _parse_recurrence_dates(properties, name: str, start_zone) -> list[datetime]:
    moments: list[datetime] = []
    for value, params in properties:
        if params.get('VALUE', '').upper() == 'PERIOD':
            raise _UnsupportedRecurrence(f'{name} 的 PERIOD 值暂不支持')
        for token in _split_outside_quotes(value, ','):
            token = token.strip()
            if not token:
                raise ScheduleImportError(f'ICS 格式无效：{name} 日期为空')
            kind, parsed, zone = _parse_ical_time(token, params, start_zone)
            if kind == 'date':
                moments.append(datetime.combine(parsed, dtime.min, tzinfo=zone))
            else:
                moments.append(parsed)
    return moments


def _recurrence_starts(start_dt: datetime, rule: dict | None,
                       rdates: list[datetime], exdates: list[datetime],
                       start_zone) -> tuple[list[datetime], bool]:
    """Expand a rule into start instants, bounded by count, horizon and cap.

    DTSTART is always the first instance (iCalendar defines it as the first
    member of the recurrence set); the rule supplies later instances.  Rule
    instances are generated within the horizon, sorted, and only then limited
    by COUNT, so BYDAY iteration order cannot change which instances survive.
    Returns ``(starts, truncated)`` where ``truncated`` means the horizon or
    the per-series cap stopped a rule that would otherwise continue.
    """
    horizon = start_dt + timedelta(days=MAX_RECURRENCE_HORIZON_DAYS)
    starts = [start_dt]
    bounded_out = False

    if rule is not None:
        count = rule['count']
        until = rule['until']
        interval = rule['interval']

        def closed(candidate: datetime) -> bool:
            if until is None:
                return False
            if until[0] == 'date':
                return candidate.astimezone(start_zone).date() > until[1]
            return candidate > until[1]

        # Generate first, then sort and apply COUNT: BYDAY iteration order (for
        # example with WKST=SU) must not decide which instances survive COUNT.
        if count != 1:
            freq = rule['freq']
            current_time = start_dt.timetz()
            if freq == 'DAILY':
                index = 1
                while True:
                    step = index * interval
                    if step > MAX_RECURRENCE_HORIZON_DAYS:
                        bounded_out = True
                        break
                    candidate = start_dt + timedelta(days=step)
                    if closed(candidate):
                        break
                    if candidate > horizon:
                        bounded_out = True
                        break
                    starts.append(candidate)
                    index += 1
                    if len(starts) >= MAX_RECURRENCE_OCCURRENCES:
                        bounded_out = True
                        break
            elif freq == 'WEEKLY':
                wkst = rule['wkst']
                byday = rule['byday'] or [start_dt.weekday()]
                week_start = start_dt.date() - timedelta(
                    days=(start_dt.weekday() - wkst) % 7)
                week_index = 0
                stop = False
                max_weeks = MAX_RECURRENCE_HORIZON_DAYS // 7 + 1
                while not stop:
                    offset_weeks = week_index * interval
                    if offset_weeks > max_weeks:
                        bounded_out = True
                        break
                    base = week_start + timedelta(weeks=offset_weeks)
                    if base > horizon.date():
                        bounded_out = True
                        break
                    for weekday in byday:
                        occurrence_date = base + timedelta(days=(weekday - wkst) % 7)
                        candidate = datetime.combine(occurrence_date, current_time)
                        if candidate <= start_dt:
                            continue
                        if closed(candidate):
                            stop = True
                            break
                        if candidate > horizon:
                            bounded_out = True
                            stop = True
                            break
                        starts.append(candidate)
                        if len(starts) >= MAX_RECURRENCE_OCCURRENCES:
                            bounded_out = True
                            stop = True
                            break
                    week_index += 1
            elif freq == 'MONTHLY':
                month_index = 1
                while True:
                    months = start_dt.month - 1 + month_index * interval
                    year = start_dt.year + months // 12
                    month = months % 12 + 1
                    if year > horizon.year:
                        bounded_out = True
                        break
                    first = datetime(year, month, 1, tzinfo=start_dt.tzinfo)
                    if first > horizon:
                        bounded_out = True
                        break
                    try:
                        occurrence_date = date(year, month, start_dt.day)
                    except ValueError:
                        month_index += 1
                        continue
                    candidate = datetime.combine(occurrence_date, current_time)
                    if closed(candidate):
                        break
                    if candidate > horizon:
                        bounded_out = True
                        break
                    starts.append(candidate)
                    month_index += 1
                    if len(starts) >= MAX_RECURRENCE_OCCURRENCES:
                        bounded_out = True
                        break
            else:  # YEARLY
                year_index = 1
                while True:
                    year = start_dt.year + year_index * interval
                    if year > horizon.year:
                        bounded_out = True
                        break
                    first = datetime(year, 1, 1, tzinfo=start_dt.tzinfo)
                    if first > horizon:
                        bounded_out = True
                        break
                    try:
                        occurrence_date = date(year, start_dt.month, start_dt.day)
                    except ValueError:
                        year_index += 1
                        continue
                    candidate = datetime.combine(occurrence_date, current_time)
                    if closed(candidate):
                        break
                    if candidate > horizon:
                        bounded_out = True
                        break
                    starts.append(candidate)
                    year_index += 1
                    if len(starts) >= MAX_RECURRENCE_OCCURRENCES:
                        bounded_out = True
                        break

        starts.sort(key=lambda moment: moment.timestamp())
        if count is not None and len(starts) >= count:
            starts = starts[:count]
            bounded_out = False

    truncated = bounded_out
    seen = {int(moment.timestamp()): moment for moment in starts}
    for moment in rdates:
        if moment > horizon:
            truncated = True
            continue
        seen[int(moment.timestamp())] = moment
        if len(seen) >= MAX_RECURRENCE_OCCURRENCES:
            truncated = True
            break
    excluded = {int(moment.timestamp()) for moment in exdates}
    occurrences = [moment for key, moment in seen.items() if key not in excluded]
    occurrences.sort(key=lambda moment: moment.timestamp())
    return occurrences, truncated


def _occurrence_source_id(uid: str, start_ts: float) -> str:
    return f'{uid[:MAX_SOURCE_ID - _SERIES_SUFFIX_RESERVE]}#{int(start_ts)}'


def _finish_ics_event(raw: dict, tz, warnings: list[str]) -> list[dict] | None:
    summary = raw.get('SUMMARY')
    title = _ics_text(summary[0]) if summary else ''
    if not title:
        return None
    if len(title) > MAX_TITLE:
        title = title[:MAX_TITLE]
    if 'DTSTART' not in raw:
        raise ScheduleImportError('日程缺少 DTSTART')
    start_value, start_params = raw['DTSTART']
    start_kind, start_obj, start_zone = _parse_ical_time(start_value, start_params, tz)
    if start_kind == 'date':
        start_dt = datetime.combine(start_obj, dtime.min, tzinfo=start_zone)
        default_end = start_dt + timedelta(days=1)
    else:
        start_dt = start_obj
        default_end = start_dt + timedelta(hours=1)
    if 'DTEND' in raw:
        end_value, end_params = raw['DTEND']
        end_kind, end_obj, _ = _parse_ical_time(end_value, end_params, start_zone)
        if end_kind != start_kind:
            raise ScheduleImportError('START 与 DTEND 的日期类型不一致')
        end_dt = (datetime.combine(end_obj, dtime.min, tzinfo=start_zone)
                  if end_kind == 'date' else end_obj)
    else:
        end_dt = default_end
    start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
    if not MIN_TIMESTAMP <= start_ts <= MAX_TIMESTAMP:
        raise ScheduleImportError('日程开始时间超出支持范围')
    if not MIN_TIMESTAMP <= end_ts <= MAX_TIMESTAMP:
        raise ScheduleImportError('日程结束时间超出支持范围')
    if end_ts <= start_ts:
        raise ScheduleImportError('日程结束时间必须晚于开始时间')
    if end_ts - start_ts > MAX_EVENT_SPAN_DAYS * 86400:
        raise ScheduleImportError(f'单个日程最长 {MAX_EVENT_SPAN_DAYS} 天')
    location_prop = raw.get('LOCATION')
    location = _ics_text(location_prop[0]) if location_prop else ''
    if len(location) > MAX_LOCATION:
        location = location[:MAX_LOCATION]
    uid_prop = raw.get('UID')
    uid = _CONTROL_RE.sub('', str(uid_prop[0])).strip() if uid_prop else ''
    if not uid:
        uid = hashlib.sha1(
            f'{start_ts}|{end_ts}|{title}|{location}'.encode('utf-8')
        ).hexdigest()[:20]
    recurring = any(key in raw for key in ('_rrule', '_rdate', '_exdate'))
    if not recurring:
        return [{
            'title': title,
            'start_ts': start_ts,
            'end_ts': end_ts,
            'location': location,
            'source_id': uid[:MAX_SOURCE_ID],
            'remind_minutes': 0,
        }]

    rule = _parse_rrule(raw['_rrule'][0], start_zone) if '_rrule' in raw else None
    rdates = _parse_recurrence_dates(raw.get('_rdate', []), 'RDATE', start_zone)
    exdates = _parse_recurrence_dates(raw.get('_exdate', []), 'EXDATE', start_zone)
    occurrences, truncated = _recurrence_starts(
        start_dt, rule, rdates, exdates, start_zone,
    )
    if truncated:
        warnings.append(
            f'重复日程已截断：每个系列最多展开 {MAX_RECURRENCE_OCCURRENCES} 次且不超过'
            f'开始后 {MAX_RECURRENCE_HORIZON_DAYS} 天（UID: {uid[:60]}）'
        )
    duration = end_dt - start_dt
    prefix = uid[:MAX_SOURCE_ID - _SERIES_SUFFIX_RESERVE]
    expanded: list[dict] = []
    for occurrence_start in occurrences:
        occurrence_end = occurrence_start + duration
        occurrence_start_ts = occurrence_start.timestamp()
        occurrence_end_ts = occurrence_end.timestamp()
        if occurrence_end_ts <= occurrence_start_ts:
            raise ScheduleImportError('日程结束时间必须晚于开始时间')
        expanded.append({
            'title': title,
            'start_ts': occurrence_start_ts,
            'end_ts': occurrence_end_ts,
            'location': location,
            'source_id': _occurrence_source_id(uid, occurrence_start_ts),
            'remind_minutes': 0,
            '_series_uid': prefix,
        })
    return expanded


def parse_ics(content, *, tz=DEFAULT_TZ) -> tuple[list[dict], list[str]]:
    """Parse ICS text into event dictionaries.

    Line folding is unfolded, only VEVENT fields required by this feature are
    read, and any malformed event rejects the whole file.  Recurrence is
    expanded deterministically for ``FREQ=DAILY|WEEKLY|MONTHLY|YEARLY`` with
    ``INTERVAL``/``COUNT``/``UNTIL`` and ``BYDAY`` on weekly rules; ``RDATE``
    adds explicit starts and ``EXDATE`` removes matching start instants (UTC
    epoch equality; the EXDATE value type should match DTSTART).  Each
    series is bounded to ``MAX_RECURRENCE_OCCURRENCES`` instances and
    ``MAX_RECURRENCE_HORIZON_DAYS`` days after DTSTART (unless COUNT/UNTIL end
    sooner); a visible truncation warning is returned when either bound bites.
    Unsupported shapes (for example BYSETPOS, BYMONTHDAY, or BYDAY on a
    non-weekly rule) skip the whole series with a precise warning and are never
    imported as one wrong single event.
    """
    if isinstance(content, (bytes, bytearray)):
        raw_bytes = bytes(content)
        if len(raw_bytes) > MAX_ICS_BYTES:
            raise ScheduleTooLarge(f'ICS 文件不能超过 {size_label(MAX_ICS_BYTES)}')
        if b'\x00' in raw_bytes:
            raise ScheduleImportError('ICS 文件包含二进制内容')
        try:
            text = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = raw_bytes.decode('gb18030')
            except UnicodeDecodeError as exc:
                raise ScheduleImportError('ICS 文件编码无效，请使用 UTF-8') from exc
    elif isinstance(content, str):
        if len(content.encode('utf-8')) > MAX_ICS_BYTES:
            raise ScheduleTooLarge(f'ICS 文件不能超过 {size_label(MAX_ICS_BYTES)}')
        if '\x00' in content:
            raise ScheduleImportError('ICS 文件包含二进制内容')
        text = content
    else:
        raise ScheduleImportError('ICS 内容必须为文本')

    lines = _unfold_ics(text)
    if any(len(line) > 20_000 for line in lines):
        raise ScheduleImportError('ICS 单行内容过长')

    events: list[dict] = []
    warnings: list[str] = []
    stack: list[str] = []
    current: dict | None = None

    for line in lines:
        name, params, value = _split_property(line)
        token = value.strip().upper()
        if name == 'BEGIN':
            stack.append(token)
            if token == 'VEVENT':
                if current is not None:
                    raise ScheduleImportError('ICS 格式无效：VEVENT 嵌套')
                current = {}
            continue
        if name == 'END':
            if not stack or stack[-1] != token:
                raise ScheduleImportError('ICS 格式无效：END 与 BEGIN 不匹配')
            stack.pop()
            if token == 'VEVENT':
                if current is None:
                    raise ScheduleImportError('ICS 格式无效：多余的 END:VEVENT')
                try:
                    finished = _finish_ics_event(current, tz, warnings)
                except _UnsupportedRecurrence as exc:
                    warnings.append(f'已跳过重复日程：{exc}')
                else:
                    if finished is None:
                        warnings.append('已跳过缺少标题的日程')
                    else:
                        events.extend(finished)
                current = None
            continue
        if current is None or not stack or stack[-1] != 'VEVENT':
            continue
        if name in ('DTSTART', 'DTEND', 'SUMMARY', 'LOCATION', 'UID'):
            if name in current:
                raise ScheduleImportError(f'ICS 格式无效：重复的 {name}')
            current[name] = (value, params)
        elif name == 'RRULE':
            if '_rrule' in current:
                raise ScheduleImportError('ICS 格式无效：重复的 RRULE')
            current['_rrule'] = (value, params)
        elif name in ('RDATE', 'EXDATE'):
            current.setdefault(f'_{name.lower()}', []).append((value, params))

    if stack:
        raise ScheduleImportError('ICS 格式无效：文件不完整')
    if current is not None:
        raise ScheduleImportError('ICS 格式无效：文件不完整')
    if not events:
        raise ScheduleImportError('未找到可导入的日程事件')
    if len(events) > MAX_IMPORT_EVENTS:
        raise ScheduleTooLarge(f'单次最多导入 {MAX_IMPORT_EVENTS} 条日程')
    return events, warnings


def _xlsx_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y%m%d'):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    raise ScheduleImportError('Excel 日期格式无效，请使用 YYYY-MM-DD')


def _xlsx_time(value) -> dtime:
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, dtime):
        return value.replace(microsecond=0)
    if isinstance(value, timedelta):
        seconds = int(round(value.total_seconds()))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if not math.isfinite(number) or not 0 <= number < 1:
            raise ScheduleImportError('Excel 时间格式无效，请使用 HH:MM')
        seconds = int(round(number * 86400))
    elif isinstance(value, str):
        text = value.strip().replace('：', ':')
        parts = text.split(':')
        if len(parts) not in (2, 3) or any(not part.isdigit() for part in parts):
            raise ScheduleImportError('Excel 时间格式无效，请使用 HH:MM')
        hours, minutes = int(parts[0]), int(parts[1])
        seconds = hours * 3600 + minutes * 60 + (int(parts[2]) if len(parts) == 3 else 0)
    else:
        raise ScheduleImportError('Excel 时间格式无效，请使用 HH:MM')
    if not 0 <= seconds < 86400:
        raise ScheduleImportError('Excel 时间超出 24 小时')
    return (datetime.min + timedelta(seconds=seconds)).time()


def _xlsx_remind(value) -> int:
    if value is None or value == '':
        return 0
    if isinstance(value, bool):
        raise ScheduleImportError('Excel 提醒分钟必须为整数')
    if isinstance(value, float):
        if not value.is_integer():
            raise ScheduleImportError('Excel 提醒分钟必须为整数')
        value = int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        if not text.isdigit():
            raise ScheduleImportError('Excel 提醒分钟必须为整数')
        value = int(text)
    if not isinstance(value, int) or not 0 <= value <= MAX_REMIND_MINUTES:
        raise ScheduleImportError(f'Excel 提醒分钟必须为 0–{MAX_REMIND_MINUTES} 的整数')
    return value


def parse_xlsx(content, *, tz=DEFAULT_TZ) -> tuple[list[dict], list[str]]:
    """Parse a bounded .xlsx timetable.

    The first worksheet must contain strict headers (日期/开始/结束/标题 plus
    optional 地点/提醒).  Formulas, macros, external links, oversized sheets and
    binary junk are rejected before values are read.
    """
    if _openpyxl is None:
        raise ScheduleUnavailable('未安装 openpyxl，无法导入 Excel 文件')
    if not isinstance(content, (bytes, bytearray)):
        raise ScheduleImportError('Excel 内容必须为二进制文件')
    data = bytes(content)
    if len(data) > MAX_XLSX_BYTES:
        raise ScheduleTooLarge(f'Excel 文件不能超过 {size_label(MAX_XLSX_BYTES)}')
    if not data.startswith(b'PK\x03\x04'):
        raise ScheduleImportError('Excel 文件无效：仅支持 .xlsx，且不能是损坏的二进制文件')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if any(name.endswith('vbaProject.bin') for name in names):
                raise ScheduleImportError('不允许导入带宏的 Excel 文件')
            if any(name.startswith('xl/externalLinks/') for name in names):
                raise ScheduleImportError('不允许导入带外部链接的 Excel 文件')
            if sum(item.file_size for item in archive.infolist()) > MAX_XLSX_UNCOMPRESSED:
                raise ScheduleTooLarge('Excel 文件解压后过大')
    except (zipfile.BadZipFile, OSError) as exc:
        raise ScheduleImportError('Excel 文件无效：压缩结构损坏') from exc

    try:
        workbook = _openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=False, keep_links=False,
        )
    except Exception as exc:
        raise ScheduleImportError('无法读取 Excel 文件，请确认是有效的 .xlsx 文件') from exc
    try:
        sheet = workbook.active
        if sheet is None:
            raise ScheduleImportError('Excel 文件没有工作表')
        if (sheet.max_row or 0) > MAX_XLSX_ROWS + 1:
            raise ScheduleTooLarge(f'Excel 最多 {MAX_XLSX_ROWS} 行数据')
        if (sheet.max_column or 0) > MAX_XLSX_COLUMNS:
            raise ScheduleTooLarge(f'Excel 最多 {MAX_XLSX_COLUMNS} 列')
        rows = sheet.iter_rows(
            min_row=1, max_row=MAX_XLSX_ROWS + 1,
            min_col=1, max_col=MAX_XLSX_COLUMNS,
        )
        try:
            header_cells = next(rows)
        except StopIteration as exc:
            raise ScheduleImportError('Excel 文件为空') from exc
        for cell in header_cells:
            if isinstance(cell.value, str) and cell.value.strip().startswith('='):
                raise ScheduleImportError('Excel 表头不允许公式')
        headers = [str(cell.value).strip() if cell.value is not None else '' for cell in header_cells]
        last_header = max((index for index, name in enumerate(headers) if name), default=-1)
        if last_header < 0:
            raise ScheduleImportError('Excel 文件缺少表头')
        for index in range(last_header + 1):
            if not headers[index]:
                raise ScheduleImportError(f'Excel 第 {index + 1} 列表头为空')

        columns: dict[str, int] = {}
        for index, header in enumerate(headers[:last_header + 1]):
            key = header.strip().lower()
            field = next(
                (name for name, aliases in _HEADER_ALIASES.items() if key in aliases),
                None,
            )
            if field is None:
                raise ScheduleImportError(f'Excel 表头无法识别：{header[:30]}')
            if field in columns:
                raise ScheduleImportError(f'Excel 表头重复：{header[:30]}')
            columns[field] = index
        missing = [name for name in _REQUIRED_HEADERS if name not in columns]
        if missing:
            labels = {'date': '日期', 'start': '开始', 'end': '结束', 'title': '标题'}
            raise ScheduleImportError(
                'Excel 缺少表头：' + '、'.join(labels[name] for name in missing)
            )

        events: dict[str, dict] = {}
        row_count = 0
        for row_number, cells in enumerate(rows, start=2):
            row_count += 1
            if row_count > MAX_XLSX_ROWS:
                raise ScheduleTooLarge(f'Excel 最多 {MAX_XLSX_ROWS} 行数据')
            for cell in cells:
                value = cell.value
                if cell.data_type == 'f' or (isinstance(value, str) and value.lstrip().startswith('=')):
                    raise ScheduleImportError(f'Excel 第 {row_number} 行不允许公式')
            values = [cell.value for cell in cells]
            if all(value is None or (isinstance(value, str) and not value.strip()) for value in values):
                continue

            def cell_value(field: str):
                index = columns.get(field)
                return values[index] if index is not None and index < len(values) else None

            title_value = cell_value('title')
            if not isinstance(title_value, str) or not title_value.strip():
                raise ScheduleImportError(f'Excel 第 {row_number} 行缺少标题')
            title = _clean_text(title_value, '标题', MAX_TITLE, required=True)
            day = _xlsx_date(cell_value('date'))
            start_time = _xlsx_time(cell_value('start'))
            end_time = _xlsx_time(cell_value('end'))
            start_dt = datetime.combine(day, start_time, tzinfo=tz)
            end_dt = datetime.combine(day, end_time, tzinfo=tz)
            if end_dt <= start_dt:
                raise ScheduleImportError(f'Excel 第 {row_number} 行结束时间必须晚于开始时间')
            location_value = cell_value('location')
            if location_value is None:
                location = ''
            elif isinstance(location_value, str):
                location = _clean_text(location_value, '地点', MAX_LOCATION)
            else:
                raise ScheduleImportError(f'Excel 第 {row_number} 行地点必须为文本')
            remind = _xlsx_remind(cell_value('remind'))
            start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
            source_id = hashlib.sha1(
                f'{start_ts}|{end_ts}|{title}|{location}'.encode('utf-8')
            ).hexdigest()[:20]
            events[source_id] = {
                'title': title,
                'start_ts': start_ts,
                'end_ts': end_ts,
                'location': location,
                'source_id': source_id,
                'remind_minutes': remind,
            }
    finally:
        workbook.close()

    if not events:
        raise ScheduleImportError('Excel 中没有可导入的日程行')
    if len(events) > MAX_IMPORT_EVENTS:
        raise ScheduleTooLarge(f'单次最多导入 {MAX_IMPORT_EVENTS} 条日程')
    return list(events.values()), []


def _pdf_header_line(line: str) -> bool:
    lowered = line.lower()
    return (
        all(token in lowered for token in ('日期', '开始', '结束'))
        or all(token in lowered for token in ('date', 'start', 'end'))
    )


def _pdf_split_location(rest: str) -> tuple[str, str]:
    if '|' in rest:
        title, _, location = rest.partition('|')
    elif '\t' in rest:
        title, _, location = rest.partition('\t')
    else:
        parts = re.split(r'\s{2,}', rest, maxsplit=1)
        title = parts[0]
        location = parts[1] if len(parts) > 1 else ''
    return title, location


def parse_pdf(content, *, tz=DEFAULT_TZ) -> tuple[list[dict], list[str]]:
    """Parse a bounded, text-based PDF timetable.

    Every extractable text line must follow the strict shape
    ``YYYY-MM-DD HH:MM HH:MM TITLE[ | LOCATION]`` (``/`` is accepted in the
    date; the location separator may also be a tab or two or more spaces).
    Empty lines, a table header and page furniture without any date/time are
    ignored; other unparseable lines are counted and reported in the warnings
    instead of aborting the import.  Pages are capped by ``MAX_PDF_PAGES`` and
    extracted text by ``MAX_PDF_TEXT``; encrypted PDFs and PDFs without a
    ``%PDF-`` header are rejected.  The payload is binary by definition, so the
    NUL/control guard is applied to extracted text rather than raw bytes.
    Image-only or scanned PDFs yield no text and fail with an actionable error;
    no events are ever fabricated from layout guesses.
    """
    if _pypdf is None:
        raise ScheduleUnavailable('未安装 pypdf，无法导入 PDF 文件')
    if not isinstance(content, (bytes, bytearray)):
        raise ScheduleImportError('PDF 内容必须为二进制文件')
    data = bytes(content)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ScheduleTooLarge(f'PDF 文件不能超过 {size_label(MAX_UPLOAD_BYTES)}')
    if not data.startswith(b'%PDF-'):
        raise ScheduleImportError('PDF 文件无效：缺少 %PDF 文件头')

    try:
        reader = _pypdf.PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ScheduleImportError('无法读取 PDF 文件，请确认是有效的 .pdf 文件') from exc
    if reader.is_encrypted:
        raise ScheduleImportError('PDF 已加密，无法导入')
    try:
        page_count = len(reader.pages)
    except Exception as exc:
        raise ScheduleImportError('无法读取 PDF 文件，请确认是有效的 .pdf 文件') from exc
    if page_count > MAX_PDF_PAGES:
        raise ScheduleTooLarge(f'PDF 最多 {MAX_PDF_PAGES} 页')

    texts: list[str] = []
    text_size = 0
    for page in reader.pages:
        try:
            text = page.extract_text() or ''
            if not text.strip():
                # Layout mode reads multi-column PDFs that plain mode misses.
                try:
                    text = page.extract_text(extraction_mode='layout') or ''
                except Exception:
                    text = ''
        except Exception as exc:
            raise ScheduleImportError('无法读取 PDF 文本，请确认文件未损坏') from exc
        if '\x00' in text:
            raise ScheduleImportError('PDF 文本包含二进制内容')
        text_size += len(text)
        if text_size > MAX_PDF_TEXT:
            raise ScheduleTooLarge(f'PDF 文本内容不能超过 {MAX_PDF_TEXT} 个字符')
        texts.append(text)

    events: dict[str, dict] = {}
    skipped = 0
    for text in texts:
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if _pdf_header_line(line):
                continue
            if not _PDF_DATE_RE.search(line) and not _PDF_TIME_RE.search(line):
                # Page header/footer: no date and no time to anchor an event.
                continue
            match = _PDF_LINE_RE.match(line)
            if match is None:
                skipped += 1
                continue
            try:
                day = datetime.strptime(match.group('date').replace('/', '-'), '%Y-%m-%d').date()
                start_time = datetime.strptime(match.group('start'), '%H:%M').time()
                end_time = datetime.strptime(match.group('end'), '%H:%M').time()
                title_text, location_text = _pdf_split_location(match.group('rest'))
                title = _clean_text(title_text, '标题', MAX_TITLE, required=True)
                location = _clean_text(location_text, '地点', MAX_LOCATION)
                start_dt = datetime.combine(day, start_time, tzinfo=tz)
                end_dt = datetime.combine(day, end_time, tzinfo=tz)
                start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
                if not MIN_TIMESTAMP <= start_ts <= MAX_TIMESTAMP:
                    raise ScheduleImportError('日程开始时间超出支持范围')
                if not MIN_TIMESTAMP <= end_ts <= MAX_TIMESTAMP:
                    raise ScheduleImportError('日程结束时间超出支持范围')
                if end_ts <= start_ts:
                    raise ScheduleImportError('日程结束时间必须晚于开始时间')
                if end_ts - start_ts > MAX_EVENT_SPAN_DAYS * 86400:
                    raise ScheduleImportError(f'单个日程最长 {MAX_EVENT_SPAN_DAYS} 天')
            except (ValueError, ScheduleError):
                skipped += 1
                continue
            source_id = hashlib.sha1(
                f'{start_ts}|{end_ts}|{title}|{location}'.encode('utf-8')
            ).hexdigest()[:20]
            events[source_id] = {
                'title': title,
                'start_ts': start_ts,
                'end_ts': end_ts,
                'location': location,
                'source_id': source_id,
                'remind_minutes': 0,
            }

    if not events:
        raise ScheduleImportError(
            'PDF 中没有可导入的日程。请确认 PDF 为文本型，且每行按 '
            '「YYYY-MM-DD HH:MM HH:MM 标题 | 地点」书写；扫描件或图片型 PDF 不支持'
        )
    if len(events) > MAX_IMPORT_EVENTS:
        raise ScheduleTooLarge(f'单次最多导入 {MAX_IMPORT_EVENTS} 条日程')
    warnings = [f'已跳过 {skipped} 行无法识别的 PDF 文本'] if skipped else []
    return list(events.values()), warnings


class ScheduleService:
    """SQLite-backed schedule store shared by the panel and chat worker."""

    def __init__(self, root=None, *, tz=DEFAULT_TZ, clock=time.time):
        base = DEFAULT_ROOT if root is None else Path(root)
        self.path = base / 'data' / 'schedule.sqlite3'
        self.tz = tz
        self.clock = clock

    # -- storage ---------------------------------------------------------
    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise ScheduleUnavailable(f'日程存储版本不受支持：{version}')
            if version == 0:
                for statement in _DDL:
                    db.execute(statement)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _row_event(self, row) -> dict:
        keys = row.keys()
        return {
            'id': row['id'],
            'scope': row['scope'],
            'owner': row['owner'],
            'title': row['title'],
            'start': _iso(row['start_ts'], self.tz),
            'end': _iso(row['end_ts'], self.tz),
            'start_ts': row['start_ts'],
            'end_ts': row['end_ts'],
            'start_label': _label(row['start_ts'], self.tz),
            'end_label': _label(row['end_ts'], self.tz),
            'location': row['location'],
            'source': row['source'],
            'source_id': row['source_id'],
            'remind_minutes': row['remind_minutes'],
            'created_at': _iso(row['created_at'], self.tz),
            'updated_at': _iso(row['updated_at'], self.tz),
            'reminded': bool(row['reminder_sent_at']) if 'reminder_sent_at' in keys else False,
        }

    @staticmethod
    def _event_query() -> str:
        return (
            'SELECT e.*, r.sent_at AS reminder_sent_at, r.fire_at AS reminder_fire_at '
            'FROM events e LEFT JOIN reminders r ON r.event_id = e.id '
        )

    def _get_row(self, db, event_id: str):
        return db.execute(self._event_query() + 'WHERE e.id = ?', (event_id,)).fetchone()

    @staticmethod
    def _valid_id(event_id) -> str:
        if not isinstance(event_id, str) or not _ID_RE.fullmatch(event_id):
            raise ScheduleNotFound('日程不存在')
        return event_id

    @staticmethod
    def _sync_reminder(db, event_id: str, start_ts: float, remind_minutes: int):
        db.execute('DELETE FROM reminders WHERE event_id = ?', (event_id,))
        if remind_minutes > 0:
            db.execute(
                'INSERT INTO reminders(event_id, fire_at) VALUES (?, ?)',
                (event_id, start_ts - remind_minutes * 60),
            )

    # -- CRUD ------------------------------------------------------------
    def list_events(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute(self._event_query() + 'ORDER BY e.start_ts, e.id').fetchall()
            return [self._row_event(row) for row in rows]

    def get_event(self, event_id: str):
        self._valid_id(event_id)
        with self._db() as db:
            row = self._get_row(db, event_id)
            return self._row_event(row) if row else None

    def create_event(self, data) -> dict:
        values = _validate_payload(data, tz=self.tz, source='manual')
        now = self.clock()
        with self._db() as db:
            count = db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
            if count >= MAX_EVENTS:
                raise ScheduleError(f'日程数量已达上限（{MAX_EVENTS}）')
            for _ in range(5):
                event_id = secrets.token_hex(8)
                if not db.execute('SELECT 1 FROM events WHERE id = ?', (event_id,)).fetchone():
                    break
            else:
                raise ScheduleUnavailable('无法生成日程编号，请稍后再试')
            db.execute(
                'INSERT INTO events(id, scope, owner, title, start_ts, end_ts, location, '
                'source, source_id, remind_minutes, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (event_id, values['scope'], values['owner'], values['title'],
                 values['start_ts'], values['end_ts'], values['location'],
                 values['source'], values['source_id'], values['remind_minutes'],
                 now, now),
            )
            self._sync_reminder(db, event_id, values['start_ts'], values['remind_minutes'])
            row = self._get_row(db, event_id)
            return self._row_event(row)

    def update_event(self, event_id: str, data) -> dict:
        self._valid_id(event_id)
        if not isinstance(data, dict):
            raise ScheduleError('请求格式无效')
        now = self.clock()
        with self._db() as db:
            row = db.execute('SELECT * FROM events WHERE id = ?', (event_id,)).fetchone()
            if row is None:
                raise ScheduleNotFound('日程不存在')
            merged = {
                'scope': row['scope'], 'owner': row['owner'], 'title': row['title'],
                'start': row['start_ts'], 'end': row['end_ts'], 'location': row['location'],
                'remind_minutes': row['remind_minutes'],
            }
            for key in ('scope', 'owner', 'title', 'start', 'end', 'location', 'remind_minutes'):
                if key in data:
                    merged[key] = data[key]
            values = _validate_payload(
                merged, tz=self.tz, source=row['source'], source_id=row['source_id'],
            )
            changed_reminder = (
                values['start_ts'] != row['start_ts']
                or values['remind_minutes'] != row['remind_minutes']
            )
            db.execute(
                'UPDATE events SET scope = ?, owner = ?, title = ?, start_ts = ?, end_ts = ?, '
                'location = ?, remind_minutes = ?, updated_at = ? WHERE id = ?',
                (values['scope'], values['owner'], values['title'], values['start_ts'],
                 values['end_ts'], values['location'], values['remind_minutes'], now, event_id),
            )
            if changed_reminder:
                self._sync_reminder(db, event_id, values['start_ts'], values['remind_minutes'])
            row = self._get_row(db, event_id)
            return self._row_event(row)

    def delete_event(self, event_id: str) -> None:
        self._valid_id(event_id)
        with self._db() as db:
            cursor = db.execute('DELETE FROM events WHERE id = ?', (event_id,))
            if cursor.rowcount == 0:
                raise ScheduleNotFound('日程不存在')

    # -- imports ---------------------------------------------------------
    def import_events(self, events, *, source: str, scope='panel', owner='admin',
                      warnings=None) -> dict:
        if source not in ('ics', 'xlsx', 'pdf'):
            raise ScheduleError('导入来源无效')
        scope = _scope(scope)
        owner = _owner(owner)
        if not isinstance(events, list) or not events:
            raise ScheduleImportError('没有可导入的日程')
        if len(events) > MAX_IMPORT_EVENTS:
            raise ScheduleTooLarge(f'单次最多导入 {MAX_IMPORT_EVENTS} 条日程')
        prepared = []
        series_occurrences: dict[str, list[str]] = {}
        for item in events:
            if not isinstance(item, dict):
                raise ScheduleImportError('导入数据格式无效')
            item = dict(item)
            series_uid = item.pop('_series_uid', None)
            if 'start' not in item and 'start_ts' in item:
                item['start'] = item.pop('start_ts')
            if 'end' not in item and 'end_ts' in item:
                item['end'] = item.pop('end_ts')
            item.setdefault('scope', scope)
            item.setdefault('owner', owner)
            item['scope'], item['owner'] = scope, owner
            values = _validate_payload(
                item, tz=self.tz, source=source,
                source_id=str(item.get('source_id', ''))[:MAX_SOURCE_ID],
            )
            prepared.append(values)
            if source == 'ics' and isinstance(series_uid, str) and series_uid:
                series_occurrences.setdefault(series_uid, []).append(values['source_id'])
        now = self.clock()
        imported = updated = 0
        with self._db() as db:
            for values in prepared:
                existing = None
                if values['source_id']:
                    existing = db.execute(
                        'SELECT * FROM events WHERE source = ? AND source_id = ?',
                        (source, values['source_id']),
                    ).fetchone()
                if existing is not None:
                    changed_reminder = (
                        values['start_ts'] != existing['start_ts']
                        or values['remind_minutes'] != existing['remind_minutes']
                    )
                    db.execute(
                        'UPDATE events SET scope = ?, owner = ?, title = ?, start_ts = ?, '
                        'end_ts = ?, location = ?, remind_minutes = ?, updated_at = ? '
                        'WHERE id = ?',
                        (values['scope'], values['owner'], values['title'], values['start_ts'],
                         values['end_ts'], values['location'], values['remind_minutes'],
                         now, existing['id']),
                    )
                    if changed_reminder:
                        self._sync_reminder(
                            db, existing['id'], values['start_ts'], values['remind_minutes'],
                        )
                    updated += 1
                    continue
                count = db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
                if count >= MAX_EVENTS:
                    raise ScheduleError(f'日程数量已达上限（{MAX_EVENTS}）')
                for _ in range(5):
                    event_id = secrets.token_hex(8)
                    if not db.execute('SELECT 1 FROM events WHERE id = ?', (event_id,)).fetchone():
                        break
                else:
                    raise ScheduleUnavailable('无法生成日程编号，请稍后再试')
                db.execute(
                    'INSERT INTO events(id, scope, owner, title, start_ts, end_ts, location, '
                    'source, source_id, remind_minutes, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (event_id, values['scope'], values['owner'], values['title'],
                     values['start_ts'], values['end_ts'], values['location'],
                     values['source'], values['source_id'], values['remind_minutes'],
                     now, now),
                )
                self._sync_reminder(
                    db, event_id, values['start_ts'], values['remind_minutes'],
                )
                imported += 1
            # Remove occurrence rows from earlier imports of the same ICS UID
            # that are no longer generated.  Matching is by the deterministic
            # ``uid#epoch`` prefix only, so series absent from this file (and
            # ordinary single-event rows keyed by UID) are left untouched.
            for series_uid, current_ids in series_occurrences.items():
                marker = f'{series_uid}#'
                placeholders = ','.join('?' for _ in current_ids)
                db.execute(
                    "DELETE FROM events WHERE source = 'ics' AND substr(source_id, 1, ?) = ? "
                    f'AND source_id NOT IN ({placeholders})',
                    (len(marker), marker, *current_ids),
                )
        return {
            'imported': imported,
            'updated': updated,
            'skipped': 0,
            'warnings': list(warnings or []),
        }

    def import_ics(self, content, *, scope='panel', owner='admin') -> dict:
        events, warnings = parse_ics(content, tz=self.tz)
        result = self.import_events(
            events, source='ics', scope=scope, owner=owner, warnings=warnings,
        )
        result['skipped'] = len(warnings)
        return result

    def import_xlsx(self, content, *, scope='panel', owner='admin') -> dict:
        events, warnings = parse_xlsx(content, tz=self.tz)
        return self.import_events(
            events, source='xlsx', scope=scope, owner=owner, warnings=warnings,
        )

    def import_pdf(self, content, *, scope='panel', owner='admin') -> dict:
        events, warnings = parse_pdf(content, tz=self.tz)
        return self.import_events(
            events, source='pdf', scope=scope, owner=owner, warnings=warnings,
        )

    # -- weekly view -----------------------------------------------------
    def week(self, anchor=None) -> dict:
        tz = self.tz
        if anchor in (None, ''):
            anchor_date = datetime.now(tz).date()
        elif isinstance(anchor, datetime):
            anchor_date = anchor.astimezone(tz).date() if anchor.tzinfo else anchor.date()
        elif isinstance(anchor, date):
            anchor_date = anchor
        elif isinstance(anchor, str):
            text = anchor.strip()
            try:
                anchor_date = date.fromisoformat(text)
            except ValueError as exc:
                raise ScheduleError('日期格式无效，请使用 YYYY-MM-DD') from exc
        else:
            raise ScheduleError('日期格式无效，请使用 YYYY-MM-DD')
        week_start = anchor_date - timedelta(days=anchor_date.weekday())
        week_end = week_start + timedelta(days=7)
        start_ts = datetime.combine(week_start, dtime.min, tzinfo=tz).timestamp()
        end_ts = datetime.combine(week_end, dtime.min, tzinfo=tz).timestamp()

        with self._db() as db:
            rows = db.execute(
                self._event_query() + 'WHERE e.start_ts < ? AND e.end_ts > ? '
                'ORDER BY e.start_ts, e.id',
                (end_ts, start_ts),
            ).fetchall()
        events = [self._row_event(row) for row in rows]

        days = []
        buckets: list[list[dict]] = [[] for _ in range(7)]
        for event in events:
            local_day = datetime.fromtimestamp(event['start_ts'], tz).date()
            index = max(0, min(6, (local_day - week_start).days))
            buckets[index].append(event)
        for index, items in enumerate(buckets):
            current = week_start + timedelta(days=index)
            days.append({
                'weekday': index,
                'label': WEEKDAY_LABELS[index],
                'date': current.isoformat(),
                'events': items,
            })

        conflicts = []
        for index, first in enumerate(events):
            for second in events[index + 1:]:
                if second['start_ts'] >= first['end_ts']:
                    break
                overlap_start = max(first['start_ts'], second['start_ts'])
                overlap_end = min(first['end_ts'], second['end_ts'])
                if overlap_end <= overlap_start:
                    continue
                overlap_day = datetime.fromtimestamp(overlap_start, tz).date()
                conflicts.append({
                    'event_ids': [first['id'], second['id']],
                    'weekday': overlap_day.weekday(),
                    'date': overlap_day.isoformat(),
                    'start': _iso(overlap_start, tz),
                    'end': _iso(overlap_end, tz),
                    'minutes': max(1, round((overlap_end - overlap_start) / 60)),
                })
        return {
            'timezone': str(tz),
            'week_start': week_start.isoformat(),
            'week_end': week_end.isoformat(),
            'days': days,
            'conflicts': conflicts,
            'event_count': len(events),
        }

    # -- reminders -------------------------------------------------------
    def due_reminders(self, now=None, *, limit=20) -> list[dict]:
        current = self.clock() if now is None else float(now)
        with self._db() as db:
            rows = db.execute(
                self._event_query()
                + 'WHERE r.sent_at IS NULL AND r.fire_at <= ? AND e.start_ts > ? '
                'AND (r.claimed_at IS NULL OR r.claimed_at <= ?) '
                'ORDER BY r.fire_at, e.id LIMIT ?',
                (current, current, current - REMINDER_CLAIM_TTL, max(1, min(int(limit), 100))),
            ).fetchall()
            return [self._row_event(row) for row in rows]

    def claim_due_reminders(self, now=None, *, limit=20) -> list[dict]:
        """Atomically claim due reminders; concurrent callers get disjoint rows."""
        current = self.clock() if now is None else float(now)
        limit = max(1, min(int(limit), 100))
        with self._db() as db:
            rows = db.execute(
                self._event_query()
                + 'WHERE r.sent_at IS NULL AND r.fire_at <= ? AND e.start_ts > ? '
                'AND (r.claimed_at IS NULL OR r.claimed_at <= ?) '
                'ORDER BY r.fire_at, e.id LIMIT ?',
                (current, current, current - REMINDER_CLAIM_TTL, limit),
            ).fetchall()
            ids = [row['id'] for row in rows]
            if ids:
                db.executemany(
                    'UPDATE reminders SET claimed_at = ? '
                    'WHERE event_id = ? AND sent_at IS NULL '
                    'AND (claimed_at IS NULL OR claimed_at <= ?)',
                    [(current, event_id, current - REMINDER_CLAIM_TTL) for event_id in ids],
                )
            return [self._row_event(row) for row in rows]

    def mark_reminders_sent(self, event_ids, now=None) -> int:
        current = self.clock() if now is None else float(now)
        ids = [self._valid_id(event_id) for event_id in (event_ids or [])]
        if not ids:
            return 0
        with self._db() as db:
            cursor = db.executemany(
                'UPDATE reminders SET sent_at = ? WHERE event_id = ? AND sent_at IS NULL',
                [(current, event_id) for event_id in ids],
            )
            return cursor.rowcount if cursor.rowcount is not None else len(ids)

    def release_reminders(self, event_ids) -> int:
        ids = [self._valid_id(event_id) for event_id in (event_ids or [])]
        if not ids:
            return 0
        with self._db() as db:
            cursor = db.executemany(
                'UPDATE reminders SET claimed_at = NULL WHERE event_id = ? AND sent_at IS NULL',
                [(event_id,) for event_id in ids],
            )
            return cursor.rowcount if cursor.rowcount is not None else len(ids)
