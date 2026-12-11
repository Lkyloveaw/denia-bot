"""Allow-listed assistant tools.

There is deliberately no shell, no ``eval`` and no filesystem path parameter
here.  A tool is a small schema-validated callable; unknown names are rejected
before a task is queued.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .permissions import ROLE_LEVELS, lookup_role, normalize_role

logger = logging.getLogger(__name__)


class UnknownTool(ValueError):
    """The caller asked for a tool that is not registered."""


def normalize_actor(value) -> str:
    """Backwards-compatible alias for :func:`permissions.normalize_role`."""
    return normalize_role(value)


_STATUS_SCHEMA = {
    'type': 'object',
    'properties': {},
}


def status(_args: dict) -> dict:
    """Take a live server snapshot; imported lazily so tools stay cheap to load."""
    import status_collect

    return status_collect.panel_snapshot()


def _run_status(args: dict) -> dict:
    return status(args)


def _bot_health() -> dict:
    """Read the dashboard health handshake; separated so tests stay offline."""
    import asyncio

    from bot_monitor import Monitor

    return asyncio.run(Monitor().bot_health())


def _queue_counts() -> dict | None:
    try:
        from .store import DEFAULT_PATH, STATUSES, Store

        if not DEFAULT_PATH.exists():
            return {status: 0 for status in STATUSES}
        return Store(DEFAULT_PATH).counts()
    except Exception as error:  # noqa: BLE001 - public status must not fail hard
        logger.warning('助手公共状态读取队列失败：%s', error)
        return None


def public_status(_args: dict) -> dict:
    """Guest-safe summary: connection, uptime, version and queue counts only."""
    import app_version

    try:
        health = _bot_health()
    except Exception as error:  # noqa: BLE001 - health failures degrade to unknown
        logger.warning('助手公共状态读取 Bot 健康失败：%s', error)
        health = {}
    if not isinstance(health, dict):
        health = {}
    connected = health.get('connected')
    if type(connected) is not bool:
        connected = None
    started_at = health.get('started_at')
    uptime = None
    if (
        isinstance(started_at, (int, float))
        and not isinstance(started_at, bool)
        and started_at > 0
    ):
        uptime = max(0, int(time.time() - started_at))
    version = health.get('version')
    if not isinstance(version, str) or not version.strip():
        version = app_version.VERSION
    return {
        'connected': connected,
        'uptime': uptime,
        'version': version.strip(),
        'queue': _queue_counts(),
    }


REGISTRY: dict[str, dict[str, Any]] = {
    'status': {
        'name': 'status',
        'description': '采集机器人所在服务器的 CPU、内存、磁盘与进程快照',
        'parameters': _STATUS_SCHEMA,
        'permission': 'admin',
        'destructive': False,
        'timeout': 10,
        'run': _run_status,
    },
    'public_status': {
        'name': 'public_status',
        'description': '查看 Bot 连接、运行时长、版本与助手队列概况',
        'parameters': _STATUS_SCHEMA,
        'permission': 'guest',
        'destructive': False,
        'timeout': 5,
        'run': public_status,
    },
}


def get_tool(name: str) -> dict[str, Any]:
    if not isinstance(name, str) or name not in REGISTRY:
        raise UnknownTool(f'未知工具：{name}')
    return REGISTRY[name]


def permission_of(tool) -> str:
    """Return the canonical role a tool requires, rejecting broken configs."""
    spec = tool if isinstance(tool, dict) else get_tool(tool)
    role = lookup_role(spec.get('permission'))
    if role is None:
        raise PermissionError('工具权限配置无效')
    return role


def authorize(tool, actor) -> None:
    """Deny the call unless the actor's level reaches the tool's requirement."""
    required = permission_of(tool)
    if ROLE_LEVELS[normalize_role(actor)] < ROLE_LEVELS[required]:
        raise PermissionError(f'当前身份无权使用该工具（需要 {required} 权限）')


def _check_value(value, spec: dict, name: str) -> None:
    kind = spec.get('type')
    if kind == 'integer':
        if type(value) is not int:
            raise ValueError(f'参数 {name} 须为整数')
    elif kind == 'number':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'参数 {name} 须为数字')
    elif kind == 'boolean':
        if type(value) is not bool:
            raise ValueError(f'参数 {name} 须为布尔值')
    elif kind == 'string':
        if not isinstance(value, str):
            raise ValueError(f'参数 {name} 须为字符串')
    elif kind == 'array':
        if not isinstance(value, list):
            raise ValueError(f'参数 {name} 须为数组')
    elif kind == 'object':
        if not isinstance(value, dict):
            raise ValueError(f'参数 {name} 须为对象')
    allowed = spec.get('enum')
    if isinstance(allowed, list) and value not in allowed:
        raise ValueError(f'参数 {name} 不在可选范围内')
    if kind in ('integer', 'number') and not isinstance(value, bool):
        minimum = spec.get('minimum')
        maximum = spec.get('maximum')
        if minimum is not None and value < minimum:
            raise ValueError(f'参数 {name} 不能小于 {minimum}')
        if maximum is not None and value > maximum:
            raise ValueError(f'参数 {name} 不能大于 {maximum}')
    if kind == 'array' and isinstance(spec.get('items'), dict):
        for item in value:
            _check_value(item, spec['items'], name)
    if kind == 'object' and isinstance(spec.get('properties'), dict):
        _check_object(value, spec, name)


def _check_object(value: dict, schema: dict, name: str) -> None:
    properties = schema.get('properties') or {}
    if schema.get('additionalProperties') is False:
        unknown = set(value) - set(properties)
        if unknown:
            raise ValueError(f'未知参数：{", ".join(sorted(unknown))}')
    for key in schema.get('required') or ():
        if key not in value:
            raise ValueError(f'缺少参数：{key}')
    for key, item in value.items():
        spec = properties.get(key)
        if isinstance(spec, dict):
            _check_value(item, spec, f'{name}.{key}' if name else key)


def validate_arguments(tool: dict, args) -> dict:
    """Validate against the tool's JSON-schema subset and return the args object."""
    if not isinstance(args, dict):
        raise ValueError('参数须为对象')
    schema = tool.get('parameters')
    if isinstance(schema, dict):
        _check_object(args, schema, '')
    return args


def execute(
    name: str, args: dict, *, actor: str = 'guest', confirmed: bool = False
) -> Any:
    tool = get_tool(name)
    authorize(tool, actor)
    if tool.get('destructive') and not confirmed:
        raise PermissionError('该工具需要二次确认')
    validate_arguments(tool, args)
    runner: Callable[[dict], Any] = tool['run']
    timeout = tool.get('timeout')
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        return runner(dict(args))
    box: dict[str, Any] = {}
    def run():
        try:
            box['value'] = runner(dict(args))
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
            box['error'] = exc
    thread = threading.Thread(target=run, name=f'assistant-tool-{name}', daemon=True)
    thread.start()
    thread.join(float(timeout))
    if thread.is_alive():
        raise TimeoutError(f'工具执行超时（{timeout} 秒）')
    error = box.get('error')
    if error is not None:
        raise error
    return box.get('value')
