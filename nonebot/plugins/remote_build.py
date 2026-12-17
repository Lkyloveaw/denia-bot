"""Single-group CI command. Build and upload both finish before releasing the slot."""
import asyncio
import shutil
import tempfile
from pathlib import Path

from muicebot.plugin import PluginMetadata
from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageEvent, MessageSegment
from nonebot.params import CommandArg

import gate_logic
import remote_build_logic as logic
import render_client
from command_policy import has_command_prefix
from private_env import get_private

__plugin_meta__ = PluginMetadata(name='remote_build', description='远程构建与产物回传', usage='.build <branch>')
matcher = on_command('build', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)
_slot = asyncio.Lock()
_RUNNER = Path(get_private('QQBOT_BUILD_RUNNER'))
_GROUP = logic.allowed_group(_RUNNER)
if _GROUP is not None:
    gate_logic.register_help_rows([('build <branch>', '构建远端分支 HEAD 并回传 ZIP（仅指定群，全员可用）')])
elif str(_RUNNER) != '.':
    logger.warning('[remote_build] 执行器不可用或未返回唯一群号，已禁用 .build；检查 --allowed-group')
else:
    logger.info('[remote_build] 未配置 QQBOT_BUILD_RUNNER，.build 不会生效')


async def acknowledge(bot, event, branch):
    # Same OneBot reaction as link parsing, without the parser's multi-bot election.
    actions = (
        bot.call_api('set_msg_emoji_like', message_id=event.message_id, emoji_id='289', set=True),
        bot.send(event, f'开始构建 origin/{branch}，完成后将回传到本群。'),
    )
    results = await asyncio.gather(*(asyncio.wait_for(action, 5) for action in actions),
                                   return_exceptions=True)
    for label, result in zip(('表情回应', '开始通知'), results):
        if isinstance(result, Exception):
            logger.warning(f'[remote_build] {label}失败：{type(result).__name__}，构建继续')


async def upload(bot, event, archive, name):
    from media_parser.core.config import PluginConfig
    from media_parser.transport import File, Transport

    config = PluginConfig()
    transport = Transport(bot, event, config)
    if not config.container_cache_dir:
        await transport.upload(File(name, str(archive)))
        return
    # Only the ZIP should be visible to the protocol container, not the CI report/log.
    with tempfile.NamedTemporaryFile(dir=config.cache_dir, suffix='.zip', delete=False) as tmp:
        shared = Path(tmp.name)
    try:
        await asyncio.to_thread(shutil.copyfile, archive, shared)
        await transport.upload(File(name, str(shared)))
    finally:
        shared.unlink(missing_ok=True)


async def send_report(bot, event, report):
    try:
        image = await asyncio.to_thread(render_client.render_card, report.html(), source='remote_build')
        await bot.send(event, MessageSegment.image(image))
    except Exception:
        logger.warning('[remote_build] 图片未送达，回退文字')
        await bot.send(event, MessageSegment.text(report.plain()))


@matcher.handle()
async def handle(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    if not isinstance(event, GroupMessageEvent) or event.group_id != _GROUP:
        return
    branch = args.extract_plain_text().strip()
    if any(segment.type != 'text' for segment in args) or not logic.valid_branch(branch):
        await bot.send(event, '用法：.build <branch>，例如 .build feature/demo')
        return
    if _slot.locked():
        await bot.send(event, '已有构建正在执行或回传，请稍后重试。')
        return
    async with _slot:
        logger.info('[remote_build] 已受理群构建任务')
        with tempfile.TemporaryDirectory(prefix='qq-build-') as directory:
            output = Path(directory)
            report, _ = await asyncio.gather(
                asyncio.to_thread(logic.run, _RUNNER, event.group_id, branch, output),
                acknowledge(bot, event, branch),
            )
            if report.error:
                logger.warning('[remote_build] 执行器未返回可投递产物，请检查构建日志')
            if not report.error:
                try:
                    await upload(bot, event, output / 'artifact.zip', report.filename)
                    report.uploaded = True
                except Exception as exc:
                    logger.warning(f'[remote_build] 文件回传失败：{type(exc).__name__}')
            await send_report(bot, event, report)
