from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.services import gpu_resource_manager


@pytest.fixture(autouse=True)
def _local_gpu_context(monkeypatch):
    monkeypatch.setattr(gpu_resource_manager, "_persistent_gpu_slots_enabled", lambda: False)
    monkeypatch.setattr(gpu_resource_manager, "_collect_and_clear_cache", lambda: None)
    gpu_resource_manager._gpu_context.depth = 0  # noqa: SLF001
    yield
    gpu_resource_manager._gpu_context.depth = 0  # noqa: SLF001


@pytest.mark.parametrize("task_kind", ["tts", "asr", "lip_sync", "background", "other"])
def test_successful_gpu_task_keeps_current_family_warm(monkeypatch, task_kind) -> None:
    calls: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", lambda: calls.append("tts"))
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_lip_sync_models",
        lambda: calls.append("lip_sync"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_background_models",
        lambda: calls.append("background"),
    )

    with gpu_resource_manager.gpu_task(task_kind):
        pass

    assert calls == []


def test_non_oom_tts_failure_releases_unusable_warm_model(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", lambda: calls.append("tts"))

    with pytest.raises(RuntimeError, match="bad input"):
        with gpu_resource_manager.gpu_task("tts"):
            raise RuntimeError("bad input")

    assert calls == ["tts"]


def test_tts_slot_admission_timeout_releases_existing_warm_model(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "_persistent_gpu_slots_enabled", lambda: True)
    monkeypatch.setattr(
        gpu_resource_manager,
        "_acquire_persistent_gpu_slot",
        lambda _kind: (_ for _ in ()).throw(gpu_resource_manager.GpuTaskSlotTimeout("timed out")),
    )
    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", lambda: calls.append("tts"))

    with pytest.raises(gpu_resource_manager.GpuTaskSlotTimeout, match="timed out"):
        with gpu_resource_manager.gpu_task("tts"):
            pass

    assert calls == ["tts"]


@pytest.mark.parametrize("task_kind", ["tts", "asr"])
def test_nested_gpu_task_keeps_outer_slot_and_model_state(monkeypatch, task_kind: str) -> None:
    acquisitions: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", lambda: None)
    monkeypatch.setattr(
        gpu_resource_manager,
        "_persistent_gpu_slots_enabled",
        lambda: True,
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "_acquire_persistent_gpu_slot",
        lambda task_kind: acquisitions.append(task_kind) or 7,
    )
    monkeypatch.setattr(gpu_resource_manager, "_release_persistent_gpu_slot", lambda slot_id: None)
    monkeypatch.setattr(gpu_resource_manager, "_heartbeat_persistent_gpu_slot", lambda *_args: None)

    with gpu_resource_manager.gpu_task(task_kind):
        with gpu_resource_manager.gpu_task(task_kind):
            pass

    assert acquisitions == [task_kind]


def test_content_safety_gpu_runtime_is_released_without_creating_a_service(monkeypatch) -> None:
    calls: list[float] = []
    service = SimpleNamespace(request_gpu_release=lambda *, delay_seconds: calls.append(delay_seconds))
    module = SimpleNamespace(_content_safety_service=service)
    monkeypatch.setitem(sys.modules, "app.services.content_safety_service", module)

    gpu_resource_manager.release_content_safety_gpu_models()

    assert calls == [0.0]


@pytest.mark.parametrize(
    ("task_kind", "expected"),
    [
        ("tts", ["tts"]),
        ("asr", ["asr"]),
        ("lip_sync", ["lip_sync"]),
        ("background", ["background"]),
        ("other", ["lip_sync", "background", "content_safety"]),
    ],
)
def test_cuda_oom_releases_only_recoverable_current_family(
    monkeypatch,
    task_kind,
    expected,
) -> None:
    released: list[str] = []
    monkeypatch.setattr(gpu_resource_manager, "release_tts_models", lambda: released.append("tts"))
    monkeypatch.setattr(gpu_resource_manager, "release_asr_models", lambda: released.append("asr"))
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_lip_sync_models",
        lambda: released.append("lip_sync"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_background_models",
        lambda: released.append("background"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "release_content_safety_gpu_models",
        lambda: released.append("content_safety"),
    )

    with pytest.raises(RuntimeError, match="CUDA out of memory"):
        with gpu_resource_manager.gpu_task(task_kind):
            raise RuntimeError("CUDA out of memory while allocating 28 MiB")

    assert released == expected
    if task_kind != "tts":
        assert "tts" not in released


def test_non_oom_failure_keeps_warm_voice_and_lip_models(monkeypatch) -> None:
    released: list[str] = []
    monkeypatch.setattr(
        gpu_resource_manager,
        "_release_failed_gpu_task_resources",
        lambda task_kind: released.append(task_kind),
    )

    with pytest.raises(RuntimeError, match="bad input"):
        with gpu_resource_manager.gpu_task("lip_sync"):
            raise RuntimeError("bad input")

    assert released == []


def test_release_lip_sync_models_resets_runtime_and_service_flags(monkeypatch) -> None:
    calls: list[str] = []
    runtime = SimpleNamespace(models_loaded=True)

    def release_runtime() -> None:
        calls.append("runtime")
        runtime.models_loaded = False

    runtime.release_models = release_runtime
    video_service = SimpleNamespace(_models_loaded=True)
    lip_service = SimpleNamespace(_models_initialized=True)
    monkeypatch.setitem(sys.modules, "libs.tysync.dh_infer_threaded", runtime)
    monkeypatch.setitem(
        sys.modules,
        "app.services.video_generation_service",
        SimpleNamespace(_video_generation_service=video_service),
    )
    monkeypatch.setitem(
        sys.modules,
        "app.services.lip_sync_service",
        SimpleNamespace(_lip_sync_service=lip_service),
    )
    monkeypatch.setattr(gpu_resource_manager.gc, "collect", lambda: 0)
    monkeypatch.setattr(gpu_resource_manager, "_clear_torch_cuda_cache", lambda: calls.append("cache"))

    gpu_resource_manager.release_lip_sync_models()

    assert calls == ["runtime", "cache"]
    assert video_service._models_loaded is False
    assert lip_service._models_initialized is False


@pytest.mark.parametrize("release_raises", [True, False])
def test_failed_lip_release_keeps_residency_and_forces_worker_failure(
    monkeypatch,
    release_raises: bool,
) -> None:
    calls: list[str] = []
    runtime = SimpleNamespace(models_loaded=True)

    def failed_release() -> None:
        calls.append("runtime")
        if release_raises:
            raise RuntimeError("thread pool refused to stop")

    runtime.release_models = failed_release
    monkeypatch.setitem(sys.modules, "libs.tysync.dh_infer_threaded", runtime)
    monkeypatch.setattr(
        gpu_resource_manager,
        "_touch_lip_sync_residency",
        lambda worker_id="": calls.append(f"touch:{worker_id}"),
    )
    monkeypatch.setattr(
        gpu_resource_manager,
        "_release_lip_sync_residency",
        lambda worker_id="": calls.append(f"clear:{worker_id}"),
    )

    with pytest.raises(gpu_resource_manager.GpuModelReleaseError):
        gpu_resource_manager.release_lip_sync_models("gpu-0-1:1")

    assert calls == ["runtime", "touch:gpu-0-1:1"]
