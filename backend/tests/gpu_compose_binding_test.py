from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
GPU_WORKERS = {
    "kb-ai-worker-gpu-0-1": "gpu-0-1",
    "kb-ai-worker-gpu-0-2": "gpu-0-2",
}


def _load_compose(filename: str) -> dict:
    return yaml.safe_load((REPO_ROOT / "deploy" / "legacy-compose" / filename).read_text(encoding="utf-8"))


def _reserved_devices(service: dict) -> list[dict]:
    return service["deploy"]["resources"]["reservations"]["devices"]


def test_gpu_services_are_deterministically_bound_in_both_compose_files() -> None:
    expected_devices = [
        {
            "driver": "nvidia",
            "device_ids": ["0"],
            "capabilities": ["gpu"],
        }
    ]

    for filename in ("docker-compose.server.yml", "docker-compose.release.yml"):
        services = _load_compose(filename)["services"]

        for service_name, worker_id in GPU_WORKERS.items():
            service = services[service_name]
            environment = service["environment"]

            assert service["container_name"] == service_name
            assert service["command"][4] == "gpu"
            assert service["command"][5:7] == ["--concurrency", "1"]
            assert environment["APP_WORKER_ID"] == worker_id
            assert str(environment["APP_GPU_INDEX"]) == "0"
            assert str(environment["CUDA_VISIBLE_DEVICES"]) == "0"
            assert "NVIDIA_VISIBLE_DEVICES" not in environment
            assert "gpus" not in service
            assert _reserved_devices(service) == expected_devices

        content_safety = services["kb-ai-worker-content-safety"]
        assert str(content_safety["environment"]["APP_GPU_INDEX"]) == "0"
        assert str(content_safety["environment"]["CUDA_VISIBLE_DEVICES"]) == "0"
        assert "NVIDIA_VISIBLE_DEVICES" not in content_safety["environment"]
        assert "gpus" not in content_safety
        assert _reserved_devices(content_safety) == expected_devices


def test_code_mount_overlay_tracks_renamed_gpu_services() -> None:
    services = _load_compose("docker-compose.code-mount.yml")["services"]

    assert set(GPU_WORKERS).issubset(services)
    assert "kb-ai-worker-gpu-1" not in services
    assert "kb-ai-worker-gpu-2" not in services


def test_gpu_slot_lease_default_matches_the_task_lease_in_both_deployments() -> None:
    for filename in ("docker-compose.server.yml", "docker-compose.release.yml"):
        environment = _load_compose(filename)["x-kb-ai-env"]

        assert environment["APP_TASK_LEASE_SECONDS"] == "${APP_TASK_LEASE_SECONDS:-900}"
        assert environment["APP_GPU_SLOT_LEASE_SECONDS"] == "${APP_GPU_SLOT_LEASE_SECONDS:-900}"
        assert environment["APP_GPU_SLOTS_PER_DEVICE"] == "${APP_GPU_SLOTS_PER_DEVICE:-2}"
        assert environment["APP_GPU_IDLE_RESIDUAL_ALLOWANCE_MB"] == "${APP_GPU_IDLE_RESIDUAL_ALLOWANCE_MB:-1024}"
        assert environment["APP_GPU_RELEASE_VERIFY_SAMPLES"] == "${APP_GPU_RELEASE_VERIFY_SAMPLES:-3}"
        assert environment["APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS"] == "${APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS:-0.25}"
        assert environment["APP_GPU_RELEASE_HARD_TIMEOUT_SECONDS"] == "${APP_GPU_RELEASE_HARD_TIMEOUT_SECONDS:-45}"
        assert environment["APP_GPU_WORKER_DRAINING_LEASE_SECONDS"] == "${APP_GPU_WORKER_DRAINING_LEASE_SECONDS:-15}"
        assert environment["APP_GPU_WORKER_RESTART_GRACE_SECONDS"] == "${APP_GPU_WORKER_RESTART_GRACE_SECONDS:-2}"
        assert environment["APP_LIP_SYNC_RESERVE_MB"] == "${APP_LIP_SYNC_RESERVE_MB:-4096}"
        assert environment["APP_GPU_MIN_FREE_MB"] == "${APP_GPU_MIN_FREE_MB:-3072}"
        assert environment["APP_LIP_SYNC_RESIDENCY_LEASE_SECONDS"] == "${APP_LIP_SYNC_RESIDENCY_LEASE_SECONDS:-90}"
        assert environment["CONTENT_SAFETY_DEVICE"] == "${CONTENT_SAFETY_DEVICE:-cpu}"
