#!/usr/bin/env python3
"""本地受信任 runner（不进入仓库）：把通用 list/search/lookup/grant/revoke 与
账号封禁 ban/unban/ban-list 调用转换为内部策略 CLI。

内部配置从同目录 ybbubble_ops_internal.env 或进程环境读取：
  OPS_POLICY_SCRIPT=内部策略 CLI 绝对路径
  OPS_SSH_HOST=受限 SSH 配置别名
  OPS_SSH_IDENTITY=可选，SSH 私钥路径
  OPS_PYTHON=可选，运行策略 CLI 的解释器，默认 sys.executable

兼容性：
- list/show 透传服务端可选返回的 dev_tester_profiles；grant/revoke 额外透传
  dev_tester_profiles 与 target_profile；服务端未返回这些字段时保持旧输出。
- lookup <user_id> 调用策略 CLI 的 dev-lookup --user-id=<id>，输出
  {"ok": true, "profile": {eims_user_id, voice_name, character_name}}；
  旧服务端/旧 CLI 不支持时返回 {"ok": false, ...}，由调用方回退显示用户 ID。
- ban <user_id> <expires_at|-> <reason> <key> 调用 account-ban；unban 调用
  account-unban；ban-list [user_id] 调用 account-ban-list --all --limit=20。
  新动作不向 CLI 传 --channel，严格校验 ybb-policy-v1 的 protocol/action/
  outcome 与关键字段；rejected 不重试（uncertain=false），unknown/超时/异常
  对变更动作标记 uncertain=true 以保留原幂等键重试。
- report-pending / report-ack 复用 IP 封禁的 OPS_IPBAN_* 配置调用 server 策略
  CLI 的 report 子命令（协议 ybb-report-v1）：严格校验 protocol/action/outcome、
  字段集合、类型与 exit code；成功输出仍为插件契约的 {"ok":true,"reports":...}
  或 {"ok":true,"report_id",...}，失败按 rejected/unknown 映射并保留 error_code，
  runner 自身超时/异常/非法输出按 unknown uncertain（ack）或只读失败（pending）
  脱敏返回。
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROTOCOL = 'ybb-policy-v1'
IPBAN_PROTOCOL = 'ybb-ip-ban-v1'
REPORT_PROTOCOL = 'ybb-report-v1'
MAX_USER_ID = 2_147_483_647
MAX_TIMESTAMP = 253402300799
IPBAN_TARGET_MAX_LEN = 64
IPV4_MIN_PREFIX = 24
IPV6_MIN_PREFIX = 64
IP_RESERVED_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in (
        '0.0.0.0/8',
        '10.0.0.0/8',
        '100.64.0.0/10',
        '127.0.0.0/8',
        '169.254.0.0/16',
        '172.16.0.0/12',
        '192.0.0.0/24',
        '192.88.99.0/24',
        '192.168.0.0/16',
        '198.18.0.0/15',
        '224.0.0.0/4',
        '240.0.0.0/4',
        '::/128',
        '::1/128',
        '::/96',
        '::ffff:0:0/96',
        '64:ff9b::/96',
        '100::/64',
        '2001::/32',
        '2001:2::/48',
        '2002::/16',
        'fc00::/7',
        'fe80::/10',
        'ff00::/8',
    )
)
MAX_VOICE_NAME = 192
MAX_CHARACTER_NAME = 128
MAX_DEV_REASON = 200
MAX_BAN_REASON = 500
BAN_LIST_LIMIT = 20
KEY_RE = re.compile(r'[A-Za-z0-9._:-]{1,128}')
_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]')
_ISO_UTC_RE = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')
RETRY_HINT = '如需重试，请复用原幂等键'
BAN_LIST_ACTIONS = ('ban', 'unban', 'ban-list')
IPBAN_ACTIONS = ('ipban', 'ipunban', 'ipban-list')
REPORT_ACTIONS = ('report-pending', 'report-ack')
REPORT_CLI_TIMEOUT = 50
MAX_REPORT_CHARS = 128
MAX_ACK_MESSAGE_IDS = 200
MAX_MESSAGE_ID_DIGITS = 64
MAX_MESSAGE_ID = 10 ** MAX_MESSAGE_ID_DIGITS - 1
MAX_ACK_CSV_CHARS = MAX_ACK_MESSAGE_IDS * (MAX_MESSAGE_ID_DIGITS + 2) - 1
GENERIC_OPERATION_ERROR = '运维命令执行失败，请稍后重试或联系管理员。'
GENERIC_UNKNOWN_ERROR = '运维命令执行失败，结果未知，请先用 .ops ban list 核对封禁状态。'
GENERIC_IP_UNKNOWN_ERROR = '运维命令执行失败，结果未知，请先用 .ops ipban list 核对封禁状态。'
GENERIC_REPORT_UNKNOWN_ERROR = '日报确认结果未知，请稍后重试或联系管理员。'
REPORT_ID_RE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
REPORT_ISO_Z_RE = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z'
)
_REPORT_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]')
_REPORT_ERROR_CODES = frozenset({
    'VALIDATION_ERROR',
    'FORBIDDEN',
    'REPORT_NOT_FOUND',
    'REPORT_NOT_PENDING',
    'ACK_CONFLICT',
    'HOST_OPERATION_FAILED',
    'INTERNAL_ERROR',
})
_REPORT_ERROR_MESSAGES = {
    'VALIDATION_ERROR': '请求参数无效',
    'FORBIDDEN': '无权执行该操作',
    'REPORT_NOT_FOUND': '日报不存在或已清理',
    'REPORT_NOT_PENDING': '日报已确认或不再待确认',
    'ACK_CONFLICT': '日报确认冲突：消息 ID 与已记录不一致',
    'HOST_OPERATION_FAILED': '主机操作失败或结果未知',
    'INTERNAL_ERROR': '主机内部错误',
}
_REPORT_FAILURE_KEYS = frozenset({'protocol', 'action', 'outcome', 'error_code', 'error'})
_REPORT_PENDING_SUCCESS_KEYS = frozenset({'protocol', 'action', 'outcome', 'reports'})
_REPORT_ACK_SUCCESS_KEYS = frozenset({
    'protocol', 'action', 'outcome', 'report_id', 'idempotent_replay',
    'message_ids', 'delivered_at',
})
_REPORT_KEYS = frozenset({
    'schema_version', 'report_id', 'generated_at', 'window_start', 'window_end',
    'backfilled', 'items', 'capi',
})
_REPORT_ITEM_KEYS = frozenset({
    'target', 'scope', 'scenario', 'origin', 'created_at', 'expires_at',
    'duration_seconds', 'elapsed_seconds',
})
_REPORT_CAPI_KEYS = frozenset({'count', 'by_scenario'})
_REPORT_CAPI_ITEM_KEYS = frozenset({'scenario', 'count'})
_REPORT_ORIGINS = frozenset({'crowdsec', 'cscli'})
_REPORT_SCOPES = frozenset({'Ip', 'Range'})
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
ERROR_CODE_MESSAGES = {
    'VALIDATION_ERROR': '请求参数无效',
    'FORBIDDEN': '无权执行该封禁操作',
    'ACCOUNT_NOT_FOUND': '目标账号不存在',
    'ACCOUNT_ALREADY_BANNED': '账号当前已被封禁',
    'ACCOUNT_BAN_NOT_FOUND': '未找到有效的封禁记录',
    'IDEMPOTENCY_KEY_CONFLICT': '幂等键与已有操作冲突',
    'IP_ALREADY_BANNED': '该 IP/CIDR 已处于封禁中',
    'IP_OVERLAPS_EXISTING': '该 IP/CIDR 与现有封禁范围重叠',
    'IP_COVERED_BY_BROADER': '该 IP/CIDR 被更宽的封禁条目覆盖，请先解封更宽条目',
    'IP_BAN_NOT_FOUND': '未找到对应的 IP 封禁条目',
    'IP_NOT_QQBOT_MANAGED': '该封禁条目非 qqbot 创建，不能通过此处解封',
    'HOST_OPERATION_FAILED': '主机封禁操作失败',
    'INTERNAL_ERROR': '主机内部错误',
    'REPORT_NOT_FOUND': '日报不存在或已清理',
    'REPORT_NOT_PENDING': '日报已确认或不再待确认',
    'ACK_CONFLICT': '日报确认冲突：消息 ID 与已记录不一致',
}


def _env_file() -> dict[str, str]:
    values: dict[str, str] = {}
    path = Path(__file__).with_name('ybbubble_ops_internal.env')
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _setting(name: str, default: str = '') -> str:
    return (os.environ.get(name) or _env_file().get(name) or default).strip()


def _emit(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False))


def _fail(error: str, *, uncertain: bool = False) -> None:
    _emit({'ok': False, 'error': error, 'uncertain': uncertain})


def _gate(data: dict) -> dict:
    result = {}
    if isinstance(data.get('client_gate_enabled'), bool):
        result['gate_enabled'] = data['client_gate_enabled']
    return result


def _clean_display(value: object, limit: int) -> str:
    return _CONTROL_RE.sub(' ', str(value or '')).strip()[:limit]


def _valid_profile(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    uid = item.get('eims_user_id')
    if uid is None:
        uid = item.get('user_id')
    if type(uid) is not int or not 1 <= uid <= MAX_USER_ID:
        return None
    voice_name = item.get('voice_name')
    if voice_name is None:
        voice_name = item.get('nickname')
    character_name = item.get('character_name')
    if not isinstance(voice_name, str):
        voice_name = ''
    if not isinstance(character_name, str):
        character_name = ''
    return {
        'eims_user_id': uid,
        'voice_name': _clean_display(voice_name, MAX_VOICE_NAME),
        'character_name': _clean_display(character_name, MAX_CHARACTER_NAME),
    }


def _valid_profiles(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    profiles = []
    seen = set()
    for item in value:
        profile = _valid_profile(item)
        if profile is None or profile['eims_user_id'] in seen:
            continue
        seen.add(profile['eims_user_id'])
        profiles.append(profile)
    return profiles


def _profiles_field(data: object) -> tuple[bool, list[dict] | None]:
    """返回 (是否合法, 规范化 profiles)；旧服务端缺失/null/非数组时回退旧行为。"""
    if not isinstance(data, dict) or 'dev_tester_profiles' not in data:
        return True, None
    raw = data.get('dev_tester_profiles')
    if raw is None:
        return True, None
    if not isinstance(raw, list):
        return True, None
    return True, _valid_profiles(raw)


def _valid_snapshot(data: object) -> tuple[list[int], int] | None:
    if not isinstance(data, dict) or data.get('protocol') != PROTOCOL or data.get('channel') != 'dev':
        return None
    items = data.get('dev_testers')
    revision = data.get('dev_revision')
    if (
        type(revision) is not int or revision < 0
        or not isinstance(items, list)
        or not all(type(uid) is int and 1 <= uid <= MAX_USER_ID for uid in items)
        or items != sorted(set(items))
    ):
        return None
    return items, revision


def _valid_candidate(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    uid = item.get('eims_user_id')
    voice_name = item.get('voice_name')
    character_name = item.get('character_name')
    return (
        type(uid) is int and 1 <= uid <= MAX_USER_ID
        and isinstance(voice_name, str) and len(voice_name) <= 192
        and isinstance(character_name, str) and len(character_name) <= 128
        and type(item.get('eligible')) is bool
        and type(item.get('already_tester')) is bool
    )


def _lookup_profile(data: object, user_id: int) -> dict | None:
    if (
        not isinstance(data, dict)
        or data.get('protocol') != PROTOCOL
        or data.get('channel') != 'dev'
        or data.get('action') != 'dev-lookup'
    ):
        return None
    source = data.get('profile') if isinstance(data.get('profile'), dict) else data
    profile = _valid_profile(source)
    if profile is None or profile['eims_user_id'] != user_id:
        return None
    return profile


def _search_items(data: object, query: str) -> dict | None:
    if (
        not isinstance(data, dict)
        or data.get('protocol') != PROTOCOL
        or data.get('channel') != 'dev'
        or data.get('query') != query
    ):
        return None
    candidates = data.get('candidates')
    total = data.get('total')
    truncated = data.get('truncated')
    if (
        not isinstance(candidates, list)
        or len(candidates) > 20
        or not all(_valid_candidate(item) for item in candidates)
        or len({item['eims_user_id'] for item in candidates}) != len(candidates)
        or type(total) is not int or total < len(candidates)
        or type(truncated) is not bool or truncated != (total > len(candidates))
    ):
        return None
    return {
        'ok': True,
        'items': [
            {
                'user_id': item['eims_user_id'],
                'nickname': item['voice_name'],
                'character_name': item['character_name'],
                'eligible': item['eligible'],
                'already_tester': item['already_tester'],
            }
            for item in candidates
        ],
        'total': total,
        'truncated': truncated,
        **_gate(data),
    }


def _redact_sensitive(value: object) -> str:
    text = _CONTROL_RE.sub(' ', str(value or ''))
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def _sanitize_operator_parts(typ: object, ident: object, tier: object) -> dict | None:
    if not (
        isinstance(typ, str) and 0 < len(typ) <= 16 and not _CONTROL_RE.search(typ)
        and isinstance(ident, str) and 0 < len(ident) <= 128 and not _CONTROL_RE.search(ident)
        and (
            tier is None
            or (isinstance(tier, str) and len(tier) <= 16 and not _CONTROL_RE.search(tier))
        )
    ):
        return None
    return {'type': typ, 'id': ident, 'tier': tier}


def _sanitize_operator_ref(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    return _sanitize_operator_parts(value.get('type'), value.get('id'), value.get('tier'))


def _sanitize_flat_operator(item: dict, prefix: str) -> tuple[bool, dict | None]:
    """返回 (是否出现扁平字段, 规范化操作者)；兼容 `<prefix>_type`/`_id`/`_tier`。"""
    typ = item.get(prefix + '_type')
    ident = item.get(prefix + '_id')
    tier = item.get(prefix + '_tier')
    if typ is None and ident is None and tier is None:
        return False, None
    return True, _sanitize_operator_parts(typ, ident, tier)


def _valid_ban_record(item: object, user_id: int | None = None) -> dict | None:
    if not isinstance(item, dict):
        return None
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
        and 1 <= len(reason) <= MAX_BAN_REASON
        and bool(reason.strip())
        and not _CONTROL_RE.search(reason)
        and type(created_at) is int and 0 <= created_at <= MAX_TIMESTAMP
        and (expires_at is None or (type(expires_at) is int and created_at < expires_at <= MAX_TIMESTAMP))
        and (lifted_at is None or (type(lifted_at) is int and created_at <= lifted_at <= MAX_TIMESTAMP))
    ):
        return None
    cleaned = {
        'ban_id': ban_id,
        'eims_user_id': uid,
        'reason': reason,
        'created_at': created_at,
        'expires_at': expires_at,
        'lifted_at': lifted_at,
    }
    for field in ('created_by', 'lifted_by'):
        if item.get(field) is not None:
            ref = _sanitize_operator_ref(item[field])
            if ref is None:
                return None
            cleaned[field] = ref
        flat_present, flat_ref = _sanitize_flat_operator(item, field)
        if flat_present:
            if flat_ref is None:
                return None
            cleaned[field + '_type'] = flat_ref['type']
            cleaned[field + '_id'] = flat_ref['id']
            if flat_ref['tier'] is not None:
                cleaned[field + '_tier'] = flat_ref['tier']
            if field not in cleaned:
                cleaned[field] = flat_ref
    lift_reason = item.get('lift_reason')
    if lift_reason is not None:
        if not (
            isinstance(lift_reason, str)
            and len(lift_reason) <= MAX_BAN_REASON
            and not _CONTROL_RE.search(lift_reason)
        ):
            return None
        cleaned['lift_reason'] = lift_reason
    return cleaned


def _sanitize_target_profile(data: object, user_id: int | None) -> dict | None:
    if not isinstance(data, dict):
        return None
    profile = _valid_profile(data.get('target_profile'))
    if profile is None:
        return None
    if user_id is not None and profile['eims_user_id'] != user_id:
        return None
    return profile


def _account_success(
    action: str, data: dict, user_id: int | None, expires_at: str = ''
) -> dict | None:
    if data.get('protocol') != PROTOCOL:
        return None
    data_action = data.get('action')
    if action == 'ban-list':
        if (data_action is not None and data_action != 'account-ban-list') or data.get('outcome') != 'ok':
            return None
        raw_items = data.get('items')
        total = data.get('total')
        active_only = data.get('active_only')
        if not (
            isinstance(raw_items, list)
            and len(raw_items) <= 200
            and type(total) is int and total >= len(raw_items)
            and type(active_only) is bool
        ):
            return None
        items = []
        seen = set()
        for raw in raw_items:
            item = _valid_ban_record(raw, user_id)
            if item is None or item['ban_id'] in seen:
                return None
            seen.add(item['ban_id'])
            if isinstance(raw, dict) and raw.get('target_profile') is not None:
                profile = _valid_profile(raw.get('target_profile'))
                if profile is not None and profile['eims_user_id'] == item['eims_user_id']:
                    item['target_profile'] = profile
            items.append(item)
        result = {
            'ok': True,
            'protocol': PROTOCOL,
            'action': 'account-ban-list',
            'outcome': 'ok',
            'items': items,
            'total': total,
            'active_only': active_only,
        }
        profile = _sanitize_target_profile(data, user_id)
        if profile is not None:
            result['target_profile'] = profile
        return result
    expected_action = 'account-ban' if action == 'ban' else 'account-unban'
    if (data_action is not None and data_action != expected_action) or data.get('outcome') != 'applied':
        return None
    operation_id = data.get('operation_id')
    if not (
        type(data.get('idempotent_replay')) is bool
        and isinstance(operation_id, str)
        and 0 < len(operation_id) <= 128
        and bool(operation_id.strip())
        and not _CONTROL_RE.search(operation_id)
    ):
        return None
    ban = _valid_ban_record(data.get('ban'), user_id)
    if ban is None:
        return None
    if action == 'unban':
        if ban.get('lifted_at') is None:
            return None
    else:
        # 幂等重放会返回当前行（可能已解封/归档）；非重放成功封禁必须未解封。
        if ban.get('lifted_at') is not None and data['idempotent_replay'] is not True:
            return None
        if expires_at == '-':
            if ban.get('expires_at') is not None:
                return None
        else:
            expected_expires = _expires_timestamp(expires_at)
            if expected_expires is None or ban.get('expires_at') != expected_expires:
                return None
    result = {
        'ok': True,
        'protocol': PROTOCOL,
        'action': expected_action,
        'outcome': 'applied',
        'idempotent_replay': data['idempotent_replay'],
        'operation_id': operation_id,
        'ban': ban,
    }
    for field in ('revoked_sessions', 'revoked_tickets'):
        if field in data:
            if type(data[field]) is not int or data[field] < 0:
                return None
            result[field] = data[field]
        elif action == 'ban':
            return None
    profile = _sanitize_target_profile(data, user_id)
    if profile is not None:
        result['target_profile'] = profile
    return result


def _clean_account_error(value: object, code: object) -> str:
    if isinstance(value, str):
        text = _redact_sensitive(value).strip()[:500]
        if text:
            return text
    if isinstance(code, str):
        return ERROR_CODE_MESSAGES.get(code, '操作被拒绝')
    return '操作被拒绝'


def _handle_account_result(
    action: str, user_id: int | None, expires_at: str, data: object, returncode: int
) -> dict:
    mutation = action in ('ban', 'unban')
    expected_action = {
        'ban': 'account-ban',
        'unban': 'account-unban',
        'ban-list': 'account-ban-list',
    }[action]
    if isinstance(data, dict) and data.get('protocol') == PROTOCOL:
        data_action = data.get('action')
        action_matches = data_action is None or data_action == expected_action
        if action_matches:
            outcome = data.get('outcome')
            if outcome == 'rejected':
                code = data.get('error_code')
                raw_error = data.get('error')
                raw_text = _redact_sensitive(raw_error).strip()[:500] if isinstance(raw_error, str) else ''
                mapped = ERROR_CODE_MESSAGES.get(code) if isinstance(code, str) else None
                error_text = mapped or _clean_account_error(raw_error, code)
                result = {
                    'ok': False,
                    'outcome': 'rejected',
                    'error': error_text,
                    'uncertain': False,
                }
                if isinstance(code, str) and re.fullmatch(r'[A-Z_]{1,64}', code):
                    result['error_code'] = code
                if raw_text and raw_text != error_text:
                    result['error_detail'] = raw_text
                return result
            if outcome == 'unknown':
                code = data.get('error_code')
                raw_error = data.get('error')
                raw_text = _redact_sensitive(raw_error).strip()[:500] if isinstance(raw_error, str) else ''
                mapped = ERROR_CODE_MESSAGES.get(code) if isinstance(code, str) else None
                error_text = mapped or raw_text or '结果未知，请稍后使用同一操作键重试。'
                result = {
                    'ok': False,
                    'outcome': 'unknown',
                    'error': error_text,
                    'uncertain': mutation,
                }
                if isinstance(code, str) and re.fullmatch(r'[A-Z_]{1,64}', code):
                    result['error_code'] = code
                if raw_text and raw_text != error_text:
                    result['error_detail'] = raw_text
                return result
            success_outcome = 'ok' if action == 'ban-list' else 'applied'
            if outcome == success_outcome:
                result = _account_success(action, data, user_id, expires_at)
                if result is not None and returncode == 0:
                    return result
        return {
            'ok': False,
            'outcome': 'unknown' if mutation else 'malformed',
            'error': '内部策略响应格式无效',
            'uncertain': mutation,
        }
    if mutation:
        return {
            'ok': False,
            'outcome': 'unknown',
            'error': GENERIC_UNKNOWN_ERROR,
            'uncertain': True,
        }
    return {
        'ok': False,
        'error': GENERIC_OPERATION_ERROR,
        'uncertain': False,
    }


def _dev_error_from_stderr(stderr: str) -> str | None:
    """dev 动作保留策略 CLI 的业务提示（操作未完成：<原因>），返回前脱敏截断。"""
    for line in reversed([ln.strip() for ln in (stderr or '').splitlines() if ln.strip()]):
        if line.startswith('操作未完成：'):
            reason = line.removeprefix('操作未完成：').strip()
            cleaned = _redact_sensitive(reason).strip()
            if cleaned:
                return cleaned[:500]
            return None
    return None


def _extract_json_object(*texts: str) -> dict | None:
    for text in texts:
        raw = (text or '').strip()
        if not raw:
            continue
        candidates = [raw, *[line.strip() for line in reversed(raw.splitlines()) if line.strip().startswith('{')]]
        start = raw.find('{')
        end = raw.rfind('}')
        if 0 <= start < end:
            candidates.append(raw[start:end + 1])
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None


_REQUESTED_BY_RE = re.compile(r'[A-Za-z0-9._@-]{1,32}')


def _canonical_ip_network_text(network) -> str:
    if network.version == 6:
        mapped = getattr(network.network_address, 'ipv4_mapped', None)
        if mapped is not None:
            if network.prefixlen == network.max_prefixlen:
                return f'::ffff:{mapped}'
            return f'::ffff:{mapped}/{network.prefixlen}'
    if network.prefixlen == network.max_prefixlen:
        return str(network.network_address)
    return str(network)


def _parse_ip_target(value: object) -> tuple[dict | None, str]:
    if not isinstance(value, str):
        return None, 'IP/CIDR 格式无效'
    text = value.strip()
    if not text or text != value or len(text) > IPBAN_TARGET_MAX_LEN:
        return None, 'IP/CIDR 格式无效'
    if _CONTROL_RE.search(text) or any(ch.isspace() for ch in text):
        return None, 'IP/CIDR 不能包含空白或控制字符'
    if '%' in text:
        return None, '不支持带 zone 标识的 IPv6 地址'
    try:
        network = ipaddress.ip_network(text, strict=True)
    except ValueError:
        return None, 'IP/CIDR 格式无效（CIDR 需为规范网段，不能带主机位）'
    if network.version == 4:
        family = 'ipv4'
        min_prefix = IPV4_MIN_PREFIX
        label = 'IPv4'
    else:
        family = 'ipv6'
        min_prefix = IPV6_MIN_PREFIX
        label = 'IPv6'
    if network.prefixlen < min_prefix:
        return None, f'{label} CIDR 最宽仅支持 /{min_prefix}（收到 /{network.prefixlen}）'
    if (
        network.is_unspecified or network.is_loopback or network.is_multicast
        or network.is_link_local or network.is_reserved
        or any(
            reserved.version == network.version and reserved.overlaps(network)
            for reserved in IP_RESERVED_NETWORKS
        )
    ):
        return None, '不允许操作本机/私网/保留/组播/链路本地地址'
    canonical = _canonical_ip_network_text(network)
    scope = 'ip' if network.prefixlen == network.max_prefixlen else 'cidr'
    return {
        'target': canonical,
        'family': family,
        'scope': scope,
        'prefix': network.prefixlen,
    }, ''


def _parse_ip_target_legacy(value: object) -> tuple[dict | None, str]:
    """仅语法校验/规范化（用于 list 的 host-manual legacy 条目，不套保留段与 /24 /64 上限）。"""
    if not isinstance(value, str):
        return None, 'IP/CIDR 格式无效'
    text = value.strip()
    if not text or text != value or len(text) > IPBAN_TARGET_MAX_LEN:
        return None, 'IP/CIDR 格式无效'
    if _CONTROL_RE.search(text) or any(ch.isspace() for ch in text):
        return None, 'IP/CIDR 不能包含空白或控制字符'
    if '%' in text:
        return None, '不支持带 zone 标识的 IPv6 地址'
    try:
        network = ipaddress.ip_network(text, strict=True)
    except ValueError:
        return None, 'IP/CIDR 格式无效（CIDR 需为规范网段，不能带主机位）'
    if network.prefixlen == 0:
        return None, '不允许 /0'
    family = 'ipv4' if network.version == 4 else 'ipv6'
    canonical = _canonical_ip_network_text(network)
    scope = 'ip' if network.prefixlen == network.max_prefixlen else 'cidr'
    return {
        'target': canonical,
        'family': family,
        'scope': scope,
        'prefix': network.prefixlen,
    }, ''


def _valid_ip_meta_string(value: object, limit: int = 32, pattern=None) -> bool:
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        return False
    if _CONTROL_RE.search(value):
        return False
    return pattern.fullmatch(value) is not None if pattern is not None else True


def _is_host_manual_entry(item: dict) -> bool:
    if item.get('managed_by') == 'host-manual' or item.get('source') == 'host-manual':
        return True
    created_by = item.get('created_by')
    return isinstance(created_by, dict) and created_by.get('type') == 'host'


def _ip_network_of_target(target_value: object):
    parsed, _ = _parse_ip_target_legacy(target_value)
    if parsed is None:
        return None
    return ipaddress.ip_network(parsed['target'], strict=True)


def _ip_targets_overlap(left: object, right: object) -> bool:
    left_net = _ip_network_of_target(left)
    right_net = _ip_network_of_target(right)
    if left_net is None or right_net is None or left_net.version != right_net.version:
        return False
    return left_net.overlaps(right_net)


def _sanitize_ip_entry(
    item: object, expected_target: str | None = None,
    *, allow_empty_reason: bool = False,
) -> dict | None:
    if not isinstance(item, dict):
        return None
    ban_id = item.get('ban_id')
    target_value = item.get('target')
    family = item.get('family')
    scope = item.get('scope')
    prefixlen = item.get('prefixlen')
    mode = item.get('mode')
    reason = item.get('reason')
    created_at = item.get('created_at')
    expires_at = item.get('expires_at')
    lifted_at = item.get('lifted_at')
    if not (
        isinstance(ban_id, str)
        and 0 < len(ban_id) <= 64
        and ban_id.strip() == ban_id
        and not _CONTROL_RE.search(ban_id)
        and isinstance(target_value, str)
        and 0 < len(target_value) <= IPBAN_TARGET_MAX_LEN
        and (expected_target is None or target_value == expected_target)
        and isinstance(reason, str)
        and type(created_at) is int and 0 <= created_at <= MAX_TIMESTAMP
        and (
            expires_at is None
            or (type(expires_at) is int and created_at < expires_at <= MAX_TIMESTAMP)
        )
        and (
            lifted_at is None
            or (type(lifted_at) is int and created_at <= lifted_at <= MAX_TIMESTAMP)
        )
        and isinstance(family, str) and family in ('ipv4', 'ipv6')
        and isinstance(scope, str) and scope in ('ip', 'cidr')
        and type(prefixlen) is int
        and isinstance(mode, str) and mode in ('temporary', 'permanent')
    ):
        return None
    legacy_host = allow_empty_reason and _is_host_manual_entry(item)
    if legacy_host:
        parsed, _ = _parse_ip_target_legacy(target_value)
    else:
        parsed, _ = _parse_ip_target(target_value)
    if (
        parsed is None or parsed['family'] != family
        or parsed['prefix'] != prefixlen
        or (parsed['scope'] == 'ip' and scope not in ('ip', 'cidr'))
        or (parsed['scope'] == 'cidr' and scope != 'cidr')
    ):
        return None
    if mode == 'permanent':
        if expires_at is not None:
            return None
    elif not (type(expires_at) is int and created_at < expires_at <= MAX_TIMESTAMP):
        return None
    cleaned = {
        'ban_id': ban_id,
        'target': parsed['target'],
        'family': parsed['family'],
        'scope': parsed['scope'],
        'prefixlen': parsed['prefix'],
        'mode': mode,
        'reason': reason,
        'created_at': created_at,
        'expires_at': expires_at,
        'lifted_at': lifted_at,
    }
    for field in ('created_by', 'lifted_by'):
        if item.get(field) is not None:
            ref = _sanitize_operator_ref(item[field])
            if ref is None:
                return None
            cleaned[field] = ref
    for field in ('managed_by', 'source'):
        if item.get(field) is not None:
            if not _valid_ip_meta_string(item[field], 32):
                return None
            cleaned[field] = item[field]
    requested_by = item.get('requested_by')
    if requested_by is not None:
        if not _valid_ip_meta_string(requested_by, 32, _REQUESTED_BY_RE):
            return None
        cleaned['requested_by'] = requested_by
    lift_reason = item.get('lift_reason')
    if lift_reason is not None:
        if not (
            isinstance(lift_reason, str)
            and len(lift_reason) <= MAX_BAN_REASON
            and not _CONTROL_RE.search(lift_reason)
        ):
            return None
        cleaned['lift_reason'] = lift_reason
    if reason == '':
        if not (allow_empty_reason and _is_host_manual_entry(item)):
            return None
    elif not (
        1 <= len(reason) <= MAX_BAN_REASON
        and bool(reason.strip())
        and not _CONTROL_RE.search(reason)
    ):
        return None
    return cleaned

def _valid_ip_common(data: dict, action_name: str, outcome_name: str) -> bool:
    return (
        data.get('protocol') == IPBAN_PROTOCOL
        and (data.get('action') is None or data.get('action') == action_name)
        and data.get('outcome') == outcome_name
        and type(data.get('idempotent_replay')) is bool
        and isinstance(data.get('operation_id'), str)
        and 0 < len(data['operation_id']) <= 128
        and bool(data['operation_id'].strip())
        and not _CONTROL_RE.search(data['operation_id'])
    )


def _ip_success(action: str, data: dict, target: str, expires_at: str) -> dict | None:
    if data.get('protocol') != IPBAN_PROTOCOL:
        return None
    data_action = data.get('action')
    expected_action = {
        'ipban': 'ip-ban',
        'ipunban': 'ip-unban',
        'ipban-list': 'ip-ban-list',
    }[action]
    if data_action is not None and data_action != expected_action:
        return None
    if action == 'ipban-list':
        if data.get('outcome') != 'ok':
            return None
        raw_items = data.get('items')
        total = data.get('total')
        active_only = data.get('active_only')
        if not (
            isinstance(raw_items, list)
            and len(raw_items) <= 200
            and type(total) is int and total >= len(raw_items)
            and type(active_only) is bool
        ):
            return None
        items = []
        seen = set()
        for raw in raw_items:
            item = _sanitize_ip_entry(raw, allow_empty_reason=True)
            if item is None or item['ban_id'] in seen:
                return None
            if target and not _ip_targets_overlap(target, item['target']):
                return None
            seen.add(item['ban_id'])
            items.append(item)
        return {
            'ok': True,
            'protocol': IPBAN_PROTOCOL,
            'action': 'ip-ban-list',
            'outcome': 'ok',
            'items': items,
            'total': total,
            'active_only': active_only,
        }
    if data.get('outcome') != 'applied':
        return None
    if not _valid_ip_common(data, expected_action, 'applied'):
        return None
    entry = _sanitize_ip_entry(data.get('entry'))
    if entry is None:
        return None
    replay = data.get('idempotent_replay') is True
    if action == 'ipunban':
        if entry['lifted_at'] is None:
            return None
        if not _ip_targets_overlap(target, entry['target']):
            return None
    else:
        if target and entry['target'] != target:
            return None
        if expires_at == '-':
            if entry['mode'] != 'permanent' or entry['expires_at'] is not None:
                return None
        else:
            expected_expires = _expires_timestamp(expires_at)
            if (
                expected_expires is None or entry['mode'] != 'temporary'
                or entry['expires_at'] != expected_expires
            ):
                return None
        if entry['lifted_at'] is not None and not replay:
            return None
    return {
        'ok': True,
        'protocol': IPBAN_PROTOCOL,
        'action': expected_action,
        'outcome': 'applied',
        'idempotent_replay': data['idempotent_replay'],
        'operation_id': data['operation_id'],
        'entry': entry,
    }


def _handle_ip_result(
    action: str, target: str, expires_at: str, data: object, returncode: int
) -> dict:
    mutation = action in ('ipban', 'ipunban')
    expected_action = {
        'ipban': 'ip-ban',
        'ipunban': 'ip-unban',
        'ipban-list': 'ip-ban-list',
    }[action]
    if isinstance(data, dict) and data.get('protocol') == IPBAN_PROTOCOL:
        data_action = data.get('action')
        action_matches = data_action is None or data_action == expected_action
        if action_matches:
            outcome = data.get('outcome')
            if outcome == 'rejected':
                code = data.get('error_code')
                raw_error = data.get('error')
                raw_text = _redact_sensitive(raw_error).strip()[:500] if isinstance(raw_error, str) else ''
                mapped = ERROR_CODE_MESSAGES.get(code) if isinstance(code, str) else None
                error_text = mapped or _clean_account_error(raw_error, code)
                result = {
                    'ok': False,
                    'outcome': 'rejected',
                    'error': error_text,
                    'uncertain': False,
                }
                if isinstance(code, str) and re.fullmatch(r'[A-Z_]{1,64}', code):
                    result['error_code'] = code
                if raw_text and raw_text != error_text:
                    result['error_detail'] = raw_text
                return result
            if outcome == 'unknown':
                code = data.get('error_code')
                raw_error = data.get('error')
                raw_text = _redact_sensitive(raw_error).strip()[:500] if isinstance(raw_error, str) else ''
                mapped = ERROR_CODE_MESSAGES.get(code) if isinstance(code, str) else None
                error_text = mapped or raw_text or '结果未知，请稍后使用同一操作键重试。'
                result = {
                    'ok': False,
                    'outcome': 'unknown',
                    'error': error_text,
                    'uncertain': mutation,
                }
                if isinstance(code, str) and re.fullmatch(r'[A-Z_]{1,64}', code):
                    result['error_code'] = code
                if raw_text and raw_text != error_text:
                    result['error_detail'] = raw_text
                return result
            success_outcome = 'ok' if action == 'ipban-list' else 'applied'
            if outcome == success_outcome:
                result = _ip_success(action, data, target, expires_at)
                if result is not None and returncode == 0:
                    return result
        return {
            'ok': False,
            'outcome': 'unknown' if mutation else 'malformed',
            'error': '内部策略响应格式无效',
            'uncertain': mutation,
        }
    if mutation:
        return {
            'ok': False,
            'outcome': 'unknown',
            'error': GENERIC_IP_UNKNOWN_ERROR,
            'uncertain': True,
        }
    return {
        'ok': False,
        'error': GENERIC_OPERATION_ERROR,
        'uncertain': False,
    }


def _report_has_control(text: str) -> bool:
    return _REPORT_CONTROL_RE.search(text) is not None


def _report_iso_z(value: object) -> datetime | None:
    """严格匹配 server CLI 的 ``_is_iso_z``：UTC 秒级 ``YYYY-MM-DDTHH:MM:SSZ``。"""
    if not isinstance(value, str) or not REPORT_ISO_Z_RE.fullmatch(value):
        return None
    try:
        return datetime(
            int(value[0:4]), int(value[5:7]), int(value[8:10]),
            int(value[11:13]), int(value[14:16]), int(value[17:19]),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None


def _valid_report_id(value: object) -> bool:
    if not isinstance(value, str) or not REPORT_ID_RE.fullmatch(value):
        return False
    try:
        year, month, day = (int(part) for part in value.split('-'))
        datetime(year, month, day)
    except ValueError:
        return False
    return True


def _valid_report_scenario(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_REPORT_CHARS
        and value == value.strip()
        and value.isprintable()
        and not _report_has_control(value)
    )


def _valid_report_target(value: object, scope: object) -> bool:
    """按 host 报告生成器与 server CLI 的规范化规则校验 target/scope。"""
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if '%' in value or _report_has_control(value):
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


def _report_seconds_between(later: datetime, earlier: datetime) -> int:
    return max(0, int((later - earlier).total_seconds()))


def _valid_report_item(
    item: object, window_start: datetime, window_end: datetime
) -> dict | None:
    if not isinstance(item, dict) or set(item) != _REPORT_ITEM_KEYS:
        return None
    target = item.get('target')
    scope = item.get('scope')
    scenario = item.get('scenario')
    origin = item.get('origin')
    created_raw = item.get('created_at')
    expires_raw = item.get('expires_at')
    duration = item.get('duration_seconds')
    elapsed = item.get('elapsed_seconds')
    if not (
        _valid_report_target(target, scope)
        and _valid_report_scenario(scenario)
        and origin in _REPORT_ORIGINS
    ):
        return None
    created_at = _report_iso_z(created_raw)
    if created_at is None or not (window_start <= created_at < window_end):
        return None
    expires_at = None
    if expires_raw is not None:
        expires_at = _report_iso_z(expires_raw)
        if expires_at is None:
            return None
    if expires_at is None:
        if duration is not None:
            return None
        expected_elapsed = _report_seconds_between(window_end, created_at)
    else:
        if type(duration) is not int:
            return None
        expected_duration = _report_seconds_between(expires_at, created_at)
        if duration != expected_duration:
            return None
        expected_elapsed = _report_seconds_between(min(expires_at, window_end), created_at)
    if type(elapsed) is not int or elapsed < 0 or elapsed != expected_elapsed:
        return None
    return {
        'target': target,
        'scope': scope,
        'scenario': scenario,
        'origin': origin,
        'created_at': created_raw,
        'expires_at': expires_raw,
        'duration_seconds': duration,
        'elapsed_seconds': elapsed,
    }


def _valid_report_capi(capi: object) -> dict | None:
    if not isinstance(capi, dict) or set(capi) != _REPORT_CAPI_KEYS:
        return None
    count = capi.get('count')
    raw_rows = capi.get('by_scenario')
    if type(count) is not int or count < 0 or not isinstance(raw_rows, list):
        return None
    rows = []
    scenarios = set()
    pairs = []
    total = 0
    for row in raw_rows:
        if not isinstance(row, dict) or set(row) != _REPORT_CAPI_ITEM_KEYS:
            return None
        scenario = row.get('scenario')
        row_count = row.get('count')
        if (
            not _valid_report_scenario(scenario)
            or scenario in scenarios
            or type(row_count) is not int or row_count <= 0
        ):
            return None
        scenarios.add(scenario)
        total += row_count
        pairs.append((scenario, row_count))
        rows.append({'scenario': scenario, 'count': row_count})
    if total != count:
        return None
    if pairs != sorted(pairs, key=lambda pair: (-pair[1], pair[0])):
        return None
    return {'count': count, 'by_scenario': rows}


def _valid_report(obj: object) -> dict | None:
    if not isinstance(obj, dict) or set(obj) != _REPORT_KEYS:
        return None
    version = obj.get('schema_version')
    report_id = obj.get('report_id')
    backfilled = obj.get('backfilled')
    raw_items = obj.get('items')
    if (
        type(version) is not int or version != 1
        or not _valid_report_id(report_id)
        or type(backfilled) is not bool
        or not isinstance(raw_items, list)
    ):
        return None
    year, month, day = (int(part) for part in report_id.split('-'))
    expected_end = datetime(year, month, day, tzinfo=timezone.utc)
    expected_start = expected_end - timedelta(days=1)
    generated_at = _report_iso_z(obj.get('generated_at'))
    window_start = _report_iso_z(obj.get('window_start'))
    window_end = _report_iso_z(obj.get('window_end'))
    if generated_at is None or window_start is None or window_end is None:
        return None
    if window_start != expected_start or window_end != expected_end:
        return None
    if generated_at < window_end:
        return None
    items = []
    for raw_item in raw_items:
        item = _valid_report_item(raw_item, window_start, window_end)
        if item is None:
            return None
        items.append(item)
    capi = _valid_report_capi(obj.get('capi'))
    if capi is None:
        return None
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


def _valid_report_list(value: object) -> list[dict] | None:
    if not isinstance(value, list):
        return None
    reports = []
    previous = None
    for raw in value:
        report = _valid_report(raw)
        if report is None:
            return None
        report_id = report['report_id']
        if previous is not None and report_id <= previous:
            return None
        previous = report_id
        reports.append(report)
    return reports


def _report_error_text(code: str, raw_error: str) -> str:
    mapped = _REPORT_ERROR_MESSAGES.get(code)
    if mapped:
        return mapped
    cleaned = _redact_sensitive(raw_error).strip()
    return cleaned[:500] or '内部策略响应格式无效'


def _report_fail(
    error: str,
    *,
    error_code: str = '',
    outcome: str = '',
    uncertain: bool = False,
) -> dict:
    result = {'ok': False, 'error': error[:500]}
    if outcome:
        result['outcome'] = outcome
    result['uncertain'] = uncertain
    if error_code:
        result['error_code'] = error_code
    return result


def _report_cli_failure(
    data: object, returncode: int, expected_action: str
) -> tuple[str, str, str] | None:
    """校验 server CLI 的严格五字段失败响应（exit 1）。"""
    if returncode != 1 or not isinstance(data, dict):
        return None
    if data.get('protocol') != REPORT_PROTOCOL:
        return None
    if set(data) != _REPORT_FAILURE_KEYS:
        return None
    outcome = data.get('outcome')
    if outcome not in ('rejected', 'unknown'):
        return None
    if data.get('action') not in (expected_action, 'unknown'):
        return None
    code = data.get('error_code')
    if not isinstance(code, str) or code not in _REPORT_ERROR_CODES:
        return None
    error = data.get('error')
    if not isinstance(error, str) or not error.strip():
        return None
    return outcome, code, error


def _report_cli_failure_result(
    data: object, returncode: int, expected_action: str, *, ack: bool
) -> dict | None:
    parsed = _report_cli_failure(data, returncode, expected_action)
    if parsed is None:
        return None
    outcome, code, raw_error = parsed
    text = _report_error_text(code, raw_error)
    if ack:
        if outcome == 'rejected':
            return _report_fail(
                text, error_code=code, outcome='rejected', uncertain=False
            )
        return _report_fail(
            text, error_code=code, outcome='unknown', uncertain=True
        )
    return _report_fail(
        text, error_code=code, outcome=outcome, uncertain=False
    )


def _handle_report_pending_result(data: object, returncode: int) -> dict:
    if (
        returncode == 0
        and isinstance(data, dict)
        and data.get('protocol') == REPORT_PROTOCOL
        and set(data) == _REPORT_PENDING_SUCCESS_KEYS
        and data.get('action') == 'report-pending'
        and data.get('outcome') == 'ok'
    ):
        reports = _valid_report_list(data.get('reports'))
        if reports is not None:
            return {'ok': True, 'reports': reports}
    failure = _report_cli_failure_result(
        data, returncode, 'report-pending', ack=False
    )
    if failure is not None:
        return failure
    return _report_fail(
        '内部策略响应格式无效',
        error_code='HOST_OPERATION_FAILED',
        outcome='unknown',
        uncertain=False,
    )


def _handle_report_ack_result(
    report_id: str, message_ids: list[int], data: object, returncode: int
) -> dict:
    if (
        returncode == 0
        and isinstance(data, dict)
        and data.get('protocol') == REPORT_PROTOCOL
        and set(data) == _REPORT_ACK_SUCCESS_KEYS
        and data.get('action') == 'report-ack'
        and data.get('outcome') == 'acked'
    ):
        rid = data.get('report_id')
        ids = data.get('message_ids')
        replay = data.get('idempotent_replay')
        delivered_at = data.get('delivered_at')
        if (
            rid == report_id
            and isinstance(ids, list)
            and 1 <= len(ids) <= MAX_ACK_MESSAGE_IDS
            and all(
                type(value) is int and value != 0 and abs(value) <= MAX_MESSAGE_ID
                for value in ids
            )
            and ids == message_ids
            and type(replay) is bool
            and _report_iso_z(delivered_at) is not None
        ):
            return {
                'ok': True,
                'report_id': report_id,
                'message_ids': list(message_ids),
                'idempotent_replay': replay,
                'delivered_at': delivered_at,
            }
    failure = _report_cli_failure_result(
        data, returncode, 'report-ack', ack=True
    )
    if failure is not None:
        return failure
    return _report_fail(
        '内部策略响应格式无效',
        error_code='HOST_OPERATION_FAILED',
        outcome='unknown',
        uncertain=True,
    )


def _parse_message_ids_csv(value: str) -> list[int] | None:
    """与 server CLI 一致：1–200 个 64 位内非零有符号整数字面量（``^-?[0-9]{1,64}$``）。"""
    if not isinstance(value, str) or not value or len(value) > MAX_ACK_CSV_CHARS:
        return None
    parts = value.split(',')
    if not 1 <= len(parts) <= MAX_ACK_MESSAGE_IDS:
        return None
    ids: list[int] = []
    for part in parts:
        if not re.fullmatch(r'-?[0-9]{1,64}', part):
            return None
        number = int(part)
        if number == 0:
            return None
        ids.append(number)
    return ids


def _report_config_failure(action: str) -> dict:
    if action == 'report-ack':
        return _report_fail(
            '运维配置异常，请联系管理员。',
            error_code='HOST_OPERATION_FAILED',
            outcome='rejected',
            uncertain=False,
        )
    return _report_fail(
        '运维配置异常，请联系管理员。',
        error_code='HOST_OPERATION_FAILED',
        outcome='rejected',
        uncertain=False,
    )


def _parse_report_cli_stdout(stdout: object) -> dict | None:
    """report 动作严格解析 server CLI stdout：完整 JSON，不容忍前后噪声。"""
    if not isinstance(stdout, str):
        return None
    raw = stdout.strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _call_cli(action: str, user_id: int | None, reason: str, key: str | None, *, query: str = '', expires_at: str = '', target: str = '', report_id: str = '', message_ids: list[int] | None = None) -> dict:
    python = _setting('OPS_PYTHON') or sys.executable
    if action in IPBAN_ACTIONS or action in REPORT_ACTIONS:
        script = _setting('OPS_IPBAN_SCRIPT')
        ssh_host = _setting('OPS_IPBAN_SSH_HOST')
        identity = _setting('OPS_IPBAN_IDENTITY')
    else:
        script = _setting('OPS_POLICY_SCRIPT')
        ssh_host = _setting('OPS_SSH_HOST')
        identity = _setting('OPS_SSH_IDENTITY')
    if not script or not Path(script).is_absolute() or not Path(script).is_file():
        if action in REPORT_ACTIONS:
            return _report_config_failure(action)
        return {'ok': False, 'error': '运维配置异常，请联系管理员。', 'uncertain': False}
    if not re.fullmatch(r'(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9_][A-Za-z0-9_.-]*', ssh_host):
        if action in REPORT_ACTIONS:
            return _report_config_failure(action)
        return {'ok': False, 'error': '运维配置异常，请联系管理员。', 'uncertain': False}
    if action in REPORT_ACTIONS:
        argv = [python, '-I', script, '--ssh', ssh_host]
        if identity:
            argv.extend(('-i', identity))
        if action == 'report-pending':
            argv.append('report-pending')
        else:
            ids_csv = ','.join(str(value) for value in (message_ids or []))
            argv.extend((
                'report-ack',
                f'--report-id={report_id}',
                f'--message-ids={ids_csv}',
                '--apply',
            ))
    elif action in IPBAN_ACTIONS:
        argv = [python, '-I', script, '--ssh', ssh_host]
        if identity:
            argv.extend(('-i', identity))
        requested_by = (os.environ.get('QQBOT_OPS_REQUESTED_BY') or '').strip()
        if requested_by and not _REQUESTED_BY_RE.fullmatch(requested_by):
            requested_by = ''
        if action == 'ipban':
            argv.extend((
                'ip-ban',
                f'--target={target}',
                f'--reason={reason}',
                '--permanent' if expires_at == '-' else f'--expires-at={expires_at}',
            ))
            if requested_by:
                argv.append(f'--requested-by={requested_by}')
            argv.extend(('--apply', f'--key={key}'))
        elif action == 'ipunban':
            argv.extend((
                'ip-unban',
                f'--target={target}',
                f'--reason={reason}',
            ))
            if requested_by:
                argv.append(f'--requested-by={requested_by}')
            argv.extend(('--apply', f'--key={key}'))
        else:
            argv.append('ip-ban-list')
            if target:
                argv.append(f'--target={target}')
            argv.extend(('--all', '--limit=20'))
    elif action in BAN_LIST_ACTIONS:
        argv = [python, '-I', script, '--ssh', ssh_host]
        if identity:
            argv.extend(('-i', identity))
        if action == 'ban':
            argv.extend((
                'account-ban',
                f'--user-id={user_id}',
                f'--reason={reason}',
                '--permanent' if expires_at == '-' else f'--expires-at={expires_at}',
                '--apply',
                f'--key={key}',
            ))
        elif action == 'unban':
            argv.extend((
                'account-unban',
                f'--user-id={user_id}',
                f'--reason={reason}',
                '--apply',
                f'--key={key}',
            ))
        else:
            argv.append('account-ban-list')
            if user_id is not None:
                argv.append(f'--user-id={user_id}')
            argv.extend(('--all', f'--limit={BAN_LIST_LIMIT}'))
    else:
        argv = [python, '-I', script, '--ssh', ssh_host, '--channel', 'dev']
        if identity:
            argv.extend(('-i', identity))
        if action == 'list':
            argv.append('show')
        elif action == 'search':
            argv.extend(('dev-search', f'--query={query}'))
        elif action == 'lookup':
            argv.extend(('dev-lookup', f'--user-id={user_id}'))
        else:
            cli_action = 'dev-grant' if action == 'grant' else 'dev-revoke'
            argv.extend((
                cli_action,
                f'--user-id={user_id}',
                f'--reason={reason}',
                '--apply',
                f'--key={key}',
            ))
    cli_timeout = REPORT_CLI_TIMEOUT if action in REPORT_ACTIONS else 120
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding='utf-8',
            errors='replace',
            timeout=cli_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        if action in REPORT_ACTIONS:
            if action == 'report-pending':
                return _report_fail(
                    '查询待发日报超时，请稍后重试。',
                    error_code='HOST_OPERATION_FAILED',
                    outcome='unknown',
                    uncertain=False,
                )
            return _report_fail(
                '日报确认请求超时或结果未知，请稍后重试。',
                error_code='HOST_OPERATION_FAILED',
                outcome='unknown',
                uncertain=True,
            )
        if action == 'lookup':
            return {'ok': False, 'error': '查询测试账号昵称超时', 'uncertain': False}
        if action in ('ipban', 'ipunban'):
            return {
                'ok': False,
                'outcome': 'unknown',
                'error': '请求超时或结果未知，请先用 .ops ipban list 核对封禁状态。',
                'uncertain': True,
            }
        if action == 'ipban-list':
            return {'ok': False, 'error': '查询 IP 封禁列表超时', 'uncertain': False}
        if action in ('ban', 'unban'):
            return {
                'ok': False,
                'outcome': 'unknown',
                'error': '请求超时或结果未知，请先用 .ops ban list 核对封禁状态。',
                'uncertain': True,
            }
        if action == 'ban-list':
            return {'ok': False, 'error': '查询封禁列表超时', 'uncertain': False}
        return {
            'ok': False,
            'error': '请求超时或结果未知，请先用 .ops dev list 确认当前名单。',
            'uncertain': action != 'list',
        }
    except OSError:
        if action in REPORT_ACTIONS:
            if action == 'report-pending':
                return _report_fail(
                    GENERIC_OPERATION_ERROR,
                    error_code='HOST_OPERATION_FAILED',
                    outcome='unknown',
                    uncertain=False,
                )
            return _report_fail(
                '日报确认请求结果未知，请稍后重试。',
                error_code='HOST_OPERATION_FAILED',
                outcome='unknown',
                uncertain=True,
            )
        return {'ok': False, 'error': GENERIC_OPERATION_ERROR, 'uncertain': False}
    if action in REPORT_ACTIONS:
        data = _parse_report_cli_stdout(proc.stdout)
        if action == 'report-pending':
            return _handle_report_pending_result(data, proc.returncode)
        return _handle_report_ack_result(
            report_id, list(message_ids or []), data, proc.returncode
        )
    if action in IPBAN_ACTIONS:
        data = _extract_json_object(proc.stdout or '', proc.stderr or '')
        return _handle_ip_result(action, target, expires_at, data, proc.returncode)
    if action in BAN_LIST_ACTIONS:
        data = _extract_json_object(proc.stdout or '', proc.stderr or '')
        return _handle_account_result(action, user_id, expires_at, data, proc.returncode)
    data = _extract_json_object(proc.stdout or '')
    uncertain = action != 'list' and RETRY_HINT in (proc.stderr or '')
    if action == 'list':
        snapshot = _valid_snapshot(data)
        if proc.returncode == 0 and snapshot is not None:
            items, revision = snapshot
            result = {'ok': True, 'items': items, 'revision': revision, **_gate(data)}
            _, profiles = _profiles_field(data)
            if profiles is not None:
                result['dev_tester_profiles'] = profiles
            return result
        return {
            'ok': False,
            'error': _dev_error_from_stderr(proc.stderr or '') or GENERIC_OPERATION_ERROR,
            'uncertain': False,
        }
    if action == 'search':
        found = _search_items(data, query) if proc.returncode == 0 else None
        if found is not None:
            return found
        return {
            'ok': False,
            'error': _dev_error_from_stderr(proc.stderr or '') or GENERIC_OPERATION_ERROR,
            'uncertain': False,
        }
    if action == 'lookup':
        profile = _lookup_profile(data, user_id) if proc.returncode == 0 else None
        if profile is not None:
            return {'ok': True, 'profile': profile}
        return {
            'ok': False,
            'error': _dev_error_from_stderr(proc.stderr or '') or GENERIC_OPERATION_ERROR,
            'uncertain': False,
        }
    snapshot = _valid_snapshot(data)
    _, profiles = _profiles_field(data)
    target_raw = data.get('target_profile') if isinstance(data, dict) else None
    target_profile = _valid_profile(target_raw) if target_raw is not None else None
    if snapshot is not None and (
        proc.returncode == 0 or (proc.returncode == 1 and data.get('superseded') is True)
    ) and (
        isinstance(data.get('operation_id'), str) and data['operation_id'].strip()
        and type(data.get('superseded')) is bool
        and all(
            type(data.get(field)) is int and data[field] >= 0
            for field in ('written_revision', 'revoked_sessions', 'revoked_tickets')
        )
    ):
        items, revision = snapshot
        result = {
            'ok': True,
            'items': items,
            'revision': revision,
            'written_revision': data['written_revision'],
            'superseded': data['superseded'],
            'operation_id': data['operation_id'],
            'revoked_sessions': data['revoked_sessions'],
            'revoked_tickets': data['revoked_tickets'],
            **_gate(data),
        }
        if profiles is not None:
            result['dev_tester_profiles'] = profiles
        if target_profile is not None:
            result['target_profile'] = target_profile
        return result
    return {
        'ok': False,
        'error': _dev_error_from_stderr(proc.stderr or '') or GENERIC_OPERATION_ERROR,
        'uncertain': uncertain,
    }


def _parse_user_id_text(text: str) -> int | None:
    if not re.fullmatch(r'[1-9][0-9]{0,9}', text or ''):
        return None
    user_id = int(text)
    return user_id if 1 <= user_id <= MAX_USER_ID else None


def _valid_reason(reason: str, limit: int) -> str | None:
    reason = (reason or '').strip()
    if not 1 <= len(reason) <= limit or _CONTROL_RE.search(reason):
        return None
    return reason


def _expires_timestamp(value: str) -> int | None:
    if not _ISO_UTC_RE.fullmatch(value or ''):
        return None
    try:
        parsed = datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    timestamp = int(parsed.timestamp())
    return timestamp if 1 <= timestamp <= MAX_TIMESTAMP else None


def _valid_expires_at(value: str) -> bool:
    return value == '-' or _expires_timestamp(value) is not None


def main(argv: list[str]) -> int:
    if len(argv) < 1 or argv[0] not in (
        'list', 'search', 'lookup', 'grant', 'revoke', 'ban', 'unban', 'ban-list',
        'ipban', 'ipunban', 'ipban-list', 'report-pending', 'report-ack',
    ):
        _fail('runner 参数无效')
        return 0
    action = argv[0]
    if action == 'list':
        if len(argv) != 1:
            _fail('runner 参数无效')
            return 0
        _emit(_call_cli('list', None, '', None))
        return 0
    if action == 'search':
        if len(argv) != 2:
            _fail('runner 参数无效')
            return 0
        query = argv[1].strip()
        if (
            not 1 <= len(query) <= 64
            or _CONTROL_RE.search(query)
        ):
            _fail('昵称关键字无效')
            return 0
        _emit(_call_cli('search', None, '', None, query=query))
        return 0
    if action == 'lookup':
        if len(argv) != 2:
            _fail('runner 参数无效')
            return 0
        user_id = _parse_user_id_text(argv[1])
        if user_id is None:
            _fail('用户 ID 无效')
            return 0
        _emit(_call_cli('lookup', user_id, '', None))
        return 0
    if action == 'ipban':
        if len(argv) != 5:
            _fail('runner 参数无效')
            return 0
        target_info, _ = _parse_ip_target(argv[1])
        if target_info is None:
            _fail('IP/CIDR 目标无效')
            return 0
        expires_at = argv[2]
        if not _valid_expires_at(expires_at):
            _fail('到期时间无效')
            return 0
        reason = _valid_reason(argv[3], MAX_BAN_REASON)
        if reason is None:
            _fail('原因无效')
            return 0
        key = argv[4]
        if not KEY_RE.fullmatch(key):
            _fail('幂等键无效')
            return 0
        _emit(_call_cli(
            'ipban', None, reason, key, expires_at=expires_at,
            target=target_info['target'],
        ))
        return 0
    if action == 'ipunban':
        if len(argv) != 4:
            _fail('runner 参数无效')
            return 0
        target_info, _ = _parse_ip_target(argv[1])
        if target_info is None:
            _fail('IP/CIDR 目标无效')
            return 0
        reason = _valid_reason(argv[2], MAX_BAN_REASON)
        if reason is None:
            _fail('原因无效')
            return 0
        key = argv[3]
        if not KEY_RE.fullmatch(key):
            _fail('幂等键无效')
            return 0
        _emit(_call_cli(
            'ipunban', None, reason, key, target=target_info['target'],
        ))
        return 0
    if action == 'ipban-list':
        if len(argv) not in (1, 2):
            _fail('runner 参数无效')
            return 0
        target = ''
        if len(argv) == 2:
            target_info, _ = _parse_ip_target(argv[1])
            if target_info is None:
                _fail('IP/CIDR 目标无效')
                return 0
            target = target_info['target']
        _emit(_call_cli('ipban-list', None, '', None, target=target))
        return 0
    if action == 'report-pending':
        if len(argv) != 1:
            _emit(_report_fail(
                'runner 参数无效',
                error_code='VALIDATION_ERROR',
                outcome='rejected',
                uncertain=False,
            ))
            return 0
        _emit(_call_cli('report-pending', None, '', None))
        return 0
    if action == 'report-ack':
        if len(argv) != 3:
            _emit(_report_fail(
                'runner 参数无效',
                error_code='VALIDATION_ERROR',
                outcome='rejected',
                uncertain=False,
            ))
            return 0
        report_id = argv[1]
        if not _valid_report_id(report_id):
            _emit(_report_fail(
                '日报 ID 无效',
                error_code='VALIDATION_ERROR',
                outcome='rejected',
                uncertain=False,
            ))
            return 0
        message_ids = _parse_message_ids_csv(argv[2])
        if message_ids is None:
            _emit(_report_fail(
                '消息 ID 列表无效',
                error_code='VALIDATION_ERROR',
                outcome='rejected',
                uncertain=False,
            ))
            return 0
        _emit(_call_cli(
            'report-ack', None, '', None,
            report_id=report_id, message_ids=message_ids,
        ))
        return 0
    if action == 'ban-list':
        if len(argv) not in (1, 2):
            _fail('runner 参数无效')
            return 0
        user_id = None
        if len(argv) == 2:
            user_id = _parse_user_id_text(argv[1])
            if user_id is None:
                _fail('用户 ID 无效')
                return 0
        _emit(_call_cli('ban-list', user_id, '', None))
        return 0
    if action == 'ban':
        if len(argv) != 5:
            _fail('runner 参数无效')
            return 0
        user_id = _parse_user_id_text(argv[1])
        if user_id is None:
            _fail('用户 ID 无效')
            return 0
        expires_at = argv[2]
        if not _valid_expires_at(expires_at):
            _fail('到期时间无效')
            return 0
        reason = _valid_reason(argv[3], MAX_BAN_REASON)
        if reason is None:
            _fail('原因无效')
            return 0
        key = argv[4]
        if not KEY_RE.fullmatch(key):
            _fail('幂等键无效')
            return 0
        _emit(_call_cli('ban', user_id, reason, key, expires_at=expires_at))
        return 0
    if action == 'unban':
        if len(argv) != 4:
            _fail('runner 参数无效')
            return 0
        user_id = _parse_user_id_text(argv[1])
        if user_id is None:
            _fail('用户 ID 无效')
            return 0
        reason = _valid_reason(argv[2], MAX_BAN_REASON)
        if reason is None:
            _fail('原因无效')
            return 0
        key = argv[3]
        if not KEY_RE.fullmatch(key):
            _fail('幂等键无效')
            return 0
        _emit(_call_cli('unban', user_id, reason, key))
        return 0
    if len(argv) != 4:
        _fail('runner 参数无效')
        return 0
    user_id = _parse_user_id_text(argv[1])
    if user_id is None:
        _fail('用户 ID 无效')
        return 0
    reason = _valid_reason(argv[2], MAX_DEV_REASON)
    if reason is None:
        _fail('原因无效')
        return 0
    key = argv[3]
    if not KEY_RE.fullmatch(key):
        _fail('幂等键无效')
        return 0
    _emit(_call_cli(action, user_id, reason, key))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
