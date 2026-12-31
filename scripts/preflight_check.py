#!/usr/bin/env python3
"""Environment & model preflight check wizard for KB-AI (host & container modes)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
from app.content_safety_models import (  # noqa: E402
    CONTENT_SAFETY_MODEL_SPECS,
    missing_snapshot_files,
    resolve_hf_home,
)

CONTENT_SAFETY_HUB = "models/content_safety/hf/hub"

CORE_MODEL_CANDIDATES = [
    ("数字人唇形主权重 (dlp.onnx)", ("models/core/dlp.onnx", "backend/models/dlp.onnx")),
    ("GFPGAN 画质超分模型 (GNv1.4.onnx)", ("models/core/GNv1.4.onnx", "backend/models/GNv1.4.onnx")),
    ("人脸检测模型 (scrfd.onnx)", ("models/core/scrfd.onnx", "backend/models/scrfd.onnx")),
    ("唇形语音编码器 (wenetmodel.pt)", ("models/core/wenetmodel.pt", "backend/models/wenetmodel.pt")),
    ("Whisper 字幕对齐模型目录", ("models/core/faster-whisper", "backend/models/faster-whisper")),
    ("OmniVoice V3 语音克隆模型目录", ("models/core/k2-fsa/OmniVoice", "backend/models/k2-fsa/OmniVoice")),
    ("IndexTTS2 V2 语音克隆权重目录", ("models/indextts2", "backend/libs/voicevloning/indextts2/checkpoints")),
    ("ClearVoice 人声降噪权重目录", ("models/clearvoice", "backend/libs/voicevloning/cvStudio/checkpoints")),
    ("SenseVoice 语音理解权重目录", ("models/sensevoice", "backend/libs/models/sensevoice")),
    ("字幕和封面字体目录", ("models/fonts", "backend/libs/assets/font")),
    ("离线内容安全模型", (CONTENT_SAFETY_HUB,)),
]


def _status(tag: str, title: str, detail: str) -> None:
    print(f"[{tag}] {title}: {detail}", flush=True)


def check_disk_space(root: Path, min_free_gb: float = 15.0) -> bool:
    usage = shutil.disk_usage(root)
    free_gb = usage.free / (1024 ** 3)
    if free_gb < min_free_gb:
        _status("WARN", "磁盘可用空间", f"{free_gb:.1f} GiB (建议至少保留 {min_free_gb:.0f} GiB 用于缓存与视频合成)")
        return False
    _status("OK", "磁盘可用空间", f"{free_gb:.1f} GiB")
    return True


def check_nvidia_smi() -> bool:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        _status("FAIL", "NVIDIA 显卡驱动", "未找到 nvidia-smi，请先安装 NVIDIA 驱动 (建议 >= 550)")
        return False
    completed = subprocess.run(
        [nvidia_smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
        check=False,
        capture_output=True,
        text=True,
        timeout=8,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        _status("FAIL", "NVIDIA 显卡驱动", completed.stderr.strip() or "nvidia-smi 调用失败")
        return False
    gpus = " | ".join(line.strip() for line in completed.stdout.splitlines() if line.strip())
    _status("OK", "NVIDIA 显卡识别", gpus)
    return True


def check_docker_stack() -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        _status("FAIL", "Docker Engine", "未找到 docker 命令，请先安装 Docker 与 nvidia-container-toolkit")
        return False
    compose_proc = subprocess.run(
        [docker_bin, "compose", "version"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if compose_proc.returncode != 0:
        _status("FAIL", "Docker Compose", "未安装 docker compose v2 插件")
        return False
    _status("OK", "Docker Compose", compose_proc.stdout.strip())
    return True


def check_container_deep_runtime() -> bool:
    ok = True
    shm = Path("/dev/shm")
    if shm.exists():
        st = os.statvfs(shm)
        shm_gb = (st.f_frsize * st.f_blocks) / (1024 ** 3)
        if shm_gb < 1.9:
            _status("WARN", "/dev/shm 共享内存", f"{shm_gb:.2f} GiB (建议设置 --shm-size=8g)")
        else:
            _status("OK", "/dev/shm 共享内存", f"{shm_gb:.1f} GiB")

    try:
        import torch

        if not torch.cuda.is_available():
            _status("FAIL", "PyTorch CUDA", "torch.cuda.is_available() == False")
            ok = False
        else:
            cap = torch.cuda.get_device_capability(0)
            _status(
                "OK",
                "PyTorch CUDA",
                f"{torch.version.__version__} | {torch.cuda.get_device_name(0)} (sm{cap[0]}{cap[1]})",
            )
    except Exception as exc:
        _status("FAIL", "PyTorch CUDA", str(exc))
        ok = False

    try:
        import onnxruntime as ort

        providers = list(ort.get_available_providers())
        if "CUDAExecutionProvider" not in providers:
            _status("FAIL", "ONNX Runtime GPU", f"缺少 CUDAExecutionProvider，当前仅有: {providers}")
            ok = False
        else:
            _status("OK", "ONNX Runtime GPU", f"已启用 CUDAExecutionProvider ({ort.__version__})")
    except Exception as exc:
        _status("FAIL", "ONNX Runtime GPU", str(exc))
        ok = False

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        _status("FAIL", "FFmpeg", "未找到 ffmpeg")
        ok = False
    else:
        with tempfile.TemporaryDirectory() as tmp:
            out_mp4 = Path(tmp) / "nvenc_probe.mp4"
            nvenc_proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=256x256:d=0.2",
                    "-c:v",
                    "h264_nvenc",
                    "-y",
                    str(out_mp4),
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if nvenc_proc.returncode == 0 and out_mp4.is_file():
                _status("OK", "FFmpeg NVENC 硬编", "h264_nvenc 实测编码通过")
            else:
                _status(
                    "WARN",
                    "FFmpeg NVENC 硬编",
                    "h264_nvenc 不可用，字幕合成将自动回退 libx264 CPU 编码",
                )
    return ok


def _path_has_model(target: Path) -> bool:
    if target.suffix:
        return target.is_file()
    return target.is_dir() and any(target.iterdir())


def check_models(root: Path, strict: bool) -> bool:
    missing: list[str] = []
    env_models_root = os.environ.get("KB_MODELS_ROOT") or os.environ.get("KB_MODELS_DIR")
    custom_models = Path(env_models_root).expanduser() if env_models_root else None
    if custom_models and not custom_models.is_absolute():
        custom_models = (root / custom_models).resolve()

    for label, candidates in CORE_MODEL_CANDIDATES:
        resolved_hit: str | None = None
        probe_paths: list[Path] = []
        if custom_models is not None and candidates[0].startswith("models/"):
            sub_rel = candidates[0][len("models/") :]
            probe_paths.append(custom_models / sub_rel)
        for rel in candidates:
            probe_paths.append(root / rel)

        if candidates[0] == CONTENT_SAFETY_HUB:
            probe_paths.append(resolve_hf_home() / "hub")
            if data_dir := os.environ.get("APP_DATA_DIR"):
                probe_paths.append(Path(data_dir) / "hf" / "hub")
            for spec in CONTENT_SAFETY_MODEL_SPECS:
                hit = next((path for path in probe_paths if not missing_snapshot_files(path, spec)), None)
                if hit is None:
                    _status(
                        "WARN",
                        f"{label} · {spec.model_id}",
                        "固定版本快照缺失，如需在管理后台开启内容安全审核，请确保解压 models/content_safety。",
                    )
                else:
                    _status("OK", f"{label} · {spec.model_id}", str(hit))
            continue

        for candidate in probe_paths:
            if _path_has_model(candidate):
                resolved_hit = str(candidate)
                break

        if resolved_hit:
            _status("OK", f"模型就绪 · {label}", resolved_hit)
        else:
            missing.append(f"{label} ({candidates[0]})")
            _status("WARN" if not strict else "FAIL", f"模型缺失 · {label}", f"未找到 {candidates[0]}")
    if missing and not strict:
        print(
            "\n[提示] 检测到部分核心模型尚未放入 ./models 目录。请先解压现役模型包后再提交生成任务。\n",
            flush=True,
        )
    return not missing if strict else True


def main() -> None:
    parser = argparse.ArgumentParser(description="KB-AI environment and model preflight wizard")
    parser.add_argument(
        "--mode",
        choices=("host", "inplace", "container"),
        default="container" if Path("/.dockerenv").exists() else "host",
        help="Run host Docker preflight, zero-Docker inplace preflight, or inside-container deep preflight",
    )
    parser.add_argument(
        "--strict-models",
        action="store_true",
        help="Exit non-zero if any core model weight is missing",
    )
    parser.add_argument(
        "--before-bootstrap",
        action="store_true",
        help="In inplace mode, check the host before Python and multimedia dependencies are installed",
    )
    args = parser.parse_args()

    print("=== KB 全自动智能口播系统 · 环境自检向导 ===", flush=True)
    all_ok = True
    runtime_dir = os.environ.get("KB_RUNTIME_HOST_DIR") if args.mode == "host" else (
        os.environ.get("APP_DATA_DIR") or os.environ.get("KB_RUNTIME_DIR")
    )
    disk_path = PROJECT_ROOT / runtime_dir if runtime_dir else PROJECT_ROOT
    while not disk_path.exists():
        disk_path = disk_path.parent
    disk_ok = check_disk_space(disk_path)
    if not check_nvidia_smi():
        all_ok = False

    if args.mode == "host":
        if not check_docker_stack():
            all_ok = False
    elif args.mode != "inplace" or not args.before_bootstrap:
        if not check_container_deep_runtime():
            all_ok = False

    if not check_models(PROJECT_ROOT, strict=args.strict_models):
        all_ok = False

    if not all_ok:
        print("=== 自检未通过，请根据上方 [FAIL] 项修复后重试 ===", flush=True)
        sys.exit(1)
    summary = "环境自检通过" if disk_ok else "环境自检通过，磁盘空间低于建议值"
    print(f"=== {summary} ===", flush=True)


if __name__ == "__main__":
    main()
