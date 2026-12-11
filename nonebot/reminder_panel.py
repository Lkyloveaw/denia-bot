"""提醒管理 API：认证、CSRF、严格字段校验与中文错误。

面板本身是管理员入口，因此所有列表/编辑/取消都显式传 ``admin=True``；
聊天插件永远不传，只能操作自己的提醒。响应里不包含数据库路径或文件路径。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from fastapi import HTTPException, Request

from reminder_service import (
    DEFAULT_TIMEZONE,
    ReminderDenied,
    ReminderError,
    ReminderNotFound,
    ReminderService,
)

log = logging.getLogger(__name__)

MAX_BODY = 16 * 1024
_CREATE_FIELDS = {
    'owner_id', 'scope', 'text', 'due_at',
    'timezone', 'quiet_start', 'quiet_end', 'repeat',
}
_EDIT_FIELDS = {'text', 'due_at', 'timezone', 'quiet_start', 'quiet_end', 'repeat'}
_REQUIRED = ('owner_id', 'scope', 'text', 'due_at')
_FILTERS = ('owner', 'scope', 'status')


def _no_query(req: Request) -> None:
    if req.query_params:
        raise HTTPException(400, '不支持查询参数')


def _filters(req: Request) -> dict[str, str]:
    seen: set[str] = set()
    values: dict[str, str] = {}
    for key, value in req.query_params.multi_items():
        if key not in _FILTERS:
            raise HTTPException(400, '不支持的筛选条件')
        if key in seen:
            raise HTTPException(400, '重复的筛选条件')
        seen.add(key)
        values[key] = value
    return values


async def _body(req: Request) -> dict:
    raw = await req.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(400, '请求内容过大')
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, '请求须为有效 JSON') from exc
    if not isinstance(value, dict):
        raise HTTPException(400, '请求须为对象')
    return value


def _call(action):
    try:
        return action()
    except ReminderNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReminderDenied as exc:
        raise HTTPException(403, str(exc)) from exc
    except ReminderError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (sqlite3.Error, OSError) as exc:
        log.warning('reminder store failed: %s', type(exc).__name__)
        raise HTTPException(503, '提醒数据暂时不可用') from exc


def register(app, *, authorized, mutate, root=None) -> None:
    if root is None:
        service = ReminderService()
    else:
        service = ReminderService(Path(root) / 'reminders.sqlite3')

    @app.get('/api/reminders')
    def list_reminders(req: Request):
        authorized(req)
        filters = _filters(req)
        items = _call(lambda: service.list(
            owner_id=filters.get('owner'),
            scope=filters.get('scope'),
            status=filters.get('status'),
            admin=True,
        ))
        return {'reminders': items, 'count': len(items)}

    @app.post('/api/reminders')
    async def create_reminder(req: Request):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        unknown = set(body) - _CREATE_FIELDS
        if unknown:
            raise HTTPException(400, '包含未知字段')
        missing = [field for field in _REQUIRED if field not in body]
        if missing:
            raise HTTPException(400, '缺少字段：' + '、'.join(missing))
        reminder = _call(lambda: service.create(
            owner_id=body['owner_id'],
            scope=body['scope'],
            text=body['text'],
            due_at=body['due_at'],
            timezone=body.get('timezone', DEFAULT_TIMEZONE),
            quiet_start=body.get('quiet_start'),
            quiet_end=body.get('quiet_end'),
            repeat=body.get('repeat', 'none'),
        ))
        return {'reminder': reminder}

    @app.post('/api/reminders/{reminder_id}')
    async def edit_reminder(req: Request, reminder_id: str):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        unknown = set(body) - _EDIT_FIELDS
        if unknown:
            raise HTTPException(400, '包含未知字段')
        if not body:
            raise HTTPException(400, '没有可修改的字段')
        reminder = _call(lambda: service.edit(
            reminder_id,
            admin=True,
            **body,
        ))
        return {'reminder': reminder}

    @app.post('/api/reminders/{reminder_id}/cancel')
    async def cancel_reminder(req: Request, reminder_id: str):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        if body:
            raise HTTPException(400, '包含未知字段')
        reminder = _call(lambda: service.cancel(reminder_id, admin=True))
        return {'reminder': reminder}
