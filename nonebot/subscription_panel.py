"""Authenticated subscription view and AI-summary API for the v2 dashboard."""
from __future__ import annotations

import json
import logging

from fastapi import HTTPException, Request

import subscription_service
import summary_service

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


def register(app, *, authorized, mutate) -> None:
    @app.get('/api/subscriptions')
    def subscriptions_state(req: Request):
        authorized(req)
        _no_query(req)
        try:
            return subscription_service.snapshot()
        except Exception as exc:  # noqa: BLE001 - the view must never 500
            log.warning('subscription snapshot failed: %s', type(exc).__name__)
            raise HTTPException(503, '订阅数据暂时不可用') from exc

    @app.get('/api/subscriptions/summary')
    async def subscriptions_summary(req: Request):
        authorized(req)
        _no_query(req)
        try:
            return await summary_service.summarize(refresh=False)
        except summary_service.SummaryThrottled as exc:
            raise HTTPException(429, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.warning('subscription summary failed: %s', type(exc).__name__)
            raise HTTPException(503, '订阅摘要暂时不可用') from exc

    @app.post('/api/subscriptions/summary')
    async def subscriptions_refresh(req: Request):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        unknown = set(body) - {'refresh'}
        if unknown:
            raise HTTPException(400, '包含未知字段')
        refresh = body.get('refresh', True)
        if type(refresh) is not bool:
            raise HTTPException(400, 'refresh 须为布尔值')
        try:
            return await summary_service.summarize(refresh=refresh)
        except summary_service.SummaryThrottled as exc:
            raise HTTPException(429, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.warning('subscription summary refresh failed: %s', type(exc).__name__)
            raise HTTPException(503, '订阅摘要暂时不可用') from exc
