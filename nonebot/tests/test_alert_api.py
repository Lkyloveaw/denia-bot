"""Alert explanation API: auth, CSRF, strict validation and Chinese errors."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import alert_explain_service
import alert_panel

AUTH = {'X-Auth': 'ok'}
CSRF = {'X-CSRF-Token': 'ok'}
RESULT = {
    'generated_at': '2026-12-11T08:00:00+00:00',
    'model': 'fake-model',
    'window_hours': 24,
    'bullets': ['一', '二', '三'],
    'suggestions': ['查看 nonebot.log。'],
    'log': {
        'name': 'nonebot.log',
        'label': '最新运行日志',
        'href': '#/logs?name=nonebot.log',
    },
    'events': [],
    'total_events': 0,
    'truncated': False,
    'fallback': False,
    'error': None,
    'note': None,
    'cached': False,
    'stale': False,
    'generated': True,
    'empty': True,
    'store_available': True,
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

    @app.get('/api/status/overview')
    def existing_overview(req: Request):
        authorized(req)
        return {'ok': True}

    alert_panel.register(app, authorized=authorized, mutate=mutate)
    calls = []

    async def explain(*, refresh=False, window_hours=24):
        calls.append((refresh, window_hours))
        return RESULT

    monkeypatch.setattr(alert_explain_service, 'explain', explain)
    return TestClient(app), calls


def test_explain_requires_login(panel):
    client, calls = panel
    assert client.get('/api/status/explain').status_code == 401
    assert client.post('/api/status/explain', json={}).status_code == 401
    assert calls == []


def test_get_serves_current_without_csrf(panel):
    client, calls = panel
    response = client.get('/api/status/explain', headers=AUTH)
    assert response.status_code == 200
    assert response.json() == RESULT
    assert calls == [(False, 24)]


def test_post_requires_csrf(panel):
    client, calls = panel
    response = client.post('/api/status/explain', json={}, headers=AUTH)
    assert response.status_code == 403
    assert response.json()['detail'] == 'CSRF 校验失败'
    assert calls == []


def test_post_refresh_defaults_to_true(panel):
    client, calls = panel
    response = client.post(
        '/api/status/explain', json={}, headers={**AUTH, **CSRF})
    assert response.status_code == 200
    assert response.json() == RESULT
    assert calls == [(True, 24)]


def test_post_accepts_explicit_refresh_false_and_window(panel):
    client, calls = panel
    response = client.post(
        '/api/status/explain',
        json={'refresh': False, 'window_hours': 72},
        headers={**AUTH, **CSRF},
    )
    assert response.status_code == 200
    assert calls == [(False, 72)]


def test_get_rejects_query_parameters(panel):
    client, calls = panel
    response = client.get('/api/status/explain?window_hours=24', headers=AUTH)
    assert response.status_code == 400
    assert response.json()['detail'] == '不支持查询参数'
    assert calls == []


def test_post_rejects_query_parameters(panel):
    client, calls = panel
    response = client.post(
        '/api/status/explain?window_hours=24',
        json={},
        headers={**AUTH, **CSRF},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == '不支持查询参数'
    assert calls == []


@pytest.mark.parametrize('body,detail', [
    ('not json', '请求须为有效 JSON'),
    ('[]', '请求须为对象'),
    ('{"refresh": "yes"}', 'refresh 须为布尔值'),
    ('{"refresh": 1}', 'refresh 须为布尔值'),
    ('{"window_hours": "24"}', 'window_hours 须为整数'),
    ('{"window_hours": true}', 'window_hours 须为整数'),
    ('{"window_hours": 0}', 'window_hours 须在 1 到 72 之间'),
    ('{"window_hours": 73}', 'window_hours 须在 1 到 72 之间'),
    ('{"refresh": true, "extra": 1}', '包含未知字段'),
])
def test_post_validation(panel, body, detail):
    client, calls = panel
    response = client.post(
        '/api/status/explain',
        content=body,
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == detail
    assert calls == []


def test_body_size_is_capped(panel):
    client, calls = panel
    response = client.post(
        '/api/status/explain',
        content=b'{"refresh": true, "padding": "' + b'x' * (17 * 1024) + b'"}',
        headers={**AUTH, **CSRF, 'Content-Type': 'application/json'},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == '请求内容过大'
    assert calls == []


def test_throttled_refresh_returns_429(panel, monkeypatch):
    client, calls = panel

    async def explain(*, refresh=False, window_hours=24):
        calls.append((refresh, window_hours))
        raise alert_explain_service.AlertExplainThrottled(
            '告警解释刷新过于频繁，请稍后再试')

    monkeypatch.setattr(alert_explain_service, 'explain', explain)
    response = client.post(
        '/api/status/explain', json={}, headers={**AUTH, **CSRF})
    assert response.status_code == 429
    assert response.json()['detail'] == '告警解释刷新过于频繁，请稍后再试'


def test_unexpected_failure_is_chinese_and_hides_internal_path(panel, monkeypatch):
    client, _calls = panel

    async def explain(*, refresh=False, window_hours=24):
        raise RuntimeError('C:/secret/statuscard.sqlite3')

    monkeypatch.setattr(alert_explain_service, 'explain', explain)

    for response in (
        client.get('/api/status/explain', headers=AUTH),
        client.post('/api/status/explain', json={}, headers={**AUTH, **CSRF}),
    ):
        assert response.status_code == 503
        assert response.json()['detail'] == '告警解释暂时不可用'
        assert 'secret' not in response.text
        assert 'sqlite' not in response.text


def test_explain_route_does_not_replace_existing_status_routes(panel):
    client, _calls = panel
    assert client.get('/api/status/overview', headers=AUTH).json() == {'ok': True}
    assert client.get('/api/status/explain', headers=AUTH).status_code == 200
