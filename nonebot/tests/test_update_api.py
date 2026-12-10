"""面板更新接口的认证、CSRF 与受控更新状态映射。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
import dashboard as d


async def _inline_thread(func, *args, **kwargs):
    return func(*args, **kwargs)


class UpdateApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        d.AUTH_FILE = Path(self.temp.name) / 'auth'
        d.set_password('a-strong-test-password')
        self.client = TestClient(d.app)
        login = self.client.post('/api/login', json={'password': 'a-strong-test-password'})
        self.headers = {
            'Origin': 'http://testserver',
            'X-CSRF-Token': login.json()['csrf'],
        }
        self.updater = SimpleNamespace(status=Mock(return_value={'available': True}))
        self.supervisor = SimpleNamespace(
            status=Mock(return_value={'status': 'idle', 'available': True}),
            check=Mock(return_value={
                'available': True, 'behind': 1, 'ahead': 0,
                'can_apply': True, 'requirements_changed': False,
            }),
            apply=Mock(return_value={'status': 'succeeded', 'updated': True}),
        )
        self.patches = [
            patch.object(d, 'updater', self.updater),
            patch.object(d, 'supervisor', self.supervisor),
            patch.object(d, 'restart_worker', SimpleNamespace(available=True)),
            patch.object(d, 'restart_controller', SimpleNamespace(running=False)),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.client.close()
        self.temp.cleanup()

    def _post(self, action='apply', headers=None):
        return self.client.post(
            '/api/update', json={'action': action},
            headers=self.headers if headers is None else headers,
        )

    def test_status_requires_login(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/update').status_code, 401)

    def test_status_keeps_existing_fields_and_adds_supervisor(self):
        response = self.client.get('/api/update')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['version'], d.app_version.VERSION)
        self.assertTrue(body['restart_available'])
        self.assertEqual(body['supervisor'], {'status': 'idle', 'available': True})
        self.updater.status.assert_called_once_with()
        self.supervisor.status.assert_called_once_with()

    def test_check_runs_in_worker_thread_and_returns_upstream_state(self):
        self.supervisor.check.return_value = {
            'available': True, 'behind': 1, 'ahead': 0,
            'can_apply': True, 'requirements_changed': False,
        }
        to_thread = Mock(side_effect=_inline_thread)
        with patch.object(d, 'asyncio', SimpleNamespace(to_thread=to_thread)):
            response = self._post('check')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['behind'], 1)
        to_thread.assert_called_once_with(self.supervisor.check)
        self.supervisor.check.assert_called_once_with()

    def test_apply_requires_csrf(self):
        refused = self._post('apply', headers={})
        self.assertEqual(refused.status_code, 403)
        self.supervisor.apply.assert_not_called()

        to_thread = Mock(side_effect=_inline_thread)
        with patch.object(d, 'asyncio', SimpleNamespace(to_thread=to_thread)):
            accepted = self._post('apply')
        self.assertEqual(accepted.status_code, 202)
        self.assertTrue(accepted.json()['updated'])
        to_thread.assert_called_once_with(self.supervisor.apply)
        self.supervisor.apply.assert_called_once_with()

    def test_apply_is_refused_without_restart_support(self):
        with patch.object(d, 'restart_worker', SimpleNamespace(available=False)):
            response = self._post('apply')
        self.assertEqual(response.status_code, 503)
        self.supervisor.apply.assert_not_called()

    def test_rolled_back_apply_returns_409_with_state_body(self):
        self.supervisor.apply.return_value = {
            'status': 'rolled_back',
            'phase': 'install',
            'failed_phase': 'install',
            'rolled_back': True,
            'updated': False,
            'version': None,
            'error': {'code': 'INSTALL_FAILED', 'message': '依赖安装失败'},
            'error_code': 'INSTALL_FAILED',
        }
        response = self._post('apply')
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual(body['status'], 'rolled_back')
        self.assertEqual(body['failed_phase'], 'install')
        self.assertEqual(body['error']['code'], 'INSTALL_FAILED')
        self.assertEqual(body['detail'], '依赖安装失败')
        self.assertEqual(body['version'], d.app_version.VERSION)
        self.assertTrue(body['restart_available'])

    def test_rollback_failed_apply_returns_409_with_state_body(self):
        self.supervisor.apply.return_value = {
            'status': 'rollback_failed',
            'failed_phase': 'start',
            'rolled_back': False,
            'updated': False,
            'error': {'code': 'ROLLBACK_FAILED', 'message': '回滚未完全成功'},
            'error_code': 'ROLLBACK_FAILED',
        }
        response = self._post('apply')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['status'], 'rollback_failed')

    def test_not_configured_apply_returns_503_with_stable_detail(self):
        self.supervisor.apply.return_value = {
            'status': 'rolled_back',
            'failed_phase': 'preflight',
            'rolled_back': True,
            'updated': False,
            'error': {'code': 'NOT_CONFIGURED', 'message': '更新流程尚未配置'},
            'error_code': 'NOT_CONFIGURED',
        }
        response = self._post('apply')
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body['error']['code'], 'NOT_CONFIGURED')
        self.assertEqual(body['detail'], '更新流程尚未配置')

    def test_apply_without_changes_is_not_accepted(self):
        self.supervisor.apply.return_value = {'status': 'up_to_date', 'updated': False}
        response = self._post('apply')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'up_to_date')

    def test_invalid_action_is_rejected(self):
        response = self._post('install')
        self.assertEqual(response.status_code, 400)
        self.supervisor.apply.assert_not_called()
        self.supervisor.check.assert_not_called()


if __name__ == '__main__':
    unittest.main()
