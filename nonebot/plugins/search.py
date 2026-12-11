"""`.搜索 <query>` —— 只读检索本地知识库并给出出处。

私聊和群聊都可使用，沿用现有群命令门槛（本插件不额外加限制）。查询只走
``search_service`` 的本地 Markdown 索引，不抓取任意 URL、不读取用户指定路径；
找不到或来源不可用时明确说明，绝不编造结果。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Message
from nonebot.params import CommandArg
from muicebot.plugin import PluginMetadata

import gate_logic as gl

try:
    import search_service
except ImportError:  # 不是从 nonebot/ 目录启动的，把工程根补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import search_service

__plugin_meta__ = PluginMetadata(
    name="search",
    description="只读检索本地知识库并附来源引用",
    usage=".搜索 <关键词>",
)

CHAT_RESULTS = 5

gl.register_help_rows([
    ("搜索 <关键词>", "只读检索本地知识库，结果附来源与更新时间；私聊/群聊可用"),
])

search_cmd = on_command("搜索", priority=5, block=True)


def format_results(data: dict) -> str:
    """把 service 响应排成聊天纯文本；不展示文件路径。"""
    query = data.get("query") or ""
    if data.get("available") is False:
        reason = data.get("reason") or "来源未就绪"
        return f"搜索暂不可用：{reason}。本次没有返回结果，也不会编造资料。"
    results = data.get("results") or []
    if not results:
        return f"没有找到与「{query}」相关的资料。可以换个关键词再试。"
    lines = [f"「{query}」找到 {len(results)} 条资料："]
    for index, result in enumerate(results[:CHAT_RESULTS], 1):
        title = result.get("title") or "未命名来源"
        label = result.get("source_label") or "本地知识库"
        category = result.get("category") or ""
        citation = f"来源：{label}" + (f"（{category}）" if category else "")
        lines.append(f"{index}. {title}")
        lines.append(citation)
        path = result.get("heading_path") or ""
        if path and path != title:
            lines.append(f"目录：{path}")
        url = result.get("source_url")
        if url:
            lines.append(url)
        snippet = result.get("snippet") or ""
        if snippet:
            lines.append(snippet)
    return "\n".join(lines)


@search_cmd.handle()
async def handle_search(args: Message = CommandArg()) -> None:
    query = args.extract_plain_text().strip()
    if not query:
        await search_cmd.finish("用法：.搜索 <关键词>")
    service = search_service.get_service()
    try:
        data = await asyncio.to_thread(service.search, query, CHAT_RESULTS)
    except search_service.SearchValidationError as exc:
        await search_cmd.finish(f"搜索失败：{exc}")
        return
    await search_cmd.finish(format_results(data))
