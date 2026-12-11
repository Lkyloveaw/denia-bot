import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import document_service
import file_panel
import file_service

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

    file_panel.register(app, authorized=authorized, mutate=mutate, root=root)
    return app


def upload(client, name, content):
    return client.post(
        '/api/files',
        params={'name': name},
        content=content,
        headers=MUTATE,
    )


def test_files_api_requires_login_and_csrf(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get('/api/files').status_code == 401
        assert client.post('/api/files', params={'name': 'a.txt'}, content=b'x').status_code == 401
        assert client.post(
            '/api/files', params={'name': 'a.txt'}, content=b'x', headers=AUTH
        ).status_code == 403
        assert client.get('/api/documents').status_code == 401
        assert client.post(
            '/api/documents', json={'title': 'x', 'format': 'txt', 'content': 'x'}, headers=AUTH
        ).status_code == 403


def test_upload_list_preview_download_and_delete(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = upload(client, '说明.md', '# 你好\n正文'.encode('utf-8'))
        assert response.status_code == 200
        record = response.json()['file']
        assert record['name'] == '说明.md'
        assert record['kind'] == 'markdown'
        assert record['download_url'] == f"/api/files/{record['id']}"
        assert str(tmp_path) not in response.text

        listed = client.get('/api/files', headers=AUTH)
        assert listed.status_code == 200
        body = listed.json()
        assert [item['id'] for item in body['files']] == [record['id']]
        assert body['retention_days'] == 30
        assert str(tmp_path) not in listed.text
        assert 'data/files' not in listed.text

        preview = client.get(f"{record['download_url']}/preview", headers=AUTH)
        assert preview.status_code == 200
        assert preview.json()['file']['id'] == record['id']
        assert preview.json()['text'] == '# 你好\n正文'
        assert preview.json()['truncated'] is False

        served = client.get(record['download_url'], headers=AUTH)
        assert served.status_code == 200
        assert served.content == '# 你好\n正文'.encode('utf-8')
        assert served.headers['content-type'].startswith('text/markdown')
        assert served.headers['content-disposition'].startswith('attachment;')
        assert "filename*=UTF-8''" in served.headers['content-disposition']
        assert served.headers['x-content-type-options'] == 'nosniff'
        assert 'no-store' in served.headers['cache-control']

        deleted = client.post(f"{record['download_url']}/delete", headers=MUTATE)
        assert deleted.status_code == 200
        assert client.get(record['download_url'], headers=AUTH).status_code == 404
        assert client.post(f"{record['download_url']}/delete", headers=MUTATE).status_code == 404


def test_multipart_upload_is_supported(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/files',
            files={'file': ('说明.md', '# 你好'.encode('utf-8'), 'text/markdown')},
            headers=MUTATE,
        )
        assert response.status_code == 200, response.text
        record = response.json()['file']
        assert record['name'] == '说明.md'
        served = client.get(record['download_url'], headers=AUTH)
        assert served.content == '# 你好'.encode('utf-8')


def test_uploaded_html_is_downloaded_as_plain_text(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        payload = b'<script>alert(1)</script><p>hello</p>'
        record = upload(client, '页面.html', payload).json()['file']
        served = client.get(record['download_url'], headers=AUTH)
        assert served.content == payload
        assert served.headers['content-type'].startswith('text/plain')
        assert served.headers['content-disposition'].startswith('attachment;')


def test_upload_validation_errors_are_chinese(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        traversal = upload(client, '../evil.md', b'x')
        assert traversal.status_code == 400
        assert '路径' in traversal.json()['detail']
        assert not (tmp_path / 'evil.md').exists()
        assert not (tmp_path / 'data' / 'evil.md').exists()

        missing = client.post('/api/files', content=b'x', headers=MUTATE)
        assert missing.status_code == 400
        assert '文件名' in missing.json()['detail']

        unsupported = upload(client, 'payload.svg', b'x')
        assert unsupported.status_code == 415
        assert '不支持' in unsupported.json()['detail']


def test_oversize_upload_is_rejected_before_storing(tmp_path, monkeypatch):
    monkeypatch.setattr(file_service, 'MAX_FILE_BYTES', 32)
    with TestClient(make_app(tmp_path)) as client:
        response = upload(client, 'a.txt', b'x' * 33)
    assert response.status_code == 413
    assert '字节' in response.json()['detail'] or 'KB' in response.json()['detail']
    assert not (tmp_path / 'data' / 'files').exists()


@pytest.mark.parametrize(
    'path',
    [
        '/api/files/1700000000-abcdefabcdef',
        '/api/files/notes.txt',
        '/api/files/..%2F..%2Fsecret',
        '/api/documents/1700000000-abcdefabcdef',
        '/api/documents/notes.txt',
    ],
)
def test_unknown_or_malformed_ids_return_404(tmp_path, path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(path, headers=AUTH).status_code == 404


def test_document_generation_list_download_and_delete(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/documents',
            json={'title': '周报', 'format': 'md', 'content': '第一行\n第二行'},
            headers=MUTATE,
        )
        assert response.status_code == 200
        record = response.json()['document']
        assert record['name'] == '周报.md'
        assert record['kind'] == 'markdown'
        assert record['download_url'] == f"/api/documents/{record['id']}"
        assert str(tmp_path) not in response.text

        listed = client.get('/api/documents', headers=AUTH)
        assert listed.status_code == 200
        body = listed.json()
        assert [item['id'] for item in body['documents']] == [record['id']]
        assert body['retention_days'] == 7
        assert str(tmp_path) not in listed.text

        served = client.get(record['download_url'], headers=AUTH)
        assert served.status_code == 200
        assert served.content.startswith('# 周报'.encode('utf-8'))
        assert served.headers['content-type'].startswith('text/markdown')
        assert served.headers['content-disposition'].startswith('attachment;')

        deleted = client.post(f"{record['download_url']}/delete", headers=MUTATE)
        assert deleted.status_code == 200
        assert client.get(record['download_url'], headers=AUTH).status_code == 404


def test_generated_html_download_is_escaped(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            '/api/documents',
            json={
                'title': '<script>alert(1)</script>',
                'format': 'html',
                'content': '<img src=x onerror=alert(2)>',
            },
            headers=MUTATE,
        )
        assert response.status_code == 200
        record = response.json()['document']
        served = client.get(record['download_url'], headers=AUTH)
        assert served.headers['content-type'].startswith('text/html')
        assert b'<script' not in served.content
        assert b'<img' not in served.content
        assert b'&lt;script&gt;' in served.content
        assert b'&lt;img' in served.content


@pytest.mark.parametrize(
    ('body', 'status'),
    [
        ({'title': '', 'format': 'md', 'content': 'x'}, 400),
        ({'title': 'x', 'format': 'pdf', 'content': 'x'}, 415),
        ({'title': 'x', 'format': 'md', 'content': ''}, 400),
        ({'title': 1, 'format': 'md', 'content': 'x'}, 400),
    ],
)
def test_document_validation_errors(tmp_path, body, status):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post('/api/documents', json=body, headers=MUTATE)
    assert response.status_code == status
    assert isinstance(response.json()['detail'], str)


def test_malformed_document_request_body(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        broken = client.post(
            '/api/documents',
            content=b'{',
            headers={**MUTATE, 'Content-Type': 'application/json'},
        )
        assert broken.status_code == 400
        assert '请求格式' in broken.json()['detail']
        wrong = client.post('/api/documents', json=[1, 2], headers=MUTATE)
        assert wrong.status_code == 400


def test_degraded_dependency_is_reported_not_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(file_service, '_docx', None)
    monkeypatch.setattr(document_service, '_docx', None)
    with TestClient(make_app(tmp_path)) as client:
        body = client.get('/api/files', headers=AUTH).json()
        assert body['files'] == []
        read_docx = next(
            item for item in body['formats']['read'] if item['format'] == 'docx'
        )
        write_docx = next(
            item for item in body['formats']['generate'] if item['format'] == 'docx'
        )
        assert read_docx['available'] is False
        assert 'python-docx' in read_docx['reason']
        assert write_docx['available'] is False
        assert 'python-docx' in write_docx['reason']

        response = client.post(
            '/api/documents',
            json={'title': 'x', 'format': 'docx', 'content': 'x'},
            headers=MUTATE,
        )
        assert response.status_code == 503
        assert 'python-docx' in response.json()['detail']


def test_office_round_trip_through_api_when_available(tmp_path):
    pytest.importorskip('docx', reason='python-docx 未安装，跳过 DOCX API 往返')
    pytest.importorskip('pptx', reason='python-pptx 未安装，跳过 PPTX API 往返')
    pytest.importorskip('openpyxl', reason='openpyxl 未安装，跳过 XLSX API 往返')
    with TestClient(make_app(tmp_path)) as client:
        for format_code in ('docx', 'pptx', 'xlsx'):
            response = client.post(
                '/api/documents',
                json={'title': f'测试 {format_code}', 'format': format_code, 'content': '甲\n乙'},
                headers=MUTATE,
            )
            assert response.status_code == 200, response.text
            record = response.json()['document']
            assert record['kind'] == format_code
            served = client.get(record['download_url'], headers=AUTH)
            assert served.status_code == 200
            assert len(served.content) > 100
            assert served.headers['content-disposition'].startswith('attachment;')
