"""Grafana 告警轮询与 QQ 群通知。

后台任务按 ``GRAFANA_ALERT_POLL_SECONDS`` 轮询 Grafana Alertmanager API
的当前 active alerts，发现 firing / 恢复后通过 OneBot ``send_group_msg``
推送到配置的 QQ 群。纯解析、格式化与状态机在 ``grafana_alert_logic.py``。

配置（全部从进程环境 / ``local/bot.env`` / ``nonebot/.env`` 读取）：

- ``GRAFANA_ALERT_ENABLED``：默认 ``false``；
- ``GRAFANA_ALERT_URL``：默认空（启用时必填），例如
  ``https://grafana.example:3000``；非回环地址只允许 https，不能用 http；
- ``GRAFANA_ALERT_TOKEN``：Grafana 只读 Service Account Token，必填；
- ``GRAFANA_ALERT_CA_FILE``：可选，自签/私有 CA 证书路径；不配置用系统 CA，
  证书校验始终开启；
- ``GRAFANA_ALERT_GROUP_ID``：目标 QQ 群号，默认空（启用时必填）；
- ``GRAFANA_ALERT_AT_QQS``：消息开头要 @ 的 QQ 号，逗号分隔，默认空（不 @）；
  显式留空同样表示不 @；
- ``GRAFANA_ALERT_POLL_SECONDS``：轮询间隔秒数，默认 ``30``，最小 ``1``；
- ``GRAFANA_ALERT_REPEAT_SECONDS``：重复提醒间隔秒数，默认 ``14400``（4h），
  最小 ``1``；0、负数、NaN、inf 或非数值回退默认值；
- ``GRAFANA_ALERT_STATE_FILE``：状态文件，默认
  ``nonebot/data/grafana_alert_state.json``。

未启用、缺少 token、群号或 URL、群号非法或 URL 非法时安全地不启动，不会崩溃；
所有日志带 ``[grafana_alert]`` 前缀且不输出 token。发送失败的通知留在状态文件
中，下一轮继续重试（OneBot 回执超时可能让同一条通知重复发一次，属于可接受的
至少一次投递取舍）。
"""

from __future__ import annotations

import asyncio
import copy
import ipaddress
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from nonebot import get_bots, get_driver, logger
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from muicebot.plugin import PluginMetadata

try:
    import grafana_alert_logic as logic
    import private_env
except ImportError:  # 不是从 nonebot 目录启动的，把工程根补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import grafana_alert_logic as logic
    import private_env

__plugin_meta__ = PluginMetadata(
    name='grafana_alert',
    description='Grafana 告警轮询并推送到 QQ 群',
    usage='后台自动运行，无需聊天指令',
)

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
DEFAULT_URL = ''
DEFAULT_GROUP_ID = ''
DEFAULT_AT_QQS = logic.DEFAULT_AT_QQS
DEFAULT_POLL_SECONDS = 30.0
DEFAULT_REPEAT_SECONDS = float(logic.DEFAULT_REPEAT_SECONDS)
MIN_POLL_SECONDS = 1.0
MIN_REPEAT_SECONDS = 1.0
DEFAULT_STATE_FILE = ROOT / 'data' / 'grafana_alert_state.json'
ALERTS_PATH = '/api/alertmanager/grafana/api/v2/alerts'
REQUEST_TIMEOUT = 10.0
CONNECT_TIMEOUT = 5.0
SEND_TIMEOUT = 20.0
_BOOL_TRUE = frozenset({'1', 'true', 'yes', 'on', '是', '开'})
_UI_MARKERS = ('/d/', '/dashboards', '/explore', '/connections', '/datasources', '/login', '/plugins', '/alerting', '/org')
_task: asyncio.Task | None = None


class AlertFetchError(RuntimeError):
    """Grafana 告警接口返回非 2xx 状态。"""


def _safe_seconds(value: Any, default: float, minimum: float) -> float:
    if value is None or isinstance(value, bool):
        return float(default)
    text = str(value).strip() if isinstance(value, str) else value
    if text == '':
        return float(default)
    try:
        number = float(text)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(number) or number <= 0:
        return float(default)
    return max(float(minimum), number)


def _parse_seconds(raw: Any, default: float, *, minimum: float = 1.0) -> float:
    return _safe_seconds(raw, default, minimum)


def _is_loopback_host(host: str) -> bool:
    name = (host or '').strip().lower().rstrip('.')
    if not name:
        return False
    if name == 'localhost' or name.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    url: str = DEFAULT_URL
    token: str = ''
    ca_file: str = ''
    group_id: str = DEFAULT_GROUP_ID
    at_qqs: str = DEFAULT_AT_QQS
    poll_seconds: float = DEFAULT_POLL_SECONDS
    repeat_seconds: float = DEFAULT_REPEAT_SECONDS
    state_file: Path = DEFAULT_STATE_FILE

    def __post_init__(self) -> None:
        object.__setattr__(
            self, 'poll_seconds',
            _parse_seconds(self.poll_seconds, DEFAULT_POLL_SECONDS, minimum=MIN_POLL_SECONDS),
        )
        object.__setattr__(
            self, 'repeat_seconds',
            _parse_seconds(self.repeat_seconds, DEFAULT_REPEAT_SECONDS, minimum=MIN_REPEAT_SECONDS),
        )

    def not_ready_reason(self) -> str:
        if not self.enabled:
            return '未启用 GRAFANA_ALERT_ENABLED'
        if not self.token:
            return '未配置 GRAFANA_ALERT_TOKEN'
        if any(char in self.token for char in '\r\n'):
            return 'GRAFANA_ALERT_TOKEN 格式无效'
        if not self.url:
            return '未配置 GRAFANA_ALERT_URL'
        if not self.group_id or not self.group_id.isdigit():
            return '未配置有效的 GRAFANA_ALERT_GROUP_ID'
        try:
            alerts_url(self.url)
        except ValueError as exc:
            return str(exc)
        return ''

    @property
    def ready(self) -> bool:
        return not self.not_ready_reason()

    @property
    def state_path(self) -> Path:
        return Path(self.state_file)


def _raw_private(key: str) -> str | None:
    return private_env.get_private_optional(key)


def _resolve_state_path(raw: str | None) -> Path:
    text = '' if raw is None else str(raw).strip()
    if not text:
        return DEFAULT_STATE_FILE
    path = Path(text).expanduser()
    if path.is_absolute():
        return path
    return REPO_ROOT / path


def load_config(getter: Callable[[str], str | None] | None = None) -> Config:
    """读取配置；``getter`` 可注入，便于测试（返回 None 表示未配置）。"""
    get = getter or _raw_private

    def raw(key: str) -> str | None:
        value = get(key)
        return None if value is None else str(value)

    def text_or_default(key: str, default: str) -> str:
        value = raw(key)
        if value is None:
            return default
        value = value.strip()
        return value if value else default

    enabled_raw = raw('GRAFANA_ALERT_ENABLED')
    enabled = bool(enabled_raw is not None and enabled_raw.strip().lower() in _BOOL_TRUE)
    url = text_or_default('GRAFANA_ALERT_URL', DEFAULT_URL)
    token = (raw('GRAFANA_ALERT_TOKEN') or '').strip()
    ca_file = (raw('GRAFANA_ALERT_CA_FILE') or '').strip()
    group_raw = raw('GRAFANA_ALERT_GROUP_ID')
    group_id = DEFAULT_GROUP_ID if group_raw is None else group_raw.strip()
    at_raw = raw('GRAFANA_ALERT_AT_QQS')
    at_qqs = DEFAULT_AT_QQS if at_raw is None else at_raw.strip()
    poll_seconds = _parse_seconds(
        raw('GRAFANA_ALERT_POLL_SECONDS'), DEFAULT_POLL_SECONDS, minimum=MIN_POLL_SECONDS
    )
    repeat_seconds = _parse_seconds(
        raw('GRAFANA_ALERT_REPEAT_SECONDS'), DEFAULT_REPEAT_SECONDS, minimum=MIN_REPEAT_SECONDS
    )
    state_file = _resolve_state_path(raw('GRAFANA_ALERT_STATE_FILE'))
    return Config(
        enabled=enabled,
        url=url,
        token=token,
        ca_file=ca_file,
        group_id=group_id,
        at_qqs=at_qqs,
        poll_seconds=poll_seconds,
        repeat_seconds=repeat_seconds,
        state_file=state_file,
    )


def alerts_url(base_url: str) -> str:
    """把 Grafana 根地址（可含子路径）转成 Alertmanager v2 告警端点。"""
    url = str(base_url or '').strip()
    if not url:
        raise ValueError('缺少 Grafana 地址')
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ('http', 'https'):
        raise ValueError('Grafana 地址须以 http:// 或 https:// 开头')
    if not parts.netloc:
        raise ValueError('Grafana 地址缺少主机名')
    if '@' in parts.netloc:
        raise ValueError('Grafana 地址不能包含账号信息')
    if scheme == 'http' and not _is_loopback_host(parts.hostname or ''):
        raise ValueError('非回环地址须使用 https://（http 仅允许本机回环）')
    path = parts.path.rstrip('/')
    lowered = path.lower()
    for marker in _UI_MARKERS:
        index = lowered.find(marker)
        if index >= 0:
            path = path[:index]
            lowered = path.lower()
            break
    if '/api/alertmanager/' in lowered:
        if not lowered.endswith('/api/v2/alerts'):
            path = path.rstrip('/') + '/api/v2/alerts'
    else:
        path = path.rstrip('/') + ALERTS_PATH
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params.update({'active': 'true', 'silenced': 'false', 'inhibited': 'false'})
    return urlunsplit((scheme, parts.netloc, path, urlencode(params, doseq=True), ''))


def _ssl_verify(config: Config) -> str | bool:
    if config.ca_file:
        path = Path(config.ca_file).expanduser()
        if path.is_file():
            return str(path)
        logger.warning(f'[grafana_alert] CA 文件不存在或不可读，回退系统 CA 校验：{config.ca_file}')
    return True


def client_options(config: Config) -> dict[str, Any]:
    return {
        'headers': {
            'Authorization': f'Bearer {config.token}',
            'Accept': 'application/json',
        },
        'timeout': httpx.Timeout(REQUEST_TIMEOUT, connect=CONNECT_TIMEOUT),
        'verify': _ssl_verify(config),
        'follow_redirects': False,
        # 内网 Grafana 不走上游 HTTP(S)_PROXY，避免请求和鉴权头被代理转发。
        'trust_env': False,
    }


def _redact(text: str, secret: str) -> str:
    value = str(text)
    if secret:
        value = value.replace(secret, '[redacted]')
    return value


async def fetch_alerts(config: Config, client: httpx.AsyncClient) -> Any:
    url = alerts_url(config.url)
    response = await client.get(url)
    status = int(getattr(response, 'status_code', 0))
    if not 200 <= status < 300:
        raise AlertFetchError(f'HTTP {status}')
    try:
        return response.json()
    except ValueError as exc:
        raise logic.AlertParseError('响应不是有效 JSON') from exc


def _pick_bot():
    bots = get_bots()
    return next(iter(bots.values()), None) if bots else None


def notification_message(config: Config, notification: dict[str, Any]) -> Message:
    parts = logic.build_notification_parts(notification, at_qqs=config.at_qqs)
    return Message([
        MessageSegment(type=part['type'], data=part['data'])
        for part in parts
    ])


async def send_notification(config: Config, notification: dict[str, Any]) -> bool:
    bot = _pick_bot()
    if bot is None:
        logger.warning('[grafana_alert] 发送失败：没有已连接的 Bot')
        return False
    kind = str(notification.get('kind') or 'firing')
    fingerprint = str(notification.get('fingerprint') or '')
    message = notification_message(config, notification)
    try:
        await asyncio.wait_for(
            bot.call_api('send_group_msg', group_id=int(config.group_id), message=message),
            timeout=SEND_TIMEOUT,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - QQ 侧失败保留 pending 下轮重试
        detail = _redact(str(exc), config.token)[:160]
        logger.warning(
            f'[grafana_alert] 发送失败 kind={kind} fp={fingerprint[:16]} '
            f'{type(exc).__name__}: {detail}'
        )
        return False
    logger.info(f'[grafana_alert] 已发送 kind={kind} fp={fingerprint[:16]}')
    return True


async def run_cycle(
    config: Config,
    state: dict[str, Any],
    *,
    fetch: Callable[[], Any],
    deliver: Callable[[dict[str, Any]], Any],
    now: float | None = None,
) -> dict[str, Any]:
    """执行一次轮询 + 投递；纯异步、依赖可注入，便于测试。"""
    moment = time.time() if now is None else float(now)
    try:
        payload = await fetch()
        alerts = logic.parse_alerts(payload)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - API/解析失败只跳过状态推进
        detail = _redact(str(exc), config.token)[:160]
        logger.warning(f'[grafana_alert] 拉取告警失败：{type(exc).__name__}: {detail}')
        state = logic.handle_poll_error(state)
    else:
        state, _ = logic.process_poll(
            state, alerts, moment, repeat_seconds=config.repeat_seconds
        )

    for notification in list(state.get('pending') or []):
        try:
            delivered = await deliver(notification)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单条失败不阻塞其他告警
            detail = _redact(str(exc), config.token)[:160]
            logger.warning(
                f'[grafana_alert] 通知投递异常：{type(exc).__name__}: {detail}'
            )
            delivered = False
        if delivered:
            state = logic.mark_notification_sent(state, notification, sent_at=moment)
    return state


def load_state(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    try:
        raw = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        return logic.new_state()
    except OSError as exc:
        logger.warning(f'[grafana_alert] 状态文件读取失败，使用空状态：{type(exc).__name__}')
        return logic.new_state()
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning('[grafana_alert] 状态文件不是有效 JSON，使用空状态')
        return logic.new_state()
    return logic.normalize_state(payload)


def save_state(path: Path | str, state: dict[str, Any]) -> None:
    """原子写入状态文件，权限固定 0600。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.grafana-alert-state-', dir=str(target.parent))
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(
                logic.normalize_state(state), handle,
                ensure_ascii=False, indent=2, sort_keys=True,
            )
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


async def _worker_loop(
    config: Config,
    state: dict[str, Any],
    *,
    fetch: Callable[[], Any],
    deliver: Callable[[dict[str, Any]], Any],
    sleep: Callable[[float], Any],
    max_cycles: int | None,
) -> dict[str, Any]:
    persisted = copy.deepcopy(state)
    cycles = 0
    while True:
        try:
            state = await run_cycle(config, state, fetch=fetch, deliver=deliver)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台任务异常隔离
            detail = _redact(str(exc), config.token)[:160]
            logger.warning(f'[grafana_alert] 轮询异常：{type(exc).__name__}: {detail}')
            state = logic.handle_poll_error(state)
        if state != persisted:
            try:
                save_state(config.state_path, state)
                persisted = copy.deepcopy(state)
            except Exception as exc:  # noqa: BLE001 - 状态写入失败不能中断轮询
                logger.warning(f'[grafana_alert] 状态文件写入失败：{type(exc).__name__}')
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return state
        await sleep(config.poll_seconds)


async def run_worker(
    config: Config | None = None,
    *,
    fetch: Callable[[], Any] | None = None,
    deliver: Callable[[dict[str, Any]], Any] | None = None,
    sleep: Callable[[float], Any] | None = None,
    max_cycles: int | None = None,
) -> dict[str, Any] | None:
    config = config or load_config()
    reason = config.not_ready_reason()
    if reason:
        logger.info(f'[grafana_alert] 未启动：{reason}')
        return None
    pause = sleep or asyncio.sleep
    sender = deliver or (lambda note: send_notification(config, note))
    state = load_state(config.state_path)
    if fetch is not None:
        return await _worker_loop(
            config, state, fetch=fetch, deliver=sender, sleep=pause, max_cycles=max_cycles
        )
    options = client_options(config)
    try:
        async with httpx.AsyncClient(**options) as client:
            async def default_fetch() -> Any:
                return await fetch_alerts(config, client)

            return await _worker_loop(
                config, state, fetch=default_fetch, deliver=sender, sleep=pause, max_cycles=max_cycles
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 客户端创建/关闭失败不拖垮主进程
        detail = _redact(str(exc), config.token)[:160]
        logger.warning(f'[grafana_alert] 轮询任务退出：{type(exc).__name__}: {detail}')
        return state


async def _run_task(config: Config) -> None:
    try:
        await run_worker(config)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务异常不外溢
        detail = _redact(str(exc), config.token)[:160]
        logger.warning(f'[grafana_alert] 后台任务异常：{type(exc).__name__}: {detail}')


@get_driver().on_startup
async def start() -> None:
    global _task
    config = load_config()
    reason = config.not_ready_reason()
    if reason:
        logger.info(f'[grafana_alert] 未启动：{reason}')
        return
    if _task is not None and not _task.done():
        return
    _task = asyncio.create_task(_run_task(config))


@get_driver().on_shutdown
async def stop() -> None:
    global _task
    task = _task
    _task = None
    if task is None:
        return
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
