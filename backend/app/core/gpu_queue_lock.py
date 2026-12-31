"""Coordinate claims by the all-in-one GPU workers with engine compilation."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path


def is_gpu_queue(name: str) -> bool:
    normalized = name.strip().lower()
    return normalized.startswith("gpu") or normalized in {"subtitle", "content_safety"}


@contextmanager
def gpu_queue_lock(*, exclusive: bool):
    run_dir = os.environ.get("KB_RUN_DIR")
    if not run_dir or os.name != "posix":
        yield True
        return

    import fcntl

    with (Path(run_dir) / "kb-gpu-queue.lock").open("a") as stream:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(stream.fileno(), mode | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
