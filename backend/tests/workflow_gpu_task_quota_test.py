from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import app.core.local_db as local_db
from app.api.task_manager import (
    MAX_PENDING_WORKFLOW_GPU_TASKS,
    TaskManager,
    WorkflowGpuTaskQuotaExceeded,
)
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection


@register_task_handler("workflow_gpu_quota_test_task", queue_name="gpu")
def _workflow_gpu_quota_test_task(_payload: dict) -> dict:
    return {}


@pytest.fixture()
def task_manager(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    manager = TaskManager()
    try:
        yield manager
    finally:
        manager._executor.shutdown(wait=True)  # noqa: SLF001


def _submit_batch_gpu_task(manager: TaskManager, index: int) -> str:
    return manager.submit(
        "workflow-gpu-quota-test",
        _workflow_gpu_quota_test_task,
        {"index": index},
        task_context={
            "user_id": "user-a",
            "workflow_id": "run-a",
            "workflow_item_id": f"item-{index}",
            "workflow_step_index": 3,
            "project_name": f"project-{index}",
        },
        task_id_override=f"quota{index:07d}",
    )


def _pending_batch_gpu_count(user_id: str = "user-a") -> int:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM async_tasks
            WHERE user_id = ?
              AND queue_name = 'gpu'
              AND status = 'pending'
              AND context_json LIKE '%"workflow_item_id":%'
            """,
            (user_id,),
        ).fetchone()
    return int(row["total"] or 0)


def test_atomic_gpu_admission_never_exceeds_eight_under_concurrent_submit(task_manager: TaskManager) -> None:
    for index in range(MAX_PENDING_WORKFLOW_GPU_TASKS - 1):
        _submit_batch_gpu_task(task_manager, index)

    # Race two separate writers for the eighth and final queued slot.
    barrier = threading.Barrier(2)

    def race(index: int):
        barrier.wait()
        try:
            return _submit_batch_gpu_task(task_manager, index)
        except WorkflowGpuTaskQuotaExceeded as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(race, (100, 101)))

    assert sum(isinstance(outcome, str) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, WorkflowGpuTaskQuotaExceeded) for outcome in outcomes) == 1
    assert _pending_batch_gpu_count() == MAX_PENDING_WORKFLOW_GPU_TASKS

    rejected_index = 100 if isinstance(outcomes[0], WorkflowGpuTaskQuotaExceeded) else 101
    assert task_manager.get(f"quota{rejected_index:07d}") is None


def test_manual_gpu_task_is_not_blocked_by_full_batch_quota(task_manager: TaskManager) -> None:
    for index in range(MAX_PENDING_WORKFLOW_GPU_TASKS):
        _submit_batch_gpu_task(task_manager, index)

    manual_task_id = task_manager.submit(
        "interactive-gpu-test",
        _workflow_gpu_quota_test_task,
        {"manual": True},
        task_context={"user_id": "user-a", "priority_class": "interactive"},
        task_id_override="manualgpu001",
    )

    assert manual_task_id == "manualgpu001"
    assert _pending_batch_gpu_count() == MAX_PENDING_WORKFLOW_GPU_TASKS
    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, queue_name, context_json FROM async_tasks WHERE task_id = ?",
            (manual_task_id,),
        ).fetchone()
    assert row is not None
    assert row["status"] == "pending"
    assert row["queue_name"] == "gpu"
    assert "workflow_item_id" not in row["context_json"]


def test_batch_gpu_quota_is_scoped_per_user(task_manager: TaskManager) -> None:
    for index in range(MAX_PENDING_WORKFLOW_GPU_TASKS):
        _submit_batch_gpu_task(task_manager, index)

    task_id = task_manager.submit(
        "workflow-gpu-quota-test",
        _workflow_gpu_quota_test_task,
        {"index": 1},
        task_context={
            "user_id": "user-b",
            "workflow_id": "run-b",
            "workflow_item_id": "item-b",
            "workflow_step_index": 3,
            "project_name": "project-b",
        },
        task_id_override="userbgpu0001",
    )

    assert task_id == "userbgpu0001"
    assert _pending_batch_gpu_count("user-a") == MAX_PENDING_WORKFLOW_GPU_TASKS
    assert _pending_batch_gpu_count("user-b") == 1


def test_rejected_planned_task_id_can_be_retried_after_a_slot_opens(task_manager: TaskManager) -> None:
    for index in range(MAX_PENDING_WORKFLOW_GPU_TASKS):
        _submit_batch_gpu_task(task_manager, index)

    with pytest.raises(WorkflowGpuTaskQuotaExceeded):
        _submit_batch_gpu_task(task_manager, 200)
    assert task_manager.get("quota0000200") is None

    task_manager.cancel_admin_task("quota0000000", allow_workflow=True)
    assert _submit_batch_gpu_task(task_manager, 200) == "quota0000200"
    assert _pending_batch_gpu_count() == MAX_PENDING_WORKFLOW_GPU_TASKS


def test_running_work_does_not_consume_pending_wip_capacity(task_manager: TaskManager) -> None:
    for index in range(MAX_PENDING_WORKFLOW_GPU_TASKS):
        _submit_batch_gpu_task(task_manager, index)
    claimed = task_manager.claim_next(["gpu"], "quota-test-worker")
    assert claimed is not None
    assert claimed.status == "running"

    assert _submit_batch_gpu_task(task_manager, 300) == "quota0000300"
    assert _pending_batch_gpu_count() == MAX_PENDING_WORKFLOW_GPU_TASKS


def test_pending_limit_is_environment_configurable(task_manager: TaskManager, monkeypatch) -> None:
    monkeypatch.setenv("WORKFLOW_GPU_PENDING_LIMIT", "2")
    _submit_batch_gpu_task(task_manager, 400)
    _submit_batch_gpu_task(task_manager, 401)

    with pytest.raises(WorkflowGpuTaskQuotaExceeded) as exc_info:
        _submit_batch_gpu_task(task_manager, 402)

    assert exc_info.value.limit == 2
    assert _pending_batch_gpu_count() == 2


def test_concurrent_submit_with_same_planned_id_never_overwrites_existing_task(
    task_manager: TaskManager,
    monkeypatch,
) -> None:
    planned_task_id = "sameplanned001"
    barrier = threading.Barrier(2)
    load_lock = threading.Lock()
    load_count = 0
    original_load = task_manager._load_task  # noqa: SLF001

    def synchronized_load(task_id: str):
        nonlocal load_count
        loaded = original_load(task_id)
        with load_lock:
            load_count += 1
            should_wait = task_id == planned_task_id and load_count <= 2
        if should_wait:
            barrier.wait()
        return loaded

    monkeypatch.setattr(task_manager, "_load_task", synchronized_load)

    def submit(index: int):
        try:
            return task_manager.submit(
                "workflow-gpu-quota-test",
                _workflow_gpu_quota_test_task,
                {"index": index},
                task_context={
                    "user_id": "user-a",
                    "workflow_id": "run-a",
                    "workflow_item_id": f"same-id-item-{index}",
                    "workflow_step_index": 3,
                    "project_name": f"same-id-project-{index}",
                },
                task_id_override=planned_task_id,
            )
        except ValueError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(submit, (1, 2)))

    assert sum(outcome == planned_task_id for outcome in outcomes) == 1
    assert sum(isinstance(outcome, ValueError) for outcome in outcomes) == 1
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT task_id, context_json FROM async_tasks WHERE task_id = ?",
            (planned_task_id,),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["task_id"] == planned_task_id
    assert "workflow_item_id" in rows[0]["context_json"]
