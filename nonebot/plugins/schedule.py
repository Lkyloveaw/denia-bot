"""Course schedule chat commands and the reminder worker.

Chat is read-only: schedules are imported/edited in the admin panel and this
plugin only renders the current week or its conflicts.  The worker claims due
reminders transactionally so multiple processes cannot send the same reminder.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

from nonebot import get_bots, get_driver, logger, on_command
from nonebot.adapters import Bot, Event
from nonebot.adapters.onebot.v11 import Message
from nonebot.exception import FinishedException
from nonebot.params import CommandArg
from muicebot.plugin import PluginMetadata

try:
    import gate_logic as gl
    import schedule_service
except ImportError:  # 不是从 nonebot/ 目录启动时补齐工程根
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import gate_logic as gl
    import schedule_service

__plugin_meta__ = PluginMetadata(
    name='schedule',
    description='课表与日程：本周视图、冲突检测与开课提醒',
    usage='课表 本周 / 课表 冲突（仅管理员）',
)

gl.register_help_rows([
    ('课表 本周', '仅管理员；查看本周日程、时间与冲突标记'),
    ('课表 冲突', '仅管理员；查看本周日程的时间冲突'),
])

matcher = on_command('课表', priority=5, block=True)
_service = None
_task = None
_WORKER_INTERVAL = 30


def service() -> schedule_service.ScheduleService:
    global _service
    if _service is None:
        _service = schedule_service.ScheduleService()
    return _service


def _admin(event: Event) -> bool:
    users = {str(user) for user in (getattr(get_driver().config, 'superusers', None) or ())}
    return str(event.get_user_id()) in users


def _target(scope: str):
    if scope == 'panel':
        users = sorted({
            str(user) for user in (getattr(get_driver().config, 'superusers', None) or ())
        })
        if not users:
            raise RuntimeError('未配置超级管理员，无法投递课表提醒')
        return 'private', users[0]
    if scope.startswith('group:') or scope.startswith('private:'):
        kind, ident = scope.split(':', 1)
        if not ident.isdigit() or not ident:
            raise RuntimeError('日程范围无效')
        return kind, ident
    raise RuntimeError('日程范围无效')


def _reminder_text(event: dict, now: float) -> str:
    remaining = max(0, round((event['start_ts'] - now) / 60))
    if remaining <= 1:
        when = '即将开始'
    elif remaining < 60:
        when = f'{remaining} 分钟后开始'
    else:
        hours, minutes = divmod(remaining, 60)
        when = f'{hours} 小时' + (f' {minutes} 分钟' if minutes else '') + '后开始'
    lines = [
        '【课表提醒】' + str(event['title']),
        f"{event['start'][:10]} {event['start_label']} · {when}",
    ]
    if event.get('location'):
        lines.append('地点：' + str(event['location']))
    return '\n'.join(lines)


async def _deliver(event: dict, now: float, *, bots=None) -> None:
    kind, ident = _target(event.get('scope', ''))
    available = bots if bots is not None else get_bots()
    bot = next(iter(available.values()), None)
    if bot is None:
        raise RuntimeError('机器人不在线')
    message = Message(_reminder_text(event, now))
    call = (
        bot.send_group_msg(group_id=int(ident), message=message)
        if kind == 'group'
        else bot.send_private_msg(user_id=int(ident), message=message)
    )
    await asyncio.wait_for(call, 20)


async def run_once(now=None, *, store=None, bots=None) -> int:
    """Claim and deliver due reminders once; returns the number delivered."""
    current = time.time() if now is None else float(now)
    target = store if store is not None else service()
    claimed = await asyncio.to_thread(target.claim_due_reminders, current)
    delivered = 0
    for event in claimed:
        try:
            await _deliver(event, current, bots=bots)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning(f'[schedule] reminder delivery failed: {type(error).__name__}')
            await asyncio.to_thread(target.release_reminders, [event['id']])
            continue
        await asyncio.to_thread(target.mark_reminders_sent, [event['id']], current)
        delivered += 1
    return delivered


async def _worker():
    while True:
        try:
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning(f'[schedule] worker failed: {type(error).__name__}')
        await asyncio.sleep(_WORKER_INTERVAL)


@get_driver().on_startup
async def _start():
    global _task
    if _task and not _task.done():
        return
    try:
        await asyncio.to_thread(service().list_events)
    except Exception:
        logger.error('[schedule] 日程存储初始化失败，本进程不启用提醒')
        return
    _task = asyncio.create_task(_worker())


@get_driver().on_shutdown
async def _stop():
    global _task
    if _task:
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)
        _task = None


def _week_text(data: dict) -> str:
    conflict_ids = {
        event_id
        for conflict in data.get('conflicts', [])
        for event_id in conflict.get('event_ids', [])
    }
    lines = [f"本周课表：{data['week_start']} 至 {data['week_end']}"]
    shown = 0
    for day in data.get('days', []):
        if not day.get('events'):
            continue
        lines.append(f"{day['label']} {day['date'][5:]}")
        for event in day['events']:
            if shown >= 40:
                lines.append('…仅显示前 40 条，可在管理面板查看完整课表')
                return '\n'.join(lines)
            location = f" @ {event['location']}" if event.get('location') else ''
            conflict = ' ⚠冲突' if event['id'] in conflict_ids else ''
            remind = (
                f"（提前 {event['remind_minutes']} 分钟提醒）"
                if event.get('remind_minutes') else ''
            )
            lines.append(
                f"· {event['start_label']}-{event['end_label']} "
                f"{event['title']}{location}{conflict}{remind}"
            )
            shown += 1
    if shown == 0:
        return '本周暂无日程。课表可在管理面板导入 .ics/.xlsx 或手动录入。'
    return '\n'.join(lines)


def _conflict_text(data: dict) -> str:
    conflicts = data.get('conflicts', [])
    if not conflicts:
        return '本周没有时间冲突。'
    titles: dict[str, str] = {}
    for day in data.get('days', []):
        for event in day.get('events', []):
            titles[event['id']] = event['title']
    labels = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')
    lines = ['本周时间冲突：']
    for conflict in conflicts[:20]:
        names = ' / '.join(titles.get(event_id, '未知日程') for event_id in conflict['event_ids'])
        stamp = conflict['start'][5:16].replace('T', ' ')
        lines.append(
            f"· {labels[conflict['weekday']]} {stamp}（重叠 {conflict['minutes']} 分钟）：{names}"
        )
    if len(conflicts) > 20:
        lines.append(f'…另有 {len(conflicts) - 20} 组冲突，可在管理面板查看')
    return '\n'.join(lines)


@matcher.handle()
async def handle(bot: Bot, event: Event, args: Message = CommandArg()):
    if not _admin(event):
        await matcher.finish('仅管理员可以使用课表命令。')
    text = args.extract_plain_text().strip()
    action = text.split()[0].lower() if text else ''
    try:
        if action in ('本周', '周', 'week', 'thisweek'):
            data = await asyncio.to_thread(service().week, None)
            await matcher.finish(_week_text(data))
        elif action in ('冲突', 'conflict', 'conflicts'):
            data = await asyncio.to_thread(service().week, None)
            await matcher.finish(_conflict_text(data))
        else:
            await matcher.finish(
                '课表命令（仅管理员）：\n'
                '· 课表 本周 —— 查看本周日程\n'
                '· 课表 冲突 —— 查看时间冲突\n'
                '课表在管理面板导入或编辑。'
            )
    except FinishedException:
        raise
    except schedule_service.ScheduleError as exc:
        await matcher.finish(f'读取课表失败：{exc}')
    except Exception as error:
        logger.warning(f'[schedule] command failed: {type(error).__name__}')
        await matcher.finish('读取课表失败，请稍后再试。')
