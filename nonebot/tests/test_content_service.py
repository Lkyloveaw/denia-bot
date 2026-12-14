"""Unified content timeline: real stores, dedupe, filters, cursor and degrade."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bilibili.store as bili_store
import content_service
import game_accounts
import game_event_logic
import game_event_store

NOW = 1700000000
ITEM_KEYS = {
    'id', 'source', 'kind', 'raw_id', 'account_id', 'account_name',
    'account_url', 'title', 'excerpt', 'url', 'published_at', 'starts_at',
    'ends_at', 'sort_at', 'sessions', 'delivery_status', 'official', 'game_id',
}


def seed_bilibili(root: Path, subscriptions, deliveries):
    path = root / 'bilibili_dynamic' / 'state.sqlite3'
    store = bili_store.Store(path)
    try:
        ids = {}
        for scope, uid, name in subscriptions:
            sub = store.add(bili_store.Scope(*scope), uid, name, 0.0, [])
            ids[scope] = sub['id']
    finally:
        store.close()
    connection = sqlite3.connect(path)
    try:
        for scope, dynamic_id, pub_ts, status, payload in deliveries:
            connection.execute(
                'INSERT INTO deliveries(sub_id,dynamic_id,pub_ts,payload,status) '
                'VALUES (?,?,?,?,?)',
                (ids[scope], dynamic_id, pub_ts, payload, status),
            )
        connection.commit()
    finally:
        connection.close()
    return path


def seed_game_events(root: Path, subscriptions, snapshots):
    store = game_event_store.Store(root / 'game_events.sqlite3')
    for subscription in subscriptions:
        store.save_subscription(subscription)
    for snapshot in snapshots:
        store.save_snapshot(snapshot)


def snapshot(game_id: str, events) -> dict:
    return {
        'game_id': game_id,
        'source': 'sra',
        'activities': list(events),
        'checked_at': NOW,
        'fetched_at': NOW,
        'stale': False,
        'error': '',
        'complete': True,
        'warning': '',
    }


def payload(title: str = '', text: str = '', *, uid: str = '42',
            name: str = '某UP', ts: float = NOW) -> str:
    return json.dumps({
        'id': '9001', 'uid': uid, 'name': name, 'ts': ts, 'kind': '动态',
        'text': text, 'face': '', 'title': title, 'cover': '',
    }, ensure_ascii=False)


def digest_tree(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob('*'))
        if path.is_file()
    }


def test_same_post_in_two_sessions_is_one_item_with_both_sessions(tmp_path):
    root = tmp_path / 'data'
    group = ('1000', 'group', '12345')
    private = ('1000', 'private', '54321')
    seed_bilibili(
        root,
        [(group, '42', '某UP'), (private, '42', '某UP')],
        [
            (group, '9001', NOW, 'pending', payload(title='联动公告', uid='42')),
            (private, '9001', NOW, 'retry', payload(title='联动公告', uid='42')),
        ],
    )

    result = content_service.timeline(data_dir=root, now=NOW)

    assert result['errors'] == []
    assert result['has_more'] is False
    assert result['next_cursor'] is None
    assert len(result['items']) == 1
    item = result['items'][0]
    assert set(item) == ITEM_KEYS
    assert item['id'] == 'bilibili:post:9001'
    assert item['source'] == 'bilibili'
    assert item['kind'] == 'post'
    assert item['raw_id'] == '9001'
    assert item['account_id'] == '42'
    assert item['account_name'] == '某UP'
    assert item['account_url'] == 'https://space.bilibili.com/42'
    assert item['title'] == '联动公告'
    assert item['url'] == 'https://t.bilibili.com/9001'
    assert item['published_at'] == '2023-11-14T22:13:20+00:00'
    assert item['sort_at'] == item['published_at']
    assert item['sessions'] == ['1000:group:12345', '1000:private:54321']
    assert item['delivery_status'] == 'pending'
    assert item['official'] is False
    assert item['game_id'] is None


def test_second_post_is_newer_and_baseline_rows_are_excluded(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root,
        [(scope, '42', '某UP')],
        [
            (scope, '9001', NOW - 10, 'sent', None),
            (scope, '9002', NOW, 'sent', None),
            (scope, '8999', NOW + 10, 'baseline', None),
        ],
    )

    items = content_service.timeline(data_dir=root, now=NOW)['items']

    assert [item['id'] for item in items] == [
        'bilibili:post:9002', 'bilibili:post:9001',
    ]
    assert items[0]['published_at'].startswith('2023-11-14T22:13:20')
    assert items[0]['title'] == '某UP动态'
    assert items[0]['excerpt'] == ''
    assert items[1]['title'] == '某UP动态'


def test_game_event_across_two_sessions_is_one_item(tmp_path):
    root = tmp_path / 'data'
    seed_game_events(
        root,
        [
            {'bot_id': '1000', 'kind': 'group', 'target_id': '12345', 'games': ['sr']},
            {'bot_id': '1000', 'kind': 'private', 'target_id': '54321', 'games': ['sr']},
        ],
        [snapshot('sr', [game_event_logic.event_record(
            'sr', '版本活动', NOW - 100, NOW + 900,
            identity='event-1', description='活动说明', url='https://example.com/event',
        )])],
    )

    items = content_service.timeline(data_dir=root, now=NOW)['items']

    assert len(items) == 1
    item = items[0]
    assert item['id'].startswith('game_event:event:sr:')
    assert item['source'] == 'game_event'
    assert item['kind'] == 'event'
    assert item['title'] == '版本活动'
    assert item['excerpt'] == '活动说明'
    assert item['url'] == 'https://example.com/event'
    assert item['published_at'] is None
    assert item['starts_at'] == '2023-11-14T22:11:40+00:00'
    assert item['ends_at'] == '2023-11-14T22:28:20+00:00'
    assert item['sort_at'] == item['starts_at']
    assert item['sessions'] == ['1000:group:12345', '1000:private:54321']
    assert item['delivery_status'] is None
    assert item['official'] is True
    assert item['game_id'] == 'sr'
    assert item['account_url'] == 'https://space.bilibili.com/1340190821'


def test_verified_mapping_marks_official_without_inventing_event_url(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root,
        [(scope, '401742377', '原神')],
        [(scope, '9100', NOW, 'sent', None)],
    )
    seed_game_events(
        root,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345', 'games': ['ys']}],
        [snapshot('ys', [game_event_logic.event_record(
            'ys', '新版本前瞻', NOW + 100, NOW + 1000,
            identity='ys-1', description='前瞻直播',
        )])],
    )

    items = content_service.timeline(data_dir=root, now=NOW)['items']

    post = next(item for item in items if item['source'] == 'bilibili')
    assert post['official'] is True
    assert post['game_id'] == 'ys'
    assert post['account_name'] == '原神'
    event = next(item for item in items if item['source'] == 'game_event')
    assert event['official'] is True
    assert event['account_url'] == 'https://space.bilibili.com/401742377'
    assert event['url'] is None


def test_filters_cursor_pagination_has_no_duplicates_or_gaps(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root,
        [(scope, '42', '某UP')],
        [
            (scope, '9001', NOW - 300, 'sent', None),
            (scope, '9002', NOW - 200, 'sent', None),
            (scope, '9003', NOW - 100, 'sent', None),
        ],
    )
    seed_game_events(
        root,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345', 'games': ['sr']}],
        [snapshot('sr', [game_event_logic.event_record(
            'sr', '区间活动', NOW - 150, NOW + 1000, identity='event-2',
        )])],
    )

    event_id = content_service.timeline(
        data_dir=root, now=NOW, source='game_event')['items'][0]['id']
    first = content_service.timeline(data_dir=root, now=NOW, limit=2)
    second = content_service.timeline(
        data_dir=root, now=NOW, limit=2, cursor=first['next_cursor'])

    first_ids = [item['id'] for item in first['items']]
    second_ids = [item['id'] for item in second['items']]
    assert first['has_more'] is True
    assert first['next_cursor']
    assert second['has_more'] is False
    assert second['next_cursor'] is None
    assert first_ids == ['bilibili:post:9003', event_id]
    assert second_ids == ['bilibili:post:9002', 'bilibili:post:9001']
    assert len(set(first_ids + second_ids)) == 4
    assert set(first_ids + second_ids) == {
        'bilibili:post:9001', 'bilibili:post:9002', 'bilibili:post:9003',
        event_id,
    }

    assert [item['id'] for item in content_service.timeline(
        data_dir=root, now=NOW, source='game_event')['items']] == [event_id]
    assert [item['id'] for item in content_service.timeline(
        data_dir=root, now=NOW, account='42')['items']] == [
        'bilibili:post:9003', 'bilibili:post:9002', 'bilibili:post:9001',
    ]
    assert len(content_service.timeline(
        data_dir=root, now=NOW, session='1000:group:12345')['items']) == 4
    assert [item['id'] for item in content_service.timeline(
        data_dir=root, now=NOW, since=NOW - 150)['items']] == [
        'bilibili:post:9003', event_id,
    ]
    assert [item['id'] for item in content_service.timeline(
        data_dir=root, now=NOW, until=NOW - 200)['items']] == [
        'bilibili:post:9002', 'bilibili:post:9001',
    ]


@pytest.mark.parametrize('kwargs', [
    {'source': 'weather'},
    {'account': ''},
    {'session': 'group:12345'},
    {'since': 'not-a-time'},
    {'until': '2026-99-99'},
    {'since': NOW, 'until': NOW - 1},
    {'cursor': 'not-a-cursor'},
    {'limit': 0},
    {'limit': 101},
    {'limit': 'x'},
])
def test_malformed_filters_raise_value_error(tmp_path, kwargs):
    with pytest.raises(ValueError):
        content_service.timeline(data_dir=tmp_path / 'data', now=NOW, **kwargs)


def test_missing_store_is_empty_without_errors(tmp_path):
    result = content_service.timeline(data_dir=tmp_path / 'empty', now=NOW)
    assert result['items'] == []
    assert result['errors'] == []
    assert result['has_more'] is False
    assert result['next_cursor'] is None
    assert result['generated_at'].startswith('2023-11-14T22:13:20')


def test_broken_source_contributes_one_error_and_other_source_continues(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root, [(scope, '42', '某UP')], [(scope, '9001', NOW, 'sent', None)])
    (root / 'game_events.sqlite3').write_text('not sqlite', encoding='utf-8')

    result = content_service.timeline(data_dir=root, now=NOW)

    assert [item['id'] for item in result['items']] == ['bilibili:post:9001']
    assert [error['source'] for error in result['errors']] == ['game_event']
    assert result['errors'][0]['reason']

    broken = tmp_path / 'broken' / 'data'
    (broken / 'bilibili_dynamic').mkdir(parents=True)
    (broken / 'bilibili_dynamic' / 'state.sqlite3').write_text(
        'not sqlite', encoding='utf-8')
    seed_game_events(
        broken,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345', 'games': ['sr']}],
        [snapshot('sr', [game_event_logic.event_record(
            'sr', '活动', NOW, NOW + 100, identity='event-3')])],
    )

    result = content_service.timeline(data_dir=broken, now=NOW)
    assert [item['source'] for item in result['items']] == ['game_event']
    assert [error['source'] for error in result['errors']] == ['bilibili']


def test_timeline_is_deterministic_and_read_only(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root, [(scope, '42', '某UP')], [(scope, '9001', NOW, 'sent', None)])
    seed_game_events(
        root,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345', 'games': ['sr']}],
        [snapshot('sr', [game_event_logic.event_record(
            'sr', '活动', NOW - 10, NOW + 100, identity='event-4')])],
    )
    before = digest_tree(root)

    first = content_service.timeline(data_dir=root, now=NOW)
    second = content_service.timeline(data_dir=root, now=NOW)

    assert first == second
    assert digest_tree(root) == before


def test_payload_text_is_sanitized_and_absent_payload_claims_no_body(tmp_path):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root,
        [(scope, '42', '某UP')],
        [
            (scope, '9001', NOW, 'pending', payload(
                title='恶意\x00标题\n第二行', text='正文\x01内容\n其余')),
            (scope, '9002', NOW - 1, 'sent', None),
        ],
    )

    items = content_service.timeline(data_dir=root, now=NOW)['items']

    assert items[0]['id'] == 'bilibili:post:9001'
    assert items[0]['title'] == '恶意标题 第二行'
    assert items[0]['excerpt'] == '正文内容 其余'
    assert items[1]['id'] == 'bilibili:post:9002'
    assert items[1]['title'] == '某UP动态'
    assert items[1]['excerpt'] == ''


def test_unsafe_event_url_is_rejected_without_mapping(tmp_path):
    root = tmp_path / 'data'
    seed_game_events(
        root,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345',
          'games': ['ba-global']}],
        [snapshot('ba-global', [game_event_logic.event_record(
            'ba-global', '国际服活动', NOW, NOW + 100, identity='global-1',
            url='javascript:alert(1)',
        )])],
    )

    item = content_service.timeline(data_dir=root, now=NOW)['items'][0]
    assert item['url'] is None
    assert item['account_url'] is None
    assert item['official'] is False


def test_event_without_url_or_mapping_has_no_source_or_account_link(tmp_path):
    root = tmp_path / 'data'
    seed_game_events(
        root,
        [{'bot_id': '1000', 'kind': 'group', 'target_id': '12345',
          'games': ['ba-global']}],
        [snapshot('ba-global', [game_event_logic.event_record(
            'ba-global', '国际服活动', NOW, NOW + 100, identity='global-2',
        )])],
    )

    item = content_service.timeline(data_dir=root, now=NOW)['items'][0]
    assert item['url'] is None
    assert item['account_url'] is None
    assert item['official'] is False


def test_source_cap_reports_truncation(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    scope = ('1000', 'group', '12345')
    seed_bilibili(
        root,
        [(scope, '42', '某UP')],
        [
            (scope, '9001', NOW - 2, 'sent', None),
            (scope, '9002', NOW - 1, 'sent', None),
            (scope, '9003', NOW, 'sent', None),
        ],
    )
    monkeypatch.setattr(content_service, 'BILIBILI_ROW_CAP', 2)

    result = content_service.timeline(data_dir=root, now=NOW)

    assert len(result['items']) == 2
    assert [item['id'] for item in result['items']] == [
        'bilibili:post:9003', 'bilibili:post:9002',
    ]
    assert any('截断' in error['reason'] for error in result['errors'])


def test_mapping_loader_skips_bad_entries_and_missing_file(tmp_path):
    valid = {
        'source': 'bilibili', 'uid': '123', 'name': '测试账号',
        'space_url': 'https://space.bilibili.com/123',
        'verified_at': '2026-12-14',
        'evidence_url': 'https://search.bilibili.com/upuser?keyword=test',
    }
    bad_uid = {**valid, 'uid': 'abc'}
    bad_space = {**valid, 'uid': '124',
                 'space_url': 'https://space.bilibili.com/999'}
    missing_evidence = {**valid, 'uid': '125', 'evidence_url': ''}
    path = tmp_path / 'accounts.json'
    path.write_text(json.dumps({
        'schema_version': 1,
        'accounts': {'ys': [valid, bad_uid, bad_space, missing_evidence]},
    }), encoding='utf-8')

    mapping = game_accounts.load_accounts(path)

    assert list(mapping) == ['ys']
    assert [entry['uid'] for entry in mapping['ys']] == ['123']
    assert game_accounts.space_url_for_game('ys', mapping) == \
        'https://space.bilibili.com/123'
    assert game_accounts.load_accounts(tmp_path / 'missing.json') == {}
