"""每日媒体图片预算：按本地日历日计数，跨日自动归零。

状态只落一个 JSON（默认 `data/media_budget.json`）。写入走临时文件 + fsync +
`os.replace`，并把文件权限收紧到 0600；读取失败、字段损坏或日期不是今天时
一律按 0 处理，坏文件不会把当日预算放大。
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


def _reset_at(stamp: float) -> str:
    """本地时间的下一个零点，ISO 形式（不含时区偏移）。"""
    local = time.localtime(stamp)
    tomorrow = date(local.tm_year, local.tm_mon, local.tm_mday) + timedelta(days=1)
    return tomorrow.isoformat() + 'T00:00:00'


def _read_used(target: Path, day: str, limit: int) -> int:
    try:
        raw = json.loads(target.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return 0  # 首日还没写过状态，属于正常情况
    except (OSError, ValueError, TypeError) as error:
        logger.warning('媒体预算状态读取失败，按 0 处理：%s（%s）', target, error)
        return 0
    if not isinstance(raw, dict):
        logger.warning('媒体预算状态不是 JSON 对象（%s），按 0 处理：%s', type(raw).__name__, target)
        return 0
    if raw.get('day') != day:
        return 0  # 昨天的文件，跨日归零，属于正常情况
    try:
        used = int(raw.get('used'))
    except (TypeError, ValueError) as error:
        logger.warning('媒体预算 used 字段无效，按 0 处理：%s（%s）', target, error)
        return 0
    return min(max(used, 0), limit)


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


def _write_state(target: Path, day: str, used: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=target.name + '.', suffix='.tmp', dir=str(target.parent),
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(
                {'day': day, 'used': used},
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
) -> dict:
    """返回当日预算快照，不创建也不改写状态文件。"""
    target = Path(path) if path is not None else DEFAULT_PATH
    stamp = time.time() if now is None else float(now)
    day = _day(stamp)
    cap = _positive_int(limit)
    with _LOCK:
        used = _read_used(target, day, cap)
    return _snapshot(day, used, cap, stamp)


def consume(
    count: int = 1,
    *,
    path: Path | str | None = None,
    limit: int = DEFAULT_LIMIT,
    now: float | None = None,
) -> dict:
    """申请 `count` 张图片额度，返回本次实际授予量。

    `count` 先夹到 0..limit，因此 `granted + denied` 总是等于夹取后的请求量，
    且当日 `used` 不会超过 `limit`。`allowed` 表示本次至少授予了一张。
    """
    target = Path(path) if path is not None else DEFAULT_PATH
    stamp = time.time() if now is None else float(now)
    day = _day(stamp)
    cap = _positive_int(limit)
    wanted = min(_positive_int(count), cap)
    with _LOCK:
        used = _read_used(target, day, cap)
        granted = min(wanted, max(cap - used, 0))
        if granted:
            used += granted
            _write_state(target, day, used)
        snapshot = _snapshot(day, used, cap, stamp)
    return {
        'allowed': granted > 0,
        'granted': granted,
        'denied': wanted - granted,
        'status': snapshot,
    }
