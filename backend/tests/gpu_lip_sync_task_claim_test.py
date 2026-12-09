from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.api.task_manager as task_manager_module
import app.core.local_db as local_db
import app.services.gpu_resource_manager as gpu_resource_manager
from app.api.task_manager import TaskManager, TaskStatus
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection


LIP_HANDLERS = {"metahuman_generate", "metahuman_upload_generate"}


@register_task_handler("gpu_lip_sync_claim_test_handler", queue_name="gpu")
def _generic_gpu_handler() -> dict[str, bool]:
    return {"ok": True}


@pytest.fixture()
def manager(tmp_path, monkeypatch) -> TaskManager:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_ADMISSION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED", "true")
    monkeypatch.setenv("APP_TASK_PRIORITY_AGING_ENABLED", "false")
    monkeypatch.setenv("APP_TASK_USER_ACTIVE_LIMIT", "10000")
    monkeypatch.setenv("APP_TASK_USER_SUBMISSIONS_PER_MINUTE", "10000")
    monkeypatch.setenv("APP_TASK_USER_PENDING_LIMIT_GPU", "10000")
    monkeypatch.setenv("WORKFLOW_GPU_PENDING_LIMIT", "10000")

    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    task_manager = TaskManager()
    try:
        yield task_manager
    finally:
        task_manager._executor.shutdown(wait=True)  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def _submit(
    manager: TaskManager,
    *,
    task_id: str,
    handler_name: str,
    priority: int,
    user_id: str = "claim-user",
    workflow: bool = False,
) -> str:
    context = {
        "user_id": user_id,
        "allow_duplicate": True,
    }
    if workflow:
        context.update(
            {
                "workflow_id": f"run-{user_id}",
                "workflow_item_id": f"item-{task_id}",
                "workflow_step_index": 4,
                "project_name": f"project-{task_id}",
                "step_key": "step4",
            }
        )
    submitted = manager.submit(
        f"claim-test-{task_id}",
        _generic_gpu_handler,
        task_context=context,
        task_id_override=task_id,
    )
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET handler_name = ?, priority = ? WHERE task_id = ?",
            (handler_name, priority, submitted),
        )
    return submitted


def _deny_lip_reservations(monkeypatch) -> list[tuple[str, str, int, bool]]:
    calls: list[tuple[str, str, int, bool]] = []
    monkeypatch.setattr(
        gpu_resource_manager,
        "is_lip_sync_task_handler",
        lambda handler_name: str(handler_name or "") in LIP_HANDLERS,
        raising=False,
    )

    def deny(
        conn,
        task_id: str,
        worker_id: str,
        lease_expires_at: str,
        *,
        task_attempt: int = 0,
        claim_started_at: str = "",
    ) -> bool:
        calls.append(
            (
                task_id,
                worker_id,
                task_attempt,
                bool(conn.in_transaction and lease_expires_at),
            )
        )
        return False

    monkeypatch.setattr(
        gpu_resource_manager,
        "try_reserve_lip_sync_claim",
        deny,
        raising=False,
    )
    return calls


@pytest.mark.parametrize("fair_scheduler_enabled", ["true", "false"])
def test_insufficient_lip_memory_claims_later_tts_without_mutating_lip(
    manager: TaskManager,
    monkeypatch,
    fair_scheduler_enabled: str,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", fair_scheduler_enabled)
    reservation_calls = _deny_lip_reservations(monkeypatch)
    lip_task_id = _submit(
        manager,
        task_id=f"lip-fallback-{fair_scheduler_enabled}",
        handler_name="metahuman_generate",
        priority=200,
    )
    tts_task_id = _submit(
        manager,
        task_id=f"tts-fallback-{fair_scheduler_enabled}",
        handler_name="tts_v3_library_clone",
        priority=100,
    )

    claimed = manager.claim_next(["gpu"], "gpu-0-test:1")

    assert claimed is not None
    assert claimed.task_id == tts_task_id
    assert reservation_calls == [(lip_task_id, "gpu-0-test:1", 1, True)]
    with get_connection() as conn:
        lip_row = conn.execute(
            "SELECT status, attempts, worker_id FROM async_tasks WHERE task_id = ?",
            (lip_task_id,),
        ).fetchone()
        tts_row = conn.execute(
            "SELECT status, attempts, worker_id FROM async_tasks WHERE task_id = ?",
            (tts_task_id,),
        ).fetchone()
    assert tuple(lip_row) == ("pending", 0, "")
    assert tuple(tts_row) == ("running", 1, "gpu-0-test:1")


@pytest.mark.parametrize("fair_scheduler_enabled", ["true", "false"])
def test_insufficient_lip_memory_without_alternative_leaves_task_pending(
    manager: TaskManager,
    monkeypatch,
    fair_scheduler_enabled: str,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", fair_scheduler_enabled)
    reservation_calls = _deny_lip_reservations(monkeypatch)
    lip_task_id = _submit(
        manager,
        task_id=f"lip-only-{fair_scheduler_enabled}",
        handler_name="metahuman_upload_generate",
        priority=200,
    )

    assert manager.claim_next(["gpu"], "gpu-0-test:2") is None
    assert reservation_calls == [(lip_task_id, "gpu-0-test:2", 1, True)]
    with get_connection() as conn:
        lip_row = conn.execute(
            "SELECT status, attempts, worker_id FROM async_tasks WHERE task_id = ?",
            (lip_task_id,),
        ).fetchone()
    assert tuple(lip_row) == ("pending", 0, "")


def test_winning_lip_task_drains_running_tts_instead_of_starving(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("APP_GPU_SLOT_MODE", "sqlite")
    monkeypatch.setenv("APP_GPU_SLOTS_PER_DEVICE", "2")
    monkeypatch.setenv("APP_GPU_INDEX", "0")
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    tts_one = _submit(
        manager,
        task_id="drain-tts-one",
        handler_name="tts_v3_library_clone",
        priority=100,
    )
    tts_two = _submit(
        manager,
        task_id="drain-tts-two",
        handler_name="tts_v3_library_clone",
        priority=100,
    )
    first = manager.claim_next(["gpu"], "gpu-0-1:1")
    second = manager.claim_next(["gpu"], "gpu-0-2:1")
    assert {first.task_id, second.task_id} == {tts_one, tts_two}

    lip_task = _submit(
        manager,
        task_id="drain-lip-winner",
        handler_name="metahuman_generate",
        priority=300,
    )
    fallback_tts = _submit(
        manager,
        task_id="drain-tts-backlog",
        handler_name="tts_v3_library_clone",
        priority=100,
    )

    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'completed', lease_expires_at = '' WHERE task_id = ?",
            (first.task_id,),
        )

    # One voice task is still running. The newly free worker must idle so the
    # family can drain instead of taking the endless TTS backlog.
    assert manager.claim_next(["gpu"], first.worker_id) is None
    with get_connection() as conn:
        assert conn.execute(
            "SELECT status FROM async_tasks WHERE task_id = ?",
            (fallback_tts,),
        ).fetchone()[0] == "pending"
        conn.execute(
            "UPDATE async_tasks SET status = 'completed', lease_expires_at = '' WHERE task_id = ?",
            (second.task_id,),
        )

    claimed_lip = manager.claim_next(["gpu"], second.worker_id)
    assert claimed_lip is not None
    assert claimed_lip.task_id == lip_task


@pytest.mark.parametrize("fair_scheduler_enabled", ["true", "false"])
def test_workflow_lip_candidate_is_excluded_before_fair_fallback(
    manager: TaskManager,
    monkeypatch,
    fair_scheduler_enabled: str,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", fair_scheduler_enabled)
    reservation_calls = _deny_lip_reservations(monkeypatch)
    lip_task_id = _submit(
        manager,
        task_id=f"workflow-lip-{fair_scheduler_enabled}",
        handler_name="metahuman_generate",
        priority=200,
        user_id="a-lip-user",
        workflow=True,
    )
    fallback_task_id = _submit(
        manager,
        task_id=f"workflow-tts-{fair_scheduler_enabled}",
        handler_name="tts_v2_library_clone",
        priority=100,
        user_id="b-tts-user",
        workflow=True,
    )

    claimed = manager.claim_next(["gpu"], "gpu-0-test:3")

    assert claimed is not None
    assert claimed.task_id == fallback_task_id
    assert reservation_calls == [(lip_task_id, "gpu-0-test:3", 1, True)]
    with get_connection() as conn:
        lip_row = conn.execute(
            "SELECT status, attempts, worker_id FROM async_tasks WHERE task_id = ?",
            (lip_task_id,),
        ).fetchone()
    assert tuple(lip_row) == ("pending", 0, "")


def test_execute_claimed_releases_exact_preclaim_attempt(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", "true")
    monkeypatch.setattr(
        gpu_resource_manager,
        "is_lip_sync_task_handler",
        lambda handler_name: str(handler_name or "") in LIP_HANDLERS,
        raising=False,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "try_reserve_lip_sync_claim",
        lambda conn, task_id, worker_id, lease_expires_at, *, task_attempt=0, claim_started_at="": True,
        raising=False,
    )
    released: list[tuple[str, str, int, str]] = []
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_preclaimed_gpu_slot",
        lambda task_id, worker_id, task_attempt=0, claim_token="": released.append(
            (task_id, worker_id, task_attempt, claim_token)
        ),
        raising=False,
    )
    original_get_registered_task = task_manager_module.get_registered_task
    monkeypatch.setattr(
        task_manager_module,
        "get_registered_task",
        lambda handler_name: (
            SimpleNamespace(fn=lambda: {"ok": True})
            if handler_name == "metahuman_generate"
            else original_get_registered_task(handler_name)
        ),
    )
    lip_task_id = _submit(
        manager,
        task_id="lip-cleanup-attempt",
        handler_name="metahuman_generate",
        priority=200,
    )

    claimed = manager.claim_next(["gpu"], "gpu-0-cleanup:1")
    assert claimed is not None
    manager.execute_claimed(claimed)

    assert manager.get(lip_task_id).status is TaskStatus.COMPLETED
    assert released == [
        (
            lip_task_id,
            "gpu-0-cleanup:1",
            1,
            gpu_resource_manager.build_gpu_claim_token(1, claimed.fair_claim_started_at),
        )
    ]


def test_real_memory_reservation_survives_offset_lease_and_falls_back_to_tts(
    manager: TaskManager,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_FAIR_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("APP_GPU_SLOT_MODE", "sqlite")
    monkeypatch.setenv("APP_GPU_SLOTS_PER_DEVICE", "2")
    monkeypatch.setenv("APP_GPU_INDEX", "0")
    monkeypatch.setenv("APP_LIP_SYNC_RESERVE_MB", "4096")
    monkeypatch.setenv("APP_GPU_MIN_FREE_MB", "3072")
    monkeypatch.setattr(
        gpu_resource_manager,
        "_query_gpu_free_memory_mb",
        lambda: 10 * 1024,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "_lip_sync_models_loaded",
        lambda: False,
    )
    lip_one = _submit(
        manager,
        task_id="real-lip-first",
        handler_name="metahuman_generate",
        priority=300,
    )
    lip_two = _submit(
        manager,
        task_id="real-lip-second",
        handler_name="metahuman_upload_generate",
        priority=200,
    )
    tts_task = _submit(
        manager,
        task_id="real-tts-fallback",
        handler_name="tts_v3_library_clone",
        priority=100,
    )

    first_claim = manager.claim_next(["gpu"], "gpu-0-real:1")
    second_claim = manager.claim_next(["gpu"], "gpu-0-real:2")

    assert first_claim is not None and first_claim.task_id == lip_one
    assert first_claim.attempts == 1
    assert second_claim is not None and second_claim.task_id == tts_task
    with get_connection() as conn:
        slot_rows = conn.execute(
            """
            SELECT task_id, worker_id, task_attempt,
                   memory_reservation_mb, memory_reservation_realized,
                   lease_expires_at
            FROM gpu_task_slots
            ORDER BY id
            """
        ).fetchall()
        lip_two_row = conn.execute(
            """
            SELECT status, attempts, worker_id
            FROM async_tasks WHERE task_id = ?
            """,
            (lip_two,),
        ).fetchone()

    assert len(slot_rows) == 1
    assert tuple(slot_rows[0])[:5] == (
        lip_one,
        "gpu-0-real:1",
        1,
        4096,
        0,
    )
    assert str(slot_rows[0]["lease_expires_at"]).endswith("+08:00")
    assert tuple(lip_two_row) == ("pending", 0, "")
