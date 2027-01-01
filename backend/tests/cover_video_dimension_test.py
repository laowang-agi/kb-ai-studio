from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from social_upload.su_utils import cover_utils


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (941, 1672, (942, 1672)),
        (1080, 1921, (1080, 1922)),
        (941, 1671, (942, 1672)),
        (1080, 1920, (1080, 1920)),
    ],
)
def test_h264_safe_dimensions_round_up_only_odd_edges(width, height, expected):
    assert cover_utils._h264_safe_dimensions(width, height) == expected


class _FakeVideoCapture:
    def __init__(self, width: int, height: int, fps: float = 25.0):
        self.width = width
        self.height = height
        self.fps = fps

    def isOpened(self) -> bool:
        return True

    def get(self, prop: int) -> float:
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return float(self.width)
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return float(self.height)
        if prop == cv2.CAP_PROP_FPS:
            return self.fps
        return 0.0

    def release(self) -> None:
        return None


@pytest.mark.parametrize(
    ("width", "height", "output_width", "output_height"),
    [
        (941, 1672, 942, 1672),
        (1080, 1921, 1080, 1922),
        (941, 1671, 942, 1672),
    ],
)
def test_odd_video_uses_one_normalized_encode(
    tmp_path,
    monkeypatch,
    width,
    height,
    output_width,
    output_height,
):
    source = tmp_path / "source.mp4"
    cover = tmp_path / "cover.png"
    output = tmp_path / "output.mp4"
    source.write_bytes(b"video")
    cover.write_bytes(b"image")
    commands: list[list[str]] = []

    monkeypatch.setattr(cv2, "VideoCapture", lambda _: _FakeVideoCapture(width, height))
    monkeypatch.setattr(cover_utils, "_resolve_ffmpeg_path", lambda: "ffmpeg")

    def fake_run(command: list[str], _error_prefix: str) -> None:
        commands.append(command)
        Path(command[-1]).write_bytes(b"encoded")

    monkeypatch.setattr(cover_utils, "_run_ffmpeg", fake_run)
    monkeypatch.setattr(
        cover_utils.tempfile,
        "NamedTemporaryFile",
        lambda *args, **kwargs: pytest.fail("odd-size path must not use mismatched concat clips"),
    )

    result = cover_utils.replace_video_first_frame(str(source), str(cover), str(output))

    assert result == str(output)
    assert output.read_bytes() == b"encoded"
    assert len(commands) == 1
    command = commands[0]
    filter_complex = command[command.index("-filter_complex") + 1]
    assert f"[0:v]pad={output_width}:{output_height}:0:0:color=black" in filter_complex
    assert (
        f"[1:v]scale={width}:{height},"
        f"pad={output_width}:{output_height}:0:0:color=black,setsar=1[cover]"
    ) in filter_complex
    assert "overlay=0:0:enable='eq(n,0)':shortest=1[v]" in filter_complex
    assert command[command.index("-pix_fmt") + 1] == "yuv420p"
    assert command[command.index("-c:a") + 1] == "copy"
    assert "-shortest" not in command


def test_even_video_uses_single_pass_exact_frame_overlay_without_audio_truncation(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    cover = tmp_path / "cover.png"
    output = tmp_path / "output.mp4"
    source.write_bytes(b"video")
    cover.write_bytes(b"image")
    commands: list[list[str]] = []

    monkeypatch.setattr(cv2, "VideoCapture", lambda _: _FakeVideoCapture(1080, 1920, fps=24.0))
    monkeypatch.setattr(cover_utils, "_resolve_ffmpeg_path", lambda: "ffmpeg")

    def fake_run(command: list[str], _error_prefix: str) -> None:
        commands.append(command)
        Path(command[-1]).write_bytes(b"encoded")

    monkeypatch.setattr(cover_utils, "_run_ffmpeg", fake_run)

    result = cover_utils.replace_video_first_frame(str(source), str(cover), str(output))

    assert result == str(output)
    assert len(commands) == 1
    command = commands[0]
    filter_complex = command[command.index("-filter_complex") + 1]
    assert "[0:v]setsar=1[base]" in filter_complex
    assert "[1:v]scale=1080:1920,setsar=1[cover]" in filter_complex
    assert "overlay=0:0:enable='eq(n,0)':shortest=1[v]" in filter_complex
    assert command[command.index("-c:a") + 1] == "copy"
    assert "-shortest" not in command


def test_real_ffmpeg_replaces_odd_first_frame_and_preserves_audio(tmp_path, monkeypatch):
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if not ffmpeg_path or not ffprobe_path:
        pytest.skip("ffmpeg and ffprobe are required for the cover integration test")

    source = tmp_path / "source-odd.mp4"
    cover = tmp_path / "cover-odd.png"
    output = tmp_path / "output-even.mp4"
    generation = subprocess.run(
        [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=96x168:r=25:d=0.4,format=yuv444p,crop=95:168:0:0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=0.4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv444p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if generation.returncode != 0:
        pytest.skip(f"local ffmpeg cannot create the odd-size fixture: {generation.stderr}")

    assert cv2.imwrite(str(cover), np.full((168, 95, 3), (0, 0, 255), dtype=np.uint8))
    monkeypatch.setattr(cover_utils, "_resolve_ffmpeg_path", lambda: ffmpeg_path)

    assert cover_utils.replace_video_first_frame(str(source), str(cover), str(output)) == str(output)

    probe = subprocess.run(
        [
            ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,pix_fmt,duration",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    metadata = json.loads(probe.stdout)
    video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    assert (video_stream["width"], video_stream["height"]) == (96, 168)
    assert video_stream["pix_fmt"] == "yuv420p"
    assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
    assert abs(float(metadata["format"]["duration"]) - 0.4) <= 0.08

    capture = cv2.VideoCapture(str(output))
    first_ok, first_frame = capture.read()
    second_ok, second_frame = capture.read()
    capture.release()
    assert first_ok and second_ok
    first_pixel = first_frame[80, 40]
    second_pixel = second_frame[80, 40]
    assert int(first_pixel[2]) > int(first_pixel[0]) + 80
    assert int(second_pixel[0]) > int(second_pixel[2]) + 80


def test_real_ffmpeg_24fps_even_video_replaces_frame0_without_extra_head_or_dropped_tail(
    tmp_path,
    monkeypatch,
):
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        pytest.skip("ffmpeg is required for the cover integration test")

    import hashlib

    f0 = tmp_path / "f0.mp4"
    fmid = tmp_path / "fmid.mp4"
    ftail = tmp_path / "ftail.mp4"
    source = tmp_path / "source_24fps.mp4"
    cover1 = tmp_path / "cover1.png"
    cover2 = tmp_path / "cover2.png"
    out1 = tmp_path / "out1.mp4"
    out2 = tmp_path / "out2.mp4"

    for out_clip, color, frames in (
        (f0, "blue", "1"),
        (fmid, "green", "67"),
        (ftail, "yellow", "4"),
    ):
        subprocess.run(
            [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=320x480:r=24:d=4",
                "-frames:v",
                frames,
                str(out_clip),
            ],
            check=True,
        )

    # Audio is intentionally 4 frames (4/24s) shorter than the 72-frame video
    subprocess.run(
        [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(f0),
            "-i",
            str(fmid),
            "-i",
            str(ftail),
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2.833333",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "3:a",
            "-c:v",
            "libx264",
            "-g",
            "48",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
    )

    assert cv2.imwrite(str(cover1), np.full((480, 320, 3), (0, 0, 255), dtype=np.uint8))
    assert cv2.imwrite(str(cover2), np.full((480, 320, 3), (255, 0, 255), dtype=np.uint8))
    monkeypatch.setattr(cover_utils, "_resolve_ffmpeg_path", lambda: ffmpeg_path)

    assert cover_utils.replace_video_first_frame(str(source), str(cover1), str(out1)) == str(out1)
    assert cover_utils.replace_video_first_frame(str(source), str(cover2), str(out2)) == str(out2)

    src_audio = subprocess.check_output(
        [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:a:0", "-c:a", "copy", "-f", "adts", "-"]
    )

    for out_path, expected_r, expected_b in ((out1, 200, 50), (out2, 200, 200)):
        cap = cv2.VideoCapture(str(out_path))
        frames = []
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frames.append(frame[40, 40].copy())
        cap.release()

        assert len(frames) == 72, f"Expected exact 72 frames, got {len(frames)}"
        # Frame 0 is the cover (NOT original blue)
        assert int(frames[0][2]) >= expected_r
        if expected_b < 100:
            assert int(frames[0][0]) <= expected_b
        else:
            assert int(frames[0][0]) >= expected_b
        # Frame 1 is immediately green (zero leftover original blue frame 0!)
        assert int(frames[1][1]) > 100 and int(frames[1][0]) < 60 and int(frames[1][2]) < 60
        # Last 4 frames (68..71) are all yellow (B < 60, G > 180, R > 180)
        for idx in (68, 69, 70, 71):
            b, g, r = [int(v) for v in frames[idx]]
            assert g > 180 and r > 180 and b < 60, f"Tail frame {idx} corrupted/dropped: BGR={(b, g, r)}"

        out_audio = subprocess.check_output(
            [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-i", str(out_path), "-map", "0:a:0", "-c:a", "copy", "-f", "adts", "-"]
        )
        assert hashlib.sha256(out_audio).hexdigest() == hashlib.sha256(src_audio).hexdigest()
