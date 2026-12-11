import hashlib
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


def recurring_vevent(uid, rule, summary='重复课', *, start='20261214T080000',
                     end='20261214T094000', date=False, extra=()):
    params = ';VALUE=DATE' if date else ';TZID=Asia/Shanghai'
    lines = [
        'BEGIN:VEVENT',
        f'UID:{uid}',
        f'DTSTART{params}:{start}',
        f'DTEND{params}:{end}',
        f'SUMMARY:{summary}',
        f'RRULE:{rule}',
        *extra,
        'END:VEVENT',
    ]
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


def make_pdf(lines, *, pages=1):
    """Build a minimal text PDF with Helvetica, using only the stdlib.

    Each string becomes one ``Tj`` line in a Helvetica 12pt content stream.
    Text must stay ASCII so the standard font can encode it.
    """
    chunks = [[] for _ in range(max(1, pages))]
    for index, line in enumerate(lines):
        chunks[index % len(chunks)].append(line)

    def escape(value):
        return str(value).replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')

    objects = []

    def add(body):
        objects.append(body)
        return len(objects)

    catalog_id = add(b'')
    pages_id = add(b'')
    font_id = add(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    page_ids, content_ids = [], []
    for chunk in chunks:
        stream = 'BT /F1 12 Tf 72 720 Td 16 TL\n'
        stream += ''.join(f'({escape(line)}) Tj T*\n' for line in chunk)
        stream += 'ET'
        data = stream.encode('latin-1')
        content_ids.append(add(
            b'<< /Length %d >>\nstream\n' % len(data) + data + b'\nendstream'
        ))
        page_ids.append(add(b''))
    kids = ' '.join(f'{page_id} 0 R' for page_id in page_ids)
    objects[catalog_id - 1] = b'<< /Type /Catalog /Pages %d 0 R >>' % pages_id
    objects[pages_id - 1] = (
        b'<< /Type /Pages /Kids [%s] /Count %d >>' % (kids.encode('ascii'), len(page_ids))
    )
    for page_id, content_id in zip(page_ids, content_ids):
        objects[page_id - 1] = (
            b'<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] '
            b'/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>'
            % (pages_id, font_id, content_id)
        )

    output = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b'%d 0 obj\n' % index + body + b'\nendobj\n'
    xref = len(output)
    output += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    for offset in offsets:
        output += b'%010d 00000 n \n' % offset
    output += (
        b'trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n'
        % (len(objects) + 1, catalog_id, xref)
    )
    return bytes(output)


def pdf_source_id(start_ts, end_ts, title, location):
    return hashlib.sha1(
        f'{start_ts}|{end_ts}|{title}|{location}'.encode('utf-8')
    ).hexdigest()[:20]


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


def test_ics_weekly_byday_count_expands(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'weekly', 'FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4',
    ))
    result = svc.import_ics(content)
    assert result['imported'] == 4
    assert result['updated'] == 0
    assert result['warnings'] == []
    events = svc.list_events()
    assert [event['start'] for event in events] == [
        '2026-12-14T08:00:00+08:00',
        '2026-12-16T08:00:00+08:00',
        '2026-12-21T08:00:00+08:00',
        '2026-12-23T08:00:00+08:00',
    ]
    assert all(event['end_ts'] - event['start_ts'] == 100 * 60 for event in events)
    source_ids = [event['source_id'] for event in events]
    assert len(set(source_ids)) == 4
    assert all(source_id.startswith('weekly#') for source_id in source_ids)

    again = svc.import_ics(content)
    assert again['imported'] == 0
    assert again['updated'] == 4
    assert [event['source_id'] for event in svc.list_events()] == source_ids


@pytest.mark.parametrize(
    ('count', 'expected'),
    [
        (2, ['2026-12-13T09:00:00+08:00', '2026-12-14T09:00:00+08:00']),
        (3, ['2026-12-13T09:00:00+08:00', '2026-12-14T09:00:00+08:00',
             '2026-12-20T09:00:00+08:00']),
    ],
)
def test_ics_weekly_wkst_keeps_chronological_members(tmp_path, count, expected):
    svc = service(tmp_path)
    # WKST=SU: the Sunday-start week containing DTSTART also contains the
    # following Monday, so COUNT=2 includes that Monday per RFC 5545.
    content = calendar(recurring_vevent(
        'wkst-rfc', f'FREQ=WEEKLY;WKST=SU;BYDAY=SU,MO;COUNT={count}',
        start='20261213T090000', end='20261213T100000',
    ))
    assert svc.import_ics(content)['imported'] == count
    assert [event['start'] for event in svc.list_events()] == expected


def test_ics_daily_interval_until_is_inclusive(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'daily', 'FREQ=DAILY;INTERVAL=2;UNTIL=20261220T000000Z',
        start='20261214T080000', end='20261214T090000',
    ))
    assert svc.import_ics(content)['imported'] == 4
    assert [event['start_ts'] for event in svc.list_events()] == [
        local_ts(2026, 12, 14, 8),
        local_ts(2026, 12, 16, 8),
        local_ts(2026, 12, 18, 8),
        local_ts(2026, 12, 20, 8),
    ]


def test_ics_date_until_is_inclusive(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'date-until', 'FREQ=DAILY;INTERVAL=2;UNTIL=20261220',
        start='20261214T080000', end='20261214T090000',
    ))
    assert svc.import_ics(content)['imported'] == 4
    assert [event['start_ts'] for event in svc.list_events()] == [
        local_ts(2026, 12, 14, 8),
        local_ts(2026, 12, 16, 8),
        local_ts(2026, 12, 18, 8),
        local_ts(2026, 12, 20, 8),
    ]


def test_ics_exdate_removes_and_rdate_adds_instances(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'mixed', 'FREQ=DAILY;COUNT=3',
        start='20261214T080000', end='20261214T090000',
        extra=(
            'EXDATE;TZID=Asia/Shanghai:20261215T080000',
            'RDATE;TZID=Asia/Shanghai:20261218T080000',
        ),
    ))
    assert svc.import_ics(content)['imported'] == 3
    assert [event['start'] for event in svc.list_events()] == [
        '2026-12-14T08:00:00+08:00',
        '2026-12-16T08:00:00+08:00',
        '2026-12-18T08:00:00+08:00',
    ]


def test_ics_date_exdate_does_not_remove_timed_occurrence(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'mismatched-exdate', 'FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4',
        start='20261214T090000', end='20261214T100000',
        extra=('EXDATE;VALUE=DATE:20261216',),
    ))
    assert svc.import_ics(content)['imported'] == 4
    starts = [event['start'] for event in svc.list_events()]
    assert len(starts) == 4
    assert '2026-12-16T09:00:00+08:00' in starts


def test_ics_unbounded_recurrence_is_capped_with_warning(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'unbounded', 'FREQ=DAILY',
        start='20261214T080000', end='20261214T090000',
    ))
    result = svc.import_ics(content)
    assert result['imported'] == 367
    assert result['skipped'] == 1
    warning = ' '.join(result['warnings'])
    assert '366' in warning
    assert '500' in warning
    events = svc.list_events()
    assert len(events) == 367
    assert events[-1]['start_ts'] == local_ts(2027, 12, 15, 8)


def test_ics_huge_interval_is_bounded_without_crashing(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'huge', 'FREQ=DAILY;INTERVAL=9999999999',
        start='20261214T080000', end='20261214T090000',
    ))
    result = svc.import_ics(content)
    assert result['imported'] == 1
    assert any('截断' in warning for warning in result['warnings'])


def test_ics_unsupported_recurrence_is_skipped_with_warning(tmp_path):
    svc = service(tmp_path)
    content = calendar(
        recurring_vevent('monthly', 'FREQ=MONTHLY;BYDAY=MO;COUNT=3', summary='月课'),
        recurring_vevent('setpos', 'FREQ=MONTHLY;BYSETPOS=1;COUNT=3', summary='错课'),
        recurring_vevent('ordinal', 'FREQ=WEEKLY;BYDAY=+1MO;COUNT=2', summary='序号课'),
        vevent('one', 'DTSTART;TZID=Asia/Shanghai:20261215T080000',
               'DTEND;TZID=Asia/Shanghai:20261215T090000', '单次课'),
    )
    result = svc.import_ics(content)
    assert result['imported'] == 1
    assert result['skipped'] == 3
    warnings = ' '.join(result['warnings'])
    assert 'BYDAY' in warnings
    assert 'BYSETPOS' in warnings
    assert '序号' in warnings
    assert [event['title'] for event in svc.list_events()] == ['单次课']


def test_ics_reimport_removes_stale_occurrences_only_for_present_uid(tmp_path):
    svc = service(tmp_path)
    first = calendar(
        recurring_vevent('series-a', 'FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4', summary='A'),
        recurring_vevent('series-b', 'FREQ=WEEKLY;BYDAY=TU;COUNT=2', summary='B'),
    )
    assert svc.import_ics(first)['imported'] == 6
    a_before = sorted(
        (event for event in svc.list_events() if event['title'] == 'A'),
        key=lambda event: event['start_ts'],
    )
    assert len(a_before) == 4
    a_ids = {event['source_id']: event['id'] for event in a_before}

    second = calendar(recurring_vevent(
        'series-a', 'FREQ=WEEKLY;BYDAY=MO,WE;COUNT=2', summary='A2',
    ))
    result = svc.import_ics(second)
    assert result['imported'] == 0
    assert result['updated'] == 2
    events = svc.list_events()
    assert len(events) == 4
    a_after = sorted(
        (event for event in events if event['title'] == 'A2'),
        key=lambda event: event['start_ts'],
    )
    assert len(a_after) == 2
    assert {event['source_id'] for event in a_after} == set(list(a_ids)[:2])
    assert all(event['id'] == a_ids[event['source_id']] for event in a_after)
    assert [event['title'] for event in events if event['title'] == 'B'] == ['B', 'B']


def test_ics_all_day_weekly_recurrence_stays_all_day(tmp_path):
    svc = service(tmp_path)
    content = calendar(recurring_vevent(
        'allday', 'FREQ=WEEKLY;COUNT=3', summary='全天课',
        start='20261214', end='20261215', date=True,
        extra=('EXDATE;VALUE=DATE:20261221',),
    ))
    result = svc.import_ics(content)
    assert result['imported'] == 2
    events = svc.list_events()
    assert [event['start'] for event in events] == [
        '2026-12-14T00:00:00+08:00',
        '2026-12-28T00:00:00+08:00',
    ]
    assert all(event['end_ts'] - event['start_ts'] == 86400 for event in events)


def test_ics_skips_recurring_with_warning(tmp_path):
    svc = service(tmp_path)
    content = calendar(
        recurring_vevent('r1', 'FREQ=WEEKLY;BYDAY=MO;COUNT=2', summary='重复课'),
        recurring_vevent('r2', 'FREQ=MONTHLY;BYDAY=MO;COUNT=2', summary='不支持'),
        vevent('one', 'DTSTART;TZID=Asia/Shanghai:20261215T080000',
               'DTEND;TZID=Asia/Shanghai:20261215T090000', '单次课'),
    )
    result = svc.import_ics(content)
    assert result['imported'] == 3
    assert result['skipped'] == 1
    assert any('RRULE' in warning for warning in result['warnings'])
    assert len(svc.list_events()) == 3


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
        'BEGIN:VEVENT\r\nDTSTART;TZID=Asia/Shanghai:99991231T080000\r\n'
        'SUMMARY:x\r\nRRULE:FREQ=DAILY\r\nEND:VEVENT',
        'BEGIN:VCALENDAR\r\nEND:VCALENDAR',
    ],
)
def test_ics_rejects_malformed(tmp_path, content):
    with pytest.raises(schedule_service.ScheduleImportError):
        service(tmp_path).import_ics(content)


@pytest.mark.parametrize(
    ('rule', 'fragment'),
    [
        ('FREQ=HOURLY', '频率'),
        ('FREQ=DAILY;COUNT=501', 'COUNT'),
        ('FREQ=DAILY;UNTIL=nope', 'UNTIL'),
        ('FREQ=DAILY;COUNT=2;UNTIL=20261220T080000', 'COUNT'),
        ('FREQ=DAILY;COUNT=99999999999', 'COUNT'),
        ('FREQ=DAILY;INTERVAL=99999999999', 'INTERVAL'),
    ],
)
def test_ics_rejects_invalid_rrule_explicitly(tmp_path, rule, fragment):
    content = calendar(recurring_vevent('bad-rule', rule))
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        service(tmp_path).import_ics(content)
    assert fragment in str(caught.value)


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


# -- PDF import ---------------------------------------------------------

def pdf_service(tmp_path):
    pytest.importorskip('pypdf', reason='未安装 pypdf，跳过 PDF 导入测试')
    return service(tmp_path)


def test_pdf_import_parses_strict_text_lines(tmp_path):
    svc = pdf_service(tmp_path)
    content = make_pdf([
        '2026-12-14 08:00 09:40 Advanced Math | Room A101',
        '2026/12/15 10:00 11:30 Physics Lab  Room B202',
    ])
    result = svc.import_pdf(content)

    assert result['imported'] == 2
    assert result['updated'] == 0
    assert result['warnings'] == []
    events = svc.list_events()
    assert [event['title'] for event in events] == ['Advanced Math', 'Physics Lab']
    assert [event['location'] for event in events] == ['Room A101', 'Room B202']
    assert all(event['source'] == 'pdf' for event in events)
    assert [event['start_ts'] for event in events] == [
        local_ts(2026, 12, 14, 8), local_ts(2026, 12, 15, 10),
    ]
    assert [event['end_ts'] for event in events] == [
        local_ts(2026, 12, 14, 9, 40), local_ts(2026, 12, 15, 11, 30),
    ]
    assert [event['source_id'] for event in events] == [
        pdf_source_id(
            local_ts(2026, 12, 14, 8), local_ts(2026, 12, 14, 9, 40),
            'Advanced Math', 'Room A101',
        ),
        pdf_source_id(
            local_ts(2026, 12, 15, 10), local_ts(2026, 12, 15, 11, 30),
            'Physics Lab', 'Room B202',
        ),
    ]
    assert all(event['remind_minutes'] == 0 for event in events)


def test_pdf_reimport_updates_by_source_id(tmp_path):
    svc = pdf_service(tmp_path)
    content = make_pdf([
        '2026-12-14 08:00 09:40 Advanced Math | Room A101',
        '2026-12-15 10:00 11:30 Physics Lab',
    ])
    assert svc.import_pdf(content)['imported'] == 2
    first_ids = [event['source_id'] for event in svc.list_events()]

    again = svc.import_pdf(content)
    assert again['imported'] == 0
    assert again['updated'] == 2
    events = svc.list_events()
    assert len(events) == 2
    assert [event['source_id'] for event in events] == first_ids


def test_pdf_header_is_ignored_and_bad_line_warns(tmp_path):
    svc = pdf_service(tmp_path)
    content = make_pdf([
        'Date Start End Title Location',
        '2026-12-14 08:00 09:40 Advanced Math | Room A101',
        '2026-12-15 10:00 09:00 Reversed times',
    ])
    result = svc.import_pdf(content)

    assert result['imported'] == 1
    assert result['warnings'] == ['已跳过 1 行无法识别的 PDF 文本']
    events = svc.list_events()
    assert [event['title'] for event in events] == ['Advanced Math']
    assert all(event['title'] != 'Date Start End Title Location' for event in events)


def test_pdf_without_parsable_lines_is_actionable(tmp_path):
    svc = pdf_service(tmp_path)
    content = make_pdf(['Timetable for Spring 2026', 'Page 1 of 2'])
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_pdf(content)
    message = str(caught.value)
    assert '每行' in message
    assert '扫描' in message


def test_pdf_page_limit_and_encryption_are_rejected(tmp_path, monkeypatch):
    svc = pdf_service(tmp_path)
    pypdf = pytest.importorskip('pypdf', reason='未安装 pypdf，跳过 PDF 导入测试')
    content = make_pdf(['2026-12-14 08:00 09:40 Advanced Math'], pages=2)

    monkeypatch.setattr(schedule_service, 'MAX_PDF_PAGES', 1)
    with pytest.raises(schedule_service.ScheduleTooLarge) as caught:
        svc.import_pdf(content)
    assert caught.value.status == 413
    monkeypatch.setattr(schedule_service, 'MAX_PDF_PAGES', 20)

    writer = pypdf.PdfWriter()
    writer.append(pypdf.PdfReader(io.BytesIO(content)))
    writer.encrypt('secret')
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(schedule_service.ScheduleImportError) as caught:
        svc.import_pdf(buffer.getvalue())
    assert '加密' in str(caught.value)


def test_pdf_unavailable_without_pypdf(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_service, '_pypdf', None)
    pdf = next(
        item for item in schedule_service.format_availability() if item['format'] == 'pdf'
    )
    assert pdf['available'] is False
    assert 'pypdf' in pdf['reason']
    with pytest.raises(schedule_service.ScheduleUnavailable) as caught:
        service(tmp_path).import_pdf(make_pdf(['2026-12-14 08:00 09:40 Advanced Math']))
    assert caught.value.status == 503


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
