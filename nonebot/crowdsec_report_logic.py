"""CrowdSec 每日新增封禁日报的纯逻辑：校验、渲染、分页、状态与 runner 协议。

不依赖 NoneBot / MuiceBot / 文件系统（除路径解析与状态结构），方便单测。
接线层见 ``plugins/crowdsec_report.py``。

冻结契约（服务端 report schema v1）由 :func:`validate_report` 严格校验：

- 顶层字段集合严格等于
  ``{"schema_version","report_id","generated_at","window_start","window_end",``
  ``"backfilled","items","capi"}``；
- ``items`` 每项字段集合严格等于
  ``{"target","scope","scenario","origin","created_at","expires_at",``
  ``"duration_seconds","elapsed_seconds"}``；
- ``capi`` 字段集合严格等于 ``{"count","by_scenario"}``，每项
  ``{"scenario","count"}``。

本地状态结构：

``{"schema_version": 1, "reports": {report_id: {"status": ..., "total_pages": ...,
"message_ids": [...], "updated_at": "...Z", "acked_at": null | "...Z"}}}``，
``status`` 仅为 ``sending`` / ``sent_unacked`` / ``acked`` / ``conflict``。
"""

from __future__ import annotations

import copy
import ipaddress
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 常量与配置解析辅助
# ---------------------------------------------------------------------------

TRUTHY = frozenset({'1', 'true', 'yes', 'on', '是', '开'})
DEFAULT_POLL_SECONDS = 300.0
MIN_POLL_SECONDS = 30.0
DEFAULT_AT_QQS = ''
DEFAULT_STATE_FILE_REL = 'nonebot/data/crowdsec_report_state.json'
MAX_REPORT_CHARS = 1200
PAGE_FOOTER_RESERVE = 24
MAX_ACK_MESSAGE_IDS = 200
MAX_MESSAGE_ID_DIGITS = 64
MAX_MESSAGE_ID = 10 ** MAX_MESSAGE_ID_DIGITS - 1
MAX_SCENARIO_LENGTH = 128
MAX_ACK_CSV_CHARS = MAX_ACK_MESSAGE_IDS * (MAX_MESSAGE_ID_DIGITS + 2) - 1
STATE_VERSION = 1
STATE_STATUSES = ('sending', 'sent_unacked', 'acked', 'conflict')
ACKED_RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_BACKOFF_SECONDS = 1800
BASE_BACKOFF_SECONDS = 60

REPO_ROOT = Path(__file__).resolve().parent.parent

REPORT_KEYS = frozenset({
    'schema_version', 'report_id', 'generated_at', 'window_start', 'window_end',
    'backfilled', 'items', 'capi',
})
ITEM_KEYS = frozenset({
    'target', 'scope', 'scenario', 'origin', 'created_at', 'expires_at',
    'duration_seconds', 'elapsed_seconds',
})
CAPI_KEYS = frozenset({'count', 'by_scenario'})
CAPI_ITEM_KEYS = frozenset({'scenario', 'count'})
ORIGINS = frozenset({'crowdsec', 'cscli'})
SCOPES = frozenset({'Ip', 'Range'})

REPORT_ID_RE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
GROUP_ID_RE = re.compile(r'[0-9]+')
QQ_RE = re.compile(r'[0-9]+')
DIGITS_RE = re.compile(r'[0-9]+')
_ISO_RE = re.compile(
    r'([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})'
    r'(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})'
)
_ISO_Z_SECONDS_RE = re.compile(
    r'([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z'
)
_CONTROL_TEXT_RE = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]')
_ERROR_CODE_RE = re.compile(r'[A-Z_]{1,64}')

CST = timezone(timedelta(hours=8))


class ReportValidationError(ValueError):
    """服务端日报 JSON 不符合 schema v1。"""


class RunnerProtocolError(ValueError):
    """本地 runner 的输出不符合冻结的 report 协议。"""

    def __init__(self, category: str, detail: str = '') -> None:
        self.category = category
        super().__init__(detail or category)


def parse_enabled(value: Any) -> bool:
    """解析开关：仅 ``{1,true,yes,on,是,开}`` 视为启用。"""
    if value is None or isinstance(value, bool):
        return value is True
    text = str(value).strip().lower()
    return text in TRUTHY


def is_valid_group_id(value: Any) -> bool:
    return isinstance(value, str) and bool(GROUP_ID_RE.fullmatch(value.strip()))


def resolve_group_id(report_value: Any, ops_value: Any = '') -> str:
    """返回实际群号；REPORT 群号为空时回退 QQBOT_OPS_ALLOWED_GROUP。

    显式配置了非法（非空且非纯数字）的 REPORT 群号时不回退，直接视为非法。
    """
    primary = '' if report_value is None else str(report_value).strip()
    if primary:
        return primary if GROUP_ID_RE.fullmatch(primary) else ''
    fallback = '' if ops_value is None else str(ops_value).strip()
    if fallback and GROUP_ID_RE.fullmatch(fallback):
        return fallback
    return ''


def parse_at_qqs(value: Any) -> list[str]:
    """解析 AT QQ 列表（逗号/空白分隔纯数字并去重，保持首次出现顺序）。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value]
    else:
        raw_items = re.split(r'[,，;；\s]+', str(value))
    result: list[str] = []
    for item in raw_items:
        qq = item.strip()
        if QQ_RE.fullmatch(qq) and qq not in result:
            result.append(qq)
    return result


def parse_poll_seconds(value: Any) -> float:
    """轮询间隔：默认 300，最小 30；非法/非正/非有限值回退默认。"""
    if value is None or isinstance(value, bool):
        return DEFAULT_POLL_SECONDS
    text = str(value).strip() if isinstance(value, str) else value
    if text == '':
        return DEFAULT_POLL_SECONDS
    try:
        number = float(text)
    except (TypeError, ValueError):
        return DEFAULT_POLL_SECONDS
    if not math.isfinite(number) or number <= 0:
        return DEFAULT_POLL_SECONDS
    return max(MIN_POLL_SECONDS, number)


def resolve_state_path(raw: Any, repo_root: Path | str = REPO_ROOT) -> Path:
    """解析状态文件路径：绝对路径原样，相对路径相对仓库根。

    无法展开 ``~user`` 等非法路径时抛 ``ValueError``，由配置层安全不启动。
    """
    text = '' if raw is None else str(raw).strip()
    if not text:
        text = DEFAULT_STATE_FILE_REL
    try:
        path = Path(text).expanduser()
    except (RuntimeError, OSError, KeyError) as exc:
        raise ValueError('状态文件路径无效') from exc
    if path.is_absolute():
        return path
    return Path(repo_root) / path


def valid_report_id(value: Any) -> bool:
    if not isinstance(value, str) or not REPORT_ID_RE.fullmatch(value):
        return False
    try:
        year, month, day = (int(part) for part in value.split('-'))
        date(year, month, day)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# 时间与时长
# ---------------------------------------------------------------------------

def _parse_iso_tz(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    match = _ISO_RE.fullmatch(value)
    if not match:
        return None
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    fraction = match.group(7) or ''
    microsecond = int((fraction + '000000')[:6]) if fraction else 0
    zone = match.group(8)
    if zone == 'Z':
        tz = timezone.utc
    else:
        sign = 1 if zone[0] == '+' else -1
        hours = int(zone[1:3])
        minutes = int(zone[4:6])
        if hours > 23 or minutes > 59:
            return None
        tz = timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        return datetime(year, month, day, hour, minute, second, microsecond, tzinfo=tz)
    except ValueError:
        return None


def _parse_iso_z(value: Any) -> datetime | None:
    """严格秒级 UTC ``YYYY-MM-DDTHH:MM:SSZ``（与 server CLI 一致）。"""
    if not isinstance(value, str):
        return None
    match = _ISO_Z_SECONDS_RE.fullmatch(value)
    if not match:
        return None
    try:
        return datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            int(match.group(4)), int(match.group(5)), int(match.group(6)),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None


def parse_iso_timestamp(value: Any) -> datetime | None:
    """公开的 ISO 时间解析（必须带时区），供插件/状态复用。"""
    return _parse_iso_tz(value)


def format_cst(value: Any) -> str:
    """把 ISO 时间转成 ``YYYY-MM-DD HH:MM:SS CST``（UTC+8）；失败返回 ``-``。"""
    parsed = _parse_iso_tz(value)
    if parsed is None:
        return '-'
    try:
        local = parsed.astimezone(CST)
    except (OverflowError, OSError, ValueError):
        return '-'
    return (
        f'{local.year:04d}-{local.month:02d}-{local.day:02d} '
        f'{local.hour:02d}:{local.minute:02d}:{local.second:02d} CST'
    )


def humanize_duration(seconds: Any) -> str:
    """把秒数转成中文时长；``None`` 表示永久。"""
    if seconds is None:
        return '永久'
    if isinstance(seconds, bool):
        return '-'
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return '-'
    if total <= 0:
        return '0秒'
    if total < 60:
        return f'{total}秒'
    if total < 3600:
        return f'{total // 60}分钟'
    if total < 86400:
        hours = total // 3600
        minutes = (total % 3600) // 60
        if minutes > 0:
            return f'{hours}小时{minutes}分钟'
        return f'{hours}小时'
    if total < 365 * 86400:
        days = total // 86400
        hours = (total % 86400) // 3600
        if hours > 0:
            return f'{days}天{hours}小时'
        return f'{days}天'
    years = total // (365 * 86400)
    days = (total % (365 * 86400)) // 86400
    if days > 0:
        return f'{years}年{days}天'
    return f'{years}年'


# ---------------------------------------------------------------------------
# 日报 schema v1 校验
# ---------------------------------------------------------------------------

def _has_control(text: str) -> bool:
    return _CONTROL_TEXT_RE.search(text) is not None


def _valid_scenario(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_SCENARIO_LENGTH
        and value == value.strip()
        and value.isprintable()
        and _has_control(value) is False
    )


def _valid_target(value: Any, scope: Any) -> bool:
    """按 server CLI 的规范化规则校验 target/scope。"""
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if '%' in value or _has_control(value):
        return False
    try:
        if '/' in value:
            if value.count('/') != 1 or value.startswith('/') or value.endswith('/'):
                return False
            net = ipaddress.ip_network(value, strict=False)
        else:
            net = ipaddress.ip_network(ipaddress.ip_address(value))
        if isinstance(net, ipaddress.IPv6Network):
            mapped = net.network_address.ipv4_mapped
            if mapped is not None and net.prefixlen >= 96:
                net = ipaddress.ip_network(f'{mapped}/{net.prefixlen - 96}', strict=False)
    except ValueError:
        return False
    if net.prefixlen == net.max_prefixlen:
        expected_target = str(net.network_address)
        expected_scope = 'Ip'
    else:
        expected_target = str(net)
        expected_scope = 'Range'
    return value == expected_target and scope == expected_scope


def _seconds_between(later: datetime, earlier: datetime) -> int:
    return max(0, int((later - earlier).total_seconds()))


def _validate_item(
    item: Any,
    index: int,
    window_start: datetime,
    window_end: datetime,
) -> dict[str, Any]:
    prefix = f'items[{index}]'
    if not isinstance(item, dict):
        raise ReportValidationError(f'{prefix} 不是对象')
    if set(item) != ITEM_KEYS:
        raise ReportValidationError(f'{prefix} 字段集合不符合 schema v1')
    target = item['target']
    scope = item['scope']
    if not _valid_target(target, scope):
        raise ReportValidationError(f'{prefix}.target/scope 无效')
    scenario = item['scenario']
    if not _valid_scenario(scenario):
        raise ReportValidationError(f'{prefix}.scenario 无效')
    origin = item['origin']
    if origin not in ORIGINS:
        raise ReportValidationError(f'{prefix}.origin 无效')
    created_at_raw = item['created_at']
    created_at = _parse_iso_z(created_at_raw)
    if created_at is None or not (window_start <= created_at < window_end):
        raise ReportValidationError(f'{prefix}.created_at 无效')
    expires_raw = item['expires_at']
    expires_at = None
    if expires_raw is not None:
        expires_at = _parse_iso_z(expires_raw)
        if expires_at is None:
            raise ReportValidationError(f'{prefix}.expires_at 无效')
    duration = item['duration_seconds']
    if expires_at is None:
        if duration is not None:
            raise ReportValidationError(
                f'{prefix}.expires_at 为 null 时 duration_seconds 必须为 null'
            )
        expected_duration = None
        expected_elapsed = _seconds_between(window_end, created_at)
    else:
        if type(duration) is not int:
            raise ReportValidationError(f'{prefix}.duration_seconds 无效')
        expected_duration = _seconds_between(expires_at, created_at)
        if duration != expected_duration:
            raise ReportValidationError(f'{prefix}.duration_seconds 与时间不一致')
        expected_elapsed = _seconds_between(min(expires_at, window_end), created_at)
    elapsed = item['elapsed_seconds']
    if type(elapsed) is not int or elapsed < 0 or elapsed != expected_elapsed:
        raise ReportValidationError(f'{prefix}.elapsed_seconds 无效')
    return {
        'target': target,
        'scope': scope,
        'scenario': scenario,
        'origin': origin,
        'created_at': created_at_raw,
        'expires_at': expires_raw,
        'duration_seconds': duration,
        'elapsed_seconds': elapsed,
    }


def _validate_capi(capi: Any) -> dict[str, Any]:
    if not isinstance(capi, dict):
        raise ReportValidationError('capi 不是对象')
    if set(capi) != CAPI_KEYS:
        raise ReportValidationError('capi 字段集合不符合 schema v1')
    count = capi['count']
    if type(count) is not int or count < 0:
        raise ReportValidationError('capi.count 无效')
    raw_items = capi['by_scenario']
    if not isinstance(raw_items, list):
        raise ReportValidationError('capi.by_scenario 不是数组')
    rows = []
    scenarios: set[str] = set()
    pairs: list[tuple[str, int]] = []
    total = 0
    for index, row in enumerate(raw_items):
        prefix = f'capi.by_scenario[{index}]'
        if not isinstance(row, dict):
            raise ReportValidationError(f'{prefix} 不是对象')
        if set(row) != CAPI_ITEM_KEYS:
            raise ReportValidationError(f'{prefix} 字段集合不符合 schema v1')
        scenario = row['scenario']
        if not _valid_scenario(scenario):
            raise ReportValidationError(f'{prefix}.scenario 无效')
        if scenario in scenarios:
            raise ReportValidationError(f'{prefix}.scenario 重复')
        scenarios.add(scenario)
        row_count = row['count']
        if type(row_count) is not int or row_count <= 0:
            raise ReportValidationError(f'{prefix}.count 无效')
        total += row_count
        pairs.append((scenario, row_count))
        rows.append({'scenario': scenario, 'count': row_count})
    if total != count:
        raise ReportValidationError('capi.by_scenario 总数与 capi.count 不一致')
    if pairs != sorted(pairs, key=lambda pair: (-pair[1], pair[0])):
        raise ReportValidationError('capi.by_scenario 未按 count 降序/scenario 升序排列')
    return {'count': count, 'by_scenario': rows}


def validate_report(obj: Any) -> dict[str, Any]:
    """严格校验日报 schema v1（与 server CLI 一致）；成功返回规范化副本。"""
    if not isinstance(obj, dict):
        raise ReportValidationError('report 不是对象')
    if set(obj) != REPORT_KEYS:
        raise ReportValidationError('report 字段集合不符合 schema v1')
    version = obj['schema_version']
    if type(version) is not int or version != 1:
        raise ReportValidationError('schema_version 必须为 1')
    report_id = obj['report_id']
    if not valid_report_id(report_id):
        raise ReportValidationError('report_id 无效')
    day = date.fromisoformat(report_id)
    expected_end = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    expected_start = expected_end - timedelta(days=1)
    generated_at = _parse_iso_z(obj['generated_at'])
    window_start = _parse_iso_z(obj['window_start'])
    window_end = _parse_iso_z(obj['window_end'])
    if generated_at is None or window_start is None or window_end is None:
        raise ReportValidationError('日报时间无效')
    if window_start != expected_start or window_end != expected_end:
        raise ReportValidationError('统计窗口与 report_id 不一致')
    if generated_at < window_end:
        raise ReportValidationError('generated_at 早于窗口结束')
    backfilled = obj['backfilled']
    if type(backfilled) is not bool:
        raise ReportValidationError('backfilled 必须为布尔值')
    raw_items = obj['items']
    if not isinstance(raw_items, list):
        raise ReportValidationError('items 不是数组')
    items = [
        _validate_item(item, index, window_start, window_end)
        for index, item in enumerate(raw_items)
    ]
    capi = _validate_capi(obj['capi'])
    return {
        'schema_version': 1,
        'report_id': report_id,
        'generated_at': obj['generated_at'],
        'window_start': obj['window_start'],
        'window_end': obj['window_end'],
        'backfilled': backfilled,
        'items': items,
        'capi': capi,
    }


# ---------------------------------------------------------------------------
# 渲染与分页
# ---------------------------------------------------------------------------

def _target_display(item: dict[str, Any]) -> str:
    if item['scope'] == 'Range':
        return f"网段 {item['target']}"
    return item['target']


def _item_block(index: int, item: dict[str, Any]) -> str:
    expires_text = (
        '永久' if item['expires_at'] is None else format_cst(item['expires_at'])
    )
    first = (
        f"{index}. {_target_display(item)}｜scope={item['scope']}｜"
        f"{item['scenario']}｜来源 {item['origin']}"
    )
    second = (
        f"   创建 {format_cst(item['created_at'])}｜"
        f"封禁 {humanize_duration(item['duration_seconds'])}｜"
        f"已封 {humanize_duration(item['elapsed_seconds'])}｜到期 {expires_text}"
    )
    return f'{first}\n{second}'


def _report_blocks(report: dict[str, Any]) -> list[str]:
    crowdsec = [item for item in report['items'] if item['origin'] == 'crowdsec']
    manual = [item for item in report['items'] if item['origin'] == 'cscli']
    header = (
        f"【CrowdSec 每日封禁日报】{report['report_id']}（CST）"
        f"{'（补发）' if report['backfilled'] else ''}"
    )
    blocks = [
        header,
        f"统计窗口：{format_cst(report['window_start'])} ~ {format_cst(report['window_end'])}",
        (
            f"摘要：本机检测 {len(crowdsec)} 条｜手动 {len(manual)} 条｜"
            f"CAPI {report['capi']['count']} 条"
        ),
        f'一、本机检测（origin=crowdsec，{len(crowdsec)} 条）',
    ]
    if crowdsec:
        for offset, item in enumerate(crowdsec, start=1):
            blocks.append(_item_block(offset, item))
    else:
        blocks.append('（无）')
    blocks.append(f'二、手动封禁（origin=cscli，{len(manual)} 条）')
    index = len(crowdsec)
    if manual:
        for item in manual:
            index += 1
            blocks.append(_item_block(index, item))
    else:
        blocks.append('（无）')
    blocks.append('三、CAPI 汇总（仅汇总，不逐条列出）')
    blocks.append(f"CAPI 新增封禁：{report['capi']['count']} 条")
    if report['capi']['count'] > 0:
        for row in report['capi']['by_scenario']:
            if row['count'] > 0:
                blocks.append(f"- {row['scenario']}：{row['count']} 条")
    return blocks


def _paginate_blocks(blocks: list[str], max_chars: int) -> list[str]:
    full = '\n'.join(blocks)
    if len(full) <= max_chars:
        return [full]
    if max_chars <= PAGE_FOOTER_RESERVE:
        raise ValueError('max_chars 过小，无法容纳页脚')
    budget = max_chars - PAGE_FOOTER_RESERVE
    contents: list[str] = []
    current = ''
    for block in blocks:
        if len(block) > budget:
            if current:
                contents.append(current)
                current = ''
            for start in range(0, len(block), budget):
                chunk = block[start:start + budget]
                if chunk:
                    contents.append(chunk)
            continue
        if not current:
            current = block
        elif len(current) + 1 + len(block) <= budget:
            current = current + '\n' + block
        else:
            contents.append(current)
            current = block
    if current:
        contents.append(current)
    total = len(contents)
    pages = []
    for number, content in enumerate(contents, start=1):
        footer = f'\n（第 {number}/{total} 页）'
        page = content + footer
        if len(page) > max_chars:
            raise AssertionError('渲染页超过 max_chars')
        pages.append(page)
    return pages


def render_pages(report: dict[str, Any], max_chars: int = MAX_REPORT_CHARS) -> list[str]:
    """按冻结格式渲染日报并贪心分页；每页字符数不超过 ``max_chars``。"""
    normalized = validate_report(report)
    if type(max_chars) is not int or max_chars <= 0:
        raise ValueError('max_chars 必须为正整数')
    blocks = _report_blocks(normalized)
    pages = _paginate_blocks(blocks, max_chars)
    for page in pages:
        if len(page) > max_chars:
            raise AssertionError('渲染页超过 max_chars')
    return pages


def build_message_parts(
    page_text: str,
    at_qqs: Any = DEFAULT_AT_QQS,
    include_at: bool = False,
) -> list[dict[str, Any]]:
    """构造 OneBot v11 消息段列表；仅首页（``include_at=True``）带 @ 段。"""
    parts: list[dict[str, Any]] = []
    if include_at:
        for qq in parse_at_qqs(at_qqs):
            parts.append({'type': 'at', 'data': {'qq': qq}})
            parts.append({'type': 'text', 'data': {'text': ' '}})
    parts.append({'type': 'text', 'data': {'text': str(page_text)}})
    return parts


def backoff(failures: int) -> int:
    """连续失败退避：60, 120, 240, ... 封顶 1800 秒。"""
    count = max(1, int(failures))
    return min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * (2 ** (count - 1)))


# ---------------------------------------------------------------------------
# 本地状态校验与清理
# ---------------------------------------------------------------------------

def now_iso(timestamp: Any = None) -> str:
    if timestamp is None:
        moment = datetime.now(timezone.utc)
    else:
        moment = datetime.fromtimestamp(float(timestamp), tz=timezone.utc)
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def new_state() -> dict[str, Any]:
    return {'schema_version': STATE_VERSION, 'reports': {}}


def _normalize_record(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    status = raw.get('status')
    if status not in STATE_STATUSES:
        return None
    total_pages = raw.get('total_pages')
    if type(total_pages) is not int or total_pages < 1:
        return None
    message_ids = raw.get('message_ids')
    if not isinstance(message_ids, list):
        return None
    cleaned_ids: list[int] = []
    seen: set[int] = set()
    for value in message_ids:
        if (
            type(value) is not int or value == 0 or abs(value) > MAX_MESSAGE_ID
            or value in seen
        ):
            return None
        seen.add(value)
        cleaned_ids.append(value)
    if len(cleaned_ids) > total_pages:
        return None
    updated_at = raw.get('updated_at')
    if _parse_iso_z(updated_at) is None:
        return None
    acked_at = raw.get('acked_at')
    if acked_at is not None and _parse_iso_z(acked_at) is None:
        return None
    return {
        'status': status,
        'total_pages': total_pages,
        'message_ids': cleaned_ids,
        'updated_at': updated_at,
        'acked_at': acked_at,
    }


def normalize_state(raw: Any) -> dict[str, Any]:
    """清洗从磁盘读取的状态；损坏或旧格式降级为空状态而不是崩溃。"""
    if not isinstance(raw, dict):
        return new_state()
    if type(raw.get('schema_version')) is not int or raw.get('schema_version') != 1:
        return new_state()
    source = raw.get('reports')
    if not isinstance(source, dict):
        return new_state()
    reports: dict[str, dict[str, Any]] = {}
    for key, value in source.items():
        if not valid_report_id(key):
            continue
        record = _normalize_record(value)
        if record is None:
            continue
        reports[key] = record
    return {'schema_version': STATE_VERSION, 'reports': reports}


def prune_acked(
    state: dict[str, Any],
    now: Any = None,
    retention_seconds: float = ACKED_RETENTION_SECONDS,
) -> dict[str, Any]:
    """清理超过保留期（默认 30 天）的 ``acked`` 记录，返回新状态。

    ``conflict`` 记录不自动清理，保留供人工核对；``sending`` / ``sent_unacked``
    始终保留，避免丢失去重/重试依据。
    """
    normalized = normalize_state(copy.deepcopy(state))
    if now is None:
        moment = datetime.now(timezone.utc).timestamp()
    else:
        moment = float(now)
    try:
        retention = float(retention_seconds)
    except (TypeError, ValueError):
        retention = float(ACKED_RETENTION_SECONDS)
    if not math.isfinite(retention) or retention <= 0:
        retention = float(ACKED_RETENTION_SECONDS)
    for report_id, record in list(normalized['reports'].items()):
        if record['status'] != 'acked':
            continue
        stamp = record.get('acked_at') or record.get('updated_at')
        parsed = _parse_iso_z(stamp)
        if parsed is None:
            continue
        age = moment - parsed.timestamp()
        if age >= retention:
            normalized['reports'].pop(report_id, None)
    return normalized


# ---------------------------------------------------------------------------
# runner argv 与响应解析（供插件层使用）
# ---------------------------------------------------------------------------

def build_pending_argv(python: str, runner: str) -> list[str]:
    return [str(python), '-I', str(runner), 'report-pending']


def validate_message_ids(values: Any) -> list[int]:
    if not isinstance(values, (list, tuple)):
        raise ValueError('消息 ID 必须为数组')
    if not 1 <= len(values) <= MAX_ACK_MESSAGE_IDS:
        raise ValueError(f'消息 ID 数量必须为 1..{MAX_ACK_MESSAGE_IDS}')
    result: list[int] = []
    seen: set[int] = set()
    for value in values:
        if type(value) is not int or value == 0 or abs(value) > MAX_MESSAGE_ID:
            raise ValueError('消息 ID 必须为 1..64 位非零有符号整数')
        if value in seen:
            raise ValueError('消息 ID 不能重复')
        seen.add(value)
        result.append(value)
    return result


def build_ack_argv(
    python: str,
    runner: str,
    report_id: str,
    message_ids: Any,
) -> list[str]:
    if not valid_report_id(report_id):
        raise ValueError('日报 ID 无效')
    ids = validate_message_ids(message_ids)
    csv = ','.join(str(value) for value in ids)
    if len(csv) > MAX_ACK_CSV_CHARS:
        raise ValueError('消息 ID 列表过长')
    return [
        str(python),
        '-I',
        str(runner),
        'report-ack',
        report_id,
        csv,
    ]


def parse_runner_stdout(stdout: Any) -> dict[str, Any]:
    import json

    if not isinstance(stdout, str):
        raise RunnerProtocolError('invalid_json')
    raw = stdout.strip()
    if not raw:
        raise RunnerProtocolError('invalid_json')
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RunnerProtocolError('invalid_json') from exc
    if not isinstance(payload, dict):
        raise RunnerProtocolError('invalid_json')
    return payload


def parse_pending_response(payload: Any) -> list[dict[str, Any]]:
    """校验 runner ``report-pending`` 输出并返回严格升序的日报列表。"""
    if not isinstance(payload, dict):
        raise RunnerProtocolError('invalid_response')
    if payload.get('ok') is not True:
        code = payload.get('error_code')
        category = (
            code if isinstance(code, str) and _ERROR_CODE_RE.fullmatch(code)
            else 'runner_failed'
        )
        raise RunnerProtocolError(category)
    reports_raw = payload.get('reports')
    if not isinstance(reports_raw, list):
        raise RunnerProtocolError('invalid_response')
    reports: list[dict[str, Any]] = []
    previous: str | None = None
    for raw_report in reports_raw:
        try:
            report = validate_report(raw_report)
        except ReportValidationError as exc:
            raise RunnerProtocolError('invalid_report') from exc
        report_id = report['report_id']
        if previous is not None and report_id <= previous:
            raise RunnerProtocolError('reports_order')
        previous = report_id
        reports.append(report)
    return reports


@dataclass(frozen=True)
class AckResult:
    outcome: str  # acked | done | conflict | rejected | unknown
    error_code: str = ''
    idempotent_replay: bool = False
    delivered_at: str = ''


def parse_ack_response(
    payload: Any,
    report_id: str,
    message_ids: Any,
) -> AckResult:
    """解析 runner ``report-ack`` 输出并校验与本地记录完全一致。"""
    if not isinstance(payload, dict):
        raise RunnerProtocolError('invalid_response')
    if payload.get('ok') is True:
        if payload.get('report_id') != report_id:
            raise RunnerProtocolError('ack_mismatch')
        raw_ids = payload.get('message_ids')
        if (
            not isinstance(raw_ids, list)
            or not 1 <= len(raw_ids) <= MAX_ACK_MESSAGE_IDS
            or any(
                type(value) is not int or value == 0 or abs(value) > MAX_MESSAGE_ID
                for value in raw_ids
            )
        ):
            raise RunnerProtocolError('ack_mismatch')
        if raw_ids != list(message_ids):
            raise RunnerProtocolError('ack_mismatch')
        replay = payload.get('idempotent_replay')
        if type(replay) is not bool:
            raise RunnerProtocolError('invalid_response')
        delivered_at = payload.get('delivered_at')
        if _parse_iso_z(delivered_at) is None:
            raise RunnerProtocolError('invalid_response')
        return AckResult(
            outcome='acked',
            idempotent_replay=replay,
            delivered_at=delivered_at,
        )
    if payload.get('ok') is not False:
        raise RunnerProtocolError('invalid_response')
    outcome = payload.get('outcome')
    uncertain = payload.get('uncertain')
    raw_code = payload.get('error_code')
    code = (
        raw_code
        if isinstance(raw_code, str) and _ERROR_CODE_RE.fullmatch(raw_code)
        else ''
    )
    if outcome == 'rejected' and uncertain is False:
        if code in ('REPORT_NOT_FOUND', 'REPORT_NOT_PENDING'):
            return AckResult(outcome='done', error_code=code)
        if code == 'ACK_CONFLICT':
            return AckResult(outcome='conflict', error_code=code)
        return AckResult(outcome='rejected', error_code=code or 'UNKNOWN')
    if outcome == 'unknown' or uncertain is True:
        return AckResult(outcome='unknown', error_code=code or 'HOST_OPERATION_FAILED')
    # 未分类的 ok=false（如 runner 内部错误）按拒绝/暂时失败处理，由插件退避。
    return AckResult(outcome='rejected', error_code=code or 'UNKNOWN')
