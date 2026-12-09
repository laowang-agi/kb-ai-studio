"""Exercise queued-task recovery after an active GPU worker is killed.

Run this on the Linux server while stress routes are enabled and the task/GPU
slot leases are temporarily short, for example:

    APP_ENABLE_STRESS_TASKS=true APP_TASK_LEASE_SECONDS=60 APP_GPU_SLOT_LEASE_SECONDS=60 \
      docker compose -f deploy/legacy-compose/docker-compose.release.yml up -d
    python3 scripts/server_worker_recovery_stress.py

The script submits one long GPU stress task with max_attempts=2, waits until a
GPU worker owns both the task lease and a GPU slot, kills that worker, then
waits for another worker to reclaim and complete the task.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
WORKER_SERVICE_MAP = {
    "gpu-0-1": "kb-ai-worker-gpu-0-1",
    "gpu-0-2": "kb-ai-worker-gpu-0-2",
}


def http_json(base_url: str, method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> Any:
    data = None
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base_url.rstrip("/") + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
        return json.loads(raw) if raw else None


def db_row(db_path: Path, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(sql, params).fetchone()
        return dict(row) if row is not None else None


def task_row(db_path: Path, task_id: str) -> dict[str, Any] | None:
    return db_row(
        db_path,
        """
        SELECT task_id, task_type, queue_name, status, worker_id, lease_expires_at,
               attempts, max_attempts, started_at, finished_at, updated_at, error, result_json
        FROM async_tasks
        WHERE task_id = ?
        """,
        (task_id,),
    )


def gpu_slot_row(db_path: Path, task_id: str) -> dict[str, Any] | None:
    return db_row(
        db_path,
        """
        SELECT id, worker_id, task_id, task_kind, gpu_index, acquired_at, lease_expires_at
        FROM gpu_task_slots
        WHERE task_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (task_id,),
    )


def run_compose(app_dir: Path, compose_file: str, *args: str) -> None:
    command = ["docker", "compose", "-f", compose_file, *args]
    print(f"DOCKER {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=app_dir, check=True)


def service_for_worker(worker_id: str) -> str:
    prefix = str(worker_id or "").split(":", 1)[0]
    if prefix in WORKER_SERVICE_MAP:
        return WORKER_SERVICE_MAP[prefix]
    if re.fullmatch(r"gpu-\d+(?:-\d+)?", prefix):
        return f"kb-ai-worker-{prefix}"
    raise RuntimeError(f"Cannot map worker_id={worker_id!r} to a compose service")


def wait_for_active_gpu_owner(db_path: Path, task_id: str, timeout_seconds: float) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.time() + timeout_seconds
    last_task: dict[str, Any] | None = None
    last_slot: dict[str, Any] | None = None
    while time.time() < deadline:
        last_task = task_row(db_path, task_id)
        last_slot = gpu_slot_row(db_path, task_id)
        if (
            last_task
            and last_task.get("status") == "running"
            and str(last_task.get("worker_id") or "")
            and last_slot
            and str(last_slot.get("worker_id") or "")
        ):
            return last_task, last_slot
        time.sleep(0.5)
    raise TimeoutError(f"Task did not acquire a GPU owner in time: task={last_task}, slot={last_slot}")


def wait_for_retry_or_terminal(db_path: Path, task_id: str, timeout_seconds: float) -> tuple[dict[str, Any], str]:
    deadline = time.time() + timeout_seconds
    retry_worker = ""
    last: dict[str, Any] | None = None
    while time.time() < deadline:
        last = task_row(db_path, task_id)
        if last:
            attempts = int(last.get("attempts") or 0)
            worker_id = str(last.get("worker_id") or "")
            status = str(last.get("status") or "")
            if status == "running" and attempts >= 2 and worker_id:
                retry_worker = worker_id
            if status in TERMINAL_STATUSES:
                return last, retry_worker
        time.sleep(1)
    raise TimeoutError(f"Task did not finish after worker kill: task={last}, retry_worker={retry_worker!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Kill an active GPU worker and verify queued-task recovery.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8777")
    parser.add_argument("--db", default="/opt/kb-ai/runtime/data/app.db", type=Path)
    parser.add_argument("--app-dir", default="/opt/kb-ai/app", type=Path)
    parser.add_argument("--compose-file", default="deploy/legacy-compose/docker-compose.release.yml")
    parser.add_argument("--duration-sec", default=35.0, type=float)
    parser.add_argument("--gpu-memory-mb", default=512, type=int)
    parser.add_argument("--owner-timeout-sec", default=45.0, type=float)
    parser.add_argument("--finish-timeout-sec", default=180.0, type=float)
    args = parser.parse_args()

    print(f"HEALTH {http_json(args.base_url, 'GET', '/health')}", flush=True)
    payload = {
        "queue": "gpu",
        "count": 1,
        "duration_sec": args.duration_sec,
        "label": "worker-kill-retry",
        "gpu_memory_mb": args.gpu_memory_mb,
        "max_attempts": 2,
    }
    created = http_json(args.base_url, "POST", "/api/stress/tasks", payload, timeout=30)
    task_id = str(created["task_ids"][0])
    print(f"TASK_CREATED {task_id}", flush=True)

    killed_service = ""
    first_task, first_slot = wait_for_active_gpu_owner(args.db, task_id, args.owner_timeout_sec)
    first_worker = str(first_task["worker_id"])
    killed_service = service_for_worker(first_worker)
    print(f"TASK_OWNER {json.dumps({'task': first_task, 'slot': first_slot, 'service': killed_service}, ensure_ascii=False)}", flush=True)

    try:
        run_compose(args.app_dir, args.compose_file, "kill", "-s", "SIGKILL", killed_service)
        run_compose(args.app_dir, args.compose_file, "stop", "-t", "0", killed_service)
        final_task, retry_worker = wait_for_retry_or_terminal(args.db, task_id, args.finish_timeout_sec)
        passed = (
            final_task.get("status") == "completed"
            and int(final_task.get("attempts") or 0) >= 2
            and bool(retry_worker)
            and retry_worker != first_worker
        )
        result = {
            "task_id": task_id,
            "first_worker": first_worker,
            "killed_service": killed_service,
            "retry_worker": retry_worker,
            "final_status": final_task.get("status"),
            "attempts": final_task.get("attempts"),
            "max_attempts": final_task.get("max_attempts"),
            "error": final_task.get("error"),
            "passed": passed,
        }
        print(f"RECOVERY_RESULT {json.dumps(result, ensure_ascii=False)}", flush=True)
        return 0 if passed else 1
    finally:
        if killed_service:
            try:
                run_compose(args.app_dir, args.compose_file, "start", killed_service)
            except Exception as exc:
                print(f"RESTORE_FAILED {killed_service}: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
