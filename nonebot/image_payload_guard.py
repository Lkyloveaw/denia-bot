"""模型请求体超限的分批与重试 —— 让每张已批准的图片都有处理结果。

原先 `image_guard.prepare()` 在进模型前按估算上限裁掉末尾图片，剩下的图一多，
413 仍然会在一次请求里把整轮回复打掉。这里把防线挪到 provider 的 `ask` 上：

1. 按请求体估算把图片切成**保序连续批次**；单张自身就超限的图不发请求，
   直接计入失败。
2. 每批单独调用模型；413 时把该批缩到前半段重试一次，被丢掉的后缀计入失败。
   非 413 的失败也重试一次，仍失败才计入失败。
3. 成功的批次按顺序用单个换行拼起来，最后只追加**一条**「第 N 张图片未能发送」
   说明；全部失败时返回/产出失败结果，不让 MuiceBot 走到「没有元素」的异常分支。
4. 流式回复先整批缓存在内存里再往外吐：失败的批次可以安全重试，不会出现
   已经吐出的文字被重发一遍。

安装是每个 provider 实例一次：`ensure()` 在每次 `BEFORE_MODEL_COMPLETION`
里调用，模型配置重载换了 provider 会自动重新套上。包装失败时退回非流式包装，
流式则用「没有产出」启发式兜底，绝不让正常聊天因为套壳失败而中断。
"""

from __future__ import annotations

import copy
import dataclasses
import functools
import inspect
import re
import sys
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Optional, Sequence

from nonebot import logger
from muicebot.llm import ModelCompletions, ModelStreamCompletions

try:
    import image_logic as il
except ImportError:  # 不是从 nonebot\ 目录启动的，把本目录补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import image_logic as il

__all__ = [
    'DEFAULT_MAX_PAYLOAD_BYTES',
    'ImagePayloadGuard',
    'PayloadTooLarge',
    'StreamBatchFailure',
    'ensure',
    'install',
    'looks_like_payload_too_large',
]

#: 单次模型请求里图片的估算上限（按 base64 后的字符数）。0 = 每批不限。
DEFAULT_MAX_PAYLOAD_BYTES = 6 * 1024 * 1024

#: 413 的状态码，或不同网关/厂商的等价文案。
PAYLOAD_TOO_LARGE_RE = re.compile(
    r'(?:\b413\b|request\s+entity\s+too\s+large|entity\s+too\s+large|'
    r'payload\s+too\s+large|request\s+too\s+large|请求体(?:过大|超限)|内容(?:过大|超限))',
    re.IGNORECASE,
)

#: 挂在 provider 实例上的安装状态；模型重载会换实例，guard 跟着换。
_GUARD_ATTR = '_image_payload_guard'
#: 请求体失败但没有明确 413 时的兜底说明。
_ALL_FAILED_NOTE = '（图片请求失败，本轮图片已省略）'
#: 只有分批器自己在消费流时才把非 413 失败块翻成异常；普通聊天消费方保持原样。
_BATCHING: ContextVar[bool] = ContextVar('_image_payload_guard_batching', default=False)


class StreamBatchFailure(Exception):
    """provider 的流式失败块：调用方应当整批重试，而不是把错误当正文拼进去。"""


class PayloadTooLarge(StreamBatchFailure):
    """上游 413 / 请求体过大。"""


def looks_like_payload_too_large(text: object) -> bool:
    """失败文案是不是 413/请求体超限。只该用在已经失败的回复上。"""
    return bool(PAYLOAD_TOO_LARGE_RE.search(str(text or '')))


def _with_resources(request: Any, resources: Sequence[Any]) -> Any:
    """复制请求并替换本轮图片；保留 prompt/history/tools/system/format。"""
    try:
        return dataclasses.replace(request, resources=list(resources))
    except (TypeError, ValueError):  # 测试替身可能不是 dataclass
        clone = copy.copy(request)
        try:
            clone.resources = list(resources)
        except Exception:  # noqa: BLE001 - 只读对象就退回原请求，至少不炸聊天
            return request
        return clone


def _resolve_budget(source: object) -> int:
    try:
        value = source() if callable(source) else source
    except Exception:  # noqa: BLE001 - 读配置失败不该把回复打断
        return DEFAULT_MAX_PAYLOAD_BYTES
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return DEFAULT_MAX_PAYLOAD_BYTES


def _current_provider() -> Any:
    try:
        from muicebot.muice import Muice

        # 只认已经存在的单例：hook 被调用时 Muice 一定已经初始化；
        # 测试里没起机器人时不要为了找 provider 反向构造整个 Muice。
        instance = getattr(Muice, '_instance', None)
        if instance is None:
            # 测试常用 patch.object(Muice, 'get_instance', ...) 注入假模型。
            # 原版 get_instance 是 staticmethod，不会在这里被调用（否则会真的构造 Muice）。
            descriptor = getattr(Muice, '__dict__', {}).get('get_instance')
            if isinstance(descriptor, staticmethod):
                return None
            getter = getattr(Muice, 'get_instance', None)
            if not callable(getter):
                return None
            try:
                instance = getter()
            except Exception:  # noqa: BLE001
                return None
        return getattr(instance, 'model', None)
    except Exception:  # noqa: BLE001 - 机器人还没起来时什么都不做
        return None


def _marker_guard(provider: Any) -> Optional['ImagePayloadGuard']:
    candidates = (
        getattr(provider, _GUARD_ATTR, None),
        getattr(getattr(provider, 'ask', None), _GUARD_ATTR, None),
    )
    for candidate in candidates:
        if isinstance(candidate, ImagePayloadGuard):
            return candidate
    return None


def _sum_usage(values: Sequence[Optional[int]]) -> int:
    total = -1
    for value in values:
        if value is None:
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            total = (total if total >= 0 else 0) + number
    return total


def _attempt_usage(chunks: Sequence[Any]) -> Optional[int]:
    """流式 provider 的 usage 是累增的，取最后一个非负值代表这一批。"""
    for chunk in reversed(chunks):
        try:
            number = int(getattr(chunk, 'usage', -1))
        except (TypeError, ValueError):
            continue
        if number >= 0:
            return number
    return None


@dataclass
class _StreamAttempt:
    chunks: list = field(default_factory=list)
    error: Optional[str] = None
    too_large: bool = False

    @property
    def has_output(self) -> bool:
        return any(
            (getattr(chunk, 'chunk', '') or '').strip() or getattr(chunk, 'resources', None)
            for chunk in self.chunks
        )


class ImagePayloadGuard:
    """provider 实例上的分批/重试包装器；一个实例只装一次。"""

    def __init__(self, provider: Any, budget: object = None) -> None:
        self.provider = provider
        self._budget_source = budget
        #: `_ask_stream` 成功套上后，失败块会变成异常，不再需要「无产出」猜测。
        self._stream_probed = False

    # ---------------------------------------------------------------- 安装
    @classmethod
    def ensure(cls, provider: Any = None, *, budget: object = None) -> Optional['ImagePayloadGuard']:
        """拿当前 provider（或传入的替身）上的 guard；没有就装一个。"""
        if provider is None:
            provider = _current_provider()
        if provider is None:
            return None
        existing = _marker_guard(provider)
        if existing is not None:
            if budget is not None:
                existing._budget_source = budget
            return existing
        guard = cls(provider, budget=budget)
        return guard if guard.install() else None

    def install(self) -> bool:
        """包 `ask`；能包 `_ask_stream` 时顺便把失败块翻成异常。"""
        current = _marker_guard(self.provider)
        if current is self:
            return True
        if current is not None:
            return False  # 同一 provider 已经有别的 guard，绝不叠第二层
        original_ask = getattr(self.provider, 'ask', None)
        if not callable(original_ask):
            logger.warning('[image] provider 没有可调用的 ask，跳过分批包装')
            return False

        @functools.wraps(original_ask)
        async def wrapped_ask(request: Any, *args: Any, stream: bool = False, **kwargs: Any):
            if stream:
                return self._stream_batches(request, original_ask, *args, **kwargs)
            return await self._ask_nonstream(request, original_ask, *args, **kwargs)

        try:
            wrapped_ask.__dict__[_GUARD_ATTR] = self
        except Exception:  # noqa: BLE001 - 只影响幂等标记
            pass

        try:
            self.provider.ask = wrapped_ask
        except Exception as error:  # noqa: BLE001 - __slots__ 之类，包不上就维持原样
            logger.warning(f'[image] provider.ask 套不上分批包装，保持原实现：{type(error).__name__}: {error}')
            return False

        original_stream = getattr(self.provider, '_ask_stream', None)
        if callable(original_stream):
            @functools.wraps(original_stream)
            async def wrapped_stream(*args: Any, **kwargs: Any):
                stream: Any = original_stream(*args, **kwargs)
                if inspect.isawaitable(stream):
                    stream = await stream
                try:
                    async for chunk in stream:
                        if getattr(chunk, 'succeed', True) is False:
                            text = getattr(chunk, 'chunk', '') or ''
                            if looks_like_payload_too_large(text):
                                logger.warning('[image] 上游流式回复 413（请求体过大），交给分批重试')
                                raise PayloadTooLarge(text)
                            if _BATCHING.get():
                                raise StreamBatchFailure(text)
                            # 普通聊天（没有图片分批）保持 MuiceBot 原来的安静处理：
                            # 失败块照常交给上游包装丢弃，不在这里改变错误语义。
                        yield chunk
                finally:
                    close = getattr(stream, 'aclose', None)
                    if close is not None:
                        try:
                            await close()
                        except Exception:  # noqa: BLE001 - 关闭失败不掩盖真正原因
                            pass

            try:
                self.provider._ask_stream = wrapped_stream
                self._stream_probed = True
            except Exception as error:  # noqa: BLE001 - 没有 _ask_stream 就用无产出启发式
                logger.debug(f'[image] provider._ask_stream 套不上 413 检测：{type(error).__name__}: {error}')

        try:
            setattr(self.provider, _GUARD_ATTR, self)
        except Exception:  # noqa: BLE001 - 标记落在 wrapped_ask 上也能被 ensure 找到
            pass
        logger.info('[image] 已启用图片分批与失败重试包装')
        return True

    # ---------------------------------------------------------------- 规划
    def _budget(self) -> int:
        return _resolve_budget(self._budget_source)

    def _plan(self, request: Any, resources: Sequence[Any]):
        budget = self._budget()
        base = il.estimate_base_bytes(
            prompt=getattr(request, 'prompt', '') or '',
            system=getattr(request, 'system', None),
            history=getattr(request, 'history', ()) or (),
            tools=getattr(request, 'tools', None),
        )
        sizes = [il.encoded_size(getattr(resource, 'path', '')) + il.DATA_URI_OVERHEAD for resource in resources]
        plan = il.plan_image_batches(sizes, budget, base)
        for index in plan.oversized:
            logger.warning(
                '[image] 第 %s 张图片本地估算 %s 字节，加请求基础 %s 字节超过上限 %s 字节，'
                '直接省略（不发请求）',
                index + 1, sizes[index], base, budget,
            )
        return plan

    # ---------------------------------------------------------------- 非流式
    async def _call_nonstream(
        self,
        request: Any,
        ask: Callable[..., Any],
        resources: Sequence[Any],
        indices: Sequence[int],
        args: tuple,
        kwargs: dict,
    ):
        batch = [resources[index] for index in indices]
        subrequest = _with_resources(request, batch)
        return await ask(subrequest, *args, stream=False, **kwargs)

    @staticmethod
    def _failed(response: Any) -> bool:
        return response is None or getattr(response, 'succeed', True) is False

    async def _ask_nonstream(
        self,
        request: Any,
        ask: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ):
        resources = list(getattr(request, 'resources', None) or [])
        if not resources:
            return await ask(request, *args, stream=False, **kwargs)

        plan = self._plan(request, resources)
        first_response = None
        if len(plan.batches) == 1 and not plan.oversized:
            first = plan.batches[0]
            first_response = await self._call_nonstream(request, ask, resources, first, args, kwargs)
            if not self._failed(first_response):
                return first_response  # 单批且成功：原样交回 provider 的结果

        failed = list(plan.oversized)
        successes = []
        for batch in plan.batches:
            response, batch_failed = await self._resolve_nonstream_batch(
                request, ask, resources, batch, args, kwargs,
                first_response=first_response if len(plan.batches) == 1 else None,
            )
            failed.extend(batch_failed)
            if response is not None:
                successes.append(response)

        if not successes:
            note = il.failed_images_note(failed) or _ALL_FAILED_NOTE
            return ModelCompletions(text=note, succeed=False)

        texts = [str(getattr(response, 'text', '') or '').strip() for response in successes]
        merged = '\n'.join(text for text in texts if text)
        note = il.failed_images_note(failed)
        if note:
            merged = f'{merged}\n{note}' if merged else note
        output_resources = []
        for response in successes:
            output_resources.extend(list(getattr(response, 'resources', None) or []))
        usage = _sum_usage([getattr(response, 'usage', -1) for response in successes])
        return ModelCompletions(
            text=merged,
            usage=usage,
            resources=output_resources,
            succeed=True,
        )

    async def _resolve_nonstream_batch(
        self,
        request: Any,
        ask: Callable[..., Any],
        resources: Sequence[Any],
        indices: Sequence[int],
        args: tuple,
        kwargs: dict,
        *,
        first_response: Any = None,
    ):
        response = first_response
        if response is None:
            response = await self._call_nonstream(request, ask, resources, indices, args, kwargs)
        if not self._failed(response):
            return response, []

        text = getattr(response, 'text', '') or ''
        if looks_like_payload_too_large(text):
            if len(indices) <= 1:
                logger.warning('[image] 单张图片仍被上游 413，按失败处理：第 %s 张', indices[0] + 1)
                return None, list(indices)
            keep_count = max(1, len(indices) // 2)
            kept = indices[:keep_count]
            dropped = indices[keep_count:]
            logger.warning(
                '[image] 上游 413，批次 [%s] 缩小为前 %s 张重试一次，后缀 [%s] 计入失败',
                '、'.join(str(index + 1) for index in indices),
                len(kept),
                '、'.join(str(index + 1) for index in dropped),
            )
            retry = await self._call_nonstream(request, ask, resources, kept, args, kwargs)
            if not self._failed(retry):
                return retry, list(dropped)
            if looks_like_payload_too_large(getattr(retry, 'text', '') or ''):
                logger.warning('[image] 缩小后的批次仍返回 413，整批按失败处理')
            return None, list(indices)

        logger.warning(
            '[image] 批次 [%s] 非 413 失败，按原批次重试一次：%s',
            '、'.join(str(index + 1) for index in indices),
            text[:160],
        )
        retry = await self._call_nonstream(request, ask, resources, indices, args, kwargs)
        if not self._failed(retry):
            return retry, []
        return None, list(indices)

    # ---------------------------------------------------------------- 流式
    async def _attempt_stream(
        self,
        request: Any,
        ask: Callable[..., Any],
        resources: Sequence[Any],
        indices: Sequence[int],
        args: tuple,
        kwargs: dict,
    ) -> _StreamAttempt:
        attempt = _StreamAttempt()
        response = None
        token = _BATCHING.set(True)
        try:
            batch = [resources[index] for index in indices]
            subrequest = _with_resources(request, batch)
            response = await ask(subrequest, *args, stream=True, **kwargs)
            if not hasattr(response, '__aiter__'):
                raise StreamBatchFailure('provider 对 stream=True 返回了非流式结果')
            async for chunk in response:
                if getattr(chunk, 'succeed', True) is False:
                    text = getattr(chunk, 'chunk', '') or ''
                    if looks_like_payload_too_large(text):
                        raise PayloadTooLarge(text)
                    raise StreamBatchFailure(text)
                attempt.chunks.append(chunk)
        except PayloadTooLarge as error:
            attempt.error = str(error)
            attempt.too_large = True
        except StreamBatchFailure as error:
            attempt.error = str(error)
        finally:
            if response is not None:
                close = getattr(response, 'aclose', None)
                if close is not None:
                    try:
                        await close()
                    except Exception:  # noqa: BLE001 - 收尾失败不掩盖真正原因
                        pass
            _BATCHING.reset(token)
        return attempt

    async def _stream_batches(
        self,
        request: Any,
        ask: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> AsyncGenerator[ModelStreamCompletions, None]:
        resources = list(getattr(request, 'resources', None) or [])
        if not resources:
            response = await ask(request, *args, stream=True, **kwargs)
            try:
                async for chunk in response:
                    yield chunk
            except StreamBatchFailure as error:
                # 没有图片可分批时也要把 provider 的失败块变成可见的失败结果，
                # 而不是让异常一路炸穿 MuiceBot 的流式收尾。
                yield ModelStreamCompletions(
                    chunk=str(error) or _ALL_FAILED_NOTE,
                    succeed=False,
                )
            return

        plan = self._plan(request, resources)
        failed = list(plan.oversized)
        total_usage = -1
        any_success = False
        yielded = False
        has_text = False
        ends_with_newline = True

        for batch in plan.batches:
            chunks, batch_failed, batch_usage = await self._resolve_stream_batch(
                request, ask, resources, batch, args, kwargs,
            )
            failed.extend(batch_failed)
            if chunks is None:
                continue
            any_success = True
            if batch_usage is not None and batch_usage >= 0:
                total_usage = (total_usage if total_usage >= 0 else 0) + batch_usage
            if chunks and total_usage >= 0:
                chunks[-1].usage = total_usage
            if chunks and has_text and not ends_with_newline:
                # 批次之间补一个单换行：_send_message 只在双换行处分段，
                # 单换行既能隔开两段正文，又不会把一次回复拆成多条 QQ 消息。
                first_text = getattr(chunks[0], 'chunk', '') or ''
                if not first_text.startswith('\n'):
                    chunks[0].chunk = '\n' + first_text
            for chunk in chunks:
                text = getattr(chunk, 'chunk', '') or ''
                if text:
                    has_text = True
                    ends_with_newline = text.endswith('\n')
                yielded = True
                yield chunk

        note = il.failed_images_note(failed)
        if note:
            if has_text and not ends_with_newline:
                note = '\n' + note
            yielded = True
            yield ModelStreamCompletions(
                chunk=note,
                usage=total_usage,
                succeed=any_success,
            )
        if not yielded:
            # 全部批次都成功但 provider 没吐任何块：也要给 Muice 一个元素，
            # 否则它会抛「至少包含一个元素」。
            yield ModelStreamCompletions(chunk='', usage=total_usage, succeed=any_success)

    async def _resolve_stream_batch(
        self,
        request: Any,
        ask: Callable[..., Any],
        resources: Sequence[Any],
        indices: Sequence[int],
        args: tuple,
        kwargs: dict,
    ):
        attempt = await self._attempt_stream(request, ask, resources, indices, args, kwargs)

        if attempt.error is None:
            if not attempt.has_output and not self._stream_probed:
                # provider 的失败块被 MuiceBot 的流式包装吞掉时会表现为空流；
                # 只有套不上 _ask_stream 检测时才用这个启发式，避免把正常空回复重试掉。
                retry = await self._attempt_stream(request, ask, resources, indices, args, kwargs)
                if retry.error is None and retry.has_output:
                    return retry.chunks, [], _attempt_usage(retry.chunks)
                if retry.error is not None and retry.has_output:
                    return retry.chunks, [], _attempt_usage(retry.chunks)
                return None, list(indices), None
            return attempt.chunks, [], _attempt_usage(attempt.chunks)

        # 失败前已经有正文：不重试，保留已经拿到的内容，避免重复输出。
        if attempt.has_output:
            return attempt.chunks, [], _attempt_usage(attempt.chunks)

        if attempt.too_large:
            if len(indices) <= 1:
                logger.warning('[image] 流式单张图片仍被上游 413，按失败处理：第 %s 张', indices[0] + 1)
                return None, list(indices), None
            keep_count = max(1, len(indices) // 2)
            kept = indices[:keep_count]
            dropped = indices[keep_count:]
            logger.warning(
                '[image] 流式上游 413，批次 [%s] 缩小为前 %s 张重试一次，后缀 [%s] 计入失败',
                '、'.join(str(index + 1) for index in indices),
                len(kept),
                '、'.join(str(index + 1) for index in dropped),
            )
            retry = await self._attempt_stream(request, ask, resources, kept, args, kwargs)
            if retry.error is None and (retry.has_output or self._stream_probed):
                return retry.chunks, list(dropped), _attempt_usage(retry.chunks)
            if retry.error is not None and retry.has_output:
                return retry.chunks, list(dropped), _attempt_usage(retry.chunks)
            if retry.too_large:
                logger.warning('[image] 缩小后的流式批次仍返回 413，整批按失败处理')
            return None, list(indices), None

        logger.warning(
            '[image] 流式批次 [%s] 非 413 失败，按原批次重试一次：%s',
            '、'.join(str(index + 1) for index in indices),
            (attempt.error or '')[:160],
        )
        retry = await self._attempt_stream(request, ask, resources, indices, args, kwargs)
        if retry.error is None and (retry.has_output or self._stream_probed):
            return retry.chunks, [], _attempt_usage(retry.chunks)
        if retry.error is not None and retry.has_output:
            return retry.chunks, [], _attempt_usage(retry.chunks)
        return None, list(indices), None


def install(provider: Any = None, *, budget: object = None) -> Optional[ImagePayloadGuard]:
    """模块级安装入口；等价于 `ImagePayloadGuard.ensure(provider, budget=...)`。"""
    return ImagePayloadGuard.ensure(provider, budget=budget)


def ensure(provider: Any = None, *, budget: object = None) -> Optional[ImagePayloadGuard]:
    """模块级 ensure 入口，方便 hook 与测试直接调用。"""
    return ImagePayloadGuard.ensure(provider, budget=budget)
