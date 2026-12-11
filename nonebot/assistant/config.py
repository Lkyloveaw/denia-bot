"""Validated environment-backed limits for the assistant queue.

Only the three safety caps live here: queue depth, concurrent execution and the
daily task budget.  The environment names are ``ASSISTANT_MAX_QUEUED``,
``ASSISTANT_MAX_RUNNING`` and ``ASSISTANT_DAILY_CAP``; invalid values fall back
to the documented default instead of disabling the queue or crashing the panel.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping

log = logging.getLogger(__name__)

DEFAULT_MAX_QUEUED = 32
DEFAULT_MAX_RUNNING = 1
DEFAULT_DAILY_CAP = 200

_BOUNDS = {
    'max_queued': (1, 500),
    'max_running': (1, 10),
    'daily_cap': (1, 10000),
}
_ENV_PREFIX = 'ASSISTANT_'


def _read_int(source: Mapping[str, str], name: str, default: int) -> int:
    env_name = _ENV_PREFIX + name.upper()
    raw = source.get(env_name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        log.warning('助手配置 %s=%r 不是整数，使用默认值 %s', env_name, raw, default)
        return default
    low, high = _BOUNDS[name]
    if not low <= value <= high:
        log.warning(
            '助手配置 %s=%s 超出范围 %s..%s，使用默认值 %s',
            env_name, value, low, high, default,
        )
        return default
    return value


@dataclass
class AssistantConfig:
    """Runtime task caps; mutable so tests and reloads can replace it."""

    max_queued: int = DEFAULT_MAX_QUEUED
    max_running: int = DEFAULT_MAX_RUNNING
    daily_cap: int = DEFAULT_DAILY_CAP

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> 'AssistantConfig':
        source = os.environ if env is None else env
        return cls(
            max_queued=_read_int(source, 'max_queued', DEFAULT_MAX_QUEUED),
            max_running=_read_int(source, 'max_running', DEFAULT_MAX_RUNNING),
            daily_cap=_read_int(source, 'daily_cap', DEFAULT_DAILY_CAP),
        )


__all__ = [
    'AssistantConfig',
    'DEFAULT_DAILY_CAP',
    'DEFAULT_MAX_QUEUED',
    'DEFAULT_MAX_RUNNING',
]
