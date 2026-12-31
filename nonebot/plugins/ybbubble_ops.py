"""Ybbubble-Ops：仅限指定 QQ 群的测试人员名单与账号封禁运维插件。

私聊和其他群一律静默；目标群、受信任本地 runner 路径与解释器都由部署机
本地 env（`local/bot.env` 或 `nonebot/.env`）提供，仓库不包含任何群号或
内部接口细节：

- `QQBOT_OPS_ALLOWED_GROUP`：唯一允许使用插件的群号；
- `QQBOT_OPS_RUNNER`：受信任本地 Python runner 的绝对路径（接口见
  `ybbubble_ops_logic.py` 顶部说明）；
- `QQBOT_OPS_PYTHON`：可选，运行 runner 的解释器路径，默认当前解释器。

指令（仅限指定群；命中允许群的非匿名成员均可使用）：
- `.ops dev list`：只读查询当前名单与修订号；runner 返回昵称资料时显示
  `昵称（用户 ID）`，旧 runner 无资料时回退纯用户 ID；
- `.ops dev add <用户 ID> <原因>`：先通过只读 `lookup` 查询昵称后预览添加（查询失败仅回退 ID）；
- `.ops dev add <昵称> <原因>`：按 YBBubble 昵称搜索候选，回复编号列表，
  同一操作人在 60 秒内发送 `.ops dev select <序号>` 选择后再确认；
- `.ops dev remove <用户 ID> <原因>`：查询昵称后预览移除；
- `.ops dev confirm` / `.ops confirm`：确认待处理的添加/移除/封禁/解封操作；
- `.ops ban <用户 ID> <原因> --days N|--permanent`：查询昵称后预览封禁；
- `.ops ban <昵称> <原因> --days N|--permanent`：按昵称搜索候选，同一操作人
  60 秒内发送 `.ops ban select <序号>`（或 `.ops select <序号>`）选择后预览封禁；
- `.ops unban <用户 ID> <原因>`：查询昵称后预览解封；
- `.ops unban <昵称> <原因>`：按昵称搜索候选，同一操作人 60 秒内发送
  `.ops unban select <序号>`（或 `.ops select <序号>`）选择后预览解封；
- `.ops ban list [用户 ID]`：只读查询封禁记录；
- `.ops ipban <IP|CIDR> <原因> --hours N|--days N|--permanent`：预览封禁 IP/CIDR
  （时长显式三选一；IPv4 最宽 /24、IPv6 最宽 /64）；60 秒内 `.ops confirm` 提交；
- `.ops ipunban <IP|CIDR> <原因>`：预览解封 IP/CIDR 后 `.ops confirm` 提交；
- `.ops ipban list [IP|CIDR]`：只读查询 IP 封禁条目。

提交结果未知时待确认状态保留 600 秒，可再次 `confirm` 复用原幂等键重试。

每次实际查询、添加、移除、封禁、解封、IP 封禁/解封都会在
`data/ybbubble_ops_audit.jsonl` 记录操作人 QQ id、昵称与群名片，并写入机器人日志
（`[ybbubble_ops]` 前缀）。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageEvent
from nonebot.params import CommandArg
from muicebot.plugin import PluginMetadata

try:
    import gate_logic
    import ybbubble_ops_logic as logic
    from command_policy import has_command_prefix
    from private_env import get_private
except ImportError:  # 不是从 nonebot 目录启动的，把工程根补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import gate_logic
    import ybbubble_ops_logic as logic
    from command_policy import has_command_prefix
    from private_env import get_private

__plugin_meta__ = PluginMetadata(
    name='Ybbubble-Ops',
    description='YBBubble 运维：测试人员名单、账号封禁与 IP 封禁（仅限指定群，群成员可用）',
    usage=logic.USAGE,
)

_ALLOWED_GROUP = get_private('QQBOT_OPS_ALLOWED_GROUP')
_RUNNER = get_private('QQBOT_OPS_RUNNER')
_PYTHON = get_private('QQBOT_OPS_PYTHON') or sys.executable
_PENDING = logic.PendingConfirms()
_SELECTIONS = logic.PendingSelections()
_SLOT = asyncio.Lock()
matcher = on_command('ops', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)

gate_logic.register_help_rows([
    ('ops dev list', '查看测试人员名单（仅指定群）'),
    ('ops dev add <用户 ID|昵称> <原因>', '按 ID 预览添加；按昵称搜索并返回候选列表（仅指定群）'),
    ('ops dev select <序号>', '60 秒内选择昵称搜索结果，随后发送 confirm 提交（仅指定群）'),
    ('ops dev remove <用户 ID> <原因>', '预览移除测试账号，60 秒内发送 confirm 提交（仅指定群）'),
    ('ops dev confirm', '确认并提交待处理的添加/移除操作（仅指定群）'),
    ('ops ban <用户 ID|昵称> <原因> --days N|--permanent', '按 ID 预览封禁，或按昵称搜索候选（群成员可用、仅指定群）'),
    ('ops ban select <序号>', '60 秒内选择封禁昵称搜索候选，随后发送 .ops confirm 提交（仅指定群）'),
    ('ops unban <用户 ID|昵称> <原因>', '按 ID 预览解封，或按昵称搜索候选（群成员可用、仅指定群）'),
    ('ops unban select <序号>', '60 秒内选择解封昵称搜索候选，随后发送 .ops confirm 提交（仅指定群）'),
    ('ops ban list [用户 ID]', '查看封禁记录（群成员可用、仅指定群）'),
    ('ops select <序号>', '60 秒内选择最近的昵称搜索候选（dev/封禁/解封，仅指定群）'),
    ('ops ipban <IP|CIDR> <原因> --hours N|--days N|--permanent', '预览封禁 IP/CIDR，60 秒内发送 .ops confirm 提交（群成员可用、仅指定群；IPv4 最宽 /24、IPv6 最宽 /64）'),
    ('ops ipunban <IP|CIDR> <原因>', '预览解封 IP/CIDR，60 秒内发送 .ops confirm 提交（群成员可用、仅指定群）'),
    ('ops ipban list [IP|CIDR]', '查看 IP 封禁记录（群成员可用、仅指定群）'),
    ('ops confirm', '确认并提交待处理的添加/移除/账号封禁与解封/IP 封禁与解封操作（仅指定群）'),
])


def _sender_field(sender, name: str) -> str:
    if isinstance(sender, dict):
        return str(sender.get(name, '') or '')
    return str(getattr(sender, name, '') or '')


def _operator(event: MessageEvent) -> logic.Operator:
    sender = getattr(event, 'sender', None)
    return logic.Operator(
        qq_id=str(event.get_user_id()),
        nickname=logic.clean_display(_sender_field(sender, 'nickname')),
        card=logic.clean_display(_sender_field(sender, 'card')),
    )


def _log(prefix: str, operator: logic.Operator, extra: str = '') -> None:
    logger.info(
        f'[ybbubble_ops] {prefix} operator_qq={operator.qq_id} '
        f'nickname={operator.nickname or "-"} card={operator.card or "-"}{extra}'
    )


async def _record(
    operator: logic.Operator,
    group_id: int,
    action: str,
    *,
    ok: bool,
    request: logic.Request | None = None,
    key: str | None = None,
    result: logic.RunResult | None = None,
    error: str = '',
    nickname: str = '',
) -> str:
    record = logic.audit_record(
        operator, group_id, action, ok=ok, request=request, key=key, result=result,
        error=error, nickname=nickname,
    )
    suffix = ''
    try:
        await asyncio.to_thread(logic.write_audit, record)
    except Exception as exc:  # noqa: BLE001 - 审计写入失败不能拖垮回复
        suffix = '\n（本地审计日志写入失败，请管理员检查机器人日志。）'
        logger.exception(f'[ybbubble_ops] 审计日志写入失败：{type(exc).__name__}')
    if result is not None and not result.ok and result.raw_stderr:
        logger.warning(
            f'[ybbubble_ops] runner 原始错误输出（已脱敏/截断）：'
            f'{logic.sanitize_log_text(result.raw_stderr)}'
        )
    if result is not None and not result.ok and isinstance(result.data, dict):
        detail = result.data.get('error_detail')
        if not (isinstance(detail, str) and detail.strip()):
            raw_error = result.data.get('error')
            if (
                isinstance(raw_error, str) and raw_error.strip()
                and raw_error.strip() != result.error
            ):
                detail = raw_error
        if isinstance(detail, str) and detail.strip():
            logger.warning(
                f'[ybbubble_ops] runner 业务错误原文（已脱敏/截断）：'
                f'{logic.sanitize_log_text(detail)}'
            )
    extra = ''
    if request is not None:
        if request.user_id:
            extra += f' user_id={request.user_id}'
        if request.target:
            extra += f' target={request.target}'
        if request.query:
            extra += f' query={request.query}'
    if nickname:
        extra += f' nickname={nickname}'
    _log(action, operator, extra + f' ok={bool(ok)}')
    return suffix


async def _lookup_profile(user_id: int) -> logic.Profile | None:
    """预览前只读查询昵称；失败、超时、忙或旧 runner 不支持时静默降级。"""
    if _SLOT.locked():
        return None
    try:
        # 锁忙时不等待：locked() 已先短路，wait_for 仅兜底极小竞态窗口。
        await asyncio.wait_for(_SLOT.acquire(), timeout=0.05)
    except (asyncio.TimeoutError, TimeoutError):
        return None
    try:
        request = logic.Request(logic.LOOKUP, user_id)
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, python=_PYTHON,
            timeout=logic.LOOKUP_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - lookup 仅用于展示，绝不阻塞预览
        logger.warning(f'[ybbubble_ops] preview lookup 异常：{type(exc).__name__}')
        return None
    finally:
        _SLOT.release()
    return logic.lookup_profile(result, user_id)


async def _search_add(
    bot: Bot, event: GroupMessageEvent, operator: logic.Operator, request: logic.Request
) -> None:
    if _SLOT.locked():
        await bot.send(event, logic.BUSY_TEXT)
        return
    key = (event.group_id, operator.qq_id)
    async with _SLOT:
        _SELECTIONS.discard(key)
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, python=_PYTHON,
        )
        suffix = await _record(
            operator, event.group_id, 'search', ok=result.ok, request=request,
            result=result, error='' if result.ok else result.error,
        )
        if result.ok and isinstance(result.data, dict):
            items = result.data.get('items')
            if isinstance(items, list) and items:
                if request.kind in (logic.BAN, logic.UNBAN):
                    action = request.kind
                else:
                    action = logic.GRANT
                _SELECTIONS.put(
                    key,
                    logic.SearchSelection(
                        request.query,
                        request.reason,
                        tuple(items),
                        action=action,
                        days=request.days,
                        permanent=request.permanent,
                    ),
                )
        if request.kind == logic.BAN:
            extra = '；封禁期限：永久' if request.permanent else f'；封禁时长：{request.days} 天'
            reply = logic.format_search_result(
                result, request.query, request.reason,
                select_command='.ops ban select',
                reason_label='封禁原因',
                extra_hint=extra,
            )
        elif request.kind == logic.UNBAN:
            reply = logic.format_search_result(
                result, request.query, request.reason,
                select_command='.ops unban select',
                reason_label='解封原因',
            )
        else:
            reply = logic.format_search_result(result, request.query, request.reason)
        await bot.send(event, reply + suffix)


async def _select(
    bot: Bot, event: GroupMessageEvent, operator: logic.Operator, request: logic.Request
) -> None:
    key = (event.group_id, operator.qq_id)
    selection = _SELECTIONS.take(key)
    if selection is None:
        await bot.send(event, logic.SELECTION_EXPIRED_TEXT)
        return
    expected_action = request.kind or logic.GRANT
    if request.kind != logic.KIND_ANY and selection.action != expected_action:
        _SELECTIONS.restore(key, selection)
        await bot.send(event, logic.SELECTION_EXPIRED_TEXT)
        return
    index = request.index
    if selection.action == logic.BAN:
        select_command = '.ops ban select'
    elif selection.action == logic.UNBAN:
        select_command = '.ops unban select'
    else:
        select_command = '.ops dev select'
    if index is None or not 1 <= index <= len(selection.candidates):
        _SELECTIONS.restore(key, selection)
        await bot.send(
            event,
            f'序号无效，请发送 1–{len(selection.candidates)} 之间的 '
            f'{select_command} <序号>。',
        )
        return
    candidate = selection.candidates[index - 1]
    if selection.action == logic.BAN:
        pending = logic.make_ban_request(
            candidate['user_id'], selection.reason,
            days=selection.days, permanent=selection.permanent,
        )
        if pending is None:
            _SELECTIONS.restore(key, selection)
            await bot.send(event, '封禁参数无效，请重新搜索并发起封禁。')
            return
    elif selection.action == logic.UNBAN:
        pending = logic.Request(logic.UNBAN, candidate['user_id'], selection.reason)
    else:
        pending = logic.Request(logic.GRANT, candidate['user_id'], selection.reason)
    nickname = (
        logic.clean_display(candidate.get('nickname'), 192)
        or logic.clean_display(candidate.get('character_name'), 128)
    )
    _PENDING.put(key, pending, nickname=nickname)
    _log(
        f'pending:{pending.action}', operator,
        f' user_id={candidate["user_id"]} query={selection.query}'
        + (f' nickname={nickname}' if nickname else ''),
    )
    await bot.send(event, logic.preview_text(pending, nickname))


async def _show(bot: Bot, event: GroupMessageEvent, operator: logic.Operator) -> None:
    if _SLOT.locked():
        await bot.send(event, logic.BUSY_TEXT)
        return
    async with _SLOT:
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, logic.Request(logic.LIST), python=_PYTHON,
        )
        suffix = await _record(
            operator, event.group_id, 'list', ok=result.ok, result=result,
            error='' if result.ok else result.error,
        )
        await bot.send(event, logic.format_list_result(result) + suffix)


async def _show_bans(
    bot: Bot, event: GroupMessageEvent, operator: logic.Operator, request: logic.Request
) -> None:
    if _SLOT.locked():
        await bot.send(event, logic.BUSY_TEXT)
        return
    async with _SLOT:
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, python=_PYTHON,
        )
        suffix = await _record(
            operator, event.group_id, logic.BAN_LIST, ok=result.ok, request=request,
            result=result, error='' if result.ok else result.error,
        )
        await bot.send(
            event,
            logic.format_ban_list_result(result, request.user_id) + suffix,
        )


async def _show_ipbans(
    bot: Bot, event: GroupMessageEvent, operator: logic.Operator, request: logic.Request
) -> None:
    if _SLOT.locked():
        await bot.send(event, logic.BUSY_TEXT)
        return
    async with _SLOT:
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, python=_PYTHON,
        )
        suffix = await _record(
            operator, event.group_id, logic.IPBAN_LIST, ok=result.ok, request=request,
            result=result, error='' if result.ok else result.error,
        )
        await bot.send(
            event,
            logic.format_ipban_list_result(result, request.target or None) + suffix,
        )


async def _confirm(bot: Bot, event: GroupMessageEvent, operator: logic.Operator) -> None:
    if _SLOT.locked():
        await bot.send(event, logic.BUSY_TEXT)
        return
    pending_key = (event.group_id, operator.qq_id)
    operation = _PENDING.take(pending_key)
    if operation is None:
        await bot.send(event, logic.CONFIRM_EXPIRED_TEXT)
        return
    request = operation.request
    # 结果未知的重试必须复用原幂等键和原参数，避免重复追加授权/撤销/封禁。
    if operation.key is None:
        operation.key = logic.new_key(request.action)
    operation_key = operation.key
    async with _SLOT:
        # 变更前先落一条 intent 审计；写不进去就拒绝执行，保证每次变更可追溯。
        intent = logic.audit_record(
            operator, event.group_id, request.action, ok=None,
            request=request, key=operation_key, phase='intent',
            nickname=operation.nickname,
        )
        subject = (
            f' user_id={request.user_id}' if request.user_id is not None
            else (f' target={request.target}' if request.target else '')
        )
        try:
            await asyncio.to_thread(logic.write_audit, intent)
        except Exception as exc:  # noqa: BLE001 - 审计失败必须阻断变更
            logger.exception(f'[ybbubble_ops] 变更前审计写入失败：{type(exc).__name__}')
            _log('intent-failed', operator, f'{subject} key={operation_key}')
            _PENDING.restore(pending_key, operation)
            await bot.send(event, '操作未执行：本地审计日志写入失败，请管理员检查后重试。')
            return
        _log(
            f'intent:{request.action}', operator,
            f'{subject} key={operation_key}'
            + (f' nickname={operation.nickname}' if operation.nickname else ''),
        )
        run_kwargs = {'key': operation_key, 'python': _PYTHON}
        if request.action in logic.IP_MUTATION_ACTIONS:
            requested_by = f'qq-{operator.qq_id}'
            if logic._REQUESTED_BY_RE.fullmatch(requested_by):
                run_kwargs['requested_by'] = requested_by
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, **run_kwargs,
        )
        resolved_nickname = logic.target_nickname(
            result, request.user_id, fallback=operation.nickname,
        )
        if request.action in logic.IP_MUTATION_ACTIONS:
            reply = logic.format_ipban_result(request, result, operation_key)
        elif request.action in logic.ACCOUNT_MUTATION_ACTIONS:
            reply = logic.format_ban_result(
                request, result, operation_key, nickname=resolved_nickname,
            )
        else:
            reply = logic.format_mutation_result(
                request, result, operation_key, nickname=resolved_nickname,
            )
        suffix = await _record(
            operator, event.group_id, request.action, ok=result.ok, request=request,
            key=operation_key, result=result, error='' if result.ok else result.error,
            nickname=resolved_nickname,
        )
        if not result.ok and result.uncertain:
            # 保留待确认状态与原幂等键，同一操作人可再次 confirm 重试。
            _PENDING.restore(pending_key, operation)
        await bot.send(event, reply + suffix)


@matcher.handle()
async def handle(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    group_id = logic.parse_allowed_group(_ALLOWED_GROUP)
    if not isinstance(event, GroupMessageEvent) or group_id is None or event.group_id != group_id:
        return
    if getattr(event, 'anonymous', None) is not None or str(event.get_user_id()) == '80000000':
        await bot.send(event, '匿名消息无法确认真实操作人，请使用本人 QQ 发送 Ybbubble-Ops 命令。')
        return
    problem = logic.config_error(_RUNNER, _ALLOWED_GROUP, _PYTHON)
    if problem:
        logger.warning(f'[ybbubble_ops] 插件未配置：{problem}')
        await bot.send(event, 'Ybbubble-Ops 尚未配置完成，请联系管理员检查运行配置。')
        return
    if any(segment.type != 'text' for segment in args):
        await bot.send(event, logic.USAGE)
        return
    request = logic.parse_command(args.extract_plain_text())
    if request is None:
        await bot.send(event, logic.USAGE)
        return
    operator = _operator(event)
    if request.action == logic.LIST:
        await _show(bot, event, operator)
    elif request.action == logic.BAN_LIST:
        await _show_bans(bot, event, operator, request)
    elif request.action == logic.IPBAN_LIST:
        await _show_ipbans(bot, event, operator, request)
    elif request.action == logic.CONFIRM:
        await _confirm(bot, event, operator)
    elif request.action == logic.SEARCH:
        await _search_add(bot, event, operator, request)
    elif request.action == logic.SELECT:
        await _select(bot, event, operator, request)
    else:
        profile = await _lookup_profile(request.user_id) if request.user_id is not None else None
        nickname = logic.profile_nickname(profile)
        _PENDING.put((event.group_id, operator.qq_id), request, nickname=nickname)
        target_extra = ''
        if request.user_id is not None:
            target_extra += f' user_id={request.user_id}'
        if request.target:
            target_extra += f' target={request.target}'
        _log(
            f'pending:{request.action}', operator,
            target_extra + (f' nickname={nickname}' if nickname else ''),
        )
        await bot.send(event, logic.preview_text(request, nickname))
