"""Encoder selection for the final HyperFrames caption overlay.

The caption renderer itself writes transparent PNG frames.  This module only
selects the encoder used after FFmpeg overlays those frames on the source
video.  CPU/libx264 remains the module default for local and compatibility
callers.  The production server Compose file explicitly opts the subtitle
worker into ``auto`` so it can use NVENC with a safe libx264 fallback.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, replace


logger = logging.getLogger(__name__)

_VALID_MODES = {"libx264", "auto", "h264_nvenc"}
_GPU_PROBE_WIDTH = 320
_GPU_PROBE_HEIGHT = 240
_probe_cache_lock = threading.Lock()
_probe_cache: dict[str, tuple[bool, int, str, float]] = {}


@dataclass(frozen=True)
class CaptionVideoEncoderSelection:
    requested: str
    selected: str
    fallback: bool = False
    probe_available: bool | None = None
    probe_elapsed_ms: int = 0
    fallback_reason: str = ""

    def as_metrics(self) -> dict[str, object]:
        return {
            "requested": self.requested,
            "selected": self.selected,
            "fallback": self.fallback,
            "probe_available": self.probe_available,
            "probe_elapsed_ms": self.probe_elapsed_ms,
            "fallback_reason": self.fallback_reason,
        }


def _compact_error(value: object, limit: int = 1000) -> str:
    text = " ".join(str(value or "").strip().split())
    return text[-limit:]


def _probe_failure_ttl_seconds() -> float:
    try:
        return max(1.0, min(float(os.getenv("HF_CAPTION_NVENC_PROBE_FAILURE_TTL_SECONDS") or "60"), 3600.0))
    except (TypeError, ValueError):
        return 60.0


def _run_h264_nvenc_probe(ffmpeg_path: str) -> tuple[bool, int, str]:
    command = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=size={_GPU_PROBE_WIDTH}x{_GPU_PROBE_HEIGHT}:rate=1:duration=1",
        "-frames:v",
        "1",
        "-an",
        "-c:v",
        "h264_nvenc",
        "-f",
        "null",
        "-",
    ]
    started_at = time.perf_counter()
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        return False, elapsed_ms, _compact_error(exc)
    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    if process.returncode == 0:
        return True, elapsed_ms, ""
    return False, elapsed_ms, _compact_error(process.stderr or process.stdout or f"exit {process.returncode}")


def _probe_h264_nvenc(ffmpeg_path: str) -> tuple[bool, int, str]:
    now = time.monotonic()
    with _probe_cache_lock:
        cached = _probe_cache.get(ffmpeg_path)
        if cached is not None:
            available, elapsed_ms, error, checked_at = cached
            if available or now - checked_at < _probe_failure_ttl_seconds():
                return available, elapsed_ms, error

        result = _run_h264_nvenc_probe(ffmpeg_path)
        _probe_cache[ffmpeg_path] = (*result, time.monotonic())
        return result


def _mark_h264_nvenc_runtime_failure(ffmpeg_path: str, reason: str) -> None:
    with _probe_cache_lock:
        _probe_cache[ffmpeg_path] = (False, 0, reason, time.monotonic())


def clear_caption_encoder_probe_cache() -> None:
    """Test/diagnostic hook; normal renders should keep the process cache warm."""

    with _probe_cache_lock:
        _probe_cache.clear()


def resolve_caption_video_encoder(
    ffmpeg_path: str,
    requested: str | None = None,
) -> CaptionVideoEncoderSelection:
    mode = str(requested if requested is not None else os.getenv("HF_CAPTION_VIDEO_ENCODER") or "libx264")
    mode = mode.strip().lower()
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Invalid HF_CAPTION_VIDEO_ENCODER={mode!r}; expected libx264, auto, or h264_nvenc"
        )
    if mode == "libx264":
        return CaptionVideoEncoderSelection(requested=mode, selected="libx264")

    available, elapsed_ms, error = _probe_h264_nvenc(str(ffmpeg_path))
    if available:
        logger.info("Caption encoder selected h264_nvenc (probe %dms)", elapsed_ms)
        return CaptionVideoEncoderSelection(
            requested=mode,
            selected="h264_nvenc",
            probe_available=True,
            probe_elapsed_ms=elapsed_ms,
        )

    reason = error or "h264_nvenc probe failed"
    logger.warning(
        "Caption encoder falling back to libx264: requested=%s probe=%dms reason=%s",
        mode,
        elapsed_ms,
        reason,
    )
    return CaptionVideoEncoderSelection(
        requested=mode,
        selected="libx264",
        fallback=True,
        probe_available=False,
        probe_elapsed_ms=elapsed_ms,
        fallback_reason=reason,
    )


def caption_video_encoder_args(
    selection: CaptionVideoEncoderSelection,
    *,
    ffmpeg_threads: int,
) -> list[str]:
    if selection.selected == "h264_nvenc":
        preset = str(os.getenv("HF_CAPTION_NVENC_PRESET") or "p5").strip() or "p5"
        try:
            cq = max(0, min(int(os.getenv("HF_CAPTION_NVENC_CQ") or "24"), 51))
        except (TypeError, ValueError):
            cq = 24
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            preset,
            "-tune",
            "hq",
            "-rc",
            "vbr",
            "-cq",
            str(cq),
            "-b:v",
            "0",
        ]

    return [
        "-c:v",
        "libx264",
        "-threads",
        str(ffmpeg_threads),
        "-preset",
        str(os.getenv("HF_CAPTION_X264_PRESET") or "medium"),
        "-crf",
        str(os.getenv("HF_CAPTION_X264_CRF") or "18"),
    ]


def with_caption_encoder_runtime_fallback(
    selection: CaptionVideoEncoderSelection,
    error: object,
    *,
    ffmpeg_path: str | None = None,
) -> CaptionVideoEncoderSelection:
    reason = _compact_error(error)
    if ffmpeg_path:
        _mark_h264_nvenc_runtime_failure(str(ffmpeg_path), reason or "h264_nvenc runtime encode failed")
    logger.warning("h264_nvenc caption encode failed; retrying with libx264: %s", reason)
    return replace(
        selection,
        selected="libx264",
        fallback=True,
        fallback_reason=reason or "h264_nvenc runtime encode failed",
    )
