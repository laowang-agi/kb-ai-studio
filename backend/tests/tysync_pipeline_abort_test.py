from __future__ import annotations

import io
import os
import time
from pathlib import Path
from queue import Full
from types import SimpleNamespace

import numpy as np

from libs.tysync import dh_infer_threaded


class _FakeStdin:
    def __init__(self, *, broken: bool) -> None:
        self.broken = broken

    def write(self, value: bytes) -> int:
        if self.broken:
            raise BrokenPipeError("simulated ffmpeg exit")
        return len(value)

    def close(self) -> None:
        return None


class _FakeFfmpegProcess:
    def __init__(self, command: list[str], *, broken: bool) -> None:
        self.stdin = _FakeStdin(broken=broken)
        self.stderr = io.BytesIO(b"simulated ffmpeg failure" if broken else b"")
        self.return_code = 1 if broken else 0
        # The successful fake needs a private staging artifact for os.replace.
        Path(command[-1]).touch()

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return self.return_code

    def kill(self) -> None:
        self.return_code = -9


def _dispatch(manager: dh_infer_threaded.ThreadPoolManager, task) -> None:
    task.driver_submitted = True
    task.transfer_submitted = True
    task.writer_submitted = True
    manager.driver_task_queue.put(task)
    manager.transfer_task_queue.put(task)
    manager.writer_task_queue.put(task)


class _LoopingCapture:
    def __init__(self, _path: str) -> None:
        self.opened = True

    def isOpened(self) -> bool:
        return self.opened

    def read(self):
        return True, np.zeros((2, 2, 3), dtype=np.uint8)

    def set(self, _property: int, _value: int) -> bool:
        return True

    def release(self) -> None:
        self.opened = False


def _fast_driver(
    code,
    drivered_queue,
    _drivered_path,
    audio_features,
    _batch_size,
    _total_video_frames,
    _fps,
    _use_action_generalization,
    **kwargs,
) -> None:
    abort_event = kwargs["abort_event"]
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    dh_infer_threaded._abortable_queue_put(
        drivered_queue,
        [[frame], [audio_features[0]], code, 1, 1],
        abort_event,
        timeout=2,
    )
    dh_infer_threaded._abortable_queue_put(
        drivered_queue,
        [True, "success", code],
        abort_event,
        timeout=2,
    )


def _fast_transfer(drivered_queue, output_queue, *_args, **kwargs) -> None:
    abort_event = kwargs["abort_event"]
    while True:
        value = dh_infer_threaded._abortable_queue_get(
            drivered_queue,
            abort_event,
            timeout=2,
        )
        if isinstance(value[0], bool):
            dh_infer_threaded._abortable_queue_put(
                output_queue,
                [True, "success", value[2]],
                abort_event,
                timeout=2,
            )
            return
        dh_infer_threaded._abortable_queue_put(
            output_queue,
            [0, 0, value[0]],
            abort_event,
            timeout=2,
        )


def _configure_task(task, *, frames: int = 1) -> None:
    task.width = task.height = 2
    task.fps = 25
    task.total_frames = frames
    task.driver_total_frames = 2
    task.driver_fps = 25
    task.audio_features = list(range(frames))


def _assert_task_stages_stopped(task, *, timeout: float = 1.0) -> None:
    assert task.abort_event.wait(timeout=timeout)
    assert task.driver_done_event.wait(timeout=timeout)
    assert task.transfer_done_event.wait(timeout=timeout)
    assert task.writer_done_event.wait(timeout=timeout)


def _assert_next_task_runs(
    manager: dh_infer_threaded.ThreadPoolManager,
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(dh_infer_threaded, "drivered_video_thread", _fast_driver)
    monkeypatch.setattr(dh_infer_threaded, "audio_transfer_thread", _fast_transfer)

    completed = manager.submit_task(
        "audio.wav",
        "driver.mp4",
        str(tmp_path / f"completed-{time.monotonic_ns()}.mp4"),
    )
    _configure_task(completed)
    _dispatch(manager, completed)

    completed_result = manager.result_queues[completed.task_id].get(timeout=3)
    assert completed_result == [True, completed.output_file]
    assert completed.driver_done_event.wait(timeout=1)
    assert completed.transfer_done_event.wait(timeout=1)
    assert completed.writer_done_event.wait(timeout=1)
    assert not completed.abort_event.is_set()
    assert os.path.isfile(completed_result[1])
    manager._cleanup_task_resources(completed.task_id)


def test_broken_writer_aborts_blocked_stages_and_next_task_runs(monkeypatch, tmp_path) -> None:
    ffmpeg_attempt = 0

    def fake_popen(command, **_kwargs):
        nonlocal ffmpeg_attempt
        ffmpeg_attempt += 1
        return _FakeFfmpegProcess(command, broken=ffmpeg_attempt == 1)

    def fake_driver(
        code,
        drivered_queue,
        _drivered_path,
        audio_features,
        _batch_size,
        _total_video_frames,
        _fps,
        _use_action_generalization,
        **kwargs,
    ):
        abort_event = kwargs["abort_event"]
        try:
            for frame_id, feature in enumerate(audio_features, start=1):
                frame = np.zeros((2, 2, 3), dtype=np.uint8)
                dh_infer_threaded._abortable_queue_put(
                    drivered_queue,
                    [[frame], [feature], code, 1, frame_id],
                    abort_event,
                    timeout=30,
                )
            dh_infer_threaded._abortable_queue_put(
                drivered_queue,
                [True, "success", code],
                abort_event,
                timeout=30,
            )
        except dh_infer_threaded.PipelineAborted:
            return

    def fake_transfer(drivered_queue, output_queue, *_args, **kwargs):
        abort_event = kwargs["abort_event"]
        try:
            while True:
                value = dh_infer_threaded._abortable_queue_get(drivered_queue, abort_event)
                if isinstance(value[0], bool):
                    dh_infer_threaded._abortable_queue_put(
                        output_queue,
                        [True, "success", value[2]],
                        abort_event,
                        timeout=30,
                    )
                    return
                dh_infer_threaded._abortable_queue_put(
                    output_queue,
                    [0, 0, value[0]],
                    abort_event,
                    timeout=30,
                )
        except dh_infer_threaded.PipelineAborted:
            return

    monkeypatch.setattr(dh_infer_threaded.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(dh_infer_threaded, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(dh_infer_threaded, "_validate_staged_video", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(dh_infer_threaded, "drivered_video_thread", fake_driver)
    monkeypatch.setattr(dh_infer_threaded, "audio_transfer_thread", fake_transfer)

    manager = dh_infer_threaded.ThreadPoolManager()
    failed = manager.submit_task("audio.wav", "driver.mp4", str(tmp_path / "failed.mp4"))
    failed.width = failed.height = 2
    failed.fps = 25
    failed.total_frames = 200
    failed.audio_features = list(range(failed.total_frames))
    _dispatch(manager, failed)

    started = time.monotonic()
    failed_result = manager.result_queues[failed.task_id].get(timeout=3)
    assert failed_result[0] is False
    assert "FFmpeg 视频管道异常中断" in failed_result[1]
    assert failed.abort_event.wait(timeout=0.5)
    assert failed.driver_done_event.wait(timeout=1)
    assert failed.transfer_done_event.wait(timeout=1)
    assert failed.writer_done_event.wait(timeout=1)
    assert time.monotonic() - started < 2

    # Cleanup cannot race the stage wrappers and must be idempotent/KeyError-free.
    manager._cleanup_task_resources(failed.task_id)
    manager._cleanup_task_resources(failed.task_id)
    assert failed.task_id not in manager.intermediate_queues

    completed = manager.submit_task("audio.wav", "driver.mp4", str(tmp_path / "completed.mp4"))
    completed.width = completed.height = 2
    completed.fps = 25
    completed.total_frames = 2
    completed.audio_features = [1, 2]
    _dispatch(manager, completed)

    completed_result = manager.result_queues[completed.task_id].get(timeout=3)
    assert completed_result == [True, str(tmp_path / "completed.mp4")]
    assert completed.driver_done_event.wait(timeout=1)
    assert completed.transfer_done_event.wait(timeout=1)
    assert completed.writer_done_event.wait(timeout=1)
    assert not completed.abort_event.is_set()
    assert os.path.isfile(completed_result[1])

    manager._cleanup_task_resources(completed.task_id)
    manager.shutdown()


def test_driver_queue_full_aborts_writer_wait_and_releases_pool(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        dh_infer_threaded.subprocess,
        "Popen",
        lambda command, **_kwargs: _FakeFfmpegProcess(command, broken=False),
    )
    monkeypatch.setattr(dh_infer_threaded, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(dh_infer_threaded, "_validate_staged_video", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(dh_infer_threaded.cv2, "VideoCapture", _LoopingCapture)
    monkeypatch.setattr(
        dh_infer_threaded,
        "global_digital_human_model",
        SimpleNamespace(use_enhanced_blend=False),
    )
    monkeypatch.setattr(dh_infer_threaded, "get_progress_bar", lambda *_a, **_k: None)

    manager = dh_infer_threaded.ThreadPoolManager()
    failed = manager.submit_task(
        "audio.wav",
        "driver.mp4",
        str(tmp_path / "driver-queue-full.mp4"),
    )
    _configure_task(failed)
    driver_queue = manager.intermediate_queues[failed.task_id]["drivered_queue"]
    original_put = dh_infer_threaded._abortable_queue_put

    def force_driver_queue_full(target_queue, value, abort_event, *, timeout=None):
        if target_queue is driver_queue and isinstance(value, list) and len(value) == 5:
            raise Full
        return original_put(target_queue, value, abort_event, timeout=timeout)

    monkeypatch.setattr(dh_infer_threaded, "_abortable_queue_put", force_driver_queue_full)

    started = time.monotonic()
    _dispatch(manager, failed)
    failed_result = manager.result_queues[failed.task_id].get(timeout=3)
    assert failed_result[0] is False
    assert "Driver queue full" in failed_result[1]
    _assert_task_stages_stopped(failed)
    assert time.monotonic() - started < 2
    assert all(thread.is_alive() for thread in (
        manager.driver_threads + manager.transfer_threads + manager.writer_threads
    ))

    manager._cleanup_task_resources(failed.task_id)
    _assert_next_task_runs(manager, monkeypatch, tmp_path)
    manager.shutdown()


def test_output_queue_full_aborts_writer_wait_and_releases_pool(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        dh_infer_threaded.subprocess,
        "Popen",
        lambda command, **_kwargs: _FakeFfmpegProcess(command, broken=False),
    )
    monkeypatch.setattr(dh_infer_threaded, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(dh_infer_threaded, "_validate_staged_video", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(
        dh_infer_threaded,
        "global_digital_human_model",
        SimpleNamespace(use_enhanced_blend=False),
    )
    monkeypatch.setattr(dh_infer_threaded, "get_progress_bar", lambda *_a, **_k: None)

    def signal_only_driver(code, drivered_queue, *_args, **kwargs):
        dh_infer_threaded._abortable_queue_put(
            drivered_queue,
            [True, "success", code],
            kwargs["abort_event"],
            timeout=2,
        )

    monkeypatch.setattr(dh_infer_threaded, "drivered_video_thread", signal_only_driver)

    manager = dh_infer_threaded.ThreadPoolManager()
    failed = manager.submit_task(
        "audio.wav",
        "driver.mp4",
        str(tmp_path / "output-queue-full.mp4"),
    )
    _configure_task(failed)
    output_queue = manager.intermediate_queues[failed.task_id]["output_imgs_queue"]
    original_put = dh_infer_threaded._abortable_queue_put

    def force_output_queue_full(target_queue, value, abort_event, *, timeout=None):
        if target_queue is output_queue:
            raise Full
        return original_put(target_queue, value, abort_event, timeout=timeout)

    monkeypatch.setattr(dh_infer_threaded, "_abortable_queue_put", force_output_queue_full)

    started = time.monotonic()
    _dispatch(manager, failed)
    failed_result = manager.result_queues[failed.task_id].get(timeout=3)
    assert failed_result[0] is False
    assert "Output frame queue is full" in failed_result[1]
    _assert_task_stages_stopped(failed)
    assert time.monotonic() - started < 2
    assert all(thread.is_alive() for thread in (
        manager.driver_threads + manager.transfer_threads + manager.writer_threads
    ))

    manager._cleanup_task_resources(failed.task_id)
    _assert_next_task_runs(manager, monkeypatch, tmp_path)
    manager.shutdown()
