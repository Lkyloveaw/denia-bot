"""Task queue orchestration for the assistant.

``process_next`` is synchronous on purpose: the dashboard calls it through
``asyncio.to_thread``, while tests can run it directly without an event loop or
worker thread.  The queue transition itself is atomic in :mod:`assistant.store`.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import tools
from .config import AssistantConfig
from .store import (
    DEFAULT_PATH,
    DEFAULT_WARMUP,
    TaskConflict,
    TaskNotFound,
    Store,
    validate_warmup,
)

log = logging.getLogger(__name__)


class TaskLimit(ValueError):
    """The queue, concurrency or daily budget refused a new task."""


def _day_start(now=None) -> float:
    stamp = time.time() if now is None else now
    return datetime.fromtimestamp(stamp).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp()


class AssistantService:
    """Public service façade used by the panel and by the worker."""

    def __init__(self, path=None, config=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.config = config if config is not None else AssistantConfig.from_env()

    def _store(self) -> Store:
        return Store(self.path)

    def _check_limits(self) -> None:
        store = self._store()
        config = self.config
        if store.count_status('queued') >= config.max_queued:
            raise TaskLimit(
                f'任务队列已满（最多 {config.max_queued} 个排队任务），请稍后再试'
            )
        if store.count_status('running') >= config.max_running:
            raise TaskLimit(
                f'同时执行的任务已达上限（{config.max_running} 个），请稍后再试'
            )
        if store.count_created_since(_day_start()) >= config.daily_cap:
            raise TaskLimit(
                f'今日任务数量已达上限（{config.daily_cap} 个），请明天再试'
            )

    def submit(self, tool, args=None, prompt='', actor='admin') -> dict:
        spec = tools.get_tool(tool)
        if spec.get('destructive'):
            raise PermissionError('破坏性工具不能直接入队，需人工二次确认')
        if not isinstance(actor, str):
            raise ValueError('actor 须为字符串')
        tools.authorize(spec, actor)
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise ValueError('args 须为对象')
        tools.validate_arguments(spec, args)
        if not isinstance(prompt, str):
            raise ValueError('prompt 须为字符串')
        if len(prompt) > 8000:
            raise ValueError('prompt 过长')
        try:
            json.dumps(args, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError('args 须为可序列化的 JSON 对象') from None
        self._check_limits()
        return self._store().create_task(
            task_id=uuid.uuid4().hex,
            tool=tool,
            args=args,
            prompt=prompt,
            actor=actor[:120],
        )

    def list_tasks(self, limit=50, status='') -> list[dict]:
        return self._store().list_tasks(limit=limit, status=status)

    def get_task(self, task_id: str) -> dict | None:
        return self._store().get_task(task_id)

    def cancel(self, task_id: str) -> dict:
        return self._store().cancel_task(task_id)

    def events(self, task_id=None, since=0) -> list[dict]:
        return self._store().events(task_id=task_id, since=since)

    def counts(self) -> dict:
        return self._store().counts()

    def process_next(self) -> dict | None:
        """Claim and execute one queued task, returning its final state."""
        task = self._store().claim_next()
        if task is None:
            return None
        started = time.monotonic()
        try:
            result = tools.execute(task['tool'], task['args'], actor=task['actor'])
            json.dumps(result, ensure_ascii=False, allow_nan=False)
        except Exception as exc:
            duration = time.monotonic() - started
            error = str(exc).strip() or exc.__class__.__name__
            log.warning('assistant tool %s failed: %s', task['tool'], error)
            return self._store().finish_task(
                task['id'], 'failed', error=error[:500], duration=duration
            )
        attachments = None
        if isinstance(result, dict) and isinstance(result.get('attachments'), list):
            # Copy the reference list; tool results are stored unchanged.
            attachments = list(result['attachments'])
        duration = time.monotonic() - started
        try:
            return self._store().finish_task(
                task['id'], 'done', result=result, attachments=attachments,
                duration=duration,
            )
        except ValueError as exc:
            log.warning('assistant tool %s returned invalid attachments: %s', task['tool'], exc)
            return self._store().finish_task(
                task['id'], 'failed', error=f'附件格式无效：{exc}'[:500],
                duration=duration,
            )

    def recover_running(self) -> int:
        return self._store().recover_running()

    def warmup(self) -> dict:
        return self._store().warmup()

    def save_warmup(self, config) -> dict:
        if not isinstance(config, dict):
            raise ValueError('暖场配置须为对象')
        unknown = set(config) - set(DEFAULT_WARMUP)
        if unknown:
            raise ValueError('暖场配置包含未知字段')
        merged = {**self.warmup(), **config}
        saved = validate_warmup(merged)
        return self._store().save_warmup(saved)


__all__ = [
    'AssistantService',
    'DEFAULT_WARMUP',
    'TaskConflict',
    'TaskLimit',
    'TaskNotFound',
]
