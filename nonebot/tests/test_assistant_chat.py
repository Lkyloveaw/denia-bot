"""Chat command surface for the assistant plugin; no live QQ connection."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot

ensure_nonebot(superusers={'1000'})

from nonebot.adapters.onebot.v11 import (  # noqa: E402
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)

import gate_logic as gl  # noqa: E402
from assistant.service import AssistantService  # noqa: E402
from plugins import assistant as plugin  # noqa: E402


def event(text, *, user=2000, role='member', private=False):
    message = Message([MessageSegment.text(text)])
    args = dict(
        time=1800000000,
        self_id=100,
        post_type='message',
        user_id=user,
        message_id=1,
        message=message,
        raw_message=str(message),
        font=0,
        sender={'nickname': '测试', 'role': role},
        to_me=False,
    )
    if private:
        return PrivateMessageEvent(message_type='private', sub_type='friend', **args)
    return GroupMessageEvent(
        message_type='group', sub_type='normal', group_id=555, **args
    )


@pytest.fixture
def service(tmp_path, monkeypatch):
    instance = AssistantService(tmp_path / 'assistant.sqlite3')
    monkeypatch.setattr(plugin, 'SERVICE', instance)
    return instance


def run(text, **kwargs):
    return asyncio.run(plugin.handle(None, event(text, **kwargs)))


def test_parse_only_accepts_fixed_commands():
    assert plugin.parse('.助手 状态') == '状态'
    assert plugin.parse('助手 状态') == '状态'
    assert plugin.parse('.助手 公共状态') == '公共状态'
    assert plugin.parse('助手 公共状态') == '公共状态'
    assert plugin.parse('/助手 运行状态') == '运行状态'
    assert plugin.parse(' .助手 帮助 ') == '帮助'
    assert plugin.parse('助手') == '帮助'
    for text in (
        '助手 状态 extra',
        '助手 公共状态 extra',
        '助手 运行状态 --all',
        '助手 执行 shell',
        '助手 status',
        '助手工 状态',
        '.助手 状态\n更多',
    ):
        assert plugin.parse(text) is None
    assert plugin.parse(None) is None


def test_guest_can_read_status_in_group_and_private(service):
    text = run('.助手 状态')
    assert '助手队列' in text
    assert '排队 0' in text
    assert '当前没有执行中的任务' in text
    assert not Path(service.path).exists()  # read-only status creates no database

    private = run('助手 状态', private=True)
    assert '助手队列' in private
    assert not Path(service.path).exists()


def test_guest_can_read_public_status_with_safe_fields(service, monkeypatch):
    calls = []

    def fake_execute(name, args, *, actor='guest', confirmed=False):
        calls.append((name, args, actor))
        return {
            'connected': True,
            'uptime': 3725,
            'version': 'V9.9.9',
            'queue': {
                'queued': 1,
                'running': 0,
                'done': 2,
                'failed': 0,
                'cancelled': 0,
            },
            'pid': 4242,
            'process': ['secret-process'],
            'disks': ['/secret/path'],
        }

    monkeypatch.setattr(plugin.tools, 'execute', fake_execute)
    text = run('.助手 公共状态')
    assert '公共状态' in text
    assert 'Bot：已连接' in text
    assert '运行时长：1 小时 2 分' in text
    assert '版本：V9.9.9' in text
    assert '排队 1' in text
    assert '已完成 2' in text
    assert '4242' not in text
    assert 'secret' not in text
    assert calls == [('public_status', {}, 'guest')]
    assert not Path(service.path).exists()  # direct execution does not queue a task

    private_text = run('助手 公共状态', private=True)
    assert '公共状态' in private_text
    assert calls[-1] == ('public_status', {}, 'guest')


def test_public_status_uses_event_role_and_degrades(monkeypatch):
    seen = []

    def fake_execute(name, args, *, actor='guest', confirmed=False):
        seen.append(actor)
        if actor == 'admin':
            return {
                'connected': False,
                'uptime': None,
                'version': '',
                'queue': None,
            }
        raise OSError('health down')

    monkeypatch.setattr(plugin.tools, 'execute', fake_execute)
    degraded = run('.助手 公共状态', user=3000, role='owner')
    assert degraded == '公共状态暂时不可用，请稍后再试。'
    assert seen == ['owner']

    text = run('.助手 公共状态', user=2000, role='admin')
    assert 'Bot：未连接' in text
    assert '运行时长：未知' in text
    assert '版本：未知' in text
    assert '助手队列：未知' in text
    assert seen == ['owner', 'admin']


def test_guest_cannot_submit_host_status(service):
    text = run('.助手 运行状态')
    assert '管理员' in text
    assert service.list_tasks() == []
    private = run('.助手 运行状态', private=True)
    assert '管理员' in private
    assert service.list_tasks() == []


def test_admin_owner_and_superuser_can_submit_host_status(service):
    admin_text = run('.助手 运行状态', user=2000, role='admin')
    assert admin_text.startswith('已提交运行状态任务：')
    owner_text = run('助手 运行状态', user=3000, role='owner')
    assert owner_text.startswith('已提交运行状态任务：')
    superuser_text = run('.助手 运行状态', user=1000, role='member')
    assert superuser_text.startswith('已提交运行状态任务：')

    tasks = service.list_tasks()
    assert len(tasks) == 3
    assert {task['tool'] for task in tasks} == {'status'}
    assert {task['actor'] for task in tasks} == {'admin', 'owner', 'superuser'}


def test_help_lists_commands_and_registers_rows(service):
    text = run('.助手 帮助')
    assert '.助手 状态' in text
    assert '.助手 公共状态' in text
    assert '.助手 运行状态' in text
    assert '.助手 帮助' in text
    rows = dict(gl.all_help_rows())
    assert '助手 状态' in rows
    assert '助手 公共状态' in rows
    assert '管理员' in rows['助手 运行状态']


def test_arbitrary_tools_and_arguments_are_ignored(service):
    for message in (
        '助手 运行状态 --all',
        '助手 执行 shell',
        '助手 取消 1',
        '助手 status',
    ):
        assert asyncio.run(plugin.handle(None, event(message, role='owner'))) is None
    assert service.list_tasks() == []


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_group_msg(self, group_id, message):
        self.sent.append(('group', group_id, message))

    async def send_private_msg(self, user_id, message):
        self.sent.append(('private', user_id, message))


def test_replies_go_to_the_originating_chat(service):
    group_bot = FakeBot()
    asyncio.run(plugin.handle(group_bot, event('.助手 帮助')))
    assert group_bot.sent[0][0] == 'group'
    assert group_bot.sent[0][1] == 555

    private_bot = FakeBot()
    asyncio.run(plugin.handle(private_bot, event('.助手 帮助', private=True)))
    assert private_bot.sent[0][0] == 'private'
    assert private_bot.sent[0][1] == 2000
