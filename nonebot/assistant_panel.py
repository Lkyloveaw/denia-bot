"""Authenticated assistant task/warmup API and the dashboard polling worker."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
from pathlib import Path

from fastapi import HTTPException, Request

from assistant.service import AssistantService, TaskLimit
from assistant.store import DEFAULT_WARMUP, StoreUnavailable, TaskConflict, TaskNotFound

log = logging.getLogger(__name__)

POLL_INTERVAL = 1.0
WORKER_ENABLED = True
SERVICE = AssistantService()


def get_service() -> AssistantService:
    """Resolve the module-level service on every call so tests can replace it."""
    return SERVICE


def _call(operation):
    try:
        return operation()
    except TaskNotFound as exc:
        raise HTTPException(404, '任务不存在') from exc
    except TaskConflict as exc:
        raise HTTPException(409, str(exc) or '任务已结束') from exc
    except TaskLimit as exc:
        raise HTTPException(429, str(exc) or '助手任务已达上限') from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc) or '没有权限') from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (StoreUnavailable, OSError, sqlite3.Error) as exc:
        log.warning('助手存储不可用', exc_info=True)
        raise HTTPException(503, '助手任务暂时不可用') from exc


async def _body(req: Request) -> dict:
    raw = await req.body()
    if len(raw) > 128 * 1024:
        raise HTTPException(400, '请求内容过大')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, '请求须为有效 JSON') from exc
    if not isinstance(value, dict):
        raise HTTPException(400, '请求须为对象')
    return value


def register(app, *, authorized, mutate) -> None:
    @app.get('/api/assistant/tasks')
    def list_tasks(req: Request, limit: int = 50, status: str = ''):
        authorized(req)
        service = get_service()

        def listing():
            return {
                'tasks': service.list_tasks(limit=limit, status=status),
                'counts': service.counts(),
            }

        return _call(listing)

    @app.post('/api/assistant/tasks', status_code=202)
    async def create_task(req: Request):
        mutate(req)
        body = await _body(req)
        if set(body) - {'tool', 'args', 'prompt'}:
            raise HTTPException(400, '包含未知字段')
        tool = body.get('tool')
        if not isinstance(tool, str) or not tool.strip():
            raise HTTPException(400, '缺少工具名称')
        args = body.get('args', {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise HTTPException(400, 'args 须为对象')
        prompt = body.get('prompt', '')
        if not isinstance(prompt, str):
            raise HTTPException(400, 'prompt 须为字符串')
        task = _call(
            lambda: get_service().submit(
                tool.strip(), args=args, prompt=prompt, actor='admin'
            )
        )
        return {'task': task}

    @app.get('/api/assistant/tasks/{task_id}')
    def get_task(req: Request, task_id: str):
        authorized(req)
        service = get_service()
        task = _call(lambda: service.get_task(task_id))
        if task is None:
            raise HTTPException(404, '任务不存在')
        events = _call(lambda: service.events(task_id=task_id))
        return {'task': task, 'events': events}

    @app.post('/api/assistant/tasks/{task_id}/cancel')
    def cancel_task(req: Request, task_id: str):
        mutate(req)
        return {'task': _call(lambda: get_service().cancel(task_id))}

    @app.get('/api/assistant/events')
    def list_events(req: Request, task_id: str = '', since: str = ''):
        authorized(req)
        try:
            since_id = int(since) if since.strip() else 0
        except (TypeError, ValueError):
            raise HTTPException(400, 'since 须为非负整数') from None
        if since_id < 0:
            raise HTTPException(400, 'since 不能为负数')
        events = _call(
            lambda: get_service().events(task_id=task_id or None, since=since_id)
        )
        return {'events': events}

    @app.get('/api/assistant/warmup')
    def get_warmup(req: Request):
        authorized(req)
        return _call(lambda: get_service().warmup())

    @app.post('/api/assistant/warmup')
    async def save_warmup(req: Request):
        mutate(req)
        body = await _body(req)
        return _call(lambda: get_service().save_warmup(body))


def start_worker(service: AssistantService | None = None):
    """Create the polling task during the dashboard lifespan."""
    if not WORKER_ENABLED:
        return None
    try:
        current = service if service is not None else get_service()
        recover = getattr(current, 'recover_running', None)
        if recover is not None:
            recover()
    except Exception:
        log.warning('助手中断任务恢复失败', exc_info=True)
    return asyncio.create_task(worker_loop(service), name='assistant-worker')


async def stop_worker(task) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def worker_loop(service: AssistantService | None = None) -> None:
    while True:
        await asyncio.sleep(POLL_INTERVAL)
        try:
            current = service if service is not None else get_service()
            # No database yet means nothing was ever queued; do not create one
            # just because the panel happens to be running.
            path = getattr(current, 'path', None)
            if isinstance(path, (str, Path)) and not Path(path).exists():
                continue
            await asyncio.to_thread(current.process_next)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning('助手任务轮询失败', exc_info=True)


__all__ = [
    'DEFAULT_WARMUP',
    'POLL_INTERVAL',
    'SERVICE',
    'WORKER_ENABLED',
    'get_service',
    'register',
    'start_worker',
    'stop_worker',
    'worker_loop',
]
