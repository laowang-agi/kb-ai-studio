from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException

import app.core.local_db as local_db
from app.api.task_manager import TaskInfo, TaskManager, TaskStatus
from app.api.task_registry import register_task_handler
from app.core.workflow_write_context import workflow_write_context
from app.services.project_service import ProjectBatchLockedError, ProjectService
from app.services.project_write_lease_service import (
    ProjectWriteLeaseBlocked,
    ProjectWriteLeaseBusy,
    acquire_project_write_lease,
    release_project_write_lease,
)
from app.services.workflow_orchestrator import WorkflowOrchestrator
from app.services.workflow_repository import (
    PHASE_COPY_PERSIST,
    PHASE_FORBIDDEN_CHECK,
    WorkflowConflictError,
    WorkflowRepository,
)


@pytest.fixture()
def locked_project(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    repository = WorkflowRepository()
    projects = ProjectService(tmp_path / "projects")
    run = repository.create_run(
        "user-a",
        name="lock-test",
        preset_name="source-project",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "batch-project", "copy_text": "文案"}],
    )
    yield repository, projects, run["items"][0]
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _scope(
    item: dict,
    *,
    task_id: str = "",
    worker_id: str = "",
    attempts: int = 0,
    allow_status_change: bool = True,
):
    return workflow_write_context(
        item_id=item["item_id"],
        task_id=task_id,
        worker_id=worker_id,
        attempts=attempts,
        expected_version=item["version"],
        project_name=item["project_name"],
        user_id=item["user_id"],
        allow_status_change=allow_status_change,
    )


def _persist_running_claim(
    item: dict,
    *,
    task_id: str,
    worker_id: str,
    attempts: int,
    step_key: str = "step2_tts",
) -> None:
    now = "2026-07-16T00:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'workflow-test',
                    'gpu', 'workflow-test', ?, ?, 'running', ?, ?)
            """,
            (
                task_id,
                item["user_id"],
                item["project_name"],
                step_key,
                worker_id,
                attempts,
                now,
                now,
            ),
        )


def test_future_project_path_is_locked_as_soon_as_item_is_durable(locked_project) -> None:
    _repository, projects, pending = locked_project
    future_cover = projects._project_dir(  # noqa: SLF001 - verifies the deterministic pre-create path
        pending["project_name"],
        pending["user_id"],
    ) / "07_cover" / "canonical.jpg"

    assert projects.resolve_project_name_for_path(future_cover, pending["user_id"]) == pending["project_name"]
    with pytest.raises(ProjectBatchLockedError):
        projects.assert_project_path_mutable(future_cover, pending["user_id"])


def test_manual_write_lease_and_batch_item_are_atomically_exclusive(locked_project) -> None:
    repository, projects, _pending = locked_project
    projects.create_project("manual-project", "user-a")
    lease_id = acquire_project_write_lease("user-a", "manual-project", owner_id="test:manual")
    try:
        with pytest.raises(WorkflowConflictError):
            repository.create_run(
                "user-a",
                name="must-wait-for-manual-writer",
                preset_snapshot={"steps": {}},
                items=[{"project_name": "manual-project", "copy_text": "copy"}],
            )
    finally:
        release_project_write_lease(lease_id)

    run = repository.create_run(
        "user-a",
        name="batch-now-owns-project",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "manual-project", "copy_text": "copy"}],
    )
    assert run["items"][0]["status"] == "pending"
    with pytest.raises(ProjectWriteLeaseBlocked):
        acquire_project_write_lease("user-a", "manual-project", owner_id="test:late-manual")


def test_task_write_lease_self_heals_only_after_durable_claim_generation_changes(
    locked_project,
) -> None:
    _repository, projects, _pending = locked_project
    project_name = "ordinary-generation-fence"
    task_id = "metatask001"
    projects.create_project(project_name, "user-a")
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                lease_expires_at, created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', 'metahuman_generate', 'gpu-0-1:1', 1, 'running',
                      '2099-08-12T12:15:00+00:00', ?, ?)
            """,
            (task_id, project_name, now, now),
        )

    old_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:gpu-0-1:1:1",
    )
    with pytest.raises(ProjectWriteLeaseBusy):
        acquire_project_write_lease(
            "user-a",
            project_name,
            owner_id=f"task:{task_id}:gpu-0-1:1:1",
        )

    # claim_next has durably transferred the task to a new worker attempt.
    with local_db.get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET worker_id = 'gpu-0-2:1', attempts = 2
            WHERE task_id = ?
            """,
            (task_id,),
        )
    new_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:gpu-0-2:1:2",
    )
    assert new_lease != old_lease
    release_project_write_lease(new_lease)


def test_terminal_task_write_lease_is_reaped_without_waiting_for_manual_expiry(
    locked_project,
) -> None:
    _repository, projects, _pending = locked_project
    project_name = "terminal-task-lease"
    task_id = "metatask002"
    projects.create_project(project_name, "user-a")
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', 'metahuman_generate', 'gpu-0-1:1', 1, 'running', ?, ?)
            """,
            (task_id, project_name, now, now),
        )
    stale_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:gpu-0-1:1:1",
    )
    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'failed' WHERE task_id = ?",
            (task_id,),
        )
    manual_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id="http:retry-after-worker-oom",
    )
    assert manual_lease != stale_lease
    release_project_write_lease(manual_lease)


def test_same_worker_attempt_with_new_claim_generation_reaps_metahuman_lease(
    locked_project,
) -> None:
    _repository, projects, _pending = locked_project
    project_name = "same-worker-new-generation"
    task_id = "metaclaim001"
    projects.create_project(project_name, "user-a")
    first_claim = "2026-08-12T12:00:00.000000+00:00"
    second_claim = "2026-08-12T12:05:00.000000+00:00"
    first_token = hashlib.sha256(first_claim.encode("utf-8")).hexdigest()[:16]
    second_token = hashlib.sha256(second_claim.encode("utf-8")).hexdigest()[:16]
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                fair_claim_started_at, lease_expires_at, created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', 'metahuman_generate', 'gpu-0-1:1', 1, 'running',
                      ?, '2099-08-12T12:15:00+00:00', ?, ?)
            """,
            (task_id, project_name, first_claim, now, now),
        )
    old_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:gpu-0-1:1:1:{first_token}",
    )
    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET fair_claim_started_at = ? WHERE task_id = ?",
            (second_claim, task_id),
        )
    new_lease = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:gpu-0-1:1:1:{second_token}",
    )
    assert new_lease != old_lease
    release_project_write_lease(new_lease)


def test_requeued_non_metahuman_task_does_not_reap_old_writer_lease(
    locked_project,
) -> None:
    _repository, projects, _pending = locked_project
    project_name = "non-metahuman-retry-fence"
    task_id = "othertask001"
    projects.create_project(project_name, "user-a")
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step4_smart_edit', 'video_edit',
                      'cpu', 'video_edit', '', 1, 'pending', ?, ?)
            """,
            (task_id, project_name, now, now),
        )
    lease_id = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:cpu-0-1:1:1",
    )
    with pytest.raises(ProjectWriteLeaseBusy):
        acquire_project_write_lease(
            "user-a",
            project_name,
            owner_id=f"task:{task_id}:cpu-0-2:1:2",
        )
    release_project_write_lease(lease_id)


def test_terminal_non_metahuman_task_does_not_reap_unfenced_writer_lease(
    locked_project,
) -> None:
    _repository, projects, _pending = locked_project
    project_name = "non-metahuman-terminal-fence"
    task_id = "othertask002"
    projects.create_project(project_name, "user-a")
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, worker_id, attempts, status,
                created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step4_smart_edit', 'video_edit',
                      'cpu', 'video_edit', 'cpu-0-1:1', 1, 'failed', ?, ?)
            """,
            (task_id, project_name, now, now),
        )
    lease_id = acquire_project_write_lease(
        "user-a",
        project_name,
        owner_id=f"task:{task_id}:cpu-0-1:1:1",
    )
    with pytest.raises(ProjectWriteLeaseBusy):
        acquire_project_write_lease(
            "user-a",
            project_name,
            owner_id="http:must-wait-for-legacy-writer",
        )
    release_project_write_lease(lease_id)


def test_project_service_enforces_batch_write_ownership_and_generation(locked_project, tmp_path: Path) -> None:
    repository, projects, pending = locked_project

    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        assert projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])
        projects.update_step(
            pending["project_name"],
            "step1_copywriting",
            {"status": "draft", "final_copy_text": "初始文案"},
            pending["user_id"],
        )

    with pytest.raises(ProjectBatchLockedError):
        projects.assert_project_mutable(pending["project_name"], pending["user_id"])
    with pytest.raises(ProjectBatchLockedError):
        projects.update_step(
            pending["project_name"],
            "step1_copywriting",
            {"final_copy_text": "人工覆盖"},
            pending["user_id"],
        )
    with pytest.raises(ProjectBatchLockedError):
        projects.upsert_project_file(
            pending["project_name"],
            "step2_tts",
            "audio",
            str(tmp_path / "manual.wav"),
            user_id=pending["user_id"],
        )
    project_output = projects.get_output_dir(pending["project_name"], 1, pending["user_id"]) / "tts_audio.wav"
    with pytest.raises(ProjectBatchLockedError):
        projects.assert_project_path_mutable(project_output, pending["user_id"])
    projects.assert_project_path_mutable(tmp_path / "standalone.wav", pending["user_id"])
    with _scope(pending):
        projects.assert_project_path_mutable(project_output, pending["user_id"])

    owned = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id="task-owned",
    )
    assert owned is not None
    _persist_running_claim(
        owned,
        task_id="task-owned",
        worker_id="worker-owned",
        attempts=1,
    )
    with _scope(owned, task_id="task-owned", worker_id="worker-owned", attempts=1):
        projects.update_step(
            owned["project_name"],
            "step2_tts",
            {"status": "processing", "task_id": "task-owned"},
            owned["user_id"],
        )
        projects.upsert_project_file(
            owned["project_name"],
            "step2_tts",
            "audio",
            str(tmp_path / "owned.wav"),
            user_id=owned["user_id"],
        )

    # Cancellation increments the row version while the same handler drains.
    # Its task id remains the generation token, so the final owned write works.
    draining = repository.compare_and_set_item(
        owned["user_id"],
        owned["item_id"],
        expected_version=owned["version"],
        expected_statuses=("running",),
        cancel_requested=True,
        cancel_reason="test",
    )
    assert draining is not None
    with _scope(owned, task_id="task-owned", worker_id="worker-owned", attempts=1):
        projects.update_step(
            owned["project_name"],
            "step2_tts",
            {"status": "completed", "completed": True},
            owned["user_id"],
        )

    next_generation = repository.compare_and_set_item(
        draining["user_id"],
        draining["item_id"],
        expected_version=draining["version"],
        expected_statuses=("running",),
        status="pending",
        current_task_id="",
        cancel_requested=False,
        cancel_reason="",
    )
    assert next_generation is not None
    with pytest.raises(ProjectBatchLockedError):
        with _scope(owned, task_id="task-owned", worker_id="worker-owned", attempts=1):
            projects.update_step(
                owned["project_name"],
                "step2_tts",
                {"status": "stale-write"},
                owned["user_id"],
            )


def test_owned_workflow_step3_write_is_not_mistaken_for_stale_http_autosave(
    locked_project,
) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(
            pending["project_name"], "batch_running", pending["user_id"]
        )

    task_id = "workflow-step3-owner"
    owned = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=task_id,
    )
    assert owned is not None
    _persist_running_claim(
        owned,
        task_id=task_id,
        worker_id="worker-step3",
        attempts=1,
        step_key="step3_metahuman",
    )

    with _scope(owned, task_id=task_id, worker_id="worker-step3", attempts=1):
        projects.update_step(
            owned["project_name"],
            "step3_metahuman",
            {"status": "processing", "task_id": task_id, "worker_value": 1},
            owned["user_id"],
        )
        # The exact workflow claim is a trusted writer even though the durable
        # Step3 task is active. Only ordinary/manual update_step calls are fenced.
        projects.update_step(
            owned["project_name"],
            "step3_metahuman",
            {"status": "processing", "task_id": task_id, "worker_value": 2},
            owned["user_id"],
        )

    step = projects.get_project(owned["project_name"], owned["user_id"])["steps"][
        "step3_metahuman"
    ]
    assert step["worker_value"] == 2
    assert step["task_id"] == task_id


def test_reclaimed_workflow_task_fences_stale_worker_project_writes(locked_project) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])

    task_id = "reclaimed-workflow-task"
    owned = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=task_id,
    )
    assert owned is not None
    _persist_running_claim(
        owned,
        task_id=task_id,
        worker_id="worker-old",
        attempts=1,
    )

    context = {
        "workflow_item_id": owned["item_id"],
        "workflow_version": owned["version"],
    }
    old_claim = TaskInfo(
        task_id=task_id,
        task_type="workflow-test",
        status=TaskStatus.RUNNING,
        created_at="2026-07-16T00:00:00+00:00",
        project_name=owned["project_name"],
        step_key="step2_tts",
        user_id=owned["user_id"],
        queue_name="gpu",
        handler_name="workflow-test",
        worker_id="worker-old",
        attempts=1,
        context=context,
    )
    with TaskManager._workflow_task_write_scope(old_claim):  # noqa: SLF001
        projects.update_step(
            owned["project_name"],
            "step2_tts",
            {"status": "processing", "owner": "worker-old"},
            owned["user_id"],
        )

    with local_db.get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET worker_id = 'worker-new', attempts = 2
            WHERE task_id = ?
            """,
            (task_id,),
        )

    with pytest.raises(ProjectBatchLockedError):
        with TaskManager._workflow_task_write_scope(old_claim):  # noqa: SLF001
            projects.update_step(
                owned["project_name"],
                "step2_tts",
                {"status": "completed", "owner": "stale-worker-old"},
                owned["user_id"],
            )

    new_claim = TaskInfo(
        **{
            **old_claim.__dict__,
            "worker_id": "worker-new",
            "attempts": 2,
        }
    )
    with TaskManager._workflow_task_write_scope(new_claim):  # noqa: SLF001
        projects.update_step(
            owned["project_name"],
            "step2_tts",
            {"status": "completed", "completed": True, "owner": "worker-new"},
            owned["user_id"],
        )

    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'completed' WHERE task_id = ?",
            (task_id,),
        )
    with pytest.raises(ProjectBatchLockedError):
        with TaskManager._workflow_task_write_scope(new_claim):  # noqa: SLF001
            projects.update_step(
                owned["project_name"],
                "step2_tts",
                {"owner": "after-terminal-write"},
                owned["user_id"],
            )

    step = projects.get_project(owned["project_name"], owned["user_id"])["steps"]["step2_tts"]
    assert step["owner"] == "worker-new"
    assert step["status"] == "completed"


def test_stale_workflow_context_cannot_write_after_cancel_and_unlock(locked_project) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])
        projects.update_step(
            pending["project_name"],
            "step1_copywriting",
            {"status": "draft", "final_copy_text": "original copy"},
            pending["user_id"],
        )

    staged = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_phase="forbidden_check",
        current_task_id="internal:forbidden-auto-rewrite:source-task",
    )
    assert staged is not None
    cancelled = repository.compare_and_set_item(
        staged["user_id"],
        staged["item_id"],
        expected_version=staged["version"],
        expected_statuses=("running",),
        status="cancelled",
        current_phase="cancelled",
        current_task_id="",
        task_bound_at="",
    )
    assert cancelled is not None
    with _scope(cancelled):
        projects.set_project_status(cancelled["project_name"], "active", cancelled["user_id"])
    # Terminal reconciliation may replay the unlock after a crash.  The
    # latest exact terminal generation remains allowed to set active again.
    with _scope(cancelled):
        projects.set_project_status(cancelled["project_name"], "active", cancelled["user_id"])

    with pytest.raises(ProjectBatchLockedError):
        with _scope(staged):
            projects.update_step(
                staged["project_name"],
                "step1_copywriting",
                {"final_copy_text": "stale workflow overwrite"},
                staged["user_id"],
            )
    assert (
        projects.get_project(staged["project_name"], staged["user_id"])["steps"]
        ["step1_copywriting"]["final_copy_text"]
        == "original copy"
    )

    projects.update_step(
        cancelled["project_name"],
        "step1_copywriting",
        {"final_copy_text": "manual takeover copy"},
        cancelled["user_id"],
    )
    assert (
        projects.get_project(cancelled["project_name"], cancelled["user_id"])["steps"]
        ["step1_copywriting"]["final_copy_text"]
        == "manual takeover copy"
    )


def test_terminal_item_can_be_unlocked_for_manual_takeover(locked_project) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])

    terminal = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="cancelled",
        current_phase="takeover",
    )
    assert terminal is not None
    with pytest.raises(ProjectBatchLockedError):
        projects.assert_project_mutable(terminal["project_name"], terminal["user_id"])
    with _scope(terminal):
        assert projects.set_project_status(terminal["project_name"], "active", terminal["user_id"])
    projects.assert_project_mutable(terminal["project_name"], terminal["user_id"])


def test_terminal_finalization_recovers_after_unlock_crash_and_is_idempotent(
    locked_project,
) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])
        projects.update_step(
            pending["project_name"],
            "step1_copywriting",
            {"final_copy_text": "safe terminal copy"},
            pending["user_id"],
        )
    terminal = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="cancelled",
        current_phase="cancelled",
    )
    assert terminal is not None

    # Simulate a crash after the project unlock committed but before the
    # item's finalized_at CAS.
    with _scope(terminal):
        projects.set_project_status(terminal["project_name"], "active", terminal["user_id"])
    assert terminal["finalized_at"] == ""

    orchestrator = WorkflowOrchestrator(repository, object(), projects)
    assert orchestrator._finalize_terminal_item(terminal) is True  # noqa: SLF001
    assert orchestrator._finalize_terminal_item(terminal) is True  # noqa: SLF001

    finalized = repository.get_item(terminal["user_id"], terminal["item_id"])
    project = projects.get_project(terminal["project_name"], terminal["user_id"])
    assert finalized["finalized_at"]
    assert project["project_status"] == "active"
    assert project["steps"]["step1_copywriting"]["final_copy_text"] == "safe terminal copy"


def test_workflow_task_context_cannot_change_project_lock_status(locked_project) -> None:
    _repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])

    with pytest.raises(ProjectBatchLockedError):
        with _scope(pending, allow_status_change=False):
            projects.set_project_status(pending["project_name"], "active", pending["user_id"])

    assert projects.get_project(pending["project_name"], pending["user_id"])["project_status"] == "batch_running"


def test_summary_metadata_cache_does_not_write_without_batch_ownership(locked_project) -> None:
    _repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])

    projects._save_step_meta_cache(  # noqa: SLF001 - exercises the summary read-side cache
        pending["project_name"],
        "step8_publish",
        {"final_video_meta": {"duration_seconds": 12.5}},
        pending["user_id"],
    )
    assert "final_video_meta" not in projects.get_project(pending["project_name"], pending["user_id"])["steps"]["step8_publish"]

    with _scope(pending):
        projects._save_step_meta_cache(  # noqa: SLF001
            pending["project_name"],
            "step8_publish",
            {"final_video_meta": {"duration_seconds": 12.5}},
            pending["user_id"],
        )
    assert projects.get_project(pending["project_name"], pending["user_id"])["steps"]["step8_publish"]["final_video_meta"]["duration_seconds"] == 12.5


def test_ordinary_task_queued_before_batch_lock_never_enters_handler(locked_project, monkeypatch) -> None:
    repository, projects, _pending = locked_project
    project_name = "queued-before-lock"
    projects.create_project(project_name, "user-a")
    handler_entered: list[str] = []
    handler_name = f"prequeued_manual_write_{project_name.replace('-', '_')}"

    @register_task_handler(handler_name, queue_name="io")
    def _manual_write(payload: dict) -> dict:
        handler_entered.append(payload["project_name"])
        marker = projects.get_output_dir(payload["project_name"], 7, payload["user_id"]) / "manual-marker.txt"
        marker.write_text("overwritten", encoding="utf-8")
        return {"marker": str(marker)}

    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    manager = TaskManager()
    task_id = manager.submit(
        "manual-write",
        _manual_write,
        {"project_name": project_name, "user_id": "user-a"},
        task_context={"user_id": "user-a", "project_name": project_name, "step_key": "step7_cover"},
    )

    repository.create_run(
        "user-a",
        name="lock-after-queue",
        preset_snapshot={"steps": {}},
        items=[{"project_name": project_name, "copy_text": "copy"}],
    )
    claimed = manager.claim_next(["io"], "worker-prequeue-lock")
    assert claimed is not None and claimed.task_id == task_id
    manager.execute_claimed(claimed)

    assert manager.get(task_id).status == TaskStatus.FAILED
    assert handler_entered == []
    assert not (projects.get_output_dir(project_name, 7, "user-a") / "manual-marker.txt").exists()


def test_task_manager_installs_write_ownership_and_rejects_stale_task(locked_project, monkeypatch) -> None:
    repository, projects, pending = locked_project
    with _scope(pending):
        projects.create_project(pending["project_name"], pending["user_id"])
        projects.set_project_status(pending["project_name"], "batch_running", pending["user_id"])

    task_id = "ownedtask001"
    reservation_id = f"dispatch:{task_id}"
    reserved = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=reservation_id,
    )
    assert reserved is not None

    handler_name = f"workflow_lock_owned_write_{pending['item_id'].replace('-', '_')}"

    @register_task_handler(handler_name, queue_name="io")
    def _owned_write(payload: dict) -> dict:
        projects.update_step(
            payload["project_name"],
            "step2_tts",
            {"status": payload["status"]},
            payload["user_id"],
        )
        return {"status": payload["status"]}

    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    manager = TaskManager()
    with pytest.raises(HTTPException) as locked_submit:
        manager.submit(
            "manual-write",
            _owned_write,
            {"project_name": pending["project_name"], "user_id": pending["user_id"], "status": "manual"},
            task_context={
                "user_id": pending["user_id"],
                "project_name": pending["project_name"],
                "step_key": "step2_tts",
            },
        )
    assert locked_submit.value.status_code == 409
    context = {
        "user_id": pending["user_id"],
        "project_name": pending["project_name"],
        "step_key": "step2_tts",
        "workflow_id": pending["run_id"],
        "workflow_item_id": pending["item_id"],
        "workflow_dispatch_id": reservation_id,
        "workflow_version": reserved["version"],
        "workflow_hook_disabled": True,
    }
    assert manager.submit(
        "owned-write",
        _owned_write,
        {"project_name": pending["project_name"], "user_id": pending["user_id"], "status": "owned"},
        task_context=context,
        task_id_override=task_id,
    ) == task_id
    bound = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=reserved["version"],
        expected_statuses=("running",),
        current_task_id=task_id,
    )
    assert bound is not None
    claimed = manager.claim_next(["io"], "worker-lock-test")
    assert claimed is not None and claimed.task_id == task_id
    manager.execute_claimed(claimed)
    assert manager.get(task_id).status == TaskStatus.COMPLETED
    assert projects.get_project(pending["project_name"], pending["user_id"])["steps"]["step2_tts"]["status"] == "owned"

    # A task that was queued with trusted workflow metadata but has lost the
    # item generation cannot enter its handler or write project state.
    new_owner = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=bound["version"],
        expected_statuses=("running",),
        current_task_id="new-owner-task",
    )
    assert new_owner is not None
    stale_id = "staletask001"
    stale_context = {
        **context,
        "workflow_dispatch_id": f"dispatch:{stale_id}",
        "workflow_version": new_owner["version"],
    }
    manager.submit(
        "stale-write",
        _owned_write,
        {"project_name": pending["project_name"], "user_id": pending["user_id"], "status": "stale"},
        task_context=stale_context,
        task_id_override=stale_id,
    )
    claimed_stale = manager.claim_next(["io"], "worker-lock-test")
    assert claimed_stale is not None and claimed_stale.task_id == stale_id
    manager.execute_claimed(claimed_stale)
    assert manager.get(stale_id).status == TaskStatus.FAILED
    assert projects.get_project(pending["project_name"], pending["user_id"])["steps"]["step2_tts"]["status"] == "owned"


def test_orchestrator_initializes_real_project_service_under_exact_item_version(locked_project) -> None:
    repository, projects, pending = locked_project
    run = repository.get_run(pending["user_id"], pending["run_id"], include_items=False)
    assert run is not None
    orchestrator = WorkflowOrchestrator(repository, object(), projects)

    initialized = orchestrator._initialize_item_project(run, pending)

    assert initialized["status"] == "pending"
    assert initialized["current_phase"] == "forbidden_check"
    project = projects.get_project(pending["project_name"], pending["user_id"])
    assert project["project_status"] == "batch_running"
    assert project["batch_context"]["run"]["source_project_name"] == "source-project"
    step1 = project["steps"]["step1_copywriting"]
    assert step1["final_copy_text"] == pending["copy_text"]
    assert step1["workflow_item_id"] == pending["item_id"]
    assert step1["workflow_version"] == initialized["version"]


def test_stale_project_initializer_preserves_replacement_stop_request(
    locked_project,
    monkeypatch,
) -> None:
    repository, projects, pending = locked_project
    run = repository.get_run(pending["user_id"], pending["run_id"], include_items=False)
    assert run is not None
    orchestrator = WorkflowOrchestrator(repository, object(), projects)
    staged = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_phase=PHASE_COPY_PERSIST,
        current_task_id="internal:copy-persist:stale-initializer",
    )
    assert staged is not None

    original_create = orchestrator._create_project  # noqa: SLF001
    replacement: dict[str, dict] = {}

    def complete_other_initializer(item: dict) -> dict:
        project = original_create(item)
        assert orchestrator._set_project_status(item, "batch_running")  # noqa: SLF001
        ready = repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("running",),
            status="pending",
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="",
        )
        assert ready is not None
        reserved = repository.compare_and_set_item(
            ready["user_id"],
            ready["item_id"],
            expected_version=ready["version"],
            expected_statuses=("pending",),
            status="running",
            current_task_id="dispatch:replacement01",
        )
        assert reserved is not None
        stopping = repository.request_item_cancel(
            reserved["user_id"],
            reserved["item_id"],
            expected_version=reserved["version"],
            reason="cancel replacement after bind",
            wait_for_bound_task=True,
        )
        assert stopping is not None
        replacement["item"] = stopping
        return project

    monkeypatch.setattr(orchestrator, "_create_project", complete_other_initializer)

    recovered = orchestrator._initialize_item_project(run, staged)  # noqa: SLF001
    latest = repository.get_item(staged["user_id"], staged["item_id"])

    assert recovered == replacement["item"]
    assert latest is not None
    assert latest["status"] == "running"
    assert latest["current_phase"] == PHASE_FORBIDDEN_CHECK
    assert latest["current_task_id"] == "dispatch:replacement01"
    assert latest["cancel_requested"] is True
    assert latest["failure_code"] == ""
    project = projects.get_project(staged["project_name"], staged["user_id"])
    assert project["project_status"] == "batch_running"


def test_same_generation_project_initialization_error_still_fails(
    locked_project,
    monkeypatch,
) -> None:
    repository, projects, pending = locked_project
    run = repository.get_run(pending["user_id"], pending["run_id"], include_items=False)
    assert run is not None
    orchestrator = WorkflowOrchestrator(repository, object(), projects)

    def fail_create(_item: dict) -> dict:
        raise OSError("simulated project storage failure")

    monkeypatch.setattr(orchestrator, "_create_project", fail_create)

    failed = orchestrator._initialize_item_project(run, pending)  # noqa: SLF001

    assert failed["status"] == "failed"
    assert failed["current_phase"] == PHASE_COPY_PERSIST
    assert "simulated project storage failure" in failed["error_summary"]
