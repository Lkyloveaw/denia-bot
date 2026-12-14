"""Proxy URL validation and priority selection shared by the parser and dashboard.

The parser runtime and the dashboard panel must agree on which proxy a
request uses, otherwise the panel would describe a behaviour the bot does not
implement.  This module is intentionally dependency-free (no aiohttp import)
so the dashboard process can import it without the parser extras.

The selector never mutates its inputs and never returns an invalid or empty
URL as the effective proxy.  The raw URL is returned only for runtime use;
the dashboard masks it before serialising a response.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from urllib.parse import urlsplit

MAX_PROXY_URL = 2048
PROXY_SCHEMES = ("http", "https")
SOCKS_SCHEMES = ("socks4", "socks4a", "socks5", "socks5h")

SOURCE_PLATFORM = "platform_proxy"
SOURCE_GENERAL = "general_proxy"
SOURCE_DIRECT = "direct"
PRIORITY = {SOURCE_PLATFORM: 1, SOURCE_GENERAL: 2, SOURCE_DIRECT: 3}


def socks_available() -> bool:
    """aiohttp needs aiohttp-socks before ``socks*://`` proxy URLs work."""
    try:
        return find_spec("aiohttp_socks") is not None
    except (ImportError, ValueError):
        return False


def validate_proxy_url(raw) -> str:
    """Validate one proxy URL and return its stripped text.

    Only ``http`` / ``https`` are always accepted.  SOCKS schemes are allowed
    when ``aiohttp-socks`` is installed; otherwise they are rejected instead
    of failing later on the first request.
    """
    if not isinstance(raw, str):
        raise ValueError("代理地址必须是字符串")
    text = raw.strip()
    if not text:
        raise ValueError("代理地址不能为空")
    if len(text) > MAX_PROXY_URL:
        raise ValueError("代理地址过长")
    if any(ord(ch) < 0x20 or ch.isspace() for ch in text):
        raise ValueError("代理地址不能包含空白或控制字符")
    if "\\" in text:
        raise ValueError("代理地址格式无效")
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise ValueError("代理地址格式无效") from exc
    scheme = parts.scheme.lower()
    if scheme in SOCKS_SCHEMES:
        if not socks_available():
            raise ValueError("当前部署未安装 SOCKS 代理支持，仅支持 http / https 代理")
    elif scheme not in PROXY_SCHEMES:
        raise ValueError("代理地址仅支持 http / https 协议")
    if not parts.hostname:
        raise ValueError("代理地址缺少主机名")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("代理地址端口无效") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("代理地址端口须在 1-65535 之间")
    if parts.query or parts.fragment:
        raise ValueError("代理地址不能包含查询参数或片段")
    if parts.path not in ("", "/"):
        raise ValueError("代理地址不能包含路径")
    return text


def mask_proxy_url(raw) -> str:
    """Return ``scheme://***`` for a valid URL, otherwise an empty string."""
    text = _text(raw)
    if not text:
        return ""
    try:
        validate_proxy_url(text)
    except ValueError:
        return ""
    return f"{urlsplit(text).scheme.lower()}://***"


@dataclass(frozen=True)
class ProxySelection:
    """The proxy rule that wins for one platform."""

    source: str
    effective: str
    priority: int
    url: str | None
    configured: bool
    valid: bool | None
    reason: str


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _direct(
    reason: str,
    *,
    configured: bool = False,
    valid: bool | None = None,
) -> ProxySelection:
    return ProxySelection(
        source=SOURCE_DIRECT,
        effective="direct",
        priority=PRIORITY[SOURCE_DIRECT],
        url=None,
        configured=configured,
        valid=valid,
        reason=reason,
    )


def select_proxy(
    enabled,
    use_proxy,
    platform_proxy,
    general_proxy,
) -> ProxySelection:
    """Pick the effective proxy rule.

    Priority: per-platform proxy (1) -> general proxy (2) -> direct (3).
    ``use_proxy`` off or the platform disabled always means direct.  An
    invalid per-platform URL falls through to the general proxy, and an
    invalid general URL falls through to direct; an invalid URL is never
    reported as the effective proxy.
    """
    platform = _text(platform_proxy)
    general = _text(general_proxy)
    configured = bool(platform or general)
    if enabled is False:
        return _direct("平台未启用，直连", configured=configured)
    if use_proxy is not True:
        return _direct("平台未启用代理，直连", configured=configured)

    platform_invalid = False
    if platform:
        try:
            url = validate_proxy_url(platform)
        except ValueError:
            platform_invalid = True
        else:
            return ProxySelection(
                source=SOURCE_PLATFORM,
                effective="proxy",
                priority=PRIORITY[SOURCE_PLATFORM],
                url=url,
                configured=True,
                valid=True,
                reason="使用平台独立代理",
            )

    if general:
        try:
            url = validate_proxy_url(general)
        except ValueError:
            general_invalid = True
        else:
            reason = "使用通用代理"
            if platform_invalid:
                reason = "平台独立代理地址无效，改用通用代理"
            return ProxySelection(
                source=SOURCE_GENERAL,
                effective="proxy",
                priority=PRIORITY[SOURCE_GENERAL],
                url=url,
                configured=True,
                valid=True,
                reason=reason,
            )
    else:
        general_invalid = False

    if platform_invalid and general_invalid:
        return _direct(
            "平台独立代理与通用代理地址均无效，直连",
            configured=True,
            valid=False,
        )
    if platform_invalid:
        return _direct(
            "平台独立代理地址无效，且未配置通用代理，直连",
            configured=True,
            valid=False,
        )
    if general_invalid:
        return _direct("通用代理地址无效，直连", configured=True, valid=False)
    return _direct("平台已启用代理，但未配置代理地址，直连", configured=configured)
