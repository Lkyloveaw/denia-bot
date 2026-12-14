"""图片分批/重试包装的接线测试：每条已批准的图都要有处理结果。

    cd nonebot
    python -m pytest tests/test_image_payload_guard.py

覆盖：
- 5 张图按 2/2/1 保序分批；
- 413 批次缩半重试，丢掉的尾图只提示一次；
- 连续 413、单图 413、本地超限、非 413 失败重试；
- 流式先缓存再按批输出，失败批次重试不重复正文；
- 全部失败也产出一个最终失败块；
- 包装幂等，且不会碰媒体预算。
"""

from __future__ import annotations

import asyncio
import inspect
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot

ensure_nonebot()
import image_payload_guard as ipg  # noqa: E402
import media_budget as mb  # noqa: E402
import plugins.image_guard as image_guard  # noqa: E402
from muicebot.llm import ModelCompletions, ModelRequest, ModelStreamCompletions  # noqa: E402
from muicebot.muice import Muice  # noqa: E402


def make_request(count=1):
    resources = [
        SimpleNamespace(type='image', path=f'img-{index}.jpeg')
        for index in range(count)
    ]
    return ModelRequest(prompt='看看', resources=resources)


def stream_of(*chunks):
    async def generator():
        for chunk in chunks:
            yield chunk

    return generator()


class FakeProvider:
    """按脚本返回非流式结果或异步流；脚本项可以是异常。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def ask(self, request, *, stream=False):
        self.calls.append(request)
        item = self.script.pop(0)
        if callable(item) and not inspect.isasyncgen(item):
            item = item(request)
        if isinstance(item, BaseException):
            raise item
        return item


class WrappedStreamProvider(FakeProvider):
    """模拟真实 provider：`ask(stream=True)` 返回 `self._ask_stream(...)`。"""

    def __init__(self, stream_script):
        super().__init__([])
        self.stream_script = list(stream_script)

    async def ask(self, request, *, stream=False):
        self.calls.append(request)
        if stream:
            return self._ask_stream(request)
        return ModelCompletions(text='非流式')

    async def _ask_stream(self, request):
        for chunk in self.stream_script.pop(0):
            yield chunk


@contextmanager
def planned(base=10, sizes=(40,)):
    """固定基础体积与每张图的编码体积，避免测试依赖真实图片大小。"""
    with patch.object(ipg.il, 'estimate_base_bytes', return_value=base), patch.object(
        ipg.il, 'encoded_size', side_effect=list(sizes),
    ), patch.object(ipg.il, 'DATA_URI_OVERHEAD', 0):
        yield


async def collect_stream(provider, request):
    stream = await provider.ask(request, stream=True)
    return [chunk async for chunk in stream]


def call_paths(provider):
    return [[resource.path for resource in request.resources] for request in provider.calls]


def test_ensure_is_idempotent_and_preserves_metadata():
    provider = FakeProvider([])
    first = ipg.ImagePayloadGuard.ensure(provider, budget=100)
    second = ipg.ensure(provider)

    assert first is second
    assert getattr(provider, '_image_payload_guard') is first
    assert provider.ask.__name__ == 'ask'
    assert provider.ask.__module__ == FakeProvider.ask.__module__
    assert provider.ask.__doc__ == FakeProvider.ask.__doc__


def test_strip_hook_installs_guard_on_current_fake_model(monkeypatch):
    provider = FakeProvider([])
    monkeypatch.setattr(Muice, '_instance', SimpleNamespace(model=provider), raising=False)
    request = ModelRequest(
        '看看',
        resources=[SimpleNamespace(type='image', path='img-0.jpeg')],
    )

    asyncio.run(image_guard.strip_history_media(request))

    assert getattr(provider, '_image_payload_guard', None) is not None
    assert getattr(provider.ask, '_image_payload_guard', None) is getattr(provider, '_image_payload_guard')


def test_payload_too_large_detection_covers_status_and_wording():
    assert ipg.looks_like_payload_too_large('API 状态异常: 413(Request Entity Too Large)')
    assert ipg.looks_like_payload_too_large('413 Request Entity Too Large')
    assert ipg.looks_like_payload_too_large('Request payload too large')
    assert not ipg.looks_like_payload_too_large('API 连接错误')


# ---------------------------------------------------------------- 非流式


def test_nonstream_413_shrinks_retries_and_merges_one_note():
    provider = FakeProvider([
        ModelCompletions(text='A', usage=3),
        ModelCompletions(text='API 状态异常: 413(Request Entity Too Large)', succeed=False),
        ModelCompletions(text='B', usage=2),
        ModelCompletions(text='C', usage=1),
    ])
    request = make_request(5)

    with planned(sizes=(40,) * 5):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert call_paths(provider) == [
        ['img-0.jpeg', 'img-1.jpeg'],
        ['img-2.jpeg', 'img-3.jpeg'],
        ['img-2.jpeg'],
        ['img-4.jpeg'],
    ]
    assert result.succeed is True
    assert result.text == 'A\nB\nC\n（第 4 张图片未能发送，已省略）'
    assert result.text.count('（第') == 1
    assert '413' not in result.text
    assert result.usage == 6


def test_nonstream_consecutive_413_marks_whole_batch_but_keeps_successes():
    provider = FakeProvider([
        ModelCompletions(text='A', usage=2),
        ModelCompletions(text='API 状态异常: 413', succeed=False),
        ModelCompletions(text='API 状态异常: 413', succeed=False),
    ])
    request = make_request(4)

    with planned(sizes=(40,) * 4):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert len(provider.calls) == 3
    assert result.succeed is True
    assert result.text == 'A\n（第 3、4 张图片未能发送，已省略）'
    assert result.usage == 2


def test_nonstream_single_image_413_is_marked_after_one_attempt():
    provider = FakeProvider([
        ModelCompletions(text='API 状态异常: 413', succeed=False),
    ])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert len(provider.calls) == 1
    assert result.succeed is False
    assert '第 1 张' in result.text


def test_nonstream_locally_oversized_image_never_calls_provider():
    provider = FakeProvider([])
    request = make_request(1)

    with planned(base=100, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert provider.calls == []
    assert result.succeed is False
    assert '第 1 张' in result.text


def test_nonstream_non_413_failure_retries_once_then_marks():
    provider = FakeProvider([
        ModelCompletions(text='API 连接错误', succeed=False),
        ModelCompletions(text='API 连接错误（重试）', succeed=False),
    ])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert len(provider.calls) == 2
    assert result.succeed is False
    assert '第 1 张' in result.text


def test_nonstream_non_413_failure_then_success_is_kept():
    provider = FakeProvider([
        ModelCompletions(text='API 连接错误', succeed=False),
        ModelCompletions(text='好了', usage=4),
    ])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert len(provider.calls) == 2
    assert result.succeed is True
    assert result.text == '好了'
    assert result.usage == 4


def test_nonstream_single_successful_batch_is_delegated_unchanged():
    answer = ModelCompletions(text='嗯', usage=5)
    provider = FakeProvider([answer])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    assert len(provider.calls) == 1
    assert result is answer


def test_guard_never_consumes_media_budget():
    provider = FakeProvider([
        ModelCompletions(text='A', usage=1),
        ModelCompletions(text='B', usage=1),
    ])
    request = make_request(3)

    with patch.object(mb, 'consume') as consume, planned(sizes=(40, 40, 40)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        result = asyncio.run(provider.ask(request))

    consume.assert_not_called()
    assert result.succeed is True
    assert result.text == 'A\nB'


# ---------------------------------------------------------------- 流式


def test_stream_413_batch_is_retried_without_duplicate_text():
    provider = FakeProvider([
        stream_of(
            ModelStreamCompletions(chunk='A1', usage=1),
            ModelStreamCompletions(chunk='A2', usage=3),
        ),
        stream_of(ModelStreamCompletions(chunk='API 状态异常: 413', succeed=False)),
        stream_of(ModelStreamCompletions(chunk='B', usage=2)),
        stream_of(ModelStreamCompletions(chunk='C', usage=1)),
    ])
    request = make_request(5)

    with planned(sizes=(40,) * 5):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        chunks = asyncio.run(collect_stream(provider, request))

    assert [chunk.chunk for chunk in chunks] == [
        'A1', 'A2', '\nB', '\nC', '\n（第 4 张图片未能发送，已省略）',
    ]
    assert ''.join(chunk.chunk for chunk in chunks) == 'A1A2\nB\nC\n（第 4 张图片未能发送，已省略）'
    assert [chunk.chunk for chunk in chunks].count('A1') == 1
    assert chunks[-1].succeed is True
    assert chunks[-1].usage == 6
    assert call_paths(provider) == [
        ['img-0.jpeg', 'img-1.jpeg'],
        ['img-2.jpeg', 'img-3.jpeg'],
        ['img-2.jpeg'],
        ['img-4.jpeg'],
    ]


def test_stream_all_fail_still_yields_one_final_failed_chunk():
    provider = FakeProvider([
        stream_of(ModelStreamCompletions(chunk='413 Request Entity Too Large', succeed=False)),
    ])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        chunks = asyncio.run(collect_stream(provider, request))

    assert len(chunks) == 1
    assert chunks[0].succeed is False
    assert '第 1 张' in chunks[0].chunk


def test_stream_partial_failure_yields_success_plus_one_note():
    provider = FakeProvider([
        stream_of(ModelStreamCompletions(chunk='A', usage=2)),
        stream_of(ModelStreamCompletions(chunk='413', succeed=False)),
    ])
    request = make_request(3)

    with planned(sizes=(40, 40, 40)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        chunks = asyncio.run(collect_stream(provider, request))

    assert [chunk.chunk for chunk in chunks] == ['A', '\n（第 3 张图片未能发送，已省略）']
    assert ''.join(chunk.chunk for chunk in chunks) == 'A\n（第 3 张图片未能发送，已省略）'
    assert chunks[-1].succeed is True
    assert chunks[-1].usage == 2


def test_stream_non_413_failure_retries_once():
    provider = FakeProvider([
        stream_of(ModelStreamCompletions(chunk='API 连接错误', succeed=False)),
        stream_of(ModelStreamCompletions(chunk='B', usage=4)),
    ])
    request = make_request(1)

    with planned(base=10, sizes=(40,)):
        ipg.ImagePayloadGuard.ensure(provider, budget=100)
        chunks = asyncio.run(collect_stream(provider, request))

    assert [chunk.chunk for chunk in chunks] == ['B']
    assert chunks[-1].succeed is True
    assert chunks[-1].usage == 4
    assert len(provider.calls) == 2


def test_ask_stream_wrapper_raises_payload_too_large():
    provider = WrappedStreamProvider([
        [ModelStreamCompletions(chunk='API 状态异常: 413(Payload Too Large)', succeed=False)],
    ])
    ipg.ImagePayloadGuard.ensure(provider, budget=100)

    async def consume_directly():
        try:
            async for _ in provider._ask_stream(None):
                pass
        except ipg.PayloadTooLarge:
            return True
        return False

    assert asyncio.run(consume_directly()) is True
