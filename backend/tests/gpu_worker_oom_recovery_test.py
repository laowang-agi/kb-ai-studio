from __future__ import annotations

from collections import deque
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

from app import worker
from app.api import task_manager as task_manager_module
from app.api.task_manager import TaskStatus


class _StopEvent:
    def __init__(self, trace: list[str]) -> None:
        self._set = False
        self._trace = trace

    def is_set(self) -> bool:
        return self._set

    def set(self) -> None:
        self._trace.append("stop")
        self._set = True

    def wait(self, _seconds: float) -> bool:
        self._trace.append("wait")
        self._set = True
        return True


class _ScriptedTaskManager:
    def __init__(self, tasks, final_infos, trace: list[str]) -> None:
        self._tasks = deque(tasks)
        self._final_infos = final_infos
        self._trace = trace

    def claim_next(self, _queues, _worker_id, *, lease_seconds):
        assert lease_seconds == 900
        task = self._tasks.popleft()
        self._trace.append(f"claim:{task.task_id if task is not None else 'none'}")
        return task

    def execute_claimed(self, info) -> None:
        self._trace.append(f"execute:{info.task_id}")

    def get(self, task_id: str):
        self._trace.append(f"status:{task_id}")
        return self._final_infos[task_id]

    def recover_claim_before_execution_failure(self, info, error) -> bool:
        self._trace.append(f"recover-claim:{info.task_id}:{type(error).__name__}")
        return True


def _task(
    task_id: str,
    *,
    queue_name: str = "gpu",
    handler_name: str = "tts_v3_library_clone",
) -> SimpleNamespace:
    return SimpleNamespace(
        task_id=task_id,
        task_type=handler_name,
        handler_name=handler_name,
        queue_name=queue_name,
        worker_id="gpu-0-2:1",
        attempts=1,
    )


def _final(
    status: TaskStatus,
    *,
    error_code: str = "",
    worker_id: str = "gpu-0-2:1",
    attempts: int = 1,
) -> SimpleNamespace:
    return SimpleNamespace(
        status=status,
        worker_id=worker_id,
        attempts=attempts,
        context={"error_code": error_code},
        error="CUDA out of memory" if error_code == "GPU_OOM" else "",
        message="",
    )


def _run_loop(
    monkeypatch: pytest.MonkeyPatch,
    tasks,
    final_infos,
    *,
    restart_required: bool,
    other_gpu_claimed: bool = False,
    tts_release_raises_once: bool = False,
) -> list[str]:
    trace: list[str] = []
    scripted = _ScriptedTaskManager(tasks, final_infos, trace)

    class _FakeTaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def __new__(cls):
            return scripted

    monkeypatch.setattr(task_manager_module, "TaskManager", _FakeTaskManager)
    monkeypatch.setattr(
        worker,
        "_recover_gpu_worker_after_oom",
        lambda info, worker_id: trace.append(f"recover:{info.task_id}:{worker_id}") or restart_required,
    )
    monkeypatch.setattr(
        worker,
        "_release_lip_sync_models",
        lambda worker_id: trace.append(f"release:lip:{worker_id}"),
    )
    release_failed = False

    def release_tts(*_args) -> None:
        nonlocal release_failed
        trace.append("release:tts")
        if tts_release_raises_once and not release_failed:
            release_failed = True
            raise RuntimeError("model release failed")

    monkeypatch.setattr(worker, "_release_tts_models", release_tts)

    def drain_worker(_worker_id, _reason, **_kwargs) -> bool:
        try:
            release_tts()
        except RuntimeError:
            return True
        return False

    monkeypatch.setattr(worker, "_drain_and_verify_gpu_worker", drain_worker)
    monkeypatch.setattr(
        worker,
        "_renew_tts_residency",
        lambda worker_id, engine: trace.append(f"renew:tts:{worker_id}:{engine}") or True,
    )
    monkeypatch.setattr(
        worker,
        "_other_running_gpu_claim_exists",
        lambda _worker_id: trace.append("check:other-gpu") or other_gpu_claimed,
    )
    try:
        worker._run_worker_loop("gpu-0-2:1", ["gpu"], _StopEvent(trace), 0.01)
    except RuntimeError:
        if not tts_release_raises_once:
            raise
        trace.append("loop-error")
    return trace


def test_failed_gpu_oom_is_cleaned_after_final_status_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("oom"), _task("next"), None],
        {
            "oom": _final(TaskStatus.FAILED, error_code="GPU_OOM"),
            "next": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
    )

    assert trace.index("execute:oom") < trace.index("status:oom") < trace.index("recover:oom:gpu-0-2:1")
    assert trace.index("recover:oom:gpu-0-2:1") < trace.index("execute:next")


def test_unreleased_gpu_memory_stops_worker_before_another_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("oom")],
        {"oom": _final(TaskStatus.FAILED, error_code="GPU_OOM")},
        restart_required=True,
    )

    assert trace[:4] == [
        "claim:oom",
        "execute:oom",
        "status:oom",
        "recover:oom:gpu-0-2:1",
    ]
    assert "stop" in trace
    assert "claim:none" not in trace


def test_successful_gpu_task_never_runs_oom_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("ok"), None],
        {"ok": _final(TaskStatus.COMPLETED)},
        restart_required=True,
    )

    assert "execute:ok" in trace
    assert not any(item.startswith("recover:") for item in trace)


def test_consecutive_same_engine_tts_tasks_reuse_warm_model_until_queue_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("first"), _task("second"), None],
        {
            "first": _final(TaskStatus.COMPLETED),
            "second": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
    )

    first_execute = trace.index("execute:first")
    second_execute = trace.index("execute:second")
    assert "release:tts" not in trace[first_execute:second_execute]
    assert trace.index("release:tts", second_execute) > second_execute


def test_warm_tts_yields_when_another_worker_already_claimed_gpu_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("first"), _task("next"), None],
        {
            "first": _final(TaskStatus.COMPLETED),
            "next": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
        other_gpu_claimed=True,
    )

    assert trace.index("status:first") < trace.index("release:tts") < trace.index("claim:next")


def test_switching_tts_engine_releases_previous_warm_model_before_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [
            _task("v3", handler_name="tts_v3_library_clone"),
            _task("v2", handler_name="tts_v2_library_clone"),
            None,
        ],
        {
            "v3": _final(TaskStatus.COMPLETED),
            "v2": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
    )

    assert trace.index("status:v3") < trace.index("release:tts") < trace.index("execute:v2")


def test_failed_warm_tts_release_resolves_claim_before_worker_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [
            _task("v3", handler_name="tts_v3_library_clone"),
            _task("v2", handler_name="tts_v2_library_clone"),
        ],
        {"v3": _final(TaskStatus.COMPLETED)},
        restart_required=False,
        tts_release_raises_once=True,
    )

    assert trace.index("claim:v2") < trace.index("release:tts")
    assert trace.index("release:tts") < trace.index("recover-claim:v2:RuntimeError")
    assert trace.index("recover-claim:v2:RuntimeError") < trace.index("stop")
    assert "execute:v2" not in trace
    assert "loop-error" not in trace


def test_switching_away_from_tts_releases_warm_model_before_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [
            _task("tts"),
            _task("asr", handler_name="extract_audio"),
            None,
        ],
        {
            "tts": _final(TaskStatus.COMPLETED),
            "asr": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
    )

    assert trace.index("status:tts") < trace.index("release:tts") < trace.index("execute:asr")


def test_non_oom_tts_failure_releases_before_worker_claims_more_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("failed"), _task("next"), None],
        {
            "failed": _final(TaskStatus.FAILED),
            "next": _final(TaskStatus.COMPLETED),
        },
        restart_required=False,
    )

    assert trace.index("status:failed") < trace.index("release:tts") < trace.index("claim:next")


def test_non_gpu_failure_does_not_run_gpu_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("io-oom", queue_name="io"), None],
        {"io-oom": _final(TaskStatus.FAILED, error_code="GPU_OOM")},
        restart_required=True,
    )

    assert "execute:io-oom" in trace
    assert "status:io-oom" not in trace
    assert not any(item.startswith("recover:") for item in trace)


def test_stale_failed_attempt_does_not_restart_current_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = _run_loop(
        monkeypatch,
        [_task("stale"), None],
        {
            "stale": _final(
                TaskStatus.FAILED,
                error_code="GPU_OOM",
                worker_id="gpu-0-1:1",
                attempts=2,
            )
        },
        restart_required=True,
    )

    assert "status:stale" in trace
    assert not any(item.startswith("recover:") for item in trace)


@pytest.mark.parametrize(
    ("used_mb", "restart_required"),
    [(512.0, False), (2048.0, True), (None, True)],
)
def test_post_oom_probe_controls_process_restart(
    monkeypatch: pytest.MonkeyPatch,
    used_mb: float | None,
    restart_required: bool,
) -> None:
    released: list[str] = []
    monkeypatch.setenv("APP_GPU_OOM_RECOVERY_MAX_MB", "1024")
    monkeypatch.setattr(
        worker,
        "_release_gpu_resources_after_oom",
        lambda info, worker_id: released.append(f"{info.task_id}:{worker_id}"),
    )
    from app.services import gpu_resource_manager

    monkeypatch.setattr(gpu_resource_manager, "begin_gpu_worker_draining", lambda *_args: True)
    monkeypatch.setattr(gpu_resource_manager, "finish_gpu_worker_draining", lambda *_args: True)
    monkeypatch.setattr(worker, "_gpu_startup_baseline_mb", 0.0)
    monkeypatch.setenv("APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS", "0")
    monkeypatch.setattr(worker, "_current_process_cuda_memory_mb", lambda: used_mb)

    assert worker._recover_gpu_worker_after_oom(_task("oom"), "gpu-0-2:1") is restart_required
    assert released == ["oom:gpu-0-2:1"]


def test_nvidia_smi_probe_matches_host_pid_from_container_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_current_process_pid_candidates", lambda: {1, 555733})
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(
            args=args,
            returncode=0,
            stdout="555626, 366\n555733, 22936\n",
            stderr="",
        ),
    )

    assert worker._nvidia_smi_process_memory_mb() == 22936.0
