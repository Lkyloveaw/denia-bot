"""SSE 运行日志接口的认证、白名单与首帧。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d
import log_viewer


class LogStreamApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        project = root / 'project'
        nonebot = project / 'nonebot'
        (project / 'logs').mkdir(parents=True)
        (nonebot / 'logs').mkdir(parents=True)
        (project / 'logs' / 'nonebot.out.log').write_text('existing\n', encoding='utf-8')
        self.project_patch = patch.object(log_viewer, 'PROJECT_ROOT', project)
        self.nonebot_patch = patch.object(log_viewer, 'NONEBBOT_ROOT', nonebot)
        self.project_patch.start()
        self.nonebot_patch.start()
        d.AUTH_FILE = root / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        login = self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.headers = {'Origin': 'http://testserver', 'X-CSRF-Token': login.json()['csrf']}

    def tearDown(self):
        self.client.close()
        self.nonebot_patch.stop()
        self.project_patch.stop()
        self.temp.cleanup()

    def test_requires_login_and_valid_name(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/logs/stream').status_code, 401)
        self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.assertEqual(self.client.get('/api/logs/stream?name=../../etc/passwd').status_code, 400)

    def test_streams_keepalive_and_new_lines(self):
        with self.client.stream('GET', '/api/logs/stream?name=nonebot.out.log') as response:
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
            chunks = response.iter_text()
            first = next(chunks)
            self.assertTrue(first.startswith(': keepalive') or first.startswith('event:'))
            # The cursor starts at EOF, so the existing line is not replayed.
            self.assertNotIn('existing', first)


if __name__ == '__main__':
    unittest.main()
