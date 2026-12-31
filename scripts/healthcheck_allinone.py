#!/usr/bin/env python3
"""Aggregated health check for KB-AI single-container 9-process (cloud-queue) runtime."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

APP_ROOT = Path(os.getenv("KB_AI_APP_ROOT") or Path(__file__).resolve().parents[1]).resolve()
sys.path.insert(0, str(APP_ROOT / "deploy" / "allinone"))
from run_role import api_health_url, load_runtime_env_file  # noqa: E402


EXPECTED_ROLES = {
    "hf-renderer",
    "hf-caption-renderer",
    "kb-ai",
    "worker-subtitle",
    "worker-cpu",
    "worker-content-safety",
    "worker-io",
}

ONE_SHOT_ROLES = {
    "trt-auto-builder",
}


def load_runtime_env_if_needed(app_root: Path) -> None:
    if os.environ.get("APP_DATA_DIR") or os.environ.get("KB_RUNTIME_DIR"):
        load_runtime_env_file(os.environ)
        return
    for data_dir in (
        app_root / "runtime" / "data", Path("/runtime/data"),
        Path("/root/autodl-tmp/kb-ai/data"), app_root / "backend" / "data",
    ):
        if (data_dir / ".runtime.env").is_file():
            load_runtime_env_file(os.environ, data_dir)
            return


def check_http_json(url: str) -> dict:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=4.0) as resp:
        if int(resp.status) != 200:
            raise RuntimeError(f"{url} returned HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))


def check_supervisor_roles(run_dir: Path) -> list[str]:
    cmd = ["supervisorctl", "-s", f"unix://{run_dir / 'kb-supervisor.sock'}", "status"]
    completed = subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if completed.returncode not in {0, 3}:
        raise RuntimeError(f"supervisorctl status failed: {completed.stderr or completed.stdout}")

    running_roles: set[str] = set()
    not_running: list[str] = []
    for raw in completed.stdout.splitlines():
        parts = raw.split()
        if len(parts) < 2:
            continue
        name, state = parts[0], parts[1]
        if name in ONE_SHOT_ROLES:
            if state not in {"RUNNING", "STARTING", "EXITED"}:
                not_running.append(f"{name}={state}")
            continue
        if state == "RUNNING":
            running_roles.add(name)
        else:
            not_running.append(f"{name}={state}")

    slots_default = int(os.environ.get("APP_GPU_SLOTS_PER_DEVICE") or "2")
    worker_config = run_dir / "kb-supervisord.d" / "gpu-workers.conf"
    gpu_roles = (
        set(re.findall(r"^\[program:(worker-gpu-\d+-\d+)\]$", worker_config.read_text(), re.M))
        if worker_config.is_file()
        else {f"worker-gpu-0-{slot}" for slot in range(1, slots_default + 1)}
    )
    missing = sorted((EXPECTED_ROLES | gpu_roles) - running_roles)
    if missing or not_running:
        raise RuntimeError(f"Supervisor roles unhealthy: missing={missing} abnormal={not_running}")
    return sorted(running_roles)


def check_sqlite(db_path: Path) -> str:
    if not db_path.is_file():
        raise RuntimeError(f"SQLite DB missing: {db_path}")
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return mode
    finally:
        conn.close()


def main() -> None:
    app_root = APP_ROOT
    load_runtime_env_if_needed(app_root)
    kb_port = os.getenv("KB_PORT", "8777").strip() or "8777"
    bind_host = os.getenv("KB_BIND_INNER_HOST") or "0.0.0.0"
    cover_port = os.getenv("HF_COVER_INTERNAL_PORT", "8847").strip() or "8847"
    caption_port = os.getenv("HF_CAPTION_INTERNAL_PORT", "8848").strip() or "8848"
    runtime_dir = Path(os.getenv("KB_RUNTIME_DIR") or (app_root / "runtime"))
    run_dir = Path(os.getenv("KB_RUN_DIR") or (runtime_dir / "run"))
    data_dir = Path(os.getenv("APP_DATA_DIR") or (app_root / "backend" / "data"))
    db_path = Path(os.getenv("APP_DB_PATH") or (data_dir / "app.db"))

    roles = check_supervisor_roles(run_dir)
    api_health = check_http_json(api_health_url(bind_host, kb_port))
    cover_health = check_http_json(f"http://127.0.0.1:{cover_port}/health")
    caption_health = check_http_json(f"http://127.0.0.1:{caption_port}/health")
    journal_mode = check_sqlite(db_path)

    summary = {
        "ok": True,
        "roles_running": len(roles),
        "roles": roles,
        "api": api_health.get("status"),
        "cover_renderer": cover_health.get("ok", True),
        "caption_renderer": caption_health.get("ok", True),
        "sqlite_journal": journal_mode,
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        sys.exit(1)
