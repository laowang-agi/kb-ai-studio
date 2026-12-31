from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "generate_gpu_workers.py"
SERVER_COMPOSE = REPO_ROOT / "deploy" / "legacy-compose" / "docker-compose.server.yml"


def _simulate_two_gpus() -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--base-compose",
            str(SERVER_COMPOSE),
            "--gpu-indices",
            "0,1",
            "--workers-per-gpu",
            "2",
            "--dry-run",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return yaml.safe_load(completed.stdout)


def test_simulated_two_gpu_dry_run_inherits_the_complete_server_shape() -> None:
    base = yaml.safe_load(SERVER_COMPOSE.read_text(encoding="utf-8"))
    generated = _simulate_two_gpus()

    assert generated["x-kb-ai-env"] == base["x-kb-ai-env"]
    assert generated["x-kb-ai-volumes"] == base["x-kb-ai-volumes"]
    assert generated["x-kb-ai-service"] == base["x-kb-ai-service"]

    expected_services = {
        "kb-ai-worker-gpu-0-1": ("gpu-0-1", "0"),
        "kb-ai-worker-gpu-0-2": ("gpu-0-2", "0"),
        "kb-ai-worker-gpu-1-1": ("gpu-1-1", "1"),
        "kb-ai-worker-gpu-1-2": ("gpu-1-2", "1"),
    }
    generated_gpu_services = {
        name: service
        for name, service in generated["services"].items()
        if name.startswith("kb-ai-worker-gpu-")
    }
    assert set(generated_gpu_services) == set(expected_services)
    assert {
        name: service
        for name, service in generated["services"].items()
        if not name.startswith("kb-ai-worker-gpu-")
    } == {
        name: service
        for name, service in base["services"].items()
        if not name.startswith("kb-ai-worker-gpu-")
    }

    base_environment = base["x-kb-ai-env"]
    base_service = base["x-kb-ai-service"]
    for service_name, (worker_id, gpu_index) in expected_services.items():
        service = generated_gpu_services[service_name]
        environment = service["environment"]

        assert service["container_name"] == service_name
        assert service["depends_on"] == ["kb-ai"]
        assert service["command"] == [
            "python",
            "-m",
            "app.worker",
            "--queues",
            "gpu",
            "--concurrency",
            "1",
        ]
        for inherited_key in ("build", "image", "restart", "init", "shm_size", "volumes"):
            assert service[inherited_key] == base_service[inherited_key]

        assert set(base_environment).issubset(environment)
        assert {key: environment[key] for key in base_environment} == base_environment
        assert environment["APP_TASK_EXECUTION_MODE"] == "worker"
        assert environment["APP_WORKER_ID"] == worker_id
        assert str(environment["APP_GPU_INDEX"]) == gpu_index
        assert str(environment["CUDA_VISIBLE_DEVICES"]) == "0"
        assert "NVIDIA_VISIBLE_DEVICES" not in environment
        assert "gpus" not in service
        assert service["deploy"]["resources"]["reservations"]["devices"] == [
            {
                "driver": "nvidia",
                "device_ids": [gpu_index],
                "capabilities": ["gpu"],
            }
        ]


def test_gpu_index_list_rejects_duplicates() -> None:
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--gpu-indices", "0,0", "--dry-run"],
        capture_output=True,
        text=True,
    )

    assert completed.returncode != 0
    assert "Duplicate GPU index" in completed.stderr
