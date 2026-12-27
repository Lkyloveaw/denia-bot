"""Ybbubble-Ops：仅限指定 QQ 群的测试人员名单运维插件。

私聊和其他群一律静默；目标群、受信任本地 runner 路径与解释器都由部署机
本地 env（`local/bot.env` 或 `nonebot/.env`）提供，仓库不包含任何群号或
内部接口细节：

- `QQBOT_OPS_ALLOWED_GROUP`：唯一允许使用插件的群号；
- `QQBOT_OPS_RUNNER`：受信任本地 Python runner 的绝对路径（接口见
  `ybbubble_ops_logic.py` 顶部说明）；
- `QQBOT_OPS_PYTHON`：可选，运行 runner 的解释器路径，默认当前解释器。

指令：
- `.ops dev list`：只读查询当前名单与修订号；
- `.ops dev add <用户 ID> <原因>` / `.ops dev remove <用户 ID> <原因>`：
  先回复预览，同一操作人在 60 秒内发送 `.ops dev confirm` 才提交；
- 提交结果未知时待确认状态保留 600 秒，可再次 `confirm` 复用原幂等键重试。

每次实际查询、添加、移除都会在 `data/ybbubble_ops_audit.jsonl` 记录操作人
QQ id、昵称与群名片，并写入机器人日志（`[ybbubble_ops]` 前缀）。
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
    description='YBBubble 运维：查询与增删测试人员名单（仅限指定群）',
    usage=(
        '.ops dev list | .ops dev add <用户 ID> <原因> | '
        '.ops dev remove <用户 ID> <原因> | .ops dev confirm'
    ),
)

_ALLOWED_GROUP = get_private('QQBOT_OPS_ALLOWED_GROUP')
_RUNNER = get_private('QQBOT_OPS_RUNNER')
_PYTHON = get_private('QQBOT_OPS_PYTHON') or sys.executable
_PENDING = logic.PendingConfirms()
_SLOT = asyncio.Lock()
matcher = on_command('ops', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)

gate_logic.register_help_rows([
    ('ops dev list', '查看测试人员名单（仅指定群）'),
    ('ops dev add <用户 ID> <原因>', '预览添加测试账号，60 秒内发送 confirm 提交（仅指定群）'),
    ('ops dev remove <用户 ID> <原因>', '预览移除测试账号，60 秒内发送 confirm 提交（仅指定群）'),
    ('ops dev confirm', '确认并提交待处理的添加/移除操作（仅指定群）'),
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
) -> str:
    record = logic.audit_record(
        operator, group_id, action, ok=ok, request=request, key=key, result=result, error=error,
    )
    suffix = ''
    try:
        await asyncio.to_thread(logic.write_audit, record)
    except Exception as exc:  # noqa: BLE001 - 审计写入失败不能拖垮回复
        suffix = '\n（本地审计日志写入失败，请管理员检查机器人日志。）'
        logger.exception(f'[ybbubble_ops] 审计日志写入失败：{type(exc).__name__}')
    if result is not None and not result.ok and result.raw_stderr:
        logger.warning(f'[ybbubble_ops] runner 原始错误输出：{result.raw_stderr[:800]}')
    _log(
        action, operator,
        (f' user_id={request.user_id}' if request is not None and request.user_id else '')
        + f' ok={bool(ok)}',
    )
    return suffix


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
    # 结果未知的重试必须复用原幂等键和原参数，避免重复追加授权/撤销。
    if operation.key is None:
        operation.key = logic.new_key(request.action)
    operation_key = operation.key
    async with _SLOT:
        # 变更前先落一条 intent 审计；写不进去就拒绝执行，保证每次变更可追溯。
        intent = logic.audit_record(
            operator, event.group_id, request.action, ok=None,
            request=request, key=operation_key, phase='intent',
        )
        try:
            await asyncio.to_thread(logic.write_audit, intent)
        except Exception as exc:  # noqa: BLE001 - 审计失败必须阻断变更
            logger.exception(f'[ybbubble_ops] 变更前审计写入失败：{type(exc).__name__}')
            _log('intent-failed', operator, f' user_id={request.user_id} key={operation_key}')
            _PENDING.restore(pending_key, operation)
            await bot.send(event, '操作未执行：本地审计日志写入失败，请管理员检查后重试。')
            return
        _log(
            f'intent:{request.action}', operator,
            f' user_id={request.user_id} key={operation_key}',
        )
        result = await asyncio.to_thread(
            logic.run_runner, _RUNNER, request, key=operation_key, python=_PYTHON,
        )
        reply = logic.format_mutation_result(request, result, operation_key)
        suffix = await _record(
            operator, event.group_id, request.action, ok=result.ok, request=request,
            key=operation_key, result=result, error='' if result.ok else result.error,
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
    elif request.action == logic.CONFIRM:
        await _confirm(bot, event, operator)
    else:
        _PENDING.put((event.group_id, operator.qq_id), request)
        _log(
            f'pending:{request.action}', operator,
            f' user_id={request.user_id}',
        )
        await bot.send(event, logic.preview_text(request))
