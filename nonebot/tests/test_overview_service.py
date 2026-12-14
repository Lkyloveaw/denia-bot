import asyncio
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import overview_service


def _seed(root: Path) -> str:
    data = root / 'data'
    data.mkdir(parents=True)
    now = time.time()
    today = time.strftime('%Y.%m.%d %H:%M:%S', time.localtime(now))
    con = sqlite3.connect(data / 'db.sqlite3')
    con.execute(
        'CREATE TABLE muicebot_msg ('
        'id INTEGER PRIMARY KEY, time TEXT, userid TEXT, groupid TEXT, message TEXT, '
        'respond TEXT, history INTEGER, resources TEXT, usage INTEGER, profile TEXT)'
    )
    con.execute(
        'INSERT INTO muicebot_msg (time,userid,groupid,message,respond,history,resources,usage,profile) '
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (today, '1', '-1', 'hi', 'hello', 1, '[]', 10, '_default'),
    )
    con.commit()
    con.close()
    (data / 'gate.json').write_text(
        json.dumps(
            {
                'day': time.strftime('%Y-%m-%d', time.localtime(now)),
                'counts': {'group:1|2': 2},
            }
        ),
        encoding='utf-8',
    )
    (data / 'token-usage.json').write_text(
        json.dumps({'days': {time.strftime('%Y-%m-%d', time.localtime(now)): {'model': {'calls': 1, 'tokens': 123}}}}),
        encoding='utf-8',
    )
    return today


def test_snapshot_reads_today_and_degrades_without_db(tmp_path):
    now = time.time()
    _seed(tmp_path)
    snap = overview_service.snapshot(
        root=tmp_path,
        now=now,
        bot={'connected': True, 'pid': 1},
        server={'cpu': {'percent': 12.3}, 'memory': {'percent': 55}, 'disks': [{'percent': 61}], 'load': '0.4 / 8 核', 'uptime': 3600},
    )
    assert snap['today']['ok'] is True
    assert snap['today']['messages'] == 1
    assert snap['today']['replies'] == 1
    assert snap['today']['tokens'] == 123
    assert snap['today']['alerts'] is None
    assert snap['bot']['ok'] is True
    assert snap['server']['ok'] is True
    assert snap['server']['cpu'] == 12.3

    empty = tmp_path / 'empty'
    snap2 = overview_service.snapshot(root=empty, now=now)
    assert snap2['today']['ok'] is False
    assert snap2['today']['error'] == 'db_unavailable'
    assert snap2['server']['ok'] is False
    assert 'db_unavailable' in snap2['errors']


def test_snapshot_marks_missing_token_ledger_as_unavailable(tmp_path):
    now = time.time()
    _seed(tmp_path)
    (tmp_path / 'data' / 'token-usage.json').unlink()
    snap = overview_service.snapshot(root=tmp_path, now=now)
    assert snap['today']['tokens'] is None
    assert 'token_unavailable' in snap['errors']


def test_snapshot_never_returns_secrets(tmp_path):
    snap = overview_service.snapshot(root=tmp_path, now=time.time())
    text = json.dumps(snap).lower()
    assert 'api_key' not in text and 'cookie' not in text and 'password' not in text


def _seed_status_events(root: Path, count: int = 10) -> None:
    data = root / 'data'
    data.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(data / 'statuscard.sqlite3')
    con.execute(
        'CREATE TABLE events ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, '
        "kind TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', "
        "detail TEXT NOT NULL DEFAULT '', resolved_ts INTEGER NOT NULL DEFAULT 0)"
    )
    base = int(time.time())
    for index in range(1, count + 1):
        con.execute(
            'INSERT INTO events (ts, kind, title, detail, resolved_ts) VALUES (?,?,?,?,?)',
            (
                base + index,
                'alert',
                f'事件 {index}',
                f'指标 {index}',
                base + index if index == count else 0,
            ),
        )
    con.commit()
    con.close()


def test_snapshot_reads_recent_status_events(tmp_path):
    now = time.time()
    _seed(tmp_path)
    _seed_status_events(tmp_path)
    snap = overview_service.snapshot(root=tmp_path, now=now)

    assert snap['today']['ok'] is True
    assert len(snap['recent']) == 8
    assert snap['recent'][0]['title'] == '事件 10'
    assert snap['recent'][0]['kind'] == 'alert'
    assert snap['recent'][0]['href'] == '#/status'
    assert snap['recent'][0]['detail'].endswith('已恢复')
    assert all(
        set(item) == {'at', 'kind', 'title', 'detail', 'href'} for item in snap['recent']
    )


def test_snapshot_degrades_when_status_event_store_is_missing_or_broken(tmp_path):
    now = time.time()
    _seed(tmp_path)
    missing = overview_service.snapshot(root=tmp_path, now=now)
    assert missing['recent'] == []
    assert missing['today']['ok'] is True

    (tmp_path / 'data' / 'statuscard.sqlite3').write_bytes(b'not a sqlite database')
    broken = overview_service.snapshot(root=tmp_path, now=now + 10)
    assert broken['recent'] == []
    assert broken['today']['ok'] is True


# ------------------------------------------------- assistant / subscriptions / alerts


def _seed_assistant(root: Path, counts: dict[str, int]) -> Path:
    data = root / 'data'
    data.mkdir(parents=True, exist_ok=True)
    path = data / 'assistant.sqlite3'
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE assistant_tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL)')
    for status, total in counts.items():
        for index in range(total):
            con.execute(
                'INSERT INTO assistant_tasks (id,status) VALUES (?,?)',
                (f'{status}-{index}', status),
            )
    con.commit()
    con.close()
    return path


def _seed_events(root: Path, rows: list[tuple[float, str, str]]) -> Path:
    data = root / 'data'
    data.mkdir(parents=True, exist_ok=True)
    path = data / 'statuscard.sqlite3'
    con = sqlite3.connect(path)
    con.execute(
        'CREATE TABLE events ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, '
        "kind TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', "
        "detail TEXT NOT NULL DEFAULT '', resolved_ts REAL NOT NULL DEFAULT 0)"
    )
    con.executemany(
        'INSERT INTO events (ts, kind, title) VALUES (?,?,?)',
        rows,
    )
    con.commit()
    con.close()
    return path


def _iso_at(moment: float, zone=timezone.utc) -> str:
    return datetime.fromtimestamp(moment, zone).isoformat()


def test_snapshot_reads_assistant_task_counts(tmp_path):
    now = time.time()
    _seed(tmp_path)
    _seed_assistant(tmp_path, {'queued': 2, 'running': 1, 'done': 5})
    snap = overview_service.snapshot(root=tmp_path, now=now)

    assert snap['today']['tasks_pending'] == 2
    assert snap['today']['tasks_running'] == 1
    assert 'tasks_unavailable' not in snap['errors']


def test_missing_or_broken_assistant_db_only_nulls_task_counts(tmp_path):
    now = time.time()
    _seed(tmp_path)
    _seed_assistant(tmp_path, {'queued': 1, 'running': 1})
    _seed_events(tmp_path, [(now - 60, 'resource', 'CPU 高')])
    path = tmp_path / 'data' / 'assistant.sqlite3'
    path.unlink()

    missing = overview_service.snapshot(root=tmp_path, now=now)
    assert missing['today']['tasks_pending'] is None
    assert missing['today']['tasks_running'] is None
    assert 'tasks_unavailable' in missing['errors']
    assert missing['today']['messages'] == 1
    assert missing['today']['alerts'] == 1

    path.write_bytes(b'definitely not sqlite')
    broken = overview_service.snapshot(root=tmp_path, now=now + 10)
    assert broken['today']['tasks_pending'] is None
    assert broken['today']['tasks_running'] is None
    assert 'tasks_unavailable' in broken['errors']
    assert broken['today']['messages'] == 1
    assert broken['today']['alerts'] == 1


def test_message_db_failure_does_not_clear_tasks_or_alerts(tmp_path):
    now = time.time()
    _seed_assistant(tmp_path, {'queued': 3, 'running': 0})
    _seed_events(tmp_path, [(now - 30, 'llm', '模型超时')])

    snap = overview_service.snapshot(root=tmp_path, now=now)
    assert snap['today']['messages'] is None
    assert snap['today']['error'] == 'db_unavailable'
    assert 'db_unavailable' in snap['errors']
    assert snap['today']['tasks_pending'] == 3
    assert snap['today']['alerts'] == 1


def test_subscriptions_due_uses_absolute_24h_window(tmp_path, monkeypatch):
    now = 1_700_000_000.0
    beijing = timezone(timedelta(hours=8))
    items = [
        {'enabled': True, 'next_due': _iso_at(now + 3600)},
        {'enabled': True, 'next_due': _iso_at(now + 3600, beijing)},
        {'enabled': True, 'next_due': _iso_at(now)},  # 左边界排除
        {'enabled': True, 'next_due': _iso_at(now + 24 * 3600)},  # 右边界包含
        {'enabled': True, 'next_due': _iso_at(now - 1)},
        {'enabled': False, 'next_due': _iso_at(now + 120), 'failure': '源不可用'},
        {'enabled': True, 'next_due': None, 'failure': '源不可用'},
        {'enabled': True, 'next_due': 'not-a-date'},
    ]
    monkeypatch.setattr(
        overview_service.subscription_service,
        'snapshot',
        lambda **kwargs: {'items': items, 'errors': [{'kind': 'weather', 'reason': 'x'}]},
    )

    snap = overview_service.snapshot(root=tmp_path, now=now)
    assert snap['today']['subscriptions_due'] == 3
    assert 'subscriptions_partial' in snap['errors']
    assert 'subscriptions_unavailable' not in snap['errors']


def test_subscriptions_all_sources_failing_is_unavailable(tmp_path, monkeypatch):
    errors = [
        {'kind': kind, 'reason': 'x'} for kind in overview_service.subscription_service.KINDS
    ]
    monkeypatch.setattr(
        overview_service.subscription_service,
        'snapshot',
        lambda **kwargs: {'items': [], 'errors': errors},
    )
    snap = overview_service.snapshot(root=tmp_path, now=1_700_000_000.0)
    assert snap['today']['subscriptions_due'] is None
    assert 'subscriptions_unavailable' in snap['errors']


def test_subscriptions_snapshot_crash_is_unavailable(tmp_path, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError('unexpected')

    monkeypatch.setattr(overview_service.subscription_service, 'snapshot', boom)
    snap = overview_service.snapshot(root=tmp_path, now=1_700_000_000.0)
    assert snap['today']['subscriptions_due'] is None
    assert 'subscriptions_unavailable' in snap['errors']


def test_alerts_dedupe_recovery_and_window(tmp_path):
    now = 1_700_000_000.0
    _seed_events(
        tmp_path,
        [
            (now - 100, 'resource', 'CPU 高'),
            (now - 50, 'resource', 'CPU 高'),
            (now - 60, 'offline', 'Bot 离线'),
            (now - 61, 'recovery', 'CPU 高'),
            (now - 90000, 'resource', '旧告警'),
            (now - 40, 'service', '   '),
        ],
    )
    snap = overview_service.snapshot(root=tmp_path, now=now)
    assert snap['today']['alerts'] == 2
    assert 'alerts_unavailable' not in snap['errors']


def test_alerts_existing_empty_db_is_zero(tmp_path):
    now = 1_700_000_000.0
    _seed_events(tmp_path, [])
    snap = overview_service.snapshot(root=tmp_path, now=now)
    assert snap['today']['alerts'] == 0
    assert 'alerts_unavailable' not in snap['errors']


def test_alerts_missing_or_broken_are_unavailable(tmp_path):
    now = time.time()
    _seed(tmp_path)
    missing = overview_service.snapshot(root=tmp_path, now=now)
    assert missing['today']['alerts'] is None
    assert 'alerts_unavailable' in missing['errors']
    assert missing['today']['messages'] == 1

    path = tmp_path / 'data' / 'statuscard.sqlite3'
    path.write_bytes(b'not sqlite')
    broken = overview_service.snapshot(root=tmp_path, now=now + 10)
    assert broken['today']['alerts'] is None
    assert 'alerts_unavailable' in broken['errors']
    assert broken['today']['messages'] == 1


# ------------------------------------------------------------ llm / rate merging


def _server_live() -> dict:
    return {
        'cpu': {'percent': 12.3, 'temp': 55},
        'memory': {'percent': 40},
        'disks': [{'percent': 50}],
        'load': '0.1 / 8 核',
        'uptime': 3600,
    }


def test_snapshot_merges_llm_and_rate_into_server(tmp_path):
    now = time.time()
    _seed(tmp_path)
    llm = {'total': 4, 'ok': 3, 'fail': 1, 'p95_ms': 1200.4, 'avg_ms': 800.2}
    rate = {
        'total_per_min': 9.0,
        'recv_per_min': 6.0,
        'sent_per_min': 3.0,
        'window_seconds': 60.0,
        'samples': 2,
    }
    snap = overview_service.snapshot(
        root=tmp_path, now=now, server=_server_live(), llm=llm, rate=rate
    )
    assert snap['server']['llm'] == {
        'ok': 3,
        'total': 4,
        'fail': 1,
        'p95_ms': 1200.4,
        'avg_ms': 800.2,
    }
    assert snap['server']['rate'] == {
        'total_per_min': 9.0,
        'recv_per_min': 6.0,
        'sent_per_min': 3.0,
        'window_seconds': 60.0,
        'samples': 2,
    }


def test_snapshot_never_fabricates_llm_or_rate_samples(tmp_path):
    now = time.time()
    _seed(tmp_path)
    empty = overview_service.snapshot(
        root=tmp_path,
        now=now,
        server=_server_live(),
        llm={'total': 0, 'ok': 0, 'fail': 0, 'p95_ms': None, 'avg_ms': 0.0},
        rate=None,
    )
    assert empty['server']['llm'] is None
    assert empty['server']['rate'] is None

    failed = overview_service.snapshot(
        root=tmp_path,
        now=now + 10,
        server=_server_live(),
        llm={'total': 2, 'ok': 0, 'fail': 2, 'p95_ms': 500.0, 'avg_ms': 100.0},
        rate=None,
    )
    assert failed['server']['llm']['ok'] == 0
    assert failed['server']['llm']['p95_ms'] is None
    assert failed['server']['llm']['avg_ms'] is None


def test_server_keeps_status_metrics_when_live_sampling_is_missing(tmp_path):
    now = time.time()
    _seed(tmp_path)
    llm = {'total': 1, 'ok': 1, 'fail': 0, 'p95_ms': 300.0, 'avg_ms': 150.0}
    rate = {
        'total_per_min': 4.0,
        'recv_per_min': 2.0,
        'sent_per_min': 2.0,
        'window_seconds': 60.0,
        'samples': 2,
    }
    snap = overview_service.snapshot(root=tmp_path, now=now, server=None, llm=llm, rate=rate)
    assert snap['server']['ok'] is True
    assert snap['server']['cpu'] is None
    assert snap['server']['llm']['p95_ms'] == 300.0
    assert snap['server']['rate']['total_per_min'] == 4.0
    assert 'status_disabled' in snap['errors']


# ------------------------------------------------------------ dashboard endpoint


def test_overview_endpoint_wires_status_metrics(tmp_path):
    import dashboard

    _seed(tmp_path)
    samples = [{'ts': 1, 'recv': 0, 'sent': 0}]

    class FakeState:
        def section(self, name):
            return {'samples': samples} if name == 'counters_history' else {}

    class FakeQuality:
        def __init__(self, store):
            assert isinstance(store, FakeState)

        def summary(self, *, days=1):
            assert days == 1
            return {'total': 2, 'ok': 2, 'fail': 0, 'p95_ms': 300.0, 'avg_ms': 150.0}

    seen = {}

    def fake_rate(raw, *, now=None):
        seen['samples'] = raw
        return {
            'total_per_min': 9.0,
            'recv_per_min': 6.0,
            'sent_per_min': 3.0,
            'window_seconds': 60.0,
            'samples': 2,
        }

    async def fake_status():
        return {'bot': {'connected': True, 'pid': 1}}

    with (
        patch.object(dashboard, 'ROOT', tmp_path),
        patch.object(dashboard, 'authorized', lambda req, allow_change=False: None),
        patch.object(dashboard.monitor, 'status', fake_status),
        patch.object(
            dashboard.status_live,
            'panel_snapshot',
            lambda **kw: {
                'cpu': {'percent': 12.0},
                'memory': {'percent': 40.0},
                'disks': [{'percent': 50.0}],
                'load': '0.1',
                'uptime': 10.0,
            },
        ),
        patch.object(dashboard, 'status_stores', lambda: (object(), FakeState())),
        patch.object(dashboard.status_llm_mod, 'LLMQuality', FakeQuality),
        patch.object(dashboard.status_logic_mod, 'message_rate', fake_rate),
    ):
        snap = asyncio.run(dashboard.overview(None))

    assert snap['today']['messages'] == 1
    assert snap['server']['llm']['p95_ms'] == 300.0
    assert snap['server']['rate']['total_per_min'] == 9.0
    assert seen['samples'] == samples


def test_overview_endpoint_survives_status_store_failure(tmp_path):
    import dashboard

    _seed(tmp_path)

    async def fake_status():
        return {'bot': {'connected': True, 'pid': 1}}

    def boom():
        raise sqlite3.Error('locked')

    with (
        patch.object(dashboard, 'ROOT', tmp_path),
        patch.object(dashboard, 'authorized', lambda req, allow_change=False: None),
        patch.object(dashboard.monitor, 'status', fake_status),
        patch.object(
            dashboard.status_live,
            'panel_snapshot',
            lambda **kw: {'cpu': {'percent': 12.0}, 'memory': {'percent': 40.0}, 'disks': []},
        ),
        patch.object(dashboard, 'status_stores', boom),
    ):
        snap = asyncio.run(dashboard.overview(None))

    assert snap['today']['messages'] == 1
    assert snap['server']['llm'] is None
    assert snap['server']['rate'] is None
    assert snap['server']['ok'] is True


def test_overview_endpoint_drops_stale_or_reset_rate_samples(tmp_path):
    import dashboard

    _seed(tmp_path)
    now = time.time()

    class FakeState:
        def __init__(self, samples):
            self.samples = samples

        def section(self, name):
            return {'samples': self.samples} if name == 'counters_history' else {}

    class BlankQuality:
        def __init__(self, store):
            pass

        def summary(self, *, days=1):
            return {'total': 0, 'ok': 0, 'fail': 0, 'p95_ms': None, 'avg_ms': 0.0}

    async def fake_status():
        return {'bot': {'connected': True, 'pid': 1}}

    cases = {
        'stale': [
            {'ts': now - 3600, 'recv': 0, 'sent': 0},
            {'ts': now - 3500, 'recv': 2, 'sent': 1},
        ],
        'reset': [
            {'ts': now - 60, 'recv': 10, 'sent': 10},
            {'ts': now, 'recv': 4, 'sent': 3},
        ],
    }
    for name, samples in cases.items():
        with (
            patch.object(dashboard, 'ROOT', tmp_path),
            patch.object(dashboard, 'authorized', lambda req, allow_change=False: None),
            patch.object(dashboard.monitor, 'status', fake_status),
            patch.object(
                dashboard.status_live,
                'panel_snapshot',
                lambda **kw: {'cpu': {'percent': 12.0}, 'memory': {'percent': 40.0}, 'disks': []},
            ),
            patch.object(dashboard, 'status_stores', lambda: (object(), FakeState(samples))),
            patch.object(dashboard.status_llm_mod, 'LLMQuality', BlankQuality),
        ):
            snap = asyncio.run(dashboard.overview(None))
        assert snap['server']['rate'] is None, name
        assert snap['server']['llm'] is None, name
