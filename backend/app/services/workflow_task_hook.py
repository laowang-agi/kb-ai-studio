"""Bridge terminal queue tasks back into the batch workflow state machine.

The task manager owns task execution, while the workflow orchestrator owns
workflow state.  This module deliberately keeps the bridge tiny: after the
source task's terminal state is durable, enqueue one registered IO advance
task.  The advance handler performs all state checks and is therefore also the
authoritative zombie/late-completion guard.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from app.api.task_registry import get_registered_task
from app.core.local_db import get_connection


logger = logging.getLogger(__name__)

_HOOK_MARKER = "workflow_terminal_hook_enqueued_at"
_HOOK_ADVANCE_TASK_ID = "workflow_advance_task_id"
_TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
_ACTIVE_STATUSES = {"pending", "running"}
_ADVANCE_ACTIVE_TIMEOUT_SECONDS = 300.0


def enqueue_workflow_terminal_advance(task_manager: Any, task_info: Any) -> str:
    """Enqueue the workflow advance task once for a terminal source task.

    Returns the new advance task id, or an empty string when the task is not a
    workflow source task/already notified.  The marker is claimed with a SQLite
    transaction before submission, which makes duplicate terminal callbacks a
    no-op.  A watchdog/poller remains the crash-window fallback.
    """

    if task_info is None:
        return ""
    task_id = str(getattr(task_info, "task_id", "") or "").strip()
    status_obj = getattr(task_info, "status", "")
    terminal_status = str(getattr(status_obj, "value", status_obj) or "").strip().lower()
    context = dict(getattr(task_info, "context", None) or {})
    item_id = str(context.get("workflow_item_id") or "").strip()
    if (
        not task_id
        or not item_id
        or terminal_status not in _TERMINAL_STATUSES
        or bool(context.get("workflow_hook_disabled"))
        or str(getattr(task_info, "task_type", "") or "").strip() == "workflow_advance"
    ):
        return ""

    marker = _claim_terminal_hook(task_id, terminal_status)
    if marker is None:
        return ""

    registered = get_registered_task("workflow_advance")
    if registered is None:
        _release_terminal_hook(task_id, marker)
        logger.warning("workflow terminal hook skipped because workflow_advance is not registered: %s", task_id)
        return ""

    workflow_id = str(context.get("workflow_id") or context.get("workflow_run_id") or "").strip()
    try:
        step_index = max(int(context.get("workflow_step_index") or 0), 0)
    except (TypeError, ValueError):
        step_index = 0
    phase = str(context.get("workflow_phase") or "").strip()
    payload = {
        "workflow_id": workflow_id,
        "workflow_item_id": item_id,
        "source_task_id": task_id,
        "source_task_status": terminal_status,
        "workflow_step_index": step_index,
        "workflow_phase": phase,
    }
    advance_context = {
        "user_id": str(getattr(task_info, "user_id", "") or context.get("user_id") or ""),
        "project_name": str(getattr(task_info, "project_name", "") or context.get("project_name") or ""),
        "step_key": str(getattr(task_info, "step_key", "") or context.get("step_key") or ""),
        "message": "正在推进批量流水线",
        "workflow_id": workflow_id,
        "workflow_item_id": item_id,
        "workflow_step_index": step_index,
        "workflow_phase": phase,
        "workflow_source_task_id": task_id,
        "workflow_continuation": True,
        "priority_class": "workflow_continue",
        # The advance task is workflow-aware for ownership and priority, but it
        # must never recursively schedule another advance task for itself.
        "workflow_hook_disabled": True,
    }
    try:
        advance_task_id = task_manager.submit(
            "workflow_advance",
            registered.fn,
            payload,
            task_context=advance_context,
            pass_task_id=True,
        )
    except Exception:
        _release_terminal_hook(task_id, marker)
        logger.exception("failed to enqueue workflow advance for task %s", task_id)
        return ""

    _record_advance_task_id(task_id, marker, str(advance_task_id or ""))
    return str(advance_task_id or "")


def ensure_workflow_terminal_advance(
    task_manager: Any,
    task_info: Any,
    *,
    retry_after_seconds: float = 30.0,
    active_timeout_seconds: float = _ADVANCE_ACTIVE_TIMEOUT_SECONDS,
) -> str:
    """Idempotently enqueue, and recover the terminal-hook crash window.

    The normal completion hook claims a durable marker before queue submit.  A
    process can die in the tiny interval after that claim and leave no usable
    advance task.  The reconciler calls this helper: active advance tasks are
    never duplicated, while a stale marker with a missing/terminal advance is
    released and claimed again.
    """

    enqueued = enqueue_workflow_terminal_advance(task_manager, task_info)
    if enqueued:
        return enqueued
    if task_info is None:
        return ""
    task_id = str(getattr(task_info, "task_id", "") or "").strip()
    if not task_id:
        return ""
    stale = _stale_terminal_hook(
        task_manager,
        task_id,
        retry_after_seconds,
        active_timeout_seconds,
    )
    if stale is None:
        return ""
    _release_terminal_hook(task_id, stale)
    return enqueue_workflow_terminal_advance(task_manager, task_info)


def _stale_terminal_hook(
    task_manager: Any,
    task_id: str,
    retry_after_seconds: float,
    active_timeout_seconds: float,
) -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT context_json FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    if row is None:
        return None
    context = _decode_context(row["context_json"])
    marker = str(context.get(_HOOK_MARKER) or "").strip()
    if not marker or _age_seconds(marker) < max(float(retry_after_seconds), 1.0):
        return None
    advance_task_id = str(context.get(_HOOK_ADVANCE_TASK_ID) or "").strip()
    if not advance_task_id:
        return marker
    advance = task_manager.get(advance_task_id)
    status_obj = getattr(advance, "status", "") if advance is not None else ""
    status = str(getattr(status_obj, "value", status_obj) or "").strip().lower()
    if status not in _ACTIVE_STATUSES:
        return marker

    # A durable pending/running marker is normally proof that an advance is
    # in flight, but it cannot be treated as active forever.  Advance is
    # idempotent against the item's bound source task, so replacing a stuck
    # task is safe even when an old running worker later returns.
    age_value = (
        getattr(advance, "started_at", "")
        if status == "running"
        else getattr(advance, "created_at", "")
    ) or getattr(advance, "updated_at", "")
    if not age_value or _age_seconds(str(age_value)) < max(float(active_timeout_seconds), 1.0):
        return None
    if status == "pending":
        cancel = getattr(task_manager, "cancel_admin_task", None)
        if callable(cancel):
            try:
                try:
                    cancel(advance_task_id, allow_workflow=True)
                except TypeError:
                    cancel(advance_task_id)
            except (RuntimeError, ValueError):
                pass
    logger.warning(
        "replacing stuck workflow advance task: source=%s advance=%s status=%s",
        task_id,
        advance_task_id,
        status,
    )
    return marker


def _claim_terminal_hook(task_id: str, terminal_status: str) -> str | None:
    marker = _utc_now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status, context_json FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None or str(row["status"] or "").strip().lower() != terminal_status:
            return None
        context = _decode_context(row["context_json"])
        if str(context.get(_HOOK_MARKER) or "").strip():
            return None
        context[_HOOK_MARKER] = marker
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ? AND status = ?",
            (_encode_context(context), task_id, terminal_status),
        )
    return marker


def _release_terminal_hook(task_id: str, marker: str) -> None:
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT context_json FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return
        context = _decode_context(row["context_json"])
        if str(context.get(_HOOK_MARKER) or "") != marker:
            return
        context.pop(_HOOK_MARKER, None)
        context.pop(_HOOK_ADVANCE_TASK_ID, None)
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ?",
            (_encode_context(context), task_id),
        )


def _record_advance_task_id(task_id: str, marker: str, advance_task_id: str) -> None:
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT context_json FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return
        context = _decode_context(row["context_json"])
        if str(context.get(_HOOK_MARKER) or "") != marker:
            return
        context[_HOOK_ADVANCE_TASK_ID] = advance_task_id
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ?",
            (_encode_context(context), task_id),
        )


def _decode_context(value: Any) -> dict[str, Any]:
    try:
        payload = json.loads(str(value or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _encode_context(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _age_seconds(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(
            (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds(),
            0.0,
        )
    except ValueError:
        return float("inf")
