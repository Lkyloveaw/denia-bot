"""每日媒体图片预算：按本地日历日计数，跨日自动归零，并记录每会话用量。

状态只落一个 JSON（默认 `data/media_budget.json`）：`{"day", "used", "scopes"}`。
`used` 是当天的部署总量，`scopes` 是同一会话当天的用量（键形如
`group:<群号>` / `private:<用户号>`）。旧版只有 `{"day", "used"}` 的文件仍可读取，
视为还没有会话计数。写入走临时文件 + fsync + `os.replace`，并把文件权限收紧到
0600；读取失败、字段损坏或日期不是今天时一律按 0 处理，坏文件不会把当日预算放大：
`scopes` 字段整体损坏时会话额度按「不可用」处理（拒绝会话计费），不会悄悄归零重开。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent / 'data' / 'media_budget.json'
DEFAULT_LIMIT = 100
#: 单个会话每天的图片上限。即使部署总量还有余量，也不会让一个群/一个人刷爆。
DEFAULT_SESSION_LIMIT = 20

#: 同一进程内串行化读改写；单部署只有一个预算文件，无需按路径分锁。
_LOCK = threading.Lock()


def _day(stamp: float) -> str:
    return time.strftime('%Y-%m-%d', time.localtime(stamp))


def _positive_int(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return max(number, 0)


def _scope_key(scope: Any) -> str | None:
    """规范化会话键；空值返回 None（表示这次调用只走部署总量）。"""
    if scope is None:
        return None
    key = str(scope).strip()
    return key or None


def _reset_at(stamp: float) -> str:
    """本地时间的下一个零点，ISO 形式（不含时区偏移）。"""
    local = time.localtime(stamp)
    tomorrow = date(local.tm_year, local.tm_mon, local.tm_mday) + timedelta(days=1)
    return tomorrow.isoformat() + 'T00:00:00'


def _read_scopes(raw: dict, target: Path, session_limit: int) -> dict[str, int] | None:
    """读取会话计数；返回 None 表示字段损坏、会话额度不可信。

    旧版 `{day, used}` 没有 `scopes` 键，属于正常的历史状态，按空计数处理。
    每个计数都夹到 0..session_limit；无效/负数计数按「已用尽」处理，
    保证坏文件不会把某个会话的可用额度放大。
    """
    if 'scopes' not in raw:
        return {}
    scopes = raw.get('scopes')
    if not isinstance(scopes, dict):
        logger.warning('媒体预算 scopes 字段无效，会话预算按不可用处理：%s', target)
        return None
    cleaned: dict[str, int] = {}
    for key, value in scopes.items():
        if not isinstance(key, str) or not key or len(key) > 128:
            logger.warning('媒体预算会话键无效，已忽略：%r（%s）', key, target)
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            logger.warning('媒体预算会话计数无效，按用尽处理：%s=%r（%s）', key, value, target)
            cleaned[key] = session_limit
            continue
        cleaned[key] = session_limit if number < 0 else min(number, session_limit)
    return cleaned


def _read_state(
    target: Path,
    day: str,
    limit: int,
    session_limit: int,
) -> tuple[int, dict[str, int] | None]:
    """返回 `(当日已用, 会话计数)`；会话计数为 None 表示该字段损坏。"""
    try:
        raw = json.loads(target.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return 0, {}  # 首日还没写过状态，属于正常情况
    except (OSError, ValueError, TypeError) as error:
        logger.warning('媒体预算状态读取失败，按 0 处理：%s（%s）', target, error)
        return 0, {}
    if not isinstance(raw, dict):
        logger.warning('媒体预算状态不是 JSON 对象（%s），按 0 处理：%s', type(raw).__name__, target)
        return 0, {}
    if raw.get('day') != day:
        return 0, {}  # 昨天的文件，跨日归零，属于正常情况
    scopes = _read_scopes(raw, target, session_limit)
    try:
        used = int(raw.get('used'))
    except (TypeError, ValueError) as error:
        logger.warning('媒体预算 used 字段无效，按 0 处理：%s（%s）', target, error)
        return 0, scopes
    return min(max(used, 0), limit), scopes


def _snapshot(day: str, used: int, limit: int, stamp: float) -> dict:
    remaining = max(limit - used, 0)
    return {
        'day': day,
        'used': used,
        'limit': limit,
        'remaining': remaining,
        'full': remaining == 0,
        'reset_at': _reset_at(stamp),
    }


def _scope_fields(
    scope: str,
    used: int,
    limit: int,
    *,
    unavailable: bool = False,
) -> dict:
    """附加到快照上的会话字段；`unavailable` 表示会话计数损坏、按拒绝计费处理。"""
    remaining = 0 if unavailable else max(limit - used, 0)
    return {
        'scope': scope,
        'scope_used': used,
        'scope_limit': limit,
        'scope_remaining': remaining,
        'scope_full': unavailable or remaining == 0,
        'scope_unavailable': unavailable,
    }


def _write_state(
    target: Path,
    day: str,
    used: int,
    scopes: dict[str, int] | None,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=target.name + '.', suffix='.tmp', dir=str(target.parent),
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(
                {'day': day, 'used': used, 'scopes': scopes},
                handle,
                ensure_ascii=False,
                separators=(',', ':'),
            )
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def status(
    path: Path | str | None = None,
    *,
    limit: int = DEFAULT_LIMIT,
    now: float | None = None,
    scope: str | None = None,
    session_limit: int = DEFAULT_SESSION_LIMIT,
) -> dict:
    """返回当日预算快照，不创建也不改写状态文件。

    传入 `scope` 时，快照额外带 `scope_used` / `scope_limit` / `scope_remaining` /
    `scope_full` / `scope_unavailable`，方便面板或日志查看单个会话的余量。
    """
    target = Path(path) if path is not None else DEFAULT_PATH
    stamp = time.time() if now is None else float(now)
    day = _day(stamp)
    cap = _positive_int(limit)
    scope_cap = _positive_int(session_limit)
    key = _scope_key(scope)
    with _LOCK:
        used, scopes = _read_state(target, day, cap, scope_cap)
    snapshot = _snapshot(day, used, cap, stamp)
    if key is not None:
        if scopes is None:
            snapshot.update(_scope_fields(key, scope_cap, scope_cap, unavailable=True))
        else:
            snapshot.update(_scope_fields(key, min(scopes.get(key, 0), scope_cap), scope_cap))
    return snapshot


def consume(
    count: int = 1,
    *,
    path: Path | str | None = None,
    limit: int = DEFAULT_LIMIT,
    scope: str | None = None,
    session_limit: int = DEFAULT_SESSION_LIMIT,
    now: float | None = None,
) -> dict:
    """申请 `count` 张图片额度，返回本次实际授予量。

    实际授予 = min(请求量, 部署总量余量, 会话余量)。请求量先夹到
    0..limit（传了 `scope` 时再夹到 0..session_limit），因此 `granted + denied`
    总是等于夹取后的请求量。不传 `scope` 时行为与旧版一致，只记部署总量。
    会话计数损坏（`scopes` 不是对象）时拒绝带 `scope` 的申请，避免坏文件
    把某个会话的额度悄悄清零重开。
    """
    target = Path(path) if path is not None else DEFAULT_PATH
    stamp = time.time() if now is None else float(now)
    day = _day(stamp)
    cap = _positive_int(limit)
    scope_cap = _positive_int(session_limit)
    key = _scope_key(scope)
    requested = _positive_int(count)
    wanted = min(requested, cap, scope_cap) if key is not None else min(requested, cap)
    granted = 0
    with _LOCK:
        used, scopes = _read_state(target, day, cap, scope_cap)
        if key is None:
            granted = min(wanted, max(cap - used, 0))
        elif scopes is not None:
            scope_used = min(scopes.get(key, 0), scope_cap)
            granted = min(wanted, max(cap - used, 0), max(scope_cap - scope_used, 0))
            if granted:
                scopes[key] = scope_used + granted
        if granted:
            used += granted
            _write_state(target, day, used, scopes)
        snapshot = _snapshot(day, used, cap, stamp)
        if key is not None:
            if scopes is None:
                snapshot.update(_scope_fields(key, scope_cap, scope_cap, unavailable=True))
            else:
                snapshot.update(_scope_fields(key, min(scopes.get(key, 0), scope_cap), scope_cap))
    return {
        'allowed': granted > 0,
        'granted': granted,
        'denied': wanted - granted,
        'status': snapshot,
    }
