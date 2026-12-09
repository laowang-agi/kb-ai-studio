#!/usr/bin/env python3
"""Provision or verify the pinned offline content-safety model pair.

This is an explicit deployment/preflight utility. Application runtime code must
load the resulting snapshot with ``local_files_only=True`` and must never call
this script or download models implicitly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.content_safety_models import (  # noqa: E402
    CONTENT_SAFETY_MODEL_SPECS,
    ContentSafetyModelSpec,
    hub_model_dir,
    resolve_hf_home,
)

ModelSpec = ContentSafetyModelSpec
MODEL_SPECS = CONTENT_SAFETY_MODEL_SPECS


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Download the pinned content-safety screening and confirmation models into the "
            "Hugging Face cache, or verify that their offline snapshots are ready."
        )
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="do not access the network; only verify the pinned cached snapshots",
    )
    parser.add_argument(
        "--runtime-check",
        action="store_true",
        help="after cache verification, load both models and run a minimal local forward pass",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one machine-readable JSON object instead of text output",
    )
    return parser.parse_args()


def configure_runtime_cache(hf_home: Path) -> None:
    """Point the production loader at the exact cache just verified."""

    os.environ["HF_HOME"] = str(hf_home)


def expected_snapshot_dir(hf_home: Path, spec: ModelSpec) -> Path:
    return hub_model_dir(hf_home / "hub", spec.model_id) / "snapshots" / spec.revision


def validate_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object")
    return value


def validate_confirmation_model_config(path: Path) -> None:
    config = validate_json_object(path)
    labels = config.get("id2label")
    if not isinstance(labels, dict):
        raise ValueError("id2label is missing or is not an object")
    normalized_labels = {str(label).strip().lower() for label in labels.values()}
    if "nsfw" not in normalized_labels:
        raise ValueError("id2label does not contain an NSFW class")


def validate_safetensors(path: Path) -> None:
    """Perform a lightweight structural check without importing model runtime code."""

    file_size = path.stat().st_size
    if file_size < 10:
        raise ValueError("file is too small to be a safetensors model")
    with path.open("rb") as handle:
        raw_header_size = handle.read(8)
        if len(raw_header_size) != 8:
            raise ValueError("missing safetensors header length")
        header_size = struct.unpack("<Q", raw_header_size)[0]
        if header_size <= 1 or header_size > file_size - 8:
            raise ValueError(f"invalid safetensors header length: {header_size}")
        raw_header = handle.read(header_size)
    try:
        header = json.loads(raw_header.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid safetensors header JSON: {exc}") from exc
    if not isinstance(header, dict):
        raise ValueError("safetensors header root must be an object")

    tensor_entries = [value for key, value in header.items() if key != "__metadata__"]
    if not tensor_entries:
        raise ValueError("safetensors header contains no tensors")
    data_size = file_size - 8 - header_size
    for entry in tensor_entries:
        if not isinstance(entry, dict):
            raise ValueError("invalid tensor metadata entry")
        offsets = entry.get("data_offsets")
        if (
            not isinstance(offsets, list)
            or len(offsets) != 2
            or not all(isinstance(offset, int) for offset in offsets)
        ):
            raise ValueError("tensor data_offsets are missing or invalid")
        start, end = offsets
        if start < 0 or end < start or end > data_size:
            raise ValueError(f"tensor data_offsets are outside model data: {offsets}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_snapshot(
    snapshot_dir: Path,
    spec: ModelSpec,
) -> tuple[bool, dict[str, dict[str, Any]], list[str]]:
    files: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    expected_hashes = dict(spec.expected_sha256)
    for filename in spec.required_files:
        path = snapshot_dir / filename
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        expected_sha256 = expected_hashes.get(filename, "")
        actual_sha256 = sha256_file(path) if exists and size > 0 else ""
        files[filename] = {
            "exists": exists,
            "size_bytes": size,
            "sha256": actual_sha256,
            "expected_sha256": expected_sha256,
        }
        if not exists:
            errors.append(f"missing required file: {filename}")
        elif size <= 0:
            errors.append(f"required file is empty: {filename}")
        elif expected_sha256 and actual_sha256 != expected_sha256:
            errors.append(
                f"SHA256 mismatch for {filename}: expected {expected_sha256}, got {actual_sha256}"
            )

    if not errors:
        validators = {
            filename: validate_json_object
            for filename in spec.required_files
            if filename.endswith(".json")
        }
        validators["model.safetensors"] = validate_safetensors
        if spec.require_nsfw_label:
            validators["config.json"] = validate_confirmation_model_config
        for filename, validator in validators.items():
            try:
                validator(snapshot_dir / filename)
            except (OSError, ValueError) as exc:
                errors.append(f"{filename}: {exc}")

    return not errors, files, errors


def provision_snapshot(hf_home: Path, spec: ModelSpec) -> str:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "huggingface_hub is required for model provisioning"
        ) from exc

    downloaded_path = snapshot_download(
        repo_id=spec.model_id,
        revision=spec.revision,
        allow_patterns=list(spec.required_files),
        cache_dir=str(hf_home / "hub"),
    )
    return str(Path(downloaded_path).resolve())


def run_runtime_check() -> dict[str, Any]:
    """Load both pinned models through production code and execute one frame."""

    import threading

    from PIL import Image

    from app.services.content_safety_service import ContentSafetyService
    from app.settings import settings

    primary_spec, confirmation_spec = MODEL_SPECS
    configured = {
        "primary_model": str(settings.CONTENT_SAFETY_MODEL or ""),
        "primary_revision": str(settings.CONTENT_SAFETY_MODEL_REVISION or ""),
        "confirmation_model": str(settings.CONTENT_SAFETY_CONFIRMATION_MODEL or ""),
        "confirmation_revision": str(settings.CONTENT_SAFETY_CONFIRMATION_REVISION or ""),
    }
    expected = {
        "primary_model": primary_spec.model_id,
        "primary_revision": primary_spec.revision,
        "confirmation_model": confirmation_spec.model_id,
        "confirmation_revision": confirmation_spec.revision,
    }
    if configured != expected:
        raise RuntimeError(
            "runtime content-safety model configuration does not match the pinned provisioner: "
            f"configured={configured} expected={expected}"
        )

    service = ContentSafetyService.__new__(ContentSafetyService)
    service._lock = threading.RLock()
    service._inference_lock = threading.RLock()
    service._model = None
    service._transform = None
    service._torch = None
    service._device = ""
    service._id2label = {}
    service._confirmation_model = None
    service._confirmation_processor = None
    service._confirmation_torch = None
    service._confirmation_device = ""
    service._confirmation_id2label = {}

    image = Image.new("RGB", (256, 256), color=(245, 245, 245))
    primary = service._predict_primary_images([image])
    confirmation = service._predict_confirmation_candidates([image], [0])
    primary_frames = primary.get("frames") or []
    confirmation_frames = confirmation.get("frames") or []
    if len(primary_frames) != 1 or len(confirmation_frames) != 1:
        raise RuntimeError("runtime forward did not return exactly one result from each model")

    return {
        "ready": True,
        "status": "ready",
        "configured": configured,
        "primary": {
            "device": service._device,
            "score": float(primary_frames[0]["score"]),
            "label": str(primary_frames[0]["label"]),
        },
        "confirmation": {
            "device": service._confirmation_device,
            "score": float(confirmation_frames[0]["score"]),
            "label": str(confirmation_frames[0]["label"]),
        },
    }


def build_result(
    *,
    mode: str,
    hf_home: Path,
    downloaded_paths: dict[str, str],
    download_errors: dict[str, str],
) -> dict[str, Any]:
    models: list[dict[str, Any]] = []
    for spec in MODEL_SPECS:
        snapshot_dir = expected_snapshot_dir(hf_home, spec)
        ready, files, errors = verify_snapshot(snapshot_dir, spec)
        download_error = download_errors.get(spec.role)
        if download_error:
            errors.insert(0, download_error)
            ready = False
        models.append(
            {
                "ready": ready,
                "status": "ready" if ready else "not_ready",
                "role": spec.role,
                "model_id": spec.model_id,
                "revision": spec.revision,
                "snapshot_dir": str(snapshot_dir),
                "downloaded_path": downloaded_paths.get(spec.role),
                "required_files": files,
                "errors": errors,
            }
        )

    ready = all(model["ready"] for model in models)
    return {
        "ready": ready,
        "status": "ready" if ready else "not_ready",
        "mode": mode,
        "hf_home": str(hf_home),
        "hub_cache_dir": str(hf_home / "hub"),
        "models": models,
    }


def emit(result: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return

    print(f"Content-safety offline models: {result['status']}")
    print(f"Mode: {result['mode']}")
    print(f"HF_HOME: {result['hf_home']}")
    for model in result["models"]:
        print(
            f"[{model['status']}] {model['role']}: {model['model_id']}@{model['revision']}"
        )
        print(f"  Snapshot: {model['snapshot_dir']}")
        for filename, info in model["required_files"].items():
            state = "ok" if info["exists"] and info["size_bytes"] > 0 else "missing"
            print(f"  {filename}: {state} ({info['size_bytes']} bytes)")
        for error in model["errors"]:
            print(f"ERROR [{model['role']}]: {error}", file=sys.stderr)
    runtime_check = result.get("runtime_check")
    if isinstance(runtime_check, dict):
        print(f"Runtime check: {runtime_check.get('status', 'unknown')}")
        if runtime_check.get("error"):
            print(f"ERROR [runtime]: {runtime_check['error']}", file=sys.stderr)


def main() -> int:
    args = parse_args()
    hf_home = resolve_hf_home()
    mode = "verify" if args.verify_only else "provision"
    downloaded_paths: dict[str, str] = {}
    download_errors: dict[str, str] = {}

    if not args.verify_only:
        for spec in MODEL_SPECS:
            try:
                downloaded_paths[spec.role] = provision_snapshot(hf_home, spec)
            except (
                Exception
            ) as exc:  # provide deterministic readiness output for deploy automation
                download_errors[spec.role] = f"model provisioning failed: {exc}"

    result = build_result(
        mode=mode,
        hf_home=hf_home,
        downloaded_paths=downloaded_paths,
        download_errors=download_errors,
    )
    if args.runtime_check:
        if result["ready"]:
            try:
                configure_runtime_cache(hf_home)
                result["runtime_check"] = run_runtime_check()
            except Exception as exc:
                result["runtime_check"] = {
                    "ready": False,
                    "status": "not_ready",
                    "error": str(exc),
                }
                result["ready"] = False
                result["status"] = "not_ready"
        else:
            result["runtime_check"] = {
                "ready": False,
                "status": "not_run",
                "error": "offline model cache verification failed",
            }
    emit(result, as_json=args.json)
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
