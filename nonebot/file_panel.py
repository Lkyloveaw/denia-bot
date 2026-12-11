"""File and document APIs for the admin panel.

All reads/writes go through :mod:`file_service` / :mod:`document_service`;
the endpoints only expose server ids and render-ready metadata.  Responses
never contain a filesystem path, and uploads/downloads always use the fixed
store/export roots configured by the panel.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

import document_service
import file_service

_DOCUMENT_HEADERS = {
    'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff',
}


def _fail(exc):
    raise HTTPException(status_code=getattr(exc, 'status', 400), detail=str(exc))


def _attachment(name):
    cleaned = str(name).replace('"', '_').replace('\\', '_').replace('\r', '').replace('\n', '')
    fallback = cleaned.encode('ascii', 'replace').decode('ascii') or 'download'
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(cleaned, safe='')}"


def _download_headers(name):
    headers = dict(_DOCUMENT_HEADERS)
    headers['Content-Disposition'] = _attachment(name)
    return headers


def _formats():
    return {
        'read': file_service.format_availability(),
        'generate': document_service.format_availability(),
    }


def register(app, *, authorized, mutate, root=None):
    root = file_service.DEFAULT_ROOT if root is None else root
    files = file_service.FileStore(root)
    documents = document_service.DocumentService(root)

    # -- uploaded files ----------------------------------------------------
    @app.get('/api/files')
    def list_files(req: Request):
        authorized(req)
        return {
            'files': files.list(),
            'formats': _formats(),
            'retention_days': files.retention_days,
        }

    @app.post('/api/files')
    async def upload_file(req: Request):
        mutate(req)
        name = req.query_params.get('name', '')
        content_type = req.headers.get('content-type', '').lower()
        content = bytearray()
        if content_type.startswith('multipart/form-data'):
            try:
                form = await req.form()
            except Exception as exc:
                raise HTTPException(400, '请求格式无效') from exc
            upload = next(
                (value for value in form.values() if isinstance(value, UploadFile)),
                None,
            )
            if upload is None:
                raise HTTPException(400, '请提供文件名')
            name = name or (upload.filename or '')
            try:
                while True:
                    chunk = await upload.read(64 * 1024)
                    if not chunk:
                        break
                    content.extend(chunk)
                    if len(content) > file_service.MAX_FILE_BYTES:
                        raise HTTPException(
                            413,
                            f'文件大小须在 {file_service.size_label(file_service.MAX_FILE_BYTES)} 以内',
                        )
            finally:
                await upload.close()
        else:
            declared = req.headers.get('content-length', '')
            if declared.isdigit() and int(declared) > file_service.MAX_FILE_BYTES:
                raise HTTPException(413, f'文件大小须在 {file_service.size_label(file_service.MAX_FILE_BYTES)} 以内')
            async for chunk in req.stream():
                content.extend(chunk)
                if len(content) > file_service.MAX_FILE_BYTES:
                    raise HTTPException(413, f'文件大小须在 {file_service.size_label(file_service.MAX_FILE_BYTES)} 以内')
        try:
            record = files.save(name, bytes(content))
        except file_service.FileError as exc:
            _fail(exc)
        return {'file': record}

    @app.get('/api/files/{file_id}/preview')
    def preview_file(req: Request, file_id: str):
        authorized(req)
        try:
            record, text, truncated = files.preview(file_id)
        except file_service.FileError as exc:
            _fail(exc)
        return {'file': record, 'text': text, 'truncated': truncated}

    @app.get('/api/files/{file_id}')
    def download_file(req: Request, file_id: str):
        authorized(req)
        try:
            record, content = files.get(file_id)
        except file_service.FileError as exc:
            _fail(exc)
        media_type = file_service.MIME_BY_KIND.get(record['kind'], 'application/octet-stream')
        return Response(
            content,
            media_type=media_type,
            headers=_download_headers(record['name']),
        )

    @app.post('/api/files/{file_id}/delete')
    def delete_file(req: Request, file_id: str):
        mutate(req)
        try:
            files.delete(file_id)
        except file_service.FileError as exc:
            _fail(exc)
        return {'ok': True}

    # -- generated documents ----------------------------------------------
    @app.get('/api/documents')
    def list_documents(req: Request):
        authorized(req)
        return {
            'documents': documents.list(),
            'formats': document_service.format_availability(),
            'retention_days': documents.retention_days,
        }

    @app.post('/api/documents')
    async def generate_document(req: Request):
        mutate(req)
        try:
            body = await req.json()
        except Exception as exc:
            raise HTTPException(400, '请求格式无效') from exc
        if not isinstance(body, dict):
            raise HTTPException(400, '请求格式无效')
        try:
            record = await run_in_threadpool(
                documents.generate,
                body.get('title'),
                body.get('format'),
                body.get('content'),
            )
        except document_service.DocumentError as exc:
            _fail(exc)
        return {'document': record}

    @app.get('/api/documents/{document_id}')
    def download_document(req: Request, document_id: str):
        authorized(req)
        try:
            record, content = documents.get(document_id)
        except document_service.DocumentError as exc:
            _fail(exc)
        media_type = document_service.KIND_MIME.get(record['kind'], 'application/octet-stream')
        return Response(
            content,
            media_type=media_type,
            headers=_download_headers(record['name']),
        )

    @app.post('/api/documents/{document_id}/delete')
    def delete_document(req: Request, document_id: str):
        mutate(req)
        try:
            documents.delete(document_id)
        except document_service.DocumentError as exc:
            _fail(exc)
        return {'ok': True}
