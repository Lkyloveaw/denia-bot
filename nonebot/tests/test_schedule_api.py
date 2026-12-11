import io
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schedule_panel
import schedule_service

TOKEN = 'panel-test-token'
AUTH = {'x-test-auth': TOKEN}
MUTATE = {'x-test-auth': TOKEN, 'x-test-csrf': TOKEN}


def make_app(root):
    app = FastAPI()

    def authorized(req):
        if req.headers.get('x-test-auth') != TOKEN:
            raise HTTPException(401, '请登录')

    def mutate(req):
        authorized(req)
        if req.headers.get('x-test-csrf') != TOKEN:
            raise HTTPException(403, '请求来源无效')

    schedule_panel.register(app, authorized=authorized, mutate=mutate, root=root)
    return app


def create_event(client, title='高等数学', start='2026-12-14T08:00',
                 end='2026-12-14T09:40', **extra):
    body = {'title': title, 'start': start, 'end': end, **extra}
    return client.post('/api/schedule', json=body, headers=MUTATE)


def calendar():
    return (
        'BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:api-1\r\n'
        'DTSTART;TZID=Asia/Shanghai:20261215T080000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261215T093000\r\n'
        'SUMMARY:线性代数\r\nLOCATION:教二\\,201\r\n'
        'END:VEVENT\r\nEND:VCALENDAR\r\n'
    ).encode('utf-8')


def recurring_calendar():
    return (
        'BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:api-series\r\n'
        'DTSTART;TZID=Asia/Shanghai:20261215T080000\r\n'
        'DTEND;TZID=Asia/Shanghai:20261215T090000\r\n'
        'SUMMARY:线性代数\r\n'
        'RRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=3\r\n'
        'END:VEVENT\r\nEND:VCALENDAR\r\n'
    ).encode('utf-8')


def make_xlsx():
    openpyxl = pytest.importorskip('openpyxl', reason='未安装 openpyxl，跳过 Excel API 测试')
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(['日期', '开始', '结束', '标题', '提醒'])
    sheet.append(['2026-12-18', '08:00', '09:40', '大学物理', 10])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_schedule_api_requires_login_and_csrf(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get('/api/schedule').status_code == 401
        assert client.get('/api/schedule/week').status_code == 401

        body = {'title': 'x', 'start': '2026-12-14T08:00', 'end': '2026-12-14T09:00'}
        assert client.post('/api/schedule', json=body).status_code == 401
        assert client.post('/api/schedule', json=body, headers=AUTH).status_code == 403
        assert client.post(
            '/api/schedule/import', content=calendar(), headers=AUTH,
        ).status_code == 403
        assert client.post('/api/schedule/' + 'a' * 16 + '/delete', headers=AUTH).status_code == 403


def test_schedule_crud_and_week(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        created = create_event(client, location='A101', remind_minutes=10)
        assert created.status_code == 200, created.text
        event = created.json()['event']
        assert event['title'] == '高等数学'
        assert event['source'] == 'manual'
        assert event['scope'] == 'panel'
        assert event['start'] == '2026-12-14T08:00:00+08:00'
        assert str(tmp_path) not in created.text

        listed = client.get('/api/schedule', headers=AUTH)
        assert listed.status_code == 200
        body = listed.json()
        assert [item['id'] for item in body['events']] == [event['id']]
        assert body['timezone'] == 'Asia/Shanghai'
        assert str(tmp_path) not in listed.text
        formats = {item['format']: item for item in body['formats']}
        assert formats['ics']['available'] is True
        assert formats['manual']['available'] is True
        assert formats['pdf']['label'] == 'PDF（.pdf，按文本行解析）'
        assert formats['pdf']['available'] is (schedule_service._pypdf is not None)
        if not formats['pdf']['available']:
            assert 'pypdf' in formats['pdf']['reason']

        updated = client.post(
            '/api/schedule',
            json={'id': event['id'], 'title': '线性代数', 'remind_minutes': 5},
            headers=MUTATE,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()['event']['title'] == '线性代数'
        assert updated.json()['event']['remind_minutes'] == 5

        overlap = create_event(client, title='冲突日程', start='2026-12-14T09:00',
                               end='2026-12-14T10:00')
        assert overlap.status_code == 200

        week = client.get('/api/schedule/week?anchor=2026-12-16', headers=AUTH)
        assert week.status_code == 200
        data = week.json()
        assert data['week_start'] == '2026-12-14'
        assert len(data['days']) == 7
        assert data['days'][0]['label'] == '周一'
        assert len(data['days'][0]['events']) == 2
        assert len(data['conflicts']) == 1
        assert set(data['conflicts'][0]['event_ids']) == {event['id'], overlap.json()['event']['id']}

        deleted = client.post(f"/api/schedule/{event['id']}/delete", headers=MUTATE)
        assert deleted.status_code == 200
        assert deleted.json() == {'ok': True}
        assert client.post(
            f"/api/schedule/{event['id']}/delete", headers=MUTATE,
        ).status_code == 404
        assert client.post(
            '/api/schedule/' + 'a' * 16 + '/delete', headers=MUTATE,
        ).status_code == 404
        assert client.post('/api/schedule/not-an-id/delete', headers=MUTATE).status_code == 404


def test_schedule_validation_errors_are_chinese(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        empty = create_event(client, title='')
        assert empty.status_code == 400
        assert '标题' in empty.json()['detail']

        reversed_time = create_event(
            client, start='2026-12-14T09:00', end='2026-12-14T08:00',
        )
        assert reversed_time.status_code == 400
        assert '结束时间' in reversed_time.json()['detail']

        bad_scope = create_event(client, scope='global')
        assert bad_scope.status_code == 400
        assert '范围' in bad_scope.json()['detail']

        bad_json = client.post(
            '/api/schedule', content=b'{', headers={**MUTATE, 'Content-Type': 'application/json'},
        )
        assert bad_json.status_code == 400
        assert '请求格式无效' in bad_json.json()['detail']

        bad_anchor = client.get('/api/schedule/week?anchor=nope', headers=AUTH)
        assert bad_anchor.status_code == 400
        assert '日期' in bad_anchor.json()['detail']


def test_ics_multipart_import_and_reimport(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import',
            files={'file': ('课表.ics', calendar(), 'text/calendar')},
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['format'] == 'ics'
        assert body['imported'] == 1
        assert body['updated'] == 0
        assert str(tmp_path) not in response.text

        events = client.get('/api/schedule', headers=AUTH).json()['events']
        assert len(events) == 1
        assert events[0]['title'] == '线性代数'
        assert events[0]['source'] == 'ics'
        assert events[0]['location'] == '教二,201'

        again = client.post(
            '/api/schedule/import',
            files={'file': ('课表.ics', calendar(), 'text/calendar')},
            headers=MUTATE,
        )
        assert again.status_code == 200
        assert again.json()['imported'] == 0
        assert again.json()['updated'] == 1


def test_ics_recurring_import_api(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import',
            files={'file': ('课表.ics', recurring_calendar(), 'text/calendar')},
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['format'] == 'ics'
        assert body['imported'] == 3
        events = client.get('/api/schedule', headers=AUTH).json()['events']
        assert [event['start'] for event in events] == [
            '2026-12-15T08:00:00+08:00',
            '2026-12-22T08:00:00+08:00',
            '2026-12-29T08:00:00+08:00',
        ]


def test_raw_body_import_and_scope(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import?format=ics&scope=private:10001&name=课表.ics',
            content=calendar(),
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        event = client.get('/api/schedule', headers=AUTH).json()['events'][0]
        assert event['scope'] == 'private:10001'


def test_xlsx_multipart_import(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import',
            files={'file': (
                '课表.xlsx',
                make_xlsx(),
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )},
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        assert response.json()['imported'] == 1
        event = client.get('/api/schedule', headers=AUTH).json()['events'][0]
        assert event['title'] == '大学物理'
        assert event['remind_minutes'] == 10
        assert event['source'] == 'xlsx'


def test_pdf_multipart_import(tmp_path):
    pytest.importorskip('pypdf', reason='未安装 pypdf，跳过 PDF API 测试')
    from test_schedule_service import make_pdf

    content = make_pdf(['2026-12-14 08:00 09:40 Advanced Math | Room A101'])
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import',
            files={'file': ('课表.pdf', content, 'application/pdf')},
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['format'] == 'pdf'
        assert body['imported'] == 1
        assert body['updated'] == 0
        event = client.get('/api/schedule', headers=AUTH).json()['events'][0]
        assert event['title'] == 'Advanced Math'
        assert event['location'] == 'Room A101'
        assert event['source'] == 'pdf'
        assert str(tmp_path) not in response.text


def test_import_rejects_invalid_pdf_unknown_missing_and_malformed(tmp_path):
    pytest.importorskip('pypdf', reason='未安装 pypdf，跳过 PDF API 测试')
    with TestClient(make_app(tmp_path)) as client:
        pdf = client.post(
            '/api/schedule/import',
            files={'file': ('课表.pdf', b'%PDF-1.7', 'application/pdf')},
            headers=MUTATE,
        )
        assert pdf.status_code == 400
        detail = pdf.json()['detail']
        assert 'PDF' in detail
        assert '无效' in detail or '无法' in detail

        unknown = client.post(
            '/api/schedule/import',
            files={'file': ('课表.txt', b'hello', 'text/plain')},
            headers=MUTATE,
        )
        assert unknown.status_code == 415

        missing = client.post('/api/schedule/import', data={'scope': 'panel'}, headers=MUTATE)
        assert missing.status_code == 400
        assert '文件' in missing.json()['detail']

        malformed = client.post(
            '/api/schedule/import',
            files={'file': ('bad.ics', b'BEGIN:VCALENDAR\r\nEND:VCALENDAR', 'text/calendar')},
            headers=MUTATE,
        )
        assert malformed.status_code == 400
        assert malformed.json()['detail']


def test_upload_size_limit_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_service, 'MAX_UPLOAD_BYTES', 32)
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/schedule/import',
            files={'file': ('big.ics', b'x' * 64, 'text/calendar')},
            headers=MUTATE,
        )
        assert response.status_code == 413
        assert '文件大小' in response.json()['detail']
        assert client.get('/api/schedule', headers=AUTH).json()['events'] == []
