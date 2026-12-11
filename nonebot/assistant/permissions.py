"""Canonical assistant roles.

The dashboard queues tasks as ``admin``; chat events are resolved from OneBot's
sender role plus NoneBot's configured superusers.  This module is the single
role allow-list, so :mod:`assistant.tools` no longer keeps a second copy.
"""
from __future__ import annotations

ROLES = ('guest', 'admin', 'owner', 'superuser')
ROLE_LEVELS = {'guest': 0, 'admin': 1, 'owner': 2, 'superuser': 3}

_ROLE_ALIASES = {
    'guest': 'guest',
    'member': 'guest',
    'user': 'guest',
    '群友': 'guest',
    'admin': 'admin',
    'group_admin': 'admin',
    '管理员': 'admin',
    'panel': 'admin',
    'owner': 'owner',
    'master': 'owner',
    '主人': 'owner',
    'superuser': 'superuser',
    'root': 'superuser',
    '超级管理员': 'superuser',
}


def _key(value) -> str | None:
    if not isinstance(value, str):
        return None
    key = ''.join(value.split()).lower()
    return key or None


def normalize_role(value) -> str:
    """Map a role name or alias to the canonical role; unknown values fail closed."""
    return _ROLE_ALIASES.get(_key(value), 'guest')


def lookup_role(value) -> str | None:
    """Return the canonical role, or None when the value is not a known role."""
    return _ROLE_ALIASES.get(_key(value))


def role_level(value) -> int:
    return ROLE_LEVELS[normalize_role(value)]


def event_role(event, *, superusers=None) -> str:
    """Resolve a chat event through :func:`command_policy.event_role`.

    The import is lazy so this module stays importable without a live NoneBot
    driver; any resolution failure fails closed to ``guest``.
    """
    try:
        from command_policy import event_role as policy_event_role
    except Exception:  # pragma: no cover - command_policy ships with the bot
        return 'guest'
    try:
        raw = policy_event_role(event, superusers=superusers)
    except Exception:
        return 'guest'
    return normalize_role(raw)


__all__ = [
    'ROLES',
    'ROLE_LEVELS',
    'event_role',
    'lookup_role',
    'normalize_role',
    'role_level',
]
