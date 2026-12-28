"""Ybbubble-Ops 纯逻辑单测：指令解析、runner 调用/返回校验、审计与待确认。"""
from __future__ import annotations

import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ybbubble_ops_logic as logic  # noqa: E402

LIST_DATA = {'ok': True, 'items': [123, 456], 'revision': 3, 'gate_enabled': True}

ACK = {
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
    'voice_name': '-vVv-三坑地产-夜殇大宝贝',
    'character_name': '夜殇',
}
PROFILE_456 = {
    'eims_user_id': 456,
    'voice_name': '-vVv-三坑地产-二号',
    'character_name': '二号',
}


def test_limits_and_group_config():
    assert logic.MAX_USER_ID == 2_147_483_647
    assert logic.MAX_REASON_LENGTH == 200
    assert logic.CONFIRM_TTL_SECONDS == 60
    assert logic.RETRY_TTL_SECONDS == 600
    assert logic.parse_allowed_group('123456789') == 123456789
    for bad in ('', 'abc', '012345', '1234', '123456789012345678901', '-123456789'):
        assert logic.parse_allowed_group(bad) is None, bad


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        ('dev list', logic.Request(logic.LIST)),
        ('DEV SHOW', logic.Request(logic.LIST)),
        (' dev 查看 ', logic.Request(logic.LIST)),
        ('dev add 123 客户端联调', logic.Request(logic.GRANT, 123, '客户端联调')),
        ('dev grant 2147483647 边界', logic.Request(logic.GRANT, 2147483647, '边界')),
        ('dev 添加 1 原因', logic.Request(logic.GRANT, 1, '原因')),
        ('dev remove 42 联调 结束  多空格', logic.Request(logic.REVOKE, 42, '联调 结束  多空格')),
        ('dev add 123 x extra tokens are fine reason',
         logic.Request(logic.GRANT, 123, 'x extra tokens are fine reason')),
        ('dev revoke 2 联调结束', logic.Request(logic.REVOKE, 2, '联调结束')),
        ('dev 移除 3 原因', logic.Request(logic.REVOKE, 3, '原因')),
        ('dev confirm', logic.Request(logic.CONFIRM)),
        ('dev 确认', logic.Request(logic.CONFIRM)),
        ('dev add 三坑 客户端联调', logic.Request(logic.SEARCH, reason='客户端联调', query='三坑')),
        ('dev add "昵称 带 空格" 联调', logic.Request(logic.SEARCH, reason='联调', query='昵称 带 空格')),
        ('dev add "12345" 昵称数字', logic.Request(logic.SEARCH, reason='昵称数字', query='12345')),
        ('dev select 1', logic.Request(logic.SELECT, index=1)),
        ('dev 选择 2', logic.Request(logic.SELECT, index=2)),
    ],
)
def test_parse_commands(raw, expected):
    assert logic.parse_command(raw) == expected


@pytest.mark.parametrize(
    'raw',
    [
        '', 'dev', 'dev list extra', 'dev show 123', 'dev confirm now',
        'dev add', 'dev add 123', 'dev add 123  ', 'dev add 0 x',
        'dev add 01 x', 'dev add 2147483648 x',
        'dev add -1 x', 'dev add 123 ' + 'x' * 201, 'dev add 123 a\x00b',
        'dev add 123 a\nb', 'dev add 123 a\rb', 'dev add 123 a\tb',
        'dev add 123 a\u2028b', 'dev add 123 a\u0085b',
        'dev add "" x', 'dev add "unterminated 原因', 'dev add "a b"x 原因',
        'dev add "' + 'x' * 65 + '" 原因', 'dev add abc',
        'dev remove abc x', 'dev remove "123" x',
        'dev select', 'dev select 0', 'dev select 01', 'dev select abc',
        'dev select 1 2', 'dev select 1000',
        'list', 'other dev list', 'dev unknown 123 x', 'dev 添加 123',
    ],
)
def test_parse_rejects_invalid(raw):
    assert logic.parse_command(raw) is None


def test_reason_boundaries_and_strip():
    assert logic.parse_command('dev add 123 ' + 'a' * 200) == logic.Request(
        logic.GRANT, 123, 'a' * 200
    )
    assert logic.parse_command('dev add 123   ' + 'a' * 200 + '   ') == logic.Request(
        logic.GRANT, 123, 'a' * 200
    )
    assert logic.parse_command('dev add 123 ' + 'a' * 201) is None


def test_runner_config_error(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text('# fake\n', encoding='utf-8')
    assert logic.config_error('', '123456789') == '未配置 QQBOT_OPS_RUNNER'
    assert logic.runner_error('relative/runner.py') == 'QQBOT_OPS_RUNNER 必须是存在的绝对 .py 路径'
    assert logic.runner_error(str(tmp_path / 'missing.py')) == 'QQBOT_OPS_RUNNER 必须是存在的绝对 .py 路径'
    assert logic.runner_error(str(tmp_path / 'not-py.txt')) == 'QQBOT_OPS_RUNNER 必须是存在的绝对 .py 路径'
    assert logic.config_error(str(runner), '') == '未配置有效的 QQBOT_OPS_ALLOWED_GROUP'
    assert logic.config_error(str(runner), '123456789') is None
    assert logic.config_error(str(runner), '123456789', 'python3') is None


def test_build_runner_argv():
    runner = '/opt/qqbot/local/runner.py'
    assert logic.build_runner_argv('/usr/bin/python3', runner, logic.Request(logic.LIST)) == [
        '/usr/bin/python3', '-I', runner, 'list',
    ]
    assert logic.build_runner_argv(
        '/usr/bin/python3', runner, logic.Request(logic.SEARCH, reason='调节', query='三坑')
    ) == ['/usr/bin/python3', '-I', runner, 'search', '三坑']
    assert logic.build_runner_argv(
        '/usr/bin/python3', runner, logic.Request(logic.LOOKUP, 123)
    ) == ['/usr/bin/python3', '-I', runner, 'lookup', '123']
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LOOKUP))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LOOKUP, 0))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LOOKUP, 123, 'x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LOOKUP, 123, query='x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LOOKUP, 123, index=1))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.SEARCH, query=' '))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LIST, 123, 'x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LIST, query='x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.LIST, index=1))
    request = logic.Request(logic.GRANT, 123, '客户端联调; $(id)')
    assert logic.build_runner_argv('py', runner, request, key='qqbot-grant-1') == [
        'py', '-I', runner, 'grant', '123', '客户端联调; $(id)', 'qqbot-grant-1',
    ]
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, request)  # 缺少 key
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, request, key='bad key')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.REVOKE, 0, 'x'), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.REVOKE, 1, ' '), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.CONFIRM))


def test_new_key():
    now = datetime(2026, 12, 26, 8, 9, 10, tzinfo=timezone.utc)
    key = logic.new_key(logic.GRANT, now=now, token='abc123')
    assert key == 'qqbot-grant-20261226T080910Z-abc123'
    assert len(key) <= 128
    a, b = logic.new_key(logic.REVOKE), logic.new_key(logic.REVOKE)
    assert a != b and logic._KEY_RE.fullmatch(a) and logic._KEY_RE.fullmatch(b)
    with pytest.raises(ValueError):
        logic.new_key(logic.LIST)


def test_parse_runner_output_list_ok_and_failures():
    ok = logic.parse_runner_output('list', 0, json.dumps(LIST_DATA), '')
    assert ok.ok and ok.data == LIST_DATA and ok.error == ''
    failed = logic.parse_runner_output(
        'list', 1, json.dumps({'ok': False, 'error': '连接失败'}), ''
    )
    assert not failed.ok and failed.error == '连接失败' and failed.uncertain is False
    failed_json = logic.parse_runner_output('list', 0, json.dumps({'ok': False, 'error': '拒绝'}), '')
    assert not failed_json.ok and failed_json.error == '拒绝'
    malformed = dict(LIST_DATA, items=[456, 123])
    assert not logic.parse_runner_output('list', 0, json.dumps(malformed), '').ok
    assert not logic.parse_runner_output('list', 0, json.dumps(dict(LIST_DATA, gate_enabled='yes')), '').ok
    assert not logic.parse_runner_output('list', 0, 'not json', '').ok
    crashed = logic.parse_runner_output('list', 7, '', 'Traceback...')
    assert not crashed.ok and crashed.error == '运维命令执行失败（退出码 7）'
    assert 'Traceback' not in crashed.error and crashed.uncertain is False


def test_parse_runner_output_list_profiles_and_legacy_compatibility():
    data = dict(LIST_DATA, dev_tester_profiles=[PROFILE_123, PROFILE_456])
    ok = logic.parse_runner_output('list', 0, json.dumps(data), '')
    assert ok.ok and ok.data == data and ok.uncertain is False
    # 旧 runner 无 profiles 字段（或显式 null）仍兼容。
    assert logic.parse_runner_output('list', 0, json.dumps(LIST_DATA), '').ok
    assert logic.parse_runner_output(
        'list', 0, json.dumps(dict(LIST_DATA, dev_tester_profiles=None)), ''
    ).ok
    # 昵称资料是可选展示扩展：缺失字段、别名、控制字符或单个坏项都不应让查询失效。
    for tolerated in (
        'not-a-list',
        [PROFILE_123, dict(PROFILE_123)],
        [dict(PROFILE_123, eims_user_id=True)],
        [dict(PROFILE_123, eims_user_id=0)],
        [dict(PROFILE_123, eims_user_id=2_147_483_648)],
        [{'eims_user_id': 123, 'voice_name': '三坑'}],
        [dict(PROFILE_123, voice_name='a\nb')],
        [dict(PROFILE_123, voice_name='x' * 193)],
        [dict(PROFILE_123, character_name='x' * 129)],
        [dict(PROFILE_123, character_name='a\x00b')],
        [dict(PROFILE_123, voice_name=123)],
        [{'eims_user_id': 123, 'nickname': '别名'}],
    ):
        result = logic.parse_runner_output(
            'list', 0, json.dumps(dict(LIST_DATA, dev_tester_profiles=tolerated)), ''
        )
        assert result.ok and result.uncertain is False, tolerated


def test_profile_normalization_missing_fields_aliases_and_control_chars():
    assert logic._profile_from_mapping(
        {'eims_user_id': 123, 'voice_name': 'a\nb'}
    ) == logic.Profile(123, 'a b', '')
    assert logic._profile_from_mapping(
        {'user_id': 123, 'nickname': '别名'}
    ) == logic.Profile(123, '别名', '')
    assert logic._profile_from_mapping(
        {'eims_user_id': 123, 'voice_name': '', 'character_name': '角色\t名'}
    ) == logic.Profile(123, '', '角色 名')
    assert logic._profile_from_mapping(
        {'eims_user_id': 123, 'voice_name': 'x' * 193}
    ) == logic.Profile(123, 'x' * 192, '')
    assert logic._profile_from_mapping(
        {'eims_user_id': 123, 'voice_name': 123, 'character_name': None}
    ) == logic.Profile(123, '', '')
    assert logic._profile_from_mapping({'eims_user_id': 0, 'voice_name': 'x'}) is None
    assert logic._profile_from_mapping({'voice_name': 'x'}) is None
    assert logic._profile_from_mapping('x') is None


def test_parse_runner_output_lookup_success_aliases_and_failures():
    payloads = (
        {'ok': True, 'profile': PROFILE_123},
        {'ok': True, **PROFILE_123},
        {
            'protocol': 'ybb-policy-v1',
            'channel': 'dev',
            'action': 'dev-lookup',
            **PROFILE_123,
        },
        {
            'ok': True,
            'profile': {
                'user_id': 123,
                'nickname': PROFILE_123['voice_name'],
                'character_name': PROFILE_123['character_name'],
            },
        },
        {'ok': True, 'result': PROFILE_123},
        {'ok': True, 'data': PROFILE_123},
    )
    for payload in payloads:
        result = logic.parse_runner_output('lookup', 0, json.dumps(payload), '')
        assert result.ok and result.action == logic.LOOKUP and result.uncertain is False
        profile = logic.lookup_profile(result, 123)
        assert profile == logic.Profile(
            123, PROFILE_123['voice_name'], PROFILE_123['character_name'],
        )
        assert logic.lookup_profile(result, 456) is None
    minimal = logic.parse_runner_output(
        'lookup', 0, json.dumps({
            'ok': True,
            'profile': {'eims_user_id': 123, 'voice_name': '仅昵称'},
        }), '',
    )
    assert minimal.ok and logic.lookup_profile(minimal, 123) == logic.Profile(123, '仅昵称', '')
    dirty = logic.parse_runner_output(
        'lookup', 0, json.dumps({
            'ok': True,
            'profile': {
                'user_id': 123,
                'nickname': '换\n行',
                'character_name': 'a\x00b',
            },
        }), '',
    )
    assert dirty.ok and logic.lookup_profile(dirty, 123) == logic.Profile(123, '换 行', 'a b')
    for bad in (
        {'ok': True},
        {'ok': True, 'profile': None},
        {'ok': True, 'profile': {'eims_user_id': False, 'voice_name': '仅昵称'}},
        {'ok': True, 'profile': {'eims_user_id': 0, 'voice_name': '仅昵称'}},
        {'ok': False, 'error': '不支持 lookup', **PROFILE_123},
        {'ok': False, 'error': '旧 runner 不支持 lookup'},
    ):
        result = logic.parse_runner_output('lookup', 0, json.dumps(bad), '')
        assert not result.ok and result.uncertain is False, bad
    nonzero = logic.parse_runner_output('lookup', 1, json.dumps({'ok': True, 'profile': PROFILE_123}), '')
    assert not nonzero.ok and nonzero.uncertain is False
    malformed = logic.parse_runner_output('lookup', 0, 'not json', '')
    assert not malformed.ok and malformed.uncertain is False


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


def test_parse_runner_output_search_validation():
    ok = logic.parse_runner_output('search', 0, json.dumps(SEARCH_DATA), '')
    assert ok.ok and ok.data == SEARCH_DATA and ok.uncertain is False
    for bad in (
        dict(SEARCH_DATA, items='x'),
        dict(SEARCH_DATA, total=1),
        dict(SEARCH_DATA, truncated=True),
        dict(SEARCH_DATA, truncated='no'),
        dict(SEARCH_DATA, items=[dict(SEARCH_DATA['items'][0]), dict(SEARCH_DATA['items'][0])]),
        dict(SEARCH_DATA, items=[dict(SEARCH_DATA['items'][0], user_id=True)]),
        dict(SEARCH_DATA, items=[dict(SEARCH_DATA['items'][0], eligible='yes')]),
        dict(SEARCH_DATA, items=[dict(SEARCH_DATA['items'][0], nickname='a\nb')]),
    ):
        result = logic.parse_runner_output('search', 0, json.dumps(bad), '')
        assert not result.ok and result.uncertain is False
    failed = logic.parse_runner_output(
        'search', 1, json.dumps({'ok': False, 'error': '连接失败'}), ''
    )
    assert not failed.ok and failed.error == '连接失败' and failed.uncertain is False


def test_parse_runner_output_mutation_ok_superseded_and_failures():
    ok = logic.parse_runner_output('grant', 0, json.dumps(ACK), '')
    assert ok.ok and not ok.superseded and ok.data == ACK
    superseded = dict(ACK, superseded=True)
    res = logic.parse_runner_output('revoke', 0, json.dumps(superseded), '')
    assert res.ok and res.superseded
    bad = logic.parse_runner_output('grant', 0, json.dumps(dict(ACK, operation_id='')), '')
    assert not bad.ok and bad.uncertain is True
    nonzero = logic.parse_runner_output('grant', 1, json.dumps(ACK), '')
    assert not nonzero.ok and nonzero.uncertain is True
    err = logic.parse_runner_output(
        'grant', 1, json.dumps({'ok': False, 'error': '连接中断', 'uncertain': True}), 'hint'
    )
    assert not err.ok and err.error == '连接中断' and err.uncertain is True
    assert err.raw_stderr == 'hint'
    rejected = logic.parse_runner_output(
        'revoke', 0, json.dumps({'ok': False, 'error': '策略已变化', 'uncertain': False}), ''
    )
    assert not rejected.ok and rejected.uncertain is False


def test_parse_runner_output_mutation_profiles_and_target_profile():
    ack = dict(
        ACK,
        target_profile=PROFILE_123,
        dev_tester_profiles=[PROFILE_123],
    )
    ok = logic.parse_runner_output('grant', 0, json.dumps(ack), '')
    assert ok.ok and ok.data == ack and ok.uncertain is False
    assert logic.target_nickname(ok, 123) == PROFILE_123['voice_name']
    assert logic.target_nickname(ok, 456) == ''
    assert logic.target_nickname(ok, 123, fallback='备用昵称') == PROFILE_123['voice_name']
    legacy = logic.parse_runner_output('revoke', 0, json.dumps(ACK), '')
    assert legacy.ok and logic.target_nickname(legacy, 123, fallback='备用') == '备用'
    # profiles/target_profile 是可选展示字段：缺失字段、别名、控制字符或坏项不应把成功变更判成 uncertain。
    for tolerated in (
        dict(ACK, target_profile='x'),
        dict(ACK, target_profile=None, dev_tester_profiles='x'),
        dict(ACK, target_profile=dict(PROFILE_123, eims_user_id=0)),
        dict(ACK, target_profile=dict(PROFILE_123, voice_name='a\nb')),
        dict(ACK, dev_tester_profiles=[PROFILE_123, dict(PROFILE_123)]),
        dict(ACK, dev_tester_profiles=[{'eims_user_id': 123, 'voice_name': 'x'}]),
        dict(ACK, target_profile={'user_id': 123, 'nickname': '别名'}),
        dict(ACK, dev_tester_profiles=[{'user_id': 123, 'nickname': '别名'}]),
    ):
        result = logic.parse_runner_output('grant', 0, json.dumps(tolerated), '')
        assert result.ok and result.uncertain is False, tolerated
    dirty = dict(
        ACK,
        target_profile={'eims_user_id': 123, 'voice_name': '昵称\n一'},
    )
    cleaned = logic.parse_runner_output('grant', 0, json.dumps(dirty), '')
    assert cleaned.ok and logic.target_nickname(cleaned, 123) == '昵称 一'
    missing_char = dict(ACK, target_profile={'eims_user_id': 123, 'voice_name': '仅昵称'})
    missing_result = logic.parse_runner_output('revoke', 0, json.dumps(missing_char), '')
    assert missing_result.ok and logic.target_nickname(missing_result, 123) == '仅昵称'


FAKE_OK = '''import json, sys
args = sys.argv[1:]
if args and args[0] == 'list':
    print(json.dumps(LIST_DATA))
else:
    ack = dict(ACK)
    ack['operation_id'] = json.dumps(args, ensure_ascii=False)
    print(json.dumps(ack, ensure_ascii=False))
'''.replace('LIST_DATA', repr(LIST_DATA)).replace('ACK', repr(ACK))

FAKE_ERROR = '''import json, sys
print(json.dumps({"ok": False, "error": "远端连接失败", "uncertain": True}, ensure_ascii=False))
print("raw diagnostics only in stderr", file=sys.stderr)
'''

FAKE_SLEEP = 'import time\ntime.sleep(5)\n'


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body, encoding='utf-8')
    return path


def test_run_runner_invokes_script_without_shell(tmp_path):
    runner = _script(tmp_path, 'fake_runner.py', FAKE_OK)
    res = logic.run_runner(str(runner), logic.Request(logic.LIST), python=sys.executable)
    assert res.ok and res.data == LIST_DATA
    request = logic.Request(logic.GRANT, 123, '联调 --apply --key=evil; $(id) `uname`')
    res = logic.run_runner(
        str(runner), request, key='qqbot-grant-x', python=sys.executable,
    )
    assert res.ok and not res.superseded
    argv = json.loads(res.data['operation_id'])
    assert argv == ['grant', '123', request.reason, 'qqbot-grant-x']


def test_run_runner_error_timeout_and_bad_config(tmp_path):
    err_runner = _script(tmp_path, 'err_runner.py', FAKE_ERROR)
    res = logic.run_runner(str(err_runner), logic.Request(logic.GRANT, 1, 'x'), key='k', python=sys.executable)
    assert not res.ok and res.error == '远端连接失败' and res.uncertain is True
    assert 'raw diagnostics' in res.raw_stderr
    sleep_runner = _script(tmp_path, 'sleep_runner.py', FAKE_SLEEP)
    res = logic.run_runner(
        str(sleep_runner), logic.Request(logic.LIST), python=sys.executable, timeout=0.2,
    )
    assert not res.ok and '超时或结果未知' in res.error and res.uncertain is False
    res = logic.run_runner(
        str(sleep_runner), logic.Request(logic.GRANT, 1, 'x'), key='k',
        python=sys.executable, timeout=0.2,
    )
    assert not res.ok and res.uncertain is True
    res = logic.run_runner(str(tmp_path / 'missing.py'), logic.Request(logic.LIST), python=sys.executable)
    assert not res.ok and 'QQBOT_OPS_RUNNER' in res.error
    good = _script(tmp_path, 'good_runner.py', FAKE_OK)
    res = logic.run_runner(
        str(good), logic.Request(logic.GRANT, 1, 'x'), key='k',
        python='/nonexistent/python-for-test',
    )
    assert not res.ok and '无法启动运维 runner' in res.error


def test_format_list_and_mutations():
    shown = logic.format_list_result(logic.RunResult(ok=True, action=logic.LIST, data=LIST_DATA))
    assert '修订号 3' in shown and '123、456' in shown
    assert '全局开关' not in shown
    closed = logic.format_list_result(
        logic.RunResult(ok=True, action=logic.LIST, data=dict(LIST_DATA, gate_enabled=False))
    )
    assert '全局开关未开启' in closed
    empty = logic.format_list_result(
        logic.RunResult(ok=True, action=logic.LIST, data=dict(LIST_DATA, items=[]))
    )
    assert '（空）' in empty
    assert logic.format_list_result(
        logic.RunResult(ok=False, action=logic.LIST, error='连接失败')
    ) == '查询失败：连接失败'

    request = logic.Request(logic.GRANT, 123, '联调')
    granted = logic.format_mutation_result(
        request, logic.RunResult(ok=True, action=logic.GRANT, data=ACK), 'k1'
    )
    assert '已添加测试账号：用户 ID=123' in granted
    assert '操作 ID：op-1' in granted and '当前名单：123' in granted

    revoked_data = dict(ACK, items=[], revoked_sessions=2, revoked_tickets=1)
    revoked = logic.format_mutation_result(
        logic.Request(logic.REVOKE, 123, '联调结束'),
        logic.RunResult(ok=True, action=logic.REVOKE, data=revoked_data), 'k2',
    )
    assert '已移除测试账号' in revoked
    assert '已撤销活动会话 2 个、票据 1 个' in revoked
    assert '当前名单：（空）' in revoked

    superseded = logic.format_mutation_result(
        request,
        logic.RunResult(ok=True, action=logic.GRANT, data=dict(ACK, superseded=True), superseded=True),
        'k3',
    )
    assert '已被后续变更替代' in superseded and '当前名单：123' in superseded and '操作键：k3' in superseded
    assert '操作 ID：op-1' in superseded and '名单修订号：4（本次写入 4）' in superseded

    failed = logic.format_mutation_result(
        request, logic.RunResult(ok=False, action=logic.GRANT, error='连接失败'), 'k4'
    )
    assert failed == '操作未完成：连接失败'

    uncertain = logic.format_mutation_result(
        request,
        logic.RunResult(ok=False, action=logic.GRANT, error='请求超时或结果未知', uncertain=True),
        'qqbot-grant-x',
    )
    assert uncertain.startswith('操作未完成：请求超时或结果未知')
    assert '600 秒内' in uncertain and '复用原操作键 qqbot-grant-x' in uncertain


def test_format_list_result_profiles_and_fallbacks():
    data = dict(
        LIST_DATA,
        dev_tester_profiles=[
            PROFILE_123,
            {'eims_user_id': 456, 'voice_name': '', 'character_name': '二号'},
        ],
    )
    shown = logic.format_list_result(logic.RunResult(ok=True, action=logic.LIST, data=data))
    assert '测试人员名单（修订号 3）：' in shown
    assert '1. -vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in shown
    assert '2. 二号（用户 ID=456）' in shown
    assert '123、456' not in shown

    # 顺序与 items 不一致时按 eims_user_id 映射；缺 profile 的账号回退 ID。
    partial = dict(LIST_DATA, dev_tester_profiles=[PROFILE_456])
    shown_partial = logic.format_list_result(
        logic.RunResult(ok=True, action=logic.LIST, data=partial)
    )
    assert '1. 用户 ID=123' in shown_partial
    assert '2. -vVv-三坑地产-二号（用户 ID=456）' in shown_partial

    empty_names = dict(
        LIST_DATA,
        items=[456],
        dev_tester_profiles=[{'eims_user_id': 456, 'voice_name': '', 'character_name': ''}],
    )
    shown_empty = logic.format_list_result(
        logic.RunResult(ok=True, action=logic.LIST, data=empty_names)
    )
    assert '1. （无昵称）（用户 ID=456）' in shown_empty

    dirty_and_alias = dict(
        LIST_DATA,
        items=[123],
        dev_tester_profiles=[
            {'user_id': 123, 'nickname': '换\n行', 'character_name': '角色\x00'},
        ],
    )
    shown_dirty = logic.format_list_result(
        logic.RunResult(ok=True, action=logic.LIST, data=dirty_and_alias)
    )
    assert '1. 换 行（用户 ID=123）' in shown_dirty

    # 旧响应无 profiles 保持旧格式。
    legacy = logic.format_list_result(logic.RunResult(ok=True, action=logic.LIST, data=LIST_DATA))
    assert '测试人员名单（修订号 3）：123、456' in legacy


def test_format_mutation_result_profiles_and_fallbacks():
    request = logic.Request(logic.GRANT, 123, '联调')
    ack = dict(ACK, target_profile=PROFILE_123, dev_tester_profiles=[PROFILE_123])
    granted = logic.format_mutation_result(
        request, logic.RunResult(ok=True, action=logic.GRANT, data=ack), 'k1',
    )
    assert '已添加测试账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in granted
    assert '当前名单：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in granted

    # 响应未带 target_profile 时使用预览阶段 lookup 得到的昵称。
    granted_fallback = logic.format_mutation_result(
        request, logic.RunResult(ok=True, action=logic.GRANT, data=ACK), 'k1',
        nickname='合成昵称',
    )
    assert '已添加测试账号：合成昵称（用户 ID=123）' in granted_fallback
    assert '当前名单：123' in granted_fallback

    # 无任何昵称时回退旧格式。
    granted_plain = logic.format_mutation_result(
        request, logic.RunResult(ok=True, action=logic.GRANT, data=ACK), 'k1',
    )
    assert '已添加测试账号：用户 ID=123' in granted_plain

    empty_target = dict(
        ACK,
        target_profile={'eims_user_id': 123, 'voice_name': '', 'character_name': ''},
        dev_tester_profiles=[{'eims_user_id': 123, 'voice_name': '', 'character_name': ''}],
    )
    granted_no_name = logic.format_mutation_result(
        request, logic.RunResult(ok=True, action=logic.GRANT, data=empty_target), 'k1',
    )
    assert '已添加测试账号：用户 ID=123' in granted_no_name
    assert '当前名单：用户 ID=123' in granted_no_name

    other_id_profile = dict(ACK, target_profile=PROFILE_456)
    mismatched = logic.format_mutation_result(
        request,
        logic.RunResult(ok=True, action=logic.GRANT, data=other_id_profile),
        'k1',
        nickname='',
    )
    assert '已添加测试账号：用户 ID=123' in mismatched

    missing_char_and_dirty = dict(
        ACK,
        target_profile={'user_id': 123, 'nickname': '换\n行'},
        dev_tester_profiles=[{'eims_user_id': 123, 'voice_name': '换\n行'}],
    )
    normalized = logic.format_mutation_result(
        request,
        logic.RunResult(ok=True, action=logic.GRANT, data=missing_char_and_dirty),
        'k1',
    )
    assert '已添加测试账号：换 行（用户 ID=123）' in normalized
    assert '当前名单：换 行（用户 ID=123）' in normalized

    superseded_data = dict(
        ACK,
        superseded=True,
        items=[123, 456],
        target_profile=PROFILE_123,
        dev_tester_profiles=[PROFILE_123, PROFILE_456],
    )
    superseded = logic.format_mutation_result(
        request,
        logic.RunResult(ok=True, action=logic.GRANT, data=superseded_data, superseded=True),
        'k3',
    )
    assert '已被后续变更替代' in superseded
    assert '目标账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in superseded
    assert (
        '当前名单：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）、'
        '-vVv-三坑地产-二号（用户 ID=456）'
    ) in superseded

    revoked_data = dict(
        ACK,
        items=[456],
        revision=5,
        written_revision=5,
        revoked_sessions=2,
        revoked_tickets=1,
        operation_id='op-2',
        target_profile=PROFILE_123,
        dev_tester_profiles=[PROFILE_456],
    )
    revoked = logic.format_mutation_result(
        logic.Request(logic.REVOKE, 123, '联调结束'),
        logic.RunResult(ok=True, action=logic.REVOKE, data=revoked_data),
        'k2',
    )
    assert '已移除测试账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in revoked
    assert '已撤销活动会话 2 个、票据 1 个' in revoked
    assert '当前名单：-vVv-三坑地产-二号（用户 ID=456）' in revoked


def test_run_runner_lookup_fake_runner_and_timeout_degrade(tmp_path):
    body = '''import json, sys
assert sys.argv[1] == 'lookup'
uid = int(sys.argv[2])
print(json.dumps({"ok": True, "profile": {
    "eims_user_id": uid, "voice_name": "合成昵称", "character_name": "合成角色"
}}, ensure_ascii=False))
'''
    runner = _script(tmp_path, 'lookup_runner.py', body)
    result = logic.run_runner(
        str(runner), logic.Request(logic.LOOKUP, 123), python=sys.executable,
    )
    assert result.ok and result.action == logic.LOOKUP
    profile = logic.lookup_profile(result, 123)
    assert profile == logic.Profile(123, '合成昵称', '合成角色')
    assert logic.profile_nickname(profile) == '合成昵称'

    legacy = _script(
        tmp_path, 'legacy_runner.py',
        'import json\nprint(json.dumps({"ok": False, "error": "runner 参数无效"}))\n',
    )
    failed = logic.run_runner(
        str(legacy), logic.Request(logic.LOOKUP, 123), python=sys.executable,
    )
    assert not failed.ok and logic.lookup_profile(failed, 123) is None

    sleep_runner = _script(tmp_path, 'sleep_runner.py', FAKE_SLEEP)
    timed_out = logic.run_runner(
        str(sleep_runner), logic.Request(logic.LOOKUP, 123),
        python=sys.executable, timeout=0.2,
    )
    assert not timed_out.ok and timed_out.uncertain is False
    assert logic.lookup_profile(timed_out, 123) is None


def test_format_search_and_selection_text():
    result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    text = logic.format_search_result(result, '三坑', '客户端联调')
    assert '匹配「三坑」的候选账号（共 2 个，显示前 2 个）' in text
    assert '1. -vVv-三坑地产-夜殇大宝贝（角色名：夜殇） · 用户 ID=201' in text
    assert '2. -vVv-三坑地产-二号（角色名：二号） · 用户 ID=202' in text
    assert '已在名单' in text and 'EIMS 未准入' in text
    assert '.ops dev select <序号>' in text and '客户端联调' in text
    truncated = logic.format_search_result(
        logic.RunResult(ok=True, action=logic.SEARCH,
                        data=dict(SEARCH_DATA, total=25, truncated=True)),
        '三坑', '联调',
    )
    assert '仅显示前 2 个' in truncated
    empty = logic.format_search_result(
        logic.RunResult(ok=True, action=logic.SEARCH,
                        data=dict(SEARCH_DATA, items=[], total=0)),
        '无此人', '联调',
    )
    assert empty == '未找到昵称包含「无此人」的 YBBubble 账号，请更换关键字。'
    failed = logic.format_search_result(
        logic.RunResult(ok=False, action=logic.SEARCH, error='连接失败'), 'x', 'y'
    )
    assert failed == '查询失败：连接失败'
    preview = logic.preview_text(logic.Request(logic.GRANT, 201, '联调'), '-vVv-三坑')
    assert '用户 ID=201（昵称：-vVv-三坑）' in preview


def test_pending_selections_ttl_restore_discard_and_isolation():
    now = [100.0]
    pending = logic.PendingSelections(ttl=60, clock=lambda: now[0])
    selection = logic.SearchSelection('三坑', '联调', (SEARCH_DATA['items'][0],))
    pending.put((123456789, '1'), selection)
    pending.put((123456789, '2'), selection)
    assert pending.take((123456789, '1')) == selection
    assert pending.take((123456789, '1')) is None
    assert pending.take((123456789, '999')) is None
    pending.restore((123456789, '1'), selection)
    assert pending.take((123456789, '1')) == selection
    now[0] += 61
    assert pending.take((123456789, '2')) is None
    pending.put((123456789, '3'), selection)
    pending.discard((123456789, '3'))
    assert pending.take((123456789, '3')) is None


def test_preview_text():
    grant = logic.preview_text(logic.Request(logic.GRANT, 123, '联调'))
    assert '即将添加测试账号' in grant and '用户 ID=123' in grant and '60 秒' in grant
    revoke = logic.preview_text(logic.Request(logic.REVOKE, 123, '结束'))
    assert '即将移除' in revoke and '撤销该账号正在使用的活动会话' in revoke
    with pytest.raises(ValueError):
        logic.preview_text(logic.Request(logic.LIST))


def test_audit_record_and_append(tmp_path):
    operator = logic.Operator(qq_id='123456', nickname='小测', card='测试名片')
    request = logic.Request(logic.GRANT, 123, '联调')
    result = logic.RunResult(ok=True, action=logic.GRANT, data=ACK)
    record = logic.audit_record(
        operator, 123456789, logic.GRANT, ok=True,
        request=request, key='qqbot-grant-1', result=result,
    )
    assert record['operator_qq'] == '123456'
    assert record['operator_nickname'] == '小测'
    assert record['operator_card'] == '测试名片'
    assert record['group_id'] == 123456789
    assert record['phase'] == 'result' and record['ok'] is True
    assert record['action'] == logic.GRANT
    assert record['user_id'] == 123 and record['reason'] == '联调'
    assert record['key'] == 'qqbot-grant-1'
    assert record['query'] is None
    assert record['result']['operation_id'] == 'op-1'
    assert record['result']['items'] == [123]

    search_request = logic.Request(logic.SEARCH, reason='联调', query='三坑')
    search_record = logic.audit_record(
        operator, 123456789, 'search', ok=True,
        request=search_request,
        result=logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA),
    )
    assert search_record['action'] == 'search' and search_record['query'] == '三坑'
    assert search_record['user_id'] is None and search_record['result'] == {
        'total': 2, 'truncated': False, 'gate_enabled': True,
    }

    target = tmp_path / 'audit' / 'ops.jsonl'
    logic.write_audit(record, target)
    logic.write_audit(dict(record, action='list', ok=False, error='超时'), target)
    lines = target.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 2
    first, second = (json.loads(line) for line in lines)
    assert first['operator_qq'] == '123456' and first['operator_nickname'] == '小测'
    assert second['action'] == 'list' and second['error'] == '超时'
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


def test_audit_record_intent_and_clean_operator_and_line_separators(tmp_path):
    operator = logic.Operator('1', '昵称\n伪造', '名片\u2028')
    intent = logic.audit_record(
        operator, 123456789, logic.GRANT, ok=None,
        request=logic.Request(logic.GRANT, 123, '联调'), key='k1', phase='intent',
    )
    assert intent['phase'] == 'intent' and intent['ok'] is None
    assert '\n' not in intent['operator_nickname'] and intent['operator_nickname'].startswith('昵称')
    assert '\u2028' not in intent['operator_card']
    assert logic.clean_display('a\u2028b\x00c') == 'a b c'

    target = tmp_path / 'audit.jsonl'
    target.write_text('', encoding='utf-8')
    os.chmod(target, 0o644)
    logic.write_audit({'note': 'a\u2028b\u2029c\u0085d'}, target)
    raw = target.read_text(encoding='utf-8')
    assert raw.count('\n') == 1 and raw.endswith('\n')
    assert len(raw.splitlines()) == 1
    assert json.loads(raw)['note'] == 'a\u2028b\u2029c\u0085d'
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


def test_audit_record_nickname_and_profile_resolution():
    operator = logic.Operator(qq_id='123456', nickname='小测', card='测试名片')
    request = logic.Request(logic.GRANT, 123, '联调')
    with_nickname = logic.audit_record(
        operator, 123456789, logic.GRANT, ok=None, request=request,
        key='k1', phase='intent', nickname='三坑',
    )
    assert with_nickname['nickname'] == '三坑'
    ack = dict(ACK, target_profile=PROFILE_123)
    from_profile = logic.audit_record(
        operator, 123456789, logic.GRANT, ok=True, request=request,
        key='k1', result=logic.RunResult(ok=True, action=logic.GRANT, data=ack),
    )
    assert from_profile['nickname'] == PROFILE_123['voice_name']
    without = logic.audit_record(
        operator, 123456789, logic.GRANT, ok=True, request=request,
        key='k1', result=logic.RunResult(ok=True, action=logic.GRANT, data=ACK),
    )
    assert without['nickname'] is None


def test_pending_confirms_ttl_restore_and_isolation():
    now = [100.0]
    pending = logic.PendingConfirms(ttl=60, retry_ttl=600, clock=lambda: now[0])
    request = logic.Request(logic.GRANT, 123, '联调')
    pending.put((123456789, '1'), request)
    pending.put((123456789, '2'), logic.Request(logic.REVOKE, 456, '结束'))
    op = pending.take((123456789, '1'))
    assert op == logic.PendingOperation(request) and op.key is None
    assert pending.take((123456789, '1')) is None
    assert pending.take((123456789, '999')) is None
    now[0] += 61
    assert pending.take((123456789, '2')) is None

    now[0] = 200.0
    pending.put((123456789, '3'), request, nickname='合成昵称')
    op = pending.take((123456789, '3'))
    op.key = 'qqbot-grant-k'
    assert op.nickname == '合成昵称'
    pending.restore((123456789, '3'), op)
    now[0] += 300
    retried = pending.take((123456789, '3'))
    assert retried is not None and retried.key == 'qqbot-grant-k'
    assert retried.nickname == '合成昵称'
    pending.restore((123456789, '3'), retried)
    now[0] += 601
    assert pending.take((123456789, '3')) is None
