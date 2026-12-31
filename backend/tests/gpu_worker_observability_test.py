from __future__ import annotations

import json
import multiprocessing
import os
import traceback
from pathlib import Path

import pytest

from app.api.task_manager import TaskManager
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection, init_local_db
from app.services.gpu_resource_manager import GpuTaskSlotTimeout
from app.services.project_service import ProjectService


@register_task_handler("gpu_worker_observability_test_task", queue_name="gpu")
def _gpu_worker_observability_test_task(task_id: str, payload: dict) -> dict:
    return {"task_id": task_id, "payload": payload}


@register_task_handler("gpu_worker_admission_timeout_test_task", queue_name="gpu")
def _gpu_worker_admission_timeout_test_task(payload: dict) -> dict:
    raise GpuTaskSlotTimeout(str(payload.get("message") or "GPU resource wait timed out"))


@register_task_handler("gpu_worker_masked_admission_timeout_test_task", queue_name="gpu")
def _gpu_worker_masked_admission_timeout_test_task(payload: dict) -> dict:
    try:
        raise GpuTaskSlotTimeout(str(payload.get("message") or "GPU resource wait timed out"))
    finally:
        raise RuntimeError("release_tts_models cleanup failed")


def _hold_two_slots_for_gpu(db_path: str, gpu_index: str, ready_queue, release_event) -> None:
    os.environ.update(
        {
            "APP_DATA_DIR": str(Path(db_path).parent),
            "APP_DB_PATH": db_path,
            "APP_TASK_EXECUTION_MODE": "worker",
            "APP_GPU_SLOT_MODE": "sqlite",
            "APP_GPU_SLOTS_PER_DEVICE": "2",
            "APP_GPU_SLOT_LEASE_SECONDS": "900",
            "APP_GPU_SLOT_POLL_SECONDS": "0.05",
            "APP_GPU_INDEX": gpu_index,
            "APP_WORKER_ID": f"gpu-{gpu_index}-test",
        }
    )

    from app.services.gpu_resource_manager import (
        _acquire_persistent_gpu_slot,
        _release_persistent_gpu_slot,
        gpu_task_context,
    )

    slot_ids: list[int] = []
    try:
        worker_id = f"gpu-{gpu_index}-test:1"
        with gpu_task_context(f"bucket-test-{gpu_index}", worker_id):
            slot_ids = [
                _acquire_persistent_gpu_slot(f"bucket-test-{gpu_index}-{ordinal}")
                for ordinal in range(1, 3)
            ]
        ready_queue.put({"gpu_index": gpu_index, "slot_ids": slot_ids})
        if not release_event.wait(30):
            raise TimeoutError("parent did not release GPU bucket test")
    except Exception:
        ready_queue.put({"gpu_index": gpu_index, "error": traceback.format_exc()})
        raise
    finally:
        for slot_id in slot_ids:
            _release_persistent_gpu_slot(slot_id)


def _configure_task_db(tmp_path: Path, monkeypatch) -> Path:
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_SUBMISSION_PAUSED", "false")
    init_local_db()
    return db_path


def test_completed_task_keeps_claimed_worker_id_in_sql_and_events(tmp_path, monkeypatch) -> None:
    _configure_task_db(tmp_path, monkeypatch)
    manager = TaskManager()
    task_id = manager.submit(
        "gpu_worker_observability_test",
        _gpu_worker_observability_test_task,
        {"value": 7},
        task_context={"user_id": "worker-observability-user"},
        pass_task_id=True,
    )

    claimed = manager.claim_next(["gpu"], "gpu-0-2:1")
    assert claimed is not None and claimed.task_id == task_id
    manager.execute_claimed(claimed)

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT status, worker_id, lease_expires_at, finished_at, context_json
            FROM async_tasks
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
        completed_event = conn.execute(
            """
            SELECT worker_id
            FROM async_task_events
            WHERE task_id = ? AND event = '完成'
            ORDER BY id DESC
            LIMIT 1
            """,
            (task_id,),
        ).fetchone()

    assert row is not None
    assert row["status"] == "completed"
    assert row["worker_id"] == "gpu-0-2:1"
    assert row["lease_expires_at"] == ""
    assert row["finished_at"]
    assert json.loads(row["context_json"])["last_worker_id"] == "gpu-0-2:1"
    assert completed_event is not None
    assert completed_event["worker_id"] == "gpu-0-2:1"


def test_exhausted_expired_task_keeps_last_worker_id(tmp_path, monkeypatch) -> None:
    _configure_task_db(tmp_path, monkeypatch)
    manager = TaskManager()
    task_id = manager.submit(
        "gpu_worker_expired_observability_test",
        _gpu_worker_observability_test_task,
        {},
        task_context={"max_attempts": 1},
        pass_task_id=True,
    )
    claimed = manager.claim_next(["gpu"], "gpu-0-1:1")
    assert claimed is not None and claimed.task_id == task_id

    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = '2000-01-01T00:00:00' WHERE task_id = ?",
            (task_id,),
        )
    assert manager.claim_next(["cpu"], "cpu-test:1") is None

    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, worker_id, lease_expires_at, finished_at FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    assert row is not None
    assert row["status"] == "failed"
    assert row["worker_id"] == "gpu-0-1:1"
    assert row["lease_expires_at"] == ""
    assert row["finished_at"]


@pytest.mark.parametrize(
    ("task_type", "handler_name", "engine"),
    [
        ("tts_v2_library_clone", "_run_clone_voice_v2_library_task", "indextts2"),
        ("tts_v3_library_clone", "_run_clone_voice_v3_library_task", "cosyvoice3"),
    ],
)
@pytest.mark.parametrize("replace_project_owner", [False, True])
def test_exhausted_expired_tts_task_reconciles_only_its_project_generation(
    tmp_path,
    monkeypatch,
    task_type,
    handler_name,
    engine,
    replace_project_owner,
) -> None:
    from routes import tts as tts_routes

    _configure_task_db(tmp_path, monkeypatch)
    service = ProjectService(projects_dir=tmp_path / "projects")
    monkeypatch.setattr(tts_routes, "project_service", service)
    manager = TaskManager()
    user_id = "expired-tts-user"
    project_name = f"expired-{engine}-{int(replace_project_owner)}"
    task_id = f"expired{engine[:5]}{int(replace_project_owner)}"
    handler = getattr(tts_routes, handler_name)
    payload = {
        "voice_id": "voice-1",
        "voice_name": "测试音色",
        "text": "测试配音",
        "project_name": project_name,
        "user_id": user_id,
    }

    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step2_tts",
        tts_routes._build_tts_processing_updates(
            task_id=task_id,
            engine=engine,
            source_text=payload["text"],
            voice_id=payload["voice_id"],
            voice_name=payload["voice_name"],
        ),
        user_id,
    )
    manager.submit(
        task_type,
        handler,
        payload,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "step_key": "step2_tts",
            "max_attempts": 1,
        },
        task_id_override=task_id,
        pass_task_id=True,
    )
    claim = manager.claim_next(["gpu"], f"gpu-expired-{engine}:1")
    assert claim is not None and claim.task_id == task_id

    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = '2000-01-01T00:00:00' WHERE task_id = ?",
            (task_id,),
        )

    if replace_project_owner:
        service.update_step(
            project_name,
            "step2_tts",
            {
                "task_id": "newer-task-id",
                "task_type": f"tts_{engine}",
                "status": "processing",
                "completed": False,
                "source_text": "更新后的文案",
            },
            user_id,
        )

    assert manager.claim_next(["cpu"], "cpu-expiry-sweeper:1") is None
    assert manager.get(task_id).status.value == "failed"
    step = service.get_project(project_name, user_id)["steps"]["step2_tts"]
    if replace_project_owner:
        assert step["task_id"] == "newer-task-id"
        assert step["status"] == "processing"
        assert step["source_text"] == "更新后的文案"
    else:
        assert step["task_id"] == task_id
        assert step["status"] == "error"
        assert step["completed"] is False


@pytest.mark.parametrize(
    ("task_type", "handler_name", "engine"),
    [
        ("tts_v2_library_clone", "_run_clone_voice_v2_library_task", "indextts2"),
        ("tts_v3_library_clone", "_run_clone_voice_v3_library_task", "cosyvoice3"),
    ],
)
def test_unregistered_tts_handler_failure_closes_project_state(
    tmp_path,
    monkeypatch,
    task_type,
    handler_name,
    engine,
) -> None:
    from app.api import task_manager as task_manager_module
    from routes import tts as tts_routes

    _configure_task_db(tmp_path, monkeypatch)
    service = ProjectService(projects_dir=tmp_path / "projects")
    monkeypatch.setattr(tts_routes, "project_service", service)
    manager = TaskManager()
    user_id = "missing-handler-user"
    project_name = f"missing-handler-{engine}"
    task_id = f"missing{engine[:5]}"
    handler = getattr(tts_routes, handler_name)
    payload = {
        "voice_id": "voice-1",
        "text": "测试配音",
        "project_name": project_name,
        "user_id": user_id,
    }

    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step2_tts",
        tts_routes._build_tts_processing_updates(
            task_id=task_id,
            engine=engine,
            source_text=payload["text"],
            voice_id=payload["voice_id"],
        ),
        user_id,
    )
    manager.submit(
        task_type,
        handler,
        payload,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "step_key": "step2_tts",
        },
        task_id_override=task_id,
        pass_task_id=True,
    )
    claim = manager.claim_next(["gpu"], f"gpu-missing-handler-{engine}:1")
    assert claim is not None and claim.task_id == task_id
    monkeypatch.setattr(task_manager_module, "get_registered_task", lambda _name: None)

    manager.execute_claimed(claim)

    assert manager.get(task_id).status.value == "failed"
    step = service.get_project(project_name, user_id)["steps"]["step2_tts"]
    assert step["task_id"] == task_id
    assert step["status"] == "error"
    assert step["completed"] is False


@pytest.mark.parametrize(
    ("task_type", "handler_name", "engine"),
    [
        ("tts_v2_library_clone", "_run_clone_voice_v2_library_task", "indextts2"),
        ("tts_v3_library_clone", "_run_clone_voice_v3_library_task", "cosyvoice3"),
    ],
)
def test_stale_tts_attempt_cannot_finalize_or_fail_new_claim_generation(
    tmp_path,
    monkeypatch,
    task_type,
    handler_name,
    engine,
) -> None:
    from routes import tts as tts_routes

    _configure_task_db(tmp_path, monkeypatch)
    service = ProjectService(projects_dir=tmp_path / "projects")
    monkeypatch.setattr(tts_routes, "project_service", service)
    manager = TaskManager()
    user_id = "attempt-fence-user"
    project_name = f"attempt-fence-{engine}"
    task_id = f"fence{engine[:5]}"
    handler = getattr(tts_routes, handler_name)
    payload = {
        "voice_id": "voice-1",
        "text": "测试配音",
        "project_name": project_name,
        "user_id": user_id,
    }
    request_payload = tts_routes._build_tts_processing_updates(
        task_id=task_id,
        engine=engine,
        source_text=payload["text"],
        voice_id=payload["voice_id"],
    )

    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step2_tts",
        request_payload,
        user_id,
    )
    manager.submit(
        task_type,
        handler,
        payload,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "step_key": "step2_tts",
            "max_attempts": 2,
        },
        task_id_override=task_id,
        pass_task_id=True,
    )
    first_claim = manager.claim_next(["gpu"], f"gpu-fence-{engine}:1")
    assert first_claim is not None and first_claim.attempts == 1
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = '2000-01-01T00:00:00' WHERE task_id = ?",
            (task_id,),
        )
    second_claim = manager.claim_next(["gpu"], f"gpu-fence-{engine}:2")
    assert second_claim is not None and second_claim.attempts == 2

    def generation(info):
        return {
            "task_id": info.task_id,
            "worker_id": info.worker_id,
            "attempts": info.attempts,
            "fair_claim_started_at": info.fair_claim_started_at,
        }

    assert tts_routes._finalize_tts_project_state(
        project_name,
        task_id,
        engine,
        request_payload,
        {
            "audio_url": "/api/tts/project-audio/old.wav",
            "engine": engine,
            "project_audio_path": "old.wav",
        },
        user_id,
        claim_generation=generation(first_claim),
    ) is False
    assert tts_routes._fail_tts_project_state(
        project_name,
        task_id,
        engine,
        request_payload,
        "old attempt failed",
        user_id,
        claim_generation=generation(first_claim),
    ) is False
    step = service.get_project(project_name, user_id)["steps"]["step2_tts"]
    assert step["status"] == "processing"
    assert not step.get("generated_audio_url")

    assert tts_routes._finalize_tts_project_state(
        project_name,
        task_id,
        engine,
        request_payload,
        {
            "audio_url": "/api/tts/project-audio/current.wav",
            "engine": engine,
            "project_audio_path": "current.wav",
        },
        user_id,
        claim_generation=generation(second_claim),
    ) is True
    step = service.get_project(project_name, user_id)["steps"]["step2_tts"]
    assert step["status"] == "completed"
    assert step["generated_audio_url"].endswith("current.wav")


def test_gpu_slot_timeout_error_codes_precede_generic_timeout_mapping() -> None:
    memory_error = GpuTaskSlotTimeout(
        "GPU resource wait timed out after 120.0s for tts: "
        "insufficient free GPU memory; free_mb=8000, reservation_mb=12288"
    )
    slot_error = GpuTaskSlotTimeout(
        "GPU resource wait timed out after 900.0s for tts: no compatible GPU slot"
    )

    assert TaskManager._infer_error_code(memory_error, str(memory_error)) == "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert TaskManager._infer_error_code(slot_error, str(slot_error)) == "GPU_SLOT_WAIT_TIMEOUT"

    explicit_error = RuntimeError("CUDA timeout text must not override the explicit code")
    explicit_error.error_code = "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert TaskManager._infer_error_code(explicit_error, str(explicit_error)) == "GPU_MEMORY_ADMISSION_TIMEOUT"


def test_gpu_admission_timeout_retries_once_then_fails_bounded(tmp_path, monkeypatch) -> None:
    _configure_task_db(tmp_path, monkeypatch)
    manager = TaskManager()
    timeout_message = (
        "GPU resource wait timed out after 120.0s for tts: "
        "insufficient free GPU memory; free_mb=8000, reservation_mb=12288"
    )
    task_id = manager.submit(
        "gpu_worker_admission_timeout_test",
        _gpu_worker_admission_timeout_test_task,
        {"message": timeout_message},
        task_context={"user_id": "gpu-timeout-user", "max_attempts": 2},
    )

    first_claim = manager.claim_next(["gpu"], "gpu-0-dirty-1:1")
    assert first_claim is not None and first_claim.task_id == task_id
    manager.execute_claimed(first_claim)

    requeued = manager.get(task_id)
    assert requeued is not None
    assert requeued.status.value == "pending"
    assert requeued.attempts == 1
    assert requeued.worker_id == ""
    assert requeued.context["last_infrastructure_error_code"] == "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert requeued.context["infrastructure_retry_count"] == 1
    assert requeued.context["next_message"] == "等待 GPU 资源恢复"
    assert requeued.context["gpu_resource_diagnostics"] == {
        "free_mb": 8000,
        "reservation_mb": 12288,
    }

    final_claim = manager.claim_next(["gpu"], "gpu-0-dirty-2:1")
    assert final_claim is not None and final_claim.task_id == task_id
    manager.execute_claimed(final_claim)

    failed = manager.get(task_id)
    assert failed is not None
    assert failed.status.value == "failed"
    assert failed.attempts == 2
    assert failed.context["error_code"] == "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert failed.context["gpu_resource_diagnostics"] == {
        "free_mb": 8000,
        "reservation_mb": 12288,
    }


def test_masked_gpu_admission_timeout_keeps_specialized_retry_and_terminal_code(
    tmp_path,
    monkeypatch,
) -> None:
    _configure_task_db(tmp_path, monkeypatch)
    manager = TaskManager()
    timeout = GpuTaskSlotTimeout(
        "GPU resource wait timed out after 120.0s for tts: "
        "insufficient free GPU memory; free_mb=7000, floor_mb=4096"
    )

    try:
        try:
            raise timeout
        finally:
            raise RuntimeError("release_tts_models cleanup failed")
    except RuntimeError as masked_error:
        assert masked_error.__context__ is timeout
        assert TaskManager._infer_error_code(masked_error, str(masked_error)) == (
            "GPU_MEMORY_ADMISSION_TIMEOUT"
        )
        assert TaskManager._gpu_infrastructure_timeout_diagnostics(masked_error) == {
            "floor_mb": 4096,
            "free_mb": 7000,
        }

    task_id = manager.submit(
        "gpu_worker_masked_admission_timeout_test",
        _gpu_worker_masked_admission_timeout_test_task,
        {"message": str(timeout)},
        task_context={"user_id": "masked-timeout-user", "max_attempts": 2},
    )
    first_claim = manager.claim_next(["gpu"], "gpu-0-masked-dirty-1:1")
    assert first_claim is not None and first_claim.task_id == task_id
    manager.execute_claimed(first_claim)
    requeued = manager.get(task_id)
    assert requeued is not None and requeued.status.value == "pending"
    assert requeued.context["last_infrastructure_error_code"] == (
        "GPU_MEMORY_ADMISSION_TIMEOUT"
    )

    final_claim = manager.claim_next(["gpu"], "gpu-0-masked-dirty-2:1")
    assert final_claim is not None and final_claim.task_id == task_id
    manager.execute_claimed(final_claim)
    failed = manager.get(task_id)
    assert failed is not None and failed.status.value == "failed"
    assert failed.context["error_code"] == "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert failed.context["gpu_resource_diagnostics"] == {
        "floor_mb": 4096,
        "free_mb": 7000,
    }


def test_preexecution_tts_failure_retries_before_project_terminal_hook(
    tmp_path,
    monkeypatch,
) -> None:
    from routes import tts as tts_routes

    _configure_task_db(tmp_path, monkeypatch)
    manager = TaskManager()
    monkeypatch.setattr(manager, "_release_preclaimed_gpu_slot", lambda _info: None)
    monkeypatch.setattr(manager, "_notify_workflow_terminal_task", lambda _task_id: None)

    for ordinal, (task_type, handler, engine) in enumerate(
        (
            (
                "tts_v2_library_clone",
                tts_routes._run_clone_voice_v2_library_task,
                "indextts2",
            ),
            (
                "tts_v3_library_clone",
                tts_routes._run_clone_voice_v3_library_task,
                "cosyvoice3",
            ),
        ),
        start=1,
    ):
        project_name = f"preexec-tts-{ordinal}"
        task_id = f"preexectts{ordinal:02d}"
        state = {
            "task_id": task_id,
            "status": "processing",
            "completed": False,
            "source_text": "测试配音",
        }

        class FakeProjectService:
            @staticmethod
            def compare_and_update_step(received_project, received_step, **kwargs):
                assert received_project == project_name
                assert received_step == "step2_tts"
                assert kwargs["user_id"] == "preexec-user"
                assert kwargs["reconcile_task_id"] == task_id
                if not all(
                    state.get(key) == value
                    for key, value in kwargs["expected_fields"].items()
                ):
                    return False, {"steps": {received_step: dict(state)}}
                state.update(kwargs["updates"])
                return True, {"steps": {received_step: dict(state)}}

        monkeypatch.setattr(tts_routes, "project_service", FakeProjectService())
        payload = {
            "voice_id": "voice-1",
            "voice_name": "测试音色",
            "text": "测试配音",
            "project_name": project_name,
            "user_id": "preexec-user",
        }
        submitted = manager.submit(
            task_type,
            handler,
            payload,
            task_context={
                "user_id": "preexec-user",
                "project_name": project_name,
                "step_key": "step2_tts",
                "max_attempts": 2,
            },
            task_id_override=task_id,
            pass_task_id=True,
        )
        assert submitted == task_id

        first_claim = manager.claim_next(["gpu"], f"gpu-preexec-{ordinal}-dirty:1")
        assert first_claim is not None and first_claim.task_id == task_id
        assert manager.recover_claim_before_execution_failure(
            first_claim,
            RuntimeError("model release failed"),
        ) is True
        assert manager.get(task_id).status.value == "pending"
        assert state["status"] == "processing"

        final_claim = manager.claim_next(["gpu"], f"gpu-preexec-{ordinal}-dirty:2")
        assert final_claim is not None and final_claim.task_id == task_id
        assert manager.recover_claim_before_execution_failure(
            final_claim,
            RuntimeError("model release failed"),
        ) is True

        assert manager.get(task_id).status.value == "failed"
        assert state["status"] == "error"
        assert state["completed"] is False
        assert state["task_type"] == f"tts_{engine}"


def test_gpu_slots_are_partitioned_by_physical_card_in_two_real_processes(tmp_path, monkeypatch) -> None:
    db_path = _configure_task_db(tmp_path, monkeypatch)
    with get_connection() as conn:
        conn.execute("DELETE FROM gpu_task_slots")

    context = multiprocessing.get_context("spawn")
    ready_queue = context.Queue()
    release_event = context.Event()
    processes = [
        context.Process(
            target=_hold_two_slots_for_gpu,
            args=(str(db_path), gpu_index, ready_queue, release_event),
            name=f"gpu-bucket-{gpu_index}",
        )
        for gpu_index in ("0", "1")
    ]

    try:
        for process in processes:
            process.start()
        messages = [ready_queue.get(timeout=30) for _ in processes]
        assert all("error" not in message for message in messages), messages

        with get_connection() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT gpu_index, worker_id, task_id, task_kind
                    FROM gpu_task_slots
                    ORDER BY gpu_index, id
                    """
                ).fetchall()
            ]
            buckets = {
                str(row["gpu_index"]): int(row["slot_count"])
                for row in conn.execute(
                    """
                    SELECT gpu_index, COUNT(*) AS slot_count
                    FROM gpu_task_slots
                    GROUP BY gpu_index
                    ORDER BY gpu_index
                    """
                ).fetchall()
            }

        assert len(rows) == 4
        assert buckets == {"0": 2, "1": 2}
        assert {row["worker_id"] for row in rows} == {"gpu-0-test:1", "gpu-1-test:1"}
        assert {row["task_id"] for row in rows} == {"bucket-test-0", "bucket-test-1"}
    finally:
        release_event.set()
        for process in processes:
            process.join(timeout=15)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

    assert [process.exitcode for process in processes] == [0, 0]
    with get_connection() as conn:
        remaining = int(conn.execute("SELECT COUNT(*) FROM gpu_task_slots").fetchone()[0])
    assert remaining == 0
