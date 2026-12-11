"""Assistant tool permission matrix, destructive guard and API error mapping."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_panel
from assistant import permissions, tools
from assistant.service import AssistantService
from command_policy import event_role

EMPTY_COUNTS = {'queued': 0, 'running': 0, 'done': 0, 'failed': 0, 'cancelled': 0}


@pytest.fixture
def service(tmp_path):
    return AssistantService(tmp_path / 'assistant.sqlite3')


@pytest.fixture
def destructive(monkeypatch):
    calls = []

    def run(args):
        calls.append(args)
        return {'ok': True, 'args': args}

    monkeypatch.setitem(
        tools.REGISTRY,
        'test_destructive',
        {
            'name': 'test_destructive',
            'description': '测试用破坏性工具',
            'parameters': {'type': 'object', 'properties': {}},
            'permission': 'admin',
            'destructive': True,
            'timeout': 5,
            'run': run,
        },
    )
    return calls


def test_authorize_role_hierarchy():
    assert tools.normalize_actor(' Admin ') == 'admin'
    assert tools.normalize_actor('群友') == 'guest'
    assert tools.normalize_actor('超级管理员') == 'superuser'
    assert tools.normalize_actor(None) == 'guest'
    assert tools.normalize_actor(42) == 'guest'
    assert tools.normalize_actor('wizard') == 'guest'
    assert tools.permission_of('status') == 'admin'
    assert tools.permission_of({'permission': 'owner'}) == 'owner'

    tools.authorize('status', 'admin')
    for actor in ('owner', 'superuser', 'master', 'root', '超级管理员', '管理员', 'group_admin'):
        tools.authorize('status', actor)

    for actor in ('guest', 'member', 'user', '群友', '', None, 42, 'wizard'):
        with pytest.raises(PermissionError):
            tools.authorize('status', actor)

    with pytest.raises(tools.UnknownTool):
        tools.authorize('shell', 'superuser')
    with pytest.raises(PermissionError):
        tools.authorize({'permission': 'wizard'}, 'superuser')


def test_execute_status_requires_admin(monkeypatch):
    seen = []

    def run(args):
        seen.append(args)
        return {'ok': True}

    monkeypatch.setitem(tools.REGISTRY['status'], 'run', run)
    with pytest.raises(PermissionError):
        tools.execute('status', {}, actor='guest')
    assert seen == []
    assert tools.execute('status', {}, actor='admin') == {'ok': True}
    assert seen == [{}]


def test_destructive_tool_requires_confirmation(service, destructive):
    with pytest.raises(PermissionError, match='确认'):
        tools.execute('test_destructive', {}, actor='admin')
    assert destructive == []

    assert tools.execute('test_destructive', {}, actor='admin', confirmed=True) == {
        'ok': True,
        'args': {},
    }
    assert destructive == [{}]

    with pytest.raises(PermissionError):
        tools.execute('test_destructive', {}, actor='guest', confirmed=True)

    with pytest.raises(PermissionError, match='确认'):
        service.submit('test_destructive')
    assert service.counts() == EMPTY_COUNTS


def test_submit_rejects_unauthorized_actor(service):
    with pytest.raises(PermissionError):
        service.submit('status', actor='guest')
    with pytest.raises(PermissionError):
        service.submit('status', actor='member')
    assert service.counts() == EMPTY_COUNTS
    assert service.list_tasks() == []


def test_process_next_fails_queued_guest_task(service):
    task = service._store().create_task(
        task_id='guest-task', tool='status', args={}, prompt='', actor='guest'
    )
    assert task['status'] == 'queued'
    failed = service.process_next()
    assert failed['id'] == 'guest-task'
    assert failed['status'] == 'failed'
    assert '权限' in failed['error']
    events = service.events(task_id='guest-task')
    assert [event['stage'] for event in events] == ['queued', 'running', 'failed']
    assert service.counts() == {**EMPTY_COUNTS, 'failed': 1}


def test_panel_call_maps_permission_error_to_403():
    def deny():
        raise PermissionError('无权使用该工具')

    with pytest.raises(HTTPException) as info:
        assistant_panel._call(deny)
    assert info.value.status_code == 403
    assert info.value.detail == '无权使用该工具'

    def deny_silently():
        raise PermissionError()

    with pytest.raises(HTTPException) as info:
        assistant_panel._call(deny_silently)
    assert info.value.status_code == 403
    assert info.value.detail == '没有权限'

    with pytest.raises(HTTPException) as info:
        assistant_panel._call(lambda: tools.get_tool('shell'))
    assert info.value.status_code == 400
    assert '未知工具' in info.value.detail


def _sender_event(user, role, *, private=False):
    return SimpleNamespace(
        get_user_id=lambda: str(user),
        sender=SimpleNamespace(role=role),
        message_type='private' if private else 'group',
    )


def test_event_role_uses_sender_role_and_superusers():
    assert event_role(_sender_event(2000, 'member')) == 'guest'
    assert event_role(_sender_event(2000, 'admin')) == 'admin'
    assert event_role(_sender_event(2000, 'owner')) == 'owner'
    assert event_role(_sender_event(1000, 'member'), superusers={'1000'}) == 'superuser'
    assert event_role(_sender_event(1000, 'owner'), superusers={'1000'}) == 'superuser'
    assert event_role(_sender_event(1000, 'member'), superusers=()) == 'guest'
    assert event_role(SimpleNamespace(
        get_user_id=lambda: '2000', sender={'role': 'admin'}
    )) == 'admin'
    assert event_role(_sender_event(2000, 'wizard')) == 'guest'
    assert event_role(None) == 'guest'


def test_permissions_module_is_the_single_role_source():
    assert permissions.ROLE_LEVELS is tools.ROLE_LEVELS
    assert permissions.normalize_role(' Admin ') == 'admin'
    assert permissions.normalize_role('群友') == 'guest'
    assert permissions.normalize_role('master') == 'owner'
    assert permissions.normalize_role(42) == 'guest'
    assert permissions.normalize_role('wizard') == 'guest'
    assert permissions.event_role(_sender_event(2000, 'admin')) == 'admin'
    assert permissions.event_role(None) == 'guest'


def test_tool_authorization_consumes_event_roles():
    member = permissions.event_role(_sender_event(2000, 'member'))
    admin = permissions.event_role(_sender_event(2000, 'admin'))
    owner = permissions.event_role(_sender_event(2000, 'owner'))
    superuser = permissions.event_role(
        _sender_event(1000, 'member'), superusers={'1000'}
    )
    assert tools.authorize('public_status', member) is None
    with pytest.raises(PermissionError):
        tools.authorize('status', member)
    for role in (admin, owner, superuser):
        assert tools.authorize('status', role) is None
    with pytest.raises(PermissionError):
        tools.authorize('status', 'wizard')
    assert tools.permission_of('public_status') == 'guest'
    assert tools.permission_of('status') == 'admin'


def test_public_status_is_guest_safe(monkeypatch):
    now = time.time()
    monkeypatch.setattr(tools, '_bot_health', lambda: {
        'state': 'ready',
        'connected': True,
        'started_at': now - 60,
        'version': 'V9.9.9',
        'pid': 4242,
    })
    monkeypatch.setattr(tools, '_queue_counts', lambda: {
        **EMPTY_COUNTS,
        'queued': 2,
    })
    result = tools.execute('public_status', {}, actor='guest')
    assert result['connected'] is True
    assert 59 <= result['uptime'] <= 61
    assert result['version'] == 'V9.9.9'
    assert result['queue'] == {**EMPTY_COUNTS, 'queued': 2}
    for forbidden in ('pid', 'process', 'disks', 'path', 'start_token'):
        assert forbidden not in result
    spec = tools.get_tool('public_status')
    assert spec['permission'] == 'guest'
    assert spec['destructive'] is False
    assert spec['timeout'] <= 5


def test_public_status_degrades_without_health(monkeypatch):
    def fail():
        raise OSError('health down')

    monkeypatch.setattr(tools, '_bot_health', fail)
    monkeypatch.setattr(tools, '_queue_counts', lambda: None)
    result = tools.execute('public_status', {}, actor='guest')
    assert result['connected'] is None
    assert result['uptime'] is None
    assert result['queue'] is None
    assert result['version']
