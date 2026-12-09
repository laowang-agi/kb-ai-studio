"""Helpers for ffmpeg transcode progress in task logs."""

from __future__ import annotations

import subprocess
import time
from collections import deque
from typing import Sequence

from app.api.task_manager import task_log


class FfmpegTranscodeError(RuntimeError):
    """Raised when an FFmpeg process starts but exits unsuccessfully."""


_FFMPEG_PROGRESS_KEYS = {
    "frame",
    "fps",
    "stream_0_0_q",
    "bitrate",
    "total_size",
    "out_time_us",
    "out_time_ms",
    "out_time",
    "dup_frames",
    "drop_frames",
    "speed",
    "progress",
}


def _item_label(item_index: int | None, item_total: int | None) -> str:
    if item_index and item_total and item_total > 1:
        return f"({item_index}/{item_total}) "
    return ""


def _parse_time_value(value: str) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parts = text.split(":")
        if len(parts) == 3:
            hours = float(parts[0])
            minutes = float(parts[1])
            seconds = float(parts[2])
            return hours * 3600 + minutes * 60 + seconds
        return float(text)
    except ValueError:
        return None


def _progress_seconds(key: str, value: str, total_duration: float) -> float | None:
    parsed = _parse_time_value(value)
    if parsed is None:
        return None
    if key in {"out_time_ms", "out_time_us"}:
        seconds = parsed / 1_000_000
        if total_duration > 0 and seconds > total_duration * 10:
            seconds = parsed / 1000
        return seconds
    return parsed


def _emit_transcode_log(
    label: str,
    percent: int | None = None,
    *,
    stage: str = "素材处理",
    message_prefix: str = "正在转码素材",
    progress_range: tuple[float, float] | None = None,
) -> None:
    if percent is None:
        message = f"{message_prefix} {label}…".replace("  ", " ")
    else:
        message = f"{message_prefix} {label}{percent}%".replace("  ", " ")
    task_progress = None
    if progress_range is not None:
        start, end = progress_range
        if percent is None:
            task_progress = float(start)
        else:
            task_progress = float(start) + (float(end) - float(start)) * percent / 100
    task_log(
        stage,
        message,
        level="user",
        fields={"source": "ffmpeg_transcode", "transcode_percent": percent},
        progress=task_progress,
        progress_visible=True if task_progress is not None else None,
    )


def run_ffmpeg_with_task_progress(
    cmd: Sequence[str],
    *,
    total_duration: float,
    item_index: int | None = None,
    item_total: int | None = None,
    failure_prefix: str = "视频转码失败",
    stage: str = "素材处理",
    message_prefix: str = "正在转码素材",
    progress_range: tuple[float, float] | None = None,
) -> None:
    """Run ffmpeg and write sparse user-facing transcode milestones."""

    if not cmd:
        raise FfmpegTranscodeError(f"{failure_prefix}: ffmpeg command is empty")

    progress_cmd = [*cmd[:-1], "-progress", "pipe:1", "-nostats", cmd[-1]]
    label = _item_label(item_index, item_total)
    proc: subprocess.Popen[str] | None = None
    emitted: set[int] = set()
    last_percent = 0
    last_emit_time = 0.0
    last_heartbeat = 0.0
    diagnostic_tail: deque[str] = deque(maxlen=200)

    try:
        _emit_transcode_log(
            label,
            stage=stage,
            message_prefix=message_prefix,
            progress_range=progress_range,
        )
        proc = subprocess.Popen(
            progress_cmd,
            stdout=subprocess.PIPE,
            # FFmpeg can emit enough decoder/font/image warnings to fill the
            # stderr pipe while this loop is waiting on stdout progress.  A
            # full pipe deadlocks the child.  Merge both streams and retain a
            # bounded diagnostic tail for failures instead.
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        if proc.stdout is not None:
            for line in proc.stdout:
                stripped_line = line.strip()
                key, sep, raw_value = stripped_line.partition("=")
                if not sep:
                    if stripped_line:
                        diagnostic_tail.append(stripped_line)
                    now = time.monotonic()
                    if total_duration <= 0 and now - last_heartbeat >= 5:
                        _emit_transcode_log(
                            label,
                            stage=stage,
                            message_prefix=message_prefix,
                            progress_range=progress_range,
                        )
                        last_heartbeat = now
                    continue

                now = time.monotonic()
                if key not in {"out_time_ms", "out_time_us", "out_time"}:
                    if stripped_line and key not in _FFMPEG_PROGRESS_KEYS:
                        diagnostic_tail.append(stripped_line)
                    if total_duration <= 0 and now - last_heartbeat >= 5:
                        _emit_transcode_log(
                            label,
                            stage=stage,
                            message_prefix=message_prefix,
                            progress_range=progress_range,
                        )
                        last_heartbeat = now
                    continue

                seconds = _progress_seconds(key, raw_value, float(total_duration or 0))
                if seconds is None or total_duration <= 0:
                    if now - last_heartbeat >= 5:
                        _emit_transcode_log(
                            label,
                            stage=stage,
                            message_prefix=message_prefix,
                            progress_range=progress_range,
                        )
                        last_heartbeat = now
                    continue

                percent = max(0, min(99, int(seconds * 100 / total_duration)))
                candidate: int | None = None
                bucket = (percent // 20) * 20
                if 20 <= bucket <= 80 and bucket not in emitted:
                    candidate = bucket
                elif now - last_emit_time >= 5 and percent >= last_percent + 10:
                    candidate = (percent // 10) * 10

                if candidate is not None and 0 < candidate < 100 and candidate not in emitted:
                    _emit_transcode_log(
                        label,
                        candidate,
                        stage=stage,
                        message_prefix=message_prefix,
                        progress_range=progress_range,
                    )
                    emitted.add(candidate)
                    last_percent = candidate
                    last_emit_time = now

        return_code = proc.wait()
        if return_code != 0:
            detail = "\n".join(diagnostic_tail).strip() or f"ffmpeg exited with code {return_code}"
            raise FfmpegTranscodeError(f"{failure_prefix}: {detail}")
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
