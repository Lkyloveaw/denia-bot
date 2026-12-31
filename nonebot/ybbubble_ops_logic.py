"""Ybbubble-Ops 插件纯逻辑：名单/封禁指令解析、受信本地 runner 调用与审计。

本模块故意不 import nonebot / muicebot，便于单测。仓库不包含任何部署环境
的群号、内部地址或运维接口细节：全部由部署机本地 env 与受信任 runner 提供。

runner 契约（管理员放在仓库外、不可由提交者控制的位置）：
- 调用：``<python> -I <runner> list``
        ``<python> -I <runner> search <昵称关键字>``
        ``<python> -I <runner> lookup <用户 ID>``
        ``<python> -I <runner> grant <用户 ID> <原因> <幂等键>``
        ``<python> -I <runner> revoke <用户 ID> <原因> <幂等键>``
        ``<python> -I <runner> ban <用户 ID> <到期时间 ISO UTC|-|永久> <原因> <幂等键>``
        ``<python> -I <runner> unban <用户 ID> <原因> <幂等键>``
        ``<python> -I <runner> ban-list [用户 ID]``
- 封禁类动作（ban/unban/ban-list）的 runner 成功输出透传平台 ybb-policy-v1
  响应并加 ``"ok": true``：ban/unban 含 ``protocol``、``action``
  （``account-ban``/``account-unban``）、``outcome: "applied"``、
  ``idempotent_replay``（bool）、``operation_id``（非空字符串）、``ban``
  （``ban_id``、``eims_user_id``、``reason``、``created_at``、``expires_at``、
  ``lifted_at``，可选 ``created_by``/``lifted_by``/``lift_reason``）以及
  ``revoked_sessions``/``revoked_tickets``（ban 必有，unban 可选），可选
  ``target_profile``；ban-list 含 ``action: "account-ban-list"``、
  ``outcome: "ok"``、``items``（封禁记录数组）、``total``（非负整数）、
  ``active_only``（bool），可选 ``target_profile``。
  失败时输出 ``{"ok": false, "error": "...", "outcome": "rejected"|"unknown",
  "error_code": "...", "uncertain": bool}``：``rejected`` 为明确拒绝不重试，
  ``unknown``/超时/非法输出按结果未知处理并保留原幂等键重试。
  封禁类响应严格校验，不复用旧 dev 名单快照校验器。
- 退出 0 并向 stdout 输出一个 JSON 对象：
  - ``{"ok": true, ...}``：list 返回 ``items``（升序去重整数列表）与 ``revision``
    （非负整数），可选 ``gate_enabled``（bool）和 ``dev_tester_profiles``（数组，顺序
    与 ``items`` 一致或按 ``eims_user_id`` 映射，元素为
    ``{"eims_user_id": int, "voice_name": str, "character_name": str}``，昵称可为空串）；
    search 返回 ``items``（候选账号列表，每项含 ``user_id``、``nickname``、
    ``character_name``、``eligible``、``already_tester``）、``total``（非负整数）、
    ``truncated``（bool），可选 ``gate_enabled``；lookup 返回昵称资料，可为
    ``{"profile": {...}}`` 或与 ``profile`` 同字段的顶层对象，元素字段为
    ``eims_user_id``、``voice_name``、``character_name``（兼容字段别名
    ``user_id``/``nickname``，也兼容原样透传服务端 ``action: "dev-lookup"`` 响应）；
    grant/revoke 另返回 ``written_revision``、``superseded``（bool）、``operation_id``
    （非空字符串）、``revoked_sessions``、``revoked_tickets``，可选
    ``gate_enabled``、``dev_tester_profiles``（同 list）与 ``target_profile``
    （``{"eims_user_id": int, "voice_name": str, "character_name": str}``）。
  - ``{"ok": false, "error": "...", "uncertain": true|false}``：失败；``uncertain``
    表示变更结果未知，可用同一幂等键和参数重试。
- 启动失败/非零退出/非法输出或超时对 grant/revoke 视为结果未知；lookup 失败、超时
  或旧 runner 不支持该动作时仅表示暂无昵称，调用方回退显示用户 ID。
- 所有 ``dev_tester_profiles``/``target_profile``/lookup 字段均为可选扩展，旧 runner
  只返回 ``items``/``revision`` 或变更确认字段时保持完全兼容。
- 展示字段（``voice_name`` 优先，空则 ``character_name``）已做控制字符清理与长度限制。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_USER_ID = 2_147_483_647
MAX_TIMESTAMP = 253402300799
MAX_REASON_LENGTH = 200
MAX_BAN_REASON_LENGTH = 500
MIN_BAN_DAYS = 1
MAX_BAN_DAYS = 3650
MAX_BAN_LIST_DISPLAY = 10
MAX_LIST_REASON_DISPLAY = 80
MAX_SEARCH_QUERY = 64
MAX_SEARCH_RESULTS = 20
CONFIRM_TTL_SECONDS = 60
RETRY_TTL_SECONDS = 600
DEFAULT_TIMEOUT = 120
LOOKUP_TIMEOUT = 15
LIST = 'list'
SEARCH = 'search'
LOOKUP = 'lookup'
GRANT = 'grant'
REVOKE = 'revoke'
BAN = 'ban'
UNBAN = 'unban'
BAN_LIST = 'ban-list'
CONFIRM = 'confirm'
SELECT = 'select'
MUTATION_ACTIONS = (GRANT, REVOKE, BAN, UNBAN)
ACCOUNT_MUTATION_ACTIONS = (BAN, UNBAN)
ACCOUNT_ACTIONS = (BAN, UNBAN, BAN_LIST)
ERROR_CODE_MESSAGES = {
    'VALIDATION_ERROR': '请求参数无效',
    'FORBIDDEN': '无权执行该封禁操作',
    'ACCOUNT_NOT_FOUND': '目标账号不存在',
    'ACCOUNT_ALREADY_BANNED': '账号当前已被封禁',
    'ACCOUNT_BAN_NOT_FOUND': '未找到有效的封禁记录',
    'IDEMPOTENCY_KEY_CONFLICT': '幂等键与已有操作冲突',
}
AUDIT_PATH = Path(__file__).resolve().parent / 'data' / 'ybbubble_ops_audit.jsonl'

USAGE = (
    'Ybbubble 运维命令（仅限指定群）\n'
    '测试名单（群成员可用）：\n'
    '  .ops dev list — 查看测试人员名单\n'
    '  .ops dev add <用户 ID|昵称> <原因> — 添加测试人员\n'
    '  .ops dev select <序号> — 选择昵称搜索候选\n'
    '  .ops dev remove <用户 ID> <原因> — 移除测试人员\n'
    '账号封禁（群成员可用）：\n'
    '  .ops ban <用户 ID|昵称> <原因> --days <1-3650>\n'
    '  .ops ban <用户 ID|昵称> <原因> --permanent\n'
    '  .ops ban select <序号> — 选择封禁昵称搜索候选（.ops select <序号> 亦可）\n'
    '  .ops unban <用户 ID|昵称> <原因>\n'
    '  .ops unban select <序号> — 选择解封昵称搜索候选（.ops select <序号> 亦可）\n'
    '  .ops ban list [用户 ID]\n'
    '确认：\n'
    '  .ops confirm — 确认待处理操作（60 秒内，仅本人）\n'
    '  .ops dev confirm — 同上（兼容旧写法）\n'
    '添加/移除/封禁/解封需预览后二次确认；'
    '结果未知时封禁/解封可在 600 秒内用 .ops confirm 重试。'
)
BUSY_TEXT = '已有 Ybbubble-Ops 操作正在执行，请稍后再试。'
CONFIRM_EXPIRED_TEXT = (
    '没有待确认的操作，或确认已超时（60 秒）。请重新发送 .ops dev add/remove 或 '
    '.ops ban/unban 命令。'
)
SELECTION_EXPIRED_TEXT = (
    '没有待选择的搜索结果，或选择已超时（60 秒）。'
    '请重新发送 .ops dev add <昵称> <原因>、'
    '.ops ban <昵称> <原因> --days/--permanent 或 .ops unban <昵称> <原因> 搜索。'
)

_KEY_RE = re.compile(r'[A-Za-z0-9._:-]{1,128}')
# 控制字符与 Unicode 行分隔符：拒绝进入 reason，展示字段替换为空格，避免伪造行/污染 JSONL。
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f\x85\u2028\u2029]')
_REDACTIONS = (
    (re.compile(r'(?i)(token|password|passwd|secret|authorization|api[_-]?key)\s*[=:]\s*\S+'), r'\1=[redacted]'),
    (re.compile(r'(?i)(bearer|basic)\s+\S+'), r'\1 [redacted]'),
    (re.compile(r'(?i)(--ssh|-i|-o)\s+\S+'), r'\1 [redacted]'),
    (re.compile(r'(?i)\bssh\s+(?:-[^\s]+\s+)*[^\s]+'), 'ssh [redacted]'),
    (re.compile(r'https?://\S+'), '[url]'),
    (re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b'), '[ip]'),
    (re.compile(r'\b[\w.+-]+@[\w.-]+\b'), '[host]'),
    (re.compile(r'(?<![\w:])/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+'), '[path]'),
    (re.compile(r'(?i)\b[A-Za-z]:\\[^\s]+'), '[path]'),
    (re.compile(r'\b[A-Za-z0-9/_+=.-]{32,}\b'), '[redacted]'),
)
_TOKEN_RE = re.compile(r'\S+')
_BAN_PERMANENT_FLAG = '--permanent'
_BAN_DAYS_FLAG = '--days'

_LIST_WORDS = frozenset({'list', 'show', 'ls', '查看', '列表', '名单'})
_ADD_WORDS = frozenset({'add', 'grant', '添加', '加入'})
_REMOVE_WORDS = frozenset({'remove', 'revoke', 'del', 'delete', '移除', '删除', '撤销'})
_CONFIRM_WORDS = frozenset({'confirm', 'ok', '确认'})
_SELECT_WORDS = frozenset({'select', 'pick', 'choose', '选择', '选'})


KIND_ANY = 'any'


@dataclass(frozen=True)
class Request:
    action: str
    user_id: int | None = None
    reason: str = ''
    query: str = ''
    index: int | None = None
    expires_at: int | None = None
    permanent: bool = False
    days: int | None = None
    kind: str = ''


@dataclass(frozen=True)
class Profile:
    user_id: int
    voice_name: str = ''
    character_name: str = ''


@dataclass(frozen=True)
class Operator:
    qq_id: str
    nickname: str = ''
    card: str = ''


@dataclass(frozen=True)
class RunResult:
    ok: bool
    action: str
    data: dict | None = None
    error: str = ''
    returncode: int | None = None
    superseded: bool = False
    uncertain: bool = False
    raw_stderr: str = ''


@dataclass
class PendingOperation:
    request: Request
    key: str | None = None
    nickname: str = ''


@dataclass(frozen=True)
class SearchSelection:
    query: str
    reason: str
    candidates: tuple[dict, ...]
    action: str = GRANT
    days: int | None = None
    permanent: bool = False


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _word(value: str) -> str:
    return value.lower() if value.isascii() else value


def clean_display(value: object, limit: int = 200) -> str:
    """清理昵称/名片里的控制字符与行分隔符并限制长度。"""
    return _CONTROL_RE.sub(' ', str(value or '')).strip()[:limit]


def redact_sensitive(value: object) -> str:
    """脱敏日志/错误文本中的 token、SSH 参数、URL、IP 与主机名。"""
    text = _CONTROL_RE.sub(' ', str(value or ''))
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def sanitize_log_text(value: object, limit: int = 400) -> str:
    """本地日志用：脱敏后截断，避免原始 stderr 泄漏细节。"""
    text = redact_sensitive(value).strip()
    if len(text) > limit:
        return text[:limit] + '…'
    return text


def _profile_from_mapping(value: object) -> Profile | None:
    """规范化昵称资料；缺失 voice/character 回退空串，兼容别名并清洗控制字符。"""
    if not isinstance(value, dict):
        return None
    uid = value.get('eims_user_id')
    if uid is None:
        uid = value.get('user_id')
    if type(uid) is not int or not 1 <= uid <= MAX_USER_ID:
        return None
    voice_name = value.get('voice_name')
    if voice_name is None:
        voice_name = value.get('nickname')
    character_name = value.get('character_name')
    if not isinstance(voice_name, str):
        voice_name = ''
    if not isinstance(character_name, str):
        character_name = ''
    return Profile(
        uid,
        clean_display(voice_name, 192),
        clean_display(character_name, 128),
    )


def profile_nickname(profile: Profile | None) -> str:
    """优先 voice_name，空则回退 character_name；两者皆空返回空串。"""
    if profile is None:
        return ''
    return clean_display(profile.voice_name, 192) or clean_display(profile.character_name, 128)


def _profiles_by_id(data: object) -> dict[int, Profile]:
    if not isinstance(data, dict):
        return {}
    raw = data.get('dev_tester_profiles')
    if not isinstance(raw, list):
        return {}
    profiles: dict[int, Profile] = {}
    for item in raw:
        profile = _profile_from_mapping(item)
        if profile is not None:
            profiles.setdefault(profile.user_id, profile)
    return profiles


def _lookup_profile_from_data(data: object) -> Profile | None:
    if not isinstance(data, dict):
        return None
    for key in ('profile', 'target_profile'):
        if key in data:
            return _profile_from_mapping(data[key])
    for key in ('result', 'data'):
        if isinstance(data.get(key), dict):
            return _profile_from_mapping(data[key])
    return _profile_from_mapping(data)


def lookup_profile(result: RunResult | None, user_id: int | None = None) -> Profile | None:
    """从 lookup 结果提取已校验的昵称资料；失败、格式不符或 ID 不匹配返回 None。"""
    if result is None or not result.ok or result.action != LOOKUP:
        return None
    profile = _lookup_profile_from_data(result.data)
    if profile is None or (user_id is not None and profile.user_id != user_id):
        return None
    return profile


def target_nickname(result: RunResult | None, user_id: int | None, fallback: str = '') -> str:
    """优先取变更响应 target_profile 的昵称，缺省回退调用方已知昵称。"""
    if result is not None and result.ok and user_id is not None and isinstance(result.data, dict):
        profile = _profile_from_mapping(result.data.get('target_profile'))
        if profile is not None and profile.user_id == user_id:
            name = profile_nickname(profile)
            if name:
                return name
    return clean_display(fallback, 192)


def account_label(user_id: int | None, nickname: str = '') -> str:
    """统一展示：有昵称时 `昵称（用户 ID=...）`，无昵称回退 ID。"""
    name = clean_display(nickname, 192)
    if name and user_id is not None:
        return f'{name}（用户 ID={user_id}）'
    return f'用户 ID={user_id}'


def parse_user_id(value: str) -> int | None:
    text = (value or '').strip()
    if not re.fullmatch(r'[1-9][0-9]{0,9}', text):
        return None
    number = int(text)
    return number if number <= MAX_USER_ID else None


def normalize_reason(value: str, limit: int = MAX_REASON_LENGTH) -> str | None:
    if not isinstance(value, str):
        return None
    reason = value.strip()
    if not 1 <= len(reason) <= limit or _CONTROL_RE.search(reason):
        return None
    return reason


def normalize_ban_reason(value: str) -> str | None:
    return normalize_reason(value, MAX_BAN_REASON_LENGTH)


def normalize_search_query(value: str) -> str | None:
    if not isinstance(value, str):
        return None
    query = value.strip()
    if not 1 <= len(query) <= MAX_SEARCH_QUERY or _CONTROL_RE.search(query):
        return None
    return query


def parse_selection_index(value: str) -> int | None:
    text = (value or '').strip()
    if not re.fullmatch(r'[1-9][0-9]{0,2}', text):
        return None
    return int(text)


def _split_target_reason(rest: str) -> tuple[str, str, bool] | None:
    """Split `<目标> <原因>`; quoted targets may contain spaces."""
    text = (rest or '').strip()
    if not text:
        return None
    if text[0] in ('"', "'"):
        quote = text[0]
        end = text.find(quote, 1)
        if end == -1:
            return None
        target = text[1:end]
        remainder = text[end + 1:]
        if remainder and not remainder[0].isspace():
            return None
        reason = normalize_reason(remainder)
        return (target, reason, True) if reason is not None else None
    parts = text.split(None, 1)
    if len(parts) != 2:
        return None
    reason = normalize_reason(parts[1])
    return (parts[0], reason, False) if reason is not None else None


def _timestamp(now: datetime | float | int | None) -> int:
    if now is None:
        return int(time.time())
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return int(now.timestamp())
    return int(now)


def iso_utc(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def make_ban_request(
    user_id: int,
    reason: str,
    *,
    days: int | None = None,
    permanent: bool = False,
    now: datetime | float | int | None = None,
) -> Request | None:
    """构造封禁 Request：永久或按 days 从现在计算 expires_at；参数非法返回 None。"""
    if type(user_id) is not int or not 1 <= user_id <= MAX_USER_ID:
        return None
    normalized = normalize_ban_reason(reason)
    if normalized is None:
        return None
    if permanent:
        if days is not None:
            return None
        return Request(BAN, user_id, normalized, permanent=True)
    if type(days) is not int or not MIN_BAN_DAYS <= days <= MAX_BAN_DAYS:
        return None
    expires_at = _timestamp(now) + days * 86400
    if not 1 <= expires_at <= MAX_TIMESTAMP:
        return None
    return Request(BAN, user_id, normalized, expires_at=expires_at, days=days)


def _split_ban_target_rest(rest: str) -> tuple[str, str, bool] | None:
    """拆分 `<目标> <原因与时长>`；带引号的目标（昵称）可含空格。"""
    text = (rest or '').strip()
    if not text:
        return None
    if text[0] in ('"', "'"):
        quote = text[0]
        end = text.find(quote, 1)
        if end == -1:
            return None
        target = text[1:end]
        remainder = text[end + 1:]
        if remainder and not remainder[0].isspace():
            return None
        remainder = remainder.strip()
        return (target, remainder, True) if remainder else None
    parts = text.split(None, 1)
    if len(parts) != 2:
        return None
    return parts[0], parts[1], False


def _split_ban_reason_mode(text: str) -> tuple[str, int | None, bool] | None:
    remainder = (text or '').strip()
    tokens = list(_TOKEN_RE.finditer(remainder))
    flags = [
        (index, match.group())
        for index, match in enumerate(tokens)
        if match.group() in (_BAN_PERMANENT_FLAG, _BAN_DAYS_FLAG)
    ]
    if len(flags) != 1:
        return None
    index, flag = flags[0]
    if flag == _BAN_PERMANENT_FLAG:
        if index != len(tokens) - 1:
            return None
        reason_end = tokens[index].start()
        permanent = True
        days = None
    else:
        if index != len(tokens) - 2:
            return None
        days_text = tokens[index + 1].group()
        if not re.fullmatch(r'[1-9][0-9]{0,3}', days_text):
            return None
        days = int(days_text)
        if not MIN_BAN_DAYS <= days <= MAX_BAN_DAYS:
            return None
        reason_end = tokens[index].start()
        permanent = False
    reason = normalize_ban_reason(remainder[:reason_end])
    if reason is None:
        return None
    return reason, days, permanent


def _parse_ban_request(rest: str, now: datetime | float | int | None) -> Request | None:
    """解析 `<用户 ID|昵称> <原因> --days N|--permanent`。

    纯数字目标走用户 ID 直连封禁（非法 ID 直接拒绝，不当作昵称搜索）；其他目标
    或带引号目标返回 kind=ban 的昵称搜索请求，由插件搜索候选后选择再构造 BAN Request。
    """
    split = _split_ban_target_rest(rest)
    if split is None:
        return None
    target, mode_text, quoted = split
    parsed_mode = _split_ban_reason_mode(mode_text)
    if parsed_mode is None:
        return None
    reason, days, permanent = parsed_mode
    if not quoted and re.fullmatch(r'[+-]?[0-9]+', target):
        user_id = parse_user_id(target)
        if user_id is None:
            return None
        return make_ban_request(
            user_id, reason, days=days, permanent=permanent, now=now,
        )
    query = normalize_search_query(target)
    if query is None:
        return None
    return Request(
        SEARCH, reason=reason, query=query,
        permanent=permanent, days=days, kind=BAN,
    )


def _parse_unban_request(rest: str) -> Request | None:
    """解析 `<用户 ID|昵称> <原因>`；纯数字按 ID 解析，否则返回 kind=unban 昵称搜索。"""
    split = _split_ban_target_rest(rest)
    if split is None:
        return None
    target, remainder, quoted = split
    reason = normalize_ban_reason(remainder)
    if reason is None:
        return None
    if not quoted and re.fullmatch(r'[+-]?[0-9]+', target):
        user_id = parse_user_id(target)
        if user_id is None:
            return None
        return Request(UNBAN, user_id, reason)
    query = normalize_search_query(target)
    if query is None:
        return None
    return Request(SEARCH, reason=reason, query=query, kind=UNBAN)


def _parse_ban_list_request(rest: str) -> Request | None:
    parts = (rest or '').split()
    if not parts or _word(parts[0]) != 'list' or len(parts) > 2:
        return None
    if len(parts) == 1:
        return Request(BAN_LIST)
    user_id = parse_user_id(parts[1])
    return Request(BAN_LIST, user_id) if user_id is not None else None


def parse_command(
    raw: str, *, now: datetime | float | int | None = None
) -> Request | None:
    """解析 `.ops` 后面的文本：dev 名单命令与 ban/unban/ban list 封禁命令。"""
    text = (raw or '').strip()
    if not text:
        return None
    head = text.split(None, 1)
    first = _word(head[0])
    remainder = head[1] if len(head) > 1 else ''
    if first == 'confirm':
        return Request(CONFIRM) if not remainder else None
    if first == 'unban':
        tokens = remainder.split(None, 1)
        if not tokens:
            return None
        if _word(tokens[0]) == 'select':
            tail = remainder.split(None, 2)
            if len(tail) != 2:
                return None
            index = parse_selection_index(tail[1])
            return Request(SELECT, index=index, kind=UNBAN) if index is not None else None
        return _parse_unban_request(remainder)
    if first == 'ban':
        tokens = remainder.split(None, 1)
        if not tokens:
            return None
        verb = _word(tokens[0])
        if verb == 'list':
            return _parse_ban_list_request(remainder)
        if verb == 'select':
            tail = remainder.split(None, 2)
            if len(tail) != 2:
                return None
            index = parse_selection_index(tail[1])
            return Request(SELECT, index=index, kind=BAN) if index is not None else None
        return _parse_ban_request(remainder, now)
    if first == 'select':
        parts = text.split(None, 2)
        if len(parts) != 2:
            return None
        index = parse_selection_index(parts[1])
        return Request(SELECT, index=index, kind=KIND_ANY) if index is not None else None
    if first != 'dev':
        return None
    parts = text.split(None, 2)
    if len(parts) < 2 or _word(parts[0]) != 'dev':
        return None
    verb = _word(parts[1])
    if verb in _CONFIRM_WORDS:
        return Request(CONFIRM) if len(parts) == 2 else None
    if verb in _LIST_WORDS:
        return Request(LIST) if len(parts) == 2 else None
    if verb in _SELECT_WORDS:
        if len(parts) != 3:
            return None
        index = parse_selection_index(parts[2])
        return Request(SELECT, index=index) if index is not None else None
    if verb in _ADD_WORDS or verb in _REMOVE_WORDS:
        if len(parts) != 3:
            return None
        split = _split_target_reason(parts[2])
        if split is None:
            return None
        target, reason, quoted = split
        if verb in _REMOVE_WORDS:
            if quoted:
                return None
            user_id = parse_user_id(target)
            return Request(REVOKE, user_id, reason) if user_id is not None else None
        if quoted:
            query = normalize_search_query(target)
            return Request(SEARCH, reason=reason, query=query) if query is not None else None
        if re.fullmatch(r'[+-]?[0-9]+', target):
            user_id = parse_user_id(target)
            return Request(GRANT, user_id, reason) if user_id is not None else None
        query = normalize_search_query(target)
        return Request(SEARCH, reason=reason, query=query) if query is not None else None
    return None


def parse_allowed_group(value: str) -> int | None:
    text = (value or '').strip()
    if not re.fullmatch(r'[1-9][0-9]{4,19}', text):
        return None
    return int(text)


def runner_error(runner: str, python: str = '') -> str | None:
    """返回 runner 配置问题；可用时返回 None。runner 必须是管理员配置的绝对 .py 文件。"""
    if not runner:
        return '未配置 QQBOT_OPS_RUNNER'
    path = Path(runner)
    if not path.is_absolute() or path.suffix != '.py' or not path.is_file():
        return 'QQBOT_OPS_RUNNER 必须是存在的绝对 .py 路径'
    if python is not None and not isinstance(python, str):
        return 'QQBOT_OPS_PYTHON 配置无效'
    return None


def config_error(runner: str, allowed_group: str, python: str = '') -> str | None:
    problem = runner_error(runner, python)
    if problem:
        return problem
    if parse_allowed_group(allowed_group) is None:
        return '未配置有效的 QQBOT_OPS_ALLOWED_GROUP'
    return None


def build_runner_argv(
    python: str, runner: str, request: Request, *, key: str | None = None
) -> list[str]:
    """拼出唯一的、不经过 shell 的参数数组；不合法输入抛 ValueError。"""
    argv = [python or sys.executable, '-I', str(runner)]
    if request.action == LIST:
        if request.user_id is not None or request.reason or request.query or request.index is not None:
            raise ValueError('list request takes no target')
        argv.append('list')
        return argv
    if request.action == SEARCH:
        if request.user_id is not None or request.index is not None:
            raise ValueError('search request takes a query only')
        query = normalize_search_query(request.query)
        if query is None:
            raise ValueError('invalid search query')
        argv.extend(('search', query))
        return argv
    if request.action == LOOKUP:
        if request.user_id is None or not 1 <= request.user_id <= MAX_USER_ID:
            raise ValueError('invalid user id')
        if request.reason or request.query or request.index is not None:
            raise ValueError('lookup request takes a user id only')
        argv.extend(('lookup', str(request.user_id)))
        return argv
    if request.action in (GRANT, REVOKE):
        if request.user_id is None or not 1 <= request.user_id <= MAX_USER_ID:
            raise ValueError('invalid user id')
        reason = normalize_reason(request.reason)
        if reason is None:
            raise ValueError('invalid reason')
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise ValueError('invalid operation key')
        argv.extend((request.action, str(request.user_id), reason, key))
        return argv
    if request.action == BAN:
        if request.user_id is None or not 1 <= request.user_id <= MAX_USER_ID:
            raise ValueError('invalid user id')
        if request.query or request.index is not None:
            raise ValueError('ban request takes a user id and reason only')
        reason = normalize_ban_reason(request.reason)
        if reason is None:
            raise ValueError('invalid reason')
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise ValueError('invalid operation key')
        if request.permanent:
            if request.expires_at is not None:
                raise ValueError('permanent ban takes no expires_at')
            expires = '-'
        else:
            if type(request.expires_at) is not int or not 1 <= request.expires_at <= MAX_TIMESTAMP:
                raise ValueError('invalid expires_at')
            expires = iso_utc(request.expires_at)
        argv.extend((BAN, str(request.user_id), expires, reason, key))
        return argv
    if request.action == UNBAN:
        if request.user_id is None or not 1 <= request.user_id <= MAX_USER_ID:
            raise ValueError('invalid user id')
        if request.query or request.index is not None:
            raise ValueError('unban request takes a user id and reason only')
        if request.permanent or request.expires_at is not None:
            raise ValueError('unban takes no expiry')
        reason = normalize_ban_reason(request.reason)
        if reason is None:
            raise ValueError('invalid reason')
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise ValueError('invalid operation key')
        argv.extend((UNBAN, str(request.user_id), reason, key))
        return argv
    if request.action == BAN_LIST:
        if (
            request.reason or request.query or request.index is not None
            or request.permanent or request.expires_at is not None
        ):
            raise ValueError('ban-list request takes an optional user id only')
        if key is not None:
            raise ValueError('ban-list takes no operation key')
        if request.user_id is not None:
            if not 1 <= request.user_id <= MAX_USER_ID:
                raise ValueError('invalid user id')
            argv.extend((BAN_LIST, str(request.user_id)))
        else:
            argv.append(BAN_LIST)
        return argv
    raise ValueError(f'unsupported action: {request.action}')


def new_key(action: str, *, now: datetime | None = None, token: str | None = None) -> str:
    if action not in (GRANT, REVOKE, BAN, UNBAN):
        raise ValueError('operation key only applies to mutations')
    stamp = (now or datetime.now(timezone.utc)).strftime('%Y%m%dT%H%M%SZ')
    nonce = token or uuid.uuid4().hex[:12]
    key = f'qqbot-{action}-{stamp}-{nonce}'
    if not _KEY_RE.fullmatch(key):
        raise ValueError('generated key invalid')
    return key


def _valid_base(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    items = data.get('items')
    revision = data.get('revision')
    gate = data.get('gate_enabled')
    return (
        isinstance(items, list)
        and all(type(uid) is int and 1 <= uid <= MAX_USER_ID for uid in items)
        and items == sorted(set(items))
        and type(revision) is int and revision >= 0
        and (gate is None or type(gate) is bool)
    )


def valid_list_result(data: object) -> bool:
    return isinstance(data, dict) and _valid_base(data)


def _valid_candidate(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    uid = item.get('user_id')
    nickname = item.get('nickname')
    character_name = item.get('character_name')
    return (
        type(uid) is int and 1 <= uid <= MAX_USER_ID
        and isinstance(nickname, str) and len(nickname) <= 192
        and not _CONTROL_RE.search(nickname)
        and isinstance(character_name, str) and len(character_name) <= 128
        and not _CONTROL_RE.search(character_name)
        and type(item.get('eligible')) is bool
        and type(item.get('already_tester')) is bool
    )


def valid_search_result(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    items = data.get('items')
    total = data.get('total')
    truncated = data.get('truncated')
    gate = data.get('gate_enabled')
    return (
        isinstance(items, list)
        and len(items) <= MAX_SEARCH_RESULTS
        and all(_valid_candidate(item) for item in items)
        and len({item['user_id'] for item in items}) == len(items)
        and type(total) is int and total >= len(items)
        and type(truncated) is bool and truncated == (total > len(items))
        and (gate is None or type(gate) is bool)
    )


def valid_mutation_result(data: object) -> bool:
    return (
        isinstance(data, dict)
        and _valid_base(data)
        and isinstance(data.get('operation_id'), str)
        and bool(data['operation_id'].strip())
        and type(data.get('superseded')) is bool
        and all(
            type(data.get(field)) is int and data[field] >= 0
            for field in ('written_revision', 'revoked_sessions', 'revoked_tickets')
        )
    )


def valid_lookup_result(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    ok_flag = data.get('ok')
    return (
        (
            ok_flag is True
            or (ok_flag is None and data.get('action') in ('dev-lookup', LOOKUP))
        )
        and _lookup_profile_from_data(data) is not None
    )


def _valid_operator_parts(typ: object, ident: object, tier: object) -> bool:
    return (
        isinstance(typ, str) and 0 < len(typ) <= 16 and not _CONTROL_RE.search(typ)
        and isinstance(ident, str) and 0 < len(ident) <= 128 and not _CONTROL_RE.search(ident)
        and (
            tier is None
            or (isinstance(tier, str) and len(tier) <= 16 and not _CONTROL_RE.search(tier))
        )
    )


def _valid_operator_ref(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return _valid_operator_parts(value.get('type'), value.get('id'), value.get('tier'))


def _valid_flat_operator_fields(item: dict, prefix: str) -> bool:
    """兼容平台扁平操作者字段：`<prefix>_type`/`<prefix>_id`/`<prefix>_tier`。"""
    keys = (prefix + '_type', prefix + '_id', prefix + '_tier')
    if not any(key in item and item[key] is not None for key in keys):
        return True
    return _valid_operator_parts(
        item.get(prefix + '_type'),
        item.get(prefix + '_id'),
        item.get(prefix + '_tier'),
    )


def _record_operator_ref(item: dict, field: str) -> dict | None:
    """优先取嵌套对象 `created_by`/`lifted_by`，回退扁平字段。"""
    value = item.get(field)
    if isinstance(value, dict):
        return value
    typ = item.get(field + '_type')
    ident = item.get(field + '_id')
    if isinstance(typ, str) and isinstance(ident, str):
        tier = item.get(field + '_tier')
        return {'type': typ, 'id': ident, 'tier': tier if isinstance(tier, str) else None}
    return None


def valid_ban_record(item: object, *, user_id: int | None = None) -> bool:
    """校验平台封禁记录；必填字段严格检查，可选展示/操作者字段存在时也校验。"""
    if not isinstance(item, dict):
        return False
    ban_id = item.get('ban_id')
    uid = item.get('eims_user_id')
    reason = item.get('reason')
    created_at = item.get('created_at')
    expires_at = item.get('expires_at')
    lifted_at = item.get('lifted_at')
    if not (
        isinstance(ban_id, str)
        and 0 < len(ban_id) <= 64
        and ban_id.strip() == ban_id
        and not _CONTROL_RE.search(ban_id)
        and type(uid) is int and 1 <= uid <= MAX_USER_ID
        and (user_id is None or uid == user_id)
        and isinstance(reason, str)
        and 1 <= len(reason) <= MAX_BAN_REASON_LENGTH
        and bool(reason.strip())
        and not _CONTROL_RE.search(reason)
        and type(created_at) is int and 0 <= created_at <= MAX_TIMESTAMP
        and (
            expires_at is None
            or (type(expires_at) is int and created_at < expires_at <= MAX_TIMESTAMP)
        )
        and (
            lifted_at is None
            or (type(lifted_at) is int and created_at <= lifted_at <= MAX_TIMESTAMP)
        )
    ):
        return False
    for field in ('created_by', 'lifted_by'):
        if field in item and item[field] is not None and not _valid_operator_ref(item[field]):
            return False
        if not _valid_flat_operator_fields(item, field):
            return False
    lift_reason = item.get('lift_reason')
    if lift_reason is not None and not (
        isinstance(lift_reason, str)
        and len(lift_reason) <= MAX_BAN_REASON_LENGTH
        and not _CONTROL_RE.search(lift_reason)
    ):
        return False
    return True


def _valid_account_common(data: object, action_name: str, outcome_name: str) -> bool:
    if not isinstance(data, dict):
        return False
    return (
        data.get('ok') is True
        and data.get('protocol') == 'ybb-policy-v1'
        and data.get('action') == action_name
        and data.get('outcome') == outcome_name
        and type(data.get('idempotent_replay')) is bool
        and isinstance(data.get('operation_id'), str)
        and 0 < len(data['operation_id']) <= 128
        and bool(data['operation_id'].strip())
        and not _CONTROL_RE.search(data['operation_id'])
    )


def valid_ban_result(data: object, request: Request | None = None) -> bool:
    if not _valid_account_common(data, 'account-ban', 'applied'):
        return False
    if request is not None and request.action != BAN:
        return False
    expected = request.user_id if request is not None else None
    ban = data.get('ban')
    if not valid_ban_record(ban, user_id=expected):
        return False
    # 幂等重放会返回当前行（可能已被解封/归档）；非重放的成功封禁必须未解封。
    if ban.get('lifted_at') is not None and data.get('idempotent_replay') is not True:
        return False
    if request is not None:
        if request.permanent:
            if ban.get('expires_at') is not None:
                return False
        elif request.expires_at is None or ban.get('expires_at') != request.expires_at:
            return False
    return all(
        type(data.get(field)) is int and data[field] >= 0
        for field in ('revoked_sessions', 'revoked_tickets')
    )


def valid_unban_result(data: object, request: Request | None = None) -> bool:
    if not _valid_account_common(data, 'account-unban', 'applied'):
        return False
    if request is not None and request.action != UNBAN:
        return False
    expected = request.user_id if request is not None else None
    ban = data.get('ban')
    if not valid_ban_record(ban, user_id=expected):
        return False
    if ban.get('lifted_at') is None:
        return False
    return all(
        field not in data or (type(data[field]) is int and data[field] >= 0)
        for field in ('revoked_sessions', 'revoked_tickets')
    )


def valid_ban_list_result(data: object, request: Request | None = None) -> bool:
    if not isinstance(data, dict):
        return False
    if request is not None and request.action != BAN_LIST:
        return False
    if not (
        data.get('ok') is True
        and data.get('protocol') == 'ybb-policy-v1'
        and data.get('action') == 'account-ban-list'
        and data.get('outcome') == 'ok'
    ):
        return False
    items = data.get('items')
    total = data.get('total')
    active_only = data.get('active_only')
    if not (
        isinstance(items, list)
        and len(items) <= 200
        and type(total) is int
        and total >= len(items)
        and type(active_only) is bool
    ):
        return False
    expected = request.user_id if request is not None else None
    seen: set[str] = set()
    for item in items:
        if not valid_ban_record(item, user_id=expected):
            return False
        if item['ban_id'] in seen:
            return False
        seen.add(item['ban_id'])
    return True


def parse_runner_output(
    action: str,
    returncode: int,
    stdout: str,
    stderr: str,
    request: Request | None = None,
) -> RunResult:
    data = None
    raw = (stdout or '').strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    raw_err = (stderr or '').strip()[:1000]
    mutation = action in MUTATION_ACTIONS
    if action in ACCOUNT_ACTIONS:
        validator = {
            BAN: valid_ban_result,
            UNBAN: valid_unban_result,
            BAN_LIST: valid_ban_list_result,
        }[action]
        account_mutation = action in ACCOUNT_MUTATION_ACTIONS
        if returncode == 0 and type(data) is dict and data.get('ok') is True and validator(data, request):
            return RunResult(ok=True, action=action, data=data, returncode=returncode)
        if type(data) is dict and data.get('ok') is False:
            error = data.get('error')
            code = data.get('error_code')
            if not (isinstance(error, str) and error.strip()):
                error = ERROR_CODE_MESSAGES.get(code, '') if isinstance(code, str) else ''
            error = error.strip() if isinstance(error, str) and error.strip() else '运维命令执行失败'
            error = sanitize_log_text(error, 500) or '运维命令执行失败'
            outcome = data.get('outcome')
            if outcome == 'rejected':
                uncertain = False
            elif outcome == 'unknown':
                uncertain = account_mutation
            else:
                uncertain = account_mutation and data.get('uncertain') is True
            return RunResult(
                ok=False, action=action, data=data, error=error[:500],
                returncode=returncode, uncertain=uncertain, raw_stderr=raw_err,
            )
        return RunResult(
            ok=False, action=action, error=f'运维命令执行失败（退出码 {returncode}）',
            returncode=returncode, uncertain=account_mutation, raw_stderr=raw_err,
        )
    if returncode == 0 and action == LOOKUP and valid_lookup_result(data):
        return RunResult(ok=True, action=action, data=data, returncode=returncode)
    if type(data) is dict and data.get('ok') is True and returncode == 0:
        if action == LIST and valid_list_result(data):
            return RunResult(ok=True, action=action, data=data, returncode=returncode)
        if action == SEARCH and valid_search_result(data):
            return RunResult(ok=True, action=action, data=data, returncode=returncode)
        if mutation and valid_mutation_result(data):
            return RunResult(
                ok=True, action=action, data=data, superseded=bool(data['superseded']),
                returncode=returncode,
            )
    if type(data) is dict and data.get('ok') is False:
        error = data.get('error')
        error = error.strip() if isinstance(error, str) and error.strip() else '运维命令执行失败'
        error = sanitize_log_text(error, 500) or '运维命令执行失败'
        uncertain = bool(data.get('uncertain')) if mutation else False
        return RunResult(
            ok=False, action=action, error=error[:500], returncode=returncode,
            uncertain=uncertain, raw_stderr=raw_err,
        )
    # 非法或缺失输出：变更操作可能已提交，按结果未知处理（保留同键重试）。
    return RunResult(
        ok=False, action=action, error=f'运维命令执行失败（退出码 {returncode}）',
        returncode=returncode, uncertain=mutation, raw_stderr=raw_err,
    )


def run_runner(
    runner: str,
    request: Request,
    *,
    key: str | None = None,
    python: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> RunResult:
    problem = runner_error(runner)
    if problem:
        return RunResult(ok=False, action=request.action, error=problem)
    try:
        argv = build_runner_argv(python or sys.executable, runner, request, key=key)
    except ValueError as exc:
        return RunResult(ok=False, action=request.action, error=f'参数无效：{exc}')
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        if request.action in ACCOUNT_MUTATION_ACTIONS:
            message = '请求超时或结果未知，请先用 .ops ban list 核对封禁状态，再决定是否重试。'
        elif request.action == BAN_LIST:
            message = '查询超时，请稍后重试。'
        else:
            message = '请求超时或结果未知，请先用 .ops dev list 确认当前名单。'
        return RunResult(
            ok=False,
            action=request.action,
            error=message,
            uncertain=request.action in MUTATION_ACTIONS,
        )
    except OSError:
        return RunResult(
            ok=False,
            action=request.action,
            error='无法启动运维 runner，请管理员检查 QQBOT_OPS_RUNNER / QQBOT_OPS_PYTHON。',
        )
    return parse_runner_output(
        request.action, proc.returncode, proc.stdout, proc.stderr, request=request
    )


def _profile_account_label(user_id: int, profile: Profile | None) -> str:
    if profile is None:
        return f'用户 ID={user_id}'
    name = profile_nickname(profile) or '（无昵称）'
    return f'{name}（用户 ID={user_id}）'


def _ids(values: object, profiles: dict[int, Profile] | None = None) -> str:
    if not isinstance(values, list) or not values:
        return '（空）'
    if profiles:
        return '、'.join(
            account_label(value, profile_nickname(profiles.get(value))) for value in values
        )
    return '、'.join(str(value) for value in values)


def _failure(prefix: str, error: str) -> str:
    error = (error or '').strip() or '未知错误'
    if error.startswith('操作未完成') or error.startswith(prefix):
        return error
    return f'{prefix}：{error}'


def format_list_result(result: RunResult) -> str:
    if not result.ok:
        return _failure('查询失败', result.error)
    data = result.data or {}
    profiles = _profiles_by_id(data)
    items = data.get('items')
    if isinstance(items, list) and items and profiles:
        lines = [f'测试人员名单（修订号 {data.get("revision")}）：']
        for index, user_id in enumerate(items, 1):
            lines.append(f'{index}. {_profile_account_label(user_id, profiles.get(user_id))}')
    else:
        lines = [f'测试人员名单（修订号 {data.get("revision")}）：{_ids(items)}']
    if data.get('gate_enabled') is False:
        lines.append('提示：当前全局开关未开启，加入名单后可能仍无法使用。')
    return '\n'.join(lines)


def format_search_result(
    result: RunResult,
    query: str,
    reason: str,
    *,
    select_command: str = '.ops dev select',
    reason_label: str = '添加原因',
    extra_hint: str = '',
) -> str:
    if not result.ok:
        return _failure('查询失败', result.error)
    data = result.data or {}
    items = data.get('items') if isinstance(data.get('items'), list) else []
    if not items:
        return f'未找到昵称包含「{query}」的 YBBubble 账号，请更换关键字。'
    total = data.get('total', len(items))
    lines = [f'匹配「{query}」的候选账号（共 {total} 个，显示前 {len(items)} 个）：']
    for index, item in enumerate(items, 1):
        nickname = clean_display(item.get('nickname'), 192) or '（无昵称）'
        character_name = clean_display(item.get('character_name'), 128)
        line = f'{index}. {nickname}'
        if character_name and character_name != nickname:
            line += f'（角色名：{character_name}）'
        line += f' · 用户 ID={item.get("user_id")}'
        tags = []
        if item.get('already_tester'):
            tags.append('已在名单')
        if item.get('eligible') is False:
            tags.append('EIMS 未准入')
        if tags:
            line += ' [' + '，'.join(tags) + ']'
        lines.append(line)
    if data.get('truncated'):
        lines.append(f'仅显示前 {len(items)} 个，请补充更精确的昵称关键字。')
    lines.append(
        f'请在 {CONFIRM_TTL_SECONDS} 秒内由同一操作人发送 {select_command} <序号> 选择目标'
        f'（{reason_label}：{reason}{extra_hint}）。'
    )
    lines.extend(_gate_hint(data))
    return '\n'.join(lines)


def _gate_hint(data: dict) -> list[str]:
    if data.get('gate_enabled') is False:
        return ['提示：当前全局开关未开启，加入名单后可能仍无法使用。']
    return []


def format_mutation_result(
    request: Request, result: RunResult, key: str = '', nickname: str = ''
) -> str:
    data = result.data if isinstance(result.data, dict) else {}
    profiles = _profiles_by_id(data)
    resolved_nickname = target_nickname(result, request.user_id, fallback=nickname)
    if result.superseded:
        lines = ['该操作已被后续变更替代，请以当前名单为准。']
        if request.user_id is not None:
            lines.append(f'目标账号：{account_label(request.user_id, resolved_nickname)}')
        if data.get('operation_id'):
            lines.append(f'操作 ID：{data["operation_id"]}')
        if 'revision' in data:
            lines.append(
                f'名单修订号：{data.get("revision")}（本次写入 {data.get("written_revision", "—")}）'
            )
        sessions = data.get('revoked_sessions') or 0
        tickets = data.get('revoked_tickets') or 0
        if request.action == REVOKE or sessions or tickets:
            lines.append(f'已撤销活动会话 {sessions} 个、票据 {tickets} 个')
        if isinstance(data.get('items'), list):
            lines.append(f'当前名单：{_ids(data.get("items"), profiles)}')
        lines.extend(_gate_hint(data))
        if key:
            lines.append(f'操作键：{key}')
        return '\n'.join(lines)
    if not result.ok:
        lines = [_failure('操作未完成', result.error)]
        if result.uncertain and key:
            lines.append(
                f'结果未知：请先用 .ops dev list 核对名单；如需重试，请在 {RETRY_TTL_SECONDS} 秒内'
                f'由同一操作人再次发送 .ops dev confirm（将复用原操作键 {key}）。'
            )
        return '\n'.join(lines)
    verb = '已添加' if request.action == GRANT else '已移除'
    lines = [
        f'{verb}测试账号：{account_label(request.user_id, resolved_nickname)}',
        f'操作 ID：{data.get("operation_id", "—")}',
        f'名单修订号：{data.get("revision")}（本次写入 {data.get("written_revision")}）',
    ]
    sessions = data.get('revoked_sessions') or 0
    tickets = data.get('revoked_tickets') or 0
    if request.action == REVOKE or sessions or tickets:
        lines.append(f'已撤销活动会话 {sessions} 个、票据 {tickets} 个')
    lines.append(f'当前名单：{_ids(data.get("items"), profiles)}')
    lines.extend(_gate_hint(data))
    return '\n'.join(lines)


def format_timestamp(timestamp: int) -> str:
    """同时输出 UTC 与本地时间并明确标注时区；越界/异常回退为“—”。"""
    if type(timestamp) is not int or not 0 <= timestamp <= MAX_TIMESTAMP:
        return '—'
    try:
        utc_dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        local_dt = datetime.fromtimestamp(timestamp).astimezone()
    except (OverflowError, OSError, ValueError):
        return '—'
    offset = local_dt.utcoffset() or timedelta(0)
    total_minutes = int(offset.total_seconds() // 60)
    sign = '+' if total_minutes >= 0 else '-'
    total_minutes = abs(total_minutes)
    tz_label = f'UTC{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}'
    return (
        f'{utc_dt.strftime("%Y-%m-%d %H:%M:%S")} UTC'
        f'（本地 {local_dt.strftime("%Y-%m-%d %H:%M:%S")} {tz_label}）'
    )


def _operator_ref_text(value: object) -> str:
    if not isinstance(value, dict):
        return '—'
    typ = clean_display(value.get('type'), 16)
    ident = clean_display(value.get('id'), 64)
    if typ and ident:
        return f'{typ}/{ident}'
    return ident or typ or '—'


def format_ban_result(
    request: Request, result: RunResult, key: str = '', nickname: str = ''
) -> str:
    data = result.data if isinstance(result.data, dict) else {}
    resolved_nickname = target_nickname(result, request.user_id, fallback=nickname)
    if not result.ok:
        lines = [_failure('操作未完成', result.error)]
        if result.uncertain and key:
            lines.append(
                f'结果未知：请先用 .ops ban list {request.user_id} 核对封禁状态；'
                f'如需重试，请在 {RETRY_TTL_SECONDS} 秒内由同一操作人再次发送 .ops confirm'
                f'（将复用原操作键 {key}）。'
            )
        return '\n'.join(lines)
    ban = data.get('ban') if isinstance(data.get('ban'), dict) else {}
    if request.action == BAN:
        reason = clean_display(ban.get('reason') or request.reason, MAX_BAN_REASON_LENGTH)
        lines = [
            f'已封禁账号：{account_label(request.user_id, resolved_nickname)}',
            f'封禁原因：{reason}',
        ]
        if ban.get('expires_at') is None:
            lines.append('封禁期限：永久')
        elif type(ban.get('expires_at')) is int:
            lines.append(f'到期时间：{format_timestamp(ban["expires_at"])}')
        lines.append(f'封禁 ID：{ban.get("ban_id", "—")}')
        lines.append(f'操作 ID：{data.get("operation_id", "—")}')
        sessions = data.get('revoked_sessions')
        tickets = data.get('revoked_tickets')
        if type(sessions) is int and type(tickets) is int:
            lines.append(f'已撤销活动会话 {sessions} 个、票据 {tickets} 个')
    else:
        lines = [f'已解封账号：{account_label(request.user_id, resolved_nickname)}']
        lift_reason = ban.get('lift_reason')
        if isinstance(lift_reason, str) and lift_reason.strip():
            lines.append(f'解封原因：{clean_display(lift_reason, MAX_BAN_REASON_LENGTH)}')
        if type(ban.get('lifted_at')) is int:
            lines.append(f'解封时间：{format_timestamp(ban["lifted_at"])}')
        lines.append(f'封禁 ID：{ban.get("ban_id", "—")}')
        lines.append(f'操作 ID：{data.get("operation_id", "—")}')
        lines.append('说明：解封不会恢复已吊销的旧会话与票据。')
    if data.get('idempotent_replay') is True:
        if request.action == BAN and ban.get('lifted_at') is not None:
            lines.append('幂等重放：该封禁已生效（当前已解封）。')
            if type(ban.get('lifted_at')) is int:
                lines.append(f'当前状态：已解封（{format_timestamp(ban["lifted_at"])}）')
        elif request.action == BAN:
            lines.append('幂等重放：该封禁已生效（本次未重复执行）。')
        else:
            lines.append('幂等重放：该操作此前已生效，本次未重复执行。')
    return '\n'.join(lines)


def _ban_status_text(item: dict, now: int) -> str:
    lifted_at = item.get('lifted_at')
    expires_at = item.get('expires_at')
    if lifted_at is not None:
        return f'已解封（{format_timestamp(lifted_at)}）'
    if expires_at is None:
        return '永久封禁（生效中）'
    if expires_at > now:
        return f'封禁中（至 {format_timestamp(expires_at)}）'
    return f'已到期（{format_timestamp(expires_at)}）'


def format_ban_list_result(
    result: RunResult, user_id: int | None = None, *, now: int | None = None
) -> str:
    if not result.ok:
        return _failure('查询失败', result.error)
    data = result.data or {}
    items = data.get('items') if isinstance(data.get('items'), list) else []
    total = data.get('total') if type(data.get('total')) is int else len(items)
    scope = '仅未解封' if data.get('active_only') is True else '含已解封/已到期'
    if user_id is not None:
        header = f'封禁记录（用户 ID={user_id}，共 {total} 条，{scope}）：'
    else:
        header = f'封禁记录（共 {total} 条，{scope}）：'
    if not items:
        return f'{header}\n（无记录）'
    if now is None:
        now = int(time.time())
    profiles: dict[int, Profile] = {}
    top_profile = data.get('target_profile')
    if isinstance(top_profile, dict):
        profile = _profile_from_mapping(top_profile)
        if profile is not None and (user_id is None or profile.user_id == user_id):
            profiles[profile.user_id] = profile
    lines = [header]
    shown = items[:MAX_BAN_LIST_DISPLAY]
    for index, item in enumerate(shown, 1):
        if not isinstance(item, dict):
            continue
        uid = item.get('eims_user_id')
        item_profile_raw = item.get('target_profile')
        if isinstance(item_profile_raw, dict):
            item_profile = _profile_from_mapping(item_profile_raw)
            if item_profile is not None and item_profile.user_id == uid:
                profiles[item_profile.user_id] = item_profile
        nickname = profile_nickname(profiles.get(uid)) if isinstance(uid, int) else ''
        label = account_label(uid, nickname)
        lines.append(f'{index}. {label} · {_ban_status_text(item, now)}')
        reason = clean_display(item.get('reason'), MAX_LIST_REASON_DISPLAY)
        created_at = item.get('created_at')
        created_text = format_timestamp(created_at) if type(created_at) is int else '—'
        lines.append(
            f'   原因：{reason or "（空）"}；创建：{created_text}'
            f'（操作者 {_operator_ref_text(_record_operator_ref(item, "created_by"))}）'
        )
        if item.get('lifted_at') is not None:
            lifted_at = item.get('lifted_at')
            lifted_text = format_timestamp(lifted_at) if type(lifted_at) is int else '—'
            lift_reason = clean_display(item.get('lift_reason'), MAX_LIST_REASON_DISPLAY)
            extra = f'；解封原因：{lift_reason}' if lift_reason else ''
            lines.append(
                f'   解封：{lifted_text}'
                f'（操作者 {_operator_ref_text(_record_operator_ref(item, "lifted_by"))}）{extra}'
            )
    hidden = max(total, len(items)) - len(shown)
    if hidden > 0:
        lines.append(
            f'仅显示前 {len(shown)} 条，其余 {hidden} 条；可用 .ops ban list <用户ID> 过滤。'
        )
    elif len(items) > len(shown):
        lines.append(f'仅显示前 {len(shown)} 条；可用 .ops ban list <用户ID> 过滤。')
    return '\n'.join(lines)


def preview_text(request: Request, nickname: str = '') -> str:
    if request.action not in (GRANT, REVOKE, BAN, UNBAN):
        raise ValueError('preview only applies to mutations')
    display = clean_display(nickname, 192)
    target = f'用户 ID={request.user_id}'
    if display:
        target += f'（昵称：{display}）'
    if request.action == BAN:
        if request.permanent:
            expiry = '永久'
        elif type(request.expires_at) is int:
            expiry = format_timestamp(request.expires_at)
        else:
            expiry = '—'
        return (
            f'即将封禁账号：{target}\n'
            f'原因：{request.reason}\n'
            f'到期时间：{expiry}\n'
            f'封禁生效后会撤销该账号当前的活动会话与票据。\n'
            f'请在 {CONFIRM_TTL_SECONDS} 秒内由同一操作人发送 .ops confirm 确认；超时需重新发起。'
        )
    if request.action == UNBAN:
        return (
            f'即将解封账号：{target}\n'
            f'原因：{request.reason}\n'
            f'说明：解封不会恢复已吊销的旧会话与票据。\n'
            f'请在 {CONFIRM_TTL_SECONDS} 秒内由同一操作人发送 .ops confirm 确认；超时需重新发起。'
        )
    verb = '添加' if request.action == GRANT else '移除'
    extra = '；移除会同步撤销该账号正在使用的活动会话与票据' if request.action == REVOKE else ''
    return (
        f'即将{verb}测试账号：{target}，原因：{request.reason}{extra}。\n'
        f'请在 {CONFIRM_TTL_SECONDS} 秒内由同一操作人发送 .ops dev confirm 确认；超时需重新发起。'
    )


def audit_record(
    operator: Operator,
    group_id: int,
    action: str,
    *,
    ok: bool | None,
    request: Request | None = None,
    key: str | None = None,
    result: RunResult | None = None,
    error: str = '',
    phase: str = 'result',
    nickname: str = '',
) -> dict:
    data = result.data if result is not None and isinstance(result.data, dict) else {}
    summary = None
    if data:
        if action == SEARCH:
            fields = ('total', 'truncated', 'gate_enabled')
        elif action == BAN_LIST:
            fields = ('outcome', 'total', 'active_only')
        elif action in ACCOUNT_MUTATION_ACTIONS:
            fields = (
                'outcome', 'idempotent_replay', 'operation_id', 'error_code',
                'revoked_sessions', 'revoked_tickets',
            )
        else:
            fields = (
                'revision', 'written_revision', 'superseded',
                'revoked_sessions', 'revoked_tickets', 'operation_id',
                'items', 'gate_enabled',
            )
        summary = {name: data[name] for name in fields if name in data}
        ban = data.get('ban')
        if action in ACCOUNT_MUTATION_ACTIONS and isinstance(ban, dict):
            ban_id = ban.get('ban_id')
            if isinstance(ban_id, str) and ban_id.strip():
                summary['ban_id'] = clean_display(ban_id, 64)
    mutable = request is not None and request.action in MUTATION_ACTIONS
    filtered_list = request is not None and request.action == BAN_LIST and request.user_id is not None
    target_id = request.user_id if (mutable or filtered_list) else None
    resolved_nickname = target_nickname(
        result if action in (GRANT, REVOKE, BAN, UNBAN, LOOKUP, BAN_LIST) else None,
        target_id if action in (GRANT, REVOKE, BAN, UNBAN, BAN_LIST) else None,
        fallback=nickname,
    )
    if not resolved_nickname and action == LOOKUP and result is not None:
        resolved_nickname = profile_nickname(lookup_profile(result, request.user_id if request else None))
    ban_id = None
    if action in ACCOUNT_MUTATION_ACTIONS and isinstance(data.get('ban'), dict):
        raw_ban_id = data['ban'].get('ban_id')
        if isinstance(raw_ban_id, str) and raw_ban_id.strip():
            ban_id = clean_display(raw_ban_id, 64)
    return {
        'time': utc_now(),
        'phase': phase,
        'group_id': group_id,
        'operator_qq': clean_display(operator.qq_id, 64),
        'operator_nickname': clean_display(operator.nickname),
        'operator_card': clean_display(operator.card),
        'action': action,
        'user_id': target_id,
        'nickname': resolved_nickname or None,
        'reason': request.reason if (mutable or action == SEARCH) else None,
        'expires_at': (
            request.expires_at
            if request is not None and request.action == BAN and not request.permanent
            else None
        ),
        'permanent': (
            bool(request.permanent)
            if request is not None and request.action == BAN
            else None
        ),
        'ban_id': ban_id,
        'query': request.query if request is not None and request.query else None,
        'key': key,
        'ok': None if ok is None else bool(ok),
        'error': error or '',
        'result': summary,
    }


def _jsonl_line(record: dict) -> str:
    # ensure_ascii=False 保留中文可读；但 Unicode 行分隔符必须转义，
    # 否则按 str.splitlines() 读取会把一条记录拆成多行。
    text = json.dumps(record, ensure_ascii=False, separators=(',', ':'))
    for char, escaped in (('\u0085', '\\u0085'), ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        text = text.replace(char, escaped)
    return text + '\n'


def write_audit(record: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path is not None else AUDIT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    line = _jsonl_line(record)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
        if hasattr(os, 'fchmod'):
            try:
                os.fchmod(handle.fileno(), 0o600)
            except OSError:
                pass
    return target


class PendingConfirms:
    """同群同操作人限时的待确认请求；确认结果未知时可用原幂等键重试。"""

    def __init__(
        self,
        ttl: int = CONFIRM_TTL_SECONDS,
        retry_ttl: int = RETRY_TTL_SECONDS,
        clock=time.monotonic,
    ):
        self._ttl = ttl
        self._retry_ttl = retry_ttl
        self._clock = clock
        self._items: dict[tuple[int, str], tuple[float, PendingOperation]] = {}

    def put(self, key: tuple[int, str], request: Request, *, nickname: str = '') -> None:
        self._prune()
        self._items[key] = (
            self._clock() + self._ttl,
            PendingOperation(request, nickname=clean_display(nickname, 192)),
        )

    def take(self, key: tuple[int, str]) -> PendingOperation | None:
        item = self._items.pop(key, None)
        if item is None:
            return None
        expires, operation = item
        return operation if self._clock() <= expires else None

    def restore(self, key: tuple[int, str], operation: PendingOperation, *, retry: bool = True) -> None:
        self._prune()
        ttl = self._retry_ttl if retry else self._ttl
        self._items[key] = (self._clock() + ttl, operation)

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, (expires, _) in self._items.items() if expires < now]:
            self._items.pop(key, None)


class PendingSelections:
    """同群同操作人限时的昵称搜索结果选择；超时后需重新搜索。"""

    def __init__(self, ttl: int = CONFIRM_TTL_SECONDS, clock=time.monotonic):
        self._ttl = ttl
        self._clock = clock
        self._items: dict[tuple[int, str], tuple[float, SearchSelection]] = {}

    def put(self, key: tuple[int, str], selection: SearchSelection) -> None:
        self._prune()
        self._items[key] = (self._clock() + self._ttl, selection)

    def take(self, key: tuple[int, str]) -> SearchSelection | None:
        item = self._items.pop(key, None)
        if item is None:
            return None
        expires, selection = item
        return selection if self._clock() <= expires else None

    def restore(self, key: tuple[int, str], selection: SearchSelection) -> None:
        self._prune()
        self._items[key] = (self._clock() + self._ttl, selection)

    def discard(self, key: tuple[int, str]) -> None:
        self._items.pop(key, None)

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, (expires, _) in self._items.items() if expires < now]:
            self._items.pop(key, None)
