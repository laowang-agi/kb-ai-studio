# -*- coding: utf-8 -*-
"""
Utilities for video cover processing.

The original implementation rewrote the whole video stream with OpenCV, which
silently dropped audio. This version keeps the same public API but replaces the
first frame through an ffmpeg concat workflow so the original audio and duration
are preserved.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import cv2

try:
    from kb_utils.subtitle_generator import _find_ffmpeg
except Exception:  # pragma: no cover - fallback only when subtitle module is unavailable
    _find_ffmpeg = None


def _write_image_file(output_path: str, frame, params: list[int] | None = None) -> bool:
    """Write an OpenCV image through Python IO so Windows Unicode paths work."""
    suffix = Path(output_path).suffix.lower() or ".jpg"
    success, buffer = cv2.imencode(suffix, frame, params or [])
    if not success:
        return False
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(buffer.tobytes())
    return target.exists() and target.stat().st_size > 0


def extract_first_frame(video_path: str, output_path: str | None = None) -> Optional[str]:
    """Extract the first frame of a video to an image file."""
    try:
        if not os.path.exists(video_path):
            print(f"[cover.extract] video not found: {video_path}")
            return None

        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            print(f"[cover.extract] cannot open video: {video_path}")
            return None

        ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            print(f"[cover.extract] cannot read first frame: {video_path}")
            return None

        if output_path is None:
            video_dir = os.path.dirname(video_path)
            video_name = os.path.splitext(os.path.basename(video_path))[0]
            output_path = os.path.join(video_dir, f"{video_name}_cover.jpg")

        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)

        if not _write_image_file(output_path, frame, [cv2.IMWRITE_JPEG_QUALITY, 95]):
            print(f"[cover.extract] failed to write cover image: {output_path}")
            return None
        print(f"[cover.extract] wrote cover image: {output_path}")
        return output_path
    except Exception as exc:
        print(f"[cover.extract] failed: {exc}")
        import traceback

        print(traceback.format_exc())
        return None


def _run_ffmpeg(command: list[str], error_prefix: str) -> None:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if result.returncode != 0:
        raise RuntimeError(f"{error_prefix}: {result.stderr}")


def _resolve_ffmpeg_path() -> str:
    if _find_ffmpeg is not None:
        return _find_ffmpeg()

    binary_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    system_binary = shutil.which(binary_name)
    if system_binary:
        return system_binary
    raise RuntimeError("ffmpeg is not available")


def _h264_safe_dimensions(width: int, height: int) -> tuple[int, int]:
    """Round a frame canvas up to dimensions accepted by yuv420p H.264."""
    return width + (width % 2), height + (height % 2)


def _replace_first_frame_on_even_canvas(
    *,
    ffmpeg_path: str,
    video_path: str,
    cover_path: str,
    output_path: str,
    width: int,
    height: int,
    fps: float,
) -> None:
    """Pad an odd-sized source and replace its first frame in one encode."""
    output_width, output_height = _h264_safe_dimensions(width, height)
    filter_complex = (
        f"[0:v]pad={output_width}:{output_height}:0:0:color=black,setsar=1[base];"
        f"[1:v]scale={width}:{height},"
        f"pad={output_width}:{output_height}:0:0:color=black,setsar=1[cover];"
        "[base][cover]overlay=0:0:enable='eq(n,0)':eof_action=pass[v]"
    )
    _run_ffmpeg(
        [
            ffmpeg_path,
            "-y",
            "-i",
            str(video_path),
            "-loop",
            "1",
            "-framerate",
            f"{fps:.6f}",
            "-i",
            str(cover_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "-shortest",
            str(output_path),
        ],
        "ffmpeg failed to replace the cover on an odd-sized video",
    )


def replace_video_first_frame(video_path: str, cover_path: str, output_path: str | None = None) -> Optional[str]:
    """Replace the first frame of a video while preserving audio and duration."""
    temp_cover_video_path: str | None = None
    temp_rest_video_path: str | None = None
    temp_concat_path: str | None = None

    try:
        if not os.path.exists(video_path):
            print(f"[cover.replace] video not found: {video_path}")
            return None
        if not os.path.exists(cover_path):
            print(f"[cover.replace] cover not found: {cover_path}")
            return None

        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            print(f"[cover.replace] cannot open video: {video_path}")
            return None

        fps = cap.get(cv2.CAP_PROP_FPS)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()

        if width <= 0 or height <= 0:
            print(f"[cover.replace] invalid video size for: {video_path}")
            return None

        ffmpeg_path = _resolve_ffmpeg_path()
        fps_value = fps if fps and fps > 0 else 25.0
        frame_duration = 1.0 / fps_value

        if output_path is None:
            video_dir = os.path.dirname(video_path)
            video_name = os.path.splitext(os.path.basename(video_path))[0]
            output_path = os.path.join(video_dir, f"{video_name}_with_cover_temp.mp4")

        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)

        output_width, output_height = _h264_safe_dimensions(width, height)
        if (output_width, output_height) != (width, height):
            _replace_first_frame_on_even_canvas(
                ffmpeg_path=ffmpeg_path,
                video_path=video_path,
                cover_path=cover_path,
                output_path=output_path,
                width=width,
                height=height,
                fps=fps_value,
            )
            print(
                "[cover.replace] normalized odd video canvas "
                f"from {width}x{height} to {output_width}x{output_height}"
            )
            print(f"[cover.replace] wrote video with replaced first frame: {output_path}")
            return output_path

        temp_cover_video = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        temp_cover_video.close()
        temp_cover_video_path = temp_cover_video.name

        _run_ffmpeg(
            [
                ffmpeg_path,
                "-y",
                "-loop",
                "1",
                "-i",
                str(cover_path),
                "-t",
                f"{frame_duration:.6f}",
                "-vf",
                f"scale={width}:{height},setsar=1",
                "-r",
                f"{fps_value:.6f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-tune",
                "stillimage",
                "-pix_fmt",
                "yuv420p",
                "-profile:v",
                "high",
                "-level",
                "4.1",
                "-g",
                "1",
                "-keyint_min",
                "1",
                "-movflags",
                "+faststart",
                "-an",
                temp_cover_video_path,
            ],
            "ffmpeg failed to create cover clip",
        )

        temp_rest_video = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        temp_rest_video.close()
        temp_rest_video_path = temp_rest_video.name

        _run_ffmpeg(
            [
                ffmpeg_path,
                "-y",
                "-ss",
                f"{frame_duration:.6f}",
                "-i",
                str(video_path),
                "-an",
                "-c:v",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
                temp_rest_video_path,
            ],
            "ffmpeg failed to extract remaining frames",
        )

        temp_concat = tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w", encoding="utf-8")
        try:
            safe_cover_path = temp_cover_video_path.replace("'", "''")
            safe_rest_path = temp_rest_video_path.replace("'", "''")
            temp_concat.write(f"file '{safe_cover_path}'\n")
            temp_concat.write(f"file '{safe_rest_path}'\n")
        finally:
            temp_concat.close()
        temp_concat_path = temp_concat.name

        _run_ffmpeg(
            [
                ffmpeg_path,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                temp_concat_path,
                "-i",
                str(video_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a?",
                "-c:v",
                "copy",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                "-shortest",
                str(output_path),
            ],
            "ffmpeg failed to compose final video",
        )

        print(f"[cover.replace] wrote video with replaced first frame: {output_path}")
        return output_path
    except Exception as exc:
        print(f"[cover.replace] failed: {exc}")
        import traceback

        print(traceback.format_exc())
        return None
    finally:
        for temp_path in (temp_cover_video_path, temp_rest_video_path, temp_concat_path):
            if temp_path:
                Path(temp_path).unlink(missing_ok=True)


def prepare_video_with_cover(video_path: str, cover_path: str | None = None) -> tuple[str, str | None]:
    """Prepare a final publish video and cover image pair."""
    try:
        final_video = video_path
        final_cover = cover_path

        if cover_path and os.path.exists(cover_path):
            video_dir = os.path.dirname(video_path)
            video_name = os.path.splitext(os.path.basename(video_path))[0]
            output_video = os.path.join(video_dir, f"{video_name}_with_cover.mp4")
            result = replace_video_first_frame(video_path, cover_path, output_video)
            if result:
                final_video = result
                print(f"[cover.prepare] using replaced first-frame video: {final_video}")
            else:
                print("[cover.prepare] cover replacement failed, falling back to original video")

        if not final_cover:
            final_cover = extract_first_frame(final_video)

        return final_video, final_cover
    except Exception as exc:
        print(f"[cover.prepare] failed: {exc}")
        import traceback

        print(traceback.format_exc())
        return video_path, cover_path
