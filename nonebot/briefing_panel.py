"""Authenticated briefing settings, preview and explicit send-once API."""
from __future__ import annotations

import json
import logging

from fastapi import HTTPException, Request

import briefing_service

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


def _only(value: dict, keys: set[str]) -> None:
    if set(value) - keys:
        raise HTTPException(400, '包含未知字段')


def register(app, *, authorized, mutate) -> None:
    @app.get('/api/briefings/settings')
    def read_settings(req: Request):
        authorized(req)
        _no_query(req)
        try:
            return briefing_service.settings_view()
        except briefing_service.SettingsError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - never leak a traceback
            log.warning('briefing settings read failed: %s', type(exc).__name__)
            raise HTTPException(503, '简报设置暂时不可用') from exc

    @app.post('/api/briefings/settings')
    async def save_settings(req: Request):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        _only(body, {'settings'})
        settings = body.get('settings')
        if not isinstance(settings, dict):
            raise HTTPException(400, 'settings 须为对象')
        try:
            normalized = briefing_service.save_settings(settings)
        except briefing_service.SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            log.warning('briefing settings write failed: %s', type(exc).__name__)
            raise HTTPException(503, '简报设置保存失败') from exc
        try:
            last = briefing_service.last_sends()
        except Exception:  # noqa: BLE001 - the save already succeeded
            last = {}
        return {'settings': normalized, 'last_sends': last}

    @app.get('/api/briefings/preview')
    async def preview(req: Request):
        authorized(req)
        _no_query(req)
        try:
            return await briefing_service.preview()
        except briefing_service.SettingsError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - the preview must not 500
            log.warning('briefing preview failed: %s', type(exc).__name__)
            raise HTTPException(503, '简报预览暂时不可用') from exc

    @app.post('/api/briefings/send', status_code=202)
    async def send_once(req: Request):
        mutate(req)
        _no_query(req)
        body = await _body(req)
        _only(body, {'kind', 'confirm'})
        if body.get('confirm') is not True:
            raise HTTPException(400, '需要显式确认才能发送简报')
        kind = body.get('kind')
        if kind is not None and (
            not isinstance(kind, str) or kind not in briefing_service.PERIODS
        ):
            raise HTTPException(400, '简报类型无效')
        try:
            request = briefing_service.request_send(kind=kind)
        except briefing_service.SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            log.warning('briefing send request failed: %s', type(exc).__name__)
            raise HTTPException(503, '简报发送请求暂时不可用') from exc
        return {'queued': True, 'request': request}
