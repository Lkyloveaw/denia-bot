"""定时向群或超管私聊发送暖场消息，配置由助手面板维护。"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from nonebot import get_bots, get_driver, logger
from muicebot.plugin import PluginMetadata

from assistant.store import Store
from assistant.warmup import (
    ATTEMPT_INTERVAL,
    START_DELAY,
    WARMUP_MESSAGE,
    in_quiet_hours,
    select_target,
)

__plugin_meta__ = PluginMetadata(
    name='assistant_warmup',
    description='按助手面板配置向群或超管私聊发送定时暖场消息',
    usage='面板开启暖场后自动执行，无需指令',
)

_task = None


def _owners(values) -> list[str]:
    if isinstance(values, str):
        values = (values,)
    cleaned = {str(value) for value in values or ()}
    return sorted(value for value in cleaned if value.isascii() and value.isdigit())


def _configured_owners() -> list[str]:
    try:
        configured = get_driver().config.superusers
    except Exception:
        return []
    return _owners(configured)


async def run_attempt(*, store=None, now=None, rng=None, bot=None, owners=None) -> dict:
    """Try one warmup delivery; ordinary send failures are recorded, not raised."""
    store = Store() if store is None else store
    if not Path(store.path).exists():
        return {'status': 'skipped', 'reason': 'no_store'}

    config = store.warmup()
    if not config.get('enabled'):
        return {'status': 'skipped', 'reason': 'disabled'}

    stamp = time.time() if now is None else now
    if in_quiet_hours(config, now=stamp):
        return {'status': 'skipped', 'reason': 'quiet'}

    day = time.strftime('%Y-%m-%d', time.localtime(stamp))
    if store.warmup_sent_today(day) >= config['daily_cap']:
        return {'status': 'skipped', 'reason': 'cap'}

    if owners is None:
        owners = _configured_owners()
    else:
        owners = _owners(owners)
    target = select_target(config, owners, store.warmup_attempted_targets(day), rng=rng)
    if target is None:
        return {'status': 'skipped', 'reason': 'no_target'}

    if bot is None:
        bots = get_bots()
        bot = next(iter(bots.values()), None) if bots else None
    if bot is None:
        return {'status': 'skipped', 'reason': 'no_bot'}

    kind, value = target
    try:
        if kind == 'group':
            await bot.send_group_msg(group_id=int(value), message=WARMUP_MESSAGE)
        else:
            await bot.send_private_msg(user_id=int(value), message=WARMUP_MESSAGE)
    except Exception as error:
        text = str(error).strip() or error.__class__.__name__
        store.record_warmup_send(day=day, target=value, kind=kind, ok=False, error=text)
        logger.warning(f'[assistant-warmup] 暖场消息发送失败 {kind}:{value}：{text}')
        return {
            'status': 'failed',
            'kind': kind,
            'target': value,
            'error': text,
        }

    store.record_warmup_send(day=day, target=value, kind=kind, ok=True)
    logger.info(f'[assistant-warmup] 暖场消息已发送 {kind}:{value}')
    return {'status': 'sent', 'kind': kind, 'target': value}


async def loop() -> None:
    await asyncio.sleep(START_DELAY)
    while True:
        try:
            await run_attempt()
        except Exception as error:
            logger.warning(f'[assistant-warmup] 暖场任务异常：{error}')
        await asyncio.sleep(ATTEMPT_INTERVAL)


@get_driver().on_startup
async def _start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(loop())


@get_driver().on_shutdown
async def _stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)
        _task = None
