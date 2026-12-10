"""Assistant tool permission matrix, destructive guard and API error mapping."""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_panel
from assistant import tools
from assistant.service import AssistantService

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
