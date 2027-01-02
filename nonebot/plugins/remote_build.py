"""Single-group CI command. Build and upload both finish before releasing the slot."""
import asyncio
import tempfile
import zipfile
from pathlib import Path

from muicebot.plugin import PluginMetadata
from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.exception import NetworkError
from nonebot.params import CommandArg

import gate_logic
import remote_build_logic as logic
import render_client
from command_policy import has_command_prefix
from private_env import get_private

_DEV_BRANCH = get_private('QQBOT_BUILD_DEV_BRANCH')
def _usage_text() -> str:
    if _DEV_BRANCH:
        return (f'.build X.Y.Z 或 .build {_DEV_BRANCH} [X.Y.Z] [protect|none]'
                '（可选 [none] 取消保护，仅用于测试；默认 protect）')
    return '.build <branch> [protect]，默认无保护。基础保护示例：.build feature/demo protect'


_USAGE = _usage_text()
__plugin_meta__ = PluginMetadata(name='remote_build', description='远程构建与产物回传', usage=_USAGE)
matcher = on_command('build', rule=has_command_prefix, force_whitespace=True, priority=5, block=True)
# Highway may still be retrying chunks after the ordinary media timeout.
BUILD_UPLOAD_TIMEOUT = 600
_slot = asyncio.Lock()
_RUNNER = Path(get_private('QQBOT_BUILD_RUNNER'))
_GROUP = logic.allowed_group(_RUNNER)
if _GROUP is not None:
    if _DEV_BRANCH:
        gate_logic.register_help_rows([
            ('build X.Y.Z', '正式版，版本取自 Tag，保护登记后回传 ZIP（仅指定群）'),
            (f'build {_DEV_BRANCH} [X.Y.Z] [protect|none]',
             '测试版，选填本次版本；默认保护登记后回传 ZIP，[none] 取消保护仅用于测试（windows-real，仅指定群）'),
        ])
    else:
        gate_logic.register_help_rows([('build <branch> [protect]', '构建并回传 ZIP，默认无保护，加 protect 启用基础保护（仅指定群）')])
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


def compress(artifact, exe_name, archive):
    # The runner has already validated the EXE and its public name. Never archive the job directory.
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(artifact, arcname=exe_name)
    return archive.stat().st_size


async def upload(bot, event, artifact, exe_name):
    from media_parser.core.config import PluginConfig
    from media_parser.transport import File, Transport

    config = PluginConfig()
    directory = config.cache_dir if config.container_cache_dir else artifact.parent
    name = Path(exe_name).with_suffix('.zip').name
    with tempfile.NamedTemporaryFile(dir=directory, suffix='.zip', delete=False) as tmp:
        archive = Path(tmp.name)
    try:
        size = await asyncio.to_thread(compress, artifact, exe_name, archive)
        try:
            receipt = await Transport(bot, event, config).upload(
                File(name, str(archive)), timeout=BUILD_UPLOAD_TIMEOUT)
        except (NetworkError, TimeoutError):
            # Lost replies do not prove a failed upload. Keep the ZIP name and never replay.
            logger.warning('[remote_build] ZIP 上传回执超时或连接中断，不重复发送')
            receipt = None
        return name, size, receipt
    finally:
        archive.unlink(missing_ok=True)


async def confirm_upload(bot, group_id, receipt, name, size):
    # Retry only the read: an uncertain upload may already have posted to the group.
    file_id = receipt.get('file_id') if isinstance(receipt, dict) else None
    if not isinstance(file_id, str) or not file_id.strip():
        logger.warning('[remote_build] 群文件上传未返回 file_id')
        return False
    for delay in (0, 2, 4):
        if delay:
            await asyncio.sleep(delay)
        try:
            listing = await bot.call_api('get_group_root_files', group_id=group_id, _timeout=10)
        except Exception as exc:
            logger.warning(f'[remote_build] 群文件查询失败：{type(exc).__name__}')
            continue
        files = listing.get('files') if isinstance(listing, dict) else None
        if isinstance(files, list) and any(
            isinstance(f, dict) and f.get('file_id') == file_id
            and f.get('file_name') == name and f.get('file_size') == size for f in files
        ):
            return True
    logger.warning(f'[remote_build] 群文件清单未匹配本次上传：{name} ({size} bytes)')
    return False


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
        await bot.send(event, '用法：' + _usage_text())
        return
    if _DEV_BRANCH:
        branch, version, protect = request
        kwargs = {'dev_branch': _DEV_BRANCH, 'dev_version': version, 'dev_protect': protect}
    else:
        branch, protect = request
        kwargs = {'protect': protect}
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
                    report.filename, report.size, receipt = await upload(
                        bot, event, output / 'artifact.exe', report.filename)
                except Exception as exc:
                    report.uploaded = False
                    logger.warning(f'[remote_build] ZIP 打包或回传失败：{type(exc).__name__}')
                else:
                    if await confirm_upload(bot, event.group_id, receipt, report.filename, report.size):
                        report.uploaded = True
                        logger.info(f'[remote_build] 群文件已确认：{report.filename} ({report.size} bytes)')
            await send_report(bot, event, report)
