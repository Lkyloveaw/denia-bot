"""Ybbubble-Ops 接线层测试：仅配置群、二次确认、审计记录与错误提示。"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from tests.event_helpers import GROUP, group_event, private_event
from nonebot.adapters.onebot.v11 import Message
from plugins import ybbubble_ops as plugin
import ybbubble_ops_logic as logic

ALLOWED_GROUP = GROUP  # 123456789

LIST_DATA = {'ok': True, 'items': [123, 456], 'revision': 3, 'gate_enabled': True}

ACK_BASE = {
    'ok': True,
    'items': [123],
    'revision': 4,
    'written_revision': 4,
    'superseded': False,
    'operation_id': 'op-1',
    'revoked_sessions': 0,
    'revoked_tickets': 0,
    'gate_enabled': True,
}

PROFILE_123 = {
    'eims_user_id': 123,
    'voice_name': '三坑',
    'character_name': '夜殇',
}
PROFILE_456 = {
    'eims_user_id': 456,
    'voice_name': '二号',
    'character_name': '二号角色',
}

SEARCH_DATA = {
    'ok': True,
    'items': [
        {
            'user_id': 201,
            'nickname': '-vVv-三坑地产-夜殇大宝贝',
            'character_name': '夜殇',
            'eligible': True,
            'already_tester': False,
        },
        {
            'user_id': 202,
            'nickname': '-vVv-三坑地产-二号',
            'character_name': '二号',
            'eligible': False,
            'already_tester': True,
        },
    ],
    'total': 2,
    'truncated': False,
    'gate_enabled': True,
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    runner = tmp_path / 'runner.py'
    runner.write_text('# fake runner\n', encoding='utf-8')
    audit = tmp_path / 'ybbubble_ops_audit.jsonl'
    monkeypatch.setattr(plugin, '_ALLOWED_GROUP', str(ALLOWED_GROUP))
    monkeypatch.setattr(plugin, '_RUNNER', str(runner))
    monkeypatch.setattr(plugin, '_PYTHON', sys.executable)
    monkeypatch.setattr(plugin, '_PENDING', logic.PendingConfirms())
    monkeypatch.setattr(plugin, '_SELECTIONS', logic.PendingSelections())
    monkeypatch.setattr(plugin, '_SLOT', asyncio.Lock())
    monkeypatch.setattr(logic, 'AUDIT_PATH', audit)
    return SimpleNamespace(runner=runner, audit=audit)


def allowed_event(text, *, user='123456', nickname='小测', card='测试名片'):
    event = group_event(text, user=user)
    event.group_id = ALLOWED_GROUP
    event.sender.nickname = nickname
    event.sender.card = card
    return event


def run(bot, event, args):
    asyncio.run(plugin.handle(bot, event, Message(args)))


def reply(bot):
    return bot.send.await_args.args[1]


def audit_lines(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]


def test_only_configured_group_is_served(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        other = allowed_event('.ops dev list')
        other.group_id += 1
        run(bot, other, 'dev list')
        run(bot, private_event('.ops dev list'), 'dev list')
        bot.send.assert_not_awaited()
        run_runner.assert_not_called()
    assert not env.audit.exists()
    monkeypatch.setattr(plugin, '_ALLOWED_GROUP', '')
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev list'), 'dev list')
        run_runner.assert_not_called()
        bot.send.assert_not_awaited()


def test_usage_for_invalid_or_non_text(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev bogus'), 'dev bogus')
        assert reply(bot) == logic.USAGE
        run(bot, allowed_event('.ops dev add 0 x'), 'dev add 0 x')
        assert reply(bot) == logic.USAGE
        from nonebot.adapters.onebot.v11 import MessageSegment
        message = Message('dev list') + MessageSegment.at('123')
        run(bot, allowed_event('.ops dev list'), message)
        assert reply(bot) == logic.USAGE
        run_runner.assert_not_called()
    assert not env.audit.exists()


def test_list_success_and_audit(env):
    bot = AsyncMock()
    result = logic.RunResult(ok=True, action=logic.LIST, data=LIST_DATA)
    with patch.object(logic, 'run_runner', return_value=result) as run_runner:
        run(bot, allowed_event('.ops dev list'), 'dev list')
        run_runner.assert_called_once_with(
            str(env.runner), logic.Request(logic.LIST), python=sys.executable,
        )
    text = reply(bot)
    assert '测试人员名单（修订号 3）' in text and '123、456' in text
    records = audit_lines(env.audit)
    assert len(records) == 1
    record = records[0]
    assert record['action'] == 'list' and record['ok'] is True and record['phase'] == 'result'
    assert record['operator_qq'] == '123456'
    assert record['operator_nickname'] == '小测'
    assert record['operator_card'] == '测试名片'
    assert record['group_id'] == ALLOWED_GROUP
    assert record['result']['items'] == [123, 456]


def test_nickname_search_select_confirm_flow(env):
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result) as search_call:
        run(bot, allowed_event('.ops dev add 三坑 客户端 联调'), 'dev add 三坑 客户端 联调')
        search_call.assert_called_once_with(
            str(env.runner),
            logic.Request(logic.SEARCH, reason='客户端 联调', query='三坑'),
            python=sys.executable,
        )
    text = reply(bot)
    assert '匹配「三坑」的候选账号' in text
    assert '1. -vVv-三坑地产-夜殇大宝贝（角色名：夜殇） · 用户 ID=201' in text
    assert '2. -vVv-三坑地产-二号（角色名：二号） · 用户 ID=202' in text
    assert '已在名单' in text and 'EIMS 未准入' in text
    assert '.ops dev select <序号>' in text
    records = audit_lines(env.audit)
    assert len(records) == 1
    assert records[0]['action'] == 'search' and records[0]['query'] == '三坑'
    assert records[0]['ok'] is True and records[0]['result'] == {
        'total': 2, 'truncated': False, 'gate_enabled': True,
    }

    # 其他操作人不能使用这次搜索结果
    run(bot, allowed_event('.ops dev select 1', user='999999'), 'dev select 1')
    assert '没有待选择' in reply(bot)
    # 无效序号不会消耗搜索结果
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev select 9'), 'dev select 9')
        run_runner.assert_not_called()
    assert '序号无效' in reply(bot)
    # 选择候选 1 进入正常的确认流程
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    text = reply(bot)
    assert '即将添加测试账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in text
    assert '原因：客户端 联调' in text and '.ops dev confirm' in text
    # 搜索结果只能被选择一次
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    assert '没有待选择' in reply(bot)
    ack = dict(ACK_BASE, items=[201], operation_id='op-search')
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args == (str(env.runner), logic.Request(logic.GRANT, 201, '客户端 联调'))
        assert kwargs['key'].startswith('qqbot-grant-')
    assert '已添加测试账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=201）' in reply(bot)
    result_records = audit_lines(env.audit)
    assert result_records[-1]['nickname'] == '-vVv-三坑地产-夜殇大宝贝'


def test_nickname_search_quoted_and_empty_result(env):
    bot = AsyncMock()
    result = logic.RunResult(
        ok=True, action=logic.SEARCH,
        data=dict(SEARCH_DATA, items=[], total=0, truncated=False),
    )
    with patch.object(logic, 'run_runner', return_value=result) as search_call:
        run(bot, allowed_event('.ops dev add "昵称 带 空格" 联调'), 'dev add "昵称 带 空格" 联调')
        assert search_call.call_args.args[1] == logic.Request(
            logic.SEARCH, reason='联调', query='昵称 带 空格'
        )
    assert '未找到昵称包含「昵称 带 空格」' in reply(bot)
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    assert '没有待选择' in reply(bot)


def test_nickname_search_selection_expires(env, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        plugin, '_SELECTIONS', logic.PendingSelections(ttl=60, clock=lambda: now[0]),
    )
    bot = AsyncMock()
    result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=result):
        run(bot, allowed_event('.ops dev add 三坑 联调'), 'dev add 三坑 联调')
    now[0] += 61
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    assert '没有待选择' in reply(bot)


def test_nickname_search_failure_reports_error(env):
    bot = AsyncMock()
    failed = logic.RunResult(ok=False, action=logic.SEARCH, error='SSH 连接失败')
    with patch.object(logic, 'run_runner', return_value=failed):
        run(bot, allowed_event('.ops dev add 三坑 联调'), 'dev add 三坑 联调')
    assert '查询失败：SSH 连接失败' in reply(bot)
    assert audit_lines(env.audit)[0]['ok'] is False
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    assert '没有待选择' in reply(bot)


def test_grant_preview_then_confirm_and_audit(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev add 123 客户端 联调'), 'dev add 123 客户端 联调')
        assert '即将添加测试账号' in reply(bot)
        assert '用户 ID=123' in reply(bot) and '60 秒' in reply(bot)
        # 预览前只做只读 lookup，不提交变更也不写审计。
        run_runner.assert_called_once()
        args, kwargs = run_runner.call_args
        assert args == (str(env.runner), logic.Request(logic.LOOKUP, 123))
        assert kwargs == {'python': sys.executable, 'timeout': logic.LOOKUP_TIMEOUT}
        assert not env.audit.exists()

        ack = dict(ACK_BASE)
        with patch.object(logic, 'run_runner', return_value=logic.RunResult(
            ok=True, action=logic.GRANT, data=ack
        )) as confirm_run:
            run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
            confirm_run.assert_called_once()
            args, kwargs = confirm_run.call_args
            assert args == (str(env.runner), logic.Request(logic.GRANT, 123, '客户端 联调'))
            key = kwargs['key']
            assert key.startswith('qqbot-grant-') and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', key)
            assert kwargs['python'] == sys.executable
    text = reply(bot)
    assert '已添加测试账号：用户 ID=123' in text
    assert '操作 ID：op-1' in text and '当前名单：123' in text
    records = audit_lines(env.audit)
    assert len(records) == 2
    intent, record = records
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert intent['operator_qq'] == '123456' and intent['operator_nickname'] == '小测'
    assert intent['user_id'] == 123 and intent['reason'] == '客户端 联调'
    assert intent['key'] == key
    assert record['phase'] == 'result'
    assert record['action'] == 'grant' and record['ok'] is True
    assert record['operator_qq'] == '123456' and record['operator_nickname'] == '小测'
    assert record['user_id'] == 123 and record['reason'] == '客户端 联调'
    assert record['key'] == key and record['result']['operation_id'] == 'op-1'

    # 确认只能消费一次
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_confirm_must_be_same_operator(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev confirm', user='999999'), 'dev confirm')
        run_runner.assert_not_called()
        assert '没有待确认的操作' in reply(bot)
        result = logic.RunResult(ok=True, action=logic.GRANT, data=dict(ACK_BASE))
        with patch.object(logic, 'run_runner', return_value=result):
            run(bot, allowed_event('.ops dev confirm', user='123456'), 'dev confirm')
        assert audit_lines(env.audit)[-1]['operator_qq'] == '123456'


def test_confirm_expires(env, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(plugin, '_PENDING', logic.PendingConfirms(ttl=60, clock=lambda: now[0]))
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    now[0] += 61
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        run_runner.assert_not_called()
    assert '超时' in reply(bot)
    assert not env.audit.exists()


def test_revoke_success_and_superseded(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev remove 123 联调结束'), 'dev remove 123 联调结束')
    assert '即将移除测试账号' in reply(bot)
    revoke_ack = dict(
        ACK_BASE, items=[], revision=5, written_revision=5,
        revoked_sessions=2, revoked_tickets=1, operation_id='op-2',
    )
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.REVOKE, data=revoke_ack
    )):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    text = reply(bot)
    assert '已移除测试账号：用户 ID=123' in text
    assert '已撤销活动会话 2 个、票据 1 个' in text
    assert '当前名单：（空）' in text
    assert audit_lines(env.audit)[-1]['action'] == 'revoke'

    run(bot, allowed_event('.ops dev add 123 重加'), 'dev add 123 重加')
    superseded_ack = dict(ACK_BASE, superseded=True, items=[123, 456])
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=superseded_ack, superseded=True
    )):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    text = reply(bot)
    assert '该操作已被后续变更替代' in text and '当前名单：123、456' in text
    last = audit_lines(env.audit)[-1]
    assert last['action'] == 'grant' and last['result']['superseded'] is True


def test_runner_failure_reply_and_audit(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    failure = logic.RunResult(ok=False, action=logic.GRANT, error='远端连接失败')
    with patch.object(logic, 'run_runner', return_value=failure):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    text = reply(bot)
    assert text.startswith('操作未完成：远端连接失败') and text.count('操作未完成') == 1
    records = audit_lines(env.audit)
    assert records[0]['phase'] == 'intent' and records[0]['ok'] is None
    record = records[-1]
    assert record['phase'] == 'result' and record['ok'] is False
    assert '远端连接失败' in record['error']
    assert record['operator_qq'] == '123456' and record['operator_nickname'] == '小测'
    # 明确拒绝（非结果未知）会清除待确认状态
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_unconfigured_plugin_replies_only_in_allowed_group(env, monkeypatch):
    monkeypatch.setattr(plugin, '_RUNNER', '')
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        other = allowed_event('.ops dev list')
        other.group_id += 1
        run(bot, other, 'dev list')
        bot.send.assert_not_awaited()
        run(bot, allowed_event('.ops dev list'), 'dev list')
        assert '尚未配置完成' in reply(bot)
        run_runner.assert_not_called()


def test_busy_rejects_without_consuming_pending(env, monkeypatch):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    original = plugin._SLOT
    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        run_runner.assert_not_called()
        assert '正在执行' in reply(bot)
    monkeypatch.setattr(plugin, '_SLOT', original)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=dict(ACK_BASE)
    )) as run_runner:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        run_runner.assert_called_once()
    assert audit_lines(env.audit)[-1]['action'] == 'grant'


def test_audit_write_failure_is_reported(env):
    bot = AsyncMock()
    result = logic.RunResult(ok=True, action=logic.LIST, data=LIST_DATA)
    with patch.object(logic, 'run_runner', return_value=result), \
            patch.object(logic, 'write_audit', side_effect=OSError('disk full')):
        run(bot, allowed_event('.ops dev list'), 'dev list')
    assert '审计日志写入失败' in reply(bot)


def test_anonymous_message_is_rejected(env):
    from nonebot.adapters.onebot.v11.event import Anonymous
    bot = AsyncMock()
    event = allowed_event('.ops dev list')
    event.anonymous = Anonymous(id=80000000, name='匿名', flag='anon')
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, event, 'dev list')
        run_runner.assert_not_called()
    assert '匿名消息' in reply(bot)
    assert not env.audit.exists()
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev list', user='80000000'), 'dev list')
        run_runner.assert_not_called()


def test_uncertain_result_retries_with_same_key(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    uncertain = logic.RunResult(
        ok=False, action=logic.GRANT, error='请求超时或结果未知', uncertain=True,
        raw_stderr='raw diagnostics',
    )
    keys = []
    with patch.object(logic, 'run_runner', return_value=uncertain) as first:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        keys.append(first.call_args.kwargs['key'])
    text = reply(bot)
    assert '结果未知' in text and f'复用原操作键 {keys[0]}' in text
    assert len(audit_lines(env.audit)) == 2
    assert audit_lines(env.audit)[1]['ok'] is False
    assert audit_lines(env.audit)[1]['phase'] == 'result'

    ack = dict(ACK_BASE)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as second:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        keys.append(second.call_args.kwargs['key'])
    assert keys[0] == keys[1]
    records = audit_lines(env.audit)
    assert len(records) == 4
    assert [r['phase'] for r in records] == ['intent', 'result', 'intent', 'result']
    assert all(r['key'] == keys[0] for r in records)
    assert records[-1]['ok'] is True
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        again.assert_not_called()


def test_audit_intent_failure_blocks_mutation_and_keeps_pending(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    with patch.object(logic, 'run_runner') as run_runner, \
            patch.object(logic, 'write_audit', side_effect=OSError('disk full')):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        run_runner.assert_not_called()
    assert '操作未执行' in reply(bot)
    assert not env.audit.exists()
    ack = dict(ACK_BASE)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as run_runner:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        run_runner.assert_called_once()
    assert audit_lines(env.audit)[0]['phase'] == 'intent'
    assert audit_lines(env.audit)[-1]['ok'] is True


def test_list_with_profiles_shows_nicknames_and_audit(env):
    bot = AsyncMock()
    data = dict(LIST_DATA, dev_tester_profiles=[PROFILE_123, PROFILE_456])
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.LIST, data=data
    )):
        run(bot, allowed_event('.ops dev list'), 'dev list')
    text = reply(bot)
    assert '测试人员名单（修订号 3）：' in text
    assert '1. 三坑（用户 ID=123）' in text
    assert '2. 二号（用户 ID=456）' in text
    assert audit_lines(env.audit)[0]['result']['items'] == [123, 456]


def test_grant_preview_lookup_shows_nickname_and_confirm_result(env):
    bot = AsyncMock()
    lookup_result = logic.RunResult(
        ok=True, action=logic.LOOKUP, data={'ok': True, 'profile': PROFILE_123}
    )
    with patch.object(logic, 'run_runner', return_value=lookup_result) as lookup_call:
        run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
        lookup_call.assert_called_once_with(
            str(env.runner), logic.Request(logic.LOOKUP, 123),
            python=sys.executable, timeout=logic.LOOKUP_TIMEOUT,
        )
    assert '即将添加测试账号：用户 ID=123（昵称：三坑）' in reply(bot)
    assert not env.audit.exists()

    ack = dict(ACK_BASE, dev_tester_profiles=[PROFILE_123])
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
        confirm.assert_called_once()
    text = reply(bot)
    assert '已添加测试账号：三坑（用户 ID=123）' in text
    assert '当前名单：三坑（用户 ID=123）' in text
    records = audit_lines(env.audit)
    assert [record['phase'] for record in records] == ['intent', 'result']
    assert all(record['nickname'] == '三坑' for record in records)


def test_remove_preview_lookup_failure_and_target_profile(env):
    bot = AsyncMock()
    lookup_failure = logic.RunResult(
        ok=False, action=logic.LOOKUP, error='旧 runner 不支持 lookup'
    )
    with patch.object(logic, 'run_runner', return_value=lookup_failure):
        run(bot, allowed_event('.ops dev remove 123 联调结束'), 'dev remove 123 联调结束')
    text = reply(bot)
    assert '即将移除测试账号：用户 ID=123' in text
    assert '昵称：' not in text
    assert not env.audit.exists()

    revoke_ack = dict(
        ACK_BASE, items=[], revision=5, written_revision=5,
        revoked_sessions=2, revoked_tickets=1, operation_id='op-2',
        target_profile=PROFILE_123, dev_tester_profiles=[],
    )
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.REVOKE, data=revoke_ack
    )):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    text = reply(bot)
    assert '已移除测试账号：三坑（用户 ID=123）' in text
    assert '当前名单：（空）' in text
    assert audit_lines(env.audit)[-1]['nickname'] == '三坑'


def test_preview_lookup_exception_does_not_block(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner', side_effect=RuntimeError('boom')) as lookup:
        run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    lookup.assert_called_once()
    text = reply(bot)
    assert '即将添加测试账号：用户 ID=123' in text
    assert '昵称：' not in text
    assert '60 秒' in text


def test_preview_lookup_skipped_when_busy(env, monkeypatch):
    bot = AsyncMock()
    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
        run_runner.assert_not_called()
    assert '即将添加测试账号：用户 ID=123' in reply(bot)


def test_preview_lookup_releases_slot_after_exception(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner', side_effect=RuntimeError('boom')):
        run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    assert not plugin._SLOT.locked()
    assert '即将添加测试账号：用户 ID=123' in reply(bot)


def test_confirm_tolerates_missing_and_dirty_profile_fields(env):
    bot = AsyncMock()
    lookup_result = logic.RunResult(
        ok=True,
        action=logic.LOOKUP,
        data={
            'ok': True,
            'profile': {'user_id': 123, 'nickname': '换\n行'},
        },
    )
    with patch.object(logic, 'run_runner', return_value=lookup_result):
        run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    assert '用户 ID=123（昵称：换 行）' in reply(bot)

    ack = dict(
        ACK_BASE,
        target_profile={'eims_user_id': 123, 'voice_name': '换\n行'},
        dev_tester_profiles=[{'eims_user_id': 123, 'nickname': '换\n行'}],
    )
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    text = reply(bot)
    assert '已添加测试账号：换 行（用户 ID=123）' in text
    assert '当前名单：换 行（用户 ID=123）' in text
    assert '结果未知' not in text
    assert audit_lines(env.audit)[-1]['ok'] is True
    assert audit_lines(env.audit)[-1]['nickname'] == '换 行'


def test_search_select_character_fallback_and_confirm_nickname(env):
    bot = AsyncMock()
    search_data = dict(
        SEARCH_DATA,
        items=[{
            'user_id': 201,
            'nickname': '',
            'character_name': '夜殇',
            'eligible': True,
            'already_tester': False,
        }],
        total=1,
        truncated=False,
    )
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.SEARCH, data=search_data
    )):
        run(bot, allowed_event('.ops dev add 三坑 联调'), 'dev add 三坑 联调')
    run(bot, allowed_event('.ops dev select 1'), 'dev select 1')
    assert '即将添加测试账号：用户 ID=201（昵称：夜殇）' in reply(bot)
    ack = dict(ACK_BASE, items=[201], operation_id='op-char')
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )):
        run(bot, allowed_event('.ops dev confirm'), 'dev confirm')
    assert '已添加测试账号：夜殇（用户 ID=201）' in reply(bot)
    assert audit_lines(env.audit)[-1]['nickname'] == '夜殇'


def test_busy_show_is_rejected(env, monkeypatch):
    bot = AsyncMock()
    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops dev list'), 'dev list')
        run_runner.assert_not_called()
    assert '正在执行' in reply(bot)
    assert not env.audit.exists()


# ---------------------------------------------------------------------------
# 账号封禁命令（.ops ban / unban / ban list）接线层测试
# ---------------------------------------------------------------------------

BAN_TS = 1767268800  # 2026-12-31 12:00:00 UTC
BAN_ACK = {
    'ok': True,
    'protocol': 'ybb-policy-v1',
    'action': 'account-ban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-ban-1',
    'ban': {
        'ban_id': 'ban-uuid-1',
        'eims_user_id': 123,
        'reason': '刷屏广告',
        'created_at': BAN_TS,
        'expires_at': BAN_TS + 7 * 86400,
        'lifted_at': None,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
    },
    'target_profile': PROFILE_123,
    'revoked_sessions': 2,
    'revoked_tickets': 1,
}
UNBAN_ACK = {
    'ok': True,
    'protocol': 'ybb-policy-v1',
    'action': 'account-unban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-unban-1',
    'ban': {
        'ban_id': 'ban-uuid-1',
        'eims_user_id': 123,
        'reason': '刷屏广告',
        'created_at': BAN_TS,
        'expires_at': BAN_TS + 7 * 86400,
        'lifted_at': BAN_TS + 3600,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lifted_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lift_reason': '申诉通过',
    },
    'target_profile': PROFILE_123,
}
BAN_LIST_ACK = {
    'ok': True,
    'protocol': 'ybb-policy-v1',
    'action': 'account-ban-list',
    'outcome': 'ok',
    'items': [
        dict(BAN_ACK['ban'], ban_id='ban-active-perm', expires_at=None),
        dict(
            UNBAN_ACK['ban'], ban_id='ban-lifted', lifted_at=BAN_TS + 3600,
            lift_reason='申诉通过',
        ),
    ],
    'total': 2,
    'active_only': False,
    'target_profile': PROFILE_123,
}
BAN_LOOKUP_ACK = {'ok': True, 'profile': PROFILE_123}


def test_ban_commands_available_to_regular_members(env):
    bot = AsyncMock()
    lookup = logic.RunResult(ok=True, action=logic.LOOKUP, data=BAN_LOOKUP_ACK)
    with patch.object(logic, 'run_runner', return_value=lookup) as lookup_call:
        run(bot, allowed_event('.ops ban 123 刷屏 --permanent', user='999999'), 'ban 123 刷屏 --permanent')
        lookup_call.assert_called_once_with(
            str(env.runner), logic.Request(logic.LOOKUP, 123),
            python=sys.executable, timeout=logic.LOOKUP_TIMEOUT,
        )
    assert '即将封禁账号：用户 ID=123（昵称：三坑）' in reply(bot)
    assert not env.audit.exists()
    permanent_ack = dict(BAN_ACK, ban=dict(BAN_ACK['ban'], expires_at=None))
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=permanent_ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args[0] == str(env.runner)
        assert args[1] == logic.Request(logic.BAN, 123, '刷屏', permanent=True)
        assert kwargs['key'].startswith('qqbot-ban-')
    assert '已封禁账号：三坑（用户 ID=123）' in reply(bot)

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN_LIST, data=BAN_LIST_ACK
    )) as ban_list:
        run(bot, allowed_event('.ops ban list', user='999999'), 'ban list')
        ban_list.assert_called_once_with(
            str(env.runner), logic.Request(logic.BAN_LIST), python=sys.executable,
        )
    assert '封禁记录' in reply(bot)

    lookup_failure = logic.RunResult(ok=False, action=logic.LOOKUP, error='旧 runner 不支持')
    with patch.object(logic, 'run_runner', return_value=lookup_failure):
        run(bot, allowed_event('.ops unban 123 申诉通过', user='999999'), 'unban 123 申诉通过')
    assert '即将解封账号：用户 ID=123' in reply(bot)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.UNBAN, data=UNBAN_ACK
    )) as unban:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        unban.assert_called_once()
    assert '已解封账号' in reply(bot)
    records = audit_lines(env.audit)
    assert records[0]['operator_qq'] == '999999'
    assert records[-1]['operator_qq'] == '999999' and records[-1]['action'] == logic.UNBAN


def test_ban_commands_group_anonymous_and_usage(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        # 非允许群与私聊保持静默，不暴露插件存在。
        other = allowed_event('.ops ban 123 刷屏 --permanent')
        other.group_id += 1
        run(bot, other, 'ban 123 刷屏 --permanent')
        other_search = allowed_event('.ops ban 三坑 刷屏 --days 1')
        other_search.group_id += 1
        run(bot, other_search, 'ban 三坑 刷屏 --days 1')
        other_select = allowed_event('.ops ban select 1')
        other_select.group_id += 1
        run(bot, other_select, 'ban select 1')
        run(bot, private_event('.ops ban 123 刷屏 --permanent', user='123456'), 'ban 123 刷屏 --permanent')
        run(bot, private_event('.ops unban 123 申诉', user='123456'), 'unban 123 申诉')
        bot.send.assert_not_awaited()
        # 匿名/占位账号拒绝。
        from nonebot.adapters.onebot.v11.event import Anonymous
        anon = allowed_event('.ops ban 123 刷屏 --permanent')
        anon.anonymous = Anonymous(id=80000000, name='匿名', flag='anon')
        run(bot, anon, 'ban 123 刷屏 --permanent')
        assert '匿名消息' in reply(bot)
        anon_search = allowed_event('.ops ban 三坑 刷屏 --days 1')
        anon_search.anonymous = Anonymous(id=80000000, name='匿名', flag='anon')
        run(bot, anon_search, 'ban 三坑 刷屏 --days 1')
        assert '匿名消息' in reply(bot)
        run(bot, allowed_event('.ops ban list', user='80000000'), 'ban list')
        assert '匿名消息' in reply(bot)
        run(bot, allowed_event('.ops ban select 1', user='80000000'), 'ban select 1')
        assert '匿名消息' in reply(bot)
        # 非法参数返回清晰分组用法。
        run(bot, allowed_event('.ops ban 123 刷屏'), 'ban 123 刷屏')
        assert reply(bot) == logic.USAGE
        run_runner.assert_not_called()
    assert not env.audit.exists()


def test_ban_preview_lookup_confirm_and_audit(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(BAN_TS))
    bot = AsyncMock()
    lookup_result = logic.RunResult(ok=True, action=logic.LOOKUP, data=BAN_LOOKUP_ACK)
    with patch.object(logic, 'run_runner', return_value=lookup_result) as lookup_call:
        run(bot, allowed_event('.ops ban 123 刷屏广告 --days 7'), 'ban 123 刷屏广告 --days 7')
        lookup_call.assert_called_once_with(
            str(env.runner), logic.Request(logic.LOOKUP, 123),
            python=sys.executable, timeout=logic.LOOKUP_TIMEOUT,
        )
    text = reply(bot)
    assert '即将封禁账号：用户 ID=123（昵称：三坑）' in text
    assert '原因：刷屏广告' in text
    assert '到期时间：' in text and 'UTC' in text and '本地' in text
    assert '.ops confirm' in text and '60 秒' in text
    assert not env.audit.exists()

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=BAN_ACK
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        expected_request = logic.Request(
            logic.BAN, 123, '刷屏广告',
            expires_at=BAN_TS + 7 * 86400, days=7,
        )
        assert args == (str(env.runner), expected_request)
        key = kwargs['key']
        assert key.startswith('qqbot-ban-') and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', key)
        assert kwargs['python'] == sys.executable
    text = reply(bot)
    assert '已封禁账号：三坑（用户 ID=123）' in text
    assert '封禁原因：刷屏广告' in text
    assert '封禁 ID：ban-uuid-1' in text and '操作 ID：op-ban-1' in text
    assert '已撤销活动会话 2 个、票据 1 个' in text
    records = audit_lines(env.audit)
    assert len(records) == 2
    intent, record = records
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert intent['action'] == logic.BAN and intent['user_id'] == 123
    assert intent['reason'] == '刷屏广告'
    assert intent['expires_at'] == BAN_TS + 7 * 86400 and intent['permanent'] is False
    assert intent['key'] == key and intent['nickname'] == '三坑'
    assert intent['operator_qq'] == '123456' and intent['group_id'] == ALLOWED_GROUP
    assert record['phase'] == 'result' and record['ok'] is True
    assert record['action'] == logic.BAN and record['user_id'] == 123
    assert record['key'] == key and record['ban_id'] == 'ban-uuid-1'
    assert record['result']['operation_id'] == 'op-ban-1'
    assert record['result']['ban_id'] == 'ban-uuid-1'
    assert record['result']['outcome'] == 'applied'
    assert record['result']['revoked_sessions'] == 2
    assert 'token' not in json.dumps(records).lower()

    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_unban_preview_lookup_failure_fallback_and_confirm(env):
    bot = AsyncMock()
    lookup_failure = logic.RunResult(
        ok=False, action=logic.LOOKUP, error='旧 runner 不支持 lookup',
    )
    with patch.object(logic, 'run_runner', return_value=lookup_failure):
        run(bot, allowed_event('.ops unban 123 申诉通过'), 'unban 123 申诉通过')
    text = reply(bot)
    assert '即将解封账号：用户 ID=123' in text
    assert '昵称：' not in text and '原因：申诉通过' in text and '.ops confirm' in text
    assert not env.audit.exists()

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.UNBAN, data=UNBAN_ACK
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        args, kwargs = confirm.call_args
        assert args == (str(env.runner), logic.Request(logic.UNBAN, 123, '申诉通过'))
        assert kwargs['key'].startswith('qqbot-unban-')
    text = reply(bot)
    assert '已解封账号：三坑（用户 ID=123）' in text
    assert '解封原因：申诉通过' in text and '解封时间：' in text
    assert '说明：解封不会恢复' in text
    records = audit_lines(env.audit)
    assert [r['phase'] for r in records] == ['intent', 'result']
    assert records[-1]['action'] == logic.UNBAN
    assert records[-1]['ok'] is True and records[-1]['ban_id'] == 'ban-uuid-1'
    assert records[-1]['result']['operation_id'] == 'op-unban-1'


def test_ban_list_filter_and_audit(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN_LIST, data=BAN_LIST_ACK
    )) as run_runner:
        run(bot, allowed_event('.ops ban list'), 'ban list')
        run_runner.assert_called_once_with(
            str(env.runner), logic.Request(logic.BAN_LIST), python=sys.executable,
        )
    text = reply(bot)
    assert '封禁记录（共 2 条，含已解封/已到期）：' in text
    assert '1. 三坑（用户 ID=123） · 永久封禁（生效中）' in text
    assert '2. 三坑（用户 ID=123） · 已解封' in text
    assert '原因：刷屏广告' in text and '操作者 ssh/1001' in text
    records = audit_lines(env.audit)
    assert len(records) == 1
    assert records[0]['action'] == logic.BAN_LIST and records[0]['ok'] is True
    assert records[0]['user_id'] is None
    assert records[0]['result'] == {'outcome': 'ok', 'total': 2, 'active_only': False}

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN_LIST, data=BAN_LIST_ACK
    )) as run_runner:
        run(bot, allowed_event('.ops ban list 123'), 'ban list 123')
        run_runner.assert_called_once_with(
            str(env.runner), logic.Request(logic.BAN_LIST, 123), python=sys.executable,
        )
    assert '封禁记录（用户 ID=123，共 2 条' in reply(bot)
    last = audit_lines(env.audit)[-1]
    assert last['user_id'] == 123 and last['nickname'] == '三坑'

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=False, action=logic.BAN_LIST, error='连接失败'
    )):
        run(bot, allowed_event('.ops ban list'), 'ban list')
    assert '查询失败：连接失败' in reply(bot)

    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as blocked:
        run(bot, allowed_event('.ops ban list'), 'ban list')
        blocked.assert_not_called()
    assert '正在执行' in reply(bot)


def test_ban_confirm_operator_isolation_and_expiry(env, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        plugin, '_PENDING', logic.PendingConfirms(ttl=60, clock=lambda: now[0]),
    )
    bot = AsyncMock()
    run(bot, allowed_event('.ops ban 123 刷屏 --permanent'), 'ban 123 刷屏 --permanent')
    assert '即将封禁账号' in reply(bot)
    # 其他群成员不能替创建者确认（按操作人隔离）。
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        run_runner.assert_not_called()
        assert '没有待确认的操作' in reply(bot)
    # 超过 60 秒过期后不执行。
    now[0] += 61
    with patch.object(logic, 'run_runner') as run_runner:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        run_runner.assert_not_called()
    assert '超时' in reply(bot)
    assert not env.audit.exists()


def test_ban_uncertain_keeps_pending_and_reuses_key_and_expiry(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(BAN_TS))
    bot = AsyncMock()
    run(bot, allowed_event('.ops ban 123 刷屏广告 --days 1'), 'ban 123 刷屏广告 --days 1')
    uncertain = logic.RunResult(
        ok=False, action=logic.BAN, error='请求超时或结果未知', uncertain=True,
        data={'outcome': 'unknown'},
    )
    keys = []
    requests = []
    with patch.object(logic, 'run_runner', return_value=uncertain) as first:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        keys.append(first.call_args.kwargs['key'])
        requests.append(first.call_args.args[1])
    text = reply(bot)
    assert '结果未知' in text and f'复用原操作键 {keys[0]}' in text
    assert '.ops ban list 123' in text
    assert len(audit_lines(env.audit)) == 2
    assert audit_lines(env.audit)[-1]['ok'] is False
    assert audit_lines(env.audit)[-1]['result'] == {'outcome': 'unknown'}

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=BAN_ACK
    )) as second:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        keys.append(second.call_args.kwargs['key'])
        requests.append(second.call_args.args[1])
    assert keys[0] == keys[1]
    assert requests[0] == requests[1]
    assert requests[0].expires_at == BAN_TS + 86400
    records = audit_lines(env.audit)
    assert len(records) == 4
    assert [r['phase'] for r in records] == ['intent', 'result', 'intent', 'result']
    assert all(r['key'] == keys[0] for r in records)
    assert records[-1]['ok'] is True
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_ban_rejected_clears_pending_without_retry(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops ban 123 刷屏 --permanent'), 'ban 123 刷屏 --permanent')
    rejected = logic.RunResult(
        ok=False, action=logic.BAN, error='账号当前已被封禁',
        data={
            'ok': False, 'outcome': 'rejected',
            'error_code': 'ACCOUNT_ALREADY_BANNED', 'error': '账号当前已被封禁',
        },
        uncertain=False,
    )
    with patch.object(logic, 'run_runner', return_value=rejected):
        run(bot, allowed_event('.ops confirm'), 'confirm')
    text = reply(bot)
    assert text.startswith('操作未完成：账号当前已被封禁')
    assert '复用原操作键' not in text
    records = audit_lines(env.audit)
    assert [r['phase'] for r in records] == ['intent', 'result']
    assert records[-1]['ok'] is False
    assert records[-1]['result']['outcome'] == 'rejected'
    assert records[-1]['result']['error_code'] == 'ACCOUNT_ALREADY_BANNED'
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_ban_intent_audit_failure_blocks_and_keeps_pending(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops ban 123 刷屏 --permanent'), 'ban 123 刷屏 --permanent')
    with patch.object(logic, 'run_runner') as run_runner, \
            patch.object(logic, 'write_audit', side_effect=OSError('disk full')):
        run(bot, allowed_event('.ops confirm'), 'confirm')
        run_runner.assert_not_called()
    assert '操作未执行' in reply(bot)
    assert not env.audit.exists()
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=BAN_ACK
    )) as run_runner:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        run_runner.assert_called_once()
    records = audit_lines(env.audit)
    assert records[0]['phase'] == 'intent' and records[-1]['ok'] is True


def test_ban_preview_lookup_exception_and_busy_fallback(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner', side_effect=RuntimeError('boom')) as lookup:
        run(bot, allowed_event('.ops ban 123 刷屏 --permanent'), 'ban 123 刷屏 --permanent')
    lookup.assert_called_once()
    text = reply(bot)
    assert '即将封禁账号：用户 ID=123' in text and '昵称：' not in text
    assert not plugin._SLOT.locked()
    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as blocked:
        run(bot, allowed_event('.ops unban 456 申诉'), 'unban 456 申诉')
        blocked.assert_not_called()
    assert '即将解封账号：用户 ID=456' in reply(bot)
    assert not env.audit.exists()


def test_confirm_alias_dispatches_dev_pending_too(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev add 123 联调'), 'dev add 123 联调')
    ack = dict(ACK_BASE)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args == (str(env.runner), logic.Request(logic.GRANT, 123, '联调'))
        assert kwargs['key'].startswith('qqbot-grant-')
    assert '已添加测试账号：用户 ID=123' in reply(bot)


def test_regular_member_can_use_dev_and_ban_commands(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.LIST, data=LIST_DATA
    )) as run_runner:
        run(bot, allowed_event('.ops dev list', user='999999'), 'dev list')
        run_runner.assert_called_once_with(
            str(env.runner), logic.Request(logic.LIST), python=sys.executable,
        )
    assert '测试人员名单（修订号 3）' in reply(bot)
    assert audit_lines(env.audit)[-1]['operator_qq'] == '999999'

    # 普通群员仍可预览并确认 dev 添加（沿用原行为）。
    run(bot, allowed_event('.ops dev add 123 联调', user='999999'), 'dev add 123 联调')
    assert '即将添加测试账号：用户 ID=123' in reply(bot)
    ack = dict(ACK_BASE)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.GRANT, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops dev confirm', user='999999'), 'dev confirm')
        confirm.assert_called_once()
        assert confirm.call_args.kwargs['key'].startswith('qqbot-grant-')
    assert '已添加测试账号：用户 ID=123' in reply(bot)
    assert audit_lines(env.audit)[-1]['operator_qq'] == '999999'

    # 同一普通群员可执行封禁/封禁列表/解封（无超管限制）。
    lookup = logic.RunResult(ok=True, action=logic.LOOKUP, data=BAN_LOOKUP_ACK)
    with patch.object(logic, 'run_runner', return_value=lookup):
        run(bot, allowed_event('.ops ban 123 刷屏 --permanent', user='999999'), 'ban 123 刷屏 --permanent')
    assert '即将封禁账号' in reply(bot)
    permanent_ack = dict(BAN_ACK, ban=dict(BAN_ACK['ban'], expires_at=None))
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=permanent_ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        confirm.assert_called_once()
        assert confirm.call_args.args[1].action == logic.BAN
    assert '已封禁账号' in reply(bot)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN_LIST, data=BAN_LIST_ACK
    )) as ban_list:
        run(bot, allowed_event('.ops ban list 123', user='999999'), 'ban list 123')
        ban_list.assert_called_once_with(
            str(env.runner), logic.Request(logic.BAN_LIST, 123), python=sys.executable,
        )
    assert '封禁记录（用户 ID=123' in reply(bot)
    assert audit_lines(env.audit)[-1]['operator_qq'] == '999999'


def test_raw_stderr_logged_redacted_and_audit_reply_clean(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops ban 123 刷屏 --permanent'), 'ban 123 刷屏 --permanent')
    failure = logic.RunResult(
        ok=False,
        action=logic.BAN,
        error='运维命令执行失败，请稍后重试或联系管理员。',
        uncertain=True,
        raw_stderr=(
            'Traceback token=SECRET123 --ssh internal-host -i /secret/key '
            'https://internal.example/path ' + 'x' * 1000
        ),
    )
    with patch.object(plugin, 'logger') as mock_logger, \
            patch.object(logic, 'run_runner', return_value=failure):
        run(bot, allowed_event('.ops confirm'), 'confirm')
    logged = '\n'.join(str(call) for call in mock_logger.warning.call_args_list)
    assert 'SECRET123' not in logged and 'internal-host' not in logged
    assert '/secret/key' not in logged and 'internal.example' not in logged
    assert 'redacted' in logged
    # 单条日志截断（脱敏后最多 400 字符加省略号），不倾倒完整 stderr。
    assert mock_logger.warning.call_args_list
    warning_text = str(mock_logger.warning.call_args_list[-1])
    assert len(warning_text) < 600
    text = reply(bot)
    for secret in ('SECRET123', 'internal-host', '/secret/key', 'internal.example'):
        assert secret not in text
    records = audit_lines(env.audit)
    assert records[-1]['phase'] == 'result'
    raw_audit = json.dumps(records, ensure_ascii=False)
    for secret in ('SECRET123', 'internal-host', '/secret/key', 'internal.example'):
        assert secret not in raw_audit


def test_usage_reply_and_plugin_metadata_are_grouped(env):
    bot = AsyncMock()
    run(bot, allowed_event('.ops dev bogus'), 'dev bogus')
    text = reply(bot)
    assert text == logic.USAGE
    assert text.startswith('Ybbubble 运维命令（仅限指定群）\n测试名单（群成员可用）：\n')
    assert '\n账号封禁（群成员可用）：\n' in text
    assert '\nIP 封禁（群成员可用）：\n' in text
    assert 'ops ban <用户 ID|昵称>' in text and 'ops ban select <序号>' in text
    assert 'ops ipban <IP|CIDR>' in text and 'ops ipunban <IP|CIDR>' in text
    assert 'IPv4 最宽 /24' in text and 'IPv6 最宽 /64' in text
    assert '超级管理员' not in text
    assert '\n确认：\n' in text
    assert ' | ' not in text
    assert plugin.__plugin_meta__.usage == logic.USAGE


def _ban_ack_for(uid, reason, expires_at, nickname='-vVv-三坑地产-夜殇大宝贝'):
    return {
        'ok': True,
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban',
        'outcome': 'applied',
        'idempotent_replay': False,
        'operation_id': f'op-ban-{uid}',
        'ban': {
            'ban_id': f'ban-{uid}',
            'eims_user_id': uid,
            'reason': reason,
            'created_at': BAN_TS,
            'expires_at': expires_at,
            'lifted_at': None,
            'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        },
        'target_profile': {
            'eims_user_id': uid,
            'voice_name': nickname,
            'character_name': '夜殇',
        },
        'revoked_sessions': 3,
        'revoked_tickets': 2,
    }


def test_ban_nickname_search_select_confirm_and_audit(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(BAN_TS))
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result) as search_call:
        run(bot, allowed_event('.ops ban 三坑 刷屏广告 --days 7', user='999999'), 'ban 三坑 刷屏广告 --days 7')
        search_call.assert_called_once_with(
            str(env.runner),
            logic.Request(logic.SEARCH, reason='刷屏广告', query='三坑', days=7, kind=logic.BAN),
            python=sys.executable,
        )
    text = reply(bot)
    assert '1. -vVv-三坑地产-夜殇大宝贝（角色名：夜殇） · 用户 ID=201' in text
    assert '2. -vVv-三坑地产-二号（角色名：二号） · 用户 ID=202' in text
    assert '.ops ban select <序号>' in text and '60 秒' in text
    assert '封禁原因：刷屏广告' in text and '封禁时长：7 天' in text
    records = audit_lines(env.audit)
    assert len(records) == 1
    assert records[0]['action'] == 'search' and records[0]['query'] == '三坑'
    assert records[0]['reason'] == '刷屏广告' and records[0]['operator_qq'] == '999999'
    assert records[0]['result'] == {'total': 2, 'truncated': False, 'gate_enabled': True}

    # 其他操作人 / 其他群不能使用该候选；原操作人的候选仍有效。
    run(bot, allowed_event('.ops ban select 1', user='123456'), 'ban select 1')
    assert '没有待选择' in reply(bot)
    other = allowed_event('.ops ban select 1', user='999999')
    other.group_id += 1
    before = bot.send.await_count
    run(bot, other, 'ban select 1')
    assert bot.send.await_count == before
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops ban select 9', user='999999'), 'ban select 9')
        not_called.assert_not_called()
    assert '序号无效' in reply(bot) and '.ops ban select <序号>' in reply(bot)
    assert len(audit_lines(env.audit)) == 1

    run(bot, allowed_event('.ops ban select 1', user='999999'), 'ban select 1')
    preview = reply(bot)
    assert '即将封禁账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in preview
    assert '原因：刷屏广告' in preview
    assert '到期时间：' in preview and 'UTC' in preview and '本地' in preview
    assert logic.format_timestamp(BAN_TS + 7 * 86400) in preview
    assert '.ops confirm' in preview and '60 秒' in preview
    assert len(audit_lines(env.audit)) == 1
    # 选择成功后候选被消费，不能再重复选择。
    run(bot, allowed_event('.ops ban select 1', user='999999'), 'ban select 1')
    assert '没有待选择' in reply(bot)

    ack = _ban_ack_for(201, '刷屏广告', BAN_TS + 7 * 86400)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args == (
            str(env.runner),
            logic.Request(
                logic.BAN, 201, '刷屏广告',
                expires_at=BAN_TS + 7 * 86400, days=7,
            ),
        )
        key = kwargs['key']
        assert key.startswith('qqbot-ban-') and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', key)
        assert kwargs['python'] == sys.executable
    text = reply(bot)
    assert '已封禁账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=201）' in text
    assert '封禁 ID：ban-201' in text and '操作 ID：op-ban-201' in text
    assert '已撤销活动会话 3 个、票据 2 个' in text
    records = audit_lines(env.audit)
    assert [r['action'] for r in records] == ['search', logic.BAN, logic.BAN]
    intent, record = records[1], records[2]
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert intent['user_id'] == 201 and intent['reason'] == '刷屏广告'
    assert intent['expires_at'] == BAN_TS + 7 * 86400 and intent['permanent'] is False
    assert intent['key'] == key and intent['nickname'] == '-vVv-三坑地产-夜殇大宝贝'
    assert intent['operator_qq'] == '999999'
    assert record['phase'] == 'result' and record['ok'] is True
    assert record['ban_id'] == 'ban-201' and record['result']['operation_id'] == 'op-ban-201'
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_ban_nickname_quoted_permanent_and_generic_select(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(BAN_TS))
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result) as search_call:
        run(bot, allowed_event('.ops ban "昵称 带 空格" 永久原因 --permanent'), 'ban "昵称 带 空格" 永久原因 --permanent')
        search_call.assert_called_once_with(
            str(env.runner),
            logic.Request(
                logic.SEARCH, reason='永久原因', query='昵称 带 空格',
                permanent=True, kind=logic.BAN,
            ),
            python=sys.executable,
        )
    text = reply(bot)
    assert '.ops ban select <序号>' in text and '封禁期限：永久' in text
    run(bot, allowed_event('.ops select 1'), 'select 1')
    preview = reply(bot)
    assert '即将封禁账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in preview
    assert '原因：永久原因' in preview and '到期时间：永久' in preview
    ack = _ban_ack_for(201, '永久原因', None)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        args, kwargs = confirm.call_args
        assert args == (
            str(env.runner),
            logic.Request(logic.BAN, 201, '永久原因', permanent=True),
        )
        assert kwargs['key'].startswith('qqbot-ban-')
    assert '已封禁账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=201）' in reply(bot)

    # 通用 .ops select 也兼容 dev 名单搜索（原有 .ops dev select 仍保持）。
    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops dev add 三坑 联调', user='888888'), 'dev add 三坑 联调')
    run(bot, allowed_event('.ops select 1', user='888888'), 'select 1')
    assert '即将添加测试账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in reply(bot)


def test_select_command_kind_mismatch_preserves_selection(env):
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops ban 三坑 刷屏 --days 1', user='777777'), 'ban 三坑 刷屏 --days 1')
    # 用 .ops dev select 去选封禁候选：拒绝且不消耗候选。
    run(bot, allowed_event('.ops dev select 1', user='777777'), 'dev select 1')
    assert '没有待选择' in reply(bot)
    run(bot, allowed_event('.ops ban select 1', user='777777'), 'ban select 1')
    assert '即将封禁账号：用户 ID=201' in reply(bot)

    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops dev add 三坑 联调', user='666666'), 'dev add 三坑 联调')
    run(bot, allowed_event('.ops ban select 1', user='666666'), 'ban select 1')
    assert '没有待选择' in reply(bot)
    run(bot, allowed_event('.ops dev select 1', user='666666'), 'dev select 1')
    assert '即将添加测试账号：用户 ID=201' in reply(bot)


def test_ban_search_failure_empty_expiry_and_invalid_queries(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        for text in (
            '.ops ban 0 刷屏 --days 1',
            '.ops ban 2147483648 刷屏 --days 1',
            '.ops ban 三坑 刷屏',
            '.ops ban 三坑 刷屏 --days 7 --permanent',
            '.ops ban "unterminated 刷屏 --days 1',
            '.ops ban "a b"刷屏 --permanent',
            '.ops ban select',
            '.ops ban select 0',
            '.ops ban select 1 2',
            '.ops select',
            '.ops select 0',
        ):
            run(bot, allowed_event(text), text[5:])
            assert reply(bot) == logic.USAGE, text
        run_runner.assert_not_called()
    assert not env.audit.exists()

    failed = logic.RunResult(ok=False, action=logic.SEARCH, error='SSH 连接失败')
    with patch.object(logic, 'run_runner', return_value=failed):
        run(bot, allowed_event('.ops ban 三坑 刷屏 --days 1'), 'ban 三坑 刷屏 --days 1')
    assert '查询失败：SSH 连接失败' in reply(bot)
    assert audit_lines(env.audit)[-1]['action'] == 'search'
    assert audit_lines(env.audit)[-1]['ok'] is False
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops ban select 1'), 'ban select 1')
        not_called.assert_not_called()
    assert '没有待选择' in reply(bot)

    empty = logic.RunResult(
        ok=True, action=logic.SEARCH,
        data=dict(SEARCH_DATA, items=[], total=0, truncated=False),
    )
    with patch.object(logic, 'run_runner', return_value=empty):
        run(bot, allowed_event('.ops ban 三坑 刷屏 --days 1'), 'ban 三坑 刷屏 --days 1')
    assert '未找到昵称包含「三坑」' in reply(bot)
    run(bot, allowed_event('.ops ban select 1'), 'ban select 1')
    assert '没有待选择' in reply(bot)

    # 候选 60 秒过期。
    now = [100.0]
    monkeypatch.setattr(
        plugin, '_SELECTIONS', logic.PendingSelections(ttl=60, clock=lambda: now[0]),
    )
    with patch.object(logic, 'run_runner', return_value=search_result_for(SEARCH_DATA)):
        run(bot, allowed_event('.ops ban 三坑 刷屏 --days 1'), 'ban 三坑 刷屏 --days 1')
    now[0] += 61
    run(bot, allowed_event('.ops ban select 1'), 'ban select 1')
    assert '没有待选择' in reply(bot)
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        not_called.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def search_result_for(data):
    return logic.RunResult(ok=True, action=logic.SEARCH, data=data)


def test_new_ban_search_replaces_selection_and_pending(env, monkeypatch):
    now = [float(BAN_TS)]
    monkeypatch.setattr(logic.time, 'time', lambda: now[0])
    bot = AsyncMock()
    # 先有一个旧的直接封禁 pending。
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=False, action=logic.LOOKUP, error='degrade'
    )):
        run(bot, allowed_event('.ops ban 123 旧原因 --permanent'), 'ban 123 旧原因 --permanent')
    assert '即将封禁账号：用户 ID=123' in reply(bot)

    first = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=first):
        run(bot, allowed_event('.ops ban 三坑 第一次原因 --days 7'), 'ban 三坑 第一次原因 --days 7')
    second_data = dict(
        SEARCH_DATA,
        items=[dict(SEARCH_DATA['items'][1])],
        total=1,
        truncated=False,
    )
    with patch.object(logic, 'run_runner', return_value=search_result_for(second_data)) as second:
        run(bot, allowed_event('.ops ban 二号 第二次原因 --days 1'), 'ban 二号 第二次原因 --days 1')
        second.assert_called_once()
        assert second.call_args.args[1] == logic.Request(
            logic.SEARCH, reason='第二次原因', query='二号', days=1, kind=logic.BAN,
        )
    # 新搜索替换旧候选：选中的是第二次搜索的目标 202 与参数；
    # 临时封禁的 expires_at 按选择时当前时间 + 天数计算。
    now[0] += 3600
    run(bot, allowed_event('.ops ban select 1'), 'ban select 1')
    selected_at = BAN_TS + 3600
    preview = reply(bot)
    assert '即将封禁账号：用户 ID=202（昵称：-vVv-三坑地产-二号）' in preview
    assert '原因：第二次原因' in preview
    assert logic.format_timestamp(selected_at + 86400) in preview
    ack = _ban_ack_for(202, '第二次原因', selected_at + 86400, nickname='-vVv-三坑地产-二号')
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.BAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        confirm.assert_called_once()
        assert confirm.call_args.args[1] == logic.Request(
            logic.BAN, 202, '第二次原因',
            expires_at=selected_at + 86400, days=1,
        )
    assert '已封禁账号：-vVv-三坑地产-二号（用户 ID=202）' in reply(bot)
    run(bot, allowed_event('.ops ban select 1'), 'ban select 1')
    assert '没有待选择' in reply(bot)


def _unban_ack_for(uid, reason='申诉通过', nickname='-vVv-三坑地产-夜殇大宝贝'):
    ban = dict(UNBAN_ACK['ban'])
    ban.update({'eims_user_id': uid, 'lift_reason': reason})
    return dict(
        UNBAN_ACK,
        operation_id=f'op-unban-{uid}',
        ban=ban,
        target_profile={
            'eims_user_id': uid,
            'voice_name': nickname,
            'character_name': '夜殇',
        },
    )


def test_unban_nickname_search_select_confirm_and_audit(env):
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result) as search_call:
        run(bot, allowed_event('.ops unban 三坑 申诉通过', user='999999'), 'unban 三坑 申诉通过')
        search_call.assert_called_once_with(
            str(env.runner),
            logic.Request(logic.SEARCH, reason='申诉通过', query='三坑', kind=logic.UNBAN),
            python=sys.executable,
        )
    text = reply(bot)
    assert '1. -vVv-三坑地产-夜殇大宝贝（角色名：夜殇） · 用户 ID=201' in text
    assert '2. -vVv-三坑地产-二号（角色名：二号） · 用户 ID=202' in text
    assert '.ops unban select <序号>' in text and '60 秒' in text
    assert '解封原因：申诉通过' in text
    records = audit_lines(env.audit)
    assert len(records) == 1
    assert records[0]['action'] == 'search' and records[0]['query'] == '三坑'
    assert records[0]['reason'] == '申诉通过' and records[0]['operator_qq'] == '999999'

    # 其他操作人 / 其他群不能使用候选；无权限限制，普通成员即可。
    run(bot, allowed_event('.ops unban select 1', user='123456'), 'unban select 1')
    assert '没有待选择' in reply(bot)
    other = allowed_event('.ops unban select 1', user='999999')
    other.group_id += 1
    before = bot.send.await_count
    run(bot, other, 'unban select 1')
    assert bot.send.await_count == before
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops unban select 9', user='999999'), 'unban select 9')
        not_called.assert_not_called()
    assert '序号无效' in reply(bot) and '.ops unban select <序号>' in reply(bot)
    assert len(audit_lines(env.audit)) == 1

    run(bot, allowed_event('.ops unban select 1', user='999999'), 'unban select 1')
    preview = reply(bot)
    assert '即将解封账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in preview
    assert '原因：申诉通过' in preview
    assert '说明：解封不会恢复已吊销的旧会话与票据。' in preview
    assert '.ops confirm' in preview and '60 秒' in preview
    assert len(audit_lines(env.audit)) == 1
    run(bot, allowed_event('.ops unban select 1', user='999999'), 'unban select 1')
    assert '没有待选择' in reply(bot)

    ack = _unban_ack_for(201)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.UNBAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args == (str(env.runner), logic.Request(logic.UNBAN, 201, '申诉通过'))
        key = kwargs['key']
        assert key.startswith('qqbot-unban-') and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', key)
        assert kwargs['python'] == sys.executable
    text = reply(bot)
    assert '已解封账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=201）' in text
    assert '解封原因：申诉通过' in text and '解封时间：' in text
    assert '说明：解封不会恢复' in text
    records = audit_lines(env.audit)
    assert [r['action'] for r in records] == ['search', logic.UNBAN, logic.UNBAN]
    intent, record = records[1], records[2]
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert intent['user_id'] == 201 and intent['reason'] == '申诉通过'
    assert intent['nickname'] == '-vVv-三坑地产-夜殇大宝贝'
    assert intent['key'] == key and intent['operator_qq'] == '999999'
    assert record['phase'] == 'result' and record['ok'] is True
    assert record['action'] == logic.UNBAN and record['user_id'] == 201
    assert record['ban_id'] == 'ban-uuid-1'
    assert record['result']['operation_id'] == 'op-unban-201'
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)


def test_unban_nickname_quoted_and_generic_select(env):
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result) as search_call:
        run(bot, allowed_event('.ops unban "昵称 带 空格" 申诉 通过'), 'unban "昵称 带 空格" 申诉 通过')
        search_call.assert_called_once_with(
            str(env.runner),
            logic.Request(logic.SEARCH, reason='申诉 通过', query='昵称 带 空格', kind=logic.UNBAN),
            python=sys.executable,
        )
    text = reply(bot)
    assert '.ops unban select <序号>' in text and '解封原因：申诉 通过' in text
    run(bot, allowed_event('.ops select 1'), 'select 1')
    preview = reply(bot)
    assert '即将解封账号：用户 ID=201（昵称：-vVv-三坑地产-夜殇大宝贝）' in preview
    assert '原因：申诉 通过' in preview
    ack = _unban_ack_for(201, reason='申诉 通过')
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.UNBAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        args, kwargs = confirm.call_args
        assert args == (str(env.runner), logic.Request(logic.UNBAN, 201, '申诉 通过'))
        assert kwargs['key'].startswith('qqbot-unban-')
    assert '已解封账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=201）' in reply(bot)


def test_unban_select_cross_action_mismatch_and_replacement(env):
    bot = AsyncMock()
    search_result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops unban 三坑 申诉甲', user='555555'), 'unban 三坑 申诉甲')
    for wrong in ('.ops ban select 1', '.ops dev select 1'):
        run(bot, allowed_event(wrong, user='555555'), wrong[5:])
        assert '没有待选择' in reply(bot)
    run(bot, allowed_event('.ops select 1', user='555555'), 'select 1')
    assert '即将解封账号：用户 ID=201' in reply(bot)

    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops ban 三坑 刷屏 --days 1', user='444444'), 'ban 三坑 刷屏 --days 1')
    run(bot, allowed_event('.ops unban select 1', user='444444'), 'unban select 1')
    assert '没有待选择' in reply(bot)
    run(bot, allowed_event('.ops ban select 1', user='444444'), 'ban select 1')
    assert '即将封禁账号：用户 ID=201' in reply(bot)

    # 新搜索替换旧候选；选择预览替换该操作人的旧 pending。
    direct = logic.RunResult(ok=False, action=logic.LOOKUP, error='degrade')
    with patch.object(logic, 'run_runner', return_value=direct):
        run(bot, allowed_event('.ops unban 123 旧申诉', user='333333'), 'unban 123 旧申诉')
    assert '即将解封账号：用户 ID=123' in reply(bot)
    second_data = dict(
        SEARCH_DATA,
        items=[dict(SEARCH_DATA['items'][1])],
        total=1,
        truncated=False,
    )
    with patch.object(logic, 'run_runner', return_value=search_result):
        run(bot, allowed_event('.ops unban 三坑 第一次申诉', user='333333'), 'unban 三坑 第一次申诉')
    with patch.object(logic, 'run_runner', return_value=search_result_for(second_data)):
        run(bot, allowed_event('.ops unban 二号 第二次申诉', user='333333'), 'unban 二号 第二次申诉')
    run(bot, allowed_event('.ops unban select 1', user='333333'), 'unban select 1')
    preview = reply(bot)
    assert '即将解封账号：用户 ID=202（昵称：-vVv-三坑地产-二号）' in preview
    assert '原因：第二次申诉' in preview
    ack = _unban_ack_for(202, reason='第二次申诉', nickname='-vVv-三坑地产-二号')
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.UNBAN, data=ack
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='333333'), 'confirm')
        assert confirm.call_args.args[1] == logic.Request(logic.UNBAN, 202, '第二次申诉')
    assert '已解封账号：-vVv-三坑地产-二号（用户 ID=202）' in reply(bot)
    run(bot, allowed_event('.ops unban select 1', user='333333'), 'unban select 1')
    assert '没有待选择' in reply(bot)


def test_unban_search_failure_empty_expiry_invalid_and_anonymous(env, monkeypatch):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        for text in (
            '.ops unban 0 原因',
            '.ops unban 2147483648 原因',
            '.ops unban 三坑',
            '.ops unban "unterminated 原因',
            '.ops unban "a b"原因',
            '.ops unban select',
            '.ops unban select 0',
            '.ops unban select 1 2',
        ):
            run(bot, allowed_event(text), text[5:])
            assert reply(bot) == logic.USAGE, text
        run_runner.assert_not_called()
    assert not env.audit.exists()

    failed = logic.RunResult(ok=False, action=logic.SEARCH, error='SSH 连接失败')
    with patch.object(logic, 'run_runner', return_value=failed):
        run(bot, allowed_event('.ops unban 三坑 申诉通过'), 'unban 三坑 申诉通过')
    assert '查询失败：SSH 连接失败' in reply(bot)
    assert audit_lines(env.audit)[-1]['action'] == 'search'
    assert audit_lines(env.audit)[-1]['ok'] is False
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops unban select 1'), 'unban select 1')
        not_called.assert_not_called()
    assert '没有待选择' in reply(bot)

    empty = logic.RunResult(
        ok=True, action=logic.SEARCH,
        data=dict(SEARCH_DATA, items=[], total=0, truncated=False),
    )
    with patch.object(logic, 'run_runner', return_value=empty):
        run(bot, allowed_event('.ops unban 三坑 申诉通过'), 'unban 三坑 申诉通过')
    assert '未找到昵称包含「三坑」' in reply(bot)
    run(bot, allowed_event('.ops unban select 1'), 'unban select 1')
    assert '没有待选择' in reply(bot)

    now = [100.0]
    monkeypatch.setattr(
        plugin, '_SELECTIONS', logic.PendingSelections(ttl=60, clock=lambda: now[0]),
    )
    with patch.object(logic, 'run_runner', return_value=search_result_for(SEARCH_DATA)):
        run(bot, allowed_event('.ops unban 三坑 申诉通过'), 'unban 三坑 申诉通过')
    now[0] += 61
    run(bot, allowed_event('.ops unban select 1'), 'unban select 1')
    assert '没有待选择' in reply(bot)
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, allowed_event('.ops confirm'), 'confirm')
        not_called.assert_not_called()
    assert '没有待确认的操作' in reply(bot)

    from nonebot.adapters.onebot.v11.event import Anonymous
    anon = allowed_event('.ops unban 三坑 申诉通过')
    anon.anonymous = Anonymous(id=80000000, name='匿名', flag='anon')
    with patch.object(logic, 'run_runner') as not_called:
        run(bot, anon, 'unban 三坑 申诉通过')
        run(bot, allowed_event('.ops unban select 1', user='80000000'), 'unban select 1')
        not_called.assert_not_called()
    assert '匿名消息' in reply(bot)


IP_TS = BAN_TS
IPBAN_ACK = {
    'ok': True,
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-ban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-ipban-1',
    'entry': {
        'ban_id': 'ipban-uuid-1',
        'target': '203.0.113.0/24',
        'family': 'ipv4',
        'scope': 'cidr',
        'prefixlen': 24,
        'mode': 'temporary',
        'reason': '端口扫描',
        'created_at': IP_TS,
        'expires_at': IP_TS + 24 * 3600,
        'lifted_at': None,
        'managed_by': 'qqbot',
        'source': 'qqbot',
        'created_by': {'type': 'ssh', 'id': '1001'},
        'requested_by': 'qq-999999',
    },
}
IPBAN_PERM_ACK = dict(
    IPBAN_ACK,
    operation_id='op-ipban-2',
    entry=dict(
        IPBAN_ACK['entry'],
        ban_id='ipban-uuid-2',
        target='203.0.113.10',
        scope='ip',
        prefixlen=32,
        mode='permanent',
        reason='永久原因',
        expires_at=None,
    ),
)
IPUNBAN_ACK = dict(
    IPBAN_ACK,
    action='ip-unban',
    operation_id='op-ipunban-1',
    entry=dict(
        IPBAN_ACK['entry'],
        ban_id='ipban-uuid-3',
        lifted_at=IP_TS + 3600,
        lifted_by={'type': 'ssh', 'id': '1001'},
        lift_reason='误报',
    ),
)
IPBAN_LIST_ACK = {
    'ok': True,
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-ban-list',
    'outcome': 'ok',
    'items': [
        dict(IPBAN_PERM_ACK['entry']),
        dict(IPBAN_ACK['entry']),
        dict(
            IPUNBAN_ACK['entry'],
            target='2001:db8::1',
            family='ipv6',
            scope='ip',
            prefixlen=128,
        ),
    ],
    'total': 3,
    'active_only': False,
}


def test_ipban_preview_confirm_and_audit_regular_member(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(IP_TS))
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as no_runner:
        run(bot, allowed_event('.ops ipban 203.0.113.0/24 端口扫描 --hours 24', user='999999'), 'ipban 203.0.113.0/24 端口扫描 --hours 24')
        no_runner.assert_not_called()
    preview = reply(bot)
    assert '即将封禁 IP：203.0.113.0/24（IPv4 CIDR，/24）' in preview
    assert '原因：端口扫描' in preview
    assert '封禁模式：临时封禁（24 小时）' in preview
    assert '到期时间：' in preview and 'UTC' in preview and '本地' in preview
    assert logic.format_timestamp(IP_TS + 24 * 3600) in preview
    assert '.ops confirm' in preview and '60 秒' in preview
    assert not env.audit.exists()

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN, data=IPBAN_ACK
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        confirm.assert_called_once()
        args, kwargs = confirm.call_args
        assert args == (
            str(env.runner),
            logic.Request(
                logic.IPBAN, reason='端口扫描', expires_at=IP_TS + 24 * 3600,
                mode='temporary', hours=24, target='203.0.113.0/24',
                scope='cidr', prefix=24,
            ),
        )
        key = kwargs['key']
        assert key.startswith('qqbot-ipban-') and re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', key)
        assert kwargs['python'] == sys.executable
        assert kwargs['requested_by'] == 'qq-999999'
    text = reply(bot)
    assert '已封禁 IP：203.0.113.0/24（IPv4 CIDR，/24）' in text
    assert '封禁原因：端口扫描' in text and '封禁模式：临时封禁（24 小时）' in text
    assert '封禁 ID：ipban-uuid-1' in text and '操作 ID：op-ipban-1' in text
    records = audit_lines(env.audit)
    assert len(records) == 2
    intent, record = records
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert intent['action'] == logic.IPBAN and intent['operator_qq'] == '999999'
    assert intent['target'] == '203.0.113.0/24'
    assert intent['scope'] == 'cidr' and intent['prefix'] == 24
    assert intent['mode'] == 'temporary' and intent['duration'] == '24h'
    assert intent['expires_at'] == IP_TS + 24 * 3600 and intent['permanent'] is False
    assert intent['reason'] == '端口扫描' and intent['key'] == key
    assert record['phase'] == 'result' and record['ok'] is True
    assert record['ban_id'] == 'ipban-uuid-1'
    assert record['operation_id'] == 'op-ipban-1' and record['outcome'] == 'applied'
    assert record['result']['ban_id'] == 'ipban-uuid-1'
    assert record['result']['operation_id'] == 'op-ipban-1'
    assert record['result']['outcome'] == 'applied'
    assert record['key'] == key and record['operator_qq'] == '999999'

    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)

    # 直接解封 IP/CIDR：预览 + 确认。
    with patch.object(logic, 'run_runner') as no_runner:
        run(bot, allowed_event('.ops ipunban 203.0.113.0/24 误报', user='999999'), 'ipunban 203.0.113.0/24 误报')
        no_runner.assert_not_called()
    preview = reply(bot)
    assert '即将解封 IP：203.0.113.0/24（IPv4 CIDR，/24）' in preview
    assert '原因：误报' in preview and '仅解封由 qqbot 创建的条目' in preview
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPUNBAN, data=IPUNBAN_ACK
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='999999'), 'confirm')
        args, kwargs = confirm.call_args
        assert args == (
            str(env.runner),
            logic.Request(
                logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
                scope='cidr', prefix=24,
            ),
        )
        assert kwargs['key'].startswith('qqbot-ipunban-')
        assert kwargs['requested_by'] == 'qq-999999'
    text = reply(bot)
    assert '已解封 IP：203.0.113.0/24（IPv4 CIDR，/24）' in text
    assert '解封原因：误报' in text and '解封时间：' in text
    records = audit_lines(env.audit)
    assert records[-1]['action'] == logic.IPUNBAN and records[-1]['ok'] is True
    assert records[-1]['target'] == '203.0.113.0/24'
    assert records[-1]['ban_id'] == 'ipban-uuid-3'
    assert records[-1]['operation_id'] == 'op-ipunban-1'


def test_ipban_permanent_days_and_list(env, monkeypatch):
    monkeypatch.setattr(logic.time, 'time', lambda: float(IP_TS))
    bot = AsyncMock()
    run(bot, allowed_event('.ops ipban 203.0.113.10 永久原因 --permanent', user='888888'), 'ipban 203.0.113.10 永久原因 --permanent')
    preview = reply(bot)
    assert '即将封禁 IP：203.0.113.10（IPv4 单 IP，/32）' in preview
    assert '封禁模式：永久封禁' in preview and '到期时间：永久' in preview
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN, data=IPBAN_PERM_ACK
    )) as confirm:
        run(bot, allowed_event('.ops confirm', user='888888'), 'confirm')
        assert confirm.call_args.args[1] == logic.Request(
            logic.IPBAN, reason='永久原因', permanent=True, mode='permanent',
            target='203.0.113.10', scope='ip', prefix=32,
        )
    assert '封禁模式：永久封禁' in reply(bot) and '封禁期限：永久' in reply(bot)
    intent = audit_lines(env.audit)[-2]
    assert intent['mode'] == 'permanent' and intent['duration'] == 'permanent'
    assert intent['expires_at'] is None and intent['permanent'] is True

    run(bot, allowed_event('.ops ipban 203.0.113.0/24 两天 --days 2', user='888888'), 'ipban 203.0.113.0/24 两天 --days 2')
    preview = reply(bot)
    assert '封禁模式：临时封禁（2 天）' in preview
    assert logic.format_timestamp(IP_TS + 2 * 86400) in preview

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN_LIST, data=IPBAN_LIST_ACK
    )) as listed:
        run(bot, allowed_event('.ops ipban list', user='888888'), 'ipban list')
        listed.assert_called_once_with(
            str(env.runner), logic.Request(logic.IPBAN_LIST), python=sys.executable,
        )
    text = reply(bot)
    assert 'IP 封禁记录（共 3 条，含已解封/已到期）：' in text
    assert '1. 203.0.113.10（IPv4 单 IP，/32） · 永久封禁（生效中）' in text
    assert '2. 203.0.113.0/24（IPv4 CIDR，/24） · 临时封禁（至 ' in text
    assert '3. 2001:db8::1（IPv6 单 IP，/128） · 已解封（' in text
    assert 'managed_by=qqbot' in text and 'source=qqbot' in text
    assert 'requested_by=qq-999999' in text
    records = audit_lines(env.audit)
    assert records[-1]['action'] == logic.IPBAN_LIST and records[-1]['ok'] is True
    assert records[-1]['result'] == {'outcome': 'ok', 'total': 3, 'active_only': False}

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN_LIST, data=IPBAN_LIST_ACK
    )) as listed:
        run(bot, allowed_event('.ops ipban list 203.0.113.10', user='888888'), 'ipban list 203.0.113.10')
        listed.assert_called_once_with(
            str(env.runner),
            logic.Request(
                logic.IPBAN_LIST, target='203.0.113.10', scope='ip', prefix=32,
            ),
            python=sys.executable,
        )
    assert 'IP 封禁记录（目标 203.0.113.10，共 3 条' in reply(bot)
    last = audit_lines(env.audit)[-1]
    assert last['target'] == '203.0.113.10' and last['scope'] == 'ip' and last['prefix'] == 32

    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=False, action=logic.IPBAN_LIST, error='连接失败'
    )):
        run(bot, allowed_event('.ops ipban list'), 'ipban list')
    assert '查询失败：连接失败' in reply(bot)

    monkeypatch.setattr(plugin, '_SLOT', SimpleNamespace(locked=lambda: True))
    with patch.object(logic, 'run_runner') as blocked:
        run(bot, allowed_event('.ops ipban list'), 'ipban list')
        blocked.assert_not_called()
    assert '正在执行' in reply(bot)


def test_ip_commands_retry_rejected_and_intent_failure(env, monkeypatch):
    now = [float(IP_TS)]
    monkeypatch.setattr(logic.time, 'time', lambda: now[0])
    monkeypatch.setattr(
        plugin, '_PENDING', logic.PendingConfirms(ttl=60, retry_ttl=600, clock=lambda: now[0]),
    )
    bot = AsyncMock()
    run(bot, allowed_event('.ops ipban 203.0.113.0/24 端口扫描 --hours 1', user='777777'), 'ipban 203.0.113.0/24 端口扫描 --hours 1')
    expected_request = logic.Request(
        logic.IPBAN, reason='端口扫描', expires_at=IP_TS + 3600,
        mode='temporary', hours=1, target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    uncertain = logic.RunResult(
        ok=False, action=logic.IPBAN, error='请求超时或结果未知', uncertain=True,
        data={'outcome': 'unknown'},
    )
    keys = []
    with patch.object(logic, 'run_runner', return_value=uncertain) as first:
        run(bot, allowed_event('.ops confirm', user='777777'), 'confirm')
        keys.append(first.call_args.kwargs['key'])
        assert first.call_args.args[1] == expected_request
    text = reply(bot)
    assert '结果未知' in text and f'复用原操作键 {keys[0]}' in text
    assert '.ops ipban list 203.0.113.0/24' in text
    assert len(audit_lines(env.audit)) == 2

    now[0] += 300
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN, data=IPBAN_ACK
    )) as second:
        run(bot, allowed_event('.ops confirm', user='777777'), 'confirm')
        keys.append(second.call_args.kwargs['key'])
        assert second.call_args.args[1] == expected_request
    assert keys[0] == keys[1]
    records = audit_lines(env.audit)
    assert [r['phase'] for r in records] == ['intent', 'result', 'intent', 'result']
    assert all(r['key'] == keys[0] for r in records)

    # rejected 不自动重试并清除 pending。
    run(bot, allowed_event('.ops ipunban 203.0.113.0/24 误报', user='777777'), 'ipunban 203.0.113.0/24 误报')
    rejected = logic.RunResult(
        ok=False, action=logic.IPUNBAN, error='该封禁条目非 qqbot 创建，不能通过此处解封',
        data={
            'ok': False, 'outcome': 'rejected',
            'error_code': 'IP_NOT_QQBOT_MANAGED',
        },
        uncertain=False,
    )
    with patch.object(logic, 'run_runner', return_value=rejected):
        run(bot, allowed_event('.ops confirm', user='777777'), 'confirm')
    text = reply(bot)
    assert text.startswith('操作未完成：该封禁条目非 qqbot 创建')
    assert '复用原操作键' not in text
    last = audit_lines(env.audit)[-1]
    assert last['ok'] is False and last['result']['outcome'] == 'rejected'
    assert last['result']['error_code'] == 'IP_NOT_QQBOT_MANAGED'
    assert last['outcome'] == 'rejected' and last['error_code'] == 'IP_NOT_QQBOT_MANAGED'
    with patch.object(logic, 'run_runner') as again:
        run(bot, allowed_event('.ops confirm', user='777777'), 'confirm')
        again.assert_not_called()
    assert '没有待确认的操作' in reply(bot)

    # intent 审计写失败阻断执行并保留 pending。
    run(bot, allowed_event('.ops ipban 203.0.113.10 刷屏 --permanent', user='666666'), 'ipban 203.0.113.10 刷屏 --permanent')
    with patch.object(logic, 'run_runner') as run_runner, \
            patch.object(logic, 'write_audit', side_effect=OSError('disk full')):
        run(bot, allowed_event('.ops confirm', user='666666'), 'confirm')
        run_runner.assert_not_called()
    assert '操作未执行' in reply(bot)
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN, data=IPBAN_PERM_ACK
    )) as run_runner:
        run(bot, allowed_event('.ops confirm', user='666666'), 'confirm')
        run_runner.assert_called_once()
    assert audit_lines(env.audit)[-1]['ok'] is True


def test_ip_commands_invalid_permissions_and_group(env):
    bot = AsyncMock()
    with patch.object(logic, 'run_runner') as run_runner:
        for text in (
            '.ops ipban',
            '.ops ipban 203.0.113.10 原因',
            '.ops ipban 203.0.112.0/23 原因 --hours 1',
            '.ops ipban 203.0.113.1/24 原因 --hours 1',
            '.ops ipban 203.0.113.10 原因 --hours 1 --days 1',
            '.ops ipban 127.0.0.1 原因 --hours 1',
            '.ops ipunban 0 原因',
            '.ops ipunban 203.0.113.10',
            '.ops ipban list 0',
            '.ops ipban list 203.0.112.0/23',
        ):
            run(bot, allowed_event(text), text[5:])
            assert reply(bot) == logic.USAGE, text
        run_runner.assert_not_called()
    assert not env.audit.exists()

    # 非允许群与私聊静默。
    with patch.object(logic, 'run_runner') as run_runner:
        other = allowed_event('.ops ipban 203.0.113.10 原因 --hours 1')
        other.group_id += 1
        run(bot, other, 'ipban 203.0.113.10 原因 --hours 1')
        run(bot, private_event('.ops ipunban 203.0.113.10 误报', user='123456'), 'ipunban 203.0.113.10 误报')
        run(bot, private_event('.ops ipban list', user='123456'), 'ipban list')
        assert bot.send.await_count == 10
        # 匿名/80000000 拒绝。
        from nonebot.adapters.onebot.v11.event import Anonymous
        anon = allowed_event('.ops ipban 203.0.113.10 原因 --hours 1')
        anon.anonymous = Anonymous(id=80000000, name='匿名', flag='anon')
        run(bot, anon, 'ipban 203.0.113.10 原因 --hours 1')
        assert '匿名消息' in reply(bot)
        run(bot, allowed_event('.ops ipunban 203.0.113.10 误报', user='80000000'), 'ipunban 203.0.113.10 误报')
        assert '匿名消息' in reply(bot)
        run(bot, allowed_event('.ops ipban list', user='80000000'), 'ipban list')
        assert '匿名消息' in reply(bot)
        run_runner.assert_not_called()
    assert not env.audit.exists()


def test_ip_list_legacy_host_manual_and_rejected_error_logging(env):
    bot = AsyncMock()
    legacy_v4 = {
        'ban_id': 'legacy-v4',
        'target': '203.0.113.10/32',
        'family': 'ipv4',
        'scope': 'cidr',
        'prefixlen': 32,
        'mode': 'permanent',
        'reason': '',
        'created_at': IP_TS,
        'expires_at': None,
        'lifted_at': None,
        'managed_by': 'host-manual',
        'source': 'host-manual',
        'created_by': {'type': 'host', 'id': 'security'},
    }
    legacy_list = {
        'ok': True,
        'protocol': 'ybb-ip-ban-v1',
        'action': 'ip-ban-list',
        'outcome': 'ok',
        'items': [legacy_v4],
        'total': 1,
        'active_only': False,
    }
    with patch.object(logic, 'run_runner', return_value=logic.RunResult(
        ok=True, action=logic.IPBAN_LIST, data=legacy_list
    )):
        run(bot, allowed_event('.ops ipban list', user='888888'), 'ipban list')
    text = reply(bot)
    assert '203.0.113.10（IPv4 单 IP，/32） · 永久封禁（生效中）' in text
    assert '原因：（空）' in text and 'managed_by=host-manual' in text
    assert audit_lines(env.audit)[-1]['ok'] is True

    # helper 英文 rejected 文案经 error_code 映射中文展示，原文只进脱敏本地日志。
    run(bot, allowed_event('.ops ipunban 203.0.113.0/24 误报', user='888888'), 'ipunban 203.0.113.0/24 误报')
    rejected = logic.RunResult(
        ok=False, action=logic.IPUNBAN,
        error='该封禁条目非 qqbot 创建，不能通过此处解封',
        data={
            'ok': False, 'outcome': 'rejected',
            'error_code': 'IP_NOT_QQBOT_MANAGED',
            'error': 'entry is not managed by qqbot',
        },
        uncertain=False,
    )
    with patch.object(plugin, 'logger') as mock_logger,             patch.object(logic, 'run_runner', return_value=rejected):
        run(bot, allowed_event('.ops confirm', user='888888'), 'confirm')
    text = reply(bot)
    assert text.startswith('操作未完成：该封禁条目非 qqbot 创建，不能通过此处解封')
    assert 'entry is not managed' not in text
    logged = '\n'.join(str(call) for call in mock_logger.warning.call_args_list)
    assert '业务错误原文' in logged and 'entry is not managed by qqbot' in logged
    assert audit_lines(env.audit)[-1]['result']['error_code'] == 'IP_NOT_QQBOT_MANAGED'
    assert audit_lines(env.audit)[-1]['error_code'] == 'IP_NOT_QQBOT_MANAGED'
