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
PLATFORM_URL = 'http://platform.internal:7890'
GENERAL_URL = 'https://general.internal:8443'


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

    def _entries(self) -> dict:
        return {
            item['__template_key']: item
            for item in parser_settings.load()['parsers_template']
        }

    def _mutate_raw(self, platform_proxy=None, general_proxy=None):
        raw = json.loads(self.config.read_text(encoding='utf-8'))
        entries = {item['__template_key']: item for item in raw['parsers_template']}
        if general_proxy is not None:
            raw['proxy'] = general_proxy
        if platform_proxy is not None:
            entries['bilibili']['proxy'] = platform_proxy
        self.config.write_text(json.dumps(raw), encoding='utf-8')

    def test_proxy_rules_and_platforms_are_supported(self):
        self.assertEqual(make_client().get('/api/parser/proxy').status_code, 401)
        model = self._get_model()
        self.assertEqual(
            [rule['source'] for rule in model['rules']],
            ['platform_proxy', 'general_proxy', 'direct'],
        )
        self.assertEqual(
            [rule['priority'] for rule in model['rules']],
            [1, 2, 3],
        )
        self.assertTrue(all(rule['supported'] for rule in model['rules']))
        self.assertEqual(
            model['effective_priority'],
            ['platform_proxy', 'general_proxy', 'direct'],
        )
        self.assertTrue(model['supported']['platform_proxy'])
        self.assertTrue(model['supported']['general_proxy'])
        self.assertTrue(model['platform_proxy']['supported'])
        self.assertNotIn('不支持平台独立代理', json.dumps(model, ensure_ascii=False))
        self.assertFalse(model['general']['configured'])
        self.assertIsNone(model['general']['valid'])
        self.assertEqual(model['general']['masked'], '')

        bilibili = model['platforms']['bilibili']
        self.assertFalse(bilibili['use_proxy'])
        self.assertFalse(bilibili['proxy_configured'])
        self.assertIsNone(bilibili['proxy_valid'])
        self.assertEqual(bilibili['proxy_masked'], '')
        self.assertEqual(bilibili['effective'], 'direct')
        self.assertEqual(bilibili['effective_priority'], 3)
        self.assertEqual(bilibili['source'], 'direct')
        self.assertIn('直连', bilibili['reason'])

    def test_proxy_post_requires_auth_csrf_and_origin(self):
        version = self._get_model()['version']
        payload = {'version': version, 'proxy': GENERAL_URL}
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
        self.assertEqual(
            self.client.post(
                '/api/parser/proxy',
                json=payload,
                headers={'Origin': 'http://evil.example', 'X-CSRF-Token': 'csrf'},
            ).status_code,
            403,
        )
        self.assertEqual(self._post(payload).status_code, 200)

    def test_proxy_url_validation(self):
        version = self._get_model()['version']
        bad_urls = (
            'not a url',
            'ftp://127.0.0.1:21',
            'http://',
            'http://127.0.0.1:0',
            'http://127.0.0.1:99999',
            'http://127.0.0.1:7890/path',
            'http://127.0.0.1:7890?x=1',
            'http://127.0.0.1:7890#frag',
            r'http://127.0.0.1:7890\evil',
            'http://127.0.0.1:78 90',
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
                model = response.json()['proxy']
                self.assertTrue(model['general']['configured'])
                self.assertTrue(model['general']['valid'])
                self.assertNotIn(url, response.text)
                self.assertIn('://***', model['general']['masked'])

        data = self._get_model()
        with patch('media_parser.core.proxy.find_spec', return_value=None):
            response = self._post(
                {'version': data['version'], 'proxy': 'socks5://127.0.0.1:1080'}
            )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn('SOCKS', response.json()['detail'])

        data = self._get_model()
        with patch('media_parser.core.proxy.find_spec', return_value=object()):
            response = self._post(
                {'version': data['version'], 'proxy': 'socks5://127.0.0.1:1080'}
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()['proxy']['general']['masked'], 'socks5://***'
        )
        self.assertNotIn('127.0.0.1:1080', response.text)

    def test_platform_proxy_save_persist_and_mask(self):
        version = self._get_model()['version']
        response = self._post(
            {
                'version': version,
                'use_proxy': {'bilibili': True},
                'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['proxy']['platforms']['bilibili']
        self.assertTrue(bilibili['use_proxy'])
        self.assertTrue(bilibili['proxy_configured'])
        self.assertTrue(bilibili['proxy_valid'])
        self.assertEqual(bilibili['proxy_masked'], 'http://***')
        self.assertEqual(bilibili['effective'], 'proxy')
        self.assertEqual(bilibili['effective_priority'], 1)
        self.assertEqual(bilibili['source'], 'platform_proxy')
        self.assertNotIn('platform.internal', response.text)

        model = self._get_model()
        self.assertEqual(model['platforms']['bilibili']['effective'], 'proxy')
        self.assertEqual(model['platforms']['bilibili']['effective_priority'], 1)
        self.assertNotIn('platform.internal', json.dumps(model, ensure_ascii=False))

        entries = self._entries()
        self.assertEqual(entries['bilibili']['proxy'], PLATFORM_URL)
        self.assertTrue(entries['bilibili']['use_proxy'])

        public = parser_settings.public()
        self.assertEqual(public['platforms']['bilibili']['proxy'], '')
        self.assertTrue(public['secrets']['bilibili.proxy'])
        self.assertNotIn(PLATFORM_URL, json.dumps(public, ensure_ascii=False))

    def test_general_and_platform_proxy_priorities_and_clear(self):
        version = self._get_model()['version']
        response = self._post(
            {
                'version': version,
                'proxy': GENERAL_URL,
                'use_proxy': {'bilibili': True},
                'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()['proxy']
        self.assertEqual(model['platforms']['bilibili']['effective_priority'], 1)
        self.assertEqual(model['platforms']['bilibili']['source'], 'platform_proxy')
        self.assertEqual(model['general']['masked'], 'https://***')

        response = self._post(
            {
                'version': model['version'],
                'platform_proxy': {'bilibili': {'clear': True}},
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()['proxy']
        bilibili = model['platforms']['bilibili']
        self.assertFalse(bilibili['proxy_configured'])
        self.assertEqual(bilibili['effective'], 'proxy')
        self.assertEqual(bilibili['effective_priority'], 2)
        self.assertEqual(bilibili['source'], 'general_proxy')
        self.assertNotIn('platform.internal', response.text)
        self.assertEqual(self._entries()['bilibili']['proxy'], '')

        response = self._post(
            {'version': model['version'], 'clear_proxy': True}
        )
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['proxy']['platforms']['bilibili']
        self.assertEqual(bilibili['effective'], 'direct')
        self.assertEqual(bilibili['effective_priority'], 3)
        self.assertEqual(bilibili['source'], 'direct')
        self.assertFalse(response.json()['proxy']['general']['configured'])

    def test_clear_general_keeps_platform_proxy(self):
        version = self._get_model()['version']
        self.assertEqual(
            self._post(
                {
                    'version': version,
                    'proxy': GENERAL_URL,
                    'use_proxy': {'bilibili': True},
                    'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
                }
            ).status_code,
            200,
        )
        model = self._get_model()
        response = self._post(
            {'version': model['version'], 'clear_proxy': True}
        )
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['proxy']['platforms']['bilibili']
        self.assertEqual(bilibili['effective'], 'proxy')
        self.assertEqual(bilibili['effective_priority'], 1)
        self.assertEqual(bilibili['source'], 'platform_proxy')
        self.assertFalse(response.json()['proxy']['general']['configured'])

    def test_platform_proxy_without_use_proxy_stays_direct(self):
        version = self._get_model()['version']
        response = self._post(
            {
                'version': version,
                'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
            }
        )
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['proxy']['platforms']['bilibili']
        self.assertTrue(bilibili['proxy_configured'])
        self.assertFalse(bilibili['use_proxy'])
        self.assertEqual(bilibili['effective'], 'direct')
        self.assertEqual(bilibili['effective_priority'], 3)

    def test_use_proxy_without_any_proxy_is_direct_with_reason(self):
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
        self.assertIn('未配置代理', platform['reason'])

    def test_invalid_stored_proxies_fall_back_without_leaking(self):
        version = self._get_model()['version']
        self.assertEqual(
            self._post(
                {
                    'version': version,
                    'proxy': GENERAL_URL,
                    'use_proxy': {'bilibili': True},
                    'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
                }
            ).status_code,
            200,
        )

        self._mutate_raw(platform_proxy='ftp://secret-platform:1')
        response = self.client.get('/api/parser/proxy')
        self.assertEqual(response.status_code, 200, response.text)
        bilibili = response.json()['platforms']['bilibili']
        self.assertFalse(bilibili['proxy_valid'])
        self.assertEqual(bilibili['effective'], 'proxy')
        self.assertEqual(bilibili['effective_priority'], 2)
        self.assertEqual(bilibili['source'], 'general_proxy')
        self.assertIn('无效', bilibili['reason'])
        self.assertNotIn('secret-platform', response.text)

        self._mutate_raw(platform_proxy=PLATFORM_URL, general_proxy='ftp://secret-general:2')
        response = self.client.get('/api/parser/proxy')
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()
        self.assertFalse(model['general']['valid'])
        self.assertEqual(model['platforms']['bilibili']['effective_priority'], 1)
        self.assertEqual(model['platforms']['bilibili']['source'], 'platform_proxy')
        self.assertNotIn('secret-general', response.text)

        self._mutate_raw(platform_proxy='ftp://secret-platform:1', general_proxy='ftp://secret-general:2')
        response = self.client.get('/api/parser/proxy')
        self.assertEqual(response.status_code, 200, response.text)
        model = response.json()
        bilibili = model['platforms']['bilibili']
        self.assertTrue(bilibili['proxy_configured'])
        self.assertFalse(bilibili['proxy_valid'])
        self.assertEqual(bilibili['effective'], 'direct')
        self.assertEqual(bilibili['effective_priority'], 3)
        self.assertIn('均无效', bilibili['reason'])
        self.assertNotIn('secret-platform', response.text)
        self.assertNotIn('secret-general', response.text)

    def test_platform_proxy_rejects_malformed_and_unknown(self):
        version = self._get_model()['version']
        payloads = (
            {'platform_proxy': {'not-a-platform': {'proxy': PLATFORM_URL}}},
            {'platform_proxy': {'bilibili': 'http://127.0.0.1:1'}},
            {'platform_proxy': {'bilibili': {'proxy': 'ftp://127.0.0.1:1'}}},
            {'platform_proxy': {'bilibili': {'unknown': True}}},
            {'platform_proxy': {'bilibili': {'clear': 'yes'}}},
            {'platform_proxy': {'bilibili': {'proxy': 123}}},
            {'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL, 'clear': True}}},
            {'platform_proxy': {'bilibili': {}}},
            {'platform_proxy': []},
            {'use_proxy': {'not-a-platform': True}},
            {'use_proxy': {'bilibili': 'yes'}},
            {'unknown': True},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                response = self._post({'version': version, **payload})
                self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse(self.config.exists())

    def test_stale_version_conflicts(self):
        model = self._get_model()
        response = self._post({
            'version': model['version'],
            'proxy': GENERAL_URL,
        })
        self.assertEqual(response.status_code, 200, response.text)
        response = self._post({
            'version': model['version'],
            'clear_proxy': True,
        })
        self.assertEqual(response.status_code, 409, response.text)
        response = self._post({
            'version': model['version'],
            'platform_proxy': {'bilibili': {'proxy': PLATFORM_URL}},
        })
        self.assertEqual(response.status_code, 409, response.text)

    def test_no_modification_returns_400(self):
        version = self._get_model()['version']
        for payload in (
            {'version': version},
            {'version': version, 'platform_proxy': {}},
            {'version': version, 'proxy': GENERAL_URL, 'clear_proxy': True},
        ):
            with self.subTest(payload=payload):
                response = self._post(payload)
                self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse(self.config.exists())


class ParserOAuthStatusTest(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_oauth_unauthenticated_is_rejected(self):
        self.assertEqual(self.client.get('/api/parser/oauth').status_code, 401)

    def test_oauth_is_disabled_with_a_reason(self):
        self.client.cookies.set('admin_session', 'session')
        response = self.client.get('/api/parser/oauth')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertFalse(data['supported'])
        self.assertFalse(data['configured'])
        self.assertEqual(data['providers'], [])
        self.assertIn('cookies', data['methods'])
        self.assertIn('qrcode', data['methods'])
        self.assertIn('未配置 OAuth provider', data['reason'])
        self.assertNotIn('access_token', response.text)
        self.assertNotIn('client_secret', response.text)


if __name__ == '__main__':
    unittest.main()
