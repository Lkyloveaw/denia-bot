"""暖场选择与发送的离线测试：不启动 NoneBot 定时任务，也不碰真实数据库。"""
import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant.warmup import WARMUP_MESSAGE, in_quiet_hours, select_target  # noqa: E402


def _at(hour, minute=0, day=10):
    return time.mktime((2026, 12, day, hour, minute, 0, 0, 0, -1))


def _day(stamp):
    return time.strftime('%Y-%m-%d', time.localtime(stamp))


def _config(**overrides):
    config = {
        'enabled': True,
        'groups': ['10001'],
        'private': False,
        'quiet_start': '23:00',
        'quiet_end': '08:00',
        'daily_cap': 10,
        'probability': 1.0,
    }
    config.update(overrides)
    return config


class FixedRng:
    def __init__(self, value=0.0, pick=0):
        self.value = value
        self.pick = pick
        self.rolls = 0
        self.options = None

    def random(self):
        self.rolls += 1
        return self.value

    def choice(self, options):
        self.options = list(options)
        return self.options[self.pick]


def test_quiet_hours_normal_window_and_boundaries():
    config = _config(quiet_start='13:00', quiet_end='15:00')
    assert in_quiet_hours(config, now=_at(13, 0)) is True
    assert in_quiet_hours(config, now=_at(14, 30)) is True
    assert in_quiet_hours(config, now=_at(12, 59)) is False
    assert in_quiet_hours(config, now=_at(15, 0)) is False


def test_quiet_hours_window_wraps_midnight():
    config = _config(quiet_start='23:00', quiet_end='08:00')
    assert in_quiet_hours(config, now=_at(23, 30)) is True
    assert in_quiet_hours(config, now=_at(0, 0)) is True
    assert in_quiet_hours(config, now=_at(7, 59)) is True
    assert in_quiet_hours(config, now=_at(8, 0)) is False
    assert in_quiet_hours(config, now=_at(12, 0)) is False


def test_quiet_hours_equal_bounds_disable_the_window():
    config = _config(quiet_start='09:00', quiet_end='09:00')
    assert in_quiet_hours(config, now=_at(9, 0)) is False
    assert in_quiet_hours(config, now=_at(12, 0)) is False


@pytest.mark.parametrize('config', [
    None,
    {},
    {'quiet_start': '23:00'},
    {'quiet_start': 'bad', 'quiet_end': '08:00'},
    {'quiet_start': '23:00', 'quiet_end': '25:00'},
    {'quiet_start': '8:00', 'quiet_end': '10:00'},
])
def test_quiet_hours_invalid_config_fails_safe(config):
    assert in_quiet_hours(config, now=_at(9, 0)) is False


def test_select_target_requires_enabled_and_positive_probability():
    assert select_target(_config(enabled=False), [], set(), FixedRng()) is None
    assert select_target(_config(probability=0), [], set(), FixedRng()) is None
    assert select_target(_config(probability='0.5'), [], set(), FixedRng()) is None
    assert select_target(_config(probability=None), [], set(), FixedRng()) is None


def test_select_target_rolls_once_and_respects_probability():
    rng = FixedRng(value=0.9)
    assert select_target(_config(probability=0.5), [], set(), rng) is None
    assert rng.rolls == 1
    assert rng.options is None

    rng = FixedRng(value=0.0)
    assert select_target(_config(probability=0.5), [], set(), rng) == ('group', '10001')
    assert rng.rolls == 1


def test_select_target_excludes_attempted_targets():
    rng = FixedRng()
    config = _config(groups=['20002', '10001'])
    assert select_target(config, [], {('group', '10001')}, rng) == ('group', '20002')
    assert rng.options == [('group', '20002')]
    assert select_target(
        config, [], {('group', '10001'), ('group', '20002')}, FixedRng()
    ) is None


def test_select_target_private_uses_sorted_unique_numeric_owners():
    rng = FixedRng()
    config = _config(groups=[], private=True)
    assert select_target(config, ['2', '1', '2', 'abc', '', '12a'], set(), rng) == (
        'private', '1',
    )
    assert rng.options == [('private', '1'), ('private', '2')]
    assert select_target(config, ['abc'], set(), FixedRng()) is None
    assert select_target(_config(groups=['10001'], private=False), ['1'], set(), FixedRng()) == (
        'group', '10001',
    )


@pytest.fixture(scope='module')
def plugin():
    try:
        from tests._bootstrap import ensure_nonebot
    except ImportError:
        from _bootstrap import ensure_nonebot

    ensure_nonebot()
    import plugins.assistant_warmup as module

    return module


class FakeStore:
    def __init__(self, path, config=None):
        self.path = path
        self.config = _config() if config is None else config
        self.records = []
        self.warmup_calls = 0

    def warmup(self):
        self.warmup_calls += 1
        return dict(self.config)

    def warmup_sent_today(self, day):
        return sum(1 for record in self.records if record['day'] == day and record['ok'])

    def warmup_attempted_targets(self, day):
        return {
            (record['kind'], record['target'])
            for record in self.records
            if record['day'] == day
        }

    def record_warmup_send(self, *, day, target, kind, ok, error=''):
        self.records.append({
            'day': day, 'target': target, 'kind': kind, 'ok': ok, 'error': error,
        })


class FakeBot:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    async def _send(self, kind, ident, message):
        self.calls.append((kind, ident, message))
        if self.fail:
            raise RuntimeError('发送失败')
        return {'message_id': len(self.calls)}

    async def send_group_msg(self, *, group_id, message):
        return await self._send('group', group_id, message)

    async def send_private_msg(self, *, user_id, message):
        return await self._send('private', user_id, message)


def _fake_store(tmp_path, config=None):
    path = tmp_path / 'assistant.sqlite3'
    path.touch()
    return FakeStore(path, config)


def test_run_attempt_sends_group_and_records_success(plugin, tmp_path):
    store = _fake_store(tmp_path)
    bot = FakeBot()
    now = _at(12, 0)
    result = asyncio.run(plugin.run_attempt(
        store=store, now=now, rng=FixedRng(), bot=bot, owners=['10001'],
    ))
    assert result == {'status': 'sent', 'kind': 'group', 'target': '10001'}
    assert bot.calls == [('group', 10001, WARMUP_MESSAGE)]
    assert store.records == [{
        'day': _day(now), 'target': '10001', 'kind': 'group', 'ok': True, 'error': '',
    }]


def test_run_attempt_sends_private_to_sorted_numeric_superuser(plugin, tmp_path):
    store = _fake_store(tmp_path, _config(groups=[], private=True))
    bot = FakeBot()
    result = asyncio.run(plugin.run_attempt(
        store=store, now=_at(12, 0), rng=FixedRng(), bot=bot, owners=['abc', '10001'],
    ))
    assert result == {'status': 'sent', 'kind': 'private', 'target': '10001'}
    assert bot.calls == [('private', 10001, WARMUP_MESSAGE)]


def test_run_attempt_failure_is_recorded_and_not_retried_today(plugin, tmp_path):
    store = _fake_store(tmp_path, _config(groups=['10001', '20002']))
    now = _at(12, 0)
    failed = asyncio.run(plugin.run_attempt(
        store=store, now=now, rng=FixedRng(), bot=FakeBot(fail=True), owners=[],
    ))
    assert failed['status'] == 'failed'
    assert failed['kind'] == 'group'
    assert failed['target'] == '10001'
    assert '发送失败' in failed['error']
    assert store.records[-1]['ok'] is False
    assert store.warmup_sent_today(_day(now)) == 0

    bot = FakeBot()
    sent = asyncio.run(plugin.run_attempt(
        store=store, now=now, rng=FixedRng(), bot=bot, owners=[],
    ))
    assert sent == {'status': 'sent', 'kind': 'group', 'target': '20002'}
    assert bot.calls == [('group', 20002, WARMUP_MESSAGE)]


def test_run_attempt_skips_without_connected_bot(plugin, tmp_path, monkeypatch):
    store = _fake_store(tmp_path)
    monkeypatch.setattr(plugin, 'get_bots', lambda: {})
    result = asyncio.run(plugin.run_attempt(
        store=store, now=_at(12, 0), rng=FixedRng(), bot=None, owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'no_bot'}
    assert store.records == []


def test_run_attempt_skips_at_daily_cap(plugin, tmp_path):
    now = _at(12, 0)
    store = _fake_store(tmp_path, _config(daily_cap=1))
    store.records.append({
        'day': _day(now), 'target': '10001', 'kind': 'group', 'ok': True, 'error': '',
    })
    bot = FakeBot()
    result = asyncio.run(plugin.run_attempt(
        store=store, now=now, rng=FixedRng(), bot=bot, owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'cap'}
    assert bot.calls == []


def test_run_attempt_skips_during_quiet_hours(plugin, tmp_path):
    store = _fake_store(tmp_path)
    bot = FakeBot()
    result = asyncio.run(plugin.run_attempt(
        store=store, now=_at(23, 30), rng=FixedRng(), bot=bot, owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'quiet'}
    assert bot.calls == []
    assert store.records == []


def test_run_attempt_skips_when_disabled(plugin, tmp_path):
    store = _fake_store(tmp_path, _config(enabled=False))
    bot = FakeBot()
    result = asyncio.run(plugin.run_attempt(
        store=store, now=_at(12, 0), rng=FixedRng(), bot=bot, owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'disabled'}
    assert bot.calls == []
    assert store.records == []


def test_run_attempt_skips_when_all_targets_were_attempted(plugin, tmp_path):
    now = _at(12, 0)
    store = _fake_store(tmp_path)
    store.records.append({
        'day': _day(now), 'target': '10001', 'kind': 'group', 'ok': False, 'error': 'x',
    })
    bot = FakeBot()
    result = asyncio.run(plugin.run_attempt(
        store=store, now=now, rng=FixedRng(), bot=bot, owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'no_target'}
    assert bot.calls == []


def test_run_attempt_does_not_create_a_missing_store(plugin, tmp_path):
    path = tmp_path / 'missing.sqlite3'
    store = FakeStore(path)
    result = asyncio.run(plugin.run_attempt(
        store=store, now=_at(12, 0), rng=FixedRng(), owners=[],
    ))
    assert result == {'status': 'skipped', 'reason': 'no_store'}
    assert not path.exists()
    assert store.warmup_calls == 0
