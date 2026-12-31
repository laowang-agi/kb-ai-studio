from __future__ import annotations

from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from app.api.routers import extract as extract_router
from app.api.routers import lip_sync
from app.services import extract_service, gpu_resource_manager, subtitle_service
from kb_utils import audio_transcriber
from libs.kb_utils import subtitle_generator, video_downloader


def _traced_gpu_gate(active: list[str], scopes: list[str]):
    @contextmanager
    def traced(kind: str):
        scopes.append(kind)
        active.append(kind)
        try:
            yield
        finally:
            active.pop()

    return traced


def test_extract_service_owns_gpu_gate_at_the_shared_asr_boundary(
    tmp_path,
    monkeypatch,
) -> None:
    active: list[str] = []
    scopes: list[str] = []

    class Transcriber:
        def transcribe(self, _path, *, language):
            assert language == "auto"
            assert active == ["asr"]
            return "测试文案"

    monkeypatch.setattr(extract_service, "gpu_task", _traced_gpu_gate(active, scopes))
    audio_path = tmp_path / "input.wav"
    audio_path.write_bytes(b"audio")

    service = extract_service.ExtractService()
    service._transcriber = Transcriber()  # noqa: SLF001
    result = service.extract_from_audio(str(audio_path))

    assert result["text"] == "测试文案"
    assert scopes == ["asr"]
    assert service._transcriber is None  # noqa: SLF001


def test_extract_normalized_task_uses_asr_outer_gate(monkeypatch) -> None:
    active: list[str] = []
    scopes: list[str] = []

    class Service:
        @staticmethod
        def extract_from_audio(*_args, **_kwargs):
            assert active == ["asr"]
            return {"text": "测试"}

    monkeypatch.setattr(extract_router, "get_extract_service", lambda: Service())
    monkeypatch.setattr(extract_router, "gpu_task", _traced_gpu_gate(active, scopes))

    assert extract_router._run_extract_audio_normalized(
        "input.wav",
        enhance_audio=False,
        project_name="",
        user_id="test_user",
    ) == {"text": "测试"}
    assert scopes == ["asr"]


def test_extract_service_release_transcriber_clears_model_references(monkeypatch) -> None:
    calls: list[str] = []

    class Transcriber:
        def __init__(self):
            self.model = object()
            self._model = object()
            self._model_loaded = True

        def release(self):
            calls.append("release")

    transcriber = Transcriber()
    service = extract_service.ExtractService()
    service._transcriber = transcriber  # noqa: SLF001
    monkeypatch.setattr(extract_service.gc, "collect", lambda: calls.append("gc"))

    service.release_transcriber()

    assert service._transcriber is None  # noqa: SLF001
    assert transcriber.model is None
    assert transcriber._model is None
    assert transcriber._model_loaded is False
    assert calls[:2] == ["release", "gc"]


def test_extract_service_releases_transcriber_before_asr_slot_on_failure(
    tmp_path,
    monkeypatch,
) -> None:
    active: list[str] = []
    scopes: list[str] = []

    class Transcriber:
        def transcribe(self, _path, *, language):
            assert language == "auto"
            assert active == ["asr"]
            raise RuntimeError("CUDA out of memory")

    service = extract_service.ExtractService()
    service._transcriber = Transcriber()  # noqa: SLF001
    monkeypatch.setattr(extract_service, "gpu_task", _traced_gpu_gate(active, scopes))
    audio_path = tmp_path / "failed.wav"
    audio_path.write_bytes(b"audio")

    with pytest.raises(RuntimeError, match="CUDA out of memory"):
        service.extract_from_audio(str(audio_path))

    assert scopes == ["asr"]
    assert active == []
    assert service._transcriber is None  # noqa: SLF001


def test_subtitle_service_owns_gpu_gate_at_the_shared_asr_boundary(
    tmp_path,
    monkeypatch,
) -> None:
    active: list[str] = []
    scopes: list[str] = []

    class Transcriber:
        def transcribe_with_timestamps(self, _path, **_kwargs):
            assert active == ["asr"]
            return {"segments": [], "words": []}

    def fake_extract_audio(_video_path: str, audio_path: str) -> str:
        with open(audio_path, "wb") as output:
            output.write(b"audio")
        return audio_path

    monkeypatch.setattr(subtitle_service, "gpu_task", _traced_gpu_gate(active, scopes))
    monkeypatch.setattr(subtitle_generator, "extract_audio_from_video", fake_extract_audio)
    video_path = tmp_path / "input.mp4"
    video_path.write_bytes(b"video")
    service = subtitle_service.SubtitleService(data_dir=tmp_path / "data")
    service._transcriber = Transcriber()  # noqa: SLF001

    result = service.generate_subtitle(str(video_path))

    assert result["success"] is False
    assert scopes == ["asr"]
    assert service._transcriber is None  # noqa: SLF001


def test_legacy_download_transcription_uses_the_same_gpu_gate(
    tmp_path,
    monkeypatch,
) -> None:
    active: list[str] = []
    scopes: list[str] = []
    video_path = tmp_path / "download.mp4"
    video_path.write_bytes(b"video")
    releases: list[str] = []

    class Transcriber:
        def __init__(self, *, device, verbose):
            assert device == "cuda:0"
            assert verbose is False

        def transcribe_video(self, _path, *, language, keep_audio):
            assert language == "auto"
            assert keep_audio is False
            assert active == ["asr"]
            return "下载转写"

        @staticmethod
        def release():
            releases.append("released")

    downloader = video_downloader.VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "download_video",
        lambda *_args, **_kwargs: (True, str(video_path), {}),
    )
    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", Transcriber)
    monkeypatch.setattr(
        gpu_resource_manager,
        "gpu_task",
        _traced_gpu_gate(active, scopes),
    )

    result = downloader.download_and_transcribe(
        "https://example.invalid/video",
        keep_video=True,
        device="cuda:0",
        verbose=False,
    )

    assert result["success"] is True
    assert result["transcript"] == "下载转写"
    assert scopes == ["asr"]
    assert releases == ["released"]


def test_queue_only_api_rejects_direct_lip_runtime_without_waiting(
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "queue")

    with pytest.raises(HTTPException) as exc_info:
        lip_sync._require_local_direct_lip_runtime()  # noqa: SLF001

    assert exc_info.value.status_code == 503


def test_queue_only_api_gpu_guard_fails_before_slot_or_cuda_wait(
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "queue")
    monkeypatch.setattr(
        gpu_resource_manager,
        "_acquire_persistent_gpu_slot",
        lambda _kind: (_ for _ in ()).throw(AssertionError("must not acquire a slot")),
    )

    with pytest.raises(gpu_resource_manager.DirectGpuExecutionDisabled):
        with gpu_resource_manager.gpu_task("other"):
            raise AssertionError("must not execute direct GPU work")
