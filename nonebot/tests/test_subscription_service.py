"""Unified subscription view: real stores, normalization, degradation, no writes."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bilibili.store as bili_store
import disaster_config
import epic_free_config
import epic_free_service
import game_accounts
import game_event_store
import subscription_service
import weather_service

NOW = 1700000000
ITEM_KEYS = {
    'id', 'kind', 'scope', 'enabled', 'next_due', 'last_delivery',
    'failure', 'title', 'source_url',
}


def seed_all(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)

    weather = root / 'weather.sqlite3'
    weather_service.add_push(weather, 'group', '12345', '上海', '08:00')
    weather_service.save_config('devapi.qweatherapi.com', 'weather-key', weather)
    assert weather_service.claim_push(1, '2023-11-14', weather)

    state = root / 'bilibili_dynamic' / 'state.sqlite3'
    store = bili_store.Store(state)
    try:
        sub = store.add(bili_store.Scope('1000', 'group', '12345'), '42', '某UP主', 0.0, [])
    finally:
        store.close()
    connection = sqlite3.connect(state)
    try:
        connection.execute(
            'INSERT INTO deliveries(sub_id,dynamic_id,pub_ts,status) VALUES (?,?,?,?)',
            (sub['id'], '9001', NOW, 'sent'),
        )
        connection.commit()
    finally:
        connection.close()

    events = game_event_store.Store(root / 'game_events.sqlite3')
    events.save_subscription({
        'bot_id': '1000', 'kind': 'group', 'target_id': '12345',
        'enabled': True, 'games': ['sr'],
    })
    events.log_delivery('1000', 'group', '12345', 'sr', 'success', at=NOW - 10000)

    epic_free_config.write({
        'targets': [{'kind': 'group', 'id': '12345'}],
        'push_enabled': True,
    }, root / 'epic_free.json')
    epic_free_service.StateStore(root / 'epic_free_state.json').save({
        'version': 1,
        'targets': {
            '12345': {
                'last_key': 'key',
                'last_sent_at': '2026-12-01T00:00:00+00:00',
            },
        },
    })

    disaster_config.save_config({
        'push': {'group_id': '12345', 'owner_id': '99999'},
    }, root / 'disaster_warning.json')


def digest_tree(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_file():
            result[str(path.relative_to(root))] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return result


def test_snapshot_normalizes_every_source(tmp_path):
    root = tmp_path / 'data'
    seed_all(root)

    snapshot = subscription_service.snapshot(data_dir=root, now=NOW)
    assert snapshot['errors'] == []
    assert snapshot['generated_at'].startswith('2023-11-14T22:13:20')
    assert all(set(item) == ITEM_KEYS for item in snapshot['items'])

    kinds = [item['kind'] for item in snapshot['items']]
    assert kinds == [
        'weather', 'bilibili', 'game_event', 'epic_free', 'disaster', 'disaster',
    ]

    weather = snapshot['items'][0]
    assert weather['id'] == 'weather:1'
    assert weather['scope'] == 'group:12345'
    assert weather['enabled'] is True
    assert weather['next_due'] == '2023-11-15T08:00:00+08:00'
    assert weather['last_delivery'] == '2023-11-14T08:00:00+08:00'
    assert weather['failure'] is None
    assert weather['title'] == '上海 天气推送'

    bilibili = snapshot['items'][1]
    assert bilibili['id'] == 'bilibili:1'
    assert bilibili['scope'] == '1000:group:12345'
    assert bilibili['last_delivery'] == '2023-11-14T22:13:20+00:00'
    assert bilibili['source_url'] == 'https://space.bilibili.com/42'

    game = snapshot['items'][2]
    assert game['kind'] == 'game_event'
    assert game['scope'] == '1000:group:12345'
    assert game['enabled'] is True
    assert game['last_delivery'] == '2023-11-14T19:26:40+00:00'
    assert game['title'] == '游戏活动 · 1 个游戏'

    epic = snapshot['items'][3]
    assert epic['id'] == 'epic_free:group:12345'
    assert epic['last_delivery'] == '2026-12-01T00:00:00+00:00'
    assert epic['source_url'] == subscription_service.EPIC_SOURCE_URL

    disaster = snapshot['items'][4:]
    assert [item['scope'] for item in disaster] == ['group:12345', 'private:99999']
    assert all(item['enabled'] is True for item in disaster)


def test_snapshot_is_deterministic_and_read_only(tmp_path):
    root = tmp_path / 'data'
    seed_all(root)
    before = digest_tree(root)

    first = subscription_service.snapshot(data_dir=root, now=NOW)
    second = subscription_service.snapshot(data_dir=root, now=NOW)

    assert first == second
    assert digest_tree(root) == before


def test_missing_sources_are_empty_not_errors(tmp_path):
    snapshot = subscription_service.snapshot(data_dir=tmp_path / 'empty', now=NOW)
    assert snapshot['items'] == []
    assert snapshot['errors'] == []


def test_broken_sources_degrade_without_crashing(tmp_path):
    root = tmp_path / 'data'
    (root / 'bilibili_dynamic').mkdir(parents=True)
    (root / 'weather.sqlite3').write_text('not sqlite', encoding='utf-8')
    (root / 'bilibili_dynamic' / 'state.sqlite3').write_text('not sqlite', encoding='utf-8')
    (root / 'game_events.sqlite3').write_text('not sqlite', encoding='utf-8')
    (root / 'epic_free.json').write_text('{broken', encoding='utf-8')
    (root / 'disaster_warning.json').write_text('not json', encoding='utf-8')

    snapshot = subscription_service.snapshot(data_dir=root, now=NOW)
    assert snapshot['items'] == []
    assert [error['kind'] for error in snapshot['errors']] == list(subscription_service.KINDS)
    assert all(error['reason'].strip() for error in snapshot['errors'])


def test_weather_without_api_key_is_disabled_and_flagged(tmp_path):
    root = tmp_path / 'data'
    weather_service.add_push(root / 'weather.sqlite3', 'private', '54321', '北京', '07:30')

    item = subscription_service.snapshot(data_dir=root, now=NOW)['items'][0]
    assert item['enabled'] is False
    assert item['failure'] == '天气 API Key 未配置'
    assert item['next_due'] == '2023-11-15T07:30:00+08:00'
    assert item['last_delivery'] is None


def test_unknown_values_stay_none(tmp_path):
    root = tmp_path / 'data'
    root.mkdir(parents=True)
    weather_service.add_push(root / 'weather.sqlite3', 'group', '12345', '上海', '08:00')
    weather_service.save_config('devapi.qweatherapi.com', 'weather-key', root / 'weather.sqlite3')

    item = subscription_service.snapshot(data_dir=root, now=NOW)['items'][0]
    assert item['last_delivery'] is None
    assert item['next_due'] is not None
    assert item['failure'] is None


def test_game_source_url_requires_one_game_with_one_verified_mapping(tmp_path):
    root = tmp_path / 'data'
    store = game_event_store.Store(root / 'game_events.sqlite3')
    single = store.save_subscription({
        'bot_id': '1000', 'kind': 'group', 'target_id': '12345',
        'games': ['ys'],
    })
    multiple = store.save_subscription({
        'bot_id': '1000', 'kind': 'group', 'target_id': '23456',
        'games': ['ys', 'sr'],
    })
    unmapped = store.save_subscription({
        'bot_id': '1000', 'kind': 'group', 'target_id': '34567',
        'games': ['ba-global'],
    })

    items = {
        item['id']: item
        for item in subscription_service.snapshot(data_dir=root, now=NOW)['items']
    }

    assert items[f"game_event:{single['id']}"]['source_url'] == \
        'https://space.bilibili.com/401742377'
    assert items[f"game_event:{multiple['id']}"]['source_url'] is None
    assert items[f"game_event:{unmapped['id']}"]['source_url'] is None


def test_ambiguous_verified_mapping_stays_none(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    entries = [
        {
            'source': 'bilibili', 'uid': '123', 'name': '账号一',
            'space_url': 'https://space.bilibili.com/123',
            'verified_at': '2026-12-14',
            'evidence_url': 'https://search.bilibili.com/upuser?keyword=one',
        },
        {
            'source': 'bilibili', 'uid': '124', 'name': '账号二',
            'space_url': 'https://space.bilibili.com/124',
            'verified_at': '2026-12-14',
            'evidence_url': 'https://search.bilibili.com/upuser?keyword=two',
        },
    ]
    mapping = tmp_path / 'accounts.json'
    mapping.write_text(json.dumps({
        'schema_version': 1, 'accounts': {'ys': entries},
    }), encoding='utf-8')
    monkeypatch.setattr(game_accounts, 'DEFAULT_PATH', mapping)
    store = game_event_store.Store(root / 'game_events.sqlite3')
    sub = store.save_subscription({
        'bot_id': '1000', 'kind': 'group', 'target_id': '12345',
        'games': ['ys'],
    })

    item = subscription_service.snapshot(data_dir=root, now=NOW)['items'][0]

    assert item['id'] == f"game_event:{sub['id']}"
    assert item['source_url'] is None


def test_bilibili_source_pause_expires_on_its_fixed_deadline(tmp_path):
    root = tmp_path / 'data'
    state = root / 'bilibili_dynamic' / 'state.sqlite3'
    store = bili_store.Store(state)
    try:
        store.add(bili_store.Scope('1000', 'group', '12345'), '42', '某UP主', 0.0, [])
        store.record_error(None, 'REMOTE_RESTRICTED', now=NOW)
    finally:
        store.close()

    paused = subscription_service.snapshot(
        data_dir=root, now=NOW + bili_store.SOURCE_COOLDOWN_SECONDS - 1)
    resumed = subscription_service.snapshot(
        data_dir=root, now=NOW + bili_store.SOURCE_COOLDOWN_SECONDS + 1)

    assert paused['items'][0]['enabled'] is False
    assert resumed['items'][0]['enabled'] is True
