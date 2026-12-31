"""Utilities for managing GPU-heavy model resources in local runtime.

Voice and TYSync engines may be reused by an immediately consecutive same-family
task. The worker releases them when its queue becomes empty, switches families,
or a task fails. SQLite reservations coordinate GPU processes.
"""

import gc
import math
import os
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Literal

from app.core.local_db import get_connection, init_local_db

GpuTaskKind = Literal["tts", "asr", "lip_sync", "background", "other"]

LIP_SYNC_TASK_HANDLERS = frozenset(
    {
        "metahuman_generate",
        "metahuman_upload_generate",
    }
)
_LIP_SYNC_RESIDENCY_KIND = "lip_sync_resident"
_TTS_RESIDENCY_KIND = "tts_resident"
_GPU_WORKER_DRAINING_KIND = "gpu_worker_draining"

_gpu_lock = threading.RLock()
_gpu_context = threading.local()
_lip_sync_cudnn_configured = False
_gpu_memory_probe_warned = False
_BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


class GpuTaskClaimInvalidated(RuntimeError):
    """Raised when a queued task loses ownership while waiting for GPU."""


class GpuModelReleaseError(RuntimeError):
    """Raised when a model runtime cannot prove that VRAM was released."""


class DirectGpuExecutionDisabled(RuntimeError):
    """Raised when the queue-only API process is asked to run GPU work."""


class GpuTaskSlotTimeout(RuntimeError):
    """Raised when a claimed task cannot safely enter the GPU before its deadline."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "",
        reason: str = "",
        resource_state: dict[str, int | float | None] | None = None,
    ) -> None:
        super().__init__(message)
        normalized_reason = str(reason or "").strip().lower()
        normalized_code = str(error_code or "").strip().upper()
        if not normalized_code:
            diagnostic = f"{normalized_reason} {message}".lower()
            normalized_code = (
                "GPU_MEMORY_ADMISSION_TIMEOUT"
                if any(
                    marker in diagnostic
                    for marker in (
                        "insufficient free gpu memory",
                        "memory admission",
                        "free_mb=",
                    )
                )
                else "GPU_SLOT_WAIT_TIMEOUT"
            )
        self.error_code = normalized_code
        self.reason = normalized_reason or (
            "insufficient_free_gpu_memory"
            if normalized_code == "GPU_MEMORY_ADMISSION_TIMEOUT"
            else "no_compatible_gpu_slot"
        )
        self.resource_state = dict(resource_state or {})


def _clear_torch_cuda_cache() -> None:
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def _collect_and_clear_cache() -> None:
    gc.collect()
    _clear_torch_cuda_cache()


def configure_lip_sync_cudnn() -> None:
    """Apply the service-side cuDNN policy for lip-sync inference.

    cuDNN can pick very large convolution workspaces on high-memory cards. The
    default favors lower VRAM so a single GPU can host multiple lip workers.
    """
    global _lip_sync_cudnn_configured
    enabled_text = os.getenv("LIP_SYNC_CUDNN_ENABLED", "false").strip().lower()
    enabled = enabled_text in {"1", "true", "yes", "on"}
    try:
        import torch

        torch.backends.cudnn.enabled = enabled
        if not enabled:
            torch.backends.cudnn.benchmark = False
        if not _lip_sync_cudnn_configured:
            print(f"[GPU] Lip-sync cuDNN enabled={enabled}", flush=True)
        _lip_sync_cudnn_configured = True
    except Exception as exc:
        print(f"[GPU] Failed to configure lip-sync cuDNN: {exc}", flush=True)


def release_tts_models(worker_id: str = "", engine: str = "") -> None:
    """Release cached TTS models and clear this worker's warm ownership."""
    release_specs = (
        (
            "libs.voicevloning.indextts2.inference_v2",
            "release_tts_v2_instance",
            "_tts_v2_instance",
            "IndexTTS2",
            "indextts2",
        ),
        (
            "libs.voicevloning.omnivoice.inference",
            "release_omnivoice_instance",
            "_omnivoice_instance",
            "OmniVoice",
            "cosyvoice3",
        ),
    )
    release_error: BaseException | None = None
    loaded_engines: list[str] = []
    with _gpu_lock:
        for module_name, release_name, instance_name, label, family in release_specs:
            module = sys.modules.get(module_name)
            release = getattr(module, release_name, None) if module is not None else None
            if callable(release):
                try:
                    release()
                except Exception as exc:
                    release_error = release_error or exc
                    print(f"[GPU] Failed to release {label}: {exc}", flush=True)
            if module is not None and getattr(module, instance_name, None) is not None:
                loaded_engines.append(family)

        gc.collect()
        _clear_torch_cuda_cache()
        if release_error is not None or loaded_engines:
            # Never remove the cross-process guard while this process may still
            # own CUDA allocations. Process teardown is the final guarantee.
            protected_engine = str(engine or "").strip() or (
                loaded_engines[0] if len(loaded_engines) == 1 else "unknown"
            )
            _touch_tts_residency(
                worker_id,
                protected_engine,
                create_if_missing=True,
            )
            detail = str(release_error) if release_error is not None else (
                f"runtime still loaded: {', '.join(loaded_engines)}"
            )
            raise GpuModelReleaseError(f"Failed to release TTS runtime: {detail}") from release_error

        _release_tts_residency(worker_id, engine)


def release_lip_sync_models(worker_id: str = "") -> None:
    """Release cached lip-sync/digital-human models and CUDA cache."""
    with _gpu_lock:
        module = sys.modules.get("libs.tysync.dh_infer_threaded") or sys.modules.get("tysync.dh_infer_threaded")
        release_error: BaseException | None = None
        if module is not None:
            try:
                release_fn = getattr(module, "release_models", None)
                if callable(release_fn):
                    release_fn()
            except Exception as exc:
                release_error = exc

        runtime_still_loaded = bool(
            getattr(module, "models_loaded", False)
        ) if module is not None else False
        if release_error is not None or runtime_still_loaded:
            # Do not advertise this GPU as safe for another model family while
            # TYSync may still own allocations. The worker must exit so CUDA's
            # process teardown becomes the final release guarantee.
            _touch_lip_sync_residency(worker_id)
            _collect_and_clear_cache()
            detail = str(release_error) if release_error is not None else "runtime still reports models_loaded=True"
            raise GpuModelReleaseError(
                f"Failed to release lip-sync runtime: {detail}"
            ) from release_error

        # Keep service-level flags aligned with the real TYSync globals.  Both
        # services reset these after ordinary tasks today, but this also covers
        # worker-idle cleanup and failure paths that release models directly.
        service_specs = (
            ("app.services.video_generation_service", "_video_generation_service", "_models_loaded"),
            ("app.services.lip_sync_service", "_lip_sync_service", "_models_initialized"),
        )
        for module_name, singleton_name, flag_name in service_specs:
            service_module = sys.modules.get(module_name)
            service = getattr(service_module, singleton_name, None) if service_module is not None else None
            if service is not None:
                setattr(service, flag_name, False)

        gc.collect()
        _clear_torch_cuda_cache()
        _release_lip_sync_residency(worker_id)


def release_background_models() -> None:
    """Release background-removal caches when the implementation exposes them."""
    module = sys.modules.get("libs.kb_utils.ben2_background_remover")
    if module is None:
        return
    try:
        release_fn = getattr(module, "release_models", None)
        if callable(release_fn):
            release_fn()
    except Exception as exc:
        print(f"[GPU] Failed to release background models: {exc}")
    gc.collect()
    _clear_torch_cuda_cache()


def release_content_safety_gpu_models() -> None:
    """Release an already-created content-safety GPU runtime in this process."""
    module = sys.modules.get("app.services.content_safety_service")
    if module is None:
        return
    service = getattr(module, "_content_safety_service", None)
    request_release = getattr(service, "request_gpu_release", None)
    if not callable(request_release):
        return
    try:
        request_release(delay_seconds=0.0)
    except Exception as exc:
        print(f"[GPU] Failed to release content-safety GPU runtime: {exc}")


def release_asr_models() -> None:
    """Release cached ASR runtimes without evicting warm voice engines."""
    service_specs = (
        ("app.api.deps", "_extract_service"),
        ("app.api.deps", "_subtitle_service"),
    )
    for module_name, singleton_name in service_specs:
        module = sys.modules.get(module_name)
        service = getattr(module, singleton_name, None) if module is not None else None
        release = getattr(service, "release_transcriber", None)
        if not callable(release):
            continue
        try:
            release()
        except Exception as exc:
            print(f"[GPU] Failed to release ASR runtime {module_name}.{singleton_name}: {exc}")
    _collect_and_clear_cache()


def release_all_gpu_resources(worker_id: str = "") -> None:
    """Best-effort release every known GPU cache before reporting a failure."""
    failures: list[tuple[str, BaseException]] = []
    releases = (
        ("tts", lambda: release_tts_models(worker_id)),
        ("asr", release_asr_models),
        ("lip_sync", lambda: release_lip_sync_models(worker_id)),
        ("background", release_background_models),
        ("content_safety", release_content_safety_gpu_models),
    )
    for label, release in releases:
        try:
            release()
        except BaseException as exc:
            failures.append((label, exc))
            print(f"[GPU] Failed to release {label} runtime: {exc}", flush=True)
    gc.collect()
    _clear_torch_cuda_cache()
    if failures:
        detail = "; ".join(f"{label}: {exc}" for label, exc in failures)
        raise GpuModelReleaseError(
            f"One or more GPU runtimes could not be released: {detail}"
        ) from failures[0][1]


def _is_cuda_out_of_memory(exc: BaseException) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "cuda out of memory" in text or "outofmemoryerror" in text


def _release_failed_gpu_task_resources(task_kind: GpuTaskKind) -> None:
    """Drop partial model state after CUDA OOM so the next task can recover."""
    if task_kind == "tts":
        release_tts_models()
    elif task_kind == "asr":
        release_asr_models()
    elif task_kind == "lip_sync":
        release_lip_sync_models()
    elif task_kind == "background":
        release_background_models()
    else:
        # Voice-cloning residency is intentionally unchanged.  Unknown GPU
        # tasks may discard transient lip/background state after OOM, but must
        # not evict the currently warm V2/V3 TTS engine.
        release_lip_sync_models()
        release_background_models()
        release_content_safety_gpu_models()
        _collect_and_clear_cache()


@contextmanager
def gpu_task(task_kind: GpuTaskKind):
    """Serialize GPU-heavy tasks on local or multi-process worker runtime."""
    label = str(task_kind or "other")
    outer_depth = int(getattr(_gpu_context, "depth", 0) or 0)
    if outer_depth > 0:
        _gpu_context.depth = outer_depth + 1
        try:
            yield
        finally:
            _gpu_context.depth = max(int(getattr(_gpu_context, "depth", 1) or 1) - 1, 0)
        return

    if direct_gpu_requests_must_use_queue() and not _current_task_id():
        raise DirectGpuExecutionDisabled(
            "服务端 GPU 操作必须通过异步任务提交，API 进程不会直接执行 GPU 推理"
        )

    wait_started = monotonic()
    print(f"[GPU] Waiting for {label} task slot", flush=True)
    slot_id: int | None = None
    previous_slot_id = getattr(_gpu_context, "slot_id", None)
    heartbeat_stop: threading.Event | None = None
    heartbeat_thread: threading.Thread | None = None
    task_completed = False
    tts_resources_released = False
    _gpu_lock.acquire()
    try:
        if _persistent_gpu_slots_enabled():
            slot_id = _acquire_persistent_gpu_slot(label)
            heartbeat_stop = threading.Event()
            heartbeat_thread = threading.Thread(
                target=_heartbeat_persistent_gpu_slot,
                args=(slot_id, heartbeat_stop),
                name=f"gpu-slot-heartbeat-{slot_id}",
                daemon=True,
            )
            heartbeat_thread.start()
        waited_seconds = monotonic() - wait_started
        if waited_seconds >= 1:
            print(f"[GPU] Acquired {label} task slot after {waited_seconds:.1f}s", flush=True)
        else:
            print(f"[GPU] Acquired {label} task slot", flush=True)
        _gpu_context.depth = outer_depth + 1
        _gpu_context.slot_id = slot_id
        if is_low_vram_mode():
            # Prevent cross-family warm models from overlapping on 6G-12G cards
            if label != "tts" and _tts_models_loaded():
                release_tts_models()
            if label != "lip_sync" and _lip_sync_models_loaded():
                release_lip_sync_models()
            if label != "asr":
                release_asr_models()
        _collect_and_clear_cache()
        try:
            yield
            task_completed = True
            if label == "tts":
                if is_eager_vram_release_enabled() or not _publish_tts_residency(slot_id):
                    # On low-VRAM GPUs (or when cross-process residency marker cannot
                    # be published), immediately free TTS VRAM right after synthesis.
                    tts_resources_released = True
                    release_tts_models()
            elif label == "lip_sync" and is_eager_vram_release_enabled():
                release_lip_sync_models()
            elif label == "asr" and is_low_vram_mode():
                release_asr_models()
        except BaseException as exc:
            if _is_cuda_out_of_memory(exc):
                print(f"[GPU] CUDA OOM in {label}; releasing partial model state", flush=True)
                _release_failed_gpu_task_resources(label)
                tts_resources_released = label == "tts"
            elif label == "tts":
                # Successful TTS stays warm for an immediately consecutive task,
                # but a failed model state must never be reused.
                release_tts_models()
                tts_resources_released = True
            raise
    finally:
        try:
            if label == "tts" and not task_completed and not tts_resources_released:
                # Also covers slot-admission timeout and heartbeat startup errors
                # that occur before control reaches the handler body.
                release_tts_models()
            _collect_and_clear_cache()
        finally:
            next_depth = max(int(getattr(_gpu_context, "depth", 1) or 1) - 1, 0)
            _gpu_context.depth = next_depth
            _gpu_context.slot_id = previous_slot_id
            if slot_id is not None:
                if heartbeat_stop is not None:
                    heartbeat_stop.set()
                if heartbeat_thread is not None:
                    heartbeat_thread.join(timeout=2)
                _release_persistent_gpu_slot(slot_id)
            _gpu_lock.release()
            print(f"[GPU] Released {label} task slot", flush=True)


def prepare_gpu_task(task_kind: GpuTaskKind) -> None:
    """Prepare for a local GPU task without unloading warm model singletons."""
    _collect_and_clear_cache()


def finish_gpu_task(task_kind: GpuTaskKind) -> None:
    """Finish a local GPU task while keeping loaded models available for reuse."""
    _collect_and_clear_cache()


def _env_nonnegative_int(name: str, default: int) -> int:
    raw = str(os.getenv(name, str(default)) or default).strip()
    try:
        return max(int(raw), 0)
    except ValueError:
        return default


def _lip_sync_models_loaded() -> bool:
    module = sys.modules.get("libs.tysync.dh_infer_threaded") or sys.modules.get("tysync.dh_infer_threaded")
    return bool(getattr(module, "models_loaded", False)) if module is not None else False


def _tts_models_loaded() -> bool:
    """Return whether this worker already owns a warm TTS model."""
    v2_module = sys.modules.get("libs.voicevloning.indextts2.inference_v2")
    v3_module = sys.modules.get("libs.voicevloning.omnivoice.inference")
    return bool(
        (v2_module is not None and getattr(v2_module, "_tts_v2_instance", None) is not None)
        or (v3_module is not None and getattr(v3_module, "_omnivoice_instance", None) is not None)
    )


def _env_has_explicit_int(name: str) -> bool:
    raw = str(os.getenv(name, "") or "").strip()
    if not raw:
        return False
    try:
        int(raw)
        return True
    except ValueError:
        return False


def _query_gpu_total_memory_mb() -> int | None:
    try:
        import torch

        if not torch.cuda.is_available():
            return None
        _free_bytes, total_bytes = torch.cuda.mem_get_info(torch.cuda.current_device())
        return max(int(total_bytes // (1024 * 1024)), 0)
    except Exception:
        return None


def is_low_vram_mode() -> bool:
    """Return True when low-VRAM single-card serialization/eviction is active.

    Controlled via ``KB_LOW_VRAM_MODE``:
    - unset / empty / ``false``: disabled (preserves 24GB server multi-slot defaults)
    - ``true`` / ``1``: force enabled
    - ``auto``: automatically enabled when total GPU VRAM <= 16 GiB (e.g. GTX 1060 6G/8G, RTX 3060 12G, RTX 4060 Ti 16G)
    """
    mode = str(os.getenv("KB_LOW_VRAM_MODE", "") or "").strip().lower()
    if mode in {"1", "true", "yes", "on"}:
        return True
    if mode in {"", "0", "false", "no", "off"}:
        return False
    if mode == "auto":
        total_mb = _query_gpu_total_memory_mb()
        return total_mb is not None and total_mb <= 16384
    return False


def is_eager_vram_release_enabled() -> bool:
    """Return True when models must be unloaded immediately on task completion."""
    raw = str(os.getenv("KB_LOW_VRAM_EAGER_RELEASE", "") or "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    if not is_low_vram_mode():
        return False
    total_mb = _query_gpu_total_memory_mb()
    if total_mb is None:
        return str(os.getenv("KB_LOW_VRAM_MODE", "") or "").strip().lower() in {"1", "true", "yes", "on"}
    return total_mb <= 16384


def _lip_sync_reservation_mb() -> int:
    """Return additional VRAM to reserve before a cold TYSync load."""
    if _lip_sync_models_loaded():
        return 0
    if not _env_has_explicit_int("APP_LIP_SYNC_RESERVE_MB") and is_low_vram_mode():
        total_mb = _query_gpu_total_memory_mb()
        if total_mb is not None and total_mb <= 9216:
            return 1536
        return 2048
    return _env_nonnegative_int("APP_LIP_SYNC_RESERVE_MB", 4096)


def _tts_reservation_mb() -> int:
    """Return a conservative cold-start budget for a voice model."""
    if _tts_models_loaded():
        return 0
    if not _env_has_explicit_int("APP_GPU_TTS_RESERVE_MB") and is_low_vram_mode():
        total_mb = _query_gpu_total_memory_mb()
        if total_mb is not None and total_mb <= 9216:
            return 1536
        return 3072
    return _env_nonnegative_int("APP_GPU_TTS_RESERVE_MB", 12288)


def _gpu_min_free_mb() -> int:
    if not _env_has_explicit_int("APP_GPU_MIN_FREE_MB") and is_low_vram_mode():
        total_mb = _query_gpu_total_memory_mb()
        if total_mb is not None and total_mb <= 9216:
            return 512
        return 768
    return _env_nonnegative_int("APP_GPU_MIN_FREE_MB", 3072)


def _tts_min_free_mb() -> int:
    if not _env_has_explicit_int("APP_GPU_TTS_MIN_FREE_MB") and is_low_vram_mode():
        total_mb = _query_gpu_total_memory_mb()
        if total_mb is not None and total_mb <= 9216:
            return 512
        return 768
    return _env_nonnegative_int("APP_GPU_TTS_MIN_FREE_MB", 4096)


def _query_gpu_free_memory_mb() -> int | None:
    """Read free memory for this process's visible CUDA device."""
    global _gpu_memory_probe_warned
    try:
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is unavailable in this worker")
        free_bytes, _total_bytes = torch.cuda.mem_get_info(torch.cuda.current_device())
        return max(int(free_bytes // (1024 * 1024)), 0)
    except Exception as exc:
        if not _gpu_memory_probe_warned:
            print(
                "[GPU] Free-memory probe unavailable; GPU memory admission stays pending: "
                f"{exc}",
                flush=True,
            )
            _gpu_memory_probe_warned = True
        return None


def _lip_sync_memory_admission(conn, gpu_index: str, reservation_mb: int) -> tuple[bool, dict[str, int | None]]:
    """Atomically account for cold lip loads that are not visible in VRAM yet."""
    free_mb = _query_gpu_free_memory_mb()
    pending_reservation_mb = int(
        conn.execute(
            """
            SELECT COALESCE(SUM(memory_reservation_mb), 0)
            FROM gpu_task_slots
            WHERE gpu_index = ?
              AND task_kind = 'lip_sync'
              AND memory_reservation_realized = 0
            """,
            (gpu_index,),
        ).fetchone()[0]
        or 0
    )
    floor_mb = _gpu_min_free_mb()
    effective_free_mb = None if free_mb is None else max(free_mb - pending_reservation_mb, 0)
    allowed = free_mb is not None and effective_free_mb >= reservation_mb + floor_mb
    return allowed, {
        "free_mb": free_mb,
        "pending_reservation_mb": pending_reservation_mb,
        "reservation_mb": reservation_mb,
        "floor_mb": floor_mb,
        "effective_free_mb": effective_free_mb,
    }


def _tts_memory_admission(conn, gpu_index: str, reservation_mb: int) -> tuple[bool, dict[str, int | None]]:
    """Keep a cold TTS load plus a safety floor inside the card's free VRAM."""
    free_mb = _query_gpu_free_memory_mb()
    pending_reservation_mb = int(
        conn.execute(
            """
            SELECT COALESCE(SUM(memory_reservation_mb), 0)
            FROM gpu_task_slots
            WHERE gpu_index = ?
              AND task_kind = 'tts'
              AND memory_reservation_realized = 0
            """,
            (gpu_index,),
        ).fetchone()[0]
        or 0
    )
    floor_mb = _tts_min_free_mb()
    effective_free_mb = None if free_mb is None else max(free_mb - pending_reservation_mb, 0)
    allowed = free_mb is not None and effective_free_mb >= reservation_mb + floor_mb
    return allowed, {
        "free_mb": free_mb,
        "pending_reservation_mb": pending_reservation_mb,
        "reservation_mb": reservation_mb,
        "floor_mb": floor_mb,
        "effective_free_mb": effective_free_mb,
    }


def is_lip_sync_task_handler(handler_name: str) -> bool:
    """Return whether a queued handler owns the TYSync runtime."""
    return str(handler_name or "").strip() in LIP_SYNC_TASK_HANDLERS


def tts_engine_for_task_handler(handler_name: str) -> str:
    """Map a queued TTS handler to the process-local model family it owns."""
    normalized = str(handler_name or "").strip().lower()
    if not normalized.startswith("tts"):
        return ""
    if "v2" in normalized:
        return "indextts2"
    if "v3" in normalized:
        return "cosyvoice3"
    return normalized


def build_gpu_claim_token(task_attempt: int, claim_started_at: str) -> str:
    """Build a claim generation that survives admin attempt-count resets."""
    return f"{max(int(task_attempt or 0), 0)}:{str(claim_started_at or '').strip()}"


def _delete_expired_gpu_slots(conn, now: str) -> None:
    # Rows written before timezone-aware leases used server-local Beijing time
    # without an offset.  Interpret only those legacy values as +08:00 while
    # preserving Z/+HH:MM/-HH:MM timestamps written by current code.
    conn.execute(
        """
        DELETE FROM gpu_task_slots
        WHERE julianday(
            CASE
                WHEN UPPER(SUBSTR(lease_expires_at, -1, 1)) = 'Z'
                  OR SUBSTR(lease_expires_at, -6, 1) IN ('+', '-')
                THEN lease_expires_at
                ELSE lease_expires_at || '+08:00'
            END
        ) < julianday(?)
        """,
        (now,),
    )


def clear_stale_gpu_worker_slots_on_start(worker_id: str) -> bool:
    """Clear only this exact loop ID's slots left by its previous process.

    Production GPU containers have fixed, unique worker IDs and Docker starts
    the replacement only after the old process has exited. Consequently every
    slot owned by the same exact loop ID belongs to the dead process, while
    rows for sibling GPU workers must remain untouched.
    """
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = str(worker_id or "").strip()
    if not resolved_worker_id:
        return False
    init_local_db()
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE gpu_index = ? AND worker_id = ?
                """,
                (_gpu_index(), resolved_worker_id),
            )
        removed = int(cursor.rowcount or 0)
        if removed:
            print(
                f"[GPU] Cleared {removed} stale startup slots for {resolved_worker_id}",
                flush=True,
            )
        return True
    except Exception as exc:
        print(
            f"[GPU] Failed to clear stale startup slots for {resolved_worker_id}: {exc}",
            flush=True,
        )
        return False


def _gpu_worker_draining_lease_seconds() -> int:
    """Keep admissions closed briefly while a process tears down its CUDA context."""
    return max(
        min(
            _env_nonnegative_int("APP_GPU_WORKER_DRAINING_LEASE_SECONDS", 15),
            60,
        ),
        5,
    )


def begin_gpu_worker_draining(worker_id: str, drain_token: str) -> bool:
    """Quarantine one GPU while this exact worker releases process-local runtimes.

    Existing active slots are preserved.  New admissions are held until the
    caller proves its CUDA allocations are back at baseline, or until this
    short lease expires after process teardown.
    """
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = str(worker_id or "").strip()
    resolved_token = str(drain_token or "").strip()
    if not resolved_worker_id or not resolved_token:
        return False
    init_local_db()
    now_dt = _slot_now()
    now = now_dt.isoformat()
    lease_expires_at = (
        now_dt + timedelta(seconds=_gpu_worker_draining_lease_seconds())
    ).isoformat()
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _delete_expired_gpu_slots(conn, now)
            conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE gpu_index = ? AND task_kind = ?
                  AND worker_id = ?
                """,
                (
                    _gpu_index(),
                    _GPU_WORKER_DRAINING_KIND,
                    resolved_worker_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO gpu_task_slots (
                    worker_id, task_id, task_attempt, claim_token,
                    task_kind, model_family, gpu_index,
                    memory_reservation_mb, memory_reservation_realized,
                    acquired_at, lease_expires_at
                ) VALUES (?, ?, 0, ?, ?, '', ?, 0, 1, ?, ?)
                """,
                (
                    resolved_worker_id,
                    f"worker-drain:{resolved_token}",
                    resolved_token,
                    _GPU_WORKER_DRAINING_KIND,
                    _gpu_index(),
                    now,
                    lease_expires_at,
                ),
            )
        return True
    except Exception as exc:
        print(
            f"[GPU] Failed to quarantine draining worker {resolved_worker_id}: {exc}",
            flush=True,
        )
        return False


def renew_gpu_worker_draining(worker_id: str, drain_token: str) -> bool:
    """Extend only the exact live drain generation while release is running."""
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = str(worker_id or "").strip()
    resolved_token = str(drain_token or "").strip()
    if not resolved_worker_id or not resolved_token:
        return False
    lease_expires_at = (
        _slot_now() + timedelta(seconds=_gpu_worker_draining_lease_seconds())
    ).isoformat()
    try:
        with get_connection() as conn:
            cursor = conn.execute(
                """
                UPDATE gpu_task_slots
                SET lease_expires_at = ?
                WHERE gpu_index = ? AND task_kind = ?
                  AND worker_id = ? AND claim_token = ?
                """,
                (
                    lease_expires_at,
                    _gpu_index(),
                    _GPU_WORKER_DRAINING_KIND,
                    resolved_worker_id,
                    resolved_token,
                ),
            )
        return int(cursor.rowcount or 0) == 1
    except Exception as exc:
        print(
            f"[GPU] Failed to renew draining worker {resolved_worker_id}: {exc}",
            flush=True,
        )
        return False


def finish_gpu_worker_draining(worker_id: str, drain_token: str) -> bool:
    """Clear only the matching worker-generation quarantine after verification."""
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = str(worker_id or "").strip()
    resolved_token = str(drain_token or "").strip()
    if not resolved_worker_id or not resolved_token:
        return False
    try:
        with get_connection() as conn:
            cursor = conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE gpu_index = ? AND task_kind = ?
                  AND worker_id = ? AND claim_token = ?
                """,
                (
                    _gpu_index(),
                    _GPU_WORKER_DRAINING_KIND,
                    resolved_worker_id,
                    resolved_token,
                ),
            )
        return int(cursor.rowcount or 0) == 1
    except Exception as exc:
        print(
            f"[GPU] Failed to clear draining worker {resolved_worker_id}: {exc}",
            flush=True,
        )
        return False


def _lip_sync_residency_lease_seconds() -> int:
    # A warm marker only bridges the worker's immediate next claim. Keeping it
    # short prevents a crashed process from blocking the whole GPU for the
    # normal 15-minute task lease after CUDA has already freed its context.
    return max(
        min(
            _env_nonnegative_int("APP_LIP_SYNC_RESIDENCY_LEASE_SECONDS", 90),
            _gpu_slot_lease_seconds(),
        ),
        5,
    )


def _touch_lip_sync_residency(worker_id: str = "") -> bool:
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = str(
        worker_id
        or getattr(_gpu_context, "worker_id", "")
        or _worker_id()
    ).strip()
    if not resolved_worker_id:
        return False
    lease_expires_at = (
        _slot_now() + timedelta(seconds=_lip_sync_residency_lease_seconds())
    ).isoformat()
    try:
        with get_connection() as conn:
            cursor = conn.execute(
                """
                UPDATE gpu_task_slots
                SET lease_expires_at = ?
                WHERE task_kind = ?
                  AND (worker_id = ? OR worker_id LIKE ?)
                """,
                (
                    lease_expires_at,
                    _LIP_SYNC_RESIDENCY_KIND,
                    resolved_worker_id,
                    f"{resolved_worker_id}:%",
                ),
            )
            return int(cursor.rowcount or 0) > 0
    except Exception as exc:
        print(
            f"[GPU] Failed to renew lip-sync residency for {resolved_worker_id}: {exc}",
            flush=True,
        )
        return False


def renew_lip_sync_residency(worker_id: str) -> bool:
    """Renew the warm marker at the exact task-completion boundary."""
    return _touch_lip_sync_residency(worker_id)


def _release_lip_sync_residency(worker_id: str = "") -> None:
    if not _persistent_gpu_slots_enabled():
        return
    resolved_worker_id = str(
        worker_id
        or getattr(_gpu_context, "worker_id", "")
        or _worker_id()
    ).strip()
    if not resolved_worker_id:
        return
    try:
        with get_connection() as conn:
            conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE task_kind = ?
                  AND (worker_id = ? OR worker_id LIKE ?)
                """,
                (
                    _LIP_SYNC_RESIDENCY_KIND,
                    resolved_worker_id,
                    f"{resolved_worker_id}:%",
                ),
            )
    except Exception as exc:
        print(
            f"[GPU] Failed to clear lip-sync residency for {resolved_worker_id}: {exc}",
            flush=True,
        )


def _tts_residency_lease_seconds() -> int:
    """Return the short lease that bridges only the worker's next claim."""
    return max(
        min(
            _env_nonnegative_int("APP_TTS_RESIDENCY_LEASE_SECONDS", 90),
            _gpu_slot_lease_seconds(),
        ),
        5,
    )


def _resolved_tts_owner(worker_id: str = "") -> str:
    return str(
        worker_id
        or getattr(_gpu_context, "worker_id", "")
        or _worker_id()
    ).strip()


def _current_tts_engine() -> str:
    return str(getattr(_gpu_context, "tts_engine", "") or "").strip().lower()


def _touch_tts_residency(
    worker_id: str = "",
    engine: str = "",
    *,
    create_if_missing: bool = False,
) -> bool:
    """Renew one worker's TTS residency, optionally creating a quarantine row."""
    if not _persistent_gpu_slots_enabled():
        return True
    resolved_worker_id = _resolved_tts_owner(worker_id)
    resolved_engine = str(engine or _current_tts_engine()).strip().lower()
    if not resolved_worker_id or not resolved_engine:
        return False
    now_dt = _slot_now()
    lease_expires_at = (
        now_dt + timedelta(seconds=_tts_residency_lease_seconds())
    ).isoformat()
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _delete_expired_gpu_slots(conn, now_dt.isoformat())
            cursor = conn.execute(
                """
                UPDATE gpu_task_slots
                SET lease_expires_at = ?
                WHERE task_kind = ? AND gpu_index = ?
                  AND worker_id = ? AND model_family = ?
                """,
                (
                    lease_expires_at,
                    _TTS_RESIDENCY_KIND,
                    _gpu_index(),
                    resolved_worker_id,
                    resolved_engine,
                ),
            )
            if int(cursor.rowcount or 0) > 0:
                return True
            if not create_if_missing:
                return False
            conn.execute(
                """
                INSERT INTO gpu_task_slots (
                    worker_id, task_id, task_attempt, claim_token,
                    task_kind, model_family, gpu_index,
                    memory_reservation_mb, memory_reservation_realized,
                    acquired_at, lease_expires_at
                ) VALUES (?, ?, 0, '', ?, ?, ?, 0, 1, ?, ?)
                """,
                (
                    resolved_worker_id,
                    "tts-release-quarantine",
                    _TTS_RESIDENCY_KIND,
                    resolved_engine,
                    _gpu_index(),
                    now_dt.isoformat(),
                    lease_expires_at,
                ),
            )
            return True
    except Exception as exc:
        print(
            f"[GPU] Failed to renew TTS residency for {resolved_worker_id}/{resolved_engine}: {exc}",
            flush=True,
        )
        return False


def renew_tts_residency(worker_id: str, engine: str) -> bool:
    """Renew the exact worker and engine marker at task completion."""
    return _touch_tts_residency(worker_id, engine)


def _release_tts_residency(worker_id: str = "", engine: str = "") -> None:
    if not _persistent_gpu_slots_enabled():
        return
    resolved_worker_id = _resolved_tts_owner(worker_id)
    resolved_engine = str(engine or "").strip().lower()
    if not resolved_worker_id:
        return
    try:
        with get_connection() as conn:
            if resolved_engine:
                conn.execute(
                    """
                    DELETE FROM gpu_task_slots
                    WHERE task_kind = ? AND gpu_index = ?
                      AND worker_id = ? AND model_family = ?
                    """,
                    (
                        _TTS_RESIDENCY_KIND,
                        _gpu_index(),
                        resolved_worker_id,
                        resolved_engine,
                    ),
                )
            else:
                conn.execute(
                    """
                    DELETE FROM gpu_task_slots
                    WHERE task_kind = ? AND gpu_index = ? AND worker_id = ?
                    """,
                    (_TTS_RESIDENCY_KIND, _gpu_index(), resolved_worker_id),
                )
    except Exception as exc:
        print(
            f"[GPU] Failed to clear TTS residency for {resolved_worker_id}: {exc}",
            flush=True,
        )


def _publish_tts_residency(slot_id: int | None) -> bool:
    """Publish warm TTS ownership while its active slot still exists."""
    if not _persistent_gpu_slots_enabled():
        return True
    if slot_id is None:
        return False
    worker_id = _resolved_tts_owner()
    engine = _current_tts_engine()
    if not worker_id or not engine:
        return False
    now_dt = _slot_now()
    lease_expires_at = (
        now_dt + timedelta(seconds=_tts_residency_lease_seconds())
    ).isoformat()
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT task_id, task_attempt, claim_token, gpu_index
                FROM gpu_task_slots
                WHERE id = ? AND task_kind = 'tts' AND worker_id = ?
                """,
                (int(slot_id), worker_id),
            ).fetchone()
            if row is None:
                return False
            gpu_index = str(row["gpu_index"] or "")
            conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE gpu_index = ? AND task_kind = ?
                """,
                (gpu_index, _TTS_RESIDENCY_KIND),
            )
            conn.execute(
                """
                INSERT INTO gpu_task_slots (
                    worker_id, task_id, task_attempt, claim_token,
                    task_kind, model_family, gpu_index,
                    memory_reservation_mb, memory_reservation_realized,
                    acquired_at, lease_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                """,
                (
                    worker_id,
                    str(row["task_id"] or ""),
                    int(row["task_attempt"] or 0),
                    str(row["claim_token"] or ""),
                    _TTS_RESIDENCY_KIND,
                    engine,
                    gpu_index,
                    now_dt.isoformat(),
                    lease_expires_at,
                ),
            )
        return True
    except Exception as exc:
        print(
            f"[GPU] Failed to publish TTS residency for slot {slot_id}: {exc}",
            flush=True,
        )
        return False


def _active_gpu_task_kinds(conn, gpu_index: str) -> set[str]:
    return {
        str(row["task_kind"] or "")
        for row in conn.execute(
            """
            SELECT task_kind
            FROM gpu_task_slots
            WHERE gpu_index = ? AND task_kind NOT IN (?, ?)
            """,
            (gpu_index, _LIP_SYNC_RESIDENCY_KIND, _TTS_RESIDENCY_KIND),
        ).fetchall()
    }


def _lip_sync_residency_exists(conn, gpu_index: str) -> bool:
    return conn.execute(
        """
        SELECT 1
        FROM gpu_task_slots
        WHERE gpu_index = ? AND task_kind = ?
        LIMIT 1
        """,
        (gpu_index, _LIP_SYNC_RESIDENCY_KIND),
    ).fetchone() is not None


def _tts_residency_allows(conn, gpu_index: str, task_kind: str) -> bool:
    rows = conn.execute(
        """
        SELECT worker_id, model_family
        FROM gpu_task_slots
        WHERE gpu_index = ? AND task_kind = ?
        """,
        (gpu_index, _TTS_RESIDENCY_KIND),
    ).fetchall()
    if not rows:
        return True
    if task_kind != "tts":
        return False
    worker_id = _resolved_tts_owner()
    engine = _current_tts_engine()
    return bool(worker_id and engine) and all(
        str(row["worker_id"] or "") == worker_id
        and str(row["model_family"] or "").strip().lower() == engine
        for row in rows
    )


def _gpu_task_family_allowed(conn, gpu_index: str, task_kind: str) -> bool:
    if not _tts_residency_allows(conn, gpu_index, task_kind):
        return False
    active_kinds = _active_gpu_task_kinds(conn, gpu_index)
    if _GPU_WORKER_DRAINING_KIND in active_kinds:
        return False
    # TTS can consume nearly the full 24 GB card while it is loading or
    # synthesizing.  The warm-residency marker blocks every other family after
    # completion; keep the same invariant while the active TTS slot exists too.
    # Nested work in the same handler reuses the outer process-local scope and
    # never reaches this cross-process admission check.
    if "tts" in active_kinds:
        return False
    if task_kind == "lip_sync":
        return all(active_kind == "lip_sync" for active_kind in active_kinds)
    if "lip_sync" in active_kinds or _lip_sync_residency_exists(conn, gpu_index):
        return False
    # ASR and TTS must never coexist on one card. TTS is deliberately serialized
    # by default because two independent warm voice runtimes can exhaust 24 GB.
    if task_kind == "tts":
        # A cold TTS load must not begin beside background/other GPU work either:
        # those families can continue allocating after the instantaneous free-
        # memory probe and invalidate its reservation.
        return not active_kinds
    if task_kind == "asr":
        return "tts" not in active_kinds
    return True


def _running_non_lip_gpu_claim_exists(conn, gpu_index: str | None = None) -> bool:
    placeholders = ",".join("?" for _ in LIP_SYNC_TASK_HANDLERS)
    resolved_gpu_index = str(gpu_index if gpu_index is not None else _gpu_index())
    worker_prefix = f"gpu-{resolved_gpu_index}-%"
    return conn.execute(
        f"""
        SELECT 1
        FROM async_tasks
        WHERE status = 'running'
          AND queue_name = 'gpu'
          AND handler_name != ''
          AND handler_name NOT IN ({placeholders})
          AND (
              worker_id LIKE ?
              OR worker_id NOT GLOB 'gpu-[0-9]*-*'
          )
        LIMIT 1
        """,
        (*tuple(sorted(LIP_SYNC_TASK_HANDLERS)), worker_prefix),
    ).fetchone() is not None


def lip_sync_claim_requires_family_drain(conn) -> bool:
    """Return whether workers must stop claiming non-lip work to switch family."""
    gpu_index = _gpu_index()
    active_kinds = _active_gpu_task_kinds(conn, gpu_index)
    return (
        any(task_kind != "lip_sync" for task_kind in active_kinds)
        or _running_non_lip_gpu_claim_exists(conn, gpu_index)
    )


def _slot_now() -> datetime:
    return datetime.now(_BEIJING_TZ)


def try_reserve_lip_sync_claim(
    conn,
    task_id: str,
    worker_id: str,
    lease_expires_at: str,
    *,
    task_attempt: int = 0,
    claim_started_at: str = "",
) -> bool:
    """Atomically reserve both a GPU slot and cold-load VRAM for a claim.

    The caller must already hold the same ``BEGIN IMMEDIATE`` transaction that
    will change the async task from pending to running.  A false result leaves
    the task untouched so TaskManager can select a non-lip candidate instead.
    """
    if not _persistent_gpu_slots_enabled():
        return True

    normalized_task_id = str(task_id or "").strip()
    normalized_worker_id = str(worker_id or "").strip()
    normalized_attempt = max(int(task_attempt or 0), 0)
    claim_token = build_gpu_claim_token(
        normalized_attempt,
        claim_started_at or lease_expires_at,
    )
    if not normalized_task_id or not normalized_worker_id:
        return False

    now = _slot_now().isoformat()
    gpu_index = _gpu_index()
    _delete_expired_gpu_slots(conn, now)

    # A fixed worker id is reused after a container restart.  Once TaskManager
    # has advanced the task attempt, an older row from that same worker name is
    # stale even if its independently heartbeated slot lease has not elapsed.
    conn.execute(
        """
        DELETE FROM gpu_task_slots
        WHERE task_id = ? AND worker_id = ? AND gpu_index = ?
          AND task_kind = 'lip_sync' AND claim_token != ?
        """,
        (
            normalized_task_id,
            normalized_worker_id,
            gpu_index,
            claim_token,
        ),
    )

    existing = conn.execute(
        """
        SELECT id
        FROM gpu_task_slots
        WHERE task_id = ? AND worker_id = ? AND gpu_index = ?
          AND task_kind = 'lip_sync' AND claim_token = ?
        LIMIT 1
        """,
        (
            normalized_task_id,
            normalized_worker_id,
            gpu_index,
            claim_token,
        ),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE gpu_task_slots SET lease_expires_at = ? WHERE id = ?",
            (lease_expires_at, int(existing["id"])),
        )
        return True

    if not _gpu_task_family_allowed(conn, gpu_index, "lip_sync"):
        return False
    if _running_non_lip_gpu_claim_exists(conn, gpu_index):
        return False

    active_count = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM gpu_task_slots
            WHERE gpu_index = ? AND task_kind NOT IN (?, ?)
            """,
            (gpu_index, _LIP_SYNC_RESIDENCY_KIND, _TTS_RESIDENCY_KIND),
        ).fetchone()[0]
    )
    if active_count >= _gpu_slot_count():
        return False

    reservation_mb = _lip_sync_reservation_mb()
    memory_allowed, _memory_state = _lip_sync_memory_admission(
        conn,
        gpu_index,
        reservation_mb,
    )
    if not memory_allowed:
        return False

    conn.execute(
        """
        INSERT INTO gpu_task_slots (
            worker_id, task_id, task_attempt, claim_token, task_kind, gpu_index,
            memory_reservation_mb, memory_reservation_realized,
            acquired_at, lease_expires_at
        ) VALUES (?, ?, ?, ?, 'lip_sync', ?, ?, ?, ?, ?)
        """,
        (
            normalized_worker_id,
            normalized_task_id,
            normalized_attempt,
            claim_token,
            gpu_index,
            reservation_mb,
            0 if reservation_mb > 0 else 1,
            now,
            lease_expires_at,
        ),
    )
    return True


def release_preclaimed_gpu_slot(
    task_id: str,
    worker_id: str,
    task_attempt: int = 0,
    claim_token: str = "",
) -> None:
    """Release only the exact worker attempt's preclaimed lip slot."""
    if not _persistent_gpu_slots_enabled():
        return
    normalized_task_id = str(task_id or "").strip()
    normalized_worker_id = str(worker_id or "").strip()
    normalized_attempt = max(int(task_attempt or 0), 0)
    normalized_claim_token = str(claim_token or "").strip()
    if not normalized_task_id or not normalized_worker_id:
        return
    try:
        with get_connection() as conn:
            conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE task_id = ? AND worker_id = ? AND task_attempt = ?
                  AND claim_token = ?
                  AND task_kind = 'lip_sync'
                """,
                (
                    normalized_task_id,
                    normalized_worker_id,
                    normalized_attempt,
                    normalized_claim_token,
                ),
            )
    except Exception as exc:
        print(
            f"[GPU] Failed to release preclaimed lip slot for {normalized_task_id}: {exc}",
            flush=True,
        )


def mark_lip_sync_memory_reservation_realized() -> bool:
    """Atomically publish that TYSync is loaded and protected by residency."""
    if not _persistent_gpu_slots_enabled():
        return True
    slot_id = getattr(_gpu_context, "slot_id", None)
    if slot_id is None:
        return False
    try:
        worker_id = str(getattr(_gpu_context, "worker_id", "") or _worker_id())
        task_id = _current_task_id()
        task_attempt = _current_task_attempt()
        claim_token = _current_claim_token()
        gpu_index = _gpu_index()
        now_dt = _slot_now()
        lease_expires_at = (
            now_dt + timedelta(seconds=_lip_sync_residency_lease_seconds())
        ).isoformat()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                UPDATE gpu_task_slots
                SET memory_reservation_realized = 1
                WHERE id = ? AND task_kind = 'lip_sync'
                """,
                (int(slot_id),),
            )
            if int(cursor.rowcount or 0) <= 0:
                return False
            conn.execute(
                """
                DELETE FROM gpu_task_slots
                WHERE gpu_index = ? AND worker_id = ? AND task_kind = ?
                """,
                (gpu_index, worker_id, _LIP_SYNC_RESIDENCY_KIND),
            )
            conn.execute(
                """
                INSERT INTO gpu_task_slots (
                    worker_id, task_id, task_attempt, claim_token,
                    task_kind, gpu_index,
                    memory_reservation_mb, memory_reservation_realized,
                    acquired_at, lease_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                """,
                (
                    worker_id,
                    task_id,
                    task_attempt,
                    claim_token,
                    _LIP_SYNC_RESIDENCY_KIND,
                    gpu_index,
                    now_dt.isoformat(),
                    lease_expires_at,
                ),
            )
        return True
    except Exception as exc:
        print(f"[GPU] Failed to realize lip-sync memory reservation for slot {slot_id}: {exc}", flush=True)
        return False


def _persistent_gpu_slots_enabled() -> bool:
    mode = os.getenv("APP_GPU_SLOT_MODE", "").strip().lower()
    if mode in {"sqlite", "db", "database"}:
        return True
    if mode in {"local", "thread", "off", "false", "0"}:
        return False
    task_mode = os.getenv("APP_TASK_EXECUTION_MODE", "").strip().lower()
    return task_mode in {"queue", "queued", "database", "db", "worker"}


def _gpu_slot_count() -> int:
    raw = os.getenv("APP_GPU_SLOTS_PER_DEVICE", os.getenv("APP_GPU_TASK_SLOTS", "1")).strip()
    try:
        return max(int(raw), 1)
    except ValueError:
        return 1


def _gpu_slot_lease_seconds() -> int:
    raw = os.getenv("APP_GPU_SLOT_LEASE_SECONDS", os.getenv("APP_TASK_LEASE_SECONDS", "900")).strip()
    try:
        return max(int(raw), 300)
    except ValueError:
        return 900


def _gpu_slot_wait_timeout_seconds() -> float:
    raw = str(os.getenv("APP_GPU_SLOT_WAIT_TIMEOUT_SECONDS", "900") or "900").strip()
    try:
        value = float(raw)
        if not math.isfinite(value):
            return 900.0
        return max(value, 0.01)
    except ValueError:
        return 900.0


def _gpu_memory_admission_timeout_seconds() -> float:
    raw = str(os.getenv("APP_GPU_MEMORY_ADMISSION_TIMEOUT_SECONDS", "120") or "120").strip()
    try:
        value = float(raw)
        if not math.isfinite(value):
            return 120.0
        return max(value, 0.01)
    except ValueError:
        return 120.0


def _gpu_index() -> str:
    explicit = os.getenv("APP_GPU_INDEX", "").strip()
    if explicit:
        return explicit
    visible = os.getenv("CUDA_VISIBLE_DEVICES", "").strip()
    if visible and visible.lower() not in {"all", "none", "void"}:
        return visible.split(",", 1)[0].strip() or "0"
    return "0"


def _worker_id() -> str:
    explicit = os.getenv("APP_WORKER_ID", "").strip()
    if explicit:
        return explicit
    hostname = os.getenv("HOSTNAME", "").strip() or "worker"
    return f"{hostname}-{os.getpid()}"


def _current_task_id() -> str:
    return str(getattr(_gpu_context, "task_id", "") or os.getenv("APP_CURRENT_TASK_ID", "")).strip()


def _current_task_attempt() -> int:
    try:
        return max(int(getattr(_gpu_context, "task_attempt", 0) or 0), 0)
    except (TypeError, ValueError):
        return 0


def _current_claim_token() -> str:
    return str(getattr(_gpu_context, "claim_token", "") or "").strip()


def worker_manages_lip_sync_residency() -> bool:
    """Return whether the current handler participates in worker lip reuse."""
    return bool(getattr(_gpu_context, "manage_lip_sync_residency", False))


def direct_gpu_requests_must_use_queue() -> bool:
    """Return whether this process is the queue-only server API runtime."""
    mode = os.getenv("APP_TASK_EXECUTION_MODE", "").strip().lower()
    return mode in {"queue", "queued", "database", "db"}


@contextmanager
def gpu_task_context(
    task_id: str,
    worker_id: str = "",
    task_attempt: int = 0,
    claim_token: str = "",
    *,
    manage_lip_sync_residency: bool = False,
    tts_engine: str = "",
    validate_task_claim: bool = False,
):
    """Attach task metadata to GPU slot rows for diagnostics."""
    previous_task = getattr(_gpu_context, "task_id", "")
    previous_worker = getattr(_gpu_context, "worker_id", "")
    previous_attempt = getattr(_gpu_context, "task_attempt", 0)
    previous_claim_token = getattr(_gpu_context, "claim_token", "")
    previous_manage_lip = getattr(_gpu_context, "manage_lip_sync_residency", False)
    previous_tts_engine = getattr(_gpu_context, "tts_engine", "")
    previous_validate_claim = getattr(_gpu_context, "validate_task_claim", False)
    _gpu_context.task_id = str(task_id or "")
    _gpu_context.worker_id = str(worker_id or "")
    _gpu_context.task_attempt = max(int(task_attempt or 0), 0)
    _gpu_context.claim_token = str(claim_token or "").strip()
    _gpu_context.manage_lip_sync_residency = bool(manage_lip_sync_residency)
    _gpu_context.tts_engine = str(tts_engine or "").strip().lower()
    _gpu_context.validate_task_claim = bool(validate_task_claim)
    try:
        yield
    finally:
        _gpu_context.task_id = previous_task
        _gpu_context.worker_id = previous_worker
        _gpu_context.task_attempt = previous_attempt
        _gpu_context.claim_token = previous_claim_token
        _gpu_context.manage_lip_sync_residency = previous_manage_lip
        _gpu_context.tts_engine = previous_tts_engine
        _gpu_context.validate_task_claim = previous_validate_claim


def _assert_gpu_task_claim_current(
    conn,
    task_id: str,
    worker_id: str,
    task_attempt: int,
    claim_token: str,
) -> None:
    if not bool(getattr(_gpu_context, "validate_task_claim", False)):
        return
    row = conn.execute(
        """
        SELECT status, worker_id, attempts, fair_claim_started_at
        FROM async_tasks WHERE task_id = ?
        """,
        (task_id,),
    ).fetchone()
    current_token = (
        build_gpu_claim_token(
            int(row["attempts"] or 0),
            str(row["fair_claim_started_at"] or ""),
        )
        if row is not None
        else ""
    )
    if (
        row is None
        or str(row["status"] or "") != "running"
        or str(row["worker_id"] or "") != worker_id
        or int(row["attempts"] or 0) != task_attempt
        or current_token != claim_token
    ):
        raise GpuTaskClaimInvalidated(
            f"GPU task claim is no longer current: task={task_id} worker={worker_id}"
        )


def _clear_waiting_gpu_slot_claim(
    task_id: str,
    worker_id: str,
    task_attempt: int,
    claim_token: str,
) -> None:
    """Remove only this exact task generation's reservation after wait timeout."""
    if not task_id or not worker_id:
        return
    with get_connection() as conn:
        conn.execute(
            """
            DELETE FROM gpu_task_slots
            WHERE task_id = ? AND worker_id = ?
              AND task_attempt = ? AND claim_token = ?
            """,
            (task_id, worker_id, task_attempt, claim_token),
        )


def _acquire_persistent_gpu_slot(task_kind: str) -> int:
    init_local_db()
    gpu_index = _gpu_index()
    slot_count = _gpu_slot_count()
    lease_seconds = _gpu_slot_lease_seconds()
    slot_wait_timeout_seconds = _gpu_slot_wait_timeout_seconds()
    memory_wait_timeout_seconds = _gpu_memory_admission_timeout_seconds()
    poll_seconds = float(os.getenv("APP_GPU_SLOT_POLL_SECONDS", "0.5") or 0.5)
    worker_id = str(getattr(_gpu_context, "worker_id", "") or _worker_id())
    task_id = _current_task_id()
    task_attempt = _current_task_attempt()
    claim_token = _current_claim_token()
    wait_started = monotonic()
    memory_wait_started: float | None = None
    wait_event_written = False
    last_memory_state: dict[str, int | None] = {}
    while True:
        now_dt = _slot_now()
        now = now_dt.isoformat()
        lease_expires_at = (now_dt + timedelta(seconds=lease_seconds)).isoformat()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _delete_expired_gpu_slots(conn, now)
            _assert_gpu_task_claim_current(
                conn,
                task_id,
                worker_id,
                task_attempt,
                claim_token,
            )

            # A lip task normally owns this row before TaskManager marks the
            # task running.  Adopt that exact reservation instead of consuming
            # a second slot or double-counting its cold-load memory.
            preclaimed = None
            if task_id and worker_id:
                preclaimed = conn.execute(
                    """
                    SELECT id
                    FROM gpu_task_slots
                    WHERE task_id = ? AND worker_id = ? AND gpu_index = ?
                      AND task_attempt = ? AND claim_token = ? AND task_kind = ?
                    LIMIT 1
                    """,
                    (
                        task_id,
                        worker_id,
                        gpu_index,
                        task_attempt,
                        claim_token,
                        task_kind,
                    ),
                ).fetchone()
            if preclaimed is not None:
                slot_id = int(preclaimed["id"])
                conn.execute(
                    "UPDATE gpu_task_slots SET lease_expires_at = ? WHERE id = ?",
                    (lease_expires_at, slot_id),
                )
                return slot_id

            active_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM gpu_task_slots
                    WHERE gpu_index = ? AND task_kind NOT IN (?, ?)
                    """,
                    (gpu_index, _LIP_SYNC_RESIDENCY_KIND, _TTS_RESIDENCY_KIND),
                ).fetchone()[0]
            )
            if active_count < slot_count:
                if task_kind == "lip_sync":
                    reservation_mb = _lip_sync_reservation_mb()
                elif task_kind == "tts":
                    reservation_mb = _tts_reservation_mb()
                else:
                    reservation_mb = 0
                family_allowed = _gpu_task_family_allowed(
                    conn,
                    gpu_index,
                    task_kind,
                )
                memory_allowed = family_allowed
                if task_kind == "lip_sync":
                    if memory_allowed:
                        memory_allowed, last_memory_state = _lip_sync_memory_admission(
                            conn,
                            gpu_index,
                            reservation_mb,
                        )
                elif task_kind == "tts":
                    if memory_allowed:
                        memory_allowed, last_memory_state = _tts_memory_admission(
                            conn,
                            gpu_index,
                            reservation_mb,
                        )
                if memory_allowed:
                    cursor = conn.execute(
                        """
                        INSERT INTO gpu_task_slots (
                            worker_id, task_id, task_attempt, claim_token,
                            task_kind, model_family, gpu_index,
                            memory_reservation_mb, memory_reservation_realized,
                            acquired_at, lease_expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            worker_id,
                            task_id,
                            task_attempt,
                            claim_token,
                            task_kind,
                            _current_tts_engine() if task_kind == "tts" else "",
                            gpu_index,
                            reservation_mb,
                            0 if reservation_mb > 0 else 1,
                            now,
                            lease_expires_at,
                        ),
                    )
                    return int(cursor.lastrowid)
                if family_allowed and task_kind in {"lip_sync", "tts"}:
                    if memory_wait_started is None:
                        memory_wait_started = monotonic()
                else:
                    memory_wait_started = None
                    last_memory_state = {}
            else:
                # A valid active slot is normal queueing, not a failed memory
                # admission. It gets the task/slot-lease-scale timeout below.
                memory_wait_started = None
                last_memory_state = {}
        now_monotonic = monotonic()
        waited_seconds = now_monotonic - wait_started
        memory_waited_seconds = (
            now_monotonic - memory_wait_started
            if memory_wait_started is not None
            else 0.0
        )
        memory_timed_out = (
            memory_wait_started is not None
            and memory_waited_seconds >= memory_wait_timeout_seconds
        )
        slot_timed_out = waited_seconds >= slot_wait_timeout_seconds
        if memory_timed_out or slot_timed_out:
            _clear_waiting_gpu_slot_claim(
                task_id,
                worker_id,
                task_attempt,
                claim_token,
            )
            reason = "insufficient free GPU memory" if memory_timed_out else "no compatible GPU slot"
            reason_code = (
                "insufficient_free_gpu_memory"
                if memory_timed_out
                else "no_compatible_gpu_slot"
            )
            error_code = (
                "GPU_MEMORY_ADMISSION_TIMEOUT"
                if memory_timed_out
                else "GPU_SLOT_WAIT_TIMEOUT"
            )
            timeout_seconds = (
                memory_wait_timeout_seconds
                if memory_timed_out
                else slot_wait_timeout_seconds
            )
            detail = ", ".join(
                f"{key}={value}"
                for key, value in last_memory_state.items()
                if value is not None
            )
            suffix = f"; {detail}" if detail else ""
            raise GpuTaskSlotTimeout(
                f"GPU resource wait timed out after {timeout_seconds:.1f}s "
                f"for {task_kind}: {reason}{suffix}",
                error_code=error_code,
                reason=reason_code,
                resource_state={
                    "active_slots": active_count,
                    "slot_count": slot_count,
                    **last_memory_state,
                },
            )
        if not wait_event_written and task_id and waited_seconds >= 5.0:
            try:
                from app.api.task_manager import task_log

                memory_wait = task_kind in {"lip_sync", "tts"} and bool(last_memory_state)
                task_log(
                    "资源排队",
                    "正在等待可用显存" if memory_wait else "正在排队等待 GPU 资源",
                    fields={
                        "gpu_index": gpu_index,
                        "active_slots": active_count,
                        "slot_count": slot_count,
                        **last_memory_state,
                    },
                    task_id=task_id,
                )
                wait_event_written = True
            except Exception:
                # Resource acquisition must not fail because progress reporting is unavailable.
                pass
        time.sleep(max(poll_seconds, 0.1))


def _heartbeat_persistent_gpu_slot(slot_id: int, stop_event: threading.Event) -> None:
    lease_seconds = _gpu_slot_lease_seconds()
    interval = max(min(lease_seconds / 3, 30), 5)
    while not stop_event.wait(interval):
        lease_expires_at = (_slot_now() + timedelta(seconds=lease_seconds)).isoformat()
        residency_lease_expires_at = (
            _slot_now() + timedelta(seconds=_lip_sync_residency_lease_seconds())
        ).isoformat()
        tts_residency_lease_expires_at = (
            _slot_now() + timedelta(seconds=_tts_residency_lease_seconds())
        ).isoformat()
        try:
            with get_connection() as conn:
                row = conn.execute(
                    """
                    SELECT worker_id, gpu_index, task_kind
                    FROM gpu_task_slots WHERE id = ?
                    """,
                    (slot_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE gpu_task_slots SET lease_expires_at = ? WHERE id = ?",
                    (lease_expires_at, slot_id),
                )
                if row is not None and str(row["task_kind"] or "") == "lip_sync":
                    conn.execute(
                        """
                        UPDATE gpu_task_slots
                        SET lease_expires_at = ?
                        WHERE worker_id = ? AND gpu_index = ? AND task_kind = ?
                        """,
                        (
                            residency_lease_expires_at,
                            str(row["worker_id"] or ""),
                            str(row["gpu_index"] or ""),
                            _LIP_SYNC_RESIDENCY_KIND,
                        ),
                    )
                elif row is not None and str(row["task_kind"] or "") == "tts":
                    conn.execute(
                        """
                        UPDATE gpu_task_slots
                        SET lease_expires_at = ?
                        WHERE worker_id = ? AND gpu_index = ? AND task_kind = ?
                        """,
                        (
                            tts_residency_lease_expires_at,
                            str(row["worker_id"] or ""),
                            str(row["gpu_index"] or ""),
                            _TTS_RESIDENCY_KIND,
                        ),
                    )
        except Exception as exc:
            print(f"[GPU] Failed to heartbeat slot {slot_id}: {exc}", flush=True)


def _release_persistent_gpu_slot(slot_id: int) -> None:
    try:
        with get_connection() as conn:
            conn.execute("DELETE FROM gpu_task_slots WHERE id = ?", (slot_id,))
    except Exception as exc:
        print(f"[GPU] Failed to release slot {slot_id}: {exc}", flush=True)
