"""Dashboard 与受控更新器的接线：代理 updater、阶段命令与健康包装。"""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
import app_version
import dashboard as d
import update_supervisor


def _prepare_commands(monkeypatch, tmp_path, *, returncode=0):
    root = tmp_path / 'nonebot'
    root.mkdir()
    (root.parent / 'requirements.lock').write_text('demo==1\n', encoding='utf-8')
    (root / 'migrate_db.py').write_text('', encoding='utf-8')
    python = tmp_path / 'python'
    python.write_text('', encoding='utf-8')
    monkeypatch.setattr(d, 'ROOT', root)
    monkeypatch.setattr(d, '_bot_python', lambda: python)
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=returncode, stdout='', stderr='')

    monkeypatch.setattr(d.subprocess, 'run', fake_run)
    return root, python, calls


def test_supervisor_is_fully_configured():
    supervisor = d.supervisor
    assert isinstance(supervisor, update_supervisor.UpdateSupervisor)
    assert isinstance(supervisor.updater, d._LiveUpdater)
    assert supervisor.runner is d._update_runner
    assert supervisor.restart is d._restart_bot
    assert supervisor.health is d._bot_health
    assert callable(supervisor.version)
    assert supervisor.version() == app_version.VERSION
    assert supervisor.repo == Path(d.ROOT).parent
    assert supervisor.data_dir == Path(d.ROOT) / 'data'
    assert supervisor.state_path == Path(d.ROOT) / 'data' / 'update_state.json'


def test_check_reaches_the_current_module_updater_at_call_time(monkeypatch):
    first = SimpleNamespace(check=Mock(return_value={
        'available': True, 'behind': 2, 'can_apply': True,
    }))
    monkeypatch.setattr(d, 'updater', first)

    checked = d.supervisor.check()
    assert checked['behind'] == 2
    assert checked['can_apply'] is True
    first.check.assert_called_once_with()

    second = SimpleNamespace(check=Mock(return_value={
        'available': True, 'behind': 3, 'can_apply': True,
    }))
    monkeypatch.setattr(d, 'updater', second)

    checked = d.supervisor.check()
    assert checked['behind'] == 3
    second.check.assert_called_once_with()
    first.check.assert_called_once_with()


def test_get_update_exposes_supervisor_status_without_persisting_state(monkeypatch, tmp_path):
    state = tmp_path / 'update_state.json'
    monkeypatch.setattr(d.supervisor, 'state_path', state)
    fake = SimpleNamespace(
        status=Mock(return_value={'available': True, 'head': 'abc123'}),
    )
    monkeypatch.setattr(d, 'updater', fake)
    monkeypatch.setattr(d, 'AUTH_FILE', tmp_path / 'auth')
    d.set_password('a-strong-test-password')

    client = TestClient(d.app)
    try:
        login = client.post('/api/login', json={'password': 'a-strong-test-password'})
        assert login.status_code == 200
        response = client.get('/api/update')
    finally:
        client.close()

    assert response.status_code == 200
    body = response.json()
    assert body['head'] == 'abc123'
    assert body['supervisor']['status'] == 'idle'
    assert body['supervisor']['available'] is True
    assert not state.exists()


def test_runner_skips_or_runs_install_and_migrate_with_expected_commands(monkeypatch, tmp_path):
    root, python, calls = _prepare_commands(monkeypatch, tmp_path)

    assert d._update_runner('install', {'check': {'requirements_changed': False}})['skipped'] is True
    assert d._update_runner('migrate', {'check': {'migration_changed': False}})['skipped'] is True
    assert calls == []

    installed = d._update_runner('install', {'check': {'requirements_changed': True}})
    migrated = d._update_runner('migrate', {'check': {'migration_changed': True}})

    assert installed['skipped'] is False
    assert migrated['skipped'] is False
    assert [command for command, _ in calls] == [
        [str(python), '-m', 'pip', 'install', '-r', 'requirements.lock'],
        [str(python), 'migrate_db.py', 'upgrade'],
    ]
    assert calls[0][1]['cwd'] == str(root.parent)
    assert calls[1][1]['cwd'] == str(root)
    for _, kwargs in calls:
        assert kwargs['capture_output'] is True
        assert kwargs['text'] is True
        assert kwargs['timeout'] > 0


def test_runner_maps_command_failures_to_stable_codes(monkeypatch, tmp_path):
    _prepare_commands(monkeypatch, tmp_path, returncode=2)
    with pytest.raises(update_supervisor.UpdateFailure) as raised:
        d._update_runner('migrate', {'check': {'migration_changed': True}})
    assert raised.value.code == 'MIGRATE_FAILED'
    assert raised.value.phase == 'migrate'

    def timed_out(command, **kwargs):
        raise d.subprocess.TimeoutExpired(command, kwargs['timeout'])

    monkeypatch.setattr(d.subprocess, 'run', timed_out)
    with pytest.raises(update_supervisor.UpdateFailure) as raised:
        d._update_runner('install', {'check': {'requirements_changed': True}})
    assert raised.value.code == 'INSTALL_TIMEOUT'
    assert raised.value.phase == 'install'


def test_stop_without_tooling_is_a_stable_failure(monkeypatch):
    monkeypatch.setattr(d.sys, 'platform', 'linux')
    monkeypatch.setattr(d.shutil, 'which', lambda name: None)
    with pytest.raises(update_supervisor.UpdateFailure) as raised:
        d._update_runner('stop', {})
    assert raised.value.code == 'STOP_UNAVAILABLE'
    assert raised.value.phase == 'stop'


def test_restart_wrapper_requires_availability_and_waits(monkeypatch):
    monkeypatch.setattr(d, 'restart_worker', SimpleNamespace(available=False))
    with pytest.raises(RuntimeError, match='不支持自动重启'):
        d._restart_bot()

    events = []

    async def restart():
        events.append('restart')

    def worker():
        return restart()

    worker.available = True
    monkeypatch.setattr(d, 'restart_worker', worker)
    d._restart_bot()
    assert events == ['restart']


def test_health_wrapper_hides_the_start_token(monkeypatch):
    async def health():
        return {'state': 'ready', 'start_token': 'secret', 'version': app_version.VERSION}

    monkeypatch.setattr(d, 'monitor', SimpleNamespace(bot_health=health))
    result = d._bot_health()
    assert result == {'state': 'ready', 'version': app_version.VERSION}
    assert 'start_token' not in result
