"""Cross-process write leases for manual project operations.

Batch ownership and a manual writer must never overlap.  The lease is acquired
atomically in SQLite before a synchronous route or ordinary async task enters
its handler; the batch lock transition checks the same table.  This closes the
check-then-write window for handlers that write canonical media before their
final ProjectService metadata call.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from app.core.local_db import get_connection, init_local_db
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id


class ProjectWriteLeaseBlocked(RuntimeError):
    def __init__(self, project_name: str, *, run_id: str = "", item_id: str = ""):
        self.project_name = project_name
        self.run_id = run_id
        self.item_id = item_id
        super().__init__("该项目正在批量流水线中，接管后才能修改。")


class ProjectWriteLeaseBusy(RuntimeError):
    def __init__(self, project_name: str):
        self.project_name = project_name
        super().__init__("该项目已有写入任务正在执行，请稍后重试。")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _lease_seconds() -> int:
    try:
        return max(int(os.getenv("APP_PROJECT_WRITE_LEASE_SECONDS", "21600")), 300)
    except ValueError:
        return 21600


def _storage_project_name(project_name: str, user_id: str) -> str:
    if user_id == DEFAULT_USER_ID:
        return project_name
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:16]
    return f"__user_{digest}__{project_name}"


def _delete_expired(conn: Any, now_text: str) -> None:
    conn.execute("DELETE FROM project_write_leases WHERE expires_at <= ?", (now_text,))


_TASK_OWNER_RE = re.compile(
    r"^task:(?P<task_id>[A-Za-z0-9_-]{8,64})"
    # Worker ids may themselves contain ':' (for example gpu-0-1:1).  The
    # attempt and optional fixed-length claim fingerprint are trailing
    # segments, so parse the worker greedily and backtrack from the suffix.
    r"(?::(?P<worker_id>.{1,160}):(?P<attempts>[1-9][0-9]*)"
    r"(?::(?P<claim_token>[0-9a-f]{16}))?)?$"
)


def _delete_orphaned_task_leases(
    conn: Any,
    now_text: str,
    *,
    user_id: str = "",
    project_name: str = "",
) -> None:
    """Delete only leases whose durable task claim can no longer own writes.

    HTTP/manual leases still use their normal expiry.  Task-backed leases are
    self-healing: a terminal/missing task, a pending retry, an expired running
    claim, or a worker-attempt mismatch can no longer block a project for the
    full six-hour manual lease timeout after a worker process is killed.
    """

    predicates: list[str] = ["owner_id LIKE 'task:%'"]
    params: list[Any] = []
    if user_id:
        predicates.append("user_id = ?")
        params.append(normalize_user_id(user_id))
    if project_name:
        predicates.append("project_name = ?")
        params.append(str(project_name or "").strip())
    rows = conn.execute(
        f"""
        SELECT lease_id, owner_id
        FROM project_write_leases
        WHERE {' AND '.join(predicates)}
        """,
        tuple(params),
    ).fetchall()
    stale_lease_ids: list[str] = []
    for row in rows:
        match = _TASK_OWNER_RE.fullmatch(str(row["owner_id"] or "").strip())
        if match is None:
            # Preserve unknown/legacy owner formats until their normal expiry.
            continue
        task = conn.execute(
            """
            SELECT status, worker_id, attempts, fair_claim_started_at,
                   lease_expires_at, task_type, handler_name
            FROM async_tasks
            WHERE task_id = ?
            LIMIT 1
            """,
            (match.group("task_id"),),
        ).fetchone()
        # A missing row is not proof that the process stopped; task-history or
        # project cleanup may have removed it while an unfenced legacy handler
        # is still unwinding. Preserve the lease until normal expiry.
        stale = False
        if task is not None:
            status = str(task["status"] or "").strip().lower()
            generation_safe = "metahuman_generate" in {
                str(task["task_type"] or "").strip(),
                str(task["handler_name"] or "").strip(),
            }
            stale = generation_safe and status in {
                "completed",
                "failed",
                "cancelled",
            }
            if status == "pending":
                # A reclaimed metahuman attempt writes only into its hidden,
                # generation-scoped staging directory. Other handlers may
                # still have an old process unwinding canonical writes, so
                # preserve their lock until a terminal state or normal expiry.
                stale = generation_safe
            if status == "running":
                # An expired timestamp alone is not ownership transfer: a
                # heartbeat may be committing concurrently.  claim_next first
                # changes the durable status/generation; only that generation
                # change (or a terminal/pending task) may reap this lock.
                owner_worker = str(match.group("worker_id") or "").strip()
                owner_attempts = int(match.group("attempts") or 0)
                owner_claim_token = str(match.group("claim_token") or "").strip()
                if owner_worker and generation_safe:
                    stale = stale or (
                        str(task["worker_id"] or "") != owner_worker
                        or int(task["attempts"] or 0) != owner_attempts
                    )
                    if owner_claim_token:
                        current_claim_token = hashlib.sha256(
                            str(task["fair_claim_started_at"] or "").encode("utf-8")
                        ).hexdigest()[:16]
                        stale = stale or current_claim_token != owner_claim_token
        if stale:
            stale_lease_ids.append(str(row["lease_id"] or ""))
    if stale_lease_ids:
        conn.executemany(
            "DELETE FROM project_write_leases WHERE lease_id = ?",
            ((lease_id,) for lease_id in stale_lease_ids if lease_id),
        )


def assert_no_active_project_write_lease(conn: Any, user_id: str, project_name: str) -> None:
    now_text = _iso(_now())
    _delete_expired(conn, now_text)
    _delete_orphaned_task_leases(
        conn,
        now_text,
        user_id=user_id,
        project_name=project_name,
    )
    row = conn.execute(
        """
        SELECT lease_id
        FROM project_write_leases
        WHERE user_id = ? AND project_name = ? AND expires_at > ?
        """,
        (normalize_user_id(user_id), str(project_name or "").strip(), now_text),
    ).fetchone()
    if row is not None:
        raise ProjectWriteLeaseBusy(str(project_name or "").strip())


_TRANSIENT_COVER_HTTP_OWNERS = frozenset(
    {
        "http:cover-default",
        "http:cover-preview-composition",
        "http:cover-preview",
    }
)
_TRANSIENT_LEASE_WAIT_SECONDS = 3.0
_TRANSIENT_LEASE_POLL_SECONDS = 0.05


def acquire_project_write_lease(
    user_id: str,
    project_name: str,
    *,
    owner_id: str = "",
) -> str:
    init_local_db()
    resolved_user_id = normalize_user_id(user_id)
    resolved_project_name = str(project_name or "").strip()
    if not resolved_project_name:
        return ""
    lease_id = f"pwl-{uuid.uuid4().hex}"
    deadline = time.monotonic() + _TRANSIENT_LEASE_WAIT_SECONDS
    while True:
        now = _now()
        now_text = _iso(now)
        retry_for_transient = False
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _delete_expired(conn, now_text)
            _delete_orphaned_task_leases(
                conn,
                now_text,
                user_id=resolved_user_id,
                project_name=resolved_project_name,
            )
            item = conn.execute(
                """
                SELECT item_id, run_id, status
                FROM workflow_run_items
                WHERE user_id = ? AND project_name = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (resolved_user_id, resolved_project_name),
            ).fetchone()
            project = conn.execute(
                """
                SELECT status
                FROM projects
                WHERE user_id = ? AND name = ? AND status != 'deleted'
                """,
                (resolved_user_id, _storage_project_name(resolved_project_name, resolved_user_id)),
            ).fetchone()
            item_locked = item is not None and str(item["status"] or "") in {
                "pending",
                "running",
                "paused",
                "failed",
            }
            project_locked = project is not None and str(project["status"] or "") == "batch_running"
            if item_locked or project_locked:
                raise ProjectWriteLeaseBlocked(
                    resolved_project_name,
                    run_id=str(item["run_id"] or "") if item is not None else "",
                    item_id=str(item["item_id"] or "") if item is not None else "",
                )
            existing = conn.execute(
                "SELECT lease_id, owner_id FROM project_write_leases WHERE user_id = ? AND project_name = ?",
                (resolved_user_id, resolved_project_name),
            ).fetchone()
            if existing is not None:
                existing_owner = str(existing["owner_id"] or "").strip()
                if existing_owner in _TRANSIENT_COVER_HTTP_OWNERS and time.monotonic() < deadline:
                    retry_for_transient = True
                else:
                    raise ProjectWriteLeaseBusy(resolved_project_name)
            else:
                conn.execute(
                    """
                    INSERT INTO project_write_leases (
                        lease_id, user_id, project_name, owner_id, expires_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lease_id,
                        resolved_user_id,
                        resolved_project_name,
                        str(owner_id or "")[:240],
                        _iso(now + timedelta(seconds=_lease_seconds())),
                        now_text,
                        now_text,
                    ),
                )
                return lease_id
        if retry_for_transient:
            time.sleep(_TRANSIENT_LEASE_POLL_SECONDS)


def release_project_write_lease(lease_id: str) -> None:
    resolved = str(lease_id or "").strip()
    if not resolved:
        return
    with get_connection() as conn:
        conn.execute("DELETE FROM project_write_leases WHERE lease_id = ?", (resolved,))


@contextmanager
def project_write_lease(
    user_id: str,
    project_name: str,
    *,
    owner_id: str = "",
) -> Iterator[str]:
    lease_id = acquire_project_write_lease(user_id, project_name, owner_id=owner_id)
    try:
        yield lease_id
    finally:
        release_project_write_lease(lease_id)
