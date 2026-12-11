"""Platform detection API tests for the parser auth panel.

The tests build a small local FastAPI app and register only the new panel, so
they exercise the real route wiring without importing the dashboard module.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import parser_auth_panel

HEADER = '# Netscape HTTP Cookie File\n'
CSRF_HEADERS = {'Origin': 'http://testserver', 'X-CSRF-Token': 'csrf'}


def _row(domain: str, name: str, value: str, expires: int = 0, http_only: bool = False) -> str:
    prefix = '#HttpOnly_' if http_only else ''
    return f'{prefix}{domain}\tTRUE\t/\tTRUE\t{expires}\t{name}\t{value}'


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


class ParserDetectApiTest(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def _login(self):
        self.client.cookies.set('admin_session', 'session')
        self.client.headers.update(CSRF_HEADERS)

    def test_requires_login_and_csrf(self):
        response = self.client.post(
            '/api/parser/detect', content=_row('.bilibili.com', 'SESSDATA', 'x')
        )
        self.assertEqual(response.status_code, 401)

        client = make_client()
        client.cookies.set('admin_session', 'session')
        response = client.post(
            '/api/parser/detect', content=_row('.bilibili.com', 'SESSDATA', 'x')
        )
        self.assertEqual(response.status_code, 403)

    def test_detects_bilibili_and_filters_unrelated_domains(self):
        self._login()
        far = int(time.time()) + 86400
        raw = (
            HEADER
            + _row('.bilibili.com', 'SESSDATA', 'secret-bili', far, http_only=True)
            + '\n'
            + _row('.bilibili.tv', 'bili_jct', 'secret-jct', far)
            + '\n'
            + _row('.example.com', 'tracker', 'secret-tracker', 0)
            + '\n'
        )
        response = self.client.post(
            '/api/parser/detect',
            content=raw,
            headers={'Content-Type': 'text/plain'},
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'detected')
        self.assertEqual(data['platform'], 'bilibili')
        self.assertEqual(data['label'], 'B 站')
        self.assertEqual(data['total_rows'], 3)
        self.assertEqual(data['matched_rows'], 2)
        self.assertEqual(
            data['matched_domains'], ['.bilibili.com', '.bilibili.tv']
        )
        self.assertEqual(data['expired_rows'], 0)
        self.assertNotIn('example.com', data['matched_domains'])
        self.assertEqual(data['alternatives'], [])
        self.assertNotIn('secret-bili', response.text)
        self.assertNotIn('secret-jct', response.text)
        self.assertNotIn('tracker', response.text)

    def test_single_row_export_without_header_is_detected(self):
        self._login()
        raw = _row('.xiaohongshu.com', 'web_session', 'secret-xhs')
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'detected')
        self.assertEqual(data['platform'], 'xhs')
        self.assertEqual(data['matched_domains'], ['.xiaohongshu.com'])
        self.assertNotIn('secret-xhs', response.text)

    def test_google_and_weibo_domain_evidence(self):
        self._login()
        cases = {
            '.google.com': 'youtube',
            '.youtube.com': 'youtube',
            '.weibo.cn': 'weibo',
            'music.163.com': 'ncm',
            '.bilibili.com': 'bilibili',
        }
        for domain, platform in cases.items():
            with self.subTest(domain=domain):
                response = self.client.post(
                    '/api/parser/detect', content=_row(domain, 'sid', 'value')
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['platform'], platform)

    def test_json_body_is_accepted(self):
        self._login()
        raw = HEADER + _row('.bilibili.com', 'SESSDATA', 'secret') + '\n'
        response = self.client.post(
            '/api/parser/detect', json={'cookies': raw}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['platform'], 'bilibili')
        self.assertNotIn('SESSDATA', response.text)

    def test_ambiguous_domains_require_an_explicit_choice(self):
        self._login()
        raw = (
            HEADER
            + _row('.xiaohongshu.com', 'web_session', 'secret-xhs')
            + '\n'
            + _row('.bilibili.com', 'SESSDATA', 'secret-bili')
            + '\n'
        )
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'ambiguous')
        self.assertIsNone(data['platform'])
        self.assertEqual(data['matched_rows'], 0)
        self.assertIn('手动选择', data['message'])
        self.assertEqual(
            {item['platform'] for item in data['alternatives']},
            {'bilibili', 'xhs'},
        )
        self.assertNotIn('secret-xhs', response.text)

    def test_stronger_domain_evidence_wins_and_keeps_alternatives(self):
        self._login()
        raw = (
            HEADER
            + _row('.bilibili.com', 'SESSDATA', 'a')
            + '\n'
            + _row('.bilibili.tv', 'bili_jct', 'b')
            + '\n'
            + _row('.xiaohongshu.com', 'web_session', 'c')
            + '\n'
        )
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'detected')
        self.assertEqual(data['platform'], 'bilibili')
        self.assertEqual(data['alternatives'][0]['platform'], 'xhs')
        self.assertEqual(data['alternatives'][0]['matched_rows'], 1)

    def test_unknown_domain_is_not_guessed(self):
        self._login()
        raw = HEADER + _row('.example.com', 'tracker', 'secret') + '\n'
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'unknown')
        self.assertIsNone(data['platform'])
        self.assertEqual(data['alternatives'], [])
        self.assertIn('手动选择', data['message'])
        self.assertNotIn('secret', response.text)

    def test_expired_cookies_are_reported(self):
        self._login()
        raw = HEADER + _row('.bilibili.com', 'SESSDATA', 'old', int(time.time()) - 10)
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'detected')
        self.assertEqual(data['expired_rows'], 1)
        self.assertIn('过期', data['message'])

    def test_malformed_and_empty_files_are_rejected(self):
        self._login()
        for raw in ('', 'SESSDATA=value; bili_jct=value', HEADER + '\n\n'):
            with self.subTest(raw=raw[:20]):
                response = self.client.post('/api/parser/detect', content=raw)
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn('cookies.txt', response.json()['detail'])
                if raw.strip():
                    self.assertNotIn(raw.strip()[:12], response.text)

    def test_oversize_body_is_rejected_before_parsing(self):
        self._login()
        raw = HEADER + ('# padding\n' * 5000)
        self.assertGreater(len(raw.encode('utf-8')), parser_auth_panel.MAX_DETECT_BYTES)
        response = self.client.post('/api/parser/detect', content=raw)
        self.assertEqual(response.status_code, 413, response.text)
        self.assertIn('32 KiB', response.json()['detail'])

    def test_oversize_json_body_is_rejected(self):
        self._login()
        response = self.client.post(
            '/api/parser/detect',
            json={'cookies': HEADER + ('# padding\n' * 5000)},
        )
        self.assertEqual(response.status_code, 413, response.text)


if __name__ == '__main__':
    unittest.main()
