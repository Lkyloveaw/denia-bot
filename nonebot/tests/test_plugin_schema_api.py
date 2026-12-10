"""插件参数 schema 接口的认证、CSRF、版本校验与保存。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d
import plugin_schema


class PluginSchemaApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = root / '.env'
        self.env.write_bytes(b'# keep\nQUOTE_FIX=1\nUNRELATED=abc\n')
        self.backups = root / 'backups'
        self.env_patch = patch.object(plugin_schema, 'ENV_PATH', self.env)
        self.backup_patch = patch.object(plugin_schema, 'BACKUP_DIR', self.backups)
        self.env_patch.start()
        self.backup_patch.start()
        d.AUTH_FILE = root / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        login = self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.headers = {'Origin': 'http://testserver', 'X-CSRF-Token': login.json()['csrf']}

    def tearDown(self):
        self.client.close()
        self.backup_patch.stop()
        self.env_patch.stop()
        self.temp.cleanup()

    def test_requires_login_and_csrf(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/plugins/schema').status_code, 401)
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.assertEqual(
            self.client.post('/api/plugins/batch', json={'updates': {}}).status_code,
            403,
        )

    def test_catalog_and_batch_update(self):
        catalog = self.client.get('/api/plugins/schema', headers=self.headers).json()
        self.assertTrue(catalog['available'])
        entries = {item['id']: item for item in catalog['plugins']}
        self.assertTrue(entries['quote_fix']['editable'])
        self.assertFalse(entries['weather']['editable'])
        version = catalog['version']

        response = self.client.post(
            '/api/plugins/batch',
            json={'version': version, 'updates': {'quote_fix': {'QUOTE_FIX': False}}},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['changed'], {'quote_fix': ['QUOTE_FIX']})
        self.assertTrue(data['restart_required'])
        self.assertIn(b'QUOTE_FIX=0\n', self.env.read_bytes())
        self.assertIn(b'UNRELATED=abc\n', self.env.read_bytes())
        self.assertEqual(len(list(self.backups.glob('env-*.bak'))), 1)

    def test_stale_version_and_unknown_field_are_rejected(self):
        catalog = self.client.get('/api/plugins/schema', headers=self.headers).json()
        stale = self.client.post(
            '/api/plugins/batch',
            json={'version': 'sha256:stale', 'updates': {'quote_fix': {'QUOTE_FIX': False}}},
            headers=self.headers,
        )
        self.assertEqual(stale.status_code, 409)
        unknown = self.client.post(
            '/api/plugins/batch',
            json={'version': catalog['version'], 'updates': {'quote_fix': {'NOPE': 1}}},
            headers=self.headers,
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertIn(b'QUOTE_FIX=1', self.env.read_bytes())


if __name__ == '__main__':
    unittest.main()
