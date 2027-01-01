"""CrowdSec 每日封禁日报插件接线测试：配置、发送、ack、断点、退避与状态文件。"""
from __future__ import annotations

import asyncio
import json
import stat
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot

ensure_nonebot()

import crowdsec_report_logic as logic  # noqa: E402
import plugin_control  # noqa: E402
from plugins import crowdsec_report as plugin  # noqa: E402


T0 = 1_800_000_000.0
T0_ISO = logic.now_iso(T0)
DELIVERED_AT = '2027-01-15T08:00:05Z'


class RecordingLogger:
    def __init__(self):
        self.messages = []

    def _record(self, message, *args, **kwargs):
        self.messages.append(str(message) % args if args else str(message))

    def info(self, message, *args, **kwargs):
        self._record(message, *args, **kwargs)

    def warning(self, message, *args, **kwargs):
        self._record(message, *args, **kwargs)

    def error(self, message, *args, **kwargs):
        self._record(message, *args, **kwargs)

    def exception(self, message, *args, **kwargs):
        self._record(message, *args, **kwargs)

    @property
    def text(self):
        return '\n'.join(self.messages)


class FakeBot:
    def __init__(self, responses=None, hook=None):
        self.responses = list(responses or [])
        self.hook = hook
        self.calls = []
        self._next_id = 500

    async def call_api(self, action, **params):
        self.calls.append((action, params))
        if self.hook is not None:
            self.hook(len(self.calls), action, params)
        if self.responses:
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            if callable(item):
                return item(action, params)
            return item
        self._next_id += 1
        return {'message_id': self._next_id}


class RunnerRecorder:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def __call__(self, argv):
        self.calls.append(list(argv))
        result = self.handler(list(argv), len(self.calls))
        if isinstance(result, Exception):
            raise result
        return result


def _fmt_z(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def _window(report_id):
    day = date.fromisoformat(report_id)
    end = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return end - timedelta(days=1), end


def make_report(report_id='2027-01-01', items=None, backfilled=False, capi=None):
    start, end = _window(report_id)
    return {
        'schema_version': 1,
        'report_id': report_id,
        'generated_at': _fmt_z(end + timedelta(minutes=5)),
        'window_start': _fmt_z(start),
        'window_end': _fmt_z(end),
        'backfilled': backfilled,
        'items': items or [],
        'capi': capi or {'count': 0, 'by_scenario': []},
    }


def item(index=0, origin='crowdsec', report_id='2027-01-01'):
    start, end = _window(report_id)
    created = start + timedelta(hours=1, seconds=index)
    if index % 2 == 0:
        expires_at = _fmt_z(created + timedelta(hours=1))
        duration = 3600
        elapsed = 3600
    else:
        expires_at = None
        duration = None
        elapsed = int((end - created).total_seconds())
    return {
        'target': f'203.0.113.{index + 1}',
        'scope': 'Ip',
        'scenario': f'scenario-{index:02d}-' + 'x' * 20,
        'origin': origin,
        'created_at': _fmt_z(created),
        'expires_at': expires_at,
        'duration_seconds': duration,
        'elapsed_seconds': elapsed,
    }


def many_items_report(report_id='2027-01-01', count=24):
    return make_report(
        report_id=report_id,
        items=[
            item(index, 'crowdsec' if index % 2 == 0 else 'cscli', report_id=report_id)
            for index in range(count)
        ],
        capi={'count': 0, 'by_scenario': []},
    )


def pending_payload(reports):
    return {'ok': True, 'reports': reports}


def ack_ok(report_id, message_ids, replay=False):
    return {
        'ok': True,
        'report_id': report_id,
        'message_ids': list(message_ids),
        'idempotent_replay': replay,
        'delivered_at': DELIVERED_AT,
    }


def ack_rejected(code, *, outcome='rejected'):
    if outcome == 'unknown':
        return {
            'ok': False,
            'outcome': 'unknown',
            'error': 'secret-ack-error',
            'uncertain': True,
            'error_code': 'HOST_OPERATION_FAILED',
        }
    return {
        'ok': False,
        'outcome': 'rejected',
        'error': 'secret-ack-error',
        'uncertain': False,
        'error_code': code,
    }


def make_config(tmp_path, **overrides):
    values = {
        'enabled': True,
        'group_id': '123456789',
        'at_qqs': '10000001,10000002',
        'poll_seconds': 300.0,
        'state_file': tmp_path / 'state.json',
        'runner': str(tmp_path / 'fake_runner.py'),
        'python': sys.executable,
    }
    values.update(overrides)
    return plugin.Config(**values)


def read_state(config):
    return json.loads(Path(config.state_path).read_text(encoding='utf-8'))


async def no_sleep(_seconds):
    return None


def collect_sleeps():
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    return delays, sleep


def ack_info(argv):
    assert argv[3] == 'report-ack'
    report_id = argv[4]
    ids = [int(part) for part in argv[5].split(',')]
    return report_id, ids


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def test_load_config_defaults_and_explicit_values(tmp_path):
    config = plugin.load_config(lambda key: None)
    assert config.enabled is False
    assert config.group_id == ''
    assert config.at_qqs == ''
    assert config.poll_seconds == 300.0
    assert config.state_file == plugin.DEFAULT_STATE_FILE
    assert config.runner == ''
    assert config.python == sys.executable
    assert config.ready is False
    assert 'ENABLED' in config.not_ready_reason()

    values = {
        'CROWDSEC_REPORT_ENABLED': '开',
        'CROWDSEC_REPORT_GROUP_ID': '22223333',
        'QQBOT_OPS_ALLOWED_GROUP': '99999999',
        'CROWDSEC_REPORT_AT_QQS': ' 10000001, 10000002 ',
        'CROWDSEC_REPORT_POLL_SECONDS': '45',
        'CROWDSEC_REPORT_STATE_FILE': str(tmp_path / 'custom.json'),
        'QQBOT_OPS_RUNNER': '/opt/qqbot/local/runner.py',
        'QQBOT_OPS_PYTHON': '/usr/bin/python3',
    }
    config = plugin.load_config(values.get)
    assert config.enabled is True
    assert config.group_id == '22223333'
    assert config.at_qqs == '10000001, 10000002'
    assert config.poll_seconds == 45.0
    assert config.state_file == tmp_path / 'custom.json'
    assert config.runner == '/opt/qqbot/local/runner.py'
    assert config.python == '/usr/bin/python3'
    assert config.ready is True
    assert config.not_ready_reason() == ''


def test_load_config_group_fallback_poll_and_relative_state(tmp_path):
    fallback = plugin.load_config({
        'CROWDSEC_REPORT_ENABLED': 'true',
        'CROWDSEC_REPORT_GROUP_ID': '',
        'QQBOT_OPS_ALLOWED_GROUP': '22223333',
        'CROWDSEC_REPORT_STATE_FILE': 'nonebot/data/custom-state.json',
        'CROWDSEC_REPORT_POLL_SECONDS': '5',
    }.get)
    assert fallback.group_id == '22223333'
    assert fallback.poll_seconds == 30.0
    assert fallback.state_file == plugin.REPO_ROOT / 'nonebot' / 'data' / 'custom-state.json'
    assert fallback.ready is True

    invalid_primary = plugin.load_config({
        'CROWDSEC_REPORT_ENABLED': 'true',
        'CROWDSEC_REPORT_GROUP_ID': 'abc',
        'QQBOT_OPS_ALLOWED_GROUP': '22223333',
    }.get)
    assert invalid_primary.group_id == ''
    assert not invalid_primary.ready

    for raw, expected in (
        ('', 300.0), ('0', 300.0), ('-3', 300.0), ('nan', 300.0),
        ('inf', 300.0), ('abc', 300.0), ('29', 30.0), ('30', 30.0), ('300', 300.0),
    ):
        values = {'CROWDSEC_REPORT_POLL_SECONDS': raw}
        parsed = plugin.load_config(values.get)
        assert parsed.poll_seconds == expected
    direct = plugin.Config(poll_seconds=float('nan'))
    assert direct.poll_seconds == 300.0


@pytest.mark.parametrize('overrides, needle', [
    ({'enabled': False}, 'ENABLED'),
    ({'enabled': True, 'group_id': ''}, 'GROUP_ID'),
    ({'enabled': True, 'group_id': 'not-digits'}, 'GROUP_ID'),
])
def test_not_ready_reasons(tmp_path, overrides, needle):
    config = make_config(tmp_path, **overrides)
    assert needle in config.not_ready_reason()
    assert config.ready is False


# ---------------------------------------------------------------------------
# 启动/停止与禁用降级
# ---------------------------------------------------------------------------

def test_disabled_config_does_not_start_or_call_runner(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path, enabled=False)
    runner = RunnerRecorder(lambda argv, n: (_ for _ in ()).throw(AssertionError('called')))
    result = asyncio.run(plugin.run_worker(config, runner_call=runner, max_cycles=1))
    assert result is None
    assert runner.calls == []
    assert not config.state_path.exists()

    async def scenario():
        monkeypatch.setattr(plugin, '_task', None)
        monkeypatch.setattr(plugin, 'load_config', lambda: config)
        await plugin.start()
        assert plugin._task is None

    asyncio.run(scenario())
    assert '[crowdsec_report]' in recorder.text


def test_invalid_config_safe_no_start_with_warning(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    runner = RunnerRecorder(lambda argv, n: pending_payload([]))
    for overrides in (
        {'group_id': ''},
        {'group_id': 'bad-group'},
    ):
        config = make_config(tmp_path, **overrides)
        result = asyncio.run(plugin.run_worker(
            config, runner_call=runner, max_cycles=1, sleep=no_sleep,
        ))
        assert result is None
        assert not config.state_path.exists()
    assert runner.calls == []
    assert '[crowdsec_report]' in recorder.text
    assert 'bad-group' not in recorder.text

    # 默认 runner 路径无效时也不启动（注入 runner_call 时不影响其它测试）。
    invalid_runner = make_config(tmp_path, runner=str(tmp_path / 'missing.py'))
    result = asyncio.run(plugin.run_worker(invalid_runner, max_cycles=1))
    assert result is None
    assert 'QQBOT_OPS_RUNNER' in recorder.text

    async def scenario():
        monkeypatch.setattr(plugin, '_task', None)
        monkeypatch.setattr(plugin, 'load_config', lambda: make_config(tmp_path, group_id=''))
        await plugin.start()
        assert plugin._task is None

    asyncio.run(scenario())


def test_start_creates_singleton_task_and_stop_cancels(tmp_path, monkeypatch):
    script = tmp_path / 'runner.py'
    script.write_text('print("{}")\n', encoding='utf-8')
    config = make_config(tmp_path, runner=str(script))

    async def scenario():
        monkeypatch.setattr(plugin, '_task', None)
        monkeypatch.setattr(plugin, 'load_config', lambda: config)

        async def fake_run(_config):
            await asyncio.sleep(3600)

        monkeypatch.setattr(plugin, '_run_task', fake_run)
        await plugin.start()
        first = plugin._task
        assert first is not None and not first.done()
        await plugin.start()
        assert plugin._task is first
        await plugin.stop()
        assert plugin._task is None
        assert first.cancelled() or first.done()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 基本发送、分页、持久化与 ack
# ---------------------------------------------------------------------------

def test_empty_pending_runs_immediately_and_sleeps_poll(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    events = []
    delays, sleep = collect_sleeps()

    async def runner_call(argv):
        events.append(('runner', argv[3]))
        return pending_payload([])

    async def tracked_sleep(seconds):
        events.append(('sleep', seconds))
        await sleep(seconds)

    result = asyncio.run(plugin.run_worker(
        config, runner_call=runner_call, sleep=tracked_sleep, max_cycles=2,
        now_fn=lambda: T0,
    ))
    assert result == logic.new_state()
    assert bot.calls == []
    assert events == [
        ('runner', 'report-pending'),
        ('sleep', 300.0),
        ('runner', 'report-pending'),
    ]
    assert delays == [300.0]
    assert not config.state_path.exists()


def test_multipage_send_persists_each_page_and_acks_after_all(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    report = many_items_report(count=24)
    pages = logic.render_pages(report)
    assert len(pages) > 1

    snapshots = []

    def bot_hook(call_number, action, params):
        state = read_state(config)
        record = state['reports']['2027-01-01']
        snapshots.append((record['status'], list(record['message_ids']),
                          record['total_pages']))

    bot = FakeBot(
        responses=[{'message_id': 500 + index} for index in range(len(pages))],
        hook=bot_hook,
    )
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    ack_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        ack_calls.append((list(argv), report_id, ids))
        state = read_state(config)
        record = state['reports']['2027-01-01']
        assert record['status'] == 'sent_unacked'
        assert record['message_ids'] == [500 + i for i in range(len(pages))]
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    result = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert len(bot.calls) == len(pages)
    assert snapshots == [
        ('sending', [500 + i for i in range(index)], len(pages))
        for index in range(len(pages))
    ]
    for index, (action, params) in enumerate(bot.calls):
        assert action == 'send_group_msg'
        assert params['group_id'] == 123456789
        parts = params['message']
        assert isinstance(parts, list)
        if index == 0:
            assert parts[:4] == [
                {'type': 'at', 'data': {'qq': '10000001'}},
                {'type': 'text', 'data': {'text': ' '}},
                {'type': 'at', 'data': {'qq': '10000002'}},
                {'type': 'text', 'data': {'text': ' '}},
            ]
            assert parts[4] == {'type': 'text', 'data': {'text': pages[0]}}
        else:
            assert parts == [{'type': 'text', 'data': {'text': pages[index]}}]
    assert len(ack_calls) == 1
    argv, report_id, ids = ack_calls[0]
    assert report_id == '2027-01-01'
    assert ids == [500 + i for i in range(len(pages))]
    assert argv == [
        sys.executable, '-I', config.runner, 'report-ack',
        '2027-01-01', ','.join(str(500 + i) for i in range(len(pages))),
    ]
    state = read_state(config)
    record = state['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['acked_at'] == T0_ISO
    assert record['updated_at'] == T0_ISO
    assert record['message_ids'] == [500 + i for i in range(len(pages))]
    sent_text = '\n'.join(
        segment['data'].get('text', '')
        for _action, params in bot.calls
        for segment in params['message'][-1:]
    )
    assert '摘要：本机检测 12 条｜手动 12 条' in sent_text
    assert 'CAPI' not in sent_text
    assert '三、CAPI' not in sent_text
    assert stat.S_IMODE(config.state_path.stat().st_mode) == 0o600
    assert not [p for p in config.state_path.parent.iterdir()
                if p.name.startswith(plugin.STATE_FILE_PREFIX)]


def test_send_failure_does_not_ack_and_resumes_without_resending(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    report = many_items_report(count=24)
    pages = logic.render_pages(report)
    assert len(pages) >= 2
    # 若页数更多，逐页成功；在第二页失败一次，再恢复。
    responses = [{'message_id': 500}, RuntimeError('boom secret')]
    responses += [{'message_id': 500 + index} for index in range(1, len(pages))]
    bot = FakeBot(responses=responses)
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        ack_calls.append(ids)
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    # 第一轮首页成功、第二页失败（退避 60）；第二轮只续发第二页及其后，再 ack。
    assert delays == [60]
    assert len(bot.calls) == len(pages) + 1
    for call_index in (1, 2):
        parts = bot.calls[call_index][1]['message']
        assert parts[-1]['data']['text'] == pages[1]
        assert all(segment['type'] == 'text' for segment in parts)
        assert parts == [{'type': 'text', 'data': {'text': pages[1]}}]
    assert ack_calls == [[500 + index for index in range(len(pages))]]
    state = read_state(config)
    record = state['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['message_ids'] == [500 + index for index in range(len(pages))]
    assert 'boom secret' not in recorder.text
    assert '[crowdsec_report]' in recorder.text


@pytest.mark.parametrize('bad_response', [
    None, {}, {'message_id': 0}, {'message_id': True}, {'message_id': False},
    {'message_id': '123'}, {'message_id': '-930645990'}, {'message_id': '+123'},
    {'message_id': None}, {'message_id': 1.5}, {'message_id': 10 ** 64},
    {'message_id': logic.MAX_MESSAGE_ID + 1},
    {'message_id': -(logic.MAX_MESSAGE_ID + 1)},
    {'message_id': -(10 ** 64)}, 'ok',
])
def test_invalid_message_id_is_not_recorded_or_acked(tmp_path, monkeypatch, bad_response):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    bot = FakeBot(responses=[bad_response, {'message_id': 777}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        ack_calls.append(ids)
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert len(bot.calls) == 2
    assert ack_calls == [[777]]
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['message_ids'] == [777]


def test_send_timeout_is_temporary_failure_without_recording(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    monkeypatch.setattr(plugin, 'SEND_TIMEOUT', 0.01)
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])

    class SlowBot:
        def __init__(self):
            self.calls = 0

        async def call_api(self, action, **params):
            self.calls += 1
            await asyncio.sleep(1)

    bot = SlowBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []
    pending_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            pending_calls.append(1)
            return pending_payload([report] if len(pending_calls) == 1 else [])
        ack_calls.append(ack_info(argv))
        return ack_ok(*ack_info(argv))

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert bot.calls == 1
    assert ack_calls == []
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'sending'
    assert record['message_ids'] == []
    assert 'error=timeout' in recorder.text


def test_no_bot_is_temporary_send_failure(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {})
    delays, sleep = collect_sleeps()
    ack_calls = []
    runner = RunnerRecorder(lambda argv, n: (
        pending_payload([report]) if argv[3] == 'report-pending'
        else (ack_calls.append(ack_info(argv)) or ack_ok(*ack_info(argv)))
    ))
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert ack_calls == []
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'sending'
    assert record['message_ids'] == []


@pytest.mark.parametrize('ack_failure', [
    ('payload', ack_rejected('HOST_OPERATION_FAILED', outcome='unknown')),
    ('payload', {
        'ok': False,
        'outcome': 'unknown',
        'error': 'secret-internal-error',
        'uncertain': True,
        'error_code': 'INTERNAL_ERROR',
    }),
    ('exception', plugin.RunnerCallError('timeout')),
])
def test_ack_temporary_failure_only_retries_ack(tmp_path, monkeypatch, ack_failure):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    report = many_items_report(count=24)
    pages = logic.render_pages(report)
    assert len(pages) >= 2
    bot = FakeBot(responses=[{'message_id': 500 + index} for index in range(len(pages))])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []
    pending_states = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            if ack_calls:
                pending_states.append(read_state(config)['reports']['2027-01-01'])
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        ack_calls.append(ids)
        if len(ack_calls) == 1:
            kind, value = ack_failure
            return value if kind == 'exception' else value
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert len(bot.calls) == len(pages)  # 第二轮没有重发任何页
    assert len(ack_calls) == 2
    assert ack_calls[0] == ack_calls[1]
    assert pending_states and pending_states[0]['status'] == 'sent_unacked'
    assert pending_states[0]['message_ids'] == [500 + i for i in range(len(pages))]
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert 'secret-ack-error' not in recorder.text


def test_acked_local_record_retries_ack_idempotently_without_resending(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    plugin.save_state(config.state_path, {
        'schema_version': 1,
        'reports': {
            '2027-01-01': {
                'status': 'acked',
                'total_pages': 1,
                'message_ids': [-930645990],
                'updated_at': '2027-01-10T00:00:00Z',
                'acked_at': '2027-01-10T00:00:00Z',
            },
        },
    })
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    acks = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        acks.append(ids)
        return ack_ok(report_id, ids, replay=True)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert bot.calls == []
    assert acks == [[-930645990]]
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['acked_at'] == T0_ISO


# ---------------------------------------------------------------------------
# ack 分支：明确拒绝、冲突、stop/backoff 与多日顺序
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('code', ['REPORT_NOT_FOUND', 'REPORT_NOT_PENDING'])
def test_ack_rejected_not_found_or_not_pending_marks_acked_and_continues(
    tmp_path, monkeypatch, code,
):
    config = make_config(tmp_path)
    first = make_report(report_id='2027-01-01', items=[item(0)])
    second = make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')])
    bot = FakeBot(responses=[{'message_id': 601}, {'message_id': 602}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_results = [ack_rejected(code), ack_ok('2027-01-02', [602], replay=True)]
    ack_calls = []
    pending_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            pending_calls.append(1)
            return pending_payload([first, second] if len(pending_calls) == 1 else [])
        report_id, ids = ack_info(argv)
        ack_calls.append((report_id, ids))
        return ack_results.pop(0)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [300.0]
    assert ack_calls == [('2027-01-01', [601]), ('2027-01-02', [602])]
    state = read_state(config)
    assert state['reports']['2027-01-01']['status'] == 'acked'
    assert state['reports']['2027-01-01']['message_ids'] == [601]
    assert state['reports']['2027-01-02']['status'] == 'acked'


def test_ack_conflict_marks_conflict_continues_and_skips_later(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    first = make_report(report_id='2027-01-01', items=[item(0)])
    second = make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')])
    bot = FakeBot(responses=[{'message_id': 601}, {'message_id': 602}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            state = read_state(config) if config.state_path.exists() else None
            if state and '2027-01-01' in state.get('reports', {}):
                return pending_payload([first])  # 第二轮仍返回冲突项
            return pending_payload([first, second])
        report_id, ids = ack_info(argv)
        ack_calls.append((report_id, ids))
        if report_id == '2027-01-01':
            return ack_rejected('ACK_CONFLICT')
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [300.0]
    assert ack_calls == [('2027-01-01', [601]), ('2027-01-02', [602])]
    assert len(bot.calls) == 2
    state = read_state(config)
    assert state['reports']['2027-01-01']['status'] == 'conflict'
    assert state['reports']['2027-01-01']['acked_at'] is None
    assert state['reports']['2027-01-02']['status'] == 'acked'
    assert 'status=conflict' in recorder.text


@pytest.mark.parametrize('code', ['VALIDATION_ERROR', 'FORBIDDEN', 'INTERNAL_ERROR'])
def test_ack_validation_or_forbidden_stops_round_with_backoff(tmp_path, monkeypatch, code):
    config = make_config(tmp_path)
    first = make_report(report_id='2027-01-01', items=[item(0)])
    second = make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')])
    bot = FakeBot(responses=[{'message_id': 601}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    ack_calls = []
    pending_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            pending_calls.append(1)
            return pending_payload([first, second]) if len(pending_calls) == 1 else pending_payload([])
        report_id, ids = ack_info(argv)
        ack_calls.append((report_id, ids))
        return ack_rejected(code)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert ack_calls == [('2027-01-01', [601])]
    assert len(bot.calls) == 1  # 第二份日报本轮未处理
    state = read_state(config)
    assert set(state['reports']) == {'2027-01-01'}
    record = state['reports']['2027-01-01']
    assert record['status'] == 'sent_unacked'
    assert record['message_ids'] == [601]


def test_multi_day_processed_in_ascending_order(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    reports = [
        make_report(report_id='2027-01-01', items=[item(0)]),
        make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')]),
    ]
    events = []
    bot = FakeBot(hook=lambda n, action, params: events.append(
        ('send', params['message'][-1]['data']['text'].splitlines()[0])
    ))
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            events.append(('pending', None))
            return pending_payload(reports)
        report_id, ids = ack_info(argv)
        events.append(('ack', report_id))
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert events[0] == ('pending', None)
    assert events[1] == ('send', '【CrowdSec 每日封禁日报】2027-01-01（CST）')
    assert events[2] == ('ack', '2027-01-01')
    assert events[3] == ('send', '【CrowdSec 每日封禁日报】2027-01-02（CST）')
    assert events[4] == ('ack', '2027-01-02')


def test_first_failure_stops_later_dates(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    first = make_report(report_id='2027-01-01', items=[item(0)])
    second = make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')])
    bot = FakeBot(responses=[{'message_id': 0}])  # 非法响应
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    calls = []

    def handler(argv, _n):
        calls.append(argv[3])
        if argv[3] == 'report-pending':
            return pending_payload([first, second]) if calls.count('report-pending') == 1 else pending_payload([])
        return ack_ok(*ack_info(argv))

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert len(bot.calls) == 1
    assert 'report-ack' not in calls
    state = read_state(config)
    assert set(state['reports']) == {'2027-01-01'}
    assert state['reports']['2027-01-01']['status'] == 'sending'


# ---------------------------------------------------------------------------
# 退避与循环异常隔离
# ---------------------------------------------------------------------------

def test_backoff_escalates_to_1800_and_resets_after_pending_success(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    delays, sleep = collect_sleeps()

    def failing(argv, _n):
        return {'ok': False, 'error': 'secret-raw-error', 'uncertain': False, 'error_code': 'FORBIDDEN'}

    runner = RunnerRecorder(failing)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=7, now_fn=lambda: T0,
    ))
    assert delays == [60, 120, 240, 480, 960, 1800]
    assert 'secret-raw-error' not in recorder.text

    # 成功 pending 后重置：失败 60、120 → 成功（300）→ 再失败 60 → 成功。
    delays2, sleep2 = collect_sleeps()
    sequence = iter([
        failing,
        failing,
        lambda argv, n: pending_payload([]),
        failing,
        lambda argv, n: pending_payload([]),
    ])

    def handler(argv, n):
        step = next(sequence)
        return step(argv, n)

    runner2 = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner2, sleep=sleep2, max_cycles=5, now_fn=lambda: T0,
    ))
    assert delays2 == [60, 120, 300.0, 60]


def test_runner_exception_is_isolated_and_backs_off(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    delays, sleep = collect_sleeps()
    calls = []

    def handler(argv, _n):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('secret failure details')
        return pending_payload([])

    runner = RunnerRecorder(handler)
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert len(calls) == 2
    assert delays == [60]
    assert 'secret failure details' not in recorder.text
    assert '[crowdsec_report]' in recorder.text


# ---------------------------------------------------------------------------
# 状态文件
# ---------------------------------------------------------------------------

def test_save_state_is_atomic_0600_and_load_handles_bad_files(tmp_path, monkeypatch):
    target = tmp_path / 'nested' / 'state.json'
    state = {
        'schema_version': 1,
        'reports': {
            '2027-01-01': {
                'status': 'sending',
                'total_pages': 2,
                'message_ids': [11],
                'updated_at': T0_ISO,
                'acked_at': None,
            },
        },
    }
    plugin.save_state(target, state)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    saved = json.loads(target.read_text(encoding='utf-8'))
    assert saved['reports']['2027-01-01']['message_ids'] == [11]
    assert not [p for p in target.parent.iterdir() if p.name.startswith(plugin.STATE_FILE_PREFIX)]

    original = target.read_text(encoding='utf-8')

    def fail_replace(src, dst):
        raise OSError('replace failed')

    monkeypatch.setattr(plugin.os, 'replace', fail_replace)
    with pytest.raises(OSError):
        plugin.save_state(target, logic.new_state())
    assert target.read_text(encoding='utf-8') == original
    assert not [p for p in target.parent.iterdir() if p.name.startswith(plugin.STATE_FILE_PREFIX)]
    monkeypatch.undo()

    assert plugin.load_state(tmp_path / 'missing.json') == logic.new_state()
    corrupt = tmp_path / 'corrupt.json'
    corrupt.write_text('{not json', encoding='utf-8')
    assert plugin.load_state(corrupt) == logic.new_state()
    corrupt.write_text(json.dumps({'schema_version': 2, 'reports': {}}), encoding='utf-8')
    assert plugin.load_state(corrupt) == logic.new_state()
    corrupt.write_text(json.dumps({
        'schema_version': 1,
        'reports': {
            '2027-01-01': state['reports']['2027-01-01'],
            'bad': state['reports']['2027-01-01'],
        },
    }), encoding='utf-8')
    loaded = plugin.load_state(corrupt)
    assert set(loaded['reports']) == {'2027-01-01'}


def test_cycle_prunes_acked_records_older_than_30_days(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    plugin.save_state(config.state_path, {
        'schema_version': 1,
        'reports': {
            '2026-12-01': {
                'status': 'acked', 'total_pages': 1, 'message_ids': [1],
                'updated_at': '2026-12-01T00:00:00Z',
                'acked_at': '2026-12-01T00:00:00Z',
            },
            '2027-01-10': {
                'status': 'acked', 'total_pages': 1, 'message_ids': [2],
                'updated_at': '2027-01-10T00:00:00Z',
                'acked_at': '2027-01-10T00:00:00Z',
            },
            '2027-01-05': {
                'status': 'sent_unacked', 'total_pages': 1, 'message_ids': [3],
                'updated_at': '2027-01-05T00:00:00Z', 'acked_at': None,
            },
        },
    })
    runner = RunnerRecorder(lambda argv, n: pending_payload([]))
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    state = read_state(config)
    assert set(state['reports']) == {'2027-01-10', '2027-01-05'}
    assert stat.S_IMODE(config.state_path.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# 默认 runner 子进程调用与敏感信息
# ---------------------------------------------------------------------------

def test_default_runner_subprocess_with_fake_script(tmp_path, monkeypatch):
    report = make_report(items=[item(0)])
    script = tmp_path / 'fake_runner.py'
    reports_literal = repr(json.dumps([report], ensure_ascii=False))
    script.write_text(
        'import json, os, sys\n'
        'args = sys.argv[1:]\n'
        'with open(os.environ["FAKE_RUNNER_LOG"], "a", encoding="utf-8") as fh:\n'
        '    fh.write(json.dumps(args, ensure_ascii=False) + "\\n")\n'
        'if args[0] == "report-pending":\n'
        f'    print(json.dumps({{"ok": True, "reports": json.loads({reports_literal})}}, ensure_ascii=False))\n'
        'elif args[0] == "report-ack":\n'
        '    ids = [int(x) for x in args[2].split(",")]\n'
        '    print(json.dumps({"ok": True, "report_id": args[1], "message_ids": ids,\n'
        '                      "idempotent_replay": False, "delivered_at": "2027-01-15T08:00:05Z"},\n'
        '                     ensure_ascii=False))\n',
        encoding='utf-8',
    )
    log_path = tmp_path / 'argv.jsonl'
    monkeypatch.setenv('FAKE_RUNNER_LOG', str(log_path))
    config = make_config(tmp_path, runner=str(script), python=sys.executable)
    bot = FakeBot(responses=[{'message_id': 812}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    asyncio.run(plugin.run_worker(
        config, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert len(bot.calls) == 1
    calls = [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines()]
    assert calls == [
        ['report-pending'],
        ['report-ack', '2027-01-01', '812'],
    ]
    record = read_state(config)['reports']['2027-01-01']
    assert record['status'] == 'acked' and record['message_ids'] == [812]


def test_default_runner_bad_output_is_isolated_without_printing_stdout(tmp_path, monkeypatch):
    script = tmp_path / 'bad_runner.py'
    script.write_text('import sys\nprint("SECRET-RAW-STDOUT")\nsys.exit(3)\n', encoding='utf-8')
    config = make_config(tmp_path, runner=str(script), python=sys.executable)
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    delays, sleep = collect_sleeps()
    asyncio.run(plugin.run_worker(config, sleep=sleep, max_cycles=2, now_fn=lambda: T0))
    assert delays == [60]
    assert 'SECRET-RAW-STDOUT' not in recorder.text
    assert 'bad_runner.py' not in recorder.text
    assert '[crowdsec_report]' in recorder.text


def test_subprocess_timeout_maps_to_runner_error(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=['runner'], timeout=60)

    monkeypatch.setattr(plugin, '_run_subprocess_sync', timeout)
    with pytest.raises(plugin.RunnerCallError) as exc_info:
        asyncio.run(plugin.call_runner_subprocess(['python', '-I', 'runner.py', 'report-pending']))
    assert exc_info.value.category == 'timeout'


def test_logs_do_not_leak_config_secrets(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(
        tmp_path,
        group_id='987654321',
        at_qqs='10000001,10000002',
        runner=str(tmp_path / 'secret-runner-path.py'),
    )
    report = make_report(items=[item(0)])
    bot = FakeBot(responses=[RuntimeError('secret-send-exception')])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    runner = RunnerRecorder(lambda argv, n: (
        pending_payload([report]) if argv[3] == 'report-pending'
        else ack_rejected('HOST_OPERATION_FAILED', outcome='unknown')
    ))
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    text = recorder.text
    assert '[crowdsec_report]' in text
    for secret in (
        '987654321', '10000001', '10000002', 'secret-runner-path.py',
        'secret-send-exception', str(config.state_path),
    ):
        assert secret not in text


def test_message_id_from_response_signed_64_digit_bounds():
    for good in (
        1, 282238862, -1, -930645990, -1906043843,
        logic.MAX_MESSAGE_ID, -logic.MAX_MESSAGE_ID,
    ):
        assert plugin.message_id_from_response({'message_id': good}) == good
    for bad in (
        0, True, False, logic.MAX_MESSAGE_ID + 1, -(logic.MAX_MESSAGE_ID + 1),
        10 ** 64, -(10 ** 64), 10 ** 65, '123', '-930645990', '+123', None, 1.5,
    ):
        assert plugin.message_id_from_response({'message_id': bad}) is None, bad
    assert plugin.message_id_from_response(None) is None
    assert plugin.message_id_from_response([]) is None


# ---------------------------------------------------------------------------
# B1：超过 200 页拦截、201 边界、200 页可完成、已有记录 >200 拒绝
# ---------------------------------------------------------------------------

def test_too_many_pages_skips_without_sends_or_state_pollution(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    monkeypatch.setattr(logic, 'render_pages', lambda report, max_chars=1200: ['p'] * 201)
    delays, sleep = collect_sleeps()
    ack_calls = []
    pending_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            pending_calls.append(1)
            return pending_payload([report] if len(pending_calls) == 1 else [])
        ack_calls.append(ack_info(argv))
        return ack_ok(*ack_info(argv))

    runner = RunnerRecorder(handler)
    result = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [300.0]
    assert bot.calls == []
    assert ack_calls == []
    assert not config.state_path.exists()
    assert result['reports'] == {}
    assert 'error=too_many_pages' in recorder.text
    assert 'pages=201' in recorder.text and 'limit=200' in recorder.text


def test_too_many_pages_skips_and_continues_later_dates(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    too_big = make_report(report_id='2027-01-01', items=[item(0)])
    normal = make_report(report_id='2027-01-02', items=[item(1, report_id='2027-01-02')])
    bot = FakeBot(responses=[{'message_id': 812}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})

    def fake_render(report, max_chars=1200):
        return ['p'] * 201 if report['report_id'] == '2027-01-01' else ['normal-page']

    monkeypatch.setattr(logic, 'render_pages', fake_render)
    acks = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([too_big, normal])
        report_id, ids = ack_info(argv)
        acks.append((report_id, ids))
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    state = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert len(bot.calls) == 1
    assert bot.calls[0][1]['message'][-1]['data']['text'] == 'normal-page'
    assert acks == [('2027-01-02', [812])]
    assert set(state['reports']) == {'2027-01-02'}
    assert 'error=too_many_pages' in recorder.text


def test_200_pages_boundary_completes_and_acks(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    pages = [f'page-{index}' for index in range(200)]
    monkeypatch.setattr(logic, 'render_pages', lambda report, max_chars=1200: list(pages))
    expected_ids = [
        (600 + index) if index % 2 == 0 else -(600 + index)
        for index in range(200)
    ]
    bot = FakeBot(responses=[
        {'message_id': value} for value in expected_ids
    ])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    acks = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        acks.append((report_id, ids))
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    state = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert len(bot.calls) == 200
    assert bot.calls[0][1]['message'][0]['type'] == 'at'
    assert bot.calls[1][1]['message'] == [
        {'type': 'text', 'data': {'text': 'page-1'}},
    ]
    assert len(acks) == 1 and acks[0][0] == '2027-01-01'
    assert acks[0][1] == expected_ids
    record = state['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['message_ids'] == expected_ids
    saved = read_state(config)
    assert saved['reports']['2027-01-01']['message_ids'] == expected_ids


def test_existing_local_record_over_200_message_ids_is_rejected(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    old_ids = list(range(1, 202))
    plugin.save_state(config.state_path, {
        'schema_version': 1,
        'reports': {
            '2027-01-01': {
                'status': 'sent_unacked',
                'total_pages': 201,
                'message_ids': old_ids,
                'updated_at': '2027-01-10T00:00:00Z',
                'acked_at': None,
            },
        },
    })
    before = config.state_path.read_text(encoding='utf-8')
    report = make_report(items=[item(0)])
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    ack_calls = []
    runner = RunnerRecorder(lambda argv, n: (
        pending_payload([report]) if argv[3] == 'report-pending'
        else (ack_calls.append(ack_info(argv)) or ack_ok(*ack_info(argv)))
    ))
    asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert bot.calls == []
    assert ack_calls == []
    assert config.state_path.read_text(encoding='utf-8') == before
    assert 'error=too_many_message_ids' in recorder.text
    assert 'message_ids_count=201' in recorder.text


# ---------------------------------------------------------------------------
# H1：非法 UTF-8 状态文件降级并保持轮询；后台任务异常自恢复
# ---------------------------------------------------------------------------

def test_invalid_utf8_state_file_degrades_and_worker_continues(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    config.state_path.parent.mkdir(parents=True, exist_ok=True)
    config.state_path.write_bytes(b'\xff\xfe{"schema_version": 1')
    assert plugin.load_state(config.state_path) == logic.new_state()
    assert '状态文件读取失败' in recorder.text
    assert 'UnicodeDecodeError' in recorder.text

    report = make_report(items=[item(0)])
    bot = FakeBot(responses=[{'message_id': 901}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        return ack_ok(report_id, ids)

    delays, sleep = collect_sleeps()
    state = asyncio.run(plugin.run_worker(
        config, runner_call=RunnerRecorder(handler), sleep=sleep, max_cycles=1,
        now_fn=lambda: T0,
    ))
    assert delays == []
    assert state['reports']['2027-01-01']['status'] == 'acked'
    assert read_state(config)['reports']['2027-01-01']['message_ids'] == [901]


def test_run_task_restarts_after_unexpected_exception(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    attempts = []
    sleeps = []

    async def flaky_run_worker(_config):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError('secret-background-error')
        return None

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(plugin, 'run_worker', flaky_run_worker)
    monkeypatch.setattr(plugin.asyncio, 'sleep', fake_sleep)
    asyncio.run(plugin._run_task(config))
    assert len(attempts) == 2
    assert sleeps == [60]
    assert '准备重启' in recorder.text
    assert 'secret-background-error' not in recorder.text
    assert '[crowdsec_report]' in recorder.text


# ---------------------------------------------------------------------------
# L5：非法状态路径配置安全不启动
# ---------------------------------------------------------------------------

def test_invalid_state_path_config_safe_no_start(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    values = {
        'CROWDSEC_REPORT_ENABLED': 'true',
        'CROWDSEC_REPORT_GROUP_ID': '123456789',
        'CROWDSEC_REPORT_STATE_FILE': '~this-user-should-not-exist-ybb-9f3/state.json',
    }
    config = plugin.load_config(values.get)
    assert config.config_error == 'CROWDSEC_REPORT_STATE_FILE 路径无效'
    assert config.ready is False
    assert 'STATE_FILE' in config.not_ready_reason()
    result = asyncio.run(plugin.run_worker(
        config, runner_call=RunnerRecorder(lambda argv, n: pending_payload([])),
        max_cycles=1, sleep=no_sleep,
    ))
    assert result is None
    assert '[crowdsec_report]' in recorder.text
    assert '未启动' in recorder.text

    async def scenario():
        monkeypatch.setattr(plugin, '_task', None)
        monkeypatch.setattr(plugin, 'load_config', lambda: config)
        await plugin.start()
        assert plugin._task is None

    asyncio.run(scenario())


def test_plugin_rejects_nonprintable_scenario_before_sending(tmp_path, monkeypatch):
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path)
    report = make_report(items=[dict(item(0), scenario='bad\u00a0scenario')])
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    delays, sleep = collect_sleeps()
    pending_calls = []

    def handler(argv, _n):
        pending_calls.append(1)
        return pending_payload([report] if len(pending_calls) == 1 else [])

    asyncio.run(plugin.run_worker(
        config, runner_call=RunnerRecorder(handler), sleep=sleep, max_cycles=2,
        now_fn=lambda: T0,
    ))
    assert delays == [60]
    assert bot.calls == []
    assert not config.state_path.exists()
    assert 'error=invalid_report' in recorder.text


def test_negative_message_id_responses_recorded_and_acked_in_order(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    pages = ['page-one', 'page-two']
    monkeypatch.setattr(logic, 'render_pages', lambda report, max_chars=1200: list(pages))
    bot = FakeBot(responses=[
        {'message_id': 282238862},
        {'message_id': -930645990},
    ])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    acks = []
    snapshots = []

    def hook(call_number, action, params):
        snapshots.append(read_state(config)['reports']['2027-01-01']['message_ids'])

    bot.hook = hook

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            return pending_payload([report])
        report_id, ids = ack_info(argv)
        acks.append((report_id, ids, argv[5]))
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    state = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=no_sleep, max_cycles=1, now_fn=lambda: T0,
    ))
    assert len(bot.calls) == 2  # 负 id 不被当作失败重试
    assert snapshots == [[], [282238862]]
    assert acks == [(
        '2027-01-01', [282238862, -930645990], '282238862,-930645990',
    )]
    record = state['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['message_ids'] == [282238862, -930645990]
    saved = read_state(config)['reports']['2027-01-01']
    assert saved['message_ids'] == [282238862, -930645990]


def test_negative_message_id_resume_without_resending_and_ack(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    report = make_report(items=[item(0)])
    pages = ['page-one', 'page-two']
    monkeypatch.setattr(logic, 'render_pages', lambda report, max_chars=1200: list(pages))
    plugin.save_state(config.state_path, {
        'schema_version': 1,
        'reports': {
            '2027-01-01': {
                'status': 'sending',
                'total_pages': 2,
                'message_ids': [-930645990],
                'updated_at': '2027-01-10T00:00:00Z',
                'acked_at': None,
            },
        },
    })
    bot = FakeBot(responses=[{'message_id': -1906043843}])
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    ack_calls = []
    pending_calls = []

    def handler(argv, _n):
        if argv[3] == 'report-pending':
            pending_calls.append(1)
            return pending_payload([report] if len(pending_calls) == 1 else [])
        report_id, ids = ack_info(argv)
        ack_calls.append((report_id, ids, argv[5]))
        return ack_ok(report_id, ids)

    runner = RunnerRecorder(handler)
    delays, sleep = collect_sleeps()
    state = asyncio.run(plugin.run_worker(
        config, runner_call=runner, sleep=sleep, max_cycles=2, now_fn=lambda: T0,
    ))
    assert delays == [300.0]
    assert len(bot.calls) == 1  # 只续发第 2 页，不重发已记录的第 1 页
    parts = bot.calls[0][1]['message']
    assert parts == [{'type': 'text', 'data': {'text': 'page-two'}}]
    assert ack_calls == [(
        '2027-01-01', [-930645990, -1906043843],
        '-930645990,-1906043843',
    )]
    record = state['reports']['2027-01-01']
    assert record['status'] == 'acked'
    assert record['message_ids'] == [-930645990, -1906043843]


# ---------------------------------------------------------------------------
# 插件目录
# ---------------------------------------------------------------------------

def test_plugin_control_lists_crowdsec_report_as_optional(tmp_path):
    entry = next(item for item in plugin_control.PLUGINS if item['id'] == 'crowdsec_report')
    assert entry['module'] == 'plugins.crowdsec_report'
    assert entry['label'] == 'CrowdSec 每日封禁日报'
    assert entry['description']
    assert entry.get('guide') is False
    assert not entry.get('core')
    assert plugin_control.is_enabled('plugins.crowdsec_report', {'crowdsec_report'}) is False
    assert plugin_control.is_enabled('plugins.crowdsec_report', set()) is True
    saved = plugin_control.save(['crowdsec_report'], path=tmp_path / 'plugins.json')
    assert 'crowdsec_report' in saved['disabled']
