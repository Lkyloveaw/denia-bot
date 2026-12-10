import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory_logic as memory

OLD_SCHEMA = '''
CREATE TABLE memory_users (user_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, text));
'''


def _make_old_db(path):
    with sqlite3.connect(path) as con:
        con.executescript(OLD_SCHEMA)
        con.execute("INSERT INTO memories(user_id,text,source) "
                    "VALUES('1','用户喜欢喝咖啡','private')")
        con.execute("INSERT INTO memories(user_id,text,source) "
                    "VALUES('2','其他人喜欢跑步','group')")


def _columns(path):
    with sqlite3.connect(path) as con:
        return [row[1] for row in con.execute('PRAGMA table_info(memories)')]


def _user_version(path):
    with sqlite3.connect(path) as con:
        return con.execute('PRAGMA user_version').fetchone()[0]


def _indexes(path):
    with sqlite3.connect(path) as con:
        return {row[1] for row in con.execute('PRAGMA index_list(memories)')}


def test_old_schema_migrates_and_backfills_defaults(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    _make_old_db(db)

    row = memory.list_memories(db, '1')[0]

    assert row['text'] == '用户喜欢喝咖啡'
    assert row['source'] == 'private'
    assert row['kind'] == 'fact'
    assert row['scope_id'] == ''
    assert row['confidence'] == 0.8
    assert memory.list_memories(db, '2')[0]['text'] == '其他人喜欢跑步'
    assert _user_version(db) == 2
    assert {'memories_user_scope_kind'} <= _indexes(db)

    # Column defaults also cover rows inserted by older code after migration.
    with sqlite3.connect(db) as con:
        con.execute("INSERT INTO memories(user_id,text,source) "
                    "VALUES('3','用户喜欢音乐','group')")
    new_row = memory.list_memories(db, '3')[0]
    assert (new_row['kind'], new_row['scope_id'], new_row['confidence']) == ('fact', '', 0.8)


def test_migration_is_idempotent_and_preserves_existing_metadata(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    memory.list_memories(db, '1')
    assert memory.store(db, '1', ['用户喜欢咖啡'], 'private', 0,
                        kind='impression', scope_id='12345', confidence=0.42) == 1

    memory.list_memories(db, '1')
    with sqlite3.connect(db) as con:
        con.execute('PRAGMA user_version=1')
    memory.list_memories(db, '1')

    columns = _columns(db)
    assert columns.count('kind') == 1
    assert columns.count('scope_id') == 1
    assert columns.count('confidence') == 1
    assert _user_version(db) == 2
    row = memory.list_memories(db, '1')[0]
    assert (row['kind'], row['scope_id'], row['confidence']) == ('impression', '12345', 0.42)


def test_new_rows_derive_defaults_from_source(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    memory.store(db, '1', ['用户喜欢咖啡'], 'private', 0)
    memory.store(db, '1', ['用户喜欢跑步'], 'group', 0)

    by_text = {row['text']: row for row in memory.list_memories(db, '1')}
    assert (by_text['用户喜欢咖啡']['kind'], by_text['用户喜欢咖啡']['scope_id'],
            by_text['用户喜欢咖啡']['confidence']) == ('fact', 'private', 0.8)
    assert (by_text['用户喜欢跑步']['kind'], by_text['用户喜欢跑步']['scope_id'],
            by_text['用户喜欢跑步']['confidence']) == ('fact', '', 0.8)


def test_store_recall_and_describe_expose_v2_fields(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    memory.store(db, '1', ['用户喜欢咖啡'], 'private', 0,
                 kind='impression', scope_id='12345', confidence=0.42)
    row = memory.list_memories(db, '1')[0]
    memory.set_vector(db, '1', row['id'], row['text'], [1.0, 0.0])

    recalled = memory.recall(db, '1', [1.0, 0.0], '咖啡')
    assert (recalled[0]['kind'], recalled[0]['scope_id'], recalled[0]['confidence']) == \
        ('impression', '12345', 0.42)
    assert 'vector' not in recalled[0]

    described = memory.describe_user(db, '1')['memories'][0]
    assert (described['kind'], described['scope_id'], described['confidence']) == \
        ('impression', '12345', 0.42)


def test_apply_facts_accepts_call_and_item_metadata(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    outcomes = memory.apply_facts(
        db, '1', 'private', 0,
        [
            {'action': 'save', 'text': '用户喜欢咖啡', 'vector': [1.0, 0.0],
             'links': [], 'allowed': []},
            {'action': 'save', 'text': '用户最近压力很大', 'vector': [0.0, 1.0],
             'kind': 'impression', 'scope_id': '12345', 'confidence': 0.35,
             'links': [], 'allowed': []},
        ],
        event_id='e1', kind='fact', scope_id='private', confidence=0.7)

    assert [item['status'] for item in outcomes] == ['saved', 'saved']
    by_text = {row['text']: row for row in memory.list_memories(db, '1')}
    assert (by_text['用户喜欢咖啡']['kind'], by_text['用户喜欢咖啡']['scope_id'],
            by_text['用户喜欢咖啡']['confidence']) == ('fact', 'private', 0.7)
    assert (by_text['用户最近压力很大']['kind'], by_text['用户最近压力很大']['scope_id'],
            by_text['用户最近压力很大']['confidence']) == ('impression', '12345', 0.35)


def test_set_memory_meta_validates_and_updates(tmp_path):
    db = tmp_path / 'memory.sqlite3'
    memory.store(db, '1', ['用户喜欢咖啡'], 'private', 0)
    memory_id = memory.list_memories(db, '1')[0]['id']

    assert memory.set_memory_meta(db, '1', memory_id, kind='impression',
                                  scope_id='98765', confidence=0.3)
    row = memory.list_memories(db, '1')[0]
    assert (row['kind'], row['scope_id'], row['confidence']) == ('impression', '98765', 0.3)

    invalid = [
        {'kind': 'bogus', 'scope_id': '98765', 'confidence': 0.3},
        {'kind': None, 'scope_id': '98765', 'confidence': 0.3},
        {'kind': 'fact', 'scope_id': 'bad scope', 'confidence': 0.3},
        {'kind': 'fact', 'scope_id': 123, 'confidence': 0.3},
        {'kind': 'fact', 'scope_id': None, 'confidence': 0.3},
        {'kind': 'fact', 'scope_id': '98765', 'confidence': -0.01},
        {'kind': 'fact', 'scope_id': '98765', 'confidence': 1.01},
        {'kind': 'fact', 'scope_id': '98765', 'confidence': True},
        {'kind': 'fact', 'scope_id': '98765', 'confidence': '0.3'},
        {'kind': 'fact', 'scope_id': '98765', 'confidence': float('nan')},
    ]
    for kwargs in invalid:
        assert memory.set_memory_meta(db, '1', memory_id, **kwargs) is False

    assert memory.list_memories(db, '1')[0] == row
    assert memory.set_memory_meta(db, '1', 'abc', kind='fact',
                                  scope_id='', confidence=0.8) is False
    assert memory.set_memory_meta(db, '2', memory_id, kind='fact',
                                  scope_id='', confidence=0.8) is False


def test_source_limits_scope_capacity_and_apply(tmp_path, monkeypatch):
    db = tmp_path / 'memory.sqlite3'
    memory.store(db, '1', ['用户喜欢咖啡', '用户喜欢茶'], 'private', 0)
    memory.store(db, '1', ['群友喜欢猫'], 'group', 0)
    with monkeypatch.context() as patch:
        patch.setattr(memory.memory_settings, 'load',
                      lambda: {'enabled': True, 'group_limit': 1, 'private_limit': 2})
        inspected = memory.inspect_facts(db, '1', ['用户喜欢牛奶'], [[1.0, 0.0]],
                                         source='private')
        assert inspected[0]['capacity'] is True
        group = memory.inspect_facts(db, '1', ['群友喜欢狗'], [[1.0, 0.0]], source='group')
        assert group[0]['capacity'] is True
        result = memory.apply_facts(
            db, '1', 'private', memory.revision(db, '1'),
            [{'action': 'save', 'text': '用户喜欢牛奶', 'vector': [1.0, 0.0]}],
        )
        assert result[0]['status'] == 'capacity'
        assert len(memory.list_memories(db, '1')) == 3


def test_global_switch_reads_panel_settings(monkeypatch):
    monkeypatch.setattr(memory.memory_settings, 'load',
                        lambda: {'enabled': False, 'group_limit': 5, 'private_limit': 30})
    assert memory.globally_enabled() is False
    monkeypatch.setattr(memory.memory_settings, 'load',
                        lambda: {'enabled': True, 'group_limit': 5, 'private_limit': 30})
    assert memory.globally_enabled() is True
