from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

import huggingface_hub
import pytest

from app.content_safety_models import CONTENT_SAFETY_MODEL_SPECS
from app.services.content_safety_service import ContentSafetyService
from app.settings import settings
from scripts import cache_content_safety_models as cache_models


def _write_minimal_safetensors(path: Path) -> None:
    header = json.dumps(
        {"weight": {"dtype": "U8", "shape": [1], "data_offsets": [0, 1]}},
        separators=(",", ":"),
    ).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\x00")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_verify_snapshot_requires_exact_pinned_file_hashes(tmp_path: Path) -> None:
    snapshot_dir = tmp_path / "snapshot"
    snapshot_dir.mkdir()
    config_path = snapshot_dir / "config.json"
    model_path = snapshot_dir / "model.safetensors"
    config_path.write_text('{"architecture":"test"}', encoding="utf-8")
    _write_minimal_safetensors(model_path)
    spec = cache_models.ModelSpec(
        role="test",
        model_id="owner/model",
        revision="pinned-revision",
        required_files=("config.json", "model.safetensors"),
        expected_sha256=(
            ("config.json", _sha256(config_path)),
            ("model.safetensors", _sha256(model_path)),
        ),
    )

    ready, files, errors = cache_models.verify_snapshot(snapshot_dir, spec)
    assert ready is True
    assert errors == []
    assert files["model.safetensors"]["sha256"] == _sha256(model_path)

    model_path.write_bytes(model_path.read_bytes() + b"tampered")
    ready, _files, errors = cache_models.verify_snapshot(snapshot_dir, spec)
    assert ready is False
    assert any("SHA256 mismatch" in error for error in errors)


def test_provision_snapshot_pins_revision_and_download_allowlist(
    monkeypatch,
    tmp_path: Path,
) -> None:
    calls: list[dict[str, object]] = []
    downloaded = tmp_path / "downloaded"

    def fake_snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(downloaded)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    spec = cache_models.MODEL_SPECS[1]

    result = cache_models.provision_snapshot(tmp_path, spec)

    assert result == str(downloaded.resolve())
    assert calls == [
        {
            "repo_id": spec.model_id,
            "revision": spec.revision,
            "allow_patterns": list(spec.required_files),
            "cache_dir": str(tmp_path / "hub"),
        }
    ]


def test_provisioner_and_runtime_share_one_pinned_model_spec_source() -> None:
    assert cache_models.MODEL_SPECS is CONTENT_SAFETY_MODEL_SPECS
    primary, confirmation = CONTENT_SAFETY_MODEL_SPECS
    assert settings.CONTENT_SAFETY_MODEL == primary.model_id
    assert settings.CONTENT_SAFETY_MODEL_REVISION == primary.revision
    assert settings.CONTENT_SAFETY_CONFIRMATION_MODEL == confirmation.model_id
    assert settings.CONTENT_SAFETY_CONFIRMATION_REVISION == confirmation.revision

    repo_root = Path(__file__).resolve().parents[2]
    deployment_files = (
        repo_root / "backend" / ".env.example",
        repo_root / "deploy" / "legacy-compose" / "docker-compose.server.yml",
        repo_root / "deploy" / "legacy-compose" / "docker-compose.release.yml",
    )
    for path in deployment_files:
        text = path.read_text(encoding="utf-8")
        for spec in CONTENT_SAFETY_MODEL_SPECS:
            assert spec.model_id in text
            assert spec.revision in text


def test_runtime_check_uses_production_loaders_and_rejects_config_drift(monkeypatch) -> None:
    monkeypatch.setattr(
        ContentSafetyService,
        "_predict_primary_images",
        lambda self, frames: {
            "frames": [{"frame_index": 0, "score": 0.01, "label": "low", "scores": {"low": 0.99}}]
        },
    )
    monkeypatch.setattr(
        ContentSafetyService,
        "_predict_confirmation_candidates",
        lambda self, frames, indexes: {
            "frames": [
                {
                    "frame_index": 0,
                    "score": 0.01,
                    "label": "normal",
                    "scores": {"normal": 0.99, "nsfw": 0.01},
                }
            ]
        },
    )

    result = cache_models.run_runtime_check()
    assert result["ready"] is True
    assert result["primary"]["score"] == pytest.approx(0.01)
    assert result["confirmation"]["score"] == pytest.approx(0.01)

    monkeypatch.setattr(settings, "CONTENT_SAFETY_CONFIRMATION_REVISION", "unpinned")
    with pytest.raises(RuntimeError, match="does not match the pinned provisioner"):
        cache_models.run_runtime_check()


def test_runtime_preflight_script_is_available_in_release_and_code_mounts() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    dockerfile = (repo_root / "deploy" / "legacy-compose" / "Dockerfile.app").read_text(encoding="utf-8")
    code_mount = (repo_root / "deploy" / "legacy-compose" / "docker-compose.code-mount.yml").read_text(encoding="utf-8")
    assert "COPY backend/scripts /app/backend/scripts" in dockerfile
    assert "backend/scripts:/app/backend/scripts" in code_mount


def test_runtime_check_uses_the_exact_cache_path_that_was_verified(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("HF_HOME", raising=False)
    transformers_cache = tmp_path / "hf" / "transformers"
    monkeypatch.setenv("TRANSFORMERS_CACHE", str(transformers_cache))

    resolved = cache_models.resolve_hf_home()
    assert resolved == (tmp_path / "hf").resolve()

    cache_models.configure_runtime_cache(resolved)
    assert Path(os.environ["HF_HOME"]) == resolved


def test_default_cache_path_is_used_when_cache_environment_is_absent(monkeypatch) -> None:
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("TRANSFORMERS_CACHE", raising=False)

    resolved = cache_models.resolve_hf_home()
    expected = (Path.home() / ".cache" / "huggingface").resolve()

    assert resolved == expected
    cache_models.configure_runtime_cache(resolved)
    assert Path(os.environ["HF_HOME"]) == expected
