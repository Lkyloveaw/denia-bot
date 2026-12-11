"""图片预算接线：预算拒绝或压缩失败时本轮资源被裁掉并留下可见说明。"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot

ensure_nonebot()
import plugins.image_guard as guard  # noqa: E402
from image_logic import EMPTY_IMAGE_HINT  # noqa: E402
from muicebot.models import Message, Resource  # noqa: E402


def make_message(tmp_path, count=2, text='看看'):
    for index in range(count):
        Image.new('RGB', (64, 64), 'white').save(tmp_path / f'{index}.png')
    resources = [Resource('image', path=str(tmp_path / f'{index}.png')) for index in range(count)]
    return Message(message=text, userid='1', groupid='2', resources=resources)


def test_budget_denial_removes_images_and_explains(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': False, 'granted': 0, 'denied': 2,
                      'status': {'used': 100, 'limit': 100}},
    ):
        asyncio.run(guard.prepare(message))
    assert message.resources == []
    assert '今日图片预算已用完' in message.message
    assert EMPTY_IMAGE_HINT not in message.message


def test_budget_partial_grant_keeps_first_images(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 1, 'denied': 1,
                      'status': {'used': 99, 'limit': 100}},
    ):
        asyncio.run(guard.prepare(message))
    assert len(message.resources) == 1
    # 保留的是第一张「压缩成功」的图，路径已经指向压好的 JPEG。
    assert message.resources[0].path == str(tmp_path / '0-vision.jpeg')
    assert '仅剩 1 张' in message.message


def test_budget_write_failure_drops_images_without_aborting_chat(tmp_path):
    message = make_message(tmp_path, 1)
    with patch.object(guard.mb, 'consume', side_effect=OSError('disk full')):
        asyncio.run(guard.prepare(message))
    assert message.resources == []
    assert '预算状态不可用' in message.message


def test_consume_charges_only_successfully_normalized_images(tmp_path):
    message = make_message(tmp_path, 2)
    # 第一张坏掉：既不能留在资源里，也不能占预算。
    message.resources[0].path = str(tmp_path / 'bad.png')
    good_path = str(tmp_path / '0-vision.jpeg')

    def fake_normalize(path, max_side=0):
        if Path(path).name == 'bad.png':
            return None
        return good_path

    with patch.object(guard.il, 'normalize_image', side_effect=fake_normalize), patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 1, 'denied': 0,
                      'status': {'used': 3, 'limit': 100}},
    ) as consume:
        asyncio.run(guard.prepare(message))

    consume.assert_called_once()
    assert consume.call_args.args == (1,)
    assert consume.call_args.kwargs['limit'] == guard.daily_limit_value()
    assert len(message.resources) == 1
    assert message.resources[0].path == good_path
    assert all(Path(resource.path).name != 'bad.png' for resource in message.resources)
    assert '有 1 张图片无法处理' in message.message


def test_all_normalizations_fail_skips_consume_and_explains(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(guard.il, 'normalize_image', return_value=None), patch.object(
        guard.mb, 'consume',
    ) as consume:
        asyncio.run(guard.prepare(message))

    consume.assert_not_called()
    assert message.resources == []
    assert '有 2 张图片无法处理' in message.message
    assert '看看' in message.message


def test_consume_receives_conversation_scope_and_session_limit(tmp_path):
    message = make_message(tmp_path, 1)
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 1, 'denied': 0,
                      'status': {'used': 1, 'limit': 100, 'full': False}},
    ) as consume:
        asyncio.run(guard.prepare(message))

    assert consume.call_args.kwargs['scope'] == 'group:2'
    assert consume.call_args.kwargs['session_limit'] == guard.session_limit_value()


def test_private_scope_uses_userid_not_groupid(tmp_path):
    message = make_message(tmp_path, 1)
    message.groupid = '-1'
    message.userid = '42'
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 1, 'denied': 0,
                      'status': {'used': 1, 'limit': 100, 'full': False}},
    ) as consume:
        asyncio.run(guard.prepare(message))

    assert consume.call_args.kwargs['scope'] == 'private:42'


def test_scope_falls_back_to_unknown():
    assert guard.conversation_scope(Message()) == 'unknown'


def test_session_budget_denial_explains_conversation_cap(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(
        guard.mb, 'consume',
        return_value={
            'allowed': False, 'granted': 0, 'denied': 2,
            'status': {'used': 5, 'limit': 100, 'full': False,
                       'scope': 'group:2', 'scope_used': 20, 'scope_limit': 20,
                       'scope_remaining': 0, 'scope_full': True,
                       'scope_unavailable': False},
        },
    ):
        asyncio.run(guard.prepare(message))

    assert message.resources == []
    assert '本会话图片预算已用完' in message.message
    assert '今日图片预算已用完' not in message.message


def test_partial_session_grant_names_conversation_budget(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(
        guard.mb, 'consume',
        return_value={
            'allowed': True, 'granted': 1, 'denied': 1,
            'status': {'used': 1, 'limit': 100, 'full': False,
                       'scope': 'group:2', 'scope_used': 20, 'scope_limit': 20,
                       'scope_remaining': 0, 'scope_full': True,
                       'scope_unavailable': False},
        },
    ):
        asyncio.run(guard.prepare(message))

    assert len(message.resources) == 1
    assert '本会话图片预算仅剩 1 张' in message.message


def test_global_note_wins_when_both_caps_are_full(tmp_path):
    message = make_message(tmp_path, 1)
    with patch.object(
        guard.mb, 'consume',
        return_value={
            'allowed': False, 'granted': 0, 'denied': 1,
            'status': {'used': 100, 'limit': 100, 'full': True,
                       'scope': 'group:2', 'scope_used': 20, 'scope_limit': 20,
                       'scope_remaining': 0, 'scope_full': True,
                       'scope_unavailable': False},
        },
    ):
        asyncio.run(guard.prepare(message))

    assert message.resources == []
    assert '今日图片预算已用完' in message.message
    assert '本会话' not in message.message


def test_low_disk_space_drops_images_before_normalizing(tmp_path):
    message = make_message(tmp_path, 2)
    with patch.object(guard, '_free_space_root', return_value=tmp_path), patch.object(
        guard.shutil, 'disk_usage', return_value=SimpleNamespace(free=0),
    ), patch.object(guard.il, 'normalize_image') as normalize, patch.object(
        guard.mb, 'consume',
    ) as consume:
        asyncio.run(guard.prepare(message))

    normalize.assert_not_called()
    consume.assert_not_called()
    assert message.resources == []
    assert '图片缓存空间不足' in message.message


def test_payload_cap_keeps_order_and_drops_tail(tmp_path):
    message = make_message(tmp_path, 3)
    with patch.object(guard, 'max_payload_value', return_value=8), patch.object(
        guard, '_encoded_size', side_effect=[4, 4, 4],
    ), patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 2, 'denied': 0,
                      'status': {'used': 2, 'limit': 100, 'full': False}},
    ) as consume:
        asyncio.run(guard.prepare(message))

    kept = [Path(resource.path).name for resource in message.resources]
    assert kept == ['0-vision.jpeg', '1-vision.jpeg']
    assert '已省略末尾 1 张' in message.message
    assert consume.call_args.args == (2,)


def test_payload_cap_can_drop_everything_without_charging_budget(tmp_path):
    message = make_message(tmp_path, 1)
    with patch.object(guard, 'max_payload_value', return_value=3), patch.object(
        guard, '_encoded_size', return_value=10,
    ), patch.object(guard.mb, 'consume') as consume:
        asyncio.run(guard.prepare(message))

    assert message.resources == []
    assert '已省略末尾 1 张' in message.message
    consume.assert_not_called()
