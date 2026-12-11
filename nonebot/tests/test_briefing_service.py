"""Briefing service and bot scheduler: settings, baselines, dedupe, fallback."""
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import briefing_service
import subscription_service
import summary_service

BEIJING = timezone(timedelta(hours=8))


def at(day=11, hour=8, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING).timestamp()


def item(ident, kind='weather', **overrides):
    value = {
        'id': ident,
        'kind': kind,
        'scope': 'group:12345',
        'enabled': True,
        'next_due': None,
        'last_delivery': None,
        'failure': None,
        'title': ident,
        'source_url': None,
    }
    value.update(overrides)
    return value


def summary_value(**overrides):
    value = {
        'generated_at': '2026-12-11T00:00:00+00:00',
        'model': 'test-model',
        'bullets': ['要点一', '要点二', '要点三'],
        'paragraph': '一段总结。',
        'fallback': False,
        'error': None,
        'sources': [],
        'items': [],
        'new_ids': [],
        'baseline': False,
        'baseline_at': None,
        'cached': False,
        'warning': None,
        'errors': [],
    }
    value.update(overrides)
    return value


@pytest.fixture
def storage(tmp_path):
    return tmp_path / 'data'


@pytest.fixture
def state(monkeypatch):
    store = {
        'snapshot': {
            'items': [item('weather:1')],
            'errors': [],
            'generated_at': '2026-12-11T00:00:00+00:00',
        },
        'summary': summary_value(),
        'calls': [],
    }

    def snapshot(*, data_dir=None, now=None):
        store['calls'].append(('snapshot', data_dir, now))
        return store['snapshot']

    async def summarize(*, refresh=False, data_dir=None, now=None, timeout=None):
        store['calls'].append(('summary', refresh, data_dir, now))
        value = store['summary']
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(subscription_service, 'snapshot', snapshot)
    monkeypatch.setattr(summary_service, 'summarize', summarize)
    return store


@pytest.fixture(scope='module')
def plugin():
    try:
        from tests._bootstrap import ensure_nonebot
    except ImportError:
        from _bootstrap import ensure_nonebot

    ensure_nonebot()
    import plugins.briefing as module

    return module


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


def enable(storage, **overrides):
    settings = {
        'enabled': True,
        'morning_time': '08:00',
        'evening_time': '20:00',
        'weekly_day': 7,
        'weekly_time': '20:30',
        'quiet_start': '23:00',
        'quiet_end': '08:00',
        'targets': [{'kind': 'group', 'id': '12345'}],
    }
    settings.update(overrides)
    return briefing_service.save_settings(settings, data_dir=storage)


# ---------------------------------------------------------------------------
# settings


def test_defaults_are_normalized(storage):
    settings = briefing_service.read_settings(storage)
    assert settings['enabled'] is False
    assert settings['targets'] == []
    assert settings['include_kinds'] == list(subscription_service.KINDS)
    assert briefing_service.validate_settings(settings) == settings


def test_settings_roundtrip_is_atomic(storage):
    saved = briefing_service.save_settings({
        'enabled': True,
        'morning_time': '7:05',
        'targets': [{'kind': 'group', 'id': '12345'}],
        'include_kinds': ['bilibili', 'weather'],
    }, data_dir=storage)
    assert saved['morning_time'] == '07:05'
    assert saved['include_kinds'] == ['weather', 'bilibili']
    raw = json.loads(
        briefing_service.settings_path(storage).read_text(encoding='utf-8')
    )
    assert raw == saved
    assert not list(storage.glob('*.tmp'))
    assert briefing_service.read_settings(storage) == saved


@pytest.mark.parametrize('patch,message', [
    ({'morning_time': '24:00'}, 'HH:MM'),
    ({'quiet_start': 'abc'}, 'HH:MM'),
    ({'weekly_day': 0}, '1–7'),
    ({'weekly_day': True}, '1–7'),
    ({'targets': [{'kind': 'channel', 'id': '1'}]}, 'group'),
    ({'targets': [{'kind': 'group', 'id': '0'}]}, '正十进制'),
    ({'targets': [{'kind': 'group', 'id': '12345'},
                  {'kind': 'group', 'id': '12345'}]}, '重复'),
    ({'include_kinds': []}, '至少'),
    ({'include_kinds': ['weather', 'moon']}, '无效'),
    ({'include_kinds': ['weather', 'weather']}, '重复'),
    ({'unknown': 1}, '未知字段'),
    ({'targets': 'x'}, '列表'),
])
def test_invalid_settings_are_rejected(storage, patch, message):
    with pytest.raises(briefing_service.SettingsError, match=message):
        briefing_service.save_settings(patch, data_dir=storage)
    assert not briefing_service.settings_path(storage).exists()


def test_quiet_hours_wrap_midnight(storage):
    settings = briefing_service.default_settings()
    assert briefing_service.in_quiet_hours(settings, now=at(11, 23, 30))
    assert briefing_service.in_quiet_hours(settings, now=at(12, 7, 59))
    assert not briefing_service.in_quiet_hours(settings, now=at(12, 8, 0))
    assert not briefing_service.in_quiet_hours(settings, now=at(11, 12, 0))
    settings['quiet_start'] = settings['quiet_end'] = '08:00'
    assert not briefing_service.in_quiet_hours(settings, now=at(11, 8, 0))


# ---------------------------------------------------------------------------
# periods


def test_period_keys_and_due_plan():
    settings = briefing_service.default_settings()
    assert briefing_service.period_key('morning', now=at(11, 8)) == '2026-12-11'
    assert briefing_service.period_key('weekly', now=at(11, 8)) == '2026-W50'

    plan = briefing_service.due_plan(settings, now=at(11, 8, 30))
    assert plan is not None and plan['kind'] == 'morning'
    assert plan['superseded'] == []

    plan = briefing_service.due_plan(settings, now=at(11, 21, 0))
    assert plan is not None and plan['kind'] == 'evening'
    assert plan['superseded'] == [{
        'kind': 'morning', 'period_key': '2026-12-11',
    }]

    # Sunday 2026-12-13: weekly (20:30) wins over evening (20:00).
    plan = briefing_service.due_plan(settings, now=at(13, 21, 0))
    assert plan is not None and plan['kind'] == 'weekly'
    assert [entry['kind'] for entry in plan['superseded']] == [
        'morning', 'evening',
    ]


def test_next_period_is_upcoming():
    settings = briefing_service.default_settings()
    kind, scheduled = briefing_service.next_period(settings, now=at(11, 7, 0))
    assert kind == 'morning'
    assert scheduled == datetime(
        2026, 12, 11, 8, 0, tzinfo=BEIJING
    ).isoformat()


# ---------------------------------------------------------------------------
# brief construction and baseline


def test_first_run_records_baseline_per_period(state, storage):
    brief = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(11, 8),
    ))
    assert brief['baseline'] is True
    assert brief['new_ids'] == []
    assert brief['bullets'] == ['要点一', '要点二', '要点三']
    assert brief['model'] == 'test-model'
    assert 'weather:1' in brief['seen_next']

    briefing_service.finish_period(
        'morning', brief['period_key'], status='sent',
        data_dir=storage, now=at(11, 8),
        seen=brief['seen_next'], baseline_at=brief['generated_at'],
    )
    # The evening period has its own baseline; morning history is not new there.
    evening = asyncio.run(briefing_service.build_brief(
        kind='evening', data_dir=storage, now=at(11, 20),
    ))
    assert evening['baseline'] is True
    assert evening['new_ids'] == []

    state['snapshot']['items'].append(item('weather:2'))
    next_day = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(12, 8),
    ))
    assert next_day['baseline'] is False
    assert next_day['new_ids'] == ['weather:2']


def test_preview_does_not_write_state(state, storage):
    brief = asyncio.run(briefing_service.preview(
        data_dir=storage, now=at(11, 7, 30),
    ))
    assert brief['period'] == 'morning'
    assert brief['baseline'] is True
    assert 'seen_next' not in brief
    assert not briefing_service.state_path(storage).exists()
    assert briefing_service.read_state(storage)['periods']['morning'] == {}


def test_summary_success_includes_sources_and_filters_kinds(state, storage):
    state['snapshot']['items'] = [
        item('weather:1'),
        item('bilibili:1', kind='bilibili',
             source_url='https://space.bilibili.com/42'),
    ]
    briefing_service.save_settings({
        'include_kinds': ['weather'],
    }, data_dir=storage)
    brief = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(11, 8),
    ))
    assert brief['fallback'] is False
    assert [entry['id'] for entry in brief['items']] == ['weather:1']
    assert [entry['id'] for entry in brief['sources']] == ['weather:1']
    assert brief['bullets'] == ['要点一', '要点二', '要点三']
    assert brief['warning'] and '包含来源' in brief['warning']
    assert any(call[0] == 'summary' for call in state['calls'])


@pytest.mark.parametrize('failure,reason', [
    (RuntimeError('boom'), '摘要生成失败'),
    (asyncio.TimeoutError(), '模型请求超时'),
])
def test_model_failure_returns_explicit_fallback(
    state, storage, failure, reason,
):
    state['summary'] = failure
    state['snapshot']['items'] = [
        item('weather:1', failure='天气 API Key 未配置',
             source_url='https://example.com/weather'),
    ]
    brief = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(11, 8),
    ))
    assert brief['fallback'] is True
    assert brief['model'] is None
    assert brief['error'] == reason
    assert 3 <= len(brief['bullets']) <= 5
    assert 'AI 摘要暂不可用' in brief['paragraph']
    assert brief['items'][0]['id'] == 'weather:1'
    assert brief['sources'][0]['source_url'] == 'https://example.com/weather'
    text = briefing_service.format_text(brief)
    assert 'AI 摘要不可用，已降级为原文列表' in text
    assert 'https://example.com/weather' in text


def test_summary_fallback_flag_is_honored(state, storage):
    state['summary'] = summary_value(
        fallback=True, bullets=[], paragraph='模型降级',
        error='模型调用已达上限', model=None,
    )
    brief = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(11, 8),
    ))
    assert brief['fallback'] is True
    assert brief['error'] == '模型调用已达上限'
    assert brief['model'] is None
    assert 3 <= len(brief['bullets']) <= 5


def test_empty_sources_still_produce_three_bullets(state, storage):
    state['snapshot']['items'] = []
    state['snapshot']['errors'] = [
        {'kind': 'weather', 'reason': '天气推送数据库暂不可读'},
    ]
    brief = asyncio.run(briefing_service.build_brief(
        kind='morning', data_dir=storage, now=at(11, 8),
    ))
    assert brief['fallback'] is False
    assert brief['model'] is None
    assert 3 <= len(brief['bullets']) <= 5
    assert '当前没有可用的订阅条目' in brief['paragraph']
    assert brief['errors'] == [
        {'kind': 'weather', 'reason': '天气推送数据库暂不可读'},
    ]


def test_claim_and_finish_are_idempotent(storage):
    key = '2026-12-11'
    assert briefing_service.claim_period(
        'morning', key, data_dir=storage, now=at(11, 8)) is True
    assert briefing_service.claim_period(
        'morning', key, data_dir=storage, now=at(11, 8)) is False
    assert briefing_service.finish_period(
        'morning', key, status='sent', data_dir=storage, now=at(11, 8),
        seen={'weather:1': 'abc'}, baseline_at='2026-12-11T08:00:00+08:00',
    ) is True
    assert briefing_service.finish_period(
        'morning', '2026-12-12', status='sent', data_dir=storage,
        now=at(11, 8),
    ) is False
    entry = briefing_service.read_state(storage)['periods']['morning']
    assert entry['last_status'] == 'sent'
    assert entry['seen'] == {'weather:1': 'abc'}
    assert entry['baseline_at'] == '2026-12-11T08:00:00+08:00'


# ---------------------------------------------------------------------------
# scheduler


def test_command_parses_preview_only(plugin):
    assert plugin.parse('.简报') == 'preview'
    assert plugin.parse(' /简报 预览 ') == 'preview'
    assert plugin.parse('.简报 立即') is None
    assert plugin.parse('.帮助') is None


def test_run_once_sends_targets_and_marks_period(
    plugin, state, storage,
):
    enable(storage, targets=[
        {'kind': 'group', 'id': '12345'},
        {'kind': 'private', 'id': '67890'},
    ])
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 30), data_dir=storage,
    ))
    assert result['status'] == 'sent'
    assert result['period'] == 'morning'
    assert result['sent'] == 2
    assert len(bot.calls) == 2
    assert bot.calls[0][0] == 'group' and bot.calls[0][1] == 12345
    assert bot.calls[1][0] == 'private' and bot.calls[1][1] == 67890
    text = bot.calls[0][2]
    assert '【早间简报】2026-12-11' in text
    assert '• 要点一' in text
    entry = briefing_service.read_state(storage)['periods']['morning']
    assert entry['last_key'] == '2026-12-11'
    assert entry['last_status'] == 'sent'
    assert 'weather:1' in entry['seen']

    again = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 31), data_dir=storage,
    ))
    assert again['status'] == 'skipped'
    assert again['reason'] == 'duplicate'
    assert len(bot.calls) == 2


def test_run_once_send_failure_is_not_retried(plugin, state, storage):
    enable(storage)
    bot = FakeBot(fail=True)
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 30), data_dir=storage,
    ))
    assert result['status'] == 'failed'
    assert result['reason'] == 'delivery_failed'
    entry = briefing_service.read_state(storage)['periods']['morning']
    assert entry['last_status'] == 'failed'
    assert '发送失败' in entry['last_error']

    again = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 31), data_dir=storage,
    ))
    assert again['reason'] == 'duplicate'
    assert len(bot.calls) == 1


def test_quiet_hours_skip_without_catch_up(plugin, state, storage, monkeypatch):
    enable(storage, morning_time='23:20', evening_time='23:50')
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 23, 30), data_dir=storage,
    ))
    assert result['status'] == 'skipped'
    assert result['reason'] == 'quiet'
    entry = briefing_service.read_state(storage)['periods']['morning']
    assert entry['last_status'] == 'skipped_quiet'
    assert bot.calls == []

    again = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 23, 31), data_dir=storage,
    ))
    assert again['reason'] == 'quiet'
    assert bot.calls == []


def test_no_bot_does_not_claim_the_period(plugin, state, storage, monkeypatch):
    enable(storage)
    monkeypatch.setattr(plugin, 'get_bots', lambda: {})
    result = asyncio.run(plugin.run_once(now=at(11, 8, 30), data_dir=storage))
    assert result['status'] == 'skipped'
    assert result['reason'] == 'no_bot'
    assert briefing_service.read_state(
        storage)['periods']['morning'].get('last_key') is None

    bot = FakeBot()
    sent = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 31), data_dir=storage,
    ))
    assert sent['status'] == 'sent'
    assert len(bot.calls) == 1


def test_older_period_is_marked_stale(plugin, state, storage):
    enable(storage)
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 21, 0), data_dir=storage,
    ))
    assert result['status'] == 'sent'
    assert result['period'] == 'evening'
    periods = briefing_service.read_state(storage)['periods']
    assert periods['morning']['last_status'] == 'skipped_stale'
    assert periods['evening']['last_status'] == 'sent'
    assert len(bot.calls) == 1


def test_weekly_brief_uses_iso_week(plugin, state, storage):
    enable(storage, weekly_day=5, weekly_time='08:00', morning_time='09:00')
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 30), data_dir=storage,
    ))
    assert result['status'] == 'sent'
    assert result['period'] == 'weekly'
    assert result['period_key'] == '2026-W50'
    entry = briefing_service.read_state(storage)['periods']['weekly']
    assert entry['last_key'] == '2026-W50'


def test_manual_request_is_consumed_without_claiming_schedule(
    plugin, state, storage,
):
    enable(storage)
    request = briefing_service.request_send(
        kind='evening', data_dir=storage, now=at(11, 12),
    )
    assert request['kind'] == 'evening'
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 12), data_dir=storage,
    ))
    assert result['status'] == 'sent'
    assert result['reason'] == 'manual'
    assert result['period'] == 'evening'
    assert len(bot.calls) == 1
    assert briefing_service.take_send_request(data_dir=storage) is None
    entry = briefing_service.read_state(storage)['periods']['evening']
    assert entry.get('last_key') is None


def test_disabled_and_no_targets_skip(plugin, state, storage):
    briefing_service.save_settings({
        'enabled': False,
        'targets': [{'kind': 'group', 'id': '12345'}],
    }, data_dir=storage)
    bot = FakeBot()
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 30), data_dir=storage,
    ))
    assert result['reason'] == 'disabled'

    enable(storage, targets=[])
    result = asyncio.run(plugin.run_once(
        bot=bot, now=at(11, 8, 30), data_dir=storage,
    ))
    assert result['reason'] == 'no_targets'
    assert bot.calls == []


def test_invalid_settings_file_skips_without_crashing(plugin, state, storage):
    storage.mkdir(parents=True, exist_ok=True)
    briefing_service.settings_path(storage).write_text('{bad', encoding='utf-8')
    result = asyncio.run(plugin.run_once(
        bot=FakeBot(), now=at(11, 8, 30), data_dir=storage,
    ))
    assert result == {'status': 'skipped', 'reason': 'settings_invalid'}
