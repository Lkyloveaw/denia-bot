import json
import sqlite3
import time
from pathlib import Path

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
