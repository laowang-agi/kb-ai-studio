from types import SimpleNamespace

import pytest

from app.services import caption_video_encoder as encoder_module
from app.services.caption_video_encoder import (
    CaptionVideoEncoderSelection,
    caption_video_encoder_args,
    resolve_caption_video_encoder,
    with_caption_encoder_runtime_fallback,
)


def test_default_caption_encoder_keeps_existing_libx264_behavior(monkeypatch):
    monkeypatch.delenv("HF_CAPTION_VIDEO_ENCODER", raising=False)

    selection = resolve_caption_video_encoder("ffmpeg")
    args = caption_video_encoder_args(selection, ffmpeg_threads=8)

    assert selection.as_metrics() == {
        "requested": "libx264",
        "selected": "libx264",
        "fallback": False,
        "probe_available": None,
        "probe_elapsed_ms": 0,
        "fallback_reason": "",
    }
    assert args == [
        "-c:v",
        "libx264",
        "-threads",
        "8",
        "-preset",
        "medium",
        "-crf",
        "18",
    ]


def test_auto_selects_nvenc_after_real_probe_contract(monkeypatch):
    monkeypatch.setattr(encoder_module, "_probe_h264_nvenc", lambda path: (True, 27, ""))

    selection = resolve_caption_video_encoder("C:/ffmpeg.exe", "auto")
    args = caption_video_encoder_args(selection, ffmpeg_threads=8)

    assert selection.selected == "h264_nvenc"
    assert selection.probe_available is True
    assert selection.probe_elapsed_ms == 27
    assert args[:2] == ["-c:v", "h264_nvenc"]
    assert "-cq" in args
    assert args[args.index("-cq") + 1] == "24"
    assert "-crf" not in args
    assert "-threads" not in args


def test_nvenc_probe_failure_falls_back_to_libx264(monkeypatch):
    monkeypatch.setattr(
        encoder_module,
        "_probe_h264_nvenc",
        lambda path: (False, 41, "Cannot load nvcuda.dll"),
    )

    selection = resolve_caption_video_encoder("ffmpeg", "h264_nvenc")

    assert selection.selected == "libx264"
    assert selection.fallback is True
    assert selection.probe_available is False
    assert selection.fallback_reason == "Cannot load nvcuda.dll"


def test_nvenc_probe_uses_safe_dimensions_and_is_cached_per_binary(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    encoder_module.clear_caption_encoder_probe_cache()
    monkeypatch.setattr(encoder_module.subprocess, "run", fake_run)
    try:
        first = resolve_caption_video_encoder("cached-ffmpeg", "auto")
        second = resolve_caption_video_encoder("cached-ffmpeg", "h264_nvenc")
    finally:
        encoder_module.clear_caption_encoder_probe_cache()

    assert first.selected == second.selected == "h264_nvenc"
    assert len(calls) == 1
    assert "color=size=320x240:rate=1:duration=1" in calls[0]
    assert calls[0][calls[0].index("-c:v") + 1] == "h264_nvenc"


def test_failed_nvenc_probe_is_retried_after_ttl(monkeypatch):
    calls = []
    now = [100.0]

    def fake_probe(path):
        calls.append(path)
        if len(calls) == 1:
            return False, 9, "temporary driver failure"
        return True, 7, ""

    encoder_module.clear_caption_encoder_probe_cache()
    monkeypatch.setenv("HF_CAPTION_NVENC_PROBE_FAILURE_TTL_SECONDS", "2")
    monkeypatch.setattr(encoder_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(encoder_module, "_run_h264_nvenc_probe", fake_probe)
    try:
        first = resolve_caption_video_encoder("ttl-ffmpeg", "auto")
        now[0] = 101.0
        cached = resolve_caption_video_encoder("ttl-ffmpeg", "auto")
        now[0] = 103.0
        retried = resolve_caption_video_encoder("ttl-ffmpeg", "auto")
    finally:
        encoder_module.clear_caption_encoder_probe_cache()

    assert first.selected == cached.selected == "libx264"
    assert retried.selected == "h264_nvenc"
    assert calls == ["ttl-ffmpeg", "ttl-ffmpeg"]


def test_nvenc_runtime_failure_records_fallback_reason():
    selection = CaptionVideoEncoderSelection(
        requested="auto",
        selected="h264_nvenc",
        probe_available=True,
    )

    fallback = with_caption_encoder_runtime_fallback(selection, RuntimeError("NVENC session unavailable"))

    assert fallback.selected == "libx264"
    assert fallback.fallback is True
    assert fallback.fallback_reason == "NVENC session unavailable"


def test_nvenc_runtime_failure_starts_probe_cooldown(monkeypatch):
    selection = CaptionVideoEncoderSelection(
        requested="auto",
        selected="h264_nvenc",
        probe_available=True,
    )
    probe_calls = []

    def fake_probe(path):
        probe_calls.append(path)
        return True, 5, ""

    encoder_module.clear_caption_encoder_probe_cache()
    monkeypatch.setattr(encoder_module, "_run_h264_nvenc_probe", fake_probe)
    try:
        with_caption_encoder_runtime_fallback(
            selection,
            RuntimeError("NVENC session unavailable"),
            ffmpeg_path="cooldown-ffmpeg",
        )
        next_selection = resolve_caption_video_encoder("cooldown-ffmpeg", "auto")
    finally:
        encoder_module.clear_caption_encoder_probe_cache()

    assert next_selection.selected == "libx264"
    assert "NVENC session unavailable" in next_selection.fallback_reason
    assert probe_calls == []


def test_invalid_caption_encoder_mode_is_rejected():
    with pytest.raises(ValueError, match="expected libx264, auto, or h264_nvenc"):
        resolve_caption_video_encoder("ffmpeg", "cuda")
