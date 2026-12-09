from __future__ import annotations

import importlib
import sys
import types
import asyncio
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import app.api.deps as deps
import app.core.local_db as local_db
from app.api.task_manager import TaskInfo, TaskManager, TaskStatus


@pytest.fixture()
def metahuman(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    deps._project_service = None
    deps._task_manager = None
    if "moviepy.editor" not in sys.modules:
        moviepy_editor = types.ModuleType("moviepy.editor")
        moviepy_editor.AudioFileClip = object
        sys.modules["moviepy.editor"] = moviepy_editor
    fake_video_service = types.ModuleType("app.services.video_generation_service")
    fake_video_service.get_video_generation_service = lambda: object()
    sys.modules["app.services.video_generation_service"] = fake_video_service
    module = sys.modules.get("app.api.routers.video_generation")
    module = module or importlib.import_module("app.api.routers.video_generation")
    module.project_service = deps.get_project_service()
    yield module
    deps._project_service = None
    deps._task_manager = None
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _write_video(path: Path, *, frames: int = 4) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        5.0,
        (32, 32),
    )
    assert writer.isOpened()
    rng = np.random.default_rng(7)
    for _ in range(frames):
        writer.write(rng.integers(0, 255, (32, 32, 3), dtype=np.uint8))
    writer.release()


def _persist_task(module, task_id: str, project_name: str, *, status: str = "running") -> None:
    now = "2026-08-12T12:00:00+08:00"
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, payload_json, worker_id, attempts,
                fair_claim_started_at, status, created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', 'metahuman_generate', ?, 'gpu-0-1:1', 1,
                      'claim-1', ?, ?, ?)
            """,
            (
                task_id,
                project_name,
                module.get_task_manager()._json_dumps(
                    {
                        "args": [{"project_name": project_name, "user_id": "user-a"}],
                        "kwargs": {},
                        "pass_task_id": True,
                    }
                ),
                status,
                now,
                now,
            ),
        )


def _persist_local_metahuman_task(
    module,
    task_id: str,
    project_name: str,
    *,
    status: str = "pending",
) -> None:
    now = "2026-08-12T12:00:00+08:00"
    payload = {"project_name": project_name, "user_id": "user-a"}
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, payload_json, status,
                created_at, updated_at
            ) VALUES (?, 'user-a', ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', '', ?, ?, ?, ?)
            """,
            (
                task_id,
                project_name,
                module.get_task_manager()._json_dumps(
                    {"args": [payload], "kwargs": {}, "pass_task_id": True}
                ),
                status,
                now,
                now,
            ),
        )


def _set_processing_step(module, project_name: str, task_id: str) -> None:
    processing = module._build_metahuman_processing_updates(
        task_id=task_id,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    module.project_service.update_step(
        project_name,
        "step3_metahuman",
        processing,
        "user-a",
    )


def test_invalid_partial_is_not_published_or_exposed(metahuman, tmp_path: Path) -> None:
    invalid = tmp_path / "data" / "projects" / "partial.mp4"
    invalid.parent.mkdir(parents=True, exist_ok=True)
    invalid.write_bytes(b"broken")
    with pytest.raises(RuntimeError):
        metahuman._validate_generated_video_file(invalid)
    assert metahuman._is_publishable_project_video(invalid) is False


def test_valid_legacy_mp4_is_hidden_while_step3_is_failed(metahuman) -> None:
    project_name = "hidden-legacy-partial"
    metahuman.project_service.create_project(project_name, "user-a")
    legacy = metahuman.project_service.get_output_dir(project_name, 2, "user-a") / (
        "metahuman_video.mp4"
    )
    _write_video(legacy, frames=12)
    metahuman.project_service.update_step(
        project_name,
        "step3_metahuman",
        {
            "completed": False,
            "status": "error",
            "project_video_path": str(legacy),
        },
        "user-a",
    )
    assert metahuman.project_service.resolve_final_video_path(
        project_name, "user-a"
    ) == ""


def test_terminal_hook_closes_step3_when_handler_never_started(metahuman) -> None:
    project_name = "pre-handler-failure"
    task_id = "metafail001"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_task(metahuman, task_id, project_name, status="failed")
    processing = metahuman._build_metahuman_processing_updates(
        task_id=task_id,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    metahuman.project_service.update_step(
        project_name, "step3_metahuman", processing, "user-a"
    )
    info = metahuman.get_task_manager().get(task_id)
    assert info is not None
    assert metahuman.reconcile_terminal_metahuman_project_failure(info)
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["status"] == "error"
    assert step["completed"] is False


def test_local_executor_pre_handler_failure_closes_owned_processing_step(
    metahuman,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_name = "local-pre-handler-failure"
    task_id = "metalocal001"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_local_metahuman_task(metahuman, task_id, project_name)
    _set_processing_step(metahuman, project_name, task_id)
    manager = metahuman.get_task_manager()
    handler_called = False

    @contextmanager
    def fail_before_handler(_info):
        raise RuntimeError("project write scope failed before handler")
        yield  # pragma: no cover

    def handler(_task_id: str, _payload: dict) -> dict:
        nonlocal handler_called
        handler_called = True
        return {}

    monkeypatch.setattr(manager, "_ordinary_project_write_scope", fail_before_handler)
    manager._run(
        task_id,
        handler,
        ({"project_name": project_name, "user_id": "user-a"},),
        {},
        pass_task_id=True,
    )

    assert handler_called is False
    assert manager.get(task_id).status == TaskStatus.FAILED
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["task_id"] == task_id
    assert step["status"] == "error"
    assert step["completed"] is False


def test_local_executor_terminal_hook_cannot_overwrite_newer_task(
    metahuman,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_name = "local-stale-pre-handler-failure"
    old_task_id = "metalocalold1"
    new_task_id = "metalocalnew1"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_local_metahuman_task(metahuman, old_task_id, project_name)
    _set_processing_step(metahuman, project_name, new_task_id)
    manager = metahuman.get_task_manager()

    @contextmanager
    def fail_before_handler(_info):
        raise RuntimeError("stale project write scope failed")
        yield  # pragma: no cover

    monkeypatch.setattr(manager, "_ordinary_project_write_scope", fail_before_handler)
    manager._run(
        old_task_id,
        lambda *_args: {},
        ({"project_name": project_name, "user_id": "user-a"},),
        {},
        pass_task_id=True,
    )

    assert manager.get(old_task_id).status == TaskStatus.FAILED
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["task_id"] == new_task_id
    assert step["status"] == "processing"
    assert step["completed"] is False


def test_queue_disabled_startup_reconciles_only_rows_it_changed_to_failed(
    metahuman,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interrupted_project = "startup-interrupted"
    interrupted_task = "metastart001"
    terminal_project = "startup-already-terminal"
    terminal_task = "metastart002"
    stale_project = "startup-stale-generation"
    stale_task = "metastart003"
    newer_task = "metastart004"

    for project_name in (interrupted_project, terminal_project, stale_project):
        metahuman.project_service.create_project(project_name, "user-a")
    _persist_local_metahuman_task(metahuman, interrupted_task, interrupted_project)
    _persist_local_metahuman_task(
        metahuman,
        terminal_task,
        terminal_project,
        status="failed",
    )
    _persist_local_metahuman_task(metahuman, stale_task, stale_project)
    _set_processing_step(metahuman, interrupted_project, interrupted_task)
    _set_processing_step(metahuman, terminal_project, terminal_task)
    _set_processing_step(metahuman, stale_project, newer_task)

    notified: list[str] = []
    original_notify = TaskManager._notify_task_terminal_failure

    def capture_after_commit(manager: TaskManager, task_id: str) -> None:
        with local_db.get_connection() as conn:
            row = conn.execute(
                "SELECT status FROM async_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        assert row is not None and row["status"] == "failed"
        notified.append(task_id)
        original_notify(manager, task_id)

    monkeypatch.setattr(TaskManager, "_notify_task_terminal_failure", capture_after_commit)
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "local")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "true")
    restarted = TaskManager(max_workers=1)
    restarted._executor.shutdown(wait=True)

    assert notified == [interrupted_task, stale_task]
    interrupted = metahuman.project_service.get_project(interrupted_project, "user-a")[
        "steps"
    ]["step3_metahuman"]
    assert interrupted["task_id"] == interrupted_task
    assert interrupted["status"] == "error"

    # The task was already terminal before startup, so it was not selected and
    # its project state was not spuriously rewritten by the recovery pass.
    already_terminal = metahuman.project_service.get_project(terminal_project, "user-a")[
        "steps"
    ]["step3_metahuman"]
    assert already_terminal["status"] == "processing"

    # The interrupted task itself becomes failed, but its terminal hook is
    # fenced by the project generation token and cannot clobber a newer task.
    stale = metahuman.project_service.get_project(stale_project, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert stale["task_id"] == newer_task
    assert stale["status"] == "processing"


def test_queue_disabled_metahuman_submit_keeps_terminal_reconciliation_payload(
    metahuman,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_name = "local-durable-terminal-payload"
    metahuman.project_service.create_project(project_name, "user-a")
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "local")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    manager = TaskManager(max_workers=1)
    payload = {
        "project_name": project_name,
        "user_id": "user-a",
        "digital_human_id": "avatar-a",
    }

    task_id = manager.submit(
        "metahuman_generate",
        lambda _payload: {"ok": True},
        payload,
        task_context={
            "user_id": "user-a",
            "project_name": project_name,
            "step_key": "step3_metahuman",
        },
    )
    manager._executor.shutdown(wait=True)

    persisted = manager.get(task_id)
    assert persisted is not None and persisted.status == TaskStatus.COMPLETED
    assert persisted.payload["args"] == [payload]


def test_admin_cancellation_closes_pending_metahuman_project_step(metahuman) -> None:
    project_name = "pending-admin-cancellation"
    task_id = "metacancel01"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_task(metahuman, task_id, project_name, status="pending")
    processing = metahuman._build_metahuman_processing_updates(
        task_id=task_id,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    metahuman.project_service.update_step(
        project_name, "step3_metahuman", processing, "user-a"
    )

    cancelled = metahuman.get_task_manager().cancel_admin_task(task_id)

    assert cancelled is not None and cancelled.status == TaskStatus.CANCELLED
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["status"] == "error"
    assert step["completed"] is False
    assert "取消" in step["error_message"]


def test_stale_task_cannot_publish_over_newer_task(metahuman, tmp_path: Path) -> None:
    project_name = "generation-fence"
    old_task = "metaold001"
    new_task = "metanew001"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_task(metahuman, old_task, project_name)
    processing = metahuman._build_metahuman_processing_updates(
        task_id=new_task,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    metahuman.project_service.update_step(
        project_name, "step3_metahuman", processing, "user-a"
    )
    staged = tmp_path / "old" / "metahuman_video.mp4"
    _write_video(staged)
    result = {"staged_video_path": str(staged), "duration": "00:00:01"}
    old_payload = metahuman._build_metahuman_processing_updates(
        task_id=old_task,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    assert not metahuman._finalize_metahuman_project_state(
        project_name,
        old_task,
        old_payload,
        result,
        "user-a",
        claim_generation={
            "task_id": old_task,
            "worker_id": "gpu-0-1:1",
            "attempts": 1,
            "fair_claim_started_at": "claim-1",
        },
    )
    assert staged.exists()
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["task_id"] == new_task


def test_failed_claim_cannot_publish_late_result(metahuman, tmp_path: Path) -> None:
    project_name = "failed-generation-fence"
    task_id = "metafailed01"
    metahuman.project_service.create_project(project_name, "user-a")
    _persist_task(metahuman, task_id, project_name, status="failed")
    processing = metahuman._build_metahuman_processing_updates(
        task_id=task_id,
        payload={"project_name": project_name, "user_id": "user-a"},
    )
    metahuman.project_service.update_step(
        project_name, "step3_metahuman", processing, "user-a"
    )
    with local_db.get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        metahuman.project_service.update_existing_step_in_transaction(
            conn,
            project_name,
            "step3_metahuman",
            {"completed": False, "status": "error", "task_id": task_id},
            "user-a",
        )
    staged = tmp_path / "late" / "metahuman_video.mp4"
    _write_video(staged)
    assert not metahuman._finalize_metahuman_project_state(
        project_name,
        task_id,
        processing,
        {"staged_video_path": str(staged), "duration": "00:00:01"},
        "user-a",
        claim_generation={
            "task_id": task_id,
            "worker_id": "gpu-0-1:1",
            "attempts": 1,
            "fair_claim_started_at": "claim-1",
        },
    )
    assert staged.exists()
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["status"] == "error"
    assert step.get("generated_video_url", "") == ""


def test_generate_task_submission_persists_task_and_processing_step_atomically(
    metahuman, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_name = "atomic-submit"
    metahuman.project_service.create_project(project_name, "user-a")
    monkeypatch.setattr(
        metahuman, "require_sensitive_consent", lambda _request: "user-a"
    )
    monkeypatch.setattr(
        metahuman, "require_project_mutable", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        metahuman,
        "get_digital_human_service",
        lambda: SimpleNamespace(
            get_digital_human=lambda *_args, **_kwargs: {"name": "avatar"}
        ),
    )
    payload = metahuman.VideoGenerationTaskRequest(
        project_name=project_name,
        mode="single",
        digital_human_id="avatar-1",
    )
    created = asyncio.run(
        metahuman.generate_digital_human_video_task(object(), payload)
    )
    task = metahuman.get_task_manager().get(created.task_id)
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert task is not None and task.status == TaskStatus.PENDING
    assert step["status"] == "processing"
    assert step["task_id"] == created.task_id

    # A retry while the first task remains active reuses its durable id and
    # does not publish another project generation token.
    duplicate = asyncio.run(
        metahuman.generate_digital_human_video_task(object(), payload)
    )
    assert duplicate.task_id == created.task_id
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["task_id"] == created.task_id


def test_duration_guard_rejects_writer_success_after_upstream_short_output(
    metahuman, tmp_path: Path
) -> None:
    partial = tmp_path / "writer-closed-success.mp4"
    _write_video(partial, frames=10)  # 2 seconds at 5 fps
    with pytest.raises(RuntimeError, match="output ended before"):
        metahuman._validate_generated_video_file(
            partial,
            expected_duration_seconds=20.0,
        )


def test_concurrent_duplicate_submissions_create_one_active_generation(
    metahuman, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_name = "concurrent-atomic-submit"
    metahuman.project_service.create_project(project_name, "user-a")
    monkeypatch.setattr(
        metahuman, "require_sensitive_consent", lambda _request: "user-a"
    )
    monkeypatch.setattr(
        metahuman, "require_project_mutable", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        metahuman,
        "get_digital_human_service",
        lambda: SimpleNamespace(
            get_digital_human=lambda *_args, **_kwargs: {"name": "avatar"}
        ),
    )

    def submit_once() -> str:
        payload = metahuman.VideoGenerationTaskRequest(
            project_name=project_name,
            mode="single",
            digital_human_id="avatar-1",
        )
        return asyncio.run(
            metahuman.generate_digital_human_video_task(object(), payload)
        ).task_id

    with ThreadPoolExecutor(max_workers=2) as executor:
        task_ids = list(executor.map(lambda _index: submit_once(), range(2)))
    assert len(set(task_ids)) == 1
    with local_db.get_connection() as conn:
        active_count = conn.execute(
            """
            SELECT COUNT(1) AS total
            FROM async_tasks
            WHERE user_id = 'user-a' AND project_name = ?
              AND step_key = 'step3_metahuman'
              AND status IN ('pending', 'running')
            """,
            (project_name,),
        ).fetchone()["total"]
    assert active_count == 1
    step = metahuman.project_service.get_project(project_name, "user-a")["steps"][
        "step3_metahuman"
    ]
    assert step["task_id"] == task_ids[0]


def test_reclaimed_attempts_use_different_staging_directories(metahuman) -> None:
    task_id = "metaretry001"
    attempt_one = {
        "worker_id": "gpu-0-1:1",
        "attempts": 1,
        "fair_claim_started_at": "claim-one",
    }
    attempt_two = {
        "worker_id": "gpu-0-2:1",
        "attempts": 2,
        "fair_claim_started_at": "claim-two",
    }
    first = metahuman._metahuman_task_generation_id(task_id, attempt_one)
    second = metahuman._metahuman_task_generation_id(task_id, attempt_two)
    assert first != second
    assert first.startswith(f"{task_id}-")
    assert second.startswith(f"{task_id}-")
