"""Proxy priority and OAuth-status API tests for the parser auth panel.

The tests register the panel on a local FastAPI app and patch
``parser_settings.PATH`` to a temporary config, so no dashboard state or real
parser credentials are touched.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import parser_auth_panel
import parser_settings

CSRF_HEADERS = {'Origin': 'http://testserver', 'X-CSRF-Token': 'csrf'}


def make_client() -> TestClient:
    app = FastAPI()

    def authorized(req: Request):
        if req.cookies.get('admin_session') != 'session':
            raise HTTPException(401, '请登录')
        return 'session'

    def mutate(req: Request):
        authorized(req)
        origin = req.headers.get('origin', '')
        if (
            req.headers.get('x-csrf-token') != 'csrf'
            or not origin
            or urlsplit(origin).netloc != req.headers.get('host')
        ):
            raise HTTPException(403, '请求来源无效')

    parser_auth_panel.register(app, authorized=authorized, mutate=mutate)
    return TestClient(app)


class ParserProxyApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name) / 'config.json'
        path_patch = patch.object(parser_settings, 'PATH', self.config)
        path_patch.start()
        self.addCleanup(path_patch.stop)
        self.client = make_client()
        self.client.cookies.set('admin_session', 'session')

    def _get_model(self) -> dict:
        response = self.client.get('/api/parser/proxy')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _post(self, payload: dict):
        return self.client.post('/api/parser/proxy', json=payload, headers=CSRF_HEADERS)

    def test_proxy_rules_are_explicit_and_require_login(self):
        self.assertEqual(make_client().get('/api/parser/proxy').status_code, 401)
        model = self._get_model()
        self.assertEqual(
            [rule['source'] for rule in model['rules']],
            ['platform_proxy', 'general_proxy', 'direct'],
        )
        self.assertEqual(model['effective_priority'], [
            'platform_proxy', 'general_proxy', 'direct',
        ])
        platform_rule = model['rules'][0]
        self.assertFalse(platform_rule['supported'])
        self.assertIn('不支持平台独立代理地址', platform_rule['detail'])
        self.assertFalse(model['supported']['platform_proxy'])
        self.assertTrue(model['supported']['general_proxy'])
        self.assertFalse(model['platform_proxy']['supported'])
        self.assertIn('不支持平台独立代理地址', model['platform_proxy']['reason'])
        self.assertFalse(model['general']['configured'])
        self.assertIsNone(model['general']['valid'])
        self.assertEqual(model['general']['masked'], '')
        bilibili = model['platforms']['bilibili']
        self.assertFalse(bilibili['use_proxy'])
        self.assertEqual(bilibili['effective'], 'direct')
        self.assertEqual(bilibili['effective_priority'], 3)
        self.assertIn('直连', bilibili['reason'])

    def test_proxy_post_requires_auth_and_csrf(self):
        version = self._get_model()['version']
        payload = {'version': version, 'proxy': 'http://127.0.0.1:7890'}
        self.assertEqual(
            make_client().post('/api/parser/proxy', json=payload).status_code, 401
        )
        self.assertEqual(
            self.client.post('/api/parser/proxy', json=payload).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                '/api/parser/proxy',
                json=payload,
                headers={'Origin': 'http://testserver', 'X-CSRF-Token': 'wrong'},
            ).status_code,
            403,
        )
        self.assertEqual(self._post(payload).status_code, 200)

    def test_proxy_url_validation(self):
        version = self._get_model()['version']
        bad_urls = (
            'not a url',
            'ftp://127.0.0.1:21',
            'socks5://127.0.0.1:1080',
            'http://',
            'http://127.0.0.1:99999',
            'http://127.0.0.1:7890/path',
            'http://127.0.0.1:7890?x=1',
            'http://127.0.0.1:7890#frag',
            r'http://127.0.0.1:7890\evil',
        )
        for url in bad_urls:
            with self.subTest(url=url):
                response = self._post({'version': version, 'proxy': url})
                self.assertEqual(response.status_code, 400, response.text)
                self.assertFalse(self.config.exists())

        for url in (
            'http://127.0.0.1:7890',
            'https://user:pass@proxy.example:8443',
            'http://[::1]:7890',
        ):
            with self.subTest(url=url):
                data = self._get_model()
                response = self._post({'version': data['version'], 'proxy': url})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.json()['proxy']['general']['configured'])
                self.assertTrue(response.json()['proxy']['general']['valid'])
                self.assertNotIn(url, response.text)
                self.assertIn('://***', response.json()['proxy']['general']['masked'])

    def test_stored_proxy_is_masked_and_drives_platform_priority(self):
        version = self._get_model()['version']
        response = self._post(
            {
                'version': version,
                'proxy': 'http://proxy.internal:7890',
                'use_proxy': {'bilibili': True},
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()['proxy']
        self.assertTrue(model['general']['configured'])
        self.assertEqual(model['general']['masked'], 'http://***')
        self.assertEqual(model['general']['scheme'], 'http')
        self.assertNotIn('proxy.internal', response.text)
        self.assertEqual(model['platforms']['bilibili']['effective'], 'proxy')
        self.assertEqual(model['platforms']['bilibili']['effective_priority'], 2)
        self.assertEqual(model['platforms']['xhs']['effective'], 'direct')
        self.assertIn('未启用', model['platforms']['xhs']['reason'])
        self.assertTrue(model['platforms']['bilibili']['use_proxy'])

        model = self._get_model()
        self.assertEqual(model['platforms']['bilibili']['effective'], 'proxy')
        self.assertEqual(model['platforms']['xhs']['effective'], 'direct')
        self.assertNotIn('proxy.internal', json.dumps(model, ensure_ascii=False))
        entries = {
            item['__template_key']: item
            for item in parser_settings.load()['parsers_template']
        }
        self.assertTrue(entries['bilibili']['use_proxy'])
        self.assertFalse(entries['xhs']['use_proxy'])

        response = self._post({
            'version': model['version'],
            'use_proxy': {'bilibili': False},
        })
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['proxy']['platforms']['bilibili']
        self.assertFalse(bilibili['use_proxy'])
        self.assertEqual(bilibili['effective'], 'direct')

    def test_use_proxy_without_general_proxy_is_direct_with_reason(self):
        version = self._get_model()['version']
        response = self._post({
            'version': version,
            'use_proxy': {'bilibili': True},
        })
        self.assertEqual(response.status_code, 200, response.text)
        platform = response.json()['proxy']['platforms']['bilibili']
        self.assertTrue(platform['use_proxy'])
        self.assertEqual(platform['effective'], 'direct')
        self.assertEqual(platform['effective_priority'], 3)
        self.assertIn('未配置通用代理', platform['reason'])

    def test_clear_proxy_restores_direct(self):
        version = self._get_model()['version']
        self.assertEqual(
            self._post({
                'version': version,
                'proxy': 'http://127.0.0.1:7890',
                'use_proxy': {'xhs': True},
            }).status_code,
            200,
        )
        model = self._get_model()
        self.assertEqual(
            self._post({'version': model['version'], 'clear_proxy': True}).status_code,
            200,
        )
        model = self._get_model()
        self.assertFalse(model['general']['configured'])
        self.assertEqual(model['platforms']['xhs']['effective'], 'direct')
        self.assertIn('未配置通用代理', model['platforms']['xhs']['reason'])
        self.assertFalse(parser_settings.load().get('proxy'))

    def test_platform_proxy_and_unknown_fields_are_rejected(self):
        version = self._get_model()['version']
        for payload in (
            {'version': version, 'platform_proxy': {'bilibili': 'http://127.0.0.1:1'}},
            {'version': version, 'unknown': True},
        ):
            with self.subTest(payload=payload):
                response = self._post(payload)
                self.assertEqual(response.status_code, 400, response.text)
        response = self._post({
            'version': version,
            'use_proxy': {'not-a-platform': True},
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('不支持', response.json()['detail'])
        response = self._post({
            'version': version,
            'use_proxy': {'bilibili': 'yes'},
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.config.exists())

    def test_stale_version_conflicts(self):
        model = self._get_model()
        response = self._post({
            'version': model['version'],
            'proxy': 'http://127.0.0.1:7890',
        })
        self.assertEqual(response.status_code, 200, response.text)
        response = self._post({
            'version': model['version'],
            'clear_proxy': True,
        })
        self.assertEqual(response.status_code, 409, response.text)

    def test_invalid_stored_proxy_is_reported_without_leaking(self):
        model = self._get_model()
        response = self._post({
            'version': model['version'],
            'proxy': 'http://127.0.0.1:7890',
            'use_proxy': {'bilibili': True},
        })
        self.assertEqual(response.status_code, 200, response.text)
        raw = json.loads(self.config.read_text(encoding='utf-8'))
        raw['proxy'] = 'ftp://secret-proxy:8080'
        self.config.write_text(json.dumps(raw), encoding='utf-8')

        response = self.client.get('/api/parser/proxy')
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()
        self.assertTrue(model['general']['configured'])
        self.assertFalse(model['general']['valid'])
        self.assertNotIn('secret-proxy', response.text)
        self.assertEqual(model['platforms']['bilibili']['effective'], 'proxy')
        self.assertIn('无效', model['platforms']['bilibili']['reason'])

    def test_no_modification_returns_400(self):
        version = self._get_model()['version']
        response = self._post({'version': version})
        self.assertEqual(response.status_code, 400)
        response = self._post({
            'version': version,
            'proxy': 'http://127.0.0.1:7890',
            'clear_proxy': True,
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.config.exists())


class ParserOAuthStatusTest(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_oauth_is_disabled_with_a_reason(self):
        self.assertEqual(self.client.get('/api/parser/oauth').status_code, 401)
        self.client.cookies.set('admin_session', 'session')
        response = self.client.get('/api/parser/oauth')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertFalse(data['supported'])
        self.assertFalse(data['configured'])
        self.assertEqual(data['providers'], [])
        self.assertIn('cookies', data['methods'])
        self.assertIn('未配置 OAuth provider', data['reason'])
        self.assertNotIn('access_token', response.text)
        self.assertNotIn('client_secret', response.text)


if __name__ == '__main__':
    unittest.main()
