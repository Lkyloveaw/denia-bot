"""本地 runner 新封禁动作测试：只 mock 本地策略 CLI，不连生产 SSH、不真实封禁。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / 'local-sync' / 'ybbubble_ops_runner.py'
if not RUNNER_PATH.is_file():  # 兼容只拷贝了 nonebot 目录的环境
    RUNNER_PATH = Path(__file__).resolve().parents[1] / 'local-sync' / 'ybbubble_ops_runner.py'


def _load_runner():
    spec = importlib.util.spec_from_file_location('ybbubble_ops_runner_under_test', RUNNER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load_runner()

TS = 1767268800
PROFILE = {'eims_user_id': 123, 'voice_name': '三坑', 'character_name': '夜殇'}
BAN_OK = {
    'protocol': 'ybb-policy-v1',
    'action': 'account-ban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-ban-1',
    'ban': {
        'ban_id': 'ban-uuid-1',
        'eims_user_id': 123,
        'reason': '刷屏广告',
        'created_at': TS,
        'expires_at': TS + 7 * 86400,
        'lifted_at': None,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
    },
    'target_profile': PROFILE,
    'revoked_sessions': 2,
    'revoked_tickets': 1,
    'debug_token': 'SECRET-TOKEN',
}
UNBAN_OK = {
    'protocol': 'ybb-policy-v1',
    'action': 'account-unban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-unban-1',
    'ban': {
        'ban_id': 'ban-uuid-1',
        'eims_user_id': 123,
        'reason': '刷屏广告',
        'created_at': TS,
        'expires_at': TS + 7 * 86400,
        'lifted_at': TS + 3600,
        'created_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lifted_by': {'type': 'ssh', 'id': '1001', 'tier': None},
        'lift_reason': '申诉通过',
    },
    'target_profile': PROFILE,
}
LIST_OK = {
    'protocol': 'ybb-policy-v1',
    'action': 'account-ban-list',
    'outcome': 'ok',
    'items': [BAN_OK['ban'], dict(UNBAN_OK['ban'], ban_id='ban-uuid-2')],
    'total': 2,
    'active_only': False,
    'target_profile': PROFILE,
}

FAKE_POLICY = '''import json, os, sys
argv = sys.argv[1:]
record = os.environ.get("FAKE_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv, ensure_ascii=False) + "\\n")
payload = os.environ.get("FAKE_RESPONSE", "")
if payload:
    print(payload)
stderr = os.environ.get("FAKE_STDERR", "")
if stderr:
    sys.stderr.write(stderr)
sys.exit(int(os.environ.get("FAKE_RC", "0")))
'''


@pytest.fixture
def policy(tmp_path, monkeypatch, capsys):
    script = tmp_path / 'fake-policy.py'
    script.write_text(FAKE_POLICY, encoding='utf-8')
    record = tmp_path / 'argv.jsonl'
    monkeypatch.setenv('OPS_POLICY_SCRIPT', str(script))
    monkeypatch.setenv('OPS_SSH_HOST', 'loopback-alias')
    monkeypatch.setenv('OPS_PYTHON', sys.executable)
    monkeypatch.delenv('OPS_SSH_IDENTITY', raising=False)
    monkeypatch.setenv('FAKE_RECORD', str(record))
    monkeypatch.delenv('FAKE_RESPONSE', raising=False)
    monkeypatch.delenv('FAKE_STDERR', raising=False)
    monkeypatch.setenv('FAKE_RC', '0')

    class Policy:
        record_path = record

        @staticmethod
        def call(args, *, response=None, rc=0, stderr=''):
            if response is not None:
                monkeypatch.setenv(
                    'FAKE_RESPONSE',
                    response if isinstance(response, str) else json.dumps(response, ensure_ascii=False),
                )
            else:
                monkeypatch.delenv('FAKE_RESPONSE', raising=False)
            monkeypatch.setenv('FAKE_RC', str(rc))
            monkeypatch.setenv('FAKE_STDERR', stderr)
            capsys.readouterr()
            runner.main(args)
            out = capsys.readouterr().out
            parsed = json.loads(out)
            return parsed

        @staticmethod
        def calls():
            if not record.exists():
                return []
            return [
                json.loads(line)
                for line in record.read_text(encoding='utf-8').splitlines()
                if line.strip()
            ]

    return Policy


def test_runner_ban_argv_timed_permanent_and_identity(policy, monkeypatch):
    out = policy.call(
        ['ban', '123', '2027-01-01T00:00:00Z', '刷屏广告', 'qqbot-ban-1'],
        response=BAN_OK,
    )
    assert out['ok'] is True and out['action'] == 'account-ban'
    assert out['ban']['ban_id'] == 'ban-uuid-1' and out['operation_id'] == 'op-ban-1'
    assert out['revoked_sessions'] == 2 and out['revoked_tickets'] == 1
    assert out['idempotent_replay'] is False
    assert out['target_profile'] == PROFILE
    assert 'SECRET-TOKEN' not in json.dumps(out, ensure_ascii=False)
    assert 'debug_token' not in out
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias',
        'account-ban',
        '--user-id=123',
        '--reason=刷屏广告',
        '--expires-at=2027-01-01T00:00:00Z',
        '--apply',
        '--key=qqbot-ban-1',
    ]
    assert '--channel' not in policy.calls()[-1]

    permanent = dict(BAN_OK, ban=dict(BAN_OK['ban'], expires_at=None))
    out = policy.call(['ban', '123', '-', '永久封禁', 'qqbot-ban-2'], response=permanent)
    assert out['ok'] is True and out['ban']['expires_at'] is None
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias',
        'account-ban',
        '--user-id=123',
        '--reason=永久封禁',
        '--permanent',
        '--apply',
        '--key=qqbot-ban-2',
    ]

    monkeypatch.setenv('OPS_SSH_IDENTITY', '/tmp/test-key')
    out = policy.call(
        ['ban', '123', '2027-01-01T00:00:00Z', '原因', 'qqbot-ban-3'],
        response=BAN_OK,
    )
    assert out['ok'] is True
    assert policy.calls()[-1][:4] == ['--ssh', 'loopback-alias', '-i', '/tmp/test-key']


def test_runner_unban_and_ban_list_argv(policy):
    out = policy.call(['unban', '123', '申诉通过', 'qqbot-unban-1'], response=UNBAN_OK)
    assert out['ok'] is True and out['action'] == 'account-unban'
    assert out['ban']['lift_reason'] == '申诉通过'
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias',
        'account-unban',
        '--user-id=123',
        '--reason=申诉通过',
        '--apply',
        '--key=qqbot-unban-1',
    ]

    out = policy.call(['ban-list'], response=LIST_OK)
    assert out['ok'] is True and out['action'] == 'account-ban-list'
    assert out['total'] == 2 and out['active_only'] is False
    assert len(out['items']) == 2
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias',
        'account-ban-list',
        '--all',
        '--limit=20',
    ]
    filtered = dict(LIST_OK, items=[BAN_OK['ban']], total=1, target_profile=PROFILE)
    out = policy.call(['ban-list', '123'], response=filtered)
    assert out['ok'] is True and out['target_profile'] == PROFILE
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias',
        'account-ban-list',
        '--user-id=123',
        '--all',
        '--limit=20',
    ]


def test_runner_rejected_unknown_and_malformed_responses(policy):
    rejected = {
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban',
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'error': '账号当前已被封禁',
    }
    out = policy.call(
        ['ban', '123', '-', '刷屏', 'k1'], response=rejected, rc=1,
    )
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '账号当前已被封禁',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'uncertain': False,
    }
    code_only = {
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban',
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_NOT_FOUND',
    }
    out = policy.call(['ban', '123', '-', '刷屏', 'k1'], response=code_only, rc=1)
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '目标账号不存在' and out['error_code'] == 'ACCOUNT_NOT_FOUND'

    unknown = {
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban',
        'outcome': 'unknown',
        'error': '提交后连接断开',
    }
    out = policy.call(['ban', '123', '-', '刷屏', 'k2'], response=unknown, rc=1)
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown' and out['error'] == '提交后连接断开'

    malformed = dict(BAN_OK)
    malformed.pop('operation_id')
    out = policy.call(['ban', '123', '-', '刷屏', 'k3'], response=malformed)
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown'
    bad_list = dict(LIST_OK, total=1)
    out = policy.call(['ban-list'], response=bad_list)
    assert out['ok'] is False and out['uncertain'] is False
    bad_action = dict(UNBAN_OK, action='account-ban')
    out = policy.call(['unban', '123', '原因', 'k4'], response=bad_action)
    assert out['ok'] is False and out['uncertain'] is True


def test_runner_transport_failures_and_timeout(policy, monkeypatch):
    out = policy.call(
        ['ban', '123', '-', '刷屏', 'k1'],
        response='not-json', stderr='操作未完成：SSH 连接失败', rc=1,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == 'SSH 连接失败'
    out = policy.call(
        ['ban-list'], response='', stderr='操作未完成：连接失败', rc=2,
    )
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '连接失败'

    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=['policy'], timeout=120)

    monkeypatch.setattr(runner.subprocess, 'run', _timeout)
    for args, uncertain in (
        (['ban', '123', '-', '刷屏', 'k1'], True),
        (['unban', '123', '原因', 'k1'], True),
        (['ban-list'], False),
    ):
        out = policy.call(args)
        assert out['ok'] is False and out['uncertain'] is uncertain, args
        if args[0] == 'ban-list':
            assert '超时' in out['error']
        else:
            assert '超时或结果未知' in out['error'] and '.ops ban list' in out['error']
            assert out['outcome'] == 'unknown'


@pytest.mark.parametrize(
    'args',
    [
        ['ban'],
        ['ban', '0', '-', '刷屏', 'k'],
        ['ban', '01', '-', '刷屏', 'k'],
        ['ban', '2147483648', '-', '刷屏', 'k'],
        ['ban', '123', '2027-01-01 00:00:00', '刷屏', 'k'],
        ['ban', '123', '2027-13-40T25:00:00Z', '刷屏', 'k'],
        ['ban', '123', '-', '', 'k'],
        ['ban', '123', '-', '   ', 'k'],
        ['ban', '123', '-', 'a\x00b', 'k'],
        ['ban', '123', '-', 'a\nb', 'k'],
        ['ban', '123', '-', 'x' * 501, 'k'],
        ['ban', '123', '-', '刷屏', 'bad key'],
        ['ban', '123', '-', '刷屏', 'k', 'extra'],
        ['unban'],
        ['unban', '0', '原因', 'k'],
        ['unban', '123', '', 'k'],
        ['unban', '123', 'a\tb', 'k'],
        ['unban', '123', 'x' * 501, 'k'],
        ['unban', '123', '原因', 'bad key'],
        ['ban-list', '0'],
        ['ban-list', '123', 'extra'],
        ['unknown-action'],
    ],
)
def test_runner_rejects_invalid_arguments_without_calling_cli(policy, args):
    out = policy.call(args, response=BAN_OK)
    assert out['ok'] is False and out['uncertain'] is False
    assert policy.calls() == []


def test_runner_keeps_legacy_dev_commands(policy):
    snapshot = {
        'protocol': 'ybb-policy-v1',
        'channel': 'dev',
        'dev_testers': [123],
        'dev_revision': 2,
    }
    out = policy.call(['list'], response=snapshot)
    assert out == {'ok': True, 'items': [123], 'revision': 2}
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias', '--channel', 'dev', 'show',
    ]
    ack = {
        'protocol': 'ybb-policy-v1',
        'channel': 'dev',
        'dev_testers': [123],
        'dev_revision': 3,
        'written_revision': 3,
        'superseded': False,
        'operation_id': 'op-dev-1',
        'revoked_sessions': 0,
        'revoked_tickets': 0,
    }
    out = policy.call(['grant', '123', '客户端联调', 'qqbot-grant-1'], response=ack)
    assert out['ok'] is True and out['operation_id'] == 'op-dev-1'
    assert policy.calls()[-1] == [
        '--ssh', 'loopback-alias', '--channel', 'dev',
        'dev-grant',
        '--user-id=123',
        '--reason=客户端联调',
        '--apply',
        '--key=qqbot-grant-1',
    ]
