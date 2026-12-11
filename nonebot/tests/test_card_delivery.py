"""卡片投递顺序契约：多页合并成一条消息时，页序必须原样保留。"""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import card_delivery


def payload(order):
    return b'\x89PNG\r\n\x1a\n' + bytes([order])


def encoded(order):
    return 'base64://' + base64.b64encode(payload(order)).decode()


def test_single_page_returns_one_segment():
    segment = card_delivery.image_message([payload(1)])

    assert segment.type == 'image'
    assert segment.data['file'] == encoded(1)


def test_multi_page_keeps_render_order():
    pages = [payload(index) for index in (1, 2, 3)]

    message = card_delivery.image_message(pages)

    assert [segment.type for segment in message] == ['image', 'image', 'image']
    assert [segment.data['file'] for segment in message] == [encoded(1), encoded(2), encoded(3)]


def test_empty_pages_raises():
    try:
        card_delivery.image_message([])
    except ValueError as error:
        assert 'empty rendered card' in str(error)
    else:
        raise AssertionError('空页必须报错，不能发空消息')
