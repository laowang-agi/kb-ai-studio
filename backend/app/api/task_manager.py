"""In-process async task manager with SQLite persistence."""

from __future__ import annotations

import copy
import errno
import heapq
import hashlib
import json
import logging
import math
import os
import re
import sys
import threading
import time
import traceback
import uuid
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from fastapi import HTTPException

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID, get_current_user_id as get_context_user_id, normalize_user_id, user_context
from app.core.workflow_write_context import workflow_write_context
from app.services.project_write_lease_service import project_write_lease
from app.services.workflow_repository import MAX_ACTIVE_ITEMS_PER_USER
from app.api.task_registry import get_registered_task, get_registered_task_name
from app.api.task_priority import resolve_task_priority
from app.utils.release_log_filter import filter_text as filter_release_log_text

logger = logging.getLogger(__name__)
_task_console_task_id: ContextVar[str] = ContextVar("task_console_task_id", default="")
_task_console_user_id: ContextVar[str] = ContextVar("task_console_user_id", default="")
_task_console_worker_id: ContextVar[str] = ContextVar("task_console_worker_id", default="")
_task_console_attempts: ContextVar[int] = ContextVar("task_console_attempts", default=0)
_task_console_fair_claim_started_at: ContextVar[str] = ContextVar(
    "task_console_fair_claim_started_at",
    default="",
)
_task_console_stream_proxy_lock = threading.Lock()
_task_console_stream_proxy_installed = False
_task_console_thread_patch_installed = False
_task_console_original_thread_start = None
_workflow_execution_locks_guard = threading.Lock()


@dataclass
class _WorkflowExecutionThreadLock:
    lock: threading.Lock
    references: int = 0


_workflow_execution_locks: dict[str, _WorkflowExecutionThreadLock] = {}
_TASK_SUBMISSION_PAUSED_KEY = "task_submission_paused"
_TASK_SUBMISSION_PAUSE_MESSAGE_KEY = "task_submission_pause_message"
_TASK_SUBMISSION_PAUSE_UPDATED_AT_KEY = "task_submission_pause_updated_at"
_DEFAULT_TASK_SUBMISSION_PAUSE_MESSAGE = "系统维护中，暂时暂停提交新任务，请稍后再试。"
MAX_PENDING_WORKFLOW_GPU_TASKS = 8
WORKFLOW_GPU_PENDING_LIMIT_ENV = "WORKFLOW_GPU_PENDING_LIMIT"
_DEFAULT_QUEUE_CAPACITIES = {
    "gpu": 2,
    "cpu": 2,
    "subtitle": 2,
    "io": 4,
    "content_safety": 1,
    # KB production has no dedicated default worker.
    "default": 0,
}
_DEFAULT_QUEUE_PENDING_LIMITS = {
    "gpu": 12,
    "cpu": 20,
    "subtitle": 20,
    "io": 50,
    "content_safety": 20,
    "default": 20,
}
_GPU_INFRASTRUCTURE_TIMEOUT_CODES = frozenset(
    {
        "GPU_MEMORY_ADMISSION_TIMEOUT",
        "GPU_SLOT_WAIT_TIMEOUT",
    }
)
_TTS_PROJECT_TASK_TYPES = frozenset(
    {
        "tts_v2_library_clone",
        "tts_v3_library_clone",
    }
)
_METAHUMAN_PROJECT_TASK_TYPES = frozenset({"metahuman_generate"})
_USER_CONSOLE_LOG_TAIL_BYTES = 1024 * 1024
_USER_PROGRESS_TASK_LIMIT = 5
_USER_PROGRESS_EVENT_LIMIT = 12
_BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
_PUBLIC_SECRET_RE = re.compile(
    r"(?P<key>\b(?:password|passwd|token|secret|cookie|api_key|apikey|storage_state)\b)"
    r"(?P<sep>\s*[:=]\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s,，;；]+)",
    re.IGNORECASE,
)
_PUBLIC_AUTH_RE = re.compile(r"(?i)(Authorization\s*[:=]\s*)(Bearer\s+)?[A-Za-z0-9._~+/=-]+")
_PUBLIC_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+")
_PUBLIC_PROJECT_PATH_RE = re.compile(
    r"(?P<prefix>(?:/[A-Za-z0-9._-]+)*/backend/data/projects/_users/)"
    r"(?P<user>user_[A-Za-z0-9]+(?:-[A-Za-z0-9]+)?)/"
    r"(?P<project>[^/\s,，;；)\]\}]+)"
    r"(?P<rest>/[^\s,，;；)\]\}]+)?"
)
_PUBLIC_MODEL_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._-]+)*/backend/models/(?P<model>[^\s,，;；)\]\}]+)")
_PUBLIC_SERVER_PATH_RE = re.compile(
    r"(?<![\w:])/(?:opt/kb-ai|app|tmp|var/tmp|home/ubuntu|mnt|data|workspace|root|usr(?:/local)?)[^\s,，;；)\]\}]+"
)
_PUBLIC_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,，;；)\]\}]+")
_PUBLIC_USER_ID_RE = re.compile(r"user_[A-Za-z0-9]{12,}(?:-[A-Za-z0-9]{6,})?")
_PUBLIC_WORKER_RE = re.compile(r"\bworker=(?P<worker>[^\s,，;；)\]\}]+)")
_PUBLIC_GPU_DEVICE_RE = re.compile(r"(检测到GPU:\s*).+")


def task_log(
    stage: str,
    message: str,
    *,
    level: str = "user",
    fields: dict[str, Any] | None = None,
    progress: float | None = None,
    progress_visible: bool | None = None,
    task_id: str | None = None,
) -> None:
    """Record a structured task milestone for the current running task."""
    TaskManager.log_current_task(
        stage,
        message,
        level=level,
        fields=fields,
        progress=progress,
        progress_visible=progress_visible,
        task_id=task_id,
    )


def current_task_claim_generation() -> dict[str, Any]:
    """Return the immutable queued-claim generation bound to this handler."""

    return {
        "task_id": str(_task_console_task_id.get("") or ""),
        "worker_id": str(_task_console_worker_id.get("") or ""),
        "attempts": int(_task_console_attempts.get(0) or 0),
        "fair_claim_started_at": str(
            _task_console_fair_claim_started_at.get("") or ""
        ),
    }


class _TaskConsoleStream:
    """Tee process stdout/stderr into the currently executing task log."""

    def __init__(self, wrapped):
        self._wrapped = wrapped
        self._write_lock = threading.RLock()

    def write(self, text):
        with self._write_lock:
            result = self._wrapped.write(text)
            task_id = _task_console_task_id.get("")
            user_id = _task_console_user_id.get("")
            if task_id and text:
                manager_cls = globals().get("TaskManager")
                if manager_cls is not None:
                    manager_cls._append_task_raw_console_text(task_id, str(text), user_id=user_id)
            return result

    def flush(self):
        return self._wrapped.flush()

    def isatty(self):
        return self._wrapped.isatty()

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowGpuTaskQuotaExceeded(RuntimeError):
    """Raised when an atomic batch-workflow GPU admission check is full."""

    def __init__(self, limit: int | None = None):
        self.limit = get_workflow_gpu_pending_limit() if limit is None else int(limit)
        super().__init__(f"batch workflow GPU task limit reached: {self.limit}")


def get_workflow_gpu_pending_limit() -> int:
    """Return the per-user queued batch GPU limit (default: eight).

    Invalid/non-positive environment values deliberately fall back to the
    production-safe default instead of disabling admission control.
    """

    raw = str(os.getenv(WORKFLOW_GPU_PENDING_LIMIT_ENV, "") or "").strip()
    if not raw:
        return MAX_PENDING_WORKFLOW_GPU_TASKS
    try:
        value = int(raw)
    except ValueError:
        logger.warning(
            "invalid %s=%r; using default %s",
            WORKFLOW_GPU_PENDING_LIMIT_ENV,
            raw,
            MAX_PENDING_WORKFLOW_GPU_TASKS,
        )
        return MAX_PENDING_WORKFLOW_GPU_TASKS
    if value < 1:
        logger.warning(
            "non-positive %s=%r; using default %s",
            WORKFLOW_GPU_PENDING_LIMIT_ENV,
            raw,
            MAX_PENDING_WORKFLOW_GPU_TASKS,
        )
        return MAX_PENDING_WORKFLOW_GPU_TASKS
    return value


@dataclass
class TaskInfo:
    task_id: str
    task_type: str
    status: TaskStatus
    created_at: str
    project_name: str = ""
    step_key: str = ""
    user_id: str = DEFAULT_USER_ID
    queue_name: str = "default"
    handler_name: str = ""
    payload: Optional[dict[str, Any]] = None
    priority: int = 0
    worker_id: str = ""
    lease_expires_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    attempts: int = 0
    max_attempts: int = 1
    idempotency_key: str = ""
    admission_counted: bool = True
    fair_cost_estimate: float = 0
    fair_claim_started_at: str = ""
    scheduler_delay_seconds: float = 0
    effective_priority: int = 0
    message: str = ""
    next_message: str = ""
    progress: float = 0
    progress_visible: bool = False
    context: Optional[dict[str, Any]] = None
    result: Optional[Any] = None
    error: Optional[str] = None
    updated_at: Optional[str] = None


class TaskManager:
    """Thread-pool backed task manager that persists task state to SQLite."""

    def __init__(self, max_workers: int = 4):
        init_local_db()
        self._tasks: Dict[str, TaskInfo] = {}
        self._lock = threading.Lock()
        self._queue_position_cache_lock = threading.Lock()
        self._queue_position_cache: dict[str, tuple[float, dict[str, dict[str, int]]]] = {}
        self._queue_position_build_locks: dict[str, threading.Lock] = {}
        self._queue_position_cache_epochs: dict[str, int] = {}
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._queue_enabled = self._is_queue_enabled()
        if self._should_mark_incomplete_failed_on_start():
            self._mark_incomplete_tasks_failed()

    def submit(
        self,
        task_type: str,
        fn: Callable,
        *args,
        task_context: Optional[dict[str, Any]] = None,
        pass_task_id: bool = False,
        task_id_override: Optional[str] = None,
        persist_transaction_callback: Optional[Callable[[Any], None]] = None,
        internal_continuation: bool = False,
        **kwargs,
    ) -> str:
        paused = self.get_submission_maintenance_state()
        if paused["enabled"]:
            raise HTTPException(status_code=503, detail=paused["message"] or _DEFAULT_TASK_SUBMISSION_PAUSE_MESSAGE)

        task_id = str(task_id_override or uuid.uuid4().hex[:12]).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id):
            raise ValueError("invalid internal task id")
        if task_id_override and self._load_task(task_id) is not None:
            raise ValueError("internal task id already exists")
        now = self._now()
        context = dict(task_context or {})
        context["user_id"] = normalize_user_id(context.get("user_id") or get_context_user_id())
        self._ensure_batch_project_task_allowed(context)
        is_internal_continuation = bool(
            internal_continuation
            or str(context.get("workflow_item_id") or "").strip()
            or context.get("workflow_continuation")
            or context.get("internal_continuation")
        )
        context["internal_continuation"] = is_internal_continuation
        registered_name = get_registered_task_name(fn)
        registered_task = get_registered_task(registered_name) if registered_name else None
        queue_name = str(context.get("queue_name") or (registered_task.queue_name if registered_task else "default") or "default")
        priority = resolve_task_priority(context)
        context["priority"] = priority
        queued_task = self._queue_enabled and registered_task is not None
        # A reserved task id normally has exact-id semantics (workflow and
        # retry code depends on that).  A small number of product routes also
        # need an atomic task+project transaction *and* request de-duplication;
        # they must opt in explicitly instead of changing every reserved task.
        allow_reserved_id_idempotency = self._value_truthy(
            context.get("allow_reserved_id_idempotency")
        )
        idempotency_key = (
            ""
            if task_id_override and not allow_reserved_id_idempotency
            else self._resolve_idempotency_key(
                task_type=str(task_type or ""),
                queue_name=queue_name,
                context=context,
            )
        )
        admission_counted = (
            self._value_truthy(context.get("admission_counted"))
            if "admission_counted" in context
            else not is_internal_continuation
        )
        max_attempts = self._default_max_attempts(queued_task)
        if context.get("max_attempts") is not None:
            try:
                max_attempts = max(int(context.get("max_attempts") or 1), 1)
            except (TypeError, ValueError):
                max_attempts = self._default_max_attempts(queued_task)
        payload: dict[str, Any] = {
            "args": list(args),
            "kwargs": kwargs,
            "pass_task_id": pass_task_id,
        }
        info = TaskInfo(
            task_id=task_id,
            task_type=task_type,
            status=TaskStatus.PENDING,
            created_at=now,
            updated_at=now,
            project_name=str(context.get("project_name") or ""),
            step_key=str(context.get("step_key") or ""),
            user_id=normalize_user_id(context.get("user_id")),
            queue_name=queue_name,
            handler_name=registered_name if queued_task else "",
            # Queue workers always need the durable invocation envelope. The
            # same envelope is also required by project terminal reconcilers
            # when local (queue-disabled) execution fails before the handler
            # can persist its own step state, or when that interrupted row is
            # recovered on the next application start.
            payload=(
                payload
                if queued_task
                or str(task_type or "")
                in (_TTS_PROJECT_TASK_TYPES | _METAHUMAN_PROJECT_TASK_TYPES)
                else None
            ),
            priority=priority,
            max_attempts=max_attempts,
            idempotency_key=idempotency_key,
            admission_counted=admission_counted,
            effective_priority=priority,
            message=str(context.get("message") or ""),
            next_message=str(context.get("next_message") or ""),
            progress=float(context.get("progress") or 0),
            progress_visible=bool(context.get("progress_visible", False)),
            context=context,
        )
        try:
            admitted_task_id = self._persist_task(
                info,
                require_new=True,
                transaction_callback=persist_transaction_callback,
            )
        except Exception:
            raise
        if admitted_task_id != task_id:
            return admitted_task_id
        with self._lock:
            self._tasks[task_id] = info
        self._invalidate_queue_position_cache(info.queue_name)
        if queued_task:
            self._print_task_event(task_id, "入队")
        else:
            self._executor.submit(self._run, task_id, fn, args, kwargs, pass_task_id)
        return task_id

    @classmethod
    def _resolve_idempotency_key(
        cls,
        *,
        task_type: str,
        queue_name: str,
        context: dict[str, Any],
    ) -> str:
        """Resolve explicit retry de-duplication without changing workflow IDs.

        Project and step names are intentionally *not* an implicit key: KB
        legitimately allows multiple queued tasks for the same project step.
        API callers that need request retry protection must provide an
        ``idempotency_key``. A workflow's pre-reserved ``task_id_override``
        bypasses this helper so its durable item/task binding is never replaced
        by another active task.
        """

        explicit = str(
            context.get("idempotency_key")
            or context.get("request_idempotency_key")
            or ""
        ).strip()
        if explicit:
            digest = hashlib.sha256(explicit.encode("utf-8", errors="replace")).hexdigest()
            return f"explicit:{digest}"
        return ""

    @staticmethod
    def _ensure_batch_project_task_allowed(context: dict[str, Any]) -> None:
        """Reject manual tasks that would mutate a batch-owned project.

        Workflow tasks carry the durable item id in trusted backend context.
        Product task endpoints do not expose that context to callers, so this
        closes every existing ``*-task`` submission path without modifying the
        Step2–7 handlers themselves.
        """

        project_name = str(context.get("project_name") or "").strip()
        if not project_name:
            return
        user_id = normalize_user_id(context.get("user_id"))
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT item_id, status
                FROM workflow_run_items
                WHERE user_id = ? AND project_name = ?
                """,
                (user_id, project_name),
            ).fetchone()
        if row is None or str(row["status"] or "") not in {
            "pending",
            "running",
            "paused",
            "failed",
        }:
            return
        workflow_item_id = str(context.get("workflow_item_id") or "").strip()
        if workflow_item_id == str(row["item_id"] or ""):
            return
        raise HTTPException(
            status_code=409,
            detail={
                "code": "batch_project_locked",
                "message": "该项目正在批量流水线中，接管后才能提交手动任务。",
                "item_id": str(row["item_id"] or ""),
            },
        )

    @classmethod
    def get_submission_maintenance_state(cls) -> dict[str, Any]:
        init_local_db()
        forced_by_env = cls._env_task_submission_paused()
        values = cls._read_app_meta_values(
            [
                _TASK_SUBMISSION_PAUSED_KEY,
                _TASK_SUBMISSION_PAUSE_MESSAGE_KEY,
                _TASK_SUBMISSION_PAUSE_UPDATED_AT_KEY,
            ]
        )
        db_enabled = str(values.get(_TASK_SUBMISSION_PAUSED_KEY) or "").strip().lower() in {"1", "true", "yes", "on"}
        message = str(values.get(_TASK_SUBMISSION_PAUSE_MESSAGE_KEY) or "").strip() or _DEFAULT_TASK_SUBMISSION_PAUSE_MESSAGE
        return {
            "enabled": bool(forced_by_env or db_enabled),
            "forced_by_env": forced_by_env,
            "message": message,
            "updated_at": str(values.get(_TASK_SUBMISSION_PAUSE_UPDATED_AT_KEY) or ""),
            "active_counts": cls.active_task_counts(),
        }

    @classmethod
    def set_submission_maintenance_state(cls, enabled: bool, message: str = "") -> dict[str, Any]:
        init_local_db()
        now = cls._now()
        clean_message = str(message or "").strip() or _DEFAULT_TASK_SUBMISSION_PAUSE_MESSAGE
        with get_connection() as conn:
            for key, value in [
                (_TASK_SUBMISSION_PAUSED_KEY, "true" if enabled else "false"),
                (_TASK_SUBMISSION_PAUSE_MESSAGE_KEY, clean_message),
                (_TASK_SUBMISSION_PAUSE_UPDATED_AT_KEY, now),
            ]:
                conn.execute(
                    """
                    INSERT INTO app_meta (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )
        return cls.get_submission_maintenance_state()

    @classmethod
    def active_task_counts(cls) -> dict[str, int]:
        init_local_db()
        counts = {"pending": 0, "running": 0}
        queue_counts = {"gpu": 0, "cpu": 0, "subtitle": 0, "io": 0, "default": 0}
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT status, COUNT(1) AS total
                FROM async_tasks
                WHERE status IN ('pending', 'running')
                GROUP BY status
                """
            ).fetchall()
            queue_rows = conn.execute(
                """
                SELECT queue_name, COUNT(1) AS total
                FROM async_tasks
                WHERE status IN ('pending', 'running')
                GROUP BY queue_name
                """
            ).fetchall()
        for row in rows:
            counts[str(row["status"] or "")] = int(row["total"] or 0)
        for row in queue_rows:
            queue_name = str(row["queue_name"] or "default").strip().lower() or "default"
            queue_counts[queue_name] = int(row["total"] or 0)
        counts["active"] = counts.get("pending", 0) + counts.get("running", 0)
        for queue_name, total in queue_counts.items():
            counts[f"queue_{queue_name}"] = int(total or 0)
        return counts

    @classmethod
    def admin_overview_counts(cls) -> dict[str, Any]:
        init_local_db()
        status_counts = {"pending": 0, "running": 0, "completed": 0, "failed": 0, "cancelled": 0}
        today_counts = {"completed": 0, "failed": 0, "cancelled": 0}
        queue_active_counts = {"gpu": 0, "cpu": 0, "subtitle": 0, "io": 0, "default": 0}
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        with get_connection() as conn:
            status_rows = conn.execute(
                """
                SELECT status, COUNT(1) AS total
                FROM async_tasks
                GROUP BY status
                """
            ).fetchall()
            queue_rows = conn.execute(
                """
                SELECT queue_name, COUNT(1) AS total
                FROM async_tasks
                WHERE status IN ('pending', 'running')
                GROUP BY queue_name
                """
            ).fetchall()
            today_rows = conn.execute(
                """
                SELECT status, COUNT(1) AS total
                FROM async_tasks
                WHERE status IN ('completed', 'failed', 'cancelled')
                  AND datetime(COALESCE(NULLIF(finished_at, ''), updated_at, created_at)) >= datetime(?)
                GROUP BY status
                """,
                (today_start,),
            ).fetchall()
        for row in status_rows:
            status = str(row["status"] or "").strip().lower()
            if status:
                status_counts[status] = int(row["total"] or 0)
        for row in queue_rows:
            queue_name = str(row["queue_name"] or "default").strip().lower() or "default"
            queue_active_counts[queue_name] = int(row["total"] or 0)
        for row in today_rows:
            status = str(row["status"] or "").strip().lower()
            if status:
                today_counts[status] = int(row["total"] or 0)
        queue_active_counts["active"] = sum(queue_active_counts.values())
        return {
            "status_counts": status_counts,
            "today_counts": today_counts,
            "queue_active_counts": queue_active_counts,
            "scheduler": cls.scheduler_snapshot(),
        }

    @classmethod
    def scheduler_snapshot(cls) -> dict[str, Any]:
        """Return one admin-facing snapshot of fair scheduling health."""

        init_local_db()
        queue_names = list(_DEFAULT_QUEUE_CAPACITIES)
        queues: list[dict[str, Any]] = []
        metrics_window_hours = max(
            cls._env_int("APP_TASK_SCHEDULER_METRICS_WINDOW_HOURS", 168),
            1,
        )
        metrics_sample_limit = max(
            cls._env_int("APP_TASK_SCHEDULER_METRICS_SAMPLE_LIMIT", 1000),
            100,
        )
        wait_started_since = cls._now_minus_seconds(metrics_window_hours * 3600)
        with get_connection() as conn:
            # All queue rows belong to one SQLite read snapshot so the admin
            # panel never combines counts from different worker-claim moments.
            conn.execute("BEGIN")
            discovered = conn.execute(
                """
                SELECT DISTINCT queue_name FROM async_tasks
                UNION
                SELECT DISTINCT queue_name FROM task_queue_user_state
                """
            ).fetchall()
            for discovered_row in discovered:
                queue_name = cls._normalize_queue_name(discovered_row["queue_name"])
                if queue_name not in queue_names:
                    queue_names.append(queue_name)

            for queue_name in queue_names:
                active_rows = conn.execute(
                    """
                    SELECT
                        task.user_id AS user_id,
                        SUM(CASE WHEN task.status = 'pending' THEN 1 ELSE 0 END) AS pending_count,
                        SUM(CASE WHEN task.status = 'running' THEN 1 ELSE 0 END) AS running_count,
                        SUM(CASE WHEN task.context_json LIKE '%"workflow_item_id":%'
                                 THEN 1 ELSE 0 END) AS workflow_count,
                        COALESCE(state.virtual_runtime, 0) AS virtual_runtime,
                        COALESCE(state.claimed_count, 0) AS claimed_count,
                        COALESCE(state.completed_count, 0) AS completed_count,
                        COALESCE(state.total_runtime_seconds, 0) AS total_runtime_seconds,
                        COALESCE(state.max_consecutive_claims, 0) AS max_consecutive_claims,
                        COALESCE(state.throttled_submissions, 0) AS throttled_submissions,
                        COALESCE(state.last_claimed_at, '') AS last_claimed_at
                    FROM async_tasks AS task
                    LEFT JOIN task_queue_user_state AS state
                      ON state.queue_name = task.queue_name AND state.user_id = task.user_id
                    WHERE task.queue_name = ? AND task.status IN ('pending', 'running')
                    GROUP BY task.user_id
                    ORDER BY running_count DESC, pending_count DESC, task.user_id ASC
                    """,
                    (queue_name,),
                ).fetchall()
                wait_rows = conn.execute(
                    """
                    SELECT user_id, scheduler_delay_seconds
                    FROM async_tasks
                    WHERE queue_name = ?
                      AND scheduler_delay_seconds > 0
                      AND started_at >= ?
                    ORDER BY started_at DESC
                    LIMIT ?
                    """,
                    (queue_name, wait_started_since, metrics_sample_limit),
                ).fetchall()
                waits_by_user: dict[str, list[float]] = {}
                for wait_row in wait_rows:
                    waits_by_user.setdefault(
                        normalize_user_id(wait_row["user_id"]),
                        [],
                    ).append(float(wait_row["scheduler_delay_seconds"] or 0))

                workflow_active_users = sum(
                    1 for row in active_rows if int(row["workflow_count"] or 0) > 0
                )
                capacity = cls._queue_capacity(queue_name)
                fair_share = (
                    max(1, capacity // workflow_active_users)
                    if workflow_active_users > 0 and capacity > 0
                    else 0
                )
                users: list[dict[str, Any]] = []
                service_values: list[float] = []
                all_waits: list[float] = []
                for row in active_rows:
                    user_id = normalize_user_id(row["user_id"])
                    waits = waits_by_user.get(user_id, [])
                    all_waits.extend(waits)
                    service = float(row["total_runtime_seconds"] or 0)
                    if service <= 0:
                        service = float(row["claimed_count"] or 0)
                    service_values.append(service)
                    users.append(
                        {
                            "user_id": user_id,
                            "pending": int(row["pending_count"] or 0),
                            "running": int(row["running_count"] or 0),
                            "fair_share": fair_share
                            if int(row["workflow_count"] or 0) > 0
                            else 0,
                            "virtual_runtime": round(float(row["virtual_runtime"] or 0), 3),
                            "claimed": int(row["claimed_count"] or 0),
                            "completed": int(row["completed_count"] or 0),
                            "runtime_seconds": round(float(row["total_runtime_seconds"] or 0), 3),
                            "wait_p50_seconds": round(cls._percentile(waits, 50), 3),
                            "wait_p95_seconds": round(cls._percentile(waits, 95), 3),
                            "max_consecutive_claims": int(row["max_consecutive_claims"] or 0),
                            "throttled_submissions": int(row["throttled_submissions"] or 0),
                            "last_claimed_at": str(row["last_claimed_at"] or ""),
                        }
                    )
                runtime_rows = conn.execute(
                    """
                    SELECT task_type, sample_count, ewma_runtime_seconds,
                           min_runtime_seconds, max_runtime_seconds
                    FROM task_type_runtime_stats
                    WHERE queue_name = ?
                    ORDER BY sample_count DESC, task_type ASC
                    LIMIT 20
                    """,
                    (queue_name,),
                ).fetchall()
                queues.append(
                    {
                        "queue_name": queue_name,
                        "capacity": capacity,
                        "active_users": len(active_rows),
                        "pending": sum(int(row["pending_count"] or 0) for row in active_rows),
                        "running": sum(int(row["running_count"] or 0) for row in active_rows),
                        "fair_share": fair_share,
                        "wait_p50_seconds": round(cls._percentile(all_waits, 50), 3),
                        "wait_p95_seconds": round(cls._percentile(all_waits, 95), 3),
                        "jain_fairness_index": round(cls._jain_index(service_values), 4),
                        "users": users,
                        "runtime_stats": [
                            {
                                "task_type": str(row["task_type"] or ""),
                                "samples": int(row["sample_count"] or 0),
                                "ewma_seconds": round(float(row["ewma_runtime_seconds"] or 0), 3),
                                "min_seconds": round(float(row["min_runtime_seconds"] or 0), 3),
                                "max_seconds": round(float(row["max_runtime_seconds"] or 0), 3),
                            }
                            for row in runtime_rows
                        ],
                    }
                )
        return {
            "enabled": cls._env_bool("APP_TASK_FAIR_SCHEDULER_ENABLED", True),
            "admission_control_enabled": cls._env_bool(
                "APP_TASK_ADMISSION_CONTROL_ENABLED",
                True,
            ),
            "priority_aging_enabled": cls._env_bool("APP_TASK_PRIORITY_AGING_ENABLED", True),
            "duration_weighted_enabled": cls._env_bool(
                "APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED",
                True,
            ),
            "user_active_limit": max(cls._env_int("APP_TASK_USER_ACTIVE_LIMIT", 50), 1),
            "submissions_per_minute": max(
                cls._env_int("APP_TASK_USER_SUBMISSIONS_PER_MINUTE", 30),
                1,
            ),
            # Automatic workflows use their own durable item quota and GPU WIP
            # gate.  Expose both beside the generic external-submission limits
            # so operations does not mistake 50 for the batch concurrency cap.
            "workflow_active_item_limit": MAX_ACTIVE_ITEMS_PER_USER,
            "workflow_gpu_pending_limit": get_workflow_gpu_pending_limit(),
            "metrics_window_hours": metrics_window_hours,
            "metrics_sample_limit": metrics_sample_limit,
            "queues": queues,
        }

    @staticmethod
    def _percentile(values: list[float], percentile: int) -> float:
        if not values:
            return 0.0
        ordered = sorted(float(value or 0) for value in values)
        if len(ordered) == 1:
            return ordered[0]
        position = (len(ordered) - 1) * max(0, min(int(percentile), 100)) / 100
        lower = int(math.floor(position))
        upper = int(math.ceil(position))
        if lower == upper:
            return ordered[lower]
        fraction = position - lower
        return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction

    @staticmethod
    def _jain_index(values: list[float]) -> float:
        non_negative = [max(float(value or 0), 0.0) for value in values]
        if not non_negative:
            return 1.0
        total = sum(non_negative)
        square_total = sum(value * value for value in non_negative)
        if square_total <= 0:
            return 1.0
        return (total * total) / (len(non_negative) * square_total)

    @staticmethod
    def _env_task_submission_paused() -> bool:
        raw = os.getenv("APP_TASK_SUBMISSION_PAUSED", "").strip().lower()
        return raw in {"1", "true", "yes", "on"}

    @staticmethod
    def _read_app_meta_values(keys: list[str]) -> dict[str, str]:
        if not keys:
            return {}
        placeholders = ",".join("?" for _ in keys)
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT key, value FROM app_meta WHERE key IN ({placeholders})",
                tuple(keys),
            ).fetchall()
        return {str(row["key"]): str(row["value"] or "") for row in rows}

    def get(self, task_id: str) -> Optional[TaskInfo]:
        if self._queue_enabled:
            info = self._load_task(task_id)
            if info is not None:
                with self._lock:
                    self._tasks[task_id] = info
            return info
        with self._lock:
            info = self._tasks.get(task_id)
        if info is not None:
            return info
        return self._load_task(task_id)

    def get_queue_state(self, info: TaskInfo) -> dict[str, int]:
        task_id = str(getattr(info, "task_id", "") or "")
        return self.get_queue_states([info]).get(
            task_id,
            {"queue_position": 0, "queue_ahead": 0},
        )

    def get_queue_states(self, infos: list[TaskInfo]) -> dict[str, dict[str, int]]:
        """Return snapshot positions for many tasks with one replay per queue.

        Workflow tasks are claimed fairly across users while ordinary tasks keep
        priority/FIFO ordering.  Replaying that policy here keeps the position
        shown in the workflow drawer consistent with what workers will claim.
        Bulk callers avoid multiplying global queue scans for every visible item.
        """
        results: dict[str, dict[str, int]] = {}
        queue_targets: dict[str, set[str]] = {}
        for info in infos:
            task_id = str(getattr(info, "task_id", "") or "")
            if not task_id:
                continue
            results[task_id] = {"queue_position": 0, "queue_ahead": 0}
            raw_status = getattr(info, "status", "")
            status = str(getattr(raw_status, "value", raw_status) or "").lower()
            if status != TaskStatus.PENDING.value:
                continue
            queue_name = str(getattr(info, "queue_name", "") or "default")
            queue_targets.setdefault(queue_name, set()).add(task_id)

        for queue_name, task_ids in queue_targets.items():
            snapshot = self._queue_position_snapshot(queue_name, task_ids)
            for task_id in task_ids:
                if task_id in snapshot:
                    results[task_id] = snapshot[task_id]
        return results

    @staticmethod
    def _queue_lease_is_expired(value: Any) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        try:
            expires_at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return False
        now = datetime.now(expires_at.tzinfo) if expires_at.tzinfo is not None else datetime.now()
        return expires_at < now

    @staticmethod
    def _queue_position_cache_ttl_seconds() -> float:
        raw = str(os.getenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "2.5") or "2.5")
        try:
            return max(float(raw), 0.0)
        except (TypeError, ValueError):
            return 2.5

    def _invalidate_queue_position_cache(self, queue_name: str | None = None) -> None:
        with self._queue_position_cache_lock:
            if queue_name is None:
                known_queues = (
                    set(self._queue_position_cache)
                    | set(self._queue_position_build_locks)
                    | set(self._queue_position_cache_epochs)
                )
                for known_queue in known_queues:
                    self._queue_position_cache_epochs[known_queue] = (
                        self._queue_position_cache_epochs.get(known_queue, 0) + 1
                    )
                self._queue_position_cache.clear()
                return
            normalized = self._normalize_queue_name(queue_name)
            self._queue_position_cache_epochs[normalized] = (
                self._queue_position_cache_epochs.get(normalized, 0) + 1
            )
            self._queue_position_cache.pop(normalized, None)

    def _queue_position_targets_pending(
        self,
        queue_name: str,
        target_task_ids: set[str],
    ) -> bool:
        """Cheap cache-miss guard for TaskInfo snapshots that lost a claim race."""

        task_ids = sorted({str(task_id or "") for task_id in target_task_ids if str(task_id or "")})
        if not task_ids:
            return False
        now = self._now()
        with get_connection() as conn:
            for start in range(0, len(task_ids), 400):
                chunk = task_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                row = conn.execute(
                    f"""
                    SELECT 1
                    FROM async_tasks
                    WHERE queue_name = ?
                      AND task_id IN ({placeholders})
                      AND handler_name != ''
                      AND (
                          (status = 'pending' AND attempts < max_attempts)
                          OR (
                              status = 'running'
                              AND attempts < max_attempts
                              AND lease_expires_at != ''
                              AND julianday(lease_expires_at) < julianday(?)
                          )
                      )
                    LIMIT 1
                    """,
                    (self._normalize_queue_name(queue_name), *chunk, now),
                ).fetchone()
                if row is not None:
                    return True
        return False

    def _queue_position_snapshot(
        self,
        queue_name: str,
        target_task_ids: set[str] | None = None,
    ) -> dict[str, dict[str, int]]:
        queue_name = self._normalize_queue_name(queue_name)
        targets = (
            {str(task_id or "") for task_id in target_task_ids if str(task_id or "")}
            if target_task_ids is not None
            else None
        )
        if targets == set():
            return {}
        ttl_seconds = self._queue_position_cache_ttl_seconds()
        if ttl_seconds <= 0:
            return self._build_queue_position_snapshot(queue_name, targets)

        def filtered(snapshot: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
            if targets is None:
                return snapshot
            return {task_id: snapshot[task_id] for task_id in targets if task_id in snapshot}

        now_monotonic = time.monotonic()
        with self._queue_position_cache_lock:
            cached = self._queue_position_cache.get(queue_name)
            if cached is not None and cached[0] > now_monotonic:
                return filtered(cached[1])
            build_lock = self._queue_position_build_locks.setdefault(
                queue_name,
                threading.Lock(),
            )

        # Only one request per app process replays a queue on a cache miss.
        # Other users wait for that same full snapshot, then filter their IDs.
        with build_lock:
            now_monotonic = time.monotonic()
            with self._queue_position_cache_lock:
                cached = self._queue_position_cache.get(queue_name)
                if cached is not None and cached[0] > now_monotonic:
                    return filtered(cached[1])
                build_epoch = self._queue_position_cache_epochs.get(queue_name, 0)

            # A caller can carry a pending TaskInfo after a worker has already
            # claimed/completed it. Avoid a first full replay when every target
            # is already absent; cached calls need no database probe at all.
            if targets is not None and not self._queue_position_targets_pending(
                queue_name,
                targets,
            ):
                return {}

            snapshot = self._build_queue_position_snapshot(queue_name, None)
            with self._queue_position_cache_lock:
                if self._queue_position_cache_epochs.get(queue_name, 0) == build_epoch:
                    self._queue_position_cache[queue_name] = (
                        time.monotonic() + ttl_seconds,
                        snapshot,
                    )
            return filtered(snapshot)

    def _build_queue_position_snapshot(
        self,
        queue_name: str,
        target_task_ids: set[str] | None = None,
    ) -> dict[str, dict[str, int]]:
        queue_name = self._normalize_queue_name(queue_name)
        targets = (
            {str(task_id or "") for task_id in target_task_ids if str(task_id or "")}
            if target_task_ids is not None
            else None
        )
        if targets == set():
            return {}
        with get_connection() as conn:
            # Keep active rows and claim history on one SQLite read snapshot;
            # a worker claiming between the two reads must not produce a mixed
            # queue position that never existed.
            conn.execute("BEGIN")
            raw_active_rows = conn.execute(
                """
                SELECT task_id, user_id, status, priority, created_at, task_type,
                       handler_name, attempts, max_attempts, context_json,
                       lease_expires_at, fair_cost_estimate,
                       fair_claim_started_at
                FROM async_tasks
                WHERE queue_name = ? AND status IN ('pending', 'running')
                """,
                (queue_name,),
            ).fetchall()
            workflow_raw_user_ids = {
                str(row["user_id"] or "")
                for row in raw_active_rows
                if '"workflow_item_id":' in str(row["context_json"] or "")
            }
            workflow_user_ids = sorted(
                {
                    normalize_user_id(user_id)
                    for user_id in workflow_raw_user_ids
                }
            )
            # workflow_queue_fairness predates normalized task ownership in a
            # few installations, so its read accepts both raw and normalized
            # IDs.  New task_queue_user_state rows are always normalized.
            history_user_ids = sorted(workflow_raw_user_ids | set(workflow_user_ids))
            if history_user_ids:
                history_rows = []
                for start in range(0, len(history_user_ids), 500):
                    user_chunk = history_user_ids[start : start + 500]
                    user_placeholders = ",".join("?" for _ in user_chunk)
                    history_rows.extend(
                        conn.execute(
                            f"""
                            SELECT user_id, last_claimed_at
                            FROM workflow_queue_fairness
                            WHERE queue_name = ? AND user_id IN ({user_placeholders})
                            """,
                            (queue_name, *user_chunk),
                        ).fetchall()
                    )
            else:
                history_rows = []
            state_rows = []
            for start in range(0, len(workflow_user_ids), 500):
                user_chunk = workflow_user_ids[start : start + 500]
                user_placeholders = ",".join("?" for _ in user_chunk)
                state_rows.extend(
                    conn.execute(
                        f"""
                        SELECT user_id, virtual_runtime, last_claimed_at
                        FROM task_queue_user_state
                        WHERE queue_name = ? AND user_id IN ({user_placeholders})
                        """,
                        (queue_name, *user_chunk),
                    ).fetchall()
                )
            runtime_rows = conn.execute(
                """
                SELECT task_type, sample_count, ewma_runtime_seconds
                FROM task_type_runtime_stats
                WHERE queue_name = ?
                """,
                (queue_name,),
            ).fetchall()

        # claim_next first repairs expired leases. Mirror that normalization in
        # the read-only estimate without changing persistent task state.
        active_rows: list[dict[str, Any]] = []
        for raw_row in raw_active_rows:
            row = dict(raw_row)
            handler_name = str(row["handler_name"] or "")
            if not handler_name:
                continue
            if str(row["status"]) == "running" and self._queue_lease_is_expired(
                row["lease_expires_at"]
            ):
                if int(row["attempts"] or 0) >= int(row["max_attempts"] or 0):
                    continue
                row["status"] = "pending"
                row["_lease_expired_for_position"] = True
            active_rows.append(row)

        if targets is not None:
            # The caller's TaskInfo snapshot can race a worker claim/completion.
            # Missing/non-pending targets keep the public default position 0;
            # do not replay the whole queue waiting for an ID that is no longer
            # eligible in this read snapshot.
            pending_task_ids = {
                str(row["task_id"] or "")
                for row in active_rows
                if str(row["status"] or "") == TaskStatus.PENDING.value
                and int(row["attempts"] or 0) < int(row["max_attempts"] or 0)
            }
            targets.intersection_update(pending_task_ids)
            if not targets:
                return {}

        if self._env_bool("APP_TASK_FAIR_SCHEDULER_ENABLED", True):
            return self._fair_queue_position_snapshot(
                queue_name,
                active_rows,
                state_rows,
                runtime_rows,
                target_task_ids=targets,
            )

        running_ahead = sum(1 for row in active_rows if str(row["status"]) == "running")
        pending_rows = [
            row
            for row in active_rows
            if str(row["status"]) == "pending"
            and int(row["attempts"] or 0) < int(row["max_attempts"] or 0)
        ]

        def is_workflow(row) -> bool:
            return '"workflow_item_id":' in str(row["context_json"] or "")

        def task_order(row) -> tuple[int, str, str]:
            return (
                -int(row["priority"] or 0),
                str(row["created_at"] or ""),
                str(row["task_id"] or ""),
            )

        ordinary = sorted((row for row in pending_rows if not is_workflow(row)), key=task_order)
        workflow_by_user: dict[str, list[Any]] = {}
        running_by_user: dict[str, int] = {}
        for row in active_rows:
            if not is_workflow(row):
                continue
            user_id = str(row["user_id"] or "")
            if str(row["status"]) == "running" and str(row["handler_name"] or ""):
                running_by_user[user_id] = running_by_user.get(user_id, 0) + 1
        for row in pending_rows:
            if is_workflow(row):
                workflow_by_user.setdefault(str(row["user_id"] or ""), []).append(row)
        for rows in workflow_by_user.values():
            rows.sort(key=task_order)

        last_claimed = {
            str(row["user_id"] or ""): str(row["last_claimed_at"] or "")
            for row in history_rows
        }
        user_indexes = {user_id: 0 for user_id in workflow_by_user}
        workflow_heap: list[tuple[Any, ...]] = []

        def last_claim_key(user_id: str) -> tuple[int, str, int]:
            value = last_claimed.get(user_id, "")
            return (0, "", 0) if not value else (1, value, 0)

        def push_user(user_id: str, *, simulated_claim: int = 0) -> None:
            index = user_indexes[user_id]
            rows = workflow_by_user[user_id]
            if index >= len(rows):
                return
            row = rows[index]
            claim_key = (2, "", simulated_claim) if simulated_claim else last_claim_key(user_id)
            heapq.heappush(
                workflow_heap,
                (
                    running_by_user.get(user_id, 0),
                    claim_key,
                    *task_order(row),
                    user_id,
                    row,
                ),
            )

        for user_id in workflow_by_user:
            push_user(user_id)

        ordinary_index = 0
        pending_ahead = 0
        simulated_claim = 0
        positions: dict[str, dict[str, int]] = {}
        while ordinary_index < len(ordinary) or workflow_heap:
            ordinary_row = ordinary[ordinary_index] if ordinary_index < len(ordinary) else None
            workflow_entry = workflow_heap[0] if workflow_heap else None
            workflow_row = workflow_entry[-1] if workflow_entry else None
            if ordinary_row is not None and (
                workflow_row is None or task_order(ordinary_row) <= task_order(workflow_row)
            ):
                selected = ordinary_row
                ordinary_index += 1
            else:
                workflow_entry = heapq.heappop(workflow_heap)
                selected = workflow_entry[-1]
                user_id = str(workflow_entry[-2])
                user_indexes[user_id] += 1
                running_by_user[user_id] = running_by_user.get(user_id, 0) + 1
                simulated_claim += 1
                push_user(user_id, simulated_claim=simulated_claim)

            ahead = running_ahead + pending_ahead
            selected_task_id = str(selected["task_id"])
            if targets is None or selected_task_id in targets:
                positions[selected_task_id] = {
                    "queue_position": ahead + 1,
                    "queue_ahead": ahead,
                }
            pending_ahead += 1
            if targets is not None and targets.issubset(positions):
                break

        return positions

    def _fair_queue_position_snapshot(
        self,
        queue_name: str,
        active_rows: list[dict[str, Any]],
        state_rows: list[Any],
        runtime_rows: list[Any],
        *,
        target_task_ids: set[str] | None = None,
    ) -> dict[str, dict[str, int]]:
        """Replay the fair selector so displayed positions match real claims.

        This is deliberately read-only.  It mirrors dynamic workflow shares,
        virtual runtime, duration estimates, priority aging, and the global
        interactive-priority layer used by ``claim_next``.
        """

        now = self._now()
        running_ahead = sum(1 for row in active_rows if str(row["status"]) == "running")
        pending_rows = [
            row
            for row in active_rows
            if str(row["status"]) == "pending"
            and int(row["attempts"] or 0) < int(row["max_attempts"] or 0)
        ]

        def is_workflow(row: dict[str, Any]) -> bool:
            return '"workflow_item_id":' in str(row["context_json"] or "")

        task_order_cache: dict[str, tuple[int, str, str]] = {}

        def task_order(row: dict[str, Any]) -> tuple[int, str, str]:
            task_id = str(row["task_id"] or "")
            cached = task_order_cache.get(task_id)
            if cached is not None:
                return cached
            resolved = (
                -self._effective_priority(
                    int(row["priority"] or 0),
                    str(row["created_at"] or ""),
                    now,
                ),
                str(row["created_at"] or ""),
                task_id,
            )
            task_order_cache[task_id] = resolved
            return resolved

        states = {
            normalize_user_id(row["user_id"]): {
                "virtual_runtime": float(row["virtual_runtime"] or 0),
                "last_claimed_at": str(row["last_claimed_at"] or ""),
            }
            for row in state_rows
        }
        # claim_next repairs a charged estimate before requeueing an expired
        # lease. Apply the same correction to this in-memory replay.
        for row in active_rows:
            if not row.get("_lease_expired_for_position"):
                continue
            user_id = normalize_user_id(row["user_id"])
            state = states.setdefault(
                user_id,
                {"virtual_runtime": 0.0, "last_claimed_at": ""},
            )
            estimated = max(float(row.get("fair_cost_estimate") or 0), 0.0)
            claimed_at = str(row.get("fair_claim_started_at") or "")
            lease_expires_at = str(row.get("lease_expires_at") or "")
            if estimated > 0 or claimed_at:
                actual = max(self._seconds_between(claimed_at, lease_expires_at), 0.001)
                state["virtual_runtime"] = max(
                    0.0,
                    float(state["virtual_runtime"]) + actual - estimated,
                )

        runtime_estimates = {
            str(row["task_type"] or ""): float(row["ewma_runtime_seconds"] or 0)
            for row in runtime_rows
            if int(row["sample_count"] or 0) > 0
            and float(row["ewma_runtime_seconds"] or 0) > 0
        }
        default_cost = self._default_fair_cost_seconds()
        maximum_cost = max(
            float(self._env_int("APP_TASK_FAIR_MAX_COST_SECONDS", 21600)),
            1.0,
        )

        def estimated_cost(row: dict[str, Any]) -> float:
            if not self._env_bool("APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED", True):
                return default_cost
            value = runtime_estimates.get(str(row["task_type"] or ""), default_cost)
            return max(0.01, min(float(value or default_cost), maximum_cost))

        ordinary = sorted(
            (row for row in pending_rows if not is_workflow(row)),
            key=task_order,
        )
        workflow_by_user: dict[str, list[dict[str, Any]]] = {}
        workflow_active_users: set[str] = set()
        running_by_user: dict[str, int] = {}
        for row in active_rows:
            user_id = normalize_user_id(row["user_id"])
            if str(row["status"]) == "running":
                running_by_user[user_id] = running_by_user.get(user_id, 0) + 1
            if is_workflow(row):
                workflow_active_users.add(user_id)
        for row in pending_rows:
            if is_workflow(row):
                workflow_by_user.setdefault(normalize_user_id(row["user_id"]), []).append(row)
        for rows in workflow_by_user.values():
            rows.sort(key=task_order)
        workflow_indexes = {user_id: 0 for user_id in workflow_by_user}

        active_user_count = max(len(workflow_active_users), 1)
        fair_share = max(1, self._queue_capacity(queue_name) // active_user_count)
        ordinary_index = 0
        pending_ahead = 0
        simulated_claim = 0
        positions: dict[str, dict[str, int]] = {}

        # User eligibility is independent of that user's queue-head priority:
        # claim_next first chooses the fairest user, then compares that user's
        # head with the global ordinary head.  Keep the user choice in a lazy
        # heap so a queue with U users and T tasks replays in O(T log U), not
        # O(T * U).  A normal/manual claim may change the same user's running
        # count and virtual runtime, so it also publishes a new heap generation.
        workflow_heap: list[tuple[int, int, float, str, str, int]] = []
        workflow_generation: dict[str, int] = {}

        def workflow_user_has_pending(user_id: str) -> bool:
            return workflow_indexes.get(user_id, 0) < len(workflow_by_user.get(user_id, ()))

        def push_workflow_user(user_id: str) -> None:
            if not workflow_user_has_pending(user_id):
                return
            generation = workflow_generation.get(user_id, 0) + 1
            workflow_generation[user_id] = generation
            running = running_by_user.get(user_id, 0)
            state = states.get(user_id, {})
            heapq.heappush(
                workflow_heap,
                (
                    0 if running < fair_share else 1,
                    running,
                    float(state.get("virtual_runtime", 0)),
                    str(state.get("last_claimed_at", "")),
                    user_id,
                    generation,
                ),
            )

        def peek_workflow_user() -> str:
            while workflow_heap:
                entry = workflow_heap[0]
                user_id = entry[4]
                generation = entry[5]
                if (
                    generation != workflow_generation.get(user_id, 0)
                    or not workflow_user_has_pending(user_id)
                ):
                    heapq.heappop(workflow_heap)
                    continue
                return user_id
            return ""

        for user_id in workflow_by_user:
            push_workflow_user(user_id)

        while ordinary_index < len(ordinary) or workflow_heap:
            ordinary_row = ordinary[ordinary_index] if ordinary_index < len(ordinary) else None
            workflow_row: dict[str, Any] | None = None
            workflow_user = peek_workflow_user()
            if workflow_user:
                workflow_row = workflow_by_user[workflow_user][workflow_indexes[workflow_user]]

            candidates = [row for row in (ordinary_row, workflow_row) if row is not None]
            if not candidates:
                break
            selected = min(candidates, key=task_order)
            selected_user = normalize_user_id(selected["user_id"])
            if selected is ordinary_row:
                ordinary_index += 1
            else:
                # The current heap head is the exact workflow_user returned by
                # peek_workflow_user; consume it before publishing the user's
                # next generation below.
                heapq.heappop(workflow_heap)
                workflow_indexes[workflow_user] += 1

            ahead = running_ahead + pending_ahead
            selected_task_id = str(selected["task_id"])
            if target_task_ids is None or selected_task_id in target_task_ids:
                positions[selected_task_id] = {
                    "queue_position": ahead + 1,
                    "queue_ahead": ahead,
                }
            pending_ahead += 1
            if target_task_ids is not None and target_task_ids.issubset(positions):
                break
            simulated_claim += 1
            state = states.setdefault(
                selected_user,
                {"virtual_runtime": 0.0, "last_claimed_at": ""},
            )
            state["virtual_runtime"] = float(state["virtual_runtime"]) + estimated_cost(selected)
            # Lexically newer than ISO timestamps, with a stable monotonic tie-break.
            state["last_claimed_at"] = f"~{simulated_claim:010d}"
            running_by_user[selected_user] = running_by_user.get(selected_user, 0) + 1
            push_workflow_user(selected_user)

        return positions

    def get_active_for_project(self, project_name: str, user_id: str = "") -> Optional[TaskInfo]:
        normalized = str(project_name or "").strip()
        if not normalized:
            return None
        resolved_user_id = normalize_user_id(user_id or get_context_user_id())

        if not self._queue_enabled:
            with self._lock:
                active = [
                    task
                    for task in self._tasks.values()
                    if task.project_name == normalized
                    and task.user_id == resolved_user_id
                    and task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}
                ]
            if active:
                return sorted(active, key=lambda item: item.updated_at or item.created_at, reverse=True)[0]

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM async_tasks
                WHERE project_name = ? AND user_id = ? AND status IN ('pending', 'running')
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                LIMIT 1
                """,
                (normalized, resolved_user_id),
            ).fetchone()
        return self._row_to_task(row) if row is not None else None

    def list_recent(self, *, limit: int = 100, user_id: str = "", status: str = "") -> list[TaskInfo]:
        resolved_limit = min(max(int(limit or 100), 1), 500)
        resolved_user_id = normalize_user_id(user_id) if str(user_id or "").strip() else ""
        resolved_status = str(status or "").strip().lower()
        filters: list[str] = []
        params: list[Any] = []
        if resolved_user_id:
            filters.append("user_id = ?")
            params.append(resolved_user_id)
        if resolved_status:
            filters.append("status = ?")
            params.append(resolved_status)
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM async_tasks
                {where_clause}
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                LIMIT ?
                """,
                (*params, resolved_limit),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_admin_tasks(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        user_id: str = "",
        status: str = "",
        queue_name: str = "",
        q: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> tuple[list[TaskInfo], int]:
        resolved_limit = min(max(int(limit or 100), 1), 500)
        resolved_offset = max(int(offset or 0), 0)
        filters, params = self._admin_task_filter_parts(
            user_id=user_id,
            status=status,
            queue_name=queue_name,
            q=q,
            date_from=date_from,
            date_to=date_to,
        )

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        with get_connection() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(1) AS total FROM async_tasks {where_clause}",
                tuple(params),
            ).fetchone()
            rows = conn.execute(
                f"""
                SELECT *
                FROM async_tasks
                {where_clause}
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                LIMIT ? OFFSET ?
                """,
                (*params, resolved_limit, resolved_offset),
            ).fetchall()
        return [self._row_to_task(row) for row in rows], int(total_row["total"] or 0) if total_row else 0

    @staticmethod
    def _admin_task_filter_parts(
        *,
        user_id: str = "",
        status: str = "",
        queue_name: str = "",
        q: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> tuple[list[str], list[Any]]:
        """Build the shared admin-list predicates used by list and cleanup."""

        filters: list[str] = []
        params: list[Any] = []
        if str(user_id or "").strip():
            filters.append("user_id = ?")
            params.append(normalize_user_id(user_id))
        if str(status or "").strip():
            filters.append("status = ?")
            params.append(str(status or "").strip().lower())
        if str(queue_name or "").strip():
            filters.append("queue_name = ?")
            params.append(str(queue_name or "").strip().lower())
        if str(date_from or "").strip():
            value = str(date_from or "").strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                # Admin date inputs represent the local calendar date shown in
                # the UI.  SQLite's datetime() converts offsets to UTC, which
                # can move +08:00 records across a day boundary.
                filters.append("substr(created_at, 1, 10) >= ?")
            else:
                filters.append("datetime(created_at) >= datetime(?)")
            params.append(value)
        if str(date_to or "").strip():
            value = str(date_to or "").strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                filters.append("substr(created_at, 1, 10) <= ?")
            else:
                filters.append("datetime(created_at) <= datetime(?)")
            params.append(value)
        if str(q or "").strip():
            query = str(q or "").strip()
            escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped_query}%"
            filters.append(
                """
                (
                    task_id LIKE ? ESCAPE '\\'
                    OR task_type LIKE ? ESCAPE '\\'
                    OR user_id LIKE ? ESCAPE '\\'
                    OR project_name LIKE ? ESCAPE '\\'
                    OR step_key LIKE ? ESCAPE '\\'
                    OR queue_name LIKE ? ESCAPE '\\'
                    OR worker_id LIKE ? ESCAPE '\\'
                    OR message LIKE ? ESCAPE '\\'
                    OR error LIKE ? ESCAPE '\\'
                )
                """
            )
            params.extend([pattern] * 9)
        return filters, params

    def cleanup_admin_task_history(
        self,
        *,
        scope: str,
        dry_run: bool = True,
        user_id: str = "",
        status: str = "",
        queue_name: str = "",
        q: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> dict[str, Any]:
        """Delete terminal task history without touching projects or generated files."""

        resolved_scope = str(scope or "").strip().lower()
        if resolved_scope not in {"all_terminal", "filtered_terminal"}:
            raise ValueError("scope must be all_terminal or filtered_terminal")

        has_filters = any(
            str(value or "").strip()
            for value in (user_id, status, queue_name, q, date_from, date_to)
        )
        if resolved_scope == "filtered_terminal" and not has_filters:
            raise ValueError("filtered cleanup requires at least one filter")

        resolved_status = str(status or "").strip().lower()
        if (
            resolved_scope == "filtered_terminal"
            and resolved_status
            and resolved_status not in {item.value for item in TaskStatus}
        ):
            raise ValueError("status is not a recognized task status")

        if resolved_scope == "all_terminal":
            filters: list[str] = []
            params: list[Any] = []
            active_filters: list[str] = []
            active_params: list[Any] = []
        else:
            filters, params = self._admin_task_filter_parts(
                user_id=user_id,
                status=resolved_status,
                queue_name=queue_name,
                q=q,
                date_from=date_from,
                date_to=date_to,
            )
            # Preserve the current-list status filter in the active count. A
            # pending/running filter therefore previews zero deletions while
            # reporting the active rows that were protected.
            active_filters, active_params = list(filters), list(params)

        workflow_protection = """
            task_id NOT IN (
                SELECT current_task_id
                FROM workflow_run_items
                WHERE current_task_id != ''
                  AND status IN ('pending', 'running', 'paused', 'failed')
            )
        """
        workflow_bound = """
            task_id IN (
                SELECT current_task_id
                FROM workflow_run_items
                WHERE current_task_id != ''
                  AND status IN ('pending', 'running', 'paused', 'failed')
            )
        """
        terminal_predicates = [
            "status IN ('completed', 'failed', 'cancelled')",
            *filters,
            workflow_protection,
        ]
        terminal_where = " AND ".join(terminal_predicates)
        protected_terminal_where = " AND ".join(
            ["status IN ('completed', 'failed', 'cancelled')", *filters, workflow_bound]
        )
        active_predicates = ["status IN ('pending', 'running')", *active_filters]
        active_where = " AND ".join(active_predicates)
        task_ids: list[str] = []
        matched_count = 0
        matched_event_count = 0
        deleted_task_count = 0
        deleted_event_count = 0
        active_skipped_count = 0
        workflow_protected_count = 0

        with get_connection() as conn:
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"SELECT task_id FROM async_tasks WHERE {terminal_where}",
                tuple(params),
            ).fetchall()
            task_ids = [str(row["task_id"] or "") for row in rows if str(row["task_id"] or "")]
            matched_count = len(task_ids)
            event_row = conn.execute(
                f"""
                SELECT COUNT(1) AS total
                FROM async_task_events
                WHERE task_id IN (
                    SELECT task_id FROM async_tasks WHERE {terminal_where}
                )
                """,
                tuple(params),
            ).fetchone()
            matched_event_count = int(event_row["total"] or 0) if event_row else 0
            active_row = conn.execute(
                f"SELECT COUNT(1) AS total FROM async_tasks WHERE {active_where}",
                tuple(active_params),
            ).fetchone()
            active_skipped_count = int(active_row["total"] or 0) if active_row else 0
            protected_row = conn.execute(
                f"SELECT COUNT(1) AS total FROM async_tasks WHERE {protected_terminal_where}",
                tuple(params),
            ).fetchone()
            workflow_protected_count = int(protected_row["total"] or 0) if protected_row else 0

            if not dry_run and matched_count:
                event_cursor = conn.execute(
                    f"""
                    DELETE FROM async_task_events
                    WHERE task_id IN (
                        SELECT task_id FROM async_tasks WHERE {terminal_where}
                    )
                    """,
                    tuple(params),
                )
                task_cursor = conn.execute(
                    f"DELETE FROM async_tasks WHERE {terminal_where}",
                    tuple(params),
                )
                deleted_event_count = int(event_cursor.rowcount or 0)
                deleted_task_count = int(task_cursor.rowcount or 0)

        log_files_matched = 0
        log_files_deleted = 0
        log_files_failed = 0
        for task_id in task_ids:
            log_path = self._task_console_log_path(task_id)
            try:
                if not log_path.is_file():
                    continue
                log_files_matched += 1
                if dry_run:
                    continue
                log_path.unlink()
                log_files_deleted += 1
            except OSError:
                if not dry_run:
                    log_files_failed += 1
                    logger.warning("failed to delete task console log: %s", task_id, exc_info=True)

        if not dry_run and task_ids:
            with self._lock:
                for task_id in task_ids:
                    self._tasks.pop(task_id, None)
            self._invalidate_queue_position_cache()

        return {
            "scope": resolved_scope,
            "dry_run": bool(dry_run),
            "matched_count": matched_count,
            "matched_event_count": matched_event_count,
            "deleted_task_count": deleted_task_count,
            "deleted_event_count": deleted_event_count,
            "active_skipped_count": active_skipped_count,
            "workflow_protected_count": workflow_protected_count,
            "log_files_matched": log_files_matched,
            "log_files_deleted": log_files_deleted,
            "log_files_failed": log_files_failed,
        }

    def retry_admin_task(
        self,
        task_id: str,
        *,
        allow_workflow: bool = False,
    ) -> TaskInfo | None:
        resolved_task_id = str(task_id or "").strip()
        if not resolved_task_id:
            return None
        now = self._now()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (resolved_task_id,)).fetchone()
            if row is None:
                return None
            context = self._json_loads(str(row["context_json"] or "{}"), {})
            if (
                isinstance(context, dict)
                and str(context.get("workflow_item_id") or "").strip()
                and not allow_workflow
            ):
                raise ValueError("自动流水线任务请在任务队列中使用“从失败步骤重试”")
            status = str(row["status"] or "")
            if status not in {TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}:
                raise ValueError("Only failed or cancelled tasks can be retried")
            if not str(row["handler_name"] or ""):
                raise ValueError("This task has no registered queued handler and cannot be retried")
            idempotency_key = str(row["idempotency_key"] or "")
            if idempotency_key:
                active_duplicate = conn.execute(
                    """
                    SELECT task_id
                    FROM async_tasks
                    WHERE user_id = ?
                      AND idempotency_key = ?
                      AND task_id != ?
                      AND status IN ('pending', 'running')
                    ORDER BY datetime(created_at) ASC, task_id ASC
                    LIMIT 1
                    """,
                    (str(row["user_id"] or ""), idempotency_key, resolved_task_id),
                ).fetchone()
                if active_duplicate is not None:
                    raise ValueError(
                        "同一请求已有活动任务，不能同时重试旧任务："
                        f"{str(active_duplicate['task_id'] or '')}"
                    )
            if not isinstance(context, dict):
                context = {}
            # Keep ownership/snapshot fields and the previous claimant audit,
            # but never expose a prior attempt's partial result or failure UI
            # metadata while the retry is pending/running.
            for stale_key in (
                "error_code",
                "failure_message",
                "next_message",
                "last_user_stage",
                "last_user_message",
            ):
                context.pop(stale_key, None)
            context["progress_visible"] = False
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'pending',
                    worker_id = '',
                    lease_expires_at = '',
                    started_at = '',
                    finished_at = '',
                    attempts = 0,
                    fair_cost_estimate = 0,
                    fair_claim_started_at = '',
                    scheduler_delay_seconds = 0,
                    effective_priority = priority,
                    message = '等待重新调度',
                    progress = 0,
                    context_json = ?,
                    result_json = 'null',
                    error = '',
                    updated_at = ?
                WHERE task_id = ?
                """,
                (self._json_dumps(context), now, resolved_task_id),
            )
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (resolved_task_id,)).fetchone()
        info = self._row_to_task(row) if row is not None else None
        if info is not None:
            with self._lock:
                self._tasks[info.task_id] = info
            self._invalidate_queue_position_cache(info.queue_name)
            self._print_task_event(info.task_id, "管理员重试", "任务已重新进入队列")
        return info

    def cancel_admin_task(
        self,
        task_id: str,
        *,
        allow_workflow: bool = False,
    ) -> TaskInfo | None:
        resolved_task_id = str(task_id or "").strip()
        if not resolved_task_id:
            return None
        now = self._now()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (resolved_task_id,)).fetchone()
            if row is None:
                return None
            context = self._json_loads(str(row["context_json"] or "{}"), {})
            if (
                isinstance(context, dict)
                and str(context.get("workflow_item_id") or "").strip()
                and not allow_workflow
            ):
                raise ValueError("自动流水线任务请在任务队列中取消，避免破坏步骤状态")
            status = str(row["status"] or "")
            if status == TaskStatus.RUNNING.value:
                raise RuntimeError("Running tasks cannot be force-cancelled safely yet")
            if status != TaskStatus.PENDING.value:
                raise ValueError("Only pending tasks can be cancelled")
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'cancelled',
                    worker_id = '',
                    lease_expires_at = '',
                    finished_at = ?,
                    message = '任务已由管理员取消',
                    error = '任务已由管理员取消',
                    updated_at = ?
                WHERE task_id = ? AND status = 'pending'
                """,
                (now, now, resolved_task_id),
            )
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (resolved_task_id,)).fetchone()
        info = self._row_to_task(row) if row is not None else None
        if info is not None:
            with self._lock:
                self._tasks[info.task_id] = info
            self._invalidate_queue_position_cache(info.queue_name)
            self._print_task_event(info.task_id, "管理员取消", "排队任务已取消")
            # A pending metahuman task never enters its handler, so its ordinary
            # handler-level finalizer cannot close the persisted processing step.
            # Keep this cancellation bridge narrowly scoped until other task
            # families explicitly define cancellation reconciliation semantics.
            if (
                str(info.task_type or "") in _METAHUMAN_PROJECT_TASK_TYPES
                or str(info.handler_name or "") in _METAHUMAN_PROJECT_TASK_TYPES
            ):
                self._notify_task_terminal_failure(info.task_id)
        return info

    def list_events(self, task_id: str, user_id: str | None = None) -> list[dict[str, Any]]:
        resolved_user_id = normalize_user_id(user_id) if user_id is not None else ""
        with get_connection() as conn:
            if resolved_user_id:
                rows = conn.execute(
                    """
                    SELECT id, task_id, user_id, project_name, step_key, task_type,
                           queue_name, worker_id, event, message, detail,
                           level, stage, fields_json, created_at
                    FROM async_task_events
                    WHERE task_id = ? AND user_id = ?
                    ORDER BY id ASC
                    """,
                    (str(task_id or ""), resolved_user_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, task_id, user_id, project_name, step_key, task_type,
                           queue_name, worker_id, event, message, detail,
                           level, stage, fields_json, created_at
                    FROM async_task_events
                    WHERE task_id = ?
                    ORDER BY id ASC
                    """,
                    (str(task_id or ""),),
                ).fetchall()
        return [self._event_row_to_dict(row) for row in rows]

    def list_user_events(self, user_id: str, *, limit: int = 200, level: str = "user") -> list[dict[str, Any]]:
        resolved_user_id = normalize_user_id(user_id)
        normalized_level = str(level or "").strip().lower()
        params: list[Any] = [resolved_user_id]
        level_filter = ""
        if normalized_level:
            level_filter = "AND level = ?"
            params.append(normalized_level)
        params.append(max(1, min(int(limit or 200), 1000)))
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, task_id, user_id, project_name, step_key, task_type,
                       queue_name, worker_id, event, message, detail,
                       level, stage, fields_json, created_at
                FROM async_task_events
                WHERE user_id = ?
                  {level_filter}
                ORDER BY id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [self._event_row_to_dict(row) for row in reversed(rows)]

    @classmethod
    def _event_row_to_dict(cls, row: Any) -> dict[str, Any]:
        item = dict(row)
        fields = cls._json_loads(str(item.pop("fields_json", "") or "{}"), {})
        item["fields"] = fields if isinstance(fields, dict) else {}
        item["level"] = str(item.get("level") or "user")
        item["stage"] = str(item.get("stage") or "")
        item["step_key"] = str(item.get("step_key") or "")
        item["queue_name"] = str(item.get("queue_name") or "")
        item["worker_id"] = str(item.get("worker_id") or "")
        return item

    def get_console_log(
        self,
        task_id: str,
        user_id: str | None = None,
        *,
        friendly: bool = False,
        tail_bytes: int | None = None,
    ) -> str:
        info = self.get(task_id)
        resolved_task_id = str(task_id or "")
        resolved_user_id = normalize_user_id(user_id) if user_id is not None else ""
        if friendly:
            events = [
                event
                for event in self.list_events(resolved_task_id, resolved_user_id or None)
                if self._normalize_event_level(str(event.get("level") or "user")) == "user"
            ]
            if events:
                return "\n".join(self._format_user_milestone_line(event) for event in events).strip()
        task_log_path = self._task_console_log_path(resolved_task_id)
        if task_log_path.exists():
            body = self._read_task_console_text(
                task_log_path,
                tail_bytes=tail_bytes if friendly else None,
            ).strip()
        else:
            events = self.list_events(resolved_task_id, resolved_user_id or None)
            body = "\n".join(self._format_console_event_line(event) for event in events).strip()
        if not body:
            body = f"[{self._now()}] [任务][{getattr(info, 'task_type', '') or 'task'}] 暂无后端输出日志"
        body = self._append_final_status_line(info, body)
        if friendly:
            return self._format_friendly_console_log(info, body)
        return self._format_console_log_header(info, resolved_task_id) + body

    def get_user_console_log(
        self,
        user_id: str,
        *,
        friendly: bool = True,
        tail_bytes: int | None = _USER_CONSOLE_LOG_TAIL_BYTES,
    ) -> str:
        resolved_user_id = normalize_user_id(user_id)
        if friendly:
            progress_log = self._format_user_progress_console_log(resolved_user_id, tail_bytes=tail_bytes)
            if progress_log:
                return progress_log
        log_path = self._user_console_log_path(resolved_user_id) if friendly else self._user_raw_console_log_path(resolved_user_id)
        if not log_path.exists():
            return self._empty_user_progress_message() if friendly else "正在等待后端输出..."
        body = self._read_task_console_text(log_path, tail_bytes=tail_bytes).strip()
        if not body:
            return self._empty_user_progress_message() if friendly else "正在等待后端输出..."
        # Keep the user-wide console as a chronological live console. Historical
        # final-status backfill belongs only in per-task log views, otherwise an
        # old failed task can appear after a newer successful run.
        if friendly:
            return self._format_friendly_console_log(None, body)
        user_labels = self._load_public_user_labels([resolved_user_id])
        return self._redact_public_technical_log(body, user_labels=user_labels)

    def get_task_diagnostics(
        self,
        task_id: str,
        user_id: str | None = None,
        *,
        tail_bytes: int | None = 512 * 1024,
    ) -> dict[str, Any]:
        info = self.get(task_id)
        resolved_task_id = str(task_id or "")
        resolved_user_id = normalize_user_id(user_id) if user_id is not None else ""
        task_log_path = self._task_console_log_path(resolved_task_id)
        if task_log_path.exists():
            raw_log = self._read_task_console_text(task_log_path, tail_bytes=tail_bytes).strip()
        else:
            events = self.list_events(resolved_task_id, resolved_user_id or None)
            raw_log = "\n".join(self._format_console_event_line(event) for event in events).strip()
        raw_log = self._append_final_status_line(info, raw_log)
        context = getattr(info, "context", None) if info is not None else {}
        if not isinstance(context, dict):
            context = {}
        status = getattr(info, "status", "") if info is not None else ""
        status_value = str(getattr(status, "value", status) or "")
        error = str(getattr(info, "error", "") or "") if info is not None else ""
        error_code = str(context.get("error_code") or (self._infer_error_code(Exception(error), error) if error else ""))
        return {
            "task_id": resolved_task_id,
            "user_id": normalize_user_id(getattr(info, "user_id", resolved_user_id or DEFAULT_USER_ID) if info is not None else resolved_user_id),
            "task_type": str(getattr(info, "task_type", "") or "") if info is not None else "",
            "task_label": self._task_type_label(getattr(info, "task_type", "") if info is not None else ""),
            "status": status_value,
            "project_name": str(getattr(info, "project_name", "") or "") if info is not None else "",
            "step_key": str(getattr(info, "step_key", "") or "") if info is not None else "",
            "queue_name": str(getattr(info, "queue_name", "") or "") if info is not None else "",
            "worker_id": str(getattr(info, "worker_id", "") or context.get("last_worker_id") or "") if info is not None else "",
            "attempts": int(getattr(info, "attempts", 0) or context.get("last_attempts") or 0) if info is not None else 0,
            "max_attempts": int(getattr(info, "max_attempts", 1) or 1) if info is not None else 1,
            "created_at": str(getattr(info, "created_at", "") or "") if info is not None else "",
            "updated_at": str(getattr(info, "updated_at", "") or "") if info is not None else "",
            "error": error,
            "error_code": error_code,
            "diagnostics": self._extract_latest_technical_diagnostics(raw_log),
            "technical_log": raw_log,
        }

    @classmethod
    def clear_user_console_log(cls, user_id: str) -> None:
        resolved_user_id = normalize_user_id(user_id)
        log_path = cls._user_console_log_path(resolved_user_id)
        raw_log_path = cls._user_raw_console_log_path(resolved_user_id)
        event_log_path = cls._user_task_event_jsonl_path(resolved_user_id)
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("", encoding="utf-8")
            raw_log_path.parent.mkdir(parents=True, exist_ok=True)
            raw_log_path.write_text("", encoding="utf-8")
            event_log_path.parent.mkdir(parents=True, exist_ok=True)
            event_log_path.write_text("", encoding="utf-8")
        except OSError:
            logger.warning("failed to clear user console log: %s", resolved_user_id, exc_info=True)
            raise

    def claim_next(self, queue_names: list[str], worker_id: str, *, lease_seconds: int = 900) -> Optional[TaskInfo]:
        normalized_queues = [str(item).strip() for item in queue_names if str(item).strip()]
        if not normalized_queues:
            normalized_queues = ["default"]
        worker = str(worker_id or "").strip() or f"worker-{uuid.uuid4().hex[:8]}"
        changed_queue_names: set[str] = set()
        newly_failed_task_ids: list[str] = []
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Timestamp after acquiring SQLite's write lock. Otherwise a
            # delayed claimant can overwrite the fairness cursor with a time
            # captured before a newer claim committed.
            now = self._now()
            lease_expires_at = self._now_plus_seconds(max(int(lease_seconds or 900), 60))
            expired_rows = conn.execute(
                """
                SELECT task_id, user_id, queue_name, task_type,
                       fair_cost_estimate, fair_claim_started_at,
                       lease_expires_at, attempts, max_attempts
                FROM async_tasks
                WHERE status = 'running'
                  AND handler_name != ''
                  AND lease_expires_at != ''
                  AND julianday(lease_expires_at) < julianday(?)
                """,
                (now,),
            ).fetchall()
            changed_queue_names.update(
                self._normalize_queue_name(row["queue_name"])
                for row in expired_rows
            )
            for expired_row in expired_rows:
                self._record_expired_scheduler_attempt(conn, expired_row, now)
                if int(expired_row["attempts"] or 0) >= max(
                    int(expired_row["max_attempts"] or 1),
                    1,
                ):
                    newly_failed_task_ids.append(str(expired_row["task_id"] or ""))
            exhausted_pending_rows = conn.execute(
                """
                SELECT task_id, queue_name
                FROM async_tasks
                WHERE status = 'pending'
                  AND handler_name != ''
                  AND attempts >= max_attempts
                """
            ).fetchall()
            changed_queue_names.update(
                self._normalize_queue_name(row["queue_name"])
                for row in exhausted_pending_rows
            )
            newly_failed_task_ids.extend(
                str(row["task_id"] or "")
                for row in exhausted_pending_rows
                if str(row["task_id"] or "")
            )
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'failed',
                    lease_expires_at = '',
                    fair_cost_estimate = 0,
                    fair_claim_started_at = '',
                    finished_at = ?,
                    error = CASE
                        WHEN error = '' THEN '任务执行进程中断，且重试次数已用尽，请重新提交。'
                        ELSE error
                    END,
                    updated_at = ?
                WHERE status = 'running'
                  AND handler_name != ''
                  AND lease_expires_at != ''
                  AND julianday(lease_expires_at) < julianday(?)
                  AND attempts >= max_attempts
                """,
                (now, now, now),
            )
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'pending',
                    worker_id = '',
                    lease_expires_at = '',
                    fair_cost_estimate = 0,
                    fair_claim_started_at = '',
                    message = CASE
                        WHEN message = '' THEN '等待重新调度'
                        ELSE message
                    END,
                    updated_at = ?
                WHERE status = 'running'
                  AND handler_name != ''
                  AND lease_expires_at != ''
                  AND julianday(lease_expires_at) < julianday(?)
                  AND attempts < max_attempts
                """,
                (now, now),
            )
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'failed',
                    finished_at = ?,
                    error = CASE
                        WHEN error = '' THEN '任务重试次数已用尽，请重新提交。'
                        ELSE error
                    END,
                    updated_at = ?
                WHERE status = 'pending'
                  AND handler_name != ''
                  AND attempts >= max_attempts
                """,
                (now, now),
            )
            selection = self._select_pending_task_for_claim(conn, normalized_queues, now)
            row = selection.get("row") if selection else None
            if row is not None:
                from app.services.gpu_resource_manager import (
                    LIP_SYNC_TASK_HANDLERS,
                    is_lip_sync_task_handler,
                    lip_sync_claim_requires_family_drain,
                    try_reserve_lip_sync_claim,
                )

                handler_name = str(row["handler_name"] or "")
                if is_lip_sync_task_handler(handler_name):
                    reserved = try_reserve_lip_sync_claim(
                        conn,
                        str(row["task_id"] or ""),
                        worker,
                        lease_expires_at,
                        task_attempt=int(row["attempts"] or 0) + 1,
                        claim_started_at=now,
                    )
                    if not reserved:
                        if lip_sync_claim_requires_family_drain(conn):
                            # The winning lip task establishes a family switch
                            # barrier. Do not refill a just-freed worker with
                            # more TTS forever; let current non-lip work drain.
                            selection = {}
                            row = None
                        else:
                            selection = self._select_pending_task_for_claim(
                                conn,
                                normalized_queues,
                                now,
                                excluded_handler_names=LIP_SYNC_TASK_HANDLERS,
                            )
                            row = selection.get("row") if selection else None
            if row is None:
                # Commit recovery before invalidating. Otherwise a reader that
                # starts after invalidation but before commit can cache the old
                # WAL snapshot for the whole TTL.
                conn.commit()
                for failed_task_id in dict.fromkeys(
                    task_id for task_id in newly_failed_task_ids if task_id
                ):
                    self._notify_task_terminal_failure(failed_task_id)
                for changed_queue_name in changed_queue_names:
                    self._invalidate_queue_position_cache(changed_queue_name)
                return None
            task_id = str(row["task_id"])
            selected_queue = self._normalize_queue_name(row["queue_name"])
            changed_queue_names.add(selected_queue)
            selected_user = normalize_user_id(row["user_id"])
            effective_priority = int(selection.get("effective_priority") or row["priority"] or 0)
            estimated_cost = float(selection.get("estimated_cost") or self._default_fair_cost_seconds())
            scheduler_delay_seconds = self._seconds_between(str(row["created_at"] or ""), now)
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'running',
                    worker_id = ?,
                    lease_expires_at = ?,
                    started_at = CASE WHEN started_at = '' THEN ? ELSE started_at END,
                    attempts = attempts + 1,
                    fair_cost_estimate = ?,
                    fair_claim_started_at = ?,
                    scheduler_delay_seconds = ?,
                    effective_priority = ?,
                    updated_at = ?
                WHERE task_id = ? AND status = 'pending'
                """,
                (
                    worker,
                    lease_expires_at,
                    now,
                    estimated_cost,
                    now,
                    scheduler_delay_seconds,
                    effective_priority,
                    now,
                    task_id,
                ),
            )
            if '"workflow_item_id":' in str(row["context_json"] or ""):
                conn.execute(
                    """
                    INSERT INTO workflow_queue_fairness (
                        queue_name, user_id, last_claimed_at
                    ) VALUES (?, ?, ?)
                    ON CONFLICT(queue_name, user_id) DO UPDATE SET
                        last_claimed_at = MAX(
                            workflow_queue_fairness.last_claimed_at,
                            excluded.last_claimed_at
                        )
                    """,
                    (selected_queue, selected_user, now),
                )
            conn.execute(
                """
                UPDATE task_queue_user_state
                SET consecutive_claims = 0,
                    updated_at = ?
                WHERE queue_name = ? AND user_id != ? AND consecutive_claims != 0
                """,
                (now, selected_queue, selected_user),
            )
            conn.execute(
                """
                INSERT INTO task_queue_user_state (
                    queue_name, user_id, virtual_runtime, claimed_count,
                    consecutive_claims, max_consecutive_claims,
                    last_claimed_at, updated_at
                ) VALUES (?, ?, ?, 1, 1, 1, ?, ?)
                ON CONFLICT(queue_name, user_id) DO UPDATE SET
                    virtual_runtime = task_queue_user_state.virtual_runtime + excluded.virtual_runtime,
                    claimed_count = task_queue_user_state.claimed_count + 1,
                    consecutive_claims = task_queue_user_state.consecutive_claims + 1,
                    max_consecutive_claims = MAX(
                        task_queue_user_state.max_consecutive_claims,
                        task_queue_user_state.consecutive_claims + 1
                    ),
                    last_claimed_at = MAX(task_queue_user_state.last_claimed_at, excluded.last_claimed_at),
                    updated_at = excluded.updated_at
                """,
                (selected_queue, selected_user, estimated_cost, now, now),
            )
            claimed = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        # Terminal project reconciliation performs its own SQLite transaction.
        # Run it only after the scheduler transaction commits, otherwise a
        # worker crash at its final lease would leave project state stuck while
        # also risking a nested write-lock failure here.
        for failed_task_id in dict.fromkeys(
            task_id for task_id in newly_failed_task_ids if task_id
        ):
            self._notify_task_terminal_failure(failed_task_id)
        for changed_queue_name in changed_queue_names:
            self._invalidate_queue_position_cache(changed_queue_name)
        info = self._row_to_task(claimed) if claimed is not None else None
        if info is not None:
            with self._lock:
                self._tasks[info.task_id] = info
        return info

    def recover_claim_before_execution_failure(
        self,
        info: TaskInfo,
        error: BaseException,
    ) -> bool:
        """Resolve an exact claim that cannot safely enter its handler.

        GPU model-family switching happens after ``claim_next`` so the worker
        can decide whether its process-local warm runtime is reusable.  If that
        release fails, process teardown is required; leaving the claim running
        would otherwise hide it until the normal 15-minute lease expires.

        Preserve the normal queued-task retry budget: requeue when another
        attempt remains, otherwise fail the exact attempt immediately.
        """

        task_id = str(getattr(info, "task_id", "") or "").strip()
        worker_id = str(getattr(info, "worker_id", "") or "").strip()
        attempts = max(int(getattr(info, "attempts", 0) or 0), 0)
        claim_started_at = str(
            getattr(info, "fair_claim_started_at", "") or ""
        ).strip()
        if not task_id or not worker_id or attempts <= 0:
            return False

        now = self._now()
        next_status = TaskStatus.FAILED
        persisted_row = None
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if (
                row is None
                or str(row["status"] or "") != TaskStatus.RUNNING.value
                or str(row["worker_id"] or "") != worker_id
                or int(row["attempts"] or 0) != attempts
                or str(row["fair_claim_started_at"] or "") != claim_started_at
            ):
                return False

            self._record_expired_scheduler_attempt(conn, row, now)
            context = self._json_loads(str(row["context_json"] or "{}"), {})
            context = context if isinstance(context, dict) else {}
            context["last_worker_id"] = worker_id
            context["last_attempts"] = attempts
            can_retry = attempts < max(int(row["max_attempts"] or 1), 1)
            if can_retry:
                next_status = TaskStatus.PENDING
                for stale_key in (
                    "error_code",
                    "failure_message",
                    "next_message",
                    "last_user_stage",
                    "last_user_message",
                ):
                    context.pop(stale_key, None)
                context["progress_visible"] = False
                cursor = conn.execute(
                    """
                    UPDATE async_tasks
                    SET status = 'pending',
                        worker_id = '',
                        lease_expires_at = '',
                        fair_cost_estimate = 0,
                        fair_claim_started_at = '',
                        message = 'GPU 服务正在安全恢复，任务已重新排队',
                        progress = 0,
                        context_json = ?,
                        result_json = 'null',
                        error = '',
                        updated_at = ?
                    WHERE task_id = ? AND status = 'running'
                      AND worker_id = ? AND attempts = ?
                      AND fair_claim_started_at = ?
                    """,
                    (
                        self._json_dumps(context),
                        now,
                        task_id,
                        worker_id,
                        attempts,
                        claim_started_at,
                    ),
                )
            else:
                public_error = "GPU 服务安全切换失败，任务未开始执行，请重新提交。"
                context.update(
                    {
                        "error_code": "GPU_WORKER_RELEASE_FAILED",
                        "failure_message": public_error,
                        "progress_visible": True,
                    }
                )
                cursor = conn.execute(
                    """
                    UPDATE async_tasks
                    SET status = 'failed',
                        lease_expires_at = '',
                        fair_cost_estimate = 0,
                        fair_claim_started_at = '',
                        finished_at = ?,
                        message = ?,
                        context_json = ?,
                        error = ?,
                        updated_at = ?
                    WHERE task_id = ? AND status = 'running'
                      AND worker_id = ? AND attempts = ?
                      AND fair_claim_started_at = ?
                    """,
                    (
                        now,
                        public_error,
                        self._json_dumps(context),
                        public_error,
                        now,
                        task_id,
                        worker_id,
                        attempts,
                        claim_started_at,
                    ),
                )
            if int(cursor.rowcount or 0) != 1:
                return False
            persisted_row = conn.execute(
                "SELECT * FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()

        self._release_preclaimed_gpu_slot(info)
        if persisted_row is not None:
            persisted = self._row_to_task(persisted_row)
            with self._lock:
                self._tasks[task_id] = persisted
            self._invalidate_queue_position_cache(persisted.queue_name)
        logger.error(
            "GPU worker could not release its warm model before task execution; "
            "task=%s worker=%s attempts=%s status=%s error=%s",
            task_id,
            worker_id,
            attempts,
            next_status.value,
            error,
        )
        self._print_task_event(
            task_id,
            "GPU 安全恢复",
            "任务已重新排队" if next_status == TaskStatus.PENDING else "任务未能开始执行",
        )
        if next_status == TaskStatus.FAILED:
            self._notify_task_terminal_failure(task_id)
        return True

    def recover_worker_claims_on_start(
        self,
        worker_id: str,
        queue_names: list[str],
    ) -> dict[str, int]:
        """Immediately resolve claims left by the previous same worker slot.

        Production worker ids are stable container slots (for example
        ``gpu-0-1:1``).  This method is called only after that new container
        process has cleared its stale GPU slots, which proves the prior process
        for the exact id is gone. Claims owned by other worker ids are never
        touched and keep the normal heartbeat/lease recovery semantics.
        """

        resolved_worker_id = str(worker_id or "").strip()
        queues = sorted(
            {
                self._normalize_queue_name(queue)
                for queue in (queue_names or [])
                if str(queue or "").strip()
            }
        )
        if not resolved_worker_id or not queues:
            return {"requeued": 0, "failed": 0}
        placeholders = ",".join("?" for _ in queues)
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM async_tasks
                WHERE status = 'running'
                  AND worker_id = ?
                  AND queue_name IN ({placeholders})
                ORDER BY datetime(created_at) ASC, task_id ASC
                """,
                (resolved_worker_id, *queues),
            ).fetchall()

        counts = {"requeued": 0, "failed": 0}
        for row in rows:
            info = self._row_to_task(row)
            if not self.recover_claim_before_execution_failure(
                info,
                RuntimeError("Worker restarted before the claimed task completed"),
            ):
                continue
            recovered = self.get(info.task_id)
            status = getattr(getattr(recovered, "status", ""), "value", getattr(recovered, "status", ""))
            if str(status or "").strip().lower() == TaskStatus.PENDING.value:
                counts["requeued"] += 1
            elif str(status or "").strip().lower() == TaskStatus.FAILED.value:
                counts["failed"] += 1
        return counts

    def _requeue_gpu_infrastructure_timeout(
        self,
        info: TaskInfo,
        error: BaseException,
        error_code: str,
    ) -> bool:
        """Requeue a current GPU claim when admission infrastructure times out.

        A slot/memory admission timeout happens before model inference starts.
        It is therefore safe to consume the bounded task retry budget instead
        of immediately presenting it as a product failure.  The exact worker
        attempt is checked so an expired worker cannot requeue its replacement.
        """

        normalized_error_code = str(error_code or "").strip().upper()
        if normalized_error_code not in _GPU_INFRASTRUCTURE_TIMEOUT_CODES:
            return False

        task_id = str(getattr(info, "task_id", "") or "").strip()
        worker_id = str(getattr(info, "worker_id", "") or "").strip()
        attempts = max(int(getattr(info, "attempts", 0) or 0), 0)
        claim_started_at = str(
            getattr(info, "fair_claim_started_at", "") or ""
        ).strip()
        if not task_id or not worker_id or attempts <= 0:
            return False

        now = self._now()
        persisted_row = None
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if (
                row is None
                or str(row["status"] or "") != TaskStatus.RUNNING.value
                or str(row["worker_id"] or "") != worker_id
                or int(row["attempts"] or 0) != attempts
                or str(row["fair_claim_started_at"] or "") != claim_started_at
                or attempts >= max(int(row["max_attempts"] or 1), 1)
            ):
                return False

            self._record_expired_scheduler_attempt(conn, row, now)
            context = self._json_loads(str(row["context_json"] or "{}"), {})
            context = context if isinstance(context, dict) else {}
            for stale_key in (
                "error_code",
                "failure_message",
                "last_user_stage",
                "last_user_message",
            ):
                context.pop(stale_key, None)
            context.update(
                {
                    "last_worker_id": worker_id,
                    "last_attempts": attempts,
                    "last_infrastructure_error_code": normalized_error_code,
                    "infrastructure_retry_count": int(
                        context.get("infrastructure_retry_count") or 0
                    )
                    + 1,
                    "next_message": "等待 GPU 资源恢复",
                    "progress_visible": True,
                }
            )
            diagnostics = self._gpu_infrastructure_timeout_diagnostics(error)
            if diagnostics:
                context["gpu_resource_diagnostics"] = diagnostics
            message = (
                "GPU 显存资源正在自动恢复，配音任务已重新排队"
                if normalized_error_code == "GPU_MEMORY_ADMISSION_TIMEOUT"
                else "GPU 执行槽位正在自动恢复，任务已重新排队"
            )
            cursor = conn.execute(
                """
                UPDATE async_tasks
                SET status = 'pending',
                    worker_id = '',
                    lease_expires_at = '',
                    fair_cost_estimate = 0,
                    fair_claim_started_at = '',
                    finished_at = '',
                    message = ?,
                    context_json = ?,
                    result_json = 'null',
                    error = '',
                    updated_at = ?
                WHERE task_id = ? AND status = 'running'
                  AND worker_id = ? AND attempts = ?
                  AND fair_claim_started_at = ?
                """,
                (
                    message,
                    self._json_dumps(context),
                    now,
                    task_id,
                    worker_id,
                    attempts,
                    claim_started_at,
                ),
            )
            if int(cursor.rowcount or 0) != 1:
                return False
            persisted_row = conn.execute(
                "SELECT * FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()

        if persisted_row is not None:
            persisted = self._row_to_task(persisted_row)
            with self._lock:
                self._tasks[task_id] = persisted
            self._invalidate_queue_position_cache(persisted.queue_name)
        logger.warning(
            "GPU admission timeout requeued task=%s worker=%s attempts=%s code=%s error=%s",
            task_id,
            worker_id,
            attempts,
            normalized_error_code,
            error,
        )
        self._print_task_event(task_id, "GPU 资源恢复", "任务已自动重新排队")
        return True

    def _select_pending_task_for_claim(
        self,
        conn,
        queue_names: list[str],
        now: str,
        *,
        excluded_handler_names: set[str] | frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Choose one task while preserving KB's interactive priority layer.

        Ordinary/manual work continues to compete globally by effective
        priority.  Automatic workflow tasks first receive a per-user dynamic
        share, then use virtual runtime and per-user priority.  The final
        ordinary-vs-workflow comparison keeps an interactive task at priority
        100 ahead of normal workflow starts/continuations, matching the product
        contract that manual work may jump the automatic backlog.
        """

        if not self._env_bool("APP_TASK_FAIR_SCHEDULER_ENABLED", True):
            return self._select_legacy_pending_task_for_claim(
                conn,
                queue_names,
                excluded_handler_names=excluded_handler_names,
            )

        placeholders = ",".join("?" for _ in queue_names)
        handler_exclusion_sql, handler_exclusion_args = self._handler_exclusion_sql(
            excluded_handler_names
        )
        workflow_activity_exclusion_sql = (
            handler_exclusion_sql.replace(
                "AND handler_name",
                "AND (status = 'running' OR handler_name",
                1,
            )
            + ")"
            if handler_exclusion_sql
            else ""
        )
        priority_sql, priority_args = self._effective_priority_sql(now)
        ordinary_row = conn.execute(
            f"""
            SELECT *, {priority_sql} AS claim_effective_priority
            FROM async_tasks
            WHERE status = 'pending'
              AND handler_name != ''
              {handler_exclusion_sql}
              AND queue_name IN ({placeholders})
              AND attempts < max_attempts
              AND context_json NOT LIKE '%"workflow_item_id":%'
            ORDER BY claim_effective_priority DESC, created_at ASC, task_id ASC
            LIMIT 1
            """,
            (*priority_args, *handler_exclusion_args, *queue_names),
        ).fetchone()
        ordinary_candidate: dict[str, Any] = {}
        if ordinary_row is not None:
            ordinary_candidate = {
                "row": ordinary_row,
                "effective_priority": self._effective_priority(
                    int(ordinary_row["priority"] or 0),
                    str(ordinary_row["created_at"] or ""),
                    now,
                ),
                "estimated_cost": self._estimated_task_cost(
                    conn,
                    str(ordinary_row["queue_name"] or "default"),
                    str(ordinary_row["task_type"] or ""),
                ),
            }

        workflow_candidates: list[dict[str, Any]] = []
        for raw_queue in queue_names:
            queue_name = self._normalize_queue_name(raw_queue)
            # User selection is independent of the contents of that user's
            # queue head.  Push active-user/running-share aggregation into
            # SQLite and return one user instead of materialising every
            # pending/running workflow task under the write lock.
            selected_user_row = conn.execute(
                f"""
                WITH workflow_activity AS (
                    SELECT user_id,
                           MAX(CASE
                               WHEN status = 'pending' AND attempts < max_attempts
                               THEN 1 ELSE 0
                           END) AS has_pending
                    FROM async_tasks
                    WHERE queue_name = ?
                      AND status IN ('pending', 'running')
                      AND handler_name != ''
                      {workflow_activity_exclusion_sql}
                      AND context_json LIKE '%"workflow_item_id":%'
                      AND (status = 'running' OR attempts < max_attempts)
                    GROUP BY user_id
                ),
                activity_with_count AS (
                    SELECT user_id, has_pending,
                           COUNT(1) OVER () AS active_user_count
                    FROM workflow_activity
                ),
                running_by_user AS (
                    SELECT user_id, COUNT(1) AS running_count
                    FROM async_tasks
                    WHERE queue_name = ?
                      AND status = 'running'
                      AND handler_name != ''
                    GROUP BY user_id
                ),
                candidates AS (
                    SELECT activity.user_id,
                           COALESCE(running.running_count, 0) AS running_count,
                           COALESCE(state.virtual_runtime, 0) AS virtual_runtime,
                           COALESCE(state.last_claimed_at, '') AS last_claimed_at,
                           MAX(1, CAST(? / MAX(activity.active_user_count, 1) AS INTEGER)) AS fair_share
                    FROM activity_with_count AS activity
                    LEFT JOIN running_by_user AS running
                      ON running.user_id = activity.user_id
                    LEFT JOIN task_queue_user_state AS state
                      ON state.queue_name = ? AND state.user_id = activity.user_id
                    WHERE activity.has_pending = 1
                )
                SELECT user_id, running_count, virtual_runtime,
                       last_claimed_at, fair_share
                FROM candidates
                ORDER BY CASE WHEN running_count < fair_share THEN 0 ELSE 1 END ASC,
                         running_count ASC,
                         virtual_runtime ASC,
                         last_claimed_at ASC,
                         user_id ASC
                LIMIT 1
                """,
                (
                    queue_name,
                    *handler_exclusion_args,
                    queue_name,
                    self._queue_capacity(queue_name),
                    queue_name,
                ),
            ).fetchone()
            if selected_user_row is None:
                continue

            selected_user_db = str(selected_user_row["user_id"] or "")
            selected_row = conn.execute(
                f"""
                SELECT *, {priority_sql} AS claim_effective_priority
                FROM async_tasks
                WHERE queue_name = ?
                  AND user_id = ?
                  AND status = 'pending'
                  AND handler_name != ''
                  {handler_exclusion_sql}
                  AND attempts < max_attempts
                  AND context_json LIKE '%"workflow_item_id":%'
                ORDER BY claim_effective_priority DESC, created_at ASC, task_id ASC
                LIMIT 1
                """,
                (
                    *priority_args,
                    queue_name,
                    selected_user_db,
                    *handler_exclusion_args,
                ),
            ).fetchone()
            if selected_row is None:
                continue
            workflow_candidates.append(
                {
                    "row": selected_row,
                    "effective_priority": self._effective_priority(
                        int(selected_row["priority"] or 0),
                        str(selected_row["created_at"] or ""),
                        now,
                    ),
                    "estimated_cost": self._estimated_task_cost(
                        conn,
                        queue_name,
                        str(selected_row["task_type"] or ""),
                    ),
                    "virtual_runtime": float(
                        selected_user_row["virtual_runtime"] or 0
                    ),
                }
            )

        workflow_candidate = (
            min(
                workflow_candidates,
                key=lambda item: (
                    -int(item["effective_priority"] or 0),
                    float(item.get("virtual_runtime") or 0),
                    str(item["row"]["created_at"] or ""),
                    str(item["row"]["task_id"] or ""),
                ),
            )
            if workflow_candidates
            else {}
        )
        candidates = [item for item in (ordinary_candidate, workflow_candidate) if item]
        if not candidates:
            return {}
        return min(
            candidates,
            key=lambda item: (
                -int(item["effective_priority"] or 0),
                str(item["row"]["created_at"] or ""),
                str(item["row"]["task_id"] or ""),
            ),
        )

    @classmethod
    def _effective_priority_sql(cls, now: str) -> tuple[str, tuple[Any, ...]]:
        """Return SQLite ordering equivalent to :meth:`_effective_priority`.

        Task timestamps written by this manager include an explicit offset.
        The fallback for offset-less legacy timestamps mirrors Python's
        Beijing-time assumption so those rows keep the same aging semantics.
        The winning row is still recomputed by ``_effective_priority`` before
        it is persisted; this expression exists only to compress the SQL
        candidate set to one row.
        """

        if not cls._env_bool("APP_TASK_PRIORITY_AGING_ENABLED", True):
            return "CAST(priority AS INTEGER)", ()
        interval = max(cls._env_int("APP_TASK_PRIORITY_AGING_INTERVAL_SECONDS", 300), 1)
        increment = max(cls._env_int("APP_TASK_PRIORITY_AGING_INCREMENT", 10), 0)
        maximum = max(cls._env_int("APP_TASK_PRIORITY_AGING_MAX_BOOST", 200), 0)
        if increment == 0 or maximum == 0:
            return "CAST(priority AS INTEGER)", ()
        created_julianday = """
            julianday(
                CASE
                    WHEN created_at = '' THEN NULL
                    WHEN UPPER(SUBSTR(created_at, -1, 1)) = 'Z'
                      OR SUBSTR(created_at, -6, 1) IN ('+', '-')
                    THEN created_at
                    ELSE created_at || '+08:00'
                END
            )
        """
        return (
            f"""
            CAST(priority AS INTEGER) + MIN(
                {maximum},
                CAST(
                    MAX(
                        COALESCE((julianday(?) - {created_julianday}) * 86400.0, 0.0),
                        0.0
                    ) / {interval}
                    AS INTEGER
                ) * {increment}
            )
            """,
            (now,),
        )

    def _select_legacy_pending_task_for_claim(
        self,
        conn,
        queue_names: list[str],
        *,
        excluded_handler_names: set[str] | frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Reproduce the pre-enhancement KB selector for emergency rollback."""

        placeholders = ",".join("?" for _ in queue_names)
        handler_exclusion_sql, handler_exclusion_args = self._handler_exclusion_sql(
            excluded_handler_names
        )
        ordinary_row = conn.execute(
            f"""
            SELECT * FROM async_tasks
            WHERE status = 'pending'
              AND handler_name != ''
              {handler_exclusion_sql}
              AND queue_name IN ({placeholders})
              AND attempts < max_attempts
              AND context_json NOT LIKE '%"workflow_item_id":%'
            ORDER BY priority DESC, created_at ASC, task_id ASC
            LIMIT 1
            """,
            (*handler_exclusion_args, *queue_names),
        ).fetchone()
        workflow_row = conn.execute(
            f"""
            WITH ranked_workflow AS (
                SELECT t.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY t.user_id
                           ORDER BY t.priority DESC, t.created_at ASC, t.task_id ASC
                       ) AS user_rank
                FROM async_tasks AS t
                WHERE t.status = 'pending'
                  AND t.handler_name != ''
                  {handler_exclusion_sql.replace('handler_name', 't.handler_name')}
                  AND t.queue_name IN ({placeholders})
                  AND t.attempts < t.max_attempts
                  AND t.context_json LIKE '%"workflow_item_id":%'
            ),
            workflow_metrics AS (
                SELECT user_id, COUNT(*) AS running_count
                FROM async_tasks
                WHERE status = 'running'
                  AND handler_name != ''
                  AND queue_name IN ({placeholders})
                  AND context_json LIKE '%"workflow_item_id":%'
                GROUP BY user_id
            )
            SELECT head.*,
                   COALESCE(metrics.running_count, 0) AS running_count,
                   COALESCE(fairness.last_claimed_at, '') AS last_claimed_at
            FROM ranked_workflow AS head
            LEFT JOIN workflow_metrics AS metrics ON metrics.user_id = head.user_id
            LEFT JOIN workflow_queue_fairness AS fairness
              ON fairness.user_id = head.user_id
             AND fairness.queue_name = head.queue_name
            WHERE head.user_rank = 1
            ORDER BY COALESCE(metrics.running_count, 0) ASC,
                     CASE WHEN COALESCE(fairness.last_claimed_at, '') = '' THEN 0 ELSE 1 END ASC,
                     COALESCE(fairness.last_claimed_at, '') ASC,
                     head.priority DESC, head.created_at ASC, head.task_id ASC
            LIMIT 1
            """,
            (
                *handler_exclusion_args,
                *queue_names,
                *queue_names,
            ),
        ).fetchone()
        candidates = [item for item in (ordinary_row, workflow_row) if item is not None]
        if not candidates:
            return {}
        row = min(
            candidates,
            key=lambda item: (
                -int(item["priority"] or 0),
                str(item["created_at"] or ""),
                str(item["task_id"] or ""),
            ),
        )
        return {
            "row": row,
            "effective_priority": int(row["priority"] or 0),
            "estimated_cost": self._estimated_task_cost(
                conn,
                str(row["queue_name"] or "default"),
                str(row["task_type"] or ""),
            ),
        }

    @staticmethod
    def _handler_exclusion_sql(
        excluded_handler_names: set[str] | frozenset[str] | None,
    ) -> tuple[str, tuple[str, ...]]:
        names = tuple(
            sorted(
                {
                    str(handler_name or "").strip()
                    for handler_name in (excluded_handler_names or ())
                    if str(handler_name or "").strip()
                }
            )
        )
        if not names:
            return "", ()
        placeholders = ",".join("?" for _ in names)
        return f"AND handler_name NOT IN ({placeholders})", names

    def _estimated_task_cost(self, conn, queue_name: str, task_type: str) -> float:
        if not self._env_bool("APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED", True):
            return self._default_fair_cost_seconds()
        row = conn.execute(
            """
            SELECT sample_count, ewma_runtime_seconds
            FROM task_type_runtime_stats
            WHERE queue_name = ? AND task_type = ?
            """,
            (self._normalize_queue_name(queue_name), str(task_type or "")),
        ).fetchone()
        estimate = (
            float(row["ewma_runtime_seconds"] or 0)
            if row is not None and int(row["sample_count"] or 0) > 0
            else 0.0
        )
        if estimate <= 0:
            estimate = self._default_fair_cost_seconds()
        maximum = max(float(self._env_int("APP_TASK_FAIR_MAX_COST_SECONDS", 21600)), 1.0)
        return max(0.01, min(estimate, maximum))

    def _record_expired_scheduler_attempt(self, conn, row: Any, now: str) -> None:
        """Correct one expired claim without double-charging its later retry."""

        estimated = max(float(row["fair_cost_estimate"] or 0), 0.0)
        claimed_at = str(row["fair_claim_started_at"] or "")
        if estimated <= 0 and not claimed_at:
            return
        service_end = now
        lease_expires_at = str(row["lease_expires_at"] or "")
        try:
            now_dt = datetime.fromisoformat(str(now or "").replace("Z", "+00:00"))
            lease_dt = datetime.fromisoformat(lease_expires_at.replace("Z", "+00:00"))
            if lease_dt < now_dt:
                service_end = lease_expires_at
        except (TypeError, ValueError):
            pass
        actual_seconds = max(self._seconds_between(claimed_at, service_end), 0.001)
        correction = actual_seconds - estimated
        queue_name = self._normalize_queue_name(row["queue_name"])
        user_id = normalize_user_id(row["user_id"])
        conn.execute(
            """
            INSERT INTO task_queue_user_state (
                queue_name, user_id, virtual_runtime,
                total_runtime_seconds, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(queue_name, user_id) DO UPDATE SET
                virtual_runtime = MAX(
                    0,
                    task_queue_user_state.virtual_runtime + excluded.virtual_runtime
                ),
                total_runtime_seconds = (
                    task_queue_user_state.total_runtime_seconds
                    + excluded.total_runtime_seconds
                ),
                updated_at = excluded.updated_at
            """,
            (queue_name, user_id, correction, actual_seconds, now),
        )

    @classmethod
    def _ensure_task_console_stream_proxy(cls) -> None:
        global _task_console_stream_proxy_installed
        if _task_console_stream_proxy_installed:
            return
        with _task_console_stream_proxy_lock:
            if _task_console_stream_proxy_installed:
                return
            if not isinstance(sys.stdout, _TaskConsoleStream):
                sys.stdout = _TaskConsoleStream(sys.stdout)
            if not isinstance(sys.stderr, _TaskConsoleStream):
                sys.stderr = _TaskConsoleStream(sys.stderr)
            cls._ensure_task_console_thread_context_patch()
            _task_console_stream_proxy_installed = True

    @classmethod
    def _ensure_task_console_thread_context_patch(cls) -> None:
        global _task_console_thread_patch_installed, _task_console_original_thread_start
        if _task_console_thread_patch_installed:
            return

        original_start = threading.Thread.start

        def start_with_task_console_context(thread_self, *args, **kwargs):
            task_id = _task_console_task_id.get("")
            user_id = _task_console_user_id.get("")
            worker_id = _task_console_worker_id.get("")
            attempts = _task_console_attempts.get(0)
            fair_claim_started_at = _task_console_fair_claim_started_at.get("")
            if (task_id or user_id) and not getattr(thread_self, "_kb_task_console_context_wrapped", False):
                original_run = thread_self.run

                def run_with_task_console_context(*run_args, **run_kwargs):
                    task_token = _task_console_task_id.set(task_id)
                    user_token = _task_console_user_id.set(user_id)
                    worker_token = _task_console_worker_id.set(worker_id)
                    attempts_token = _task_console_attempts.set(attempts)
                    fair_claim_token = _task_console_fair_claim_started_at.set(
                        fair_claim_started_at
                    )
                    try:
                        return original_run(*run_args, **run_kwargs)
                    finally:
                        _task_console_fair_claim_started_at.reset(fair_claim_token)
                        _task_console_attempts.reset(attempts_token)
                        _task_console_worker_id.reset(worker_token)
                        _task_console_user_id.reset(user_token)
                        _task_console_task_id.reset(task_token)

                thread_self.run = run_with_task_console_context
                setattr(thread_self, "_kb_task_console_context_wrapped", True)

            return original_start(thread_self, *args, **kwargs)

        _task_console_original_thread_start = original_start
        threading.Thread.start = start_with_task_console_context
        _task_console_thread_patch_installed = True

    @classmethod
    @contextmanager
    def _capture_task_console_output(
        cls,
        task_id: str,
        user_id: str = "",
        *,
        worker_id: str = "",
        attempts: int = 0,
        fair_claim_started_at: str = "",
    ):
        cls._ensure_task_console_stream_proxy()
        token = _task_console_task_id.set(str(task_id or ""))
        user_token = _task_console_user_id.set(normalize_user_id(user_id))
        worker_token = _task_console_worker_id.set(str(worker_id or ""))
        attempts_token = _task_console_attempts.set(int(attempts or 0))
        fair_claim_token = _task_console_fair_claim_started_at.set(
            str(fair_claim_started_at or "")
        )
        try:
            yield
        finally:
            _task_console_fair_claim_started_at.reset(fair_claim_token)
            _task_console_attempts.reset(attempts_token)
            _task_console_worker_id.reset(worker_token)
            _task_console_user_id.reset(user_token)
            _task_console_task_id.reset(token)

    @staticmethod
    def _ensure_workflow_task_ownership(info: TaskInfo) -> None:
        context = dict(info.context or {})
        item_id = str(context.get("workflow_item_id") or "").strip()
        if not item_id:
            TaskManager._ensure_batch_project_task_allowed(context)
            return
        if str(info.task_type or "") == "workflow_advance":
            return
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT user_id, project_name, status, version, current_task_id
                FROM workflow_run_items
                WHERE item_id = ?
                """,
                (item_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("批量流水线条目不存在，任务已停止")
        current_task_id = str(row["current_task_id"] or "")
        if (
            normalize_user_id(row["user_id"]) != normalize_user_id(info.user_id)
            or str(row["project_name"] or "") != str(info.project_name or "")
            or str(row["status"] or "") != "running"
            or current_task_id not in {info.task_id, f"dispatch:{info.task_id}"}
        ):
            raise RuntimeError("批量流水线任务归属已变化，旧任务已停止")
        raw_version = context.get("workflow_version")
        if raw_version is not None:
            try:
                expected_version = int(raw_version)
            except (TypeError, ValueError) as exc:
                raise RuntimeError("批量流水线任务版本无效") from exc
            if int(row["version"] or 0) < expected_version:
                raise RuntimeError("批量流水线任务版本已失效")

    @staticmethod
    @contextmanager
    def _workflow_task_write_scope(info: Optional[TaskInfo]):
        context = dict(info.context or {}) if info is not None else {}
        item_id = str(context.get("workflow_item_id") or "").strip()
        if not item_id or str(info.task_type or "") == "workflow_advance":
            yield
            return
        raw_version = context.get("workflow_version")
        try:
            expected_version = int(raw_version) if raw_version is not None else None
        except (TypeError, ValueError):
            expected_version = None
        with workflow_write_context(
            item_id=item_id,
            task_id=str(info.task_id or ""),
            worker_id=str(info.worker_id or ""),
            attempts=int(info.attempts or 0),
            expected_version=expected_version,
            project_name=str(info.project_name or ""),
            user_id=str(info.user_id or ""),
        ):
            yield

    @staticmethod
    def _workflow_execution_lock_path(info: TaskInfo) -> Path:
        context = dict(info.context or {})
        project_name = str(info.project_name or context.get("project_name") or "").strip()
        if not project_name:
            raise RuntimeError("workflow task is missing its project name")
        lock_key = f"{normalize_user_id(info.user_id)}\0{project_name}"
        digest = hashlib.sha256(lock_key.encode("utf-8", errors="replace")).hexdigest()
        lock_dir = get_data_dir() / "workflow_execution_locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        return lock_dir / f"{digest}.lock"

    @staticmethod
    def _try_acquire_workflow_file_lock(handle: Any) -> bool:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK, 13, 36}:
                    return False
                raise

        import fcntl

        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN}:
                return False
            raise

    @staticmethod
    def _release_workflow_file_lock(handle: Any) -> None:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            return

        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _workflow_execution_still_owned(self, info: TaskInfo) -> bool:
        if not self._is_current_claim(info):
            return False
        try:
            self._ensure_workflow_task_ownership(info)
        except Exception:
            logger.info(
                "Workflow execution ownership is no longer valid for task %s worker=%s attempts=%s",
                info.task_id,
                info.worker_id,
                info.attempts,
            )
            return False
        return True

    def _fail_invalid_workflow_execution_if_current(self, info: TaskInfo) -> bool:
        """Terminally fence a still-current claim whose item ownership vanished."""

        if not self._is_current_claim(info):
            return False
        public_error = "自动流水线任务归属已失效，任务已停止执行"
        persisted = self._update_task(
            info.task_id,
            status=TaskStatus.FAILED,
            message=public_error,
            next_message="",
            error=public_error,
            context_updates={
                "error_code": "workflow_execution_ownership_lost",
                "failure_message": public_error,
            },
            expected_worker_id=info.worker_id,
            expected_attempts=info.attempts,
        )
        if persisted:
            self._notify_workflow_terminal_task(info.task_id)
            self._print_task_event(info.task_id, "失败")
        return persisted

    @contextmanager
    def _workflow_project_execution_scope(self, info: Optional[TaskInfo]):
        context = dict(info.context or {}) if info is not None else {}
        item_id = str(context.get("workflow_item_id") or "").strip()
        if info is None or not item_id or str(info.task_type or "") == "workflow_advance":
            yield True
            return

        lock_path = self._workflow_execution_lock_path(info)
        lock_key = str(lock_path)
        with _workflow_execution_locks_guard:
            thread_lock = _workflow_execution_locks.get(lock_key)
            if thread_lock is None:
                thread_lock = _WorkflowExecutionThreadLock(lock=threading.Lock())
                _workflow_execution_locks[lock_key] = thread_lock
            thread_lock.references += 1

        thread_lock_acquired = False
        file_lock_acquired = False
        file_handle = None
        try:
            while not thread_lock_acquired:
                if not self._workflow_execution_still_owned(info):
                    yield False
                    return
                thread_lock_acquired = thread_lock.lock.acquire(timeout=0.2)

            file_handle = lock_path.open("a+b")
            os.set_inheritable(file_handle.fileno(), False)
            if lock_path.stat().st_size == 0:
                file_handle.write(b"\0")
                file_handle.flush()

            while not file_lock_acquired:
                if not self._workflow_execution_still_owned(info):
                    yield False
                    return
                file_lock_acquired = self._try_acquire_workflow_file_lock(file_handle)
                if not file_lock_acquired:
                    time.sleep(0.2)

            # The claimant or item may have changed while the OS lock became
            # available.  Fail closed immediately before entering the real
            # handler; the waiting worker's lease heartbeat remains active.
            if not self._workflow_execution_still_owned(info):
                yield False
                return
            yield True
        finally:
            if file_lock_acquired and file_handle is not None:
                try:
                    self._release_workflow_file_lock(file_handle)
                except OSError:
                    logger.warning("failed to release workflow execution lock %s", lock_path, exc_info=True)
            if file_handle is not None:
                file_handle.close()
            if thread_lock_acquired:
                thread_lock.lock.release()
            with _workflow_execution_locks_guard:
                thread_lock.references -= 1
                if thread_lock.references <= 0 and not thread_lock.lock.locked():
                    _workflow_execution_locks.pop(lock_key, None)

    @staticmethod
    @contextmanager
    def _ordinary_project_write_scope(info: Optional[TaskInfo]):
        context = dict(info.context or {}) if info is not None else {}
        project_name = str(getattr(info, "project_name", "") or context.get("project_name") or "").strip()
        if not project_name or str(context.get("workflow_item_id") or "").strip():
            yield
            return
        task_id = str(getattr(info, "task_id", "") or "")
        worker_id = str(getattr(info, "worker_id", "") or "")
        attempts = int(getattr(info, "attempts", 0) or 0)
        claim_started_at = str(
            getattr(info, "fair_claim_started_at", "") or ""
        ).strip()
        claim_token = (
            hashlib.sha256(claim_started_at.encode("utf-8")).hexdigest()[:16]
            if claim_started_at
            else ""
        )
        owner_id = (
            f"task:{task_id}:{worker_id}:{attempts}"
            + (f":{claim_token}" if claim_token else "")
            if worker_id and attempts > 0
            else f"task:{task_id}"
        )
        with project_write_lease(
            str(getattr(info, "user_id", "") or context.get("user_id") or ""),
            project_name,
            owner_id=owner_id,
        ):
            yield

    def execute_claimed(self, info: TaskInfo) -> None:
        registered = get_registered_task(info.handler_name)
        if registered is None:
            public_error = f"未注册的任务处理器: {info.handler_name}"
            persisted = self._update_task(
                info.task_id,
                status=TaskStatus.FAILED,
                message=public_error,
                error=public_error,
                context_updates={
                    "error_code": "TASK_HANDLER_NOT_REGISTERED",
                    "failure_message": public_error,
                },
                expected_worker_id=info.worker_id,
                expected_attempts=info.attempts,
            )
            self._release_preclaimed_gpu_slot(info)
            if persisted:
                self._notify_task_terminal_failure(info.task_id)
                self._print_task_event(info.task_id, "失败")
            return
        payload = dict(info.payload or {})
        args = tuple(payload.get("args") or [])
        kwargs = dict(payload.get("kwargs") or {})
        pass_task_id = bool(payload.get("pass_task_id", False))
        heartbeat_stop = threading.Event()
        heartbeat_thread = threading.Thread(
            target=self._heartbeat_task_lease,
            args=(info.task_id, info.worker_id, info.attempts, heartbeat_stop),
            name=f"task-lease-heartbeat-{info.task_id}",
            daemon=True,
        )
        heartbeat_thread.start()
        self._print_task_event(info.task_id, "开始")
        try:
            from app.services.gpu_resource_manager import (
                build_gpu_claim_token,
                gpu_task_context,
                is_lip_sync_task_handler,
                tts_engine_for_task_handler,
            )

            context = dict(info.context or {})
            is_real_workflow_task = bool(
                str(context.get("workflow_item_id") or "").strip()
                and str(info.task_type or "") != "workflow_advance"
            )
            if not is_real_workflow_task:
                self._ensure_workflow_task_ownership(info)
            with user_context(info.user_id), gpu_task_context(
                info.task_id,
                info.worker_id,
                info.attempts,
                build_gpu_claim_token(info.attempts, info.fair_claim_started_at),
                manage_lip_sync_residency=is_lip_sync_task_handler(
                    info.handler_name
                ),
                tts_engine=tts_engine_for_task_handler(info.handler_name),
                validate_task_claim=True,
            ), self._capture_task_console_output(
                info.task_id,
                info.user_id,
                worker_id=info.worker_id,
                attempts=info.attempts,
                fair_claim_started_at=info.fair_claim_started_at,
            ), self._ordinary_project_write_scope(info), self._workflow_task_write_scope(
                info
            ), self._workflow_project_execution_scope(info) as workflow_execution_owned:
                if not workflow_execution_owned:
                    logger.warning(
                        "Skip stale workflow execution for task %s worker=%s attempts=%s",
                        info.task_id,
                        info.worker_id,
                        info.attempts,
                    )
                    self._fail_invalid_workflow_execution_if_current(info)
                    return
                result = registered.fn(info.task_id, *args, **kwargs) if pass_task_id else registered.fn(*args, **kwargs)
            if self._is_current_claim(info):
                persisted = self._update_task(
                    info.task_id,
                    status=TaskStatus.COMPLETED,
                    message="任务已完成",
                    next_message="",
                    progress=1.0,
                    progress_visible=True,
                    result=result,
                    error=None,
                    expected_worker_id=info.worker_id,
                    expected_attempts=info.attempts,
                )
                if persisted:
                    self._notify_workflow_terminal_task(info.task_id)
                    self._print_task_event(info.task_id, "完成")
            else:
                logger.warning("Skip stale completion for task %s worker=%s attempts=%s", info.task_id, info.worker_id, info.attempts)
        except Exception as exc:
            traceback_text = traceback.format_exc()
            public_error = self._format_public_error(exc)
            error_code = self._infer_error_code(exc, public_error)
            failure_message = self._format_failure_message(info.task_type, public_error)
            if self._requeue_gpu_infrastructure_timeout(info, exc, error_code):
                return
            failure_context_updates = {
                "error_code": error_code,
                "failure_message": failure_message,
            }
            if error_code in _GPU_INFRASTRUCTURE_TIMEOUT_CODES:
                diagnostics = self._gpu_infrastructure_timeout_diagnostics(exc)
                if diagnostics:
                    failure_context_updates["gpu_resource_diagnostics"] = diagnostics
            logger.error("Queued async task %s failed\n%s", info.task_id, traceback_text)
            if self._is_current_claim(info):
                persisted = self._update_task(
                    info.task_id,
                    status=TaskStatus.FAILED,
                    message=failure_message,
                    next_message="",
                    error=public_error,
                    context_updates=failure_context_updates,
                    expected_worker_id=info.worker_id,
                    expected_attempts=info.attempts,
                )
                if persisted:
                    # A diagnostic file is a task side effect too.  Write it
                    # only after the exact worker attempt won the terminal CAS,
                    # otherwise an expired worker can pollute its replacement's
                    # execution log during the check/write race.
                    self._append_failure_diagnostics(info, exc, public_error, error_code, traceback_text)
                    self._notify_task_terminal_failure(info.task_id)
                    self._print_task_event(info.task_id, "失败")
            else:
                logger.warning("Skip stale failure for task %s worker=%s attempts=%s", info.task_id, info.worker_id, info.attempts)
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=2)
            self._release_preclaimed_gpu_slot(info)

    @staticmethod
    def _release_preclaimed_gpu_slot(info: TaskInfo) -> None:
        """Drop only this worker attempt's claim-time GPU reservation.

        A normal ``gpu_task`` scope removes the adopted slot first, making
        this a no-op.  Keeping the cleanup here also covers validation or
        ownership failures that return before the handler enters that scope.
        """

        try:
            from app.services.gpu_resource_manager import (
                build_gpu_claim_token,
                release_preclaimed_gpu_slot,
            )

            release_preclaimed_gpu_slot(
                info.task_id,
                info.worker_id,
                info.attempts,
                build_gpu_claim_token(info.attempts, info.fair_claim_started_at),
            )
        except Exception:
            logger.warning(
                "failed to release preclaimed GPU slot task=%s worker=%s",
                info.task_id,
                info.worker_id,
                exc_info=True,
            )

    def _notify_workflow_terminal_task(self, task_id: str) -> None:
        """Best-effort bridge; workflow polling remains the loss fallback."""

        try:
            from app.services.workflow_task_hook import enqueue_workflow_terminal_advance

            enqueue_workflow_terminal_advance(self, self.get(task_id))
        except Exception:
            logger.exception("workflow terminal notification failed for task %s", task_id)

    def _notify_task_terminal_failure(self, task_id: str) -> None:
        """Run terminal project reconciliation after the exact failure CAS wins.

        Most handlers persist their own project failure state.  A GPU worker can
        nevertheless fail before entering the handler, and a context-manager
        cleanup error can replace the handler exception.  TTS therefore has a
        small, idempotent terminal reconciler keyed by the persisted task owner.
        """

        info = self.get(str(task_id or ""))
        if info is not None:
            raw_status = getattr(info, "status", "")
            status = str(getattr(raw_status, "value", raw_status) or "").strip().lower()
            task_type = str(getattr(info, "task_type", "") or "").strip()
            handler_name = str(getattr(info, "handler_name", "") or "").strip()
            if (
                status == TaskStatus.FAILED.value
                and (
                    task_type in _TTS_PROJECT_TASK_TYPES
                    or handler_name in _TTS_PROJECT_TASK_TYPES
                )
            ):
                try:
                    from routes.tts import reconcile_terminal_tts_project_failure

                    reconcile_terminal_tts_project_failure(info)
                except Exception:
                    logger.exception(
                        "TTS terminal project reconciliation failed for task %s",
                        task_id,
                    )
            if (
                status in {TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}
                and (
                    task_type in _METAHUMAN_PROJECT_TASK_TYPES
                    or handler_name in _METAHUMAN_PROJECT_TASK_TYPES
                )
            ):
                try:
                    from app.api.routers.video_generation import (
                        reconcile_terminal_metahuman_project_failure,
                    )

                    reconcile_terminal_metahuman_project_failure(info)
                except Exception:
                    logger.exception(
                        "Metahuman terminal project reconciliation failed for task %s",
                        task_id,
                    )
        self._notify_workflow_terminal_task(task_id)

    def _run(self, task_id: str, fn: Callable, args: tuple, kwargs: dict, pass_task_id: bool = False) -> None:
        info = self.get(task_id)
        active_user_id = info.user_id if info is not None else get_context_user_id()
        if not self._update_task(task_id, status=TaskStatus.RUNNING):
            return
        self._print_task_event(task_id, "开始")
        try:
            context = dict(info.context or {}) if info is not None else {}
            is_real_workflow_task = bool(
                info is not None
                and str(context.get("workflow_item_id") or "").strip()
                and str(info.task_type or "") != "workflow_advance"
            )
            if info is not None and not is_real_workflow_task:
                self._ensure_workflow_task_ownership(info)
            with user_context(active_user_id), self._capture_task_console_output(
                task_id,
                active_user_id,
            ), self._ordinary_project_write_scope(info), self._workflow_task_write_scope(
                info
            ), self._workflow_project_execution_scope(info) as workflow_execution_owned:
                if not workflow_execution_owned:
                    logger.warning("Skip stale local workflow execution for task %s", task_id)
                    if info is not None:
                        self._fail_invalid_workflow_execution_if_current(info)
                    return
                result = fn(task_id, *args, **kwargs) if pass_task_id else fn(*args, **kwargs)
            current = self.get(task_id)
            if current is not None and current.status in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                logger.warning("Skip completion for task %s because handler left status=%s", task_id, current.status.value)
                return
            persisted = self._update_task(
                task_id,
                status=TaskStatus.COMPLETED,
                message="任务已完成",
                next_message="",
                progress=1.0,
                progress_visible=True,
                result=result,
                error=None,
            )
            if persisted:
                self._print_task_event(task_id, "完成")
        except Exception as exc:
            traceback_text = traceback.format_exc()
            public_error = self._format_public_error(exc)
            error_code = self._infer_error_code(exc, public_error)
            info = self.get(task_id)
            task_type = info.task_type if info is not None else ""
            failure_message = self._format_failure_message(task_type, public_error)
            logger.error("Async task %s failed\n%s", task_id, traceback_text)
            persisted = self._update_task(
                task_id,
                status=TaskStatus.FAILED,
                message=failure_message,
                next_message="",
                error=public_error,
                context_updates={
                    "error_code": error_code,
                    "failure_message": failure_message,
                },
            )
            if persisted:
                if info is not None:
                    self._append_failure_diagnostics(info, exc, public_error, error_code, traceback_text)
                # Local executors can fail in ownership validation or while
                # entering a project-write scope, before the product handler's
                # own ``finally`` block ever runs. Reconcile only after this
                # exact terminal write wins, so a stale executor can never
                # mutate the project owned by a newer task generation.
                self._notify_task_terminal_failure(task_id)
                self._print_task_event(task_id, "失败")

    def _print_task_event(self, task_id: str, event: str, detail: str = "") -> None:
        info = self.get(task_id)
        if info is None:
            return
        label = self._task_type_label(info.task_type)
        self._record_task_event(info, event, detail)
        user_part = f" user={info.user_id}" if info.user_id else ""
        project_part = f" 项目={info.project_name}" if info.project_name else ""
        message_part = f" - {info.message}" if info.message else ""
        detail_part = f" - {detail}" if detail else ""
        print(f"[任务][{label}] {event}{user_part}{project_part}{message_part}{detail_part}", flush=True)

    def _record_task_event(
        self,
        info: TaskInfo,
        event: str,
        detail: str = "",
        *,
        level: str = "user",
        stage: str = "",
        fields: dict[str, Any] | None = None,
    ) -> None:
        created_at = self._now()
        payload_fields = dict(fields) if isinstance(fields, dict) else {}
        payload_fields.setdefault("task_started_at", info.started_at or info.created_at)
        payload_fields.setdefault("progress", float(info.progress or 0.0))
        payload_fields.setdefault("progress_visible", bool(info.progress_visible))
        event_message = info.message or ""
        if event == "入队":
            event_message = "已提交任务，正在排队等待"
        elif event == "开始":
            event_message = ""
        elif event == "失败":
            event_message = self._friendly_user_error(str(info.error or info.message or ""))
        payload = {
            "task_id": info.task_id,
            "user_id": normalize_user_id(info.user_id),
            "project_name": info.project_name or "",
            "step_key": info.step_key or "",
            "task_type": info.task_type or "",
            "queue_name": info.queue_name or "",
            "worker_id": info.worker_id or "",
            "event": str(event or ""),
            "message": event_message,
            "detail": str(detail or ""),
            "level": self._normalize_event_level(level),
            "stage": str(stage or event or ""),
            "fields": payload_fields,
            "created_at": created_at,
        }
        persisted = self._persist_task_event_payload(payload)
        if persisted is False:
            return
        self._append_user_task_event_log(payload)
        self._append_task_console_log(payload)

    @classmethod
    def _persist_task_event_payload(cls, payload: dict[str, Any]) -> bool:
        """Persist an event and its task-detail log without cleanup races.

        The task row existence check, event insert and task-specific file write
        intentionally share one SQLite write transaction.  History cleanup
        also takes ``BEGIN IMMEDIATE``: whichever operation acquires the lock
        first fully wins, so a late terminal event cannot resurrect a deleted
        event row or task-detail log.
        """

        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            return False
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                parent = conn.execute(
                    "SELECT 1 FROM async_tasks WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if parent is None:
                    return False
                conn.execute(
                    """
                    INSERT INTO async_task_events (
                        task_id, user_id, project_name, step_key, task_type,
                        queue_name, worker_id, event, message, detail,
                        level, stage, fields_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        normalize_user_id(payload.get("user_id")),
                        str(payload.get("project_name") or ""),
                        str(payload.get("step_key") or ""),
                        str(payload.get("task_type") or ""),
                        str(payload.get("queue_name") or ""),
                        str(payload.get("worker_id") or ""),
                        str(payload.get("event") or ""),
                        str(payload.get("message") or ""),
                        str(payload.get("detail") or ""),
                        cls._normalize_event_level(str(payload.get("level") or "user")),
                        str(payload.get("stage") or ""),
                        cls._json_dumps(payload.get("fields") or {}),
                        str(payload.get("created_at") or cls._now()),
                    ),
                )
                line = cls._format_console_event_line(payload)
                task_log_path = cls._task_console_log_path(task_id)
                task_log_path.parent.mkdir(parents=True, exist_ok=True)
                with task_log_path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            return True
        except Exception:
            logger.warning("failed to record task event: %s", payload.get("task_id"), exc_info=True)
            return False

    @classmethod
    def _append_user_task_event_log(cls, payload: dict[str, Any]) -> None:
        try:
            user_id = normalize_user_id(payload.get("user_id"))
            log_path = cls._user_task_event_jsonl_path(user_id)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        except Exception:
            logger.warning("failed to append user task event log", exc_info=True)

    @classmethod
    def _append_task_console_log(cls, payload: dict[str, Any]) -> None:
        """Append user-wide operational logs after task event publication.

        The task-specific log is written by ``_persist_task_event_payload``
        under the cleanup-serialization transaction.  User-wide files are
        operational aggregate logs and deliberately survive task-history
        cleanup.
        """

        line = cls._format_console_event_line(payload)
        try:
            user_id = normalize_user_id(payload.get("user_id"))
            user_log_path = cls._user_console_log_path(user_id)
            user_log_path.parent.mkdir(parents=True, exist_ok=True)
            if cls._normalize_event_level(str(payload.get("level") or "user")) == "user":
                with user_log_path.open("a", encoding="utf-8") as handle:
                    handle.write(cls._format_user_milestone_line(payload) + "\n")
            raw_user_log_path = cls._user_raw_console_log_path(user_id)
            raw_user_log_path.parent.mkdir(parents=True, exist_ok=True)
            with raw_user_log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except Exception:
            logger.warning("failed to append task console log", exc_info=True)

    @classmethod
    def _append_task_raw_console_text(cls, task_id: str, text: str, user_id: str = "") -> None:
        if not task_id or not text:
            return
        try:
            with get_connection() as conn:
                # Serialize task-log publication with history cleanup.  A
                # timed-out handler may continue writing stdout after its task
                # has become terminal; once cleanup deletes that task row, its
                # late output must not recreate the task-specific log file.
                conn.execute("BEGIN IMMEDIATE")
                parent = conn.execute(
                    "SELECT 1 FROM async_tasks WHERE task_id = ?",
                    (str(task_id),),
                ).fetchone()
                if parent is not None:
                    task_log_path = cls._task_console_log_path(str(task_id))
                    task_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with task_log_path.open("a", encoding="utf-8", errors="replace") as handle:
                        handle.write(text)
            if user_id:
                raw_user_log_path = cls._user_raw_console_log_path(user_id)
                raw_user_log_path.parent.mkdir(parents=True, exist_ok=True)
                with raw_user_log_path.open("a", encoding="utf-8", errors="replace") as handle:
                    handle.write(text)
        except Exception:
            # Avoid logging here: stdout/stderr may be proxied and could recurse.
            return

    @classmethod
    def log_current_task(
        cls,
        stage: str,
        message: str,
        *,
        level: str = "user",
        fields: dict[str, Any] | None = None,
        progress: float | None = None,
        progress_visible: bool | None = None,
        task_id: str | None = None,
    ) -> None:
        resolved_task_id = str(task_id or _task_console_task_id.get("") or "").strip()
        if not resolved_task_id:
            return
        claim_worker_id = str(_task_console_worker_id.get("") or "")
        claim_attempts = int(_task_console_attempts.get(0) or 0)
        now = cls._now()
        payload: dict[str, Any] | None = None
        with get_connection() as conn:
            # Serialize the read/merge/write section.  Without taking the write
            # lock before SELECT, two logger threads can both read an old
            # context and the later UPDATE can drop progress_visible or emit a
            # stale progress event even though the numeric column uses MAX().
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (resolved_task_id,)).fetchone()
            if row is None:
                return
            if str(row["status"] or "") != TaskStatus.RUNNING.value:
                return
            queued_task = bool(str(row["handler_name"] or "").strip())
            if queued_task and (
                not claim_worker_id
                or claim_attempts <= 0
                or str(row["worker_id"] or "") != claim_worker_id
                or int(row["attempts"] or 0) != claim_attempts
            ):
                return
            context = cls._json_loads(str(row["context_json"] or "{}"), {})
            if not isinstance(context, dict):
                context = {}
            payload_fields = dict(fields) if isinstance(fields, dict) else {}
            payload_fields.setdefault("task_started_at", str(row["started_at"] or row["created_at"] or now))
            if progress_visible is not None:
                context["progress_visible"] = bool(progress_visible)
            context["last_user_stage"] = str(stage or "")
            context["last_user_message"] = str(message or "")
            current_progress = float(row["progress"] or 0)
            next_progress = None
            if progress is not None:
                next_progress = max(current_progress, max(0.0, min(1.0, float(progress))))
                payload_fields.setdefault("progress", next_progress)
            if progress_visible is not None:
                payload_fields.setdefault("progress_visible", bool(progress_visible))
            cursor = conn.execute(
                """
                UPDATE async_tasks
                SET message = CASE WHEN ? != '' THEN ? ELSE message END,
                    progress = CASE
                        WHEN ? IS NULL THEN progress
                        ELSE MAX(progress, ?)
                    END,
                    context_json = ?,
                    updated_at = ?
                WHERE task_id = ?
                  AND status = 'running'
                  AND (
                    handler_name = ''
                    OR (
                        ? != ''
                        AND ? > 0
                        AND worker_id = ?
                        AND attempts = ?
                    )
                  )
                """,
                (
                    str(message or ""),
                    str(message or ""),
                    next_progress,
                    next_progress,
                    cls._json_dumps(context),
                    now,
                    resolved_task_id,
                    claim_worker_id,
                    claim_attempts,
                    claim_worker_id,
                    claim_attempts,
                ),
            )
            if int(cursor.rowcount or 0) != 1:
                return
            payload = {
                "task_id": resolved_task_id,
                "user_id": normalize_user_id(row["user_id"]),
                "project_name": str(row["project_name"] or ""),
                "step_key": str(row["step_key"] or ""),
                "task_type": str(row["task_type"] or ""),
                "queue_name": str(row["queue_name"] or ""),
                "worker_id": str(row["worker_id"] or ""),
                "event": str(stage or ""),
                "message": str(message or ""),
                "detail": "",
                "level": cls._normalize_event_level(level),
                "stage": str(stage or ""),
                "fields": payload_fields,
                "created_at": now,
            }
        if payload is None:
            return
        persisted = cls._persist_task_event_payload(payload)
        if persisted is False:
            return
        cls._append_user_task_event_log(payload)
        cls._append_task_console_log(payload)

    @staticmethod
    def _normalize_event_level(level: str) -> str:
        value = str(level or "user").strip().lower()
        return value if value in {"user", "tech"} else "user"

    @classmethod
    def _parse_datetime(cls, value: Any) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=_BEIJING_TZ)
        return parsed.astimezone(_BEIJING_TZ)

    @classmethod
    def _format_user_log_time(cls, value: Any) -> str:
        parsed = cls._parse_datetime(value)
        if parsed is None:
            return str(value or cls._now())
        return parsed.strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def _format_elapsed_since(cls, started_at: Any, ended_at: Any) -> str:
        start = cls._parse_datetime(started_at)
        end = cls._parse_datetime(ended_at)
        if start is None or end is None:
            return ""
        elapsed = max(0.0, (end - start).total_seconds())
        if elapsed < 60:
            return f" +{elapsed:.1f}s"
        minutes = int(elapsed // 60)
        seconds = int(round(elapsed % 60))
        return f" +{minutes}m{seconds:02d}s"

    @classmethod
    def _format_user_milestone_line(cls, payload: dict[str, Any]) -> str:
        created_at = str(payload.get("created_at") or cls._now())
        timestamp = cls._format_user_log_time(created_at)
        label = cls._task_type_label(str(payload.get("task_type") or ""))
        event = str(payload.get("event") or payload.get("stage") or "").strip()
        message = str(payload.get("message") or "").strip()
        detail = str(payload.get("detail") or "").strip()
        project_name = str(payload.get("project_name") or "").strip()
        fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
        elapsed = cls._format_elapsed_since(fields.get("task_started_at"), created_at)
        project_part = f" 项目={project_name}" if project_name else ""
        main = message or detail or "处理中"
        event_part = f" {event}" if event else ""
        return f"[{timestamp}{elapsed}] [任务][{label}]{event_part}{project_part} - {main}"

    @classmethod
    def _empty_user_progress_message(cls) -> str:
        return "\n".join(
            [
                "还没有正在处理的任务",
                "",
                "当你生成配音、字幕、数字人口播、背景音乐或封面时，这里会显示处理进度。",
            ]
        )

    def _format_user_progress_console_log(self, user_id: str, *, tail_bytes: int | None = _USER_CONSOLE_LOG_TAIL_BYTES) -> str:
        events = self._read_user_task_event_payloads(user_id, tail_bytes=tail_bytes)
        if not events:
            return ""
        task_ids = [str(event.get("task_id") or "").strip() for event in events if str(event.get("task_id") or "").strip()]
        task_info_by_id = self._load_task_info_map(task_ids)
        return self._format_user_progress_log(events, task_info_by_id=task_info_by_id)

    @classmethod
    def _read_user_task_event_payloads(
        cls,
        user_id: str,
        *,
        tail_bytes: int | None = _USER_CONSOLE_LOG_TAIL_BYTES,
    ) -> list[dict[str, Any]]:
        path = cls._user_task_event_jsonl_path(user_id)
        if not path.exists():
            return []
        try:
            raw = cls._read_task_console_text(path, tail_bytes=tail_bytes)
        except OSError:
            return []
        output: list[dict[str, Any]] = []
        for line in raw.splitlines():
            text = line.strip()
            if not text or text.startswith("[日志仅显示最近内容]"):
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            if cls._normalize_event_level(str(item.get("level") or "user")) != "user":
                continue
            output.append(item)
        return output

    def _load_task_info_map(self, task_ids: list[str]) -> dict[str, TaskInfo]:
        normalized = [str(task_id or "").strip() for task_id in task_ids if str(task_id or "").strip()]
        unique_ids = list(dict.fromkeys(normalized))
        if not unique_ids:
            return {}
        placeholders = ",".join("?" for _ in unique_ids)
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM async_tasks WHERE task_id IN ({placeholders})",
                tuple(unique_ids),
            ).fetchall()
        return {str(row["task_id"]): self._row_to_task(row) for row in rows}

    @classmethod
    def _format_user_progress_log(
        cls,
        events: list[dict[str, Any]],
        *,
        task_info_by_id: dict[str, TaskInfo] | None = None,
        task_limit: int = _USER_PROGRESS_TASK_LIMIT,
    ) -> str:
        grouped: dict[str, list[dict[str, Any]]] = {}
        task_order: list[str] = []
        for event in events:
            task_id = str(event.get("task_id") or "").strip()
            if not task_id:
                continue
            if task_id not in grouped:
                grouped[task_id] = []
                task_order.append(task_id)
            grouped[task_id].append(event)
        if not grouped:
            return ""

        task_info_by_id = task_info_by_id or {}
        task_order.sort(
            key=lambda task_id: cls._parse_datetime(str(grouped[task_id][-1].get("created_at") or "")) or datetime.min.replace(tzinfo=_BEIJING_TZ),
            reverse=True,
        )
        # Keep only the newest tasks, then render them oldest-to-newest so the
        # frontend's follow-bottom behavior lands on the latest task.
        selected_ids = list(reversed(task_order[: max(1, int(task_limit or _USER_PROGRESS_TASK_LIMIT))]))

        statuses = [cls._resolve_user_progress_status(task_info_by_id.get(task_id), grouped[task_id]) for task_id in selected_ids]
        active_count = sum(1 for status in statuses if status in {"pending", "running"})
        failed_count = sum(1 for status in statuses if status == "failed")
        completed_count = sum(1 for status in statuses if status == "completed")
        if active_count:
            headline = f"正在处理 {active_count} 个任务"
        elif failed_count:
            headline = f"最近有 {failed_count} 个任务处理失败"
        elif completed_count:
            headline = "最近任务已完成"
        else:
            headline = "最近任务进度"

        lines = [
            headline,
            f"按任务分组显示最近 {len(selected_ids)} 个任务，方便你看清楚每个任务在做什么。",
        ]
        if len(task_order) > len(selected_ids):
            lines.append(f"还有 {len(task_order) - len(selected_ids)} 个更早的任务已折叠。")

        for task_id in selected_ids:
            lines.extend(["", "━━━━━━━━━━━━━━━━━━━━"])
            lines.extend(cls._format_user_progress_block(task_id, grouped[task_id], task_info_by_id.get(task_id)))
        return "\n".join(lines).strip()

    @classmethod
    def _format_user_progress_block(cls, task_id: str, events: list[dict[str, Any]], info: TaskInfo | None) -> list[str]:
        latest_event = events[-1] if events else {}
        task_type = str(getattr(info, "task_type", "") or latest_event.get("task_type") or "")
        task_label = cls._task_type_label(task_type)
        group_label = cls._task_group_label(task_type, task_label)
        status = cls._resolve_user_progress_status(info, events)
        status_label = cls._user_progress_status_label(status)
        project_name = str(getattr(info, "project_name", "") or latest_event.get("project_name") or "").strip()
        started_at = (
            str(getattr(info, "created_at", "") or "")
            or cls._first_event_started_at(events)
            or str((events[0] if events else {}).get("created_at") or "")
        )
        current_message = cls._current_user_progress_message(status, latest_event, info, task_label)
        progress_text = cls._user_progress_text(status, info)

        lines = [
            status_label,
            f"功能：{group_label}",
            f"任务：{task_label}",
        ]
        if project_name:
            lines.append(f"项目：{project_name}")
        if started_at:
            lines.append(f"开始时间：{cls._format_user_log_time(started_at).replace('-', '/')[:16]}")
        if progress_text:
            lines.append(f"进度：{progress_text}")
        if status == "failed":
            error_text = str(getattr(info, "error", "") or latest_event.get("detail") or latest_event.get("message") or "").strip()
            error_code = cls._infer_error_code(Exception(error_text), error_text) if error_text else "TASK_FAILED"
            lines.append(f"失败原因：{cls._friendly_user_error(error_text)}")
            lines.append(f"建议处理：{cls._friendly_user_error_advice(error_code, error_text)}")
        elif status == "completed":
            lines.append(f"结果：{group_label}已完成，可以继续下一步。")
        elif current_message:
            lines.append(f"当前状态：{current_message}")

        timeline = cls._format_user_progress_timeline(events, task_label)
        if timeline:
            lines.extend(["", *timeline])
        return lines

    @classmethod
    def _format_user_progress_timeline(cls, events: list[dict[str, Any]], task_label: str) -> list[str]:
        rows: list[str] = []
        previous = ""
        for event in events:
            text = cls._friendly_user_event_text(event, task_label)
            if not text or text == previous:
                continue
            previous = text
            time_text = cls._format_user_log_time(event.get("created_at")).split(" ")[-1][:8]
            rows.append(f"{time_text} {text}")
        if len(rows) > _USER_PROGRESS_EVENT_LIMIT:
            omitted = len(rows) - _USER_PROGRESS_EVENT_LIMIT
            return [f"... 已省略较早 {omitted} 条进度", *rows[-_USER_PROGRESS_EVENT_LIMIT:]]
        return rows

    @classmethod
    def _friendly_user_event_text(cls, event: dict[str, Any], task_label: str) -> str:
        event_name = str(event.get("event") or event.get("stage") or "").strip()
        message = cls._clean_user_progress_message(str(event.get("message") or event.get("detail") or "").strip())
        if event_name == "入队":
            return "已提交任务，正在排队等待"
        if event_name == "开始":
            return "系统已开始处理"
        if event_name == "完成":
            return message if "完成" in message else f"{task_label}已完成"
        if event_name == "失败":
            return f"处理失败：{cls._friendly_user_error(message)}"
        if message:
            return message
        if event_name:
            return f"{event_name}中"
        return ""

    @classmethod
    def _current_user_progress_message(cls, status: str, latest_event: dict[str, Any], info: TaskInfo | None, task_label: str) -> str:
        if status == "pending":
            return "任务已提交，正在排队等待。"
        if status == "running":
            message = cls._clean_user_progress_message(
                str(getattr(info, "message", "") or latest_event.get("message") or "").strip()
            )
            progress = float(getattr(info, "progress", 0.0) or 0.0) if info is not None else 0.0
            progress_visible = bool(getattr(info, "progress_visible", False)) if info is not None else False
            if progress_visible and progress > 0 and "%" not in message:
                message = f"{message or '任务正在处理中'}（{int(round(progress * 100))}%）"
            return message or "任务正在处理中，请稍等。"
        return ""

    @staticmethod
    def _clean_user_progress_message(message: str) -> str:
        text = str(message or "").strip()
        if not text:
            return ""
        replacements = {
            "等待后端开始处理": "等待系统开始处理",
            "后端": "系统",
        }
        for source, target in replacements.items():
            text = text.replace(source, target)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:220] + "..." if len(text) > 220 else text

    @classmethod
    def _friendly_user_error(cls, error_text: str) -> str:
        text = cls._strip_technical_diagnostics(str(error_text or "")).strip()
        text = cls._redact_public_technical_log(text)
        text = filter_release_log_text(text).strip() or text
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if not first_line:
            return "处理过程中出现异常。"
        first_line = re.sub(r"\s+", " ", first_line)
        if not re.search(r"[\u3400-\u9fff]", first_line) or cls._has_user_facing_technical_detail(first_line):
            error_code = cls._infer_error_code(Exception(first_line), first_line)
            return f"处理过程中出现异常，请稍后重试（错误码：{error_code}）"
        return first_line[:180] + "..." if len(first_line) > 180 else first_line

    @staticmethod
    def _has_user_facing_technical_detail(text: str) -> bool:
        value = str(text or "")
        lowered = value.lower()
        return bool(
            re.search(r"https?://|www\.", value, re.IGNORECASE)
            or re.search(r"[a-z]:[\\/]", value, re.IGNORECASE)
            or re.search(r"(?:^|\s)\\\\[^\s]+", value)
            or re.search(r"/(?:api|app|data|home|mnt|opt|root|tmp|usr|users|var|workspace)/", value, re.IGNORECASE)
            or re.search(
                r"\.(?:bin|ckpt|dll|json|mp3|mp4|onnx|pt|pth|py|safetensors|so|wav|ya?ml)(?:\b|$)",
                value,
                re.IGNORECASE,
            )
            or any(
                marker in lowered
                for marker in (
                    "batch_size",
                    "bigvgan",
                    "checkpoint",
                    "cosyvoice",
                    "cuda",
                    "diffusion",
                    "engine=",
                    "exception",
                    "gpt",
                    "indextts",
                    "latent",
                    "model=",
                    "nvidia.com",
                    "omnivoice",
                    "onnx",
                    "output=",
                    "provider",
                    "stack trace",
                    "traceback",
                )
            )
        )

    @staticmethod
    def _friendly_user_error_advice(error_code: str, error_text: str = "") -> str:
        code = str(error_code or "").strip().upper()
        text = str(error_text or "").lower()
        if code == "VOICE_NOT_FOUND" or ("音色" in error_text and ("不存在" in error_text or "删除" in error_text)):
            return "请重新选择音色后再试一次。"
        if code == "GPU_OOM":
            return "当前任务占用较高，请稍后重试，或减少素材时长后再生成。"
        if code == "GPU_MEMORY_ADMISSION_TIMEOUT":
            return "请等待一两分钟后重新生成；如果连续出现，请联系管理员清理占用显存的异常任务。"
        if code == "GPU_SLOT_WAIT_TIMEOUT":
            return "请先确认任务中心里的其他 GPU 任务已结束，再重新生成；如果没有其他任务，请联系管理员检查 GPU Worker。"
        if code == "FFMPEG_INPUT_MISSING" or "no such file" in text:
            return "请重新上传素材，确认文件没有被删除后再试一次。"
        if code == "TASK_TIMEOUT" or "timeout" in text:
            return "处理时间过长，请稍后重试；如果多次失败，请联系管理员查看后台日志。"
        if code == "MODEL_IMPORT_ERROR":
            return "模型服务异常，需要管理员处理。"
        return "可以稍后重试；如果多次失败，请把这段任务进度发给管理员。"

    @classmethod
    def _resolve_user_progress_status(cls, info: TaskInfo | None, events: list[dict[str, Any]]) -> str:
        if info is not None:
            status = getattr(info, "status", "")
            value = str(getattr(status, "value", status) or "").strip().lower()
            if value:
                return value
        latest = events[-1] if events else {}
        event_name = str(latest.get("event") or latest.get("stage") or "").strip()
        if event_name == "失败":
            return "failed"
        if event_name == "完成":
            return "completed"
        if event_name == "入队":
            return "pending"
        return "running"

    @staticmethod
    def _user_progress_status_label(status: str) -> str:
        return {
            "pending": "等待处理",
            "running": "正在处理",
            "completed": "已完成",
            "failed": "处理失败",
            "cancelled": "已取消",
        }.get(str(status or "").strip().lower(), "正在处理")

    @staticmethod
    def _user_progress_text(status: str, info: TaskInfo | None) -> str:
        if status == "completed":
            return "100%"
        if status == "failed":
            return "已停止"
        if status == "cancelled":
            return "已取消"
        progress = float(getattr(info, "progress", 0.0) or 0.0) if info is not None else 0.0
        progress_visible = bool(getattr(info, "progress_visible", False)) if info is not None else False
        if progress_visible and progress > 0:
            return f"{int(round(progress * 100))}%"
        if status == "pending":
            return "等待开始"
        return "处理中"

    @staticmethod
    def _task_group_label(task_type: str, task_label: str) -> str:
        value = str(task_type or "").lower()
        if value.startswith("tts") or "voice" in value or "emotion_reference" in value:
            return "配音生成"
        if "subtitle" in value:
            return "字幕生成"
        if "metahuman" in value or "digital_human" in value or "lip_sync" in value:
            return "数字人口播"
        if "bgm" in value:
            return "背景音乐"
        if "cover" in value:
            return "封面生成"
        if value in {"rewrite", "title", "translate", "extract", "extract_audio", "extract_video", "extract_link"}:
            return "文案处理"
        if "material" in value or "style_template" in value or "benchmark" in value:
            return "素材分析"
        if value.startswith("stress_"):
            return "系统测试"
        return task_label or "任务处理"

    @classmethod
    def _first_event_started_at(cls, events: list[dict[str, Any]]) -> str:
        for event in events:
            fields = event.get("fields") if isinstance(event.get("fields"), dict) else {}
            started_at = str(fields.get("task_started_at") or "").strip()
            if started_at:
                return started_at
        return ""

    @classmethod
    def _format_console_log_header(cls, info: TaskInfo | None, task_id: str) -> str:
        task_type = getattr(info, "task_type", "") if info is not None else ""
        user_id = normalize_user_id(getattr(info, "user_id", DEFAULT_USER_ID) if info is not None else DEFAULT_USER_ID)
        project_name = str(getattr(info, "project_name", "") or "") if info is not None else ""
        queue_name = str(getattr(info, "queue_name", "") or "default") if info is not None else "default"
        worker_id = str(getattr(info, "worker_id", "") or "") if info is not None else ""
        context = getattr(info, "context", None) if info is not None else None
        if not worker_id and isinstance(context, dict):
            worker_id = str(context.get("last_worker_id") or "")
        status = getattr(info, "status", "") if info is not None else ""
        status_value = str(getattr(status, "value", status) or "-")
        created_at = str(getattr(info, "created_at", "") or "") if info is not None else ""
        updated_at = str(getattr(info, "updated_at", "") or "") if info is not None else ""
        return "\n".join(
            [
                "KB-AI 技术日志",
                f"task_id={task_id}",
                f"task_type={task_type or '-'} ({cls._task_type_label(task_type)})",
                f"status={status_value} queue={queue_name}",
                f"worker={worker_id or '-'}",
                f"user={user_id}",
                f"project={project_name or 'standalone'}",
                f"created_at={created_at or '-'} updated_at={updated_at or created_at or '-'}",
                "",
            ]
        )

    @classmethod
    def _format_friendly_console_log(cls, info: TaskInfo | None, body: str) -> str:
        body = cls._strip_technical_diagnostics(body)
        cleaned = filter_release_log_text(body).strip()
        if not cleaned:
            return "正在等待后端输出..."
        return cls._dedupe_friendly_console_lines(cleaned)

    @classmethod
    def _dedupe_friendly_console_lines(cls, body: str) -> str:
        output: list[str] = []
        for raw_line in str(body or "").splitlines():
            line = raw_line.rstrip()
            if not line:
                continue
            if output and output[-1] == line:
                continue
            if cls._is_completion_milestone(line) and output and cls._is_completion_milestone(output[-1]):
                output[-1] = line
                continue
            output.append(line)
        return "\n".join(output).strip()

    @staticmethod
    def _is_completion_milestone(line: str) -> bool:
        text = str(line or "")
        return "[任务]" in text and "完成" in text

    @staticmethod
    def _strip_technical_diagnostics(body: str) -> str:
        return re.sub(
            r"\n?--- TECH_DIAGNOSTICS_START ---.*?--- TECH_DIAGNOSTICS_END ---\n?",
            "\n",
            str(body or ""),
            flags=re.DOTALL,
        )

    @staticmethod
    def _extract_latest_technical_diagnostics(body: str) -> str:
        matches = re.findall(
            r"--- TECH_DIAGNOSTICS_START ---.*?--- TECH_DIAGNOSTICS_END ---",
            str(body or ""),
            flags=re.DOTALL,
        )
        return matches[-1].strip() if matches else ""

    @classmethod
    def _redact_public_technical_log(cls, body: str, user_labels: dict[str, str] | None = None) -> str:
        text = str(body or "")
        if not text:
            return ""
        normalized_user_labels = {
            normalize_user_id(user_id): cls._public_username_label(username)
            for user_id, username in dict(user_labels or {}).items()
            if cls._public_username_label(username)
        }

        text = _PUBLIC_AUTH_RE.sub(lambda match: f"{match.group(1)}{match.group(2) or ''}[redacted]", text)
        text = _PUBLIC_BEARER_RE.sub(r"\1[redacted]", text)
        text = _PUBLIC_SECRET_RE.sub(lambda match: f"{match.group('key')}{match.group('sep')}[redacted]", text)
        text = _PUBLIC_PROJECT_PATH_RE.sub(cls._redact_public_project_path, text)
        text = _PUBLIC_MODEL_PATH_RE.sub(cls._redact_public_model_path, text)
        text = _PUBLIC_WINDOWS_PATH_RE.sub("[本地文件]", text)
        text = _PUBLIC_SERVER_PATH_RE.sub("[服务器文件]", text)
        text = _PUBLIC_WORKER_RE.sub(cls._redact_public_worker, text)
        text = _PUBLIC_GPU_DEVICE_RE.sub(r"\1[GPU设备]", text)
        text = _PUBLIC_USER_ID_RE.sub(lambda match: cls._redact_public_user_id(match, normalized_user_labels), text)
        return text

    @classmethod
    def _load_public_user_labels(cls, user_ids: list[str]) -> dict[str, str]:
        normalized_ids = sorted({normalize_user_id(user_id) for user_id in user_ids if str(user_id or "").strip()})
        if not normalized_ids:
            return {}
        try:
            placeholders = ",".join("?" for _ in normalized_ids)
            with get_connection() as conn:
                rows = conn.execute(
                    f"SELECT id, username FROM auth_users WHERE id IN ({placeholders})",
                    tuple(normalized_ids),
                ).fetchall()
            return {normalize_user_id(row["id"]): cls._public_username_label(str(row["username"] or "")) for row in rows}
        except Exception:
            logger.warning("failed to load public user labels for task logs", exc_info=True)
            return {}

    @classmethod
    def _redact_public_project_path(cls, match: re.Match) -> str:
        project = cls._public_project_label(str(match.group("project") or ""))
        rest = str(match.group("rest") or "")
        if rest:
            return f"[项目文件]/{project}{rest}"
        return f"[项目文件]/{project}"

    @staticmethod
    def _public_project_label(project_segment: str) -> str:
        label = re.sub(r"-[0-9a-fA-F]{8}$", "", str(project_segment or "").strip())
        return label or "[项目]"

    @staticmethod
    def _redact_public_model_path(match: re.Match) -> str:
        model_path = str(match.group("model") or "").strip("/")
        if not model_path:
            return "[模型目录]"
        parts = [part for part in model_path.split("/") if part]
        if len(parts) <= 1:
            return f"[模型目录]/{parts[0]}" if parts else "[模型目录]"
        return f"[模型目录]/{parts[0]}/[模型快照]"

    @classmethod
    def _redact_public_user_id(cls, match: re.Match, user_labels: dict[str, str] | None = None) -> str:
        raw = str(match.group(0) or "")
        core = raw.removeprefix("user_").split("-", 1)[0]
        short_id = cls._short_public_identifier(core)
        username = str((user_labels or {}).get(f"user_{core}") or "").strip()
        if username:
            return f"{username} [{short_id}]"
        return f"[用户:{short_id}]"

    @staticmethod
    def _redact_public_worker(match: re.Match) -> str:
        raw_worker = str(match.group("worker") or "").strip()
        worker_node = raw_worker.split(":", 1)[0]
        worker_node = re.sub(r"[^A-Za-z0-9_.-]+", "_", worker_node).strip("._-")
        if not worker_node:
            worker_node = "worker"
        return f"worker=[{worker_node[:32]}]"

    @staticmethod
    def _short_public_identifier(value: str) -> str:
        text = re.sub(r"[^A-Za-z0-9]+", "", str(value or ""))
        if len(text) <= 10:
            return text or "unknown"
        return f"{text[:6]}...{text[-4:]}"

    @staticmethod
    def _public_username_label(username: str) -> str:
        text = re.sub(r"[\r\n\t]+", " ", str(username or "")).strip()
        text = re.sub(r"\s{2,}", " ", text)
        text = text.replace("[", "(").replace("]", ")")
        if len(text) > 40:
            return text[:37] + "..."
        return text

    @classmethod
    def _append_final_status_line(cls, info: TaskInfo | None, body: str) -> str:
        if info is None:
            return body
        status = getattr(info, "status", "")
        status_value = str(getattr(status, "value", status) or "").strip().lower()
        error = str(getattr(info, "error", "") or "").strip()
        body_text = cls._drop_stale_success_event_lines(str(body or "")) if status_value in {
            TaskStatus.FAILED.value,
            TaskStatus.CANCELLED.value,
        } else str(body or "")
        if not error or error in str(body or ""):
            return body_text
        if status_value == TaskStatus.FAILED.value:
            updated_at = getattr(info, 'updated_at', '') or cls._now()
            final_line = (
                f"[{cls._format_user_log_time(updated_at)}] "
                f"[任务][{cls._task_type_label(getattr(info, 'task_type', ''))}] "
                f"最终状态：失败 - {error}"
            )
        elif status_value == TaskStatus.CANCELLED.value:
            updated_at = getattr(info, 'updated_at', '') or cls._now()
            final_line = (
                f"[{cls._format_user_log_time(updated_at)}] "
                f"[任务][{cls._task_type_label(getattr(info, 'task_type', ''))}] "
                f"最终状态：已取消 - {error}"
            )
        else:
            return body_text
        return (body_text.rstrip() + "\n" + final_line).strip()

    @classmethod
    def _append_user_final_status_lines(cls, user_id: str, body: str) -> str:
        resolved_user_id = normalize_user_id(user_id)
        body_text = str(body or "").rstrip()
        try:
            with get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT task_id, task_type, status, project_name, updated_at, error
                    FROM async_tasks
                    WHERE user_id = ?
                      AND status IN ('failed', 'cancelled')
                      AND COALESCE(error, '') != ''
                    ORDER BY datetime(updated_at) DESC
                    LIMIT 50
                    """,
                    (resolved_user_id,),
                ).fetchall()
        except Exception:
            logger.warning("failed to load user final task statuses", exc_info=True)
            return body_text

        suffixes: list[str] = []
        seen: set[tuple[str, str, str, str]] = set()
        for row in reversed(rows):
            error = str(row["error"] or "").strip()
            if not error or error in body_text:
                continue
            task_id = str(row["task_id"] or "").strip()
            status = str(row["status"] or "").strip().lower()
            status_label = "失败" if status == TaskStatus.FAILED.value else "已取消"
            task_type = str(row["task_type"] or "").strip()
            project_name = str(row["project_name"] or "").strip()
            if project_name and project_name not in body_text and task_id not in body_text:
                continue
            if not project_name and task_id not in body_text:
                continue
            dedupe_key = (task_type, status_label, project_name, error)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            project_part = f" 项目={project_name}" if project_name else ""
            suffixes.append(
                f"[{cls._format_user_log_time(row['updated_at'] or cls._now())}] "
                f"[任务][{cls._task_type_label(task_type)}] "
                f"最终状态：{status_label}{project_part} - {error}"
            )
        if not suffixes:
            return body_text
        return (body_text + "\n" + "\n".join(suffixes)).strip()

    @staticmethod
    def _drop_stale_success_event_lines(body: str) -> str:
        kept: list[str] = []
        for line in str(body or "").splitlines():
            stripped = line.strip()
            if "[任务]" in stripped and "] 完成" in stripped and "任务已完成" in stripped:
                continue
            kept.append(line)
        return "\n".join(kept).strip()

    @staticmethod
    def _read_task_console_text(task_log_path, tail_bytes: int | None = None) -> str:
        resolved_tail = int(tail_bytes or 0)
        if resolved_tail <= 0:
            return task_log_path.read_text(encoding="utf-8", errors="replace")
        try:
            size = task_log_path.stat().st_size
            with task_log_path.open("rb") as handle:
                if size > resolved_tail:
                    handle.seek(max(0, size - resolved_tail))
                    chunk = handle.read()
                    first_newline = chunk.find(b"\n")
                    if first_newline >= 0:
                        chunk = chunk[first_newline + 1 :]
                    text = chunk.decode("utf-8", errors="replace")
                    return "[日志仅显示最近内容]\n" + text
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return task_log_path.read_text(encoding="utf-8", errors="replace")

    @classmethod
    def _format_console_event_line(cls, payload: dict[str, Any]) -> str:
        created_at = str(payload.get("created_at") or cls._now())
        label = cls._task_type_label(str(payload.get("task_type") or ""))
        event = str(payload.get("event") or "event")
        user_part = f" user={normalize_user_id(payload.get('user_id'))}" if payload.get("user_id") else ""
        project_name = str(payload.get("project_name") or "")
        project_part = f" 项目={project_name}" if project_name else ""
        worker_id = str(payload.get("worker_id") or "")
        worker_part = f" worker={worker_id}" if worker_id else ""
        message = str(payload.get("message") or "")
        message_part = f" - {message}" if message else ""
        detail = str(payload.get("detail") or "").strip()
        detail_part = ""
        if detail:
            detail_part = "\n" + "\n".join(f"    {line}" for line in detail.splitlines())
        return f"[{created_at}] [任务][{label}] {event}{user_part}{project_part}{worker_part}{message_part}{detail_part}"

    @classmethod
    def _task_console_log_path(cls, task_id: str):
        return get_data_dir() / "logs" / "task_events" / "tasks" / f"{cls._safe_log_task_segment(task_id)}.log"

    @classmethod
    def _user_console_log_path(cls, user_id: str):
        return get_data_dir() / "logs" / "task_events" / "users" / f"{cls._safe_log_user_segment(user_id)}.log"

    @classmethod
    def _user_task_event_jsonl_path(cls, user_id: str):
        return get_data_dir() / "logs" / "task_events" / "users" / f"{cls._safe_log_user_segment(user_id)}.jsonl"

    @classmethod
    def _user_raw_console_log_path(cls, user_id: str):
        return get_data_dir() / "logs" / "task_events" / "users" / f"{cls._safe_log_user_segment(user_id)}.raw.log"

    @staticmethod
    def _safe_log_user_segment(user_id: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", normalize_user_id(user_id)).strip("._-")
        return safe[:80] or DEFAULT_USER_ID

    @staticmethod
    def _safe_log_task_segment(task_id: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(task_id or "")).strip("._-")
        return safe[:80] or "unknown_task"

    @staticmethod
    def _task_type_label(task_type: str) -> str:
        labels = {
            "rewrite": "文案生成",
            "title": "标题生成",
            "translate": "翻译",
            "extract_audio": "音频文案提取",
            "extract_video": "视频文案提取",
            "extract_link": "链接文案提取",
            "tts": "配音生成",
            "tts_v2_library_clone": "TTS 方案一配音",
            "tts_v3_library_clone": "TTS 方案二配音",
            "metahuman_generate": "口播生成",
            "metahuman_upload_generate": "数字人生成",
            "digital_human_prepare": "数字人素材处理",
            "lip_sync": "口型驱动",
            "subtitle": "字幕生成",
            "subtitle_generate": "字幕识别生成",
            "subtitle_render": "字幕渲染",
            "subtitle_template_save_from_workflow": "字幕模板保存",
            "bgm": "背景音乐",
            "bgm_generate": "背景音乐",
            "bgm_library_process_audio": "背景音乐入库",
            "cover": "封面生成",
            "cover_apply": "封面生成",
            "publish": "视频发布",
            "publish_video": "视频发布",
            "extract": "文案提取",
            "forbidden_word_check": "违禁词检查",
            "benchmark_account_videos": "目标主页获取",
            "material_analyze": "画中画素材识别",
            "style_template_analyze": "AI 模板分析",
            "smart_editing": "智能剪辑",
            "smart_edit_manual_timeline": "自定义画中画时间线",
            "voice_library_process_audio": "音色入库",
            "emotion_reference_process_audio": "情绪参考入库",
            "video_group_prepare": "视频组素材处理",
            "stress_gpu": "GPU 压测",
            "stress_cpu": "CPU 压测",
            "stress_io": "IO 压测",
        }
        return labels.get(str(task_type or ""), str(task_type or "任务"))

    def _update_task(
        self,
        task_id: str,
        *,
        status: Optional[TaskStatus] = None,
        message: Optional[str] = None,
        next_message: Optional[str] = None,
        progress: Any = None,
        progress_visible: Optional[bool] = None,
        result: Any = None,
        error: Optional[str] = None,
        context_updates: Optional[dict[str, Any]] = None,
        expected_worker_id: Optional[str] = None,
        expected_attempts: Optional[int] = None,
    ) -> bool:
        # A task log milestone writes straight to SQLite so it remains visible
        # across processes.  Always start from the database row (not the local
        # cache), and use an optimistic revision check in ``_persist_task``.
        # If a heartbeat/log/terminal callback wins between read and write we
        # reload, merge the requested patch, and retry without losing fields.
        with self._lock:
            cached_claim = copy.deepcopy(self._tasks.get(task_id))
        expected_pending_claim = False
        if expected_worker_id is None:
            context_worker_id = str(_task_console_worker_id.get("") or "")
            context_attempts = int(_task_console_attempts.get(0) or 0)
            if context_worker_id and context_attempts > 0:
                # Handler code can resolve a process-global manager different
                # from the worker loop's manager.  ContextVars carry the claim
                # token across that boundary and into child threads.
                expected_worker_id = context_worker_id
                expected_attempts = context_attempts
            elif cached_claim is not None and cached_claim.handler_name:
                if cached_claim.worker_id and cached_claim.attempts > 0:
                    expected_worker_id = cached_claim.worker_id
                    expected_attempts = cached_claim.attempts
                else:
                    # A manager that still remembers a queued task as unclaimed
                    # must not patch the row after another process has claimed it.
                    expected_pending_claim = True

        for _attempt in range(8):
            source = self._load_task(task_id)
            if source is None:
                with self._lock:
                    self._tasks.pop(task_id, None)
                return False
            if (
                source.handler_name
                and expected_worker_id is None
                and not expected_pending_claim
            ):
                # Never borrow the current database claimant as proof of
                # ownership.  A fresh/global manager has no way to distinguish
                # an expired attempt from its replacement without an explicit
                # or ContextVar claim token, so queued updates fail closed.
                with self._lock:
                    self._tasks[task_id] = source
                return False
            if expected_worker_id is not None and (
                source.status != TaskStatus.RUNNING
                or source.worker_id != str(expected_worker_id or "")
                or source.attempts != int(expected_attempts or 0)
            ):
                with self._lock:
                    self._tasks[task_id] = source
                return False
            if expected_pending_claim and (
                source.status != TaskStatus.PENDING
                or source.worker_id
                or source.attempts != 0
            ):
                with self._lock:
                    self._tasks[task_id] = source
                return False
            if source.status in {
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
            }:
                with self._lock:
                    self._tasks[task_id] = source
                return False

            info = copy.deepcopy(source)
            if status is not None:
                info.status = status
                if status in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    context = dict(info.context or {})
                    if info.worker_id:
                        context["last_worker_id"] = info.worker_id
                    if info.attempts:
                        context["last_attempts"] = info.attempts
                    info.context = context
                    info.finished_at = self._now()
                    info.lease_expires_at = ""
                    # Keep the final claimant for queue-page and SQL audit history.
                    # Retry/requeue paths clear worker_id before the next claim.
                if status == TaskStatus.COMPLETED:
                    info.error = None
            if message is not None:
                info.message = message
            if next_message is not None:
                info.next_message = next_message
            if progress is not None or status == TaskStatus.COMPLETED:
                raw_progress = 1.0 if progress is None else float(progress)
                next_progress = max(0.0, min(1.0, raw_progress))
                if status == TaskStatus.COMPLETED:
                    next_progress = 1.0
                elif status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    next_progress = max(float(info.progress or 0.0), next_progress)
                info.progress = next_progress
            if progress_visible is not None:
                info.progress_visible = progress_visible
            context = dict(info.context or {})
            if next_message is not None:
                context["next_message"] = next_message
            if progress_visible is not None:
                context["progress_visible"] = progress_visible
            if context_updates:
                context.update(context_updates)
            info.context = context
            if result is not None:
                info.result = result
            if error is not None:
                info.error = error
            info.updated_at = self._now()

            persisted_task_id = self._persist_task(info, expected_task=source)
            if persisted_task_id:
                with self._lock:
                    self._tasks[task_id] = info
                if info.status != source.status:
                    self._invalidate_queue_position_cache(info.queue_name)
                return True

        current = self._load_task(task_id)
        with self._lock:
            if current is None:
                self._tasks.pop(task_id, None)
            else:
                self._tasks[task_id] = current
        return False

    def _record_scheduler_completion(self, info: TaskInfo, *, conn: Any | None = None) -> None:
        """Correct the selected user's virtual runtime for one final attempt.

        ``fair_claim_started_at`` is per-attempt, unlike ``started_at`` which
        intentionally remains the first start for product diagnostics.  The
        task marker is cleared in the same transaction as the accounting rows,
        making this safe against duplicate terminal callbacks.
        """

        owns_connection = conn is None
        connection_scope = get_connection() if owns_connection else nullcontext(conn)
        with connection_scope as active_conn:
            conn = active_conn
            if owns_connection:
                conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT user_id, queue_name, task_type, status, finished_at,
                       fair_cost_estimate, fair_claim_started_at
                FROM async_tasks
                WHERE task_id = ?
                """,
                (info.task_id,),
            ).fetchone()
            if row is None:
                return
            claim_started_at = str(row["fair_claim_started_at"] or "")
            estimated = max(float(row["fair_cost_estimate"] or 0), 0.0)
            if not claim_started_at and estimated <= 0:
                return
            finished_at = str(row["finished_at"] or info.finished_at or self._now())
            actual_seconds = max(self._seconds_between(claim_started_at, finished_at), 0.001)
            correction = actual_seconds - estimated
            queue_name = self._normalize_queue_name(row["queue_name"])
            user_id = normalize_user_id(row["user_id"])
            now = finished_at or self._now()
            completed_increment = (
                1 if str(row["status"] or "") == TaskStatus.COMPLETED.value else 0
            )
            alpha_raw = os.getenv("APP_TASK_RUNTIME_EWMA_ALPHA", "0.2")
            try:
                alpha = float(alpha_raw or 0.2)
            except (TypeError, ValueError):
                alpha = 0.2
            alpha = max(0.01, min(alpha, 1.0))
            conn.execute(
                """
                INSERT INTO task_queue_user_state (
                    queue_name, user_id, virtual_runtime, completed_count,
                    total_runtime_seconds, last_completed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(queue_name, user_id) DO UPDATE SET
                    virtual_runtime = MAX(
                        0,
                        task_queue_user_state.virtual_runtime + excluded.virtual_runtime
                    ),
                    completed_count = (
                        task_queue_user_state.completed_count
                        + excluded.completed_count
                    ),
                    total_runtime_seconds = (
                        task_queue_user_state.total_runtime_seconds
                        + excluded.total_runtime_seconds
                    ),
                    last_completed_at = CASE
                        WHEN excluded.completed_count > 0
                            THEN excluded.last_completed_at
                        ELSE task_queue_user_state.last_completed_at
                    END,
                    updated_at = excluded.updated_at
                """,
                (
                    queue_name,
                    user_id,
                    correction,
                    completed_increment,
                    actual_seconds,
                    now if completed_increment else "",
                    now,
                ),
            )
            if completed_increment:
                conn.execute(
                    """
                    INSERT INTO task_type_runtime_stats (
                        queue_name, task_type, sample_count, total_runtime_seconds,
                        ewma_runtime_seconds, min_runtime_seconds, max_runtime_seconds,
                        last_runtime_seconds, updated_at
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(queue_name, task_type) DO UPDATE SET
                        sample_count = task_type_runtime_stats.sample_count + 1,
                        total_runtime_seconds = (
                            task_type_runtime_stats.total_runtime_seconds
                            + excluded.total_runtime_seconds
                        ),
                        ewma_runtime_seconds = (? * excluded.last_runtime_seconds)
                            + ((1 - ?) * task_type_runtime_stats.ewma_runtime_seconds),
                        min_runtime_seconds = CASE
                            WHEN task_type_runtime_stats.min_runtime_seconds <= 0
                                THEN excluded.min_runtime_seconds
                            ELSE MIN(
                                task_type_runtime_stats.min_runtime_seconds,
                                excluded.min_runtime_seconds
                            )
                        END,
                        max_runtime_seconds = MAX(
                            task_type_runtime_stats.max_runtime_seconds,
                            excluded.max_runtime_seconds
                        ),
                        last_runtime_seconds = excluded.last_runtime_seconds,
                        updated_at = excluded.updated_at
                    """,
                    (
                        queue_name,
                        str(row["task_type"] or ""),
                        actual_seconds,
                        actual_seconds,
                        actual_seconds,
                        actual_seconds,
                        actual_seconds,
                        now,
                        alpha,
                        alpha,
                    ),
                )
            conn.execute(
                """
                UPDATE async_tasks
                SET fair_cost_estimate = 0,
                    fair_claim_started_at = ''
                WHERE task_id = ? AND fair_claim_started_at = ?
                """,
                (info.task_id, claim_started_at),
            )
        info.fair_cost_estimate = 0
        info.fair_claim_started_at = ""

    @staticmethod
    def _same_task_revision(current: TaskInfo, expected: TaskInfo) -> bool:
        """Compare every mutable execution field used by task updates.

        ``updated_at`` alone is not a safe revision token in tests or during a
        coarse-clock collision.  Comparing the persisted state also catches a
        concurrent structured-log write before a full task snapshot can replace
        it.  Static submission metadata is intentionally excluded.
        """

        return (
            current.status == expected.status
            and current.worker_id == expected.worker_id
            and current.attempts == expected.attempts
            and current.lease_expires_at == expected.lease_expires_at
            and current.started_at == expected.started_at
            and current.finished_at == expected.finished_at
            and current.fair_cost_estimate == expected.fair_cost_estimate
            and current.fair_claim_started_at == expected.fair_claim_started_at
            and current.scheduler_delay_seconds == expected.scheduler_delay_seconds
            and current.effective_priority == expected.effective_priority
            and current.message == expected.message
            and current.next_message == expected.next_message
            and current.progress == expected.progress
            and current.progress_visible == expected.progress_visible
            and current.context == expected.context
            and current.result == expected.result
            and current.error == expected.error
            and current.updated_at == expected.updated_at
        )

    def _persist_task(
        self,
        info: TaskInfo,
        *,
        require_new: bool = False,
        expected_task: TaskInfo | None = None,
        transaction_callback: Optional[Callable[[Any], None]] = None,
    ) -> str:
        """Persist a task and atomically enforce admission for new rows.

        Workflow continuations are already bounded by the durable active-item
        quota and the GPU WIP gate, so they do not consume the user's external
        submission-rate budget.  Ordinary user submissions are de-duplicated
        and admitted in the same ``BEGIN IMMEDIATE`` transaction as the task
        insert, preventing concurrent requests from racing past a limit.
        """

        violation_message = ""
        retry_after = 30
        duplicate_task_id = ""
        info.queue_name = self._normalize_queue_name(info.queue_name)
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM async_tasks WHERE task_id = ?",
                (info.task_id,),
            ).fetchone()
            if require_new and existing is not None:
                raise ValueError("internal task id already exists")
            if not require_new and existing is None:
                # Updates are never inserts.  A project deletion may remove the
                # durable task row while an in-process executor is still waiting
                # in the pool; allowing UPSERT here would resurrect both the row
                # and its business work after cancellation/deletion.
                return ""
            if expected_task is not None:
                current = self._row_to_task(existing)
                if not self._same_task_revision(current, expected_task):
                    return ""

            if require_new and info.idempotency_key:
                duplicate = conn.execute(
                    """
                    SELECT task_id
                    FROM async_tasks
                    WHERE user_id = ?
                      AND idempotency_key = ?
                      AND status IN ('pending', 'running')
                    ORDER BY datetime(created_at) ASC, task_id ASC
                    LIMIT 1
                    """,
                    (info.user_id, info.idempotency_key),
                ).fetchone()
                if duplicate is not None:
                    duplicate_task_id = str(duplicate["task_id"] or "")

            if (
                require_new
                and not duplicate_task_id
                and info.admission_counted
                and self._env_bool("APP_TASK_ADMISSION_CONTROL_ENABLED", True)
            ):
                total_limit = max(self._env_int("APP_TASK_USER_ACTIVE_LIMIT", 50), 1)
                queue_limit = self._queue_pending_limit(info.queue_name)
                rate_limit = max(self._env_int("APP_TASK_USER_SUBMISSIONS_PER_MINUTE", 30), 1)
                active_total_row = conn.execute(
                    """
                    SELECT COUNT(1) AS total
                    FROM async_tasks
                    WHERE user_id = ? AND status IN ('pending', 'running')
                    """,
                    (info.user_id,),
                ).fetchone()
                queue_pending_row = conn.execute(
                    """
                    SELECT COUNT(1) AS total
                    FROM async_tasks
                    WHERE user_id = ? AND queue_name = ? AND status = 'pending'
                    """,
                    (info.user_id, info.queue_name),
                ).fetchone()
                rate_row = conn.execute(
                    """
                    SELECT COUNT(1) AS total
                    FROM async_tasks
                    WHERE user_id = ?
                      AND admission_counted = 1
                      AND datetime(created_at) >= datetime(?)
                    """,
                    (info.user_id, self._now_minus_seconds(60)),
                ).fetchone()
                active_total = int(active_total_row["total"] or 0) if active_total_row else 0
                queue_pending = int(queue_pending_row["total"] or 0) if queue_pending_row else 0
                recent_submissions = int(rate_row["total"] or 0) if rate_row else 0
                if active_total >= total_limit:
                    violation_message = (
                        f"当前账号已有 {active_total} 个活动任务，已达到上限 {total_limit}。"
                        "请等待部分任务完成后再提交。"
                    )
                    retry_after = 60
                elif queue_pending >= queue_limit:
                    violation_message = (
                        f"当前账号在{self._queue_label(info.queue_name)}已有 {queue_pending} 个排队任务，"
                        f"已达到上限 {queue_limit}。请等待队列处理后再提交。"
                    )
                    retry_after = 60
                elif recent_submissions >= rate_limit:
                    violation_message = (
                        f"当前账号一分钟内已提交 {recent_submissions} 个任务，"
                        f"已达到上限 {rate_limit}。请稍后再试。"
                    )
                    retry_after = 30

            if violation_message:
                conn.execute(
                    """
                    INSERT INTO task_queue_user_state (
                        queue_name, user_id, throttled_submissions, updated_at
                    ) VALUES (?, ?, 1, ?)
                    ON CONFLICT(queue_name, user_id) DO UPDATE SET
                        throttled_submissions = task_queue_user_state.throttled_submissions + 1,
                        updated_at = excluded.updated_at
                    """,
                    (info.queue_name, info.user_id, info.created_at),
                )
            elif require_new and not duplicate_task_id:
                active_before_row = conn.execute(
                    """
                    SELECT COUNT(1) AS total
                    FROM async_tasks
                    WHERE queue_name = ? AND user_id = ?
                      AND status IN ('pending', 'running')
                    """,
                    (info.queue_name, info.user_id),
                ).fetchone()
                active_before = int(active_before_row["total"] or 0) if active_before_row else 0
                baseline_row = conn.execute(
                    """
                    SELECT MIN(state.virtual_runtime) AS baseline
                    FROM task_queue_user_state AS state
                    WHERE state.queue_name = ?
                      AND state.user_id != ?
                      AND EXISTS (
                        SELECT 1 FROM async_tasks AS task
                        WHERE task.queue_name = state.queue_name
                          AND task.user_id = state.user_id
                          AND task.status IN ('pending', 'running')
                      )
                    """,
                    (info.queue_name, info.user_id),
                ).fetchone()
                baseline = float(baseline_row["baseline"] or 0) if baseline_row else 0.0
                conn.execute(
                    """
                    INSERT INTO task_queue_user_state (
                        queue_name, user_id, virtual_runtime, updated_at
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(queue_name, user_id) DO UPDATE SET
                        virtual_runtime = CASE
                            WHEN ? = 0 THEN excluded.virtual_runtime
                            ELSE task_queue_user_state.virtual_runtime
                        END,
                        updated_at = excluded.updated_at
                    """,
                    (info.queue_name, info.user_id, baseline, info.created_at, active_before),
                )

                # Preserve KB's stricter automatic-workflow GPU WIP gate.  It
                # remains a retryable orchestrator backpressure signal rather
                # than a generic HTTP 429 admission failure.
                workflow_item_id = str((info.context or {}).get("workflow_item_id") or "").strip()
                if (
                    info.queue_name == "gpu"
                    and info.status == TaskStatus.PENDING
                    and workflow_item_id
                ):
                    row = conn.execute(
                        """
                        SELECT COUNT(*) AS total
                        FROM async_tasks
                        WHERE user_id = ?
                          AND queue_name = 'gpu'
                          AND status = 'pending'
                          AND context_json LIKE '%"workflow_item_id":%'
                        """,
                        (info.user_id,),
                    ).fetchone()
                    limit = get_workflow_gpu_pending_limit()
                    if int(row["total"] or 0) >= limit:
                        raise WorkflowGpuTaskQuotaExceeded(limit)

            if not violation_message and not duplicate_task_id:
                conflict_clause = "" if require_new else """
                ON CONFLICT(task_id) DO UPDATE SET
                    user_id = excluded.user_id,
                    project_name = excluded.project_name,
                    step_key = excluded.step_key,
                    task_type = excluded.task_type,
                    queue_name = excluded.queue_name,
                    handler_name = excluded.handler_name,
                    payload_json = excluded.payload_json,
                    priority = excluded.priority,
                    worker_id = excluded.worker_id,
                    lease_expires_at = CASE
                        WHEN excluded.status = 'running' AND excluded.worker_id != ''
                            THEN MAX(async_tasks.lease_expires_at, excluded.lease_expires_at)
                        ELSE excluded.lease_expires_at
                    END,
                    started_at = CASE
                        WHEN async_tasks.started_at != '' THEN async_tasks.started_at
                        ELSE excluded.started_at
                    END,
                    finished_at = excluded.finished_at,
                    attempts = MAX(async_tasks.attempts, excluded.attempts),
                    max_attempts = excluded.max_attempts,
                    idempotency_key = excluded.idempotency_key,
                    admission_counted = excluded.admission_counted,
                    fair_cost_estimate = excluded.fair_cost_estimate,
                    fair_claim_started_at = excluded.fair_claim_started_at,
                    scheduler_delay_seconds = excluded.scheduler_delay_seconds,
                    effective_priority = excluded.effective_priority,
                    status = excluded.status,
                    message = excluded.message,
                    progress = CASE
                        WHEN excluded.status = 'running'
                            THEN MAX(async_tasks.progress, excluded.progress)
                        ELSE excluded.progress
                    END,
                    context_json = excluded.context_json,
                    result_json = excluded.result_json,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                WHERE (
                        excluded.handler_name = ''
                        AND async_tasks.handler_name = ''
                        AND (
                            (
                                excluded.status = 'pending'
                                AND async_tasks.status = 'pending'
                            )
                            OR (
                                excluded.status = 'running'
                                AND async_tasks.status IN ('pending', 'running')
                            )
                            OR (
                                excluded.status IN ('completed', 'failed', 'cancelled')
                                AND async_tasks.status IN ('pending', 'running')
                            )
                        )
                   )
                   OR (
                        excluded.handler_name != ''
                        AND excluded.worker_id != ''
                        AND excluded.attempts > 0
                        AND async_tasks.status = 'running'
                        AND async_tasks.worker_id = excluded.worker_id
                        AND async_tasks.attempts = excluded.attempts
                   )
                   OR (
                        excluded.handler_name != ''
                        AND excluded.worker_id = ''
                        AND excluded.attempts = 0
                        AND async_tasks.status = 'pending'
                        AND async_tasks.worker_id = ''
                        AND async_tasks.attempts = 0
                   )
                """
                cursor = conn.execute(
                    f"""
                    INSERT INTO async_tasks (
                        task_id, user_id, project_name, step_key, task_type,
                        queue_name, handler_name, payload_json, priority,
                        worker_id, lease_expires_at, started_at, finished_at, attempts, max_attempts,
                        idempotency_key, admission_counted, fair_cost_estimate,
                        fair_claim_started_at, scheduler_delay_seconds, effective_priority,
                        status, message, progress, context_json, result_json, error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    {conflict_clause}
                    """,
                    (
                        info.task_id,
                        info.user_id,
                        info.project_name,
                        info.step_key,
                        info.task_type,
                        info.queue_name,
                        info.handler_name,
                        self._json_dumps(info.payload or {}),
                        int(info.priority or 0),
                        info.worker_id,
                        info.lease_expires_at,
                        info.started_at,
                        info.finished_at,
                        int(info.attempts or 0),
                        int(info.max_attempts or 1),
                        info.idempotency_key,
                        1 if info.admission_counted else 0,
                        float(info.fair_cost_estimate or 0),
                        info.fair_claim_started_at,
                        float(info.scheduler_delay_seconds or 0),
                        int(info.effective_priority or info.priority or 0),
                        info.status.value,
                        info.message,
                        float(info.progress or 0),
                        self._json_dumps(info.context or {}),
                        self._json_dumps(info.result),
                        info.error or "",
                        info.created_at,
                        info.updated_at or info.created_at,
                    ),
                )
                if not require_new and int(cursor.rowcount or 0) == 0:
                    return ""
                if require_new and transaction_callback is not None:
                    # Some product flows publish a task id into project state.
                    # Keeping that short update in this transaction removes
                    # both failure windows: a worker cannot claim before the
                    # project owns the id, and a process crash cannot leave a
                    # processing project step without a durable task row.
                    transaction_callback(conn)
                if not require_new and info.status in {
                    TaskStatus.COMPLETED,
                    TaskStatus.FAILED,
                    TaskStatus.CANCELLED,
                }:
                    # Terminal state and fair-runtime settlement are one
                    # atomic commit. A crash can no longer leave a terminal
                    # row with its estimate permanently charged.
                    self._record_scheduler_completion(info, conn=conn)

        if duplicate_task_id:
            return duplicate_task_id
        if violation_message:
            raise HTTPException(
                status_code=429,
                detail=violation_message,
                headers={"Retry-After": str(retry_after)},
            )
        return info.task_id

    def _load_task(self, task_id: str) -> Optional[TaskInfo]:
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row is not None else None

    def _is_current_claim(self, info: TaskInfo) -> bool:
        """Return true only if this worker attempt still owns the task."""
        try:
            with get_connection() as conn:
                row = conn.execute(
                    "SELECT status, worker_id, attempts FROM async_tasks WHERE task_id = ?",
                    (info.task_id,),
                ).fetchone()
        except Exception:
            logger.warning("failed to verify current task claim: %s", info.task_id, exc_info=True)
            return False
        if row is None:
            return False
        return (
            str(row["status"] or "") == TaskStatus.RUNNING.value
            and str(row["worker_id"] or "") == str(info.worker_id or "")
            and int(row["attempts"] or 0) == int(info.attempts or 0)
        )

    def _row_to_task(self, row: Any) -> TaskInfo:
        context = self._json_loads(str(row["context_json"] or "{}"), {})
        return TaskInfo(
            task_id=str(row["task_id"]),
            task_type=str(row["task_type"]),
            status=TaskStatus(str(row["status"])),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"] or ""),
            project_name=str(row["project_name"] or ""),
            step_key=str(row["step_key"] or ""),
            user_id=normalize_user_id(row["user_id"]),
            queue_name=str(row["queue_name"] or "default"),
            handler_name=str(row["handler_name"] or ""),
            payload=self._json_loads(str(row["payload_json"] or "{}"), {}),
            priority=int(row["priority"] or 0),
            worker_id=str(row["worker_id"] or ""),
            lease_expires_at=str(row["lease_expires_at"] or ""),
            started_at=str(row["started_at"] or ""),
            finished_at=str(row["finished_at"] or ""),
            attempts=int(row["attempts"] or 0),
            max_attempts=int(row["max_attempts"] or 1),
            idempotency_key=str(row["idempotency_key"] or ""),
            admission_counted=bool(int(row["admission_counted"] or 0)),
            fair_cost_estimate=float(row["fair_cost_estimate"] or 0),
            fair_claim_started_at=str(row["fair_claim_started_at"] or ""),
            scheduler_delay_seconds=float(row["scheduler_delay_seconds"] or 0),
            effective_priority=int(row["effective_priority"] or row["priority"] or 0),
            message=str(row["message"] or ""),
            next_message=str(context.get("next_message") or ""),
            progress=float(row["progress"] or 0),
            progress_visible=bool(context.get("progress_visible", False)),
            context=context,
            result=self._json_loads(str(row["result_json"] or "null"), None),
            error=str(row["error"] or "") or None,
        )

    def _mark_incomplete_tasks_failed(self) -> None:
        now = self._now()
        failed_task_ids: list[str] = []
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT task_id
                FROM async_tasks
                WHERE status IN ('pending', 'running')
                ORDER BY datetime(created_at) ASC, task_id ASC
                """
            ).fetchall()
            for row in rows:
                task_id = str(row["task_id"] or "").strip()
                if not task_id:
                    continue
                cursor = conn.execute(
                    """
                    UPDATE async_tasks
                    SET status = 'failed',
                        error = CASE
                            WHEN error IS NULL OR error = '' THEN '服务重启导致任务中断，请重新生成。'
                            ELSE error
                        END,
                        updated_at = ?
                    WHERE task_id = ? AND status IN ('pending', 'running')
                    """,
                    (now, task_id),
                )
                if int(cursor.rowcount or 0) == 1:
                    failed_task_ids.append(task_id)

        # The connection context has committed before project hooks run. This
        # lets each hook reload the authoritative failed row and keeps slow or
        # optional product reconciliation outside the startup write lock.
        for task_id in failed_task_ids:
            self._notify_task_terminal_failure(task_id)

    def _heartbeat_task_lease(
        self,
        task_id: str,
        worker_id: str,
        attempts: int,
        stop_event: threading.Event,
    ) -> None:
        lease_seconds = self._task_lease_seconds()
        interval = max(min(lease_seconds / 3, 30), 5)
        while not stop_event.wait(interval):
            try:
                if not self._renew_task_lease(task_id, worker_id, attempts, lease_seconds):
                    return
            except Exception:
                logger.warning("failed to heartbeat task lease: %s", task_id, exc_info=True)

    def _renew_task_lease(
        self,
        task_id: str,
        worker_id: str,
        attempts: int,
        lease_seconds: int | None = None,
    ) -> bool:
        """Renew only the exact worker attempt that currently owns the task."""

        resolved_lease_seconds = (
            self._task_lease_seconds()
            if lease_seconds is None
            else max(int(lease_seconds or 0), 1)
        )
        lease_expires_at = self._now_plus_seconds(resolved_lease_seconds)
        with get_connection() as conn:
            cursor = conn.execute(
                """
                UPDATE async_tasks
                SET lease_expires_at = ?, updated_at = ?
                WHERE task_id = ?
                  AND status = 'running'
                  AND worker_id = ?
                  AND attempts = ?
                """,
                (
                    lease_expires_at,
                    self._now(),
                    str(task_id or ""),
                    str(worker_id or ""),
                    int(attempts or 0),
                ),
            )
        return int(cursor.rowcount or 0) == 1

    @staticmethod
    def _json_dumps(value: Any) -> str:
        try:
            return json.dumps(value, ensure_ascii=False)
        except TypeError:
            return json.dumps({"value": str(value)}, ensure_ascii=False)

    @staticmethod
    def _json_loads(raw: str, fallback: Any) -> Any:
        try:
            return json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return fallback

    @staticmethod
    def _now() -> str:
        return datetime.now(_BEIJING_TZ).isoformat()

    @staticmethod
    def _now_plus_seconds(seconds: int) -> str:
        return (datetime.now(_BEIJING_TZ) + timedelta(seconds=seconds)).isoformat()

    @classmethod
    def _append_failure_diagnostics(
        cls,
        info: TaskInfo,
        exc: Exception,
        public_error: str,
        error_code: str,
        traceback_text: str,
    ) -> None:
        diagnostic = cls._format_failure_diagnostics(info, exc, public_error, error_code, traceback_text)
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                parent = conn.execute(
                    "SELECT 1 FROM async_tasks WHERE task_id = ?",
                    (str(info.task_id),),
                ).fetchone()
                if parent is None:
                    return
                task_log_path = cls._task_console_log_path(str(info.task_id))
                task_log_path.parent.mkdir(parents=True, exist_ok=True)
                with task_log_path.open("a", encoding="utf-8", errors="replace") as handle:
                    handle.write("\n" + diagnostic.rstrip() + "\n")
        except Exception:
            logger.warning("failed to append task diagnostics: %s", getattr(info, "task_id", ""), exc_info=True)

    @classmethod
    def _format_failure_diagnostics(
        cls,
        info: TaskInfo,
        exc: Exception,
        public_error: str,
        error_code: str,
        traceback_text: str,
    ) -> str:
        payload = cls._safe_diagnostic_value(info.payload or {})
        context = cls._safe_diagnostic_value(info.context or {})
        lines = [
            "--- TECH_DIAGNOSTICS_START ---",
            f"timestamp={cls._now()}",
            f"task_id={info.task_id}",
            f"task_type={info.task_type} ({cls._task_type_label(info.task_type)})",
            f"user={normalize_user_id(info.user_id)}",
            f"project={info.project_name or 'standalone'}",
            f"step={info.step_key or '-'}",
            f"queue={info.queue_name or 'default'}",
            f"worker={info.worker_id or '-'}",
            f"attempt={int(info.attempts or 0)}/{int(info.max_attempts or 1)}",
            f"error_code={error_code}",
            f"exception_type={exc.__class__.__name__}",
            f"public_error={public_error}",
            "payload_json=" + cls._json_dumps(payload),
            "context_json=" + cls._json_dumps(context),
            "traceback:",
            str(traceback_text or "").rstrip(),
            "--- TECH_DIAGNOSTICS_END ---",
        ]
        return "\n".join(lines)

    @classmethod
    def _safe_diagnostic_value(cls, value: Any, depth: int = 0) -> Any:
        if depth > 4:
            return "[truncated]"
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, item in list(value.items())[:80]:
                key_text = str(key)
                if cls._is_secret_diagnostic_key(key_text):
                    cleaned[key_text] = "[redacted]"
                else:
                    cleaned[key_text] = cls._safe_diagnostic_value(item, depth + 1)
            return cleaned
        if isinstance(value, (list, tuple)):
            return [cls._safe_diagnostic_value(item, depth + 1) for item in list(value)[:40]]
        if isinstance(value, str):
            if len(value) > 800:
                return value[:800] + "...[truncated]"
            return value
        if isinstance(value, (int, float, bool)) or value is None:
            return value
        return str(value)[:800]

    @staticmethod
    def _is_secret_diagnostic_key(key: str) -> bool:
        lowered = str(key or "").lower()
        return any(marker in lowered for marker in ("password", "passwd", "secret", "token", "cookie", "authorization", "api_key", "apikey", "storage_state"))

    @classmethod
    def _format_failure_message(cls, task_type: str, public_error: str) -> str:
        label = cls._task_type_label(task_type)
        detail = str(public_error or "").strip()
        if not detail:
            return f"{label}失败：后端执行异常，请查看诊断信息。"
        if detail.startswith(f"{label}失败"):
            return detail
        return f"{label}失败：{detail}"

    @staticmethod
    def _infer_error_code(exc: Exception, public_error: str = "") -> str:
        exception_chain: list[BaseException] = []
        current: BaseException | None = exc
        seen: set[int] = set()
        while current is not None and id(current) not in seen and len(exception_chain) < 8:
            seen.add(id(current))
            exception_chain.append(current)
            current = current.__cause__ or current.__context__

        for candidate in exception_chain:
            explicit_code = str(getattr(candidate, "error_code", "") or "").strip().upper()
            if explicit_code and re.fullmatch(r"[A-Z0-9_.-]{1,128}", explicit_code):
                return explicit_code[:128]
        if isinstance(exc, HTTPException):
            status_code = int(getattr(exc, "status_code", 0) or 0)
            if status_code:
                return f"HTTP_{status_code}"
        text = f"{exc.__class__.__name__} {public_error} {exc}".lower()
        try:
            from app.services.gpu_resource_manager import GpuTaskSlotTimeout

            gpu_slot_timeout = next(
                (
                    candidate
                    for candidate in exception_chain
                    if isinstance(candidate, GpuTaskSlotTimeout)
                ),
                None,
            )
        except Exception:
            gpu_slot_timeout = next(
                (
                    candidate
                    for candidate in exception_chain
                    if candidate.__class__.__name__ == "GpuTaskSlotTimeout"
                ),
                None,
            )
        if gpu_slot_timeout is not None:
            reason = str(getattr(gpu_slot_timeout, "reason", "") or "").strip().lower()
            diagnostic = (
                f"{reason} {gpu_slot_timeout.__class__.__name__} "
                f"{gpu_slot_timeout} {text}"
            ).lower()
            if any(
                marker in diagnostic
                for marker in (
                    "insufficient free gpu memory",
                    "memory admission",
                    "free_mb=",
                    "显存准入",
                )
            ):
                return "GPU_MEMORY_ADMISSION_TIMEOUT"
            return "GPU_SLOT_WAIT_TIMEOUT"
        if ("音色" in text and "不存在" in text) or ("voice" in text and "not found" in text):
            return "VOICE_NOT_FOUND"
        if "模型没有返回" in text or "empty response" in text or "empty result" in text:
            return "LLM_EMPTY_RESPONSE"
        if "cuda out of memory" in text or "outofmemoryerror" in text or "显存" in text:
            return "GPU_OOM"
        if "no such file" in text or "error opening input" in text or "ffmpeg" in text:
            return "FFMPEG_INPUT_MISSING"
        if "importerror" in text or "cannot import name" in text or "modulenotfounderror" in text:
            return "MODEL_IMPORT_ERROR"
        if "timeout" in text or "timed out" in text:
            return "TASK_TIMEOUT"
        return "TASK_FAILED"

    @staticmethod
    def _gpu_infrastructure_timeout_diagnostics(error: BaseException) -> dict[str, Any]:
        """Extract bounded numeric GPU admission facts without persisting traceback text."""

        allowed_keys = {
            "active_slots",
            "effective_free_mb",
            "floor_mb",
            "free_mb",
            "pending_reservation_mb",
            "reservation_mb",
            "slot_count",
        }
        diagnostics: dict[str, Any] = {}
        current: BaseException | None = error
        seen: set[int] = set()
        chain: list[BaseException] = []
        while current is not None and id(current) not in seen and len(chain) < 8:
            seen.add(id(current))
            chain.append(current)
            current = current.__cause__ or current.__context__

        for candidate in reversed(chain):
            for attribute_name in ("diagnostics", "memory_state", "resource_state"):
                value = getattr(candidate, attribute_name, None)
                if not isinstance(value, dict):
                    continue
                for key in allowed_keys:
                    raw_value = value.get(key)
                    if isinstance(raw_value, (int, float)) and math.isfinite(float(raw_value)):
                        diagnostics[key] = raw_value

            text = str(candidate or "")
            for match in re.finditer(
                r"\b(active_slots|effective_free_mb|floor_mb|free_mb|pending_reservation_mb|reservation_mb|slot_count)="
                r"(-?\d+(?:\.\d+)?)",
                text,
                re.IGNORECASE,
            ):
                key = match.group(1).lower()
                raw_value = match.group(2)
                try:
                    numeric_value = float(raw_value)
                except ValueError:
                    continue
                diagnostics[key] = int(numeric_value) if numeric_value.is_integer() else numeric_value
        return diagnostics

    @staticmethod
    def _format_public_error(exc: Exception) -> str:
        if isinstance(exc, HTTPException):
            detail = getattr(exc, "detail", "")
            message = str(detail).strip()
            if message:
                return message
            return f"HTTP {getattr(exc, 'status_code', '') or ''}".strip()
        message = str(exc).strip()
        if message:
            return message
        return f"{exc.__class__.__name__}: task failed"

    @classmethod
    def _effective_priority(cls, base_priority: int, created_at: str, now: str) -> int:
        if not cls._env_bool("APP_TASK_PRIORITY_AGING_ENABLED", True):
            return int(base_priority or 0)
        interval = max(cls._env_int("APP_TASK_PRIORITY_AGING_INTERVAL_SECONDS", 300), 1)
        increment = max(cls._env_int("APP_TASK_PRIORITY_AGING_INCREMENT", 10), 0)
        maximum = max(cls._env_int("APP_TASK_PRIORITY_AGING_MAX_BOOST", 200), 0)
        waited_seconds = max(cls._seconds_between(created_at, now), 0.0)
        boost = min(maximum, int(waited_seconds // interval) * increment)
        return int(base_priority or 0) + boost

    @staticmethod
    def _seconds_between(start: str, end: str) -> float:
        try:
            start_dt = datetime.fromisoformat(str(start or "").replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(str(end or "").replace("Z", "+00:00"))
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=_BEIJING_TZ)
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=_BEIJING_TZ)
            return max((end_dt - start_dt).total_seconds(), 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _now_minus_seconds(seconds: int) -> str:
        return (datetime.now(_BEIJING_TZ) - timedelta(seconds=max(int(seconds or 0), 0))).isoformat()

    @staticmethod
    def _value_truthy(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    @classmethod
    def _env_bool(cls, name: str, default: bool) -> bool:
        raw = os.getenv(name)
        if raw is None or not str(raw).strip():
            return bool(default)
        return cls._value_truthy(raw)

    @staticmethod
    def _env_int(name: str, default: int) -> int:
        try:
            return int(str(os.getenv(name, str(default)) or default).strip())
        except (TypeError, ValueError):
            return int(default)

    @staticmethod
    def _normalize_queue_name(queue_name: Any) -> str:
        normalized = str(queue_name or "default").strip().lower()
        return normalized or "default"

    @classmethod
    def _queue_capacity(cls, queue_name: str) -> int:
        normalized = cls._normalize_queue_name(queue_name)
        default = int(_DEFAULT_QUEUE_CAPACITIES.get(normalized, 1))
        suffix = re.sub(r"[^A-Z0-9]+", "_", normalized.upper())
        return max(cls._env_int(f"APP_TASK_QUEUE_CAPACITY_{suffix}", default), 0)

    @classmethod
    def _queue_pending_limit(cls, queue_name: str) -> int:
        normalized = cls._normalize_queue_name(queue_name)
        default = int(_DEFAULT_QUEUE_PENDING_LIMITS.get(normalized, 20))
        suffix = re.sub(r"[^A-Z0-9]+", "_", normalized.upper())
        return max(cls._env_int(f"APP_TASK_USER_PENDING_LIMIT_{suffix}", default), 1)

    @classmethod
    def _default_fair_cost_seconds(cls) -> float:
        return max(float(cls._env_int("APP_TASK_FAIR_DEFAULT_COST_SECONDS", 60)), 0.01)

    @staticmethod
    def _queue_label(queue_name: str) -> str:
        labels = {
            "gpu": "GPU 队列",
            "cpu": "CPU 队列",
            "subtitle": "字幕队列",
            "io": "IO 队列",
            "content_safety": "内容安全队列",
            "default": "默认队列",
        }
        normalized = str(queue_name or "default").strip().lower() or "default"
        return labels.get(normalized, f"{normalized} 队列")

    @staticmethod
    def _is_queue_enabled() -> bool:
        mode = os.getenv("APP_TASK_EXECUTION_MODE", "").strip().lower()
        return mode in {"queue", "queued", "database", "db", "worker"}

    def _should_mark_incomplete_failed_on_start(self) -> bool:
        raw = os.getenv("APP_TASK_RESET_INCOMPLETE_ON_START", "").strip().lower()
        if raw in {"1", "true", "yes", "on"}:
            return True
        if raw in {"0", "false", "no", "off"}:
            return False
        return not self._queue_enabled

    @staticmethod
    def _task_lease_seconds() -> int:
        raw = os.getenv("APP_TASK_LEASE_SECONDS", "900").strip()
        try:
            return max(int(raw), 60)
        except ValueError:
            return 900

    @staticmethod
    def _default_max_attempts(queued_task: bool) -> int:
        if not queued_task:
            return 1
        raw = os.getenv("APP_TASK_MAX_ATTEMPTS", "2").strip()
        try:
            return max(int(raw), 1)
        except ValueError:
            return 2
