"""Grafana 告警插件接线层：配置、轮询、发送、状态文件与禁用降级。"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from tests._bootstrap import ensure_nonebot
except ImportError:
    from _bootstrap import ensure_nonebot

ensure_nonebot()

import grafana_alert_logic as logic  # noqa: E402
import plugin_control  # noqa: E402
import private_env  # noqa: E402
from plugins import grafana_alert as plugin  # noqa: E402


T0 = 1_800_000_000.0


def raw_alert(fingerprint='fp-1', name='HighCPU', severity='critical'):
    return {
        'fingerprint': fingerprint,
        'labels': {
            'alertname': name,
            'severity': severity,
            'instance': 'host1:9100',
        },
        'annotations': {'summary': 'CPU 使用率过高', 'description': 'CPU 使用率 95%'},
        'startsAt': '2026-12-28T12:00:00Z',
        'endsAt': '0001-01-01T00:00:00Z',
        'status': {'state': 'active'},
        'generatorURL': 'https://grafana.example/alert/1',
    }


def make_config(tmp_path, **overrides):
    values = {
        'enabled': True,
        'url': 'https://grafana.example:3000',
        'token': 'glsa_test_secret',
        'ca_file': '',
        'group_id': '123456789',
        'at_qqs': '10000001,10000002',
        'poll_seconds': 0.01,
        'repeat_seconds': 14400.0,
        'state_file': tmp_path / 'state.json',
    }
    values.update(overrides)
    return plugin.Config(**values)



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


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class FakeClient:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.urls = []

    async def get(self, url):
        self.urls.append(url)
        payload = self.payloads.pop(0) if len(self.payloads) > 1 else self.payloads[0]
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, FakeResponse):
            return payload
        return FakeResponse(payload)


class FakeBot:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    async def call_api(self, action, **params):
        self.calls.append((action, params))
        if self.fail is not None:
            raise self.fail
        return {'message_id': 1}


def sequence(items):
    iterator = iter(items)

    async def fetch():
        item = next(iterator)
        if isinstance(item, Exception):
            raise item
        return item

    return fetch


async def no_sleep(_seconds):
    return None


def notifications_log():
    delivered = []

    async def deliver(notification):
        delivered.append(notification)
        return True

    return delivered, deliver


# ---------------------------------------------------------------------------
# 配置与 URL
# ---------------------------------------------------------------------------

def test_load_config_defaults_and_indexes():
    config = plugin.load_config(lambda key: None)
    assert config.enabled is False
    assert config.url == ''
    assert config.token == ''
    assert config.ca_file == ''
    assert config.group_id == ''
    assert config.at_qqs == ''
    assert config.poll_seconds == 30.0
    assert config.repeat_seconds == 14400.0
    assert config.state_file == plugin.DEFAULT_STATE_FILE
    assert config.ready is False
    assert '未启用' in config.not_ready_reason()


def test_load_config_reads_values_and_preserves_explicit_empty_at_qqs(tmp_path):
    values = {
        'GRAFANA_ALERT_ENABLED': 'true',
        'GRAFANA_ALERT_URL': 'https://grafana.internal:3000/grafana',
        'GRAFANA_ALERT_TOKEN': 'glsa_secret',
        'GRAFANA_ALERT_CA_FILE': str(tmp_path / 'ca.pem'),
        'GRAFANA_ALERT_GROUP_ID': '22223333',
        'GRAFANA_ALERT_AT_QQS': '',
        'GRAFANA_ALERT_POLL_SECONDS': '15',
        'GRAFANA_ALERT_REPEAT_SECONDS': '600',
        'GRAFANA_ALERT_STATE_FILE': str(tmp_path / 'custom-state.json'),
    }
    config = plugin.load_config(values.get)
    assert config.enabled is True
    assert config.url == 'https://grafana.internal:3000/grafana'
    assert config.token == 'glsa_secret'
    assert config.ca_file == str(tmp_path / 'ca.pem')
    assert config.group_id == '22223333'
    assert config.at_qqs == ''
    assert config.poll_seconds == 15.0
    assert config.repeat_seconds == 600.0
    assert config.state_file == tmp_path / 'custom-state.json'
    assert config.ready is True
    assert config.not_ready_reason() == ''


def test_load_config_relative_state_file_and_invalid_numbers(tmp_path):
    config = plugin.load_config({
        'GRAFANA_ALERT_STATE_FILE': 'nonebot/data/test-state.json',
        'GRAFANA_ALERT_POLL_SECONDS': 'not-a-number',
        'GRAFANA_ALERT_REPEAT_SECONDS': '-5',
        'GRAFANA_ALERT_ENABLED': '0',
    }.get)
    assert config.state_file == plugin.REPO_ROOT / 'nonebot' / 'data' / 'test-state.json'
    assert config.poll_seconds == 30.0
    assert config.repeat_seconds == 14400.0
    assert config.enabled is False


@pytest.mark.parametrize('overrides, needle', [
    ({'enabled': False}, '未启用'),
    ({'token': ''}, 'TOKEN'),
    ({'token': 'line1\nline2'}, 'TOKEN'),
    ({'group_id': ''}, 'GROUP_ID'),
    ({'group_id': 'not-digits'}, 'GROUP_ID'),
    ({'url': 'file:///etc/passwd'}, 'http'),
    ({'url': 'https://user:pass@grafana.example'}, '账号'),
    ({'url': 'http://grafana.example:3000'}, 'https'),
])
def test_not_ready_reasons_are_safe_noops(tmp_path, overrides, needle):
    config = make_config(tmp_path, **overrides)
    assert needle in config.not_ready_reason()
    called = []

    async def fetch():
        called.append(True)
        return []

    async def deliver(note):
        called.append(note)
        return True

    result = asyncio.run(plugin.run_worker(config, fetch=fetch, deliver=deliver, sleep=no_sleep, max_cycles=1))
    assert result is None
    assert called == []


def test_loopback_http_is_allowed_for_local_grafana(tmp_path):
    config = make_config(tmp_path, url='http://127.0.0.1:3000')
    assert config.ready is True
    assert config.not_ready_reason() == ''
    assert plugin.client_options(config)['verify'] is True


def test_enabled_config_requires_url_and_group(tmp_path):
    no_url = plugin.load_config(lambda key: {
        'GRAFANA_ALERT_ENABLED': 'true',
        'GRAFANA_ALERT_TOKEN': 'glsa_test',
        'GRAFANA_ALERT_GROUP_ID': '123456789',
    }.get(key))
    assert not no_url.ready
    assert 'URL' in no_url.not_ready_reason()

    no_group = plugin.load_config(lambda key: {
        'GRAFANA_ALERT_ENABLED': 'true',
        'GRAFANA_ALERT_TOKEN': 'glsa_test',
        'GRAFANA_ALERT_URL': 'https://grafana.example:3000',
    }.get(key))
    assert not no_group.ready
    assert 'GROUP_ID' in no_group.not_ready_reason()

    empty_group = plugin.load_config(lambda key: {
        'GRAFANA_ALERT_ENABLED': 'true',
        'GRAFANA_ALERT_TOKEN': 'glsa_test',
        'GRAFANA_ALERT_URL': 'https://grafana.example:3000',
        'GRAFANA_ALERT_GROUP_ID': '',
    }.get(key))
    assert not empty_group.ready
    assert 'GROUP_ID' in empty_group.not_ready_reason()


def test_interval_parsing_rejects_non_finite_and_clamps_below_minimum():
    nan = float('nan')
    inf = float('inf')
    for raw, expected in (
        ('nan', 30.0), ('inf', 30.0), ('-inf', 30.0), ('abc', 30.0),
        ('0', 30.0), ('-1', 30.0), ('0.5', 1.0), ('2', 2.0),
    ):
        config = plugin.load_config(lambda key, raw=raw: {
            'GRAFANA_ALERT_POLL_SECONDS': raw,
        }.get(key))
        assert config.poll_seconds == expected
    for raw, expected in (
        ('nan', 14400.0), ('inf', 14400.0), ('abc', 14400.0),
        ('0', 14400.0), ('-1', 14400.0), ('0.5', 1.0), ('60', 60.0),
    ):
        config = plugin.load_config(lambda key, raw=raw: {
            'GRAFANA_ALERT_REPEAT_SECONDS': raw,
        }.get(key))
        assert config.repeat_seconds == expected
    direct = plugin.Config(enabled=True, poll_seconds=nan, repeat_seconds=inf)
    assert direct.poll_seconds == 30.0
    assert direct.repeat_seconds == 14400.0


def test_alerts_url_variants():
    assert plugin.alerts_url('https://grafana.example:3000') == (
        'https://grafana.example:3000/api/alertmanager/grafana/api/v2/alerts'
        '?active=true&silenced=false&inhibited=false'
    )
    assert plugin.alerts_url('https://host/grafana/') == (
        'https://host/grafana/api/alertmanager/grafana/api/v2/alerts'
        '?active=true&silenced=false&inhibited=false'
    )
    assert plugin.alerts_url('https://host/api/alertmanager/grafana/api/v2/alerts') == (
        'https://host/api/alertmanager/grafana/api/v2/alerts'
        '?active=true&silenced=false&inhibited=false'
    )
    ui = plugin.alerts_url('https://host/grafana/d/abc?orgId=1')
    assert ui.startswith('https://host/grafana/api/alertmanager/grafana/api/v2/alerts?')
    assert 'orgId=1' in ui and 'active=true' in ui and 'silenced=false' in ui and 'inhibited=false' in ui
    assert plugin.alerts_url('http://127.0.0.1:3000').startswith(
        'http://127.0.0.1:3000/api/alertmanager/grafana/api/v2/alerts?'
    )
    assert plugin.alerts_url('http://localhost:3000').startswith('http://localhost:3000/')
    assert plugin.alerts_url('http://[::1]:3000').startswith('http://[::1]:3000/')
    for bad in ('', 'ftp://host', 'https://', 'https://u:p@host', 'http://grafana.example:3000'):
        with pytest.raises(ValueError):
            plugin.alerts_url(bad)


def test_client_options_send_bearer_and_keep_verification(tmp_path):
    pem = tmp_path / 'ca.pem'
    pem.write_text('-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n', encoding='utf-8')
    config = make_config(tmp_path, ca_file=str(pem))
    options = plugin.client_options(config)
    assert options['headers']['Authorization'] == 'Bearer glsa_test_secret'
    assert options['headers']['Accept'] == 'application/json'
    assert options['verify'] == str(pem)
    assert options['follow_redirects'] is False
    assert options['trust_env'] is False

    assert plugin.client_options(make_config(tmp_path))['verify'] is True
    missing = plugin.client_options(make_config(tmp_path, ca_file=str(tmp_path / 'missing.pem')))
    assert missing['verify'] is True


def test_private_env_optional_keeps_explicit_empty(tmp_path, monkeypatch):
    key = 'GRAFANA_ALERT_TEST_OPTIONAL'
    monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(private_env, 'ENV_CANDIDATES', (tmp_path / 'bot.env',))
    assert private_env.get_private_optional(key) is None

    env_file = tmp_path / 'bot.env'
    env_file.write_text(f'{key}=\n', encoding='utf-8')
    assert private_env.get_private_optional(key) == ''
    assert private_env.get_private(key, 'fallback') == 'fallback'

    env_file.write_text(f"{key}='abc'\n", encoding='utf-8')
    assert private_env.get_private_optional(key) == 'abc'

    monkeypatch.setenv(key, '')
    assert private_env.get_private_optional(key) == ''
    assert private_env.get_private(key, 'fallback') == 'abc'


# ---------------------------------------------------------------------------
# 消息发送
# ---------------------------------------------------------------------------

def test_send_notification_uses_configured_group_and_at_segments(tmp_path, monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    alert = logic.parse_alerts([raw_alert()])[0]
    state, notifications = logic.process_poll(logic.new_state(), [alert], T0)
    config = make_config(tmp_path)

    ok = asyncio.run(plugin.send_notification(config, notifications[0]))
    assert ok is True
    assert len(bot.calls) == 1
    action, params = bot.calls[0]
    assert action == 'send_group_msg'
    assert params['group_id'] == 123456789
    message = params['message']
    assert message[0].type == 'at' and message[0].data['qq'] == '10000001'
    assert any(segment.type == 'at' and segment.data['qq'] == '10000002' for segment in message)
    rendered = ''.join(
        segment.data.get('text', '') for segment in message if segment.type == 'text'
    )
    assert '[firing]' in rendered and 'HighCPU' in rendered
    assert 'glsa_test_secret' not in str(message)


def test_send_notification_without_bot_fails_without_raising(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, 'get_bots', lambda: {})
    alert = logic.parse_alerts([raw_alert()])[0]
    _, notifications = logic.process_poll(logic.new_state(), [alert], T0)
    assert asyncio.run(plugin.send_notification(make_config(tmp_path), notifications[0])) is False


def test_send_failure_log_redacts_token(tmp_path, monkeypatch):
    secret = 'glsa_super_secret_token'
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    bot = FakeBot(fail=RuntimeError(f'boom {secret}'))
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    alert = logic.parse_alerts([raw_alert()])[0]
    _, notifications = logic.process_poll(logic.new_state(), [alert], T0)
    config = make_config(tmp_path, token=secret)

    ok = asyncio.run(plugin.send_notification(config, notifications[0]))
    assert ok is False
    assert secret not in recorder.text
    assert '[grafana_alert]' in recorder.text


# ---------------------------------------------------------------------------
# 轮询、失败重试与状态持久化
# ---------------------------------------------------------------------------

def test_fetch_failure_does_not_resolve_alert(tmp_path):
    config = make_config(tmp_path)
    delivered, deliver = notifications_log()
    fetch = sequence([[raw_alert()], RuntimeError('network down'), []])
    state = asyncio.run(plugin.run_worker(
        config, fetch=fetch, deliver=deliver, sleep=no_sleep, max_cycles=3,
    ))
    assert [note['kind'] for note in delivered] == ['firing']
    assert state['alerts']['fp-1']['status'] == 'firing'
    assert state['alerts']['fp-1']['missing_polls'] == 1
    assert state['pending'] == []
    saved = json.loads(config.state_path.read_text(encoding='utf-8'))
    assert saved['alerts']['fp-1']['status'] == 'firing'


def test_delivery_failure_persists_pending_and_next_run_retries(tmp_path):
    config = make_config(tmp_path)
    loser = []

    async def fail_deliver(notification):
        loser.append(notification)
        return False

    state = asyncio.run(plugin.run_worker(
        config, fetch=sequence([[raw_alert()]]), deliver=fail_deliver,
        sleep=no_sleep, max_cycles=1,
    ))
    assert state['alerts']['fp-1']['last_notified'] is None
    saved = json.loads(config.state_path.read_text(encoding='utf-8'))
    assert [item['kind'] for item in saved['pending']] == ['firing']

    delivered, deliver = notifications_log()
    state = asyncio.run(plugin.run_worker(
        config, fetch=sequence([[raw_alert()]]), deliver=deliver,
        sleep=no_sleep, max_cycles=1,
    ))
    assert [note['kind'] for note in delivered] == ['firing']
    assert state['pending'] == []
    assert state['alerts']['fp-1']['last_notified'] is not None
    saved = json.loads(config.state_path.read_text(encoding='utf-8'))
    assert saved['pending'] == []
    assert saved['alerts']['fp-1']['last_notified'] is not None


def test_delivery_exception_retries_without_leaking_token(tmp_path, monkeypatch):
    secret = 'glsa_hidden_token'
    recorder = RecordingLogger()
    monkeypatch.setattr(plugin, 'logger', recorder)
    config = make_config(tmp_path, token=secret)
    attempts = []

    async def deliver(notification):
        attempts.append(notification)
        if len(attempts) == 1:
            raise RuntimeError(f'failed with {secret}')
        return True

    state = asyncio.run(plugin.run_worker(
        config, fetch=sequence([[raw_alert()], [raw_alert()]]), deliver=deliver,
        sleep=no_sleep, max_cycles=2,
    ))
    assert len(attempts) == 2
    assert state['pending'] == []
    assert state['alerts']['fp-1']['last_notified'] is not None
    assert secret not in recorder.text
    assert '[grafana_alert]' in recorder.text


def test_restart_reads_state_and_does_not_duplicate_notification(tmp_path):
    config = make_config(tmp_path)
    delivered, deliver = notifications_log()
    asyncio.run(plugin.run_worker(
        config, fetch=sequence([[raw_alert()]]), deliver=deliver,
        sleep=no_sleep, max_cycles=1,
    ))
    assert len(delivered) == 1

    delivered_again, deliver_again = notifications_log()
    asyncio.run(plugin.run_worker(
        config, fetch=sequence([[raw_alert()]]), deliver=deliver_again,
        sleep=no_sleep, max_cycles=1,
    ))
    assert delivered_again == []


def test_default_client_passes_bearer_and_sends_group_message(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    bot = FakeBot()
    monkeypatch.setattr(plugin, 'get_bots', lambda: {'100': bot})
    captured = {}

    class CapturingClient(FakeClient):
        def __init__(self, **kwargs):
            captured.update(kwargs)
            super().__init__([[raw_alert()]])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(plugin.httpx, 'AsyncClient', CapturingClient)
    asyncio.run(plugin.run_worker(config, deliver=None, sleep=no_sleep, max_cycles=1))

    assert captured['headers']['Authorization'] == 'Bearer glsa_test_secret'
    assert captured['verify'] is True
    assert len(bot.calls) == 1
    assert bot.calls[0][0] == 'send_group_msg'
    assert bot.calls[0][1]['group_id'] == 123456789


def test_fetch_alerts_rejects_http_error_and_bad_json(tmp_path):
    config = make_config(tmp_path)
    client = FakeClient([FakeResponse([], status_code=503)])
    with pytest.raises(plugin.AlertFetchError):
        asyncio.run(plugin.fetch_alerts(config, client))

    bad_json = FakeClient([FakeResponse(ValueError('bad json'))])
    with pytest.raises(logic.AlertParseError):
        asyncio.run(plugin.fetch_alerts(config, bad_json))


# ---------------------------------------------------------------------------
# 状态文件
# ---------------------------------------------------------------------------

def test_save_state_is_atomic_0600_and_leaves_no_temp_files(tmp_path, monkeypatch):
    target = tmp_path / 'nested' / 'grafana_alert_state.json'
    alert = logic.parse_alerts([raw_alert()])[0]
    state, _ = logic.process_poll(logic.new_state(), [alert], T0)
    plugin.save_state(target, state)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text(encoding='utf-8'))['alerts']['fp-1']['status'] == 'firing'
    assert not [p for p in target.parent.iterdir() if p.name.startswith('.grafana-alert-state-')]

    original = target.read_text(encoding='utf-8')
    new_state = logic.new_state()
    new_state['alerts']['fp-2'] = {'status': 'firing', 'alert': {}, 'first_seen': 1.0,
                                   'last_notified': None, 'missing_polls': 0,
                                   'resolved_notified_at': None}

    def fail_replace(src, dst):
        raise OSError('replace failed')

    monkeypatch.setattr(plugin.os, 'replace', fail_replace)
    with pytest.raises(OSError):
        plugin.save_state(target, new_state)
    assert target.read_text(encoding='utf-8') == original
    assert not [p for p in target.parent.iterdir() if p.name.startswith('.grafana-alert-state-')]


def test_load_state_handles_missing_and_corrupt_files(tmp_path):
    missing = tmp_path / 'missing.json'
    assert plugin.load_state(missing) == logic.new_state()

    corrupt = tmp_path / 'corrupt.json'
    corrupt.write_text('{not json', encoding='utf-8')
    assert plugin.load_state(corrupt) == logic.new_state()

    valid = tmp_path / 'valid.json'
    valid.write_text(json.dumps({'alerts': {}, 'pending': []}), encoding='utf-8')
    assert plugin.load_state(valid) == logic.new_state()


# ---------------------------------------------------------------------------
# 生命周期与插件开关
# ---------------------------------------------------------------------------

def test_start_is_noop_when_disabled_and_stop_cancels_task(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(plugin, '_task', None)
        monkeypatch.setattr(plugin, 'load_config', lambda: plugin.Config(enabled=False))
        await plugin.start()
        assert plugin._task is None

        config = make_config(tmp_path)
        monkeypatch.setattr(plugin, 'load_config', lambda: config)

        async def fake_run(_config):
            await asyncio.sleep(3600)

        monkeypatch.setattr(plugin, '_run_task', fake_run)
        await plugin.start()
        assert plugin._task is not None and not plugin._task.done()
        await plugin.stop()
        assert plugin._task is None

    asyncio.run(scenario())


def test_plugin_control_lists_grafana_alert_as_optional(tmp_path):
    entry = next(item for item in plugin_control.PLUGINS if item['id'] == 'grafana_alert')
    assert entry['module'] == 'plugins.grafana_alert'
    assert not entry.get('core')
    assert entry['label']
    assert plugin_control.is_enabled('plugins.grafana_alert', {'grafana_alert'}) is False
    assert plugin_control.is_enabled('plugins.grafana_alert', set()) is True
    saved = plugin_control.save(['grafana_alert'], path=tmp_path / 'plugins.json')
    assert 'grafana_alert' in saved['disabled']

def test_private_env_get_private_falls_through_empty_high_priority(tmp_path, monkeypatch):
    key = 'QQBOT_TEST_FALLBACK'
    monkeypatch.delenv(key, raising=False)
    high = tmp_path / 'bot.env'
    low = tmp_path / '.env'
    high.write_text(f'{key}=\n', encoding='utf-8')
    low.write_text(f'{key}=from-low\n', encoding='utf-8')
    monkeypatch.setattr(private_env, 'ENV_CANDIDATES', (high, low))
    assert private_env.get_private(key, 'fallback') == 'from-low'
    assert private_env.get_private_optional(key) == ''

    # 进程环境显式空值同样只影响 optional；旧 get_private 继续回落到文件。
    monkeypatch.setenv(key, '')
    assert private_env.get_private(key, 'fallback') == 'from-low'
    assert private_env.get_private_optional(key) == ''

    # 高优先级有值时仍然优先。
    high.write_text(f'{key}=from-high\n', encoding='utf-8')
    monkeypatch.delenv(key, raising=False)
    assert private_env.get_private(key, 'fallback') == 'from-high'
    assert private_env.get_private_optional(key) == 'from-high'
