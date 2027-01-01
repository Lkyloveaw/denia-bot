"""CrowdSec 每日新增封禁日报：后台拉取、分页发 QQ 群、ack 与断点去重。

纯校验/格式化/分页/状态结构在 ``crowdsec_report_logic.py``，本模块只做
NoneBot 接线、本地 runner 调用、状态文件读写与 OneBot 发送。

配置（全部从进程环境 / ``local/bot.env`` / ``nonebot/.env`` 经
``private_env.get_private_optional`` 读取）：

- ``CROWDSEC_REPORT_ENABLED``：默认 ``false``，仅 ``{1,true,yes,on,是,开}`` 启用；
- ``CROWDSEC_REPORT_GROUP_ID``：启用时必填纯数字群号；留空回退
  ``QQBOT_OPS_ALLOWED_GROUP``；都非法时安全不启动并 warning；
- ``CROWDSEC_REPORT_AT_QQS``：可选，首页开头 @ 的 QQ 号，逗号/空格分隔；
- ``CROWDSEC_REPORT_POLL_SECONDS``：默认 300，最小 30；
- ``CROWDSEC_REPORT_STATE_FILE``：默认 ``nonebot/data/crowdsec_report_state.json``；
  绝对路径原样，相对路径相对仓库根；展开失败按非法配置安全不启动并 warning；
- ``QQBOT_OPS_RUNNER`` / ``QQBOT_OPS_PYTHON``：复用 Ybbubble-Ops 的受信任本地
  runner 与解释器配置（解释器默认当前 ``sys.executable``）。

投递语义：每页发送成功拿到非零有符号整数 ``message_id``（十进制最多 64 位，支持负数）后才追加并立即原子落盘
（状态文件权限 0600），全部页发完置 ``sent_unacked``，随后调用 runner
``report-ack <report_id> <message_ids_csv>``（最多 200 个消息 ID）；ack 结果未知/
超时只重试 ack，不重发已有页。单份日报超过 200 页或本地已有 >200 个 message_id
时在发送任何页之前记录 error 并跳过该报告（不污染本地状态、不阻塞后续日期，需人工
处理服务端报告）。状态文件损坏（含非法 UTF-8）降级为空状态；``acked`` 保留 30 天
清理，``conflict`` 记录保留供人工核对。日志统一带 ``[crowdsec_report]`` 前缀，
只记录 report_id、页数、message_ids、状态与错误类别，不打印配置值、原始
stderr/stdout 或异常明文。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from nonebot import get_bots, get_driver, logger
from muicebot.plugin import PluginMetadata

try:
    import crowdsec_report_logic as logic
    import private_env
except ImportError:  # 不是从 nonebot 目录启动的，把工程根补进 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import crowdsec_report_logic as logic
    import private_env

__plugin_meta__ = PluginMetadata(
    name='crowdsec_report',
    description='拉取 CrowdSec 每日新增封禁日报并推送到 QQ 群（分页、ack、断点去重）',
    usage='后台自动运行，无需聊天指令',
)

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
DEFAULT_GROUP_ID = ''
DEFAULT_AT_QQS = logic.DEFAULT_AT_QQS
DEFAULT_POLL_SECONDS = logic.DEFAULT_POLL_SECONDS
MIN_POLL_SECONDS = logic.MIN_POLL_SECONDS
DEFAULT_STATE_FILE = ROOT / 'data' / 'crowdsec_report_state.json'
SEND_TIMEOUT = 20.0
RUNNER_TIMEOUT = 60.0
RUNNER_WRAPPER_TIMEOUT = 75.0
STATE_FILE_PREFIX = '.crowdsec-report-state-'
_task: asyncio.Task | None = None


class RunnerCallError(RuntimeError):
    """本地 runner 子进程调用失败；只携带错误类别，不带原始输出。"""

    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


class SendError(RuntimeError):
    """QQ 发送失败；只携带错误类别。"""

    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    group_id: str = DEFAULT_GROUP_ID
    at_qqs: str = DEFAULT_AT_QQS
    poll_seconds: float = DEFAULT_POLL_SECONDS
    state_file: Path = DEFAULT_STATE_FILE
    runner: str = ''
    python: str = ''
    config_error: str = ''

    def __post_init__(self) -> None:
        object.__setattr__(
            self, 'group_id',
            '' if self.group_id is None else str(self.group_id).strip(),
        )
        object.__setattr__(
            self, 'at_qqs',
            '' if self.at_qqs is None else str(self.at_qqs).strip(),
        )
        object.__setattr__(
            self, 'poll_seconds',
            logic.parse_poll_seconds(self.poll_seconds),
        )
        object.__setattr__(self, 'state_file', Path(self.state_file))
        object.__setattr__(
            self, 'runner',
            '' if self.runner is None else str(self.runner).strip(),
        )
        object.__setattr__(
            self, 'python',
            '' if self.python is None else str(self.python).strip(),
        )
        object.__setattr__(
            self, 'config_error',
            '' if self.config_error is None else str(self.config_error).strip(),
        )

    @property
    def python_executable(self) -> str:
        return self.python or sys.executable

    def not_ready_reason(self) -> str:
        if not self.enabled:
            return '未启用 CROWDSEC_REPORT_ENABLED'
        if self.config_error:
            return self.config_error
        if not logic.is_valid_group_id(self.group_id):
            return '未配置有效的 CROWDSEC_REPORT_GROUP_ID'
        return ''

    @property
    def ready(self) -> bool:
        return not self.not_ready_reason()

    @property
    def state_path(self) -> Path:
        return Path(self.state_file)


def runner_config_error(runner: str, python: str = '') -> str:
    """校验 runner 配置；可用返回空串。runner 必须是存在的绝对 .py 路径。"""
    if not runner:
        return '未配置 QQBOT_OPS_RUNNER'
    path = Path(runner)
    if not path.is_absolute() or path.suffix != '.py' or not path.is_file():
        return 'QQBOT_OPS_RUNNER 必须是存在的绝对 .py 路径'
    if python is not None and not isinstance(python, str):
        return 'QQBOT_OPS_PYTHON 配置无效'
    return ''


def _raw_private(key: str) -> str | None:
    return private_env.get_private_optional(key)


def load_config(getter: Callable[[str], str | None] | None = None) -> Config:
    """读取配置；``getter`` 可注入，返回 None 表示未配置。"""
    get = getter or _raw_private

    def raw(key: str) -> str | None:
        value = get(key)
        return None if value is None else str(value)

    enabled = logic.parse_enabled(raw('CROWDSEC_REPORT_ENABLED'))
    group_id = logic.resolve_group_id(
        raw('CROWDSEC_REPORT_GROUP_ID'), raw('QQBOT_OPS_ALLOWED_GROUP')
    )
    at_raw = raw('CROWDSEC_REPORT_AT_QQS')
    at_qqs = DEFAULT_AT_QQS if at_raw is None else at_raw.strip()
    poll_seconds = logic.parse_poll_seconds(raw('CROWDSEC_REPORT_POLL_SECONDS'))
    state_error = ''
    try:
        state_file = logic.resolve_state_path(
            raw('CROWDSEC_REPORT_STATE_FILE'), repo_root=REPO_ROOT
        )
    except (ValueError, RuntimeError, OSError):
        state_file = DEFAULT_STATE_FILE
        state_error = 'CROWDSEC_REPORT_STATE_FILE 路径无效'
    runner = (raw('QQBOT_OPS_RUNNER') or '').strip()
    python = (raw('QQBOT_OPS_PYTHON') or '').strip() or sys.executable
    return Config(
        enabled=enabled,
        group_id=group_id,
        at_qqs=at_qqs,
        poll_seconds=poll_seconds,
        state_file=state_file,
        runner=runner,
        python=python,
        config_error=state_error,
    )


# ---------------------------------------------------------------------------
# 状态文件
# ---------------------------------------------------------------------------

def load_state(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    try:
        raw = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        return logic.new_state()
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        logger.warning(f'[crowdsec_report] 状态文件读取失败，使用空状态 error={type(exc).__name__}')
        return logic.new_state()
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning('[crowdsec_report] 状态文件不是有效 JSON，使用空状态')
        return logic.new_state()
    return logic.normalize_state(payload)


def save_state(path: Path | str, state: dict[str, Any]) -> None:
    """原子写入状态文件，权限固定 0600。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=STATE_FILE_PREFIX, dir=str(target.parent))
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


# ---------------------------------------------------------------------------
# runner 与 QQ 发送
# ---------------------------------------------------------------------------

def _run_subprocess_sync(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding='utf-8',
        errors='replace',
        timeout=RUNNER_TIMEOUT,
        check=False,
    )


async def call_runner_subprocess(argv: list[str]) -> dict[str, Any]:
    """在线程里调用受信任 runner（subprocess 60s，外层 to_thread 75s）。"""
    try:
        proc = await asyncio.wait_for(
            asyncio.to_thread(_run_subprocess_sync, argv),
            timeout=RUNNER_WRAPPER_TIMEOUT,
        )
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise RunnerCallError('timeout') from exc
    except subprocess.TimeoutExpired as exc:
        raise RunnerCallError('timeout') from exc
    except OSError as exc:
        raise RunnerCallError('oserror') from exc
    if proc.returncode != 0:
        raise RunnerCallError('exit_code')
    try:
        return logic.parse_runner_stdout(proc.stdout or '')
    except logic.RunnerProtocolError as exc:
        raise RunnerCallError(exc.category) from exc


def _pick_bot():
    bots = get_bots()
    return next(iter(bots.values()), None) if bots else None


async def send_group_message(group_id: int, parts: list[dict[str, Any]]) -> Any:
    """通过 OneBot ``send_group_msg`` 发送一页；失败抛 :class:`SendError`。"""
    try:
        bot = _pick_bot()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 获取 Bot 失败按发送失败处理
        raise SendError(type(exc).__name__) from exc
    if bot is None:
        raise SendError('no_bot')
    try:
        return await asyncio.wait_for(
            bot.call_api('send_group_msg', group_id=int(group_id), message=parts),
            timeout=SEND_TIMEOUT,
        )
    except asyncio.CancelledError:
        raise
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise SendError('timeout') from exc
    except SendError:
        raise
    except Exception as exc:  # noqa: BLE001 - 不记录异常明文
        raise SendError(type(exc).__name__) from exc


def message_id_from_response(response: Any) -> int | None:
    if not isinstance(response, dict):
        return None
    value = response.get('message_id')
    if type(value) is int and value != 0 and abs(value) <= logic.MAX_MESSAGE_ID:
        return value
    return None


# ---------------------------------------------------------------------------
# 单份日报状态机
# ---------------------------------------------------------------------------

def _log_send_failure(report_id: str, page: int, total: int, category: str) -> None:
    logger.warning(
        f'[crowdsec_report] 发送失败 report_id={report_id} '
        f'page={page}/{total} error={category}'
    )


def _save_or_log(config: Config, state: dict[str, Any], report_id: str = '') -> bool:
    try:
        save_state(config.state_path, state)
    except Exception as exc:  # noqa: BLE001 - 落盘失败按暂时失败处理
        logger.warning(
            f'[crowdsec_report] 状态写入失败 report_id={report_id} '
            f'error={type(exc).__name__}'
        )
        return False
    return True


async def _ack_report(
    config: Config,
    state: dict[str, Any],
    record: dict[str, Any],
    report_id: str,
    *,
    runner_call: Callable[[list[str]], Any],
    now_text: str,
) -> str:
    message_ids = list(record['message_ids'])
    status = record['status']
    try:
        argv = logic.build_ack_argv(
            config.python_executable, config.runner, report_id, message_ids
        )
    except ValueError:
        logger.error(
            f'[crowdsec_report] 本地状态无效 report_id={report_id} '
            f'message_ids={message_ids} status={status} error=invalid_state'
        )
        return 'stop'
    try:
        payload = await runner_call(argv)
    except asyncio.CancelledError:
        raise
    except logic.RunnerProtocolError as exc:
        logger.warning(
            f'[crowdsec_report] ack 失败 report_id={report_id} '
            f'message_ids={message_ids} status={status} error={exc.category}'
        )
        return 'stop'
    except RunnerCallError as exc:
        logger.warning(
            f'[crowdsec_report] ack 失败 report_id={report_id} '
            f'message_ids={message_ids} status={status} error={exc.category}'
        )
        return 'stop'
    except Exception as exc:  # noqa: BLE001 - 只记录错误类别
        logger.warning(
            f'[crowdsec_report] ack 失败 report_id={report_id} '
            f'message_ids={message_ids} status={status} error={type(exc).__name__}'
        )
        return 'stop'
    try:
        result = logic.parse_ack_response(payload, report_id, message_ids)
    except logic.RunnerProtocolError as exc:
        logger.warning(
            f'[crowdsec_report] ack 响应无效 report_id={report_id} '
            f'message_ids={message_ids} status={status} error={exc.category}'
        )
        return 'stop'
    if result.outcome == 'acked':
        record['status'] = 'acked'
        record['acked_at'] = now_text
        record['updated_at'] = now_text
        if not _save_or_log(config, state, report_id):
            return 'stop'
        logger.info(
            f'[crowdsec_report] 已确认 report_id={report_id} '
            f'message_ids={message_ids} status=acked'
        )
        return 'done'
    if result.outcome == 'done':
        record['status'] = 'acked'
        record['acked_at'] = now_text
        record['updated_at'] = now_text
        if not _save_or_log(config, state, report_id):
            return 'stop'
        logger.info(
            f'[crowdsec_report] 已结束 report_id={report_id} '
            f'message_ids={message_ids} status=acked error={result.error_code}'
        )
        return 'done'
    if result.outcome == 'conflict':
        record['status'] = 'conflict'
        record['acked_at'] = None
        record['updated_at'] = now_text
        if not _save_or_log(config, state, report_id):
            return 'stop'
        logger.warning(
            f'[crowdsec_report] 确认冲突 report_id={report_id} '
            f'message_ids={message_ids} status=conflict error={result.error_code}'
        )
        return 'done'
    category = result.error_code or result.outcome
    logger.warning(
        f'[crowdsec_report] ack 失败 report_id={report_id} '
        f'message_ids={message_ids} status={status} error={category}'
    )
    return 'stop'


async def _process_report(
    config: Config,
    state: dict[str, Any],
    report: dict[str, Any],
    pages: list[str],
    *,
    sender: Callable[[int, list[dict[str, Any]]], Any],
    runner_call: Callable[[list[str]], Any],
    now_ts: float,
) -> str:
    """处理单份日报；返回 ``done``（继续下一份）、``skip``（跳过该报告）或 ``stop``（本轮退避）。"""
    report_id = report['report_id']
    total_pages = len(pages)
    now_text = logic.now_iso(now_ts)
    reports_state = state['reports']
    if total_pages > logic.MAX_ACK_MESSAGE_IDS:
        logger.error(
            f'[crowdsec_report] 日报页数超过 ack 上限 report_id={report_id} '
            f'pages={total_pages} limit={logic.MAX_ACK_MESSAGE_IDS} '
            f'error=too_many_pages'
        )
        return 'skip'
    record = reports_state.get(report_id)
    if (
        record is not None
        and len(record.get('message_ids') or []) > logic.MAX_ACK_MESSAGE_IDS
    ):
        logger.error(
            f'[crowdsec_report] 本地 message_ids 超过 ack 上限 report_id={report_id} '
            f'message_ids_count={len(record["message_ids"])} '
            f'limit={logic.MAX_ACK_MESSAGE_IDS} error=too_many_message_ids'
        )
        return 'skip'
    if record is None:
        record = {
            'status': 'sending',
            'total_pages': total_pages,
            'message_ids': [],
            'updated_at': now_text,
            'acked_at': None,
        }
        reports_state[report_id] = record
        if not _save_or_log(config, state, report_id):
            return 'stop'
        logger.info(
            f'[crowdsec_report] 新日报 report_id={report_id} '
            f'pages={total_pages} status=sending message_ids=[]'
        )
    else:
        status = record['status']
        if status == 'conflict':
            logger.warning(
                f'[crowdsec_report] 跳过冲突日报 report_id={report_id} '
                f'status=conflict'
            )
            return 'done'
        if record['total_pages'] != total_pages:
            logger.error(
                f'[crowdsec_report] 页数不一致 report_id={report_id} '
                f'expected_pages={record["total_pages"]} actual_pages={total_pages} '
                f'status={status} error=page_count_mismatch'
            )
            return 'stop'
        # 发送或 ack 前确保本地意图已落盘（例如上次落盘失败后恢复）。
        if not _save_or_log(config, state, report_id):
            return 'stop'

    if record['status'] == 'sending':
        sent_ids = record['message_ids']
        if len(sent_ids) > total_pages:
            logger.error(
                f'[crowdsec_report] 本地状态无效 report_id={report_id} '
                f'message_ids={sent_ids} status=sending error=invalid_state'
            )
            return 'stop'
        for page_index in range(len(sent_ids), total_pages):
            parts = logic.build_message_parts(
                pages[page_index],
                at_qqs=config.at_qqs,
                include_at=(page_index == 0),
            )
            try:
                response = await sender(int(config.group_id), parts)
            except asyncio.CancelledError:
                raise
            except SendError as exc:
                _log_send_failure(report_id, page_index + 1, total_pages, exc.category)
                return 'stop'
            except (asyncio.TimeoutError, TimeoutError):
                _log_send_failure(report_id, page_index + 1, total_pages, 'timeout')
                return 'stop'
            except Exception as exc:  # noqa: BLE001 - 只记录错误类别
                _log_send_failure(
                    report_id, page_index + 1, total_pages, type(exc).__name__
                )
                return 'stop'
            message_id = message_id_from_response(response)
            if message_id is None:
                _log_send_failure(
                    report_id, page_index + 1, total_pages, 'invalid_response'
                )
                return 'stop'
            record['message_ids'].append(message_id)
            record['updated_at'] = now_text
            if len(record['message_ids']) == total_pages:
                record['status'] = 'sent_unacked'
            if not _save_or_log(config, state, report_id):
                return 'stop'
            logger.info(
                f'[crowdsec_report] 已发送 report_id={report_id} '
                f'page={page_index + 1}/{total_pages} '
                f'message_id={message_id} status={record["status"]} '
                f'message_ids={record["message_ids"]}'
            )
        if record['status'] == 'sending':
            # 断点恢复时可能所有页已发送但状态仍停留在 sending。
            if len(record['message_ids']) != total_pages:
                logger.error(
                    f'[crowdsec_report] 本地状态无效 report_id={report_id} '
                    f'message_ids={record["message_ids"]} status=sending '
                    f'error=incomplete_pages'
                )
                return 'stop'
            record['status'] = 'sent_unacked'
            record['updated_at'] = now_text
            if not _save_or_log(config, state, report_id):
                return 'stop'

    if record['status'] in ('sent_unacked', 'acked'):
        if len(record['message_ids']) != record['total_pages'] or not record['message_ids']:
            logger.error(
                f'[crowdsec_report] 本地状态无效 report_id={report_id} '
                f'message_ids={record["message_ids"]} '
                f'status={record["status"]} error=missing_message_ids'
            )
            return 'stop'
        return await _ack_report(
            config, state, record, report_id,
            runner_call=runner_call, now_text=now_text,
        )

    logger.error(
        f'[crowdsec_report] 本地状态无效 report_id={report_id} '
        f'status={record["status"]} error=invalid_state'
    )
    return 'stop'


# ---------------------------------------------------------------------------
# 轮询周期与后台任务
# ---------------------------------------------------------------------------

async def run_cycle(
    config: Config,
    state: dict[str, Any],
    *,
    failures: int = 0,
    runner_call: Callable[[list[str]], Any] | None = None,
    sender: Callable[[int, list[dict[str, Any]]], Any] | None = None,
    now_fn: Callable[[], float] | None = None,
) -> tuple[dict[str, Any], int, float]:
    """执行一轮：拉取 pending → 顺序处理日报；返回 (state, failures, next_delay)。"""
    call = runner_call or call_runner_subprocess
    send = sender or send_group_message
    moment = time.time() if now_fn is None else float(now_fn())
    state = logic.normalize_state(state)
    pruned = logic.prune_acked(state, moment)
    if pruned != state:
        try:
            save_state(config.state_path, pruned)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                f'[crowdsec_report] 状态写入失败 error={type(exc).__name__}'
            )
            return state, failures + 1, logic.backoff(failures + 1)
        state = pruned

    argv = logic.build_pending_argv(config.python_executable, config.runner)
    try:
        payload = await call(argv)
    except asyncio.CancelledError:
        raise
    except (RunnerCallError, logic.RunnerProtocolError) as exc:
        failures += 1
        logger.warning(
            f'[crowdsec_report] 拉取待发日报失败 error={exc.category}'
        )
        return state, failures, logic.backoff(failures)
    except Exception as exc:  # noqa: BLE001 - 循环异常隔离
        failures += 1
        logger.warning(
            f'[crowdsec_report] 拉取待发日报失败 error={type(exc).__name__}'
        )
        return state, failures, logic.backoff(failures)

    try:
        reports = logic.parse_pending_response(payload)
    except logic.RunnerProtocolError as exc:
        failures += 1
        logger.warning(
            f'[crowdsec_report] 拉取待发日报失败 error={exc.category}'
        )
        return state, failures, logic.backoff(failures)

    failures = 0
    for report in reports:
        try:
            pages = logic.render_pages(report)
        except Exception as exc:  # noqa: BLE001 - 非法报告按失败处理
            failures += 1
            logger.warning(
                f'[crowdsec_report] 日报渲染失败 '
                f'report_id={report.get("report_id", "-")} '
                f'error={type(exc).__name__}'
            )
            return state, failures, logic.backoff(failures)
        try:
            outcome = await _process_report(
                config, state, report, pages,
                sender=send, runner_call=call, now_ts=moment,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单份异常隔离
            failures += 1
            logger.warning(
                f'[crowdsec_report] 处理日报异常 '
                f'report_id={report.get("report_id", "-")} '
                f'error={type(exc).__name__}'
            )
            return state, failures, logic.backoff(failures)
        if outcome == 'skip':
            continue
        if outcome == 'stop':
            failures += 1
            return state, failures, logic.backoff(failures)

    return state, failures, config.poll_seconds


async def _worker_loop(
    config: Config,
    state: dict[str, Any],
    *,
    runner_call: Callable[[list[str]], Any] | None,
    sender: Callable[[int, list[dict[str, Any]]], Any] | None,
    sleep: Callable[[float], Any],
    max_cycles: int | None,
    now_fn: Callable[[], float] | None,
) -> dict[str, Any]:
    failures = 0
    cycles = 0
    while True:
        try:
            state, failures, delay = await run_cycle(
                config, state,
                failures=failures,
                runner_call=runner_call,
                sender=sender,
                now_fn=now_fn,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台任务异常隔离
            failures += 1
            logger.warning(
                f'[crowdsec_report] 轮询异常 error={type(exc).__name__}'
            )
            delay = logic.backoff(failures)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return state
        await sleep(delay)


async def run_worker(
    config: Config | None = None,
    *,
    runner_call: Callable[[list[str]], Any] | None = None,
    sender: Callable[[int, list[dict[str, Any]]], Any] | None = None,
    sleep: Callable[[float], Any] | None = None,
    max_cycles: int | None = None,
    now_fn: Callable[[], float] | None = None,
) -> dict[str, Any] | None:
    config = config or load_config()
    reason = config.not_ready_reason()
    if reason:
        if config.enabled:
            logger.warning(f'[crowdsec_report] 配置无效，未启动：{reason}')
        else:
            logger.info(f'[crowdsec_report] 未启动：{reason}')
        return None
    if runner_call is None:
        problem = runner_config_error(config.runner, config.python)
        if problem:
            logger.warning(f'[crowdsec_report] 配置无效，未启动：{problem}')
            return None
    pause = sleep or asyncio.sleep
    state = load_state(config.state_path)
    return await _worker_loop(
        config, state,
        runner_call=runner_call,
        sender=sender,
        sleep=pause,
        max_cycles=max_cycles,
        now_fn=now_fn,
    )


async def _run_task(config: Config) -> None:
    attempt = 0
    while True:
        try:
            await run_worker(config)
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台任务异常自恢复重启
            attempt += 1
            logger.warning(
                f'[crowdsec_report] 后台任务异常，准备重启 '
                f'error={type(exc).__name__}'
            )
            await asyncio.sleep(logic.backoff(attempt))


@get_driver().on_startup
async def start() -> None:
    global _task
    config = load_config()
    reason = config.not_ready_reason()
    if not reason and config.enabled:
        reason = runner_config_error(config.runner, config.python)
    if reason:
        if config.enabled:
            logger.warning(f'[crowdsec_report] 配置无效，未启动：{reason}')
        else:
            logger.info(f'[crowdsec_report] 未启动：{reason}')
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
