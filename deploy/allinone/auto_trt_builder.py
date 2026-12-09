#!/usr/bin/env python3
"""Idle-aware, zero-downtime background TensorRT engine builder for any NVIDIA GPU.

Behavior:
1. If both target engines (LIP_SYNC_TRT_ENGINE_PATH & SUPER_RES_TRT_ENGINE_PATH)
   already exist and deserialize cleanly with the installed TensorRT runtime,
   exits 0 immediately.
2. Otherwise waits until the local FastAPI health endpoint is ready AND no GPU
   queue task is actively running in SQLite ``async_tasks``, so engine building
   never competes with a live user job for VRAM.
3. Builds temporary ``*.building.engine`` artifacts into the writable engine cache
   directory, verifies ``trt.Runtime.deserialize_cuda_engine`` succeeds, and
   atomically replaces the target paths. Because ``ty_interface.py`` and
   ``gfpgan.py`` resolve engine files per task with ``*_TRT_STRICT=false``,
   subsequent tasks automatically switch to native TensorRT without restarting
   any worker.
4. On unsupported GPU ops or missing TensorRT runtime, logs a clear notice and
   exits 0 so Supervisor never enters a crash loop and portable PyTorch/ONNX CUDA
   remains active.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from app.core.gpu_queue_lock import gpu_queue_lock, is_gpu_queue


def env_flag(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def can_deserialize_engine(engine_path: Path) -> bool:
    if not engine_path.is_file() or engine_path.stat().st_size < 1024:
        return False
    try:
        import tensorrt as trt

        logger = trt.Logger(trt.Logger.ERROR)
        runtime = trt.Runtime(logger)
        engine = runtime.deserialize_cuda_engine(engine_path.read_bytes())
        return engine is not None
    except Exception as exc:
        print(f"[auto-trt] Engine validation failed for {engine_path}: {exc}", flush=True)
        return False


def has_active_gpu_tasks(db_path: Path) -> bool:
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3.0)
        try:
            rows = conn.execute(
                "SELECT DISTINCT queue_name FROM async_tasks WHERE status IN ('running', 'starting')"
            )
            return any(is_gpu_queue(queue_name or "") for (queue_name,) in rows)
        finally:
            conn.close()
    except sqlite3.Error:
        # Without a readable queue, idle status is unknown.
        return True


def wait_for_api_and_idle_gpu(api_health_url: str, db_path: Path, max_wait_seconds: float = 600.0) -> bool:
    deadline = time.monotonic() + max_wait_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(api_health_url, timeout=2.5) as resp:
                if 200 <= int(resp.status) < 300 and not has_active_gpu_tasks(db_path):
                    return True
        except (OSError, urllib.error.URLError, ValueError):
            pass
        time.sleep(2.0)
    return False


def compile_engine(
    cmd: list[str], backend_dir: Path, env: dict[str, str], db_path: Path, engine_path: Path
) -> bool:
    with gpu_queue_lock(exclusive=True) as acquired:
        if not acquired or has_active_gpu_tasks(db_path):
            print("[auto-trt] GPU queue is busy or unavailable; skipping engine compilation.", flush=True)
            return False
        proc = subprocess.run(cmd, cwd=str(backend_dir), env=env, check=False)
        return proc.returncode == 0 and can_deserialize_engine(engine_path)


def build_and_activate_engines(
    *,
    backend_dir: Path,
    models_dir: Path,
    lip_engine_path: Path,
    lip_meta_path: Path,
    gfp_engine_path: Path,
    db_path: Path,
    python_executable: str = sys.executable,
) -> bool:
    dlp_model = models_dir / "dlp.onnx"
    gfp_onnx = models_dir / "GNv1.4.onnx"
    if not dlp_model.is_file() or not gfp_onnx.is_file():
        print(
            f"[auto-trt] Skipping auto-build because source models are absent: dlp={dlp_model.is_file()}, gfp={gfp_onnx.is_file()}",
            flush=True,
        )
        return False

    lip_engine_path.parent.mkdir(parents=True, exist_ok=True)
    lip_meta_path.parent.mkdir(parents=True, exist_ok=True)
    gfp_engine_path.parent.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    py_paths = [str(backend_dir), str(backend_dir / "libs")]
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = ":".join(py_paths)
    build_suffix = f".building.{os.getpid()}"

    # 1) Lip-sync FP16 TensorRT engine
    if not (lip_engine_path.is_file() and lip_meta_path.is_file() and can_deserialize_engine(lip_engine_path)):
        tmp_lip_engine = lip_engine_path.with_suffix(build_suffix + ".engine")
        tmp_lip_meta = lip_meta_path.with_suffix(build_suffix + ".npz")
        tmp_onnx_dir = lip_engine_path.parent / ("_onnx_export_cache" + build_suffix)
        tmp_onnx_dir.mkdir(parents=True, exist_ok=True)
        cached_dinet_onnx = models_dir / "dinet_v1_from_dlp.onnx"
        export_onnx_path = cached_dinet_onnx if cached_dinet_onnx.is_file() else (tmp_onnx_dir / "dinet_v1_from_dlp.onnx")

        cmd = [
            python_executable,
            str(backend_dir / "libs" / "tysync" / "tools" / "build_lip_sync_trt_engine.py"),
            "--protected-model",
            str(dlp_model),
            "--onnx",
            str(export_onnx_path),
            "--engine",
            str(tmp_lip_engine),
            "--metadata",
            str(tmp_lip_meta),
        ]
        if not export_onnx_path.is_file():
            cmd.append("--export-from-protected")

        print(f"[auto-trt] Compiling native LipSync FP16 TensorRT engine -> {lip_engine_path} ...", flush=True)
        if not compile_engine(cmd, backend_dir, env, db_path, tmp_lip_engine):
            tmp_lip_engine.unlink(missing_ok=True)
            tmp_lip_meta.unlink(missing_ok=True)
            shutil.rmtree(tmp_onnx_dir, ignore_errors=True)
            print("[auto-trt] LipSync TensorRT build did not complete; keeping portable PyTorch CUDA fallback.", flush=True)
            return False

        if not tmp_lip_meta.is_file():
            fallback_meta = models_dir / "dinet_v1_from_dlp.metadata.npz"
            if fallback_meta.is_file():
                shutil.copy2(fallback_meta, tmp_lip_meta)

        if tmp_lip_meta.is_file():
            os.replace(tmp_lip_meta, lip_meta_path)
        os.replace(tmp_lip_engine, lip_engine_path)
        shutil.rmtree(tmp_onnx_dir, ignore_errors=True)
        print(f"[auto-trt] Activated native LipSync TensorRT engine: {lip_engine_path}", flush=True)

    # 2) GFPGAN Super-Resolution TensorRT engine
    if not (gfp_engine_path.is_file() and can_deserialize_engine(gfp_engine_path)):
        tmp_gfp_engine = gfp_engine_path.with_suffix(build_suffix + ".engine")
        cmd = [
            python_executable,
            str(backend_dir / "libs" / "tysync" / "tools" / "build_gfpgan_trt_engine.py"),
            "--onnx",
            str(gfp_onnx),
            "--engine",
            str(tmp_gfp_engine),
        ]
        print(f"[auto-trt] Compiling native GFPGAN TensorRT engine -> {gfp_engine_path} ...", flush=True)
        if not compile_engine(cmd, backend_dir, env, db_path, tmp_gfp_engine):
            tmp_gfp_engine.unlink(missing_ok=True)
            print("[auto-trt] GFPGAN TensorRT build did not complete; keeping ONNX CUDA fallback.", flush=True)
            return False
        os.replace(tmp_gfp_engine, gfp_engine_path)
        print(f"[auto-trt] Activated native GFPGAN TensorRT engine: {gfp_engine_path}", flush=True)

    return True


def main() -> int:
    from run_role import api_health_url

    app_root = Path(os.environ.get("KB_AI_APP_ROOT", "/app")).resolve()

    if not env_flag("KB_AUTO_BUILD_TRT", True):
        print("[auto-trt] KB_AUTO_BUILD_TRT is disabled; exiting.", flush=True)
        return 0

    try:
        import torch
        import tensorrt as trt
    except Exception as exc:
        print(f"[auto-trt] TensorRT/CUDA python runtime unavailable ({exc}); keeping portable mode.", flush=True)
        return 0

    if not torch.cuda.is_available():
        print("[auto-trt] No CUDA GPU detected; exiting.", flush=True)
        return 0

    major, minor = torch.cuda.get_device_capability(0)
    sm_tag = f"sm{major}{minor}"
    gpu_name = torch.cuda.get_device_name(0)
    trt_ver = "_".join(str(trt.__version__).split(".")[:2])

    backend_dir = app_root / "backend"
    data_dir = Path(os.environ.get("APP_DATA_DIR") or (backend_dir / "data")).resolve()
    models_dir = Path(os.environ.get("LIP_SYNC_TRT_MODEL_DIR") or (backend_dir / "models")).resolve()
    default_cache_dir = Path(os.environ.get("KB_TRT_ENGINE_CACHE_DIR") or (data_dir / "engines")).resolve() / f"{sm_tag}-trt{trt_ver}"

    lip_engine = Path(os.environ.get("LIP_SYNC_TRT_ENGINE_PATH") or (default_cache_dir / "dinet_v1_from_dlp_fp16.engine"))
    lip_meta = Path(os.environ.get("LIP_SYNC_TRT_METADATA_PATH") or (default_cache_dir / "dinet_v1_from_dlp.metadata.npz"))
    gfp_engine = Path(os.environ.get("SUPER_RES_TRT_ENGINE_PATH") or (default_cache_dir / "GNv1.4_fp32.engine"))

    if (
        lip_engine.is_file()
        and lip_meta.is_file()
        and gfp_engine.is_file()
        and can_deserialize_engine(lip_engine)
        and can_deserialize_engine(gfp_engine)
    ):
        print(
            f"[auto-trt] Verified ready native TensorRT engines for {gpu_name} ({sm_tag}, TensorRT {trt.__version__}).",
            flush=True,
        )
        return 0

    kb_port = str(os.environ.get("KB_PORT") or "8777").strip() or "8777"
    bind_host = os.environ.get("KB_BIND_INNER_HOST") or "0.0.0.0"
    db_path = Path(os.environ.get("APP_DB_PATH") or (data_dir / "app.db"))
    print(
        f"[auto-trt] Native TensorRT engines not yet cached for {gpu_name} ({sm_tag}, TensorRT {trt.__version__}). "
        "Waiting for API ready & idle GPU slot before background compilation...",
        flush=True,
    )
    if not wait_for_api_and_idle_gpu(api_health_url(bind_host, kb_port), db_path):
        print("[auto-trt] API or GPU queue did not become ready and idle; keeping portable mode.", flush=True)
        return 0

    ok = build_and_activate_engines(
        backend_dir=backend_dir,
        models_dir=models_dir,
        lip_engine_path=lip_engine,
        lip_meta_path=lip_meta,
        gfp_engine_path=gfp_engine,
        db_path=db_path,
    )
    if ok:
        print(f"[auto-trt] All native TensorRT engines ready for {gpu_name} ({sm_tag})!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
