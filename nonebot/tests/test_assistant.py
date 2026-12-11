"""Assistant API, queue and persistence tests; no real sampling or worker threads."""
import asyncio
import logging
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_panel
import dashboard
from assistant import tools
from assistant.config import AssistantConfig
from assistant.service import AssistantService, TaskLimit
from assistant.store import DEFAULT_WARMUP, Store, validate_attachments

PASSWORD = 'assistant-test-password'
EMPTY_COUNTS = {'queued': 0, 'running': 0, 'done': 0, 'failed': 0, 'cancelled': 0}
VALID_ATTACHMENTS = [
    {'name': '状态报告', 'kind': 'link', 'url': 'https://example.com/report'},
    {'name': '导出文件', 'kind': 'api', 'url': '/api/files/export'},
]


@pytest.fixture
def service(tmp_path):
    return AssistantService(tmp_path / 'assistant.sqlite3')


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'AUTH_FILE', tmp_path / 'auth.json')
    monkeypatch.setattr(dashboard, 'session_store_path', lambda: tmp_path / 'sessions.json')
    monkeypatch.setattr(dashboard, 'sessions', {})
    monkeypatch.setattr(dashboard, 'attempts', {})
    monkeypatch.setattr(assistant_panel, 'SERVICE', AssistantService(tmp_path / 'assistant.sqlite3'))
    monkeypatch.setattr(assistant_panel, 'start_worker', lambda *args, **kwargs: None)
    dashboard.set_password(PASSWORD)
    with TestClient(dashboard.app) as client:
        yield client, assistant_panel.SERVICE


def login(client):
    response = client.post('/api/login', json={'password': PASSWORD})
    assert response.status_code == 200
    return {'Origin': 'http://testserver', 'X-CSRF-Token': response.json()['csrf']}


def test_meta_exposes_the_assistant_feature(panel):
    client, _service = panel
    assert client.get('/api/meta').json()['features']['assistant'] is True


def test_routes_require_login_and_writes_require_csrf(panel):
    client, service = panel
    assert client.get('/api/assistant/tasks').status_code == 401
    assert client.get('/api/assistant/warmup').status_code == 401
    assert client.get('/api/assistant/events').status_code == 401
    assert client.post('/api/assistant/tasks', json={'tool': 'status'}).status_code == 401
    assert client.post('/api/assistant/warmup', json={}).status_code == 401

    login(client)
    assert client.post('/api/assistant/tasks', json={'tool': 'status'}).status_code == 403
    assert client.post('/api/assistant/warmup', json={}).status_code == 403
    assert client.post('/api/assistant/tasks/missing/cancel').status_code == 403
    assert service.counts() == EMPTY_COUNTS


def test_task_submit_list_detail_cancel_and_events(panel):
    client, _service = panel
    headers = login(client)
    created = client.post(
        '/api/assistant/tasks',
        headers=headers,
        json={'tool': 'status', 'args': {}, 'prompt': '查看状态'},
    )
    assert created.status_code == 202
    task = created.json()['task']
    assert task['status'] == 'queued'
    assert task['tool'] == 'status'
    assert task['args'] == {}
    assert task['prompt'] == '查看状态'
    assert task['result'] is None
    assert task['error'] == ''
    assert task['actor'] == 'admin'
    assert task['created_at'] <= task['updated_at']

    listing = client.get('/api/assistant/tasks?limit=50&status=').json()
    assert [item['id'] for item in listing['tasks']] == [task['id']]
    assert listing['counts'] == {**EMPTY_COUNTS, 'queued': 1}
    assert client.get('/api/assistant/tasks?status=queued').json()['tasks'][0]['id'] == task['id']
    assert client.get('/api/assistant/tasks?status=bad').status_code == 400
    assert client.get('/api/assistant/tasks?limit=0').status_code == 400

    detail = client.get(f"/api/assistant/tasks/{task['id']}").json()
    assert detail['task']['id'] == task['id']
    assert [event['stage'] for event in detail['events']] == ['queued']
    event = detail['events'][0]
    assert event['task_id'] == task['id']
    assert event['ok'] is True
    assert event['tool'] == 'status'
    assert event['duration'] == 0

    cancelled = client.post(f"/api/assistant/tasks/{task['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()['task']['status'] == 'cancelled'
    assert client.post(f"/api/assistant/tasks/{task['id']}/cancel", headers=headers).status_code == 409

    after = client.get(
        f"/api/assistant/events?task_id={task['id']}&since={event['id']}"
    ).json()
    assert [item['stage'] for item in after['events']] == ['cancelled']
    assert client.get('/api/assistant/events?task_id=&since=').status_code == 200
    assert client.get('/api/assistant/tasks/missing').status_code == 404
    assert client.get('/api/assistant/events?task_id=missing').json() == {'events': []}


def test_unknown_tool_and_bad_payload_are_rejected(panel):
    client, service = panel
    headers = login(client)
    assert client.post('/api/assistant/tasks', headers=headers,
                       json={'tool': 'shell'}).status_code == 400
    assert client.post('/api/assistant/tasks', headers=headers,
                       json={'tool': 'status', 'args': []}).status_code == 400
    assert client.post('/api/assistant/tasks', headers=headers,
                       json={'tool': 'status', 'extra': 1}).status_code == 400
    assert client.get('/api/assistant/tasks').json()['tasks'] == []
    extra = client.post('/api/assistant/tasks', headers=headers,
                        json={'tool': 'status', 'args': {'demo': True}})
    assert extra.status_code == 202
    assert extra.json()['task']['args'] == {'demo': True}
    with pytest.raises(ValueError):
        service.submit('shell')


def test_process_next_runs_tool_and_records_events(service, monkeypatch):
    seen = []

    def run(args):
        seen.append(args)
        return {'ok': True, 'args': args}

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', run)
    task = service.submit('status', {}, prompt='p')
    done = service.process_next()
    assert done['status'] == 'done'
    assert done['result'] == {'ok': True, 'args': {}}
    assert done['error'] == ''
    assert seen == [{}]
    assert service.process_next() is None
    events = service.events(task_id=task['id'])
    assert [event['stage'] for event in events] == ['queued', 'running', 'done']
    assert all(event['ok'] for event in events)
    assert events[-1]['duration'] >= 0
    assert service.counts()['done'] == 1


def test_failed_tool_marks_task_and_records_error(service, monkeypatch):
    def explode(args):
        raise RuntimeError('采集失败')

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', explode)
    task = service.submit('status')
    failed = service.process_next()
    assert failed['status'] == 'failed'
    assert failed['result'] is None
    assert '采集失败' in failed['error']
    events = service.events(task_id=task['id'])
    assert [event['stage'] for event in events] == ['queued', 'running', 'failed']
    assert events[-1]['ok'] is False
    assert '采集失败' in events[-1]['error']


def test_tasks_persist_across_service_instances(tmp_path):
    path = tmp_path / 'assistant.sqlite3'
    first = AssistantService(path)
    task = first.submit('status')
    second = AssistantService(path)
    assert second.get_task(task['id']) == task
    assert second.list_tasks()[0]['id'] == task['id']
    assert second.counts() == {**EMPTY_COUNTS, 'queued': 1}


def test_two_service_instances_claim_each_task_once(tmp_path, monkeypatch):
    path = tmp_path / 'assistant.sqlite3'
    first = AssistantService(path)
    second = AssistantService(path)
    calls = []

    def run(args):
        calls.append(args)
        return {'ok': True}

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', run)
    one = first.submit('status')
    two = second.submit('status')
    claimed = {first.process_next()['id'], second.process_next()['id']}
    assert claimed == {one['id'], two['id']}
    assert len(calls) == 2
    assert first.process_next() is None
    assert second.process_next() is None


def test_store_schema_is_versioned_and_uses_wal(service):
    service.submit('status')
    db = sqlite3.connect(service.path)
    try:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 3
        assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            'assistant_tasks', 'assistant_events', 'assistant_warmup',
            'assistant_warmup_sends',
        } <= tables
        columns = {
            row[1] for row in db.execute('PRAGMA table_info(assistant_tasks)')
        }
        assert 'attachments' in columns
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_assistant_tasks_created'"
        ).fetchone() is not None
    finally:
        db.close()


def test_schema_v1_migrates_warmup_sends_and_keeps_rows(tmp_path):
    path = tmp_path / 'assistant.sqlite3'
    first = AssistantService(path)
    task = first.submit('status')
    db = sqlite3.connect(path)
    try:
        db.execute('DROP TABLE assistant_warmup_sends')
        db.execute('PRAGMA user_version=1')
        db.commit()
    finally:
        db.close()

    migrated = AssistantService(path)
    assert migrated.get_task(task['id'])['status'] == 'queued'
    assert migrated.get_task(task['id'])['attachments'] == []
    db = sqlite3.connect(path)
    try:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 3
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='assistant_warmup_sends'"
        ).fetchone() is not None
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_assistant_warmup_sends_day'"
        ).fetchone() is not None
    finally:
        db.close()
    assert Store(path).warmup_sent_today('2026-12-10') == 0
    assert AssistantService(path).warmup() == DEFAULT_WARMUP


def test_warmup_send_records_counts_and_excludes_attempted_targets(tmp_path):
    store = Store(tmp_path / 'assistant.sqlite3')
    day = '2026-12-10'
    assert store.warmup_sent_today(day) == 0
    assert store.warmup_attempted_targets(day) == set()

    store.record_warmup_send(day=day, target='111111', kind='group', ok=True)
    store.record_warmup_send(day=day, target='222222', kind='group', ok=False, error='发送失败')
    store.record_warmup_send(day=day, target='10001', kind='private', ok=True)
    assert store.warmup_sent_today(day) == 2
    assert store.warmup_attempted_targets(day) == {
        ('group', '111111'),
        ('group', '222222'),
        ('private', '10001'),
    }

    other = '2026-12-11'
    assert store.warmup_sent_today(other) == 0
    assert store.warmup_attempted_targets(other) == set()

    store.record_warmup_send(day=day, target='333333', kind='group', ok=False, error='x' * 600)
    db = sqlite3.connect(store.path)
    try:
        stored = db.execute(
            "SELECT error FROM assistant_warmup_sends WHERE target='333333'"
        ).fetchone()[0]
    finally:
        db.close()
    assert len(stored) == 500

    with pytest.raises(ValueError):
        store.record_warmup_send(day=day, target='', kind='group', ok=True)
    with pytest.raises(ValueError):
        store.record_warmup_send(day=day, target='1', kind='channel', ok=True)


def test_corrupt_warmup_json_warns_and_falls_back_to_defaults(service, caplog):
    assert service.warmup() == DEFAULT_WARMUP
    db = sqlite3.connect(service.path)
    try:
        db.execute(
            "INSERT INTO assistant_warmup(id,data) VALUES(1,'{broken') "
            'ON CONFLICT(id) DO UPDATE SET data=excluded.data'
        )
        db.commit()
    finally:
        db.close()

    with caplog.at_level(logging.WARNING, logger='assistant.store'):
        assert AssistantService(service.path).warmup() == DEFAULT_WARMUP
    messages = [record.getMessage() for record in caplog.records]
    assert any('warmup' in message.lower() for message in messages)
    assert not any('{broken' in message for message in messages)


def test_warmup_defaults_validation_and_persistence(service):
    assert service.warmup() == DEFAULT_WARMUP
    saved = service.save_warmup({
        'enabled': True,
        'groups': ['123456', '123456', '654321'],
        'private': True,
        'quiet_start': '22:30',
        'quiet_end': '07:15',
        'daily_cap': 5,
        'probability': 0.25,
    })
    expected = {
        'enabled': True,
        'groups': ['123456', '654321'],
        'private': True,
        'quiet_start': '22:30',
        'quiet_end': '07:15',
        'daily_cap': 5,
        'probability': 0.25,
    }
    assert saved == expected
    assert AssistantService(service.path).warmup() == expected
    for invalid in (
        {'groups': ['abc']},
        {'groups': '123456'},
        {'quiet_start': '25:00'},
        {'quiet_end': '8:00'},
        {'daily_cap': 0},
        {'daily_cap': True},
        {'probability': 1.5},
        {'probability': '0.5'},
        {'bogus': 1},
    ):
        with pytest.raises(ValueError):
            service.save_warmup(invalid)
    assert AssistantService(service.path).warmup() == expected


def test_warmup_api_persists_without_resetting_other_fields(panel):
    client, service = panel
    assert client.get('/api/assistant/warmup').status_code == 401
    headers = login(client)
    assert client.get('/api/assistant/warmup').json() == DEFAULT_WARMUP
    response = client.post('/api/assistant/warmup', headers=headers, json={'probability': 0.5})
    assert response.status_code == 200
    saved = client.get('/api/assistant/warmup').json()
    assert saved['probability'] == 0.5
    assert saved['enabled'] is False
    assert saved['quiet_start'] == '23:00'
    assert client.post('/api/assistant/warmup', headers=headers,
                       json={'probability': 2}).status_code == 400
    assert client.get('/api/assistant/warmup').json() == saved
    assert service.warmup() == saved


def test_worker_task_cancels_on_shutdown(monkeypatch):
    async def idle(_service=None):
        await asyncio.Event().wait()

    monkeypatch.setattr(assistant_panel, 'worker_loop', idle)
    monkeypatch.setattr(assistant_panel, 'WORKER_ENABLED', True)

    async def scenario():
        task = assistant_panel.start_worker()
        assert task is not None
        await asyncio.sleep(0)
        await asyncio.wait_for(assistant_panel.stop_worker(task), timeout=1)
        assert task.cancelled()

    asyncio.run(scenario())


def test_tool_timeout_fails_task_and_frees_worker(service, monkeypatch):
    import time

    def slow(_args):
        time.sleep(0.3)
        return {'ok': True}

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', slow)
    monkeypatch.setitem(tools.REGISTRY['status'], 'timeout', 0.05)
    task = service.submit('status')
    failed = service.process_next()
    assert failed['status'] == 'failed'
    assert '超时' in failed['error']
    events = service.events(task_id=task['id'])
    assert [event['stage'] for event in events] == ['queued', 'running', 'failed']


def test_recover_running_marks_interrupted_tasks(service):
    task = service.submit('status')
    claimed = service._store().claim_next()
    assert claimed['status'] == 'running'
    assert service.recover_running() == 1
    recovered = service.get_task(task['id'])
    assert recovered['status'] == 'failed'
    assert '中断' in recovered['error']
    events = service.events(task_id=task['id'])
    assert [event['stage'] for event in events] == ['queued', 'running', 'failed']
    assert service.recover_running() == 0


def test_cancel_wins_over_late_finish_without_done_event(service):
    task = service.submit('status')
    service._store().claim_next()
    service.cancel(task['id'])
    finished = service._store().finish_task(task['id'], 'done', result={'late': True})
    assert finished['status'] == 'cancelled'
    events = service.events(task_id=task['id'])
    assert [event['stage'] for event in events] == ['queued', 'running', 'cancelled']


def test_config_env_overrides_and_falls_back_safely(caplog):
    assert AssistantConfig.from_env({}) == AssistantConfig()
    configured = AssistantConfig.from_env({
        'ASSISTANT_MAX_QUEUED': '5',
        'ASSISTANT_MAX_RUNNING': '3',
        'ASSISTANT_DAILY_CAP': '1000',
    })
    assert (configured.max_queued, configured.max_running, configured.daily_cap) == (5, 3, 1000)

    with caplog.at_level(logging.WARNING, logger='assistant.config'):
        invalid = AssistantConfig.from_env({
            'ASSISTANT_MAX_QUEUED': '0',
            'ASSISTANT_MAX_RUNNING': 'abc',
            'ASSISTANT_DAILY_CAP': '10001',
        })
    assert invalid == AssistantConfig()
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 3
    assert all('使用默认值' in message for message in messages)


def test_service_reads_env_config(monkeypatch, tmp_path):
    monkeypatch.setenv('ASSISTANT_MAX_QUEUED', '7')
    monkeypatch.setenv('ASSISTANT_MAX_RUNNING', '2')
    monkeypatch.setenv('ASSISTANT_DAILY_CAP', '9')
    service = AssistantService(tmp_path / 'assistant.sqlite3')
    assert (
        service.config.max_queued,
        service.config.max_running,
        service.config.daily_cap,
    ) == (7, 2, 9)


def test_queue_limit_rejects_without_insert_and_limit_minus_one_allows(tmp_path):
    service = AssistantService(
        tmp_path / 'assistant.sqlite3',
        AssistantConfig(max_queued=2, max_running=10, daily_cap=100),
    )
    service.submit('status')
    service.submit('status')
    with pytest.raises(TaskLimit, match='队列已满'):
        service.submit('status')
    assert service.counts() == {**EMPTY_COUNTS, 'queued': 2}
    assert len(service.list_tasks()) == 2


def test_running_limit_rejects_without_insert_and_limit_minus_one_allows(tmp_path):
    path = tmp_path / 'assistant.sqlite3'
    service = AssistantService(
        path, AssistantConfig(max_queued=10, max_running=2, daily_cap=100)
    )
    service.submit('status')
    service._store().claim_next()
    service.submit('status')  # running == limit - 1 allows one more queued task
    service._store().claim_next()
    with pytest.raises(TaskLimit, match='同时执行'):
        service.submit('status')
    assert service.counts() == {**EMPTY_COUNTS, 'running': 2}
    assert len(service.list_tasks()) == 2


def test_daily_limit_rejects_without_insert_and_limit_minus_one_allows(tmp_path):
    service = AssistantService(
        tmp_path / 'assistant.sqlite3',
        AssistantConfig(max_queued=10, max_running=10, daily_cap=2),
    )
    service.submit('status')
    service.submit('status')  # created today == limit - 1 allows one more
    with pytest.raises(TaskLimit, match='今日任务'):
        service.submit('status')
    assert service.counts() == {**EMPTY_COUNTS, 'queued': 2}
    assert len(service.list_tasks()) == 2


def test_daily_limit_resets_after_day_rollover(tmp_path):
    path = tmp_path / 'assistant.sqlite3'
    service = AssistantService(
        path, AssistantConfig(max_queued=10, max_running=10, daily_cap=1)
    )
    first = service.submit('status')
    with pytest.raises(TaskLimit, match='今日任务'):
        service.submit('status')
    db = sqlite3.connect(path)
    try:
        db.execute(
            'UPDATE assistant_tasks SET created_at=? WHERE id=?',
            (time.time() - 2 * 86400, first['id']),
        )
        db.commit()
    finally:
        db.close()
    service.submit('status')
    assert service.counts() == {**EMPTY_COUNTS, 'queued': 2}


def test_panel_maps_task_limit_to_429(panel):
    client, service = panel
    service.config = AssistantConfig(max_queued=1, max_running=10, daily_cap=100)
    headers = login(client)
    assert client.post(
        '/api/assistant/tasks', headers=headers, json={'tool': 'status'}
    ).status_code == 202
    rejected = client.post(
        '/api/assistant/tasks', headers=headers, json={'tool': 'status'}
    )
    assert rejected.status_code == 429
    assert '队列已满' in rejected.json()['detail']
    assert service.counts() == {**EMPTY_COUNTS, 'queued': 1}


def test_finish_task_stores_and_returns_attachments(service):
    task = service.submit('status')
    service._store().claim_next()
    done = service._store().finish_task(
        task['id'], 'done', result={'ok': True},
        attachments=VALID_ATTACHMENTS, duration=0.1,
    )
    assert done['attachments'] == VALID_ATTACHMENTS
    assert service.get_task(task['id'])['attachments'] == VALID_ATTACHMENTS

    other = service.submit('status')
    service._store().claim_next()
    plain = service._store().finish_task(other['id'], 'done', result='完成')
    assert plain['attachments'] == []


@pytest.mark.parametrize('attachments', [
    'not-a-list',
    ['not-a-dict'],
    [{'name': '缺少类别', 'url': 'https://example.com'}],
    [{'name': 'x', 'kind': 'link', 'url': 'file:///etc/passwd'}],
    [{'name': 'x', 'kind': 'link', 'url': '/etc/passwd'}],
    [{'name': 'x', 'kind': 'link', 'url': 'javascript:alert(1)'}],
    [{'name': 'x', 'kind': 'link', 'url': '//evil.example/a'}],
    [{'name': 'x', 'kind': 'link', 'url': 'https://example.com\\evil'}],
    [{'name': 'x' * 121, 'kind': 'link', 'url': 'https://example.com'}],
    [{'name': 'x', 'kind': 'k' * 33, 'url': 'https://example.com'}],
    [{'name': 'x', 'kind': 'link', 'url': 'https://example.com/' + 'a' * 2000}],
])
def test_invalid_attachments_are_rejected(service, attachments):
    task = service.submit('status')
    service._store().claim_next()
    with pytest.raises(ValueError):
        service._store().finish_task(task['id'], 'done', attachments=attachments)
    current = service.get_task(task['id'])
    assert current['status'] == 'running'
    assert current['attachments'] == []


def test_validate_attachments_normalizes_entries():
    assert validate_attachments(None) == []
    assert validate_attachments([
        {'name': ' 报告 ', 'kind': ' link ', 'url': ' https://example.com/a '},
        {'name': '导出', 'kind': 'api', 'url': '/api/files/1'},
    ]) == [
        {'name': '报告', 'kind': 'link', 'url': 'https://example.com/a'},
        {'name': '导出', 'kind': 'api', 'url': '/api/files/1'},
    ]


def test_process_next_copies_result_attachments(service, monkeypatch):
    payload = {'ok': True, 'attachments': [dict(item) for item in VALID_ATTACHMENTS]}

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', lambda args: payload)
    task = service.submit('status')
    done = service.process_next()
    assert done['status'] == 'done'
    assert done['attachments'] == VALID_ATTACHMENTS
    assert done['result'] == payload
    assert payload['attachments'] == VALID_ATTACHMENTS
    assert service.events(task_id=task['id'])[-1]['stage'] == 'done'


def test_process_next_fails_task_on_invalid_attachments(service, monkeypatch):
    monkeypatch.setitem(
        tools.REGISTRY['status'], 'run',
        lambda args: {
            'ok': True,
            'attachments': [{'name': 'x', 'kind': 'link', 'url': 'file:///x'}],
        },
    )
    service.submit('status')
    failed = service.process_next()
    assert failed['status'] == 'failed'
    assert '附件格式无效' in failed['error']
    assert failed['attachments'] == []


def test_api_detail_includes_attachments(panel):
    client, service = panel
    headers = login(client)
    created = client.post(
        '/api/assistant/tasks', headers=headers, json={'tool': 'status'}
    ).json()['task']
    service._store().claim_next()
    service._store().finish_task(
        created['id'], 'done', result={'ok': True}, attachments=VALID_ATTACHMENTS
    )
    detail = client.get(f"/api/assistant/tasks/{created['id']}").json()
    assert detail['task']['attachments'] == VALID_ATTACHMENTS


def test_schema_v2_migrates_attachments_and_keeps_rows(tmp_path):
    path = tmp_path / 'assistant.sqlite3'
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            CREATE TABLE assistant_tasks (
                id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued','running','done','failed','cancelled')),
                tool TEXT NOT NULL,
                prompt TEXT NOT NULL DEFAULT '',
                args TEXT NOT NULL DEFAULT '{}',
                result TEXT,
                error TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_assistant_tasks_status_created
                ON assistant_tasks(status, created_at, id);
            CREATE TABLE assistant_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL REFERENCES assistant_tasks(id) ON DELETE CASCADE,
                at REAL NOT NULL,
                stage TEXT NOT NULL,
                tool TEXT NOT NULL,
                ok INTEGER NOT NULL,
                error TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                duration REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX idx_assistant_events_task ON assistant_events(task_id, id);
            CREATE TABLE assistant_warmup (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                data TEXT NOT NULL
            );
            CREATE TABLE assistant_warmup_sends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at REAL NOT NULL,
                day TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('group','private')),
                target TEXT NOT NULL,
                ok INTEGER NOT NULL,
                error TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_assistant_warmup_sends_day
                ON assistant_warmup_sends(day, kind, target);
            INSERT INTO assistant_tasks(
                id,created_at,updated_at,status,tool,prompt,args,result,error,actor
            ) VALUES(
                'legacy-task',100.0,100.0,'done','status','旧任务','{}','{"ok":true}','','admin'
            );
            INSERT INTO assistant_events(task_id,at,stage,tool,ok,error,detail,duration)
                VALUES('legacy-task',100.0,'done','status',1,'','',0.0);
            PRAGMA user_version=2;
        """)
        db.commit()
    finally:
        db.close()

    store = Store(path)
    task = store.get_task('legacy-task')
    assert task['status'] == 'done'
    assert task['prompt'] == '旧任务'
    assert task['result'] == {'ok': True}
    assert task['attachments'] == []
    assert [event['stage'] for event in store.events(task_id='legacy-task')] == ['done']

    db = sqlite3.connect(path)
    try:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 3
        columns = {
            row[1] for row in db.execute('PRAGMA table_info(assistant_tasks)')
        }
        assert 'attachments' in columns
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_assistant_tasks_created'"
        ).fetchone() is not None
        stored = db.execute(
            "SELECT attachments FROM assistant_tasks WHERE id='legacy-task'"
        ).fetchone()[0]
        assert stored == '[]'
    finally:
        db.close()


def test_count_helpers_validate_arguments(service):
    store = service._store()
    with pytest.raises(ValueError):
        store.count_status('bogus')
    with pytest.raises(ValueError):
        store.count_created_since('now')
    assert store.count_status('queued') == 0
    assert store.count_created_since(0) == 0
