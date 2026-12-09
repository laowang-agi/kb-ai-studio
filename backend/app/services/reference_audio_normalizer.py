from __future__ import annotations

import json
import math
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path, resolve_ffprobe_path


FFPROBE_TIMEOUT_SECONDS = 15
FFMPEG_TIMEOUT_SECONDS = 60
MAX_NORMALIZED_WAV_BYTES = 200 * 1024 * 1024


@dataclass(frozen=True)
class AudioProbeResult:
    duration_seconds: float
    codec_name: str
    format_name: str


def probe_audio(path: str | Path) -> AudioProbeResult:
    """Read authoritative audio metadata and require a decodable audio stream."""

    source = Path(path)
    if not source.is_file() or source.stat().st_size <= 0:
        raise ValueError("音频文件为空或不存在，请重新上传")

    try:
        ffprobe = resolve_ffprobe_path()
    except Exception as exc:
        raise RuntimeError("服务器暂时无法读取音频信息，请稍后重试") from exc

    command = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration,format_name:stream=codec_type,codec_name,duration",
        "-of",
        "json",
        "-protocol_whitelist",
        "file,pipe",
        str(source),
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=FFPROBE_TIMEOUT_SECONDS,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("读取音频信息超时，请确认文件完整后重新上传") from exc
    except OSError as exc:
        raise RuntimeError("服务器暂时无法读取音频信息，请稍后重试") from exc

    if result.returncode != 0:
        raise ValueError("无法识别该录音内容，请确认文件完整且确实为音频后重新上传")
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("无法读取该录音信息，请重新上传") from exc

    streams = [item for item in payload.get("streams", []) if item.get("codec_type") == "audio"]
    if not streams:
        raise ValueError("文件中没有可用的音频轨道，请重新选择录音文件")

    def valid_durations(values: list[object]) -> list[float]:
        candidates: list[float] = []
        for raw_duration in values:
            try:
                duration = float(raw_duration)
            except (TypeError, ValueError):
                continue
            if math.isfinite(duration) and duration > 0:
                candidates.append(duration)
        return candidates

    # Container duration can include non-audio tracks or misleading padding.
    # Prefer the actual audio stream and only fall back when the stream omits it.
    duration_candidates = valid_durations([item.get("duration") for item in streams])
    if not duration_candidates:
        duration_candidates = valid_durations([payload.get("format", {}).get("duration")])
    if not duration_candidates:
        raise ValueError("录音没有有效时长，请重新上传一段清晰人声")

    return AudioProbeResult(
        duration_seconds=max(duration_candidates),
        codec_name=str(streams[0].get("codec_name") or ""),
        format_name=str(payload.get("format", {}).get("format_name") or ""),
    )


def transcode_to_compatible_wav(
    source_path: str | Path,
    output_path: str | Path,
    *,
    start_seconds: float | None = None,
    duration_seconds: float | None = None,
    max_output_bytes: int = MAX_NORMALIZED_WAV_BYTES,
) -> Path:
    """Decode the first audio stream into browser/model compatible PCM WAV.

    ffmpeg writes to a sibling temporary file and the result is atomically
    promoted only after a second ffprobe validation. No user-supplied value is
    interpreted by a shell.
    """

    source = Path(source_path)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.stem}.{os.getpid()}.partial.wav")
    partial.unlink(missing_ok=True)
    target.unlink(missing_ok=True)

    effective_duration = float(duration_seconds) if duration_seconds is not None else probe_audio(source).duration_seconds
    expected_pcm_bytes = 44 + math.ceil(max(effective_duration, 0.0) * 16000 * 2)
    if expected_pcm_bytes > max_output_bytes:
        raise ValueError("录音时长过长，转换后文件超出安全上限，请裁剪后重新上传")

    try:
        ffmpeg = resolve_ffmpeg_path()
    except Exception as exc:
        raise RuntimeError("服务器暂时无法转换手机录音，请稍后重试") from exc

    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start_seconds is not None and start_seconds > 0:
        command.extend(["-ss", f"{float(start_seconds):.3f}"])
    command.extend(["-protocol_whitelist", "file,pipe", "-i", str(source)])
    if duration_seconds is not None and duration_seconds > 0:
        command.extend(["-t", f"{float(duration_seconds):.3f}"])
    command.extend(
        [
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-fs",
            str(max_output_bytes),
            str(partial),
        ]
    )
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        partial.unlink(missing_ok=True)
        raise ValueError("转换手机录音超时，请确认文件完整后重新上传") from exc
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise RuntimeError("服务器暂时无法转换手机录音，请稍后重试") from exc

    if result.returncode != 0 or not partial.is_file() or partial.stat().st_size <= 44:
        partial.unlink(missing_ok=True)
        raise ValueError("手机录音转换失败，请确认文件完整后重新上传")
    if partial.stat().st_size >= max_output_bytes:
        partial.unlink(missing_ok=True)
        raise ValueError("录音转换后文件超出安全上限，请裁剪后重新上传")
    try:
        probe_audio(partial)
        partial.replace(target)
    except Exception:
        partial.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
    return target
