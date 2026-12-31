from __future__ import annotations

import pytest

from app.services import gpu_resource_manager
from libs.tysync import dh_infer_threaded


class _StuckThread:
    name = "stuck-tysync-worker"

    def join(self, timeout=None) -> None:
        assert timeout == 10

    def is_alive(self) -> bool:
        return True


def test_thread_pool_shutdown_does_not_hide_stuck_threads() -> None:
    manager = dh_infer_threaded.ThreadPoolManager()
    stuck = _StuckThread()
    manager.driver_threads = [stuck]
    manager.driver_threads_running = True

    with pytest.raises(RuntimeError, match="stuck-tysync-worker"):
        manager.shutdown()

    assert manager.driver_threads == [stuck]
    assert manager.driver_threads_running is True


def test_real_tysync_release_failure_preserves_runtime_and_forces_worker_exit(
    monkeypatch,
) -> None:
    manager = dh_infer_threaded.ThreadPoolManager()
    manager.driver_threads = [_StuckThread()]
    manager.driver_threads_running = True
    touched: list[str] = []
    monkeypatch.setattr(dh_infer_threaded.ThreadPoolManager, "_instance", manager)
    monkeypatch.setattr(dh_infer_threaded, "models_loaded", True)
    monkeypatch.setattr(
        gpu_resource_manager,
        "_touch_lip_sync_residency",
        lambda worker_id="": touched.append(worker_id) or True,
    )
    monkeypatch.setattr(gpu_resource_manager, "_collect_and_clear_cache", lambda: None)

    with pytest.raises(gpu_resource_manager.GpuModelReleaseError):
        gpu_resource_manager.release_lip_sync_models("gpu-0-1:1")

    assert dh_infer_threaded.ThreadPoolManager._instance is manager
    assert dh_infer_threaded.models_loaded is True
    assert touched == ["gpu-0-1:1"]
