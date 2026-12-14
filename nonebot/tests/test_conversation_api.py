"""沟通日志接口的认证、筛选与降级。"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import conversation_log
import dashboard as d


class ConversationApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db = root / 'db.sqlite3'
        con = sqlite3.connect(self.db)
        con.execute(
            'CREATE TABLE muicebot_msg ('
            'id INTEGER PRIMARY KEY, time TEXT, userid TEXT, groupid TEXT, '
            'message TEXT, respond TEXT, history INTEGER, resources TEXT, '
            'usage INTEGER, profile TEXT)'
        )
        con.executemany(
            'INSERT INTO muicebot_msg '
            '(time,userid,groupid,message,respond,history,resources,usage,profile) '
            'VALUES (?,?,?,?,?,?,?,?,?)',
            [
                ('2026.12.10 10:00:00', '1', '-1', 'hello', 'hi', 1, '[]', 1, '_default'),
                ('2026.12.10 11:00:00', '2', '123', 'token=supersecret', 'ok', 1, '[]', 1, 'work'),
            ],
        )
        con.commit()
        con.close()
        self.path_patch = patch.object(conversation_log, 'DEFAULT_PATH', self.db)
        self.path_patch.start()
        d.AUTH_FILE = root / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        login = self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.headers = {'Origin': 'http://testserver', 'X-CSRF-Token': login.json()['csrf']}

    def tearDown(self):
        self.client.close()
        self.path_patch.stop()
        self.temp.cleanup()

    def test_requires_login(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/conversations').status_code, 401)

    def test_returns_filters_and_masks_credentials(self):
        response = self.client.get('/api/conversations?scope=group&profile=work', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['available'])
        self.assertEqual(len(data['items']), 1)
        self.assertEqual(data['items'][0]['scope'], 'group')
        self.assertNotIn('supersecret', data['items'][0]['message'])
        self.assertIn('token=***', data['items'][0]['message'])

        private = self.client.get('/api/conversations?scope=private', headers=self.headers).json()
        self.assertEqual([item['groupid'] for item in private['items']], ['-1'])

    def test_invalid_scope_returns_400(self):
        self.assertEqual(
            self.client.get('/api/conversations?scope=server', headers=self.headers).status_code,
            400,
        )

    def test_missing_database_degrades(self):
        self.db.unlink()
        response = self.client.get('/api/conversations', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['available'], False)
        self.assertEqual(response.json()['reason'], 'db_unavailable')

    def test_time_range_filters_and_bad_input(self):
        filtered = self.client.get(
            '/api/conversations?since=2026-12-10T10:30:00',
            headers=self.headers,
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual([item['id'] for item in filtered.json()['items']], [2])

        bad = self.client.get('/api/conversations?since=not-a-time', headers=self.headers)
        self.assertEqual(bad.status_code, 400)
        self.assertIn('时间格式无效', bad.json()['detail'])

        reversed_range = self.client.get(
            '/api/conversations?since=2026-12-10T11:00:00&until=2026-12-10T10:00:00',
            headers=self.headers,
        )
        self.assertEqual(reversed_range.status_code, 400)
        self.assertIn('起始时间不能晚于结束时间', reversed_range.json()['detail'])

    def test_account_filter_reports_unavailable_without_guessing(self):
        response = self.client.get('/api/conversations?account=123', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['available'])
        self.assertFalse(data['account_filter']['available'])
        self.assertEqual(
            data['account_filter']['reason'],
            conversation_log.ACCOUNT_UNAVAILABLE_REASON,
        )
        self.assertEqual(len(data['items']), 2)

    def test_combined_account_time_profile_scope_keyword_and_attribution(self):
        response = self.client.get(
            '/api/conversations'
            '?account=999'
            '&since=2026-12-10T10:30:00'
            '&until=2026-12-10T11:30:00'
            '&profile=work'
            '&scope=group'
            '&keyword=token',
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['available'])
        self.assertEqual([item['id'] for item in data['items']], [2])
        self.assertFalse(data['account_filter']['available'])
        self.assertEqual(
            data['account_filter']['reason'],
            conversation_log.ACCOUNT_UNAVAILABLE_REASON,
        )
        self.assertFalse(data['attribution']['available'])
        self.assertEqual(
            data['attribution']['reason'],
            conversation_log.ATTRIBUTION_REASON,
        )
        self.assertIn('不推断', data['attribution']['message'])
        self.assertEqual(
            set(data['items'][0]),
            {'id', 'time', 'userid', 'groupid', 'message', 'respond', 'profile', 'scope'},
        )
        self.assertNotIn('supersecret', data['items'][0]['message'])


if __name__ == '__main__':
    unittest.main()
