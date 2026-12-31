#!/usr/bin/env python3
"""Direct process launcher for each Supervisor service role in cloud-queue mode.

Uses os.execvpe so Python/Node becomes the direct child of supervisord without
an intermediate shell swallowing SIGTERM or breaking process-group cleanup.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


APP_ROOT = Path(os.getenv("KB_AI_APP_ROOT", "/app")).resolve()
BACKEND_DIR = APP_ROOT / "backend"
RENDERER_DIR = APP_ROOT / "hyperframes-renderer"

AUTO_CONFIGURED_KEYS = {
    "APP_ENCRYPTION_KEY",
    "APP_DESKTOP_EVENT_HMAC_KEY",
    "APP_ADMIN_PASSWORD",
    "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON",
    "APP_DESKTOP_RELEASE_TRUST_MODE",
    "APP_GPU_SLOTS_PER_DEVICE",
    "APP_TASK_QUEUE_CAPACITY_GPU",
    "LIP_SYNC_TRT_ENABLED",
    "SUPER_RES_TRT_ENABLED",
    "PLAYWRIGHT_BROWSERS_PATH",
}


def load_runtime_env_file(env: dict[str, str], data_dir: Path | None = None) -> None:
    if data_dir is None:
        runtime_dir = env.get("KB_RUNTIME_DIR")
        default_data_dir = (Path(runtime_dir) if runtime_dir else BACKEND_DIR) / "data"
        data_dir = Path(env.get("APP_DATA_DIR") or default_data_dir)
    runtime_env = data_dir / ".runtime.env"
    if not runtime_env.is_file():
        return
    for raw_line in runtime_env.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = value[1:-1]
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        if key:
            if value and key in AUTO_CONFIGURED_KEYS and not env.get(key):
                env[key] = value
            else:
                env.setdefault(key, value)


def write_runtime_env_file(data_dir: Path, env: dict[str, str], keys: list[str]) -> None:
    # NamedTemporaryFile starts with mode 0600. Atomic replacement keeps readers
    # from seeing a partial file and preserves permissions on upgrades.
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=data_dir, prefix=".runtime.env.", delete=False
        ) as stream:
            temporary_path = Path(stream.name)
            for key in keys:
                if value := env.get(key):
                    stream.write(f"{key}={json.dumps(value)}\n")
        temporary_path.replace(data_dir / ".runtime.env")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def wait_for_http_health(urls: list[str], timeout_seconds: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    pending = list(urls)
    while pending and time.monotonic() < deadline:
        still_waiting: list[str] = []
        for url in pending:
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    if 200 <= int(resp.status) < 300:
                        continue
            except (OSError, urllib.error.URLError, ValueError):
                pass
            still_waiting.append(url)
        if not still_waiting:
            return
        pending = still_waiting
        time.sleep(0.5)
    if pending:
        print(
            f"[run_role] warning: proceeding after waiting {timeout_seconds:.0f}s for {pending}",
            flush=True,
        )


def api_health_url(bind_host: str, port: str) -> str:
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(bind_host, bind_host)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}/health"


def prepare_isolated_renderer_dirs(prefix: str, env: dict[str, str]) -> None:
    runtime_dir = Path(env.get("KB_RUNTIME_DIR") or (APP_ROOT / "runtime"))
    run_dir = Path(env.get("KB_RUN_DIR") or (runtime_dir / "run"))
    base = run_dir / prefix
    for sub in ("home", "cache", "config", "tmp"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(base / "home")
    env["XDG_CACHE_HOME"] = str(base / "cache")
    env["XDG_CONFIG_HOME"] = str(base / "config")
    env["TMPDIR"] = str(base / "tmp")
    env.setdefault("UV_THREADPOOL_SIZE", "4")


def apply_thread_caps(env: dict[str, str], threads: str = "2") -> None:
    env.setdefault("OMP_NUM_THREADS", threads)
    env.setdefault("MKL_NUM_THREADS", threads)
    env.setdefault("OPENBLAS_NUM_THREADS", threads)
    env.setdefault("NUMEXPR_MAX_THREADS", threads)


def resolve_binary(name: str) -> str:
    resolved = shutil.which(name)
    if not resolved:
        raise RuntimeError(f"Required executable not found in PATH: {name}")
    return resolved


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch a KB-AI all-in-one role")
    parser.add_argument("--role", required=True, help="Supervisor role name")
    parser.add_argument("--gpu-index", default="0", help="Physical GPU index for GPU worker roles")
    parser.add_argument("--worker-slot", default="1", help="Slot index on the physical GPU")
    args = parser.parse_args()

    env = dict(os.environ)
    load_runtime_env_file(env)
    if args.role == "trt-auto-builder":
        os.execvpe(
            sys.executable,
            [sys.executable, str(APP_ROOT / "deploy" / "allinone" / "auto_trt_builder.py")],
            env,
        )

    kb_port = str(env.get("KB_PORT") or "8777").strip() or "8777"
    kb_host = str(env.get("KB_BIND_INNER_HOST") or "0.0.0.0").strip() or "0.0.0.0"
    cover_port = str(env.get("HF_COVER_INTERNAL_PORT") or "8847").strip() or "8847"
    caption_port = str(env.get("HF_CAPTION_INTERNAL_PORT") or "8848").strip() or "8848"

    cover_url = f"http://127.0.0.1:{cover_port}"
    caption_url = f"http://127.0.0.1:{caption_port}"
    health_url = api_health_url(kb_host, kb_port)

    env["PYTHONPATH"] = str(BACKEND_DIR)
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("APP_SERVE_FRONTEND", "true")
    env.setdefault("APP_FRONTEND_DIST", str(APP_ROOT / "frontend-b" / "dist"))
    env.setdefault("APP_DATA_DIR", str(BACKEND_DIR / "data"))
    env.setdefault("APP_DB_PATH", str(Path(env["APP_DATA_DIR"]) / "app.db"))
    env["HF_RENDERER_URL"] = cover_url
    env["HF_CAPTION_RENDERER_URL"] = caption_url

    role = args.role.strip()

    if role == "hf-renderer":
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["HF_RENDERER_HOST"] = "127.0.0.1"
        env["HF_RENDERER_PORT"] = cover_port
        env["HF_RENDERER_DATA_ROOT"] = env["APP_DATA_DIR"]
        env.setdefault("HF_RENDERER_FONT_ROOT", str(BACKEND_DIR / "libs" / "assets" / "font"))
        env["HF_RENDERER_MAX_CONCURRENT"] = str(env.get("HF_RENDERER_MAX_CONCURRENT") or "1")
        prepare_isolated_renderer_dirs("kb-hf-cover", env)
        os.chdir(RENDERER_DIR)
        node_bin = resolve_binary("node")
        os.execvpe(node_bin, [node_bin, "src/server.mjs"], env)

    if role == "hf-caption-renderer":
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["HF_RENDERER_HOST"] = "127.0.0.1"
        env["HF_RENDERER_PORT"] = caption_port
        env["HF_RENDERER_DATA_ROOT"] = env["APP_DATA_DIR"]
        env.setdefault("HF_RENDERER_FONT_ROOT", str(BACKEND_DIR / "libs" / "assets" / "font"))
        env["HF_RENDERER_MAX_CONCURRENT"] = str(env.get("HF_CAPTION_RENDERER_MAX_CONCURRENT") or "2")
        env.setdefault("HF_CAPTION_BROWSER_GPU_MODE", "software")
        prepare_isolated_renderer_dirs("kb-hf-caption", env)
        os.chdir(RENDERER_DIR)
        node_bin = resolve_binary("node")
        os.execvpe(node_bin, [node_bin, "src/server.mjs"], env)

    if role == "kb-ai":
        wait_for_http_health([f"{cover_url}/health", f"{caption_url}/health"], timeout_seconds=45.0)
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["APP_TASK_EXECUTION_MODE"] = "queue"
        env.setdefault("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
        apply_thread_caps(env, "2")
        os.chdir(BACKEND_DIR)
        py_bin = sys.executable
        extra_port_80 = (
            str(env.get("KB_PLATFORM") or "").strip().lower() == "xiangongyun"
            and kb_port != "80"
            and str(env.get("KB_DISABLE_XGC_PORT80") or "").strip().lower() not in {"1", "true", "yes"}
        )
        if extra_port_80:
            dual_boot = (
                "import os, socket, uvicorn; "
                f"host={kb_host!r}; main_port=int({kb_port!r}); "
                "socks=[]; "
                "\nfor p in (main_port, 80):\n"
                "  s=socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                "  s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                "  try:\n"
                "    s.bind((host, p)); s.set_inheritable(True); socks.append(s)\n"
                "  except OSError:\n"
                "    s.close()\n"
                "    if p == main_port: raise\n"
                "uvicorn.Server(uvicorn.Config('app.main:app', host=host, port=main_port)).run(sockets=socks)"
            )
            os.execvpe(py_bin, [py_bin, "-c", dual_boot], env)
        os.execvpe(
            py_bin,
            [
                py_bin,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                kb_host,
                "--port",
                kb_port,
            ],
            env,
        )

    # All worker roles wait for API + both renderers before claiming tasks.
    wait_for_http_health(
        [health_url, f"{cover_url}/health", f"{caption_url}/health"],
        timeout_seconds=60.0,
    )
    env["APP_TASK_EXECUTION_MODE"] = "worker"
    env.setdefault("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    apply_thread_caps(env, "2")
    os.chdir(BACKEND_DIR)
    py_bin = sys.executable

    primary_gpu = str(env.get("KB_PRIMARY_GPU") or "0").strip() or "0"

    if role == "worker-gpu":
        gpu_idx = str(args.gpu_index).strip() or primary_gpu
        slot_idx = str(args.worker_slot).strip() or "1"
        worker_id = f"gpu-{gpu_idx}-{slot_idx}"
        env["APP_WORKER_ID"] = worker_id
        env["APP_GPU_INDEX"] = gpu_idx
        env["CUDA_VISIBLE_DEVICES"] = gpu_idx
        os.execvpe(
            py_bin,
            [py_bin, "-m", "app.worker", "--queues", "gpu", "--concurrency", "1", "--worker-id", worker_id],
            env,
        )

    if role == "worker-subtitle":
        worker_id = "subtitle-1"
        env["APP_WORKER_ID"] = worker_id
        env["CUDA_VISIBLE_DEVICES"] = primary_gpu
        env.setdefault("HF_CAPTION_VIDEO_ENCODER", "auto")
        env.setdefault("HF_CAPTION_NVENC_PRESET", "p5")
        env.setdefault("HF_CAPTION_NVENC_CQ", "24")
        env.setdefault("HF_CAPTION_FFMPEG_THREADS", "4")
        os.execvpe(
            py_bin,
            [py_bin, "-m", "app.worker", "--queues", "subtitle", "--concurrency", "2", "--worker-id", worker_id],
            env,
        )

    if role == "worker-cpu":
        worker_id = "cpu-1"
        env["APP_WORKER_ID"] = worker_id
        env["CUDA_VISIBLE_DEVICES"] = ""
        os.execvpe(
            py_bin,
            [py_bin, "-m", "app.worker", "--queues", "cpu", "--concurrency", "2", "--worker-id", worker_id],
            env,
        )

    if role == "worker-content-safety":
        worker_id = "content-safety-1"
        env["APP_WORKER_ID"] = worker_id
        cs_device = str(env.get("CONTENT_SAFETY_DEVICE") or "cpu").strip().lower()
        env["CUDA_VISIBLE_DEVICES"] = primary_gpu if cs_device.startswith("cuda") else ""
        if cs_device.startswith("cuda"):
            env["APP_GPU_INDEX"] = primary_gpu
        os.execvpe(
            py_bin,
            [
                py_bin,
                "-m",
                "app.worker",
                "--queues",
                "content_safety",
                "--concurrency",
                "1",
                "--worker-id",
                worker_id,
            ],
            env,
        )

    if role == "worker-io":
        worker_id = "io-1"
        env["APP_WORKER_ID"] = worker_id
        env["CUDA_VISIBLE_DEVICES"] = ""
        os.execvpe(
            py_bin,
            [py_bin, "-m", "app.worker", "--queues", "io", "--concurrency", "4", "--worker-id", worker_id],
            env,
        )

    print(f"[run_role] unknown role: {role}", file=sys.stderr, flush=True)
    sys.exit(78)


if __name__ == "__main__":
    main()
