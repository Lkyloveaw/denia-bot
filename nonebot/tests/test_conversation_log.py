import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conversation_log


_SCHEMA = (
    'CREATE TABLE muicebot_msg ('
    'id INTEGER PRIMARY KEY, time TEXT, userid TEXT, groupid TEXT, message TEXT, '
    'respond TEXT, history INTEGER, resources TEXT, usage INTEGER, profile TEXT)'
)
_INSERT = (
    'INSERT INTO muicebot_msg '
    '(id,time,userid,groupid,message,respond,history,resources,usage,profile) '
    'VALUES (?,?,?,?,?,?,?,?,?,?)'
)


def _database(tmp_path, rows=(), *, schema=_SCHEMA):
    path = tmp_path / 'data' / 'db.sqlite3'
    path.parent.mkdir(parents=True)
    con = sqlite3.connect(path)
    try:
        con.execute(schema)
        for index, row in enumerate(rows, start=1):
            con.execute(
                _INSERT,
                (
                    row.get('id', index),
                    row.get('time', '2026.12.10 10:00:00'),
                    row.get('userid', '10001'),
                    row.get('groupid', '-1'),
                    row.get('message', ''),
                    row.get('respond', ''),
                    row.get('history', 0),
                    row.get('resources', '[]'),
                    row.get('usage', 0),
                    row.get('profile', '_default'),
                ),
            )
        con.commit()
    finally:
        con.close()
    return path


def test_missing_database_degrades(tmp_path):
    path = tmp_path / 'data' / 'db.sqlite3'
    assert conversation_log.available(path) == {
        'available': False,
        'reason': 'db_unavailable',
        'profiles': [],
    }
    assert conversation_log.query(path=path) == {
        'available': False,
        'reason': 'db_unavailable',
        'items': [],
        'next_before': None,
        'profiles': [],
        'limit': 50,
        'attribution': {
            'available': False,
            'reason': conversation_log.ATTRIBUTION_REASON,
            'message': conversation_log.ATTRIBUTION_MESSAGE,
        },
    }


def test_empty_and_corrupt_database_degrade(tmp_path):
    path = tmp_path / 'data' / 'db.sqlite3'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'')
    info = conversation_log.available(path)
    assert info['available'] is False
    assert info['reason'] == 'schema_mismatch'

    path.write_bytes(b'this is definitely not a sqlite database')
    info = conversation_log.available(path)
    assert info['available'] is False
    assert info['reason'] == 'db_unavailable'
    data = conversation_log.query(path=path)
    assert data['available'] is False
    assert data['reason'] == 'db_unavailable'
    assert data['items'] == []


def test_empty_table_is_available(tmp_path):
    path = _database(tmp_path)
    assert conversation_log.available(path) == {
        'available': True,
        'reason': None,
        'profiles': [],
    }
    data = conversation_log.query(path=path)
    assert data['available'] is True
    assert data['reason'] is None
    assert data['items'] == []
    assert data['next_before'] is None


def test_scope_filters_and_item_shape(tmp_path):
    path = _database(
        tmp_path,
        [
            {
                'id': 1,
                'time': '2026.12.10 09:00:00',
                'userid': '42',
                'groupid': '555',
                'message': '群消息',
                'respond': '收到',
                'profile': 'alice',
            },
            {
                'id': 2,
                'time': '2026.12.10 10:00:00',
                'userid': '42',
                'groupid': '-1',
                'message': '私聊消息',
                'respond': '好的',
                'profile': 'alice',
            },
        ],
    )
    group = conversation_log.query(path=path, scope='group')
    assert group['items'] == [
        {
            'id': 1,
            'time': '2026.12.10 09:00:00',
            'userid': '42',
            'groupid': '555',
            'message': '群消息',
            'respond': '收到',
            'profile': 'alice',
            'scope': 'group',
        }
    ]
    private = conversation_log.query(path=path, scope='private')
    assert [item['id'] for item in private['items']] == [2]
    assert [item['scope'] for item in private['items']] == ['private']
    both = conversation_log.query(path=path)
    assert [item['id'] for item in both['items']] == [2, 1]
    with pytest.raises(ValueError):
        conversation_log.query(path=path, scope='all')


def test_profile_and_keyword_filters_escape_wildcards(tmp_path):
    path = _database(
        tmp_path,
        [
            {
                'id': 1,
                'time': '2026.12.10 10:00:00',
                'message': '进度 100% 完成',
                'respond': 'snake_case 已记录',
                'profile': '_default',
            },
            {
                'id': 2,
                'time': '2026.12.10 09:00:00',
                'message': '进度 100 完成',
                'respond': 'snakeXcase 已记录',
                'profile': 'alice',
            },
        ],
    )
    assert conversation_log.available(path)['profiles'] == ['_default', 'alice']
    filtered = conversation_log.query(path=path, profile='alice')
    assert filtered['profiles'] == ['_default', 'alice']
    assert [item['id'] for item in filtered['items']] == [2]
    assert [item['id'] for item in conversation_log.query(path=path, keyword='%')['items']] == [1]
    assert [item['id'] for item in conversation_log.query(path=path, keyword='_')['items']] == [1]
    assert [item['id'] for item in conversation_log.query(path=path, keyword='完成')['items']] == [1, 2]


def test_orders_by_time_then_id(tmp_path):
    path = _database(
        tmp_path,
        [
            {'id': 1, 'time': '2026.12.10 09:00:00'},
            {'id': 2, 'time': '2026.12.10 11:00:00'},
            {'id': 3, 'time': '2026.12.10 10:00:00'},
            {'id': 4, 'time': '2026.12.10 11:00:00'},
        ],
    )
    data = conversation_log.query(path=path)
    assert [item['id'] for item in data['items']] == [4, 2, 3, 1]
    assert data['next_before'] is None


def test_cursor_pagination_is_exclusive(tmp_path):
    path = _database(tmp_path, [{'id': index} for index in range(1, 6)])
    first = conversation_log.query(path=path, limit=2)
    assert [item['id'] for item in first['items']] == [5, 4]
    assert first['next_before'].endswith('|4')
    second = conversation_log.query(path=path, limit=2, before=first['next_before'])
    assert [item['id'] for item in second['items']] == [3, 2]
    assert second['next_before'].endswith('|2')
    third = conversation_log.query(path=path, limit=2, before=second['next_before'])
    assert [item['id'] for item in third['items']] == [1]
    assert third['next_before'] is None

    exclusive = conversation_log.query(path=path, limit=2, before=5)
    assert [item['id'] for item in exclusive['items']] == [4, 3]


def test_limit_is_clamped(tmp_path):
    path = _database(tmp_path, [{'id': index} for index in range(1, 4)])
    small = conversation_log.query(path=path, limit=0)
    assert small['limit'] == 1
    assert [item['id'] for item in small['items']] == [3]
    assert small['next_before'].endswith('|3')

    huge = conversation_log.query(path=path, limit=10_000)
    assert huge['limit'] == conversation_log.MAX_LIMIT == 200
    assert [item['id'] for item in huge['items']] == [3, 2, 1]
    assert huge['next_before'] is None


def test_masks_credentials_but_keeps_normal_text(tmp_path):
    path = _database(
        tmp_path,
        [
            {
                'id': 1,
                'time': '2026.12.10 11:00:00',
                'message': '你好，今天天气不错',
                'respond': '好的，马上来',
            },
            {
                'id': 2,
                'time': '2026.12.10 10:00:00',
                'message': 'api_key=supersecret123',
                'respond': 'Authorization: Bearer abcdefghijk',
            },
            {
                'id': 3,
                'time': '2026.12.10 09:00:00',
                'message': 'sk-abcdefgh12345',
                'respond': 'ok',
            },
        ],
    )
    items = {item['id']: item for item in conversation_log.query(path=path)['items']}
    assert items[1]['message'] == '你好，今天天气不错'
    assert items[1]['respond'] == '好的，马上来'
    assert items[2]['message'] == 'api_key=***'
    assert 'supersecret123' not in items[2]['message']
    assert 'Bearer ***' in items[2]['respond']
    assert 'abcdefghijk' not in items[2]['respond']
    assert items[3]['message'] == 'sk-***'


def test_schema_mismatch_degrades(tmp_path):
    path = tmp_path / 'data' / 'db.sqlite3'
    path.parent.mkdir(parents=True)
    con = sqlite3.connect(path)
    con.execute(
        'CREATE TABLE muicebot_msg ('
        'id INTEGER PRIMARY KEY, time TEXT, userid TEXT, groupid TEXT, message TEXT, '
        'history INTEGER, resources TEXT, usage INTEGER, profile TEXT)'
    )
    con.commit()
    con.close()

    assert conversation_log.available(path) == {
        'available': False,
        'reason': 'schema_mismatch',
        'profiles': [],
    }
    data = conversation_log.query(path=path, scope='group')
    assert data['available'] is False
    assert data['reason'] == 'schema_mismatch'
    assert data['items'] == []
    assert data['next_before'] is None


# ------------------------------------------------------------ time filters


def _local_epoch(text):
    from datetime import datetime
    return datetime.strptime(text, '%Y.%m.%d %H:%M:%S').timestamp()


def test_since_until_accept_epoch_and_iso(tmp_path):
    path = _database(
        tmp_path,
        [
            {'id': 1, 'time': '2026.12.10 09:00:00'},
            {'id': 2, 'time': '2026.12.10 10:00:00'},
            {'id': 3, 'time': '2026.12.10 11:00:00'},
        ],
    )

    since_epoch = conversation_log.query(path=path, since=_local_epoch('2026.12.10 10:00:00'))
    assert [item['id'] for item in since_epoch['items']] == [3, 2]

    until_epoch = conversation_log.query(path=path, until=_local_epoch('2026.12.10 10:00:00'))
    assert [item['id'] for item in until_epoch['items']] == [2, 1]

    window = conversation_log.query(
        path=path,
        since='2026-12-10T10:00:00',
        until='2026-12-10 11:00:00',
    )
    assert [item['id'] for item in window['items']] == [3, 2]
    assert window['next_before'] is None

    db_format = conversation_log.query(path=path, since='2026.12.10 10:00:00')
    assert [item['id'] for item in db_format['items']] == [3, 2]

    paged = conversation_log.query(path=path, since='2026-12-10T10:00:00', limit=1)
    assert [item['id'] for item in paged['items']] == [3]
    assert paged['next_before'].endswith('|3')
    older = conversation_log.query(
        path=path, since='2026-12-10T10:00:00', limit=1, before=paged['next_before']
    )
    assert [item['id'] for item in older['items']] == [2]


def test_invalid_time_input_raises_value_error(tmp_path):
    path = _database(tmp_path, [{'id': 1}])
    with pytest.raises(ValueError):
        conversation_log.query(path=path, since='昨天')
    with pytest.raises(ValueError):
        conversation_log.query(path=path, until='2026-13-40T99:99:99')
    with pytest.raises(ValueError):
        conversation_log.query(
            path=path,
            since='2026-12-11T00:00:00',
            until='2026-12-10T00:00:00',
        )


def test_sqlite_url_resolves_database_without_leaking_url(tmp_path, monkeypatch):
    path = _database(tmp_path, [{'id': 1}])
    url = f'sqlite:///{path.as_posix()}'
    monkeypatch.setenv('SQLALCHEMY_DATABASE_URL', url)

    assert conversation_log.resolve_database_path() == path
    data = conversation_log.query()
    assert data['available'] is True
    assert [item['id'] for item in data['items']] == [1]
    assert url not in __import__('json').dumps(data)

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URL', 'sqlite:///data/db.sqlite3')
    assert conversation_log.resolve_database_path() == conversation_log.DEFAULT_PATH

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URL', 'sqlite://')
    assert conversation_log.resolve_database_path() == conversation_log.DEFAULT_PATH

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URL', 'mysql://user:secret@host/db')
    assert conversation_log.resolve_database_path() == conversation_log.DEFAULT_PATH


def test_account_filter_is_documented_when_column_missing(tmp_path):
    path = _database(tmp_path, [{'id': 1}, {'id': 2}])
    data = conversation_log.query(path=path, account='10001')
    assert [item['id'] for item in data['items']] == [2, 1]
    assert data['account_filter']['available'] is False
    assert data['account_filter']['reason'] == conversation_log.ACCOUNT_UNAVAILABLE_REASON
    assert '未做归属推断' in data['account_filter']['message']


def test_missing_db_still_degrades_with_time_filters(tmp_path):
    path = tmp_path / 'missing' / 'db.sqlite3'
    data = conversation_log.query(path=path, since='2026-12-10T00:00:00')
    assert data['available'] is False
    assert data['reason'] == 'db_unavailable'
    assert data['items'] == []


def test_attribution_is_always_unavailable_without_inference(tmp_path):
    path = _database(
        tmp_path,
        [
            {
                'id': 1,
                'time': '2026.12.10 10:00:00',
                'groupid': '555',
                'message': '普通消息',
                'respond': '普通回复',
            }
        ],
    )
    data = conversation_log.query(path=path, account='10001')
    attribution = data['attribution']
    assert attribution['available'] is False
    assert attribution['reason'] == conversation_log.ATTRIBUTION_REASON
    assert '不推断' in attribution['message']
    assert 'assistant_events' in attribution['message']

    missing = conversation_log.query(path=tmp_path / 'missing' / 'db.sqlite3')
    assert missing['attribution'] == attribution
    assert set(data['items'][0]) == {
        'id',
        'time',
        'userid',
        'groupid',
        'message',
        'respond',
        'profile',
        'scope',
    }


def test_combined_filters_and_filtered_pagination(tmp_path):
    path = _database(
        tmp_path,
        [
            {
                'id': 1,
                'time': '2026.12.10 10:00:00',
                'groupid': '555',
                'profile': 'alice',
                'message': 'alpha 项目',
                'respond': 'ok',
            },
            {
                'id': 2,
                'time': '2026.12.10 11:00:00',
                'groupid': '555',
                'profile': 'alice',
                'message': 'alpha 项目',
                'respond': 'ok',
            },
            {
                'id': 3,
                'time': '2026.12.10 11:30:00',
                'groupid': '-1',
                'profile': 'alice',
                'message': 'alpha 项目',
                'respond': 'ok',
            },
            {
                'id': 4,
                'time': '2026.12.10 12:00:00',
                'groupid': '555',
                'profile': 'bob',
                'message': 'alpha 项目',
                'respond': 'ok',
            },
            {
                'id': 5,
                'time': '2026.12.10 13:00:00',
                'groupid': '555',
                'profile': 'alice',
                'message': 'alpha 项目',
                'respond': 'ok',
            },
            {
                'id': 6,
                'time': '2026.12.10 12:30:00',
                'groupid': '555',
                'profile': 'alice',
                'message': 'alpha 交付',
                'respond': 'ok',
            },
        ],
    )
    filters = {
        'path': path,
        'scope': 'group',
        'profile': 'alice',
        'keyword': 'alpha',
        'since': '2026-12-10T10:30:00',
        'until': '2026-12-10T14:00:00',
        'account': '10001',
        'limit': 1,
    }
    first = conversation_log.query(**filters)
    assert [item['id'] for item in first['items']] == [5]
    assert first['account_filter']['available'] is False
    assert first['account_filter']['reason'] == conversation_log.ACCOUNT_UNAVAILABLE_REASON
    assert first['attribution']['available'] is False

    second = conversation_log.query(**filters, before=first['next_before'])
    assert [item['id'] for item in second['items']] == [6]

    third = conversation_log.query(**filters, before=second['next_before'])
    assert [item['id'] for item in third['items']] == [2]
    assert third['next_before'].endswith('|2')
