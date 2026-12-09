"""Trusted write ownership for batch-controlled projects.

HTTP callers cannot set this context.  TaskManager installs it from persisted
task metadata while a registered handler runs; the workflow orchestrator uses
the explicit context manager for its own short state writes.  ProjectService
is therefore able to enforce ownership without changing Step2-7 handlers.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator


@dataclass(frozen=True)
class WorkflowWriteContext:
    item_id: str = ""
    task_id: str = ""
    # A task id survives lease recovery.  The worker/attempt pair is the
    # durable claim token that fences a resumed stale handler from side effects.
    worker_id: str = ""
    attempts: int = 0
    expected_version: int | None = None
    project_name: str = ""
    user_id: str = ""
    allow_status_change: bool = False


_workflow_write_context: ContextVar[WorkflowWriteContext | None] = ContextVar(
    "workflow_write_context",
    default=None,
)


def get_workflow_write_context() -> WorkflowWriteContext | None:
    return _workflow_write_context.get()


@contextmanager
def workflow_write_context(
    *,
    item_id: str,
    task_id: str = "",
    worker_id: str = "",
    attempts: int = 0,
    expected_version: int | None = None,
    project_name: str = "",
    user_id: str = "",
    allow_status_change: bool = False,
) -> Iterator[WorkflowWriteContext]:
    value = WorkflowWriteContext(
        item_id=str(item_id or "").strip(),
        task_id=str(task_id or "").strip(),
        worker_id=str(worker_id or "").strip(),
        attempts=int(attempts or 0),
        expected_version=expected_version,
        project_name=str(project_name or "").strip(),
        user_id=str(user_id or "").strip(),
        allow_status_change=bool(allow_status_change),
    )
    token = _workflow_write_context.set(value)
    try:
        yield value
    finally:
        _workflow_write_context.reset(token)
