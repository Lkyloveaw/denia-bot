"""提醒存储：校验、CRUD、并发领取、安静时段、重复与失败上限。"""
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reminder_service import (
    ReminderDenied,
    ReminderError,
    ReminderNotFound,
    ReminderService,
)

TZ = ZoneInfo('Asia/Shanghai')


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


def make(tmp_path, **changes):
    now = changes.pop('now', at(2026, 12, 15, 10, 0))
    values = {
        'owner_id': '10001',
        'scope': 'private:10001',
        'text': '喝水',
        'due_at': at(2026, 12, 15, 12, 0),
        'timezone': 'Asia/Shanghai',
        'now': now,
    }
    values.update(changes)
    service = ReminderService(tmp_path / 'reminders.sqlite3')
    return service, service.create(**values)


def test_schema_is_created_once_and_wal_is_enabled(tmp_path):
    service = ReminderService(tmp_path / 'reminders.sqlite3')
    row = service.create(
        owner_id='10001', scope='private:10001', text='喝水',
        due_at=at(2026, 12, 15, 12, 0), now=at(2026, 12, 15, 10, 0))
    assert row['status'] == 'pending'
    assert row['attempts'] == 0
    assert row['due_at_iso'].endswith('+00:00')
    import sqlite3
    db = sqlite3.connect(service.path)
    try:
        assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        assert db.execute('PRAGMA user_version').fetchone()[0] == 1
    finally:
        db.close()


def test_unsupported_schema_version_is_refused(tmp_path):
    import sqlite3
    path = tmp_path / 'reminders.sqlite3'
    db = sqlite3.connect(path)
    db.execute('PRAGMA user_version=99')
    db.close()
    service = ReminderService(path)
    with pytest.raises(ReminderError, match='schema_version'):
        service.list(owner_id='10001')


@pytest.mark.parametrize('changes,message', [
    ({'text': '   '}, '提醒内容不能为空'),
    ({'text': 'x' * 501}, '提醒内容最多 500 字'),
    ({'timezone': 'Mars/Base'}, '时区须为 IANA 名称'),
    ({'timezone': '../etc/passwd'}, '时区须为 IANA 名称'),
    ({'quiet_start': '22:00'}, '安静时段需同时设置开始和结束'),
    ({'quiet_start': '9:00', 'quiet_end': '10:00'}, '安静时段须为 HH:MM'),
    ({'repeat': 'hourly'}, '重复方式须为'),
    ({'due_at': at(2026, 12, 15, 9, 0)}, '提醒时间必须在未来'),
    ({'due_at': 'not-a-time'}, '提醒时间格式无效'),
    ({'scope': 'private:../1'}, '提醒范围须为'),
    ({'owner_id': '0'}, '提醒所有者须为有效账号'),
])
def test_create_validation(tmp_path, changes, message):
    now = at(2026, 12, 15, 10, 0)
    service = ReminderService(tmp_path / 'reminders.sqlite3')
    values = {
        'owner_id': '10001', 'scope': 'private:10001', 'text': '喝水',
        'due_at': at(2026, 12, 15, 12, 0), 'timezone': 'Asia/Shanghai',
        'now': now,
    }
    values.update(changes)
    with pytest.raises(ReminderError, match=message):
        service.create(**values)
    assert service.list(owner_id='10001') == []


def test_naive_iso_due_uses_given_timezone(tmp_path):
    service = ReminderService(tmp_path / 'reminders.sqlite3')
    row = service.create(
        owner_id='10001', scope='private:10001', text='开会',
        due_at='2026-12-15 12:30', timezone='Asia/Shanghai',
        now=at(2026, 12, 15, 10, 0))
    assert row['due_at'] == at(2026, 12, 15, 12, 30)


def test_list_filters_and_owner_isolation(tmp_path):
    service, row = make(tmp_path, quiet_start='22:00', quiet_end='08:00')
    service.create(
        owner_id='10002', scope='group:20001', text='交作业',
        due_at=at(2026, 12, 15, 13, 0), now=at(2026, 12, 15, 10, 0))
    assert [item['id'] for item in service.list(owner_id='10001')] == [row['id']]
    assert len(service.list(owner_id='10002')) == 1
    assert service.list(owner_id='10001', scope='group:20001') == []
    assert [item['id'] for item in service.list(owner_id='10001', status='pending')] == [row['id']]
    assert service.list(owner_id='10001', status='done') == []
    with pytest.raises(ReminderDenied):
        service.list()
    assert len(service.list(admin=True)) == 2


def test_edit_and_cancel_require_owner_but_admin_can_manage_all(tmp_path):
    service, row = make(tmp_path)
    with pytest.raises(ReminderDenied):
        service.edit(row['id'], owner_id='10002', text='偷改')
    with pytest.raises(ReminderDenied):
        service.cancel(row['id'], owner_id='10002')
    edited = service.edit(
        row['id'], owner_id='10001', text='喝水 300ml',
        due_at=at(2026, 12, 15, 12, 30), now=at(2026, 12, 15, 10, 0))
    assert edited['text'] == '喝水 300ml'
    assert edited['due_at'] == at(2026, 12, 15, 12, 30)
    cancelled = service.cancel(row['id'], owner_id='10001')
    assert cancelled['status'] == 'cancelled'
    assert service.cancel(row['id'], owner_id='10001')['status'] == 'cancelled'
    with pytest.raises(ReminderError, match='已结束'):
        service.edit(row['id'], admin=True, text='再改')
    admin_row = service.create(
        owner_id='10002', scope='group:20001', text='群提醒',
        due_at=at(2026, 12, 15, 12, 0), now=at(2026, 12, 15, 10, 0))
    assert service.edit(admin_row['id'], admin=True, text='管理员改')['text'] == '管理员改'
    assert service.cancel(admin_row['id'], admin=True)['status'] == 'cancelled'
    with pytest.raises(ReminderNotFound):
        service.get(9999)


def test_two_services_race_and_only_one_claims(tmp_path):
    path = tmp_path / 'reminders.sqlite3'
    first = ReminderService(path)
    second = ReminderService(path)
    due = at(2026, 12, 15, 12, 0)
    row = first.create(
        owner_id='10001', scope='private:10001', text='喝水',
        due_at=due, now=at(2026, 12, 15, 10, 0))
    barrier = threading.Barrier(2)

    def claim(service):
        barrier.wait(timeout=10)
        return service.claim_due(now=due)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, [first, second]))
    claimed_ids = [item['id'] for batch in results for item in batch]
    assert claimed_ids == [row['id']]
    assert first.claim_due(now=due) == []
    assert second.claim_due(now=due) == []


def test_equal_quiet_bounds_disable_the_window(tmp_path):
    due = at(2026, 12, 15, 23, 0)
    service, row = make(
        tmp_path, due_at=due, quiet_start='23:00', quiet_end='23:00',
        now=at(2026, 12, 15, 21, 0))
    assert service.get(row['id'])['quiet_start'] is None
    assert [item['id'] for item in service.claim_due(now=due)] == [row['id']]


def test_quiet_hours_defer_without_duplicate_sends(tmp_path):
    due = at(2026, 12, 15, 23, 0)
    service, row = make(
        tmp_path, due_at=due, quiet_start='22:00', quiet_end='08:00',
        now=at(2026, 12, 15, 21, 0))
    assert service.claim_due(now=due) == []
    pending = service.get(row['id'])
    assert pending['status'] == 'pending'
    assert pending['due_at'] == at(2026, 12, 16, 8, 0)
    allowed = pending['due_at']
    first = service.claim_due(now=allowed)
    second = service.claim_due(now=allowed)
    assert [item['id'] for item in first] == [row['id']]
    assert second == []
    assert service.get(row['id'])['attempts'] == 0


def test_reschedule_after_quiet_reports_moved_rows(tmp_path):
    due = at(2026, 12, 15, 23, 30)
    service, row = make(
        tmp_path, due_at=due, quiet_start='22:00', quiet_end='08:00',
        now=at(2026, 12, 15, 21, 0))
    assert service.reschedule_after_quiet(now=due) == 1
    assert service.get(row['id'])['due_at'] == at(2026, 12, 16, 8, 0)
    assert service.reschedule_after_quiet(now=due) == 0


def test_repeat_reschedules_after_success(tmp_path):
    due = at(2026, 12, 15, 12, 0)
    service, row = make(
        tmp_path, due_at=due, repeat='daily', now=at(2026, 12, 15, 10, 0))
    assert service.claim_due(now=due)
    done = service.mark_done(row['id'], now=due)
    assert done['status'] == 'pending'
    assert done['due_at'] == at(2026, 12, 16, 12, 0)
    assert done['attempts'] == 0
    assert done['last_error'] == ''

    weekly = service.create(
        owner_id='10001', scope='private:10001', text='周报',
        due_at=due, repeat='weekly', now=at(2026, 12, 15, 10, 0))
    service.claim_due(now=due)
    rescheduled = service.mark_done(weekly['id'], now=due)
    assert rescheduled['due_at'] == at(2026, 12, 22, 12, 0)


def test_quiet_deferral_keeps_repeat_cadence(tmp_path):
    due = at(2026, 12, 15, 23, 0)
    service, row = make(
        tmp_path, due_at=due, repeat='daily',
        quiet_start='22:00', quiet_end='08:00', now=at(2026, 12, 15, 21, 0))
    assert service.claim_due(now=due) == []
    deferred = service.get(row['id'])
    assert deferred['due_at'] == at(2026, 12, 16, 8, 0)
    assert service.claim_due(now=deferred['due_at'])
    done = service.mark_done(row['id'], now=deferred['due_at'])
    assert done['status'] == 'pending'
    assert done['due_at'] == at(2026, 12, 16, 23, 0)


def test_failures_are_capped_and_visible(tmp_path):
    due = at(2026, 12, 15, 12, 0)
    service, row = make(tmp_path, due_at=due, now=at(2026, 12, 15, 10, 0))
    current = due
    for attempt in (1, 2, 3):
        assert [item['id'] for item in service.claim_due(now=current)] == [row['id']]
        failed = service.mark_failed(row['id'], '协议端发送失败', now=current)
        assert failed['attempts'] == attempt
        assert '协议端发送失败' in failed['last_error']
        if attempt < 3:
            assert failed['status'] == 'pending'
            assert failed['due_at'] > current
            current = failed['due_at']
        else:
            assert failed['status'] == 'failed'
    assert service.claim_due(now=current + 100000) == []
    with pytest.raises(ReminderError, match='已结束'):
        service.mark_failed(row['id'], '再试', now=current)


def test_mark_done_is_idempotent_and_rejects_cancelled(tmp_path):
    service, row = make(tmp_path)
    due = row['due_at']
    service.claim_due(now=due)
    done = service.mark_done(row['id'], now=due)
    assert done['status'] == 'done'
    assert service.mark_done(row['id'], now=due)['status'] == 'done'

    other = service.create(
        owner_id='10001', scope='private:10001', text='取消',
        due_at=due, now=at(2026, 12, 15, 10, 0))
    service.cancel(other['id'], owner_id='10001')
    with pytest.raises(ReminderError, match='已结束'):
        service.mark_done(other['id'], now=due)
