"""Database-backed worker process for async product tasks."""

from __future__ import annotations

import argparse
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field

from app.core.gpu_queue_lock import gpu_queue_lock, is_gpu_queue
from app.core.runtime_checks import ensure_windows_cuda_dll_directories

ensure_windows_cuda_dll_directories()


_GPU_QUEUE_NAME = "gpu"
_GPU_OOM_ERROR_CODE = "GPU_OOM"
_GPU_OOM_RECOVERY_MAX_MB_ENV = "APP_GPU_OOM_RECOVERY_MAX_MB"
_DEFAULT_GPU_OOM_RECOVERY_MAX_MB = 1024.0
_GPU_IDLE_RESIDUAL_ALLOWANCE_MB_ENV = "APP_GPU_IDLE_RESIDUAL_ALLOWANCE_MB"
_DEFAULT_GPU_IDLE_RESIDUAL_ALLOWANCE_MB = 1024.0
_GPU_RELEASE_VERIFY_SAMPLES_ENV = "APP_GPU_RELEASE_VERIFY_SAMPLES"
_DEFAULT_GPU_RELEASE_VERIFY_SAMPLES = 3
_GPU_RELEASE_VERIFY_INTERVAL_SECONDS_ENV = "APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS"
_DEFAULT_GPU_RELEASE_VERIFY_INTERVAL_SECONDS = 0.25
_GPU_RELEASE_HARD_TIMEOUT_SECONDS_ENV = "APP_GPU_RELEASE_HARD_TIMEOUT_SECONDS"
_DEFAULT_GPU_RELEASE_HARD_TIMEOUT_SECONDS = 45.0
_GPU_WORKER_RESTART_GRACE_SECONDS_ENV = "APP_GPU_WORKER_RESTART_GRACE_SECONDS"
_DEFAULT_GPU_WORKER_RESTART_GRACE_SECONDS = 2.0
_GPU_WORKER_RESTART_EXIT_CODE = 75
_gpu_startup_baseline_mb: float | None = 0.0
_ASR_TASK_HANDLERS = frozenset(
    {
        "extract_audio",
        "extract_link",
        "voice_library_process_audio",
    }
)


def _parse_queues(value: str) -> list[str]:
    queues = [item.strip() for item in str(value or "").split(",") if item.strip()]
    return queues or ["default"]


def _is_lip_sync_task(info: object) -> bool:
    from app.services.gpu_resource_manager import is_lip_sync_task_handler

    return is_lip_sync_task_handler(str(getattr(info, "handler_name", "") or ""))


def _tts_model_family(info: object) -> str:
    from app.services.gpu_resource_manager import tts_engine_for_task_handler

    handler_name = str(
        getattr(info, "handler_name", "")
        or getattr(info, "task_type", "")
        or ""
    ).strip()
    return tts_engine_for_task_handler(handler_name)


def _gpu_runtime_family(info: object) -> str:
    """Return the process-local runtime family that may stay warm after a task."""
    queue_name = str(getattr(info, "queue_name", "") or "").strip().lower()
    if queue_name and queue_name != _GPU_QUEUE_NAME:
        return ""
    tts_family = _tts_model_family(info)
    if tts_family:
        return f"tts:{tts_family}"
    if _is_lip_sync_task(info):
        return "lip_sync"
    handler_name = str(
        getattr(info, "handler_name", "")
        or getattr(info, "task_type", "")
        or ""
    ).strip()
    if handler_name in _ASR_TASK_HANDLERS:
        return "asr"
    if "background" in handler_name:
        return "background"
    return f"other:{handler_name or 'unknown'}"


def _release_tts_models(worker_id: str = "", engine: str = "") -> None:
    from app.services.gpu_resource_manager import release_tts_models

    release_tts_models(worker_id, engine)


def _renew_tts_residency(worker_id: str, engine: str) -> bool:
    from app.services.gpu_resource_manager import renew_tts_residency

    return renew_tts_residency(worker_id, engine)


def _other_running_gpu_claim_exists(worker_id: str) -> bool:
    """Return whether another worker already owns work waiting for this card."""
    try:
        from app.core.local_db import get_connection

        current_worker = str(worker_id or "")
        gpu_match = re.match(r"^gpu-([0-9]+)-", current_worker)
        with get_connection() as conn:
            if gpu_match is None:
                row = conn.execute(
                    """
                    SELECT 1
                    FROM async_tasks
                    WHERE status = 'running'
                      AND queue_name = ?
                      AND worker_id != ?
                    LIMIT 1
                    """,
                    (_GPU_QUEUE_NAME, current_worker),
                ).fetchone()
            else:
                worker_prefix = f"gpu-{gpu_match.group(1)}-%"
                row = conn.execute(
                    """
                    SELECT 1
                    FROM async_tasks
                    WHERE status = 'running'
                      AND queue_name = ?
                      AND worker_id != ?
                      AND (
                          worker_id LIKE ?
                          OR worker_id NOT GLOB 'gpu-[0-9]*-*'
                      )
                    LIMIT 1
                    """,
                    (_GPU_QUEUE_NAME, current_worker, worker_prefix),
                ).fetchone()
            return row is not None
    except Exception as exc:
        # Reuse is an optimization. If ownership cannot be checked, release the
        # warm model rather than risk hiding VRAM from another claimed task.
        print(f"[worker] Failed to inspect competing GPU claims: {exc}; releasing warm TTS", flush=True)
        return True


def _release_lip_sync_models(worker_id: str) -> None:
    from app.services.gpu_resource_manager import release_lip_sync_models

    release_lip_sync_models(worker_id)


def _renew_lip_sync_residency(worker_id: str) -> bool:
    from app.services.gpu_resource_manager import renew_lip_sync_residency

    return renew_lip_sync_residency(worker_id)


def _status_value(info: object | None) -> str:
    status = getattr(info, "status", "") if info is not None else ""
    return str(getattr(status, "value", status) or "").strip().lower()


def _same_task_attempt(claimed: object, final_info: object | None) -> bool:
    if final_info is None:
        return False
    return bool(
        str(getattr(final_info, "worker_id", "") or "")
        == str(getattr(claimed, "worker_id", "") or "")
        and int(getattr(final_info, "attempts", 0) or 0)
        == int(getattr(claimed, "attempts", 0) or 0)
    )


def _is_failed_gpu_oom(claimed: object, final_info: object | None) -> bool:
    """Return whether this exact GPU worker attempt persisted a CUDA OOM failure."""
    if str(getattr(claimed, "queue_name", "") or "").strip().lower() != _GPU_QUEUE_NAME:
        return False
    if _status_value(final_info) != "failed" or not _same_task_attempt(claimed, final_info):
        return False

    context = getattr(final_info, "context", None)
    context = context if isinstance(context, dict) else {}
    if str(context.get("error_code") or "").strip().upper() == _GPU_OOM_ERROR_CODE:
        return True

    diagnostic = " ".join(
        str(value or "")
        for value in (
            getattr(final_info, "error", ""),
            getattr(final_info, "message", ""),
            context.get("failure_message"),
        )
    ).lower()
    return "cuda out of memory" in diagnostic or "outofmemoryerror" in diagnostic


def _gpu_oom_recovery_max_mb() -> float:
    return _finite_nonnegative_float_env(
        _GPU_OOM_RECOVERY_MAX_MB_ENV,
        _DEFAULT_GPU_OOM_RECOVERY_MAX_MB,
    )


def _parse_proc_status_pid_record(status_text: str) -> tuple[int, int, int] | None:
    """Return namespace PID, namespace parent PID, and host-visible PID."""
    fields: dict[str, str] = {}
    for line in str(status_text or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key in {"Pid", "PPid", "NSpid"}:
            fields[key] = value.strip()
    try:
        namespace_pid = int(fields.get("Pid") or 0)
        namespace_parent_pid = int(fields.get("PPid") or 0)
        namespace_chain = [
            int(value)
            for value in fields.get("NSpid", "").split()
        ]
    except ValueError:
        return None
    if namespace_chain:
        namespace_pid = namespace_chain[-1]
        host_pid = namespace_chain[0]
    else:
        host_pid = namespace_pid
    if namespace_pid <= 0 or host_pid <= 0:
        return None
    return namespace_pid, max(namespace_parent_pid, 0), host_pid


def _read_proc_status_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as status_file:
            return status_file.read()
    except OSError:
        return None


def _visible_proc_status_snapshots() -> list[str] | None:
    """Read processes visible inside this PID namespace/container."""
    if os.name != "posix" or not os.path.isdir("/proc"):
        return None
    try:
        entries = list(os.scandir("/proc"))
    except OSError:
        return None
    snapshots: list[str] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        status_text = _read_proc_status_text(f"/proc/{entry.name}/status")
        if status_text is not None:
            snapshots.append(status_text)
    return snapshots


def _current_process_pid_candidates() -> set[int] | None:
    """Return host PIDs for this worker and descendants in its container.

    ``nvidia-smi`` reports host-visible PIDs.  Inner/container PIDs are never
    added because their small numeric values can collide with unrelated host
    processes.  On Linux, an unreadable process namespace fails closed rather
    than silently omitting a GPU-owning vLLM child.
    """
    self_status = _read_proc_status_text("/proc/self/status")
    self_record = (
        _parse_proc_status_pid_record(self_status)
        if self_status is not None
        else None
    )
    snapshots = _visible_proc_status_snapshots()
    if snapshots is None:
        if os.name == "posix":
            return None
        return {os.getpid()}
    if self_record is None:
        return None

    records: dict[int, tuple[int, int]] = {}
    for snapshot in snapshots:
        record = _parse_proc_status_pid_record(snapshot)
        if record is None:
            continue
        namespace_pid, namespace_parent_pid, host_pid = record
        records[namespace_pid] = (namespace_parent_pid, host_pid)
    self_namespace_pid, self_parent_pid, self_host_pid = self_record
    records.setdefault(self_namespace_pid, (self_parent_pid, self_host_pid))

    descendants = {self_namespace_pid}
    changed = True
    while changed:
        changed = False
        for namespace_pid, (parent_pid, _host_pid) in records.items():
            if namespace_pid not in descendants and parent_pid in descendants:
                descendants.add(namespace_pid)
                changed = True
    host_pids = {
        records[namespace_pid][1]
        for namespace_pid in descendants
        if namespace_pid in records
    }
    return host_pids or None


def _windows_wddm_process_memory_mb(candidates: set[int]) -> float | None:
    """Query Win32 PDH Dedicated GPU Memory for Windows WDDM drivers where nvidia-smi reports [N/A]."""
    if os.name != "nt" or not candidates:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        pdh = ctypes.WinDLL("pdh.dll")
        query = wintypes.HANDLE()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return None
        try:
            counters = []
            for pid in sorted(candidates):
                counter = wintypes.HANDLE()
                path = f"\\GPU Process Memory(pid_{int(pid)}_*)\\Dedicated Usage"
                if pdh.PdhAddEnglishCounterW(query, path, 0, ctypes.byref(counter)) == 0:
                    counters.append(counter)
            if not counters:
                return 0.0
            collect_rc = pdh.PdhCollectQueryData(query)
            if collect_rc != 0:
                # When this PID currently holds zero active WDDM GPU engines/allocations,
                # PDH returns PDH_NO_DATA (0x800007D5) or PDH_INVALID_DATA (0xC0000BC6).
                if (collect_rc & 0xFFFFFFFF) in {0x800007D5, 0xC0000BC6}:
                    return float(_torch_process_memory_mb() or 0.0)
                return _torch_process_memory_mb()

            class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
                _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", ctypes.c_byte * 24)]

            fmt_large = 0x00000400
            total_bytes = 0
            for counter in counters:
                buf_size = wintypes.DWORD(0)
                item_cnt = wintypes.DWORD(0)
                pdh.PdhGetFormattedCounterArrayW(
                    counter, fmt_large, ctypes.byref(buf_size), ctypes.byref(item_cnt), None
                )
                if buf_size.value == 0 or item_cnt.value == 0:
                    continue
                buf = (ctypes.c_byte * (buf_size.value + 512))()
                buf_cap = wintypes.DWORD(len(buf))
                rc = pdh.PdhGetFormattedCounterArrayW(
                    counter, fmt_large, ctypes.byref(buf_cap), ctypes.byref(item_cnt), buf
                )
                if rc != 0:
                    continue
                items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
                for idx in range(item_cnt.value):
                    raw_bytes = bytes(items[idx].FmtValue[8:16])
                    val = ctypes.c_longlong.from_buffer_copy(raw_bytes).value
                    total_bytes += max(int(val), 0)
            return total_bytes / (1024 * 1024)
        finally:
            pdh.PdhCloseQuery(query)
    except Exception:
        return _torch_process_memory_mb()


def _nvidia_smi_process_memory_mb() -> float | None:
    candidates = _current_process_pid_candidates()
    if not candidates:
        return None
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return _windows_wddm_process_memory_mb(candidates)
    if completed.returncode != 0:
        return _windows_wddm_process_memory_mb(candidates)

    matched: list[float] = []
    current_pid_row_seen = False
    for line in completed.stdout.splitlines():
        columns = [value.strip() for value in line.split(",", 1)]
        if len(columns) != 2:
            continue
        try:
            process_id = int(columns[0])
        except ValueError:
            continue
        if process_id not in candidates:
            continue
        current_pid_row_seen = True
        memory_match = re.search(r"[0-9]+(?:\.[0-9]+)?", columns[1])
        if memory_match is not None:
            matched.append(float(memory_match.group(0)))
    if current_pid_row_seen and not matched:
        # Windows WDDM reports "[N/A]" for per-process memory in nvidia-smi;
        # fall back to Win32 PDH GPU Process Memory Dedicated Usage when on Windows.
        wddm_mb = _windows_wddm_process_memory_mb(candidates)
        if wddm_mb is not None:
            return wddm_mb
        # A row for this process with an unparseable value is a failed probe,
        # not proof that the process owns zero VRAM.
        return None
    # A successful query with no row for this PID means the process owns no
    # driver-visible CUDA allocation. It is different from a failed probe.
    return sum(matched) if matched else 0.0


def _torch_process_memory_mb() -> float | None:
    try:
        import torch

        if not torch.cuda.is_available():
            return 0.0
        total_bytes = 0
        for device_index in range(torch.cuda.device_count()):
            total_bytes += max(
                int(torch.cuda.memory_allocated(device_index)),
                int(torch.cuda.memory_reserved(device_index)),
            )
        return total_bytes / (1024 * 1024)
    except Exception:
        return None


def _current_process_cuda_memory_mb() -> float | None:
    """Measure this process, including allocations outside PyTorch when possible."""
    driver_visible_mb = _nvidia_smi_process_memory_mb()
    if driver_visible_mb is None:
        # PyTorch can truthfully report zero while ONNX/TensorRT still owns
        # several GiB in the same process. Never certify release without the
        # process-wide driver view.
        return None
    torch_mb = _torch_process_memory_mb()
    return max(driver_visible_mb, torch_mb if torch_mb is not None else 0.0)


def _finite_nonnegative_float_env(name: str, default: float) -> float:
    raw = str(os.getenv(name, default) or default).strip()
    try:
        value = float(raw)
    except ValueError:
        return default
    if not math.isfinite(value):
        return default
    return max(value, 0.0)


def _gpu_idle_residual_allowance_mb() -> float:
    return _finite_nonnegative_float_env(
        _GPU_IDLE_RESIDUAL_ALLOWANCE_MB_ENV,
        _DEFAULT_GPU_IDLE_RESIDUAL_ALLOWANCE_MB,
    )


def _gpu_release_verify_samples() -> int:
    raw = str(
        os.getenv(
            _GPU_RELEASE_VERIFY_SAMPLES_ENV,
            _DEFAULT_GPU_RELEASE_VERIFY_SAMPLES,
        )
        or ""
    ).strip()
    try:
        value = int(raw)
    except ValueError:
        value = _DEFAULT_GPU_RELEASE_VERIFY_SAMPLES
    return max(min(value, 5), 2)


def _gpu_release_verify_interval_seconds() -> float:
    return min(
        _finite_nonnegative_float_env(
            _GPU_RELEASE_VERIFY_INTERVAL_SECONDS_ENV,
            _DEFAULT_GPU_RELEASE_VERIFY_INTERVAL_SECONDS,
        ),
        2.0,
    )


def _gpu_release_hard_timeout_seconds() -> float:
    return min(
        max(
            _finite_nonnegative_float_env(
                _GPU_RELEASE_HARD_TIMEOUT_SECONDS_ENV,
                _DEFAULT_GPU_RELEASE_HARD_TIMEOUT_SECONDS,
            ),
            5.0,
        ),
        300.0,
    )


def _gpu_worker_draining_lease_duration_seconds() -> float:
    from app.services.gpu_resource_manager import (
        _gpu_worker_draining_lease_seconds,
    )

    return max(float(_gpu_worker_draining_lease_seconds()), 0.1)


def _gpu_worker_draining_renew_interval_seconds() -> float:
    lease_seconds = _gpu_worker_draining_lease_duration_seconds()
    return max(min(lease_seconds / 3.0, 5.0), 0.05)


def _synchronize_cuda() -> None:
    try:
        import torch

        if not torch.cuda.is_available():
            return
        for device_index in range(torch.cuda.device_count()):
            torch.cuda.synchronize(device_index)
    except Exception:
        # The independent nvidia-smi/PyTorch measurements below remain the
        # authority. Synchronization merely gives delayed frees time to settle.
        pass


def _capture_gpu_startup_baseline() -> float | None:
    """Capture the clean process footprint after CUDA provider verification."""
    _synchronize_cuda()
    value = _current_process_cuda_memory_mb()
    if value is None:
        print(
            "[worker] Could not measure clean process VRAM baseline; "
            "post-release verification will fail closed",
            flush=True,
        )
        return None
    print(f"[worker] Clean process VRAM baseline={value:.0f} MiB", flush=True)
    return max(float(value), 0.0)


def _released_gpu_memory_samples() -> list[float] | None:
    """Return settling samples, or None when any verification probe is unknown."""
    values: list[float] = []
    sample_count = _gpu_release_verify_samples()
    interval = _gpu_release_verify_interval_seconds()
    for index in range(sample_count):
        _synchronize_cuda()
        value = _current_process_cuda_memory_mb()
        if value is None:
            return None
        values.append(max(float(value), 0.0))
        if index + 1 < sample_count and interval > 0:
            time.sleep(interval)
    return values


def _released_gpu_memory_is_safe(
    *,
    absolute_max_mb: float | None = None,
) -> tuple[bool, list[float], float | None]:
    """Require the final two samples to return to startup baseline plus margin."""
    baseline_mb = _gpu_startup_baseline_mb
    if baseline_mb is None:
        return False, [], None
    max_mb = max(float(baseline_mb), 0.0) + _gpu_idle_residual_allowance_mb()
    if absolute_max_mb is not None:
        max_mb = min(max_mb, max(float(absolute_max_mb), 0.0))
    samples = _released_gpu_memory_samples()
    if samples is None:
        return False, [], max_mb
    stable_samples = samples[-2:]
    return max(stable_samples) <= max_mb, samples, max_mb


def _release_all_gpu_resources(worker_id: str) -> None:
    from app.services.gpu_resource_manager import release_all_gpu_resources

    release_all_gpu_resources(worker_id)


@dataclass
class _GpuCleanupOutcome:
    clean: bool = False
    samples: list[float] = field(default_factory=list)
    safe_max_mb: float | None = None
    error: BaseException | None = None


def _run_gpu_cleanup_with_drain_heartbeat(
    worker_id: str,
    drain_token: str,
    release_callback: Callable[[str], None],
    *,
    quarantined: bool,
    renew_drain: Callable[[str, str], bool],
    finish_drain: Callable[[str, str], bool],
    absolute_max_mb: float | None,
) -> _GpuCleanupOutcome:
    """Run release, verification, and marker finalization under one deadline.

    Every potentially blocking CUDA operation, including synchronize and
    ``nvidia-smi`` sampling, stays in the daemon thread. If any stage wedges,
    the coordinator returns at the hard deadline and process teardown becomes
    the final CUDA release guarantee.
    """
    completed = threading.Event()
    outcome = _GpuCleanupOutcome()
    heartbeat_stop = threading.Event()
    heartbeat_failed = threading.Event()
    heartbeat_error: list[BaseException] = []
    heartbeat_last_success = [time.monotonic()]

    def cleanup_target() -> None:
        try:
            release_callback(worker_id)
            safe, samples, max_mb = _released_gpu_memory_is_safe(
                absolute_max_mb=absolute_max_mb,
            )
            outcome.samples = samples
            outcome.safe_max_mb = max_mb
            if not quarantined:
                outcome.error = RuntimeError(
                    "GPU draining quarantine could not be established"
                )
                return
            if not safe:
                return
            if finish_drain(worker_id, drain_token):
                outcome.clean = True
            else:
                outcome.error = RuntimeError(
                    "GPU draining quarantine could not be cleared"
                )
        except BaseException as exc:
            outcome.error = exc
        finally:
            completed.set()

    renew_interval = _gpu_worker_draining_renew_interval_seconds()

    def heartbeat_target() -> None:
        while not heartbeat_stop.wait(renew_interval):
            try:
                renewed = renew_drain(worker_id, drain_token)
            except BaseException as exc:
                heartbeat_error.append(exc)
                heartbeat_failed.set()
                return
            if not renewed:
                heartbeat_error.append(
                    RuntimeError(
                        "GPU draining quarantine lease could not be renewed"
                    )
                )
                heartbeat_failed.set()
                return
            heartbeat_last_success[0] = time.monotonic()

    cleanup_thread = threading.Thread(
        target=cleanup_target,
        name=f"gpu-cleanup-{worker_id}",
        daemon=True,
    )
    try:
        cleanup_thread.start()
    except BaseException as exc:
        return _GpuCleanupOutcome(error=exc)

    if quarantined:
        heartbeat_thread = threading.Thread(
            target=heartbeat_target,
            name=f"gpu-drain-heartbeat-{worker_id}",
            daemon=True,
        )
        try:
            heartbeat_thread.start()
        except BaseException as exc:
            return _GpuCleanupOutcome(error=exc)

    deadline = time.monotonic() + _gpu_release_hard_timeout_seconds()
    lease_liveness_seconds = max(
        _gpu_worker_draining_lease_duration_seconds() * 0.8,
        renew_interval * 1.5,
    )
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            heartbeat_stop.set()
            return _GpuCleanupOutcome(
                error=TimeoutError(
                    "GPU cleanup exceeded its release/verification hard timeout"
                )
            )
        if completed.wait(min(0.05, remaining)):
            heartbeat_stop.set()
            return outcome
        if not quarantined:
            continue
        if heartbeat_failed.is_set():
            # A successful exact-token delete can race one final heartbeat.
            # Give cleanup a tiny bounded window to publish completion before
            # treating the missing row as an unsafe renewal failure.
            if completed.wait(min(0.1, max(deadline - time.monotonic(), 0.0))):
                heartbeat_stop.set()
                return outcome
            heartbeat_stop.set()
            return _GpuCleanupOutcome(
                error=(
                    heartbeat_error[0]
                    if heartbeat_error
                    else RuntimeError(
                        "GPU draining quarantine lease could not be renewed"
                    )
                )
            )
        if time.monotonic() - heartbeat_last_success[0] >= lease_liveness_seconds:
            heartbeat_stop.set()
            return _GpuCleanupOutcome(
                error=TimeoutError(
                    "GPU draining quarantine heartbeat stopped making progress"
                )
            )


def _drain_and_verify_gpu_worker(
    worker_id: str,
    reason: str,
    *,
    release_callback: Callable[[str], None] | None = None,
    absolute_max_mb: float | None = None,
) -> bool:
    """Return True when only process teardown can guarantee VRAM recovery."""
    from app.services.gpu_resource_manager import (
        begin_gpu_worker_draining,
        finish_gpu_worker_draining,
        renew_gpu_worker_draining,
    )

    drain_token = f"{os.getpid()}-{uuid.uuid4().hex}"
    quarantined = begin_gpu_worker_draining(worker_id, drain_token)
    if not quarantined:
        print(
            f"[worker] GPU cleanup quarantine failed ({reason}); "
            "stopping current worker for a process-level reset",
            flush=True,
        )
    outcome = _run_gpu_cleanup_with_drain_heartbeat(
        worker_id,
        drain_token,
        release_callback or _release_all_gpu_resources,
        quarantined=quarantined,
        renew_drain=(
            renew_gpu_worker_draining
            if quarantined
            else lambda _worker_id, _drain_token: False
        ),
        finish_drain=finish_gpu_worker_draining,
        absolute_max_mb=absolute_max_mb,
    )
    if outcome.error is not None:
        print(
            f"[worker] GPU cleanup failed ({reason}): {outcome.error}; "
            "stopping current worker for a process-level reset",
            flush=True,
        )
        return True
    sample_text = ", ".join(f"{value:.0f}" for value in outcome.samples) or "unknown"
    if not outcome.clean:
        threshold_text = (
            f"{outcome.safe_max_mb:.0f} MiB"
            if outcome.safe_max_mb is not None
            else "unknown"
        )
        print(
            f"[worker] GPU cleanup verification requires process reset ({reason}); "
            f"samples=[{sample_text}] safe_max={threshold_text}",
            flush=True,
        )
        # Keep the short quarantine row. Docker's per-container restart policy
        # tears down only this CUDA process; the row expires shortly afterwards.
        return True
    print(
        f"[worker] GPU cleanup verified ({reason}); samples=[{sample_text}] "
        f"safe_max={outcome.safe_max_mb:.0f} MiB",
        flush=True,
    )
    return False


def _release_gpu_resources_after_oom(claimed: object, worker_id: str) -> None:
    """Drop every process-local GPU runtime after an OOM attempt has unwound."""
    del claimed
    _release_all_gpu_resources(worker_id)


def _recover_gpu_worker_after_oom(claimed: object, worker_id: str) -> bool:
    """Return True when process teardown is required to guarantee VRAM release."""
    task_id = str(getattr(claimed, "task_id", "") or "")
    return _drain_and_verify_gpu_worker(
        worker_id,
        f"CUDA OOM task={task_id}",
        release_callback=lambda resolved_worker_id: _release_gpu_resources_after_oom(
            claimed,
            resolved_worker_id,
        ),
        absolute_max_mb=_gpu_oom_recovery_max_mb(),
    )


def _run_worker_loop(
    worker_id: str,
    queues: list[str],
    stop_event: threading.Event,
    poll_seconds: float,
    restart_required_event: threading.Event | None = None,
) -> None:
    from app.api.task_manager import TaskManager

    uses_gpu_queue = any(is_gpu_queue(queue) for queue in queues)
    lip_models_warm = False
    tts_warm_family = ""
    resident_family = ""
    gpu_runtime_dirty = False
    worker_restart_required = False
    resolved_restart_event = restart_required_event or threading.Event()

    def request_worker_restart() -> None:
        nonlocal worker_restart_required
        worker_restart_required = True
        resolved_restart_event.set()

    def reset_runtime_state() -> None:
        nonlocal lip_models_warm, tts_warm_family, resident_family, gpu_runtime_dirty
        lip_models_warm = False
        tts_warm_family = ""
        resident_family = ""
        gpu_runtime_dirty = False

    def drain_runtime(reason: str, *, defer_stop: bool = False) -> bool:
        """Return True only when this process is safe to keep serving work."""
        if not gpu_runtime_dirty and not lip_models_warm and not tts_warm_family:
            return True
        if _drain_and_verify_gpu_worker(worker_id, reason):
            request_worker_restart()
            if not defer_stop:
                stop_event.set()
            return False
        reset_runtime_state()
        return True

    def recover_preexecution_claim(info: object, reason: str) -> None:
        recovered = task_manager.recover_claim_before_execution_failure(
            info,
            RuntimeError(reason),
        )
        stop_event.set()
        if not recovered:
            print(
                f"[worker] Failed to resolve pre-execution claim {getattr(info, 'task_id', '')}; "
                "the claim may require lease recovery",
                flush=True,
            )

    try:
        if any(str(queue or "").strip().lower() == _GPU_QUEUE_NAME for queue in queues):
            from app.services.gpu_resource_manager import (
                clear_stale_gpu_worker_slots_on_start,
            )

            if not clear_stale_gpu_worker_slots_on_start(worker_id):
                print(
                    f"[worker] Refusing GPU claims because stale startup slots "
                    f"could not be cleared for {worker_id}",
                    flush=True,
                )
                request_worker_restart()
                stop_event.set()
                return
        task_manager = TaskManager()
        recover_startup_claims = getattr(
            task_manager,
            "recover_worker_claims_on_start",
            None,
        )
        recovered_claims = (
            recover_startup_claims(worker_id, queues)
            if callable(recover_startup_claims)
            else {"requeued": 0, "failed": 0}
        )
        if recovered_claims["requeued"] or recovered_claims["failed"]:
            print(
                f"[worker] recovered previous claims id={worker_id} "
                f"requeued={recovered_claims['requeued']} "
                f"failed={recovered_claims['failed']}",
                flush=True,
            )
        while not stop_event.is_set() and not resolved_restart_event.is_set():
            if tts_warm_family and _other_running_gpu_claim_exists(worker_id):
                if not drain_runtime("yield warm TTS to another claimed GPU task"):
                    return
            # A builder holding the exclusive lock can check SQLite and start
            # the subprocess without an intervening claim by another worker.
            with (gpu_queue_lock(exclusive=False) if uses_gpu_queue else nullcontext(True)) as can_claim:
                info = (
                    task_manager.claim_next(
                        queues,
                        worker_id,
                        lease_seconds=TaskManager._task_lease_seconds(),
                    )
                    if can_claim else None
                )
            if info is None:
                # Warm reuse is limited to work that is already immediately
                # available. Once the queue is empty, reclaim every runtime and
                # prove that this process returned to its clean VRAM baseline.
                if not drain_runtime("GPU queue became idle"):
                    return
                stop_event.wait(poll_seconds)
                continue

            if tts_warm_family and _other_running_gpu_claim_exists(worker_id):
                # Close the small race where another worker claims between this
                # loop's pre-claim check and our own claim_next call.
                if not drain_runtime(
                    "yield warm TTS after another worker claim",
                    defer_stop=True,
                ):
                    recover_preexecution_claim(
                        info,
                        "GPU worker retained VRAM while yielding its warm TTS runtime",
                    )
                    return
            is_lip_sync = _is_lip_sync_task(info)
            tts_task_family = _tts_model_family(info)
            next_runtime_family = _gpu_runtime_family(info)
            if (
                gpu_runtime_dirty
                and resident_family
                and next_runtime_family != resident_family
            ):
                # Keep only immediately consecutive work for the exact same
                # runtime family. TTS V2/V3 intentionally count as different.
                if not drain_runtime(
                    f"switch GPU runtime {resident_family} -> {next_runtime_family or 'non-gpu'}",
                    defer_stop=True,
                ):
                    recover_preexecution_claim(
                        info,
                        "GPU worker retained VRAM while switching model families",
                    )
                    return

            if next_runtime_family:
                gpu_runtime_dirty = True
            try:
                task_manager.execute_claimed(info)
            except BaseException:
                # This path is reserved for process-level failures because
                # ordinary handler errors are persisted by execute_claimed.
                # Release best-effort, then let lease recovery handle an attempt
                # whose handler may already have started.
                if next_runtime_family:
                    drain_runtime(
                        f"unhandled worker failure task={getattr(info, 'task_id', '')}"
                    )
                raise

            final_info = None
            if next_runtime_family:
                final_info = task_manager.get(info.task_id)

            failed_gpu_oom = _is_failed_gpu_oom(info, final_info)
            if failed_gpu_oom:
                # execute_claimed persists the failure and consumes the handler
                # exception. Releasing here ensures traceback locals from the
                # failed inference frame have already unwound.
                if _recover_gpu_worker_after_oom(info, worker_id):
                    request_worker_restart()
                    stop_event.set()
                    return
                reset_runtime_state()

            same_completed_attempt = bool(
                final_info is not None
                and _status_value(final_info) == "completed"
                and _same_task_attempt(info, final_info)
            )

            if next_runtime_family and not same_completed_attempt:
                if not failed_gpu_oom:
                    if not drain_runtime(
                        f"GPU task ended without completion task={getattr(info, 'task_id', '')}"
                    ):
                        return
                continue

            if not next_runtime_family:
                continue

            from app.services.gpu_resource_manager import is_eager_vram_release_enabled

            if is_eager_vram_release_enabled():
                if not drain_runtime("low-VRAM eager post-task release"):
                    return
                continue

            if tts_task_family:
                if _renew_tts_residency(worker_id, tts_task_family):
                    tts_warm_family = tts_task_family
                else:
                    if not drain_runtime("TTS warm residency could not be renewed"):
                        return
                    continue

            if is_lip_sync:
                if _renew_lip_sync_residency(worker_id):
                    lip_models_warm = True
                else:
                    if not drain_runtime("lip-sync warm residency could not be renewed"):
                        return
                    continue

            resident_family = next_runtime_family
            gpu_runtime_dirty = True
    finally:
        # Signal-driven shutdown can happen immediately after a successful task,
        # before the next empty claim gives the loop its normal idle cleanup.
        if gpu_runtime_dirty and not worker_restart_required:
            if _drain_and_verify_gpu_worker(worker_id, "GPU worker shutdown"):
                request_worker_restart()
                stop_event.set()


def _gpu_worker_restart_grace_seconds() -> float:
    return min(
        max(
            _finite_nonnegative_float_env(
                _GPU_WORKER_RESTART_GRACE_SECONDS_ENV,
                _DEFAULT_GPU_WORKER_RESTART_GRACE_SECONDS,
            ),
            0.1,
        ),
        10.0,
    )


def _hard_exit_current_worker(exit_code: int) -> None:
    """Terminate only this worker process/container after fail-closed cleanup."""
    os._exit(int(exit_code))


def _force_restart_current_worker(
    executor: ThreadPoolExecutor,
    futures: list[object],
    stop_event: threading.Event,
) -> None:
    """Give worker loops a short grace, then bypass stuck child/atexit teardown."""
    stop_event.set()
    deadline = time.monotonic() + _gpu_worker_restart_grace_seconds()
    while time.monotonic() < deadline:
        if all(bool(future.done()) for future in futures):
            break
        time.sleep(min(0.05, max(deadline - time.monotonic(), 0.0)))
    executor.shutdown(wait=False, cancel_futures=True)
    print(
        "[worker] GPU process reset required; hard-exiting only this worker container",
        flush=True,
    )
    _hard_exit_current_worker(_GPU_WORKER_RESTART_EXIT_CODE)


def main() -> None:
    global _gpu_startup_baseline_mb

    parser = argparse.ArgumentParser(description="Run KB-AI async task worker")
    parser.add_argument("--queues", default=os.getenv("APP_WORKER_QUEUES", "default"))
    parser.add_argument("--concurrency", type=int, default=int(os.getenv("APP_WORKER_CONCURRENCY", "1")))
    parser.add_argument("--poll-seconds", type=float, default=float(os.getenv("APP_WORKER_POLL_SECONDS", "0.5")))
    parser.add_argument("--worker-id", default=os.getenv("APP_WORKER_ID", ""))
    args = parser.parse_args()

    os.environ.setdefault("APP_TASK_EXECUTION_MODE", "worker")
    os.environ.setdefault("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    from app.core.runtime_checks import ensure_windows_cuda_dll_directories
    from libs.kb_utils.ffmpeg_resolver import ensure_ffmpeg_on_path

    ensure_windows_cuda_dll_directories()
    ensure_ffmpeg_on_path()

    from app.core.local_db import init_local_db
    from app.api.task_handlers import import_task_handlers
    from app.api.task_registry import list_registered_tasks

    init_local_db()
    import_task_handlers()

    queues = _parse_queues(args.queues)
    if "gpu" in queues:
        from app.core.runtime_checks import verify_gpu_runtime

        try:
            verify_gpu_runtime(require_onnx_cuda=True)
        except Exception as exc:
            print(f"[worker] GPU runtime preflight failed (permanent config error): {exc}", flush=True)
            sys.exit(78)
        _gpu_startup_baseline_mb = _capture_gpu_startup_baseline()

    concurrency = max(int(args.concurrency or 1), 1)
    base_worker_id = str(args.worker_id or "").strip() or f"{os.getenv('HOSTNAME', 'worker')}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    os.environ["APP_WORKER_ID"] = base_worker_id

    registered = ", ".join(f"{item.name}:{item.queue_name}" for item in list_registered_tasks())
    print(
        f"[worker] started id={base_worker_id} queues={','.join(queues)} "
        f"concurrency={concurrency} handlers=[{registered}]",
        flush=True,
    )

    stop_event = threading.Event()
    restart_required_event = threading.Event()

    def stop(_signum, _frame) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    executor = ThreadPoolExecutor(max_workers=concurrency)
    hard_restart_dispatched = False
    loop_failed = False
    try:
        futures = [
            executor.submit(
                _run_worker_loop,
                f"{base_worker_id}:{index + 1}",
                queues,
                stop_event,
                max(float(args.poll_seconds or 0.5), 0.1),
                restart_required_event,
            )
            for index in range(concurrency)
        ]
        while not stop_event.is_set() and not restart_required_event.is_set():
            if any(future.done() and future.exception() for future in futures):
                for future in futures:
                    if future.done() and future.exception():
                        print(f"[worker] loop failed: {future.exception()}", flush=True)
                loop_failed = True
                stop_event.set()
                break
            time.sleep(0.5)
        if restart_required_event.is_set():
            hard_restart_dispatched = True
            _force_restart_current_worker(executor, futures, stop_event)
            return
    finally:
        if not hard_restart_dispatched:
            executor.shutdown(wait=True)
    if loop_failed:
        sys.exit(_GPU_WORKER_RESTART_EXIT_CODE)


if __name__ == "__main__":
    main()
