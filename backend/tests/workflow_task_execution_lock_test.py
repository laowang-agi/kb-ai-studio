from __future__ import annotations

import multiprocessing
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import app.api.task_manager as task_manager_module
import app.core.local_db as local_db
from app.api.task_manager import TaskManager, TaskStatus
from app.api.task_registry import register_task_handler
from app.core.local_db import get_connection


class _ExecutionController:
    def __init__(self, output_path: Path, outputs: list[str]) -> None:
        self.output_path = output_path
        self.outputs = outputs
        self.calls: list[str] = []
        self.lock = threading.Lock()
        self.first_started = threading.Event()
        self.release_first = threading.Event()

    def run(self) -> dict[str, str]:
        with self.lock:
            output = self.outputs[len(self.calls)]
            self.calls.append(output)
            call_index = len(self.calls)
        if call_index == 1 and len(self.outputs) > 1:
            self.first_started.set()
            assert self.release_first.wait(timeout=5)
        self.output_path.write_text(output, encoding="utf-8")
        return {"output": output}


_CONTROLLERS: dict[str, _ExecutionController] = {}


@register_task_handler("workflow_execution_lock_test", queue_name="io")
def _workflow_execution_lock_handler(task_id: str) -> dict[str, str]:
    return _CONTROLLERS[task_id].run()


def _open_os_lock_file(lock_path: str):
    handle = Path(lock_path).open("a+b")
    os.set_inheritable(handle.fileno(), False)
    if Path(lock_path).stat().st_size == 0:
        handle.write(b"\0")
        handle.flush()
    return handle


def _hold_os_lock(lock_path: str, ready, release) -> None:
    handle = _open_os_lock_file(lock_path)
    try:
        while not TaskManager._try_acquire_workflow_file_lock(handle):  # noqa: SLF001
            time.sleep(0.02)
        ready.set()
        release.wait(10)
    finally:
        try:
            TaskManager._release_workflow_file_lock(handle)  # noqa: SLF001
        finally:
            handle.close()


def _hold_os_lock_then_crash(lock_path: str, ready, crash) -> None:
    handle = _open_os_lock_file(lock_path)
    while not TaskManager._try_acquire_workflow_file_lock(handle):  # noqa: SLF001
        time.sleep(0.02)
    ready.set()
    crash.wait(10)
    os._exit(23)


def _wait_for_os_lock(lock_path: str, ready, acquired, elapsed_value) -> None:
    handle = _open_os_lock_file(lock_path)
    started_at = time.monotonic()
    ready.set()
    try:
        while not TaskManager._try_acquire_workflow_file_lock(handle):  # noqa: SLF001
            time.sleep(0.02)
        elapsed_value.value = time.monotonic() - started_at
        acquired.set()
    finally:
        try:
            TaskManager._release_workflow_file_lock(handle)  # noqa: SLF001
        finally:
            handle.close()


@pytest.fixture()
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TaskManager:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_ADMISSION_CONTROL_ENABLED", "false")
    monkeypatch.setenv("APP_TASK_MAX_ATTEMPTS", "2")
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    with task_manager_module._workflow_execution_locks_guard:  # noqa: SLF001
        task_manager_module._workflow_execution_locks.clear()  # noqa: SLF001

    task_manager = TaskManager()
    monkeypatch.setattr(task_manager, "_heartbeat_task_lease", lambda *_args: None)
    monkeypatch.setattr(task_manager, "_notify_workflow_terminal_task", lambda *_args: None)
    monkeypatch.setattr(task_manager, "_print_task_event", lambda *_args: None)
    try:
        yield task_manager
    finally:
        task_manager._executor.shutdown(wait=True)  # noqa: SLF001
        _CONTROLLERS.clear()
        with task_manager_module._workflow_execution_locks_guard:  # noqa: SLF001
            task_manager_module._workflow_execution_locks.clear()  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def _submit_workflow_task(manager: TaskManager, task_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    user_id = "workflow-lock-user"
    project_name = "workflow-lock-project"
    item_id = "workflow-lock-item"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO workflow_runs (
                run_id, user_id, preset_snapshot_json, status,
                item_total, item_running, created_at, updated_at
            ) VALUES ('workflow-lock-run', ?, '{}', 'active', 1, 1, ?, ?)
            """,
            (user_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO workflow_run_items (
                item_id, run_id, user_id, item_index, project_name, copy_text,
                current_phase, status, current_task_id, version, created_at, updated_at
            ) VALUES (?, 'workflow-lock-run', ?, 0, ?, 'copy',
                      'metahuman_generate', 'running', ?, 0, ?, ?)
            """,
            (item_id, user_id, project_name, task_id, now, now),
        )

    submitted = manager.submit(
        "workflow_execution_lock_test",
        _workflow_execution_lock_handler,
        task_id_override=task_id,
        pass_task_id=True,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "workflow_item_id": item_id,
            "workflow_version": 0,
            "step_key": "step3_metahuman",
        },
    )
    assert submitted == task_id


def _expire_current_claim(task_id: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )


def test_worker_restart_requeues_same_worker_claim_without_waiting_for_lease(
    manager: TaskManager,
) -> None:
    task_id = "restart-requeue-task"
    manager.submit(
        "restart-requeue",
        _workflow_execution_lock_handler,
        task_id_override=task_id,
        pass_task_id=True,
        task_context={"user_id": "user-a", "queue_name": "io"},
    )
    claim = manager.claim_next(["io"], "io-1:1", lease_seconds=900)
    assert claim is not None
    assert claim.lease_expires_at

    recovered = manager.recover_worker_claims_on_start("io-1:1", ["io"])

    assert recovered == {"requeued": 1, "failed": 0}
    info = manager.get(task_id)
    assert info is not None and info.status == TaskStatus.PENDING
    assert info.worker_id == ""
    assert info.lease_expires_at == ""


def test_worker_restart_never_touches_a_different_worker_claim(
    manager: TaskManager,
) -> None:
    task_id = "restart-other-worker"
    manager.submit(
        "restart-other-worker",
        _workflow_execution_lock_handler,
        task_id_override=task_id,
        pass_task_id=True,
        task_context={"user_id": "user-a", "queue_name": "io"},
    )
    claim = manager.claim_next(["io"], "io-2:1", lease_seconds=900)
    assert claim is not None

    recovered = manager.recover_worker_claims_on_start("io-1:1", ["io"])

    assert recovered == {"requeued": 0, "failed": 0}
    info = manager.get(task_id)
    assert info is not None and info.status == TaskStatus.RUNNING
    assert info.worker_id == "io-2:1"


def test_worker_restart_fails_claim_when_retry_budget_is_exhausted(
    manager: TaskManager,
) -> None:
    task_id = "restart-exhausted"
    manager.submit(
        "restart-exhausted",
        _workflow_execution_lock_handler,
        task_id_override=task_id,
        pass_task_id=True,
        task_context={
            "user_id": "user-a",
            "queue_name": "io",
            "max_attempts": 1,
        },
    )
    claim = manager.claim_next(["io"], "io-1:1", lease_seconds=900)
    assert claim is not None

    recovered = manager.recover_worker_claims_on_start("io-1:1", ["io"])

    assert recovered == {"requeued": 0, "failed": 1}
    info = manager.get(task_id)
    assert info is not None and info.status == TaskStatus.FAILED


def test_reclaimed_attempt_waits_then_writes_the_final_canonical_result(
    manager: TaskManager,
    tmp_path: Path,
) -> None:
    task_id = "workflow-lock-task-one"
    output_path = tmp_path / "canonical.txt"
    controller = _ExecutionController(output_path, ["attempt-1", "attempt-2"])
    _CONTROLLERS[task_id] = controller
    _submit_workflow_task(manager, task_id)

    attempt_1 = manager.claim_next(["io"], "worker-a", lease_seconds=60)
    assert attempt_1 is not None and attempt_1.attempts == 1
    thread_1 = threading.Thread(target=manager.execute_claimed, args=(attempt_1,))
    thread_1.start()
    assert controller.first_started.wait(timeout=5)

    _expire_current_claim(task_id)
    attempt_2 = manager.claim_next(["io"], "worker-b", lease_seconds=60)
    assert attempt_2 is not None and attempt_2.attempts == 2
    thread_2 = threading.Thread(target=manager.execute_claimed, args=(attempt_2,))
    thread_2.start()

    time.sleep(0.4)
    assert controller.calls == ["attempt-1"]
    controller.release_first.set()
    thread_1.join(timeout=5)
    thread_2.join(timeout=5)

    assert not thread_1.is_alive()
    assert not thread_2.is_alive()
    assert controller.calls == ["attempt-1", "attempt-2"]
    assert output_path.read_text(encoding="utf-8") == "attempt-2"
    completed = manager.get(task_id)
    assert completed is not None
    assert completed.status == TaskStatus.COMPLETED
    assert completed.worker_id == "worker-b"
    assert completed.attempts == 2


def test_stale_attempt_arriving_after_replacement_never_enters_handler(
    manager: TaskManager,
    tmp_path: Path,
) -> None:
    task_id = "workflow-lock-task-two"
    output_path = tmp_path / "canonical-late.txt"
    controller = _ExecutionController(output_path, ["attempt-2"])
    _CONTROLLERS[task_id] = controller
    _submit_workflow_task(manager, task_id)

    attempt_1 = manager.claim_next(["io"], "worker-a", lease_seconds=60)
    assert attempt_1 is not None and attempt_1.attempts == 1
    _expire_current_claim(task_id)
    attempt_2 = manager.claim_next(["io"], "worker-b", lease_seconds=60)
    assert attempt_2 is not None and attempt_2.attempts == 2

    manager.execute_claimed(attempt_2)
    manager.execute_claimed(attempt_1)

    assert controller.calls == ["attempt-2"]
    assert output_path.read_text(encoding="utf-8") == "attempt-2"
    completed = manager.get(task_id)
    assert completed is not None
    assert completed.status == TaskStatus.COMPLETED
    assert completed.worker_id == "worker-b"


def test_local_workflow_identity_with_blank_worker_and_attempt_zero_can_lock(
    manager: TaskManager,
) -> None:
    task_id = "workflow-lock-task-local"
    _submit_workflow_task(manager, task_id)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE async_tasks
            SET status = 'running', worker_id = '', attempts = 0
            WHERE task_id = ?
            """,
            (task_id,),
        )
    local_info = manager.get(task_id)
    assert local_info is not None
    assert local_info.worker_id == ""
    assert local_info.attempts == 0

    with manager._workflow_project_execution_scope(local_info) as owned:  # noqa: SLF001
        assert owned is True


def test_replacement_waiting_on_lock_fails_terminally_when_item_is_cancelled(
    manager: TaskManager,
    tmp_path: Path,
) -> None:
    task_id = "workflow-lock-task-cancel"
    controller = _ExecutionController(tmp_path / "cancelled.txt", ["attempt-1", "attempt-2"])
    _CONTROLLERS[task_id] = controller
    _submit_workflow_task(manager, task_id)

    attempt_1 = manager.claim_next(["io"], "worker-a", lease_seconds=60)
    assert attempt_1 is not None
    thread_1 = threading.Thread(target=manager.execute_claimed, args=(attempt_1,))
    thread_1.start()
    assert controller.first_started.wait(timeout=5)

    _expire_current_claim(task_id)
    attempt_2 = manager.claim_next(["io"], "worker-b", lease_seconds=60)
    assert attempt_2 is not None
    thread_2 = threading.Thread(target=manager.execute_claimed, args=(attempt_2,))
    thread_2.start()
    time.sleep(0.3)
    assert controller.calls == ["attempt-1"]

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE workflow_run_items
            SET status = 'cancelled', current_task_id = '', version = version + 1
            WHERE item_id = 'workflow-lock-item'
            """
        )
    thread_2.join(timeout=5)
    assert not thread_2.is_alive()
    failed = manager.get(task_id)
    assert failed is not None
    assert failed.status == TaskStatus.FAILED
    assert failed.worker_id == "worker-b"
    assert failed.context["error_code"] == "workflow_execution_ownership_lost"

    controller.release_first.set()
    thread_1.join(timeout=5)
    assert not thread_1.is_alive()
    assert manager.get(task_id).status == TaskStatus.FAILED


def test_os_lock_is_mutually_exclusive_across_spawned_processes(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    lock_path = str(tmp_path / "cross-process.lock")
    owner_ready = context.Event()
    owner_release = context.Event()
    contender_ready = context.Event()
    contender_acquired = context.Event()
    elapsed_value = context.Value("d", 0.0)
    owner = context.Process(target=_hold_os_lock, args=(lock_path, owner_ready, owner_release))
    contender = context.Process(
        target=_wait_for_os_lock,
        args=(lock_path, contender_ready, contender_acquired, elapsed_value),
    )
    try:
        owner.start()
        assert owner_ready.wait(5)
        contender.start()
        assert contender_ready.wait(5)
        assert not contender_acquired.wait(0.4)
        owner_release.set()
        assert contender_acquired.wait(5)
        owner.join(timeout=5)
        contender.join(timeout=5)
        assert owner.exitcode == 0
        assert contender.exitcode == 0
        assert elapsed_value.value >= 0.35
    finally:
        owner_release.set()
        for process in (owner, contender):
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)


def test_os_lock_is_released_when_owner_process_crashes(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    lock_path = str(tmp_path / "crash-release.lock")
    owner_ready = context.Event()
    owner_crash = context.Event()
    contender_ready = context.Event()
    contender_acquired = context.Event()
    elapsed_value = context.Value("d", 0.0)
    owner = context.Process(
        target=_hold_os_lock_then_crash,
        args=(lock_path, owner_ready, owner_crash),
    )
    contender = context.Process(
        target=_wait_for_os_lock,
        args=(lock_path, contender_ready, contender_acquired, elapsed_value),
    )
    try:
        owner.start()
        assert owner_ready.wait(5)
        contender.start()
        assert contender_ready.wait(5)
        assert not contender_acquired.wait(0.3)
        owner_crash.set()
        owner.join(timeout=5)
        assert not owner.is_alive()
        assert owner.exitcode == 23
        assert contender_acquired.wait(5)
        contender.join(timeout=5)
        assert contender.exitcode == 0
        assert elapsed_value.value >= 0.25
    finally:
        owner_crash.set()
        for process in (owner, contender):
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
