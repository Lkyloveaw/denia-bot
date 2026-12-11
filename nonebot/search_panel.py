"""Authenticated read-only search and provenance API for the panel.

Search is synchronous with a hard query cap (200 chars) and a hard result cap
(20); the local index answers in well under the point where a job id would be
justified.  ``POST /api/search`` requires the normal CSRF mutation guard even
though it only reads; ``GET`` requires the admin session.
"""

from __future__ import annotations

import asyncio
import json

from fastapi import HTTPException, Request, Response

import search_service

_BODY_LIMIT = 16 * 1024


def get_service() -> search_service.SearchService:
    return search_service.get_service()


def _error(exc: search_service.SearchValidationError) -> HTTPException:
    return HTTPException(400, str(exc) or "请求参数无效")


def _limit(raw) -> int:
    try:
        return search_service.validate_limit(raw)
    except search_service.SearchValidationError as exc:
        raise _error(exc) from None


def _query(raw) -> str:
    try:
        return search_service.validate_query(raw)
    except search_service.SearchValidationError as exc:
        raise _error(exc) from None


async def _body(req: Request) -> dict:
    raw = await req.body()
    if len(raw) > _BODY_LIMIT:
        raise HTTPException(400, "请求内容过大")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, "请求须为有效 JSON") from exc
    if not isinstance(value, dict):
        raise HTTPException(400, "请求须为对象")
    return value


def _search(service: search_service.SearchService, query: str, limit: int, response: Response) -> dict:
    data = service.search(query, limit=limit)
    response.headers["Cache-Control"] = "no-store"
    return data


def register(app, *, authorized, mutate) -> None:
    @app.get("/api/search")
    def search_get(
        req: Request,
        response: Response,
        q: str = "",
        query: str = "",
        limit: str = "",
    ):
        authorized(req)
        text = _query(q or query)
        size = _limit(limit or search_service.DEFAULT_RESULTS)
        return _search(get_service(), text, size, response)

    @app.post("/api/search")
    async def search_post(req: Request, response: Response):
        mutate(req)
        body = await _body(req)
        if set(body) - {"query", "q", "limit"}:
            raise HTTPException(400, "包含未知字段")
        query = _query(body.get("query", body.get("q")))
        size = _limit(body.get("limit", search_service.DEFAULT_RESULTS))
        return await asyncio.to_thread(_search, get_service(), query, size, response)

    @app.get("/api/search/source")
    def search_source(
        req: Request,
        response: Response,
        id: str = "",
        source_id: str = "",
    ):
        authorized(req)
        try:
            sid = search_service.validate_source_id(id or source_id)
        except search_service.SearchValidationError as exc:
            raise _error(exc) from None
        try:
            source = get_service().lookup(sid)
        except search_service.SearchUnavailable as exc:
            raise HTTPException(503, str(exc) or "搜索来源暂时不可用") from exc
        if source is None:
            raise HTTPException(404, "来源不存在")
        response.headers["Cache-Control"] = "no-store"
        return {"available": True, "source": source}
