"""Authenticated read-only alert explanation API for the v2 dashboard.

``GET /api/status/explain`` serves the current cached explanation (or the raw
event list when nothing has been generated yet).  ``POST`` performs a manual
refresh with a model call and is protected by the dashboard's session cookie,
``X-CSRF-Token`` and same-origin checks via ``mutate``.
"""
from __future__ import annotations

import json
import logging

from fastapi import HTTPException, Request

import alert_explain_service

log = logging.getLogger(__name__)

MAX_BODY = 16 * 1024


def _no_query(req: Request) -> None:
    if req.query_params:
        raise HTTPException(400, '不支持查询参数')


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


def _service_error(exc: Exception) -> HTTPException:
    log.warning('alert explanation failed: %s', type(exc).__name__)
    return HTTPException(503, '告警解释暂时不可用')


def register(app, *, authorized, mutate) -> None:
    @app.get('/api/status/explain')
    async def status_alert_explain(req: Request):
        authorized(req)
        _no_query(req)
        try:
            return await alert_explain_service.explain(refresh=False)
        except alert_explain_service.AlertExplainThrottled as exc:
            raise HTTPException(429, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - the view must never 500
            raise _service_error(exc) from exc

    @app.post('/api/status/explain')
    async def status_alert_explain_refresh(req: Request):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        unknown = set(body) - {'refresh', 'window_hours'}
        if unknown:
            raise HTTPException(400, '包含未知字段')
        refresh = body.get('refresh', True)
        if type(refresh) is not bool:
            raise HTTPException(400, 'refresh 须为布尔值')
        window_hours = body.get('window_hours', alert_explain_service.DEFAULT_WINDOW_HOURS)
        if type(window_hours) is not int:
            raise HTTPException(400, 'window_hours 须为整数')
        if not (
            alert_explain_service.MIN_WINDOW_HOURS
            <= window_hours
            <= alert_explain_service.MAX_WINDOW_HOURS
        ):
            raise HTTPException(400, 'window_hours 须在 1 到 72 之间')
        try:
            return await alert_explain_service.explain(
                refresh=refresh,
                window_hours=window_hours,
            )
        except alert_explain_service.AlertExplainThrottled as exc:
            raise HTTPException(429, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise _service_error(exc) from exc
