"""Pinned local model specifications for the content-safety pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ContentSafetyModelSpec:
    role: str
    model_id: str
    revision: str
    required_files: tuple[str, ...]
    expected_sha256: tuple[tuple[str, str], ...]
    require_nsfw_label: bool = False


PRIMARY_CONTENT_SAFETY_MODEL = ContentSafetyModelSpec(
    role="primary_screening",
    model_id="Freepik/nsfw_image_detector",
    revision="15b85477e4fd2000db76ae9aae0f89a72f95e2e3",
    required_files=("config.json", "model.safetensors"),
    expected_sha256=(
        ("config.json", "39f53e86cc4868e0e11396b523c906f376621f54c1025ffc9ee2ee840542a41b"),
        ("model.safetensors", "024a9d4818fae2656403bf626c9f8c9e7789c2da274749fbebb1060d8fdaa7ab"),
    ),
)

CONFIRMATION_CONTENT_SAFETY_MODEL = ContentSafetyModelSpec(
    role="confirmation",
    model_id="Falconsai/nsfw_image_detection",
    revision="04367978d3474804ab1a00a9bd6548b741764069",
    required_files=("config.json", "preprocessor_config.json", "model.safetensors"),
    expected_sha256=(
        ("config.json", "cd8c0a19566f199b5c64da402f1d6a9daf80d094fe6536befb060a2cc59449c2"),
        (
            "preprocessor_config.json",
            "a34861a24e781942424ad790b82bc99348404a2e64ea882de88c40905851698d",
        ),
        ("model.safetensors", "97b2ce64ec146884b37f98ee7944ca4891aa72f6827dc0cb10684a1cbecd5830"),
    ),
    require_nsfw_label=True,
)

CONTENT_SAFETY_MODEL_SPECS = (
    PRIMARY_CONTENT_SAFETY_MODEL,
    CONFIRMATION_CONTENT_SAFETY_MODEL,
)


def resolve_hf_home() -> Path:
    configured = os.environ.get("HF_HOME", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    transformers_cache = os.environ.get("TRANSFORMERS_CACHE", "").strip()
    if transformers_cache:
        root = Path(transformers_cache).expanduser().resolve()
        return root.parent if root.name.lower() == "transformers" else root
    return (Path.home() / ".cache" / "huggingface").resolve()


def hub_model_dir(hub_dir: Path, model_id: str) -> Path:
    return hub_dir / ("models--" + model_id.replace("/", "--"))


def missing_snapshot_files(hub_dir: Path, spec: ContentSafetyModelSpec) -> list[str]:
    snapshot = hub_model_dir(hub_dir, spec.model_id) / "snapshots" / spec.revision
    missing = []
    for filename in spec.required_files:
        path = snapshot / filename
        try:
            if path.is_file() and path.stat().st_size > 0:
                continue
        except OSError:
            pass
        missing.append(filename)
    return missing
