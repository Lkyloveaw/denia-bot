"""管理面板天气 / 推送写入接口用例。

天气与定时推送是订阅管理 v2 页的直接写入面；Epic、B站与灾害预警另有
各自的接口用例。这里验证登录与 CSRF、主机校验、密钥留空保持、推送字段
校验和删除，并确认 ``/api/state`` 不返回明文密钥。
"""

import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

import dashboard as d
import epic_free_config as epic
import weather_service as weather

PASSWORD = 'a-strong-test-password'


class SubscriptionManageApiTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.db = root / 'weather.sqlite3'
        self.read_config = weather.config
        self.patches = [
            patch.object(d, 'AUTH_FILE', root / 'auth'),
            patch.object(weather, 'PATH', self.db),
            patch.object(weather, 'save_config', partial(weather.save_config, path=self.db)),
            patch.object(weather, 'config', partial(weather.config, path=self.db)),
            patch.object(weather, 'list_pushes', partial(weather.list_pushes, path=self.db)),
            patch.object(weather, 'delete_push', partial(weather.delete_push, path=self.db)),
            patch.object(epic, 'PATH', root / 'epic_free.json'),
            patch.object(epic, 'TRIGGER_PATH', root / 'epic_free_trigger.json'),
        ]
        for item in self.patches:
            item.start()
        d.set_password(PASSWORD)
        self.client = TestClient(d.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for item in reversed(self.patches):
            item.stop()
        self.folder.cleanup()

    def login(self):
        response = self.client.post('/api/login', json={'password': PASSWORD})
        self.assertEqual(response.status_code, 200)
        return {
            'Origin': 'http://testserver',
            'X-CSRF-Token': response.json()['csrf'],
        }

    def test_weather_and_push_writes_require_login_and_csrf(self):
        self.assertEqual(self.client.get('/api/state').status_code, 401)
        self.assertEqual(
            self.client.post(
                '/api/weather',
                json={'host': 'devapi.qweatherapi.com', 'key': 'secret'},
            ).status_code,
            401,
        )
        headers = self.login()
        self.assertEqual(
            self.client.post(
                '/api/weather',
                json={'host': 'devapi.qweatherapi.com', 'key': 'secret'},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                '/api/push',
                json={'kind': 'group', 'target': '12345', 'city': '上海', 'clock': '08:00'},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post('/api/push', json={'action': 'delete', 'id': 1}).status_code,
            403,
        )

    def test_weather_saves_normalized_host_and_keeps_blank_key(self):
        headers = self.login()
        invalid = self.client.post(
            '/api/weather',
            json={'host': 'example.com', 'key': 'secret'},
            headers=headers,
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.read_config(self.db), {})

        saved = self.client.post(
            '/api/weather',
            json={'host': 'HTTPS://DevApi.qweatherapi.com/', 'key': 'secret'},
            headers=headers,
        )
        self.assertEqual(saved.status_code, 200)
        config = self.read_config(self.db)
        self.assertEqual(config['host'], 'devapi.qweatherapi.com')
        self.assertEqual(config['key'], 'secret')
        state = self.client.get('/api/state').json()
        self.assertEqual(
            state['weather'], {'host': 'devapi.qweatherapi.com', 'configured': True}
        )
        self.assertNotIn('key', state['weather'])
        self.assertNotIn('secret', str(state['pushes']))

        kept = self.client.post(
            '/api/weather',
            json={'host': 'devapi.qweatherapi.com', 'key': ''},
            headers=headers,
        )
        self.assertEqual(kept.status_code, 200)
        self.assertEqual(self.read_config(self.db)['key'], 'secret')
        self.assertTrue(self.client.get('/api/state').json()['weather']['configured'])

    def test_push_validation_add_and_delete(self):
        headers = self.login()
        invalid_payloads = [
            {'kind': 'group', 'target': '12345', 'city': '', 'clock': '08:00'},
            {'kind': 'group', 'target': '12345', 'city': '上海', 'clock': '8:00'},
            {'kind': 'channel', 'target': '12345', 'city': '上海', 'clock': '08:00'},
            {'kind': 'group', 'target': 'abc', 'city': '上海', 'clock': '08:00'},
        ]
        for payload in invalid_payloads:
            self.assertEqual(
                self.client.post('/api/push', json=payload, headers=headers).status_code,
                400,
                payload,
            )

        added = self.client.post(
            '/api/push',
            json={'kind': 'group', 'target': '12345', 'city': '上海', 'clock': '08:00'},
            headers=headers,
        )
        self.assertEqual(added.status_code, 200)
        pushes = self.client.get('/api/state').json()['pushes']
        self.assertEqual(len(pushes), 1)
        self.assertEqual(pushes[0]['kind'], 'group')
        self.assertEqual(pushes[0]['target'], '12345')
        self.assertEqual(pushes[0]['city'], '上海')
        self.assertEqual(pushes[0]['clock'], '08:00')
        push_id = pushes[0]['id']

        self.assertEqual(
            self.client.post('/api/push', json={'action': 'delete'}, headers=headers).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                '/api/push',
                json={'action': 'delete', 'id': 'abc'},
                headers=headers,
            ).status_code,
            400,
        )
        removed = self.client.post(
            '/api/push',
            json={'action': 'delete', 'id': push_id},
            headers=headers,
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.client.get('/api/state').json()['pushes'], [])

    def test_epic_save_updates_config_and_validates_country(self):
        headers = self.login()
        saved = self.client.post(
            '/api/epic',
            json={
                'action': 'save',
                'country': 'US',
                'poll_minutes': 45,
                'push_enabled': False,
                'include_upcoming': False,
                'card_enabled': False,
            },
            headers=headers,
        )
        self.assertEqual(saved.status_code, 200)
        config = epic.read()
        self.assertEqual(config['country'], 'US')
        self.assertEqual(config['poll_minutes'], 45)
        self.assertFalse(config['push_enabled'])
        self.assertFalse(config['include_upcoming'])
        self.assertFalse(config['card_enabled'])
        state = self.client.get('/api/state').json()
        self.assertEqual(state['epic']['country'], 'US')
        self.assertEqual(state['epic']['poll_minutes'], 45)

        invalid = self.client.post(
            '/api/epic',
            json={'action': 'save', 'country': 'USA'},
            headers=headers,
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(epic.read()['country'], 'US')

        clamped = self.client.post(
            '/api/epic',
            json={'action': 'save', 'poll_minutes': 999},
            headers=headers,
        )
        self.assertEqual(clamped.status_code, 200)
        self.assertEqual(epic.read()['poll_minutes'], 180)

        unknown = self.client.post(
            '/api/epic',
            json={'action': 'rename'},
            headers=headers,
        )
        self.assertEqual(unknown.status_code, 400)


if __name__ == '__main__':
    unittest.main()
