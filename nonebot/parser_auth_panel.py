"""Parser login/authentication panel endpoints.

These routes complement the long-standing ``/api/parser*`` routes in
``dashboard.py`` (config save, cookie import, Bilibili QR, Xiaohongshu QR).
Nothing here rewrites those flows:

* ``POST /api/parser/detect`` analyses a browser-exported ``cookies.txt`` and
  reports which parser platform its domains belong to. Only domain evidence
  is used; cookies that match no known platform are reported as ``unknown``
  instead of guessing.
* ``GET/POST /api/parser/proxy`` exposes the proxy priority model the parser
  actually implements: an optional per-platform proxy URL, an optional
  per-platform ``use_proxy`` switch, and one shared general proxy URL.  The
  shared selector in ``media_parser.core.proxy`` picks the winner so the panel
  and the bot can never disagree.
* ``GET /api/parser/oauth`` documents that no OAuth provider is configured in
  this repository. It never starts a fake OAuth flow.

Responses never contain cookie values, tokens, or proxy URLs themselves; the
panel only returns scheme-level masks such as ``http://***``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

import parser_credentials
import parser_settings
from media_parser.core.cookie import is_netscape_cookie_file, parse_netscape_cookie_line
from media_parser.core.proxy import mask_proxy_url, select_proxy, validate_proxy_url

MAX_DETECT_BYTES = parser_credentials.MAX_INPUT  # 32 KiB, same limit as cookie import
_OAUTH_REASON = '未配置 OAuth provider；当前仅支持扫码登录与 cookies.txt 导入'
_FALLBACK_LABELS = {
    'acfun': 'A 站',
    'allcpp': 'CPP 无差别同人站',
    'douyin': '抖音',
    'kuaishou': '快手',
    'nga': 'NGA',
    'shipinhao': '微信视频号',
    'xiaoheihe': '小黑盒',
}


def _domain_matches(domain: str, base: str) -> bool:
    value = domain.strip().lower().lstrip('.')
    root = base.strip().lower().lstrip('.')
    return value == root or value.endswith(f'.{root}')


def _platform_rows(rows, platform: str) -> list:
    domains = parser_credentials.PLATFORM_DOMAINS.get(platform) or ()
    return [row for row in rows if any(_domain_matches(row.domain, base) for base in domains)]


def _platform_label(platform: str) -> str:
    return (
        parser_credentials.PLATFORM_LABELS.get(platform)
        or _FALLBACK_LABELS.get(platform)
        or platform
    )


def _candidate(rows, platform: str, now: int) -> dict:
    matched = _platform_rows(rows, platform)
    domains = sorted({row.domain for row in matched})
    expired = sum(1 for row in matched if row.expires and row.expires <= now)
    return {
        'platform': platform,
        'label': _platform_label(platform),
        'matched_rows': len(matched),
        'matched_domains': domains,
        'expired_rows': expired,
    }


def detect_platform(text: str) -> dict:
    """Identify the most likely parser platform from cookies.txt domains.

    Raises ``ValueError`` for non-Netscape or empty input. Ambiguous and
    unknown files return ``status='ambiguous'`` / ``status='unknown'`` with no
    platform; callers must then ask the user to choose explicitly.
    """
    if not is_netscape_cookie_file(text):
        raise ValueError('无法识别：请提供 Netscape 格式的 cookies.txt')
    rows = [
        cookie
        for line in text.splitlines()
        if (cookie := parse_netscape_cookie_line(line)) is not None
    ]
    if not rows:
        raise ValueError('cookies.txt 格式无效：没有可用的 Netscape Cookie 行')

    now = int(time.time())
    candidates = [
        candidate
        for platform in parser_credentials.PLATFORM_DOMAINS
        if (candidate := _candidate(rows, platform, now))['matched_rows']
    ]
    candidates.sort(
        key=lambda item: (
            -item['matched_rows'],
            -len(item['matched_domains']),
            item['platform'],
        )
    )

    result = {
        'status': 'unknown',
        'platform': None,
        'label': '',
        'matched_rows': 0,
        'total_rows': len(rows),
        'matched_domains': [],
        'expired_rows': 0,
        'alternatives': candidates,
        'message': '未发现已知平台的 Cookie 域名，请手动选择要导入的平台',
    }
    if not candidates:
        return result

    top = candidates[0]
    if len(candidates) == 1 or (
        top['matched_rows'],
        len(top['matched_domains']),
    ) > (
        candidates[1]['matched_rows'],
        len(candidates[1]['matched_domains']),
    ):
        result.update(
            status='detected',
            platform=top['platform'],
            label=top['label'],
            matched_rows=top['matched_rows'],
            matched_domains=top['matched_domains'],
            expired_rows=top['expired_rows'],
            alternatives=candidates[1:],
        )
        message = (
            f"识别为{top['label']}：{top['matched_rows']} 条 Cookie 命中 "
            f"{', '.join(top['matched_domains'])}"
        )
        if top['expired_rows']:
            message += f"；其中 {top['expired_rows']} 条已过期"
        result['message'] = message
        return result

    result.update(
        status='ambiguous',
        message='域名同时命中多个平台，请手动选择要导入的平台',
    )
    return result


def _stored_text(value) -> str:
    return value.strip() if isinstance(value, str) else ''


def _proxy_validity(raw: str) -> bool | None:
    if not raw:
        return None
    try:
        validate_proxy_url(raw)
    except ValueError:
        return False
    return True


def proxy_model() -> dict:
    """Return the proxy priority model without echoing any raw URL."""
    data = parser_settings.load()
    proxy = _stored_text(data.get('proxy'))
    general_valid = _proxy_validity(proxy)

    definitions = parser_settings.schema()
    templates = definitions.get('parsers_template', {}).get('templates', {})
    entries = {
        entry.get('__template_key'): entry
        for entry in data.get('parsers_template') or []
        if isinstance(entry, dict)
    }
    platforms = {}
    any_platform_proxy = False
    platform_proxy_invalid = False
    for name, spec in templates.items():
        if 'use_proxy' not in (spec.get('items') or {}):
            continue
        entry = entries.get(name) or {}
        use_proxy = entry.get('use_proxy') is True
        platform_proxy = _stored_text(entry.get('proxy'))
        platform_valid = _proxy_validity(platform_proxy)
        if platform_proxy:
            any_platform_proxy = True
            if platform_valid is False:
                platform_proxy_invalid = True
        selection = select_proxy(
            enabled=entry.get('enable') is True,
            use_proxy=use_proxy,
            platform_proxy=platform_proxy,
            general_proxy=proxy,
        )
        platforms[name] = {
            'use_proxy': use_proxy,
            'proxy_configured': bool(platform_proxy),
            'proxy_valid': platform_valid,
            'proxy_masked': mask_proxy_url(platform_proxy),
            'effective': selection.effective,
            'effective_priority': selection.priority,
            'source': selection.source,
            'reason': selection.reason,
        }

    return {
        'version': parser_settings.version(data),
        'supported': {'general_proxy': True, 'platform_proxy': True},
        'platform_proxy': {'supported': True},
        'effective_priority': ['platform_proxy', 'general_proxy', 'direct'],
        'rules': [
            {
                'priority': 1,
                'source': 'platform_proxy',
                'supported': True,
                'configured': any_platform_proxy,
                'valid': (
                    False
                    if platform_proxy_invalid
                    else (True if any_platform_proxy else None)
                ),
                'detail': '平台独立代理已配置且 use_proxy 开启时优先使用',
            },
            {
                'priority': 2,
                'source': 'general_proxy',
                'supported': True,
                'configured': bool(proxy),
                'valid': general_valid,
                'detail': '平台独立代理未配置或无效时使用通用代理',
            },
            {
                'priority': 3,
                'source': 'direct',
                'supported': True,
                'detail': '未启用平台代理、代理地址无效或未配置代理时直连',
            },
        ],
        'general': {
            'configured': bool(proxy),
            'valid': general_valid,
            'scheme': urlsplit(proxy).scheme.lower() if proxy and general_valid else '',
            'masked': mask_proxy_url(proxy),
        },
        'platforms': platforms,
    }


async def _detect_body(req: Request) -> str:
    content_type = req.headers.get('content-type', '').split(';', 1)[0].strip().lower()
    body = bytearray()
    async for chunk in req.stream():
        body.extend(chunk)
        if len(body) > MAX_DETECT_BYTES:
            raise HTTPException(413, 'cookies.txt 超过 32 KiB，请只导出目标站点的 Cookie')
    if not body:
        raise ValueError('请提供 cookies.txt 内容')
    try:
        text = bytes(body).decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('cookies.txt 不是有效的 UTF-8 文本') from exc
    if content_type == 'application/json':
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise ValueError('请求格式无效') from exc
        if not isinstance(payload, dict) or not isinstance(payload.get('cookies'), str):
            raise ValueError('请求体须包含 cookies 字符串')
        text = payload['cookies']
        if len(text.encode('utf-8')) > MAX_DETECT_BYTES:
            raise HTTPException(413, 'cookies.txt 超过 32 KiB，请只导出目标站点的 Cookie')
    return text


def register(app, *, authorized, mutate):
    @app.post('/api/parser/detect')
    async def detect(req: Request):
        mutate(req)
        try:
            text = await _detect_body(req)
            return detect_platform(text)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get('/api/parser/proxy')
    def get_proxy(req: Request):
        authorized(req)
        try:
            return proxy_model()
        except (OSError, ValueError, KeyError):
            raise HTTPException(503, '解析器代理配置无法读取')

    @app.post('/api/parser/proxy')
    async def save_proxy(req: Request):
        mutate(req)
        try:
            body = await req.json()
        except (ValueError, TypeError):
            raise HTTPException(400, '请求格式无效')
        if not isinstance(body, dict):
            raise HTTPException(400, '请求格式无效')
        unknown = set(body) - {'version', 'proxy', 'clear_proxy', 'use_proxy', 'platform_proxy'}
        if unknown:
            raise HTTPException(400, '未知的代理设置')

        version = body.get('version')
        if not isinstance(version, str) or not version:
            raise HTTPException(400, '缺少配置版本，请刷新后重试')
        proxy = body.get('proxy')
        if proxy is not None and not isinstance(proxy, str):
            raise HTTPException(400, '代理地址必须是字符串')
        clear = body.get('clear_proxy', False)
        if type(clear) is not bool:
            raise HTTPException(400, '清除代理开关无效')
        proxy = proxy.strip() if isinstance(proxy, str) else ''
        if clear and proxy:
            raise HTTPException(400, '不能同时填写新代理地址和清除代理')
        general = {}
        if proxy:
            try:
                general['proxy'] = validate_proxy_url(proxy)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

        try:
            templates = (
                parser_settings.schema()
                .get('parsers_template', {})
                .get('templates', {})
            )
        except (OSError, ValueError, KeyError):
            raise HTTPException(503, '解析器配置无法读取')

        platforms = {}
        cleared = ['proxy'] if clear else []

        def platform_items(name) -> dict:
            return (templates.get(name) or {}).get('items') or {}

        use_proxy = body.get('use_proxy')
        if use_proxy is not None:
            if not isinstance(use_proxy, dict):
                raise HTTPException(400, '平台代理设置格式无效')
            for name, value in use_proxy.items():
                if not isinstance(name, str) or 'use_proxy' not in platform_items(name):
                    raise HTTPException(400, '该平台不支持代理开关')
                if type(value) is not bool:
                    raise HTTPException(400, '平台代理开关必须是布尔值')
                platforms.setdefault(name, {})['use_proxy'] = value

        platform_proxy = body.get('platform_proxy')
        if platform_proxy is not None:
            if not isinstance(platform_proxy, dict):
                raise HTTPException(400, '平台独立代理设置格式无效')
            for name, value in platform_proxy.items():
                if not isinstance(name, str) or name not in templates:
                    raise HTTPException(400, '该平台不支持平台独立代理')
                if 'proxy' not in platform_items(name):
                    raise HTTPException(400, '该平台不支持平台独立代理')
                if not isinstance(value, dict):
                    raise HTTPException(400, '平台独立代理设置格式无效')
                fields = set(value)
                if fields - {'proxy', 'clear'}:
                    raise HTTPException(400, '未知的平台代理设置')
                clear_platform = value.get('clear', False)
                if type(clear_platform) is not bool:
                    raise HTTPException(400, '清除平台代理开关无效')
                raw = value.get('proxy')
                if raw is not None and not isinstance(raw, str):
                    raise HTTPException(400, '代理地址必须是字符串')
                raw = raw.strip() if isinstance(raw, str) else ''
                if clear_platform and raw:
                    raise HTTPException(400, '不能同时填写平台代理地址和清除平台代理')
                if raw:
                    try:
                        url = validate_proxy_url(raw)
                    except ValueError as exc:
                        raise HTTPException(400, str(exc)) from exc
                    platforms.setdefault(name, {})['proxy'] = url
                elif clear_platform:
                    cleared.append(f'{name}.proxy')
                else:
                    raise HTTPException(400, '没有可保存的平台代理修改')

        if not general and not platforms and not cleared:
            raise HTTPException(400, '没有可保存的代理修改')

        payload = {
            'version': version,
            'general': general,
            'platforms': platforms,
            'clear_secrets': list(dict.fromkeys(cleared)),
        }
        try:
            saved = parser_settings.save(payload)
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except (OSError, sqlite3.Error):
            raise HTTPException(503, '解析器代理配置无法保存，请稍后重试')
        return {'ok': True, 'version': saved['version'], 'proxy': proxy_model()}

    @app.get('/api/parser/oauth')
    def oauth_status(req: Request):
        authorized(req)
        return {
            'supported': False,
            'configured': False,
            'providers': [],
            'methods': ['qrcode', 'cookies'],
            'reason': _OAUTH_REASON,
        }
