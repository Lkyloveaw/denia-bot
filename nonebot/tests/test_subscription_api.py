"""Subscriptions API: auth, CSRF, strict validation and clear Chinese errors."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import subscription_panel
import subscription_service
import summary_service

AUTH = {'X-Auth': 'ok'}
CSRF = {'X-CSRF-Token': 'ok'}
SUMMARY = {
    'generated_at': '2026-12-11T08:00:00+00:00',
    'model': None,
    'bullets': [],
    'paragraph': '当前没有需要总结的订阅条目。',
    'fallback': False,
    'error': None,
    'sources': [],
    'items': [],
    'items_truncated': False,
    'new_ids': [],
    'baseline': True,
    'baseline_at': '2026-12-11T08:00:00+00:00',
    'cached': False,
    'warning': None,
    'errors': [],
}
SNAPSHOT = {
    'items': [],
    'errors': [{'kind': 'bilibili', 'reason': 'B站订阅数据暂不可读'}],
    'generated_at': '2026-12-11T08:00:00+00:00',
}


def authorized(req: Request) -> None:
    if req.headers.get('x-auth') != 'ok':
        raise HTTPException(401, '请登录')


def mutate(req: Request) -> None:
    authorized(req)
    if req.headers.get('x-csrf-token') != 'ok':
        raise HTTPException(403, 'CSRF 校验失败')


@pytest.fixture
def panel(monkeypatch):
    app = FastAPI()
    subscription_panel.register(app, authorized=authorized, mutate=mutate)
    calls = []

    def snapshot():
        return SNAPSHOT

    async def summarize(*, refresh=False, data_dir=None, now=None):
        calls.append(refresh)
        return SUMMARY

    monkeypatch.setattr(subscription_service, 'snapshot', snapshot)
    monkeypatch.setattr(summary_service, 'summarize', summarize)
    return TestClient(app), calls


def test_subscriptions_require_login(panel):
    client, _calls = panel
    assert client.get('/api/subscriptions').status_code == 401
    assert client.get('/api/subscriptions/summary').status_code == 401
    assert client.post('/api/subscriptions/summary', json={}).status_code == 401

    response = client.get('/api/subscriptions', headers=AUTH)
    assert response.status_code == 200
    assert response.json() == SNAPSHOT


def test_subscriptions_reject_query_parameters(panel):
    client, _calls = panel
    response = client.get('/api/subscriptions?kind=weather', headers=AUTH)
    assert response.status_code == 400
    assert response.json()['detail'] == '不支持查询参数'


def test_summary_get_uses_authorized_orchestrator(panel):
    client, calls = panel
    response = client.get('/api/subscriptions/summary', headers=AUTH)
    assert response.status_code == 200
    assert response.json() == SUMMARY
    assert calls == [False]

    assert client.get(
        '/api/subscriptions/summary?refresh=1', headers=AUTH).status_code == 400


def test_summary_post_requires_csrf(panel):
    client, calls = panel
    assert client.post('/api/subscriptions/summary', json={}, headers=AUTH).status_code == 403
    assert calls == []

    response = client.post(
        '/api/subscriptions/summary', json={}, headers={**AUTH, **CSRF})
    assert response.status_code == 200
    assert response.json() == SUMMARY
    assert calls == [True]


def test_summary_post_accepts_explicit_refresh_false(panel):
    client, calls = panel
    response = client.post(
        '/api/subscriptions/summary', json={'refresh': False}, headers={**AUTH, **CSRF})
    assert response.status_code == 200
    assert calls == [False]


@pytest.mark.parametrize('body,detail', [
    ('not json', '请求须为有效 JSON'),
    ('[]', '请求须为对象'),
    ('{"refresh": "yes"}', 'refresh 须为布尔值'),
    ('{"refresh": true, "extra": 1}', '包含未知字段'),
])
def test_summary_post_validation(panel, body, detail):
    client, _calls = panel
    response = client.post(
        '/api/subscriptions/summary',
        content=body,
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == detail


def test_summary_body_size_is_capped(panel):
    client, _calls = panel
    response = client.post(
        '/api/subscriptions/summary',
        content=b'{"refresh": true, "padding": "' + b'x' * (17 * 1024) + b'"}',
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == '请求内容过大'


def test_throttled_summary_maps_to_429(panel, monkeypatch):
    client, _calls = panel

    async def refused(*, refresh=False, data_dir=None, now=None):
        raise summary_service.SummaryThrottled('摘要刷新过于频繁，请稍后再试')

    monkeypatch.setattr(summary_service, 'summarize', refused)
    response = client.post(
        '/api/subscriptions/summary', json={'refresh': True}, headers={**AUTH, **CSRF})
    assert response.status_code == 429
    assert response.json()['detail'] == '摘要刷新过于频繁，请稍后再试'


def test_snapshot_failure_maps_to_503(panel, monkeypatch):
    client, _calls = panel

    def broken():
        raise RuntimeError('database exploded')

    monkeypatch.setattr(subscription_service, 'snapshot', broken)
    response = client.get('/api/subscriptions', headers=AUTH)
    assert response.status_code == 503
    assert response.json()['detail'] == '订阅数据暂时不可用'
