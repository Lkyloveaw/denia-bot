"""QQ superuser-only CI command. Build and upload both finish before releasing the slot."""
import asyncio
import shutil
import tempfile
from pathlib import Path

from muicebot.plugin import PluginMetadata
from nonebot import get_driver, logger, on_command
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent, MessageSegment
from nonebot.params import CommandArg

import gate_logic
import remote_build_logic as logic
import render_client
from command_policy import has_command_prefix
from private_env import get_private

__plugin_meta__ = PluginMetadata(name='remote_build', description='远程构建与产物回传', usage='.build <branch>')
matcher = on_command('build', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)
_slot = asyncio.Lock()
if get_private('QQBOT_BUILD_RUNNER'):
    gate_logic.register_help_rows([('build <branch>', '构建远端分支并回传 ZIP（仅超级管理员）')])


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
    users = get_driver().config.superusers or ()
    if str(event.get_user_id()) not in {str(user) for user in users}:
        return
    branch = args.extract_plain_text().strip()
    if any(segment.type != 'text' for segment in args) or not logic.valid_branch(branch):
        await bot.send(event, '用法：.build <branch>，例如 .build feature/demo')
        return
    runner = Path(get_private('QQBOT_BUILD_RUNNER'))
    if not runner.is_absolute() or runner.suffix != '.py' or not runner.is_file():
        await bot.send(event, '尚未配置可用的 QQBOT_BUILD_RUNNER。')
        return
    if _slot.locked():
        await bot.send(event, '已有构建正在执行或回传，请稍后重试。')
        return
    async with _slot:
        await bot.send(event, f'开始构建 origin/{branch}，完成后将回传到本会话。')
        with tempfile.TemporaryDirectory(prefix='qq-build-') as directory:
            output = Path(directory)
            report = await asyncio.to_thread(logic.run, runner, branch, output)
            if not report.error:
                try:
                    await upload(bot, event, output / 'artifact.zip', report.filename)
                    report.uploaded = True
                except Exception as exc:
                    logger.warning(f'[remote_build] 文件回传失败：{type(exc).__name__}')
            await send_report(bot, event, report)
