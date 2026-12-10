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

    def test_update_text_and_metadata_atomically(self):
        memory.set_vector(self.db, '1', self.memory_id, '用户喜欢咖啡', [1, 0])
        memory.enqueue(self.db, '1', '一次对话', 'private', 'event-1', [])
        self.assertEqual(len(memory.pending_jobs(self.db)), 1)
        response = self.client.post(
            '/api/memory/update',
            json={'user': '1', 'id': self.memory_id, 'text': '用户喜欢喝咖啡',
                  'kind': 'impression', 'scope_id': 'private', 'confidence': 0.9},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        row = response.json()['memory']
        self.assertEqual(row['text'], '用户喜欢喝咖啡')
        self.assertEqual(row['kind'], 'impression')
        self.assertEqual(row['scope_id'], 'private')
        self.assertEqual(row['confidence'], 0.9)
        self.assertIn('created_at', row)
        listed = memory.list_memories(self.db, '1')[0]
        self.assertEqual((listed['text'], listed['kind']), ('用户喜欢喝咖啡', 'impression'))
        self.assertEqual(memory.revision(self.db, '1'), 1)
        self.assertIn(self.memory_id, [r['id'] for r in memory.missing_vectors(self.db, '1')])
        self.assertEqual(memory.pending_jobs(self.db), [])

    def test_update_metadata_only_keeps_revision_and_vector(self):
        memory.set_vector(self.db, '1', self.memory_id, '用户喜欢咖啡', [1, 0])
        with memory._connect(self.db) as con:
            con.execute("INSERT INTO memory_users(user_id,revision) VALUES('1',3)")
        before = memory.revision(self.db, '1')
        self.assertEqual(before, 3)
        response = self.client.post(
            '/api/memory/update',
            json={'user': '1', 'id': self.memory_id, 'kind': 'impression',
                  'confidence': 0.4},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        row = response.json()['memory']
        self.assertEqual(row['text'], '用户喜欢咖啡')
        self.assertEqual(row['kind'], 'impression')
        self.assertEqual(row['confidence'], 0.4)
        self.assertEqual(memory.revision(self.db, '1'), before)
        self.assertEqual(memory.missing_vectors(self.db, '1'), [])

    def test_update_duplicate_text_rolls_back_metadata(self):
        memory.store(self.db, '1', ['用户喜欢喝茶'], 'private', 0)
        response = self.client.post(
            '/api/memory/update',
            json={'user': '1', 'id': self.memory_id, 'text': '用户喜欢喝茶',
                  'kind': 'impression'},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 409)
        row = next(r for r in memory.list_memories(self.db, '1')
                   if r['id'] == self.memory_id)
        self.assertEqual(row['text'], '用户喜欢咖啡')
        self.assertEqual(row['kind'], 'fact')

    def test_update_rejects_missing_id_invalid_fields_and_bad_json(self):
        missing = self.client.post(
            '/api/memory/update',
            json={'user': '1', 'id': 99999, 'text': '用户喜欢跑步'},
            headers=self.headers,
        )
        self.assertEqual(missing.status_code, 404)
        invalid = (
            {'user': '1', 'id': self.memory_id, 'kind': 'nope'},
            {'user': '1', 'id': self.memory_id, 'text': '短'},
            {'user': '1', 'id': self.memory_id, 'confidence': 1.5},
            {'user': '1', 'id': self.memory_id, 'scope_id': 'bad scope'},
            {'user': '1', 'id': self.memory_id},
            {'user': '1', 'id': self.memory_id, 'unknown': 1},
            {'user': '1', 'id': '1', 'text': '用户喜欢跑步'},
            {'user': 'x', 'id': self.memory_id, 'text': '用户喜欢跑步'},
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                response = self.client.post(
                    '/api/memory/update', json=payload, headers=self.headers)
                self.assertEqual(response.status_code, 400)
        bad = self.client.post(
            '/api/memory/update',
            content=b'{',
            headers={**self.headers, 'Content-Type': 'application/json'},
        )
        self.assertEqual(bad.status_code, 400)

    def test_settings_load_logs_corruption_and_stays_quiet_when_missing(self):
        self.settings.unlink(missing_ok=True)
        with self.assertNoLogs('memory_settings', level='WARNING'):
            self.assertEqual(memory_settings.load(), memory_settings.defaults())
        self.settings.write_text('{', encoding='utf-8')
        with self.assertLogs('memory_settings', level='WARNING'):
            self.assertEqual(memory_settings.load(), memory_settings.defaults())
        self.settings.write_text('[]', encoding='utf-8')
        with self.assertLogs('memory_settings', level='WARNING'):
            self.assertEqual(memory_settings.load(), memory_settings.defaults())
        self.settings.write_text(
            '{"enabled": "yes", "group_limit": 0, "private_limit": 1.5}',
            encoding='utf-8')
        with self.assertLogs('memory_settings', level='WARNING'):
            loaded = memory_settings.load()
        self.assertEqual(loaded, memory_settings.defaults())


if __name__ == '__main__':
    unittest.main()
