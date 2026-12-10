import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import dashboard as d


def test_index_serves_built_spa_or_503(tmp_path):
    with patch.object(d, 'WEB_DIR', tmp_path):
        with TestClient(d.app) as client:
            missing = client.get('/')
            assert missing.status_code == 503
            (tmp_path / 'index.html').write_text('<!doctype html><div id="app"></div>', encoding='utf-8')
            ok = client.get('/')
            assert ok.status_code == 200
            assert ok.headers['cache-control'] == 'no-store'
            assert '<div id="app">' in ok.text


def test_meta_is_public_and_has_no_secret(tmp_path):
    (tmp_path / 'build.json').write_text(
        '{"commit":"abc123","built_at":"2026-12-10T00:00:00Z"}', encoding='utf-8'
    )
    with patch.object(d, 'WEB_DIR', tmp_path):
        with TestClient(d.app) as client:
            body = client.get('/api/meta').json()
    assert body['version']
    assert body['build']['commit'] == 'abc123'
    text = json.dumps(body).lower()
    assert 'api_key' not in text and 'password' not in text and 'cookie' not in text


def test_overview_requires_login():
    with TestClient(d.app) as client:
        assert client.get('/api/overview').status_code == 401


def test_legacy_serves_old_dashboard_with_banner(tmp_path):
    html = tmp_path / 'dashboard.html'
    html.write_text('<!doctype html><html><body><main>old</main></body></html>', encoding='utf-8')
    with patch.object(d, 'LEGACY_HTML', html):
        with TestClient(d.app) as client:
            response = client.get('/legacy')
    assert response.status_code == 200
    assert '<main>old</main>' in response.text
    assert '旧版页面' in response.text
    assert 'href="/"' in response.text
