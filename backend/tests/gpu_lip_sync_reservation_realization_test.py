from __future__ import annotations

from contextlib import contextmanager, nullcontext

import pytest

from app.services import lip_sync_service, video_generation_service


def test_video_service_realizes_reservation_after_cold_model_load(monkeypatch) -> None:
    marks: list[str] = []
    service = video_generation_service.VideoGenerationService()
    monkeypatch.setattr(video_generation_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(video_generation_service, "start_thread_pools", lambda: True)
    monkeypatch.setattr(
        video_generation_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: marks.append("realized"),
    )

    assert service.ensure_models_loaded() is True
    assert marks == ["realized"]


def test_video_service_realizes_zero_reservation_for_warm_reuse(monkeypatch) -> None:
    marks: list[str] = []
    service = video_generation_service.VideoGenerationService()
    service._models_loaded = True  # noqa: SLF001
    monkeypatch.setattr(service, "_runtime_models_loaded", lambda: True)
    monkeypatch.setattr(video_generation_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(
        video_generation_service,
        "start_thread_pools",
        lambda: (_ for _ in ()).throw(AssertionError("warm model must be reused")),
    )
    monkeypatch.setattr(
        video_generation_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: marks.append("realized"),
    )

    assert service.ensure_models_loaded() is True
    assert marks == ["realized"]


def test_video_service_releases_loaded_runtime_when_residency_publish_fails(
    monkeypatch,
) -> None:
    releases: list[str] = []
    service = video_generation_service.VideoGenerationService()
    monkeypatch.setattr(video_generation_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(video_generation_service, "start_thread_pools", lambda: True)
    monkeypatch.setattr(
        video_generation_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: False,
    )
    monkeypatch.setattr(
        video_generation_service,
        "release_lip_sync_models",
        lambda: releases.append("released"),
    )

    assert service.ensure_models_loaded() is False
    assert service._models_loaded is False  # noqa: SLF001
    assert releases == ["released"]


def test_lip_service_realizes_reservation_after_cold_model_load(monkeypatch) -> None:
    marks: list[str] = []
    service = lip_sync_service.LipSyncService()
    monkeypatch.setattr(lip_sync_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(lip_sync_service, "start_thread_pools", lambda: True)
    monkeypatch.setattr(
        lip_sync_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: marks.append("realized"),
    )

    assert service.initialize_models() is True
    assert marks == ["realized"]


def test_lip_service_realizes_zero_reservation_for_warm_reuse(monkeypatch) -> None:
    marks: list[str] = []
    service = lip_sync_service.LipSyncService()
    service._models_initialized = True  # noqa: SLF001
    monkeypatch.setattr(
        lip_sync_service,
        "start_thread_pools",
        lambda: (_ for _ in ()).throw(AssertionError("warm model must be reused")),
    )
    monkeypatch.setattr(
        lip_sync_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: marks.append("realized"),
    )

    assert service.initialize_models() is True
    assert marks == ["realized"]


def test_lip_service_releases_loaded_runtime_when_residency_publish_fails(
    monkeypatch,
) -> None:
    releases: list[str] = []
    service = lip_sync_service.LipSyncService()
    monkeypatch.setattr(lip_sync_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(lip_sync_service, "start_thread_pools", lambda: True)
    monkeypatch.setattr(
        lip_sync_service,
        "mark_lip_sync_memory_reservation_realized",
        lambda: False,
    )
    monkeypatch.setattr(
        lip_sync_service,
        "release_lip_sync_models",
        lambda: releases.append("released"),
    )

    assert service.initialize_models() is False
    assert service._models_initialized is False  # noqa: SLF001
    assert releases == ["released"]


def test_background_switch_releases_lip_and_partial_background_runtime(
    tmp_path,
    monkeypatch,
) -> None:
    calls: list[str] = []
    input_video = tmp_path / "input.mp4"
    input_video.write_bytes(b"video")
    service = video_generation_service.VideoGenerationService()
    monkeypatch.setattr(video_generation_service, "gpu_task", lambda _kind: nullcontext())
    monkeypatch.setattr(
        video_generation_service,
        "release_lip_sync_models",
        lambda: calls.append("release-lip"),
    )
    monkeypatch.setattr(
        video_generation_service,
        "release_background_models",
        lambda: calls.append("release-background"),
    )
    monkeypatch.setattr(
        video_generation_service,
        "replace_video_background",
        lambda **_kwargs: (_ for _ in ()).throw(
            RuntimeError("CUDA out of memory while loading BEN2")
        ),
    )

    success, message = service.replace_background(
        str(input_video),
        str(tmp_path / "output.mp4"),
        "solid_color",
        bg_color="#ffffff",
    )

    assert success is False
    assert "CUDA out of memory" in message
    assert calls == ["release-lip", "release-background"]


@pytest.mark.parametrize(
    ("worker_owned", "expected_releases"),
    ((False, 1), (True, 0)),
)
def test_video_service_only_keeps_lip_runtime_for_queue_worker_reuse(
    tmp_path,
    monkeypatch,
    worker_owned: bool,
    expected_releases: int,
) -> None:
    audio_path = tmp_path / "audio.wav"
    video_path = tmp_path / "driver.mp4"
    audio_path.write_bytes(b"audio")
    video_path.write_bytes(b"video")
    releases: list[str] = []
    service = video_generation_service.VideoGenerationService()
    monkeypatch.setattr(video_generation_service, "gpu_task", lambda _kind: nullcontext())
    monkeypatch.setattr(video_generation_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(service, "ensure_models_loaded", lambda: True)
    monkeypatch.setattr(
        video_generation_service,
        "hy_fun_threaded_pooled",
        lambda **_kwargs: (0, "ok"),
    )
    monkeypatch.setattr(
        video_generation_service,
        "worker_manages_lip_sync_residency",
        lambda: worker_owned,
    )
    monkeypatch.setattr(
        video_generation_service,
        "release_lip_sync_models",
        lambda: releases.append("released"),
    )

    success, _message = service.generate_video(
        str(audio_path),
        str(video_path),
        str(tmp_path / "output.mp4"),
    )

    assert success is True
    assert len(releases) == expected_releases


@pytest.mark.parametrize(
    ("worker_owned", "expected_releases"),
    ((False, 1), (True, 0)),
)
def test_legacy_lip_service_only_keeps_runtime_for_queue_worker_reuse(
    tmp_path,
    monkeypatch,
    worker_owned: bool,
    expected_releases: int,
) -> None:
    audio_path = tmp_path / "audio.wav"
    video_path = tmp_path / "driver.mp4"
    audio_path.write_bytes(b"audio")
    video_path.write_bytes(b"video")
    releases: list[str] = []
    service = lip_sync_service.LipSyncService()
    service._models_initialized = True  # noqa: SLF001
    monkeypatch.setattr(lip_sync_service, "gpu_task", lambda _kind: nullcontext())
    monkeypatch.setattr(lip_sync_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(
        lip_sync_service,
        "hy_fun_threaded_pooled",
        lambda **_kwargs: (0, "ok"),
    )
    monkeypatch.setattr(
        lip_sync_service,
        "worker_manages_lip_sync_residency",
        lambda: worker_owned,
    )
    monkeypatch.setattr(
        lip_sync_service,
        "release_lip_sync_models",
        lambda: releases.append("released"),
    )

    status_code, _message = service.generate_lip_sync_video(
        str(video_path),
        str(audio_path),
        str(tmp_path / "output.mp4"),
    )

    assert status_code == 0
    assert len(releases) == expected_releases


def test_legacy_background_switch_uses_distinct_gpu_family_scopes(
    tmp_path,
    monkeypatch,
) -> None:
    audio_path = tmp_path / "audio.wav"
    video_path = tmp_path / "driver.mp4"
    output_path = tmp_path / "output.mp4"
    audio_path.write_bytes(b"audio")
    video_path.write_bytes(b"video")
    scopes: list[str] = []
    releases: list[str] = []
    service = lip_sync_service.LipSyncService()
    service._models_initialized = True  # noqa: SLF001

    @contextmanager
    def traced_gpu_task(kind: str):
        scopes.append(kind)
        yield

    def fake_lip(**_kwargs):
        output_path.write_bytes(b"lip-video")
        return 0, "ok"

    def fake_background(**kwargs):
        background_output = kwargs["output_video_path"]
        with open(background_output, "wb") as output:
            output.write(b"background-video")
        return background_output

    monkeypatch.setattr(lip_sync_service, "gpu_task", traced_gpu_task)
    monkeypatch.setattr(lip_sync_service, "configure_lip_sync_cudnn", lambda: None)
    monkeypatch.setattr(lip_sync_service, "hy_fun_threaded_pooled", fake_lip)
    monkeypatch.setattr(lip_sync_service, "replace_video_background", fake_background)
    monkeypatch.setattr(
        lip_sync_service,
        "worker_manages_lip_sync_residency",
        lambda: True,
    )
    monkeypatch.setattr(
        lip_sync_service,
        "release_lip_sync_models",
        lambda: releases.append("lip"),
    )
    monkeypatch.setattr(
        lip_sync_service,
        "release_background_models",
        lambda: releases.append("background"),
    )

    status_code, _message = service.generate_lip_sync_video(
        str(video_path),
        str(audio_path),
        str(output_path),
        enable_background_replace=True,
        bg_type="solid_color",
        bg_color="#ffffff",
    )

    assert status_code == 0
    assert scopes == ["lip_sync", "background"]
    assert releases == ["lip", "background"]
    assert output_path.read_bytes() == b"background-video"
