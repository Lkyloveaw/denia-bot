"""Translate upstream sender components to OneBot v11 actions."""

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed


# 大图上传常超过默认 30 秒；仅延长解析器的发送回执等待时间。
SEND_TIMEOUT = 180

# NapCat 合并转发走 highway 上传，分片被拒时会明确回 cmdId=1003/1004；
# 这是传输层可重试的临时失败，整条转发原样重发（不拆图、不降级成普通消息）。
FORWARD_ATTEMPTS = 3
RETRY_DELAY = 1.0
_HIGHWAY_UPLOAD_REJECTION = re.compile(r'highway upload\b.*\bcmdId=(?:1003|1004)\b', re.IGNORECASE)


def _is_highway_upload_rejection(error: ActionFailed) -> bool:
    info = getattr(error, 'info', None) or {}
    wording = str(info.get('wording') or info.get('message') or '')
    return bool(_HIGHWAY_UPLOAD_REJECTION.search(wording))


class BaseMessageComponent:
    pass


@dataclass
class Plain(BaseMessageComponent):
    text: str


@dataclass
class File(BaseMessageComponent):
    name: str
    file: str


@dataclass
class Media(BaseMessageComponent):
    file: str

    @classmethod
    def fromFileSystem(cls, path):
        return cls(str(path))


class Image(Media):
    pass


class Video(Media):
    pass


class Record(Media):
    pass


@dataclass
class Node(BaseMessageComponent):
    uin: str
    name: str
    content: list


@dataclass
class Nodes(BaseMessageComponent):
    nodes: list = field(default_factory=list)


class Transport:
    def __init__(self, bot, event, config=None):
        self.bot, self.event = bot, event
        self.config = config

    def get_self_id(self):
        return str(self.bot.self_id)

    def chain_result(self, segments):
        return segments

    def mapped_path(self, path):
        if self.config and self.config.container_cache_dir:
            try:
                source = Path(path).resolve()
                relative = source.relative_to(self.config.cache_dir.resolve())
            except ValueError:
                return None
            # 机器人服务用 UMask=0077，协议端容器内的 SnowLuma 以 UID 1000
            # 运行；共享缓存里的卡片/媒体必须可读，否则发送会报 EACCES。
            try:
                os.chmod(source, 0o644)
            except OSError:
                pass
            return PurePosixPath(self.config.container_cache_dir, *relative.parts)
        return None

    def segment(self, item):
        if isinstance(item, Plain):
            return MessageSegment.text(item.text)
        if isinstance(item, Image):
            path = self.mapped_path(item.file)
            return MessageSegment.image(path.as_uri() if path else Path(item.file))
        if isinstance(item, Video):
            path = self.mapped_path(item.file)
            return MessageSegment.video(path.as_uri() if path else Path(item.file))
        if isinstance(item, Record):
            path = self.mapped_path(item.file)
            return MessageSegment.record(path.as_uri() if path else Path(item.file))
        raise TypeError(f'unsupported parser component: {type(item).__name__}')

    async def upload(self, item, *, timeout=SEND_TIMEOUT):
        group = getattr(self.event, 'group_id', None)
        target = {'group_id': group} if group is not None else {'user_id': self.event.user_id}
        parsed = urlparse(item.file)
        filename = url2pathname(unquote(parsed.path)) if parsed.scheme == 'file' else item.file
        filename = str(self.mapped_path(filename) or filename)
        action = 'upload_group_file' if group is not None else 'upload_private_file'
        return await self.bot.call_api(action, file=filename, name=item.name, _timeout=timeout, **target)

    async def forward(self, action, messages, target):
        """发送合并转发；只对 highway 分片拒绝原样重试，最多 3 次。

        超时/断线时协议端可能已经发出去了，重放会重复刷屏；普通 ActionFailed
        和未知 cmdId 也不该重试。只有 NapCat 明确回报的 1003/1004 是「这一片没
        收下」，整条转发（图片节点保持原样）再试才有意义。
        """
        for attempt in range(FORWARD_ATTEMPTS):
            try:
                return await self.bot.call_api(action, messages=messages, _timeout=SEND_TIMEOUT, **target)
            except ActionFailed as error:
                if attempt + 1 >= FORWARD_ATTEMPTS or not _is_highway_upload_rejection(error):
                    raise
                await asyncio.sleep(RETRY_DELAY * (attempt + 1))

    async def send(self, segments):
        ordinary = Message()
        async def flush():
            nonlocal ordinary
            if ordinary:
                await self.bot.send(self.event, ordinary, _timeout=SEND_TIMEOUT)
                ordinary = Message()
        for item in segments:
            if isinstance(item, File):
                await flush()
                await self.upload(item)
            elif isinstance(item, Nodes):
                await flush()
                messages, files = [], []
                for node in item.nodes:
                    contents = [c for c in node.content if not isinstance(c, File)]
                    files.extend(c for c in node.content if isinstance(c, File))
                    if contents:
                        messages.append(MessageSegment.node_custom(int(node.uin), node.name, Message([self.segment(c) for c in contents])))
                if messages:
                    group = getattr(self.event, 'group_id', None)
                    target = {'group_id': group} if group is not None else {'user_id': self.event.user_id}
                    await self.forward('send_group_forward_msg' if group is not None else 'send_private_forward_msg', messages, target)
                for file in files:
                    await self.upload(file)
            else:
                ordinary += self.segment(item)
        await flush()
