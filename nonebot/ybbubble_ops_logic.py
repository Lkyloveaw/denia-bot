"""Ybbubble-Ops 插件纯逻辑：名单指令解析、受信本地 runner 调用与审计。

本模块故意不 import nonebot / muicebot，便于单测。仓库不包含任何部署环境
的群号、内部地址或运维接口细节：全部由部署机本地 env 与受信任 runner 提供。

runner 契约（管理员放在仓库外、不可由提交者控制的位置）：
- 调用：``<python> -I <runner> list``
        ``<python> -I <runner> search <昵称关键字>``
        ``<python> -I <runner> lookup <用户 ID>``
        ``<python> -I <runner> grant <用户 ID> <原因> <幂等键>``
        ``<python> -I <runner> revoke <用户 ID> <原因> <幂等键>``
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
from datetime import datetime, timezone
from pathlib import Path

MAX_USER_ID = 2_147_483_647
MAX_REASON_LENGTH = 200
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
CONFIRM = 'confirm'
SELECT = 'select'
AUDIT_PATH = Path(__file__).resolve().parent / 'data' / 'ybbubble_ops_audit.jsonl'

USAGE = (
    '用法：.ops dev list | .ops dev add <用户 ID|昵称> <原因> | '
    '.ops dev select <序号> | .ops dev remove <用户 ID> <原因> | .ops dev confirm'
    '（仅限指定群；添加/移除需二次确认）'
)
BUSY_TEXT = '已有 Ybbubble-Ops 操作正在执行，请稍后再试。'
CONFIRM_EXPIRED_TEXT = '没有待确认的操作，或确认已超时（60 秒）。请重新发送 .ops dev add/remove 命令。'
SELECTION_EXPIRED_TEXT = (
    '没有待选择的搜索结果，或选择已超时（60 秒）。'
    '请重新发送 .ops dev add <昵称> <原因> 搜索。'
)

_KEY_RE = re.compile(r'[A-Za-z0-9._:-]{1,128}')
# 控制字符与 Unicode 行分隔符：拒绝进入 reason，展示字段替换为空格，避免伪造行/污染 JSONL。
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f\x85\u2028\u2029]')

_LIST_WORDS = frozenset({'list', 'show', 'ls', '查看', '列表', '名单'})
_ADD_WORDS = frozenset({'add', 'grant', '添加', '加入'})
_REMOVE_WORDS = frozenset({'remove', 'revoke', 'del', 'delete', '移除', '删除', '撤销'})
_CONFIRM_WORDS = frozenset({'confirm', 'ok', '确认'})
_SELECT_WORDS = frozenset({'select', 'pick', 'choose', '选择', '选'})


@dataclass(frozen=True)
class Request:
    action: str
    user_id: int | None = None
    reason: str = ''
    query: str = ''
    index: int | None = None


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


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _word(value: str) -> str:
    return value.lower() if value.isascii() else value


def clean_display(value: object, limit: int = 200) -> str:
    """清理昵称/名片里的控制字符与行分隔符并限制长度。"""
    return _CONTROL_RE.sub(' ', str(value or '')).strip()[:limit]


def _profile_from_mapping(value: object) -> Profile | None:
    """校验并规范化昵称资料；兼容 eims_user_id/user_id 与 voice_name/nickname 别名。"""
    if not isinstance(value, dict):
        return None
    uid = value.get('eims_user_id')
    if uid is None:
        uid = value.get('user_id')
    voice_name = value.get('voice_name')
    if voice_name is None:
        voice_name = value.get('nickname')
    character_name = value.get('character_name')
    if type(uid) is not int or not 1 <= uid <= MAX_USER_ID:
        return None
    if (
        not isinstance(voice_name, str) or len(voice_name) > 192
        or _CONTROL_RE.search(voice_name)
    ):
        return None
    if (
        not isinstance(character_name, str) or len(character_name) > 128
        or _CONTROL_RE.search(character_name)
    ):
        return None
    return Profile(uid, voice_name, character_name)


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


def normalize_reason(value: str) -> str | None:
    if not isinstance(value, str):
        return None
    reason = value.strip()
    if not 1 <= len(reason) <= MAX_REASON_LENGTH or _CONTROL_RE.search(reason):
        return None
    return reason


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


def parse_command(raw: str) -> Request | None:
    """解析 `.ops` 后面的文本：`dev list|add|select|remove|confirm` 及中文别名。"""
    text = (raw or '').strip()
    if not text:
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
    raise ValueError(f'unsupported action: {request.action}')


def new_key(action: str, *, now: datetime | None = None, token: str | None = None) -> str:
    if action not in (GRANT, REVOKE):
        raise ValueError('operation key only applies to grant/revoke')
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


def _valid_profiles(value: object) -> bool:
    if not isinstance(value, list):
        return False
    profiles = [_profile_from_mapping(item) for item in value]
    return (
        all(profile is not None for profile in profiles)
        and len({profile.user_id for profile in profiles if profile is not None}) == len(profiles)
    )


def _valid_optional_profiles(data: dict) -> bool:
    value = data.get('dev_tester_profiles')
    return value is None or _valid_profiles(value)


def valid_list_result(data: object) -> bool:
    return isinstance(data, dict) and _valid_base(data) and _valid_optional_profiles(data)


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
        and _valid_optional_profiles(data)
        and (
            data.get('target_profile') is None
            or _profile_from_mapping(data.get('target_profile')) is not None
        )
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


def parse_runner_output(action: str, returncode: int, stdout: str, stderr: str) -> RunResult:
    data = None
    raw = (stdout or '').strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    raw_err = (stderr or '').strip()[:1000]
    mutation = action in (GRANT, REVOKE)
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
        return RunResult(
            ok=False,
            action=request.action,
            error='请求超时或结果未知，请先用 .ops dev list 确认当前名单。',
            uncertain=request.action in (GRANT, REVOKE),
        )
    except OSError:
        return RunResult(
            ok=False,
            action=request.action,
            error='无法启动运维 runner，请管理员检查 QQBOT_OPS_RUNNER / QQBOT_OPS_PYTHON。',
        )
    return parse_runner_output(request.action, proc.returncode, proc.stdout, proc.stderr)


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


def format_search_result(result: RunResult, query: str, reason: str) -> str:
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
        f'请在 {CONFIRM_TTL_SECONDS} 秒内由同一操作人发送 .ops dev select <序号> 选择目标'
        f'（添加原因：{reason}）。'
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


def preview_text(request: Request, nickname: str = '') -> str:
    if request.action not in (GRANT, REVOKE):
        raise ValueError('preview only applies to grant/revoke')
    verb = '添加' if request.action == GRANT else '移除'
    target = f'用户 ID={request.user_id}'
    display = clean_display(nickname, 192)
    if display:
        target += f'（昵称：{display}）'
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
        else:
            fields = (
                'revision', 'written_revision', 'superseded',
                'revoked_sessions', 'revoked_tickets', 'operation_id',
                'items', 'gate_enabled',
            )
        summary = {name: data[name] for name in fields if name in data}
    mutable = request is not None and request.action in (GRANT, REVOKE)
    resolved_nickname = target_nickname(
        result if action in (GRANT, REVOKE, LOOKUP) else None,
        request.user_id if mutable else None,
        fallback=nickname,
    )
    if not resolved_nickname and action == LOOKUP and result is not None:
        resolved_nickname = profile_nickname(lookup_profile(result, request.user_id if request else None))
    return {
        'time': utc_now(),
        'phase': phase,
        'group_id': group_id,
        'operator_qq': clean_display(operator.qq_id, 64),
        'operator_nickname': clean_display(operator.nickname),
        'operator_card': clean_display(operator.card),
        'action': action,
        'user_id': request.user_id if mutable else None,
        'nickname': resolved_nickname or None,
        'reason': request.reason if mutable else None,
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
