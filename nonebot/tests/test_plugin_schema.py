"""`plugin_schema` 的断言测试：catalog、校验、写入与备份。

不 import NoneBot / MuiceBot，也不碰真实 ``.env``：全部用 ``tmp_path``。
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import plugin_schema  # noqa: E402

MANAGED_KEYS = (
    'QUOTE_FIX',
    'PROMPT_GUARD',
    'PROMPT_GUARD_ISOLATE',
    'IMAGE_VISION',
    'IMAGE_MAX_SIDE',
    'IMAGE_MAX_COUNT',
    'NAME_GUARD',
    'NAME_GUARD_TIMEOUT',
    'QUOTE_AT_COUNTS',
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def write_env(tmp_path, text, name='.env'):
    path = tmp_path / name
    path.write_bytes(text.encode('utf-8'))
    return path


def apply_batch(env, updates, *, backup_dir=None, version=None):
    return plugin_schema.apply_batch(
        updates,
        version=plugin_schema.env_version(env) if version is None else version,
        path=env,
        backup_dir=backup_dir if backup_dir is not None else env.parent / 'backups',
    )


def test_catalog_marks_editable_panel_owned_and_unconfigured(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    catalog = plugin_schema.catalog(env)

    assert catalog['available'] is True
    assert catalog['reason'] is None
    assert catalog['version'] == plugin_schema.env_version(env)
    entries = {item['id']: item for item in catalog['plugins']}
    assert set(entries) == {item['id'] for item in plugin_schema.plugin_control.PLUGINS}

    quote_fix = entries['quote_fix']
    assert quote_fix['editable'] is True
    assert quote_fix['fields']['QUOTE_FIX']['type'] == 'bool'
    assert quote_fix['fields']['QUOTE_FIX']['current'] is True
    assert 'panel' not in quote_fix

    weather = entries['weather']
    assert weather['editable'] is False
    assert weather['panel'] == '天气助手'

    reply_guard = entries['reply_guard']
    assert reply_guard['editable'] is False
    assert reply_guard['reason'] == '无可配置参数'


def test_catalog_reports_missing_env(tmp_path):
    catalog = plugin_schema.catalog(tmp_path / 'missing' / '.env')
    assert catalog['available'] is False
    assert catalog['version'] is None
    assert catalog['reason']


def test_apply_batch_updates_bool_and_creates_backup(tmp_path):
    env = write_env(tmp_path, '# 保留这行\nQUOTE_FIX=1\nUNRELATED=abc\n')
    backup_dir = tmp_path / 'backups'

    result = apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}}, backup_dir=backup_dir)

    text = env.read_text(encoding='utf-8')
    assert '# 保留这行\n' in text
    assert 'QUOTE_FIX=0\n' in text
    assert 'UNRELATED=abc\n' in text
    assert result['changed'] == {'quote_fix': ['QUOTE_FIX']}
    assert result['restart_required'] is True
    assert result['version'] == plugin_schema.env_version(env)
    assert result['backup'] is not None
    backup = Path(result['backup'])
    assert backup.exists()
    assert backup.read_bytes() == '# 保留这行\nQUOTE_FIX=1\nUNRELATED=abc\n'.encode()


def test_apply_batch_updates_both_int_fields(tmp_path):
    env = write_env(tmp_path, 'IMAGE_MAX_SIDE=1280\nIMAGE_MAX_COUNT=4\n')

    result = apply_batch(env, {'image_guard': {'IMAGE_MAX_SIDE': 2048, 'IMAGE_MAX_COUNT': 2}})

    text = env.read_text(encoding='utf-8')
    assert 'IMAGE_MAX_SIDE=2048\n' in text
    assert 'IMAGE_MAX_COUNT=2\n' in text
    assert result['changed'] == {'image_guard': ['IMAGE_MAX_SIDE', 'IMAGE_MAX_COUNT']}


def test_apply_batch_updates_float_and_appends_missing(tmp_path):
    env = write_env(tmp_path, 'NAME_GUARD=1')  # 故意没有结尾换行

    result = apply_batch(env, {'name_guard': {'NAME_GUARD_TIMEOUT': 1.5}})

    text = env.read_text(encoding='utf-8')
    assert text.startswith('NAME_GUARD=1\n')
    assert 'NAME_GUARD_TIMEOUT=1.5\n' in text
    assert result['changed'] == {'name_guard': ['NAME_GUARD_TIMEOUT']}


def test_apply_batch_requires_existing_env(tmp_path):
    missing = tmp_path / 'missing' / '.env'
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.apply_batch(
            {'quote_fix': {'QUOTE_FIX': False}},
            version='sha256:whatever',
            path=missing,
            backup_dir=tmp_path / 'backups',
        )


def test_stale_version_is_rejected_without_writing(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    before = env.read_bytes()

    with pytest.raises(plugin_schema.PluginSchemaConflict):
        apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}}, version='sha256:stale')

    assert env.read_bytes() == before


def test_missing_version_is_rejected(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    with pytest.raises(plugin_schema.PluginSchemaConflict):
        plugin_schema.apply_batch(
            {'quote_fix': {'QUOTE_FIX': False}},
            version=None,
            path=env,
            backup_dir=tmp_path / 'backups',
        )


def test_unknown_plugin_and_field_are_rejected():
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('nope', {'QUOTE_FIX': True})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {'NOPE': True})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('weather', {'QUOTE_AT_COUNTS': True})


def test_empty_values_are_rejected():
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {'QUOTE_FIX': None})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('name_guard', {'NAME_GUARD_TIMEOUT': ''})


def test_wrong_types_are_rejected():
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('image_guard', {'IMAGE_MAX_SIDE': True})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('image_guard', {'IMAGE_MAX_SIDE': 1024.0})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {'QUOTE_FIX': 1})
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('name_guard', {'NAME_GUARD_TIMEOUT': '3'})


def test_out_of_range_values_are_rejected():
    for key, value in (
        ('IMAGE_MAX_SIDE', 100),
        ('IMAGE_MAX_SIDE', 5000),
        ('IMAGE_MAX_COUNT', -1),
        ('IMAGE_MAX_COUNT', 11),
    ):
        with pytest.raises(plugin_schema.PluginSchemaError):
            plugin_schema.validate('image_guard', {key: value})

    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('name_guard', {'NAME_GUARD_TIMEOUT': 0.05})
    assert plugin_schema.validate('name_guard', {'NAME_GUARD_TIMEOUT': 0.1}) == {
        'NAME_GUARD_TIMEOUT': 0.1,
    }


def test_env_overrides_are_rejected(monkeypatch):
    monkeypatch.setenv('QUOTE_FIX', '0')
    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {'QUOTE_FIX': True})
    monkeypatch.delenv('QUOTE_FIX')

    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('gate', {'QUOTE_AT_COUNTS': True}, environ={'QUOTE_AT_COUNTS': '0'})


def test_duplicate_managed_key_is_rejected(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\nQUOTE_FIX=0\n')
    before = env.read_bytes()

    with pytest.raises(plugin_schema.PluginSchemaError):
        apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}})

    assert env.read_bytes() == before


def test_batch_is_all_or_nothing(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    backup_dir = tmp_path / 'backups'

    with pytest.raises(plugin_schema.PluginSchemaError):
        apply_batch(
            env,
            {
                'quote_fix': {'QUOTE_FIX': False},
                'image_guard': {'IMAGE_MAX_SIDE': 9999},
            },
            backup_dir=backup_dir,
        )

    assert env.read_bytes() == b'QUOTE_FIX=1\n'
    assert not backup_dir.exists()


def test_concurrent_same_version_allows_only_one_writer(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    version = plugin_schema.env_version(env)
    barrier = __import__('threading').Barrier(2)

    def write(updates):
        barrier.wait()
        try:
            return plugin_schema.apply_batch(
                updates,
                version=version,
                path=env,
                backup_dir=tmp_path / 'backups',
            )
        except plugin_schema.PluginSchemaConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, (
            {'quote_fix': {'QUOTE_FIX': False}},
            {'image_guard': {'IMAGE_MAX_SIDE': 2048}},
        )))

    assert sum(isinstance(item, dict) for item in results) == 1
    assert sum(isinstance(item, plugin_schema.PluginSchemaConflict) for item in results) == 1


def test_noop_writes_nothing_and_skips_backup(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\nIMAGE_MAX_SIDE=1280\n')
    backup_dir = tmp_path / 'backups'
    before = env.read_bytes()

    result = apply_batch(env, {'quote_fix': {'QUOTE_FIX': True}}, backup_dir=backup_dir)

    assert result['changed'] == {}
    assert result['restart_required'] is False
    assert result['backup'] is None
    assert env.read_bytes() == before
    assert not backup_dir.exists()


def test_comments_export_and_crlf_are_preserved(tmp_path):
    env = write_env(
        tmp_path,
        '# 顶部注释\r\nexport QUOTE_FIX=1  # 行尾注释\r\nUNRELATED=abc\r\n',
    )

    apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}})
    text = env.read_bytes().decode('utf-8')

    assert text == '# 顶部注释\r\nexport QUOTE_FIX=0  # 行尾注释\r\nUNRELATED=abc\r\n'
    assert b'\n' not in env.read_bytes().replace(b'\r\n', b'')


def test_append_uses_crlf_style(tmp_path):
    env = write_env(tmp_path, '# 注释\r\nQUOTE_FIX=1\r\n')

    apply_batch(env, {'gate': {'QUOTE_AT_COUNTS': False}})
    raw = env.read_bytes()

    assert b'QUOTE_AT_COUNTS=0\r\n' in raw
    assert b'\n' not in raw.replace(b'\r\n', b'')


def test_backups_are_private_and_pruned(tmp_path):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    backup_dir = tmp_path / 'backups'

    for index in range(7):
        apply_batch(env, {'quote_fix': {'QUOTE_FIX': bool(index % 2)}}, backup_dir=backup_dir)

    backups = sorted(backup_dir.glob('env-*.bak'))
    assert len(backups) == 5
    if os.name != 'nt':
        for backup in backups:
            assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_atomic_failure_keeps_original_file(tmp_path, monkeypatch):
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')
    before = env.read_bytes()

    def fail_replace(src, dst):
        raise OSError('disk full')

    monkeypatch.setattr(plugin_schema.os, 'replace', fail_replace)
    with pytest.raises(OSError):
        apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}})

    assert env.read_bytes() == before
    assert not list(tmp_path.glob('.env.*.tmp'))


# ------------------------------------------------- required / sensitive


import json  # noqa: E402


def _schema_with_secret(required=True, sensitive=True):
    return {
        **plugin_schema.SCHEMAS['quote_fix'],
        'QUOTE_TOKEN': {
            'type': 'str',
            'default': '',
            'label': '访问令牌',
            'description': '测试用敏感参数。',
            'required': required,
            'sensitive': sensitive,
            'reload': 'restart',
        },
    }


def test_catalog_marks_required_sensitive_and_hides_value(tmp_path, monkeypatch):
    monkeypatch.setitem(plugin_schema.SCHEMAS, 'quote_fix', _schema_with_secret())
    monkeypatch.delenv('QUOTE_TOKEN', raising=False)
    env = write_env(tmp_path, 'QUOTE_FIX=1\nQUOTE_TOKEN=supersecret-value\n')

    catalog = plugin_schema.catalog(env)
    entry = next(item for item in catalog['plugins'] if item['id'] == 'quote_fix')
    field = entry['fields']['QUOTE_TOKEN']

    assert field['required'] is True
    assert field['sensitive'] is True
    assert field['current'] is None
    assert field['configured'] is True
    assert 'supersecret-value' not in json.dumps(catalog, ensure_ascii=False)

    missing = write_env(tmp_path, 'QUOTE_FIX=1\n', name='.env.empty')
    entry = next(
        item for item in plugin_schema.catalog(missing)['plugins'] if item['id'] == 'quote_fix'
    )
    assert entry['fields']['QUOTE_TOKEN']['configured'] is False


def test_required_field_rejected_when_absent_everywhere(tmp_path, monkeypatch):
    monkeypatch.setitem(plugin_schema.SCHEMAS, 'quote_fix', _schema_with_secret())
    monkeypatch.delenv('QUOTE_TOKEN', raising=False)
    env = write_env(tmp_path, 'QUOTE_FIX=1\n')

    with pytest.raises(plugin_schema.PluginSchemaError):
        plugin_schema.validate('quote_fix', {'QUOTE_FIX': False}, path=env)

    with pytest.raises(plugin_schema.PluginSchemaError):
        apply_batch(env, {'quote_fix': {'QUOTE_FIX': False}})

    configured = write_env(tmp_path, 'QUOTE_FIX=1\nQUOTE_TOKEN=present\n')
    assert plugin_schema.validate('quote_fix', {'QUOTE_FIX': False}, path=configured) == {
        'QUOTE_FIX': False,
    }
    assert plugin_schema.validate(
        'quote_fix', {'QUOTE_TOKEN': 'new-token'}, path=env
    ) == {'QUOTE_TOKEN': 'new-token'}


def test_sensitive_value_is_written_but_never_echoed(tmp_path, monkeypatch):
    monkeypatch.setitem(plugin_schema.SCHEMAS, 'quote_fix', _schema_with_secret())
    monkeypatch.delenv('QUOTE_TOKEN', raising=False)
    env = write_env(tmp_path, 'QUOTE_FIX=1\nQUOTE_TOKEN=old-token\n')

    result = apply_batch(env, {'quote_fix': {'QUOTE_TOKEN': 'new-token'}})

    assert result['changed'] == {'quote_fix': ['QUOTE_TOKEN']}
    assert 'new-token' not in json.dumps(result, ensure_ascii=False)
    assert 'old-token' not in json.dumps(result, ensure_ascii=False)
    assert b'QUOTE_TOKEN=new-token\n' in env.read_bytes()
