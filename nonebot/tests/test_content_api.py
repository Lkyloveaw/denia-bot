"""Content timeline API: auth, strict query validation and forwarding."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import content_panel
import content_service

AUTH = {'X-Auth': 'ok'}
VIEW = {
    'items': [],
    'next_cursor': None,
    'has_more': False,
    'generated_at': '2026-12-11T00:00:00+00:00',
    'errors': [],
}


def authorized(req: Request) -> None:
    if req.headers.get('x-auth') != 'ok':
        raise HTTPException(401, '请登录')


@pytest.fixture
def client(monkeypatch, tmp_path):
    app = FastAPI()
    content_panel.register(app, authorized=authorized)
    real = content_service.timeline
    data_dir = tmp_path / 'data'

    def timeline(**kwargs):
        return real(data_dir=data_dir, **kwargs)

    monkeypatch.setattr(content_service, 'timeline', timeline)
    return TestClient(app)


def test_timeline_requires_login(client):
    response = client.get('/api/timeline')
    assert response.status_code == 401
    assert response.json() == {'detail': '请登录'}


def test_empty_timeline_is_a_normal_response(client):
    response = client.get('/api/timeline', headers=AUTH)
    assert response.status_code == 200
    assert response.json()['items'] == []
    assert response.json()['has_more'] is False
    assert response.json()['next_cursor'] is None
    assert response.json()['generated_at'].startswith('20')


def test_unknown_and_repeated_query_parameters_are_rejected(client):
    response = client.get('/api/timeline?foo=1', headers=AUTH)
    assert response.status_code == 400
    assert response.json()['detail'].startswith('不支持的查询参数')

    response = client.get(
        '/api/timeline?source=bilibili&source=game_event', headers=AUTH)
    assert response.status_code == 400
    assert 'source' in response.json()['detail']


@pytest.mark.parametrize('query', [
    'source=weather',
    'account=',
    'session=group:12345',
    'since=not-a-time',
    'until=2026-99-99',
    'limit=0',
    'limit=101',
    'limit=x',
    'cursor=not-a-cursor',
])
def test_invalid_query_values_are_400_with_a_chinese_message(client, query):
    response = client.get(f'/api/timeline?{query}', headers=AUTH)
    assert response.status_code == 400
    assert response.json()['detail'].startswith('查询参数无效：')


def test_query_is_forwarded(monkeypatch):
    captured = {}

    def fake(**kwargs):
        captured.update(kwargs)
        return VIEW

    app = FastAPI()
    content_panel.register(app, authorized=authorized)
    monkeypatch.setattr(content_service, 'timeline', fake)
    client = TestClient(app)
    response = client.get(
        '/api/timeline?source=bilibili&account=42'
        '&session=1000:group:12345'
        '&since=2023-01-01T00%3A00%3A00%2B00%3A00'
        '&until=1700000000&cursor=abc&limit=2',
        headers=AUTH,
    )

    assert response.status_code == 200
    assert response.json() == VIEW
    assert captured == {
        'source': 'bilibili',
        'account': '42',
        'session': '1000:group:12345',
        'since': '2023-01-01T00:00:00+00:00',
        'until': '1700000000',
        'cursor': 'abc',
        'limit': '2',
    }


def test_unexpected_failure_is_a_chinese_503(monkeypatch):
    def broken(**_kwargs):
        raise RuntimeError('internal stack')

    app = FastAPI()
    content_panel.register(app, authorized=authorized)
    monkeypatch.setattr(content_service, 'timeline', broken)
    response = TestClient(app).get('/api/timeline', headers=AUTH)

    assert response.status_code == 503
    assert response.json() == {'detail': '内容时间线暂时不可用'}
