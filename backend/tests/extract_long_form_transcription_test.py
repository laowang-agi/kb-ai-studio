from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import extract_service as extract_service_module
from app.services.extract_service import ExtractService


@contextmanager
def _no_gpu_gate(_kind):
    yield


def test_duration_probe_reads_audio_and_container_duration(monkeypatch) -> None:
    payload = {
        "streams": [
            {"codec_type": "video", "duration": "99.0"},
            {"codec_type": "audio", "duration": "61.25"},
        ],
        "format": {"duration": "62.5"},
    }
    monkeypatch.setattr(extract_service_module, "resolve_ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(
        extract_service_module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(payload)),
    )

    assert ExtractService._probe_media_duration_seconds("video.mp4") == 62.5


def test_long_video_uses_segmented_faster_whisper(monkeypatch) -> None:
    calls = {}

    class LongFormTranscriber:
        _model = object()

        @staticmethod
        def transcribe_with_timestamps(path, *, language, initial_prompt):
            calls.update(
                path=path,
                language=language,
                initial_prompt=initial_prompt,
            )
            return {
                "text": "完整的长视频原文",
                "segments": [
                    {"text": "开头", "start": 0.0, "end": 20.0},
                    {"text": "结尾", "start": 250.0, "end": 255.3},
                ],
            }

    service = ExtractService()
    monkeypatch.setattr(service, "_probe_media_duration_seconds", lambda _path: 256.07)
    monkeypatch.setattr(service, "_create_long_form_transcriber", LongFormTranscriber)
    monkeypatch.setattr(service, "_release_long_form_transcriber", lambda _value: None)
    monkeypatch.setattr(extract_service_module, "gpu_task", _no_gpu_gate)

    text, diagnostics = service._transcribe_media(
        "source.mp4",
        enhance_audio=True,
        initial_prompt="  视频标题  ",
        progress_callback=lambda progress, message: calls.update(
            progress=progress,
            message=message,
        ),
    )

    assert text == "完整的长视频原文"
    assert diagnostics == {
        "recognition_engine": "faster_whisper_long_form",
        "media_duration_seconds": 256.07,
        "recognized_until_seconds": 255.3,
        "recognition_segment_count": 2,
    }
    assert calls == {
        "path": "source.mp4",
        "language": "zh",
        "initial_prompt": "视频标题",
        "progress": 0.60,
        "message": "视频较长，正在分段识别完整内容",
    }


def test_short_video_keeps_fast_sensevoice_path(monkeypatch) -> None:
    calls = {}

    class ShortTranscriber:
        @staticmethod
        def transcribe_video(path, *, language, enhance_audio):
            calls.update(path=path, language=language, enhance_audio=enhance_audio)
            return "短视频原文"

    service = ExtractService(transcriber=ShortTranscriber())
    monkeypatch.setattr(service, "_probe_media_duration_seconds", lambda _path: 59.99)
    monkeypatch.setattr(extract_service_module, "gpu_task", _no_gpu_gate)

    text, diagnostics = service._transcribe_media(
        "short.mp4",
        enhance_audio=False,
    )

    assert text == "短视频原文"
    assert diagnostics == {
        "recognition_engine": "sensevoice",
        "media_duration_seconds": 59.99,
    }
    assert calls == {
        "path": "short.mp4",
        "language": "auto",
        "enhance_audio": False,
    }


def test_long_form_rejects_silent_empty_result(monkeypatch) -> None:
    class EmptyTranscriber:
        _model = None

        @staticmethod
        def transcribe_with_timestamps(*_args, **_kwargs):
            return {"text": "", "segments": []}

    service = ExtractService()
    monkeypatch.setattr(service, "_probe_media_duration_seconds", lambda _path: 120.0)
    monkeypatch.setattr(service, "_create_long_form_transcriber", EmptyTranscriber)
    monkeypatch.setattr(service, "_release_long_form_transcriber", lambda _value: None)
    monkeypatch.setattr(extract_service_module, "gpu_task", _no_gpu_gate)

    with pytest.raises(RuntimeError, match="长音频识别结果为空"):
        service._transcribe_media("silent.mp4", enhance_audio=True)


def test_link_result_exposes_long_form_diagnostics_and_cleans_video(
    monkeypatch,
    tmp_path,
) -> None:
    downloaded = tmp_path / "downloaded.mp4"

    class Downloader:
        @staticmethod
        def detect_platform(_url):
            return "抖音"

        @staticmethod
        def download_video(*, share_text, save_dir):
            assert share_text == "https://v.douyin.com/example/"
            assert Path(save_dir).exists()
            downloaded.write_bytes(b"video")
            return True, str(downloaded), {
                "title": "长视频标题",
                "desc": "长视频说明",
                "video_url": "https://signed.example/video",
            }

    service = ExtractService(downloader=Downloader())
    monkeypatch.setattr(
        service,
        "_transcribe_media",
        lambda path, *, enhance_audio, initial_prompt, progress_callback: (
            "完整长文案",
            {
                "recognition_engine": "faster_whisper_long_form",
                "media_duration_seconds": 256.07,
                "recognized_until_seconds": 255.3,
                "recognition_segment_count": 191,
                "test_prompt": initial_prompt,
            },
        ),
    )

    result = service.extract_from_link(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    assert result["text"] == "完整长文案"
    assert result["recognition_engine"] == "faster_whisper_long_form"
    assert result["recognized_until_seconds"] == 255.3
    assert result["test_prompt"] == "长视频标题 长视频说明"
    assert result["video_info"] == {"title": "长视频标题", "desc": "长视频说明"}
    assert not downloaded.exists()
