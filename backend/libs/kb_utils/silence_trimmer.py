"""Utilities for silence trimming in generated videos."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

from libs.voicevloning.multi_camera.video_utils import get_ffmpeg_path, get_ffprobe_path


ProgressCallback = Callable[[float, str], None]


def _run_process(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )


def detect_silence(
    video_path: str,
    silence_threshold: float = -40,
    min_silence_duration: float = 0.5,
) -> list[tuple[float, float]]:
    """Detect silence segments in a video."""
    command = [
        get_ffmpeg_path(),
        "-i",
        video_path,
        "-af",
        f"silencedetect=n={silence_threshold}dB:d={min_silence_duration}",
        "-f",
        "null",
        "-",
    ]

    try:
        result = _run_process(command)
        silence_segments: list[tuple[float, float]] = []
        current_start: float | None = None

        for line in result.stderr.splitlines():
            if "silence_start:" in line:
                match = re.search(r"silence_start:\s*([\d.]+)", line)
                if match:
                    current_start = float(match.group(1))
            elif "silence_end:" in line:
                match = re.search(r"silence_end:\s*([\d.]+)", line)
                if match and current_start is not None:
                    silence_segments.append((current_start, float(match.group(1))))
                    current_start = None

        return silence_segments
    except Exception as exc:
        print(f"[silence_trimmer] Detect silence failed: {exc}")
        return []


def get_video_duration(video_path: str) -> float:
    """Return video duration in seconds."""
    command = [
        get_ffprobe_path(),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]

    try:
        result = _run_process(command)
        return float((result.stdout or "").strip())
    except Exception as exc:
        print(f"[silence_trimmer] Get duration failed: {exc}")
        return 0.0


def calculate_keep_segments(
    silence_segments: list[tuple[float, float]],
    video_duration: float,
    keep_silence: float = 0.3,
) -> list[tuple[float, float]]:
    """Calculate the video spans that should be preserved."""
    if not silence_segments:
        return [(0.0, video_duration)]

    keep_segments: list[tuple[float, float]] = []
    current_pos = 0.0

    for silence_start, silence_end in silence_segments:
        silence_duration = silence_end - silence_start
        if silence_duration <= keep_silence:
            continue

        half_keep = keep_silence / 2
        if silence_start > current_pos:
            keep_segments.append((current_pos, silence_start + half_keep))
        current_pos = max(current_pos, silence_end - half_keep)

    if current_pos < video_duration:
        keep_segments.append((current_pos, video_duration))

    return keep_segments or [(0.0, video_duration)]


def _copy_original_video(input_video: str, output_video: str) -> str:
    output_path = Path(output_video)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(input_video, output_path)
    return str(output_path)


def trim_video_silence(
    input_video: str,
    output_video: str,
    silence_threshold: float = -40,
    min_silence_duration: float = 0.5,
    keep_silence: float = 0.3,
    progress_callback: Optional[ProgressCallback] = None,
) -> str:
    """Trim silence from a video and write the edited file."""
    print("[silence_trimmer] Start trimming silence", flush=True)
    print(f"[silence_trimmer] threshold={silence_threshold}dB", flush=True)
    print(f"[silence_trimmer] min_silence_duration={min_silence_duration}s", flush=True)
    print(f"[silence_trimmer] keep_silence={keep_silence}s", flush=True)

    if progress_callback:
        progress_callback(0.1, "正在检测静音片段")

    silence_segments = detect_silence(
        input_video,
        silence_threshold=silence_threshold,
        min_silence_duration=min_silence_duration,
    )
    if not silence_segments:
        print("[silence_trimmer] No silence segments found, use original video", flush=True)
        return _copy_original_video(input_video, output_video)

    video_duration = get_video_duration(input_video)
    if video_duration <= 0:
        print("[silence_trimmer] Invalid source duration, use original video", flush=True)
        return _copy_original_video(input_video, output_video)

    if progress_callback:
        progress_callback(0.3, "正在计算裁剪方案")

    keep_segments = calculate_keep_segments(
        silence_segments,
        video_duration,
        keep_silence=keep_silence,
    )

    output_path = Path(output_video)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    def _single_pass_concat() -> str:
        segment_count = len(keep_segments)
        v_filters = []
        a_filters = []
        for index, (start, end) in enumerate(keep_segments):
            v_filters.append(f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{index}]")
            a_filters.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]")

        v_concat_inputs = "".join(f"[v{index}]" for index in range(segment_count))
        a_concat_inputs = "".join(f"[a{index}]" for index in range(segment_count))
        filter_complex = ";".join(
            v_filters
            + a_filters
            + [
                f"{v_concat_inputs}concat=n={segment_count}:v=1:a=0[vout]",
                f"{a_concat_inputs}concat=n={segment_count}:v=0:a=1[aout]",
            ]
        )
        command = [
            get_ffmpeg_path(),
            "-y",
            "-v",
            "error",
            "-i",
            input_video,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-tune",
            "zerolatency",
            "-crf",
            "15",
            "-threads",
            "0",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        if progress_callback:
            progress_callback(0.7, "正在重编码裁剪视频")

        result = _run_process(command)
        if result.returncode != 0 or not output_path.exists():
            raise RuntimeError(result.stderr or "single-pass trim failed")
        return str(output_path)

    try:
        final_path = _single_pass_concat()
        if progress_callback:
            progress_callback(1.0, "剪气口完成")
        return final_path
    except Exception as fast_error:
        print(f"[silence_trimmer] Single-pass trim failed, fallback to segment mode: {fast_error}", flush=True)

    staging_root = output_path.parent / "_trim_staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(
        tempfile.mkdtemp(
            prefix="silence_trim_",
            dir=str(staging_root),
        )
    )
    segment_files: list[Path] = []

    try:
        for index, (start, end) in enumerate(keep_segments):
            segment_path = temp_dir / f"segment_{index:04d}.mp4"
            segment_files.append(segment_path)
            command = [
                get_ffmpeg_path(),
                "-y",
                "-v",
                "error",
                "-ss",
                str(start),
                "-i",
                input_video,
                "-t",
                str(end - start),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-tune",
                "zerolatency",
                "-crf",
                "15",
                "-threads",
                "0",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(segment_path),
            ]
            result = _run_process(command)
            if result.returncode != 0 or not segment_path.exists():
                raise RuntimeError(result.stderr or f"segment {index + 1} trim failed")
            if progress_callback:
                progress_callback(0.55 + 0.3 * (index + 1) / len(keep_segments), f"正在裁剪片段 {index + 1}/{len(keep_segments)}")

        concat_list_path = temp_dir / "concat_list.txt"
        concat_list_path.write_text(
            "".join(f"file '{segment.as_posix()}'\n" for segment in segment_files),
            encoding="utf-8",
        )
        command = [
            get_ffmpeg_path(),
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-threads",
            "0",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        result = _run_process(command)
        if result.returncode != 0 or not output_path.exists():
            raise RuntimeError(result.stderr or "concat trimmed segments failed")
        if progress_callback:
            progress_callback(1.0, "剪气口完成")
        return str(output_path)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

