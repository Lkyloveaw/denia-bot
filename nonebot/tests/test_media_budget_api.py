"""媒体预算接口的认证与状态。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d
import media_budget


class MediaBudgetApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.path = root / 'budget.json'
        self.patch = patch.object(media_budget, 'DEFAULT_PATH', self.path)
        self.patch.start()
        d.AUTH_FILE = root / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})

    def tearDown(self):
        self.client.close()
        self.patch.stop()
        self.temp.cleanup()

    def test_requires_login(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/media/budget').status_code, 401)

    def test_reports_current_usage(self):
        media_budget.consume(3, path=self.path)
        response = self.client.get('/api/media/budget')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['used'], 3)
        self.assertEqual(data['limit'], media_budget.DEFAULT_LIMIT)
        self.assertEqual(data['remaining'], media_budget.DEFAULT_LIMIT - 3)


if __name__ == '__main__':
    unittest.main()
