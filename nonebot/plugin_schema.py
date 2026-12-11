"""面板可编辑的插件参数：schema、校验与安全的 ``.env`` 写入。

每个白名单插件在自己的纯逻辑模块里用 ``SCHEMA`` 声明参数：
类型、默认值、界面文案和生效方式。这里只做聚合，不 import ``plugins.*``，
所以面板启动不依赖 NoneBot / MuiceBot 的运行时。

写入沿用 ``.env`` 原文：只替换参数值，注释、无关行、``export`` 前缀和
CRLF/LF 都保留；改文件前先备份，临时文件 fsync 后再原子替换。
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gate_logic
import image_logic
import name_guard_logic
import plugin_control
import prompt_logic
import quote_logic

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / '.env'
BACKUP_DIR = ROOT / 'data' / 'backups'

SCHEMAS = {
    'quote_fix': quote_logic.SCHEMA,
    'prompt_guard': prompt_logic.SCHEMA,
    'image_guard': image_logic.SCHEMA,
    'name_guard': name_guard_logic.SCHEMA,
    'gate': gate_logic.SCHEMA,
}

#: 这些插件的配置已经在各自面板里，参数 schema 不再重复暴露。
PANEL_OWNED = {
    'weather': '天气助手',
    'media_parser': '链接解析',
    'bilibili': 'B站动态',
    'statuscard': '状态卡',
    'disaster_warning': '灾害预警',
    'epic_free': 'Epic 喜加一',
    'game_events': '游戏活动',
    'meme': '表情包',
    'memory': '用户记忆',
    'group_topics': '群聊话题',
    'superusers': '超级管理员',
    'master_aware': '主人识别',
    'model_pref': '模型设置',
    'gsuid': 'GenshinUID 配置',
    'token_usage': 'Token 消耗',
}

_BACKUP_LIMIT = 5
_WRITE_LOCK = threading.Lock()
_ENV_LINE = re.compile(r'^([ \t]*(?:export[ \t]+)?)([A-Za-z_][A-Za-z0-9_]*)([ \t]*=[ \t]*)(.*)$')
_TRAILING_COMMENT = re.compile(r'[ \t]+#.*$')
_TRUE_WORDS = frozenset({'1', 'true', 'yes', 'on', '是', '开'})
# 与 plugins/*.py 的 `_flag` 保持同一组关掉的写法；不在里面的值都按开处理。
_FALSE_WORDS = frozenset({'0', 'false', 'no', 'off', '关'})
_MISSING = object()


def _serialized(func):
    def wrapper(*args, **kwargs):
        with _WRITE_LOCK:
            return func(*args, **kwargs)
    return wrapper


class PluginSchemaError(ValueError):
    """参数不合法，或者当前不允许写入。"""


class PluginSchemaConflict(PluginSchemaError):
    """``.env`` 在读取后又被改过，调用方需要刷新重试。"""


def _env_path(path: str | Path | None = None) -> Path:
    return Path(path) if path is not None else ENV_PATH


def _backups(backup_dir: str | Path | None = None) -> Path:
    return Path(backup_dir) if backup_dir is not None else BACKUP_DIR


def env_version(path: str | Path | None = None) -> str | None:
    """``.env`` 原始字节的摘要；文件不存在时返回 None。"""
    target = _env_path(path)
    try:
        raw = target.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return None
    return 'sha256:' + hashlib.sha256(raw).hexdigest()



def _spec_bool(spec: dict, key: str) -> bool:
    return spec.get(key) is True


def _public_field(spec: dict, *, current, present: bool) -> dict:
    """catalog 里的字段视图；敏感值永远不出现。"""
    sensitive = _spec_bool(spec, 'sensitive')
    view = {
        **spec,
        'required': _spec_bool(spec, 'required'),
        'sensitive': sensitive,
    }
    if sensitive:
        view['current'] = None
        view['configured'] = bool(present)
    else:
        view['current'] = current if present else spec.get('default')
    return view


def _env_values(target: Path) -> dict[str, str]:
    try:
        raw = target.read_bytes()
    except OSError:
        return {}
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return {}
    values = {}
    managed = {key for fields in SCHEMAS.values() for key in fields}
    for line in text.splitlines():
        content, _ = _split_ending(line)
        match = _ENV_LINE.match(content)
        if not match:
            continue
        key = match.group(2)
        if key in managed:
            values[key] = _strip_comment(match.group(4)).strip()
    return values


def catalog(path: str | Path | None = None) -> dict:
    """返回白名单插件的参数 schema；不可编辑的插件说明归属或原因。"""
    version = env_version(path)
    plugins = []
    for item in plugin_control.PLUGINS:
        plugin_id = item['id']
        entry = {
            'id': plugin_id,
            'label': item.get('label', ''),
            'description': item.get('description', ''),
        }
        fields = SCHEMAS.get(plugin_id)
        if fields is not None:
            current = _env_values(_env_path(path))
            entry['editable'] = True
            entry['fields'] = {}
            for key, spec in fields.items():
                parsed = (
                    _parse_value(spec, current[key])
                    if key in current
                    else _MISSING
                )
                entry['fields'][key] = _public_field(
                    spec,
                    current=parsed,
                    present=parsed is not _MISSING,
                )
        elif plugin_id in PANEL_OWNED:
            entry['editable'] = False
            entry['panel'] = PANEL_OWNED[plugin_id]
        else:
            entry['editable'] = False
            entry['reason'] = '无可配置参数'
        plugins.append(entry)
    return {
        'available': version is not None,
        'reason': None if version is not None else '.env 不存在，无法保存参数',
        'version': version,
        'plugins': plugins,
    }


def validate(
    plugin_id: str,
    values: Mapping[str, Any],
    *,
    environ: Mapping[str, str] | None = None,
    path: str | Path | None = None,
) -> dict:
    """校验一个插件的参数，返回规范化后的值；整体失败则不返回部分结果。

    ``required`` 参数必须在本批值、进程环境或现有 ``.env`` 中至少出现一次；
    未标记 ``required`` 的字段保持原有可选行为。
    """
    fields = SCHEMAS.get(plugin_id)
    if fields is None:
        if plugin_id in PANEL_OWNED:
            raise PluginSchemaError(
                f'{plugin_id} 由「{PANEL_OWNED[plugin_id]}」面板管理，不能通过 .env 修改'
            )
        raise PluginSchemaError(f'未知插件：{plugin_id}')
    if not isinstance(values, Mapping) or not values:
        raise PluginSchemaError('没有要保存的参数')

    stored = None
    for key, spec in fields.items():
        if not _spec_bool(spec, 'required') or key in values:
            continue
        if str(os.environ.get(key, '') or '').strip():
            continue
        if environ is not None and str(environ.get(key, '') or '').strip():
            continue
        if stored is None:
            stored = _env_values(_env_path(path))
        if str(stored.get(key, '') or '').strip():
            continue
        raise PluginSchemaError(f'参数 {key} 为必填')

    checked = {}
    for key, value in values.items():
        spec = fields.get(key)
        if spec is None:
            raise PluginSchemaError(f'插件 {plugin_id} 没有参数 {key}')
        if key in os.environ or (environ is not None and key in environ):
            raise PluginSchemaError(f'参数 {key} 已在进程环境中设置，请先移除该环境变量')
        checked[key] = _check_value(key, spec, value)
    return checked


def _check_value(key: str, spec: dict, value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise PluginSchemaError(f'参数 {key} 不能为空')

    kind = spec['type']
    if kind == 'bool':
        if type(value) is not bool:
            raise PluginSchemaError(f'参数 {key} 需要布尔值')
        result = value
    elif kind == 'int':
        if isinstance(value, bool) or type(value) is not int:
            raise PluginSchemaError(f'参数 {key} 需要整数，布尔值不算')
        result = value
    elif kind == 'float':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PluginSchemaError(f'参数 {key} 需要数字')
        result = float(value)
    elif kind == 'str':
        if not isinstance(value, str):
            raise PluginSchemaError(f'参数 {key} 需要文本')
        result = value
    else:
        raise PluginSchemaError(f'参数 {key} 的类型未知：{kind}')

    options = spec.get('options')
    if options is not None and result not in options:
        raise PluginSchemaError(f'参数 {key} 只能是：{", ".join(map(str, options))}')

    low = spec.get('min')
    high = spec.get('max')
    if low is not None and result < low:
        raise PluginSchemaError(f'参数 {key} 不能小于 {low}')
    if high is not None and result > high:
        raise PluginSchemaError(f'参数 {key} 不能大于 {high}')
    return result


@_serialized
def apply_batch(
    updates: Mapping[str, Mapping[str, Any]],
    *,
    version: str | None = None,
    path: str | Path | None = None,
    backup_dir: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict:
    """整批校验后写入 ``.env``；失败时原文件不变。"""
    if not isinstance(updates, Mapping) or not updates:
        raise PluginSchemaError('没有要保存的参数')

    checked = {}
    for plugin_id, values in updates.items():
        checked[plugin_id] = validate(plugin_id, values, environ=environ, path=path)

    target = _env_path(path)
    if not target.is_file():
        raise PluginSchemaError('.env 不存在，无法保存参数')
    current_version = env_version(target)
    if version is None or version != current_version:
        raise PluginSchemaConflict('配置已变化，请刷新后重新保存')

    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise PluginSchemaError('.env 无法读取') from exc

    wanted = {}
    for plugin_id, values in checked.items():
        for key, value in values.items():
            if key in wanted:
                raise PluginSchemaError(f'参数 {key} 重复')
            wanted[key] = (plugin_id, SCHEMAS[plugin_id][key], value)
    managed_keys = {key for fields in SCHEMAS.values() for key in fields}

    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise PluginSchemaError('.env 不是 UTF-8 文本') from exc

    bom = ''
    if text.startswith('\ufeff'):
        bom, text = '\ufeff', text[1:]
    newline = '\r\n' if b'\r\n' in raw else '\n'
    lines = text.splitlines(keepends=True)

    seen = {}
    seen_managed = set()
    current = {}
    for index, line in enumerate(lines):
        content, _ = _split_ending(line)
        match = _ENV_LINE.match(content)
        if not match:
            continue
        key = match.group(2)
        if key not in managed_keys:
            continue
        if key in seen_managed:
            raise PluginSchemaError(f'参数 {key} 在 .env 中出现了多次，请先手工合并')
        seen_managed.add(key)
        if key not in wanted:
            continue
        seen[key] = index
        current[key] = _parse_value(wanted[key][1], _strip_comment(match.group(4)).strip())

    changed_keys = []
    missing = []
    for key, (_, spec, value) in wanted.items():
        if key not in seen:
            missing.append(key)
        elif current[key] is _MISSING or current[key] != value:
            changed_keys.append(key)
            lines[seen[key]] = _replace_line(lines[seen[key]], spec, value)

    if not changed_keys and not missing:
        return {
            'version': current_version,
            'changed': {},
            'restart_required': False,
            'backup': None,
        }

    changed_keys.extend(missing)
    changed = {}
    for plugin_id, values in checked.items():
        keys = [key for key in values if key in changed_keys]
        if keys:
            changed[plugin_id] = keys

    if missing:
        if lines and not lines[-1].endswith(('\n', '\r')):
            lines[-1] += newline
        for key in missing:
            _, spec, value = wanted[key]
            lines.append(f'{key}={_serialize(spec, value)}{newline}')

    backup = _write_backup(raw, _backups(backup_dir))
    _write_atomic(target, (bom + ''.join(lines)).encode('utf-8'))
    return {
        'version': env_version(target),
        'changed': changed,
        'restart_required': True,
        'backup': str(backup),
    }


def _split_ending(line: str) -> tuple[str, str]:
    if line.endswith('\r\n'):
        return line[:-2], '\r\n'
    if line.endswith('\n'):
        return line[:-1], '\n'
    if line.endswith('\r'):
        return line[:-1], '\r'
    return line, ''


def _strip_comment(value: str) -> str:
    match = _TRAILING_COMMENT.search(value)
    return value[:match.start()] if match else value


def _with_comment(new_value: str, old_text: str) -> str:
    match = _TRAILING_COMMENT.search(old_text)
    if match:
        return new_value + old_text[match.start():]
    stripped = old_text.strip()
    if stripped.startswith('#'):
        return f'{new_value} {stripped}'
    return new_value


def _replace_line(line: str, spec: dict, value: Any) -> str:
    content, ending = _split_ending(line)
    match = _ENV_LINE.match(content)
    if not match:  # 上一轮已经确认能匹配，正常不会走到这里
        return line
    return (
        match.group(1) + match.group(2) + match.group(3)
        + _with_comment(_serialize(spec, value), match.group(4)) + ending
    )


def _parse_value(spec: dict, text: str) -> Any:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in '"\'':
        text = text[1:-1]
    if not text:
        return _MISSING
    kind = spec['type']
    if kind == 'bool':
        lowered = text.lower()
        if lowered in _TRUE_WORDS:
            return True
        if lowered in _FALSE_WORDS:
            return False
        return _MISSING
    if kind == 'int':
        try:
            return int(text)
        except ValueError:
            return _MISSING
    if kind == 'float':
        try:
            return float(text)
        except ValueError:
            return _MISSING
    if kind == 'str':
        return text
    return _MISSING


def _serialize(spec: dict, value: Any) -> str:
    kind = spec['type']
    if kind == 'bool':
        return '1' if value else '0'
    if kind == 'float':
        return repr(float(value))
    return str(value)


def _write_backup(raw: bytes, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path = directory / f'env-{stamp}.bak'
    suffix = 0
    while path.exists():
        suffix += 1
        path = directory / f'env-{stamp}-{suffix}.bak'

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags, 0o600)
    try:
        _write_all(fd, raw)
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            path.unlink()
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    _prune_backups(directory)
    return path


def _prune_backups(directory: Path) -> None:
    items = []
    for path in directory.glob('env-*.bak'):
        try:
            items.append((path.stat().st_mtime_ns, path.name, path))
        except OSError:
            continue
    items.sort(reverse=True)
    for _, _, path in items[_BACKUP_LIMIT:]:
        try:
            path.unlink()
        except OSError:
            pass


def _write_atomic(target: Path, data: bytes) -> None:
    fd, name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=str(target.parent))
    temp = Path(name)
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(temp, 0o600)
        os.replace(temp, target)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError('写入 .env 失败')
        view = view[written:]
