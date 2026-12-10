"""Bot-wide memory limits stored as atomic JSON.

The bot and the panel share ``data/memory_settings.json``: the file is small,
human-readable, and read again on each use, so a save needs no restart. Writes
go through a same-directory temp file, fsync, and ``os.replace`` so a crash
never leaves a truncated file behind.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent / 'data' / 'memory_settings.json'
MIN_LIMIT = 1
MAX_LIMIT = 200
DEFAULTS = {
    'enabled': True,
    'group_limit': 5,
    'private_limit': 30,
}


def defaults():
    """Return a fresh copy so callers can never mutate the module default."""
    return dict(DEFAULTS)


def _load_bool(value, fallback):
    return value if isinstance(value, bool) else fallback


def _load_limit(value, fallback):
    if isinstance(value, bool) or not isinstance(value, int):
        return fallback
    return value if MIN_LIMIT <= value <= MAX_LIMIT else fallback


def _bool(value, name):
    if not isinstance(value, bool):
        raise ValueError(f'{name} 必须是布尔值')
    return value


def _limit(value, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f'{name} 必须是整数')
    if not MIN_LIMIT <= value <= MAX_LIMIT:
        raise ValueError(f'{name} 须在 {MIN_LIMIT} 到 {MAX_LIMIT} 之间')
    return value


def validate(values):
    """Validate a settings mapping strictly; missing keys take defaults."""
    if not isinstance(values, dict):
        raise ValueError('记忆设置必须是对象')
    return {
        'enabled': _bool(values.get('enabled', DEFAULTS['enabled']), 'enabled'),
        'group_limit': _limit(values.get('group_limit', DEFAULTS['group_limit']), 'group_limit'),
        'private_limit': _limit(values.get('private_limit', DEFAULTS['private_limit']),
                                'private_limit'),
    }


def load(path=None):
    """Read settings, falling back to defaults for missing or corrupt data."""
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw_text = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        return defaults()
    except (OSError, ValueError) as exc:
        log.warning('记忆设置读取失败：%s', exc)
        return defaults()
    try:
        raw = json.loads(raw_text)
    except (ValueError, TypeError) as exc:
        log.warning('记忆设置不是合法 JSON：%s', exc)
        return defaults()
    if not isinstance(raw, dict):
        log.warning('记忆设置必须是 JSON 对象')
        return defaults()
    current = defaults()
    if 'enabled' in raw:
        if not isinstance(raw['enabled'], bool):
            log.warning('记忆设置 enabled 必须是布尔值，使用默认值')
        current['enabled'] = _load_bool(raw['enabled'], current['enabled'])
    for name in ('group_limit', 'private_limit'):
        if name not in raw:
            continue
        value = raw[name]
        if isinstance(value, bool) or not isinstance(value, int):
            log.warning('记忆设置 %s 必须是整数，使用默认值', name)
        elif not MIN_LIMIT <= value <= MAX_LIMIT:
            log.warning('记忆设置 %s 须在 %s 到 %s 之间，使用默认值', name,
                        MIN_LIMIT, MAX_LIMIT)
        current[name] = _load_limit(value, current[name])
    return current


def save(values, path=None):
    """Validate and atomically persist settings, returning the stored mapping."""
    target = Path(path) if path is not None else DEFAULT_PATH
    data = validate(values)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f'.{target.name}.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
            out.write('\n')
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, target)
        _fsync_dir(target.parent)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return data


def _fsync_dir(directory):
    """Best-effort directory fsync; Windows cannot open directories this way."""
    if os.name == 'nt':
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
