"""Briefing API: auth, CSRF, strict validation and clear Chinese errors."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import briefing_panel
import briefing_service

AUTH = {'X-Auth': 'ok'}
CSRF = {'X-CSRF-Token': 'ok'}

SETTINGS = briefing_service.default_settings()
VIEW = {
    'settings': SETTINGS,
    'last_sends': {
        'morning': {
            'last_key': '2026-12-11',
            'last_status': 'sent',
            'last_at': '2026-12-11T00:00:00+00:00',
            'last_error': None,
            'baseline_at': '2026-12-10T00:00:00+00:00',
        },
    },
    'now': '2026-12-11T00:00:00+00:00',
}
PREVIEW = {
    'period': 'morning',
    'period_key': '2026-12-11',
    'title': '早间简报',
    'generated_at': '2026-12-11T00:00:00+00:00',
    'model': 'test-model',
    'bullets': ['要点一', '要点二', '要点三'],
    'paragraph': '一段总结。',
    'fallback': False,
    'error': None,
    'sources': [],
    'items': [],
    'items_truncated': False,
    'errors': [],
    'new_ids': [],
    'baseline': True,
    'baseline_at': None,
    'include_kinds': list(briefing_service.KINDS),
    'warning': None,
    'targets': [],
    'quiet': False,
    'enabled': False,
    'next_due_at': '2026-12-12T08:00:00+08:00',
    'would_send': False,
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
    briefing_panel.register(app, authorized=authorized, mutate=mutate)
    calls = []
    preview_value = PREVIEW

    monkeypatch.setattr(briefing_service, 'settings_view', lambda: VIEW)
    monkeypatch.setattr(briefing_service, 'last_sends', lambda: {})

    def save_settings(raw):
        calls.append(('save', raw))
        if raw.get('bad'):
            raise briefing_service.SettingsError('简报设置无效')
        return {**SETTINGS, **raw}

    async def preview():
        calls.append(('preview',))
        if isinstance(preview_value, BaseException):
            raise preview_value
        return PREVIEW

    def request_send(kind=None):
        calls.append(('send', kind))
        if kind is None:
            raise briefing_service.SettingsError('尚未配置发送目标')
        return {'request_id': 'abc', 'kind': kind}

    monkeypatch.setattr(briefing_service, 'save_settings', save_settings)
    monkeypatch.setattr(briefing_service, 'preview', preview)
    monkeypatch.setattr(briefing_service, 'request_send', request_send)
    return TestClient(app), calls


def test_all_endpoints_require_login(panel):
    client, calls = panel
    assert client.get('/api/briefings/settings').status_code == 401
    assert client.post('/api/briefings/settings', json={}).status_code == 401
    assert client.get('/api/briefings/preview').status_code == 401
    assert client.post('/api/briefings/send', json={}).status_code == 401
    assert calls == []


def test_query_parameters_are_rejected(panel):
    client, _calls = panel
    assert client.get(
        '/api/briefings/settings?x=1', headers=AUTH).status_code == 400
    assert client.get(
        '/api/briefings/settings?x=1', headers=AUTH).json()['detail'] == \
        '不支持查询参数'
    assert client.get(
        '/api/briefings/preview?period=morning', headers=AUTH).status_code == 400


def test_settings_get_returns_view(panel):
    client, _calls = panel
    response = client.get('/api/briefings/settings', headers=AUTH)
    assert response.status_code == 200
    assert response.json() == VIEW


def test_settings_post_requires_csrf(panel):
    client, calls = panel
    body = {'settings': {'enabled': True}}
    assert client.post(
        '/api/briefings/settings', json=body, headers=AUTH).status_code == 403
    assert calls == []

    response = client.post(
        '/api/briefings/settings', json=body, headers={**AUTH, **CSRF})
    assert response.status_code == 200
    assert response.json()['settings']['enabled'] is True
    assert calls == [('save', {'enabled': True})]


@pytest.mark.parametrize('body,detail', [
    ({'settings': 'x'}, 'settings 须为对象'),
    ({'settings': {}, 'extra': 1}, '包含未知字段'),
])
def test_settings_post_rejects_bad_bodies(panel, body, detail):
    client, calls = panel
    response = client.post(
        '/api/briefings/settings', json=body, headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json() == {'detail': detail}
    assert calls == []


def test_settings_post_surfaces_validation_errors(panel):
    client, _calls = panel
    response = client.post(
        '/api/briefings/settings', json={'settings': {'bad': True}},
        headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json() == {'detail': '简报设置无效'}


def test_preview_returns_service_payload(panel):
    client, calls = panel
    response = client.get('/api/briefings/preview', headers=AUTH)
    assert response.status_code == 200
    assert response.json() == PREVIEW
    assert calls == [('preview',)]


def test_preview_failures_use_chinese_503(panel, monkeypatch):
    client, _calls = panel

    async def broken():
        raise RuntimeError('内部堆栈')

    monkeypatch.setattr(briefing_service, 'preview', broken)
    response = client.get('/api/briefings/preview', headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {'detail': '简报预览暂时不可用'}

    async def invalid():
        raise briefing_service.SettingsError('简报设置文件无法解析')

    monkeypatch.setattr(briefing_service, 'preview', invalid)
    response = client.get('/api/briefings/preview', headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {'detail': '简报设置文件无法解析'}


def test_send_requires_csrf_and_explicit_confirmation(panel):
    client, calls = panel
    body = {'kind': 'morning', 'confirm': True}
    assert client.post(
        '/api/briefings/send', json=body, headers=AUTH).status_code == 403
    assert calls == []

    missing = client.post(
        '/api/briefings/send', json={'kind': 'morning'},
        headers={**AUTH, **CSRF})
    assert missing.status_code == 400
    assert missing.json()['detail'] == '需要显式确认才能发送简报'

    false_confirm = client.post(
        '/api/briefings/send', json={'kind': 'morning', 'confirm': False},
        headers={**AUTH, **CSRF})
    assert false_confirm.status_code == 400
    assert calls == []


def test_send_queues_an_explicit_request(panel):
    client, calls = panel
    response = client.post(
        '/api/briefings/send', json={'kind': 'evening', 'confirm': True},
        headers={**AUTH, **CSRF})
    assert response.status_code == 202
    assert response.json() == {
        'queued': True,
        'request': {'request_id': 'abc', 'kind': 'evening'},
    }
    assert calls == [('send', 'evening')]


@pytest.mark.parametrize('body,detail', [
    ({'kind': 'moon', 'confirm': True}, '简报类型无效'),
    ({'kind': 1, 'confirm': True}, '简报类型无效'),
    ({'confirm': True, 'extra': 1}, '包含未知字段'),
])
def test_send_rejects_invalid_bodies(panel, body, detail):
    client, calls = panel
    response = client.post(
        '/api/briefings/send', json=body, headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json() == {'detail': detail}
    assert calls == []


def test_send_surfaces_settings_error(panel):
    client, _calls = panel
    response = client.post(
        '/api/briefings/send', json={'confirm': True},
        headers={**AUTH, **CSRF})
    assert response.status_code == 400
    assert response.json() == {'detail': '尚未配置发送目标'}
