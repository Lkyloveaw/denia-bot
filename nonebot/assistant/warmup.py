"""Pure helpers for assistant warmup target selection.

The module must stay importable without NoneBot: the bot plugin adds delivery,
while the rules here (quiet hours, probability, target exclusion) are ordinary
functions that tests can exercise offline.
"""
from __future__ import annotations

import random
import time

ATTEMPT_INTERVAL = 1800.0
START_DELAY = 60.0
WARMUP_MESSAGE = '最近怎么样？在忙什么呢？'


def _minutes(value) -> int | None:
    """Parse HH:MM into minutes since midnight; invalid values yield None."""
    if not isinstance(value, str):
        return None
    parts = value.split(':')
    if len(parts) != 2:
        return None
    hour, minute = parts
    if len(hour) != 2 or len(minute) != 2:
        return None
    if not (hour.isascii() and hour.isdigit() and minute.isascii() and minute.isdigit()):
        return None
    hour, minute = int(hour), int(minute)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def in_quiet_hours(config, now=None) -> bool:
    """Whether local time is inside the configured quiet window."""
    if not isinstance(config, dict):
        return False
    start = _minutes(config.get('quiet_start'))
    end = _minutes(config.get('quiet_end'))
    if start is None or end is None or start == end:
        return False
    stamp = time.time() if now is None else now
    try:
        local = time.localtime(stamp)
    except (OSError, OverflowError, TypeError, ValueError):
        return False
    current = local.tm_hour * 60 + local.tm_min
    if start < end:
        return start <= current < end
    return current >= start or current < end


def _clean_owners(owners) -> set[str]:
    if isinstance(owners, str):
        owners = (owners,)
    cleaned = set()
    for value in owners or ():
        text = str(value)
        if text.isascii() and text.isdigit():
            cleaned.add(text)
    return cleaned


def select_target(config, owners, attempted, rng=None) -> tuple[str, str] | None:
    """Pick one target for this cycle, or None when muted/exhausted.

    A single random roll gates the whole cycle.  Targets already attempted
    today (successful or failed) are excluded; the daily cap is the caller's
    job because it counts successful sends only.
    """
    if not isinstance(config, dict) or not config.get('enabled'):
        return None
    probability = config.get('probability')
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        return None
    if not probability > 0:
        return None
    rng = random if rng is None else rng
    if rng.random() >= probability:
        return None

    candidates: set[tuple[str, str]] = set()
    groups = config.get('groups')
    if isinstance(groups, (list, tuple)):
        for group in groups:
            if isinstance(group, str) and group:
                candidates.add(('group', group))
    if config.get('private') is True:
        for owner in _clean_owners(owners):
            candidates.add(('private', owner))
    candidates -= set(attempted or ())
    if not candidates:
        return None
    return rng.choice(sorted(candidates))
