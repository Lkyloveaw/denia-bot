"""媒体预算用例：首日计数、边界部分授予、跨日、坏文件、并发与权限。"""

import json
import logging
import os
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_budget


def at(year: int, month: int, day: int, hour: int = 12) -> float:
    """本地时间戳；用中午避开时区/夏令时的零点边界。"""
    return time.mktime((year, month, day, hour, 0, 0, 0, 0, -1))


DAY1 = at(2026, 3, 5)
DAY2 = at(2026, 3, 6)


def day_of(stamp: float) -> str:
    return time.strftime('%Y-%m-%d', time.localtime(stamp))


def read_state(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def test_status_missing_file_is_empty_read_only_snapshot(tmp_path):
    path = tmp_path / 'data' / 'media_budget.json'
    result = media_budget.status(path, limit=7, now=DAY1)

    assert result['day'] == day_of(DAY1)
    assert result['used'] == 0
    assert result['limit'] == 7
    assert result['remaining'] == 7
    assert result['full'] is False
    assert result['reset_at'].startswith(day_of(DAY2) + 'T00:00:00')
    assert not path.exists()
    assert not path.parent.exists()


def test_first_consume_creates_state_with_default_limit(tmp_path):
    folder = tmp_path / 'data'
    path = folder / 'media_budget.json'
    result = media_budget.consume(now=DAY1, path=path)

    assert result['allowed'] is True
    assert result['granted'] == 1
    assert result['denied'] == 0
    assert result['status']['day'] == day_of(DAY1)
    assert result['status']['used'] == 1
    assert result['status']['limit'] == media_budget.DEFAULT_LIMIT
    assert result['status']['remaining'] == media_budget.DEFAULT_LIMIT - 1
    assert result['status']['full'] is False
    assert read_state(path) == {'day': day_of(DAY1), 'used': 1, 'scopes': {}}
    assert [item.name for item in folder.iterdir()] == ['media_budget.json']


def test_partial_grant_at_boundary(tmp_path):
    path = tmp_path / 'media_budget.json'
    assert media_budget.consume(4, path=path, limit=5, now=DAY1)['granted'] == 4

    result = media_budget.consume(3, path=path, limit=5, now=DAY1)

    assert result['granted'] == 1
    assert result['denied'] == 2
    assert result['allowed'] is True
    assert result['status']['used'] == 5
    assert result['status']['remaining'] == 0
    assert result['status']['full'] is True
    assert read_state(path)['used'] == 5


def test_full_denial_grants_nothing_and_leaves_file_alone(tmp_path):
    path = tmp_path / 'media_budget.json'
    media_budget.consume(2, path=path, limit=2, now=DAY1)
    before = path.read_bytes()

    result = media_budget.consume(1, path=path, limit=2, now=DAY1)

    assert result['allowed'] is False
    assert result['granted'] == 0
    assert result['denied'] == 1
    assert result['status']['used'] == 2
    assert result['status']['remaining'] == 0
    assert result['status']['full'] is True
    assert path.read_bytes() == before


def test_count_is_clamped_to_limit_and_negative_count_is_safe(tmp_path):
    path = tmp_path / 'media_budget.json'

    result = media_budget.consume(9, path=path, limit=3, now=DAY1)
    assert result['granted'] == 3
    assert result['denied'] == 0
    assert result['status']['used'] == 3
    assert result['status']['full'] is True

    result = media_budget.consume(-5, path=path, limit=3, now=DAY1)
    assert result['allowed'] is False
    assert result['granted'] == 0
    assert result['denied'] == 0
    assert result['status']['used'] == 3
    assert read_state(path)['used'] == 3


def test_day_rollover_resets_used_without_status_writing(tmp_path):
    path = tmp_path / 'media_budget.json'
    assert media_budget.consume(3, path=path, limit=3, now=DAY1)['status']['full']
    stale = path.read_bytes()

    preview = media_budget.status(path, limit=3, now=DAY2)
    assert preview['day'] == day_of(DAY2)
    assert preview['used'] == 0
    assert preview['remaining'] == 3
    assert preview['full'] is False
    assert path.read_bytes() == stale

    result = media_budget.consume(2, path=path, limit=3, now=DAY2)
    assert result['granted'] == 2
    assert result['denied'] == 0
    assert result['status']['used'] == 2
    assert result['status']['remaining'] == 1
    assert read_state(path) == {'day': day_of(DAY2), 'used': 2, 'scopes': {}}


@pytest.mark.parametrize('body', [
    '',
    '{not json',
    'null',
    '[]',
    '{"day": "2020-01-01", "used": 99}',
    '{"day": "%s", "used": -3}' % day_of(DAY1),
    '{"day": "%s", "used": "many"}' % day_of(DAY1),
])
def test_corrupt_or_stale_state_resets_safely(tmp_path, body):
    path = tmp_path / 'media_budget.json'
    path.write_text(body, encoding='utf-8')

    preview = media_budget.status(path, limit=2, now=DAY1)
    assert preview['used'] == 0
    assert preview['remaining'] == 2
    assert preview['full'] is False
    assert path.read_text(encoding='utf-8') == body

    result = media_budget.consume(2, path=path, limit=2, now=DAY1)
    assert result['allowed'] is True
    assert result['granted'] == 2
    assert result['denied'] == 0
    assert result['status']['used'] == 2
    assert read_state(path) == {'day': day_of(DAY1), 'used': 2, 'scopes': {}}


def test_corrupt_state_logs_warning_but_returns_zero_snapshot(tmp_path, caplog):
    path = tmp_path / 'media_budget.json'
    path.write_text('{not json', encoding='utf-8')

    with caplog.at_level(logging.WARNING, logger=media_budget.__name__):
        result = media_budget.status(path, limit=2, now=DAY1)

    assert result['used'] == 0
    assert result['remaining'] == 2
    assert result['full'] is False
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert '按 0 处理' in caplog.text


def test_stored_used_is_capped_by_current_limit(tmp_path):
    path = tmp_path / 'media_budget.json'
    path.write_text(
        json.dumps({'day': day_of(DAY1), 'used': 50}),
        encoding='utf-8',
    )

    result = media_budget.status(path, limit=10, now=DAY1)

    assert result['used'] == 10
    assert result['remaining'] == 0
    assert result['full'] is True


def test_concurrent_consumes_never_exceed_limit(tmp_path):
    path = tmp_path / 'media_budget.json'
    limit = 10
    workers = 24
    barrier = threading.Barrier(workers)

    def take(_):
        barrier.wait()
        return media_budget.consume(1, path=path, limit=limit, now=DAY1)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(take, range(workers)))

    assert sum(item['granted'] for item in results) == limit
    assert sum(item['denied'] for item in results) == workers - limit
    assert all(item['granted'] + item['denied'] == 1 for item in results)
    assert all(item['allowed'] == (item['granted'] == 1) for item in results)
    assert read_state(path) == {'day': day_of(DAY1), 'used': limit, 'scopes': {}}
    assert media_budget.status(path, limit=limit, now=DAY1)['used'] == limit


@pytest.mark.skipif(os.name != 'posix', reason='POSIX 权限位')
def test_state_file_mode_is_0600(tmp_path):
    path = tmp_path / 'media_budget.json'

    media_budget.consume(1, path=path, now=DAY1)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_scope_denies_after_session_limit_without_touching_global_quota(tmp_path):
    path = tmp_path / 'media_budget.json'
    first = media_budget.consume(
        3, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert first['granted'] == 2
    assert first['denied'] == 0  # 与全局上限一致：请求量先夹到会话上限，再算拒绝
    assert first['status']['used'] == 2
    assert first['status']['scope_used'] == 2
    assert first['status']['scope_full'] is True

    second = media_budget.consume(
        1, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert second['allowed'] is False
    assert second['granted'] == 0
    assert second['status']['used'] == 2
    assert second['status']['scope_remaining'] == 0
    assert second['status']['scope_full'] is True
    assert second['status']['full'] is False  # 只是这个会话满了，部署总量还有
    assert read_state(path) == {
        'day': day_of(DAY1), 'used': 2, 'scopes': {'group:1': 2},
    }


def test_scopes_are_independent(tmp_path):
    path = tmp_path / 'media_budget.json'
    assert media_budget.consume(
        2, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )['granted'] == 2

    result = media_budget.consume(
        1, path=path, limit=10, scope='group:2', session_limit=2, now=DAY1,
    )

    assert result['granted'] == 1
    assert result['status']['used'] == 3
    assert result['status']['scope_used'] == 1
    assert result['status']['scope_remaining'] == 1
    assert read_state(path)['scopes'] == {'group:1': 2, 'group:2': 1}
    group_one = media_budget.status(
        path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert group_one['scope_full'] is True
    assert group_one['used'] == 3


def test_global_and_session_caps_share_the_grant(tmp_path):
    path = tmp_path / 'media_budget.json'
    assert media_budget.consume(
        2, path=path, limit=3, scope='group:1', session_limit=5, now=DAY1,
    )['granted'] == 2

    result = media_budget.consume(
        2, path=path, limit=3, scope='group:2', session_limit=5, now=DAY1,
    )

    assert result['granted'] == 1
    assert result['denied'] == 1
    assert result['status']['full'] is True
    assert result['status']['scope_full'] is False
    assert read_state(path)['scopes'] == {'group:1': 2, 'group:2': 1}


def test_day_rollover_resets_session_counts(tmp_path):
    path = tmp_path / 'media_budget.json'
    media_budget.consume(
        2, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )

    preview = media_budget.status(
        path, limit=10, scope='group:1', session_limit=2, now=DAY2,
    )
    assert preview['day'] == day_of(DAY2)
    assert preview['used'] == 0
    assert preview['scope_used'] == 0
    assert preview['scope_remaining'] == 2

    result = media_budget.consume(
        2, path=path, limit=10, scope='group:1', session_limit=2, now=DAY2,
    )
    assert result['granted'] == 2
    assert read_state(path) == {
        'day': day_of(DAY2), 'used': 2, 'scopes': {'group:1': 2},
    }


def test_legacy_day_used_file_reads_as_empty_scopes(tmp_path):
    path = tmp_path / 'media_budget.json'
    path.write_text(json.dumps({'day': day_of(DAY1), 'used': 4}), encoding='utf-8')

    preview = media_budget.status(
        path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert preview['used'] == 4
    assert preview['scope_used'] == 0
    assert preview['scope_remaining'] == 2
    assert preview['scope_unavailable'] is False

    result = media_budget.consume(
        1, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert result['granted'] == 1
    assert read_state(path) == {
        'day': day_of(DAY1), 'used': 5, 'scopes': {'group:1': 1},
    }


def test_corrupt_scopes_fail_closed_and_stay_untouched(tmp_path):
    path = tmp_path / 'media_budget.json'
    path.write_text(
        json.dumps({'day': day_of(DAY1), 'used': 1, 'scopes': ['broken']}),
        encoding='utf-8',
    )
    before = path.read_bytes()

    preview = media_budget.status(
        path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert preview['used'] == 1
    assert preview['scope_unavailable'] is True
    assert preview['scope_full'] is True

    result = media_budget.consume(
        1, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert result['allowed'] is False
    assert result['granted'] == 0
    assert result['denied'] == 1
    assert result['status']['scope_unavailable'] is True
    assert path.read_bytes() == before


def test_corrupt_scope_count_is_treated_as_exhausted(tmp_path):
    path = tmp_path / 'media_budget.json'
    path.write_text(json.dumps({
        'day': day_of(DAY1),
        'used': 1,
        'scopes': {'group:1': 'many', 'group:2': -4, 'group:3': 99},
    }), encoding='utf-8')

    for scope in ('group:1', 'group:2', 'group:3'):
        preview = media_budget.status(
            path, limit=10, scope=scope, session_limit=2, now=DAY1,
        )
        assert preview['scope_used'] == 2, scope
        assert preview['scope_full'] is True, scope

    result = media_budget.consume(
        1, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert result['granted'] == 0


def test_unscoped_consume_does_not_reset_corrupt_scopes(tmp_path):
    path = tmp_path / 'media_budget.json'
    path.write_text(
        json.dumps({'day': day_of(DAY1), 'used': 1, 'scopes': 'broken'}),
        encoding='utf-8',
    )

    result = media_budget.consume(1, path=path, limit=10, now=DAY1)

    assert result['granted'] == 1
    assert read_state(path)['used'] == 2
    assert read_state(path)['scopes'] is None
    denied = media_budget.consume(
        1, path=path, limit=10, scope='group:1', session_limit=2, now=DAY1,
    )
    assert denied['granted'] == 0
    assert denied['status']['scope_unavailable'] is True
