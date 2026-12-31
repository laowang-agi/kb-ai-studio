from __future__ import annotations

from io import BytesIO
from queue import Empty, Queue
from pathlib import Path

import numpy as np

from libs.tysync import dh_infer_threaded


class _FakeStdin:
    def __init__(self, *, break_on_write: int | None = None) -> None:
        self.break_on_write = break_on_write
        self.write_count = 0

    def write(self, value: bytes) -> int:
        self.write_count += 1
        if self.break_on_write == self.write_count:
            raise BrokenPipeError("simulated broken pipe")
        return len(value)

    def close(self) -> None:
        return None


class _FakeProcess:
    def __init__(
        self,
        command: list[str],
        *,
        return_code: int = 0,
        break_on_write: int | None = None,
        write_playable_partial: bool = True,
    ) -> None:
        self.command = command
        self.output_path = Path(command[-1]) if command else Path("unused.partial.mp4")
        self.return_code = return_code
        self.stdin = _FakeStdin(break_on_write=break_on_write)
        self.stderr = BytesIO(b"simulated ffmpeg error")
        self.write_playable_partial = write_playable_partial
        self.killed = False

    def wait(self, timeout=None) -> int:
        if self.write_playable_partial:
            # Deliberately looks large/playable enough for the old size-only check.
            self.output_path.write_bytes(b"partial-mp4" * 200)
        return self.return_code

    def kill(self) -> None:
        self.killed = True


def _run_writer(
    monkeypatch,
    tmp_path: Path,
    queue: object,
    *,
    process: _FakeProcess | None = None,
    process_factory=None,
    expected_frames: int = 2,
    audio_duration_result: float | Exception = 99.99,
) -> tuple[bool, list[object], Path, list[Path]]:
    output_dir = tmp_path / ".tasks" / "generation-1"
    output_dir.mkdir(parents=True)
    output_path = output_dir / "metahuman_video.mp4"
    output_path.write_bytes(b"stale-task-output")
    result_queue: Queue = Queue()

    if process_factory is None:
        def process_factory(command, **_kwargs):
            assert process is not None
            process.command = command
            process.output_path = Path(command[-1])
            return process

    monkeypatch.setattr(dh_infer_threaded.subprocess, "Popen", process_factory)
    def fake_duration(**_kwargs):
        if isinstance(audio_duration_result, Exception):
            raise audio_duration_result
        return audio_duration_result

    monkeypatch.setattr(dh_infer_threaded.librosa, "get_duration", fake_duration)
    monkeypatch.setattr(dh_infer_threaded, "_log_infer_progress_bar", lambda *_args: 0)

    succeeded = dh_infer_threaded.write_video_thread(
        queue,
        str(output_dir),
        str(output_path),
        "writer-test",
        str(tmp_path / "audio.wav"),
        result_queue,
        4,
        4,
        25,
        expected_frames=expected_frames,
    )
    result = result_queue.get_nowait()
    leftovers = list(output_dir.glob("*.partial*")) + list(output_dir.glob(".*.partial*"))
    return succeeded, result, output_path, leftovers


def test_upstream_false_cannot_publish_a_playable_partial(monkeypatch, tmp_path: Path) -> None:
    source: Queue = Queue()
    source.put([0, 0, [np.zeros((4, 4, 3), dtype=np.uint8)]])
    source.put([False, "upstream inference failed", "writer-test"])
    process = _FakeProcess([], write_playable_partial=True)

    succeeded, result, output_path, leftovers = _run_writer(
        monkeypatch,
        tmp_path,
        source,
        process=process,
    )

    assert succeeded is False
    assert result[0] is False
    assert "upstream inference failed" in result[1]
    assert not output_path.exists()
    assert leftovers == []


def test_queue_timeout_fails_once_and_removes_partial(monkeypatch, tmp_path: Path) -> None:
    class _TimeoutQueue:
        def get(self, **_kwargs):
            raise Empty

    monkeypatch.setattr(dh_infer_threaded, "_video_writer_queue_timeout_seconds", lambda: 1)
    process = _FakeProcess([], write_playable_partial=True)

    succeeded, result, output_path, leftovers = _run_writer(
        monkeypatch,
        tmp_path,
        _TimeoutQueue(),
        process=process,
    )

    assert succeeded is False
    assert result[0] is False
    assert "超时" in result[1]
    assert not output_path.exists()
    assert leftovers == []


def test_broken_pipe_and_nonzero_ffmpeg_never_publish(monkeypatch, tmp_path: Path) -> None:
    source: Queue = Queue()
    source.put([0, 0, [np.zeros((4, 4, 3), dtype=np.uint8)]])
    source.put([True, "success", "writer-test"])
    process = _FakeProcess([], break_on_write=1, return_code=7, write_playable_partial=True)

    succeeded, result, output_path, leftovers = _run_writer(
        monkeypatch,
        tmp_path,
        source,
        process=process,
        expected_frames=1,
        audio_duration_result=RuntimeError("duration probe must not run"),
    )

    assert succeeded is False
    assert result[0] is False
    assert "管道" in result[1]
    assert not output_path.exists()
    assert leftovers == []


def test_ffmpeg_nonzero_after_all_frames_never_publish(monkeypatch, tmp_path: Path) -> None:
    source: Queue = Queue()
    source.put([0, 0, [np.zeros((4, 4, 3), dtype=np.uint8)]])
    source.put([True, "success", "writer-test"])
    process = _FakeProcess([], return_code=9, write_playable_partial=True)

    succeeded, result, output_path, leftovers = _run_writer(
        monkeypatch,
        tmp_path,
        source,
        process=process,
        expected_frames=1,
    )

    assert succeeded is False
    assert result[0] is False
    assert "退出码 9" in result[1]
    assert not output_path.exists()
    assert leftovers == []


def test_authoritative_feature_count_avoids_duration_rounding_false_failure(
    monkeypatch,
    tmp_path: Path,
) -> None:
    source: Queue = Queue()
    source.put([0, 0, [np.zeros((4, 4, 3), dtype=np.uint8)]])
    source.put([True, "success", "writer-test"])
    process = _FakeProcess([], return_code=0, write_playable_partial=True)
    validated: list[int] = []
    monkeypatch.setattr(
        dh_infer_threaded,
        "_validate_staged_video",
        lambda _path, *, expected_frames, **_kwargs: (
            validated.append(expected_frames) or True,
            "",
        ),
    )

    succeeded, result, output_path, leftovers = _run_writer(
        monkeypatch,
        tmp_path,
        source,
        process=process,
        expected_frames=1,
    )

    assert succeeded is True
    assert result == [True, str(output_path)]
    assert validated == [1]
    assert output_path.is_file()
    assert leftovers == []
