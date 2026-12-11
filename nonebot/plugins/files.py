"""Fixed admin-only chat commands for generated documents.

Reading/uploading happens in the admin panel; chat only lists recent exports
and sends one by its server id.  No client-supplied path is accepted, and the
command is restricted to configured superusers.
"""
from __future__ import annotations

import sys
from pathlib import Path

from nonebot import get_driver, logger, on_command
from nonebot.adapters import Bot, Event
from nonebot.adapters.onebot.v11 import Message
from nonebot.params import CommandArg
from muicebot.plugin import PluginMetadata

try:
    import document_service
except ImportError:  # 不是从 nonebot/ 目录启动时补齐工程根
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import document_service

__plugin_meta__ = PluginMetadata(
    name='files',
    description='文件与文档（管理面板生成文件的聊天发送入口）',
    usage='文件列表 / 文件 发送 <编号>',
)

matcher = on_command('文件', priority=5, block=True)


def _admin(event: Event) -> bool:
    users = {str(user) for user in (getattr(get_driver().config, 'superusers', None) or ())}
    return str(event.get_user_id()) in users


def _size(value: int) -> str:
    if value >= 1024 * 1024:
        return f'{value / (1024 * 1024):.1f} MB'
    if value >= 1024:
        return f'{value / 1024:.1f} KB'
    return f'{value} B'


def _usage() -> str:
    return (
        '文件命令（仅管理员）：\n'
        '· 文件列表 —— 查看最近的生成文档\n'
        '· 文件 发送 <编号> —— 发送指定文档\n'
        '文档由管理面板「文件与文档」页生成，不接受任意路径。'
    )


@matcher.handle()
async def handle(bot: Bot, event: Event, args: Message = CommandArg()):
    if not _admin(event):
        await matcher.finish('仅管理员可以使用文件命令。')
    text = args.extract_plain_text().strip()
    if not text or text.lower() in ('帮助', 'help', '?', '？'):
        await matcher.finish(_usage())
    parts = text.split()
    action = parts[0].lower()
    service = document_service.DocumentService(document_service.DEFAULT_ROOT)

    if action in ('列表', 'list'):
        try:
            documents = service.list()[:10]
        except Exception:
            logger.warning('[files] 读取导出列表失败')
            await matcher.finish('读取文档列表失败，请稍后再试。')
        if not documents:
            await matcher.finish('还没有生成文档，请先在管理面板生成。')
        lines = ['最近的生成文档：']
        for item in documents:
            lines.append(
                f"· {item['id']}  {item['name']}（{_size(item['size'])}，{item['created_at']}）"
            )
        await matcher.finish('\n'.join(lines))

    if action in ('发送', 'send', '下载', 'download'):
        if len(parts) != 2:
            await matcher.finish('用法：文件 发送 <编号>\n编号可用「文件列表」查看。')
        key = parts[1]
        try:
            documents = service.list()
        except Exception:
            logger.warning('[files] 读取导出列表失败')
            await matcher.finish('读取文档列表失败，请稍后再试。')
        matches = [item for item in documents if item['id'] == key or item['id'].startswith(key)]
        if not matches:
            await matcher.finish('未找到该编号对应的文档，可能已过期清理。')
        if len(matches) > 1:
            await matcher.finish('编号不唯一，请提供更完整的编号。')
        record = matches[0]
        try:
            path = service.stored_path(record['id'])
        except document_service.DocumentError as exc:
            await matcher.finish(str(exc))
        group_id = getattr(event, 'group_id', None)
        target = {'group_id': group_id} if group_id is not None else {'user_id': event.get_user_id()}
        try:
            await bot.call_api(
                'upload_group_file' if group_id is not None else 'upload_private_file',
                file=str(path),
                name=record['name'],
                _timeout=60,
                **target,
            )
        except Exception:
            logger.warning('[files] 协议端文件发送失败')
            await matcher.finish('发送失败：当前协议端可能不支持文件发送。')
        await matcher.finish(f"已发送：{record['name']}")

    await matcher.finish(_usage())
