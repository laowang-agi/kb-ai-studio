#!/usr/bin/env python3
"""Extract/stage the exact ~25.5 GB active model directory (zero deprecated weights).

Supports ``--hardlink`` on the same filesystem for instant 0-byte staging on an
existing server, or normal copy for packaging/migration onto a fresh machine.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.content_safety_models import (  # noqa: E402
    CONTENT_SAFETY_MODEL_SPECS,
    hub_model_dir,
    missing_snapshot_files,
    resolve_hf_home,
)


CORE_FILES = [
    "dlp.onnx",
    "dinet_v1_from_dlp.onnx",
    "dinet_v1_from_dlp.metadata.npz",
    "dinet_v1_from_dlp_fp16.engine",
    "GNv1.4.onnx",
    "GNv1.4_fp32.engine",
    "wenetmodel.pt",
    "scrfd.onnx",
    "sfd_500m_640.onnx",
    "pfld.pth",
    "pld_8003.onnx",
    "hp_f32.onnx",
    "fa_e12_220318.onnx",
    "train_conf_multi.yaml",
]

CORE_DIRS = [
    "faster-whisper",
    "k2-fsa",
    "openai",
]

INDEXTTS2_AUX_REL_FILES = [
    (
        "libs/voicevloning/indextts2/indextts/utils/maskgct/models/codec/facodec/modules/JDC/bst.t7",
        "JDC/bst.t7",
    ),
    (
        "libs/voicevloning/indextts2/indextts/utils/maskgct/models/tts/maskgct/ckpt/wav2vec2bert_stats.pt",
        "ckpt/wav2vec2bert_stats.pt",
    ),
    (
        "libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_tagger.fst",
        "tagger_cache/zh_tn_tagger.fst",
    ),
    (
        "libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_verbalizer.fst",
        "tagger_cache/zh_tn_verbalizer.fst",
    ),
]

EXCLUDED_FONTS = {
    "msyh.ttc", "msyhbd.ttc", "msyhl.ttc", "arial.ttf", "huakangbiaotisong.ttf",
    "三极泼墨体.ttf", "字体家ai造字剑客.ttf", "新愚公装甲宋a.ttf", "新愚公装甲宋b.ttf",
    "xinyugong.ttf", "mayushouxie.ttf", "昆明海鸥体.ttf",
}


def _copy_file(src: Path, dst: Path, hardlink: bool) -> int:
    src = src.resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.is_symlink() and dst.is_file() and src.samefile(dst):
        return src.stat().st_size
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    if hardlink:
        os.link(src, dst)
    else:
        shutil.copy2(src, dst)
    return src.stat().st_size


def _copy_tree(
    src_dir: Path, dst_dir: Path, hardlink: bool, excluded_names: frozenset[str] = frozenset()
) -> tuple[int, int]:
    files_copied = 0
    bytes_copied = 0
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in {"._____temp", "__pycache__", ".git"}]
        rel_root = Path(root).relative_to(src_dir)
        for fname in files:
            if fname.startswith("._") or fname.casefold() in excluded_names:
                continue
            s = Path(root) / fname
            if not s.is_file():
                continue
            d = dst_dir / rel_root / fname
            bytes_copied += _copy_file(s, d, hardlink=hardlink)
            files_copied += 1
    return files_copied, bytes_copied


def _stage_content_safety(source_app_root: Path, dest_models_root: Path, hardlink: bool) -> dict:
    hub_rel = Path("content_safety/hf/hub")
    destination = dest_models_root / hub_rel
    source_hubs = (source_app_root / "models" / hub_rel, resolve_hf_home() / "hub", destination)
    models = []
    file_count = byte_count = 0
    for spec in CONTENT_SAFETY_MODEL_SPECS:
        source = next((hub for hub in source_hubs if not missing_snapshot_files(hub, spec)), None)
        models.append({"model_id": spec.model_id, "revision": spec.revision, "included": source is not None})
        if source is None:
            continue
        src_snapshot = hub_model_dir(source, spec.model_id) / "snapshots" / spec.revision
        dst_snapshot = hub_model_dir(destination, spec.model_id) / "snapshots" / spec.revision
        for filename in spec.required_files:
            byte_count += _copy_file(src_snapshot / filename, dst_snapshot / filename, hardlink)
            file_count += 1
    included = sum(model["included"] for model in models)
    status = "ready" if included == len(models) else "partial" if included else "missing"
    return {"files": file_count, "bytes": byte_count, "status": status, "models": models}


def stage_clean_models(
    source_app_root: Path,
    dest_models_root: Path,
    hardlink: bool = False,
    exclude_trt_engines: bool = False,
) -> dict:
    backend_dir = source_app_root / "backend"
    src_models = backend_dir / "models"
    src_indextts2 = backend_dir / "libs" / "voicevloning" / "indextts2" / "checkpoints"
    src_clearvoice = backend_dir / "libs" / "voicevloning" / "cvStudio" / "checkpoints"
    src_sensevoice = backend_dir / "libs" / "models" / "sensevoice"
    src_fonts = backend_dir / "libs" / "assets" / "font"

    dest_models_root.mkdir(parents=True, exist_ok=True)
    modules = {}

    # 1) core/
    core_dst = dest_models_root / "core"
    core_dst.mkdir(parents=True, exist_ok=True)
    core_files = core_bytes = 0
    for fname in CORE_FILES:
        if exclude_trt_engines and fname.endswith(".engine"):
            continue
        s = src_models / fname
        if s.is_file():
            core_bytes += _copy_file(s, core_dst / fname, hardlink=hardlink)
            core_files += 1
    for dname in CORE_DIRS:
        s_dir = src_models / dname
        if s_dir.is_dir():
            fc, bc = _copy_tree(s_dir, core_dst / dname, hardlink=hardlink)
            core_files += fc
            core_bytes += bc
    modules["core"] = {"files": core_files, "bytes": core_bytes}

    # 2) indextts2/, clearvoice/, sensevoice/
    mappings = [
        (src_indextts2, dest_models_root / "indextts2"),
        (src_clearvoice, dest_models_root / "clearvoice"),
        (src_sensevoice, dest_models_root / "sensevoice"),
    ]
    for s_dir, d_dir in mappings:
        if not s_dir.is_dir():
            raise FileNotFoundError(f"Required active model directory missing: {s_dir}")
        fc, bc = _copy_tree(s_dir, d_dir, hardlink=hardlink)
        modules[d_dir.name] = {"files": fc, "bytes": bc}

    # 3) indextts2_aux/ (small binary files inside indextts2/utils ignored by .gitignore)
    aux_dst = dest_models_root / "indextts2_aux"
    aux_files = aux_bytes = 0
    for src_rel, dst_rel in INDEXTTS2_AUX_REL_FILES:
        s_file = backend_dir / src_rel
        if s_file.is_file():
            aux_bytes += _copy_file(s_file, aux_dst / dst_rel, hardlink=hardlink)
            aux_files += 1
    modules["indextts2_aux"] = {"files": aux_files, "bytes": aux_bytes}

    # 4) fonts/ (caption & cover custom font pack ignored by .gitignore)
    if not src_fonts.is_dir():
        src_fonts = source_app_root / "models" / "fonts"
    fonts_dst = dest_models_root / "fonts"
    if fonts_dst.is_symlink() or (fonts_dst.exists() and fonts_dst.resolve() == src_fonts.resolve()):
        raise ValueError(f"Choose a separate staging directory for redistributable fonts: {fonts_dst}")
    for path in fonts_dst.rglob("*"):
        if path.name.casefold() in EXCLUDED_FONTS and (path.is_file() or path.is_symlink()):
            path.unlink()
    files, size = _copy_tree(src_fonts, fonts_dst, hardlink, frozenset(EXCLUDED_FONTS))
    modules["fonts"] = {"files": files, "bytes": size}
    modules["content_safety"] = _stage_content_safety(source_app_root, dest_models_root, hardlink)

    total_files = sum(module["files"] for module in modules.values())
    total_bytes = sum(module["bytes"] for module in modules.values())

    manifest = {
        "schema": "kb-ai-clean-models-v1",
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_gib": round(total_bytes / (1024 ** 3), 2),
        "exclude_trt_engines": exclude_trt_engines,
        "modules": modules,
        "excluded_deprecated": [
            "backend/libs/voicevloning/cosyvoice3 (9.1 GiB deprecated V1)",
            "backend/libs/voicevloning/cvStudio/iic & train (2.5 GiB duplicate)",
            "backend/models/dinet_v1_20240131* & GNv1.4.engine (legacy unused engines)",
        ],
    }
    (dest_models_root / "models_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare clean active KB-AI model bundle (~25.5 GiB)")
    parser.add_argument("--source-app-root", default="/opt/kb-ai/app", help="Source app root containing backend/")
    parser.add_argument("--dest", default="/opt/kb-ai/models_clean", help="Target unified models directory")
    parser.add_argument("--hardlink", action="store_true", help="Use hardlinks instead of copying bytes")
    parser.add_argument("--exclude-trt-engines", action="store_true", help="Omit prebuilt .engine files (universal bundle)")
    args = parser.parse_args()

    summary = stage_clean_models(
        Path(args.source_app_root).resolve(),
        Path(args.dest).resolve(),
        hardlink=args.hardlink,
        exclude_trt_engines=args.exclude_trt_engines,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
