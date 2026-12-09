from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest

from app import worker
from app.api import task_manager as task_manager_module
from app.api.task_manager import TaskStatus
from app.services import gpu_resource_manager


def _configure_fast_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "_gpu_startup_baseline_mb", 256.0)
    monkeypatch.setenv("APP_GPU_IDLE_RESIDUAL_ALLOWANCE_MB", "512")
    monkeypatch.setenv("APP_GPU_RELEASE_VERIFY_SAMPLES", "3")
    monkeypatch.setenv("APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS", "0")
    monkeypatch.setattr(worker, "_synchronize_cuda", lambda: None)


def test_release_verification_accepts_only_two_settled_final_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fast_verification(monkeypatch)
    samples = iter((1800.0, 700.0, 700.0))
    monkeypatch.setattr(worker, "_current_process_cuda_memory_mb", lambda: next(samples))

    safe, measured, max_mb = worker._released_gpu_memory_is_safe()  # noqa: SLF001

    assert safe is True
    assert measured == [1800.0, 700.0, 700.0]
    assert max_mb == 768.0


def test_normal_release_with_3872_mb_residual_keeps_quarantine_and_restarts_only_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fast_verification(monkeypatch)
    events: list[str] = []
    monkeypatch.setattr(
        gpu_resource_manager,
        "begin_gpu_worker_draining",
        lambda worker_id, _token: events.append(f"begin:{worker_id}") or True,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "finish_gpu_worker_draining",
        lambda worker_id, _token: events.append(f"finish:{worker_id}") or True,
    )
    monkeypatch.setattr(worker, "_current_process_cuda_memory_mb", lambda: 3872.0)

    restart = worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-1:1",
        "idle regression",
        release_callback=lambda worker_id: events.append(f"release:{worker_id}"),
    )

    assert restart is True
    assert events == ["begin:gpu-0-1:1", "release:gpu-0-1:1"]


def test_unknown_process_vram_fails_closed_and_keeps_quarantine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fast_verification(monkeypatch)
    events: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "begin_gpu_worker_draining", lambda *_args: True)
    monkeypatch.setattr(
        gpu_resource_manager,
        "finish_gpu_worker_draining",
        lambda *_args: events.append("finish") or True,
    )
    monkeypatch.setattr(worker, "_current_process_cuda_memory_mb", lambda: None)

    assert worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-1:1",
        "unknown probe",
        release_callback=lambda _worker_id: events.append("release"),
    ) is True
    assert events == ["release"]


def test_process_vram_requires_driver_probe_even_when_torch_reports_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_nvidia_smi_process_memory_mb", lambda: None)
    monkeypatch.setattr(worker, "_torch_process_memory_mb", lambda: 0.0)
    assert worker._current_process_cuda_memory_mb() is None  # noqa: SLF001

    monkeypatch.setattr(worker, "_nvidia_smi_process_memory_mb", lambda: 0.0)
    assert worker._current_process_cuda_memory_mb() == 0.0  # noqa: SLF001


def test_nvidia_smi_success_without_current_pid_means_zero_process_vram(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_current_process_pid_candidates", lambda: {123})
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="456, 3872 MiB\n",
            stderr="",
        ),
    )

    assert worker._nvidia_smi_process_memory_mb() == 0.0  # noqa: SLF001


def test_nvidia_smi_failure_is_an_unknown_process_vram_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=1,
            stdout="",
            stderr="driver unavailable",
        ),
    )

    assert worker._nvidia_smi_process_memory_mb() is None  # noqa: SLF001


def test_nvidia_smi_unparseable_current_pid_row_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_current_process_pid_candidates", lambda: {123})
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="123, [Not Supported]\n",
            stderr="",
        ),
    )

    assert worker._nvidia_smi_process_memory_mb() is None  # noqa: SLF001


def test_nvidia_smi_counts_vllm_child_but_ignores_other_container_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    self_status = "Pid:\t7\nPPid:\t0\nNSpid:\t555733\t7\n"
    snapshots = [
        self_status,
        "Pid:\t12\nPPid:\t7\nNSpid:\t555900\t12\n",
        "Pid:\t13\nPPid:\t12\nNSpid:\t555901\t13\n",
        "Pid:\t99\nPPid:\t1\nNSpid:\t888888\t99\n",
    ]
    monkeypatch.setattr(
        worker,
        "_read_proc_status_text",
        lambda path: self_status if path == "/proc/self/status" else None,
    )
    monkeypatch.setattr(worker, "_visible_proc_status_snapshots", lambda: snapshots)
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout=(
                "555900, 3872 MiB\n"  # IndexTTS2/vLLM child
                "888888, 9000 MiB\n"  # another container/host process
                "12, 7000 MiB\n"  # host PID colliding with inner child PID
            ),
            stderr="",
        ),
    )

    assert worker._current_process_pid_candidates() == {  # noqa: SLF001
        555733,
        555900,
        555901,
    }
    assert worker._nvidia_smi_process_memory_mb() == 3872.0  # noqa: SLF001


def test_process_tree_does_not_adopt_a_visible_unrelated_host_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    self_status = "Pid:\t7\nPPid:\t0\nNSpid:\t555733\t7\n"
    monkeypatch.setattr(worker, "_read_proc_status_text", lambda _path: self_status)
    monkeypatch.setattr(
        worker,
        "_visible_proc_status_snapshots",
        lambda: [
            self_status,
            "Pid:\t88\nPPid:\t1\nNSpid:\t999999\t88\n",
        ],
    )

    assert worker._current_process_pid_candidates() == {555733}  # noqa: SLF001


@pytest.mark.parametrize(
    "blocked_stage",
    ["release", "synchronize", "probe", "finish"],
)
def test_cleanup_hard_timeout_covers_release_and_verification_stages(
    monkeypatch: pytest.MonkeyPatch,
    blocked_stage: str,
) -> None:
    _configure_fast_verification(monkeypatch)
    gate = threading.Event()
    events: list[str] = []

    def maybe_block(stage: str) -> None:
        if blocked_stage == stage:
            gate.wait()

    def finish_drain(*_args) -> bool:
        maybe_block("finish")
        events.append("finish")
        return True

    monkeypatch.setattr(gpu_resource_manager, "begin_gpu_worker_draining", lambda *_args: True)
    monkeypatch.setattr(
        gpu_resource_manager,
        "renew_gpu_worker_draining",
        lambda *_args: events.append("renew") or True,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "finish_gpu_worker_draining",
        finish_drain,
    )
    monkeypatch.setattr(worker, "_gpu_release_hard_timeout_seconds", lambda: 0.04)
    monkeypatch.setattr(
        worker,
        "_gpu_worker_draining_renew_interval_seconds",
        lambda: 0.005,
    )

    monkeypatch.setattr(worker, "_synchronize_cuda", lambda: maybe_block("synchronize"))
    monkeypatch.setattr(
        worker,
        "_current_process_cuda_memory_mb",
        lambda: maybe_block("probe") or 0.0,
    )
    started = time.monotonic()
    restart_required = worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-timeout:1",
        f"blocked {blocked_stage}",
        release_callback=lambda _worker_id: maybe_block("release"),
    )
    elapsed = time.monotonic() - started

    assert restart_required is True
    assert elapsed < 0.2
    assert events.count("renew") >= 1
    assert "finish" not in events
    gate.set()


def test_slow_verification_keeps_renewing_exact_drain_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fast_verification(monkeypatch)
    events: list[tuple[str, str]] = []
    token_holder: list[str] = []

    def begin(_worker_id: str, token: str) -> bool:
        token_holder.append(token)
        return True

    monkeypatch.setattr(gpu_resource_manager, "begin_gpu_worker_draining", begin)
    monkeypatch.setattr(
        gpu_resource_manager,
        "renew_gpu_worker_draining",
        lambda _worker_id, token: events.append(("renew", token)) or True,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "finish_gpu_worker_draining",
        lambda _worker_id, token: events.append(("finish", token)) or True,
    )
    monkeypatch.setattr(worker, "_gpu_release_hard_timeout_seconds", lambda: 1.0)
    monkeypatch.setattr(
        worker,
        "_gpu_worker_draining_renew_interval_seconds",
        lambda: 0.005,
    )
    monkeypatch.setattr(worker, "_synchronize_cuda", lambda: time.sleep(0.015))
    monkeypatch.setattr(
        worker,
        "_current_process_cuda_memory_mb",
        lambda: time.sleep(0.015) or 0.0,
    )

    assert worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-slow-probe:1",
        "slow verification",
        release_callback=lambda _worker_id: None,
    ) is False
    token = token_holder[0]
    assert sum(1 for event, value in events if event == "renew" and value == token) >= 3
    assert events[-1] == ("finish", token)


def test_drain_renew_failure_is_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fast_verification(monkeypatch)
    gate = threading.Event()
    events: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "begin_gpu_worker_draining", lambda *_args: True)
    monkeypatch.setattr(
        gpu_resource_manager,
        "renew_gpu_worker_draining",
        lambda *_args: events.append("renew-failed") or False,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "finish_gpu_worker_draining",
        lambda *_args: events.append("finish") or True,
    )
    monkeypatch.setattr(worker, "_gpu_release_hard_timeout_seconds", lambda: 1.0)
    monkeypatch.setattr(
        worker,
        "_gpu_worker_draining_renew_interval_seconds",
        lambda: 0.005,
    )

    assert worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-renew-failed:1",
        "renew failed",
        release_callback=lambda _worker_id: gate.wait(),
    ) is True
    assert events == ["renew-failed"]
    gate.set()


def test_forced_restart_bypasses_stuck_threads_and_exits_only_current_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    stop_event = threading.Event()

    class _NeverDoneFuture:
        @staticmethod
        def done() -> bool:
            return False

    class _Executor:
        def shutdown(self, *, wait: bool, cancel_futures: bool) -> None:
            calls.append(("shutdown", wait, cancel_futures))

    monkeypatch.setattr(worker, "_gpu_worker_restart_grace_seconds", lambda: 0.01)
    monkeypatch.setattr(
        worker,
        "_hard_exit_current_worker",
        lambda exit_code: calls.append(("exit", exit_code)),
    )
    started = time.monotonic()
    worker._force_restart_current_worker(  # noqa: SLF001
        _Executor(),
        [_NeverDoneFuture()],
        stop_event,
    )

    assert time.monotonic() - started < 0.2
    assert stop_event.is_set()
    assert calls == [
        ("shutdown", False, True),
        ("exit", worker._GPU_WORKER_RESTART_EXIT_CODE),  # noqa: SLF001
    ]


def test_preexecution_recovery_publishes_restart_before_a_blocked_cas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _tts_task("warm-tts")
    second = SimpleNamespace(
        task_id="claimed-asr",
        task_type="extract_audio",
        handler_name="extract_audio",
        queue_name="gpu",
        worker_id="gpu-0-1:1",
        attempts=1,
    )
    tasks = deque((first, second))
    cas_gate = threading.Event()
    stop_event = threading.Event()
    restart_event = threading.Event()

    class _TaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def claim_next(self, *_args, **_kwargs):
            return tasks.popleft()

        @staticmethod
        def execute_claimed(_info) -> None:
            return None

        @staticmethod
        def get(task_id: str):
            assert task_id == "warm-tts"
            return SimpleNamespace(
                status=TaskStatus.COMPLETED,
                worker_id="gpu-0-1:1",
                attempts=1,
                context={},
                error="",
                message="",
            )

        @staticmethod
        def recover_claim_before_execution_failure(_info, _error) -> bool:
            cas_gate.wait()
            return True

    monkeypatch.setattr(task_manager_module, "TaskManager", _TaskManager)
    monkeypatch.setattr(worker, "_other_running_gpu_claim_exists", lambda _worker_id: False)
    monkeypatch.setattr(worker, "_renew_tts_residency", lambda *_args: True)
    monkeypatch.setattr(worker, "_drain_and_verify_gpu_worker", lambda *_args, **_kwargs: True)

    loop_thread = threading.Thread(
        target=worker._run_worker_loop,  # noqa: SLF001
        args=("gpu-0-1:1", ["gpu"], stop_event, 0.01, restart_event),
        daemon=True,
    )
    loop_thread.start()

    assert restart_event.wait(0.2) is True
    assert loop_thread.is_alive() is True
    cas_gate.set()
    loop_thread.join(timeout=0.2)
    assert loop_thread.is_alive() is False
    assert stop_event.is_set() is True


def test_release_all_gpu_resources_attempts_every_runtime_before_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    def fail_tts(_worker_id: str = "", _engine: str = "") -> None:
        events.append("tts")
        raise RuntimeError("tts release failed")

    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", fail_tts)
    monkeypatch.setattr(gpu_resource_manager, "release_asr_models", lambda: events.append("asr"))
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_lip_sync_models",
        lambda _worker_id="": events.append("lip"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_background_models",
        lambda: events.append("background"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_content_safety_gpu_models",
        lambda: events.append("content_safety"),
    )
    monkeypatch.setattr(gpu_resource_manager.gc, "collect", lambda: 0)
    monkeypatch.setattr(gpu_resource_manager, "_clear_torch_cuda_cache", lambda: None)

    with pytest.raises(gpu_resource_manager.GpuModelReleaseError, match="tts release failed"):
        gpu_resource_manager.release_all_gpu_resources("gpu-0-1:1")

    assert events == ["tts", "asr", "lip", "background", "content_safety"]


class _StopEvent:
    def __init__(self) -> None:
        self.stopped = False

    def is_set(self) -> bool:
        return self.stopped

    def set(self) -> None:
        self.stopped = True

    def wait(self, _seconds: float) -> bool:
        self.stopped = True
        return True


def _tts_task(task_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        task_id=task_id,
        task_type="tts_v3_library_clone",
        handler_name="tts_v3_library_clone",
        queue_name="gpu",
        worker_id="gpu-0-1:1",
        attempts=1,
    )


def test_signal_shutdown_cleans_a_completed_warm_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_event = _StopEvent()
    task = _tts_task("tts-completed")
    events: list[str] = []

    class _TaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def claim_next(self, *_args, **_kwargs):
            events.append("claim")
            return task

        def execute_claimed(self, _info) -> None:
            events.append("execute")

        def get(self, _task_id: str):
            events.append("status")
            stop_event.set()
            return SimpleNamespace(
                status=TaskStatus.COMPLETED,
                worker_id="gpu-0-1:1",
                attempts=1,
                context={},
                error="",
                message="",
            )

    monkeypatch.setattr(task_manager_module, "TaskManager", _TaskManager)
    monkeypatch.setattr(worker, "_other_running_gpu_claim_exists", lambda _worker_id: False)
    monkeypatch.setattr(worker, "_renew_tts_residency", lambda *_args: True)
    monkeypatch.setattr(
        worker,
        "_drain_and_verify_gpu_worker",
        lambda _worker_id, reason, **_kwargs: events.append(f"drain:{reason}") or False,
    )

    worker._run_worker_loop("gpu-0-1:1", ["gpu"], stop_event, 0.01)  # noqa: SLF001

    assert events == ["claim", "execute", "status", "drain:GPU worker shutdown"]


def test_gpu_loop_clears_previous_process_slots_before_first_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_event = _StopEvent()
    events: list[str] = []

    class _TaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def __init__(self) -> None:
            events.append("manager")

        def claim_next(self, *_args, **_kwargs):
            events.append("claim")
            return None

    monkeypatch.setattr(task_manager_module, "TaskManager", _TaskManager)
    monkeypatch.setattr(
        gpu_resource_manager,
        "clear_stale_gpu_worker_slots_on_start",
        lambda worker_id: events.append(f"clear:{worker_id}") or True,
    )

    worker._run_worker_loop("gpu-0-1:1", ["gpu"], stop_event, 0.01)  # noqa: SLF001

    assert events == ["clear:gpu-0-1:1", "manager", "claim"]


def test_idle_residual_stops_worker_before_any_later_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_event = _StopEvent()
    tasks = deque((_tts_task("first"), None, _tts_task("must-not-run")))
    events: list[str] = []

    class _TaskManager:
        @staticmethod
        def _task_lease_seconds() -> int:
            return 900

        def claim_next(self, *_args, **_kwargs):
            task = tasks.popleft()
            events.append(f"claim:{getattr(task, 'task_id', 'none')}")
            return task

        def execute_claimed(self, info) -> None:
            events.append(f"execute:{info.task_id}")

        def get(self, _task_id: str):
            return SimpleNamespace(
                status=TaskStatus.COMPLETED,
                worker_id="gpu-0-1:1",
                attempts=1,
                context={},
                error="",
                message="",
            )

    monkeypatch.setattr(task_manager_module, "TaskManager", _TaskManager)
    monkeypatch.setattr(worker, "_other_running_gpu_claim_exists", lambda _worker_id: False)
    monkeypatch.setattr(worker, "_renew_tts_residency", lambda *_args: True)
    monkeypatch.setattr(worker, "_drain_and_verify_gpu_worker", lambda *_args, **_kwargs: True)

    worker._run_worker_loop("gpu-0-1:1", ["gpu"], stop_event, 0.01)  # noqa: SLF001

    assert events == ["claim:first", "execute:first", "claim:none"]
    assert stop_event.stopped is True
