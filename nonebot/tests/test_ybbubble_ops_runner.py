"""本地 runner 新封禁动作测试：只 mock 本地策略 CLI，不连生产 SSH、不真实封禁。"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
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
BAN_EXPIRES_ISO = datetime.fromtimestamp(
    BAN_OK['ban']['expires_at'], tz=timezone.utc
).strftime('%Y-%m-%dT%H:%M:%SZ')

FAKE_POLICY = '''import json, os, sys
argv = sys.argv[1:]
record = os.environ.get("FAKE_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv, ensure_ascii=False) + "\\n")
payload = os.environ.get("FAKE_RESPONSE", "")
if payload:
    print(payload)
stderr_payload = os.environ.get("FAKE_RESPONSE_STDERR", "")
if stderr_payload:
    sys.stderr.write(stderr_payload)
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
    monkeypatch.setenv('OPS_IPBAN_SCRIPT', str(script))
    monkeypatch.setenv('OPS_IPBAN_SSH_HOST', 'ipban-alias')
    monkeypatch.delenv('OPS_IPBAN_IDENTITY', raising=False)
    monkeypatch.delenv('QQBOT_OPS_REQUESTED_BY', raising=False)
    monkeypatch.setenv('FAKE_RECORD', str(record))
    monkeypatch.delenv('FAKE_RESPONSE', raising=False)
    monkeypatch.delenv('FAKE_RESPONSE_STDERR', raising=False)
    monkeypatch.delenv('FAKE_STDERR', raising=False)
    monkeypatch.setenv('FAKE_RC', '0')

    class Policy:
        record_path = record

        @staticmethod
        def call(args, *, response=None, response_stderr=None, rc=0, stderr=''):
            if response is not None:
                monkeypatch.setenv(
                    'FAKE_RESPONSE',
                    response if isinstance(response, str) else json.dumps(response, ensure_ascii=False),
                )
            else:
                monkeypatch.delenv('FAKE_RESPONSE', raising=False)
            if response_stderr is not None:
                monkeypatch.setenv(
                    'FAKE_RESPONSE_STDERR',
                    response_stderr if isinstance(response_stderr, str)
                    else json.dumps(response_stderr, ensure_ascii=False),
                )
            else:
                monkeypatch.delenv('FAKE_RESPONSE_STDERR', raising=False)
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
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏广告', 'qqbot-ban-1'],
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
        f'--expires-at={BAN_EXPIRES_ISO}',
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
        ['ban', '123', BAN_EXPIRES_ISO, '原因', 'qqbot-ban-3'],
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
    # 服务端形状的 rejected 可能不带 action：按 protocol+outcome 分类为明确拒绝。
    rejected_no_action = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'error': '账号当前已被封禁',
    }
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=rejected_no_action, rc=1,
    )
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '账号当前已被封禁',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'uncertain': False,
    }
    # rejected JSON 打到 stderr 且退出码为 1 时也要能解析，不丢失结构化响应。
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'],
        response_stderr=rejected_no_action, rc=1,
    )
    assert out['ok'] is False and out['outcome'] == 'rejected' and out['uncertain'] is False
    assert out['error_code'] == 'ACCOUNT_ALREADY_BANNED'
    # stdout 前面混有日志行时仍能提取 JSON。
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'],
        response='2026-12-31 log line\n' + json.dumps(rejected_no_action, ensure_ascii=False),
        rc=1,
    )
    assert out['outcome'] == 'rejected' and out['uncertain'] is False
    code_only = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_NOT_FOUND',
    }
    out = policy.call(['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=code_only, rc=1)
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '目标账号不存在' and out['error_code'] == 'ACCOUNT_NOT_FOUND'
    # 服务端结构化拒绝错误中的敏感细节也会脱敏。
    secret_rejected = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'rejected',
        'error_code': 'FORBIDDEN',
        'error': 'SSH --ssh loopback-alias token=SECRET123 连接失败',
    }
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=secret_rejected, rc=1,
    )
    assert out['outcome'] == 'rejected' and out['uncertain'] is False
    assert 'SECRET123' not in out['error'] and 'loopback-alias' not in out['error']
    assert 'token=SECRET' not in out['error']
    # action 存在但不匹配时拒绝为格式无效，而不是当作成功。
    wrong_action = dict(rejected_no_action, action='account-unban')
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=wrong_action, rc=1,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown' and out['error'] == '内部策略响应格式无效'

    unknown = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'unknown',
        'error': '提交后连接断开',
    }
    out = policy.call(['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k2'], response=unknown, rc=1)
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown' and out['error'] == '提交后连接断开'

    malformed = dict(BAN_OK)
    malformed.pop('operation_id')
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k3'], response=malformed,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown' and out['error'] == '内部策略响应格式无效'
    bad_list = dict(LIST_OK, total=1)
    out = policy.call(['ban-list'], response=bad_list)
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '内部策略响应格式无效'
    bad_action = dict(UNBAN_OK, action='account-ban')
    out = policy.call(['unban', '123', '原因', 'k4'], response=bad_action)
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == '内部策略响应格式无效'


def test_runner_ban_response_bound_to_request(policy):
    # 永久封禁必须返回 expires_at=None；临时封禁必须精确回显发送的到期时间。
    out = policy.call(['ban', '123', '-', '刷屏', 'k1'], response=BAN_OK)
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == '内部策略响应格式无效'
    permanent_ok = dict(BAN_OK, ban=dict(BAN_OK['ban'], expires_at=None))
    out = policy.call(['ban', '123', '-', '刷屏', 'k1'], response=permanent_ok)
    assert out['ok'] is True and out['ban']['expires_at'] is None
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=permanent_ok,
    )
    assert out['ok'] is False and out['uncertain'] is True
    wrong_expires = dict(
        BAN_OK, ban=dict(BAN_OK['ban'], expires_at=BAN_OK['ban']['expires_at'] + 1),
    )
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=wrong_expires,
    )
    assert out['ok'] is False and out['uncertain'] is True
    lifted_ban = dict(
        BAN_OK,
        ban=dict(BAN_OK['ban'], lifted_at=BAN_OK['ban']['created_at'] + 60),
    )
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=lifted_ban,
    )
    assert out['ok'] is False and out['uncertain'] is True
    not_lifted = dict(UNBAN_OK, ban=dict(UNBAN_OK['ban'], lifted_at=None))
    out = policy.call(['unban', '123', '原因', 'k2'], response=not_lifted)
    assert out['ok'] is False and out['uncertain'] is True
    # 时间戳上界（253402300799）。
    overflow = dict(BAN_OK, ban=dict(BAN_OK['ban'], created_at=253402300800, expires_at=None))
    out = policy.call(['ban', '123', '-', '刷屏', 'k1'], response=overflow)
    assert out['ok'] is False and out['uncertain'] is True


def test_runner_transport_failures_and_timeout(policy, monkeypatch):
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'],
        response='not-json',
        stderr='操作未完成：SSH 连接失败 --ssh loopback-alias token=SECRET-XYZ',
        rc=1,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['outcome'] == 'unknown'
    assert out['error'] == runner.GENERIC_UNKNOWN_ERROR
    for secret in ('SSH 连接失败', 'loopback-alias', 'SECRET-XYZ', 'token='):
        assert secret not in out['error']
    out = policy.call(
        ['ban-list'], response='', stderr='操作未完成：连接失败 --ssh loopback-alias', rc=2,
    )
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == runner.GENERIC_OPERATION_ERROR
    assert 'loopback-alias' not in out['error']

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
    monkeypatch.undo()
    monkeypatch.setenv('OPS_SSH_HOST', 'bad host!')
    out = policy.call(['ban', '123', '-', '刷屏', 'k1'])
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '运维配置异常，请联系管理员。'
    assert 'SSH' not in out['error']


@pytest.mark.parametrize(
    'args',
    [
        ['ban'],
        ['ban', '0', '-', '刷屏', 'k'],
        ['ban', '01', '-', '刷屏', 'k'],
        ['ban', '2147483648', '-', '刷屏', 'k'],
        ['ban', '123', '2027-01-01 00:00:00', '刷屏', 'k'],
        ['ban', '123', '2027-13-40T25:00:00Z', '刷屏', 'k'],
        ['ban', '123', '1969-12-31T23:59:59Z', '刷屏', 'k'],
        ['ban', '123', '10000-01-01T00:00:00Z', '刷屏', 'k'],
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


def test_runner_dev_cli_failure_keeps_redacted_business_reason(policy):
    cases = (
        (['list'], '名单已变化'),
        (['search', '三坑'], '搜索服务拒绝'),
        (['lookup', '123'], '账号查询失败'),
        (['grant', '123', '联调', 'qqbot-grant-1'], '幂等键冲突'),
        (['revoke', '123', '联调', 'qqbot-revoke-1'], '服务器拒绝'),
    )
    for args, reason in cases:
        out = policy.call(
            args,
            response='',
            stderr=(
                f'Traceback ignored\n操作未完成：{reason} --ssh internal-host '
                'token=SECRET123 /opt/qqbot/local/secret.key '
                'https://internal.example/path root@prod 10.0.0.8'
            ),
            rc=1,
        )
        assert out['ok'] is False
        assert out['error'].startswith(reason)
        for secret in (
            'internal-host', 'SECRET123', '/opt/qqbot/local/secret.key',
            'internal.example', 'root@prod', '10.0.0.8', 'Traceback',
        ):
            assert secret not in out['error'], (args, secret, out['error'])
    # 没有“操作未完成：”业务原因时回退通用中文错误，原始 stderr 不外泄。
    out = policy.call(
        ['grant', '123', '联调', 'qqbot-grant-1'],
        response='',
        stderr='Traceback: --ssh internal-host token=SECRET123',
        rc=1,
    )
    assert out['ok'] is False and out['error'] == runner.GENERIC_OPERATION_ERROR
    assert out['uncertain'] is False
    # dev 变更的 stderr 重试提示仍能标记 uncertain。
    out = policy.call(
        ['grant', '123', '联调', 'qqbot-grant-1'],
        response='',
        stderr='操作未完成：幂等键冲突\n如需重试，请复用原幂等键',
        rc=1,
    )
    assert out['error'] == '幂等键冲突' and out['uncertain'] is True
    # account 动作仍保持通用中文错误，不直接透传 stderr 业务行。
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'qqbot-ban-1'],
        response='',
        stderr='操作未完成：账号不存在 --ssh internal-host token=SECRET123',
        rc=1,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == runner.GENERIC_UNKNOWN_ERROR
    assert '账号不存在' not in out['error']


def test_runner_ban_replay_lifted_allowed_but_non_replay_rejected(policy):
    lifted_at = BAN_OK['ban']['created_at'] + 3600
    replay_lifted = dict(
        BAN_OK,
        idempotent_replay=True,
        ban=dict(BAN_OK['ban'], lifted_at=lifted_at),
    )
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=replay_lifted,
    )
    assert out['ok'] is True and out['idempotent_replay'] is True
    assert out['ban']['lifted_at'] == lifted_at
    replay_unlifted = dict(BAN_OK, idempotent_replay=True)
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=replay_unlifted,
    )
    assert out['ok'] is True and out['ban']['lifted_at'] is None
    non_replay_lifted = dict(replay_lifted, idempotent_replay=False)
    out = policy.call(
        ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], response=non_replay_lifted,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == '内部策略响应格式无效'
    permanent_replay_lifted = dict(
        BAN_OK,
        idempotent_replay=True,
        ban=dict(BAN_OK['ban'], expires_at=None, lifted_at=lifted_at),
    )
    out = policy.call(
        ['ban', '123', '-', '刷屏', 'k1'], response=permanent_replay_lifted,
    )
    assert out['ok'] is True and out['ban']['expires_at'] is None


def test_runner_ban_list_flat_lifted_by_compat(policy):
    flat_item = {
        k: v for k, v in BAN_OK['ban'].items() if k != 'created_by'
    }
    flat_item.update({
        'ban_id': 'ban-flat-1',
        'lifted_at': TS + 3600,
        'lift_reason': '申诉通过',
        'created_by_type': 'ssh',
        'created_by_id': '1001',
        'lifted_by_type': 'ssh',
        'lifted_by_id': '2002',
        'lifted_by_tier': 'ops',
    })
    payload = {
        'protocol': 'ybb-policy-v1',
        'action': 'account-ban-list',
        'outcome': 'ok',
        'items': [flat_item],
        'total': 1,
        'active_only': False,
    }
    out = policy.call(['ban-list'], response=payload)
    assert out['ok'] is True
    item = out['items'][0]
    assert item['lifted_by'] == {'type': 'ssh', 'id': '2002', 'tier': 'ops'}
    assert item['lifted_by_type'] == 'ssh' and item['lifted_by_id'] == '2002'
    assert item['created_by'] == {'type': 'ssh', 'id': '1001', 'tier': None}
    assert item['created_by_type'] == 'ssh' and item['created_by_id'] == '1001'

    bad_item = dict(flat_item)
    bad_item.pop('lifted_by_id')
    out = policy.call(['ban-list'], response=dict(payload, items=[bad_item]))
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '内部策略响应格式无效'


def test_runner_platform_account_error_json_contract(policy):
    # 平台 CLI 新契约：拒绝/未知输出含 protocol/outcome/error_code/error 的 JSON，
    # 可能走 stdout 或 stderr，且退出码非零。
    platform_rejected = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'rejected',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'error': '账号当前已被封禁',
    }
    expected_rejected = {
        'ok': False,
        'outcome': 'rejected',
        'error': '账号当前已被封禁',
        'error_code': 'ACCOUNT_ALREADY_BANNED',
        'uncertain': False,
    }
    for kwargs in (
        {'response': platform_rejected, 'rc': 1},
        {'response_stderr': platform_rejected, 'rc': 1},
        {'response': json.dumps(platform_rejected, ensure_ascii=False), 'rc': 0},
    ):
        out = policy.call(
            ['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k1'], **kwargs
        )
        assert out == expected_rejected, kwargs

    platform_unknown = {
        'protocol': 'ybb-policy-v1',
        'outcome': 'unknown',
        'error_code': 'INTERNAL_ERROR',
        'error': '提交后连接中断',
    }
    for action_args, kwargs in (
        (['ban', '123', BAN_EXPIRES_ISO, '刷屏', 'k2'], {'response': platform_unknown, 'rc': 1}),
        (['unban', '123', '申诉', 'k3'], {'response_stderr': platform_unknown, 'rc': 2}),
    ):
        out = policy.call(action_args, **kwargs)
        assert out['ok'] is False and out['outcome'] == 'unknown'
        assert out['uncertain'] is True
        assert out['error_code'] == 'INTERNAL_ERROR'
        assert out['error'] == '主机内部错误'
        assert out['error_detail'] == '提交后连接中断'

    list_rejected = dict(platform_rejected, error_code='FORBIDDEN', error='无权查询')
    out = policy.call(['ban-list'], response_stderr=list_rejected, rc=1)
    assert out['ok'] is False and out['outcome'] == 'rejected'
    assert out['uncertain'] is False and out['error_code'] == 'FORBIDDEN'


IP_EXPIRES = TS + 24 * 3600
IP_EXPIRES_ISO = datetime.fromtimestamp(IP_EXPIRES, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
IPBAN_OK = {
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
        'created_at': TS,
        'expires_at': IP_EXPIRES,
        'lifted_at': None,
        'managed_by': 'qqbot',
        'source': 'qqbot',
        'created_by': {'type': 'ssh', 'id': '1001'},
        'requested_by': 'qq-123456',
        'debug_secret': 'SECRET-IP',
    },
}
IPUNBAN_OK = {
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-unban',
    'outcome': 'applied',
    'idempotent_replay': False,
    'operation_id': 'op-ipunban-1',
    'entry': {
        **IPBAN_OK['entry'],
        'ban_id': 'ipban-uuid-2',
        'lifted_at': TS + 3600,
        'lifted_by': {'type': 'ssh', 'id': '1001'},
        'lift_reason': '误报',
    },
}
IP_LIST_OK = {
    'protocol': 'ybb-ip-ban-v1',
    'action': 'ip-ban-list',
    'outcome': 'ok',
    'items': [
        {
            **IPBAN_OK['entry'],
            'ban_id': 'ipban-perm',
            'target': '203.0.113.10',
            'scope': 'ip',
            'prefixlen': 32,
            'mode': 'permanent',
            'expires_at': None,
        },
        dict(IPBAN_OK['entry']),
        {
            **IPUNBAN_OK['entry'],
            'target': '2001:db8::1',
            'family': 'ipv6',
            'scope': 'ip',
            'prefixlen': 128,
        },
    ],
    'total': 3,
    'active_only': False,
}


def test_runner_ipban_argv_timed_permanent_and_identity(policy, monkeypatch):
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'qqbot-ipban-1'],
        response=IPBAN_OK,
    )
    assert out['ok'] is True and out['action'] == 'ip-ban'
    assert out['entry']['ban_id'] == 'ipban-uuid-1'
    assert out['entry']['target'] == '203.0.113.0/24'
    assert out['entry']['managed_by'] == 'qqbot'
    assert out['entry']['requested_by'] == 'qq-123456'
    assert out['idempotent_replay'] is False
    assert 'SECRET-IP' not in json.dumps(out, ensure_ascii=False)
    assert 'debug_secret' not in out['entry']
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'ip-ban',
        '--target=203.0.113.0/24',
        '--reason=端口扫描',
        f'--expires-at={IP_EXPIRES_ISO}',
        '--apply',
        '--key=qqbot-ipban-1',
    ]
    assert '--channel' not in policy.calls()[-1]

    permanent = {
        **IPBAN_OK,
        'entry': {
            **IPBAN_OK['entry'],
            'ban_id': 'ipban-perm',
            'target': '2001:db8::1',
            'family': 'ipv6',
            'scope': 'ip',
            'prefixlen': 128,
            'mode': 'permanent',
            'expires_at': None,
        },
    }
    out = policy.call(
        ['ipban', '2001:DB8::1', '-', '永久原因', 'qqbot-ipban-2'],
        response=permanent,
    )
    assert out['ok'] is True and out['entry']['target'] == '2001:db8::1'
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'ip-ban',
        '--target=2001:db8::1',
        '--reason=永久原因',
        '--permanent',
        '--apply',
        '--key=qqbot-ipban-2',
    ]

    monkeypatch.setenv('OPS_IPBAN_IDENTITY', '/tmp/ipban-key')
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原因', 'qqbot-ipban-3'],
        response=IPBAN_OK,
    )
    assert out['ok'] is True
    assert policy.calls()[-1][:4] == ['--ssh', 'ipban-alias', '-i', '/tmp/ipban-key']


def test_runner_ipunban_and_ipban_list_argv(policy):
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'qqbot-ipunban-1'], response=IPUNBAN_OK)
    assert out['ok'] is True and out['action'] == 'ip-unban'
    assert out['entry']['lift_reason'] == '误报'
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'ip-unban',
        '--target=203.0.113.0/24',
        '--reason=误报',
        '--apply',
        '--key=qqbot-ipunban-1',
    ]

    out = policy.call(['ipban-list'], response=IP_LIST_OK)
    assert out['ok'] is True and out['action'] == 'ip-ban-list'
    assert out['total'] == 3 and out['active_only'] is False
    assert len(out['items']) == 3
    assert out['items'][0]['target'] == '203.0.113.10'
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'ip-ban-list',
        '--all',
        '--limit=20',
    ]
    filtered = dict(IP_LIST_OK, items=[IP_LIST_OK['items'][0]], total=1, active_only=True)
    out = policy.call(['ipban-list', '203.0.113.10'], response=filtered)
    assert out['ok'] is True
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'ip-ban-list',
        '--target=203.0.113.10',
        '--all',
        '--limit=20',
    ]


def test_runner_ip_rejected_unknown_contract_and_binding(policy):
    rejected = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'rejected',
        'error_code': 'IP_ALREADY_BANNED',
        'error': '该 IP/CIDR 已处于封禁中',
    }
    for kwargs in (
        {'response': rejected, 'rc': 1},
        {'response_stderr': rejected, 'rc': 1},
    ):
        out = policy.call(
            ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k1'], **kwargs
        )
        assert out == {
            'ok': False,
            'outcome': 'rejected',
            'error': '该 IP/CIDR 已处于封禁中',
            'error_code': 'IP_ALREADY_BANNED',
            'uncertain': False,
        }
    code_only = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'rejected',
        'error_code': 'IP_NOT_QQBOT_MANAGED',
    }
    out = policy.call(
        ['ipunban', '203.0.113.0/24', '误报', 'k2'], response=code_only, rc=1,
    )
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '该封禁条目非 qqbot 创建，不能通过此处解封'

    unknown = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'unknown',
        'error_code': 'INTERNAL_ERROR',
        'error': '主机结果未知',
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k3'],
        response_stderr=unknown, rc=2,
    )
    assert out['ok'] is False and out['outcome'] == 'unknown'
    assert out['uncertain'] is True and out['error_code'] == 'INTERNAL_ERROR'
    assert out['error'] == '主机内部错误'
    assert out['error_detail'] == '主机结果未知'

    secret_rejected = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'rejected',
        'error_code': 'FORBIDDEN',
        'error': 'SSH --ssh ipban-alias token=SECRET123 失败',
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k4'],
        response=secret_rejected, rc=1,
    )
    assert out['outcome'] == 'rejected' and out['uncertain'] is False
    assert out['error'] == '无权执行该封禁操作'
    assert 'SECRET123' not in out['error'] and 'ipban-alias' not in out['error']
    assert out['error_detail'] == 'ssh [redacted] token=[redacted] 失败'

    # 请求绑定负例：永久/临时 expires_at 不匹配、非重放 lifted_at 非空。
    out = policy.call(
        ['ipban', '203.0.113.0/24', '-', '端口扫描', 'k5'], response=IPBAN_OK,
    )
    assert out['ok'] is False and out['uncertain'] is True
    assert out['error'] == '内部策略响应格式无效'
    permanent = {
        **IPBAN_OK,
        'entry': {**IPBAN_OK['entry'], 'mode': 'permanent', 'expires_at': None},
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=permanent,
    )
    assert out['ok'] is False and out['uncertain'] is True
    wrong_expires = {
        **IPBAN_OK,
        'entry': {**IPBAN_OK['entry'], 'expires_at': IP_EXPIRES + 1},
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=wrong_expires,
    )
    assert out['ok'] is False and out['uncertain'] is True
    lifted = {
        **IPBAN_OK,
        'entry': {**IPBAN_OK['entry'], 'lifted_at': TS + 60},
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=lifted,
    )
    assert out['ok'] is False and out['uncertain'] is True
    replay_lifted = {**lifted, 'idempotent_replay': True}
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=replay_lifted,
    )
    assert out['ok'] is True and out['idempotent_replay'] is True
    not_lifted = {
        **IPUNBAN_OK,
        'entry': {**IPUNBAN_OK['entry'], 'lifted_at': None},
    }
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'k6'], response=not_lifted)
    assert out['ok'] is False and out['uncertain'] is True
    bad_target = {
        **IPBAN_OK,
        'entry': {**IPBAN_OK['entry'], 'target': '203.0.113.10', 'scope': 'ip', 'prefixlen': 32},
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=bad_target,
    )
    assert out['ok'] is False and out['uncertain'] is True
    overflow = {
        **IPBAN_OK,
        'entry': {**IPBAN_OK['entry'], 'created_at': 253402300800},
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k5'],
        response=overflow,
    )
    assert out['ok'] is False and out['uncertain'] is True

    # list 严格校验。
    for bad in (
        dict(IP_LIST_OK, total=2),
        dict(IP_LIST_OK, active_only='no'),
        dict(IP_LIST_OK, items=[IP_LIST_OK['items'][0], IP_LIST_OK['items'][0]]),
        dict(IP_LIST_OK, items=[{**IP_LIST_OK['items'][0], 'mode': 'weird'}]),
    ):
        out = policy.call(['ipban-list'], response=bad)
        assert out['ok'] is False and out['uncertain'] is False
        assert out['error'] == '内部策略响应格式无效'
    # H3：list 过滤按 overlap/contains 关系校验。
    out = policy.call(['ipban-list', '203.0.113.10'], response=dict(
        IP_LIST_OK, items=[IP_LIST_OK['items'][1]], total=1,
    ))
    assert out['ok'] is True and out['items'][0]['target'] == '203.0.113.0/24'
    out = policy.call(['ipban-list', '203.0.113.0/24'], response=dict(
        IP_LIST_OK, items=[IP_LIST_OK['items'][0]], total=1,
    ))
    assert out['ok'] is True and out['items'][0]['target'] == '203.0.113.10'
    out = policy.call(['ipban-list', '198.51.100.10'], response=dict(
        IP_LIST_OK, items=[IP_LIST_OK['items'][1]], total=1,
    ))
    assert out['ok'] is False and out['uncertain'] is False


def test_runner_ip_transport_timeout_and_config(policy, monkeypatch):
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k1'],
        response='not-json',
        stderr='操作未完成：SSH 失败 --ssh ipban-alias token=SECRET-XYZ',
        rc=1,
    )
    assert out['ok'] is False and out['outcome'] == 'unknown'
    assert out['uncertain'] is True
    assert out['error'] == runner.GENERIC_IP_UNKNOWN_ERROR
    for secret in ('SSH 失败', 'ipban-alias', 'SECRET-XYZ'):
        assert secret not in out['error']
    out = policy.call(
        ['ipban-list'], response='', stderr='操作未完成：连接失败', rc=2,
    )
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == runner.GENERIC_OPERATION_ERROR

    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=['policy'], timeout=120)

    monkeypatch.setattr(runner.subprocess, 'run', _timeout)
    for args, uncertain in (
        (['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k1'], True),
        (['ipunban', '203.0.113.0/24', '误报', 'k1'], True),
        (['ipban-list'], False),
    ):
        out = policy.call(args)
        assert out['ok'] is False and out['uncertain'] is uncertain, args
        if args[0] == 'ipban-list':
            assert '超时' in out['error']
        else:
            assert '超时或结果未知' in out['error'] and '.ops ipban list' in out['error']
            assert out['outcome'] == 'unknown'

    monkeypatch.delenv('OPS_IPBAN_SCRIPT', raising=False)
    out = policy.call(['ipban-list'], response=IP_LIST_OK)
    assert out['ok'] is False and out['uncertain'] is False
    assert out['error'] == '运维配置异常，请联系管理员。'


@pytest.mark.parametrize(
    'args',
    [
        ['ipban'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原因'],
        ['ipban', '203.0.112.0/23', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '203.0.113.1/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '127.0.0.1', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '10.0.0.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '100.64.0.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '172.16.0.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '192.168.0.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '198.18.0.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '192.88.99.0/24', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '64:ff9b::/96', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '::/96', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '2002::/64', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', 'fc00::/64', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '2001:db8::/56', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', 'fe80::1%eth0', IP_EXPIRES_ISO, '原因', 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原\x80因', 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原\x9f因', 'k'],
        ['ipban', '203.0.113.0/24', '2027-01-01 00:00:00', '原因', 'k'],
        ['ipban', '203.0.113.0/24', '2027-02-30T00:00:00Z', '原因', 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '', 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, 'a\tb', 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, 'x' * 501, 'k'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原因', 'bad key'],
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '原因', 'k', 'extra'],
        ['ipunban'],
        ['ipunban', '0', '原因', 'k'],
        ['ipunban', '203.0.112.0/23', '原因', 'k'],
        ['ipunban', '203.0.113.0/24', '', 'k'],
        ['ipunban', '203.0.113.0/24', 'a\nb', 'k'],
        ['ipunban', '203.0.113.0/24', '原因', 'bad key'],
        ['ipban-list', '0'],
        ['ipban-list', '203.0.112.0/23'],
        ['ipban-list', '203.0.113.0/24', 'extra'],
    ],
)
def test_runner_rejects_invalid_ip_arguments_without_calling_cli(policy, args):
    out = policy.call(args, response=IPBAN_OK)
    assert out['ok'] is False and out['uncertain'] is False
    assert policy.calls() == []


def test_runner_ip_legacy_host_manual_list_and_empty_reason(policy):
    legacy_v4 = {
        'ban_id': 'legacy-v4',
        'target': '203.0.113.10/32',
        'family': 'ipv4',
        'scope': 'cidr',
        'prefixlen': 32,
        'mode': 'permanent',
        'reason': '',
        'created_at': TS,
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
        'created_at': TS,
        'expires_at': None,
        'lifted_at': None,
        'managed_by': 'host-manual',
        'created_by': {'type': 'host', 'id': '-'},
    }

    def legacy_net(ban_id, target, family, prefixlen, scope='cidr'):
        return {
            'ban_id': ban_id, 'target': target, 'family': family, 'scope': scope,
            'prefixlen': prefixlen, 'mode': 'permanent', 'reason': '',
            'created_at': TS, 'expires_at': None, 'lifted_at': None,
            'managed_by': 'host-manual', 'created_by': {'type': 'host', 'id': 'security'},
        }

    private_legacy = [
        legacy_net('legacy-10', '10.0.0.0/8', 'ipv4', 8),
        legacy_net('legacy-192', '192.168.0.0/16', 'ipv4', 16),
        legacy_net('legacy-cgnat', '100.64.0.0/10', 'ipv4', 10),
        legacy_net('legacy-ula', 'fc00::/7', 'ipv6', 7),
        legacy_net('legacy-mapped', '::ffff:203.0.113.7', 'ipv6', 128, 'ip'),
    ]
    qqbot_entry = dict(IPBAN_OK['entry'])
    payload = {
        'protocol': 'ybb-ip-ban-v1',
        'action': 'ip-ban-list',
        'outcome': 'ok',
        'items': [legacy_v4, legacy_v6, *private_legacy, qqbot_entry],
        'total': 8,
        'active_only': False,
    }
    out = policy.call(['ipban-list'], response=payload)
    assert out['ok'] is True and out['total'] == 8
    normalized_v4, normalized_v6 = out['items'][0], out['items'][1]
    assert normalized_v4['target'] == '203.0.113.10'
    assert normalized_v4['scope'] == 'ip' and normalized_v4['prefixlen'] == 32
    assert normalized_v4['reason'] == '' and normalized_v4['managed_by'] == 'host-manual'
    assert normalized_v6['target'] == '2001:db8::1'
    assert normalized_v6['scope'] == 'ip' and normalized_v6['prefixlen'] == 128
    assert [item['target'] for item in out['items'][2:7]] == [
        '10.0.0.0/8', '192.168.0.0/16', '100.64.0.0/10', 'fc00::/7', '::ffff:203.0.113.7',
    ]
    # 写请求与 qqbot 条目仍严格拒绝私网/保留/映射地址。
    out = policy.call(['ipban-list'], response=dict(
        payload,
        items=[{**qqbot_entry, 'target': '10.0.0.0/8', 'scope': 'cidr', 'prefixlen': 8}],
        total=1,
    ))
    assert out['ok'] is False and out['uncertain'] is False
    private_write = dict(
        IPBAN_OK,
        entry={
            **IPBAN_OK['entry'], 'target': '10.0.0.0/8', 'scope': 'cidr', 'prefixlen': 8,
            'managed_by': 'host-manual', 'source': 'host-manual',
        },
    )
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k1'],
        response=private_write,
    )
    assert out['ok'] is False and out['uncertain'] is True
    # H3 + H1：单 IP 过滤返回覆盖它的旧 /24 等条目。
    out = policy.call(['ipban-list', '203.0.113.10'], response=dict(
        payload, items=[legacy_v4], total=1,
    ))
    assert out['ok'] is True
    # qqbot 条目空 reason 仍拒绝；非 qqbot 空 reason 在写响应中拒绝。
    qqbot_empty = dict(qqbot_entry, reason='')
    out = policy.call(['ipban-list'], response=dict(
        payload, items=[qqbot_empty], total=1,
    ))
    assert out['ok'] is False and out['uncertain'] is False
    ban_with_empty = dict(
        IPBAN_OK,
        entry=dict(IPBAN_OK['entry'], reason='', managed_by='host-manual', source='host-manual'),
    )
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k1'],
        response=ban_with_empty,
    )
    assert out['ok'] is False and out['uncertain'] is True


def test_runner_ipunban_contained_entry_and_requested_by(policy, monkeypatch):
    contained = {
        **IPUNBAN_OK,
        'entry': {
            **IPUNBAN_OK['entry'],
            'target': '203.0.113.10',
            'scope': 'ip',
            'prefixlen': 32,
        },
    }
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'k1'], response=contained)
    assert out['ok'] is True and out['entry']['target'] == '203.0.113.10'
    # 旧 /32 scope=cidr 等价形式也允许。
    legacy_contained = {
        **contained,
        'entry': {**contained['entry'], 'target': '203.0.113.10/32', 'scope': 'cidr'},
    }
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'k1'], response=legacy_contained)
    assert out['ok'] is True and out['entry']['target'] == '203.0.113.10'
    assert out['entry']['scope'] == 'ip'
    not_overlap = {
        **IPUNBAN_OK,
        'entry': {
            **IPUNBAN_OK['entry'], 'target': '198.51.100.10',
            'scope': 'ip', 'prefixlen': 32,
        },
    }
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'k1'], response=not_overlap)
    assert out['ok'] is False and out['uncertain'] is True

    monkeypatch.setenv('QQBOT_OPS_REQUESTED_BY', 'qq-123456')
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k2'],
        response=IPBAN_OK,
    )
    assert out['ok'] is True
    assert '--requested-by=qq-123456' in policy.calls()[-1]
    out = policy.call(['ipunban', '203.0.113.0/24', '误报', 'k2'], response=IPUNBAN_OK)
    assert out['ok'] is True
    assert '--requested-by=qq-123456' in policy.calls()[-1]
    assert '--requested-by' not in json.dumps(policy.call(
        ['ipban-list'], response=IP_LIST_OK,
    ))
    # 非法 requested-by 环境值被忽略，不影响请求。
    monkeypatch.setenv('QQBOT_OPS_REQUESTED_BY', 'bad value!')
    out = policy.call(['ipban-list'], response=IP_LIST_OK)
    assert out['ok'] is True
    assert '--requested-by' not in policy.calls()[-1]


def test_runner_ip_rejected_error_code_maps_chinese(policy):
    payload = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'rejected',
        'error_code': 'IP_NOT_QQBOT_MANAGED',
        'error': 'entry is not managed by qqbot',
    }
    out = policy.call(
        ['ipunban', '203.0.113.0/24', '误报', 'k1'], response=payload, rc=1,
    )
    assert out['ok'] is False and out['outcome'] == 'rejected'
    assert out['error'] == '该封禁条目非 qqbot 创建，不能通过此处解封'
    assert out['error_code'] == 'IP_NOT_QQBOT_MANAGED'
    assert out['error_detail'] == 'entry is not managed by qqbot'
    payload2 = {
        'protocol': 'ybb-ip-ban-v1',
        'outcome': 'rejected',
        'error_code': 'IP_ALREADY_BANNED',
        'error': 'IP already banned',
    }
    out = policy.call(
        ['ipban', '203.0.113.0/24', IP_EXPIRES_ISO, '端口扫描', 'k2'],
        response=payload2, rc=1,
    )
    assert out['error'] == '该 IP/CIDR 已处于封禁中'
    assert out['error_detail'] == 'IP already banned'


# ---------------------------------------------------------------------------
# CrowdSec 每日封禁日报：report-pending / report-ack（对齐 server CLI 真实协议）
# 样例来自 server scripts/release/ip-ban-policy.py 与 tests/ops/test_crowdsec_report.py。
# ---------------------------------------------------------------------------

REPORT_PROTOCOL = 'ybb-report-v1'
REPORT_PENDING_OK = {
    'schema_version': 1,
    'report_id': '2026-01-01',
    'generated_at': '2026-01-01T00:05:00Z',
    'window_start': '2025-12-31T00:00:00Z',
    'window_end': '2026-01-01T00:00:00Z',
    'backfilled': False,
    'items': [
        {
            'target': '203.0.113.10',
            'scope': 'Ip',
            'scenario': 'crowdsecurity/ssh-bf',
            'origin': 'crowdsec',
            'created_at': '2025-12-31T01:00:00Z',
            'expires_at': '2025-12-31T05:00:00Z',
            'duration_seconds': 14400,
            'elapsed_seconds': 14400,
        },
        {
            'target': '203.0.113.0/24',
            'scope': 'Range',
            'scenario': 'manual/traversal',
            'origin': 'cscli',
            'created_at': '2025-12-31T02:00:00Z',
            'expires_at': None,
            'duration_seconds': None,
            'elapsed_seconds': 79200,
        },
    ],
    'capi': {
        'count': 2,
        'by_scenario': [{'scenario': 'crowdsecurity/http-probing', 'count': 2}],
    },
}
REPORT_PENDING_OK_2 = {
    **REPORT_PENDING_OK,
    'report_id': '2026-01-02',
    'generated_at': '2026-01-02T00:05:00Z',
    'window_start': '2026-01-01T00:00:00Z',
    'window_end': '2026-01-02T00:00:00Z',
    'backfilled': True,
    'items': [],
    'capi': {'count': 0, 'by_scenario': []},
}


def report_pending_response(reports, **overrides):
    value = {
        'protocol': REPORT_PROTOCOL,
        'action': 'report-pending',
        'outcome': 'ok',
        'reports': reports,
    }
    value.update(overrides)
    return value


def report_ack_response(report_id='2026-01-01', message_ids=(11, 22), replay=False, **overrides):
    value = {
        'protocol': REPORT_PROTOCOL,
        'action': 'report-ack',
        'outcome': 'acked',
        'report_id': report_id,
        'idempotent_replay': replay,
        'message_ids': list(message_ids),
        'delivered_at': '2026-01-01T00:05:00Z',
    }
    value.update(overrides)
    return value


def report_failure(action, outcome, error_code, error):
    return {
        'protocol': REPORT_PROTOCOL,
        'action': action,
        'outcome': outcome,
        'error_code': error_code,
        'error': error,
    }


def test_runner_report_pending_success_argv_and_server_contract(policy, monkeypatch):
    out = policy.call(
        ['report-pending'],
        response=report_pending_response([REPORT_PENDING_OK, REPORT_PENDING_OK_2]),
    )
    assert out == {
        'ok': True,
        'reports': [REPORT_PENDING_OK, REPORT_PENDING_OK_2],
    }
    assert policy.calls()[-1] == ['--ssh', 'ipban-alias', 'report-pending']
    assert '--channel' not in policy.calls()[-1]

    out = policy.call(['report-pending'], response=report_pending_response([]))
    assert out == {'ok': True, 'reports': []}

    monkeypatch.setenv('OPS_IPBAN_IDENTITY', '/tmp/test-key')
    out = policy.call(
        ['report-pending'], response=report_pending_response([REPORT_PENDING_OK]),
    )
    assert out['ok'] is True
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias', '-i', '/tmp/test-key', 'report-pending',
    ]


@pytest.mark.parametrize('reports', [
    [REPORT_PENDING_OK_2, REPORT_PENDING_OK],  # 降序
    [REPORT_PENDING_OK, REPORT_PENDING_OK],  # 重复
    [dict(REPORT_PENDING_OK, extra=1)],
    [dict(REPORT_PENDING_OK, schema_version=2)],
    [dict(REPORT_PENDING_OK, report_id='2026-02-30')],
    [dict(REPORT_PENDING_OK, generated_at='2026-01-01T00:05:00.123Z')],
    [dict(REPORT_PENDING_OK, window_start='2025-12-31T00:00:00+00:00')],
    [dict(REPORT_PENDING_OK, backfilled=1)],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], scope='Range')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], target='203.0.113.0/24')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], target='203.0.113.10/32', scope='Range')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], target='::ffff:203.0.113.10', scope='Ip')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], target='203.0.113.1/24', scope='Range')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], target='203.0.113.10' + chr(10), scope='Ip')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], origin='other')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], scenario='')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], scenario='a\nb')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], scenario='x' * 129)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], created_at='2025-12-31T01:00:00+00:00')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], expires_at='2025-12-31T05:00:00.5Z')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][1], duration_seconds=0)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], duration_seconds=None)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], duration_seconds=-1)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], duration_seconds=True)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], elapsed_seconds=None)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], elapsed_seconds=-1)])],
    [dict(REPORT_PENDING_OK, capi={'count': 2, 'by_scenario': []})],
    [dict(REPORT_PENDING_OK, capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': 2}]})],
    [dict(REPORT_PENDING_OK, capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': 0}]})],
    [dict(REPORT_PENDING_OK, capi={'count': 1, 'by_scenario': [{'scenario': '', 'count': 1}]})],
    [dict(REPORT_PENDING_OK, capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': 1, 'extra': 1}]})],
    [dict(REPORT_PENDING_OK, capi={'count': 1, 'by_scenario': 'bad'})],
    # server 严格语义：窗口/日期/生成时间、条目窗口/时长/elapsed、CAPI 排序/唯一/总和。
    [dict(REPORT_PENDING_OK, report_id='2026-01-02')],
    [dict(REPORT_PENDING_OK, generated_at='2025-12-31T23:59:59Z')],
    [dict(REPORT_PENDING_OK, window_start='2025-12-30T00:00:00Z')],
    [dict(REPORT_PENDING_OK, window_end='2026-01-02T00:00:00Z')],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], created_at='2026-01-01T00:00:00Z')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], created_at='2025-12-30T23:59:59Z')])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], duration_seconds=14401)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], elapsed_seconds=14399)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][0], duration_seconds=None)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][1], duration_seconds=14400)])],
    [dict(REPORT_PENDING_OK, items=[dict(REPORT_PENDING_OK['items'][1], elapsed_seconds=79199)])],
    [dict(REPORT_PENDING_OK, capi={'count': 2, 'by_scenario': [
        {'scenario': 'x', 'count': 1}, {'scenario': 'x', 'count': 1},
    ]})],
    [dict(REPORT_PENDING_OK, capi={'count': 2, 'by_scenario': [
        {'scenario': 'b', 'count': 1}, {'scenario': 'a', 'count': 1},
    ]})],
    [dict(REPORT_PENDING_OK, capi={'count': 2, 'by_scenario': [
        {'scenario': 'a', 'count': 1},
    ]})],
    [dict(REPORT_PENDING_OK, capi={'count': 2, 'by_scenario': [
        {'scenario': 'a', 'count': 2}, {'scenario': 'b', 'count': 1},
    ]})],
])
def test_runner_report_pending_validates_server_report_schema(policy, reports):
    out = policy.call(['report-pending'], response=report_pending_response(reports))
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }


def test_runner_report_pending_accepts_canonical_server_targets(policy):
    # server 生成器：/32 输出纯 IP scope=Ip；规范 CIDR scope=Range；无 CAPI 行。
    report = dict(
        REPORT_PENDING_OK,
        items=[
            dict(REPORT_PENDING_OK['items'][0], target='203.0.113.10', scope='Ip'),
            dict(REPORT_PENDING_OK['items'][1], target='2001:db8::/64', scope='Range'),
            dict(REPORT_PENDING_OK['items'][1], target='2001:db8::1', scope='Ip',
                 origin='crowdsec', scenario='crowdsecurity/ssh-bf'),
        ],
        capi={'count': 0, 'by_scenario': []},
    )
    out = policy.call(['report-pending'], response=report_pending_response([report]))
    assert out['ok'] is True
    assert [item['target'] for item in out['reports'][0]['items']] == [
        '203.0.113.10', '2001:db8::/64', '2001:db8::1',
    ]


@pytest.mark.parametrize('scenario', [
    'crowdsecurity/ssh-bf',
    '场景-测试',
    'a b',
    's' * 128,
    '😀',
])
def test_runner_report_pending_accepts_printable_scenarios(policy, scenario):
    report = json.loads(json.dumps(REPORT_PENDING_OK))
    report['items'][0]['scenario'] = scenario
    out = policy.call(['report-pending'], response=report_pending_response([report]))
    assert out['ok'] is True
    assert out['reports'][0]['items'][0]['scenario'] == scenario


@pytest.mark.parametrize('bad_scenario', [
    'a\u00a0b',   # NBSP
    'a\u200bb',   # 零宽空格
    'a\u200db',   # ZWJ
    'a\u3000b',   # 全角空格
    'a\u200eb',   # LRM
    'a\ufeffb',   # BOM / ZWNBSP
    ' leading',
    'trailing ',
    'a\nb',
    'bad\x1b[31m',
    's' * 129,
    '',
])
def test_runner_report_pending_rejects_nonprintable_scenarios(policy, bad_scenario):
    report = json.loads(json.dumps(REPORT_PENDING_OK))
    report['items'][0]['scenario'] = bad_scenario
    out = policy.call(['report-pending'], response=report_pending_response([report]))
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }, repr(bad_scenario)


def test_runner_report_pending_five_field_failures_and_strict_envelope(policy):
    for action in ('report-pending', 'unknown'):
        for outcome, code, expected_error in (
            ('rejected', 'VALIDATION_ERROR', '请求参数无效'),
            ('rejected', 'FORBIDDEN', '无权执行该操作'),
            ('unknown', 'HOST_OPERATION_FAILED', '主机操作失败或结果未知'),
            ('unknown', 'INTERNAL_ERROR', '主机内部错误'),
        ):
            out = policy.call(
                ['report-pending'],
                response=report_failure(action, outcome, code, 'raw secret token=SECRET-XYZ'),
                rc=1,
            )
            assert out == {
                'ok': False,
                'outcome': outcome,
                'error': expected_error,
                'uncertain': False,
                'error_code': code,
            }
            assert 'SECRET-XYZ' not in json.dumps(out, ensure_ascii=False)

    bad_responses = [
        # 旧 ok 布尔/旧协议/字段缺失或多余
        {'ok': False, 'protocol': REPORT_PROTOCOL, 'action': 'report-pending',
         'outcome': 'rejected', 'error_code': 'FORBIDDEN', 'error': 'x'},
        report_failure('report-pending', 'rejected', 'FORBIDDEN', 'x') | {'extra': 1},
        report_failure('report-pending', 'rejected', 'FORBIDDEN', ''),
        report_failure('report-pending', 'rejected', 'NOT_A_CODE', 'x'),
        report_failure('report-ack', 'rejected', 'FORBIDDEN', 'x'),
        report_failure('report-pending', 'ok', 'FORBIDDEN', 'x'),
        {'protocol': 'ybb-crowdsec-report-v1', 'action': 'report-pending',
         'outcome': 'unknown', 'error_code': 'INTERNAL_ERROR', 'error': 'x'},
    ]
    for bad in bad_responses:
        out = policy.call(['report-pending'], response=bad, rc=1)
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': '内部策略响应格式无效',
            'uncertain': False,
            'error_code': 'HOST_OPERATION_FAILED',
        }, bad

    # 成功四字段必须 exit 0；失败五字段必须 exit 1。
    out = policy.call(
        ['report-pending'],
        response=report_failure('report-pending', 'rejected', 'FORBIDDEN', 'x'),
        rc=0,
    )
    assert out['ok'] is False and out['error_code'] == 'HOST_OPERATION_FAILED'
    out = policy.call(
        ['report-pending'], response=report_pending_response([]), rc=1,
    )
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }


def test_runner_report_ack_success_and_argv(policy):
    out = policy.call(
        ['report-ack', '2026-01-01', '11,22'],
        response=report_ack_response(),
    )
    assert out == {
        'ok': True,
        'report_id': '2026-01-01',
        'message_ids': [11, 22],
        'idempotent_replay': False,
        'delivered_at': '2026-01-01T00:05:00Z',
    }
    assert policy.calls()[-1] == [
        '--ssh', 'ipban-alias',
        'report-ack',
        '--report-id=2026-01-01',
        '--message-ids=11,22',
        '--apply',
    ]
    out = policy.call(
        ['report-ack', '2026-01-01', '11,22'],
        response=report_ack_response(replay=True),
    )
    assert out['ok'] is True and out['idempotent_replay'] is True
    # 与 server CLI 一样接受前导零与重复 ID 字面量；输出回显解析后的整数。
    out = policy.call(
        ['report-ack', '2026-01-01', '011,11'],
        response=report_ack_response(message_ids=[11, 11]),
    )
    assert out['ok'] is True and out['message_ids'] == [11, 11]
    assert policy.calls()[-1][-3:] == ['--report-id=2026-01-01', '--message-ids=11,11', '--apply']
    # 负数与正负混合（SnowLuma/QQ NT 可能返回负 message_id）。
    signed_ids = [282238862, -930645990, -1906043843]
    out = policy.call(
        ['report-ack', '2026-01-01', '282238862,-930645990,-1906043843'],
        response=report_ack_response(message_ids=signed_ids),
    )
    assert out['ok'] is True and out['message_ids'] == signed_ids
    assert policy.calls()[-1][-3:] == [
        '--report-id=2026-01-01',
        '--message-ids=282238862,-930645990,-1906043843',
        '--apply',
    ]
    # 响应中的符号/顺序必须与请求精确一致。
    out = policy.call(
        ['report-ack', '2026-01-01', '-930645990,282238862'],
        response=report_ack_response(message_ids=[282238862, -930645990]),
    )
    assert out['ok'] is False and out['outcome'] == 'unknown'
    assert out['error_code'] == 'HOST_OPERATION_FAILED'


def test_runner_report_ack_200_signed_ids_boundary_and_64_digit_limit(policy):
    ids_200 = [index if index % 2 else -index for index in range(1, 201)]
    csv_200 = ','.join(str(value) for value in ids_200)
    out = policy.call(
        ['report-ack', '2026-01-01', csv_200],
        response=report_ack_response(message_ids=ids_200),
    )
    assert out['ok'] is True and out['message_ids'] == ids_200
    assert policy.calls()[-1][-3:] == [
        '--report-id=2026-01-01', f'--message-ids={csv_200}', '--apply',
    ]

    ids_201 = list(range(1, 202))
    out = policy.call(
        ['report-ack', '2026-01-01', ','.join(str(value) for value in ids_201)],
        response=report_ack_response(message_ids=ids_201),
    )
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '消息 ID 列表无效',
        'uncertain': False,
        'error_code': 'VALIDATION_ERROR',
    }
    assert len(policy.calls()) == 1

    max64 = '9' * 64
    max64_value = int(max64)
    for positive, negative in ((max64, str(max64_value)), ('-' + max64, str(-max64_value))):
        out = policy.call(
            ['report-ack', '2026-01-01', positive],
            response=report_ack_response(message_ids=[int(negative)]),
        )
        assert out['ok'] is True and out['message_ids'] == [int(negative)]

    for too_long in ('9' * 65, '-' + '9' * 65):
        call_count = len(policy.calls())
        out = policy.call(
            ['report-ack', '2026-01-01', too_long],
            response=report_ack_response(message_ids=[1]),
        )
        assert out['ok'] is False and out['outcome'] == 'rejected'
        assert out['error_code'] == 'VALIDATION_ERROR'
        assert len(policy.calls()) == call_count

    # 非法字面量：0/-0/00/前导 +/双负号/孤立负号。
    for bad_csv in ('0', '-0', '00', '+123', '--1', '-', '1,-0', '1,+2'):
        call_count = len(policy.calls())
        out = policy.call(
            ['report-ack', '2026-01-01', bad_csv],
            response=report_ack_response(message_ids=[1]),
        )
        assert out['ok'] is False and out['outcome'] == 'rejected', bad_csv
        assert out['error_code'] == 'VALIDATION_ERROR'
        assert len(policy.calls()) == call_count


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(report_id='2026-01-02'),
    lambda d: d.update(message_ids=[22, 11]),
    lambda d: d.update(message_ids=[11]),
    lambda d: d.update(message_ids=[11, True]),
    lambda d: d.update(message_ids=[11, 0]),
    lambda d: d.update(message_ids=[-11, -22]),
    lambda d: d.update(message_ids=[-11, 22]),
    lambda d: d.update(message_ids=[11, '22']),
    lambda d: d.update(idempotent_replay=1),
    lambda d: d.update(idempotent_replay='no'),
    lambda d: d.update(delivered_at='2026-01-01T00:05:00+00:00'),
    lambda d: d.update(delivered_at='2026-01-01T00:05:00.123Z'),
    lambda d: d.update(delivered_at='bad'),
    lambda d: d.pop('delivered_at'),
    lambda d: d.pop('report_id'),
    lambda d: d.update(protocol='ybb-crowdsec-report-v1'),
    lambda d: d.update(action='report-pending'),
    lambda d: d.update(outcome='applied'),
    lambda d: d.update(extra=1),
])
def test_runner_report_ack_malformed_success_is_unknown(policy, mutate):
    payload = report_ack_response()
    mutate(payload)
    out = policy.call(
        ['report-ack', '2026-01-01', '11,22'], response=payload,
    )
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': True,
        'error_code': 'HOST_OPERATION_FAILED',
    }


def test_runner_report_ack_preview_and_exit_mismatch_rejected_as_unknown(policy):
    # server CLI 未带 --apply 的离线预览：exit 0 + protocol/action/report_id/message_ids/apply。
    preview = {
        'protocol': REPORT_PROTOCOL,
        'action': 'report-ack',
        'report_id': '2026-01-01',
        'message_ids': [11, 22],
        'apply': False,
    }
    for response, rc in (
        (preview, 0),
        (report_ack_response(), 1),
        (report_ack_response(), 2),
        (report_ack_response() | {'ok': True}, 0),
    ):
        out = policy.call(
            ['report-ack', '2026-01-01', '11,22'], response=response, rc=rc,
        )
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': '内部策略响应格式无效',
            'uncertain': True,
            'error_code': 'HOST_OPERATION_FAILED',
        }, (response, rc)


def test_runner_report_ack_five_field_rejected_and_unknown(policy):
    for action in ('report-ack', 'unknown'):
        for code, expected in (
            ('REPORT_NOT_FOUND', '日报不存在或已清理'),
            ('REPORT_NOT_PENDING', '日报已确认或不再待确认'),
            ('ACK_CONFLICT', '日报确认冲突：消息 ID 与已记录不一致'),
            ('VALIDATION_ERROR', '请求参数无效'),
            ('FORBIDDEN', '无权执行该操作'),
        ):
            out = policy.call(
                ['report-ack', '2026-01-01', '11,22'],
                response=report_failure(action, 'rejected', code, 'raw secret password=SECRET-XYZ'),
                rc=1,
            )
            assert out == {
                'ok': False,
                'outcome': 'rejected',
                'error': expected,
                'uncertain': False,
                'error_code': code,
            }
            assert 'SECRET-XYZ' not in json.dumps(out, ensure_ascii=False)

    for code, expected in (
        ('HOST_OPERATION_FAILED', '主机操作失败或结果未知'),
        ('INTERNAL_ERROR', '主机内部错误'),
    ):
        out = policy.call(
            ['report-ack', '2026-01-01', '11,22'],
            response=report_failure(
                'report-ack', 'unknown', code,
                'SSH 连接失败 --ssh ipban-alias token=SECRET-XYZ',
            ),
            rc=1,
        )
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': expected,
            'uncertain': True,
            'error_code': code,
        }
        for secret in ('SECRET-XYZ', 'ipban-alias', 'token='):
            assert secret not in json.dumps(out, ensure_ascii=False)

    bad_responses = [
        report_failure('report-ack', 'rejected', 'FORBIDDEN', 'x') | {'extra': 1},
        report_failure('report-ack', 'rejected', 'FORBIDDEN', ''),
        report_failure('report-ack', 'rejected', 'NOT_A_CODE', 'x'),
        report_failure('report-pending', 'rejected', 'FORBIDDEN', 'x'),
        report_failure('report-ack', 'acked', 'HOST_OPERATION_FAILED', 'x'),
        {'protocol': 'ybb-crowdsec-report-v1', 'action': 'report-ack',
         'outcome': 'rejected', 'error_code': 'FORBIDDEN', 'error': 'x'},
    ]
    for bad in bad_responses:
        out = policy.call(
            ['report-ack', '2026-01-01', '11,22'], response=bad, rc=1,
        )
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': '内部策略响应格式无效',
            'uncertain': True,
            'error_code': 'HOST_OPERATION_FAILED',
        }, bad

    # 五字段失败必须 exit 1；成功七字段必须 exit 0。
    for response, rc in (
        (report_failure('report-ack', 'rejected', 'FORBIDDEN', 'x'), 0),
        (report_failure('report-ack', 'unknown', 'HOST_OPERATION_FAILED', 'x'), 2),
    ):
        out = policy.call(
            ['report-ack', '2026-01-01', '11,22'], response=response, rc=rc,
        )
        assert out['ok'] is False and out['outcome'] == 'unknown'
        assert out['uncertain'] is True
        assert out['error_code'] == 'HOST_OPERATION_FAILED'
        assert out['error'] == '内部策略响应格式无效'


def test_runner_report_runtime_timeout_connection_and_invalid_output(policy, monkeypatch):
    out = policy.call(
        ['report-pending'], response='SECRET-RAW-STDOUT', rc=1,
    )
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }
    assert 'SECRET-RAW-STDOUT' not in json.dumps(out, ensure_ascii=False)

    out = policy.call(
        ['report-ack', '2026-01-01', '11,22'],
        response='SECRET-RAW-STDOUT', rc=1,
    )
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '内部策略响应格式无效',
        'uncertain': True,
        'error_code': 'HOST_OPERATION_FAILED',
    }
    assert 'SECRET-RAW-STDOUT' not in json.dumps(out, ensure_ascii=False)

    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=['policy'], timeout=50)

    monkeypatch.setattr(runner.subprocess, 'run', _timeout)
    out = policy.call(['report-ack', '2026-01-01', '11,22'])
    assert out['ok'] is False and out['outcome'] == 'unknown'
    assert out['uncertain'] is True
    assert out['error_code'] == 'HOST_OPERATION_FAILED'
    assert '超时' in out['error']
    out = policy.call(['report-pending'])
    assert out['ok'] is False and out['uncertain'] is False
    assert out['outcome'] == 'unknown'
    assert out['error_code'] == 'HOST_OPERATION_FAILED'
    assert '超时' in out['error']

    def _oserror(*args, **kwargs):
        raise OSError('boom --ssh ipban-alias token=SECRET-XYZ')

    monkeypatch.setattr(runner.subprocess, 'run', _oserror)
    out = policy.call(['report-ack', '2026-01-01', '11,22'])
    assert out['ok'] is False and out['outcome'] == 'unknown'
    assert out['uncertain'] is True
    assert out['error_code'] == 'HOST_OPERATION_FAILED'
    assert 'ipban-alias' not in json.dumps(out, ensure_ascii=False)
    assert 'SECRET-XYZ' not in json.dumps(out, ensure_ascii=False)
    out = policy.call(['report-pending'])
    assert out['ok'] is False and out['uncertain'] is False
    assert out['outcome'] == 'unknown'
    assert out['error_code'] == 'HOST_OPERATION_FAILED'


def test_runner_report_strict_stdout_parse_rejects_noise_and_stderr_only(policy):
    valid_pending = json.dumps(report_pending_response([]), ensure_ascii=False)
    valid_ack = json.dumps(report_ack_response(), ensure_ascii=False)
    for response in (
        'noise\n' + valid_pending,
        valid_pending + '\nnoise',
        '[1, 2]',
    ):
        out = policy.call(['report-pending'], response=response, rc=0)
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': '内部策略响应格式无效',
            'uncertain': False,
            'error_code': 'HOST_OPERATION_FAILED',
        }, response
    for response in ('noise\n' + valid_ack, valid_ack + '\ntrailing'):
        out = policy.call(
            ['report-ack', '2026-01-01', '11,22'], response=response, rc=0,
        )
        assert out == {
            'ok': False,
            'outcome': 'unknown',
            'error': '内部策略响应格式无效',
            'uncertain': True,
            'error_code': 'HOST_OPERATION_FAILED',
        }, response
    # 只读 stdout，不扫描 stderr 中的 JSON。
    out = policy.call(
        ['report-pending'], response='', response_stderr=valid_pending, rc=0,
    )
    assert out['ok'] is False and out['outcome'] == 'unknown'
    out = policy.call(
        ['report-ack', '2026-01-01', '11,22'],
        response='', response_stderr=valid_ack, rc=0,
    )
    assert out['ok'] is False and out['outcome'] == 'unknown'


@pytest.mark.parametrize('args', [
    ['report-pending', 'extra'],
    ['report-ack'],
    ['report-ack', '2026-01-01'],
    ['report-ack', '2026-01-01', '11', 'extra'],
    ['report-ack', '2026-02-30', '11'],
    ['report-ack', '2026-1-1', '11'],
    ['report-ack', '2026-01-01', ''],
    ['report-ack', '2026-01-01', '0'],
    ['report-ack', '2026-01-01', '-0'],
    ['report-ack', '2026-01-01', '+1'],
    ['report-ack', '2026-01-01', '11,0'],
    ['report-ack', '2026-01-01', '11,abc'],
    ['report-ack', '2026-01-01', '11, 22'],
    ['report-ack', '2026-01-01', ','.join(str(i) for i in range(1, 202))],
    ['report-ack', '2026-01-01', '9' * 65],
    ['report-ack', '2026-01-01', '-' + '9' * 65],
])
def test_runner_report_rejects_invalid_args_without_calling_cli(policy, args):
    out = policy.call(args, response=report_ack_response())
    assert out['ok'] is False and out['uncertain'] is False
    if args[0] == 'report-ack':
        assert out['outcome'] == 'rejected'
        assert out['error_code'] == 'VALIDATION_ERROR'
    assert policy.calls() == []


def test_runner_report_config_errors(policy, monkeypatch):
    monkeypatch.delenv('OPS_IPBAN_SCRIPT', raising=False)
    out = policy.call(['report-pending'], response=report_pending_response([]))
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '运维配置异常，请联系管理员。',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }
    out = policy.call(
        ['report-ack', '2026-01-01', '11'], response=report_ack_response(message_ids=[11]),
    )
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '运维配置异常，请联系管理员。',
        'uncertain': False,
        'error_code': 'HOST_OPERATION_FAILED',
    }
    assert policy.calls() == []


# ---------------------------------------------------------------------------
# 可选跨仓库核对：从 server 仓库真实 scripts/release/ip-ban-policy.py 生成响应
# 常规测试不依赖另一仓库路径；设置 QQBOT_SERVER_IP_BAN_POLICY 指向该文件即可运行。
# ---------------------------------------------------------------------------

_SERVER_CLI_ENV = os.environ.get('QQBOT_SERVER_IP_BAN_POLICY', '')
_SERVER_CLI = Path(_SERVER_CLI_ENV) if _SERVER_CLI_ENV else None


@pytest.mark.skipif(
    _SERVER_CLI is None or not _SERVER_CLI.is_file(),
    reason='set QQBOT_SERVER_IP_BAN_POLICY to server scripts/release/ip-ban-policy.py',
)
def test_optional_cross_repo_server_cli_report_protocol(tmp_path):
    server_cli = _SERVER_CLI
    assert server_cli is not None
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    response_file = tmp_path / 'ssh-response.json'
    fake_ssh = fake_bin / 'ssh'
    fake_ssh.write_text(
        f'#!{sys.executable}\n'
        'import os, sys\n'
        'sys.stdin.buffer.read()\n'
        'path = os.environ.get("FAKE_SSH_RESPONSE_FILE", "")\n'
        'if path and os.path.exists(path):\n'
        '    sys.stdout.buffer.write(open(path, "rb").read())\n'
        'sys.stdout.buffer.flush()\n'
        'raise SystemExit(int(os.environ.get("FAKE_SSH_RC", "0")))\n',
        encoding='utf-8',
    )
    fake_ssh.chmod(0o755)
    base_env = os.environ.copy()
    base_env.update({
        'OPS_IPBAN_SCRIPT': str(server_cli),
        'OPS_IPBAN_SSH_HOST': 'ops@test',
        'OPS_PYTHON': sys.executable,
        'PATH': str(fake_bin) + os.pathsep + base_env.get('PATH', ''),
        'FAKE_SSH_RESPONSE_FILE': str(response_file),
    })
    base_env.pop('OPS_IPBAN_IDENTITY', None)

    def run_runner(args, ssh_response, ssh_rc):
        response_file.write_text(
            ssh_response if isinstance(ssh_response, str)
            else json.dumps(ssh_response, ensure_ascii=False),
            encoding='utf-8',
        )
        env = dict(base_env)
        env['FAKE_SSH_RC'] = str(ssh_rc)
        proc = subprocess.run(
            [sys.executable, '-I', str(RUNNER_PATH), *args],
            capture_output=True, text=True, encoding='utf-8', check=False, env=env,
        )
        return json.loads(proc.stdout)

    out = run_runner(['report-pending'], report_pending_response([REPORT_PENDING_OK]), 0)
    assert out == {'ok': True, 'reports': [REPORT_PENDING_OK]}

    for valid_scenario in (
        'crowdsecurity/ssh-bf', '场景-测试', 'a b', 's' * 128, '😀',
    ):
        report_valid = json.loads(json.dumps(REPORT_PENDING_OK))
        report_valid['items'][0]['scenario'] = valid_scenario
        out = run_runner(['report-pending'], report_pending_response([report_valid]), 0)
        assert out['ok'] is True, repr(valid_scenario)
        assert out['reports'][0]['items'][0]['scenario'] == valid_scenario

    # server CLI 先拒绝非可打印/控制符/首尾空白 scenario（unknown INTERNAL_ERROR），
    # 若 server 接受而 runner 拒绝则 error_code 会是 HOST_OPERATION_FAILED，可据此确认两端一致。
    for invalid_scenario in (
        'a\u00a0b', 'a\u200bb', 'a\u200db', 'a\u3000b', 'a\u200eb',
        'a\ufeffb', ' leading', 'trailing ', 'a\nb', 'a\x1bb', 'b' * 129, '',
    ):
        report_invalid = json.loads(json.dumps(REPORT_PENDING_OK))
        report_invalid['items'][0]['scenario'] = invalid_scenario
        out = run_runner(
            ['report-pending'], report_pending_response([report_invalid]), 0,
        )
        assert out['ok'] is False, repr(invalid_scenario)
        assert out['outcome'] == 'unknown', repr(invalid_scenario)
        assert out['error_code'] == 'INTERNAL_ERROR', repr(invalid_scenario)

    out = run_runner(
        ['report-ack', '2026-01-01', '11,22'],
        report_ack_response(report_id='2026-01-01', message_ids=[11, 22]),
        0,
    )
    assert out == {
        'ok': True,
        'report_id': '2026-01-01',
        'message_ids': [11, 22],
        'idempotent_replay': False,
        'delivered_at': '2026-01-01T00:05:00Z',
    }

    signed_ids = [282238862, -930645990, -1906043843]
    out = run_runner(
        ['report-ack', '2026-01-01', ','.join(str(v) for v in signed_ids)],
        report_ack_response(report_id='2026-01-01', message_ids=signed_ids),
        0,
    )
    assert out['ok'] is True and out['message_ids'] == signed_ids

    ids_200 = [index if index % 2 else -index for index in range(1, 201)]
    out = run_runner(
        ['report-ack', '2026-01-01', ','.join(str(value) for value in ids_200)],
        report_ack_response(report_id='2026-01-01', message_ids=ids_200),
        0,
    )
    assert out['ok'] is True and out['message_ids'] == ids_200

    out = run_runner(
        ['report-ack', '2026-01-01', '11,22'],
        report_failure('report-ack', 'rejected', 'REPORT_NOT_FOUND', 'report not found'),
        1,
    )
    assert out == {
        'ok': False,
        'outcome': 'rejected',
        'error': '日报不存在或已清理',
        'uncertain': False,
        'error_code': 'REPORT_NOT_FOUND',
    }

    out = run_runner(
        ['report-ack', '2026-01-01', '11,22'],
        report_failure('report-ack', 'rejected', 'ACK_CONFLICT', 'different message_ids'),
        1,
    )
    assert out['outcome'] == 'rejected' and out['error_code'] == 'ACK_CONFLICT'
    assert out['uncertain'] is False

    out = run_runner(
        ['report-ack', '2026-01-01', '11,22'],
        report_failure(
            'report-ack', 'unknown', 'HOST_OPERATION_FAILED', 'SSH 连接失败或不可用'
        ),
        1,
    )
    assert out == {
        'ok': False,
        'outcome': 'unknown',
        'error': '主机操作失败或结果未知',
        'uncertain': True,
        'error_code': 'HOST_OPERATION_FAILED',
    }

    # SSH 255 -> server CLI 转成 unknown HOST_OPERATION_FAILED 五字段。
    out = run_runner(['report-pending'], '', 255)
    assert out['ok'] is False and out['uncertain'] is False
    assert out['outcome'] == 'unknown'
    assert out['error_code'] == 'HOST_OPERATION_FAILED'
    out = run_runner(['report-ack', '2026-01-01', '11,22'], '', 255)
    assert out['outcome'] == 'unknown'
    assert out['uncertain'] is True
    assert out['error_code'] == 'HOST_OPERATION_FAILED'

    # 远端非法响应 -> server CLI 输出 unknown INTERNAL_ERROR 五字段（exit 1）。
    out = run_runner(
        ['report-ack', '2026-01-01', '11,22'],
        {'protocol': 'other', 'action': 'report-ack'},
        0,
    )
    assert out['outcome'] == 'unknown'
    assert out['uncertain'] is True
    assert out['error_code'] == 'INTERNAL_ERROR'

    # report-ack 未带 --apply 的离线预览（exit 0，无 outcome）：runner 严格拒绝为未知。
    preview = subprocess.run(
        [
            sys.executable, str(server_cli), '--ssh', 'ops@test',
            'report-ack', '--report-id', '2026-01-01', '--message-ids', '11,22',
        ],
        capture_output=True, text=True, encoding='utf-8', check=False, env=base_env,
    )
    assert preview.returncode == 0
    assert json.loads(preview.stdout) == {
        'protocol': REPORT_PROTOCOL,
        'action': 'report-ack',
        'report_id': '2026-01-01',
        'message_ids': [11, 22],
        'apply': False,
    }
