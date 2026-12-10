"""图片预算接线：预算拒绝时本轮资源被裁掉并留下可见说明。"""
import asyncio
import sys
from pathlib import Path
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


def test_budget_denial_removes_images_and_explains(tmp_path):
    for index in range(2):
        Image.new('RGB', (64, 64), 'white').save(tmp_path / f'{index}.png')
    resources = [Resource('image', path=str(tmp_path / f'{index}.png')) for index in range(2)]
    message = Message(message='看看', userid='1', groupid='2', resources=resources)
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': False, 'granted': 0, 'denied': 2,
                      'status': {'used': 100, 'limit': 100}},
    ):
        asyncio.run(guard.prepare(message))
    assert message.resources == []
    assert '今日图片预算已用完' in message.message


def test_budget_partial_grant_keeps_first_images(tmp_path):
    for index in range(2):
        Image.new('RGB', (64, 64), 'white').save(tmp_path / f'{index}.png')
    resources = [Resource('image', path=str(tmp_path / f'{index}.png')) for index in range(2)]
    message = Message(message='看看', userid='1', groupid='2', resources=resources)
    with patch.object(
        guard.mb, 'consume',
        return_value={'allowed': True, 'granted': 1, 'denied': 1,
                      'status': {'used': 99, 'limit': 100}},
    ):
        asyncio.run(guard.prepare(message))
    assert len(message.resources) == 1
    assert '仅剩 1 张' in message.message


def test_budget_write_failure_drops_images_without_aborting_chat(tmp_path):
    Image.new('RGB', (64, 64), 'white').save(tmp_path / 'one.png')
    message = Message(message='看看', userid='1', groupid='2',
                      resources=[Resource('image', path=str(tmp_path / 'one.png'))])
    with patch.object(guard.mb, 'consume', side_effect=OSError('disk full')):
        asyncio.run(guard.prepare(message))
    assert message.resources == []
    assert '预算状态不可用' in message.message
