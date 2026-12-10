"""记忆设置/元数据接口的认证、CSRF 与校验。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d
import memory_logic as memory
import memory_settings


class MemoryApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db = root / 'memories.sqlite3'
        self.settings = root / 'memory_settings.json'
        self.db_patch = patch.object(memory, 'DEFAULT_PATH', self.db)
        self.settings_patch = patch.object(memory_settings, 'DEFAULT_PATH', self.settings)
        self.db_patch.start()
        self.settings_patch.start()
        memory.store(self.db, '1', ['用户喜欢咖啡'], 'private', 0)
        self.memory_id = memory.list_memories(self.db, '1')[0]['id']
        d.AUTH_FILE = root / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        login = self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.headers = {'Origin': 'http://testserver', 'X-CSRF-Token': login.json()['csrf']}

    def tearDown(self):
        self.client.close()
        self.settings_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def test_requires_login_and_csrf(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/memory/settings').status_code, 401)
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.assertEqual(
            self.client.post('/api/memory/settings', json={'settings': {}}).status_code, 403
        )

    def test_settings_roundtrip_and_validation(self):
        current = self.client.get('/api/memory/settings', headers=self.headers).json()
        self.assertEqual(current['settings']['group_limit'], 5)
        saved = self.client.post(
            '/api/memory/settings',
            json={'settings': {'enabled': True, 'group_limit': 7, 'private_limit': 40}},
            headers=self.headers,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()['settings']['group_limit'], 7)
        bad = self.client.post(
            '/api/memory/settings',
            json={'settings': {'group_limit': 0}},
            headers=self.headers,
        )
        self.assertEqual(bad.status_code, 400)

    def test_settings_merge_partial_and_reject_bad_json(self):
        response = self.client.post(
            '/api/memory/settings',
            json={'settings': {'group_limit': 9}},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        saved = response.json()['settings']
        self.assertEqual(saved['group_limit'], 9)
        self.assertEqual(saved['private_limit'], 30)
        self.assertTrue(saved['enabled'])
        bad = self.client.post(
            '/api/memory/settings',
            content=b'{',
            headers={**self.headers, 'Content-Type': 'application/json'},
        )
        self.assertEqual(bad.status_code, 400)

    def test_meta_rejects_bad_json(self):
        response = self.client.post(
            '/api/memory/meta',
            content=b'{',
            headers={**self.headers, 'Content-Type': 'application/json'},
        )
        self.assertEqual(response.status_code, 400)

    def test_meta_updates_and_rejects_invalid(self):
        response = self.client.post(
            '/api/memory/meta',
            json={'user': '1', 'id': self.memory_id, 'kind': 'impression',
                  'scope_id': 'private', 'confidence': 0.7},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        row = memory.list_memories(self.db, '1')[0]
        self.assertEqual(row['kind'], 'impression')
        self.assertEqual(row['confidence'], 0.7)
        bad = self.client.post(
            '/api/memory/meta',
            json={'user': '1', 'id': self.memory_id, 'kind': 'nope'},
            headers=self.headers,
        )
        self.assertEqual(bad.status_code, 400)


if __name__ == '__main__':
    unittest.main()
