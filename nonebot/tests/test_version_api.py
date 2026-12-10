"""版本握手接口：认证、字段与 start_token 不泄漏。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d


class VersionApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        d.AUTH_FILE = Path(self.temp.name) / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def test_requires_login(self):
        self.assertEqual(self.client.get('/api/version').status_code, 401)

    def test_reports_panel_bot_and_git_without_secret(self):
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        health = {
            'state': 'ready',
            'connected': True,
            'pid': 42,
            'started_at': 100,
            'start_token': 'must-not-leak',
            'version': 'V0.1.0-RC1',
        }
        git = {
            'available': True,
            'branch': 'main',
            'head': 'abcdef',
            'short': 'abcdef',
            'dirty': False,
        }
        with patch.object(d.monitor, 'bot_health', AsyncMock(return_value=health)), \
                patch.object(d, 'updater', SimpleNamespace(status=Mock(return_value=git))):
            response = self.client.get('/api/version')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['panel']['version'], d.app_version.VERSION)
        self.assertEqual(data['bot']['pid'], 42)
        self.assertEqual(data['bot']['version'], 'V0.1.0-RC1')
        self.assertEqual(data['deployed']['version'], d.app_version.VERSION)
        self.assertEqual(data['git']['head'], 'abcdef')
        self.assertNotIn('start_token', data['bot'])
        self.assertNotIn('must-not-leak', response.text)

    def test_degrades_when_health_and_git_fail(self):
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        with patch.object(d.monitor, 'bot_health', AsyncMock(side_effect=RuntimeError('x'))), \
                patch.object(d, 'updater', SimpleNamespace(status=Mock(side_effect=RuntimeError('x')))):
            response = self.client.get('/api/version')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['bot']['state'], 'unknown')
        self.assertFalse(response.json()['git']['available'])


if __name__ == '__main__':
    unittest.main()
