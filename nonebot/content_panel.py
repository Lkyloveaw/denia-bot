"""Authenticated read-only content timeline API for the v2 dashboard."""
from __future__ import annotations

import logging

from fastapi import HTTPException, Request

import content_service

log = logging.getLogger(__name__)

_QUERY_KEYS = ('source', 'account', 'session', 'since', 'until', 'cursor', 'limit')


def _query(req: Request) -> dict[str, str]:
    unknown = sorted(set(req.query_params.keys()) - set(_QUERY_KEYS))
    if unknown:
        names = '、'.join(name[:40] for name in unknown[:3])
        raise HTTPException(400, f'不支持的查询参数：{names}')
    result: dict[str, str] = {}
    for key in _QUERY_KEYS:
        values = req.query_params.getlist(key)
        if len(values) > 1:
            raise HTTPException(400, f'查询参数 {key} 不能重复')
        if values:
            result[key] = values[0]
    return result


def register(app, *, authorized) -> None:
    @app.get('/api/timeline')
    def timeline(req: Request):
        authorized(req)
        query = _query(req)
        try:
            return content_service.timeline(
                source=query.get('source'),
                account=query.get('account'),
                session=query.get('session'),
                since=query.get('since'),
                until=query.get('until'),
                cursor=query.get('cursor'),
                limit=query.get('limit', 20),
            )
        except ValueError as exc:
            raise HTTPException(400, f'查询参数无效：{exc}') from exc
        except Exception as exc:  # noqa: BLE001 - the view must never 500
            log.warning('content timeline failed: %s', type(exc).__name__)
            raise HTTPException(503, '内容时间线暂时不可用') from exc
