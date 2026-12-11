"""受控更新状态机：阶段顺序、失败回滚、稳定错误码与状态持久化。"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_supervisor  # noqa: E402
from update_supervisor import UpdateSupervisor  # noqa: E402


def check_result(**overrides):
    result = {
        'available': True,
        'branch': 'main',
        'head': 'old-sha',
        'dirty': False,
        'ahead': 0,
        'behind': 1,
        'can_apply': True,
    }
    result.update(overrides)
    return result


class FakeUpdater:
    """只模拟 git 检出的读写结果，不启动任何进程。"""

    def __init__(self, check=None, *, result=None, error=None, head='old-sha'):
        self.check_result = check_result() if check is None else dict(check)
        self.apply_result = (
            {'updated': True, 'previous': 'old-sha', 'head': 'new-sha'}
            if result is None else dict(result)
        )
        self.apply_error = error
        self.head = head
        self.check_calls = 0
        self.apply_calls = 0
        self.rollback_calls = []

    def check(self):
        self.check_calls += 1
        return dict(self.check_result)

    def apply(self):
        self.apply_calls += 1
        if self.apply_error is not None:
            raise self.apply_error
        if self.apply_result.get('head'):
            self.head = self.apply_result['head']
        return dict(self.apply_result)

    def rollback(self, previous):
        self.rollback_calls.append(previous)
        self.head = previous

    def status(self):
        return {'available': True, 'head': self.head}


class FakeRunner:
    """记录阶段顺序；可按阶段注入副作用或失败。"""

    def __init__(self, *, fail_on=None, returns=None, on_phase=None):
        self.calls = []
        self.contexts = []
        self.fail_on = fail_on
        self.returns = returns or {}
        self.on_phase = on_phase or {}

    def __call__(self, phase, context):
        self.calls.append(phase)
        self.contexts.append(dict(context))
        callback = self.on_phase.get(phase)
        if callback is not None:
            callback(context)
        if phase == self.fail_on:
            raise RuntimeError(f'{phase} failed')
        return self.returns.get(phase)


def prepare_paths(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    configs = repo / 'configs'
    configs.mkdir()
    (configs / 'models.yml').write_text('model: v1\n', encoding='utf-8')
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'state.json').write_text('{"v": 1}', encoding='utf-8')
    return SimpleNamespace(
        repo=repo,
        data=data,
        configs=configs,
        backups=tmp_path / 'backups',
        state=tmp_path / 'state' / 'update.json',
    )


def make_supervisor(paths, *, updater=None, runner=None, **kwargs):
    updater = FakeUpdater() if updater is None else updater
    runner = FakeRunner() if runner is None else runner
    kwargs.setdefault('restart', lambda context: None)
    supervisor = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
        updater=updater,
        runner=runner,
        clock=lambda: 1700000000.0,
        **kwargs,
    )
    return supervisor, updater, runner, paths


def test_happy_path_runs_phases_in_order_and_persists_success(tmp_path):
    paths = prepare_paths(tmp_path)
    updater = FakeUpdater(
        check_result(version='V2'),
        result={'updated': True, 'previous': 'old-sha', 'head': 'new-sha'},
    )
    runner = FakeRunner(returns={'verify': {'ready': True, 'version': 'V2'}})
    supervisor, _, runner, _ = make_supervisor(paths, updater=updater, runner=runner)

    result = supervisor.apply()

    assert runner.calls == ['stop', 'install', 'migrate', 'verify']
    assert result['status'] == 'succeeded'
    assert result['rolled_back'] is False
    assert result['failed_phase'] is None
    assert result['error'] is None
    assert result['previous'] == 'old-sha'
    assert result['head'] == 'new-sha'
    assert result['version'] == 'V2'
    assert result['started_at']
    assert result['finished_at']

    backup = Path(result['backup_dir'])
    assert backup.is_dir()
    assert (backup / 'data' / 'state.json').read_text(encoding='utf-8') == '{"v": 1}'
    assert (backup / 'configs' / 'models.yml').read_text(encoding='utf-8') == 'model: v1\n'
    assert runner.contexts[1]['backup_dir'] == str(backup)

    saved = json.loads(paths.state.read_text(encoding='utf-8'))
    assert saved['status'] == 'succeeded'
    assert saved['previous'] == 'old-sha'
    assert saved['head'] == 'new-sha'
    assert saved['version'] == 'V2'
    assert saved['backup_dir'] == str(backup)


def test_install_failure_restores_checkout_and_backup(tmp_path):
    paths = prepare_paths(tmp_path)

    def damage(_context):
        (paths.data / 'state.json').write_text('broken', encoding='utf-8')
        (paths.configs / 'models.yml').write_text('broken', encoding='utf-8')

    runner = FakeRunner(fail_on='install', on_phase={'install': damage})
    updater = FakeUpdater()
    supervisor, updater, runner, _ = make_supervisor(
        paths, updater=updater, runner=runner
    )

    result = supervisor.apply()

    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'install'
    assert result['error']['code'] == 'INSTALL_FAILED'
    assert updater.rollback_calls == ['old-sha']
    assert (paths.data / 'state.json').read_text(encoding='utf-8') == '{"v": 1}'
    assert (paths.configs / 'models.yml').read_text(encoding='utf-8') == 'model: v1\n'
    assert runner.calls == ['stop', 'install']
    assert result['backup_dir']
    assert Path(result['backup_dir']).is_dir()

    saved = json.loads(paths.state.read_text(encoding='utf-8'))
    assert saved['status'] == 'rolled_back'
    assert saved['rolled_back'] is True
    assert saved['failed_phase'] == 'install'
    assert saved['error']['code'] == 'INSTALL_FAILED'


def test_migrate_failure_falls_back_to_runner_rollback(tmp_path):
    paths = prepare_paths(tmp_path)

    def damage(_context):
        (paths.data / 'state.json').write_text('broken', encoding='utf-8')

    updater = FakeUpdater()
    updater.rollback = None  # 让 supervisor 走 runner('rollback') 兜底
    runner = FakeRunner(fail_on='migrate', on_phase={'migrate': damage})
    supervisor, _, runner, _ = make_supervisor(paths, updater=updater, runner=runner)

    result = supervisor.apply()

    assert runner.calls == ['stop', 'install', 'migrate', 'rollback']
    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'migrate'
    assert result['error']['code'] == 'MIGRATE_FAILED'
    assert (paths.data / 'state.json').read_text(encoding='utf-8') == '{"v": 1}'
    assert runner.contexts[-1]['rollback'] is True
    assert runner.contexts[-1]['reason'] == 'MIGRATE_FAILED'


def test_start_failure_rolls_back(tmp_path):
    paths = prepare_paths(tmp_path)
    runner = FakeRunner()
    attempts = []
    def fail_start(_context):
        attempts.append('start')
        if len(attempts) == 1:
            raise RuntimeError('start failed')
    supervisor, updater, runner, _ = make_supervisor(
        paths, runner=runner, restart=fail_start
    )

    result = supervisor.apply()

    assert runner.calls == ['stop', 'install', 'migrate']
    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'start'
    assert result['error']['code'] == 'START_FAILED'
    assert updater.rollback_calls == ['old-sha']


def test_health_failure_rolls_back(tmp_path):
    paths = prepare_paths(tmp_path)
    health_calls = []

    def health(context):
        health_calls.append(context)
        return {'ready': False, 'state': 'offline'}

    runner = FakeRunner()
    supervisor, updater, runner, _ = make_supervisor(
        paths, runner=runner, health=health
    )

    result = supervisor.apply()

    assert health_calls
    assert runner.calls == ['stop', 'install', 'migrate']
    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'verify'
    assert result['error']['code'] == 'START_FAILED'
    assert updater.rollback_calls == ['old-sha']


def test_version_mismatch_rolls_back(tmp_path):
    paths = prepare_paths(tmp_path)
    runner = FakeRunner()
    supervisor, updater, _, _ = make_supervisor(
        paths,
        runner=runner,
        version='V2',
        health=lambda: {'ready': True, 'version': 'V1'},
    )

    result = supervisor.apply()

    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'verify'
    assert result['error']['code'] == 'VERSION_MISMATCH'
    assert result['error']['detail'] == {'expected': 'V2', 'reported': 'V1'}
    assert updater.rollback_calls == ['old-sha']


def test_dirty_preflight_rejects_without_mutation(tmp_path):
    paths = prepare_paths(tmp_path)
    updater = FakeUpdater(check_result(dirty=True, can_apply=False))
    runner = FakeRunner()
    supervisor, updater, runner, _ = make_supervisor(
        paths, updater=updater, runner=runner
    )

    checked = supervisor.check()
    assert checked['can_apply'] is False
    assert checked['reason'] == 'LOCAL_CHANGES'
    assert not paths.state.exists()

    result = supervisor.apply()

    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'preflight'
    assert result['error']['code'] == 'LOCAL_CHANGES'
    assert updater.apply_calls == 0
    assert runner.calls == []
    assert not paths.backups.exists()
    assert paths.state.exists()


@pytest.mark.parametrize(
    ('info', 'reason'),
    [
        (check_result(dirty=True, can_apply=False), 'LOCAL_CHANGES'),
        (check_result(ahead=1, behind=0, can_apply=False), 'DIVERGED'),
        ({'available': False, 'reason': 'NOT_A_GIT_CHECKOUT'}, 'NOT_A_GIT_CHECKOUT'),
        (check_result(behind=0), 'UP_TO_DATE'),
    ],
)
def test_check_reports_stable_reasons_without_writing_state(tmp_path, info, reason):
    paths = prepare_paths(tmp_path)
    supervisor = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
        updater=FakeUpdater(info),
    )

    result = supervisor.check()

    assert result['can_apply'] is False
    assert result['reason'] == reason
    assert not paths.state.exists()


def test_check_without_updater_is_not_configured(tmp_path):
    paths = prepare_paths(tmp_path)
    supervisor = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
    )

    result = supervisor.check()

    assert result['available'] is False
    assert result['can_apply'] is False
    assert result['reason'] == 'NOT_CONFIGURED'


def test_persisted_state_survives_new_supervisor_instance(tmp_path):
    paths = prepare_paths(tmp_path)
    updater = FakeUpdater(
        check_result(version='V2'),
        result={'updated': True, 'previous': 'old-sha', 'head': 'new-sha'},
    )
    runner = FakeRunner(returns={'verify': {'ready': True, 'version': 'V2'}})
    supervisor, _, _, _ = make_supervisor(paths, updater=updater, runner=runner)
    supervisor.apply()

    restarted = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
    )
    status = restarted.status()

    assert status['status'] == 'succeeded'
    assert status['previous'] == 'old-sha'
    assert status['head'] == 'new-sha'
    assert status['version'] == 'V2'
    assert status['available'] is False
    assert status['available_reason'] == 'NOT_CONFIGURED'


def test_missing_or_corrupt_state_never_raises(tmp_path):
    paths = prepare_paths(tmp_path)
    paths.state.parent.mkdir()
    supervisor = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
    )

    empty = supervisor.status()
    assert empty['status'] == 'idle'
    assert empty['available'] is False

    paths.state.write_text('{not json', encoding='utf-8')
    corrupt = supervisor.status()
    assert corrupt['status'] == 'idle'
    assert corrupt['state_error']['code'] == 'STATE_INVALID'


def test_rollback_failure_is_reported_and_backup_is_restored(tmp_path):
    paths = prepare_paths(tmp_path)

    def broken_rollback(_previous):
        raise RuntimeError('cannot reset checkout')

    updater = FakeUpdater()
    updater.rollback = broken_rollback
    runner = FakeRunner(fail_on='install')
    supervisor, _, _, _ = make_supervisor(paths, updater=updater, runner=runner)

    result = supervisor.apply()

    assert result['status'] == 'rollback_failed'
    assert result['rolled_back'] is False
    assert result['failed_phase'] == 'install'
    assert result['error']['code'] == 'ROLLBACK_FAILED'
    assert result['error']['cause']['code'] == 'INSTALL_FAILED'
    assert result['rollback']['checkout'] == 'failed'
    assert result['rollback']['data'] == 'restored'
    assert (paths.data / 'state.json').read_text(encoding='utf-8') == '{"v": 1}'

    saved = json.loads(paths.state.read_text(encoding='utf-8'))
    assert saved['status'] == 'rollback_failed'
    assert saved['rolled_back'] is False
    assert saved['error']['code'] == 'ROLLBACK_FAILED'


def test_backup_failure_keeps_partial_backup_and_skips_fetch(tmp_path, monkeypatch):
    paths = prepare_paths(tmp_path)

    def fail_copy(*_args, **_kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(update_supervisor.shutil, 'copytree', fail_copy)
    runner = FakeRunner()
    supervisor, updater, runner, _ = make_supervisor(paths, runner=runner)

    result = supervisor.apply()

    assert runner.calls == ['stop']
    assert updater.apply_calls == 0
    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'backup'
    assert result['error']['code'] == 'BACKUP_FAILED'
    assert result['backup_dir']
    assert Path(result['backup_dir']).is_dir()
    assert json.loads(paths.state.read_text(encoding='utf-8'))['failed_phase'] == 'backup'


def test_stop_failure_skips_backup_and_checkout(tmp_path):
    paths = prepare_paths(tmp_path)
    runner = FakeRunner(fail_on='stop')
    supervisor, updater, _, _ = make_supervisor(paths, runner=runner)

    result = supervisor.apply()

    assert runner.calls == ['stop']
    assert updater.apply_calls == 0
    assert result['status'] == 'rolled_back'
    assert result['rolled_back'] is True
    assert result['failed_phase'] == 'stop'
    assert result['error']['code'] == 'STOP_FAILED'
    assert not paths.backups.exists()


def test_restart_and_health_callables_take_start_and_verify(tmp_path):
    paths = prepare_paths(tmp_path)
    events = []

    def restart():
        events.append('restart')

    def health(context):
        events.append('health')
        assert context['backup_dir']
        return {'ready': True, 'version': 'V2'}

    runner = FakeRunner()
    supervisor, _, runner, _ = make_supervisor(
        paths,
        runner=runner,
        restart=restart,
        health=health,
        version='V2',
    )

    result = supervisor.apply()

    assert runner.calls == ['stop', 'install', 'migrate']
    assert events == ['restart', 'health']
    assert result['status'] == 'succeeded'
    assert result['version'] == 'V2'


def test_rollback_restarts_the_stopped_bot(tmp_path):
    paths = prepare_paths(tmp_path)
    events = []

    def restart(_context):
        events.append('restart')

    runner = FakeRunner(fail_on='install')
    supervisor, _, _, _ = make_supervisor(
        paths, runner=runner, restart=restart
    )
    result = supervisor.apply()

    assert events == ['restart']
    assert result['status'] == 'rolled_back'
    assert result['rollback']['restart'] == 'started'


def test_rollback_restart_failure_is_not_reported_as_success(tmp_path):
    paths = prepare_paths(tmp_path)

    def restart(_context):
        raise RuntimeError('cannot start')

    runner = FakeRunner(fail_on='install')
    supervisor, _, _, _ = make_supervisor(
        paths, runner=runner, restart=restart
    )
    result = supervisor.apply()

    assert result['status'] == 'rollback_failed'
    assert result['rolled_back'] is False
    assert result['rollback']['restart'] == 'failed'


def test_state_file_is_atomic_and_readable(tmp_path):
    paths = prepare_paths(tmp_path)
    updater = FakeUpdater(
        check_result(version='V2'),
        result={'updated': True, 'previous': 'old-sha', 'head': 'new-sha'},
    )
    runner = FakeRunner(returns={'verify': {'ready': True, 'version': 'V2'}})
    supervisor, _, _, _ = make_supervisor(paths, updater=updater, runner=runner)

    supervisor.apply()

    raw = paths.state.read_text(encoding='utf-8')
    assert json.loads(raw)['status'] == 'succeeded'
    assert list(paths.state.parent.glob('*.tmp')) == []
    if os.name != 'nt':
        assert (paths.state.stat().st_mode & 0o777) == 0o600


# --------------------------------------------------------------------- events


def test_happy_path_records_ordered_events(tmp_path):
    paths = prepare_paths(tmp_path)
    updater = FakeUpdater(
        check_result(version='V2'),
        result={'updated': True, 'previous': 'old-sha', 'head': 'new-sha'},
    )
    runner = FakeRunner(returns={'verify': {'ready': True, 'version': 'V2'}})
    supervisor, _, _, _ = make_supervisor(paths, updater=updater, runner=runner)

    result = supervisor.apply()

    stages = [event['stage'] for event in result['events']]
    assert stages == [
        'preflight', 'stop', 'backup', 'fetch',
        'install', 'migrate', 'start', 'verify', 'succeeded',
    ]
    assert all(event['ok'] is True for event in result['events'])
    assert all(event['at'] for event in result['events'])
    saved = json.loads(paths.state.read_text(encoding='utf-8'))
    assert [event['stage'] for event in saved['events']] == stages
    assert supervisor.status()['events'] == saved['events']


def test_failure_events_record_failed_phase_and_rollback(tmp_path):
    paths = prepare_paths(tmp_path)
    runner = FakeRunner(fail_on='install')
    supervisor, _, _, _ = make_supervisor(paths, runner=runner)

    result = supervisor.apply()

    failed = [event for event in result['events'] if event['stage'] == 'install']
    assert len(failed) == 1
    assert failed[0]['ok'] is False
    assert failed[0]['code'] == 'INSTALL_FAILED'
    assert failed[0]['rolled_back'] is True
    rollback = [event for event in result['events'] if event['stage'] == 'rollback']
    assert len(rollback) == 1
    assert rollback[0]['ok'] is True
    assert rollback[0]['rolled_back'] is True
    saved = json.loads(paths.state.read_text(encoding='utf-8'))
    assert [event['stage'] for event in saved['events']][-2:] == ['install', 'rollback']


def test_corrupt_or_missing_state_returns_empty_events(tmp_path):
    paths = prepare_paths(tmp_path)
    paths.state.parent.mkdir()
    supervisor = UpdateSupervisor(
        paths.repo,
        data_dir=paths.data,
        backup_dir=paths.backups,
        state_path=paths.state,
    )
    assert supervisor.status()['events'] == []

    paths.state.write_text('{not json', encoding='utf-8')
    corrupt = supervisor.status()
    assert corrupt['events'] == []
    assert corrupt['state_error']['code'] == 'STATE_INVALID'

    paths.state.write_text(json.dumps({'status': 'idle', 'events': 'nope'}), encoding='utf-8')
    assert supervisor.status()['events'] == []


def test_events_are_capped_on_load_and_apply(tmp_path):
    paths = prepare_paths(tmp_path)
    paths.state.parent.mkdir()
    events = [{'stage': 'stop', 'ok': True, 'at': f'@{index}'} for index in range(250)]
    paths.state.write_text(
        json.dumps({'status': 'idle', 'events': events}), encoding='utf-8'
    )
    supervisor, _, _, _ = make_supervisor(paths)

    status = supervisor.status()

    assert len(status['events']) == update_supervisor.EVENTS_LIMIT
    assert status['events'][-1]['at'] == '@249'


# ------------------------------------------------------------------ manifest


def test_read_manifest_missing_corrupt_and_present(tmp_path):
    path = tmp_path / 'update_manifest.json'
    absent = update_supervisor.read_manifest(path)
    assert absent['available'] is False
    assert absent['reason'] == 'MANIFEST_MISSING'

    path.write_text('{oops', encoding='utf-8')
    corrupt = update_supervisor.read_manifest(path)
    assert corrupt['available'] is False
    assert corrupt['reason'] == 'MANIFEST_INVALID'

    path.write_text(json.dumps({'version': ''}), encoding='utf-8')
    no_version = update_supervisor.read_manifest(path)
    assert no_version['available'] is False
    assert no_version['reason'] == 'MANIFEST_INVALID'

    path.write_text(
        json.dumps({'version': 'V2', 'commit': 'abcdef1', 'built_at': '2026-12-10'}),
        encoding='utf-8',
    )
    present = update_supervisor.read_manifest(path)
    assert present == {
        'available': True,
        'reason': None,
        'version': 'V2',
        'commit': 'abcdef1',
        'built_at': '2026-12-10',
    }


def test_manifest_target_version_mismatch_blocks_preflight(tmp_path):
    paths = prepare_paths(tmp_path)
    (paths.data / update_supervisor.MANIFEST_FILE).write_text(
        json.dumps({'version': 'V3'}), encoding='utf-8'
    )
    supervisor, updater, _, _ = make_supervisor(
        paths, updater=FakeUpdater(check_result(version='V2'))
    )

    checked = supervisor.check()

    assert checked['manifest']['available'] is True
    assert checked['can_apply'] is False
    assert checked['reason'] == 'MANIFEST_VERSION_MISMATCH'
    result = supervisor.apply()
    assert result['status'] == 'rolled_back'
    assert result['failed_phase'] == 'preflight'
    assert result['error']['code'] == 'MANIFEST_VERSION_MISMATCH'
    assert updater.apply_calls == 0


def test_manifest_version_participates_in_verify_handshake(tmp_path):
    paths = prepare_paths(tmp_path)
    (paths.data / update_supervisor.MANIFEST_FILE).write_text(
        json.dumps({'version': 'V3'}), encoding='utf-8'
    )
    supervisor, updater, _, _ = make_supervisor(
        paths,
        health=lambda: {'ready': True, 'version': 'V2'},
    )

    result = supervisor.apply()

    assert result['status'] == 'rolled_back'
    assert result['failed_phase'] == 'verify'
    assert result['error']['code'] == 'VERSION_MISMATCH'
    assert result['error']['detail'] == {'reported': 'V2', 'manifest': 'V3'}
    assert updater.rollback_calls == ['old-sha']


def test_matching_manifest_version_is_accepted(tmp_path):
    paths = prepare_paths(tmp_path)
    (paths.data / update_supervisor.MANIFEST_FILE).write_text(
        json.dumps({'version': 'V0.1.0-RC1'}), encoding='utf-8'
    )
    supervisor, _, _, _ = make_supervisor(
        paths,
        health=lambda: {'ready': True, 'version': 'v0.1.0-rc1'},
    )

    result = supervisor.apply()

    assert result['status'] == 'succeeded'
    assert result['version'] == 'v0.1.0-rc1'


# ------------------------------------------------------------------- hashes


def test_updater_reports_stable_sha256_hashes(tmp_path, monkeypatch):
    import hashlib

    import bot_updater

    repo = tmp_path / 'repo'
    (repo / 'nonebot').mkdir(parents=True)
    (repo / 'requirements.lock').write_bytes(b'lock-v1\n')
    (repo / 'nonebot' / 'migrate_db.py').write_bytes(b'print("migrate")\n')

    updater = bot_updater.BotUpdater(repo)
    monkeypatch.setattr(updater, '_git_available', lambda: True)

    def fake_run(*args, timeout=None):
        command = args[0]
        if command == 'symbolic-ref':
            return 'main'
        if command == 'rev-parse':
            if '--abbrev-ref' in args:
                return 'origin/main'
            return 'abcdef1234567890'
        if command == 'status':
            return ''
        raise AssertionError(f'unexpected git command: {args}')

    monkeypatch.setattr(updater, '_run', fake_run)

    first = updater.status()
    second = updater.status()

    assert first['requirements_sha256'] == hashlib.sha256(b'lock-v1\n').hexdigest()
    assert first['migration_sha256'] == hashlib.sha256(b'print("migrate")\n').hexdigest()
    assert first['requirements_sha256'] == second['requirements_sha256']
    assert first['migration_sha256'] == second['migration_sha256']

    (repo / 'requirements.lock').write_bytes(b'lock-v2\n')
    assert updater.status()['requirements_sha256'] != first['requirements_sha256']

    (repo / 'nonebot' / 'migrate_db.py').unlink()
    assert updater.status()['migration_sha256'] is None


def test_version_agreement_never_passes_without_manifest():
    import dashboard

    absent = {'available': False, 'reason': 'MANIFEST_MISSING'}
    missing = dashboard._version_agreement(
        absent,
        panel='V0.1.0-RC1',
        package='0.1.0rc1',
        bot='V0.1.0-RC1',
        deployed='V0.1.0-RC1',
    )
    assert missing['available'] is False
    assert missing['ok'] is False
    assert missing['reason'] == 'MANIFEST_MISSING'

    present = dashboard._version_agreement(
        {
            'available': True,
            'reason': None,
            'version': 'V0.1.0-RC1',
            'commit': 'abcdef1',
            'built_at': None,
        },
        panel='V0.1.0-RC1',
        package='0.1.0rc1',
        bot='v0.1.0-rc1',
        deployed='V0.1.0-RC1',
        head='abcdef123456',
    )
    assert present['ok'] is True
    assert present['commit_matches'] is True
    assert present['checks'] == {
        'panel': True, 'package': True, 'bot': True, 'deployed': True,
    }

    mismatch = dashboard._version_agreement(
        {
            'available': True,
            'reason': None,
            'version': 'V0.1.0-RC1',
            'commit': None,
            'built_at': None,
        },
        panel='V0.1.0-RC1',
        package='0.1.0rc1',
        bot='V0.1.0-RC1',
        deployed='V9',
    )
    assert mismatch['ok'] is False
    assert mismatch['mismatched'] == ['deployed']
