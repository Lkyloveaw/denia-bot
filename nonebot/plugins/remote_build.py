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

_DEV_BRANCH = get_private('QQBOT_BUILD_DEV_BRANCH')
_USAGE = (f'.build X.Y.Z 或 .build {_DEV_BRANCH} [X.Y.Z]，默认 protect' if _DEV_BRANCH
          else '.build <branch> [protect]，默认无保护。基础保护示例：.build feature/demo protect')
__plugin_meta__ = PluginMetadata(name='remote_build', description='远程构建与产物回传', usage=_USAGE)
matcher = on_command('build', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)
_slot = asyncio.Lock()
_RUNNER = Path(get_private('QQBOT_BUILD_RUNNER'))
_GROUP = logic.allowed_group(_RUNNER)
if _GROUP is not None:
    if _DEV_BRANCH:
        gate_logic.register_help_rows([
            ('build X.Y.Z', '正式版，版本取自 Tag，默认保护并登记（仅指定群）'),
            (f'build {_DEV_BRANCH} [X.Y.Z]', '测试版，选填本次版本，默认保护并登记（仅指定群）'),
        ])
    else:
        gate_logic.register_help_rows([('build <branch> [protect]', '构建并回传 EXE，默认无保护，加 protect 启用基础保护（仅指定群）')])
elif str(_RUNNER) != '.':
    logger.warning('[remote_build] 执行器不可用或未返回唯一群号，已禁用 .build；检查 --allowed-group')
else:
    logger.info('[remote_build] 未配置 QQBOT_BUILD_RUNNER，.build 不会生效')


async def acknowledge(bot, event):
    try:
        await asyncio.wait_for(
            bot.call_api('set_msg_emoji_like', message_id=event.message_id, emoji_id='289', set=True),
            timeout=5,
        )
    except Exception as exc:
        logger.warning(f'[remote_build] 表情回应失败：{type(exc).__name__}，构建继续')


async def upload(bot, event, artifact, name):
    from media_parser.core.config import PluginConfig
    from media_parser.transport import File, Transport

    config = PluginConfig()
    transport = Transport(bot, event, config)
    if not config.container_cache_dir:
        await transport.upload(File(name, str(artifact)))
        return
    # Only the EXE should be visible to the protocol container, not the CI report/log.
    with tempfile.NamedTemporaryFile(dir=config.cache_dir, suffix='.exe', delete=False) as tmp:
        shared = Path(tmp.name)
    try:
        await asyncio.to_thread(shutil.copyfile, artifact, shared)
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
    raw = args.extract_plain_text()
    request = (logic.parse_registered_request(raw, _DEV_BRANCH) if _DEV_BRANCH
               else logic.parse_request(raw))
    if any(segment.type != 'text' for segment in args) or request is None:
        await bot.send(event, '用法：' + _USAGE)
        return
    branch, option = request
    kwargs = ({'dev_branch': _DEV_BRANCH, 'dev_version': option} if _DEV_BRANCH
              else {'protect': option})
    if _slot.locked():
        await bot.send(event, '已有构建正在执行或回传，请稍后重试。')
        return
    async with _slot:
        logger.info('[remote_build] 已受理群构建任务')
        with tempfile.TemporaryDirectory(prefix='qq-build-') as directory:
            output = Path(directory)
            report, _ = await asyncio.gather(
                asyncio.to_thread(logic.run, _RUNNER, event.group_id, branch, output, **kwargs),
                acknowledge(bot, event),
            )
            if report.error:
                logger.warning('[remote_build] 执行器未返回可投递产物，请检查构建日志')
            if not report.error:
                try:
                    await upload(bot, event, output / 'artifact.exe', report.filename)
                    report.uploaded = True
                except Exception as exc:
                    logger.warning(f'[remote_build] 文件回传失败：{type(exc).__name__}')
            await send_report(bot, event, report)
