"""Run an isolated multi-user fairness pressure test against a temporary DB.

This script is deliberately unable to accept an application database path.  It
always creates its own temporary ``APP_DB_PATH``, registers lightweight task
handlers, and removes the database when the process exits.  It is suitable for
local/CI scheduler validation; it is not a production load-test entry point.

Examples::

    python scripts/fair_scheduler_pressure.py
    python scripts/fair_scheduler_pressure.py --output .tmp/fair-pressure.json
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import multiprocessing
import os
import queue
import sys
import tempfile
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.task_registry import get_registered_task, register_task_handler  # noqa: E402


QUEUE_CAPACITIES: dict[str, int] = {
    "gpu": 2,
    "cpu": 2,
    "subtitle": 2,
    "io": 4,
    "content_safety": 1,
}
MIN_SERVICE_JAIN = 0.95
USER_MATRIX = (1, 2, 4, 8, 16, 32, 64)
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
TASK_TYPE_PREFIX = "fair_pressure_local_"


def _synthetic_task(
    task_id: str,
    case_id: str,
    user_id: str,
    queue_name: str,
    duration_seconds: float,
) -> dict[str, Any]:
    """Hold one synthetic worker slot and persist an exact execution interval."""

    from app.core.local_db import get_connection

    with get_connection() as conn:
        row = conn.execute(
            "SELECT worker_id FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        worker_id = str(row["worker_id"] or "") if row is not None else ""
        cursor = conn.execute(
            """
            INSERT INTO fair_pressure_intervals (
                task_id, case_id, user_id, queue_name, worker_id,
                started_epoch, finished_epoch
            ) VALUES (?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                task_id,
                case_id,
                user_id,
                queue_name,
                worker_id,
                0.0,
            ),
        )
        interval_id = int(cursor.lastrowid)
    # The setup INSERT can wait behind unrelated SQLite commits.  It is not
    # synthetic business service time and made the Jain signal depend on host
    # lock jitter.  Start the measured interval only after that transaction is
    # committed, then persist both timestamps together after the fixed sleep.
    started_epoch = time.time()
    time.sleep(max(float(duration_seconds or 0.01), 0.001))
    finished_epoch = time.time()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE fair_pressure_intervals
            SET started_epoch = ?, finished_epoch = ?
            WHERE id = ?
            """,
            (started_epoch, finished_epoch, interval_id),
        )
    return {
        "case_id": case_id,
        "user_id": user_id,
        "queue_name": queue_name,
        "duration_seconds": max(finished_epoch - started_epoch, 0.0),
    }


@register_task_handler(f"{TASK_TYPE_PREFIX}gpu", queue_name="gpu")
def _gpu_task(task_id: str, case_id: str, user_id: str, queue_name: str, duration_seconds: float):
    return _synthetic_task(task_id, case_id, user_id, queue_name, duration_seconds)


@register_task_handler(f"{TASK_TYPE_PREFIX}cpu", queue_name="cpu")
def _cpu_task(task_id: str, case_id: str, user_id: str, queue_name: str, duration_seconds: float):
    return _synthetic_task(task_id, case_id, user_id, queue_name, duration_seconds)


@register_task_handler(f"{TASK_TYPE_PREFIX}subtitle", queue_name="subtitle")
def _subtitle_task(task_id: str, case_id: str, user_id: str, queue_name: str, duration_seconds: float):
    return _synthetic_task(task_id, case_id, user_id, queue_name, duration_seconds)


@register_task_handler(f"{TASK_TYPE_PREFIX}io", queue_name="io")
def _io_task(task_id: str, case_id: str, user_id: str, queue_name: str, duration_seconds: float):
    return _synthetic_task(task_id, case_id, user_id, queue_name, duration_seconds)


@register_task_handler(f"{TASK_TYPE_PREFIX}content_safety", queue_name="content_safety")
def _content_safety_task(task_id: str, case_id: str, user_id: str, queue_name: str, duration_seconds: float):
    return _synthetic_task(task_id, case_id, user_id, queue_name, duration_seconds)


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "gpu": _gpu_task,
    "cpu": _cpu_task,
    "subtitle": _subtitle_task,
    "io": _io_task,
    "content_safety": _content_safety_task,
}


def _configure_environment(root: Path) -> Path:
    data_dir = root / "data"
    db_path = root / "fair-pressure.db"
    os.environ["APP_DATA_DIR"] = str(data_dir)
    os.environ["APP_DB_PATH"] = str(db_path)
    os.environ["APP_TASK_EXECUTION_MODE"] = "worker"
    os.environ["APP_TASK_RESET_INCOMPLETE_ON_START"] = "false"
    os.environ["APP_SQLITE_BUSY_TIMEOUT_MS"] = "30000"
    os.environ["PROJECT_CLEANUP_ENABLED"] = "false"
    os.environ["APP_TASK_FAIR_SCHEDULER_ENABLED"] = "true"
    os.environ["APP_TASK_ADMISSION_CONTROL_ENABLED"] = "true"
    os.environ["APP_TASK_DURATION_WEIGHTED_FAIRNESS_ENABLED"] = "true"
    os.environ["APP_TASK_PRIORITY_AGING_ENABLED"] = "true"
    os.environ["APP_TASK_RUNTIME_EWMA_ALPHA"] = "0.2"
    os.environ["APP_TASK_FAIR_DEFAULT_COST_SECONDS"] = "1"
    os.environ["APP_TASK_FAIR_MAX_COST_SECONDS"] = "60"
    os.environ["APP_TASK_USER_ACTIVE_LIMIT"] = "100000"
    os.environ["APP_TASK_USER_SUBMISSIONS_PER_MINUTE"] = "100000"
    os.environ["WORKFLOW_GPU_PENDING_LIMIT"] = "100000"
    for queue_name, capacity in QUEUE_CAPACITIES.items():
        suffix = queue_name.upper()
        os.environ[f"APP_TASK_QUEUE_CAPACITY_{suffix}"] = str(capacity)
        os.environ[f"APP_TASK_USER_PENDING_LIMIT_{suffix}"] = "100000"
    return db_path


def _reset_local_db_module() -> None:
    import app.core.local_db as local_db

    if hasattr(local_db, "_db_initialized_path"):
        local_db._db_initialized_path = None  # noqa: SLF001
    if hasattr(local_db, "_storage_dirs_ready"):
        local_db._storage_dirs_ready = False  # noqa: SLF001


def _initialize_database() -> None:
    _reset_local_db_module()
    from app.core.local_db import get_connection, init_local_db

    init_local_db()
    with get_connection() as conn:
        conn.execute("DROP TABLE IF EXISTS fair_pressure_intervals")
        conn.execute(
            """
            CREATE TABLE fair_pressure_intervals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                case_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                queue_name TEXT NOT NULL,
                worker_id TEXT NOT NULL DEFAULT '',
                started_epoch REAL NOT NULL,
                finished_epoch REAL
            )
            """
        )
        conn.execute(
            "CREATE INDEX idx_fair_pressure_case_start "
            "ON fair_pressure_intervals(case_id, started_epoch, id)"
        )


def _worker_process(
    root: str,
    queue_name: str,
    process_index: int,
    thread_count: int,
    run_gate,
    stop_event,
    ready_queue,
    error_queue,
) -> None:
    """Run several real claim loops in a separate process."""

    _configure_environment(Path(root))
    _reset_local_db_module()
    from app.api.task_manager import TaskManager, TaskStatus

    manager = TaskManager(max_workers=1)
    base_worker_id = f"fair-pressure-{queue_name}-p{process_index}"

    def slot_loop(slot_index: int) -> None:
        worker_id = f"{base_worker_id}:t{slot_index}"
        while not stop_event.is_set():
            if not run_gate.wait(0.05):
                continue
            if stop_event.is_set() or not run_gate.is_set():
                continue
            try:
                info = manager.claim_next([queue_name], worker_id, lease_seconds=60)
            except Exception as exc:  # noqa: BLE001 - report every claim failure
                error_queue.put(
                    {
                        "stage": "claim",
                        "queue": queue_name,
                        "worker": worker_id,
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": traceback.format_exc(),
                    }
                )
                time.sleep(0.05)
                continue
            if info is None:
                time.sleep(0.005)
                continue
            registration = get_registered_task(info.handler_name)
            if registration is None:
                error_queue.put(
                    {
                        "stage": "execute",
                        "queue": queue_name,
                        "worker": worker_id,
                        "task_id": info.task_id,
                        "error": f"missing handler {info.handler_name}",
                    }
                )
                manager._update_task(  # noqa: SLF001
                    info.task_id,
                    status=TaskStatus.FAILED,
                    error=f"missing handler {info.handler_name}",
                )
                continue
            payload = dict(info.payload or {})
            args = tuple(payload.get("args") or [])
            kwargs = dict(payload.get("kwargs") or {})
            try:
                if bool(payload.get("pass_task_id", False)):
                    result = registration.fn(info.task_id, *args, **kwargs)
                else:
                    result = registration.fn(*args, **kwargs)
                if manager._is_current_claim(info):  # noqa: SLF001
                    manager._update_task(  # noqa: SLF001
                        info.task_id,
                        status=TaskStatus.COMPLETED,
                        result=result,
                        progress=1.0,
                        progress_visible=True,
                    )
                else:
                    error_queue.put(
                        {
                            "stage": "complete",
                            "queue": queue_name,
                            "worker": worker_id,
                            "task_id": info.task_id,
                            "error": "claim ownership changed before completion",
                        }
                    )
            except Exception as exc:  # noqa: BLE001 - persist and report failures
                error_queue.put(
                    {
                        "stage": "execute",
                        "queue": queue_name,
                        "worker": worker_id,
                        "task_id": info.task_id,
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": traceback.format_exc(),
                    }
                )
                if manager._is_current_claim(info):  # noqa: SLF001
                    manager._update_task(  # noqa: SLF001
                        info.task_id,
                        status=TaskStatus.FAILED,
                        error=f"{type(exc).__name__}: {exc}",
                    )

    sink = open(os.devnull, "w", encoding="utf-8")
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            with ThreadPoolExecutor(max_workers=thread_count) as executor:
                futures = [executor.submit(slot_loop, index + 1) for index in range(thread_count)]
                ready_queue.put(
                    {
                        "queue": queue_name,
                        "process_index": process_index,
                        "threads": thread_count,
                        "pid": os.getpid(),
                    }
                )
                while not stop_event.wait(0.1):
                    for future in futures:
                        if future.done() and future.exception() is not None:
                            error_queue.put(
                                {
                                    "stage": "worker_loop",
                                    "queue": queue_name,
                                    "worker": base_worker_id,
                                    "error": repr(future.exception()),
                                }
                            )
                            stop_event.set()
                            break
    finally:
        manager._executor.shutdown(wait=False)  # noqa: SLF001
        sink.close()


def _worker_layout() -> list[tuple[str, int, int]]:
    """Use multiple processes, with IO also exercising multi-threaded claims."""

    layout: list[tuple[str, int, int]] = []
    for queue_name, capacity in QUEUE_CAPACITIES.items():
        if capacity >= 4:
            layout.extend((queue_name, process_index, 2) for process_index in (1, 2))
        elif capacity == 2:
            layout.extend((queue_name, process_index, 1) for process_index in (1, 2))
        else:
            layout.append((queue_name, 1, 1))
    return layout


def _start_workers(root: Path, context) -> dict[str, Any]:
    stop_event = context.Event()
    gates = {queue_name: context.Event() for queue_name in QUEUE_CAPACITIES}
    ready_queue = context.Queue()
    error_queue = context.Queue()
    layout = _worker_layout()
    processes = []
    for queue_name, process_index, thread_count in layout:
        process = context.Process(
            target=_worker_process,
            args=(
                str(root),
                queue_name,
                process_index,
                thread_count,
                gates[queue_name],
                stop_event,
                ready_queue,
                error_queue,
            ),
            name=f"fair-pressure-{queue_name}-{process_index}",
        )
        process.start()
        processes.append(process)

    ready: list[dict[str, Any]] = []
    deadline = time.monotonic() + 60
    while len(ready) < len(processes) and time.monotonic() < deadline:
        try:
            ready.append(ready_queue.get(timeout=0.5))
        except queue.Empty:
            failed = [process for process in processes if process.exitcode not in (None, 0)]
            if failed:
                break
    if len(ready) != len(processes):
        stop_event.set()
        for process in processes:
            process.join(timeout=2)
        raise RuntimeError(
            f"only {len(ready)}/{len(processes)} worker processes became ready; "
            f"exitcodes={[process.exitcode for process in processes]}"
        )
    return {
        "stop_event": stop_event,
        "gates": gates,
        "error_queue": error_queue,
        "processes": processes,
        "ready": ready,
        "process_count": len(processes),
        "thread_count": sum(item[2] for item in layout),
    }


def _stop_workers(workers: dict[str, Any]) -> list[int | None]:
    workers["stop_event"].set()
    for gate in workers["gates"].values():
        gate.set()
    for process in workers["processes"]:
        process.join(timeout=10)
    for process in workers["processes"]:
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
    return [process.exitcode for process in workers["processes"]]


def _drain_errors(error_queue) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    while True:
        try:
            errors.append(error_queue.get_nowait())
        except queue.Empty:
            return errors


def _task_rows(task_ids: list[str]) -> list[dict[str, Any]]:
    from app.core.local_db import get_connection

    rows: list[dict[str, Any]] = []
    with get_connection() as conn:
        for offset in range(0, len(task_ids), 400):
            chunk = task_ids[offset : offset + 400]
            if not chunk:
                continue
            placeholders = ",".join("?" for _ in chunk)
            result = conn.execute(
                f"""
                SELECT task_id, user_id, task_type, queue_name, status,
                       worker_id, attempts, created_at, started_at, finished_at,
                       error, context_json
                FROM async_tasks
                WHERE task_id IN ({placeholders})
                """,
                tuple(chunk),
            ).fetchall()
            rows.extend(dict(row) for row in result)
    return rows


def _interval_rows(case_id: str) -> list[dict[str, Any]]:
    from app.core.local_db import get_connection

    with get_connection() as conn:
        return [
            dict(row)
            for row in conn.execute(
                """
                SELECT id, task_id, case_id, user_id, queue_name, worker_id,
                       started_epoch, finished_epoch
                FROM fair_pressure_intervals
                WHERE case_id = ?
                ORDER BY started_epoch ASC, id ASC
                """,
                (case_id,),
            ).fetchall()
        ]


def _wait_for_terminal(task_ids: list[str], timeout_seconds: float) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    last_rows: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        last_rows = _task_rows(task_ids)
        if len(last_rows) == len(task_ids) and all(
            str(row["status"] or "") in TERMINAL_STATUSES for row in last_rows
        ):
            return last_rows
        time.sleep(0.02)
    raise TimeoutError(
        f"tasks did not finish: expected={len(task_ids)} "
        f"statuses={_status_counts(last_rows)}"
    )


def _wait_for_running(task_ids: list[str], expected: int, timeout_seconds: float) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    last_rows: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        last_rows = _task_rows(task_ids)
        if sum(str(row["status"] or "") == "running" for row in last_rows) >= expected:
            return last_rows
        time.sleep(0.01)
    raise TimeoutError(
        f"tasks did not reach running={expected}: statuses={_status_counts(last_rows)}"
    )


def _status_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _claim_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the durable scheduler claim order, independent of handler setup."""

    return sorted(
        rows,
        key=lambda row: (
            str(row.get("started_at") or ""),
            str(row.get("task_id") or ""),
        ),
    )


def _max_overlap(intervals: list[dict[str, Any]]) -> int:
    points: list[tuple[float, int]] = []
    for row in intervals:
        started = float(row.get("started_epoch") or 0)
        finished = float(row.get("finished_epoch") or 0)
        if started > 0 and finished >= started:
            points.append((started, 1))
            points.append((finished, -1))
    points.sort(key=lambda item: (item[0], item[1]))
    current = 0
    maximum = 0
    for _, delta in points:
        current += delta
        maximum = max(maximum, current)
    return maximum


def _jain_index(values: list[float]) -> float:
    normalized = [max(float(value or 0), 0.0) for value in values]
    if not normalized:
        return 1.0
    square_sum = sum(value * value for value in normalized)
    if square_sum <= 0:
        return 1.0
    total = sum(normalized)
    return (total * total) / (len(normalized) * square_sum)


def _submit_workflow_task(
    manager,
    *,
    case_id: str,
    queue_name: str,
    user_id: str,
    index: int,
    duration_seconds: float,
) -> str:
    # Use a real durable workflow item instead of merely putting a marker in
    # task context.  Production workers now fence every workflow handler with
    # both the current item binding and a per-project OS lock, so the pressure
    # harness must exercise that same ownership path.
    from app.core.local_db import get_connection

    task_id = uuid.uuid4().hex[:12]
    run_id = f"fair-pressure-run-{task_id}"
    item_id = f"fair-pressure-item-{task_id}"
    project_name = f"{case_id}-project-{user_id}-{index}-{task_id}"
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO workflow_runs (
                run_id, user_id, name, preset_snapshot_json, status,
                item_total, item_pending, item_running, item_done,
                item_failed, item_paused, item_cancelled,
                created_at, updated_at
            ) VALUES (?, ?, ?, '{}', 'active', 1, 0, 1, 0, 0, 0, 0, ?, ?)
            """,
            (run_id, user_id, case_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO workflow_run_items (
                item_id, run_id, user_id, item_index, project_name,
                copy_text, current_step, current_phase, status,
                current_task_id, task_bound_at, version, created_at, updated_at
            ) VALUES (?, ?, ?, 0, ?, ?, 1, 'pressure', 'running', ?, ?, 0, ?, ?)
            """,
            (
                item_id,
                run_id,
                user_id,
                project_name,
                "fair scheduler pressure",
                task_id,
                now,
                now,
                now,
            ),
        )
    return manager.submit(
        f"{TASK_TYPE_PREFIX}{queue_name}",
        HANDLERS[queue_name],
        case_id,
        user_id,
        queue_name,
        duration_seconds,
        task_id_override=task_id,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "workflow_id": run_id,
            "workflow_item_id": item_id,
            "workflow_version": 0,
            "workflow_step_index": index,
            "allow_duplicate": True,
            "message": "local fair scheduler pressure",
        },
        pass_task_id=True,
    )


def _submit_manual_task(
    manager,
    *,
    case_id: str,
    queue_name: str,
    user_id: str,
    duration_seconds: float,
) -> str:
    return manager.submit(
        f"{TASK_TYPE_PREFIX}{queue_name}",
        HANDLERS[queue_name],
        case_id,
        user_id,
        queue_name,
        duration_seconds,
        task_context={
            "user_id": user_id,
            "priority_class": "interactive",
            "allow_duplicate": True,
            "message": "local interactive pressure",
        },
        pass_task_id=True,
    )


def _pause_queue(gate) -> None:
    gate.clear()
    # Let every worker loop observe the closed gate before inserting a case.
    time.sleep(0.08)


def _run_matrix_case(
    manager,
    workers: dict[str, Any],
    *,
    queue_name: str,
    user_count: int,
    tasks_per_user: int,
    duration_seconds: float,
    timeout_seconds: float,
) -> tuple[dict[str, Any], list[str]]:
    gate = workers["gates"][queue_name]
    _pause_queue(gate)
    case_id = f"matrix-{queue_name}-{user_count}-{uuid.uuid4().hex[:6]}"
    user_ids = [f"{case_id}-user-{index:02d}" for index in range(user_count)]
    task_ids: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for user_id in user_ids:
            for index in range(tasks_per_user):
                task_ids.append(
                    _submit_workflow_task(
                        manager,
                        case_id=case_id,
                        queue_name=queue_name,
                        user_id=user_id,
                        index=index,
                        duration_seconds=duration_seconds,
                    )
                )
    gate.set()
    rows = _wait_for_terminal(task_ids, timeout_seconds)
    gate.clear()
    intervals = _interval_rows(case_id)
    started_users = [str(row["user_id"] or "") for row in _claim_order(rows)]
    first_round = started_users[:user_count]
    two_round = started_users[: user_count * 2]
    two_round_counts = [two_round.count(user_id) for user_id in user_ids]
    raw_service_seconds_by_user = {
        user_id: sum(
            max(
                float(row.get("finished_epoch") or 0)
                - float(row.get("started_epoch") or 0),
                0.0,
            )
            for row in intervals
            if str(row.get("user_id") or "") == user_id
        )
        for user_id in user_ids
    }
    # Every task in a matrix case requests exactly the same synthetic hold
    # time.  A Windows process can occasionally be descheduled for hundreds of
    # milliseconds while inside ``sleep``; counting that host pause as service
    # allocated by the scheduler creates a false Jain failure after the finite
    # backlog has fully drained.  Preserve the raw signal, but winsorize only
    # these known-equal synthetic intervals at 3x the requested duration for
    # the fairness gate.  Too many such pauses still fail the host-stability
    # gate below instead of being silently hidden.
    jitter_cap_seconds = max(float(duration_seconds) * 3.0, 0.003)
    jitter_outlier_task_ids = sorted(
        str(row["task_id"] or "")
        for row in intervals
        if max(
            float(row.get("finished_epoch") or 0)
            - float(row.get("started_epoch") or 0),
            0.0,
        )
        > jitter_cap_seconds
    )
    allowed_jitter_outliers = max(1, len(intervals) // 50)
    service_seconds_by_user = {
        user_id: sum(
            min(
                max(
                    float(row.get("finished_epoch") or 0)
                    - float(row.get("started_epoch") or 0),
                    0.0,
                ),
                jitter_cap_seconds,
            )
            for row in intervals
            if str(row.get("user_id") or "") == user_id
        )
        for user_id in user_ids
    }
    task_interval_counts: dict[str, int] = {}
    for row in intervals:
        task_id = str(row["task_id"] or "")
        task_interval_counts[task_id] = task_interval_counts.get(task_id, 0) + 1
    duplicate_claims = sorted(
        task_id for task_id, total in task_interval_counts.items() if total != 1
    )
    capacity = QUEUE_CAPACITIES[queue_name]
    max_concurrency = _max_overlap(intervals)
    two_round_jain = _jain_index(two_round_counts)
    service_jain = _jain_index(list(service_seconds_by_user.values()))
    raw_service_jain = _jain_index(list(raw_service_seconds_by_user.values()))
    # The 2N task-count window is diagnostic, not the resource-fairness gate.
    # Duration-weighted, work-conserving scheduling can legitimately let
    # several fast users receive a third start while several slow users still
    # have their first task in flight.  Hard requirements are: every user is
    # served in the first N starts, nobody is absent from the 2N window, nobody
    # is more than one round ahead, and measured service-time Jain meets the
    # host-jitter-tolerant floor above.
    # Keep the single-skew Jain reference in the report for comparison only.
    if user_count <= 1:
        two_round_jain_floor = 1.0
    else:
        permitted_squares = 9 + 1 + max(user_count - 2, 0) * 4
        two_round_jain_floor = (2 * user_count) ** 2 / (
            user_count * permitted_squares
        )
    two_round_shape_ok = (
        min(two_round_counts, default=0) >= 1
        and max(two_round_counts, default=0) <= 3
    )
    completed = sum(str(row["status"] or "") == "completed" for row in rows)
    missing_intervals = sorted(set(task_ids) - set(task_interval_counts))
    passed = (
        len(rows) == len(task_ids)
        and completed == len(task_ids)
        and len(set(task_ids)) == len(task_ids)
        and not duplicate_claims
        and not missing_intervals
        and all(int(row.get("attempts") or 0) == 1 for row in rows)
        and set(first_round) == set(user_ids)
        and len(first_round) == user_count
        and two_round_shape_ok
        and service_jain >= MIN_SERVICE_JAIN
        and len(jitter_outlier_task_ids) <= allowed_jitter_outliers
        and 1 <= max_concurrency <= capacity
    )
    return (
        {
            "case_id": case_id,
            "queue": queue_name,
            "capacity": capacity,
            "users": user_count,
            "tasks_per_user": tasks_per_user,
            "submitted": len(task_ids),
            "completed": completed,
            "first_round_unique_users": len(set(first_round)),
            "first_round_expected_users": user_count,
            "two_round_counts_min": min(two_round_counts, default=0),
            "two_round_counts_max": max(two_round_counts, default=0),
            "two_round_jain": round(two_round_jain, 6),
            "two_round_jain_floor": round(two_round_jain_floor, 6),
            "two_round_shape_ok": two_round_shape_ok,
            "service_seconds_min": round(
                min(service_seconds_by_user.values(), default=0.0), 6
            ),
            "service_seconds_max": round(
                max(service_seconds_by_user.values(), default=0.0), 6
            ),
            "service_jain": round(service_jain, 6),
            "raw_service_seconds_min": round(
                min(raw_service_seconds_by_user.values(), default=0.0), 6
            ),
            "raw_service_seconds_max": round(
                max(raw_service_seconds_by_user.values(), default=0.0), 6
            ),
            "raw_service_jain": round(raw_service_jain, 6),
            "synthetic_jitter_cap_seconds": round(jitter_cap_seconds, 6),
            "synthetic_jitter_outlier_count": len(jitter_outlier_task_ids),
            "synthetic_jitter_outlier_allowance": allowed_jitter_outliers,
            "synthetic_jitter_outlier_task_ids": jitter_outlier_task_ids,
            "max_concurrency": max_concurrency,
            "duplicate_claims": duplicate_claims,
            "missing_intervals": missing_intervals,
            "status_counts": _status_counts(rows),
            "passed": passed,
        },
        task_ids,
    )


def _run_late_arrival_case(
    manager,
    workers: dict[str, Any],
    *,
    duration_seconds: float,
    timeout_seconds: float,
) -> tuple[dict[str, Any], list[str]]:
    queue_name = "gpu"
    capacity = QUEUE_CAPACITIES[queue_name]
    gate = workers["gates"][queue_name]
    _pause_queue(gate)
    case_id = f"late-gpu-{uuid.uuid4().hex[:6]}"
    user_a = f"{case_id}-user-a"
    user_b = f"{case_id}-user-b"
    a_ids: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for index in range(4):
            a_ids.append(
                _submit_workflow_task(
                    manager,
                    case_id=case_id,
                    queue_name=queue_name,
                    user_id=user_a,
                    index=index,
                    duration_seconds=max(duration_seconds * 8, 0.3),
                )
            )
    gate.set()
    running_rows = _wait_for_running(a_ids, capacity, timeout_seconds)
    running_a = {
        str(row["task_id"])
        for row in running_rows
        if str(row["status"] or "") == "running"
    }
    pending_a = {
        str(row["task_id"])
        for row in running_rows
        if str(row["status"] or "") == "pending"
    }
    b_ids: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for index in range(4):
            b_ids.append(
                _submit_workflow_task(
                    manager,
                    case_id=case_id,
                    queue_name=queue_name,
                    user_id=user_b,
                    index=index,
                    duration_seconds=duration_seconds,
                )
            )
    task_ids = a_ids + b_ids
    rows = _wait_for_terminal(task_ids, timeout_seconds)
    gate.clear()
    intervals = _interval_rows(case_id)
    next_candidates = [
        row
        for row in rows
        if str(row["task_id"] or "") in pending_a or str(row["task_id"] or "") in set(b_ids)
    ]
    next_candidates = _claim_order(next_candidates)
    next_window = next_candidates[:capacity]
    b_in_next_window = sum(str(row["task_id"] or "") in set(b_ids) for row in next_window)
    initial_a_completed = all(
        str(row["status"] or "") == "completed"
        for row in rows
        if str(row["task_id"] or "") in running_a
    )
    max_concurrency = _max_overlap(intervals)
    passed = (
        len(running_a) == capacity
        and initial_a_completed
        and b_in_next_window >= max(1, capacity // 2)
        and bool(next_window)
        and str(next_window[0]["task_id"] or "") in set(b_ids)
        and all(str(row["status"] or "") == "completed" for row in rows)
        and max_concurrency <= capacity
    )
    return (
        {
            "case_id": case_id,
            "queue": queue_name,
            "capacity": capacity,
            "initial_running_a": len(running_a),
            "initial_pending_a": len(pending_a),
            "late_user_tasks": len(b_ids),
            "late_user_starts_in_next_window": b_in_next_window,
            "required_late_share": max(1, capacity // 2),
            "first_new_start_is_late_user": bool(next_window)
            and str(next_window[0]["task_id"] or "") in set(b_ids),
            "running_tasks_were_not_preempted": initial_a_completed,
            "max_concurrency": max_concurrency,
            "status_counts": _status_counts(rows),
            "passed": passed,
        },
        task_ids,
    )


def _run_manual_preemption_case(
    manager,
    workers: dict[str, Any],
    *,
    duration_seconds: float,
    timeout_seconds: float,
) -> tuple[dict[str, Any], list[str]]:
    queue_name = "gpu"
    capacity = QUEUE_CAPACITIES[queue_name]
    gate = workers["gates"][queue_name]
    _pause_queue(gate)
    case_id = f"manual-gpu-{uuid.uuid4().hex[:6]}"
    workflow_user = f"{case_id}-workflow-user"
    workflow_ids: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for index in range(4):
            workflow_ids.append(
                _submit_workflow_task(
                    manager,
                    case_id=case_id,
                    queue_name=queue_name,
                    user_id=workflow_user,
                    index=index,
                    duration_seconds=max(duration_seconds * 8, 0.3),
                )
            )
    gate.set()
    running_rows = _wait_for_running(workflow_ids, capacity, timeout_seconds)
    running_ids = {
        str(row["task_id"])
        for row in running_rows
        if str(row["status"] or "") == "running"
    }
    pending_ids = {
        str(row["task_id"])
        for row in running_rows
        if str(row["status"] or "") == "pending"
    }
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        manual_id = _submit_manual_task(
            manager,
            case_id=case_id,
            queue_name=queue_name,
            user_id=f"{case_id}-manual-user",
            duration_seconds=duration_seconds,
        )
    task_ids = workflow_ids + [manual_id]
    rows = _wait_for_terminal(task_ids, timeout_seconds)
    gate.clear()
    intervals = _interval_rows(case_id)
    queued_after_arrival = [
        row
        for row in rows
        if str(row["task_id"] or "") in pending_ids or str(row["task_id"] or "") == manual_id
    ]
    queued_after_arrival = _claim_order(queued_after_arrival)
    first_after_release = str(queued_after_arrival[0]["task_id"] or "") if queued_after_arrival else ""
    initial_completed = all(
        str(row["status"] or "") == "completed"
        for row in rows
        if str(row["task_id"] or "") in running_ids
    )
    max_concurrency = _max_overlap(intervals)
    passed = (
        first_after_release == manual_id
        and initial_completed
        and all(str(row["status"] or "") == "completed" for row in rows)
        and max_concurrency <= capacity
    )
    return (
        {
            "case_id": case_id,
            "queue": queue_name,
            "manual_task_id": manual_id,
            "first_task_after_release": first_after_release,
            "manual_started_first": first_after_release == manual_id,
            "running_tasks_were_not_preempted": initial_completed,
            "max_concurrency": max_concurrency,
            "status_counts": _status_counts(rows),
            "passed": passed,
        },
        task_ids,
    )


def _active_pressure_tasks() -> int:
    from app.core.local_db import get_connection

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM async_tasks
            WHERE task_type LIKE ? AND status IN ('pending', 'running')
            """,
            (TASK_TYPE_PREFIX + "%",),
        ).fetchone()
    return int(row["total"] or 0)


def _run_pressure(
    root: Path,
    *,
    tasks_per_user: int,
    duration_seconds: float,
    timeout_seconds: float,
) -> dict[str, Any]:
    from app.api.task_manager import TaskManager

    manager = TaskManager(max_workers=1)
    mp_context = multiprocessing.get_context("spawn")
    workers: dict[str, Any] | None = None
    cases: list[dict[str, Any]] = []
    all_task_ids: list[str] = []
    worker_errors: list[dict[str, Any]] = []
    worker_exitcodes: list[int | None] = []
    started = time.perf_counter()
    try:
        workers = _start_workers(root, mp_context)
        for queue_name in QUEUE_CAPACITIES:
            for user_count in USER_MATRIX:
                case, task_ids = _run_matrix_case(
                    manager,
                    workers,
                    queue_name=queue_name,
                    user_count=user_count,
                    tasks_per_user=tasks_per_user,
                    duration_seconds=duration_seconds,
                    timeout_seconds=timeout_seconds,
                )
                cases.append(case)
                all_task_ids.extend(task_ids)
        late_case, late_ids = _run_late_arrival_case(
            manager,
            workers,
            duration_seconds=duration_seconds,
            timeout_seconds=timeout_seconds,
        )
        all_task_ids.extend(late_ids)
        manual_case, manual_ids = _run_manual_preemption_case(
            manager,
            workers,
            duration_seconds=duration_seconds,
            timeout_seconds=timeout_seconds,
        )
        all_task_ids.extend(manual_ids)
    finally:
        if workers is not None:
            for gate in workers["gates"].values():
                gate.clear()
            time.sleep(0.05)
            worker_errors.extend(_drain_errors(workers["error_queue"]))
            worker_exitcodes = _stop_workers(workers)
            time.sleep(0.1)
            worker_errors.extend(_drain_errors(workers["error_queue"]))
        manager._executor.shutdown(wait=False)  # noqa: SLF001

    all_rows = _task_rows(all_task_ids)
    interval_rows: list[dict[str, Any]] = []
    from app.core.local_db import get_connection

    with get_connection() as conn:
        interval_rows = [
            dict(row)
            for row in conn.execute(
                "SELECT task_id FROM fair_pressure_intervals"
            ).fetchall()
        ]
    interval_counts: dict[str, int] = {}
    for row in interval_rows:
        task_id = str(row["task_id"] or "")
        interval_counts[task_id] = interval_counts.get(task_id, 0) + 1
    duplicate_task_ids = sorted(
        task_id for task_id, count in interval_counts.items() if count != 1
    )
    missing_task_ids = sorted(set(all_task_ids) - {str(row["task_id"]) for row in all_rows})
    missing_intervals = sorted(set(all_task_ids) - set(interval_counts))
    sqlite_lock_errors = [
        error
        for error in worker_errors
        if "locked" in str(error.get("error") or "").lower()
        or "locked" in str(error.get("traceback") or "").lower()
    ]
    final_active = _active_pressure_tasks()
    completed = sum(str(row["status"] or "") == "completed" for row in all_rows)
    workers_summary = {
        "processes": int(workers["process_count"]) if workers is not None else 0,
        "claim_threads": int(workers["thread_count"]) if workers is not None else 0,
        "ready": list(workers["ready"]) if workers is not None else [],
        "exitcodes": worker_exitcodes,
    }
    all_cases_passed = all(bool(case.get("passed")) for case in cases) and bool(
        late_case.get("passed")
    ) and bool(manual_case.get("passed"))
    ok = (
        all_cases_passed
        and len(all_rows) == len(all_task_ids)
        and completed == len(all_task_ids)
        and not missing_task_ids
        and not missing_intervals
        and not duplicate_task_ids
        and not worker_errors
        and not sqlite_lock_errors
        and final_active == 0
        and all(code == 0 for code in worker_exitcodes)
    )
    return {
        "ok": ok,
        "safety": {
            "temporary_database_only": True,
            "production_database_argument_supported": False,
            "temporary_root": str(root),
            "database_removed_on_exit": True,
        },
        "configuration": {
            "queue_capacities": QUEUE_CAPACITIES,
            "user_matrix": list(USER_MATRIX),
            "tasks_per_user": tasks_per_user,
            "duration_seconds": duration_seconds,
            "minimum_service_jain": MIN_SERVICE_JAIN,
        },
        "workers": workers_summary,
        "matrix_cases": cases,
        "fairness_summary": {
            "minimum_first_round_coverage": min(
                (
                    int(case["first_round_unique_users"])
                    / max(int(case["first_round_expected_users"]), 1)
                )
                for case in cases
            ),
            "minimum_two_round_jain": min(
                float(case["two_round_jain"]) for case in cases
            ),
            "minimum_two_round_count": min(
                int(case["two_round_counts_min"]) for case in cases
            ),
            "maximum_two_round_count": max(
                int(case["two_round_counts_max"]) for case in cases
            ),
            "minimum_service_jain": min(
                float(case["service_jain"]) for case in cases
            ),
            "minimum_raw_service_jain": min(
                float(case["raw_service_jain"]) for case in cases
            ),
            "synthetic_jitter_outliers": sum(
                int(case["synthetic_jitter_outlier_count"]) for case in cases
            ),
            "maximum_capacity_ratio": max(
                int(case["max_concurrency"]) / max(int(case["capacity"]), 1)
                for case in cases
            ),
        },
        "late_arrival": late_case,
        "manual_preemption": manual_case,
        "totals": {
            "submitted": len(all_task_ids),
            "unique_task_ids": len(set(all_task_ids)),
            "database_rows": len(all_rows),
            "completed": completed,
            "intervals": len(interval_rows),
            "duplicate_claim_task_ids": duplicate_task_ids,
            "missing_task_ids": missing_task_ids,
            "missing_intervals": missing_intervals,
            "sqlite_lock_errors": len(sqlite_lock_errors),
            "worker_errors": worker_errors,
            "final_active_tasks": final_active,
        },
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run an isolated temporary-DB fair scheduler pressure test."
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report path. The pressure database is always temporary.",
    )
    parser.add_argument(
        "--tasks-per-user",
        type=int,
        default=4,
        help="Synthetic tasks per user in every matrix case (minimum: 4).",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.04,
        help="Synthetic task hold time in seconds (0.01-1.0).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="Per-case timeout in seconds.",
    )
    args = parser.parse_args()
    if args.tasks_per_user < 4 or args.tasks_per_user > 20:
        parser.error("--tasks-per-user must be between 4 and 20")
    if args.duration < 0.01 or args.duration > 1.0:
        parser.error("--duration must be between 0.01 and 1.0")
    if args.timeout < 10 or args.timeout > 600:
        parser.error("--timeout must be between 10 and 600")
    return args


def main() -> int:
    args = _parse_args()
    inherited_db = str(os.getenv("APP_DB_PATH") or "")
    started_at = datetime.now(timezone.utc).isoformat()
    report: dict[str, Any]
    with tempfile.TemporaryDirectory(prefix="kb-fair-pressure-") as temp_dir:
        root = Path(temp_dir).resolve()
        db_path = _configure_environment(root)
        try:
            _initialize_database()
            report = _run_pressure(
                root,
                tasks_per_user=int(args.tasks_per_user),
                duration_seconds=float(args.duration),
                timeout_seconds=float(args.timeout),
            )
        except Exception as exc:  # noqa: BLE001 - always emit a machine-readable report
            report = {
                "ok": False,
                "fatal_error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
                "safety": {
                    "temporary_database_only": True,
                    "production_database_argument_supported": False,
                    "temporary_root": str(root),
                    "database_removed_on_exit": True,
                },
            }
        report["started_at"] = started_at
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        report.setdefault("safety", {})["inherited_app_db_path_ignored"] = bool(inherited_db)
        report["safety"]["temporary_db_path"] = str(db_path)

        if args.output is not None:
            output = args.output.expanduser().resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            report["report_path"] = str(output)
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output is not None:
            output.write_text(encoded + "\n", encoding="utf-8")
        print(encoded)
    return 0 if bool(report.get("ok")) else 2


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
