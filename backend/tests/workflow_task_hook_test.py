import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.api.task_manager import TaskManager, TaskStatus
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection
from app.services import workflow_task_hook
from app.services.workflow_repository import WorkflowRepository


@register_task_handler("workflow_hook_test_success", queue_name="io")
def _workflow_hook_test_success(_task_id: str, _payload: dict) -> dict:
    return {"ok": True}


@register_task_handler("workflow_hook_test_failure", queue_name="io")
def _workflow_hook_test_failure(_task_id: str, _payload: dict) -> dict:
    raise RuntimeError("expected hook test failure")


class _CapturingTaskManager:
    def __init__(self, source_task_id: str):
        self.source_task_id = source_task_id
        self.calls: list[dict] = []
        self.task_states: dict[str, object] = {}
        self.cancelled: list[str] = []

    def submit(self, task_type, fn, payload, *, task_context, pass_task_id):
        with get_connection() as conn:
            row = conn.execute(
                "SELECT status, context_json FROM async_tasks WHERE task_id = ?",
                (self.source_task_id,),
            ).fetchone()
        assert row is not None
        assert str(row["status"]) in {"completed", "failed"}
        assert "workflow_terminal_hook_enqueued_at" in str(row["context_json"])
        self.calls.append(
            {
                "task_type": task_type,
                "fn": fn,
                "payload": payload,
                "task_context": task_context,
                "pass_task_id": pass_task_id,
            }
        )
        return "advance-task-1"

    def get(self, task_id: str):
        status = self.task_states.get(task_id)
        if status is None:
            return None
        return status if isinstance(status, SimpleNamespace) else SimpleNamespace(status=status)

    def cancel_admin_task(self, task_id: str):
        self.cancelled.append(task_id)
        return None


def _task_manager(tmp_path, monkeypatch) -> TaskManager:
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    return TaskManager()


def _source_task(tm: TaskManager, *, workflow: bool = True) -> str:
    context = {"user_id": "user-a", "project_name": "project-a", "step_key": "step2_tts"}
    if workflow:
        context.update(
            {
                "workflow_id": "run-a",
                "workflow_item_id": "item-a",
                "workflow_step_index": 2,
                "workflow_phase": "tts",
            }
        )
    return tm.submit(
        "workflow_hook_test_success",
        _workflow_hook_test_success,
        {},
        task_context=context,
        pass_task_id=True,
    )


def test_non_workflow_terminal_task_is_noop(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm, workflow=False)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})
    capture = _CapturingTaskManager(task_id)

    assert workflow_task_hook.enqueue_workflow_terminal_advance(capture, tm.get(task_id)) == ""
    assert capture.calls == []


def test_completed_workflow_task_enqueues_once_after_terminal_persist(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})
    capture = _CapturingTaskManager(task_id)
    sentinel = object()
    monkeypatch.setattr(workflow_task_hook, "get_registered_task", lambda name: SimpleNamespace(fn=sentinel))

    first = workflow_task_hook.enqueue_workflow_terminal_advance(capture, tm.get(task_id))
    second = workflow_task_hook.enqueue_workflow_terminal_advance(capture, tm.get(task_id))

    assert first == "advance-task-1"
    assert second == ""
    assert len(capture.calls) == 1
    assert capture.calls[0]["task_type"] == "workflow_advance"
    assert capture.calls[0]["fn"] is sentinel
    assert capture.calls[0]["payload"]["source_task_status"] == "completed"
    assert capture.calls[0]["task_context"]["workflow_hook_disabled"] is True


def test_failed_workflow_task_enqueues_advance(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    tm._update_task(task_id, status=TaskStatus.FAILED, error="boom")
    capture = _CapturingTaskManager(task_id)
    monkeypatch.setattr(workflow_task_hook, "get_registered_task", lambda name: SimpleNamespace(fn=object()))

    assert workflow_task_hook.enqueue_workflow_terminal_advance(capture, tm.get(task_id)) == "advance-task-1"
    assert capture.calls[0]["payload"]["source_task_status"] == "failed"


def test_advance_task_never_recurses(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    info = tm.get(task_id)
    info.task_type = "workflow_advance"
    info.context["workflow_hook_disabled"] = True
    tm._persist_task(info)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={})
    capture = _CapturingTaskManager(task_id)

    assert workflow_task_hook.enqueue_workflow_terminal_advance(capture, tm.get(task_id)) == ""
    assert capture.calls == []


def test_execute_claimed_calls_hook_for_success_and_failure(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    repository = WorkflowRepository()
    run = repository.create_run(
        "user-a",
        run_id="run-a",
        name="hook ownership",
        preset_snapshot={"steps": {}},
        items=[
            {"item_id": "item-a", "project_name": "project-a", "copy_text": "a"},
            {"item_id": "item-b", "project_name": "project-b", "copy_text": "b"},
        ],
    )
    seen: list[tuple[str, str]] = []

    def capture_terminal(_tm, info):
        with get_connection() as conn:
            row = conn.execute("SELECT status FROM async_tasks WHERE task_id = ?", (info.task_id,)).fetchone()
        seen.append((info.task_id, str(row["status"])))
        return "advance"

    monkeypatch.setattr(workflow_task_hook, "enqueue_workflow_terminal_advance", capture_terminal)

    success_id = tm.submit(
        "workflow_hook_test_success",
        _workflow_hook_test_success,
        {},
        task_context={
            "user_id": "user-a",
            "project_name": "project-a",
            "workflow_id": "run-a",
            "workflow_item_id": "item-a",
        },
        pass_task_id=True,
    )
    failure_id = tm.submit(
        "workflow_hook_test_failure",
        _workflow_hook_test_failure,
        {},
        task_context={
            "user_id": "user-a",
            "project_name": "project-b",
            "workflow_id": "run-a",
            "workflow_item_id": "item-b",
        },
        pass_task_id=True,
    )
    for item, task_id in zip(run["items"], (success_id, failure_id), strict=True):
        assert repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("pending",),
            status="running",
            current_task_id=task_id,
        ) is not None
    tm.execute_claimed(tm.claim_next(["io"], "worker-success"))
    tm.execute_claimed(tm.claim_next(["io"], "worker-failure"))

    assert seen == [(success_id, "completed"), (failure_id, "failed")]


def test_reconciler_recovers_stale_claim_without_advance(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})
    stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT context_json FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        context = json.loads(str(row["context_json"]))
        context["workflow_terminal_hook_enqueued_at"] = stale
        context.pop("workflow_advance_task_id", None)
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ?",
            (json.dumps(context, ensure_ascii=False), task_id),
        )
    capture = _CapturingTaskManager(task_id)
    monkeypatch.setattr(workflow_task_hook, "get_registered_task", lambda name: SimpleNamespace(fn=object()))

    result = workflow_task_hook.ensure_workflow_terminal_advance(
        capture,
        tm.get(task_id),
        retry_after_seconds=1,
    )

    assert result == "advance-task-1"
    assert len(capture.calls) == 1


def test_reconciler_does_not_duplicate_active_advance(tmp_path, monkeypatch):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})
    stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT context_json FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        context = json.loads(str(row["context_json"]))
        context["workflow_terminal_hook_enqueued_at"] = stale
        context["workflow_advance_task_id"] = "advance-pending"
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ?",
            (json.dumps(context, ensure_ascii=False), task_id),
        )
    capture = _CapturingTaskManager(task_id)
    capture.task_states["advance-pending"] = "pending"

    result = workflow_task_hook.ensure_workflow_terminal_advance(
        capture,
        tm.get(task_id),
        retry_after_seconds=1,
    )

    assert result == ""
    assert capture.calls == []


@pytest.mark.parametrize("advance_status", ["pending", "running"])
def test_reconciler_replaces_stuck_active_advance(
    tmp_path,
    monkeypatch,
    advance_status: str,
):
    tm = _task_manager(tmp_path, monkeypatch)
    task_id = _source_task(tm)
    tm._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})
    stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    with get_connection() as conn:
        row = conn.execute("SELECT context_json FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        context = json.loads(str(row["context_json"]))
        context["workflow_terminal_hook_enqueued_at"] = stale
        context["workflow_advance_task_id"] = "advance-stuck"
        conn.execute(
            "UPDATE async_tasks SET context_json = ? WHERE task_id = ?",
            (json.dumps(context, ensure_ascii=False), task_id),
        )
    capture = _CapturingTaskManager(task_id)
    capture.task_states["advance-stuck"] = SimpleNamespace(
        status=advance_status,
        created_at=stale,
        started_at=stale if advance_status == "running" else "",
        updated_at=stale,
    )
    monkeypatch.setattr(workflow_task_hook, "get_registered_task", lambda name: SimpleNamespace(fn=object()))

    result = workflow_task_hook.ensure_workflow_terminal_advance(
        capture,
        tm.get(task_id),
        retry_after_seconds=1,
        active_timeout_seconds=1,
    )

    assert result == "advance-task-1"
    assert len(capture.calls) == 1
    assert capture.cancelled == (["advance-stuck"] if advance_status == "pending" else [])
