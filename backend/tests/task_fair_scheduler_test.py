from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Callable

import pytest
from fastapi import HTTPException

import app.api.task_manager as task_manager_module
import app.core.local_db as local_db
from app.api.task_manager import TaskManager, TaskStatus
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection
from app.services.workflow_repository import MAX_ACTIVE_ITEMS_PER_USER


@register_task_handler("fair_scheduler_test_gpu", queue_name="gpu")
def _gpu_task() -> dict[str, bool]:
    return {"ok": True}


@register_task_handler("fair_scheduler_test_cpu", queue_name="cpu")
def _cpu_task() -> dict[str, bool]:
    return {"ok": True}


@register_task_handler("fair_scheduler_test_subtitle", queue_name="subtitle")
def _subtitle_task() -> dict[str, bool]:
    return {"ok": True}


@register_task_handler("fair_scheduler_test_io", queue_name="io")
def _io_task() -> dict[str, bool]:
    return {"ok": True}


@register_task_handler("fair_scheduler_test_content_safety", queue_name="content_safety")
def _content_safety_task() -> dict[str, bool]:
    return {"ok": True}


HANDLERS: dict[str, Callable[[], dict[str, bool]]] = {
    "gpu": _gpu_task,
    "cpu": _cpu_task,
    "subtitle": _subtitle_task,
    "io": _io_task,
    "content_safety": _content_safety_task,
}

QUEUE_CAPACITIES = {
    "gpu": 2,
    "cpu": 2,
    "subtitle": 2,
    "io": 4,
    "content_safety": 1,
}


@pytest.fixture()
def manager(tmp_path, monkeypatch) -> TaskManager:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_ADMISSION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_RUNTIME_EWMA_ALPHA", "0.2")
    monkeypatch.setenv("APP_TASK_FAIR_DEFAULT_COST_SECONDS", "60")
    monkeypatch.setenv("APP_TASK_FAIR_MAX_COST_SECONDS", "21600")
    monkeypatch.setenv("APP_TASK_USER_ACTIVE_LIMIT", "10000")
    monkeypatch.setenv("APP_TASK_USER_SUBMISSIONS_PER_MINUTE", "10000")
    monkeypatch.setenv("WORKFLOW_GPU_PENDING_LIMIT", "10000")
    for queue_name, capacity in QUEUE_CAPACITIES.items():
        monkeypatch.setenv(f"APP_TASK_QUEUE_CAPACITY_{queue_name.upper()}", str(capacity))
        monkeypatch.setenv(f"APP_TASK_USER_PENDING_LIMIT_{queue_name.upper()}", "10000")

    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    task_manager = TaskManager()
    try:
        yield task_manager
    finally:
        task_manager._executor.shutdown(wait=True)  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def _submit_workflow(
    manager: TaskManager,
    *,
    queue_name: str,
    user_id: str,
    index: int,
    task_id: str = "",
    task_type: str = "",
    priority: int | None = None,
    allow_duplicate: bool = True,
    extra_context: dict | None = None,
) -> str:
    context = {
        "user_id": user_id,
        "workflow_id": f"run-{user_id}",
        "workflow_item_id": f"item-{user_id}-{index}",
        "workflow_step_index": index,
        "project_name": f"project-{user_id}-{index}",
        "step_key": f"step-{index}",
        "allow_duplicate": allow_duplicate,
    }
    if priority is not None:
        context["priority"] = priority
    if extra_context:
        context.update(extra_context)
    kwargs = {"task_id_override": task_id} if task_id else {}
    return manager.submit(
        task_type or f"fair-{queue_name}",
        HANDLERS[queue_name],
        task_context=context,
        **kwargs,
    )


def _submit_manual(
    manager: TaskManager,
    *,
    queue_name: str = "gpu",
    user_id: str = "manual-user",
    index: int = 0,
    task_id: str = "",
    extra_context: dict | None = None,
) -> str:
    context = {
        "user_id": user_id,
        "priority_class": "interactive",
        "allow_duplicate": True,
        **(extra_context or {}),
    }
    kwargs = {"task_id_override": task_id} if task_id else {}
    return manager.submit(
        f"fair-manual-{queue_name}-{index}",
        HANDLERS[queue_name],
        task_context=context,
        **kwargs,
    )


def _release_without_runtime_accounting(task_id: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET status = 'completed', finished_at = updated_at,
                lease_expires_at = ''
            WHERE task_id = ?
            """,
            (task_id,),
        )


def _queue_snapshot(snapshot: dict, queue_name: str) -> dict:
    return next(queue for queue in snapshot["queues"] if queue["queue_name"] == queue_name)


def _assert_reported_positions_match_claim_order(
    manager: TaskManager,
    *,
    queue_name: str,
    task_ids: list[str],
    worker_prefix: str,
) -> tuple[list[str], list[str]]:
    states = manager.get_queue_states(
        [info for task_id in task_ids if (info := manager.get(task_id)) is not None]
    )
    positions = {task_id: states[task_id]["queue_position"] for task_id in task_ids}
    assert all(position > 0 for position in positions.values()), positions
    assert len(set(positions.values())) == len(task_ids), positions
    reported = sorted(task_ids, key=lambda task_id: positions[task_id])
    claimed = [
        manager.claim_next([queue_name], f"{worker_prefix}-{index}")
        for index in range(len(task_ids))
    ]
    actual = [task.task_id for task in claimed if task is not None]
    assert len(actual) == len(task_ids), {
        "reported": reported,
        "actual": actual,
        "positions": positions,
    }
    assert actual == reported, {
        "reported": reported,
        "actual": actual,
        "positions": positions,
    }
    return reported, actual


@pytest.mark.parametrize("queue_name,capacity", QUEUE_CAPACITIES.items())
def test_single_user_can_fill_every_real_queue_capacity(
    manager: TaskManager,
    queue_name: str,
    capacity: int,
) -> None:
    for index in range(capacity):
        _submit_workflow(
            manager,
            queue_name=queue_name,
            user_id="user-a",
            index=index,
            task_id=f"single{queue_name[:3]}{index:04d}",
        )

    claimed = [manager.claim_next([queue_name], f"{queue_name}-worker-{index}") for index in range(capacity)]

    assert manager._queue_capacity(queue_name) == capacity  # noqa: SLF001
    assert all(task is not None for task in claimed)
    assert [task.user_id for task in claimed if task is not None] == ["user-a"] * capacity


def test_two_users_receive_one_gpu_slot_each_at_capacity_two(manager: TaskManager) -> None:
    for user_id in ("user-a", "user-b"):
        for index in range(2):
            _submit_workflow(manager, queue_name="gpu", user_id=user_id, index=index)

    claimed = [manager.claim_next(["gpu"], f"gpu-share-{index}") for index in range(2)]

    assert {task.user_id for task in claimed if task is not None} == {"user-a", "user-b"}


def test_late_user_gets_next_released_slot_without_preempting_running_work(manager: TaskManager) -> None:
    for index in range(4):
        _submit_workflow(manager, queue_name="gpu", user_id="user-a", index=index)
    running_a = [manager.claim_next(["gpu"], f"gpu-a-{index}") for index in range(2)]
    assert [task.user_id for task in running_a if task is not None] == ["user-a", "user-a"]

    for index in range(2):
        _submit_workflow(manager, queue_name="gpu", user_id="user-b", index=index)
    with get_connection() as conn:
        still_running = conn.execute(
            "SELECT COUNT(*) FROM async_tasks WHERE user_id = 'user-a' AND status = 'running'"
        ).fetchone()[0]
    assert still_running == 2

    _release_without_runtime_accounting(running_a[0].task_id)
    next_task = manager.claim_next(["gpu"], "gpu-after-late-arrival")

    assert next_task is not None
    assert next_task.user_id == "user-b"
    with get_connection() as conn:
        remaining_original = conn.execute(
            "SELECT status FROM async_tasks WHERE task_id = ?",
            (running_a[1].task_id,),
        ).fetchone()[0]
    assert remaining_original == "running"


@pytest.mark.parametrize("user_count", (1, 2, 4, 8, 16))
def test_fair_rotation_matrix_covers_every_user_twice(manager: TaskManager, user_count: int) -> None:
    expected_users = {f"matrix-user-{index:02d}" for index in range(user_count)}
    for user_index, user_id in enumerate(sorted(expected_users)):
        for round_index in range(2):
            _submit_workflow(
                manager,
                queue_name="gpu",
                user_id=user_id,
                index=round_index,
                task_id=f"matrix{user_count:02d}{user_index:03d}{round_index}",
            )

    owners: list[str] = []
    for index in range(user_count * 2):
        claimed = manager.claim_next(["gpu"], f"matrix-worker-{index}")
        assert claimed is not None
        owners.append(claimed.user_id)
        _release_without_runtime_accounting(claimed.task_id)

    assert set(owners[:user_count]) == expected_users
    assert {user_id: owners.count(user_id) for user_id in expected_users} == {
        user_id: 2 for user_id in expected_users
    }


def test_manual_task_globally_preempts_workflow_users(manager: TaskManager) -> None:
    for user_id in ("user-a", "user-b"):
        _submit_workflow(manager, queue_name="gpu", user_id=user_id, index=0, priority=99)
    manual_id = _submit_manual(manager, task_id="manualglobal001")

    claimed = manager.claim_next(["gpu"], "manual-priority-worker")

    assert claimed is not None
    assert claimed.task_id == manual_id


def test_priority_aging_eventually_promotes_old_workflow_task_within_user(manager: TaskManager, monkeypatch) -> None:
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_INTERVAL_SECONDS", "300")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_INCREMENT", "10")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_MAX_BOOST", "200")
    old_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="user-a",
        index=0,
        priority=-50,
        task_id="agingold0001",
    )
    recent_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="user-a",
        index=1,
        priority=100,
        task_id="agingnew0001",
    )
    old_created_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET created_at = ?, updated_at = ? WHERE task_id = ?",
            (old_created_at, old_created_at, old_id),
        )

    claimed = manager.claim_next(["gpu"], "aging-worker")

    assert claimed is not None
    assert claimed.task_id == old_id
    assert claimed.task_id != recent_id
    assert claimed.effective_priority > 100


def test_duration_weighted_virtual_runtime_favors_shorter_user(manager: TaskManager) -> None:
    now = TaskManager._now()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO task_type_runtime_stats (
                queue_name, task_type, sample_count, total_runtime_seconds,
                ewma_runtime_seconds, min_runtime_seconds, max_runtime_seconds,
                last_runtime_seconds, updated_at
            ) VALUES ('gpu', ?, 10, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("fair-long", 1000, 100, 100, 100, 100, now),
                ("fair-short", 10, 1, 1, 1, 1, now),
            ],
        )
    for index in range(3):
        _submit_workflow(
            manager,
            queue_name="gpu",
            user_id="user-long",
            index=index,
            task_type="fair-long",
        )
        _submit_workflow(
            manager,
            queue_name="gpu",
            user_id="user-short",
            index=index,
            task_type="fair-short",
        )

    first = manager.claim_next(["gpu"], "weighted-0")
    second = manager.claim_next(["gpu"], "weighted-1")
    third = manager.claim_next(["gpu"], "weighted-2")

    assert first is not None and second is not None and third is not None
    assert {first.user_id, second.user_id} == {"user-long", "user-short"}
    assert third.user_id == "user-short"


def test_sixty_four_parallel_claims_are_atomic_and_unique(manager: TaskManager) -> None:
    for index in range(128):
        _submit_workflow(
            manager,
            queue_name="gpu",
            user_id=f"claim-user-{index % 16:02d}",
            index=index,
        )

    with ThreadPoolExecutor(max_workers=64) as executor:
        futures = [executor.submit(manager.claim_next, ["gpu"], f"atomic-{index}") for index in range(64)]
        claimed = [future.result() for future in as_completed(futures)]

    task_ids = [task.task_id for task in claimed if task is not None]
    assert len(task_ids) == 64
    assert len(set(task_ids)) == 64


def test_thirty_two_explicit_idempotent_submissions_collapse_to_one(manager: TaskManager) -> None:
    def submit(index: int) -> str:
        return manager.submit(
            "fair-idempotent",
            _io_task,
            task_context={
                "user_id": "idempotent-user",
                "idempotency_key": "same-visible-add-request",
                "sequence": index,
            },
        )

    with ThreadPoolExecutor(max_workers=32) as executor:
        task_ids = list(executor.map(submit, range(32)))

    assert len(set(task_ids)) == 1
    with get_connection() as conn:
        row_count = conn.execute(
            "SELECT COUNT(*) FROM async_tasks WHERE user_id = 'idempotent-user'"
        ).fetchone()[0]
    assert row_count == 1


def test_task_id_override_never_returns_another_id_due_to_idempotency(manager: TaskManager) -> None:
    first_id = manager.submit(
        "fair-reserved-id",
        _io_task,
        task_context={"user_id": "reserved-user", "idempotency_key": "reserved-key"},
        task_id_override="reservedtask001",
    )
    assert first_id == "reservedtask001"

    try:
        second_result = manager.submit(
            "fair-reserved-id",
            _io_task,
            task_context={"user_id": "reserved-user", "idempotency_key": "reserved-key"},
            task_id_override="reservedtask002",
        )
    except (HTTPException, ValueError):
        second_result = ""

    assert second_result in {"", "reservedtask002"}
    assert second_result != first_id


def test_allow_duplicate_supports_legitimate_parallel_tasks(manager: TaskManager) -> None:
    task_ids = {
        manager.submit(
            "fair-parallel",
            _io_task,
            task_context={
                "user_id": "parallel-user",
                "project_name": "same-project",
                "step_key": "same-step",
                "allow_duplicate": True,
            },
        )
        for _ in range(16)
    }

    assert len(task_ids) == 16


def test_same_project_step_without_explicit_key_remains_independent(manager: TaskManager) -> None:
    task_ids = {
        manager.submit(
            "fair-same-project-step",
            _io_task,
            task_context={
                "user_id": "same-step-user",
                "project_name": "same-project",
                "step_key": "same-step",
            },
        )
        for _ in range(8)
    }

    assert len(task_ids) == 8


def test_external_rate_limit_is_atomic_but_workflow_continuations_are_exempt(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_USER_SUBMISSIONS_PER_MINUTE", "5")

    def submit_external(index: int):
        try:
            return manager.submit(
                "fair-rate-external",
                _io_task,
                task_context={"user_id": "rate-user", "allow_duplicate": True, "sequence": index},
            )
        except HTTPException as exc:
            return exc

    with ThreadPoolExecutor(max_workers=20) as executor:
        outcomes = list(executor.map(submit_external, range(20)))

    accepted = [outcome for outcome in outcomes if isinstance(outcome, str)]
    rejected = [outcome for outcome in outcomes if isinstance(outcome, HTTPException)]
    assert len(accepted) == 5
    assert len(set(accepted)) == 5
    assert len(rejected) == 15
    assert all(error.status_code == 429 for error in rejected)

    implicit_internal = [
        _submit_workflow(
            manager,
            queue_name="io",
            user_id="rate-user",
            index=100 + index,
            task_id=f"rateimplicit{index:02d}",
        )
        for index in range(3)
    ]
    explicit_internal = manager.submit(
        "fair-rate-internal",
        _io_task,
        task_context={"user_id": "rate-user", "allow_duplicate": True},
        internal_continuation=True,
        task_id_override="rateexplicit001",
    )
    assert len(set(implicit_internal)) == 3
    assert explicit_internal == "rateexplicit001"

    with pytest.raises(HTTPException) as external_error:
        manager.submit(
            "fair-rate-external-after",
            _io_task,
            task_context={"user_id": "rate-user", "allow_duplicate": True},
        )
    assert external_error.value.status_code == 429


def test_pending_limit_is_atomic_and_scoped_per_user(manager: TaskManager, monkeypatch) -> None:
    monkeypatch.setenv("APP_TASK_USER_PENDING_LIMIT_GPU", "3")
    for user_id in ("pending-user-a", "pending-user-b"):
        for index in range(3):
            _submit_manual(manager, queue_name="gpu", user_id=user_id, index=index)

    with pytest.raises(HTTPException) as error:
        _submit_manual(manager, queue_name="gpu", user_id="pending-user-a", index=99)

    assert error.value.status_code == 429
    assert error.value.headers == {"Retry-After": "60"}
    with get_connection() as conn:
        counts = {
            row["user_id"]: int(row["total"])
            for row in conn.execute(
                """
                SELECT user_id, COUNT(*) AS total
                FROM async_tasks
                WHERE user_id IN ('pending-user-a', 'pending-user-b')
                GROUP BY user_id
                """
            ).fetchall()
        }
    assert counts == {"pending-user-a": 3, "pending-user-b": 3}


def test_scheduler_snapshot_reports_real_capacity_waits_and_fairness(manager: TaskManager, monkeypatch) -> None:
    now_dt = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)
    now = now_dt.isoformat()
    a_id = _submit_workflow(manager, queue_name="gpu", user_id="snapshot-user-a", index=0)
    b_id = _submit_workflow(manager, queue_name="gpu", user_id="snapshot-user-b", index=0)
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET created_at = ?, updated_at = ? WHERE task_id = ?",
            ((now_dt - timedelta(seconds=10)).isoformat(), (now_dt - timedelta(seconds=10)).isoformat(), a_id),
        )
        conn.execute(
            "UPDATE async_tasks SET created_at = ?, updated_at = ? WHERE task_id = ?",
            ((now_dt - timedelta(seconds=30)).isoformat(), (now_dt - timedelta(seconds=30)).isoformat(), b_id),
        )
    monkeypatch.setattr(manager, "_now", lambda: now)
    monkeypatch.setattr(
        manager,
        "_now_plus_seconds",
        lambda seconds: (now_dt + timedelta(seconds=seconds)).isoformat(),
    )
    monkeypatch.setattr(
        TaskManager,
        "_now_minus_seconds",
        staticmethod(lambda seconds: (now_dt - timedelta(seconds=seconds)).isoformat()),
    )

    assert manager.claim_next(["gpu"], "snapshot-worker-a") is not None
    assert manager.claim_next(["gpu"], "snapshot-worker-b") is not None
    snapshot = manager.scheduler_snapshot()
    gpu = _queue_snapshot(snapshot, "gpu")

    assert snapshot["workflow_active_item_limit"] == MAX_ACTIVE_ITEMS_PER_USER
    assert snapshot["workflow_gpu_pending_limit"] == task_manager_module.get_workflow_gpu_pending_limit()
    assert gpu["capacity"] == 2
    assert gpu["active_users"] == 2
    assert gpu["running"] == 2
    assert gpu["fair_share"] == 1
    assert gpu["jain_fairness_index"] == pytest.approx(1.0)
    assert gpu["wait_p50_seconds"] == pytest.approx(20.0)
    assert gpu["wait_p95_seconds"] == pytest.approx(29.0)


def test_retry_ledger_counts_each_claim_once_and_excludes_requeue_gap(manager: TaskManager, monkeypatch) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_DEFAULT_COST_SECONDS", "10")
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="retry-user",
        index=0,
        task_id="retrylegder001",
        extra_context={"max_attempts": 2},
    )
    first_start = datetime(2026, 7, 16, 1, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(manager, "_now", lambda: first_start.isoformat())
    first_claim = manager.claim_next(["gpu"], "retry-worker-1")
    assert first_claim is not None and first_claim.task_id == task_id

    lease_expiry = first_start + timedelta(seconds=10)
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            (lease_expiry.isoformat(), task_id),
        )

    second_start = first_start + timedelta(seconds=20)
    monkeypatch.setattr(manager, "_now", lambda: second_start.isoformat())
    second_claim = manager.claim_next(["gpu"], "retry-worker-2")
    assert second_claim is not None and second_claim.task_id == task_id
    assert second_claim.attempts == 2

    finished = second_start + timedelta(seconds=5)
    monkeypatch.setattr(manager, "_now", lambda: finished.isoformat())
    manager._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})  # noqa: SLF001
    with get_connection() as conn:
        first_ledger = dict(
            conn.execute(
                """
                SELECT virtual_runtime, claimed_count, completed_count
                FROM task_queue_user_state
                WHERE queue_name = 'gpu' AND user_id = 'retry-user'
                """
            ).fetchone()
        )

    # The expired attempt contributes its ten-second lease/estimate and the
    # successful attempt contributes five seconds. The ten-second requeue gap
    # is not service time, and the final correction must not add both attempts
    # a second time.
    assert first_ledger["virtual_runtime"] == pytest.approx(15.0, abs=0.01)
    assert first_ledger["claimed_count"] == 2
    assert first_ledger["completed_count"] == 1

    manager._update_task(task_id, status=TaskStatus.COMPLETED, result={"ok": True})  # noqa: SLF001
    with get_connection() as conn:
        second_ledger = dict(
            conn.execute(
                """
                SELECT virtual_runtime, claimed_count, completed_count
                FROM task_queue_user_state
                WHERE queue_name = 'gpu' AND user_id = 'retry-user'
                """
            ).fetchone()
        )
    assert second_ledger == first_ledger


def test_pre_execution_worker_failure_requeues_exact_claim_without_lease_wait(
    manager: TaskManager,
) -> None:
    task_id = _submit_manual(
        manager,
        task_id="prerelease-retry-001",
        extra_context={"max_attempts": 2},
    )
    claimed = manager.claim_next(["gpu"], "gpu-0-release-failed:1")
    assert claimed is not None and claimed.task_id == task_id

    assert manager.recover_claim_before_execution_failure(
        claimed,
        RuntimeError("model release failed"),
    ) is True

    pending = manager.get(task_id)
    assert pending is not None
    assert pending.status == TaskStatus.PENDING
    assert pending.worker_id == ""
    assert pending.attempts == 1
    assert pending.lease_expires_at == ""
    assert pending.fair_claim_started_at == ""
    replacement = manager.claim_next(["gpu"], "gpu-0-replacement:1")
    assert replacement is not None and replacement.task_id == task_id
    assert replacement.attempts == 2


def test_pre_execution_worker_failure_exhausts_exact_claim_immediately(
    manager: TaskManager,
) -> None:
    task_id = _submit_manual(
        manager,
        task_id="prerelease-failed-001",
        extra_context={"max_attempts": 1},
    )
    claimed = manager.claim_next(["gpu"], "gpu-0-release-failed:1")
    assert claimed is not None and claimed.task_id == task_id

    assert manager.recover_claim_before_execution_failure(
        claimed,
        RuntimeError("model release failed"),
    ) is True

    failed = manager.get(task_id)
    assert failed is not None
    assert failed.status == TaskStatus.FAILED
    assert failed.worker_id == claimed.worker_id
    assert failed.attempts == 1
    assert failed.lease_expires_at == ""
    assert failed.context["error_code"] == "GPU_WORKER_RELEASE_FAILED"


def test_queue_positions_match_claim_order_with_different_virtual_runtimes(
    manager: TaskManager,
) -> None:
    older_high_vruntime = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-vruntime-a",
        index=0,
        task_id="positionvrta001",
    )
    newer_low_vruntime = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-vruntime-b",
        index=0,
        task_id="positionvrtb001",
    )
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE task_queue_user_state
            SET virtual_runtime = CASE user_id
                WHEN 'position-vruntime-a' THEN 600
                WHEN 'position-vruntime-b' THEN 0
                ELSE virtual_runtime
            END
            WHERE queue_name = 'gpu'
              AND user_id IN ('position-vruntime-a', 'position-vruntime-b')
            """
        )

    reported, actual = _assert_reported_positions_match_claim_order(
        manager,
        queue_name="gpu",
        task_ids=[older_high_vruntime, newer_low_vruntime],
        worker_prefix="position-vruntime-worker",
    )

    assert reported == actual == [newer_low_vruntime, older_high_vruntime]


def test_queue_positions_match_dynamic_share_with_an_existing_running_slot(
    manager: TaskManager,
) -> None:
    occupied = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-share-a",
        index=0,
        task_id="positionshare000",
    )
    first_claim = manager.claim_next(["gpu"], "position-share-occupied")
    assert first_claim is not None and first_claim.task_id == occupied

    same_user_waiting = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-share-a",
        index=1,
        task_id="positionsharea01",
    )
    other_user_waiting = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-share-b",
        index=0,
        task_id="positionshareb01",
    )

    states = manager.get_queue_states(
        [manager.get(same_user_waiting), manager.get(other_user_waiting)]
    )
    assert states[other_user_waiting] == {"queue_position": 2, "queue_ahead": 1}
    assert states[same_user_waiting] == {"queue_position": 3, "queue_ahead": 2}

    reported, actual = _assert_reported_positions_match_claim_order(
        manager,
        queue_name="gpu",
        task_ids=[same_user_waiting, other_user_waiting],
        worker_prefix="position-share-worker",
    )

    assert reported == actual == [other_user_waiting, same_user_waiting]


def test_queue_positions_match_aging_and_manual_global_priority(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_INTERVAL_SECONDS", "300")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_INCREMENT", "10")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_MAX_BOOST", "200")
    aged_workflow = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-aging-user",
        index=0,
        priority=-50,
        task_id="positionaged001",
    )
    fresh_workflow = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="position-aging-user",
        index=1,
        priority=99,
        task_id="positionfresh01",
    )
    aged_created_at = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET created_at = ?, updated_at = ? WHERE task_id = ?",
            (aged_created_at, aged_created_at, aged_workflow),
        )
    manual = _submit_manual(manager, task_id="positionmanual1")

    reported, actual = _assert_reported_positions_match_claim_order(
        manager,
        queue_name="gpu",
        task_ids=[aged_workflow, fresh_workflow, manual],
        worker_prefix="position-aging-worker",
    )

    assert reported == actual == [aged_workflow, manual, fresh_workflow]


def test_queue_position_replays_expired_lease_before_waiting_task(
    manager: TaskManager,
) -> None:
    expired = _submit_manual(
        manager,
        user_id="position-expired-user",
        index=0,
        task_id="positionexpire1",
        extra_context={"max_attempts": 2},
    )
    first_claim = manager.claim_next(["gpu"], "position-expired-first")
    assert first_claim is not None and first_claim.task_id == expired
    waiting = _submit_manual(
        manager,
        user_id="position-expired-user",
        index=1,
        task_id="positionwaiting1",
    )
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET lease_expires_at = '2000-01-01T00:00:00+00:00'
            WHERE task_id = ?
            """,
            (expired,),
        )

    assert manager.get_queue_state(manager.get(waiting)) == {
        "queue_position": 2,
        "queue_ahead": 1,
    }
    retried = manager.claim_next(["gpu"], "position-expired-retry")
    assert retried is not None and retried.task_id == expired
    manager._update_task(expired, status=TaskStatus.COMPLETED, result={"ok": True})  # noqa: SLF001
    assert manager.get_queue_state(manager.get(waiting)) == {
        "queue_position": 1,
        "queue_ahead": 0,
    }
    next_claim = manager.claim_next(["gpu"], "position-expired-next")
    assert next_claim is not None and next_claim.task_id == waiting


def test_expired_worker_heartbeat_cannot_renew_the_replacement_claim(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="heartbeat-fence-user",
        index=0,
        task_id="heartbeatfence1",
        extra_context={"max_attempts": 2},
    )
    first = manager.claim_next(["gpu"], "heartbeat-worker-a")
    assert first is not None and first.task_id == task_id
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )

    replacement_manager = TaskManager()
    try:
        second = replacement_manager.claim_next(["gpu"], "heartbeat-worker-b")
        assert second is not None and second.task_id == task_id and second.attempts == 2
        with get_connection() as conn:
            replacement_lease = conn.execute(
                "SELECT lease_expires_at FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]

        assert manager._renew_task_lease(  # noqa: SLF001
            task_id,
            first.worker_id,
            first.attempts,
            600,
        ) is False
        with get_connection() as conn:
            after_stale_heartbeat = conn.execute(
                "SELECT worker_id, attempts, lease_expires_at FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        assert tuple(after_stale_heartbeat) == (
            "heartbeat-worker-b",
            2,
            replacement_lease,
        )
    finally:
        replacement_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_mixed_timezone_future_lease_is_not_mistaken_for_expired(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="timezone-lease-user",
        index=0,
        task_id="timezonelease01",
        extra_context={"max_attempts": 2},
    )
    first = manager.claim_next(["gpu"], "timezone-worker-a")
    assert first is not None
    future_utc = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            (future_utc, task_id),
        )

    assert manager.claim_next(["gpu"], "timezone-worker-b") is None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, worker_id, attempts FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    assert tuple(row) == ("running", "timezone-worker-a", 1)


def test_stale_worker_terminal_write_cannot_overwrite_retried_attempt(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="terminal-fence-user",
        index=0,
        task_id="terminalfence01",
        extra_context={"max_attempts": 2},
    )
    first = manager.claim_next(["gpu"], "terminal-worker-a")
    assert first is not None
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )

    replacement_manager = TaskManager()
    try:
        second = replacement_manager.claim_next(["gpu"], "terminal-worker-b")
        assert second is not None and second.attempts == 2

        manager._update_task(  # noqa: SLF001
            task_id,
            status=TaskStatus.COMPLETED,
            result={"worker": "stale-a"},
        )
        with get_connection() as conn:
            after_stale_completion = conn.execute(
                """
                SELECT status, worker_id, attempts, result_json
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        assert tuple(after_stale_completion) == (
            "running",
            "terminal-worker-b",
            2,
            "null",
        )

        replacement_manager._update_task(  # noqa: SLF001
            task_id,
            status=TaskStatus.COMPLETED,
            result={"worker": "current-b"},
        )
        with get_connection() as conn:
            final = conn.execute(
                """
                SELECT status, worker_id, attempts, result_json
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        assert tuple(final) == (
            "completed",
            "terminal-worker-b",
            2,
            '{"worker": "current-b"}',
        )
    finally:
        replacement_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_stale_worker_log_cannot_pollute_replacement_progress_or_events(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="log-fence-user",
        index=0,
        task_id="logfence000001",
        extra_context={"max_attempts": 2},
    )
    first = manager.claim_next(["gpu"], "log-worker-a")
    assert first is not None
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )

    replacement_manager = TaskManager()
    try:
        second = replacement_manager.claim_next(["gpu"], "log-worker-b")
        assert second is not None and second.attempts == 2
        with get_connection() as conn:
            conn.execute(
                "UPDATE async_tasks SET message = 'replacement-active' WHERE task_id = ?",
                (task_id,),
            )
            before_events = conn.execute(
                "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]

        with manager._capture_task_console_output(  # noqa: SLF001
            task_id,
            first.user_id,
            worker_id=first.worker_id,
            attempts=first.attempts,
        ):
            TaskManager.log_current_task(
                "stale-stage",
                "stale-progress",
                progress=0.9,
            )

        with get_connection() as conn:
            task_row = conn.execute(
                """
                SELECT status, worker_id, attempts, message, progress
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            after_events = conn.execute(
                "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]
        assert tuple(task_row) == (
            "running",
            "log-worker-b",
            2,
            "replacement-active",
            0.0,
        )
        assert after_events == before_events
    finally:
        replacement_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_tokenless_log_cannot_patch_running_queued_task(
    manager: TaskManager,
) -> None:
    task_id = manager.submit(
        "tokenless-queued-log-fence",
        _io_task,
        task_context={
            "user_id": "tokenless-queued-log-user",
            "allow_duplicate": True,
        },
    )
    claimed = manager.claim_next(["io"], "tokenless-queued-log-worker")
    assert claimed is not None and claimed.task_id == task_id
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET message = 'current-owner' WHERE task_id = ?",
            (task_id,),
        )
        before_events = conn.execute(
            "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]

    # A fresh process can know a task id without owning its worker attempt.
    TaskManager.log_current_task(
        "tokenless-stage",
        "tokenless-progress",
        progress=0.9,
        progress_visible=True,
        task_id=task_id,
    )

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT status, worker_id, attempts, message, progress, context_json
            FROM async_tasks WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
        after_events = conn.execute(
            "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]
    context = TaskManager._json_loads(str(row["context_json"] or "{}"), {})  # noqa: SLF001
    assert tuple(row[key] for key in ("status", "worker_id", "attempts")) == (
        "running",
        "tokenless-queued-log-worker",
        1,
    )
    assert row["message"] == "current-owner"
    assert row["progress"] == pytest.approx(0)
    assert "last_user_stage" not in context
    assert after_events == before_events


def test_tokenless_local_running_log_remains_supported(
    manager: TaskManager,
) -> None:
    handler_started = threading.Event()
    release_handler = threading.Event()

    def local_handler() -> dict[str, bool]:
        handler_started.set()
        assert release_handler.wait(timeout=10)
        return {"ok": True}

    task_id = manager.submit(
        "tokenless-local-log-compatible",
        local_handler,
        task_context={
            "user_id": "tokenless-local-log-user",
            "allow_duplicate": True,
        },
    )
    try:
        assert handler_started.wait(timeout=5)
        TaskManager.log_current_task(
            "local-stage",
            "local-progress",
            progress=0.4,
            progress_visible=True,
            task_id=task_id,
        )

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT status, handler_name, worker_id, attempts, message,
                       progress, context_json
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            event = conn.execute(
                """
                SELECT fields_json FROM async_task_events
                WHERE task_id = ? AND stage = 'local-stage'
                ORDER BY id DESC LIMIT 1
                """,
                (task_id,),
            ).fetchone()
        context = TaskManager._json_loads(str(row["context_json"] or "{}"), {})  # noqa: SLF001
        fields = TaskManager._json_loads(str(event["fields_json"] or "{}"), {})  # noqa: SLF001
        assert tuple(row[key] for key in ("status", "handler_name", "worker_id", "attempts")) == (
            "running",
            "",
            "",
            0,
        )
        assert row["message"] == "local-progress"
        assert row["progress"] == pytest.approx(0.4)
        assert context["progress_visible"] is True
        assert context["last_user_stage"] == "local-stage"
        assert fields["progress"] == pytest.approx(0.4)
    finally:
        release_handler.set()


def test_progress_update_never_regresses_a_newer_heartbeat_lease(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="progress-lease-user",
        index=0,
        task_id="progresslease01",
    )
    claimed = manager.claim_next(["gpu"], "progress-lease-worker")
    assert claimed is not None
    future_lease = "2099-01-01T00:00:00+08:00"
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            (future_lease, task_id),
        )

    manager._update_task(task_id, message="progress", progress=0.5)  # noqa: SLF001

    with get_connection() as conn:
        row = conn.execute(
            "SELECT lease_expires_at, progress FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    assert tuple(row) == (future_lease, 0.5)


def test_stale_pending_cache_cannot_requeue_a_claimed_task(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="pending-cache-fence-user",
        index=0,
        task_id="pendingcache001",
    )
    replacement_manager = TaskManager()
    try:
        claimed = replacement_manager.claim_next(["gpu"], "pending-cache-worker")
        assert claimed is not None and claimed.task_id == task_id

        persisted = manager._update_task(task_id, progress=0.4)  # noqa: SLF001

        assert persisted is False
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT status, worker_id, attempts, progress,
                       fair_cost_estimate, fair_claim_started_at
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        assert row["status"] == "running"
        assert row["worker_id"] == "pending-cache-worker"
        assert row["attempts"] == 1
        assert row["progress"] == 0
        assert row["fair_cost_estimate"] > 0
        assert row["fair_claim_started_at"]
    finally:
        replacement_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_racing_progress_cannot_steal_terminal_settlement(
    manager: TaskManager,
    monkeypatch,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="terminal-race-user",
        index=0,
        task_id="terminalrace001",
    )
    claimed = manager.claim_next(["gpu"], "terminal-race-worker")
    assert claimed is not None
    original_persist = manager._persist_task  # noqa: SLF001
    snapshots_ready = threading.Barrier(2)
    terminal_committed = threading.Event()

    def coordinated_persist(info, *, require_new=False, expected_task=None):
        snapshots_ready.wait(timeout=5)
        if info.status == TaskStatus.RUNNING:
            assert terminal_committed.wait(timeout=5)
            return original_persist(
                info,
                require_new=require_new,
                expected_task=expected_task,
            )
        try:
            return original_persist(
                info,
                require_new=require_new,
                expected_task=expected_task,
            )
        finally:
            terminal_committed.set()

    monkeypatch.setattr(manager, "_persist_task", coordinated_persist)
    with ThreadPoolExecutor(max_workers=2) as executor:
        progress_future = executor.submit(manager._update_task, task_id, progress=0.5)  # noqa: SLF001
        terminal_future = executor.submit(
            manager._update_task,  # noqa: SLF001
            task_id,
            status=TaskStatus.COMPLETED,
            result={"ok": True},
        )
        progress_result = progress_future.result(timeout=10)
        terminal_result = terminal_future.result(timeout=10)

    assert terminal_result is True
    assert progress_result is False
    with get_connection() as conn:
        task_row = conn.execute(
            """
            SELECT status, result_json, fair_cost_estimate,
                   fair_claim_started_at
            FROM async_tasks WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
        state_row = conn.execute(
            """
            SELECT completed_count FROM task_queue_user_state
            WHERE queue_name = 'gpu' AND user_id = 'terminal-race-user'
            """
        ).fetchone()
        runtime_row = conn.execute(
            """
            SELECT sample_count FROM task_type_runtime_stats
            WHERE queue_name = 'gpu' AND task_type = 'fair-gpu'
            """
        ).fetchone()
    assert tuple(task_row) == ("completed", '{"ok": true}', 0.0, "")
    assert state_row["completed_count"] == 1
    assert runtime_row["sample_count"] == 1


def test_failed_attempt_consumes_fair_time_but_not_success_runtime_samples(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="failed-runtime-user",
        index=0,
        task_id="failedruntime001",
        task_type="fair-failed-runtime",
    )
    claimed = manager.claim_next(["gpu"], "failed-runtime-worker")
    assert claimed is not None

    assert manager._update_task(  # noqa: SLF001
        task_id,
        status=TaskStatus.FAILED,
        error="expected failure",
    ) is True

    with get_connection() as conn:
        task_row = conn.execute(
            """
            SELECT fair_cost_estimate, fair_claim_started_at
            FROM async_tasks WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
        state_row = conn.execute(
            """
            SELECT completed_count, total_runtime_seconds
            FROM task_queue_user_state
            WHERE queue_name = 'gpu' AND user_id = 'failed-runtime-user'
            """
        ).fetchone()
        runtime_count = conn.execute(
            """
            SELECT COUNT(*) FROM task_type_runtime_stats
            WHERE queue_name = 'gpu' AND task_type = 'fair-failed-runtime'
            """
        ).fetchone()[0]
    assert tuple(task_row) == (0.0, "")
    assert state_row["completed_count"] == 0
    assert state_row["total_runtime_seconds"] > 0
    assert runtime_count == 0


def test_cancelled_local_pending_task_never_starts(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "local-data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "local.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "local")
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    blocker_started = threading.Event()
    release_blocker = threading.Event()
    target_ran = threading.Event()

    def blocker() -> dict[str, bool]:
        blocker_started.set()
        assert release_blocker.wait(timeout=10)
        return {"ok": True}

    def target() -> dict[str, bool]:
        target_ran.set()
        return {"ok": True}

    local_manager = TaskManager(max_workers=1)
    try:
        local_manager.submit(
            "local-blocker",
            blocker,
            task_context={"user_id": "local-cancel-user", "allow_duplicate": True},
        )
        assert blocker_started.wait(timeout=5)
        target_id = local_manager.submit(
            "local-target",
            target,
            task_context={"user_id": "local-cancel-user", "allow_duplicate": True},
        )
        cancelled = local_manager.cancel_admin_task(target_id)
        assert cancelled is not None and cancelled.status == TaskStatus.CANCELLED
        release_blocker.set()
        local_manager._executor.shutdown(wait=True)  # noqa: SLF001

        assert target_ran.is_set() is False
        with get_connection() as conn:
            row = conn.execute(
                "SELECT status, result_json FROM async_tasks WHERE task_id = ?",
                (target_id,),
            ).fetchone()
        assert tuple(row) == ("cancelled", "null")
    finally:
        release_blocker.set()
        local_manager._executor.shutdown(wait=True)  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def test_admin_operations_reject_workflow_source_tasks(manager: TaskManager) -> None:
    pending_id = _submit_workflow(
        manager,
        queue_name="io",
        user_id="workflow-admin-user",
        index=0,
        task_id="workflowadmin01",
    )
    with pytest.raises(ValueError, match="自动流水线任务"):
        manager.cancel_admin_task(pending_id)

    cancelled = manager.cancel_admin_task(pending_id, allow_workflow=True)
    assert cancelled is not None and cancelled.status == TaskStatus.CANCELLED
    with pytest.raises(ValueError, match="自动流水线任务"):
        manager.retry_admin_task(pending_id)


def test_admin_retry_rejects_an_active_explicit_idempotency_duplicate(
    manager: TaskManager,
) -> None:
    first_id = manager.submit(
        "idempotency-retry-old",
        _io_task,
        task_context={
            "user_id": "idempotency-retry-user",
            "idempotency_key": "same-request",
        },
    )
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'failed' WHERE task_id = ?",
            (first_id,),
        )
    second_id = manager.submit(
        "idempotency-retry-new",
        _io_task,
        task_context={
            "user_id": "idempotency-retry-user",
            "idempotency_key": "same-request",
        },
    )
    assert second_id != first_id

    with pytest.raises(ValueError, match="已有活动任务"):
        manager.retry_admin_task(first_id)


def test_admin_retry_clears_prior_result_and_failure_ui_metadata(
    manager: TaskManager,
) -> None:
    task_id = manager.submit(
        "retry-hygiene",
        _io_task,
        task_context={
            "user_id": "retry-hygiene-user",
            "project_name": "retry-hygiene-project",
            "allow_duplicate": True,
        },
    )
    stale_context = {
        "user_id": "retry-hygiene-user",
        "project_name": "retry-hygiene-project",
        "error_code": "OLD_ERROR",
        "failure_message": "old failure",
        "next_message": "old next action",
        "last_user_stage": "old-stage",
        "last_user_message": "old-message",
        "progress_visible": True,
        "last_worker_id": "retry-hygiene-worker",
        "last_attempts": 2,
    }
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET status = 'failed',
                worker_id = 'retry-hygiene-worker',
                attempts = 2,
                result_json = ?,
                error = 'old exception',
                progress = 0.8,
                context_json = ?
            WHERE task_id = ?
            """,
            (
                TaskManager._json_dumps({"partial": "old-result"}),  # noqa: SLF001
                TaskManager._json_dumps(stale_context),  # noqa: SLF001
                task_id,
            ),
        )

    retried = manager.retry_admin_task(task_id)
    assert retried is not None and retried.status == TaskStatus.PENDING
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT status, worker_id, attempts, result_json, error, progress,
                   context_json
            FROM async_tasks WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
    context = TaskManager._json_loads(str(row["context_json"] or "{}"), {})  # noqa: SLF001
    assert tuple(row[key] for key in ("status", "worker_id", "attempts")) == (
        "pending",
        "",
        0,
    )
    assert row["result_json"] == "null"
    assert row["error"] == ""
    assert row["progress"] == pytest.approx(0)
    for stale_key in (
        "error_code",
        "failure_message",
        "next_message",
        "last_user_stage",
        "last_user_message",
    ):
        assert stale_key not in context
    assert context["progress_visible"] is False
    assert context["project_name"] == "retry-hygiene-project"
    assert context["last_worker_id"] == "retry-hygiene-worker"
    assert context["last_attempts"] == 2


def test_tokenless_local_log_cannot_pollute_cancelled_task(
    manager: TaskManager,
) -> None:
    task_id = manager.submit(
        "cancelled-local-log-fence",
        _io_task,
        task_context={
            "user_id": "cancelled-local-log-user",
            "allow_duplicate": True,
        },
    )
    # Put the row in the post-cancel state directly.  The assertion concerns
    # log fencing, not the admin cancellation API, and this avoids a worker
    # claim in another stress test making the setup timing-dependent.
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'cancelled' WHERE task_id = ?",
            (task_id,),
        )

    with get_connection() as conn:
        before = conn.execute(
            "SELECT message, progress, context_json FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        before_events = conn.execute(
            "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]

    # Local-mode handlers have a task ContextVar but no worker/attempt token.
    with manager._capture_task_console_output(  # noqa: SLF001
        task_id,
        "cancelled-local-log-user",
    ):
        TaskManager.log_current_task(
            "late-local-stage",
            "late-local-message",
            progress=0.9,
            progress_visible=True,
        )

    with get_connection() as conn:
        after = conn.execute(
            "SELECT status, message, progress, context_json FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        after_events = conn.execute(
            "SELECT COUNT(*) FROM async_task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]
    assert after["status"] == "cancelled"
    assert after["message"] == before["message"]
    assert after["progress"] == before["progress"]
    assert after["context_json"] == before["context_json"]
    assert after_events == before_events


def test_deleted_local_pending_task_is_not_reinserted_or_executed(
    tmp_path,
    monkeypatch,
) -> None:
    """A queued local Future must not resurrect a task row deleted with its project."""

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "deleted-local-data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "deleted-local.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "local")
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    blocker_started = threading.Event()
    release_blocker = threading.Event()
    target_ran = threading.Event()

    def blocker() -> dict[str, bool]:
        blocker_started.set()
        assert release_blocker.wait(timeout=10)
        return {"ok": True}

    def target() -> dict[str, bool]:
        target_ran.set()
        return {"ok": True}

    local_manager = TaskManager(max_workers=1)
    try:
        local_manager.submit(
            "deleted-local-blocker",
            blocker,
            task_context={"user_id": "deleted-local-user", "allow_duplicate": True},
        )
        assert blocker_started.wait(timeout=5)
        target_id = local_manager.submit(
            "deleted-local-target",
            target,
            task_context={"user_id": "deleted-local-user", "allow_duplicate": True},
        )

        cancelled = local_manager.cancel_admin_task(target_id)
        assert cancelled is not None and cancelled.status == TaskStatus.CANCELLED
        with get_connection() as conn:
            conn.execute("DELETE FROM async_tasks WHERE task_id = ?", (target_id,))
        assert local_manager._load_task(target_id) is None  # noqa: SLF001

        release_blocker.set()
        local_manager._executor.shutdown(wait=True)  # noqa: SLF001

        assert target_ran.is_set() is False
        with get_connection() as conn:
            row = conn.execute(
                "SELECT status, result_json FROM async_tasks WHERE task_id = ?",
                (target_id,),
            ).fetchone()
        assert row is None
    finally:
        release_blocker.set()
        local_manager._executor.shutdown(wait=True)  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def test_terminal_update_preserves_same_attempt_direct_log_fields(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="terminal-log-merge-user",
        index=0,
        task_id="terminallogmerge1",
    )
    claimed = manager.claim_next(["gpu"], "terminal-log-merge-worker")
    assert claimed is not None and claimed.task_id == task_id

    with manager._capture_task_console_output(  # noqa: SLF001
        task_id,
        claimed.user_id,
        worker_id=claimed.worker_id,
        attempts=claimed.attempts,
    ):
        manager.log_current_task(
            "rendering",
            "latest live stage",
            progress=0.7,
            progress_visible=True,
        )

    assert manager._update_task(  # noqa: SLF001
        task_id,
        status=TaskStatus.FAILED,
        error="expected failure",
        expected_worker_id=claimed.worker_id,
        expected_attempts=claimed.attempts,
    ) is True

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT status, message, progress, context_json
            FROM async_tasks WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
    context = TaskManager._json_loads(str(row["context_json"] or "{}"), {})  # noqa: SLF001
    assert row["status"] == "failed"
    assert row["message"] == "latest live stage"
    assert row["progress"] == pytest.approx(0.7)
    assert context["progress_visible"] is True
    assert context["last_user_stage"] == "rendering"
    assert context["last_user_message"] == "latest live stage"


def test_fresh_manager_without_claim_token_cannot_patch_replacement_attempt(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="fresh-manager-fence-user",
        index=0,
        task_id="freshmanagerfence1",
        extra_context={"max_attempts": 2},
    )
    first = manager.claim_next(["gpu"], "fresh-manager-worker-a")
    assert first is not None and first.task_id == task_id
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )

    replacement_manager = TaskManager()
    fresh_manager = TaskManager()
    try:
        second = replacement_manager.claim_next(["gpu"], "fresh-manager-worker-b")
        assert second is not None and second.task_id == task_id and second.attempts == 2

        assert fresh_manager._update_task(  # noqa: SLF001
            task_id,
            status=TaskStatus.COMPLETED,
            result={"writer": "fresh-manager-without-token"},
        ) is False
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT status, worker_id, attempts, result_json
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        assert tuple(row) == ("running", "fresh-manager-worker-b", 2, "null")
    finally:
        replacement_manager._executor.shutdown(wait=True)  # noqa: SLF001
        fresh_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_current_claim_context_token_allows_cross_manager_progress_update(
    manager: TaskManager,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="context-token-user",
        index=0,
        task_id="contexttokenallow1",
    )
    claimed = manager.claim_next(["gpu"], "context-token-worker")
    assert claimed is not None and claimed.task_id == task_id

    fresh_manager = TaskManager()
    try:
        with fresh_manager._capture_task_console_output(  # noqa: SLF001
            task_id,
            claimed.user_id,
            worker_id=claimed.worker_id,
            attempts=claimed.attempts,
        ):
            persisted = fresh_manager._update_task(  # noqa: SLF001
                task_id,
                message="cross-manager progress",
                progress=0.4,
                progress_visible=True,
            )
        assert persisted is True
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT status, worker_id, attempts, message, progress
                FROM async_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        assert tuple(row) == (
            "running",
            "context-token-worker",
            1,
            "cross-manager progress",
            0.4,
        )
    finally:
        fresh_manager._executor.shutdown(wait=True)  # noqa: SLF001


def test_concurrent_structured_progress_updates_never_regress(
    manager: TaskManager,
    monkeypatch,
) -> None:
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="concurrent-progress-user",
        index=0,
        task_id="concurrentprogress1",
    )
    claimed = manager.claim_next(["gpu"], "concurrent-progress-worker")
    assert claimed is not None and claimed.task_id == task_id

    original_get_connection = task_manager_module.get_connection
    high_snapshot_read = threading.Event()
    low_begin_attempted = threading.Event()
    release_high = threading.Event()

    class CoordinatedConnection:
        def __init__(self, connection, role: str) -> None:
            self._connection = connection
            self._role = role

        def execute(self, sql, parameters=()):
            normalized_sql = " ".join(str(sql).split()).upper()
            if normalized_sql == "BEGIN IMMEDIATE" and self._role == "low":
                # Signal before SQLite blocks on the high writer's transaction.
                low_begin_attempted.set()
            cursor = self._connection.execute(sql, parameters)
            if (
                normalized_sql.startswith("SELECT * FROM ASYNC_TASKS")
                and self._role == "high"
            ):
                high_snapshot_read.set()
                assert release_high.wait(timeout=5)
            return cursor

        def __getattr__(self, name):
            return getattr(self._connection, name)

    @contextmanager
    def coordinated_get_connection():
        role = threading.current_thread().name
        with original_get_connection() as connection:
            yield CoordinatedConnection(connection, role)

    monkeypatch.setattr(task_manager_module, "get_connection", coordinated_get_connection)

    errors: list[BaseException] = []

    def write_progress(role: str, progress: float) -> None:
        try:
            with manager._capture_task_console_output(  # noqa: SLF001
                task_id,
                claimed.user_id,
                worker_id=claimed.worker_id,
                attempts=claimed.attempts,
            ):
                TaskManager.log_current_task(
                    f"{role}-stage",
                    f"{role}-progress",
                    progress=progress,
                    progress_visible=True if role == "high" else None,
                )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    high_thread = threading.Thread(target=write_progress, args=("high", 0.9), name="high")
    low_thread = threading.Thread(target=write_progress, args=("low", 0.1), name="low")
    high_thread.start()
    assert high_snapshot_read.wait(timeout=5)
    low_thread.start()
    assert low_begin_attempted.wait(timeout=5)
    release_high.set()
    high_thread.join(timeout=10)
    low_thread.join(timeout=10)

    assert high_thread.is_alive() is False
    assert low_thread.is_alive() is False
    assert errors == []
    with original_get_connection() as conn:
        row = conn.execute(
            "SELECT progress, message, context_json FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        low_event = conn.execute(
            """
            SELECT fields_json
            FROM async_task_events
            WHERE task_id = ? AND stage = 'low-stage'
            ORDER BY id DESC
            LIMIT 1
            """,
            (task_id,),
        ).fetchone()
    context = TaskManager._json_loads(str(row["context_json"] or "{}"), {})  # noqa: SLF001
    event_fields = TaskManager._json_loads(  # noqa: SLF001
        str(low_event["fields_json"] or "{}"),
        {},
    )
    assert row["progress"] == pytest.approx(0.9)
    assert row["message"] == "low-progress"
    assert context["progress_visible"] is True
    assert event_fields["progress"] == pytest.approx(0.9)


def test_large_backlog_claim_does_not_rank_every_task_in_python(
    manager: TaskManager,
    monkeypatch,
) -> None:
    """The claim write lock must only materialise compressed SQL candidates."""

    now = manager._now()  # noqa: SLF001
    rows = []
    for index in range(4096):
        user_id = f"bulk-user-{index % 16:02d}"
        rows.append(
            (
                f"bulkclaim{index:05d}",
                user_id,
                f"bulk-project-{index}",
                "step-2",
                "fair-gpu",
                "gpu",
                "fair_scheduler_test_gpu",
                50,
                3,
                f'{{"workflow_item_id":"bulk-item-{index}"}}',
                now,
                now,
            )
        )
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, priority, max_attempts,
                context_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    original_effective_priority = TaskManager._effective_priority.__func__  # noqa: SLF001
    python_rank_calls = 0

    def counted_effective_priority(cls, base_priority: int, created_at: str, current: str) -> int:
        nonlocal python_rank_calls
        python_rank_calls += 1
        return original_effective_priority(cls, base_priority, created_at, current)

    monkeypatch.setattr(
        TaskManager,
        "_effective_priority",
        classmethod(counted_effective_priority),
    )

    claimed = manager.claim_next(["gpu"], "bulk-claim-worker")

    assert claimed is not None
    assert claimed.user_id == "bulk-user-00"
    # One exact recomputation for the SQL-selected winner is expected.  This
    # bound fails if selection regresses to fetching/ranking all 4096 rows.
    assert python_rank_calls <= 2


@pytest.mark.parametrize("offset_seconds", (299.999, 300.0, 600.0, 7200.0))
@pytest.mark.parametrize("offset_aware", (False, True))
def test_sql_aging_order_matches_python_at_interval_boundaries(
    manager: TaskManager,
    offset_seconds: float,
    offset_aware: bool,
) -> None:
    now_dt = datetime(2026, 7, 16, 12, 0, 0, 123456, tzinfo=timezone(timedelta(hours=8)))
    created_dt = now_dt - timedelta(seconds=offset_seconds)
    if not offset_aware:
        created_dt = created_dt.replace(tzinfo=None)
    now = now_dt.isoformat()
    created_at = created_dt.isoformat()
    sql, sql_args = manager._effective_priority_sql(now)  # noqa: SLF001

    with get_connection() as conn:
        actual = conn.execute(
            f"SELECT {sql} AS effective_priority FROM (SELECT ? AS priority, ? AS created_at)",
            (*sql_args, -25, created_at),
        ).fetchone()["effective_priority"]

    assert actual == manager._effective_priority(-25, created_at, now)  # noqa: SLF001


def test_sql_compressed_claim_can_recover_legacy_blank_user_id(manager: TaskManager) -> None:
    now = manager._now()  # noqa: SLF001
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, priority, max_attempts,
                context_json, created_at, updated_at
            ) VALUES (?, '', 'legacy-project', 'step-2', 'fair-gpu',
                      'gpu', 'fair_scheduler_test_gpu', 50, 3,
                      '{"workflow_item_id":"legacy-item"}', ?, ?)
            """,
            ("legacyblankuser1", now, now),
        )

    claimed = manager.claim_next(["gpu"], "legacy-blank-worker")

    assert claimed is not None
    assert claimed.task_id == "legacyblankuser1"
    assert claimed.user_id == "default_user"


def test_twenty_thousand_task_queue_position_replay_stays_interactive(
    manager: TaskManager,
) -> None:
    """The 2.5-second queue drawer poll must not scan every user per task."""

    now = manager._now()  # noqa: SLF001
    rows = []
    user_count = 1000
    tasks_per_user = 20
    for user_index in range(user_count):
        user_id = f"position-user-{user_index:04d}"
        for task_index in range(tasks_per_user):
            rows.append(
                (
                    f"position{user_index:04d}{task_index:02d}",
                    user_id,
                    f"position-project-{user_index:04d}-{task_index:02d}",
                    "step-5",
                    "fair-gpu",
                    "gpu",
                    "fair_scheduler_test_gpu",
                    50,
                    3,
                    f'{{"workflow_item_id":"position-item-{user_index:04d}-{task_index:02d}"}}',
                    now,
                    now,
                )
            )
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, priority, max_attempts,
                context_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        target_rows = conn.execute(
            """
            SELECT * FROM async_tasks
            WHERE user_id = ?
            ORDER BY task_id ASC
            """,
            (f"position-user-{user_count - 1:04d}",),
        ).fetchall()
    targets = [manager._row_to_task(row) for row in target_rows]  # noqa: SLF001

    started = time.perf_counter()
    states = manager.get_queue_states(targets)
    elapsed = time.perf_counter() - started

    # With equal costs and no existing service, users rotate once per round.
    # Choosing the lexically last user forces the replay through all 20,000
    # claims, so this guards the heap path rather than only the early-stop path.
    positions = [states[target.task_id]["queue_position"] for target in targets]
    assert positions == [user_count * (round_index + 1) for round_index in range(tasks_per_user)]
    # Healthy Windows workstations run this below one second.  Keep enough CI
    # headroom for shared runners while still rejecting the old ~17 second path.
    assert elapsed < 2.0, elapsed

    cached_started = time.perf_counter()
    for _ in range(100):
        cached_states = manager.get_queue_states(targets)
        assert cached_states[targets[-1].task_id]["queue_position"] == user_count * tasks_per_user
    cached_elapsed = time.perf_counter() - cached_started
    assert cached_elapsed < 0.5, cached_elapsed


def test_queue_position_stale_missing_target_skips_full_replay(
    manager: TaskManager,
    monkeypatch,
) -> None:
    stale_task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="stale-position-user",
        index=0,
        task_id="stalepositiontarget1",
    )
    stale_info = manager.get(stale_task_id)
    assert stale_info is not None and stale_info.status == TaskStatus.PENDING
    _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="live-position-user",
        index=0,
        task_id="livepositiontarget01",
    )
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'completed' WHERE task_id = ?",
            (stale_task_id,),
        )

    replay_called = False
    original_replay = manager._fair_queue_position_snapshot  # noqa: SLF001

    def counted_replay(*args, **kwargs):
        nonlocal replay_called
        replay_called = True
        return original_replay(*args, **kwargs)

    monkeypatch.setattr(manager, "_fair_queue_position_snapshot", counted_replay)

    states = manager.get_queue_states([stale_info])

    assert states[stale_task_id] == {"queue_position": 0, "queue_ahead": 0}
    assert replay_called is False


def test_queue_position_loads_state_only_for_active_workflow_users(
    manager: TaskManager,
    monkeypatch,
) -> None:
    task_ids = [
        _submit_workflow(
            manager,
            queue_name="gpu",
            user_id=user_id,
            index=0,
            task_id=f"activestate{index:08d}",
        )
        for index, user_id in enumerate(("active-state-a", "active-state-b"))
    ]
    now = manager._now()  # noqa: SLF001
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO task_queue_user_state (
                queue_name, user_id, virtual_runtime, updated_at
            ) VALUES ('gpu', ?, ?, ?)
            ON CONFLICT(queue_name, user_id) DO UPDATE SET
                virtual_runtime = excluded.virtual_runtime,
                updated_at = excluded.updated_at
            """,
            [
                (f"historical-state-{index:05d}", float(index), now)
                for index in range(20000)
            ],
        )
        conn.execute(
            "UPDATE task_queue_user_state SET virtual_runtime = 120 WHERE queue_name = 'gpu' AND user_id = 'active-state-a'"
        )
        conn.execute(
            "UPDATE task_queue_user_state SET virtual_runtime = 0 WHERE queue_name = 'gpu' AND user_id = 'active-state-b'"
        )

    seen_state_users: set[str] = set()
    original_replay = manager._fair_queue_position_snapshot  # noqa: SLF001

    def capture_state_rows(queue_name, active_rows, state_rows, runtime_rows, **kwargs):
        seen_state_users.update(str(row["user_id"] or "") for row in state_rows)
        return original_replay(
            queue_name,
            active_rows,
            state_rows,
            runtime_rows,
            **kwargs,
        )

    monkeypatch.setattr(manager, "_fair_queue_position_snapshot", capture_state_rows)
    infos = [manager.get(task_id) for task_id in task_ids]
    states = manager.get_queue_states([info for info in infos if info is not None])

    assert seen_state_users == {"active-state-a", "active-state-b"}
    assert states[task_ids[1]]["queue_position"] < states[task_ids[0]]["queue_position"]


def test_queue_position_cache_expires_and_local_mutations_invalidate(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "0.05")
    first_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="cache-user-a",
        index=0,
        task_id="queuecachetarget001",
    )
    second_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="cache-user-b",
        index=0,
        task_id="queuecachetarget002",
    )
    infos = [manager.get(first_id), manager.get(second_id)]
    targets = [info for info in infos if info is not None]

    build_count = 0
    original_build = manager._build_queue_position_snapshot  # noqa: SLF001

    def counted_build(*args, **kwargs):
        nonlocal build_count
        build_count += 1
        return original_build(*args, **kwargs)

    monkeypatch.setattr(manager, "_build_queue_position_snapshot", counted_build)

    manager.get_queue_states(targets)
    manager.get_queue_states(targets)
    assert build_count == 1

    time.sleep(0.07)
    manager.get_queue_states(targets)
    assert build_count == 2

    third_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="cache-user-c",
        index=0,
        task_id="queuecachetarget003",
    )
    third = manager.get(third_id)
    assert third is not None
    manager.get_queue_states([*targets, third])
    assert build_count == 3

    claimed = manager.claim_next(["gpu"], "queue-cache-worker")
    assert claimed is not None
    manager.get_queue_states([*targets, third])
    assert build_count == 4

    assert manager._update_task(  # noqa: SLF001
        claimed.task_id,
        status=TaskStatus.COMPLETED,
        expected_worker_id=claimed.worker_id,
        expected_attempts=claimed.attempts,
    ) is True
    manager.get_queue_states([*targets, third])
    assert build_count == 5


def test_queue_position_cache_single_flights_concurrent_readers(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "2.5")
    task_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="singleflight-user",
        index=0,
        task_id="queuesingleflight01",
    )
    info = manager.get(task_id)
    assert info is not None

    build_count = 0
    build_count_lock = threading.Lock()
    original_build = manager._build_queue_position_snapshot  # noqa: SLF001

    def counted_build(*args, **kwargs):
        nonlocal build_count
        with build_count_lock:
            build_count += 1
        time.sleep(0.05)
        return original_build(*args, **kwargs)

    monkeypatch.setattr(manager, "_build_queue_position_snapshot", counted_build)
    start_gate = threading.Barrier(16)

    def read_position() -> int:
        start_gate.wait(timeout=5)
        return manager.get_queue_states([info])[task_id]["queue_position"]

    with ThreadPoolExecutor(max_workers=16) as pool:
        positions = list(pool.map(lambda _index: read_position(), range(16)))

    assert positions == [1] * 16
    assert build_count == 1


def test_queue_position_cache_ignores_empty_and_other_queue_claims(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "2.5")
    gpu_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="cache-isolation-gpu",
        index=0,
        task_id="queuecacheisolategpu1",
    )
    _submit_workflow(
        manager,
        queue_name="cpu",
        user_id="cache-isolation-cpu",
        index=0,
        task_id="queuecacheisolatecpu1",
    )
    gpu_info = manager.get(gpu_id)
    assert gpu_info is not None

    gpu_builds = 0
    original_build = manager._build_queue_position_snapshot  # noqa: SLF001

    def counted_build(queue_name, *args, **kwargs):
        nonlocal gpu_builds
        if queue_name == "gpu":
            gpu_builds += 1
        return original_build(queue_name, *args, **kwargs)

    monkeypatch.setattr(manager, "_build_queue_position_snapshot", counted_build)
    assert manager.get_queue_states([gpu_info])[gpu_id]["queue_position"] == 1
    assert gpu_builds == 1

    claimed_cpu = manager.claim_next(["cpu"], "cache-isolation-worker")
    assert claimed_cpu is not None and claimed_cpu.queue_name == "cpu"
    assert manager.claim_next(["io"], "cache-empty-worker") is None

    assert manager.get_queue_states([gpu_info])[gpu_id]["queue_position"] == 1
    assert gpu_builds == 1


def test_queue_position_builder_cannot_overwrite_mid_build_invalidation(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "2.5")
    first_id = _submit_workflow(
        manager,
        queue_name="gpu",
        user_id="cache-race-a",
        index=0,
        task_id="queuecacheracetarget1",
    )
    first = manager.get(first_id)
    assert first is not None

    snapshot_built = threading.Event()
    release_builder = threading.Event()
    build_count = 0
    original_build = manager._build_queue_position_snapshot  # noqa: SLF001

    def blocked_build(*args, **kwargs):
        nonlocal build_count
        build_count += 1
        snapshot = original_build(*args, **kwargs)
        if build_count == 1:
            snapshot_built.set()
            assert release_builder.wait(timeout=5)
        return snapshot

    monkeypatch.setattr(manager, "_build_queue_position_snapshot", blocked_build)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first_read = pool.submit(manager.get_queue_states, [first])
        assert snapshot_built.wait(timeout=5)
        second_id = _submit_workflow(
            manager,
            queue_name="gpu",
            user_id="cache-race-b",
            index=0,
            task_id="queuecacheracetarget2",
        )
        second = manager.get(second_id)
        assert second is not None
        release_builder.set()
        assert first_read.result(timeout=5)[first_id]["queue_position"] == 1

    refreshed = manager.get_queue_states([first, second])
    assert refreshed[second_id]["queue_position"] > 0
    assert build_count == 2


def test_queue_position_twenty_thousand_tail_and_hot_polling_gate(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "2.5")
    now = manager._now()  # noqa: SLF001
    rows = [
        (
            f"queueperftask{index:08d}",
            "queue-performance-user",
            "fair-performance",
            "gpu",
            "fair_scheduler_test_gpu",
            '{"workflow_item_id":"queue-performance-item"}',
            now,
            now,
        )
        for index in range(20_000)
    ]
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO async_tasks (
                task_id, user_id, task_type, queue_name, handler_name,
                max_attempts, status, context_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 3, 'pending', ?, ?, ?)
            """,
            rows,
        )

    tail_id = "queueperftask00019999"
    tail = manager.get(tail_id)
    assert tail is not None

    cold_started = time.perf_counter()
    first = manager.get_queue_states([tail])[tail_id]
    cold_seconds = time.perf_counter() - cold_started
    assert first == {"queue_position": 20_000, "queue_ahead": 19_999}
    assert cold_seconds < 2.5

    hot_started = time.perf_counter()
    for _ in range(100):
        assert manager.get_queue_states([tail])[tail_id]["queue_position"] == 20_000
    hot_seconds = time.perf_counter() - hot_started
    assert hot_seconds < 0.25
