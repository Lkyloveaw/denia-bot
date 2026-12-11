"""Chat-side assistant commands: queue status, public status, host status and help.

Only fixed commands are accepted; chat never supplies arbitrary tool names,
arguments, paths or URLs.
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from nonebot import on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent
from muicebot.plugin import PluginMetadata

import gate_logic as gl
from assistant import permissions, tools
from assistant.service import AssistantService, TaskLimit

__plugin_meta__ = PluginMetadata(
    name='assistant',
    description='助手队列与运行状态指令',
    usage='.助手 状态 | .助手 公共状态 | .助手 运行状态（管理员）| .助手 帮助',
)

gl.register_help_rows([
    ('助手 状态', '查看助手队列与当前任务'),
    ('助手 公共状态', '查看 Bot 连接、运行时长、版本与队列概况'),
    ('助手 运行状态', '采集服务器状态并提交到队列（管理员）'),
    ('助手 帮助', '助手指令说明'),
])

logger = logging.getLogger(__name__)

_COMMAND = re.compile(r'^\s*[./]?助手(?:\s+(?P<action>\S+))?\s*$')
_ACTIONS = {'状态', '公共状态', '运行状态', '帮助'}
_TOOL_LABELS = {'status': '运行状态', 'public_status': '公共状态'}
_STATUSES = ('queued', 'running', 'done', 'failed', 'cancelled')

_HELP_TEXT = (
    '助手指令：\n'
    '.助手 状态 — 查看队列与当前任务\n'
    '.助手 公共状态 — 查看 Bot 连接、运行时长、版本与队列概况\n'
    '.助手 运行状态 — 采集服务器状态并提交任务（管理员）\n'
    '.助手 帮助 — 本说明'
)

SERVICE = AssistantService()


def parse(text) -> str | None:
    """Return the fixed action name, or None for anything outside the command."""
    if not isinstance(text, str):
        return None
    match = _COMMAND.fullmatch(text)
    if match is None:
        return None
    action = (match.group('action') or '').strip()
    if not action:
        return '帮助'
    return action if action in _ACTIONS else None


def status_text(service) -> str:
    """Queue counts plus the tool name of the current running task."""
    path = getattr(service, 'path', None)
    if isinstance(path, (str, Path)) and not Path(path).exists():
        counts = {status: 0 for status in _STATUSES}
        running = []
    else:
        try:
            counts = service.counts()
            running = service.list_tasks(limit=1, status='running')
        except Exception:  # noqa: BLE001 - a broken queue must not break chat
            logger.warning('助手队列状态读取失败', exc_info=True)
            return '助手队列暂时不可用，请稍后再试。'
    lines = [
        '助手队列',
        (
            f"排队 {counts.get('queued', 0)} · 执行中 {counts.get('running', 0)}"
            f" · 已完成 {counts.get('done', 0)} · 失败 {counts.get('failed', 0)}"
        ),
    ]
    if running:
        tool = running[0].get('tool')
        lines.append(f"当前任务：{_TOOL_LABELS.get(tool, tool or '未知工具')}")
    else:
        lines.append('当前没有执行中的任务。')
    return '\n'.join(lines)


def _connected_label(value) -> str:
    if value is True:
        return '已连接'
    if value is False:
        return '未连接'
    return '未知'


def _duration_text(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return '未知'
    total = int(value)
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    if days:
        return f'{days} 天 {hours} 小时'
    if hours:
        return f'{hours} 小时 {minutes} 分'
    if minutes:
        return f'{minutes} 分 {seconds} 秒'
    return f'{seconds} 秒'


def _public_status_text(result) -> str:
    if not isinstance(result, dict):
        return '公共状态暂时不可用，请稍后再试。'
    queue = result.get('queue')
    if isinstance(queue, dict):
        queue_text = (
            f"排队 {queue.get('queued', 0)} · 执行中 {queue.get('running', 0)}"
            f" · 已完成 {queue.get('done', 0)} · 失败 {queue.get('failed', 0)}"
        )
    else:
        queue_text = '未知'
    version = result.get('version')
    version_text = (
        version.strip() if isinstance(version, str) and version.strip() else '未知'
    )
    return '\n'.join((
        '公共状态',
        f"Bot：{_connected_label(result.get('connected'))}",
        f"运行时长：{_duration_text(result.get('uptime'))}",
        f'版本：{version_text}',
        f'助手队列：{queue_text}',
    ))


async def public_status_text(event) -> str:
    """Run the guest-safe read-only tool directly so it uses no queue budget."""
    role = permissions.event_role(event)
    try:
        result = await asyncio.to_thread(
            tools.execute, 'public_status', {}, actor=role
        )
    except PermissionError:
        return '当前身份无权查看公共状态。'
    except Exception:  # noqa: BLE001 - a status readout must not break chat
        logger.warning('助手公共状态执行失败', exc_info=True)
        return '公共状态暂时不可用，请稍后再试。'
    return _public_status_text(result)


async def _reply(bot, event, text: str) -> None:
    if bot is None:
        return
    if isinstance(event, GroupMessageEvent):
        await bot.send_group_msg(group_id=event.group_id, message=text)
    else:
        await bot.send_private_msg(user_id=int(event.get_user_id()), message=text)


async def handle(bot, event, *, service=None) -> str | None:
    """Execute one parsed command and reply; returns the text for tests."""
    action = parse(event.get_plaintext())
    if action is None:
        return None
    active = SERVICE if service is None else service
    if action == '帮助':
        text = _HELP_TEXT
    elif action == '状态':
        text = status_text(active)
    elif action == '公共状态':
        text = await public_status_text(event)
    else:
        role = permissions.event_role(event)
        if permissions.role_level(role) < permissions.role_level('admin'):
            text = '仅群管理员、主人或超级管理员可以提交运行状态任务。'
        else:
            try:
                task = active.submit('status', actor=role)
            except TaskLimit as exc:
                text = f'任务未提交：{exc}'
            except PermissionError as exc:
                text = str(exc).strip() or '当前身份无权提交该任务'
            except Exception:  # noqa: BLE001 - keep chat usable on store errors
                logger.warning('助手运行状态提交失败', exc_info=True)
                text = '助手任务暂时不可用，请稍后再试。'
            else:
                text = f"已提交运行状态任务：{task['id']}"
    await _reply(bot, event, text)
    return text


async def _rule(event: MessageEvent) -> bool:
    return parse(event.get_plaintext()) is not None


matcher = on_message(rule=_rule, priority=3, block=True)


@matcher.handle()
async def _handle(bot: Bot, event: MessageEvent) -> None:
    await handle(bot, event)
