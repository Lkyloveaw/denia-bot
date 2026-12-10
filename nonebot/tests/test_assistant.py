"""Assistant API, queue and persistence tests; no real sampling or worker threads."""
import asyncio
import logging
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_panel
import dashboard
from assistant import tools
from assistant.service import AssistantService
from assistant.store import DEFAULT_WARMUP, Store

PASSWORD = 'assistant-test-password'
EMPTY_COUNTS = {'queued': 0, 'running': 0, 'done': 0, 'failed': 0, 'cancelled': 0}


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
        assert db.execute('PRAGMA user_version').fetchone()[0] == 2
        assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            'assistant_tasks', 'assistant_events', 'assistant_warmup',
            'assistant_warmup_sends',
        } <= tables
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
    db = sqlite3.connect(path)
    try:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 2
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
