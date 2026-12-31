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


# ---------------------------------------------------------------------------
# 账号封禁（.ops ban / unban / ban list）纯逻辑测试
# ---------------------------------------------------------------------------

FIXED_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
FIXED_TS = int(FIXED_NOW.timestamp())

BAN_DATA = {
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
        'created_at': FIXED_TS,
        'expires_at': FIXED_TS + 7 * 86400,
        'lifted_at': None,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
    },
    'target_profile': PROFILE_123,
    'revoked_sessions': 2,
    'revoked_tickets': 1,
}

UNBAN_DATA = {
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
        'created_at': FIXED_TS,
        'expires_at': FIXED_TS + 7 * 86400,
        'lifted_at': FIXED_TS + 3600,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lifted_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lift_reason': '申诉通过',
    },
    'target_profile': PROFILE_123,
}

BAN_LIST_DATA = {
    'ok': True,
    'protocol': 'ybb-policy-v1',
    'action': 'account-ban-list',
    'outcome': 'ok',
    'items': [
        dict(BAN_DATA['ban'], lifted_at=None, expires_at=None, ban_id='ban-active-perm'),
        dict(BAN_DATA['ban'], lifted_at=None, expires_at=FIXED_TS + 86400, ban_id='ban-active-temp'),
        dict(
            BAN_DATA['ban'], lifted_at=None,
            created_at=FIXED_TS - 3600, expires_at=FIXED_TS - 60,
            ban_id='ban-expired',
        ),
        dict(
            UNBAN_DATA['ban'],
            lifted_at=FIXED_TS + 100,
            ban_id='ban-lifted',
            lift_reason='申诉通过',
        ),
    ],
    'total': 4,
    'active_only': False,
    'target_profile': PROFILE_123,
}


def test_ban_limits():
    assert logic.MAX_BAN_REASON_LENGTH == 500
    assert logic.MIN_BAN_DAYS == 1
    assert logic.MAX_BAN_DAYS == 3650


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        ('ban 123 刷屏广告 --days 7', logic.Request(
            logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
        )),
        ('BAN 2147483647 原因 带空格 --days 3650', logic.Request(
            logic.BAN, 2147483647, '原因 带空格',
            expires_at=FIXED_TS + 3650 * 86400, days=3650,
        )),
        (' ban  123   刷屏广告  --permanent ', logic.Request(
            logic.BAN, 123, '刷屏广告', permanent=True,
        )),
        ('ban 1 ' + 'a' * 500 + ' --permanent', logic.Request(
            logic.BAN, 1, 'a' * 500, permanent=True,
        )),
        ('unban 123 申诉通过', logic.Request(logic.UNBAN, 123, '申诉通过')),
        ('UNBAN 123 原因 带空格', logic.Request(logic.UNBAN, 123, '原因 带空格')),
        ('unban 123 ' + 'b' * 500, logic.Request(logic.UNBAN, 123, 'b' * 500)),
        ('unban 三坑 申诉通过', logic.Request(
            logic.SEARCH, reason='申诉通过', query='三坑', kind=logic.UNBAN,
        )),
        ('unban "昵称 带 空格" 申诉 通过', logic.Request(
            logic.SEARCH, reason='申诉 通过', query='昵称 带 空格', kind=logic.UNBAN,
        )),
        ('unban "12345" 申诉', logic.Request(
            logic.SEARCH, reason='申诉', query='12345', kind=logic.UNBAN,
        )),
        ('unban select 1', logic.Request(logic.SELECT, index=1, kind=logic.UNBAN)),
        ('UNBAN SELECT 2', logic.Request(logic.SELECT, index=2, kind=logic.UNBAN)),
        ('ban list', logic.Request(logic.BAN_LIST)),
        ('ban LIST', logic.Request(logic.BAN_LIST)),
        ('ban list 123', logic.Request(logic.BAN_LIST, 123)),
        ('ban 三坑 刷屏广告 --days 7', logic.Request(
            logic.SEARCH, reason='刷屏广告', query='三坑',
            days=7, kind=logic.BAN,
        )),
        ('ban "昵称 带 空格" 联调 --permanent', logic.Request(
            logic.SEARCH, reason='联调', query='昵称 带 空格',
            permanent=True, kind=logic.BAN,
        )),
        ('ban "12345" 原因 --days 1', logic.Request(
            logic.SEARCH, reason='原因', query='12345',
            days=1, kind=logic.BAN,
        )),
        ('ban 123x 刷屏 --permanent', logic.Request(
            logic.SEARCH, reason='刷屏', query='123x',
            permanent=True, kind=logic.BAN,
        )),
        ('ban select 1', logic.Request(logic.SELECT, index=1, kind=logic.BAN)),
        ('BAN SELECT 2', logic.Request(logic.SELECT, index=2, kind=logic.BAN)),
        ('select 1', logic.Request(logic.SELECT, index=1, kind=logic.KIND_ANY)),
        ('SELECT 2', logic.Request(logic.SELECT, index=2, kind=logic.KIND_ANY)),
        ('confirm', logic.Request(logic.CONFIRM)),
        (' dev confirm ', logic.Request(logic.CONFIRM)),
    ],
)
def test_parse_ban_commands(raw, expected):
    assert logic.parse_command(raw, now=FIXED_NOW) == expected


@pytest.mark.parametrize(
    'raw',
    [
        'ban',
        'ban 123',
        'ban 123 刷屏',
        'ban 123 刷屏 --days',
        'ban 123 刷屏 --days 0',
        'ban 123 刷屏 --days 3651',
        'ban 123 刷屏 --days -1',
        'ban 123 刷屏 --days abc',
        'ban 123 刷屏 --days 07',
        'ban 123 刷屏 --days 7 extra',
        'ban 123 刷屏 --permanent extra',
        'ban 123 刷屏 --days 7 --permanent',
        'ban 123 刷屏 --permanent --days 7',
        'ban 123 --days 7',
        'ban 123 --permanent',
        'ban 0 刷屏 --permanent',
        'ban 01 刷屏 --permanent',
        'ban 2147483648 刷屏 --permanent',
        'ban -1 刷屏 --permanent',
        'ban 123 刷屏\x00 --permanent',
        'ban 123 刷\n屏 --permanent',
        'ban 123 刷\t屏 --permanent',
        'ban 123 刷\x80屏 --permanent',
        'ban 123 刷\x9f屏 --permanent',
        'ban 123 ' + 'a' * 501 + ' --permanent',
        'ban list 0',
        'ban list 123 extra',
        'ban list --all',
        'ban 三坑 刷屏',
        'ban 三坑 刷屏 --days 0',
        'ban 三坑 刷屏 --days 3651',
        'ban 三坑 刷屏 --days 7 --permanent',
        'ban "昵称 带 空格" 刷屏',
        'ban "unterminated 刷屏 --permanent',
        'ban "a b"刷屏 --permanent',
        'ban "' + 'x' * 65 + '" 刷屏 --permanent',
        'ban 三坑 刷屏 --days 7 extra',
        'ban select',
        'ban select 0',
        'ban select 01',
        'ban select abc',
        'ban select 1 2',
        'select',
        'select 0',
        'select 01',
        'select abc',
        'select 1 2',
        'unban',
        'unban 123',
        'unban 123  ',
        'unban 0 原因',
        'unban 01 原因',
        'unban 2147483648 原因',
        'unban -1 原因',
        'unban 123 a\x01b',
        'unban 123 ' + 'b' * 501,
        'unban 三坑',
        'unban 三坑  ',
        'unban "unterminated 申诉',
        'unban "a b"申诉',
        'unban "' + 'x' * 65 + '" 申诉',
        'unban select',
        'unban select 0',
        'unban select 01',
        'unban select abc',
        'unban select 1 2',
        'confirm now',
        'confirm 123',
        'dev confirm now',
    ],
)
def test_parse_ban_rejects_invalid(raw):
    assert logic.parse_command(raw, now=FIXED_NOW) is None


def test_ban_reason_trim_and_unban_validation():
    parsed = logic.parse_command('ban 123   原因 前后有空格   --days 1', now=FIXED_NOW)
    assert parsed == logic.Request(
        logic.BAN, 123, '原因 前后有空格', expires_at=FIXED_TS + 86400, days=1,
    )
    unban = logic.parse_command('unban 123   原因 带空格  ', now=FIXED_NOW)
    assert unban == logic.Request(logic.UNBAN, 123, '原因 带空格')
    assert logic.normalize_ban_reason('  x  ') == 'x'
    assert logic.normalize_ban_reason('   ') is None
    assert logic.normalize_ban_reason('a' * 500) == 'a' * 500
    assert logic.normalize_ban_reason('a' * 501) is None
    assert logic.normalize_ban_reason('a\x7fb') is None
    assert logic.normalize_ban_reason('a\u2028b') is None


def test_build_runner_argv_ban_actions():
    runner = '/opt/qqbot/local/runner.py'
    expires = int(datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp())
    timed = logic.Request(logic.BAN, 123, '刷屏; $(id)', expires_at=expires, days=7)
    assert logic.build_runner_argv('py', runner, timed, key='qqbot-ban-1') == [
        'py', '-I', runner, 'ban', '123', '2027-01-01T00:00:00Z', '刷屏; $(id)', 'qqbot-ban-1',
    ]
    permanent = logic.Request(logic.BAN, 123, '刷屏', permanent=True)
    assert logic.build_runner_argv('py', runner, permanent, key='qqbot-ban-2') == [
        'py', '-I', runner, 'ban', '123', '-', '刷屏', 'qqbot-ban-2',
    ]
    unban = logic.Request(logic.UNBAN, 123, '申诉通过')
    assert logic.build_runner_argv('py', runner, unban, key='qqbot-unban-1') == [
        'py', '-I', runner, 'unban', '123', '申诉通过', 'qqbot-unban-1',
    ]
    assert logic.build_runner_argv('py', runner, logic.Request(logic.BAN_LIST)) == [
        'py', '-I', runner, 'ban-list',
    ]
    assert logic.build_runner_argv('py', runner, logic.Request(logic.BAN_LIST, 123)) == [
        'py', '-I', runner, 'ban-list', '123',
    ]
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, timed)  # 缺 key
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, timed, key='bad key')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN, 0, 'x', permanent=True), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN, 1, ' ', permanent=True), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN, 1, 'x'), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner, logic.Request(logic.BAN, 1, 'x', expires_at=0), key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner, logic.Request(logic.BAN, 1, 'x', expires_at=expires, permanent=True), key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner, logic.Request(logic.UNBAN, 1, 'x', permanent=True), key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.UNBAN, 1, 'x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN_LIST, 123), key='k')
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN_LIST, 123, 'x'))
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, logic.Request(logic.BAN_LIST, 2147483648))


def test_new_key_ban_actions():
    now = datetime(2026, 12, 31, 8, 9, 10, tzinfo=timezone.utc)
    assert logic.new_key(logic.BAN, now=now, token='abc') == 'qqbot-ban-20261231T080910Z-abc'
    assert logic.new_key(logic.UNBAN, now=now, token='abc') == 'qqbot-unban-20261231T080910Z-abc'
    for action in (logic.BAN, logic.UNBAN):
        key = logic.new_key(action)
        assert logic._KEY_RE.fullmatch(key)
    for action in (logic.LIST, logic.BAN_LIST, logic.SEARCH, logic.CONFIRM):
        with pytest.raises(ValueError):
            logic.new_key(action)


def test_parse_runner_output_ban_ok_and_strict_validation():
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    ok = logic.parse_runner_output('ban', 0, json.dumps(BAN_DATA), '', request)
    assert ok.ok and ok.action == logic.BAN and ok.uncertain is False
    assert ok.data['ban']['ban_id'] == 'ban-uuid-1'
    assert ok.data['operation_id'] == 'op-ban-1'
    # 严格校验：旧 dev snapshot 结构不能冒充封禁成功响应。
    legacy = {'ok': True, 'items': [123], 'revision': 4}
    legacy_result = logic.parse_runner_output('ban', 0, json.dumps(legacy), '', request)
    assert not legacy_result.ok and legacy_result.uncertain is True

    bad_payloads = [
        dict(BAN_DATA, protocol='other'),
        dict(BAN_DATA, action='account-unban'),
        dict(BAN_DATA, outcome='ok'),
        dict(BAN_DATA, idempotent_replay='false'),
        dict(BAN_DATA, operation_id=''),
        dict(BAN_DATA, operation_id='op\n1'),
        dict(BAN_DATA, revoked_sessions=-1),
        dict(BAN_DATA, revoked_tickets='1'),
        dict(BAN_DATA, ban='x'),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], ban_id='')),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], eims_user_id=456)),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], eims_user_id=True)),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], reason='')),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], reason='a\x00b')),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], created_at='1700000000')),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], expires_at=FIXED_TS - 1, created_at=FIXED_TS)),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], lifted_at='x')),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], created_by={'type': 'ssh', 'id': '', 'tier': None})),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], lifted_by={'type': 'ssh'})),
        dict(BAN_DATA, ban=dict(BAN_DATA['ban'], lift_reason='a\x01b')),
    ]
    for bad in bad_payloads:
        result = logic.parse_runner_output('ban', 0, json.dumps(bad), '', request)
        assert not result.ok and result.uncertain is True, bad
    # 未传 request 时仍校验结构，但无法核对目标 ID；传入 request 时 ID 必须匹配。
    other_request = logic.Request(logic.BAN, 456, 'x', permanent=True)
    mismatch = logic.parse_runner_output('ban', 0, json.dumps(BAN_DATA), '', other_request)
    assert not mismatch.ok and mismatch.uncertain is True


def test_parse_runner_output_unban_ok_and_validation():
    request = logic.Request(logic.UNBAN, 123, '申诉通过')
    ok = logic.parse_runner_output('unban', 0, json.dumps(UNBAN_DATA), '', request)
    assert ok.ok and ok.action == logic.UNBAN and ok.uncertain is False
    assert ok.data['ban']['lifted_at'] == FIXED_TS + 3600
    # unban 允许不带 revoked_sessions/revoked_tickets
    minimal = dict(UNBAN_DATA)
    assert logic.parse_runner_output('unban', 0, json.dumps(minimal), '', request).ok
    lifted_none = dict(UNBAN_DATA, ban=dict(UNBAN_DATA['ban'], lifted_at=None))
    bad = logic.parse_runner_output('unban', 0, json.dumps(lifted_none), '', request)
    assert not bad.ok and bad.uncertain is True
    wrong_action = dict(UNBAN_DATA, action='account-ban')
    assert not logic.parse_runner_output('unban', 0, json.dumps(wrong_action), '', request).ok
    wrong_id = logic.Request(logic.UNBAN, 456, 'x')
    assert not logic.parse_runner_output('unban', 0, json.dumps(UNBAN_DATA), '', wrong_id).ok


def test_parse_runner_output_ban_list_ok_and_validation():
    ok = logic.parse_runner_output('ban-list', 0, json.dumps(BAN_LIST_DATA), '')
    assert ok.ok and ok.action == logic.BAN_LIST and ok.uncertain is False
    assert len(ok.data['items']) == 4
    filtered = logic.Request(logic.BAN_LIST, 123)
    assert logic.parse_runner_output('ban-list', 0, json.dumps(BAN_LIST_DATA), '', filtered).ok
    wrong_filter = logic.Request(logic.BAN_LIST, 456)
    bad_filter = logic.parse_runner_output(
        'ban-list', 0, json.dumps(BAN_LIST_DATA), '', wrong_filter,
    )
    assert not bad_filter.ok and bad_filter.uncertain is False
    bad_payloads = [
        dict(BAN_LIST_DATA, action='account-ban'),
        dict(BAN_LIST_DATA, outcome='applied'),
        dict(BAN_LIST_DATA, items='x'),
        dict(BAN_LIST_DATA, total='4'),
        dict(BAN_LIST_DATA, total=3),
        dict(BAN_LIST_DATA, active_only='no'),
        dict(BAN_LIST_DATA, items=[dict(BAN_LIST_DATA['items'][0]), dict(BAN_LIST_DATA['items'][0])]),
        dict(BAN_LIST_DATA, items=[dict(BAN_LIST_DATA['items'][0], eims_user_id=0)]),
        dict(BAN_LIST_DATA, items=[dict(BAN_LIST_DATA['items'][0], lifted_at='bad')]),
        dict(BAN_LIST_DATA, items=[dict(BAN_LIST_DATA['items'][0], created_at=False)]),
    ]
    for bad in bad_payloads:
        result = logic.parse_runner_output('ban-list', 0, json.dumps(bad), '')
        assert not result.ok and result.uncertain is False, bad


def test_parse_runner_output_ban_failure_classification():
    # rejected：明确拒绝，不重试。
    rejected_payload = {
        'ok': False,
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'error': '账号当前已被封禁',
        'uncertain': False,
    }
    rejected = logic.parse_runner_output('ban', 1, json.dumps(rejected_payload), '')
    assert not rejected.ok and rejected.uncertain is False
    assert rejected.error == '账号当前已被封禁'
    assert rejected.data['error_code'] == 'ACCOUNT_ALREADY_BANNED'
    # 缺 error 文本时按 error_code 回退中文提示。
    code_only = logic.parse_runner_output(
        'unban', 1, json.dumps({'ok': False, 'outcome': 'rejected', 'error_code': 'ACCOUNT_BAN_NOT_FOUND'}), '',
    )
    assert not code_only.ok and code_only.uncertain is False
    assert code_only.error == '未找到有效的封禁记录'
    # rejected 即使 runner 标了 uncertain 也不重试。
    forced = logic.parse_runner_output(
        'ban', 1,
        json.dumps(dict(rejected_payload, uncertain=True)), '',
    )
    assert not forced.ok and forced.uncertain is False
    # unknown / uncertain：保留 key 重试。
    unknown = logic.parse_runner_output(
        'ban', 1, json.dumps({'ok': False, 'outcome': 'unknown', 'error': '提交后连接断开', 'uncertain': True}), '',
    )
    assert not unknown.ok and unknown.uncertain is True and unknown.error == '提交后连接断开'
    uncertain = logic.parse_runner_output(
        'unban', 1, json.dumps({'ok': False, 'error': '结果未知', 'uncertain': True}), '',
    )
    assert not uncertain.ok and uncertain.uncertain is True
    plain_failed = logic.parse_runner_output(
        'ban', 1, json.dumps({'ok': False, 'error': '失败', 'uncertain': False}), '',
    )
    assert not plain_failed.ok and plain_failed.uncertain is False
    # malformed / 非零退出：变更动作按结果未知；ban-list 只读不保留重试。
    assert not logic.parse_runner_output('ban', 0, 'not json', '').ok
    assert logic.parse_runner_output('ban', 0, 'not json', '').uncertain is True
    assert logic.parse_runner_output('unban', 7, '', 'Traceback').uncertain is True
    assert logic.parse_runner_output('ban-list', 7, '', 'Traceback').uncertain is False
    nonzero_ok = logic.parse_runner_output('ban', 1, json.dumps(BAN_DATA), '')
    assert not nonzero_ok.ok and nonzero_ok.uncertain is True


def test_format_timestamp_explicit_zones():
    text = logic.format_timestamp(int(datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp()))
    assert '2027-01-01 00:00:00 UTC' in text
    assert '本地' in text and 'UTC' in text


def test_preview_text_ban_and_unban():
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    preview = logic.preview_text(request, '三坑')
    assert '即将封禁账号：用户 ID=123（昵称：三坑）' in preview
    assert '原因：刷屏广告' in preview
    assert '到期时间：' in preview and 'UTC' in preview and '本地' in preview
    assert '.ops confirm' in preview and '60 秒' in preview
    permanent = logic.preview_text(logic.Request(logic.BAN, 123, '刷屏', permanent=True))
    assert '到期时间：永久' in permanent and '昵称：' not in permanent
    unban = logic.preview_text(logic.Request(logic.UNBAN, 123, '申诉通过'), '三坑')
    assert '即将解封账号：用户 ID=123（昵称：三坑）' in unban
    assert '原因：申诉通过' in unban and '不会恢复' in unban and '.ops confirm' in unban
    with pytest.raises(ValueError):
        logic.preview_text(logic.Request(logic.BAN_LIST))


def test_format_ban_result_success_failure_and_replay():
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    result = logic.RunResult(ok=True, action=logic.BAN, data=BAN_DATA)
    text = logic.format_ban_result(request, result, 'qqbot-ban-1')
    assert '已封禁账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in text
    assert '封禁原因：刷屏广告' in text
    assert '到期时间：' in text and 'UTC' in text
    assert '封禁 ID：ban-uuid-1' in text and '操作 ID：op-ban-1' in text
    assert '已撤销活动会话 2 个、票据 1 个' in text
    assert '幂等重放' not in text

    replay = dict(BAN_DATA, idempotent_replay=True)
    replay_text = logic.format_ban_result(
        logic.Request(logic.BAN, 123, '刷屏', permanent=True),
        logic.RunResult(ok=True, action=logic.BAN, data=replay), 'k',
    )
    assert '幂等重放' in replay_text
    permanent_data = dict(BAN_DATA, ban=dict(BAN_DATA['ban'], expires_at=None))
    permanent_text = logic.format_ban_result(
        logic.Request(logic.BAN, 123, '刷屏', permanent=True),
        logic.RunResult(ok=True, action=logic.BAN, data=permanent_data), 'k',
    )
    assert '封禁期限：永久' in permanent_text

    unban_text = logic.format_ban_result(
        logic.Request(logic.UNBAN, 123, '申诉通过'),
        logic.RunResult(ok=True, action=logic.UNBAN, data=UNBAN_DATA), 'k',
    )
    assert '已解封账号：-vVv-三坑地产-夜殇大宝贝（用户 ID=123）' in unban_text
    assert '解封原因：申诉通过' in unban_text
    assert '解封时间：' in unban_text and '说明：解封不会恢复' in unban_text

    failed = logic.format_ban_result(
        request, logic.RunResult(ok=False, action=logic.BAN, error='连接失败'), 'k1',
    )
    assert failed == '操作未完成：连接失败'
    uncertain = logic.format_ban_result(
        request,
        logic.RunResult(ok=False, action=logic.BAN, error='请求超时或结果未知', uncertain=True),
        'qqbot-ban-x',
    )
    assert '操作未完成：请求超时或结果未知' in uncertain
    assert '.ops ban list 123' in uncertain and '600 秒内' in uncertain
    assert '复用原操作键 qqbot-ban-x' in uncertain
    rejected = logic.format_ban_result(
        request,
        logic.RunResult(
            ok=False, action=logic.BAN, error='账号当前已被封禁',
            data={'outcome': 'rejected', 'error_code': 'ACCOUNT_ALREADY_BANNED'},
        ),
        'qqbot-ban-x',
    )
    assert rejected == '操作未完成：账号当前已被封禁'
    assert '复用原操作键' not in rejected


def test_format_ban_list_result_status_and_length_limit():
    text = logic.format_ban_list_result(
        logic.RunResult(ok=True, action=logic.BAN_LIST, data=BAN_LIST_DATA),
        now=FIXED_TS + 1000,
    )
    assert '封禁记录（共 4 条，含已解封/已到期）：' in text
    assert '永久封禁（生效中）' in text
    assert '封禁中（至 ' in text
    assert '已到期（' in text
    assert '已解封（' in text
    assert '原因：刷屏广告' in text
    assert '操作者 ssh/1001' in text
    assert '解封原因：申诉通过' in text
    filtered = logic.format_ban_list_result(
        logic.RunResult(
            ok=True, action=logic.BAN_LIST,
            data=dict(BAN_LIST_DATA, items=BAN_LIST_DATA['items'][:1], total=1, active_only=True),
        ),
        user_id=123, now=FIXED_TS + 1000,
    )
    assert '封禁记录（用户 ID=123，共 1 条，仅未解封）：' in filtered
    assert '三坑' in filtered or PROFILE_123['voice_name'] in filtered
    empty = logic.format_ban_list_result(
        logic.RunResult(ok=True, action=logic.BAN_LIST, data=dict(BAN_LIST_DATA, items=[], total=0)),
    )
    assert '（无记录）' in empty and '共 0 条' in empty
    failed = logic.format_ban_list_result(
        logic.RunResult(ok=False, action=logic.BAN_LIST, error='连接失败'),
    )
    assert failed == '查询失败：连接失败'

    many_items = [
        dict(BAN_DATA['ban'], ban_id=f'ban-{i}', eims_user_id=1000 + i, reason='原因' * 80)
        for i in range(15)
    ]
    limited = logic.format_ban_list_result(
        logic.RunResult(
            ok=True, action=logic.BAN_LIST,
            data=dict(BAN_LIST_DATA, items=many_items, total=15),
        ),
        now=FIXED_TS + 1000,
    )
    assert '10. ' in limited and '11. ' not in limited
    assert '仅显示前 10 条，其余 5 条' in limited
    assert len(limited) < 4000


def test_audit_record_ban_and_ban_list(tmp_path):
    operator = logic.Operator(qq_id='123456', nickname='管理', card='超管')
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    intent = logic.audit_record(
        operator, 123456789, logic.BAN, ok=None, request=request,
        key='qqbot-ban-1', phase='intent', nickname='三坑',
    )
    assert intent['action'] == logic.BAN
    assert intent['user_id'] == 123 and intent['reason'] == '刷屏广告'
    assert intent['expires_at'] == FIXED_TS + 7 * 86400
    assert intent['permanent'] is False
    assert intent['key'] == 'qqbot-ban-1' and intent['phase'] == 'intent'
    assert intent['ok'] is None and intent['ban_id'] is None
    result = logic.audit_record(
        operator, 123456789, logic.BAN, ok=True, request=request,
        key='qqbot-ban-1', result=logic.RunResult(ok=True, action=logic.BAN, data=BAN_DATA),
    )
    assert result['phase'] == 'result' and result['ok'] is True
    assert result['nickname'] == PROFILE_123['voice_name']
    assert result['ban_id'] == 'ban-uuid-1'
    assert result['result']['operation_id'] == 'op-ban-1'
    assert result['result']['ban_id'] == 'ban-uuid-1'
    assert result['result']['outcome'] == 'applied'
    assert result['result']['idempotent_replay'] is False
    assert result['result']['revoked_sessions'] == 2

    permanent_request = logic.Request(logic.BAN, 123, '永久封禁', permanent=True)
    permanent = logic.audit_record(
        operator, 123456789, logic.BAN, ok=None, request=permanent_request,
        key='k2', phase='intent',
    )
    assert permanent['expires_at'] is None and permanent['permanent'] is True

    rejected = logic.audit_record(
        operator, 123456789, logic.BAN, ok=False, request=request, key='qqbot-ban-1',
        result=logic.RunResult(
            ok=False, action=logic.BAN, error='账号当前已被封禁',
            data={'ok': False, 'outcome': 'rejected', 'error_code': 'ACCOUNT_ALREADY_BANNED'},
        ),
        error='账号当前已被封禁',
    )
    assert rejected['ok'] is False
    assert rejected['result']['outcome'] == 'rejected'
    assert rejected['result']['error_code'] == 'ACCOUNT_ALREADY_BANNED'
    assert rejected['error'] == '账号当前已被封禁'

    list_request = logic.Request(logic.BAN_LIST, 123)
    listed = logic.audit_record(
        operator, 123456789, logic.BAN_LIST, ok=True, request=list_request,
        result=logic.RunResult(ok=True, action=logic.BAN_LIST, data=BAN_LIST_DATA),
    )
    assert listed['user_id'] == 123
    assert listed['reason'] is None and listed['expires_at'] is None
    assert listed['result'] == {'outcome': 'ok', 'total': 4, 'active_only': False}
    assert listed['nickname'] == PROFILE_123['voice_name']
    unfiltered = logic.audit_record(
        operator, 123456789, logic.BAN_LIST, ok=True,
        request=logic.Request(logic.BAN_LIST),
        result=logic.RunResult(ok=True, action=logic.BAN_LIST, data=BAN_LIST_DATA),
    )
    assert unfiltered['user_id'] is None and unfiltered['nickname'] is None

    target = tmp_path / 'audit.jsonl'
    logic.write_audit(intent, target)
    logic.write_audit(result, target)
    lines = [json.loads(line) for line in target.read_text(encoding='utf-8').splitlines()]
    assert [line['phase'] for line in lines] == ['intent', 'result']
    assert all(line['key'] == 'qqbot-ban-1' for line in lines)


def test_run_runner_ban_argv_and_uncertain_timeout(tmp_path):
    body = '''import json, sys
args = sys.argv[1:]
assert args[0] == 'ban' and args[1] == '123'
assert args[3] == '刷屏; $(id)'
payload = dict(BAN_DATA)
payload['operation_id'] = json.dumps(args, ensure_ascii=False)
print(json.dumps(payload, ensure_ascii=False))
'''.replace('BAN_DATA', repr(BAN_DATA))
    runner = _script(tmp_path, 'ban_runner.py', body)
    request = logic.Request(
        logic.BAN, 123, '刷屏; $(id)',
        expires_at=BAN_DATA['ban']['expires_at'],
        days=7,
    )
    result = logic.run_runner(str(runner), request, key='qqbot-ban-1', python=sys.executable)
    assert result.ok
    argv = json.loads(result.data['operation_id'])
    assert argv == [
        'ban', '123', logic.iso_utc(BAN_DATA['ban']['expires_at']),
        '刷屏; $(id)', 'qqbot-ban-1',
    ]

    sleep_runner = _script(tmp_path, 'sleep_runner.py', FAKE_SLEEP)
    for action, request_obj, uncertain in (
        (logic.BAN, logic.Request(logic.BAN, 1, 'x', permanent=True), True),
        (logic.UNBAN, logic.Request(logic.UNBAN, 1, 'x'), True),
        (logic.BAN_LIST, logic.Request(logic.BAN_LIST), False),
    ):
        res = logic.run_runner(
            str(sleep_runner), request_obj, key='k' if action != logic.BAN_LIST else None,
            python=sys.executable, timeout=0.2,
        )
        assert not res.ok and res.uncertain is uncertain, action
        if action == logic.BAN_LIST:
            assert '超时' in res.error
        else:
            assert '超时或结果未知' in res.error and '.ops ban list' in res.error


def test_ban_response_bound_to_request_and_timestamp_bounds():
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    assert logic.parse_runner_output('ban', 0, json.dumps(BAN_DATA), '', request).ok
    # 永久请求必须返回 expires_at=None。
    permanent_request = logic.Request(logic.BAN, 123, '刷屏广告', permanent=True)
    res = logic.parse_runner_output('ban', 0, json.dumps(BAN_DATA), '', permanent_request)
    assert not res.ok and res.uncertain is True
    permanent_data = dict(BAN_DATA, ban=dict(BAN_DATA['ban'], expires_at=None))
    assert logic.parse_runner_output(
        'ban', 0, json.dumps(permanent_data), '', permanent_request,
    ).ok
    # 临时请求必须精确回显预览确定的 expires_at。
    res = logic.parse_runner_output('ban', 0, json.dumps(permanent_data), '', request)
    assert not res.ok and res.uncertain is True
    wrong_expires = dict(
        BAN_DATA, ban=dict(BAN_DATA['ban'], expires_at=FIXED_TS + 8 * 86400),
    )
    res = logic.parse_runner_output('ban', 0, json.dumps(wrong_expires), '', request)
    assert not res.ok and res.uncertain is True
    # ban 成功必须 lifted_at 为空；unban 成功必须非空。
    lifted = dict(
        BAN_DATA, ban=dict(BAN_DATA['ban'], lifted_at=FIXED_TS + 60),
    )
    res = logic.parse_runner_output('ban', 0, json.dumps(lifted), '', request)
    assert not res.ok and res.uncertain is True
    unban_request = logic.Request(logic.UNBAN, 123, '申诉通过')
    not_lifted = dict(UNBAN_DATA, ban=dict(UNBAN_DATA['ban'], lifted_at=None))
    res = logic.parse_runner_output('unban', 0, json.dumps(not_lifted), '', unban_request)
    assert not res.ok and res.uncertain is True
    # 请求动作与校验器不符也拒绝。
    assert not logic.valid_ban_result(dict(BAN_DATA, ok=True), logic.Request(logic.UNBAN, 123, 'x'))
    assert not logic.valid_unban_result(dict(UNBAN_DATA, ok=True), request)
    assert not logic.valid_ban_list_result(dict(BAN_LIST_DATA, ok=True), request)

    # 时间戳上界：≤253402300799。
    assert logic.MAX_TIMESTAMP == 253402300799
    boundary_ok = {
        'ban_id': 'b', 'eims_user_id': 123, 'reason': 'x',
        'created_at': logic.MAX_TIMESTAMP - 10,
        'expires_at': logic.MAX_TIMESTAMP,
        'lifted_at': None,
    }
    assert logic.valid_ban_record(boundary_ok)
    for bad in (
        dict(boundary_ok, created_at=logic.MAX_TIMESTAMP + 1, expires_at=None),
        dict(boundary_ok, expires_at=logic.MAX_TIMESTAMP + 1),
        dict(boundary_ok, lifted_at=logic.MAX_TIMESTAMP + 1),
        dict(boundary_ok, created_at=-1),
    ):
        assert not logic.valid_ban_record(bad), bad
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', '/r.py',
            logic.Request(logic.BAN, 1, 'x', expires_at=logic.MAX_TIMESTAMP + 1),
            key='k',
        )
    # 解析时 now 极端也会拒绝越界到期时间。
    assert logic.parse_command(
        'ban 123 原因 --days 1', now=datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
    ) is None


def test_format_timestamp_fallback():
    normal = int(datetime(2100, 1, 1, tzinfo=timezone.utc).timestamp())
    assert '2100-01-01 00:00:00 UTC' in logic.format_timestamp(normal)
    # 上界内但在本机时区换算时可能溢出，异常必须回退“—”。
    assert logic.format_timestamp(logic.MAX_TIMESTAMP) in ('—',) or 'UTC' in logic.format_timestamp(
        logic.MAX_TIMESTAMP
    )
    for bad in (-1, logic.MAX_TIMESTAMP + 1, 0xFFFFFFFFFFFF, None, '123', True):
        assert logic.format_timestamp(bad) == '—'

    class BrokenDatetime:
        @staticmethod
        def fromtimestamp(*args, **kwargs):
            raise OverflowError('boom')

    import pytest as _pytest
    with _pytest.MonkeyPatch.context() as mp:
        mp.setattr(logic, 'datetime', BrokenDatetime)
        assert logic.format_timestamp(123) == '—'


def test_redact_sensitive_and_sanitize_log_text():
    raw = (
        'token=SECRET123 --ssh my-internal-host -i /secret/key '
        'ssh deploy@prod.example https://internal.example/path 10.0.0.5 '
        '/opt/qqbot/local/secret.key '
        + 'x' * 500
    )
    redacted = logic.redact_sensitive(raw)
    for secret in ('SECRET123', 'my-internal-host', '/secret/key', 'deploy@prod.example',
                   'internal.example', '10.0.0.5', '/opt/qqbot/local/secret.key'):
        assert secret not in redacted, secret
    cleaned = logic.sanitize_log_text(raw, limit=80)
    assert len(cleaned) <= 81
    assert 'SECRET123' not in cleaned and 'my-internal-host' not in cleaned
    # runner 错误文本也会脱敏，不把 SSH/token 细节发群或写审计。
    bad = {
        'ok': False, 'outcome': 'rejected', 'error_code': 'FORBIDDEN',
        'error': 'token=SECRET123 --ssh my-internal-host 失败',
    }
    result = logic.parse_runner_output('ban', 1, json.dumps(bad), '')
    assert not result.ok and result.uncertain is False
    assert 'SECRET123' not in result.error and 'my-internal-host' not in result.error
    dev_bad = {'ok': False, 'error': 'token=SECRET123 --ssh my-internal-host'}
    dev_result = logic.parse_runner_output('grant', 1, json.dumps(dev_bad), '')
    assert 'SECRET123' not in dev_result.error and 'my-internal-host' not in dev_result.error


def test_ban_replay_lifted_and_non_replay_rule():
    request = logic.Request(
        logic.BAN, 123, '刷屏广告', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    lifted_at = FIXED_TS + 3600
    replay_lifted = dict(
        BAN_DATA,
        idempotent_replay=True,
        ban=dict(BAN_DATA['ban'], lifted_at=lifted_at),
    )
    result = logic.parse_runner_output('ban', 0, json.dumps(replay_lifted), '', request)
    assert result.ok and result.data['ban']['lifted_at'] == lifted_at
    text = logic.format_ban_result(
        request, logic.RunResult(ok=True, action=logic.BAN, data=replay_lifted), 'k',
    )
    assert '幂等重放：该封禁已生效（当前已解封）' in text
    assert '当前状态：已解封' in text

    replay_unlifted = dict(BAN_DATA, idempotent_replay=True)
    result = logic.parse_runner_output('ban', 0, json.dumps(replay_unlifted), '', request)
    assert result.ok
    unlifted_text = logic.format_ban_result(
        request, logic.RunResult(ok=True, action=logic.BAN, data=replay_unlifted), 'k',
    )
    assert '幂等重放：该封禁已生效' in unlifted_text
    assert '当前已解封' not in unlifted_text

    # 非重放的成功 ban 响应 lifted_at 非空仍是格式错误/结果未知。
    non_replay_lifted = dict(replay_lifted, idempotent_replay=False)
    result = logic.parse_runner_output('ban', 0, json.dumps(non_replay_lifted), '', request)
    assert not result.ok and result.uncertain is True

    # 永久封禁的重放同样允许已解封当前行，且 expires_at 仍须为 None。
    permanent_request = logic.Request(logic.BAN, 123, '刷屏广告', permanent=True)
    permanent_replay = dict(
        BAN_DATA, idempotent_replay=True,
        ban=dict(BAN_DATA['ban'], expires_at=None, lifted_at=lifted_at),
    )
    assert logic.parse_runner_output(
        'ban', 0, json.dumps(permanent_replay), '', permanent_request,
    ).ok
    permanent_text = logic.format_ban_result(
        permanent_request,
        logic.RunResult(ok=True, action=logic.BAN, data=permanent_replay), 'k',
    )
    assert '幂等重放：该封禁已生效（当前已解封）' in permanent_text
    permanent_replay_with_expiry = dict(
        permanent_replay, ban=dict(permanent_replay['ban'], expires_at=FIXED_TS + 86400),
    )
    assert not logic.parse_runner_output(
        'ban', 0, json.dumps(permanent_replay_with_expiry), '', permanent_request,
    ).ok


def test_ban_flat_operator_fields_validation_and_list_format():
    lifted_at = FIXED_TS + 3600
    flat_item = {
        'ban_id': 'ban-flat-1',
        'eims_user_id': 123,
        'reason': '刷屏广告',
        'created_at': FIXED_TS,
        'expires_at': FIXED_TS + 7 * 86400,
        'lifted_at': lifted_at,
        'created_by_type': 'ssh',
        'created_by_id': '1001',
        'lifted_by_type': 'ssh',
        'lifted_by_id': '2002',
        'lifted_by_tier': 'ops',
        'lift_reason': '申诉通过',
    }
    assert logic.valid_ban_record(flat_item)
    # 嵌套对象与扁平字段可共存，嵌套优先展示。
    both = dict(
        flat_item,
        lifted_by={'type': 'ssh', 'id': '3003', 'tier': None},
    )
    assert logic.valid_ban_record(both)
    # 扁平字段不完整或非法时拒绝。
    for bad in (
        dict(flat_item, lifted_by_type=None, lifted_by_id=None, lifted_by_tier='ops'),
        dict(flat_item, lifted_by_type='ssh', lifted_by_id=None),
        dict(flat_item, lifted_by_id=''),
        dict(flat_item, created_by_id=123),
        dict(flat_item, lifted_by_tier='x' * 17),
    ):
        assert not logic.valid_ban_record(bad), bad

    data = {
        'ok': True,
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban-list',
        'outcome': 'ok',
        'items': [flat_item],
        'total': 1,
        'active_only': False,
    }
    text = logic.format_ban_list_result(
        logic.RunResult(ok=True, action=logic.BAN_LIST, data=data), now=FIXED_TS + 7200,
    )
    assert '操作者 ssh/1001' in text
    assert '操作者 ssh/2002' in text

    both_data = dict(data, items=[both])
    both_text = logic.format_ban_list_result(
        logic.RunResult(ok=True, action=logic.BAN_LIST, data=both_data), now=FIXED_TS + 7200,
    )
    assert '操作者 ssh/3003' in both_text

    # runner 直接透传的扁平字段也允许出现在 parse_runner_output 校验中。
    direct = dict(data, ok=True)
    assert logic.parse_runner_output('ban-list', 0, json.dumps(direct), '').ok


def test_usage_text_is_grouped_multiline_plain_text():
    usage = logic.USAGE
    lines = usage.splitlines()
    assert lines[0] == 'Ybbubble 运维命令（仅限指定群）'
    assert '测试名单（群成员可用）：' in lines
    assert '账号封禁（群成员可用）：' in lines
    assert 'IP 封禁（群成员可用）：' in lines
    assert '确认：' in lines
    for command in (
        '.ops dev list',
        '.ops dev add <用户 ID|昵称> <原因>',
        '.ops dev select <序号>',
        '.ops dev remove <用户 ID> <原因>',
        '.ops dev confirm',
        '.ops ban <用户 ID|昵称> <原因> --days <1-3650>',
        '.ops ban <用户 ID|昵称> <原因> --permanent',
        '.ops ban select <序号>',
        '.ops unban <用户 ID|昵称> <原因>',
        '.ops unban select <序号>',
        '.ops ban list [用户 ID]',
        '.ops ipban <IP|CIDR> <原因> --hours <1-8760>',
        '.ops ipban <IP|CIDR> <原因> --days <1-3650>',
        '.ops ipban <IP|CIDR> <原因> --permanent',
        '.ops ipunban <IP|CIDR> <原因>',
        '.ops ipban list [IP|CIDR]',
        '.ops confirm',
    ):
        assert command in usage, command
    assert usage.count('群成员可用') >= 3
    assert '仅超级管理员' not in usage and '仅超管' not in usage
    assert 'IPv4 最宽 /24' in usage and 'IPv6 最宽 /64' in usage
    assert '60 秒内' in usage and '600 秒内' in usage and '二次确认' in usage
    assert ' | ' not in usage
    assert '**' not in usage and '`' not in usage
    assert [line for line in lines if line.startswith('  .ops ')] == [
        '  .ops dev list — 查看测试人员名单',
        '  .ops dev add <用户 ID|昵称> <原因> — 添加测试人员',
        '  .ops dev select <序号> — 选择昵称搜索候选',
        '  .ops dev remove <用户 ID> <原因> — 移除测试人员',
        '  .ops ban <用户 ID|昵称> <原因> --days <1-3650>',
        '  .ops ban <用户 ID|昵称> <原因> --permanent',
        '  .ops ban select <序号> — 选择封禁昵称搜索候选（.ops select <序号> 亦可）',
        '  .ops unban <用户 ID|昵称> <原因>',
        '  .ops unban select <序号> — 选择解封昵称搜索候选（.ops select <序号> 亦可）',
        '  .ops ban list [用户 ID]',
        '  .ops ipban <IP|CIDR> <原因> --hours <1-8760>',
        '  .ops ipban <IP|CIDR> <原因> --days <1-3650>',
        '  .ops ipban <IP|CIDR> <原因> --permanent',
        '  .ops ipunban <IP|CIDR> <原因>',
        '  .ops ipban list [IP|CIDR]',
        '  .ops confirm — 确认待处理操作（60 秒内，仅本人）',
        '  .ops dev confirm — 同上（兼容旧写法）',
    ]
    assert max(len(line) for line in lines) <= 80


def test_make_ban_request_and_ban_search_formatting():
    assert logic.make_ban_request(123, ' 刷屏 ', days=7, now=FIXED_NOW) == logic.Request(
        logic.BAN, 123, '刷屏', expires_at=FIXED_TS + 7 * 86400, days=7,
    )
    assert logic.make_ban_request(123, '刷屏', permanent=True) == logic.Request(
        logic.BAN, 123, '刷屏', permanent=True,
    )
    assert logic.make_ban_request(0, 'x', permanent=True) is None
    assert logic.make_ban_request(123, '   ', permanent=True) is None
    assert logic.make_ban_request(123, 'x', days=0) is None
    assert logic.make_ban_request(123, 'x', days=3651) is None
    assert logic.make_ban_request(123, 'x', days=1, permanent=True) is None
    assert logic.make_ban_request(123, 'x', now=FIXED_NOW) is None
    assert logic.make_ban_request(
        123, 'x', days=1, now=datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
    ) is None

    result = logic.RunResult(ok=True, action=logic.SEARCH, data=SEARCH_DATA)
    shown = logic.format_search_result(
        result, '三坑', '刷屏广告',
        select_command='.ops ban select',
        reason_label='封禁原因',
        extra_hint='；封禁时长：7 天',
    )
    assert '1. -vVv-三坑地产-夜殇大宝贝（角色名：夜殇） · 用户 ID=201' in shown
    assert '.ops ban select <序号>' in shown
    assert '.ops dev select' not in shown
    assert '（封禁原因：刷屏广告；封禁时长：7 天）。' in shown
    permanent = logic.format_search_result(
        result, '三坑', '刷屏',
        select_command='.ops ban select',
        reason_label='封禁原因',
        extra_hint='；封禁期限：永久',
    )
    assert '（封禁原因：刷屏；封禁期限：永久）。' in permanent
    # 默认（dev）输出保持原样。
    default = logic.format_search_result(result, '三坑', '联调')
    assert '.ops dev select <序号>' in default and '（添加原因：联调）。' in default

    selection = logic.SearchSelection('三坑', '刷屏', (SEARCH_DATA['items'][0],))
    assert selection.action == logic.GRANT and selection.days is None and selection.permanent is False
    ban_selection = logic.SearchSelection(
        '三坑', '刷屏', (SEARCH_DATA['items'][0],), action=logic.BAN, days=7,
    )
    assert ban_selection.action == logic.BAN and ban_selection.days == 7
    unban_selection = logic.SearchSelection(
        '三坑', '申诉通过', (SEARCH_DATA['items'][0],), action=logic.UNBAN,
    )
    assert unban_selection.action == logic.UNBAN
    assert 'ops ban' in logic.SELECTION_EXPIRED_TEXT
    assert 'ops unban' in logic.SELECTION_EXPIRED_TEXT


# ---------------------------------------------------------------------------
# CrowdSec IP 封禁（.ops ipban / ipunban / ipban list）纯逻辑测试
# ---------------------------------------------------------------------------

IPBAN_DATA = {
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
        'created_at': FIXED_TS,
        'expires_at': FIXED_TS + 24 * 3600,
        'lifted_at': None,
        'managed_by': 'qqbot',
        'source': 'qqbot',
        'created_by': {'type': 'ssh', 'id': '1001'},
        'requested_by': 'qq-123456',
    },
}

IPUNBAN_DATA = {
    'ok': True,
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-unban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-ipunban-1',
    'entry': {
        **IPBAN_DATA['entry'],
        'ban_id': 'ipban-uuid-2',
        'lifted_at': FIXED_TS + 3600,
        'lifted_by': {'type': 'ssh', 'id': '1001'},
        'lift_reason': '误报',
    },
}

IPBAN_LIST_DATA = {
    'ok': True,
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-ban-list',
    'outcome': 'ok',
    'items': [
        {
            'ban_id': 'ipban-perm',
            'target': '203.0.113.10',
            'family': 'ipv4',
            'scope': 'ip',
            'prefixlen': 32,
            'mode': 'permanent',
            'reason': '永久封禁',
            'created_at': FIXED_TS,
            'expires_at': None,
            'lifted_at': None,
            'managed_by': 'qqbot',
            'source': 'qqbot',
            'created_by': {'type': 'ssh', 'id': '1001'},
            'requested_by': 'qq-123456',
        },
        {
            'ban_id': 'ipban-temp',
            'target': '203.0.113.0/24',
            'family': 'ipv4',
            'scope': 'cidr',
            'prefixlen': 24,
            'mode': 'temporary',
            'reason': '端口扫描',
            'created_at': FIXED_TS,
            'expires_at': FIXED_TS + 3600,
            'lifted_at': None,
            'managed_by': 'qqbot',
            'created_by': {'type': 'ssh', 'id': '1001'},
            'requested_by': 'qq-123456',
        },
        {
            'ban_id': 'ipban-expired',
            'target': '2001:db8::/64',
            'family': 'ipv6',
            'scope': 'cidr',
            'prefixlen': 64,
            'mode': 'temporary',
            'reason': 'IPv6 扫描',
            'created_at': FIXED_TS - 7200,
            'expires_at': FIXED_TS - 60,
            'lifted_at': None,
            'managed_by': 'qqbot',
            'created_by': {'type': 'ssh', 'id': '1001'},
        },
        {
            'ban_id': 'ipban-lifted',
            'target': '2001:db8::1',
            'family': 'ipv6',
            'scope': 'ip',
            'prefixlen': 128,
            'mode': 'temporary',
            'reason': '误封',
            'created_at': FIXED_TS,
            'expires_at': FIXED_TS + 7200,
            'lifted_at': FIXED_TS + 100,
            'managed_by': 'qqbot',
            'source': 'host-manual',
            'created_by': {'type': 'ssh', 'id': '1001'},
            'lifted_by': {'type': 'ssh', 'id': '1001'},
            'lift_reason': '申诉',
            'requested_by': 'qq-123456',
        },
    ],
    'total': 4,
    'active_only': False,
}


def _ipban_request(**overrides):
    base = dict(
        action=logic.IPBAN,
        reason='端口扫描',
        expires_at=FIXED_TS + 24 * 3600,
        mode='temporary',
        hours=24,
        target='203.0.113.0/24',
        scope='cidr',
        prefix=24,
    )
    base.update(overrides)
    return logic.Request(**base)


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        ('ipban 203.0.113.10 刷屏 --hours 24', logic.Request(
            logic.IPBAN, reason='刷屏', expires_at=FIXED_TS + 24 * 3600,
            mode='temporary', hours=24, target='203.0.113.10',
            scope='ip', prefix=32,
        )),
        ('ipban 203.0.113.0/24 原因 带空格 --days 7', logic.Request(
            logic.IPBAN, reason='原因 带空格', expires_at=FIXED_TS + 7 * 86400,
            days=7, mode='temporary', target='203.0.113.0/24',
            scope='cidr', prefix=24,
        )),
        ('IPBAN 2001:DB8::/64 扫描 --permanent', logic.Request(
            logic.IPBAN, reason='扫描', permanent=True, mode='permanent',
            target='2001:db8::/64', scope='cidr', prefix=64,
        )),
        ('ipban 2001:DB8::1 扫描 --hours 1', logic.Request(
            logic.IPBAN, reason='扫描', expires_at=FIXED_TS + 3600,
            mode='temporary', hours=1, target='2001:db8::1',
            scope='ip', prefix=128,
        )),
        ('ipban 203.0.113.10/32 扫描 --hours 1', logic.Request(
            logic.IPBAN, reason='扫描', expires_at=FIXED_TS + 3600,
            mode='temporary', hours=1, target='203.0.113.10',
            scope='ip', prefix=32,
        )),
        ('ipunban 203.0.113.0/24 误报', logic.Request(
            logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
            scope='cidr', prefix=24,
        )),
        ('ipunban 203.0.113.10 误报处理', logic.Request(
            logic.IPUNBAN, reason='误报处理', target='203.0.113.10',
            scope='ip', prefix=32,
        )),
        ('ipban list', logic.Request(logic.IPBAN_LIST)),
        ('ipban LIST', logic.Request(logic.IPBAN_LIST)),
        ('ipban list 203.0.113.10', logic.Request(
            logic.IPBAN_LIST, target='203.0.113.10', scope='ip', prefix=32,
        )),
        ('ipban list 2001:DB8::/64', logic.Request(
            logic.IPBAN_LIST, target='2001:db8::/64', scope='cidr', prefix=64,
        )),
    ],
)
def test_parse_ip_commands(raw, expected):
    assert logic.parse_command(raw, now=FIXED_NOW) == expected


@pytest.mark.parametrize(
    'raw',
    [
        'ipban',
        'ipban 203.0.113.10',
        'ipban 203.0.113.10 原因',
        'ipban 203.0.113.10 原因 --hours',
        'ipban 203.0.113.10 原因 --hours 0',
        'ipban 203.0.113.10 原因 --hours 8761',
        'ipban 203.0.113.10 原因 --hours 07',
        'ipban 203.0.113.10 原因 --hours 1.5',
        'ipban 203.0.113.10 原因 --days 0',
        'ipban 203.0.113.10 原因 --days 3651',
        'ipban 203.0.113.10 原因 --days 7 --hours 1',
        'ipban 203.0.113.10 原因 --permanent --days 1',
        'ipban 203.0.113.10 原因 --hours 1 --permanent',
        'ipban 203.0.113.10 原因 --hours 1 extra',
        'ipban 203.0.113.10 --hours 1',
        'ipban 203.0.113.10 原因\x00 --hours 1',
        'ipban 203.0.113.10 刷\n屏 --hours 1',
        'ipban 203.0.113.10 原\x80因 --hours 1',
        'ipban 203.0.113.10 原\x9f因 --hours 1',
        'ipban 203.0.113.10 ' + 'a' * 501 + ' --hours 1',
        'ipban 999.1.1.1 原因 --hours 1',
        'ipban 203.0.113.1/24 原因 --hours 1',
        'ipban 203.0.112.0/23 原因 --hours 1',
        'ipban 10.0.0.0/8 原因 --hours 1',
        'ipban 0.0.0.0/0 原因 --hours 1',
        'ipban 2001:db8::/56 原因 --hours 1',
        'ipban 2001:db8::1%eth0 原因 --hours 1',
        'ipban 127.0.0.1 原因 --hours 1',
        'ipban ::1 原因 --hours 1',
        'ipban 224.0.0.1 原因 --hours 1',
        'ipban 0.0.0.0 原因 --hours 1',
        'ipban 255.255.255.255 原因 --hours 1',
        'ipban fe80::1 原因 --hours 1',
        'ipban "203.0.113.10" 原因 --hours 1',
        'ipunban',
        'ipunban 203.0.113.10',
        'ipunban 0 原因',
        'ipunban 203.0.113.1/24 原因',
        'ipunban 203.0.112.0/23 原因',
        'ipunban 203.0.113.10 a\x01b',
        'ipunban 203.0.113.10 a\x80b',
        'ipunban 203.0.113.10 a\x9fb',
        'ipunban 203.0.113.10 ' + 'x' * 501,
        'ipban list 0',
        'ipban list 203.0.112.0/23',
        'ipban list 123 extra',
        'ipban select 1',
    ],
)
def test_parse_ip_rejects_invalid(raw):
    assert logic.parse_command(raw, now=FIXED_NOW) is None


def test_parse_ip_target_normalization_and_limits():
    assert logic.parse_ip_target('203.0.113.10') == (
        logic.IpTarget('203.0.113.10', 'ipv4', 'ip', 32), '',
    )
    assert logic.parse_ip_target('203.0.113.10/32') == (
        logic.IpTarget('203.0.113.10', 'ipv4', 'ip', 32), '',
    )
    assert logic.parse_ip_target('203.0.113.0/24') == (
        logic.IpTarget('203.0.113.0/24', 'ipv4', 'cidr', 24), '',
    )
    assert logic.parse_ip_target('203.0.113.0/25') == (
        logic.IpTarget('203.0.113.0/25', 'ipv4', 'cidr', 25), '',
    )
    assert logic.parse_ip_target('2001:DB8::1') == (
        logic.IpTarget('2001:db8::1', 'ipv6', 'ip', 128), '',
    )
    assert logic.parse_ip_target('2001:DB8::/64') == (
        logic.IpTarget('2001:db8::/64', 'ipv6', 'cidr', 64), '',
    )
    for bad, keyword in (
        ('203.0.112.0/23', '/24'),
        ('10.0.0.0/8', '/24'),
        ('0.0.0.0/0', '/24'),
        ('2001:db8::/56', '/64'),
        ('2001:db8::1/64', '主机位'),
        ('203.0.113.1/24', '主机位'),
        ('fe80::1%eth0', 'zone'),
        ('127.0.0.1', '不允许'),
        ('::1', '不允许'),
        ('224.0.0.1', '不允许'),
        ('0.0.0.0', '不允许'),
        ('10.0.0.0/24', '不允许'),
        ('172.16.0.0/24', '不允许'),
        ('192.168.0.0/24', '不允许'),
        ('100.64.0.0/24', '不允许'),
        ('198.18.0.0/24', '不允许'),
        ('192.88.99.0/24', '不允许'),
        ('192.0.0.0/24', '不允许'),
        ('fc00::/64', '不允许'),
        ('64:ff9b::/96', '不允许'),
        ('::/96', '不允许'),
        ('2001::/64', '不允许'),
        ('2001:2::/64', '不允许'),
        ('2002::/64', '不允许'),
        ('::ffff:203.0.113.10/128', '不允许'),
        ('ff00::/64', '不允许'),
        (' 203.0.113.10', '格式'),
        ('203.0.113.10 ', '格式'),
        ('', '格式'),
        ('203.0.113.10\n', '格式'),
        ('x' * 65, '格式'),
    ):
        parsed, error = logic.parse_ip_target(bad)
        assert parsed is None and keyword in error, (bad, error)
    assert logic.parse_ip_target(None)[0] is None
    # 显式允许 TEST-NET/文档测试段（与 helper 对齐以便封禁演练）。
    for allowed, expected in (
        ('192.0.2.0/24', logic.IpTarget('192.0.2.0/24', 'ipv4', 'cidr', 24)),
        ('198.51.100.0/24', logic.IpTarget('198.51.100.0/24', 'ipv4', 'cidr', 24)),
        ('203.0.113.0/24', logic.IpTarget('203.0.113.0/24', 'ipv4', 'cidr', 24)),
        ('2001:db8::/64', logic.IpTarget('2001:db8::/64', 'ipv6', 'cidr', 64)),
        ('2001:db8::1', logic.IpTarget('2001:db8::1', 'ipv6', 'ip', 128)),
    ):
        parsed, error = logic.parse_ip_target(allowed)
        assert parsed == expected and error == '', (allowed, error)
    # C1 控制字符在搜索关键字/原因中同样拒绝。
    assert logic.parse_command('dev add 三坑\x80 联调') is None
    assert logic.parse_command('dev add 三坑\x9f 联调') is None


def test_make_ipban_request_validation_and_durations():
    assert logic.make_ipban_request('203.0.113.10', ' 刷屏 ', hours=24, now=FIXED_NOW) == (
        logic.Request(
            logic.IPBAN, reason='刷屏', expires_at=FIXED_TS + 24 * 3600,
            mode='temporary', hours=24, target='203.0.113.10',
            scope='ip', prefix=32,
        )
    )
    assert logic.make_ipban_request(
        '203.0.113.0/24', '刷屏', days=7, now=FIXED_NOW,
    ) == logic.Request(
        logic.IPBAN, reason='刷屏', expires_at=FIXED_TS + 7 * 86400,
        days=7, mode='temporary', target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', permanent=True) == logic.Request(
        logic.IPBAN, reason='刷屏', permanent=True, mode='permanent',
        target='203.0.113.0/24', scope='cidr', prefix=24,
    )
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', now=FIXED_NOW) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', hours=24, days=1) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', hours=24, permanent=True) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', hours=0) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', hours=8761) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', days=3651) is None
    assert logic.make_ipban_request('203.0.112.0/23', '刷屏', hours=1) is None
    assert logic.make_ipban_request('203.0.113.0/24', '  ', hours=1) is None
    assert logic.make_ipban_request('203.0.113.0/24', '刷屏', hours=1, permanent=False, now=FIXED_NOW) == (
        logic.Request(
            logic.IPBAN, reason='刷屏', expires_at=FIXED_TS + 3600,
            mode='temporary', hours=1, target='203.0.113.0/24',
            scope='cidr', prefix=24,
        )
    )
    assert logic.make_ipban_request(
        '203.0.113.0/24', '刷屏', hours=1,
        now=datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
    ) is None


def test_ip_build_runner_argv_and_new_key():
    runner = '/opt/qqbot/local/runner.py'
    expires = int(datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp())
    timed = logic.Request(
        logic.IPBAN, reason='端口扫描; $(id)', expires_at=expires,
        mode='temporary', hours=24, target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    assert logic.build_runner_argv('py', runner, timed, key='qqbot-ipban-1') == [
        'py', '-I', runner, 'ipban', '203.0.113.0/24',
        '2027-01-01T00:00:00Z', '端口扫描; $(id)', 'qqbot-ipban-1',
    ]
    permanent = logic.Request(
        logic.IPBAN, reason='刷屏', permanent=True, mode='permanent',
        target='2001:db8::1', scope='ip', prefix=128,
    )
    assert logic.build_runner_argv('py', runner, permanent, key='qqbot-ipban-2') == [
        'py', '-I', runner, 'ipban', '2001:db8::1', '-', '刷屏', 'qqbot-ipban-2',
    ]
    unban = logic.Request(
        logic.IPUNBAN, reason='误报', target='203.0.113.10',
        scope='ip', prefix=32,
    )
    assert logic.build_runner_argv('py', runner, unban, key='qqbot-ipunban-1') == [
        'py', '-I', runner, 'ipunban', '203.0.113.10', '误报', 'qqbot-ipunban-1',
    ]
    assert logic.build_runner_argv('py', runner, logic.Request(logic.IPBAN_LIST)) == [
        'py', '-I', runner, 'ipban-list',
    ]
    assert logic.build_runner_argv(
        'py', runner,
        logic.Request(
            logic.IPBAN_LIST, target='203.0.113.10', scope='ip', prefix=32,
        ),
    ) == ['py', '-I', runner, 'ipban-list', '203.0.113.10']
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, timed)  # 缺 key
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, timed, key='bad key')
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner,
            logic.Request(logic.IPBAN, reason='x', permanent=True, target='203.0.112.0/23'),
            key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner,
            logic.Request(
                logic.IPBAN, reason='x', permanent=True, expires_at=expires,
                target='203.0.113.10',
            ),
            key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner,
            logic.Request(logic.IPBAN, reason='x', hours=1, target='203.0.113.10'),
            key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner,
            logic.Request(logic.IPUNBAN, reason='x', permanent=True, target='203.0.113.10'),
            key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv('py', runner, unban)
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner,
            logic.Request(logic.IPBAN_LIST, target='203.0.113.10'),
            key='k',
        )
    with pytest.raises(ValueError):
        logic.build_runner_argv(
            'py', runner, logic.Request(logic.IPBAN_LIST, reason='x'),
        )
    now = datetime(2026, 12, 31, 8, 9, 10, tzinfo=timezone.utc)
    assert logic.new_key(logic.IPBAN, now=now, token='abc') == 'qqbot-ipban-20261231T080910Z-abc'
    assert logic.new_key(logic.IPUNBAN, now=now, token='abc') == 'qqbot-ipunban-20261231T080910Z-abc'
    for action in (logic.IPBAN, logic.IPUNBAN):
        assert logic._KEY_RE.fullmatch(logic.new_key(action))
    with pytest.raises(ValueError):
        logic.new_key(logic.IPBAN_LIST)


def test_parse_runner_output_ipban_ok_and_strict_validation():
    request = _ipban_request()
    ok = logic.parse_runner_output('ipban', 0, json.dumps(IPBAN_DATA), '', request)
    assert ok.ok and ok.action == logic.IPBAN and ok.uncertain is False
    assert ok.data['entry']['ban_id'] == 'ipban-uuid-1'
    # 请求绑定：永久 ⇔ expires_at 为空；临时必须精确等于请求 expires_at。
    permanent_request = logic.Request(
        logic.IPBAN, reason='端口扫描', permanent=True, mode='permanent',
        target='203.0.113.0/24', scope='cidr', prefix=24,
    )
    assert not logic.parse_runner_output('ipban', 0, json.dumps(IPBAN_DATA), '', permanent_request).ok
    permanent_data = dict(
        IPBAN_DATA,
        entry=dict(IPBAN_DATA['entry'], mode='permanent', expires_at=None),
    )
    assert logic.parse_runner_output('ipban', 0, json.dumps(permanent_data), '', permanent_request).ok
    assert not logic.parse_runner_output('ipban', 0, json.dumps(permanent_data), '', request).ok
    wrong_expires = dict(
        IPBAN_DATA,
        entry=dict(IPBAN_DATA['entry'], expires_at=FIXED_TS + 48 * 3600),
    )
    assert not logic.parse_runner_output('ipban', 0, json.dumps(wrong_expires), '', request).ok
    # 幂等重放：ban 响应允许 lifted_at 非空；非重放不允许。
    lifted_data = dict(
        IPBAN_DATA,
        idempotent_replay=True,
        entry=dict(IPBAN_DATA['entry'], lifted_at=FIXED_TS + 600),
    )
    reloaded = logic.parse_runner_output('ipban', 0, json.dumps(lifted_data), '', request)
    assert reloaded.ok
    assert not logic.parse_runner_output(
        'ipban', 0, json.dumps(dict(lifted_data, idempotent_replay=False)), '', request,
    ).ok
    bad_payloads = [
        dict(IPBAN_DATA, protocol='other'),
        dict(IPBAN_DATA, action='ip-unban'),
        dict(IPBAN_DATA, outcome='ok'),
        dict(IPBAN_DATA, idempotent_replay='false'),
        dict(IPBAN_DATA, operation_id=''),
        dict(IPBAN_DATA, operation_id='op\n1'),
        dict(IPBAN_DATA, entry='x'),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], ban_id='')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], target='203.0.113.10')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], target='203.0.113.1/24')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], family='ipv6')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], scope='ip')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], prefixlen=25)),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], mode='permanent')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], reason='')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], reason='a\x00b')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], created_at='x')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], created_at=253402300800)),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], expires_at=FIXED_TS - 1)),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], lifted_at='x')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], created_by={'type': 'ssh'})),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], requested_by='bad value!')),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], managed_by='x' * 33)),
        dict(IPBAN_DATA, entry=dict(IPBAN_DATA['entry'], lift_reason='a\x01b')),
    ]
    for bad in bad_payloads:
        result = logic.parse_runner_output('ipban', 0, json.dumps(bad), '', request)
        assert not result.ok and result.uncertain is True, bad
    # 目标不匹配请求。
    other_request = _ipban_request(target='203.0.113.10', scope='ip', prefix=32)
    assert not logic.parse_runner_output('ipban', 0, json.dumps(IPBAN_DATA), '', other_request).ok


def test_parse_runner_output_ipunban_and_list_validation():
    request = logic.Request(
        logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    ok = logic.parse_runner_output('ipunban', 0, json.dumps(IPUNBAN_DATA), '', request)
    assert ok.ok and ok.action == logic.IPUNBAN and ok.uncertain is False
    assert ok.data['entry']['lifted_at'] == FIXED_TS + 3600
    not_lifted = dict(IPUNBAN_DATA, entry=dict(IPUNBAN_DATA['entry'], lifted_at=None))
    bad = logic.parse_runner_output('ipunban', 0, json.dumps(not_lifted), '', request)
    assert not bad.ok and bad.uncertain is True
    wrong_action = dict(IPUNBAN_DATA, action='ip-ban')
    assert not logic.parse_runner_output('ipunban', 0, json.dumps(wrong_action), '', request).ok
    wrong_target = logic.Request(
        logic.IPUNBAN, reason='误报', target='198.51.100.10', scope='ip', prefix=32,
    )
    assert not logic.parse_runner_output('ipunban', 0, json.dumps(IPUNBAN_DATA), '', wrong_target).ok
    # H2：更宽 CIDR 解封包含的 /32 条目时允许 entry 被请求目标包含。
    contained = dict(
        IPUNBAN_DATA,
        entry=dict(
            IPUNBAN_DATA['entry'], target='203.0.113.10', scope='ip', prefixlen=32,
            family='ipv4',
        ),
    )
    contained_req = logic.Request(
        logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    assert logic.parse_runner_output('ipunban', 0, json.dumps(contained), '', contained_req).ok
    # 等价的旧 /32 scope=cidr 也表示也接受并可通过重叠关系。
    legacy_contained = dict(
        contained,
        entry=dict(contained['entry'], target='203.0.113.10/32', scope='cidr'),
    )
    assert logic.parse_runner_output('ipunban', 0, json.dumps(legacy_contained), '', contained_req).ok

    listed = logic.parse_runner_output('ipban-list', 0, json.dumps(IPBAN_LIST_DATA), '')
    assert listed.ok and listed.action == logic.IPBAN_LIST and listed.uncertain is False
    assert len(listed.data['items']) == 4
    filtered_req = logic.Request(
        logic.IPBAN_LIST, target='203.0.113.10', scope='ip', prefix=32,
    )
    filtered_data = dict(
        IPBAN_LIST_DATA,
        items=[dict(IPBAN_LIST_DATA['items'][0])],
        total=1,
        active_only=True,
    )
    assert logic.parse_runner_output(
        'ipban-list', 0, json.dumps(filtered_data), '', filtered_req,
    ).ok
    # H3：list 过滤按 overlap/contains 语义校验，而非字符串精确相等。
    assert logic.parse_runner_output(
        'ipban-list', 0, json.dumps(filtered_data), '',
        logic.Request(logic.IPBAN_LIST, target='203.0.113.0/24', scope='cidr', prefix=24),
    ).ok
    covering_data = dict(IPBAN_LIST_DATA, items=[IPBAN_LIST_DATA['items'][1]], total=1)
    assert logic.parse_runner_output(
        'ipban-list', 0, json.dumps(covering_data), '', filtered_req,
    ).ok
    assert not logic.parse_runner_output(
        'ipban-list', 0, json.dumps(filtered_data), '',
        logic.Request(logic.IPBAN_LIST, target='198.51.100.0/24', scope='cidr', prefix=24),
    ).ok
    bad_payloads = [
        dict(IPBAN_LIST_DATA, protocol='other'),
        dict(IPBAN_LIST_DATA, action='ip-ban'),
        dict(IPBAN_LIST_DATA, outcome='applied'),
        dict(IPBAN_LIST_DATA, items='x'),
        dict(IPBAN_LIST_DATA, total='4'),
        dict(IPBAN_LIST_DATA, total=3),
        dict(IPBAN_LIST_DATA, active_only='no'),
        dict(IPBAN_LIST_DATA, items=[IPBAN_LIST_DATA['items'][0], IPBAN_LIST_DATA['items'][0]]),
        dict(IPBAN_LIST_DATA, items=[dict(IPBAN_LIST_DATA['items'][0], target='203.0.113.1/24')]),
        dict(IPBAN_LIST_DATA, items=[dict(IPBAN_LIST_DATA['items'][0], prefixlen=16)]),
    ]
    for bad in bad_payloads:
        result = logic.parse_runner_output('ipban-list', 0, json.dumps(bad), '')
        assert not result.ok and result.uncertain is False, bad


def test_parse_runner_output_ip_failure_classification():
    rejected = {
        'ok': False,
        'outcome': 'rejected',
        'error_code': 'IP_ALREADY_BANNED',
        'error': '该 IP/CIDR 已处于封禁中',
        'uncertain': False,
    }
    result = logic.parse_runner_output('ipban', 1, json.dumps(rejected), '')
    assert not result.ok and result.uncertain is False
    assert result.error == '该 IP/CIDR 已处于封禁中'
    assert result.data['error_code'] == 'IP_ALREADY_BANNED'
    code_only = logic.parse_runner_output(
        'ipunban', 1,
        json.dumps({'ok': False, 'outcome': 'rejected', 'error_code': 'IP_NOT_QQBOT_MANAGED'}),
        '',
    )
    assert not code_only.ok and code_only.uncertain is False
    assert code_only.error == '该封禁条目非 qqbot 创建，不能通过此处解封'
    covered = logic.parse_runner_output(
        'ipunban', 1,
        json.dumps({'ok': False, 'outcome': 'rejected', 'error_code': 'IP_COVERED_BY_BROADER'}),
        '',
    )
    assert '更宽' in covered.error
    english = logic.parse_runner_output(
        'ipunban', 1,
        json.dumps({
            'ok': False, 'outcome': 'rejected',
            'error_code': 'IP_NOT_QQBOT_MANAGED',
            'error': 'entry is not managed by qqbot',
        }),
        '',
    )
    assert not english.ok and english.uncertain is False
    assert english.error == '该封禁条目非 qqbot 创建，不能通过此处解封'
    assert english.data['error'] == 'entry is not managed by qqbot'
    unknown_mapped = logic.parse_runner_output(
        'ipban', 1,
        json.dumps({
            'ok': False, 'outcome': 'unknown',
            'error_code': 'INTERNAL_ERROR', 'error': 'host operation unknown',
        }),
        '',
    )
    assert not unknown_mapped.ok and unknown_mapped.uncertain is True
    assert unknown_mapped.error == '主机内部错误'
    assert unknown_mapped.data['error'] == 'host operation unknown'
    unknown = logic.parse_runner_output(
        'ipban', 1, json.dumps({'ok': False, 'outcome': 'unknown', 'error': '主机结果未知'}), '',
    )
    assert not unknown.ok and unknown.uncertain is True and unknown.error == '主机结果未知'
    plain = logic.parse_runner_output(
        'ipunban', 1, json.dumps({'ok': False, 'error': '失败', 'uncertain': False}), '',
    )
    assert not plain.ok and plain.uncertain is False
    assert logic.parse_runner_output('ipban', 0, 'not json', '').uncertain is True
    assert logic.parse_runner_output('ipunban', 7, '', 'Traceback').uncertain is True
    assert logic.parse_runner_output('ipban-list', 7, '', 'Traceback').uncertain is False
    nonzero_ok = logic.parse_runner_output('ipban', 1, json.dumps(IPBAN_DATA), '')
    assert not nonzero_ok.ok and nonzero_ok.uncertain is True


def test_ip_preview_and_result_formatting():
    timed = _ipban_request()
    preview = logic.preview_text(timed)
    assert '即将封禁 IP：203.0.113.0/24（IPv4 CIDR，/24）' in preview
    assert '原因：端口扫描' in preview
    assert '封禁模式：临时封禁（24 小时）' in preview
    assert '到期时间：' in preview and 'UTC' in preview and '本地' in preview
    assert '.ops confirm' in preview and '60 秒' in preview
    days_req = logic.Request(
        logic.IPBAN, reason='扫描', expires_at=FIXED_TS + 2 * 86400,
        days=2, mode='temporary', target='203.0.113.10', scope='ip', prefix=32,
    )
    days_preview = logic.preview_text(days_req)
    assert '203.0.113.10（IPv4 单 IP，/32）' in days_preview
    assert '封禁模式：临时封禁（2 天）' in days_preview
    permanent = logic.Request(
        logic.IPBAN, reason='永久原因', permanent=True, mode='permanent',
        target='2001:db8::/64', scope='cidr', prefix=64,
    )
    permanent_preview = logic.preview_text(permanent)
    assert '2001:db8::/64（IPv6 CIDR，/64）' in permanent_preview
    assert '封禁模式：永久封禁' in permanent_preview and '到期时间：永久' in permanent_preview
    unban_req = logic.Request(
        logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    unban_preview = logic.preview_text(unban_req)
    assert '即将解封 IP：203.0.113.0/24（IPv4 CIDR，/24）' in unban_preview
    assert '原因：误报' in unban_preview
    assert '仅解封由 qqbot 创建的条目' in unban_preview and '.ops confirm' in unban_preview
    with pytest.raises(ValueError):
        logic.preview_text(logic.Request(logic.IPBAN_LIST))

    shown = logic.format_ipban_result(
        timed, logic.RunResult(ok=True, action=logic.IPBAN, data=IPBAN_DATA), 'qqbot-ipban-1',
    )
    assert '已封禁 IP：203.0.113.0/24（IPv4 CIDR，/24）' in shown
    assert '封禁原因：端口扫描' in shown
    assert '封禁模式：临时封禁（24 小时）' in shown
    assert '到期时间：' in shown and 'UTC' in shown
    assert '封禁 ID：ipban-uuid-1' in shown and '操作 ID：op-ipban-1' in shown
    assert '幂等重放' not in shown

    permanent_data = dict(
        IPBAN_DATA,
        entry=dict(IPBAN_DATA['entry'], mode='permanent', expires_at=None),
    )
    permanent_shown = logic.format_ipban_result(
        permanent,
        logic.RunResult(ok=True, action=logic.IPBAN, data=permanent_data),
        'qqbot-ipban-2',
    )
    assert '封禁模式：永久封禁' in permanent_shown and '封禁期限：永久' in permanent_shown

    replay_lifted = dict(
        IPBAN_DATA,
        idempotent_replay=True,
        entry=dict(IPBAN_DATA['entry'], lifted_at=FIXED_TS + 600),
    )
    replay_shown = logic.format_ipban_result(
        timed, logic.RunResult(ok=True, action=logic.IPBAN, data=replay_lifted), 'k',
    )
    assert '幂等重放：该 IP 封禁已生效（当前已解封）。' in replay_shown
    replay_unlifted = dict(IPBAN_DATA, idempotent_replay=True)
    assert '幂等重放：该 IP 封禁已生效（本次未重复执行）。' in logic.format_ipban_result(
        timed, logic.RunResult(ok=True, action=logic.IPBAN, data=replay_unlifted), 'k',
    )

    unban_shown = logic.format_ipban_result(
        unban_req,
        logic.RunResult(ok=True, action=logic.IPUNBAN, data=IPUNBAN_DATA),
        'qqbot-ipunban-1',
    )
    assert '已解封 IP：203.0.113.0/24（IPv4 CIDR，/24）' in unban_shown
    assert '解封原因：误报' in unban_shown
    assert '解封时间：' in unban_shown
    assert '封禁 ID：ipban-uuid-2' in unban_shown and '操作 ID：op-ipunban-1' in unban_shown
    assert '仅解封由 qqbot 创建的条目' in unban_shown

    failed = logic.format_ipban_result(
        timed, logic.RunResult(ok=False, action=logic.IPBAN, error='主机失败'), 'k1',
    )
    assert failed == '操作未完成：主机失败'
    uncertain = logic.format_ipban_result(
        timed,
        logic.RunResult(
            ok=False, action=logic.IPBAN, error='请求超时或结果未知', uncertain=True,
        ),
        'qqbot-ipban-x',
    )
    assert '操作未完成：请求超时或结果未知' in uncertain
    assert '.ops ipban list 203.0.113.0/24' in uncertain
    assert '600 秒内' in uncertain and '复用原操作键 qqbot-ipban-x' in uncertain
    rejected = logic.format_ipban_result(
        timed,
        logic.RunResult(
            ok=False, action=logic.IPBAN, error='该 IP/CIDR 已处于封禁中',
            data={'outcome': 'rejected', 'error_code': 'IP_ALREADY_BANNED'},
        ),
        'qqbot-ipban-x',
    )
    assert rejected == '操作未完成：该 IP/CIDR 已处于封禁中'
    assert '复用原操作键' not in rejected


def test_ip_list_formatting_status_and_metadata():
    text = logic.format_ipban_list_result(
        logic.RunResult(ok=True, action=logic.IPBAN_LIST, data=IPBAN_LIST_DATA),
        now=FIXED_TS + 1800,
    )
    assert 'IP 封禁记录（共 4 条，含已解封/已到期）：' in text
    assert '1. 203.0.113.10（IPv4 单 IP，/32） · 永久封禁（生效中）' in text
    assert '2. 203.0.113.0/24（IPv4 CIDR，/24） · 临时封禁（至 ' in text
    assert '3. 2001:db8::/64（IPv6 CIDR，/64） · 已到期（' in text
    assert '4. 2001:db8::1（IPv6 单 IP，/128） · 已解封（' in text
    assert '原因：端口扫描' in text and '模式：临时' in text
    assert '操作者 ssh/1001' in text
    assert 'managed_by=qqbot' in text and 'source=qqbot' in text
    assert 'requested_by=qq-123456' in text
    assert 'source=host-manual' in text
    assert '解封原因：申诉' in text
    filtered = logic.format_ipban_list_result(
        logic.RunResult(
            ok=True, action=logic.IPBAN_LIST,
            data=dict(
                IPBAN_LIST_DATA, items=[IPBAN_LIST_DATA['items'][0]],
                total=1, active_only=True,
            ),
        ),
        target='203.0.113.10', now=FIXED_TS + 1800,
    )
    assert 'IP 封禁记录（目标 203.0.113.10，共 1 条，仅生效中）：' in filtered
    empty = logic.format_ipban_list_result(
        logic.RunResult(
            ok=True, action=logic.IPBAN_LIST,
            data=dict(IPBAN_LIST_DATA, items=[], total=0),
        ),
    )
    assert '（无记录）' in empty and '共 0 条' in empty
    failed = logic.format_ipban_list_result(
        logic.RunResult(ok=False, action=logic.IPBAN_LIST, error='连接失败'),
    )
    assert failed == '查询失败：连接失败'
    many = [
        dict(
            IPBAN_LIST_DATA['items'][0], ban_id=f'ban-{i}', target=f'203.0.113.{i}',
            reason='原因' * 80,
        )
        for i in range(15)
    ]
    limited = logic.format_ipban_list_result(
        logic.RunResult(
            ok=True, action=logic.IPBAN_LIST,
            data=dict(IPBAN_LIST_DATA, items=many, total=15),
        ),
        now=FIXED_TS,
    )
    assert '10. ' in limited and '11. ' not in limited
    assert '仅显示前 10 条，其余 5 条' in limited
    assert len(limited) < 4000


def test_audit_record_ipban_and_list():
    operator = logic.Operator(qq_id='999999', nickname='群友', card='群名片')
    request = _ipban_request(days=None, hours=24)
    intent = logic.audit_record(
        operator, 123456789, logic.IPBAN, ok=None, request=request, key='qqbot-ipban-1', phase='intent',
    )
    assert intent['action'] == logic.IPBAN
    assert intent['target'] == '203.0.113.0/24'
    assert intent['scope'] == 'cidr' and intent['prefix'] == 24
    assert intent['mode'] == 'temporary' and intent['duration'] == '24h'
    assert intent['expires_at'] == FIXED_TS + 24 * 3600
    assert intent['reason'] == '端口扫描'
    assert intent['key'] == 'qqbot-ipban-1'
    assert intent['permanent'] is False
    result = logic.audit_record(
        operator, 123456789, logic.IPBAN, ok=True, request=request,
        key='qqbot-ipban-1',
        result=logic.RunResult(ok=True, action=logic.IPBAN, data=IPBAN_DATA),
    )
    assert result['phase'] == 'result' and result['ok'] is True
    assert result['ban_id'] == 'ipban-uuid-1'
    assert result['result']['operation_id'] == 'op-ipban-1'
    assert result['result']['ban_id'] == 'ipban-uuid-1'
    assert result['result']['outcome'] == 'applied'
    assert result['result']['idempotent_replay'] is False
    assert result['result']['target'] == '203.0.113.0/24'
    assert result['result']['mode'] == 'temporary'

    permanent = logic.Request(
        logic.IPBAN, reason='永久原因', permanent=True, mode='permanent',
        target='203.0.113.10', scope='ip', prefix=32,
    )
    perm_intent = logic.audit_record(
        operator, 123456789, logic.IPBAN, ok=None, request=permanent,
        key='k2', phase='intent',
    )
    assert perm_intent['mode'] == 'permanent' and perm_intent['duration'] == 'permanent'
    assert perm_intent['expires_at'] is None and perm_intent['permanent'] is True

    unban_req = logic.Request(
        logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
        scope='cidr', prefix=24,
    )
    unban_record = logic.audit_record(
        operator, 123456789, logic.IPUNBAN, ok=True, request=unban_req, key='k3',
        result=logic.RunResult(ok=True, action=logic.IPUNBAN, data=IPUNBAN_DATA),
    )
    assert unban_record['target'] == '203.0.113.0/24'
    assert unban_record['scope'] == 'cidr' and unban_record['prefix'] == 24
    assert unban_record['reason'] == '误报'
    assert unban_record['ban_id'] == 'ipban-uuid-2'
    assert unban_record['result']['operation_id'] == 'op-ipunban-1'
    assert unban_record['mode'] is None and unban_record['duration'] is None

    rejected = logic.audit_record(
        operator, 123456789, logic.IPBAN, ok=False, request=request, key='k4',
        result=logic.RunResult(
            ok=False, action=logic.IPBAN, error='该 IP/CIDR 已处于封禁中',
            data={
                'ok': False, 'outcome': 'rejected',
                'error_code': 'IP_ALREADY_BANNED',
            },
        ),
        error='该 IP/CIDR 已处于封禁中',
    )
    assert rejected['result']['outcome'] == 'rejected'
    assert rejected['result']['error_code'] == 'IP_ALREADY_BANNED'

    list_req = logic.Request(
        logic.IPBAN_LIST, target='203.0.113.10', scope='ip', prefix=32,
    )
    listed = logic.audit_record(
        operator, 123456789, logic.IPBAN_LIST, ok=True, request=list_req,
        result=logic.RunResult(ok=True, action=logic.IPBAN_LIST, data=IPBAN_LIST_DATA),
    )
    assert listed['target'] == '203.0.113.10'
    assert listed['scope'] == 'ip' and listed['prefix'] == 32
    assert listed['result'] == {'outcome': 'ok', 'total': 4, 'active_only': False}


def test_run_runner_ip_argv_and_timeout(tmp_path):
    body = '''import json, sys
args = sys.argv[1:]
assert args[0] == 'ipban' and args[1] == '203.0.113.0/24'
assert args[3] == '端口扫描; $(id)'
payload = dict(IPBAN_DATA)
payload['operation_id'] = json.dumps(args, ensure_ascii=False)
print(json.dumps(payload, ensure_ascii=False))
'''.replace('IPBAN_DATA', repr(IPBAN_DATA))
    runner = _script(tmp_path, 'ipban_runner.py', body)
    request = _ipban_request(reason='端口扫描; $(id)')
    result = logic.run_runner(str(runner), request, key='qqbot-ipban-1', python=sys.executable)
    assert result.ok
    argv = json.loads(result.data['operation_id'])
    assert argv == [
        'ipban', '203.0.113.0/24', logic.iso_utc(FIXED_TS + 24 * 3600),
        '端口扫描; $(id)', 'qqbot-ipban-1',
    ]
    sleep_runner = _script(tmp_path, 'sleep_ip_runner.py', FAKE_SLEEP)
    for request_obj, key, uncertain in (
        (_ipban_request(), 'k', True),
        (logic.Request(
            logic.IPUNBAN, reason='误报', target='203.0.113.0/24',
            scope='cidr', prefix=24,
        ), 'k', True),
        (logic.Request(logic.IPBAN_LIST), None, False),
    ):
        res = logic.run_runner(
            str(sleep_runner), request_obj, key=key, python=sys.executable, timeout=0.2,
        )
        assert not res.ok and res.uncertain is uncertain
        if request_obj.action == logic.IPBAN_LIST:
            assert '超时' in res.error
        else:
            assert '超时或结果未知' in res.error and '.ops ipban list' in res.error


def test_ip_list_legacy_host_manual_entries_and_empty_reason():
    legacy_v4 = {
        'ban_id': 'legacy-v4',
        'target': '203.0.113.10/32',
        'family': 'ipv4',
        'scope': 'cidr',
        'prefixlen': 32,
        'mode': 'permanent',
        'reason': '',
        'created_at': FIXED_TS,
        'expires_at': None,
        'lifted_at': None,
        'managed_by': 'host-manual',
        'source': 'host-manual',
        'created_by': {'type': 'host', 'id': 'security'},
    }
    legacy_v6 = {
        'ban_id': 'legacy-v6',
        'target': '2001:db8::1/128',
        'family': 'ipv6',
        'scope': 'cidr',
        'prefixlen': 128,
        'mode': 'permanent',
        'reason': '',
        'created_at': FIXED_TS,
        'expires_at': None,
        'lifted_at': None,
        'managed_by': 'host-manual',
        'created_by': {'type': 'host', 'id': '-'},
    }
    def legacy_net(ban_id, target, family, prefixlen, scope='cidr'):
        return {
            'ban_id': ban_id, 'target': target, 'family': family, 'scope': scope,
            'prefixlen': prefixlen, 'mode': 'permanent', 'reason': '',
            'created_at': FIXED_TS, 'expires_at': None, 'lifted_at': None,
            'managed_by': 'host-manual', 'created_by': {'type': 'host', 'id': 'security'},
        }

    private_legacy = [
        legacy_net('legacy-10', '10.0.0.0/8', 'ipv4', 8),
        legacy_net('legacy-192', '192.168.0.0/16', 'ipv4', 16),
        legacy_net('legacy-cgnat', '100.64.0.0/10', 'ipv4', 10),
        legacy_net('legacy-ula', 'fc00::/7', 'ipv6', 7),
        legacy_net('legacy-mapped', '::ffff:203.0.113.7', 'ipv6', 128, 'ip'),
    ]
    qqbot_entry = dict(IPBAN_LIST_DATA['items'][0])
    legacy_data = {
        'ok': True,
        'protocol': 'ybb-ip-ban-v1',
        'action': 'ip-ban-list',
        'outcome': 'ok',
        'items': [legacy_v4, legacy_v6, *private_legacy, qqbot_entry],
        'total': 8,
        'active_only': False,
    }
    assert logic.valid_ip_entry(legacy_v4, allow_host_manual_empty_reason=True)
    assert logic.valid_ip_entry(legacy_v6, allow_host_manual_empty_reason=True)
    for item in private_legacy:
        assert logic.valid_ip_entry(item, allow_host_manual_empty_reason=True), item
        assert not logic.valid_ip_entry(item), item
    assert not logic.valid_ip_entry(legacy_v4)
    parsed = logic.parse_runner_output('ipban-list', 0, json.dumps(legacy_data), '')
    assert parsed.ok
    shown = logic.format_ipban_list_result(parsed, now=FIXED_TS)
    assert '203.0.113.10（IPv4 单 IP，/32） · 永久封禁（生效中）' in shown
    assert '2001:db8::1（IPv6 单 IP，/128） · 永久封禁（生效中）' in shown
    assert '10.0.0.0/8（IPv4 CIDR，/8） · 永久封禁（生效中）' in shown
    assert '::ffff:203.0.113.7（IPv6 单 IP，/128） · 永久封禁（生效中）' in shown
    assert '原因：（空）' in shown
    assert 'managed_by=host-manual' in shown and 'source=host-manual' in shown
    # qqbot 条目即使为 list 也仍拒绝私网/保留/映射目标。
    qqbot_private = legacy_net('qq-private', '10.0.0.0/8', 'ipv4', 8)
    qqbot_private.update({
        'managed_by': 'qqbot', 'source': 'qqbot',
        'created_by': {'type': 'ssh', 'id': '1001'},
    })
    assert not logic.valid_ip_entry(qqbot_private, allow_host_manual_empty_reason=True)
    assert not logic.parse_runner_output(
        'ipban-list', 0,
        json.dumps(dict(legacy_data, items=[qqbot_private], total=1)), '',
    ).ok
    # 非 host-manual 条目空原因仍拒绝。
    qqbot_empty_reason = dict(
        qqbot_entry, reason='',
    )
    bad_data = dict(legacy_data, items=[qqbot_empty_reason], total=1)
    bad = logic.parse_runner_output('ipban-list', 0, json.dumps(bad_data), '')
    assert not bad.ok and bad.uncertain is False
    # host-manual 的非单 IP 旧 /24 空原因也兼容；qqbot 写响应空原因仍拒绝。
    legacy_24 = dict(
        legacy_v4, ban_id='legacy-24', target='203.0.113.0/24', scope='cidr', prefixlen=24,
    )
    assert logic.valid_ip_entry(legacy_24, allow_host_manual_empty_reason=True)
    assert not logic.valid_ip_entry(
        dict(legacy_24, managed_by='qqbot', source='qqbot', created_by={'type': 'ssh', 'id': '1001'}),
        allow_host_manual_empty_reason=True,
    )
    ban_empty_reason = dict(
        IPBAN_DATA,
        entry=dict(IPBAN_DATA['entry'], reason='', managed_by='host-manual', source='host-manual'),
    )
    assert not logic.parse_runner_output(
        'ipban', 0, json.dumps(ban_empty_reason), '', _ipban_request(),
    ).ok


def test_run_runner_passes_requested_by_env_for_ip_actions(tmp_path):
    body = '''import json, os, sys
payload = dict(IPBAN_DATA)
payload['operation_id'] = os.environ.get('QQBOT_OPS_REQUESTED_BY', '') or 'missing'
print(json.dumps(payload, ensure_ascii=False))
'''.replace('IPBAN_DATA', repr(IPBAN_DATA))
    runner = _script(tmp_path, 'env_ipban_runner.py', body)
    request = _ipban_request()
    result = logic.run_runner(
        str(runner), request, key='qqbot-ipban-1', python=sys.executable,
        requested_by='qq-123456',
    )
    assert result.ok and result.data['operation_id'] == 'qq-123456'
    missing = logic.run_runner(
        str(runner), request, key='qqbot-ipban-1', python=sys.executable,
    )
    assert missing.ok and missing.data['operation_id'] == 'missing'
    bad = logic.run_runner(
        str(runner), request, key='qqbot-ipban-1', python=sys.executable,
        requested_by='bad value!',
    )
    assert not bad.ok and 'requested_by' in bad.error
