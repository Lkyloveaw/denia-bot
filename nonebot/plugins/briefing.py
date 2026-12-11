"""Bot-side scheduler and read-only preview command for daily/weekly briefs.

The dashboard and the bot run as separate processes. Configuration, period
state and the explicit "send once" trigger therefore live in JSON files
managed by :mod:`briefing_service`; this plugin only watches them.

* One 60-second loop sends at most one scheduled period per iteration.
* A quiet window consumes the period (``skipped_quiet``) instead of retrying,
  so there is no catch-up storm after the window ends.
* Failed builds/sends are logged and the period is marked, so the loop never
  hammers a broken target.
* ``.简报`` / ``.简报 预览`` are read-only previews for the superuser or group
  owner/admin. Actual sends come from the scheduler or the panel's explicit
  send-once request.
"""
from __future__ import annotations

import asyncio
import re
import time

from nonebot import get_bots, get_driver, logger, on_message
from nonebot.adapters import Bot, Event
from nonebot.adapters.onebot.v11 import GroupMessageEvent
from muicebot.plugin import PluginMetadata

import briefing_service
import gate_logic as gl

__plugin_meta__ = PluginMetadata(
    name='briefing',
    description='每日早/晚间简报与每周回顾',
    usage='.简报 / .简报 预览（仅主人或群管理员，只读预览）',
)

gl.register_help_rows([
    ('简报', '只读预览下一期简报（仅主人或群管理员）'),
])

LOOP_SECONDS = 60
_PREVIEW = re.compile(r'^\s*[./]?\s*简报(?:\s+预览)?\s*$')
_recent: dict[str, float] = {}
_task = None


def parse(text) -> str | None:
    text = str(text or '').strip()
    return 'preview' if _PREVIEW.fullmatch(text) else None


async def _rule(event: Event) -> bool:
    return parse(event.get_plaintext()) is not None


matcher = on_message(rule=_rule, priority=3, block=True)


def _is_admin(event: Event) -> bool:
    supers = {
        str(user)
        for user in (getattr(get_driver().config, 'superusers', None) or ())
    }
    return str(event.get_user_id()) in supers


def _can_preview(event: Event) -> bool:
    if _is_admin(event):
        return True
    if not isinstance(event, GroupMessageEvent):
        return False
    sender = getattr(event, 'sender', None)
    return str(getattr(sender, 'role', '') or '') in ('owner', 'admin')


def _throttled(key: str) -> bool:
    now = time.monotonic()
    if now - _recent.get(key, 0) < 10:
        return True
    _recent[key] = now
    if len(_recent) > 1000:
        _recent.clear()
    return False


def _pick_bot() -> Bot | None:
    bots = get_bots()
    return next(iter(bots.values()), None) if bots else None


def _error_text(errors: list[dict[str, str]]) -> str:
    return '；'.join(
        f'{error.get("target")}：{error.get("error")}' for error in errors[:5]
    )[:300]


async def _deliver(
    bot: Bot, targets: list[dict[str, str]], message: str
) -> tuple[int, list[dict[str, str]]]:
    sent = 0
    errors: list[dict[str, str]] = []
    for target in targets:
        kind = target.get('kind')
        ident = target.get('id')
        try:
            if kind == 'group':
                await bot.send_group_msg(group_id=int(ident), message=message)
            elif kind == 'private':
                await bot.send_private_msg(user_id=int(ident), message=message)
            else:
                raise ValueError('目标类型无效')
            sent += 1
        except Exception as exc:  # noqa: BLE001 - one target must not stop the rest
            text = str(exc).strip() or exc.__class__.__name__
            errors.append({
                'target': f'{kind}:{ident}',
                'error': text[:300],
            })
            logger.warning(f'[briefing] 发送到 {kind}:{ident} 失败：{text[:300]}')
    return sent, errors


async def _send_manual(
    settings: dict,
    request: dict,
    *,
    bot: Bot,
    now: float,
    data_dir,
) -> dict:
    kind = request.get('kind')
    if kind not in briefing_service.PERIODS:
        kind = briefing_service.next_period(settings, now=now)[0]
    try:
        brief = await briefing_service.build_brief(
            kind=kind, data_dir=data_dir, now=now, settings=settings
        )
    except Exception as exc:  # noqa: BLE001 - explicit failure, no fake send
        logger.warning(f'[briefing] 手动简报生成失败：{type(exc).__name__}')
        return {
            'status': 'failed',
            'reason': 'build_failed',
            'period': kind,
            'error': '简报生成失败',
        }
    sent, errors = await _deliver(
        bot, settings.get('targets') or [], briefing_service.format_text(brief)
    )
    status = 'sent' if sent else 'failed'
    logger.info(
        f'[briefing] 手动{kind}简报：成功 {sent}，失败 {len(errors)}'
    )
    return {
        'status': status,
        'reason': 'manual',
        'period': kind,
        'period_key': brief['period_key'],
        'sent': sent,
        'failed': len(errors),
        'errors': errors,
        'fallback': bool(brief.get('fallback')),
        'model': brief.get('model'),
    }


async def _send_period(
    kind: str,
    key: str,
    settings: dict,
    *,
    bot: Bot,
    now: float,
    data_dir,
) -> dict:
    try:
        brief = await briefing_service.build_brief(
            kind=kind, data_dir=data_dir, now=now, settings=settings
        )
    except Exception as exc:  # noqa: BLE001 - never retry a broken build in a loop
        logger.warning(f'[briefing] {kind}简报生成失败：{type(exc).__name__}')
        briefing_service.finish_period(
            kind, key, status='failed', data_dir=data_dir, now=now,
            error='简报生成失败',
        )
        return {
            'status': 'failed',
            'reason': 'build_failed',
            'period': kind,
            'period_key': key,
            'error': '简报生成失败',
        }

    sent, errors = await _deliver(
        bot, settings.get('targets') or [], briefing_service.format_text(brief)
    )
    if not sent:
        error = _error_text(errors) or '没有可用的发送目标'
        briefing_service.finish_period(
            kind, key, status='failed', data_dir=data_dir, now=now, error=error,
        )
        logger.warning(f'[briefing] {kind}简报全部发送失败，本期不再重试')
        return {
            'status': 'failed',
            'reason': 'delivery_failed',
            'period': kind,
            'period_key': key,
            'sent': 0,
            'failed': len(errors),
            'errors': errors,
            'error': error,
        }

    if errors:
        status = 'partial'
    elif brief.get('fallback'):
        status = 'fallback'
    else:
        status = 'sent'
    briefing_service.finish_period(
        kind,
        key,
        status=status,
        data_dir=data_dir,
        now=now,
        seen=brief.get('seen_next'),
        baseline_at=brief.get('generated_at') if brief.get('baseline') else None,
        error=_error_text(errors) or None,
    )
    logger.info(
        f'[briefing] {kind}简报：成功 {sent}，失败 {len(errors)}，'
        f'状态 {status}，AI 降级 {bool(brief.get("fallback"))}'
    )
    return {
        'status': status,
        'period': kind,
        'period_key': key,
        'sent': sent,
        'failed': len(errors),
        'errors': errors,
        'fallback': bool(brief.get('fallback')),
        'model': brief.get('model'),
        'baseline': bool(brief.get('baseline')),
    }


async def run_once(
    *, bot: Bot | None = None, now: float | None = None, data_dir=None
) -> dict:
    """One scheduler tick; safe to call from tests with a fake bot."""
    stamp = time.time() if now is None else float(now)
    try:
        settings = briefing_service.read_settings(data_dir)
    except briefing_service.SettingsError as exc:
        logger.warning(f'[briefing] 设置读取失败：{exc}')
        return {'status': 'skipped', 'reason': 'settings_invalid'}

    bot = bot if bot is not None else _pick_bot()
    request = (
        briefing_service.take_send_request(data_dir=data_dir)
        if bot is not None
        else None
    )
    if request is not None:
        return await _send_manual(
            settings, request, bot=bot, now=stamp, data_dir=data_dir
        )

    if not settings.get('enabled'):
        return {'status': 'skipped', 'reason': 'disabled'}

    plan = briefing_service.due_plan(settings, now=stamp)
    if plan is None:
        return {'status': 'skipped', 'reason': 'not_due'}

    if not settings.get('targets'):
        return {
            'status': 'skipped',
            'reason': 'no_targets',
            'period': plan['kind'],
            'period_key': plan['period_key'],
        }
    if bot is None:
        return {
            'status': 'skipped',
            'reason': 'no_bot',
            'period': plan['kind'],
            'period_key': plan['period_key'],
        }

    if briefing_service.in_quiet_hours(settings, now=stamp):
        briefing_service.skip_period(
            plan['kind'], plan['period_key'], reason='quiet',
            data_dir=data_dir, now=stamp,
        )
        for skipped in plan.get('superseded') or []:
            briefing_service.skip_period(
                skipped['kind'], skipped['period_key'], reason='quiet',
                data_dir=data_dir, now=stamp,
            )
        logger.info(
            f'[briefing] 静默时段，跳过 {plan["kind"]} {plan["period_key"]}，不补发'
        )
        return {
            'status': 'skipped',
            'reason': 'quiet',
            'period': plan['kind'],
            'period_key': plan['period_key'],
        }

    if not briefing_service.claim_period(
        plan['kind'], plan['period_key'], data_dir=data_dir, now=stamp
    ):
        return {
            'status': 'skipped',
            'reason': 'duplicate',
            'period': plan['kind'],
            'period_key': plan['period_key'],
        }

    for skipped in plan.get('superseded') or []:
        briefing_service.skip_period(
            skipped['kind'], skipped['period_key'], reason='stale',
            data_dir=data_dir, now=stamp,
        )

    return await _send_period(
        plan['kind'], plan['period_key'], settings,
        bot=bot, now=stamp, data_dir=data_dir,
    )


async def loop() -> None:
    while True:
        try:
            await run_once()
        except Exception as exc:  # noqa: BLE001 - the loop must survive
            logger.warning(f'[briefing] 定时任务异常：{type(exc).__name__}')
        await asyncio.sleep(LOOP_SECONDS)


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


@matcher.handle()
async def _handle(event: Event) -> None:
    if not _can_preview(event):
        await matcher.finish('仅主人或群管理员可以查看简报预览。')
    user = str(event.get_user_id())
    if _throttled(user):
        await matcher.finish('预览太频繁，请稍后再试。')
    try:
        brief = await briefing_service.preview()
    except Exception as exc:  # noqa: BLE001 - answer with a clear failure
        logger.warning(f'[briefing] 预览失败：{type(exc).__name__}')
        await matcher.finish('简报预览暂时不可用，请稍后再试。')
    await matcher.finish(
        briefing_service.format_text(brief)
        + '\n\n（只读预览：不会发送，也不会改变简报定时状态。）'
    )
