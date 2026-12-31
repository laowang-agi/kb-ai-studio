from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = REPO_ROOT / "deploy" / "legacy-compose" / "docker-compose.gpu-engine-paths.example.yml"


def test_sm89_engine_override_covers_every_worker_on_physical_gpu_1() -> None:
    document = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    expected_environment = {
        "LIP_SYNC_TRT_ENGINE_PATH": "/app/backend/models/sm89/dinet_v1_from_dlp_fp16.engine",
        "LIP_SYNC_TRT_METADATA_PATH": "/app/backend/models/sm89/dinet_v1_from_dlp.metadata.npz",
        "SUPER_RES_TRT_ENGINE_PATH": "/app/backend/models/sm89/GNv1.4_fp32.engine",
        "LIP_SYNC_TRT_STRICT": "true",
        "SUPER_RES_TRT_STRICT": "true",
    }

    assert document["x-sm89-trt-env"] == expected_environment
    assert set(document["services"]) == {
        "kb-ai-worker-gpu-1-1",
        "kb-ai-worker-gpu-1-2",
    }
    for service in document["services"].values():
        assert service == {"environment": expected_environment}
