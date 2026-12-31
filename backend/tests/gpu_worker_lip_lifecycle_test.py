from __future__ import annotations

from collections import deque
from types import SimpleNamespace

import pytest

from app import worker
from app.api import task_manager as task_manager_module
from app.api.task_manager import TaskStatus


class _StopAfterWait:
    def __init__(self, trace: list[str]) -> None:
        self._stopped = False
        self._trace = trace

    def is_set(self) -> bool:
        return self._stopped

    def wait(self, _seconds: float) -> bool:
        self._trace.append("wait")
        self._stopped = True
        return True


class _AlreadyStopped:
    def is_set(self) -> bool:
        return True


class _ScriptedTaskManager:
    def __init__(
        self,
        tasks: list[SimpleNamespace | None],
        statuses: dict[str, TaskStatus | SimpleNamespace],
        trace: list[str],
        *,
        raising_task_id: str = "",
    ) -> None:
        self._tasks = deque(tasks)
        self._statuses = statuses
        self._trace = trace
        self._raising_task_id = raising_task_id

    def claim_next(self, _queues, _worker_id, *, lease_seconds):
        assert lease_seconds == 900
        task = self._tasks.popleft()
        self._trace.append(f"claim:{task.task_id if task is not None else 'none'}")
        return task

    def execute_claimed(self, info) -> None:
        self._trace.append(f"execute:{info.task_id}")
        if info.task_id == self._raising_task_id:
            raise RuntimeError("handler escaped task manager")

    def get(self, task_id: str):
        final_info = self._statuses[task_id]
        if isinstance(final_info, TaskStatus):
            final_info = SimpleNamespace(
                status=final_info,
                worker_id="gpu-0-1:1",
                attempts=1,
            )
        self._trace.append(f"status:{task_id}:{final_info.status.value}")
        return final_info


def _task(task_id: str, handler_name: str) -> SimpleNamespace:
    return SimpleNamespace(
        task_id=task_id,
        task_type=handler_name,
        handler_name=handler_name,
        queue_name="gpu",
        worker_id="gpu-0-1:1",
        attempts=1,
    )


def _run_script(
    monkeypatch: pytest.MonkeyPatch,
    tasks: list[SimpleNamespace | None],
    statuses: dict[str, TaskStatus | SimpleNamespace],
    *,
    raising_task_id: str = "",
    trace: list[str] | None = None,
) -> list[str]:
    trace = [] if trace is None else trace
    scripted = _ScriptedTaskManager(
        tasks,
        statuses,
        trace,
        raising_task_id=raising_task_id,
    )

    class _FakeTaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def __new__(cls):
            return scripted

    monkeypatch.setattr(task_manager_module, "TaskManager", _FakeTaskManager)
    monkeypatch.setattr(
        worker,
        "_release_lip_sync_models",
        lambda worker_id: trace.append(f"release:lip:{worker_id}"),
    )
    monkeypatch.setattr(
        worker,
        "_drain_and_verify_gpu_worker",
        lambda worker_id, _reason, **_kwargs: trace.append(f"release:lip:{worker_id}") or False,
    )
    monkeypatch.setattr(worker, "_renew_lip_sync_residency", lambda _worker_id: True)
    worker._run_worker_loop("gpu-0-1:1", ["gpu"], _StopAfterWait(trace), 0.01)
    return trace


def test_consecutive_lip_tasks_reuse_until_queue_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_script(
        monkeypatch,
        [
            _task("lip-1", "metahuman_generate"),
            _task("lip-2", "metahuman_upload_generate"),
            None,
        ],
        {"lip-1": TaskStatus.COMPLETED, "lip-2": TaskStatus.COMPLETED},
    )

    first_release = trace.index("release:lip:gpu-0-1:1")
    assert trace.index("execute:lip-2") < first_release
    assert trace.index("status:lip-2:completed") < first_release
    assert trace[first_release - 1] == "claim:none"


def test_empty_queue_releases_warm_lip_models_before_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_script(
        monkeypatch,
        [_task("lip-1", "metahuman_generate"), None],
        {"lip-1": TaskStatus.COMPLETED},
    )

    assert (
        trace.index("claim:none")
        < trace.index("release:lip:gpu-0-1:1")
        < trace.index("wait")
    )


def test_switch_to_tts_releases_lip_models_before_tts_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_script(
        monkeypatch,
        [
            _task("lip-1", "metahuman_generate"),
            _task("tts-1", "tts_v3_library_clone"),
            None,
        ],
        {"lip-1": TaskStatus.COMPLETED, "tts-1": TaskStatus.COMPLETED},
    )

    assert (
        trace.index("claim:tts-1")
        < trace.index("release:lip:gpu-0-1:1")
        < trace.index("execute:tts-1")
    )


def test_failed_lip_task_releases_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_script(
        monkeypatch,
        [_task("lip-failed", "metahuman_generate"), None],
        {"lip-failed": TaskStatus.FAILED},
    )

    assert (
        trace.index("status:lip-failed:failed")
        < trace.index("release:lip:gpu-0-1:1")
        < trace.index("claim:none")
    )


def test_stale_attempt_does_not_reuse_replacement_attempt_models(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_script(
        monkeypatch,
        [_task("lip-stale", "metahuman_generate"), None],
        {
            "lip-stale": SimpleNamespace(
                status=TaskStatus.COMPLETED,
                worker_id="gpu-0-2:1",
                attempts=2,
            )
        },
    )

    assert (
        trace.index("status:lip-stale:completed")
        < trace.index("release:lip:gpu-0-1:1")
        < trace.index("claim:none")
    )


def test_escaped_lip_exception_releases_before_worker_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    trace: list[str] = []
    with pytest.raises(RuntimeError, match="handler escaped task manager"):
        _run_script(
            monkeypatch,
            [_task("lip-error", "metahuman_upload_generate")],
            {},
            raising_task_id="lip-error",
            trace=trace,
        )

    assert trace[:3] == [
        "claim:lip-error",
        "execute:lip-error",
        "release:lip:gpu-0-1:1",
    ]


def test_clean_worker_exit_does_not_create_a_gpu_context(monkeypatch: pytest.MonkeyPatch) -> None:
    trace: list[str] = []

    class _FakeTaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

    monkeypatch.setattr(task_manager_module, "TaskManager", _FakeTaskManager)
    monkeypatch.setattr(
        worker,
        "_release_lip_sync_models",
        lambda worker_id: trace.append(f"release:lip:{worker_id}"),
    )

    worker._run_worker_loop("gpu-0-1:1", ["gpu"], _AlreadyStopped(), 0.01)

    assert trace == []
