"""提醒面板 API：认证、CSRF、字段校验、筛选与中文错误。"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reminder_panel
from reminder_service import ReminderService

AUTH = {'X-Auth': 'ok'}
CSRF = {'X-CSRF-Token': 'ok'}
DUE = datetime(2030, 1, 1, 4, 0, tzinfo=timezone.utc).isoformat()


def authorized(req: Request) -> None:
    if req.headers.get('x-auth') != 'ok':
        raise HTTPException(401, '请登录')


def mutate(req: Request) -> None:
    authorized(req)
    if req.headers.get('x-csrf-token') != 'ok':
        raise HTTPException(403, 'CSRF 校验失败')


@pytest.fixture
def panel(tmp_path):
    app = FastAPI()
    reminder_panel.register(app, authorized=authorized, mutate=mutate, root=tmp_path)
    with TestClient(app) as client:
        yield client


def payload(**changes):
    values = {
        'owner_id': '10001',
        'scope': 'private:10001',
        'text': '喝水',
        'due_at': DUE,
        'timezone': 'Asia/Shanghai',
        'repeat': 'none',
    }
    values.update(changes)
    return values


def create(client, **changes):
    return client.post('/api/reminders', json=payload(**changes), headers={**AUTH, **CSRF})


def test_every_endpoint_requires_login_and_writes_require_csrf(panel):
    assert panel.get('/api/reminders').status_code == 401
    assert panel.post('/api/reminders', json={}).status_code == 401
    assert panel.post('/api/reminders/1').status_code == 401
    assert panel.post('/api/reminders/1/cancel').status_code == 401

    assert panel.get('/api/reminders', headers=AUTH).status_code == 200
    assert panel.post('/api/reminders', json=payload(), headers=AUTH).status_code == 403
    created = create(panel).json()['reminder']
    assert panel.post(
        f"/api/reminders/{created['id']}",
        json={'text': 'x'}, headers=AUTH).status_code == 403
    assert panel.post(
        f"/api/reminders/{created['id']}/cancel",
        json={}, headers=AUTH).status_code == 403
    assert panel.get('/api/reminders', headers=AUTH).json()['count'] == 1


def test_create_list_filter_and_no_secrets(panel):
    created = create(panel)
    assert created.status_code == 200
    reminder = created.json()['reminder']
    assert reminder['status'] == 'pending'
    assert reminder['text'] == '喝水'
    assert reminder['due_at_iso'].startswith('2030-01-01T04:00:00')
    assert 'path' not in reminder and 'sqlite' not in created.text

    assert create(panel, owner_id='10002', scope='group:20001', text='交作业').status_code == 200
    body = panel.get('/api/reminders', headers=AUTH).json()
    assert body['count'] == 2
    assert 'sqlite' not in panel.get('/api/reminders', headers=AUTH).text

    filtered = panel.get('/api/reminders?owner=10001', headers=AUTH).json()
    assert filtered['count'] == 1
    assert filtered['reminders'][0]['id'] == reminder['id']
    scoped = panel.get('/api/reminders?scope=group:20001', headers=AUTH).json()
    assert scoped['count'] == 1
    assert panel.get('/api/reminders?status=pending', headers=AUTH).json()['count'] == 2
    assert panel.get('/api/reminders?status=done', headers=AUTH).json()['count'] == 0
    assert panel.get('/api/reminders?owner=10001&status=done', headers=AUTH).json()['count'] == 0


@pytest.mark.parametrize('query', ['?limit=10', '?owner=1&owner=2', '?unknown=x'])
def test_list_rejects_unknown_or_duplicate_filters(panel, query):
    response = panel.get('/api/reminders' + query, headers=AUTH)
    assert response.status_code == 400
    assert response.json()['detail'] in ('不支持的筛选条件', '重复的筛选条件')


@pytest.mark.parametrize('body,detail', [
    ('not json', '请求须为有效 JSON'),
    ('[]', '请求须为对象'),
    ('{"owner_id": "10001", "extra": 1}', '包含未知字段'),
    ('{"owner_id": "10001", "scope": "private:10001", "text": "x"}', '缺少字段：due_at'),
    ('{"owner_id": "10001", "scope": "private:10001", "text": "", "due_at": "2030-01-01T00:00:00+00:00"}', '提醒内容不能为空'),
    ('{"owner_id": "10001", "scope": "private:../1", "text": "x", "due_at": "2030-01-01T00:00:00+00:00"}', '提醒范围须为 private:号码 或 group:号码'),
    ('{"owner_id": "10001", "scope": "private:10001", "text": "x", "due_at": "2020-01-01T00:00:00+00:00"}', '提醒时间必须在未来'),
    ('{"owner_id": "10001", "scope": "private:10001", "text": "x", "due_at": "2030-01-01T00:00:00+00:00", "timezone": "Mars/Base"}', '时区须为 IANA 名称，例如 Asia/Shanghai、UTC'),
])
def test_create_validation(panel, body, detail):
    response = panel.post(
        '/api/reminders', content=body,
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'})
    assert response.status_code == 400
    assert response.json()['detail'] == detail
    assert panel.get('/api/reminders', headers=AUTH).json()['count'] == 0


def test_body_size_is_capped(panel):
    response = panel.post(
        '/api/reminders',
        content=b'{"text":"' + b'x' * (17 * 1024) + b'"}',
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'})
    assert response.status_code == 400
    assert response.json()['detail'] == '请求内容过大'


def test_edit_and_cancel_are_admin_managed(panel):
    created = create(panel, owner_id='10001').json()['reminder']
    edited = panel.post(
        f"/api/reminders/{created['id']}",
        json={'text': '喝水 300ml', 'repeat': 'daily', 'quiet_start': '22:00', 'quiet_end': '08:00'},
        headers={**AUTH, **CSRF})
    assert edited.status_code == 200
    assert edited.json()['reminder']['text'] == '喝水 300ml'
    assert edited.json()['reminder']['repeat'] == 'daily'

    cancelled = panel.post(
        f"/api/reminders/{created['id']}/cancel", json={}, headers={**AUTH, **CSRF})
    assert cancelled.status_code == 200
    assert cancelled.json()['reminder']['status'] == 'cancelled'

    again = panel.post(
        f"/api/reminders/{created['id']}", json={'text': 'x'}, headers={**AUTH, **CSRF})
    assert again.status_code == 400
    assert '已结束' in again.json()['detail']


@pytest.mark.parametrize('path,body,method,detail', [
    ('/api/reminders/abc', {'text': 'x'}, 'post', '提醒编号无效'),
    ('/api/reminders/0', {'text': 'x'}, 'post', '提醒编号无效'),
    ('/api/reminders/1', {'extra': 1}, 'post', '包含未知字段'),
    ('/api/reminders/1', {}, 'post', '没有可修改的字段'),
    ('/api/reminders/1/cancel', {'extra': 1}, 'post', '包含未知字段'),
])
def test_edit_and_cancel_validation(panel, path, body, method, detail):
    response = getattr(panel, method)(path, json=body, headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json()['detail'] == detail


def test_missing_reminder_is_404(panel):
    response = panel.post('/api/reminders/999/cancel', json={}, headers={**AUTH, **CSRF})
    assert response.status_code == 404
    assert response.json()['detail'] == '提醒不存在'


def test_query_parameters_are_rejected_on_writes(panel):
    response = panel.post(
        '/api/reminders?admin=1', json=payload(), headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json()['detail'] == '不支持查询参数'


def test_store_failure_maps_to_503(tmp_path, monkeypatch):
    import sqlite3

    app = FastAPI()
    reminder_panel.register(app, authorized=authorized, mutate=mutate, root=tmp_path)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError('disk exploded')

    monkeypatch.setattr(ReminderService, 'list', broken)
    with TestClient(app) as client:
        response = client.get('/api/reminders', headers=AUTH)
    assert response.status_code == 503
    assert response.json()['detail'] == '提醒数据暂时不可用'
