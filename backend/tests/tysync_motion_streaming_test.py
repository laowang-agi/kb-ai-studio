from __future__ import annotations

from queue import Queue

import numpy as np
import pytest

from libs.tysync import dh_infer_threaded


class _FakeCapture:
    instances: list["_FakeCapture"] = []
    total_frames = 0
    broken_at: int | None = None

    def __init__(self, _path: str) -> None:
        self.position = 0
        self.released = False
        self.set_calls = 0
        self.read_calls = 0
        type(self).instances.append(self)

    def isOpened(self) -> bool:
        return not self.released

    def set(self, _property: int, value: int) -> bool:
        self.position = int(value)
        self.set_calls += 1
        return True

    def read(self):
        frame_index = self.position
        if frame_index >= self.total_frames or frame_index == self.broken_at:
            return False, None
        self.position += 1
        self.read_calls += 1
        # Store the frame index in three bytes so tests can verify exact order.
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        frame[0, 0] = (
            frame_index & 0xFF,
            (frame_index >> 8) & 0xFF,
            (frame_index >> 16) & 0xFF,
        )
        return True, frame

    def release(self) -> None:
        self.released = True


def _frame_number(frame: np.ndarray) -> int:
    low, middle, high = (int(value) for value in frame[0, 0])
    return low | (middle << 8) | (high << 16)


@pytest.fixture(autouse=True)
def _reset_capture() -> None:
    _FakeCapture.instances.clear()
    _FakeCapture.total_frames = 0
    _FakeCapture.broken_at = None


def test_long_1080p_driver_is_streamed_with_a_strict_cache_bound() -> None:
    _FakeCapture.total_frames = 8_588
    frame_bytes = 1080 * 1920 * 3
    production_budget = 512 * 1024 * 1024
    assert production_budget // frame_bytes == 86

    # Small frames let the test exercise all 8,588 accesses quickly. The same
    # byte accounting is used for real 1080p ndarrays in production.
    fake_frame_bytes = 8 * 8 * 3
    cache_budget = fake_frame_bytes * 5
    reader = dh_infer_threaded.BoundedVideoFrameReader(
        "long.mp4",
        max_cache_bytes=cache_budget,
        capture_factory=_FakeCapture,
    )

    for start in range(0, _FakeCapture.total_frames, 16):
        indices = list(range(start, min(start + 16, _FakeCapture.total_frames)))
        frames = reader.get_many(indices)
        assert [_frame_number(frame) for frame in frames] == indices

    assert reader.read_count == _FakeCapture.total_frames
    assert reader.seek_count == 1
    assert reader.peak_cache_frames == 5
    assert reader.peak_cache_bytes <= cache_budget
    assert reader.cached_frame_count == 5

    capture = _FakeCapture.instances[-1]
    reader.close()
    assert capture.released is True
    assert reader.cached_frame_count == 0
    assert reader.cache_bytes == 0


def test_reverse_batches_preserve_requested_order_without_per_frame_seeks() -> None:
    _FakeCapture.total_frames = 80
    frame_bytes = 8 * 8 * 3
    reader = dh_infer_threaded.BoundedVideoFrameReader(
        "reverse.mp4",
        max_cache_bytes=frame_bytes * 4,
        capture_factory=_FakeCapture,
    )

    requested: list[int] = []
    for highest in range(79, -1, -8):
        batch = list(range(highest, max(-1, highest - 8), -1))
        requested.extend(batch)
        frames = reader.get_many(batch)
        assert [_frame_number(frame) for frame in frames] == batch

    assert requested == list(range(79, -1, -1))
    # At most one bounded forward decode/seek per reverse batch, not 80 seeks.
    assert reader.seek_count == 10
    assert reader.peak_cache_bytes <= frame_bytes * 4
    reader.close()


def test_motion_pingpong_sequence_and_random_start_are_unchanged(monkeypatch) -> None:
    _FakeCapture.total_frames = 4
    monkeypatch.setattr(dh_infer_threaded.cv2, "VideoCapture", _FakeCapture)
    monkeypatch.setattr(
        dh_infer_threaded,
        "create_continuous_sequence",
        lambda **_kwargs: [0, 1, 2, 3],
    )

    progress: list[tuple[float | None, str]] = []
    task_id = "motion-sequence-test"
    dh_infer_threaded._register_progress_callback(
        task_id,
        lambda value, message: progress.append((value, message)),
    )
    output = Queue()
    try:
        dh_infer_threaded.drivered_video_thread(
            task_id,
            output,
            "driver.mp4",
            list(range(8)),
            2,
            4,
            25,
            True,
            start_frame=1,
            pingpong_loop=True,
        )
    finally:
        dh_infer_threaded._clear_progress_callback(task_id)

    frame_numbers: list[int] = []
    while True:
        item = output.get_nowait()
        if len(item) == 3:
            assert item[0] is True
            break
        frame_numbers.extend(_frame_number(frame) for frame in item[0])

    assert frame_numbers == [1, 2, 3, 2, 1, 2, 3, 2]
    # Driver preparation reports messages only; numeric progress is emitted by
    # the downstream inference stage after frames have actually been processed.
    assert progress
    assert all(value is None for value, _message in progress)
    assert _FakeCapture.instances[-1].released is True


def test_damaged_motion_video_reports_error_and_releases_capture(monkeypatch) -> None:
    _FakeCapture.total_frames = 5
    _FakeCapture.broken_at = 3
    monkeypatch.setattr(dh_infer_threaded.cv2, "VideoCapture", _FakeCapture)
    monkeypatch.setattr(
        dh_infer_threaded,
        "create_continuous_sequence",
        lambda **_kwargs: [0, 1, 2, 3, 4],
    )
    output = Queue()

    dh_infer_threaded.drivered_video_thread(
        "damaged-video-test",
        output,
        "damaged.mp4",
        list(range(5)),
        5,
        5,
        25,
        True,
    )

    signal = output.get_nowait()
    assert signal[0] is False
    assert "frame 3" in signal[1]
    assert output.empty()
    assert _FakeCapture.instances[-1].released is True


def test_pipeline_queues_are_bounded_to_two_batches_by_default(monkeypatch) -> None:
    monkeypatch.delenv(dh_infer_threaded.MOTION_PIPELINE_QUEUE_BATCHES_ENV, raising=False)
    manager = dh_infer_threaded.ThreadPoolManager()
    monkeypatch.setattr(manager, "start_pools", lambda: None)

    task = manager.submit_task("a.wav", "driver.mp4", "out.mp4")

    queues = manager.intermediate_queues[task.task_id]
    assert queues["drivered_queue"].maxsize == 2
    assert queues["output_imgs_queue"].maxsize == 2
