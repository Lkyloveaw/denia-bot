"""聊天提醒：固定命令 + 单一调度循环。

聊天只接受 ``.提醒 添加/列表/取消/帮助``，时间由自然语言固定格式解析，
不接受任意工具名、脚本、路径或 URL。提醒按当前会话隔离：群提醒只发到本群，
列表/取消只能看到当前用户在当前会话创建的条目。

调度器每 30 秒领取一次到期提醒；发送成功后才标记完成。测试通过
``run_once(fake_bot, service=...)`` 驱动，不启动真实循环。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nonebot import get_bots, get_driver, on_command
from nonebot.adapters import Bot, Event
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.params import CommandArg
from muicebot.plugin import PluginMetadata

try:
    import gate_logic as gl
    import reminder_service
    from reminder_service import ReminderError, ReminderService
except ImportError:  # 不是从 nonebot/ 目录启动时补齐工程根
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import gate_logic as gl
    import reminder_service
    from reminder_service import ReminderError, ReminderService

__plugin_meta__ = PluginMetadata(
    name='reminders',
    description='个人与群聊定时提醒',
    usage='.提醒 添加 <时间> <内容> | .提醒 列表 | .提醒 取消 <编号> | .提醒 帮助',
)

gl.register_help_rows([
    ('提醒 添加 <时间> <内容>',
     '创建当前会话提醒；时间支持 +30分钟、+2小时、+1天、18:30、2026-12-20 18:30、ISO-8601'),
    ('提醒 列表', '查看当前会话中自己创建的提醒'),
    ('提醒 取消 <编号>', '取消当前会话中自己创建的提醒'),
    ('提醒 帮助', '提醒命令说明'),
])

logger = logging.getLogger(__name__)

DEFAULT_TIMEZONE = reminder_service.DEFAULT_TIMEZONE
SCHEDULER_INTERVAL = 30.0
SEND_TIMEOUT = 30.0

SERVICE = ReminderService()
_task: asyncio.Task | None = None

_STATUS_LABELS = {
    'pending': '待发送',
    'done': '已发送',
    'cancelled': '已取消',
    'failed': '发送失败',
}
_REPEAT_LABELS = {'none': '', 'daily': '每天', 'weekly': '每周'}

_ACTION_ALIASES = {
    '添加': 'add', 'add': 'add',
    '列表': 'list', 'list': 'list',
    '取消': 'cancel', 'cancel': 'cancel',
    '帮助': 'help', 'help': 'help',
}
_RELATIVE = re.compile(r'\+(\d{1,6})(分钟|小时|天)')
_CLOCK = re.compile(r'^([01][0-9]|2[0-3]):([0-5][0-9])$')
_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

HELP_TEXT = (
    '提醒命令：\n'
    '.提醒 添加 <时间> <内容> — 例如：.提醒 添加 +30分钟 喝水\n'
    '  时间：+30分钟 / +2小时 / +1天 / 18:30 / 2026-12-20 18:30 / ISO-8601\n'
    '.提醒 列表 — 查看当前会话中自己的提醒\n'
    '.提醒 取消 <编号> — 取消当前会话中自己的提醒\n'
    '.提醒 帮助 — 本说明\n'
    f'默认时区：{DEFAULT_TIMEZONE}；群提醒只发送到当前群。'
)


def _now(value=None) -> float:
    if value is None:
        return time.time()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReminderError('时间无效')
    moment = float(value)
    if moment != moment or moment in (float('inf'), float('-inf')) or moment <= 0:
        raise ReminderError('时间无效')
    return moment


def parse_command(text) -> tuple[str, str]:
    """返回 ``(动作, 剩余文本)``；未知动作返回 ``unknown``。"""
    raw = text.strip() if isinstance(text, str) else ''
    if not raw:
        return 'help', ''
    parts = raw.split(maxsplit=1)
    action = _ACTION_ALIASES.get(parts[0].lower(), 'unknown')
    return action, parts[1] if len(parts) > 1 else ''


def _zone(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except (ValueError, KeyError):
        raise ReminderError('无效的时区，请使用 IANA 名称，例如 Asia/Shanghai') from None


def parse_when(
    text: str,
    *,
    now=None,
    timezone: str = DEFAULT_TIMEZONE,
) -> tuple[float, str]:
    """解析提醒时间，返回 ``(UTC 时间戳, 剩余正文)``。

    支持：``+N分钟/小时/天``、``HH:MM``（今天/明天）、``YYYY-MM-DD HH:MM``、
    ISO-8601（可带偏移）。时间必须晚于当前时刻。
    """
    if not isinstance(text, str):
        raise ReminderError('缺少提醒时间')
    moment = _now(now)
    zone = _zone(timezone)
    tokens = text.split()
    if not tokens:
        raise ReminderError('缺少提醒时间，例如：.提醒 添加 +30分钟 喝水')

    due: float | None = None
    used = 0

    match = _RELATIVE.fullmatch(tokens[0])
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if amount <= 0:
            raise ReminderError('提醒时间必须在未来')
        seconds = amount * {'分钟': 60, '小时': 3600, '天': 86400}[unit]
        if seconds > 366 * 24 * 3600:
            raise ReminderError('提醒时间太远，最多一年')
        due = moment + seconds
        used = 1

    if due is None:
        match = _CLOCK.fullmatch(tokens[0])
        if match:
            local = datetime.fromtimestamp(moment, zone)
            candidate = local.replace(
                hour=int(match.group(1)), minute=int(match.group(2)),
                second=0, microsecond=0)
            if candidate.timestamp() <= moment:
                candidate = candidate + timedelta(days=1)
            due = candidate.timestamp()
            used = 1

    if due is None and len(tokens) >= 2 and _DATE.fullmatch(tokens[0]):
        try:
            parsed = datetime.fromisoformat(f'{tokens[0]} {tokens[1]}')
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=zone)
            due = parsed.timestamp()
            used = 2

    if due is None:
        raw = tokens[0]
        normalized = raw[:-1] + '+00:00' if raw.endswith(('Z', 'z')) else raw
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            raise ReminderError(
                '无法识别提醒时间，示例：+30分钟、18:30、2026-12-20 18:30 或 ISO-8601'
            ) from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        due = parsed.timestamp()
        used = 1

    if due <= moment:
        raise ReminderError('提醒时间必须在未来')
    return float(due), ' '.join(tokens[used:])


def parse_add(
    text: str,
    *,
    now=None,
    timezone: str = DEFAULT_TIMEZONE,
) -> tuple[float, str]:
    due, remainder = parse_when(text, now=now, timezone=timezone)
    body = remainder.strip()
    if not body:
        raise ReminderError('请在时间后写上提醒内容，例如：.提醒 添加 +10分钟 喝水')
    if len(body) > reminder_service.MAX_TEXT:
        raise ReminderError(f'提醒内容最多 {reminder_service.MAX_TEXT} 字')
    return due, body


def _identity(value) -> str:
    text = str(value).strip() if value is not None else ''
    if not re.fullmatch(r'[1-9][0-9]{0,19}', text):
        raise ReminderError('无法识别提醒账号')
    return text


def scope_for_event(event: Event) -> str:
    group_id = getattr(event, 'group_id', None)
    if group_id is not None:
        return f'group:{_identity(group_id)}'
    return f'private:{_identity(event.get_user_id())}'


def _local_time(row: dict, timezone: str | None = None) -> str:
    zone = _zone(timezone or row['timezone'])
    moment = datetime.fromtimestamp(float(row['due_at']), zone)
    return moment.strftime('%Y-%m-%d %H:%M')


def _short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + '…'


def _row_line(row: dict) -> str:
    parts = [
        f"#{row['id']}",
        f"[{_STATUS_LABELS.get(row['status'], row['status'])}]",
        _local_time(row),
    ]
    repeat = _REPEAT_LABELS.get(row['repeat'], '')
    if repeat:
        parts.append(f'（{repeat}）')
    parts.append(_short(row['text']))
    line = ' '.join(parts)
    if row['status'] == 'failed' and row.get('last_error'):
        line += f"\n  原因：{_short(str(row['last_error']), 120)}"
    return line


def command_reply(
    text: str,
    *,
    owner_id: str,
    scope: str,
    service: ReminderService | None = None,
    now=None,
    timezone: str = DEFAULT_TIMEZONE,
) -> str:
    """执行一条固定提醒命令并返回回复文本；不发送消息。"""
    store = service or SERVICE
    action, rest = parse_command(text)
    if action == 'help':
        return HELP_TEXT
    if action == 'unknown':
        return '无法识别的提醒操作。\n' + HELP_TEXT
    try:
        if action == 'add':
            due, body = parse_add(rest, now=now, timezone=timezone)
            row = store.create(
                owner_id=owner_id, scope=scope, text=body, due_at=due,
                timezone=timezone, repeat='none', now=now,
            )
            return (
                f"已添加提醒 #{row['id']}：{_local_time(row)} 提醒你「{row['text']}」。\n"
                f"取消请发送：.提醒 取消 {row['id']}"
            )
        if action == 'list':
            rows = store.list(owner_id=owner_id, scope=scope)
            if not rows:
                return '当前会话还没有提醒。'
            lines = [f'当前会话的提醒（{len(rows)} 条）：']
            lines.extend(_row_line(row) for row in rows[:20])
            if len(rows) > 20:
                lines.append(f'仅显示前 20 条，共 {len(rows)} 条。')
            return '\n'.join(lines)
        if action == 'cancel':
            key = rest.strip()
            if not key.isdigit():
                raise ReminderError('用法：.提醒 取消 <编号>')
            row = store.get(int(key))
            if row['owner_id'] != _identity(owner_id) or row['scope'] != scope:
                raise ReminderError('未找到可取消的提醒，或它不属于当前会话。')
            cancelled = store.cancel(int(key), owner_id=owner_id)
            return f"已取消提醒 #{cancelled['id']}：{_short(cancelled['text'])}"
        raise ReminderError('无法识别的提醒操作')
    except ReminderError as exc:
        return str(exc)


matcher = on_command('提醒', priority=5, block=True)


@matcher.handle()
async def handle(bot: Bot, event: Event, args: Message = CommandArg()):
    text = args.extract_plain_text() if hasattr(args, 'extract_plain_text') else str(args or '')
    try:
        reply = command_reply(
            text,
            owner_id=event.get_user_id(),
            scope=scope_for_event(event),
        )
    except ReminderError as exc:
        reply = str(exc)
    except Exception as exc:  # noqa: BLE001 - 聊天入口不能让异常静默
        logger.warning(f'[reminders] command failed: {type(exc).__name__}')
        reply = '提醒服务暂时不可用，请稍后再试。'
    await matcher.finish(reply)


# ---------------------------------------------------------------------------
# delivery


def _error_text(error: Exception) -> str:
    text = ' '.join(f'{type(error).__name__}: {error}'.split())
    return text[:300] or '发送失败'


async def deliver(bot: Bot, row: dict) -> None:
    kind, _, target = str(row['scope']).partition(':')
    body = MessageSegment.text(f"⏰ 提醒：{row['text']}")
    if kind == 'group':
        message = MessageSegment.at(str(row['owner_id'])) + MessageSegment.text(' ') + body
        await bot.send_group_msg(group_id=int(target), message=message)
    else:
        await bot.send_private_msg(user_id=int(target), message=body)


async def run_once(
    bot: Bot,
    *,
    now=None,
    service: ReminderService | None = None,
) -> list[dict]:
    """领取一批到期提醒并投递；成功后标记完成，失败记录并可重试。"""
    store = service or SERVICE
    try:
        claimed = store.claim_due(now=now)
    except Exception as exc:  # noqa: BLE001 - 调度器不能因一次数据库错误退出
        logger.warning(f'[reminders] claim failed: {type(exc).__name__}')
        return []
    results: list[dict] = []
    for row in claimed:
        try:
            await asyncio.wait_for(deliver(bot, row), timeout=SEND_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - 单个发送失败不影响其它提醒
            detail = _error_text(exc)
            logger.warning(f"[reminders] delivery failed id={row['id']}: {detail}")
            try:
                updated = store.mark_failed(row['id'], detail, now=now)
            except Exception as inner:  # noqa: BLE001
                logger.warning(
                    f"[reminders] mark_failed failed id={row['id']}: {type(inner).__name__}")
                results.append({'id': row['id'], 'status': 'failed', 'error': detail})
                continue
            results.append({
                'id': row['id'],
                'status': updated['status'],
                'error': updated['last_error'],
            })
            continue
        try:
            updated = store.mark_done(row['id'], now=now)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[reminders] mark_done failed id={row['id']}: {type(exc).__name__}")
            results.append({'id': row['id'], 'status': 'pending', 'error': '状态保存失败'})
            continue
        logger.info(f"[reminders] delivered id={row['id']} scope={row['scope']}")
        results.append({'id': row['id'], 'status': updated['status'], 'error': ''})
    return results


def _first_bot():
    bots = get_bots()
    if not bots:
        return None
    return bots[sorted(bots, key=str)[0]]


async def _loop() -> None:
    logger.info('[reminders] scheduler started')
    while True:
        try:
            bot = _first_bot()
            if bot is not None:
                await run_once(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 循环保持存活
            logger.warning(f'[reminders] scheduler tick failed: {type(exc).__name__}')
        await asyncio.sleep(SCHEDULER_INTERVAL)


def tests_running() -> bool:
    return bool(
        os.environ.get('PYTEST_CURRENT_TEST')
        or os.environ.get('QQBOT_DISABLE_REMINDER_SCHEDULER')
    )


def start_scheduler() -> bool:
    global _task
    if tests_running():
        logger.debug('[reminders] scheduler skipped in test environment')
        return False
    if _task is not None and not _task.done():
        return False
    _task = asyncio.create_task(_loop())
    return True


async def stop_scheduler() -> None:
    global _task
    task, _task = _task, None
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@get_driver().on_startup
async def _start() -> None:
    start_scheduler()


@get_driver().on_shutdown
async def _stop() -> None:
    await stop_scheduler()
