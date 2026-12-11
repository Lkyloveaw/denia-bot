import io
import json
import sys
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schedule_service


def service(tmp_path):
    return schedule_service.ScheduleService(tmp_path)


def local_ts(year, month, day, hour=0, minute=0):
    return datetime(
        year, month, day, hour, minute, tzinfo=schedule_service.DEFAULT_TZ,
    ).timestamp()


def calendar(*events):
    return (
        'BEGIN:VCALENDAR\r\nVERSION:2.0\r\n'
        + '\r\n'.join(events)
        + '\r\nEND:VCALENDAR\r\n'
    )


def vevent(uid, start, end, summary, location=''):
    lines = ['BEGIN:VEVENT', f'UID:{uid}', start, end, f'SUMMARY:{summary}']
    if location:
        lines.append(f'LOCATION:{location}')
    lines.append('END:VEVENT')
    return '\r\n'.join(lines)


def make_xlsx(rows):
    openpyxl = pytest.importorskip('openpyxl', reason='未安装 openpyxl，跳过 Excel 导入测试')
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


# -- ICS import ---------------------------------------------------------

def test_ics_import_unfolds_and_reads_fields(tmp_path):
    svc = service(tmp_path)
    content = calendar(
        'BEGIN:VEVENT\r\n'
        'UID:course-1\r\n'
        'DTSTART;TZID=Asia/Shanghai:20261214T080000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261214T094000\r\n'
        'SUMMARY:高等数\r\n 学\r\n'
        'LOCATION:教学楼\\, A101\r\n'
        'END:VEVENT'
    )
    result = svc.import_ics(content)
    assert result['imported'] == 1
    assert result['updated'] == 0
    event = svc.list_events()[0]
    assert event['title'] == '高等数学'
    assert event['location'] == '教学楼, A101'
    assert event['source'] == 'ics'
    assert event['source_id'] == 'course-1'
    assert event['start_ts'] == local_ts(2026, 12, 14, 8, 0)
    assert event['end_ts'] == local_ts(2026, 12, 14, 9, 40)
    assert event['start'] == '2026-12-14T08:00:00+08:00'
    assert event['start_label'] == '08:00'


def test_ics_all_day_utc_and_default_duration(tmp_path):
    svc = service(tmp_path)
    content = calendar(
        vevent('day', 'DTSTART;VALUE=DATE:20261216', 'DTEND;VALUE=DATE:20261217', '全天活动'),
        vevent('utc', 'DTSTART:20261214T000000Z', 'DTEND:20261214T010000Z', 'UTC 日程'),
        'BEGIN:VEVENT\r\nUID:short\r\nDTSTART;TZID=Asia/Shanghai:20261218T100000\r\n'
        'SUMMARY:默认一小时\r\nEND:VEVENT',
    )
    assert svc.import_ics(content)['imported'] == 3
    by_uid = {event['source_id']: event for event in svc.list_events()}
    assert by_uid['day']['start_ts'] == local_ts(2026, 12, 16)
    assert by_uid['day']['end_ts'] == local_ts(2026, 12, 17)
    assert by_uid['utc']['start'] == '2026-12-14T08:00:00+08:00'
    assert by_uid['short']['end_ts'] - by_uid['short']['start_ts'] == 3600


def test_ics_reimport_updates_by_uid(tmp_path):
    svc = service(tmp_path)
    first = calendar(vevent(
        'same', 'DTSTART;TZID=Asia/Shanghai:20261214T080000',
        'DTEND;TZID=Asia/Shanghai:20261214T090000', '旧标题',
    ))
    second = calendar(vevent(
        'same', 'DTSTART;TZID=Asia/Shanghai:20261214T090000',
        'DTEND;TZID=Asia/Shanghai:20261214T100000', '新标题',
    ))
    assert svc.import_ics(first)['imported'] == 1
    result = svc.import_ics(second)
    assert result == {'imported': 0, 'updated': 1, 'skipped': 0, 'warnings': []}
    events = svc.list_events()
    assert len(events) == 1
    assert events[0]['title'] == '新标题'
    assert events[0]['start_label'] == '09:00'


def test_ics_skips_recurring_with_warning(tmp_path):
    svc = service(tmp_path)
    content = calendar(
        'BEGIN:VEVENT\r\nUID:r1\r\nDTSTART;TZID=Asia/Shanghai:20261214T080000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261214T090000\r\nSUMMARY:重复课\r\n'
        'RRULE:FREQ=WEEKLY\r\nEND:VEVENT',
        vevent('one', 'DTSTART;TZID=Asia/Shanghai:20261215T080000',
               'DTEND;TZID=Asia/Shanghai:20261215T090000', '单次课'),
    )
    result = svc.import_ics(content)
    assert result['imported'] == 1
    assert result['skipped'] == 1
    assert any('RRULE' in warning for warning in result['warnings'])
    assert [event['title'] for event in svc.list_events()] == ['单次课']


@pytest.mark.parametrize(
    'content',
    [
        'BEGIN:VEVENT\r\nDTSTART:garbage\r\nSUMMARY:x\r\nEND:VEVENT',
        'BEGIN:VEVENT\r\nSUMMARY:没有开始\r\nEND:VEVENT',
        'BEGIN:VEVENT\r\nDTSTART;TZID=Asia/Shanghai:20261214T090000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261214T080000\r\nSUMMARY:x\r\nEND:VEVENT',
        'BEGIN:VEVENT\r\nDTSTART;TZID=Asia/Shanghai:20261214T080000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261214T090000\r\nSUMMARY:x\r\n',
        'BEGIN:VEVENT\r\nDTSTART;TZID=Mars/Olympus:20261214T080000\r\n'
        'SUMMARY:x\r\nEND:VEVENT',
        'BEGIN:VEVENT\r\nDTSTART;TZID=Asia/Shanghai:20261214T080000\r\n'
        'DTSTART;TZID=Asia/Shanghai:20261214T090000\r\nSUMMARY:x\r\nEND:VEVENT',
        'BEGIN:VCALENDAR\r\nEND:VCALENDAR',
    ],
)
def test_ics_rejects_malformed(tmp_path, content):
    with pytest.raises(schedule_service.ScheduleImportError):
        service(tmp_path).import_ics(content)


def test_ics_rejects_oversized_and_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_service, 'MAX_ICS_BYTES', 64)
    svc = service(tmp_path)
    with pytest.raises(schedule_service.ScheduleTooLarge) as caught:
        svc.import_ics('x' * 65)
    assert caught.value.status == 413
    with pytest.raises(schedule_service.ScheduleImportError):
        svc.import_ics(b'BEGIN:VEVENT\x00END:VEVENT')


# -- XLSX import --------------------------------------------------------

def test_xlsx_import_and_reimport(tmp_path):
    svc = service(tmp_path)
    content = make_xlsx([
        ['日期', '开始', '结束', '标题', '地点', '提醒'],
        ['2026-12-18', '08:00', '09:40', '大学物理', 'B202', 15],
        ['2026/12/19', '10:00', '11:00', '实验课', '实验楼', 0],
    ])
    result = svc.import_xlsx(content)
    assert result['imported'] == 2
    events = svc.list_events()
    assert [event['title'] for event in events] == ['大学物理', '实验课']
    assert events[0]['remind_minutes'] == 15
    assert events[0]['source'] == 'xlsx'
    assert events[0]['start'] == '2026-12-18T08:00:00+08:00'
    assert all(event['source_id'] for event in events)

    again = svc.import_xlsx(content)
    assert again['imported'] == 0
    assert again['updated'] == 2
    assert len(svc.list_events()) == 2


def test_xlsx_rejects_formulas_and_macros(tmp_path):
    svc = service(tmp_path)
    formula = make_xlsx([
        ['日期', '开始', '结束', '标题'],
        ['2026-12-18', '08:00', '09:00', '=1+1'],
    ])
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_xlsx(formula)
    assert '公式' in str(caught.value)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('xl/vbaProject.bin', b'macro')
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_xlsx(buffer.getvalue())
    assert '宏' in str(caught.value)

    with pytest.raises(schedule_service.ScheduleImportError):
        svc.import_xlsx(b'not a zip file')


def test_xlsx_is_bounded_and_headers_are_strict(tmp_path, monkeypatch):
    svc = service(tmp_path)
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_xlsx(make_xlsx([
            ['日期', '开始', '结束', '备注'],
            ['2026-12-18', '08:00', '09:00', 'x'],
        ]))
    assert '表头' in str(caught.value)

    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_xlsx(make_xlsx([
            ['日期', '开始', '标题'],
            ['2026-12-18', '08:00', '缺少结束'],
        ]))
    assert '缺少表头' in str(caught.value)

    monkeypatch.setattr(schedule_service, 'MAX_XLSX_ROWS', 2)
    with pytest.raises(schedule_service.ScheduleTooLarge) as caught:
        svc.import_xlsx(make_xlsx([
            ['日期', '开始', '结束', '标题'],
            ['2026-12-18', '08:00', '09:00', 'a'],
            ['2026-12-19', '08:00', '09:00', 'b'],
            ['2026-12-20', '08:00', '09:00', 'c'],
        ]))
    assert caught.value.status == 413


# -- manual CRUD --------------------------------------------------------

def test_manual_crud_and_validation(tmp_path):
    svc = service(tmp_path)
    created = svc.create_event({
        'title': '  高等数学  ',
        'start': '2026-12-14T08:00',
        'end': '2026-12-14T09:40',
        'location': 'A101',
        'remind_minutes': 10,
    })
    assert created['title'] == '高等数学'
    assert created['scope'] == 'panel'
    assert created['source'] == 'manual'
    assert created['start'] == '2026-12-14T08:00:00+08:00'
    assert created['reminded'] is False

    updated = svc.update_event(created['id'], {'title': '线性代数', 'remind_minutes': 5})
    assert updated['title'] == '线性代数'
    assert updated['remind_minutes'] == 5
    assert updated['created_at'] == created['created_at']

    svc.delete_event(created['id'])
    assert svc.get_event(created['id']) is None
    with pytest.raises(schedule_service.ScheduleNotFound):
        svc.delete_event(created['id'])
    with pytest.raises(schedule_service.ScheduleNotFound):
        svc.get_event('not-an-id')
    with pytest.raises(schedule_service.ScheduleNotFound):
        svc.update_event('a' * 16, {'title': 'x'})


@pytest.mark.parametrize(
    'payload',
    [
        {'title': '', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00'},
        {'title': 'x', 'start': '2026-12-14T09:00', 'end': '2026-12-14T09:00'},
        {'title': 'x', 'start': '2026-12-14T09:00', 'end': '2026-12-14T08:00'},
        {'title': 'x', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00', 'remind_minutes': -1},
        {'title': 'x', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00', 'remind_minutes': '5'},
        {'title': 'x', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00', 'scope': 'global'},
        {'title': 'x' * 121, 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00'},
        {'title': 'x', 'start': 'not-a-date', 'end': '2026-12-14T09:00'},
    ],
)
def test_manual_rejects_invalid_payload(tmp_path, payload):
    with pytest.raises(schedule_service.ScheduleError):
        service(tmp_path).create_event(payload)


def test_max_events_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_service, 'MAX_EVENTS', 1)
    svc = service(tmp_path)
    svc.create_event({
        'title': 'a', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00',
    })
    with pytest.raises(schedule_service.ScheduleError) as caught:
        svc.create_event({
            'title': 'b', 'start': '2026-12-14T10:00', 'end': '2026-12-14T11:00',
        })
    assert '上限' in str(caught.value)


def test_timezone_offsets_are_normalized(tmp_path):
    svc = service(tmp_path)
    event = svc.create_event({
        'title': 'UTC 输入',
        'start': '2026-12-14T00:00:00+00:00',
        'end': '2026-12-14T01:00:00Z',
    })
    assert event['start'] == '2026-12-14T08:00:00+08:00'
    assert event['end'] == '2026-12-14T09:00:00+08:00'
    assert str(tmp_path) not in json.dumps(svc.list_events(), ensure_ascii=False)


# -- weekly view --------------------------------------------------------

def test_week_groups_days_and_reports_conflicts(tmp_path):
    svc = service(tmp_path)
    first = svc.create_event({
        'title': 'A', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:40',
    })
    second = svc.create_event({
        'title': 'B', 'start': '2026-12-14T09:00', 'end': '2026-12-14T10:00',
    })
    adjacent = svc.create_event({
        'title': 'C', 'start': '2026-12-14T09:40', 'end': '2026-12-14T10:40',
    })
    svc.create_event({
        'title': 'D', 'start': '2026-12-15T08:00', 'end': '2026-12-15T09:00',
    })

    data = svc.week('2026-12-16')
    assert data['week_start'] == '2026-12-14'
    assert data['week_end'] == '2026-12-21'
    assert len(data['days']) == 7
    assert [event['id'] for event in data['days'][0]['events']] == [
        first['id'], second['id'], adjacent['id'],
    ]
    assert [event['id'] for event in data['days'][1]['events']] != []
    assert len(data['conflicts']) == 2
    pairs = {tuple(sorted(conflict['event_ids'])) for conflict in data['conflicts']}
    assert tuple(sorted((first['id'], second['id']))) in pairs
    assert tuple(sorted((second['id'], adjacent['id']))) in pairs
    assert all(conflict['minutes'] > 0 for conflict in data['conflicts'])
    assert len(svc.list_events()) == 4


def test_week_rejects_bad_anchor(tmp_path):
    with pytest.raises(schedule_service.ScheduleError) as caught:
        service(tmp_path).week('not-a-date')
    assert '日期' in str(caught.value)


# -- reminders ----------------------------------------------------------

def test_due_reminder_claim_and_mark_sent(tmp_path):
    svc = service(tmp_path)
    start = local_ts(2026, 12, 14, 8, 0)
    event = svc.create_event({
        'title': '提醒测试',
        'start': start,
        'end': start + 3600,
        'remind_minutes': 30,
    })
    due_at = start - 10 * 60

    assert [item['id'] for item in svc.due_reminders(due_at)] == [event['id']]
    claimed = svc.claim_due_reminders(due_at)
    assert [item['id'] for item in claimed] == [event['id']]
    assert svc.claim_due_reminders(due_at) == []
    assert svc.due_reminders(due_at) == []

    svc.release_reminders([event['id']])
    assert len(svc.claim_due_reminders(due_at)) == 1
    assert svc.mark_reminders_sent([event['id']], due_at) == 1
    assert svc.due_reminders(start - 60) == []
    assert svc.list_events()[0]['reminded'] is True
    assert svc.mark_reminders_sent([event['id']], due_at) == 0


def test_reminder_not_due_before_window_or_after_start(tmp_path):
    svc = service(tmp_path)
    start = local_ts(2026, 12, 14, 8, 0)
    svc.create_event({
        'title': '无提醒', 'start': start, 'end': start + 3600, 'remind_minutes': 0,
    })
    other = svc.create_event({
        'title': '有提醒', 'start': start, 'end': start + 3600, 'remind_minutes': 10,
    })
    assert svc.claim_due_reminders(start - 11 * 60) == []
    assert [item['id'] for item in svc.claim_due_reminders(start - 5 * 60)] == [other['id']]
    svc.mark_reminders_sent([other['id']], start - 5 * 60)
    assert svc.claim_due_reminders(start + 5) == []


def test_reminder_claim_is_atomic_across_threads(tmp_path):
    svc = service(tmp_path)
    start = local_ts(2026, 12, 14, 8, 0)
    event = svc.create_event({
        'title': '并发提醒',
        'start': start,
        'end': start + 3600,
        'remind_minutes': 15,
    })
    due_at = start - 5 * 60
    barrier = threading.Barrier(2)
    results = []

    def claim():
        worker = schedule_service.ScheduleService(tmp_path)
        barrier.wait(timeout=10)
        results.append(worker.claim_due_reminders(due_at))

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    claimed = [item['id'] for batch in results for item in batch]
    assert claimed == [event['id']]
    assert len(set(claimed)) == len(claimed)


def test_updating_start_resets_reminder_state(tmp_path):
    svc = service(tmp_path)
    start = local_ts(2026, 12, 14, 8, 0)
    event = svc.create_event({
        'title': '改期', 'start': start, 'end': start + 3600, 'remind_minutes': 10,
    })
    assert len(svc.claim_due_reminders(start - 5 * 60)) == 1
    svc.mark_reminders_sent([event['id']], start - 5 * 60)
    assert svc.due_reminders(start - 5 * 60) == []

    new_start = start + 86400
    svc.update_event(event['id'], {'start': new_start, 'end': new_start + 3600})
    assert [item['id'] for item in svc.claim_due_reminders(new_start - 5 * 60)] == [event['id']]
