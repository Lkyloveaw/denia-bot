"""聊天提醒：时间解析、会话隔离，以及用假 Bot 驱动的单次调度。"""
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot
ensure_nonebot()

from plugins import reminders as plugin  # noqa: E402
from reminder_service import ReminderService  # noqa: E402

TZ = ZoneInfo('Asia/Shanghai')


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


NOW = at(2026, 12, 15, 12, 0)


@pytest.fixture
def service(tmp_path):
    return ReminderService(tmp_path / 'reminders.sqlite3')


@pytest.fixture(autouse=True)
def no_real_scheduler(monkeypatch):
    monkeypatch.setenv('QQBOT_DISABLE_REMINDER_SCHEDULER', '1')
    yield
    plugin._task = None


class FakeBot:
    def __init__(self, failures=0):
        self.calls = []
        self.failures = failures

    async def send_private_msg(self, **kwargs):
        self.calls.append(('private', kwargs))
        if self.failures:
            self.failures -= 1
            raise RuntimeError('协议端发送失败')

    async def send_group_msg(self, **kwargs):
        self.calls.append(('group', kwargs))
        if self.failures:
            self.failures -= 1
            raise RuntimeError('协议端发送失败')


def test_parse_relative_and_clock_times():
    assert plugin.parse_add('+30分钟 喝水', now=NOW) == (NOW + 1800, '喝水')
    assert plugin.parse_add('+2小时 开会', now=NOW) == (NOW + 7200, '开会')
    assert plugin.parse_add('+1天 交作业', now=NOW) == (NOW + 86400, '交作业')
    assert plugin.parse_add('18:30 开会', now=NOW) == (at(2026, 12, 15, 18, 30), '开会')
    later = at(2026, 12, 15, 19, 0)
    assert plugin.parse_add('18:30 开会', now=later) == (at(2026, 12, 16, 18, 30), '开会')


def test_parse_absolute_and_iso_times():
    assert plugin.parse_add('2026-12-20 18:30 交作业', now=NOW) == (
        at(2026, 12, 20, 18, 30), '交作业')
    assert plugin.parse_add('2026-12-20T18:30:00+08:00 交作业', now=NOW) == (
        at(2026, 12, 20, 18, 30), '交作业')
    assert plugin.parse_add('2026-12-20T10:30:00Z 交作业', now=NOW) == (
        at(2026, 12, 20, 18, 30), '交作业')


@pytest.mark.parametrize('text', [
    '+0分钟 喝水',
    '+999999天 喝水',
    '99:99 喝水',
    '2020-01-01 10:00 过去',
    'rm -rf /',
    '2026-12-20 18:30',
    '',
])
def test_parse_rejects_invalid_or_past_times(text):
    with pytest.raises(plugin.ReminderError):
        plugin.parse_add(text, now=NOW)


def test_parse_command_is_fixed_vocabulary():
    assert plugin.parse_command('添加 +10分钟 喝水') == ('add', '+10分钟 喝水')
    assert plugin.parse_command('列表') == ('list', '')
    assert plugin.parse_command('取消 3') == ('cancel', '3')
    assert plugin.parse_command('帮助') == ('help', '')
    assert plugin.parse_command('执行 rm -rf /') == ('unknown', 'rm -rf /')
    assert plugin.parse_command('') == ('help', '')


def test_scope_is_current_session_only():
    private = SimpleNamespace(get_user_id=lambda: '10001')
    group = SimpleNamespace(group_id='20001', get_user_id=lambda: '10001')
    assert plugin.scope_for_event(private) == 'private:10001'
    assert plugin.scope_for_event(group) == 'group:20001'


def test_command_reply_enforces_owner_and_scope(service):
    reply = plugin.command_reply(
        '添加 +10分钟 喝水', owner_id='10001', scope='private:10001',
        service=service, now=NOW)
    assert '#1' in reply and '喝水' in reply
    row = service.get(1)
    assert row['owner_id'] == '10001'
    assert row['scope'] == 'private:10001'

    assert '还没有提醒' in plugin.command_reply(
        '列表', owner_id='10002', scope='private:10001', service=service)
    assert '还没有提醒' in plugin.command_reply(
        '列表', owner_id='10001', scope='group:20001', service=service)
    assert '喝水' in plugin.command_reply(
        '列表', owner_id='10001', scope='private:10001', service=service)

    denied = plugin.command_reply(
        '取消 1', owner_id='10002', scope='private:10001', service=service)
    assert '不属于当前会话' in denied
    assert service.get(1)['status'] == 'pending'

    cancelled = plugin.command_reply(
        '取消 1', owner_id='10001', scope='private:10001', service=service)
    assert '已取消' in cancelled
    assert service.get(1)['status'] == 'cancelled'


def test_help_and_unknown_are_consumed(service):
    assert '.提醒 添加' in plugin.command_reply(
        '帮助', owner_id='10001', scope='private:10001', service=service)
    unknown = plugin.command_reply(
        '执行 rm -rf /', owner_id='10001', scope='private:10001', service=service)
    assert '无法识别' in unknown
    assert '.提醒 帮助' in unknown


def test_run_once_delivers_private_and_group_then_marks_done(service):
    due = NOW + 60
    private = service.create(
        owner_id='10001', scope='private:10001', text='喝水',
        due_at=due, now=NOW)
    group = service.create(
        owner_id='10002', scope='group:20001', text='开会',
        due_at=due, now=NOW)
    bot = FakeBot()
    results = asyncio.run(plugin.run_once(bot, now=due, service=service))
    assert {item['status'] for item in results} == {'done'}
    assert {item['id'] for item in results} == {private['id'], group['id']}
    assert len(bot.calls) == 2
    private_call = next(call for kind, call in bot.calls if kind == 'private')
    group_call = next(call for kind, call in bot.calls if kind == 'group')
    assert private_call['user_id'] == 10001
    assert '喝水' in str(private_call['message'])
    assert group_call['group_id'] == 20001
    assert '开会' in str(group_call['message'])
    assert '[CQ:at,qq=10002]' in str(group_call['message'])
    assert service.get(private['id'])['status'] == 'done'
    assert service.get(group['id'])['status'] == 'done'
    assert asyncio.run(plugin.run_once(bot, now=due, service=service)) == []
    assert len(bot.calls) == 2


def test_run_once_defers_quiet_reminders(service):
    due = at(2026, 12, 15, 23, 0)
    row = service.create(
        owner_id='10001', scope='private:10001', text='喝水',
        due_at=due, timezone='Asia/Shanghai',
        quiet_start='22:00', quiet_end='08:00', now=at(2026, 12, 15, 21, 0))
    bot = FakeBot()
    assert asyncio.run(plugin.run_once(bot, now=due, service=service)) == []
    pending = service.get(row['id'])
    assert pending['status'] == 'pending'
    assert pending['due_at'] == at(2026, 12, 16, 8, 0)
    results = asyncio.run(plugin.run_once(bot, now=pending['due_at'], service=service))
    assert results[0]['status'] == 'done'
    assert len(bot.calls) == 1


def test_run_once_caps_delivery_failures(service):
    due = NOW + 60
    row = service.create(
        owner_id='10001', scope='private:10001', text='喝水',
        due_at=due, now=NOW)
    bot = FakeBot(failures=3)
    current = due
    for attempt in (1, 2, 3):
        results = asyncio.run(plugin.run_once(bot, now=current, service=service))
        assert results[0]['status'] == ('failed' if attempt == 3 else 'pending')
        current = service.get(row['id'])['due_at']
    failed = service.get(row['id'])
    assert failed['status'] == 'failed'
    assert failed['attempts'] == 3
    assert '协议端发送失败' in failed['last_error']
    assert len(bot.calls) == 3


def test_scheduler_never_starts_in_tests(service, monkeypatch):
    monkeypatch.setenv('PYTEST_CURRENT_TEST', 'test_reminder_wiring.py::test_scheduler_never_starts_in_tests')
    assert plugin.start_scheduler() is False
    assert plugin._task is None
