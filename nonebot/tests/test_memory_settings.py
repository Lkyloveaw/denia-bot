import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory_settings

DEFAULTS = {'enabled': True, 'group_limit': 5, 'private_limit': 30}


def test_defaults_when_file_is_missing(tmp_path):
    assert memory_settings.load(tmp_path / 'memory_settings.json') == DEFAULTS


def test_roundtrip_and_atomic_temp_cleanup(tmp_path):
    path = tmp_path / 'memory_settings.json'
    saved = memory_settings.save(
        {'enabled': False, 'group_limit': 12, 'private_limit': 40}, path)

    assert saved == {'enabled': False, 'group_limit': 12, 'private_limit': 40}
    assert memory_settings.load(path) == saved
    assert json.loads(path.read_text(encoding='utf-8')) == saved
    assert sorted(item.name for item in tmp_path.iterdir()) == ['memory_settings.json']


def test_partial_save_fills_defaults(tmp_path):
    path = tmp_path / 'memory_settings.json'
    assert memory_settings.save({'enabled': False}, path) == {
        'enabled': False, 'group_limit': 5, 'private_limit': 30}


@pytest.mark.parametrize('text', ['{broken', '', 'null', '[]'])
def test_corrupt_json_falls_back_to_defaults_without_raising(tmp_path, text):
    path = tmp_path / 'memory_settings.json'
    path.write_text(text, encoding='utf-8')
    assert memory_settings.load(path) == DEFAULTS


def test_invalid_fields_fall_back_per_field_on_load(tmp_path):
    path = tmp_path / 'memory_settings.json'
    path.write_text(json.dumps(
        {'enabled': False, 'group_limit': 0, 'private_limit': 999}), encoding='utf-8')
    assert memory_settings.load(path) == {
        'enabled': False, 'group_limit': 5, 'private_limit': 30}

    path.write_text(json.dumps(
        {'enabled': 'yes', 'group_limit': True, 'private_limit': 20.5}), encoding='utf-8')
    assert memory_settings.load(path) == DEFAULTS


@pytest.mark.parametrize('values', [
    {'group_limit': 0},
    {'group_limit': 201},
    {'group_limit': -1},
    {'group_limit': True},
    {'group_limit': 5.0},
    {'group_limit': '5'},
    {'private_limit': 0},
    {'private_limit': 201},
    {'private_limit': False},
    {'enabled': 1},
    {'enabled': 'true'},
    {'enabled': None},
])
def test_save_rejects_invalid_values(tmp_path, values):
    path = tmp_path / 'memory_settings.json'
    with pytest.raises(ValueError):
        memory_settings.save(values, path)
    assert not path.exists()


def test_save_accepts_limit_boundaries(tmp_path):
    path = tmp_path / 'memory_settings.json'
    assert memory_settings.save(
        {'enabled': False, 'group_limit': 1, 'private_limit': 200}, path) == {
        'enabled': False, 'group_limit': 1, 'private_limit': 200}
    assert memory_settings.load(path)['private_limit'] == 200


def test_failed_save_leaves_existing_file_untouched(tmp_path):
    path = tmp_path / 'memory_settings.json'
    memory_settings.save({'enabled': False, 'group_limit': 12, 'private_limit': 40}, path)
    with pytest.raises(ValueError):
        memory_settings.save({'group_limit': 0}, path)
    assert memory_settings.load(path) == {
        'enabled': False, 'group_limit': 12, 'private_limit': 40}
    assert sorted(item.name for item in tmp_path.iterdir()) == ['memory_settings.json']


def test_defaults_are_not_shared_mutable_state(tmp_path):
    missing = tmp_path / 'missing.json'
    first = memory_settings.load(missing)
    first['enabled'] = False
    first['group_limit'] = 200
    assert memory_settings.load(missing) == DEFAULTS
    assert memory_settings.defaults() == DEFAULTS
    assert memory_settings.defaults() is not memory_settings.defaults()


@pytest.mark.skipif(os.name == 'nt', reason='Windows cannot represent POSIX file modes')
def test_saved_file_is_private(tmp_path):
    path = tmp_path / 'memory_settings.json'
    memory_settings.save(DEFAULTS, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
