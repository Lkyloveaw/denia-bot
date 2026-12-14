"""Dashboard API tests for Bilibili credential import and QR login."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

import dashboard as d
import parser_credentials
import parser_settings


class ParserCredentialApiTest(unittest.TestCase):
    def _login(self, tmp):
        d.AUTH_FILE = Path(tmp) / 'auth'
        d.set_password('a-strong-test-password')
        client = TestClient(d.app)
        login = client.post('/api/login', json={'password': 'a-strong-test-password'})
        headers = {
            'Origin': 'http://testserver',
            'X-CSRF-Token': login.json()['csrf'],
        }
        return client, headers

    def test_cookie_import_requires_auth_csrf_and_valid_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(parser_credentials, 'write_bilibili_credential') as write:
                payload = {'cookies': 'SESSDATA=sess; bili_jct=jct; DedeUserID=123'}
                self.assertEqual(
                    TestClient(d.app)
                    .post('/api/parser/bilibili/cookies', json=payload)
                    .status_code,
                    401,
                )
                client, headers = self._login(tmp)
                self.assertEqual(
                    client.post(
                        '/api/parser/bilibili/cookies',
                        json={'cookies': 'SESSDATA=sess'},
                        headers=headers,
                    ).status_code,
                    400,
                )
                self.assertFalse(config.exists())
                self.assertFalse(
                    client.get('/api/parser').json()['secrets']['bilibili.cookies']
                )
                response = client.post(
                    '/api/parser/bilibili/cookies', json=payload, headers=headers
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.json()['secrets']['bilibili.cookies'])
                write.assert_called_once()
                entries = {
                    item['__template_key']: item
                    for item in parser_settings.load()['parsers_template']
                }
                self.assertIn('SESSDATA=sess', entries['bilibili']['cookies'])
                self.assertTrue(
                    client.get('/api/parser').json()['secrets']['bilibili.cookies']
                )

    def test_generic_cookie_import_requires_auth_csrf_and_filters_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            far = int(time.time()) + 86400
            raw = (
                '# Netscape HTTP Cookie File\n'
                f'#HttpOnly_.xiaohongshu.com\tTRUE\t/\tTRUE\t{far}\tweb_session\tsecret-xhs\n'
                '.xiaohongshu.com\tTRUE\t/\tFALSE\t0\ta1\tabc\n'
            )
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'):
                payload = {'platform': 'xhs', 'cookies': raw}
                self.assertEqual(
                    TestClient(d.app).post('/api/parser/cookies', json=payload).status_code,
                    401,
                )
                client, headers = self._login(tmp)
                self.assertEqual(
                    client.post('/api/parser/cookies', json=payload).status_code, 403
                )
                self.assertEqual(
                    client.post(
                        '/api/parser/cookies',
                        json={'platform': 'unknown', 'cookies': raw},
                        headers=headers,
                    ).status_code,
                    400,
                )
                mismatch = client.post(
                    '/api/parser/cookies',
                    json={
                        'platform': 'xhs',
                        'cookies': '# Netscape HTTP Cookie File\n'
                        '.example.com\tTRUE\t/\tFALSE\t0\tweb_session\tnope\n',
                    },
                    headers=headers,
                )
                self.assertEqual(mismatch.status_code, 400)
                self.assertIn('域名', mismatch.json()['detail'])
                expired = client.post(
                    '/api/parser/cookies',
                    json={
                        'platform': 'xhs',
                        'cookies': '# Netscape HTTP Cookie File\n'
                        '.xiaohongshu.com\tTRUE\t/\tFALSE\t1\tweb_session\told\n',
                    },
                    headers=headers,
                )
                self.assertEqual(expired.status_code, 400)
                self.assertIn('过期', expired.json()['detail'])
                self.assertFalse(config.exists())

                response = client.post('/api/parser/cookies', json=payload, headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(data['count'], 2)
                self.assertEqual(data['platform'], 'xhs')
                self.assertTrue(data['secrets']['xhs.cookies'])
                self.assertTrue(data['file_written'])
                self.assertNotIn('secret-xhs', response.text)
                self.assertNotIn('abc', response.text)
                target = Path(tmp) / 'cookies' / 'xhs_cookies.txt'
                self.assertTrue(target.exists())
                content = target.read_text(encoding='utf-8')
                self.assertIn('#HttpOnly_.xiaohongshu.com', content)
                self.assertIn('\tweb_session\tsecret-xhs', content)
                self.assertEqual(
                    client.get('/api/parser').json()['secrets']['xhs.cookies'], True
                )

    def test_generic_cookie_header_import_saves_and_preserves_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            raw = 'web_session=raw-session; a1=raw-a1; webId=raw-web-id'
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'):
                client, headers = self._login(tmp)
                response = client.post(
                    '/api/parser/cookies',
                    json={'platform': 'xhs', 'cookies': raw},
                    headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(data['platform'], 'xhs')
                self.assertEqual(data['count'], 3)
                self.assertTrue(data['secrets']['xhs.cookies'])
                self.assertTrue(data['file_written'])
                self.assertNotIn('raw-session', response.text)
                self.assertNotIn('raw-a1', response.text)
                self.assertNotIn('raw-web-id', response.text)
                entries = {
                    item['__template_key']: item
                    for item in parser_settings.load()['parsers_template']
                }
                self.assertIn('web_session=raw-session', entries['xhs']['cookies'])
                target = Path(tmp) / 'cookies' / 'xhs_cookies.txt'
                self.assertTrue(target.exists())
                content = target.read_text(encoding='utf-8')
                self.assertIn('\tweb_session\traw-session', content)

                before = entries['xhs']['cookies']
                cases = [
                    ('', '请粘贴 Cookie 或导入 cookies.txt'),
                    ('not-a-cookie', 'Cookie 片段缺少 ='),
                    ('web_session=' + 'x' * (32 * 1024 + 1), '32 KiB'),
                ]
                for raw_bad, expected in cases:
                    with self.subTest(expected):
                        bad = client.post(
                            '/api/parser/cookies',
                            json={'platform': 'xhs', 'cookies': raw_bad},
                            headers=headers,
                        )
                        self.assertEqual(bad.status_code, 400, bad.text)
                        self.assertIn(expected, bad.json()['detail'])
                        current = {
                            item['__template_key']: item
                            for item in parser_settings.load()['parsers_template']
                        }['xhs']['cookies']
                        self.assertEqual(before, current)
                self.assertTrue(
                    client.get('/api/parser').json()['secrets']['xhs.cookies']
                )

    def test_bilibili_netscape_import_writes_cookie_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            raw = (
                '# Netscape HTTP Cookie File\n'
                '#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t0\tSESSDATA\tsess\n'
                '.bilibili.com\tTRUE\t/\tFALSE\t0\tbili_jct\tjct\n'
            )
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(parser_credentials, 'write_bilibili_credential') as write:
                client, headers = self._login(tmp)
                response = client.post(
                    '/api/parser/bilibili/cookies',
                    json={'cookies': raw},
                    headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(data['platform'], 'bilibili')
                self.assertEqual(data['count'], 2)
                self.assertIsNone(data['earliest_expiry'])
                self.assertEqual(data['message'], 'B 站 Cookie 已导入（2 条）')
                self.assertTrue(data['cookie_file_written'])
                self.assertTrue(data['credential_written'])
                self.assertNotIn('sess', response.text)
                self.assertNotIn('jct', response.text)
                target = Path(tmp) / 'cookies' / 'bilibili_cookies.txt'
                self.assertTrue(target.exists())
                content = target.read_text(encoding='utf-8')
                self.assertIn('#HttpOnly_.bilibili.com', content)
                self.assertIn('\tSESSDATA\tsess', content)
                write.assert_called_once()

    def test_bilibili_netscape_import_reports_earliest_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            far = int(time.time()) + 86400
            later = far + 86400
            raw = (
                '# Netscape HTTP Cookie File\n'
                f'#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t{far}\tSESSDATA\tsess\n'
                f'.bilibili.com\tTRUE\t/\tFALSE\t{later}\tbili_jct\tjct\n'
                '.bilibili.com\tTRUE\t/\tFALSE\t0\tDedeUserID\t123456\n'
            )
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(parser_credentials, 'write_bilibili_credential'):
                client, headers = self._login(tmp)
                response = client.post(
                    '/api/parser/bilibili/cookies',
                    json={'cookies': raw},
                    headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(data['platform'], 'bilibili')
                self.assertEqual(data['count'], 3)
                self.assertEqual(data['earliest_expiry'], far)
                expected = time.strftime('%Y-%m-%d', time.localtime(far))
                self.assertEqual(
                    data['message'],
                    f'B 站 Cookie 已导入（3 条，最早到期 {expected}）',
                )
                self.assertNotIn('sess', data['message'])
                self.assertNotIn('jct', data['message'])

    def test_bilibili_invalid_import_preserves_old_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(parser_credentials, 'write_bilibili_credential') as write:
                client, headers = self._login(tmp)
                ok = client.post(
                    '/api/parser/bilibili/cookies',
                    json={'cookies': 'SESSDATA=old; bili_jct=old-jct'},
                    headers=headers,
                )
                self.assertEqual(ok.status_code, 200, ok.text)
                before = {
                    item['__template_key']: item
                    for item in parser_settings.load()['parsers_template']
                }['bilibili']['cookies']
                bad = client.post(
                    '/api/parser/bilibili/cookies',
                    json={'cookies': 'SESSDATA=new'},
                    headers=headers,
                )
                self.assertEqual(bad.status_code, 400, bad.text)
                after = {
                    item['__template_key']: item
                    for item in parser_settings.load()['parsers_template']
                }['bilibili']['cookies']
                self.assertEqual(before, after)
                self.assertIn('SESSDATA=old', after)
                self.assertTrue(
                    client.get('/api/parser').json()['secrets']['bilibili.cookies']
                )

                cases = [
                    ('{', 'JSON 格式无效'),
                    ('{"SESSDATA":"new-sess"}', 'bili_jct'),
                    ('{"bili_jct":"new-jct"}', 'SESSDATA'),
                    (
                        '{"SESSDATA":"'
                        + 'x' * (32 * 1024 + 1)
                        + '","bili_jct":"new-jct"}',
                        '32 KiB',
                    ),
                ]
                for raw, expected in cases:
                    with self.subTest(expected):
                        response = client.post(
                            '/api/parser/bilibili/cookies',
                            json={'cookies': raw},
                            headers=headers,
                        )
                        self.assertEqual(response.status_code, 400, response.text)
                        self.assertIn(expected, response.json()['detail'])
                        current = {
                            item['__template_key']: item
                            for item in parser_settings.load()['parsers_template']
                        }['bilibili']['cookies']
                        self.assertEqual(before, current)
                self.assertEqual(write.call_count, 1)
                self.assertTrue(
                    client.get('/api/parser').json()['secrets']['bilibili.cookies']
                )

    def test_bilibili_json_object_and_array_import_reach_save_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            with patch.object(parser_settings, 'PATH', config), \
                 patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(parser_credentials, 'write_bilibili_credential') as write:
                client, headers = self._login(tmp)
                object_response = client.post(
                    '/api/parser/bilibili/cookies',
                    json={
                        'cookies': '{"SESSDATA":"json-sess","bili_jct":"json-jct",'
                        '"DedeUserID":"654321"}'
                    },
                    headers=headers,
                )
                self.assertEqual(object_response.status_code, 200, object_response.text)
                self.assertEqual(object_response.json()['count'], 3)
                self.assertNotIn('json-sess', object_response.text)
                object_cookies = write.call_args.args[0]
                self.assertEqual(object_cookies['SESSDATA'], 'json-sess')
                self.assertEqual(object_cookies['bili_jct'], 'json-jct')
                self.assertEqual(object_cookies['DedeUserID'], '654321')

                array_response = client.post(
                    '/api/parser/bilibili/cookies',
                    json={
                        'cookies': '[{"name":"SESSDATA","value":"array-sess"},'
                        '{"name":"bili_jct","value":"array-jct"},'
                        '{"name":"DedeUserID","value":"123456"}]'
                    },
                    headers=headers,
                )
                self.assertEqual(array_response.status_code, 200, array_response.text)
                self.assertEqual(array_response.json()['count'], 3)
                self.assertNotIn('array-sess', array_response.text)
                array_cookies = write.call_args.args[0]
                self.assertEqual(array_cookies['SESSDATA'], 'array-sess')
                self.assertEqual(array_cookies['bili_jct'], 'array-jct')
                self.assertEqual(write.call_count, 2)
                entries = {
                    item['__template_key']: item
                    for item in parser_settings.load()['parsers_template']
                }
                self.assertIn('SESSDATA=array-sess', entries['bilibili']['cookies'])
                self.assertTrue(
                    client.get('/api/parser').json()['secrets']['bilibili.cookies']
                )

    def test_qr_endpoints_are_authenticated_and_csrf_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(d, 'session_store_path', lambda: Path(tmp) / 'sessions.json'), \
                 patch.object(
                     parser_credentials,
                     'create_bilibili_qr',
                     AsyncMock(return_value=b'\x89PNG\r\n'),
                 ), \
                 patch.object(
                     parser_credentials,
                     'poll_bilibili_qr',
                     AsyncMock(return_value={'status': 'waiting', 'message': '等待扫码'}),
                 ):
                self.assertEqual(
                    TestClient(d.app).post('/api/parser/bilibili/qr').status_code,
                    401,
                )
                client, headers = self._login(tmp)
                self.assertEqual(
                    client.post('/api/parser/bilibili/qr').status_code, 403
                )
                qr = client.post('/api/parser/bilibili/qr', headers=headers)
                self.assertEqual(qr.status_code, 200)
                self.assertEqual(qr.headers['content-type'], 'image/png')
                self.assertEqual(qr.content, b'\x89PNG\r\n')
                self.assertEqual(
                    client.post('/api/parser/bilibili/qr/status').status_code, 403
                )
                status = client.post('/api/parser/bilibili/qr/status', headers=headers)
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.json()['status'], 'waiting')


if __name__ == '__main__':
    unittest.main()
