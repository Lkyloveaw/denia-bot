"""受控更新状态机：预检 → 停止 → 备份 → 拉取 → 安装 → 迁移 → 启动 → 校验 → 回滚。

本模块只编排流程，不直接调用 git、pip、systemd 或任何进程操作。所有破坏性动作都由
调用方注入：``updater`` 负责 git 检出，``runner`` 负责安装/迁移/停止/启动/校验，
``restart``/``health`` 可选地替代后两个阶段。没注入执行器时 ``apply()`` 会在预检阶段
以 ``NOT_CONFIGURED`` 拒绝，而不会自行执行任何命令。

状态以 JSON 原子写入 ``state_path``（默认 ``data_dir/update_state.json``），因此面板
刷新或进程重启后仍能看到上一次更新的失败阶段与回滚结果。每个阶段变化都会追加到
``events``（只保留最近 ``EVENTS_LIMIT`` 条），成功、失败与回滚都能在刷新后回看。

更新包 manifest 是可选的固定文件 ``data_dir/update_manifest.json``，字段为
``{version, commit, built_at}``。文件缺失或损坏时只返回 ``available: false`` 与
stable reason，不会打断状态机。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent

# apply() 的固定阶段顺序；测试与面板都依赖这个顺序。
PHASES = ('preflight', 'stop', 'backup', 'fetch', 'install', 'migrate', 'start', 'verify')

# 状态文件里保留的事件上限，避免长期运行时无限增长。
EVENTS_LIMIT = 200

# 更新包 manifest 的固定文件名（位于 data_dir 下）。
MANIFEST_FILE = 'update_manifest.json'

# updater.apply() 的既有错误码直接透传，其余情况统一为 FETCH_FAILED。
FETCH_PASSTHROUGH_CODES = frozenset({
    'LOCAL_CHANGES', 'DIVERGED', 'NOT_A_GIT_CHECKOUT', 'NO_UPSTREAM',
    'TIMEOUT', 'GIT_UNAVAILABLE', 'GIT_FAILED',
})

# 健康结果里表示“未就绪”的状态词。
UNHEALTHY_STATES = frozenset({
    'offline', 'unknown', 'error', 'failed', 'not_ready', 'starting', 'stopped',
})

log = logging.getLogger(__name__)

__all__ = [
    'EVENTS_LIMIT',
    'MANIFEST_FILE',
    'PHASES',
    'UpdateFailure',
    'UpdateSupervisor',
    'read_manifest',
]


class UpdateFailure(RuntimeError):
    """一次可归因到具体阶段的失败；``code`` 会原样持久化到状态文件。"""

    def __init__(self, code, message=None, *, phase=None, detail=None):
        self.code = code
        self.message = message or code
        self.phase = phase
        self.detail = detail
        super().__init__(self.message)


def _text(exc):
    text = str(exc).strip()
    return text or exc.__class__.__name__


def _code_of(exc, fallback):
    code = getattr(exc, 'code', None)
    return code if isinstance(code, str) and code else fallback


def _error_message(value):
    if isinstance(value, dict):
        return str(value.get('message') or value.get('code') or value)
    return str(value)


def _exception_payload(exc, fallback_code):
    return {
        'code': getattr(exc, 'code', None) or fallback_code,
        'message': _text(exc),
        'type': exc.__class__.__name__,
    }


def _failure_payload(failure):
    payload = {'code': failure.code, 'message': failure.message}
    if failure.phase:
        payload['phase'] = failure.phase
    if failure.detail:
        payload['detail'] = failure.detail
    return payload


def _iso(timestamp):
    if timestamp is None:
        return None
    if isinstance(timestamp, datetime):
        return timestamp.astimezone(timezone.utc).isoformat()
    return datetime.fromtimestamp(float(timestamp), timezone.utc).isoformat()


def _stamp(timestamp):
    return datetime.fromtimestamp(float(timestamp), timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def _remove_path(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _chmod(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _version_key(value):
    text = str(value or '').strip().lower()
    if text.startswith('v'):
        text = text[1:]
    return re.sub(r'[-_\s]', '', text)


def _version_mismatch(left, right):
    left_key = _version_key(left)
    right_key = _version_key(right)
    return bool(left_key and right_key and left_key != right_key)


def _manifest_status(reason, message=None):
    payload = {
        'available': False,
        'reason': reason,
        'version': None,
        'commit': None,
        'built_at': None,
    }
    if message:
        payload['message'] = message
    return payload


def read_manifest(path):
    """安全读取更新包 manifest；缺失/损坏只降级，不抛异常。"""
    path = Path(path)
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return _manifest_status('MANIFEST_MISSING', '未找到更新包 manifest')
    except OSError as exc:
        return _manifest_status('MANIFEST_UNREADABLE', _text(exc))
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        return _manifest_status('MANIFEST_INVALID', _text(exc))
    if not isinstance(data, dict):
        return _manifest_status('MANIFEST_INVALID', 'manifest 不是 JSON 对象')
    version = data.get('version')
    version = str(version).strip() if version is not None else ''
    if not version:
        return _manifest_status('MANIFEST_INVALID', 'manifest 缺少 version')
    commit = data.get('commit')
    built_at = data.get('built_at')
    return {
        'available': True,
        'reason': None,
        'version': version,
        'commit': str(commit).strip() if commit is not None and str(commit).strip() else None,
        'built_at': (
            str(built_at).strip()
            if built_at is not None and str(built_at).strip()
            else None
        ),
    }


class UpdateSupervisor:
    """把一次更新拆成可观察、可回滚的阶段。

    Parameters
    ----------
    repo:
        Git 检出根目录。默认项目根目录。
    data_dir / configs_dir / backup_dir / state_path:
        备份、恢复和状态持久化的落盘位置。``configs_dir`` 未显式给出时，优先使用
        ``repo/configs``，其次 ``repo/nonebot/configs``。
    updater:
        需要提供 ``check()``、``apply()``，可选 ``status()`` 与
        ``rollback(previous)``/``restore(previous)``/``reset(previous)``。默认不构造
        ``BotUpdater``，避免未接线时自行执行 git。
    runner:
        ``runner(phase, context)``，负责 ``stop``/``install``/``migrate`` 以及可选的
        ``start``/``verify``/``rollback``。这是唯一允许执行安装、迁移、重启的入口。
    restart / health:
        可选专用回调；提供时分别接管 ``start`` 与 ``verify``。回调可以无参数，也可以
        接收 ``context``，并允许返回 awaitable（会在工作线程里执行）。
    clock:
        返回 epoch 秒的可调用对象，用于时间戳和备份目录名。
    version:
        期望版本字符串，或读取已部署版本的可调用对象。与 ``check()`` 返回的
        ``version``/``target_version``、健康结果里的 ``version`` 交叉校验；不一致时
        以 ``VERSION_MISMATCH`` 回滚。
    """

    def __init__(
        self,
        repo=None,
        *,
        data_dir=None,
        backup_dir=None,
        state_path=None,
        updater=None,
        runner=None,
        restart=None,
        health=None,
        clock=time.time,
        version=None,
        configs_dir=None,
        manifest_path=None,
    ):
        self.repo = Path(repo) if repo is not None else PROJECT_ROOT
        self.data_dir = Path(data_dir) if data_dir is not None else PACKAGE_ROOT / 'data'
        if configs_dir is not None:
            self.configs_dir = Path(configs_dir)
        elif (self.repo / 'configs').exists():
            self.configs_dir = self.repo / 'configs'
        elif (self.repo / 'nonebot' / 'configs').exists():
            self.configs_dir = self.repo / 'nonebot' / 'configs'
        elif repo is None:
            self.configs_dir = PACKAGE_ROOT / 'configs'
        else:
            self.configs_dir = self.repo / 'configs'
        self.backup_dir = (
            Path(backup_dir) if backup_dir is not None
            else PROJECT_ROOT.parent / f'{PROJECT_ROOT.name}-backups'
        )
        self.state_path = (
            Path(state_path) if state_path is not None
            else self.data_dir / 'update_state.json'
        )
        self.manifest_path = (
            Path(manifest_path) if manifest_path is not None
            else self.data_dir / MANIFEST_FILE
        )

        self.updater = updater
        self.runner = runner
        self.restart = restart
        self.health = health
        self.clock = clock
        self.version = version

        self._lock = threading.Lock()
        self._state = None

    # ------------------------------------------------------------------ 公开接口

    def status(self):
        """返回持久化状态并附加实时 ``available``；状态文件损坏也不抛异常。"""
        try:
            state = self._load_state()
        except Exception as exc:  # 兜底：status() 永远不应打断面板
            state = self._default_state()
            state['state_error'] = {
                'code': 'STATE_UNREADABLE',
                'message': _text(exc),
            }
        try:
            available, reason = self._availability()
        except Exception as exc:
            available, reason = False, _code_of(exc, 'UNAVAILABLE')
        result = dict(state)
        result['available'] = available
        if available:
            result.pop('available_reason', None)
        else:
            result['available_reason'] = reason
        return result

    def check(self):
        """预检 + ``updater.check()``，只读，不写状态也不创建备份。"""
        info = self._preflight()
        if isinstance(info, dict) and 'manifest' not in info:
            info = {**info, 'manifest': self.manifest()}
        return info

    def manifest(self):
        """读取更新包 manifest；ReadError 等异常也降级为不可用。"""
        try:
            return read_manifest(self.manifest_path)
        except Exception as exc:  # 兜底：manifest 不应打断任何接口
            return _manifest_status('MANIFEST_UNREADABLE', _text(exc))

    def apply(self):
        """按固定阶段执行更新；任何失败都会进入回滚并持久化结果。"""
        if not self._lock.acquire(blocking=False):
            return {
                'status': 'busy',
                'phase': None,
                'failed_phase': None,
                'rolled_back': False,
                'updated': False,
                'error': {'code': 'BUSY', 'message': '已有更新正在进行'},
                'error_code': 'BUSY',
            }
        try:
            started = float(self.clock())
            check = self._preflight()
            previous = check.get('head')
            context = self._context(check)
            self._state = self._base_state(check, started)

            if check.get('reason') == 'UP_TO_DATE' and check.get('available', True):
                return {
                    **check,
                    'status': 'up_to_date',
                    'failed_phase': None,
                    'rolled_back': False,
                    'updated': False,
                    'error': None,
                    'error_code': None,
                }

            wiring = self._wiring_error()
            if wiring or not check.get('available', False) or not check.get('can_apply', False):
                code = wiring or check.get('reason') or 'CANNOT_APPLY'
                failure = UpdateFailure(
                    code,
                    self._preflight_message(code, check),
                    phase='preflight',
                )
                return self._rollback_and_persist(
                    failure,
                    check=check,
                    context=context,
                    previous=previous,
                    backup=None,
                    manifest=None,
                    touched=False,
                    started=started,
                )

            return self._run_phases(check, context, previous, started)
        finally:
            self._lock.release()

    # ------------------------------------------------------------------ 预检

    def _preflight(self):
        manifest = self.manifest()
        if self.updater is None:
            return {
                'available': False,
                'can_apply': False,
                'reason': 'NOT_CONFIGURED',
                'manifest': manifest,
            }
        checker = getattr(self.updater, 'check', None)
        if not callable(checker):
            return {
                'available': False,
                'can_apply': False,
                'reason': 'NOT_CONFIGURED',
                'manifest': manifest,
            }
        try:
            raw = self._invoke(checker)
        except Exception as exc:
            code = _code_of(exc, 'CHECK_FAILED')
            return {
                'available': False,
                'can_apply': False,
                'reason': code,
                'error': _exception_payload(exc, code),
                'manifest': manifest,
            }
        if not isinstance(raw, dict):
            return {
                'available': False,
                'can_apply': False,
                'reason': 'CHECK_FAILED',
                'error': {'code': 'CHECK_FAILED', 'message': '更新检查返回了无效结果'},
                'manifest': manifest,
            }

        info = dict(raw)
        info['manifest'] = manifest
        if not info.get('available', True):
            info['available'] = False
            info['can_apply'] = False
            info['reason'] = info.get('reason') or 'NOT_A_GIT_CHECKOUT'
            return info

        info['available'] = True
        dirty = bool(info.get('dirty'))
        ahead = self._as_int(info.get('ahead'), 0)
        behind = info.get('behind')
        behind = self._as_int(behind, None)

        reason = None
        if dirty:
            reason = 'LOCAL_CHANGES'
        elif ahead > 0:
            reason = 'DIVERGED'
        elif behind == 0:
            reason = 'UP_TO_DATE'
        elif info.get('can_apply') is False:
            reason = info.get('reason') or 'CANNOT_APPLY'

        if reason is not None:
            info['can_apply'] = False
            info['reason'] = reason
            return info

        manifest_version = manifest.get('version') if manifest.get('available') else None
        if manifest_version:
            for key in ('version', 'target_version', 'expected_version', 'available_version'):
                if _version_mismatch(info.get(key), manifest_version):
                    info['can_apply'] = False
                    info['reason'] = 'MANIFEST_VERSION_MISMATCH'
                    return info

        can_apply = info.get('can_apply')
        if can_apply is None:
            can_apply = behind is None or behind > 0
        info['can_apply'] = bool(can_apply)
        if not info['can_apply'] and not info.get('reason'):
            info['reason'] = 'CANNOT_APPLY'
        return info

    def _wiring_error(self):
        if self.updater is None:
            return 'NOT_CONFIGURED'
        if not callable(getattr(self.updater, 'check', None)):
            return 'NOT_CONFIGURED'
        if not callable(getattr(self.updater, 'apply', None)):
            return 'NOT_CONFIGURED'
        if self.runner is None:
            return 'NOT_CONFIGURED'
        return None

    @staticmethod
    def _as_int(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _preflight_message(code, check):
        messages = {
            'LOCAL_CHANGES': '工作区有未提交的改动，已拒绝更新',
            'DIVERGED': '本地分支有领先提交，已拒绝非快进更新',
            'NOT_A_GIT_CHECKOUT': '当前目录不是可更新的 Git 检出',
            'UP_TO_DATE': '已经是最新版本',
            'NOT_CONFIGURED': '更新流程尚未注入完整的执行器',
            'MANIFEST_VERSION_MISMATCH': '更新包 manifest 与远端目标版本不一致，已阻止更新',
        }
        if code in messages:
            return messages[code]
        error = check.get('error')
        if isinstance(error, dict) and error.get('message'):
            return str(error['message'])
        return '更新前置检查未通过'

    # ------------------------------------------------------------------ 阶段执行

    def _run_phases(self, check, context, previous, started):
        backup = None
        manifest = None
        # fetch 一开始就可能改动 HEAD，因此从 fetch 前就标记“检出可能已变化”。
        touched = False
        try:
            self._enter_phase('stop')
            self._run_runner_phase('stop', 'STOP_FAILED', context)
            context['stopped'] = True

            self._enter_phase('backup')
            backup, manifest = self._create_backup(started)
            context.update({'backup_dir': str(backup), 'backup': manifest})
            self._state.update({'backup_dir': str(backup), 'backup': manifest})

            touched = True
            self._enter_phase('fetch')
            self._fetch(context)
            context['checkout_changed'] = self._checkout_changed(context, previous)

            self._enter_phase('install')
            self._run_runner_phase('install', 'INSTALL_FAILED', context)

            self._enter_phase('migrate')
            self._run_runner_phase('migrate', 'MIGRATE_FAILED', context)

            self._enter_phase('start')
            self._start(context)

            self._enter_phase('verify')
            self._verify(context)
            version = self._resolve_version(check, context)

            return self._succeed(
                check=check,
                context=context,
                previous=previous,
                backup=backup,
                manifest=manifest,
                version=version,
                started=started,
            )
        except UpdateFailure as failure:
            return self._rollback_and_persist(
                failure,
                check=check,
                context=context,
                previous=previous,
                backup=backup,
                manifest=manifest,
                touched=touched,
                started=started,
            )
        except Exception as exc:
            failure = UpdateFailure(
                'UPDATE_FAILED',
                _text(exc),
                phase=(self._state or {}).get('phase') or 'verify',
                detail={'exception': exc.__class__.__name__},
            )
            return self._rollback_and_persist(
                failure,
                check=check,
                context=context,
                previous=previous,
                backup=backup,
                manifest=manifest,
                touched=touched,
                started=started,
            )

    def _enter_phase(self, phase):
        state = self._state if isinstance(self._state, dict) else self._default_state()
        self._state = state
        current = state.get('phase')
        if current and current != phase and current in PHASES:
            self._record_event(current, ok=True, at=self.clock())
        state.update({'status': 'running', 'phase': phase})
        self._persist(state)

    def _record_event(self, stage, *, ok, error=None, code=None, message=None,
                      rolled_back=None, at=None):
        """追加一条阶段事件，并把持久化列表裁剪到 EVENTS_LIMIT。"""
        if not isinstance(self._state, dict):
            self._state = self._default_state()
        event = {
            'stage': stage,
            'ok': bool(ok),
            'at': _iso(at if at is not None else self.clock()),
        }
        if code:
            event['code'] = str(code)
        if message:
            event['message'] = str(message)
        if error is not None:
            event['error'] = error
        if rolled_back is not None:
            event['rolled_back'] = bool(rolled_back)
        events = self._state.get('events')
        if not isinstance(events, list):
            events = []
        events.append(event)
        self._state['events'] = events[-EVENTS_LIMIT:]
        return event

    def _mark_failure_rolled_back(self, phase, rolled_back):
        events = self._state.get('events') if isinstance(self._state, dict) else None
        if not isinstance(events, list):
            return
        for event in reversed(events):
            if (
                isinstance(event, dict)
                and event.get('stage') == phase
                and event.get('ok') is False
            ):
                event['rolled_back'] = bool(rolled_back)
                return

    def _run_runner_phase(self, phase, code, context):
        if self.runner is None:
            raise UpdateFailure('NOT_CONFIGURED', f'未配置 {phase} 阶段执行器', phase=phase)
        try:
            result = self._invoke(self.runner, phase, context)
        except UpdateFailure:
            raise
        except Exception as exc:
            raise UpdateFailure(
                code,
                _text(exc),
                phase=phase,
                detail={'exception': exc.__class__.__name__},
            ) from exc
        self._accept_result(result, code, phase, context)
        return result

    def _fetch(self, context):
        if self.updater is None or not callable(getattr(self.updater, 'apply', None)):
            raise UpdateFailure('NOT_CONFIGURED', '更新器未提供 apply 操作', phase='fetch')
        try:
            result = self._invoke(self.updater.apply)
        except UpdateFailure:
            raise
        except Exception as exc:
            code = _code_of(exc, 'FETCH_FAILED')
            if code not in FETCH_PASSTHROUGH_CODES:
                code = 'FETCH_FAILED'
            raise UpdateFailure(
                code,
                _text(exc),
                phase='fetch',
                detail={'exception': exc.__class__.__name__},
            ) from exc

        if result is False:
            raise UpdateFailure('FETCH_FAILED', '更新器返回失败', phase='fetch')
        if isinstance(result, dict):
            if result.get('error'):
                raise UpdateFailure(
                    'FETCH_FAILED', _error_message(result['error']), phase='fetch'
                )
            context['updated'] = result.get('updated') is not False
            if result.get('previous'):
                context['previous'] = str(result['previous'])
            if result.get('head'):
                context['head'] = str(result['head'])
        else:
            context['updated'] = True

    def _start(self, context):
        if self.restart is not None:
            try:
                result = self._call_flexible(self.restart, context)
            except UpdateFailure:
                raise
            except Exception as exc:
                raise UpdateFailure(
                    'START_FAILED',
                    _text(exc),
                    phase='start',
                    detail={'exception': exc.__class__.__name__},
                ) from exc
        else:
            result = self._run_runner_phase('start', 'START_FAILED', context)
        self._accept_result(result, 'START_FAILED', 'start', context)
        context['started'] = True

    def _verify(self, context):
        if self.health is not None:
            try:
                result = self._call_flexible(self.health, context)
            except UpdateFailure:
                raise
            except Exception as exc:
                raise UpdateFailure(
                    'START_FAILED',
                    _text(exc),
                    phase='verify',
                    detail={'exception': exc.__class__.__name__},
                ) from exc
        else:
            result = self._run_runner_phase('verify', 'START_FAILED', context)
        self._accept_result(result, 'START_FAILED', 'verify', context)
        return result

    def _accept_result(self, result, code, phase, context):
        if result is False:
            raise UpdateFailure(code, f'{phase} 阶段返回失败', phase=phase)
        if not isinstance(result, dict):
            return
        if result.get('error'):
            raise UpdateFailure(code, _error_message(result['error']), phase=phase)
        if result.get('ok') is False:
            raise UpdateFailure(code, f'{phase} 阶段返回未就绪', phase=phase)
        if result.get('ready') is False:
            raise UpdateFailure(code, f'{phase} 阶段未就绪', phase=phase)
        state = result.get('state') or result.get('status')
        if isinstance(state, str) and state.lower() in UNHEALTHY_STATES:
            raise UpdateFailure(code, f'{phase} 阶段状态为 {state}', phase=phase)
        if result.get('head'):
            context['head'] = str(result['head'])
        version = result.get('version') or result.get('app_version')
        if version is not None and str(version).strip():
            context['reported_version'] = str(version).strip()
        if result.get('start_token'):
            context['start_token'] = str(result['start_token'])
        if result.get('pid') is not None:
            context['pid'] = result['pid']

    def _resolve_version(self, check, context):
        expected = None
        for key in ('version', 'target_version', 'expected_version', 'available_version'):
            value = check.get(key)
            if value is not None and str(value).strip():
                expected = str(value).strip()
                break
        if isinstance(self.version, str) and self.version.strip():
            expected = expected or self.version.strip()

        manifest = self.manifest()
        manifest_version = manifest.get('version') if manifest.get('available') else None

        reported = context.get('reported_version')
        provided = None
        if callable(self.version):
            try:
                value = self._call_flexible(self.version, context)
            except UpdateFailure:
                raise
            except Exception as exc:
                raise UpdateFailure(
                    'VERSION_MISMATCH',
                    f'无法读取已部署版本：{_text(exc)}',
                    phase='verify',
                ) from exc
            if isinstance(value, dict):
                value = value.get('version') or value.get('app_version')
            if value is not None and str(value).strip():
                provided = str(value).strip()

        values = {}
        if expected:
            values['expected'] = expected
        if reported:
            values['reported'] = reported
        if provided:
            values['provided'] = provided
        if manifest_version:
            values['manifest'] = manifest_version
        if len({_version_key(value) for value in values.values()}) > 1:
            detail = '，'.join(f'{key}={value}' for key, value in values.items())
            raise UpdateFailure(
                'VERSION_MISMATCH',
                f'版本不一致：{detail}',
                phase='verify',
                detail=values,
            )
        return provided or reported or expected or manifest_version

    # ------------------------------------------------------------------ 成功后持久化

    def _succeed(self, *, check, context, previous, backup, manifest, version, started):
        finished = float(self.clock())
        head = context.get('head') or check.get('head')
        if not head:
            head = self._status_head()
        previous = context.get('previous') or previous or check.get('head')
        updated = bool(context.get('updated', True))
        self._record_event('verify', ok=True, at=finished)
        self._record_event('succeeded', ok=True, at=finished)
        self._state.update({
            'status': 'succeeded',
            'phase': 'verify',
            'failed_phase': None,
            'rolled_back': False,
            'error': None,
            'error_code': None,
            'previous': previous,
            'head': head,
            'version': version,
            'started_at': _iso(started),
            'finished_at': _iso(finished),
            'updated_at': _iso(finished),
            'backup_dir': str(backup) if backup is not None else None,
            'backup': manifest,
            'updated': updated,
        })
        self._persist(self._state)
        return {**self._state, 'updated': updated}

    # ------------------------------------------------------------------ 回滚

    def _rollback_and_persist(
        self,
        failure,
        *,
        check,
        context,
        previous,
        backup,
        manifest,
        touched,
        started,
    ):
        finished = float(self.clock())
        details = {
            'checkout': 'not_modified',
            'data': 'not_modified',
            'configs': 'not_modified',
            'restart': 'not_needed',
            'errors': [],
        }
        rollback_errors = []

        if touched:
            try:
                self._restore_checkout(previous, context, failure)
                details['checkout'] = 'restored'
            except Exception as exc:
                details['checkout'] = 'failed'
                payload = _exception_payload(exc, 'CHECKOUT_RESTORE_FAILED')
                rollback_errors.append(payload)
                details['errors'].append(payload)

        if backup is not None and manifest:
            for key, target in (('data', self.data_dir), ('configs', self.configs_dir)):
                if not manifest.get(key):
                    continue
                source = Path(backup) / key
                if not source.is_dir():
                    payload = {
                        'code': 'BACKUP_MISSING',
                        'message': f'备份缺少 {key} 目录：{source}',
                    }
                    details[key] = 'backup_missing'
                    rollback_errors.append(payload)
                    details['errors'].append(payload)
                    continue
                try:
                    self._replace_dir(source, target)
                    details[key] = 'restored'
                except Exception as exc:
                    details[key] = 'failed'
                    payload = _exception_payload(exc, f'{key.upper()}_RESTORE_FAILED')
                    rollback_errors.append(payload)
                    details['errors'].append(payload)

        if context.get('stopped'):
            if self.restart is None:
                payload = {
                    'code': 'ROLLBACK_START_UNAVAILABLE',
                    'message': '回滚完成但没有重启回调，机器人仍处于停止状态',
                }
                details['restart'] = 'unavailable'
                rollback_errors.append(payload)
                details['errors'].append(payload)
            else:
                try:
                    result = self._call_flexible(self.restart, context)
                    self._accept_result(result, 'ROLLBACK_START_FAILED', 'rollback', context)
                    details['restart'] = 'started'
                except Exception as exc:
                    details['restart'] = 'failed'
                    payload = _exception_payload(exc, 'ROLLBACK_START_FAILED')
                    rollback_errors.append(payload)
                    details['errors'].append(payload)

        state = self._state or self._base_state(check, started)
        if rollback_errors:
            error = {
                'code': 'ROLLBACK_FAILED',
                'message': '回滚未完全成功：' + '；'.join(
                    item['message'] for item in rollback_errors
                ),
                'phase': failure.phase,
                'cause': _failure_payload(failure),
            }
            status = 'rollback_failed'
            rolled_back = False
            error_code = 'ROLLBACK_FAILED'
        else:
            error = _failure_payload(failure)
            status = 'rolled_back'
            rolled_back = True
            error_code = failure.code

        if details['checkout'] == 'restored':
            head = previous
        else:
            head = context.get('head') or state.get('head')
        self._state = state
        failed_phase = failure.phase or state.get('phase') or 'rollback'
        self._record_event(
            failed_phase,
            ok=False,
            code=failure.code,
            message=failure.message,
            error=_failure_payload(failure),
            at=finished,
        )
        self._record_event(
            'rollback',
            ok=not rollback_errors,
            code='ROLLBACK_FAILED' if rollback_errors else None,
            message=error.get('message') if rollback_errors else None,
            rolled_back=rolled_back,
            at=finished,
        )
        self._mark_failure_rolled_back(failed_phase, rolled_back)
        state.update({
            'status': status,
            'phase': failure.phase or state.get('phase') or 'rollback',
            'failed_phase': failure.phase,
            'rolled_back': rolled_back,
            'error': error,
            'error_code': error_code,
            'previous': previous or context.get('previous'),
            'head': head,
            'version': context.get('version'),
            'finished_at': _iso(finished),
            'updated_at': _iso(finished),
            'backup_dir': (
                str(backup) if backup is not None
                else state.get('backup_dir')
            ),
            'backup': manifest if manifest is not None else state.get('backup'),
            'rollback': details,
            'updated': False,
        })
        if backup is None and not state.get('backup_dir'):
            detail = failure.detail if isinstance(failure.detail, dict) else {}
            partial = detail.get('backup_dir')
            if partial:
                state['backup_dir'] = partial
        self._persist(state)
        self._state = state
        return dict(state)

    def _restore_checkout(self, previous, context, failure):
        rollback_context = dict(context)
        rollback_context.update({
            'rollback': True,
            'reason': failure.code,
            'failed_phase': failure.phase,
        })

        hook = None
        for name in ('rollback', 'restore', 'reset'):
            candidate = getattr(self.updater, name, None)
            if callable(candidate):
                hook = candidate
                break
        if hook is not None:
            result = self._call_with_optional_arg(hook, previous)
        elif self.runner is not None:
            result = self._invoke(self.runner, 'rollback', rollback_context)
        else:
            raise UpdateFailure('ROLLBACK_FAILED', '没有可用的检出恢复操作', phase='rollback')

        if result is False:
            raise UpdateFailure('ROLLBACK_FAILED', '检出的回滚操作返回失败', phase='rollback')
        if isinstance(result, dict):
            if result.get('error'):
                raise UpdateFailure(
                    'ROLLBACK_FAILED', _error_message(result['error']), phase='rollback'
                )
            if result.get('ok') is False:
                raise UpdateFailure('ROLLBACK_FAILED', '检出的回滚操作未成功', phase='rollback')

    # ------------------------------------------------------------------ 备份与恢复

    def _create_backup(self, now):
        try:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            _chmod(self.backup_dir, 0o700)
        except OSError as exc:
            raise UpdateFailure(
                'BACKUP_FAILED',
                f'无法创建备份目录：{_text(exc)}',
                phase='backup',
            ) from exc

        stamp = _stamp(now)
        base = self.backup_dir / f'update-{stamp}'
        counter = 1
        while True:
            try:
                base.mkdir(mode=0o700)
                break
            except FileExistsError:
                base = self.backup_dir / f'update-{stamp}-{counter}'
                counter += 1
            except OSError as exc:
                raise UpdateFailure(
                    'BACKUP_FAILED',
                    f'无法创建备份目录：{_text(exc)}',
                    phase='backup',
                ) from exc

        manifest = {
            'path': str(base),
            'created_at': _iso(now),
            'data': False,
            'configs': False,
        }
        try:
            for key, source in (('data', self.data_dir), ('configs', self.configs_dir)):
                if not source.exists():
                    continue
                if not source.is_dir():
                    raise OSError(f'{source} 不是目录')
                shutil.copytree(
                    source,
                    base / key,
                    symlinks=True,
                    ignore=self._backup_ignore(),
                )
                manifest[key] = True
        except Exception as exc:
            raise UpdateFailure(
                'BACKUP_FAILED',
                f'备份失败：{_text(exc)}',
                phase='backup',
                detail={'backup_dir': str(base), 'manifest': manifest},
            ) from exc
        return base, manifest

    def _backup_ignore(self):
        try:
            backup = self.backup_dir.resolve()
        except OSError:
            backup = self.backup_dir

        def ignore(directory, names):
            skipped = []
            for name in names:
                candidate = Path(directory) / name
                try:
                    resolved = candidate.resolve()
                except OSError:
                    resolved = candidate
                if resolved == backup or backup in resolved.parents:
                    skipped.append(name)
            return skipped

        return ignore

    def _replace_dir(self, source, target):
        token = f'{time.time_ns()}-{os.getpid()}'
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f'.{target.name}.restore-{token}')
        previous = target.with_name(f'.{target.name}.before-rollback-{token}')
        _remove_path(staging)
        _remove_path(previous)

        shutil.copytree(source, staging, symlinks=True)
        moved = False
        try:
            if target.exists() or target.is_symlink():
                target.rename(previous)
                moved = True
            staging.rename(target)
        except Exception:
            if moved and not (target.exists() or target.is_symlink()):
                try:
                    previous.rename(target)
                except OSError:
                    pass
            _remove_path(staging)
            raise
        if moved:
            try:
                _remove_path(previous)
            except OSError:
                pass

    # ------------------------------------------------------------------ 状态持久化

    @staticmethod
    def _default_state():
        return {
            'status': 'idle',
            'phase': None,
            'failed_phase': None,
            'rolled_back': False,
            'error': None,
            'error_code': None,
            'previous': None,
            'head': None,
            'version': None,
            'started_at': None,
            'finished_at': None,
            'updated_at': None,
            'backup_dir': None,
            'backup': None,
            'updated': False,
            'events': [],
        }

    def _base_state(self, check, started):
        previous_events = []
        try:
            stored = self._load_state().get('events')
            if isinstance(stored, list):
                previous_events = stored[-EVENTS_LIMIT:]
        except Exception:  # 状态损坏不应阻断一次新的更新
            previous_events = []
        return {
            **self._default_state(),
            'status': 'running',
            'phase': 'preflight',
            'previous': check.get('head'),
            'head': check.get('head'),
            'started_at': _iso(started),
            'events': previous_events,
        }

    def _load_state(self):
        try:
            text = self.state_path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return self._default_state()
        except OSError as exc:
            return {
                **self._default_state(),
                'state_error': {
                    'code': 'STATE_UNREADABLE',
                    'message': _text(exc),
                },
            }
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            return {
                **self._default_state(),
                'state_error': {
                    'code': 'STATE_INVALID',
                    'message': _text(exc),
                },
            }
        if not isinstance(data, dict):
            return {
                **self._default_state(),
                'state_error': {
                    'code': 'STATE_INVALID',
                    'message': '状态文件不是 JSON 对象',
                },
            }
        state = {**self._default_state(), **data}
        events = state.get('events')
        if not isinstance(events, list):
            events = []
        state['events'] = [
            event for event in events if isinstance(event, dict)
        ][-EVENTS_LIMIT:]
        return state

    def _persist(self, state):
        path = self.state_path
        parent = path.parent
        parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f'.{path.name}.', suffix='.tmp', dir=str(parent)
        )
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
                json.dump(
                    state,
                    handle,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    default=str,
                )
                handle.write('\n')
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            try:
                dir_fd = os.open(parent, os.O_RDONLY)
            except OSError:
                pass
            else:
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except BaseException:
            try:
                temp.unlink()
            except OSError:
                pass
            raise

    # ------------------------------------------------------------------ 协作者适配

    def _context(self, check):
        return {
            'repo': str(self.repo),
            'data_dir': str(self.data_dir),
            'configs_dir': str(self.configs_dir),
            'backup_dir': None,
            'state_path': str(self.state_path),
            'previous': check.get('head'),
            'head': check.get('head'),
            'version': (
                self.version if isinstance(self.version, str)
                else check.get('version')
            ),
            'check': check,
            'updated': False,
            'checkout_changed': False,
        }

    def _checkout_changed(self, context, previous):
        previous = previous or context.get('previous')
        head = context.get('head')
        return bool(previous and head and str(previous) != str(head))

    def _status_head(self):
        status = getattr(self.updater, 'status', None)
        if not callable(status):
            return None
        try:
            info = self._invoke(status)
        except Exception:
            return None
        if isinstance(info, dict) and info.get('head'):
            return str(info['head'])
        return None

    def _availability(self):
        if self.updater is None:
            return False, 'NOT_CONFIGURED'
        status = getattr(self.updater, 'status', None)
        if not callable(status):
            return True, None
        try:
            info = self._invoke(status)
        except Exception as exc:
            return False, _code_of(exc, 'UNAVAILABLE')
        if isinstance(info, dict) and info.get('available') is False:
            return False, info.get('reason') or 'NOT_A_GIT_CHECKOUT'
        return True, None

    def _invoke(self, func, *args):
        result = func(*args)
        if inspect.isawaitable(result):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                result = asyncio.run(result)
            else:
                close = getattr(result, 'close', None)
                if close is not None:
                    close()
                raise UpdateFailure(
                    'ASYNC_CONTEXT',
                    '更新流程必须在工作线程中执行，不能占用事件循环',
                )
        return result

    def _call_flexible(self, func, context):
        """调用 restart/health/version：无参数或以 context 为唯一参数。"""
        try:
            signature = inspect.signature(func)
        except (TypeError, ValueError):
            return self._invoke(func)
        required = [
            parameter for parameter in signature.parameters.values()
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ) and parameter.default is inspect.Parameter.empty
        ]
        if required:
            return self._invoke(func, context)
        return self._invoke(func)

    def _call_with_optional_arg(self, func, arg):
        """调用 updater 的 rollback/restore/reset：兼容 ``hook()`` 与 ``hook(previous)``。"""
        try:
            signature = inspect.signature(func)
        except (TypeError, ValueError):
            return self._invoke(func, arg)
        required = [
            parameter for parameter in signature.parameters.values()
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ) and parameter.default is inspect.Parameter.empty
        ]
        if required:
            return self._invoke(func, arg)
        return self._invoke(func)
