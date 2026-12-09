from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest

import app.core.local_db as local_db
from app.core.local_db import get_connection
from app.services.workflow_repository import (
    PHASE_SUBTITLE_GENERATE,
    PHASE_SUBTITLE_KEYWORDS,
    PHASE_SUBTITLE_RENDER,
    WorkflowConflictError,
    WorkflowDataError,
    WorkflowQuotaExceededError,
    WorkflowRepository,
    WorkflowValidationError,
)


@pytest.fixture()
def workflow_db(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "workflow.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    repository = WorkflowRepository()
    yield repository, db_path
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _items(count: int, *, prefix: str = "batch") -> list[dict[str, str]]:
    return [
        {
            "item_id": f"item-{prefix}-{index}",
            "project_name": f"project-{prefix}-{index}",
            "copy_text": f"这是第 {index + 1} 条最终文案。",
        }
        for index in range(count)
    ]


def _create_run(
    repository: WorkflowRepository,
    *,
    user_id: str = "user-a",
    count: int = 1,
    prefix: str = "batch",
    status: str = "active",
):
    return repository.create_run(
        user_id,
        run_id=f"run-{prefix}",
        name=f"Run {prefix}",
        preset_snapshot={"steps": {"step5": {"skip": False}}},
        items=_items(count, prefix=prefix),
        status=status,
    )


def test_preset_crud_is_user_scoped_and_snapshots_are_deep_frozen(workflow_db) -> None:
    repository, _ = workflow_db
    source_snapshot = {"steps": {"step2": {"voice": "voice-a"}, "step5": {"skip": False}}}
    preset = repository.create_preset(
        "user-a",
        preset_id="preset-a",
        name="主预设",
        source_project_name="source-project",
        snapshot=source_snapshot,
    )
    source_snapshot["steps"]["step2"]["voice"] = "mutated"

    assert repository.get_preset("user-b", preset["preset_id"]) is None
    assert repository.list_presets("user-b") == []
    assert repository.get_preset("user-a", preset["preset_id"])["snapshot"]["steps"]["step2"]["voice"] == "voice-a"

    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset["preset_id"],
        run_id="run-frozen",
        items=_items(1, prefix="frozen"),
    )
    updated = repository.update_preset(
        "user-a",
        preset["preset_id"],
        expected_version=0,
        name="主预设（新版）",
        snapshot={"steps": {"step2": {"voice": "voice-b"}}},
    )
    assert updated is not None
    assert updated["version"] == 1
    assert repository.update_preset(
        "user-a",
        preset["preset_id"],
        expected_version=0,
        name="stale",
    ) is None
    assert run["preset_snapshot"]["steps"]["step2"]["voice"] == "voice-a"
    assert repository.get_run("user-a", run["run_id"])["preset_snapshot"]["steps"]["step2"]["voice"] == "voice-a"

    assert repository.delete_preset("user-b", preset["preset_id"]) is False
    assert repository.delete_preset("user-a", preset["preset_id"]) is True
    frozen_run = repository.get_run("user-a", run["run_id"])
    assert frozen_run is not None
    assert frozen_run["preset_id"] == ""
    assert frozen_run["preset_snapshot"]["steps"]["step2"]["voice"] == "voice-a"


def test_twenty_items_are_created_atomically_and_overflow_rolls_back(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, count=20, prefix="twenty")

    assert run["item_total"] == 20
    assert run["item_pending"] == 20
    assert len(run["items"]) == 20
    assert [item["item_index"] for item in run["items"]] == list(range(20))

    with pytest.raises(WorkflowValidationError, match="between 1 and 20"):
        repository.create_run(
            "user-a",
            run_id="run-overflow",
            preset_snapshot={"steps": {}},
            items=_items(21, prefix="overflow"),
        )
    assert repository.get_run("user-a", "run-overflow") is None

    duplicated = _items(2, prefix="duplicate")
    duplicated[1]["project_name"] = duplicated[0]["project_name"]
    with pytest.raises(WorkflowValidationError, match="project_name must be unique"):
        repository.create_run(
            "user-a",
            run_id="run-duplicate",
            preset_snapshot={"steps": {}},
            items=duplicated,
        )
    assert repository.get_run("user-a", "run-duplicate") is None


def test_single_item_runs_allow_third_and_reject_twenty_first_atomically(workflow_db) -> None:
    repository, _ = workflow_db

    runs = []
    for index in range(20):
        runs.append(
            repository.create_run(
                "user-a",
                run_id=f"single-run-{index}",
                preset_snapshot={"steps": {}},
                items=[
                    {
                        "project_name": f"single-project-{index}",
                        "copy_text": f"copy-{index}",
                    }
                ],
                max_active_items=20,
            )
        )

    assert runs[2]["items"][0]["status"] == "pending"
    assert repository.count_active_items("user-a") == 20
    with pytest.raises(WorkflowQuotaExceededError, match=r"active workflow item quota exceeded \(20\)"):
        repository.create_run(
            "user-a",
            run_id="single-run-20",
            preset_snapshot={"steps": {}},
            items=[{"project_name": "single-project-20", "copy_text": "copy-20"}],
            max_active_items=20,
        )
    assert repository.get_run("user-a", "single-run-20") is None


def test_active_item_final_slot_is_serialized_across_concurrent_creates(workflow_db) -> None:
    repository, _ = workflow_db
    for index in range(19):
        repository.create_run(
            "user-a",
            run_id=f"prefill-run-{index}",
            preset_snapshot={"steps": {}},
            items=[{"project_name": f"prefill-project-{index}", "copy_text": "copy"}],
            max_active_items=20,
        )
    barrier = Barrier(2)

    def create_final(index: int):
        barrier.wait()
        try:
            return repository.create_run(
                "user-a",
                run_id=f"race-item-run-{index}",
                preset_snapshot={"steps": {}},
                items=[{"project_name": f"race-item-project-{index}", "copy_text": "copy"}],
                max_active_items=20,
            )
        except WorkflowQuotaExceededError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(create_final, (1, 2)))

    assert sum(isinstance(outcome, dict) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, WorkflowQuotaExceededError) for outcome in outcomes) == 1
    assert repository.count_active_items("user-a") == 20


def test_hard_timeout_zombie_keeps_quota_until_late_completion_is_reconciled(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, count=20, prefix="zombie-quota")
    item = run["items"][0]
    task_id = "zombie-quota-task"
    running = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=task_id,
    )
    failed = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="failed",
        failure_code="TASK_HARD_TIMEOUT",
        error_summary="task exceeded its hard timeout",
    )
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, task_type, status, created_at, updated_at
            ) VALUES (?, 'user-a', 'smart_editing', 'completed', ?, ?)
            """,
            (task_id, now, now),
        )

    # The item is visibly failed but still owns capacity because its late task
    # can be restored by the reconciler.  A replacement submission must not
    # create a transient 21st active item.
    assert repository.count_active_items("user-a") == 20
    with pytest.raises(WorkflowQuotaExceededError, match=r"active workflow item quota exceeded \(20\)"):
        repository.create_run(
            "user-a",
            run_id="zombie-quota-overflow",
            preset_snapshot={"steps": {}},
            items=[{"project_name": "zombie-quota-overflow", "copy_text": "copy"}],
            max_active_items=20,
        )

    recovered = repository.recover_completed_hard_timeout_item(
        "user-a",
        item["item_id"],
        task_id=task_id,
        expected_version=failed["version"],
    )
    assert recovered is not None and recovered["status"] == "running"
    assert repository.count_active_items("user-a") == 20


def test_same_client_request_id_is_atomic_under_concurrent_create(workflow_db) -> None:
    repository, _ = workflow_db
    barrier = Barrier(2)

    def create_once(index: int):
        barrier.wait()
        return repository.create_run(
            "user-a",
            run_id=f"idempotent-race-run-{index}",
            client_request_id="enqueue-race-0001",
            preset_snapshot={"steps": {"source": index}},
            items=[
                {
                    "project_name": f"idempotent-race-project-{index}",
                    "copy_text": f"copy-{index}",
                }
            ],
            max_active_items=20,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(create_once, (1, 2)))

    assert outcomes[0]["run_id"] == outcomes[1]["run_id"]
    assert outcomes[0]["items"][0]["item_id"] == outcomes[1]["items"][0]["item_id"]
    assert repository.count_active_items("user-a") == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM workflow_runs WHERE user_id = ? AND client_request_id = ?",
            ("user-a", "enqueue-race-0001"),
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM workflow_run_items WHERE user_id = ?",
            ("user-a",),
        ).fetchone()[0] == 1


def test_client_request_id_is_user_scoped_and_different_clicks_remain_distinct(workflow_db) -> None:
    repository, _ = workflow_db
    first = repository.create_run(
        "user-a",
        run_id="idempotent-user-a-first",
        client_request_id="enqueue-shared-0001",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "idempotent-a-first", "copy_text": "copy"}],
    )
    other_click = repository.create_run(
        "user-a",
        run_id="idempotent-user-a-second",
        client_request_id="enqueue-shared-0002",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "idempotent-a-second", "copy_text": "copy"}],
    )
    other_user = repository.create_run(
        "user-b",
        run_id="idempotent-user-b-first",
        client_request_id="enqueue-shared-0001",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "idempotent-b-first", "copy_text": "copy"}],
    )

    assert len({first["run_id"], other_click["run_id"], other_user["run_id"]}) == 3
    assert repository.get_run_by_client_request_id(
        "user-a",
        "enqueue-shared-0001",
    )["run_id"] == first["run_id"]
    assert repository.get_run_by_client_request_id(
        "user-b",
        "enqueue-shared-0001",
    )["run_id"] == other_user["run_id"]


def test_idempotent_replay_returns_existing_run_before_quota_check(workflow_db) -> None:
    repository, _ = workflow_db
    first = repository.create_run(
        "user-a",
        run_id="idempotent-quota-first",
        client_request_id="enqueue-quota-0001",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "idempotent-quota-first", "copy_text": "copy"}],
        max_active_items=20,
    )
    for index in range(1, 20):
        repository.create_run(
            "user-a",
            run_id=f"idempotent-quota-fill-{index}",
            client_request_id=f"enqueue-quota-{index + 1:04d}",
            preset_snapshot={"steps": {}},
            items=[{"project_name": f"idempotent-quota-fill-{index}", "copy_text": "copy"}],
            max_active_items=20,
        )

    replay = repository.create_run(
        "user-a",
        run_id="must-not-be-created",
        client_request_id="enqueue-quota-0001",
        preset_snapshot={"steps": {"changed": True}},
        items=[{"project_name": "must-not-be-created", "copy_text": "changed"}],
        max_active_items=20,
    )

    assert repository.count_active_items("user-a") == 20
    assert replay["run_id"] == first["run_id"]
    assert replay["preset_snapshot"] == first["preset_snapshot"]
    assert repository.get_run("user-a", "must-not-be-created") is None


def test_pause_request_is_durable_and_resume_preserves_or_advances_binding(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="pause")["items"][0]

    paused = repository.request_item_pause(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
    )
    assert paused is not None
    assert paused["status"] == "paused"
    assert paused["pause_requested"] is True
    assert paused["paused_at"]

    resumed = repository.resume_paused_item(
        "user-a",
        item["item_id"],
        expected_version=paused["version"],
    )
    assert resumed is not None
    assert resumed["status"] == "pending"
    assert resumed["pause_requested"] is False
    assert resumed["paused_at"] == ""

    running = repository.bind_task(
        "user-a",
        item["item_id"],
        expected_version=resumed["version"],
        task_id="task-long",
        current_step=1,
        current_phase="forbidden_check",
    )
    assert running is not None
    requested = repository.request_item_pause(
        "user-a",
        item["item_id"],
        expected_version=running["version"],
    )
    assert requested is not None
    assert requested["status"] == "running"
    assert requested["current_task_id"] == "task-long"

    withdrawn = repository.resume_paused_item(
        "user-a",
        item["item_id"],
        expected_version=requested["version"],
    )
    assert withdrawn is not None
    assert withdrawn["status"] == "running"
    assert withdrawn["current_task_id"] == "task-long"
    assert withdrawn["pause_requested"] is False


def test_running_pause_is_consumed_only_after_next_phase_is_persisted(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="pause-next")["items"][0]
    running = repository.bind_task(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        task_id="task-phase-1",
        current_step=1,
        current_phase="title_generate",
    )
    requested = repository.request_item_pause(
        "user-a",
        item["item_id"],
        expected_version=running["version"],
    )
    assert requested is not None
    moved = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=requested["version"],
        expected_statuses=("running",),
        status="pending",
        current_step=2,
        current_phase="step_task",
        current_task_id="",
        task_bound_at="",
    )
    assert moved is not None
    paused = repository.pause_requested_item(
        "user-a",
        item["item_id"],
        expected_version=moved["version"],
    )
    assert paused is not None
    assert paused["status"] == "paused"
    assert paused["current_step"] == 2
    assert paused["current_phase"] == "step_task"


def test_task_center_query_search_pagination_and_user_scope(workflow_db) -> None:
    repository, _ = workflow_db
    repository.create_run(
        "user-a",
        run_id="query-a-literal",
        name="100%_literal",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "literal-project", "copy_text": "copy alpha"}],
    )
    repository.create_run(
        "user-a",
        run_id="query-a-second",
        name="second",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "second-project", "copy_text": "copy beta"}],
    )
    repository.create_run(
        "user-b",
        run_id="query-b",
        name="100%_literal",
        preset_snapshot={"steps": {}},
        items=[{"project_name": "other-project", "copy_text": "copy alpha"}],
    )

    literal = repository.query_runs("user-a", query="100%_", page=1, page_size=10)
    assert [run["run_id"] for run in literal["runs"]] == ["query-a-literal"]
    assert literal["total"] == 1
    assert literal["counts"]["active"] == 2
    page1 = repository.query_runs("user-a", group="active", page=1, page_size=1)
    page2 = repository.query_runs("user-a", group="active", page=2, page_size=1)
    assert page1["has_more"] is True
    assert page2["has_more"] is False
    assert page1["runs"][0]["run_id"] != page2["runs"][0]["run_id"]


def _finish_run(repository: WorkflowRepository, run: dict, status: str = "completed") -> dict:
    item = run["items"][0]
    terminal = repository.compare_and_set_item(
        item["user_id"],
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status=status,
        current_phase=status,
        finalized_at=datetime.now(timezone.utc).isoformat(),
    )
    assert terminal is not None
    current = repository.get_run(item["user_id"], run["run_id"], include_items=False)
    assert current is not None
    updated = repository.compare_and_set_run_status(
        item["user_id"],
        run["run_id"],
        expected_version=current["version"],
        expected_statuses=("active",),
        status=status,
    )
    assert updated is not None
    return updated


def test_terminal_pages_use_terminal_timestamp_not_archive_or_update_time(workflow_db) -> None:
    repository, _ = workflow_db
    older = _finish_run(repository, _create_run(repository, prefix="terminal-older"))
    newer = _finish_run(repository, _create_run(repository, prefix="terminal-newer"))
    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute(
            "UPDATE workflow_runs SET completed_at = ?, updated_at = ? WHERE run_id = ?",
            ((now - timedelta(days=2)).isoformat(), now.isoformat(), older["run_id"]),
        )
        conn.execute(
            "UPDATE workflow_runs SET completed_at = ?, updated_at = ? WHERE run_id = ?",
            ((now - timedelta(days=1)).isoformat(), (now - timedelta(days=3)).isoformat(), newer["run_id"]),
        )

    page1 = repository.query_runs("user-a", group="completed", page=1, page_size=1)
    page2 = repository.query_runs("user-a", group="completed", page=2, page_size=1)
    assert [run["run_id"] for run in page1["runs"]] == [newer["run_id"]]
    assert [run["run_id"] for run in page2["runs"]] == [older["run_id"]]


def test_terminal_archive_delete_version_and_finalization_guards(workflow_db) -> None:
    repository, _ = workflow_db
    active = _create_run(repository, prefix="hide-active")
    with pytest.raises(WorkflowConflictError, match="cancelled before hiding"):
        repository.soft_delete_run(
            "user-a",
            active["run_id"],
            expected_version=active["version"],
        )

    run = _create_run(repository, prefix="hide-terminal")
    item = run["items"][0]
    terminal_item = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="completed",
        current_phase="completed",
    )
    assert terminal_item is not None
    current = repository.get_run("user-a", run["run_id"], include_items=False)
    completed = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=current["version"],
        expected_statuses=("active",),
        status="completed",
    )
    with pytest.raises(WorkflowConflictError, match="still finalizing"):
        repository.soft_delete_run(
            "user-a",
            run["run_id"],
            expected_version=completed["version"],
        )

    finalized = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=terminal_item["version"],
        expected_statuses=("completed",),
        finalized_at=datetime.now(timezone.utc).isoformat(),
    )
    assert finalized is not None
    current = repository.get_run("user-a", run["run_id"], include_items=False)
    assert repository.archive_run(
        "user-a",
        run["run_id"],
        expected_version=current["version"] - 1,
    ) is None
    archived = repository.archive_run(
        "user-a",
        run["run_id"],
        expected_version=current["version"],
    )
    assert archived is not None and archived["archived_at"]
    deleted = repository.soft_delete_run(
        "user-a",
        run["run_id"],
        expected_version=archived["version"],
    )
    assert deleted is not None and deleted["deleted_at"]
    assert repository.get_run("user-a", run["run_id"]) is None


def test_history_maintenance_archives_at_seven_and_purges_at_ninety_days(workflow_db) -> None:
    repository, _ = workflow_db
    archive_run = _finish_run(repository, _create_run(repository, prefix="archive-old"))
    purge_run = _finish_run(repository, _create_run(repository, prefix="purge-old"))
    now = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute(
            "UPDATE workflow_runs SET completed_at = ?, updated_at = ? WHERE run_id = ?",
            ((now - timedelta(days=7)).isoformat(), (now - timedelta(days=7)).isoformat(), archive_run["run_id"]),
        )
        conn.execute(
            "UPDATE workflow_runs SET completed_at = ?, updated_at = ? WHERE run_id = ?",
            ((now - timedelta(days=90)).isoformat(), (now - timedelta(days=90)).isoformat(), purge_run["run_id"]),
        )

    result = repository.maintain_history(archive_after_days=7, delete_after_days=90)
    assert result == {"archived": 2, "deleted": 1}
    archived = repository.get_run("user-a", archive_run["run_id"], include_items=False)
    assert archived is not None and archived["archived_at"]
    assert repository.get_run("user-a", purge_run["run_id"], include_items=False) is None


def test_step5_phases_cas_stale_version_and_late_advance_guard(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="phases")["items"][0]

    generated = repository.bind_task(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        task_id="task-subtitle-generate",
        current_step=5,
        current_phase=PHASE_SUBTITLE_GENERATE,
    )
    assert generated is not None
    assert generated["current_phase"] == PHASE_SUBTITLE_GENERATE
    assert generated["attempt"] == 1

    keywords = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=generated["version"],
        expected_statuses=("running",),
        current_phase=PHASE_SUBTITLE_KEYWORDS,
        current_task_id="task-subtitle-keywords",
    )
    assert keywords is not None
    assert keywords["current_phase"] == PHASE_SUBTITLE_KEYWORDS

    rendered = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=keywords["version"],
        expected_statuses=("running",),
        current_phase=PHASE_SUBTITLE_RENDER,
        current_task_id="task-subtitle-render",
    )
    assert rendered is not None
    assert rendered["current_phase"] == PHASE_SUBTITLE_RENDER

    assert repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=keywords["version"],
        status="completed",
    ) is None

    timed_out = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=rendered["version"],
        expected_statuses=("running",),
        status="failed",
        failed_step=5,
        failed_phase=PHASE_SUBTITLE_RENDER,
        error_summary="watchdog timeout",
    )
    assert timed_out is not None
    assert timed_out["status"] == "failed"

    # A zombie task may finish after the watchdog. Even with the latest
    # version, the atomic running-state guard prevents it from advancing.
    assert repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=timed_out["version"],
        expected_statuses=("running",),
        status="running",
        current_step=6,
        current_phase="step_task",
    ) is None


def test_completed_hard_timeout_recovery_is_atomic_and_strictly_guarded(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, prefix="timeout-recovery")
    item = run["items"][0]
    running = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id="task-late",
        task_bound_at=datetime.now(timezone.utc).isoformat(),
    )
    failed = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="failed",
        failed_step=5,
        failed_phase=PHASE_SUBTITLE_RENDER,
        error_summary="任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="",
    )
    current_run = repository.get_run("user-a", run["run_id"], include_items=False)
    failed_run = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=current_run["version"],
        expected_statuses=("active",),
        status="failed",
    )
    assert failed_run is not None

    assert repository.recover_completed_hard_timeout_item(
        "user-b",
        item["item_id"],
        task_id="task-late",
        expected_version=failed["version"],
    ) is None
    assert repository.recover_completed_hard_timeout_item(
        "user-a",
        item["item_id"],
        task_id="wrong-task",
        expected_version=failed["version"],
    ) is None

    recovered = repository.recover_completed_hard_timeout_item(
        "user-a",
        item["item_id"],
        task_id="task-late",
        expected_version=failed["version"],
    )

    assert recovered is not None
    assert recovered["status"] == "running"
    assert recovered["current_task_id"] == "task-late"
    assert recovered["failed_step"] is None
    assert recovered["failed_phase"] == ""
    assert recovered["error_summary"] == ""
    assert recovered["failure_code"] == ""
    assert recovered["failed_at"] == ""
    active_run = repository.get_run("user-a", run["run_id"], include_items=False)
    assert active_run["status"] == "active"
    assert active_run["item_running"] == 1
    assert active_run["item_failed"] == 0


def test_hard_timeout_recovery_rejects_cancelled_or_ordinary_failures(workflow_db) -> None:
    repository, _ = workflow_db
    for prefix, error_summary, failure_code, cancel_requested in (
        ("ordinary", "普通业务失败", "BUSINESS_FAILURE", False),
        ("misleading-ordinary", "任务硬超时（300 秒）", "BUSINESS_FAILURE", False),
        ("cancelled-timeout", "任务硬超时（1200 秒）", "TASK_HARD_TIMEOUT", True),
    ):
        run = _create_run(repository, prefix=prefix)
        item = run["items"][0]
        running = repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("pending",),
            status="running",
            current_task_id=f"task-{prefix}",
            cancel_requested=cancel_requested,
        )
        failed = repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=running["version"],
            expected_statuses=("running",),
            status="failed",
            error_summary=error_summary,
            failure_code=failure_code,
        )
        assert repository.recover_completed_hard_timeout_item(
            "user-a",
            item["item_id"],
            task_id=f"task-{prefix}",
            expected_version=failed["version"],
        ) is None


def test_hard_timeout_recovery_status_excludes_terminal_or_missing_bound_tasks(
    workflow_db,
) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, prefix="recovery-status")
    item = run["items"][0]
    task_id = "task-recovery-status"
    running = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=task_id,
    )
    failed = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="failed",
        error_summary="任务硬超时（1200 秒），原任务仍可能在后台结束",
        failure_code="TASK_HARD_TIMEOUT",
    )
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, task_type, status, created_at, updated_at
            ) VALUES (?, 'user-a', 'subtitle_render', 'pending', ?, ?)
            """,
            (task_id, now, now),
        )

    for task_status in ("pending", "queued", "running", "completed"):
        with get_connection() as conn:
            conn.execute(
                "UPDATE async_tasks SET status = ? WHERE task_id = ?",
                (task_status, task_id),
            )
        assert repository.get_hard_timeout_recovery_task_status(
            "user-a",
            item["item_id"],
        ) == task_status
        assert item["item_id"] in {
            value["item_id"] for value in repository.list_reconcilable_items(limit=10)
        }

    for task_status in ("failed", "cancelled"):
        with get_connection() as conn:
            conn.execute(
                "UPDATE async_tasks SET status = ? WHERE task_id = ?",
                (task_status, task_id),
            )
        assert repository.get_hard_timeout_recovery_task_status(
            "user-a",
            item["item_id"],
        ) is None
        assert item["item_id"] not in {
            value["item_id"] for value in repository.list_reconcilable_items(limit=10)
        }

    with get_connection() as conn:
        conn.execute("DELETE FROM async_tasks WHERE task_id = ?", (task_id,))
    assert repository.get_hard_timeout_recovery_task_status(
        "user-a",
        item["item_id"],
    ) is None
    assert repository.get_hard_timeout_recovery_task_status(
        "user-b",
        item["item_id"],
    ) is None
    assert failed["status"] == "failed"


def test_reconcilable_active_item_is_not_starved_by_over_limit_timeout_recovery(
    workflow_db,
) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, count=8, prefix="reconcile-priority")
    recovery_items = run["items"][:-1]
    active_item = run["items"][-1]
    now = datetime.now(timezone.utc).isoformat()

    for index, item in enumerate(recovery_items):
        task_id = f"task-recovery-priority-{index}"
        running = repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("pending",),
            status="running",
            current_task_id=task_id,
        )
        failed = repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=running["version"],
            expected_statuses=("running",),
            status="failed",
            error_summary="任务硬超时（1200 秒），原任务仍可能在后台结束",
            failure_code="TASK_HARD_TIMEOUT",
        )
        assert failed is not None
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO async_tasks (
                    task_id, user_id, task_type, status, created_at, updated_at
                ) VALUES (?, 'user-a', 'subtitle_render', 'running', ?, ?)
                """,
                (task_id, now, now),
            )

    rows = repository.list_reconcilable_items(limit=5)

    assert len(recovery_items) > 5
    assert len(rows) == 5
    assert rows[0]["item_id"] == active_item["item_id"]
    assert active_item["item_id"] in {row["item_id"] for row in rows}


def test_reconcilable_batch_round_robins_users_before_taking_second_item(workflow_db) -> None:
    repository, _ = workflow_db
    for index, user_id in enumerate(("user-a", "user-b", "user-c")):
        _create_run(
            repository,
            user_id=user_id,
            count=4,
            prefix=f"reconcile-user-{index}",
        )

    rows = repository.list_reconcilable_items(limit=3)

    assert len(rows) == 3
    assert {row["user_id"] for row in rows} == {"user-a", "user-b", "user-c"}


def test_reconcilable_cursor_reaches_users_beyond_one_batch(workflow_db) -> None:
    repository, _ = workflow_db
    now = datetime.now(timezone.utc).isoformat()
    users = [f"cursor-user-{index:04d}" for index in range(1001)]
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO workflow_runs (
                run_id, user_id, preset_snapshot_json, status,
                item_total, item_pending, created_at, updated_at
            ) VALUES (?, ?, '{}', 'active', 1, 1, ?, ?)
            """,
            [(f"cursor-run-{index:04d}", user_id, now, now) for index, user_id in enumerate(users)],
        )
        conn.executemany(
            """
            INSERT INTO workflow_run_items (
                item_id, run_id, user_id, item_index, project_name,
                copy_text, current_phase, status, created_at, updated_at
            ) VALUES (?, ?, ?, 0, ?, 'copy', 'forbidden_check', 'pending', ?, ?)
            """,
            [
                (
                    f"cursor-item-{index:04d}",
                    f"cursor-run-{index:04d}",
                    user_id,
                    f"cursor-project-{index:04d}",
                    now,
                    now,
                )
                for index, user_id in enumerate(users)
            ],
        )

    first = repository.list_reconcilable_items(limit=1000)
    second = repository.list_reconcilable_items(
        limit=1000,
        after_user_rank=first[-1]["_reconcile_user_rank"],
        after_user_id=first[-1]["user_id"],
    )

    assert len(first) == len(second) == 1000
    assert users[-1] not in {item["user_id"] for item in first}
    assert users[-1] in {item["user_id"] for item in second}


def test_reconcilable_composite_cursor_eventually_covers_deep_items_and_persists(
    workflow_db,
) -> None:
    repository, _ = workflow_db
    now = datetime.now(timezone.utc).isoformat()
    users = [f"deep-user-{index:03d}" for index in range(100)]
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO workflow_runs (
                run_id, user_id, preset_snapshot_json, status,
                item_total, item_pending, created_at, updated_at
            ) VALUES (?, ?, '{}', 'active', 20, 20, ?, ?)
            """,
            [(f"deep-run-{index:03d}", user_id, now, now) for index, user_id in enumerate(users)],
        )
        conn.executemany(
            """
            INSERT INTO workflow_run_items (
                item_id, run_id, user_id, item_index, project_name,
                copy_text, current_phase, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'copy', 'forbidden_check', 'pending', ?, ?)
            """,
            [
                (
                    f"deep-item-{user_index:03d}-{item_index:02d}",
                    f"deep-run-{user_index:03d}",
                    user_id,
                    item_index,
                    f"deep-project-{user_index:03d}-{item_index:02d}",
                    now,
                    now,
                )
                for user_index, user_id in enumerate(users)
                for item_index in range(20)
            ],
        )

    first = repository.list_reconcilable_items(limit=1000)
    first_cursor = (first[-1]["_reconcile_user_rank"], first[-1]["user_id"])
    repository.set_reconcile_cursor(*first_cursor)
    assert repository.get_reconcile_cursor() == first_cursor

    restarted_repository = WorkflowRepository()
    persisted_cursor = restarted_repository.get_reconcile_cursor()
    second = restarted_repository.list_reconcilable_items(
        limit=1000,
        after_user_rank=persisted_cursor[0],
        after_user_id=persisted_cursor[1],
    )

    assert len(first) == len(second) == 1000
    assert max(item["item_index"] for item in first) == 9
    assert min(item["item_index"] for item in second) == 10
    assert len({item["item_id"] for item in first + second}) == 2000


def test_item_execution_tasks_are_user_scoped_safe_and_keep_history(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, prefix="execution-log")
    item = run["items"][0]
    target_context = {
        "workflow_id": run["run_id"],
        "workflow_item_id": item["item_id"],
        "workflow_step_index": 5,
        "workflow_phase": PHASE_SUBTITLE_RENDER,
    }
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        task_rows = [
            ("task-business", "user-a", item["project_name"], "step5_subtitle", "subtitle_render", "subtitle", "subtitle-1:1", "completed", "任务已完成", json.dumps(target_context, ensure_ascii=False, indent=2)),
            ("task-advance", "user-a", item["project_name"], "step5_subtitle", "workflow_advance", "io", "io-1:1", "completed", "任务已完成", json.dumps(target_context, ensure_ascii=False, separators=(",", ":"))),
            ("task-bad-step", "user-a", item["project_name"], "step5_subtitle", "subtitle_generate", "gpu", "", "completed", "任务已完成", json.dumps({**target_context, "workflow_step_index": "bad", "last_worker_id": "gpu-0-2:1"})),
            ("task-false-positive", "user-a", "another-project", "step1_copywriting", "title", "io", "io-1:2", "completed", "任务已完成", json.dumps({"workflow_item_id": "another-item", "note": item["item_id"]})),
            ("task-other-user", "user-b", item["project_name"], "step5_subtitle", "subtitle_render", "subtitle", "subtitle-2:1", "completed", "任务已完成", json.dumps(target_context)),
        ]
        conn.executemany(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type, queue_name,
                worker_id, status, message, context_json,
                created_at, updated_at, started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*row, now, now, now, now) for row in task_rows],
        )
        conn.executemany(
            """
            INSERT INTO async_task_events (
                task_id, user_id, project_name, step_key, task_type, queue_name,
                worker_id, event, message, detail, level, stage, fields_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("task-business", "user-a", item["project_name"], "step5_subtitle", "subtitle_render", "subtitle", "subtitle-1:1", "字幕合成", "正在合成字幕视频 42%", "must not leak", "user", "字幕合成", json.dumps({"progress": 0.42, "progress_visible": True}), now),
                ("task-business", "user-a", item["project_name"], "step5_subtitle", "subtitle_render", "subtitle", "subtitle-1:1", "技术诊断", "secret", "traceback", "tech", "诊断", json.dumps({"progress": 0.5}), now),
                ("task-business", "user-a", item["project_name"], "step5_subtitle", "subtitle_render", "subtitle", "subtitle-1:1", "字幕收尾", "正在保存字幕视频", "private diagnostic", "user", "字幕收尾", json.dumps({"progress": 0.84, "progress_visible": True}), now),
                ("task-bad-step", "user-a", item["project_name"], "step5_subtitle", "subtitle_generate", "gpu", "", "开始", "", "", "user", "开始", json.dumps({"progress": 0.1, "progress_visible": False}), now),
            ],
        )

    tasks = repository.list_item_execution_tasks("user-a", item["item_id"])

    assert [task["task_id"] for task in tasks] == ["task-advance", "task-bad-step", "task-business"]
    by_id = {task["task_id"]: task for task in tasks}
    assert by_id["task-advance"]["internal"] is True
    assert by_id["task-business"]["internal"] is False
    assert len(by_id["task-business"]["events"]) == 2
    assert [event["id"] for event in by_id["task-business"]["events"]] == sorted(
        event["id"] for event in by_id["task-business"]["events"]
    )
    event = by_id["task-business"]["events"][0]
    assert event["event"] == "字幕合成"
    assert event["message"] == "正在合成字幕视频 42%"
    assert event["progress"] == 0.42
    assert "detail" not in event
    assert by_id["task-business"]["events"][1]["event"] == "字幕收尾"
    assert by_id["task-bad-step"]["step_index"] == 0
    assert by_id["task-bad-step"]["worker_id"] == "gpu-0-2:1"
    assert "progress" not in by_id["task-bad-step"]["events"][0]
    assert [
        task["task_id"]
        for task in repository.list_item_execution_tasks("user-b", item["item_id"])
    ] == ["task-other-user"]
    for task in tasks:
        assert "context_json" not in task
        assert "payload_json" not in task
        assert "error" not in task


def test_paused_copy_can_be_edited_before_forbidden_word_retry(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="paused-copy")["items"][0]
    paused = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="paused",
        current_phase="forbidden_check",
        error_summary="命中违禁词",
    )
    assert paused is not None

    retried = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=paused["version"],
        expected_statuses=("paused",),
        status="running",
        copy_text="这是修改后的合规文案。",
        generated_title="",
        current_phase="forbidden_check",
        error_summary="",
        increment_attempt=True,
    )
    assert retried is not None
    assert retried["copy_text"] == "这是修改后的合规文案。"
    assert retried["attempt"] == 1


def test_run_counts_quota_and_project_context_are_user_scoped(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, count=4, prefix="counts")
    items = run["items"]

    transitions = [
        (items[0], {"status": "running"}),
        (items[1], {"status": "completed"}),
        (items[2], {"status": "failed", "failed_step": 3}),
        (items[3], {"status": "paused"}),
    ]
    for item, changes in transitions:
        assert repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("pending",),
            **changes,
        ) is not None

    stored = repository.get_run("user-a", run["run_id"])
    assert stored is not None
    assert (stored["item_pending"], stored["item_running"], stored["item_done"]) == (0, 1, 1)
    assert (stored["item_failed"], stored["item_paused"], stored["item_cancelled"]) == (1, 1, 0)
    assert repository.aggregate_run_counts("user-a", run["run_id"]) == {
        "cancelled": 0,
        "completed": 1,
        "failed": 1,
        "paused": 1,
        "pending": 0,
        "running": 1,
        "total": 4,
    }

    context = repository.get_batch_context_by_project("user-a", items[0]["project_name"])
    assert context is not None
    assert context["run"]["run_id"] == run["run_id"]
    assert context["item"]["item_id"] == items[0]["item_id"]
    assert repository.get_batch_context_by_project("user-b", items[0]["project_name"]) is None

    _create_run(repository, prefix="quota-paused", status="paused")
    assert repository.get_user_quota_state("user-a") == {
        "active_runs": 2,
        "active_items": 3,
        "active_item_limit": 20,
        "can_add_item": True,
        "can_create_run": True,
    }
    assert repository.count_active_runs("user-b") == 0


def test_running_cancel_and_takeover_keep_task_bound_until_terminal_advance(workflow_db) -> None:
    repository, _ = workflow_db
    run = _create_run(repository, count=3, prefix="stops")
    running_source, pending_source, takeover_source = run["items"]
    running = repository.bind_task(
        "user-a",
        running_source["item_id"],
        expected_version=running_source["version"],
        task_id="task-still-running",
        current_step=3,
        current_phase="step_task",
    )
    takeover_running = repository.bind_task(
        "user-a",
        takeover_source["item_id"],
        expected_version=takeover_source["version"],
        task_id="task-takeover-running",
        current_step=4,
        current_phase="step_task",
    )
    assert running is not None and takeover_running is not None

    cancel_requested = repository.request_item_cancel(
        "user-a",
        running["item_id"],
        expected_version=running["version"],
        reason="用户取消",
    )
    assert cancel_requested is not None
    assert cancel_requested["status"] == "running"
    assert cancel_requested["current_task_id"] == "task-still-running"
    assert cancel_requested["cancel_requested"] is True
    assert cancel_requested["cancelled_at"] == ""

    takeover_requested = repository.request_item_takeover(
        "user-a",
        takeover_running["item_id"],
        expected_version=takeover_running["version"],
    )
    assert takeover_requested is not None
    assert takeover_requested["status"] == "running"
    assert takeover_requested["current_task_id"] == "task-takeover-running"
    assert takeover_requested["takeover_requested"] is True
    assert takeover_requested["cancelled_at"] == ""

    pending_cancelled = repository.request_item_cancel(
        "user-a",
        pending_source["item_id"],
        expected_version=pending_source["version"],
    )
    assert pending_cancelled is not None
    assert pending_cancelled["status"] == "cancelled"
    assert pending_cancelled["current_task_id"] == ""
    assert pending_cancelled["cancelled_at"]


def test_schema_has_foreign_keys_indexes_and_does_not_change_async_tasks(workflow_db) -> None:
    _, db_path = workflow_db
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        tables = {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {"workflow_presets", "workflow_runs", "workflow_run_items"} <= tables

        item_foreign_keys = conn.execute("PRAGMA foreign_key_list(workflow_run_items)").fetchall()
        assert {str(row["table"]) for row in item_foreign_keys} == {"workflow_runs"}
        indexes = {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        assert {
            "idx_workflow_presets_user_name",
            "idx_workflow_runs_user_status_updated",
            "idx_workflow_runs_user_client_request",
            "idx_workflow_items_run_order",
            "idx_workflow_items_user_status_updated",
            "idx_workflow_items_user_project",
            "idx_workflow_items_current_task",
        } <= indexes
        async_columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(async_tasks)")
        }
        assert "workflow_item_id" not in async_columns

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workflow_run_items (
                    item_id, run_id, user_id, item_index, project_name, copy_text,
                    created_at, updated_at
                ) VALUES ('orphan', 'missing-run', 'user-a', 0, 'orphan-project', 'copy', 'now', 'now')
                """
            )


def test_two_threads_cannot_win_the_same_item_version(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="concurrent")["items"][0]
    barrier = Barrier(2)

    def claim(task_id: str):
        barrier.wait(timeout=5)
        return repository.bind_task(
            "user-a",
            item["item_id"],
            expected_version=item["version"],
            task_id=task_id,
            current_step=2,
            current_phase="step_task",
            expected_statuses=("pending",),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(claim, ("task-a", "task-b")))

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    stored = repository.get_item("user-a", item["item_id"])
    assert stored is not None
    assert stored["current_task_id"] in {"task-a", "task-b"}
    assert stored["version"] == 1


def test_active_run_quota_is_atomic_across_concurrent_creates(workflow_db) -> None:
    repository, _ = workflow_db
    barrier = Barrier(2)

    def create(prefix: str):
        barrier.wait(timeout=5)
        try:
            return repository.create_run(
                "quota-user",
                run_id=f"run-{prefix}",
                preset_snapshot={"steps": {}},
                items=_items(1, prefix=prefix),
                max_active_runs=1,
            )
        except WorkflowQuotaExceededError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(create, ("quota-a", "quota-b")))

    assert sum(result is not None for result in results) == 1
    assert repository.count_active_runs("quota-user") == 1


def test_failed_run_reactivation_uses_the_same_atomic_quota(workflow_db) -> None:
    repository, _ = workflow_db
    active = repository.create_run(
        "quota-user",
        run_id="run-active",
        preset_snapshot={"steps": {}},
        items=_items(1, prefix="reactivate-active"),
    )
    failed = repository.create_run(
        "quota-user",
        run_id="run-failed",
        preset_snapshot={"steps": {}},
        items=_items(1, prefix="reactivate-failed"),
        status="failed",
    )

    with pytest.raises(WorkflowQuotaExceededError):
        repository.reactivate_failed_run_with_quota(
            "quota-user",
            failed["run_id"],
            max_active_runs=1,
        )
    assert repository.get_run("quota-user", failed["run_id"], include_items=False)["status"] == "failed"

    cancelled = repository.compare_and_set_run_status(
        "quota-user",
        active["run_id"],
        expected_version=active["version"],
        expected_statuses=("active",),
        status="cancelled",
    )
    assert cancelled is not None
    resumed = repository.reactivate_failed_run_with_quota(
        "quota-user",
        failed["run_id"],
        max_active_runs=1,
    )
    assert resumed is not None and resumed["status"] == "active"


def test_terminal_failure_metadata_is_persisted(workflow_db) -> None:
    repository, _ = workflow_db
    item = _create_run(repository, prefix="terminal-failure")["items"][0]

    failed = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="failed",
        failed_step=3,
        failed_phase="step_task",
        error_summary="内容安全违规",
        retry_blocked=True,
        failure_code="CONTENT_SAFETY_VIOLATION",
    )

    assert failed is not None
    assert failed["retry_blocked"] is True
    assert failed["failure_code"] == "CONTENT_SAFETY_VIOLATION"


def test_json_and_status_validation_fail_fast(workflow_db) -> None:
    repository, _ = workflow_db
    with pytest.raises(WorkflowValidationError, match="not valid JSON"):
        repository.create_preset(
            "user-a",
            name="bad-json",
            snapshot={"threshold": float("nan")},
        )
    with pytest.raises(WorkflowValidationError, match="invalid run status"):
        repository.create_run(
            "user-a",
            preset_snapshot={},
            items=_items(1, prefix="bad-status"),
            status="unknown",
        )

    preset = repository.create_preset("user-a", preset_id="corrupt", name="corrupt", snapshot={})
    with get_connection() as conn:
        conn.execute(
            "UPDATE workflow_presets SET snapshot_json = '{bad json' WHERE preset_id = ?",
            (preset["preset_id"],),
        )
    with pytest.raises(WorkflowDataError, match="invalid persisted preset snapshot"):
        repository.get_preset("user-a", preset["preset_id"])

    assert repository.list_runs("user-b") == []
    with pytest.raises(WorkflowConflictError):
        repository.create_preset("user-a", preset_id="corrupt", name="other", snapshot={})
