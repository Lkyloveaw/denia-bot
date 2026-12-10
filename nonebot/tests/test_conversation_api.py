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


if __name__ == '__main__':
    unittest.main()
