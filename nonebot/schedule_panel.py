"""Schedule APIs for the admin panel.

The panel only sees server-generated ids and render-ready values.  All import
content is read in memory from a bounded multipart upload; no client-supplied
path or filename is ever used for storage.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

import schedule_service

_PDF_REASON = '暂不支持 PDF 课表导入，请导出为 ICS/Excel，或使用手动录入'


def _fail(exc):
    raise HTTPException(status_code=getattr(exc, 'status', 400), detail=str(exc))


def _filename_suffix(name: str) -> str:
    cleaned = str(name or '').replace('\\', '/').rsplit('/', 1)[-1].strip().lower()
    return Path(cleaned).suffix


def _format_from(*values) -> str:
    for value in values:
        cleaned = str(value or '').strip().lower().lstrip('.')
        if cleaned in ('ics', 'xlsx', 'pdf'):
            return cleaned
        if cleaned:
            suffix = _filename_suffix(cleaned)
            if suffix:
                return suffix.lstrip('.')
    return ''


def register(app, *, authorized, mutate, root=None):
    root = schedule_service.DEFAULT_ROOT if root is None else root
    service = schedule_service.ScheduleService(root)

    @app.get('/api/schedule')
    def list_schedule(req: Request):
        authorized(req)
        try:
            events = service.list_events()
        except schedule_service.ScheduleError as exc:
            _fail(exc)
        return {
            'events': events,
            'formats': schedule_service.format_availability(),
            'timezone': str(service.tz),
            'max_events': schedule_service.MAX_EVENTS,
        }

    @app.post('/api/schedule')
    async def save_schedule(req: Request):
        mutate(req)
        try:
            body = await req.json()
        except Exception as exc:
            raise HTTPException(400, '请求格式无效') from exc
        if not isinstance(body, dict):
            raise HTTPException(400, '请求格式无效')
        event_id = body.get('id')
        try:
            if event_id not in (None, ''):
                if not isinstance(event_id, str):
                    raise HTTPException(400, '日程编号无效')
                event = service.update_event(event_id, body)
            else:
                event = service.create_event(body)
        except schedule_service.ScheduleError as exc:
            _fail(exc)
        return {'event': event}

    @app.post('/api/schedule/import')
    async def import_schedule(req: Request):
        mutate(req)
        content_type = req.headers.get('content-type', '').lower()
        name = req.query_params.get('name', '')
        scope = req.query_params.get('scope', '')
        content = bytearray()

        if content_type.startswith(('multipart/form-data', 'application/x-www-form-urlencoded')):
            try:
                form = await req.form()
            except Exception as exc:
                raise HTTPException(400, '请求格式无效') from exc
            upload = next(
                (value for value in form.values() if isinstance(value, UploadFile)),
                None,
            )
            if upload is None:
                raise HTTPException(400, '请选择要导入的课表文件')
            name = upload.filename or name
            if not scope:
                form_scope = form.get('scope', '')
                if isinstance(form_scope, str):
                    scope = form_scope
            declared_size = getattr(upload, 'size', None)
            if isinstance(declared_size, int) and declared_size > schedule_service.MAX_UPLOAD_BYTES:
                raise HTTPException(
                    413,
                    f'文件大小须在 {schedule_service.size_label(schedule_service.MAX_UPLOAD_BYTES)} 以内',
                )
            try:
                while True:
                    chunk = await upload.read(64 * 1024)
                    if not chunk:
                        break
                    content.extend(chunk)
                    if len(content) > schedule_service.MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            413,
                            f'文件大小须在 {schedule_service.size_label(schedule_service.MAX_UPLOAD_BYTES)} 以内',
                        )
            finally:
                await upload.close()
        else:
            declared = req.headers.get('content-length', '')
            if declared.isdigit() and int(declared) > schedule_service.MAX_UPLOAD_BYTES:
                raise HTTPException(
                    413,
                    f'文件大小须在 {schedule_service.size_label(schedule_service.MAX_UPLOAD_BYTES)} 以内',
                )
            async for chunk in req.stream():
                content.extend(chunk)
                if len(content) > schedule_service.MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        413,
                        f'文件大小须在 {schedule_service.size_label(schedule_service.MAX_UPLOAD_BYTES)} 以内',
                    )

        fmt = _format_from(req.query_params.get('format', ''), name)
        if fmt == 'pdf':
            raise HTTPException(415, _PDF_REASON)
        try:
            if fmt == 'ics':
                result = await run_in_threadpool(
                    service.import_ics, bytes(content), scope=scope or 'panel',
                )
            elif fmt == 'xlsx':
                result = await run_in_threadpool(
                    service.import_xlsx, bytes(content), scope=scope or 'panel',
                )
            else:
                raise schedule_service.ScheduleUnsupported(
                    '仅支持 .ics 和 .xlsx 课表文件；PDF 暂不支持'
                )
        except schedule_service.ScheduleError as exc:
            _fail(exc)
        result['format'] = fmt
        return result

    @app.get('/api/schedule/week')
    def week_schedule(req: Request, anchor: str = ''):
        authorized(req)
        try:
            return service.week(anchor or None)
        except schedule_service.ScheduleError as exc:
            _fail(exc)

    @app.post('/api/schedule/{event_id}/delete')
    def delete_schedule(req: Request, event_id: str):
        mutate(req)
        try:
            service.delete_event(event_id)
        except schedule_service.ScheduleError as exc:
            _fail(exc)
        return {'ok': True}
