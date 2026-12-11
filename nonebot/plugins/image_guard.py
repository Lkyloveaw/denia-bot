"""图片理解接线 —— 让「看得到图」真正落到模型请求里，同时别把成本拖飞。

MuiceBot 1.1.5 本身已经会下载 QQ 图片（`onebot.py:510` `_extract_multi_resources`），
也会在模型条目 `multimodal: true` 时把图编成 `image_url` 内容块
（`llm/providers/openai.py:62-69`）。缺的是四件「默认不会替你做」的事：

1. **历史图会每轮重发**：`_prepare_history()` 只按文件还在不在过滤资源，
   而 `Msg.resources` 是落库的。开多模态后，20 轮内的旧图会在后续每轮重新 base64。
   这里在 `BEFORE_MODEL_COMPLETION` 把历史媒体全部剥掉，只让当前这条进模型。
2. **下载后缀是错的**：OneBot11 的 `uniseg.Image.name` 默认 `image.png`，
   JPEG 也存成 `.png`，provider 按后缀拼 `data:image/png`。这里统一转 JPEG、改后缀。
3. **图片在前的消息根本进不了 handler**：MuiceBot 的 `at_event` 命令是
   `re.compile(".+")`（`onebot.py:248`），它解析的是 uniseg 消息对象。首个内容片段是
   图片时（「图 + 文字」、或纯图片）都匹配不上，整条消息静默丢弃。
   这里在它前面（priority 1、`block=False`）补一个 `[图片]` 占位符，让 `.+` 匹配；
   `prepare` 再把占位符剥掉，保证它不进提示词。
4. **完全没有正文时**：补一句「对方发来一张图片，没有配文字」，
   模型才知道该看图，而不是收到一个空句子。

另外把原图压到最长边 `IMAGE_MAX_SIDE`，并在回复结束、存库前删掉缓存图：
既然历史图不参与对话，留着只会占磁盘。

开关在 `nonebot/.env`（改了要重启，插件不热加载）：

    IMAGE_VISION=1        # 0 = 不看图：本轮媒体在进模型前直接丢掉（回滚用）
    IMAGE_MAX_SIDE=1280   # 最长边像素；越大越清楚，token 越多
    IMAGE_MAX_COUNT=4     # 一条消息最多带几张图，多的丢掉
    MEDIA_SESSION_LIMIT=20             # 单个群/单个人每天最多几张，超出只影响本会话
    IMAGE_MAX_PAYLOAD_BYTES=6291456    # 单次请求图片总量上限（按 base64 后估算），0 = 不限制
    IMAGE_MIN_FREE_BYTES=209715200     # 图片缓存盘最低剩余空间（200 MiB），低于则本轮省略图片

出问题时看日志里的 `[image]` 前缀。
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Optional

from nonebot import get_driver, logger, on_message
from nonebot.adapters.onebot.v11 import MessageEvent, MessageSegment
from muicebot.llm import ModelRequest
from muicebot.models import Message as ChatMessage  # noqa: F401  (钩子靠类型注解注入)
from muicebot.plugin import PluginMetadata
from muicebot.plugin.hook import on_before_completion, on_before_pretreatment, on_finish_chat

try:
    import image_logic as il
except ImportError:  # 不是从 nonebot\ 目录启动的，把工程根补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import image_logic as il
import media_budget as mb

__plugin_meta__ = PluginMetadata(
    name="image_guard",
    description="让模型真的看到 QQ 图片：压缩/纠正格式、剥离历史图、纯图片补提示",
    usage="无需指令；开关在 nonebot/.env 的 IMAGE_VISION / IMAGE_MAX_SIDE / IMAGE_MAX_COUNT",
)

_FILES_ROOT: Optional[Path] = None

#: 图片缓存盘的最低剩余空间；低于它就本轮省图，不能让磁盘被压图撑满。
MIN_FREE_BYTES = 200 * 1024 * 1024
#: 单次模型请求里图片的估算上限（按 base64 后的字节数）。413 是请求体超限，
#: 在 hook 里没法重试，只能先把超出的图按顺序砍掉并留下说明。
MAX_IMAGE_PAYLOAD_BYTES = 6 * 1024 * 1024


def _flag(name: str, default: bool = True) -> bool:
    """读 .env 里的开关。NoneBot 的 DriverConfig 是 extra=allow，自定义键直接落在上面。"""
    try:
        raw = getattr(get_driver().config, name, None)
    except Exception:  # noqa: BLE001 - 驱动还没起来（测试里直接调钩子函数）
        return default
    if raw is None:
        return default
    return str(raw).strip().lower() not in ("0", "false", "off", "no", "关")


def _int(name: str, default: int, low: int, high: int) -> int:
    try:
        raw = getattr(get_driver().config, name, default)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = default
        value = int(raw)
    except Exception:  # noqa: BLE001
        return default
    return max(low, min(high, value))


def daily_limit_value() -> int:
    return _int('media_daily_limit', mb.DEFAULT_LIMIT, 1, 1000)


def session_limit_value() -> int:
    return _int('media_session_limit', mb.DEFAULT_SESSION_LIMIT, 1, 1000)


def min_free_bytes_value() -> int:
    return _int('image_min_free_bytes', MIN_FREE_BYTES, 0, 100 * 1024 ** 3)


def max_payload_value() -> int:
    return _int('image_max_payload_bytes', MAX_IMAGE_PAYLOAD_BYTES, 0, 64 * 1024 * 1024)


def conversation_scope(message) -> str:
    """稳定的会话键：群聊按群、私聊按人，拿不到就退到 unknown。

    MuiceBot 的 `Message.groupid` 私聊固定为 `"-1"`，不能当群号用。
    """
    groupid = str(getattr(message, 'groupid', '') or '').strip()
    if groupid and groupid != '-1':
        return f'group:{groupid}'
    userid = str(getattr(message, 'userid', '') or '').strip()
    if userid:
        return f'private:{userid}'
    return 'unknown'


def _free_space_root() -> Optional[Path]:
    """优先量图片缓存目录；它还不存在时退到系统临时目录（一定存在）。"""
    candidates = (_muice_files_root(), Path(tempfile.gettempdir()))
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None


def _free_bytes() -> Optional[int]:
    root = _free_space_root()
    if root is None:
        return None
    try:
        return int(shutil.disk_usage(root).free)
    except OSError as error:
        logger.debug(f"[image] 读取磁盘剩余空间失败（本轮跳过检查）: {error}")
        return None


def _encoded_size(path) -> int:
    """按 base64 后的体积估算：每 3 字节原始数据约 4 个字符。"""
    try:
        raw = Path(path).stat().st_size
    except OSError:
        return 0
    return 4 * ((raw + 2) // 3)


def _cap_payload(resources: list, budget: int) -> tuple[list, int]:
    """保序累加，超出请求体上限的末尾图片整批丢弃。返回 (保留列表, 丢弃数)。"""
    if budget <= 0:
        return resources, 0  # 0 = 不限制
    total = 0
    for index, resource in enumerate(resources):
        total += _encoded_size(resource.path)
        if total > budget:
            return resources[:index], len(resources) - index
    return resources, 0


def _muice_files_root() -> Optional[Path]:
    """MuiceBot 的图片缓存目录（`nonebot_plugin_localstore.get_plugin_data_dir()/files`）。

    MuiceBot 用 `get_plugin_data_dir()`（调用方插件名），我们这边调会落到自己的插件目录，
    所以显式传 `muicebot`。拿不到就返回 None —— 宁可少删文件，也不能删错目录。
    """
    global _FILES_ROOT
    if _FILES_ROOT is not None:
        return _FILES_ROOT
    try:
        from nonebot_plugin_localstore import get_data_dir

        _FILES_ROOT = (get_data_dir("muicebot") / "files").resolve()
        return _FILES_ROOT
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[image] 定位 MuiceBot 缓存目录失败（本轮不删缓存）: {e}")
        return None


def _first_content_is_image(message) -> bool:
    """第一条真正带字的内容片段之前，是不是图片。

    `@`、引用、表情、抖动窗口这些片段都不带正文，Alconna 拿到的 uniseg 文本里它们
    只是一串标记，同样会把 `.+` 卡住；所以一律跳过，只看第一个「可读」的片段。
    实测：`[image]这是啥`、`[at][image]这是啥`、`[emoji][image]这是啥` 全部匹配失败，
    而 `这是啥[image]` 正常。
    """
    for segment in message:
        kind = getattr(segment, "type", "")
        if kind == "text":
            if str(segment.data.get("text") or "").strip():
                return False  # 文字在前：Alconna 本来就匹配得上
            continue  # 空文本段，跳过
        if kind == "image":
            return True
        # 其它不带正文的片段（at / reply / face / mface / shake …）继续往后看
    return False


async def _image_needs_placeholder(event: MessageEvent) -> bool:
    """图片排在最前面、或者根本没有文字 —— 这两种 MuiceBot 的 `.+` 都匹配不上。

    修的是「图在前、字在后」：以前只看正文是否为空，这条形状永远补不上占位符，
    于是消息连模型都进不去。纯图片（正文为空）仍然照旧处理。
    """
    try:
        if not _flag("image_vision"):
            return False  # 回滚状态：保持 MuiceBot 原样，纯图片消息照旧不触发
        if event.get_type() != "message":
            return False
        message = event.get_message()
        if not any(segment.type == "image" for segment in message):
            return False
        if (message.extract_plain_text() or "").startswith(il.PLACEHOLDER):
            return False  # 已经补过，别叠第二层
        if not _first_content_is_image(message):
            return False  # 文字在前时 Alconna 本来就能匹配，不用动
        if getattr(event, "message_type", "") == "private":
            return True
        is_tome = getattr(event, "is_tome", None)
        return bool(is_tome and is_tome())
    except Exception:  # noqa: BLE001 - 判定出错时不动消息，交给原来的匹配器
        return False


_image_only_to_me = _image_needs_placeholder  # 旧名字，测试与日志沿用
_placeholder = on_message(rule=_image_needs_placeholder, priority=1, block=False)


@_placeholder.handle()
async def add_placeholder(event: MessageEvent) -> None:
    """在最前面补一个 `[图片]`，让 MuiceBot 的 `Alconna(re.compile(".+"))` 能匹配上。

    为什么不用空格：Alconna 匹配前会把空白 normalize 掉，空格等于没补。
    为什么必须插在图片前面：实测「图片在前、文字在后」时 Alconna 匹配不到，
    `[图片] + 图片` 的顺序才稳。真正进提示词前，`prepare` 会把占位符去掉。
    """
    event.message.insert(0, MessageSegment.text(il.PLACEHOLDER))
    original = getattr(event, "original_message", None)
    if original is not None and hasattr(original, "insert") and original is not event.message:
        # 原始消息开头通常是 @，插在它后面，别影响 gate 的 @ 判定
        at = 1 if original and original[0].type == "at" else 0
        original.insert(at, MessageSegment.text(il.PLACEHOLDER))
    logger.info(
        f"[image] 图片在前/无正文，已补占位符：segments={[segment.type for segment in event.message]} "
        f"text={event.get_message().extract_plain_text()!r}"
    )


@on_before_pretreatment(priority=5)
async def prepare(message: ChatMessage) -> None:
    """在 MuiceBot 拼提示词之前：只留图片、压小、纠正格式、纯图片补说明。"""
    # 占位符只为过 Alconna 匹配，绝不能进提示词：先剥掉。
    # 放在最前面，因为下面几处会提前 return（没开看图、图下载失败、张数为 0），
    # 那些路径上占位符同样不能漏进提示词。
    cleaned = il.strip_placeholder(message.message)
    if cleaned != (message.message or ""):
        message.message = cleaned
        if not cleaned.strip():
            message.message = il.EMPTY_IMAGE_HINT

    if not message.resources:
        return

    if not _flag("image_vision"):
        message.resources = []
        logger.info("[image] IMAGE_VISION=0，本轮媒体已丢弃（模型不会看到图）")
        return

    max_count = _int("image_max_count", il.DEFAULT_MAX_COUNT, 0, 10)
    max_side = _int("image_max_side", il.DEFAULT_MAX_SIDE, 256, 4096)

    count = il.keep_images_only(message.resources, max_count)
    if count == 0:
        return

    # 压图会把原图替换成缓存图，磁盘快满时先止损：本轮不处理、不扣预算。
    minimum = min_free_bytes_value()
    free = _free_bytes()
    if free is not None and free < minimum:
        message.resources = []
        note = '（图片缓存空间不足，本轮图片已省略）'
        message.message = f'{(message.message or "").strip()} {note}'.strip()
        logger.warning(
            '[image] 图片缓存剩余空间 %.0f MiB，低于下限 %.0f MiB，本轮图片已省略',
            free / 1024 / 1024, minimum / 1024 / 1024,
        )
        return

    # 先压缩再算预算：坏图不占额度，也不会把原路径当成本轮要发给模型的图留下。
    files_root = _muice_files_root()
    normalized = []
    failed = 0
    for resource in message.resources:
        old_path = resource.path
        new_path = il.normalize_image(old_path, max_side=max_side)
        if not new_path:
            failed += 1
            continue
        resource.path = new_path
        normalized.append(resource)
        # 原图已不再被引用（历史图一会儿也会剥掉），当场删掉，别等清理任务。
        if files_root and old_path and Path(old_path).resolve() != Path(new_path).resolve():
            il.safe_unlink(old_path, files_root)

    message.resources = normalized
    normalized_count = len(normalized)

    if failed:
        # 处理失败的图已从资源里去掉，必须说一声，别让模型/用户以为图都还在。
        note = f'（有 {failed} 张图片无法处理，已省略）'
        message.message = f'{(message.message or "").strip()} {note}'.strip()
        logger.info(f'[image] 本轮有 {failed} 张图片无法处理，已省略')
        if normalized_count == 0:
            return  # 一张都没处理成功：本来也没图可发，不扣预算

    # 413/请求体超限的防线：MuiceBot 会把图片 base64 进模型请求体，hook 里没法重试，
    # 只能按顺序保留到估算上限，末尾超出的整批省略并留下可见说明。
    payload_cap = max_payload_value()
    kept_resources, dropped = _cap_payload(message.resources, payload_cap)
    if dropped:
        message.resources = kept_resources
        normalized_count = len(kept_resources)
        note = f'（图片总大小超出单次请求上限，已省略末尾 {dropped} 张）'
        message.message = f'{(message.message or "").strip()} {note}'.strip()
        logger.warning(
            '[image] 本轮图片超过单次请求上限 %.1f MiB，已按顺序省略末尾 %s 张',
            payload_cap / 1024 / 1024, dropped,
        )
        if normalized_count == 0:
            return  # 连第一张都超限：没有图可发，不扣预算

    daily_limit = daily_limit_value()
    session_limit = session_limit_value()
    scope = conversation_scope(message)
    try:
        budget = mb.consume(
            normalized_count,
            limit=daily_limit,
            scope=scope,
            session_limit=session_limit,
        )
    except OSError:
        logger.exception('[image] 预算状态写入失败，本轮图片已省略以免绕过上限')
        message.resources = []
        message.message = f'{(message.message or "").strip()} （图片预算状态不可用，本轮图片已省略）'.strip()
        return
    granted = int(budget.get('granted', normalized_count))
    if granted < normalized_count:
        message.resources = message.resources[:granted]
        denied = normalized_count - granted
        snapshot = budget.get('status') or {}
        scope_full = bool(snapshot.get('scope_full'))
        scope_unavailable = bool(snapshot.get('scope_unavailable'))
        global_full = bool(snapshot.get('full'))
        if scope_unavailable:
            note = '（本会话图片预算状态异常，本轮图片已省略）'
        elif scope_full and not global_full:
            note = (
                '（本会话图片预算已用完，本轮图片已省略）'
                if granted == 0
                else f'（本会话图片预算仅剩 {granted} 张，已省略 {denied} 张）'
            )
        else:
            note = (
                '（今日图片预算已用完，本轮图片已省略）'
                if granted == 0
                else f'（今日图片预算仅剩 {granted} 张，已省略 {denied} 张）'
            )
        message.message = f'{(message.message or "").strip()} {note}'.strip()
        logger.info(
            '[image] 每日预算 %s/%s，会话 %s 预算 %s/%s，本轮省略 %s 张',
            snapshot.get('used'), daily_limit,
            scope, snapshot.get('scope_used', '?'), session_limit, denied,
        )
        if granted == 0:
            return

    # 占位符已在函数开头剥掉；这里只判断正文是否真的为空。
    hinted = not (message.message or '').strip()
    if hinted:
        message.message = il.EMPTY_IMAGE_HINT

    kept = len(message.resources)
    logger.info(
        f"[image] 本轮 {kept} 张图（压缩 {normalized_count} 张，最长边 {max_side}px"
        f"{'，纯图片已补说明' if hinted else ''}）"
    )


@on_before_completion(priority=2)
async def strip_history_media(request: ModelRequest) -> None:
    """在发给模型前：历史媒体全剥，只保留当前消息的图；并补一句「怎么读图」。"""
    removed = il.strip_history_media(request.history)

    if request.resources:
        if il.VISION_NOTE not in (request.system or ""):
            request.system = (request.system or "") + il.VISION_NOTE
        logger.info(f"[image] 本轮 {len(request.resources)} 张图进模型，历史媒体剥离 {removed} 个")
    elif removed:
        logger.debug(f"[image] 本轮无图，历史媒体剥离 {removed} 个")
    else:
        logger.debug("[image] 本轮无图；若你刚发了图却没这行，检查 models.yml 的 multimodal 是否为 true")


@on_finish_chat(priority=5)
async def forget_images(message: ChatMessage) -> None:
    """回复已发出、即将存库：缓存图用完就删，资源列表清空（历史不再带图）。"""
    if not message.resources:
        return

    files_root = _muice_files_root()
    paths = [resource.path for resource in message.resources if resource.path]
    removed = il.cleanup_images(paths, files_root) if files_root else 0
    message.resources = []
    if removed:
        logger.debug(f"[image] 已删除本轮 {removed} 个图片缓存")
