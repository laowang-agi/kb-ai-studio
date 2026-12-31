"""Priority policy for database-backed product tasks."""

from __future__ import annotations

import os
from typing import Any


def resolve_task_priority(context: dict[str, Any]) -> int:
    """Resolve queue priority from explicit or workflow scheduling context.

    Higher priority tasks are claimed first by workers. Existing callers can
    keep passing ``priority`` directly. New full-workflow callers should pass a
    stable ``workflow_id`` and mark downstream steps as continuations.
    """

    if context.get("priority") is not None:
        try:
            return int(context.get("priority") or 0)
        except (TypeError, ValueError):
            return _env_int("APP_TASK_DEFAULT_PRIORITY", 100)

    priority_class = str(context.get("priority_class") or context.get("task_priority_class") or "").strip().lower()
    if priority_class in {"manual", "interactive", "single", "user"}:
        return _env_int("APP_TASK_INTERACTIVE_PRIORITY", 100)
    if priority_class in {"workflow_start", "full_workflow_start"}:
        return _env_int("APP_TASK_WORKFLOW_START_PRIORITY", 0)
    if priority_class in {"workflow_continue", "workflow_continuation", "full_workflow_continue"}:
        return _workflow_continuation_priority(context)
    if priority_class in {"background", "batch", "low"}:
        return _env_int("APP_TASK_BACKGROUND_PRIORITY", -50)

    if _has_workflow_context(context):
        if _is_workflow_continuation(context):
            return _workflow_continuation_priority(context)
        return _env_int("APP_TASK_WORKFLOW_START_PRIORITY", 0)

    return _env_int("APP_TASK_DEFAULT_PRIORITY", 100)


def is_workflow_continuation_context(context: dict[str, Any]) -> bool:
    """Return whether a task should be treated as a workflow continuation."""

    return _has_workflow_context(context) and _is_workflow_continuation(context)


def _has_workflow_context(context: dict[str, Any]) -> bool:
    return bool(
        str(
            context.get("workflow_id")
            or context.get("workflow_task_id")
            or context.get("parent_task_id")
            or ""
        ).strip()
    )


def _is_workflow_continuation(context: dict[str, Any]) -> bool:
    if _truthy(context.get("workflow_continuation")) or _truthy(context.get("workflow_continue")):
        return True

    raw_index = (
        context.get("workflow_step_index")
        if context.get("workflow_step_index") is not None
        else context.get("workflow_stage_index")
    )
    if raw_index is None:
        return False
    try:
        return int(raw_index) > 0
    except (TypeError, ValueError):
        return False


def _workflow_continuation_priority(context: dict[str, Any]) -> int:
    base = _env_int("APP_TASK_WORKFLOW_CONTINUATION_PRIORITY", 50)
    step_weight = _env_int("APP_TASK_WORKFLOW_STEP_PRIORITY_WEIGHT", 1)
    index = _workflow_step_index(context)
    if index <= 0:
        return base
    return base + index * step_weight


def _workflow_step_index(context: dict[str, Any]) -> int:
    raw_index = (
        context.get("workflow_step_index")
        if context.get("workflow_step_index") is not None
        else context.get("workflow_stage_index")
    )
    try:
        return max(int(raw_index), 0)
    except (TypeError, ValueError):
        return 0


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default
