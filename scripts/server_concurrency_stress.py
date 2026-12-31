"""Run opt-in server worker concurrency checks.

This script is intended to run on the Linux server host while the app is up and
APP_ENABLE_STRESS_TASKS=true is temporarily enabled.

Example:
    python3 scripts/server_concurrency_stress.py \
        --base-url http://127.0.0.1:8777 \
        --db /opt/kb-ai/runtime/data/app.db
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sqlite3
import statistics
import subprocess
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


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


def gpu_sample() -> tuple[int | None, int | None]:
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.STDOUT,
        ).strip()
        memory, utilization = output.splitlines()[0].split(",")
        return int(memory.strip()), int(utilization.strip())
    except Exception:
        return None, None


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def task_rows(db_path: Path, task_ids: list[str]) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in task_ids)
    sql = (
        "SELECT task_id, task_type, queue_name, status, worker_id, created_at, started_at, finished_at, "
        "attempts, max_attempts, error, result_json "
        f"FROM async_tasks WHERE task_id IN ({placeholders}) ORDER BY datetime(created_at)"
    )
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, task_ids)]


def max_overlap(rows: list[dict[str, Any]]) -> int:
    events: list[tuple[datetime, int]] = []
    for row in rows:
        started_at = parse_datetime(row.get("started_at"))
        finished_at = parse_datetime(row.get("finished_at"))
        if started_at and finished_at:
            events.append((started_at, 1))
            events.append((finished_at, -1))
    events.sort(key=lambda item: (item[0], item[1]))
    current = 0
    peak = 0
    for _, delta in events:
        current += delta
        peak = max(peak, current)
    return peak


def wall_span(rows: list[dict[str, Any]]) -> float | None:
    starts = [parse_datetime(row.get("started_at")) for row in rows if parse_datetime(row.get("started_at"))]
    finishes = [parse_datetime(row.get("finished_at")) for row in rows if parse_datetime(row.get("finished_at"))]
    if not starts or not finishes:
        return None
    return (max(finishes) - min(starts)).total_seconds()


def poll_tasks(base_url: str, task_ids: list[str], timeout_seconds: float) -> tuple[dict[str, str], list[dict[str, Any]]]:
    deadline = time.time() + timeout_seconds
    statuses = {task_id: "unknown" for task_id in task_ids}
    samples: list[dict[str, Any]] = []
    while time.time() < deadline:
        memory, utilization = gpu_sample()
        samples.append({"t": time.time(), "memory_mib": memory, "gpu_util_pct": utilization})
        all_done = True
        for task_id in task_ids:
            info = http_json(base_url, "GET", f"/tasks/{task_id}", timeout=10)
            statuses[task_id] = str(info.get("status") or "")
            if statuses[task_id] not in TERMINAL_STATUSES:
                all_done = False
        if all_done:
            break
        time.sleep(0.5)
    return statuses, samples


def run_case(
    base_url: str,
    db_path: Path,
    name: str,
    payload: dict[str, Any],
    expected_overlap: int | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    print(f"CASE_START {name} {json.dumps(payload, ensure_ascii=False)}", flush=True)
    created = http_json(base_url, "POST", "/api/stress/tasks", payload)
    task_ids = list(created["task_ids"])
    statuses, samples = poll_tasks(base_url, task_ids, timeout_seconds)
    rows = task_rows(db_path, task_ids)
    overlap = max_overlap(rows)
    failures = [row for row in rows if row.get("status") != "completed"]
    peak_memory = max((sample["memory_mib"] for sample in samples if sample["memory_mib"] is not None), default=None)
    peak_utilization = max((sample["gpu_util_pct"] for sample in samples if sample["gpu_util_pct"] is not None), default=None)
    result = {
        "name": name,
        "task_ids": task_ids,
        "statuses": statuses,
        "max_overlap": overlap,
        "expected_overlap": expected_overlap,
        "wall_span_sec": round(wall_span(rows) or 0, 3),
        "peak_gpu_memory_mib": peak_memory,
        "peak_gpu_util_pct": peak_utilization,
        "passed": not failures and (expected_overlap is None or overlap == expected_overlap),
    }
    print(f"CASE_RESULT {json.dumps(result, ensure_ascii=False)}", flush=True)
    return result


def _submit_one(base_url: str, spec: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    payload = dict(spec["payload"])
    payload["count"] = 1
    payload["label"] = spec["label"]
    created = http_json(base_url, "POST", "/api/stress/tasks", payload, timeout=20)
    return {
        "label": spec["label"],
        "queue": payload["queue"],
        "latency_sec": time.perf_counter() - started,
        "task_id": created["task_ids"][0],
    }


def run_burst_case(base_url: str, db_path: Path) -> dict[str, Any]:
    specs: list[dict[str, Any]] = []
    for index in range(8):
        specs.append({"label": f"burst-gpu-{index + 1}", "payload": {"queue": "gpu", "duration_sec": 6, "gpu_memory_mb": 512}})
    for index in range(8):
        specs.append({"label": f"burst-cpu-{index + 1}", "payload": {"queue": "cpu", "duration_sec": 4, "cpu_burn": False}})
    for index in range(16):
        specs.append({"label": f"burst-io-{index + 1}", "payload": {"queue": "io", "duration_sec": 4}})

    print("CASE_START burst_32_tasks_16_clients", flush=True)
    submit_started = time.perf_counter()
    submitted: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
        futures = [executor.submit(_submit_one, base_url, spec) for spec in specs]
        for future in concurrent.futures.as_completed(futures):
            submitted.append(future.result())
    submit_wall = time.perf_counter() - submit_started
    task_ids = [item["task_id"] for item in submitted]
    latencies = [item["latency_sec"] for item in submitted]
    statuses, samples = poll_tasks(base_url, task_ids, timeout_seconds=240)
    rows = task_rows(db_path, task_ids)
    by_queue = {queue: [row for row in rows if row.get("queue_name") == queue] for queue in ("gpu", "cpu", "io")}

    peak_memory = max((sample["memory_mib"] for sample in samples if sample["memory_mib"] is not None), default=None)
    peak_utilization = max((sample["gpu_util_pct"] for sample in samples if sample["gpu_util_pct"] is not None), default=None)
    p95_latency = statistics.quantiles(latencies, n=20)[-1] if len(latencies) >= 2 else latencies[0]
    result = {
        "name": "burst_32_tasks_16_clients",
        "submitted": len(submitted),
        "submit_wall_sec": round(submit_wall, 3),
        "max_submit_latency_sec": round(max(latencies), 3),
        "p95_submit_latency_sec": round(p95_latency, 3),
        "statuses": statuses,
        "gpu_overlap": max_overlap(by_queue["gpu"]),
        "cpu_overlap": max_overlap(by_queue["cpu"]),
        "io_overlap": max_overlap(by_queue["io"]),
        "wall_span_sec": round(wall_span(rows) or 0, 3),
        "peak_gpu_memory_mib": peak_memory,
        "peak_gpu_util_pct": peak_utilization,
        "passed": (
            len(submitted) == 32
            and all(row.get("status") == "completed" for row in rows)
            and max_overlap(by_queue["gpu"]) == 2
            and max_overlap(by_queue["cpu"]) == 2
            and max_overlap(by_queue["io"]) == 4
            and p95_latency < 3
        ),
    }
    print(f"CASE_RESULT {json.dumps(result, ensure_ascii=False)}", flush=True)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run KB-AI server concurrency stress checks.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8777")
    parser.add_argument("--db", default="/opt/kb-ai/runtime/data/app.db", type=Path)
    args = parser.parse_args()

    print(f"HEALTH {http_json(args.base_url, 'GET', '/health')}", flush=True)
    print(f"GPU_BEFORE {gpu_sample()}", flush=True)

    results = [
        run_case(
            args.base_url,
            args.db,
            "cpu_4x6s_expect_2",
            {"queue": "cpu", "count": 4, "duration_sec": 6, "label": "cpu-4x6", "cpu_burn": False},
            expected_overlap=2,
            timeout_seconds=90,
        ),
        run_case(
            args.base_url,
            args.db,
            "io_8x6s_expect_4",
            {"queue": "io", "count": 8, "duration_sec": 6, "label": "io-8x6"},
            expected_overlap=4,
            timeout_seconds=90,
        ),
        run_case(
            args.base_url,
            args.db,
            "gpu_4x8s_1g_expect_2",
            {"queue": "gpu", "count": 4, "duration_sec": 8, "label": "gpu-4x8-1g", "gpu_memory_mb": 1024},
            expected_overlap=2,
            timeout_seconds=160,
        ),
        run_case(
            args.base_url,
            args.db,
            "gpu_4x7s_7g_expect_2",
            {"queue": "gpu", "count": 4, "duration_sec": 7, "label": "gpu-4x7s-7g", "gpu_memory_mb": 7000},
            expected_overlap=2,
            timeout_seconds=180,
        ),
        run_burst_case(args.base_url, args.db),
    ]
    print(f"GPU_AFTER {gpu_sample()}", flush=True)
    print("SUMMARY_JSON")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
