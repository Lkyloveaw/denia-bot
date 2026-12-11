"""Parser login/authentication panel endpoints.

These routes complement the long-standing ``/api/parser*`` routes in
``dashboard.py`` (config save, cookie import, Bilibili QR, Xiaohongshu QR).
Nothing here rewrites those flows:

* ``POST /api/parser/detect`` analyses a browser-exported ``cookies.txt`` and
  reports which parser platform its domains belong to. Only domain evidence
  is used; cookies that match no known platform are reported as ``unknown``
  instead of guessing.
* ``GET/POST /api/parser/proxy`` exposes the proxy priority model the parser
  actually implements: an optional per-platform ``use_proxy`` switch plus one
  shared ``proxy`` URL. The parser has no per-platform proxy URL field, so
  that higher-priority rule is reported as explicitly unsupported.
* ``GET /api/parser/oauth`` documents that no OAuth provider is configured in
  this repository. It never starts a fake OAuth flow.

Responses never contain cookie values, tokens, or the proxy URL itself.
"""

from __future__ import annotations

import json
import sqlite3
import time
from importlib.util import find_spec
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

import parser_credentials
import parser_settings
from media_parser.core.cookie import is_netscape_cookie_file, parse_netscape_cookie_line

MAX_DETECT_BYTES = parser_credentials.MAX_INPUT  # 32 KiB, same limit as cookie import
MAX_PROXY_URL = 2048
PROXY_SCHEMES = ('http', 'https')
_SOCKS_SCHEMES = ('socks4', 'socks4a', 'socks5', 'socks5h')
_PLATFORM_PROXY_REASON = (
    '解析器只有通用 proxy 地址与各平台 use_proxy 开关，'
    '不支持平台独立代理地址；该优先级按不可用处理'
)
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


def _socks_available() -> bool:
    """aiohttp needs aiohttp-socks before socks5:// proxy URLs work."""
    try:
        return find_spec('aiohttp_socks') is not None
    except (ImportError, ValueError):
        return False


def _validate_proxy_url(raw) -> str:
    if not isinstance(raw, str):
        raise ValueError('代理地址必须是字符串')
    text = raw.strip()
    if not text:
        raise ValueError('代理地址不能为空')
    if len(text) > MAX_PROXY_URL:
        raise ValueError('代理地址过长')
    if any(ord(ch) < 0x20 or ch.isspace() for ch in text):
        raise ValueError('代理地址不能包含空白或控制字符')
    if '\\' in text:
        raise ValueError('代理地址格式无效')
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise ValueError('代理地址格式无效') from exc
    scheme = parts.scheme.lower()
    if scheme in _SOCKS_SCHEMES:
        if not _socks_available():
            raise ValueError('当前部署未安装 SOCKS 代理支持，仅支持 http / https 代理')
    elif scheme not in PROXY_SCHEMES:
        raise ValueError('代理地址仅支持 http / https 协议')
    if not parts.hostname:
        raise ValueError('代理地址缺少主机名')
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError('代理地址端口无效') from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('代理地址端口须在 1-65535 之间')
    if parts.query or parts.fragment:
        raise ValueError('代理地址不能包含查询参数或片段')
    if parts.path not in ('', '/'):
        raise ValueError('代理地址不能包含路径')
    return text


def _masked_proxy(proxy: str, valid: bool) -> str:
    if not proxy or not valid:
        return ''
    return f'{urlsplit(proxy).scheme.lower()}://***'


def proxy_model() -> dict:
    """Return the explicit proxy priority model without echoing the URL."""
    data = parser_settings.load()
    raw_proxy = data.get('proxy')
    proxy = raw_proxy.strip() if isinstance(raw_proxy, str) else ''
    valid = True
    if proxy:
        try:
            _validate_proxy_url(proxy)
        except ValueError:
            valid = False

    definitions = parser_settings.schema()
    templates = definitions.get('parsers_template', {}).get('templates', {})
    entries = {
        entry.get('__template_key'): entry
        for entry in data.get('parsers_template') or []
        if isinstance(entry, dict)
    }
    platforms = {}
    for name, spec in templates.items():
        if 'use_proxy' not in (spec.get('items') or {}):
            continue
        use_proxy = bool((entries.get(name) or {}).get('use_proxy'))
        if not use_proxy:
            effective, reason = 'direct', '平台未启用代理，直连'
        elif not proxy:
            effective, reason = 'direct', '平台已启用代理，但未配置通用代理地址，解析器将直连'
        elif not valid:
            effective, reason = 'proxy', '通用代理地址格式无效，使用代理的请求可能失败'
        else:
            effective, reason = 'proxy', '使用通用代理'
        platforms[name] = {
            'use_proxy': use_proxy,
            'effective': effective,
            'effective_priority': 2 if effective == 'proxy' else 3,
            'reason': reason,
        }

    return {
        'version': parser_settings.version(data),
        'supported': {'general_proxy': True, 'platform_proxy': False},
        'platform_proxy': {'supported': False, 'reason': _PLATFORM_PROXY_REASON},
        'effective_priority': ['platform_proxy', 'general_proxy', 'direct'],
        'rules': [
            {
                'priority': 1,
                'source': 'platform_proxy',
                'supported': False,
                'detail': _PLATFORM_PROXY_REASON,
            },
            {
                'priority': 2,
                'source': 'general_proxy',
                'supported': True,
                'configured': bool(proxy),
                'valid': valid if proxy else None,
                'detail': '平台 use_proxy 开启且通用代理已配置时使用通用代理',
            },
            {
                'priority': 3,
                'source': 'direct',
                'supported': True,
                'detail': '未启用平台代理或未配置通用代理时直连',
            },
        ],
        'general': {
            'configured': bool(proxy),
            'valid': valid if proxy else None,
            'scheme': urlsplit(proxy).scheme.lower() if proxy and valid else '',
            'masked': _masked_proxy(proxy, valid),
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
        if 'platform_proxy' in body:
            raise HTTPException(400, _PLATFORM_PROXY_REASON)
        unknown = set(body) - {'version', 'proxy', 'clear_proxy', 'use_proxy'}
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
                general['proxy'] = _validate_proxy_url(proxy)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

        platforms = {}
        use_proxy = body.get('use_proxy')
        if use_proxy is not None:
            if not isinstance(use_proxy, dict):
                raise HTTPException(400, '平台代理设置格式无效')
            try:
                templates = (
                    parser_settings.schema()
                    .get('parsers_template', {})
                    .get('templates', {})
                )
            except (OSError, ValueError, KeyError):
                raise HTTPException(503, '解析器配置无法读取')
            for name, value in use_proxy.items():
                items = (templates.get(name) or {}).get('items') or {}
                if not isinstance(name, str) or 'use_proxy' not in items:
                    raise HTTPException(400, '该平台不支持代理开关')
                if type(value) is not bool:
                    raise HTTPException(400, '平台代理开关必须是布尔值')
                platforms[name] = {'use_proxy': value}
        if not general and not platforms and not clear:
            raise HTTPException(400, '没有可保存的代理修改')

        payload = {
            'version': version,
            'general': general,
            'platforms': platforms,
            'clear_secrets': ['proxy'] if clear else [],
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
