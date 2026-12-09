"""SQLite persistence primitives for the chained batch workflow.

This module deliberately contains no workflow execution logic.  It owns the
frozen preset/run snapshots and the compare-and-set state used by the
orchestrator, workers and watchdog to agree on one item state.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.local_db import get_connection, init_local_db
from app.core.user_context import normalize_user_id
from app.services.project_write_lease_service import (
    ProjectWriteLeaseBusy,
    assert_no_active_project_write_lease,
)


RUN_STATUSES = frozenset({"active", "paused", "completed", "failed", "cancelled"})
ACTIVE_RUN_STATUSES = frozenset({"active", "paused"})
ITEM_STATUSES = frozenset({"pending", "running", "paused", "failed", "completed", "cancelled"})
ACTIVE_ITEM_STATUSES = frozenset({"pending", "running", "paused"})

PHASE_COPY_PERSIST = "copy_persist"
PHASE_COPY_UPDATE = "copy_update"
PHASE_TITLE_GENERATE = "title_generate"
PHASE_FORBIDDEN_CHECK = "forbidden_check"
PHASE_STEP_TASK = "step_task"
PHASE_SUBTITLE_GENERATE = "subtitle_generate"
PHASE_SUBTITLE_KEYWORDS = "subtitle_keywords"
PHASE_SUBTITLE_RENDER = "subtitle_render"
PHASE_COMPLETED = "completed"

MAX_RUN_ITEMS = 20
MAX_ACTIVE_ITEMS_PER_USER = 20
RUN_QUERY_GROUPS = frozenset({"active", "failed", "completed", "cancelled", "history", "all"})
_RECONCILE_CURSOR_META_KEY = "workflow_reconcile_cursor_v1"


def _count_resource_active_items(conn: sqlite3.Connection, user_id: str) -> int:
    """Count items that still own workflow capacity.

    A watchdog hard timeout is intentionally non-destructive: the underlying
    task may still be queued, running, or may have completed just before the
    reconciler observes it.  Keep that failed item charged to the user's quota
    until the bound task becomes terminal-failed/cancelled or recovery consumes
    it.  Otherwise a late completion can reopen the item after the user has
    filled the apparent free slot and push the account above its hard limit.
    """

    placeholders = ",".join("?" for _ in ACTIVE_ITEM_STATUSES)
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS total
        FROM workflow_run_items AS i
        WHERE i.user_id = ?
          AND (
                i.status IN ({placeholders})
                OR (
                    i.status = 'failed'
                    AND i.failure_code = 'TASK_HARD_TIMEOUT'
                    AND i.current_task_id != ''
                    AND EXISTS (
                        SELECT 1
                        FROM async_tasks AS t
                        WHERE t.task_id = i.current_task_id
                          AND t.user_id = i.user_id
                          AND t.status IN ('pending', 'queued', 'running', 'completed')
                    )
                )
          )
        """,
        (user_id, *sorted(ACTIVE_ITEM_STATUSES)),
    ).fetchone()
    return int(row["total"] if row is not None else 0)


class WorkflowRepositoryError(RuntimeError):
    """Base class for workflow persistence failures."""


class WorkflowValidationError(ValueError):
    """Raised before SQLite is touched when workflow input is invalid."""


class WorkflowConflictError(WorkflowRepositoryError):
    """Raised when a unique workflow identity already exists."""


class WorkflowQuotaExceededError(WorkflowRepositoryError):
    """Raised when an atomic run quota check rejects a new run."""


class WorkflowDataError(WorkflowRepositoryError):
    """Raised when persisted JSON is malformed instead of silently defaulting."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _required_text(value: object, field: str, *, max_length: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise WorkflowValidationError(f"{field} is required")
    if len(text) > max_length:
        raise WorkflowValidationError(f"{field} exceeds {max_length} characters")
    return text


def _optional_text(value: object, field: str, *, max_length: int) -> str:
    text = str(value or "").strip()
    if len(text) > max_length:
        raise WorkflowValidationError(f"{field} exceeds {max_length} characters")
    return text


def _status(value: object, allowed: frozenset[str], field: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in allowed:
        raise WorkflowValidationError(f"invalid {field}: {normalized or '<empty>'}")
    return normalized


def _step(value: object, field: str, *, nullable: bool = False) -> int | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool):
        raise WorkflowValidationError(f"{field} must be an integer between 1 and 7")
    try:
        result = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise WorkflowValidationError(f"{field} must be an integer between 1 and 7") from exc
    if result < 1 or result > 7:
        raise WorkflowValidationError(f"{field} must be between 1 and 7")
    return result


def _non_negative_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise WorkflowValidationError(f"{field} must be a non-negative integer")
    try:
        result = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise WorkflowValidationError(f"{field} must be a non-negative integer") from exc
    if result < 0:
        raise WorkflowValidationError(f"{field} must be a non-negative integer")
    return result


def _iso_text(value: object, field: str) -> str:
    text = _optional_text(value, field, max_length=64)
    if not text:
        return ""
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WorkflowValidationError(f"{field} must be an ISO timestamp") from exc
    return text


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant: {value}")


def _dump_snapshot(value: Mapping[str, Any], field: str) -> str:
    if not isinstance(value, Mapping):
        raise WorkflowValidationError(f"{field} must be a JSON object")
    try:
        return json.dumps(
            dict(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise WorkflowValidationError(f"{field} is not valid JSON: {exc}") from exc


def _load_snapshot(raw: object, field: str) -> dict[str, Any]:
    try:
        value = json.loads(str(raw), parse_constant=_reject_json_constant)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise WorkflowDataError(f"invalid persisted {field}") from exc
    if not isinstance(value, dict):
        raise WorkflowDataError(f"persisted {field} must be a JSON object")
    return value


class WorkflowRepository:
    """User-scoped storage for workflow presets, runs and run items."""

    def __init__(self) -> None:
        init_local_db()

    # -- Presets ---------------------------------------------------------

    def create_preset(
        self,
        user_id: object,
        *,
        name: object,
        snapshot: Mapping[str, Any],
        description: object = "",
        source_project_name: object = "",
        preset_id: object = "",
    ) -> dict[str, Any]:
        resolved_user_id = normalize_user_id(user_id)
        resolved_preset_id = _optional_text(preset_id, "preset_id", max_length=128) or _new_id("wfp")
        resolved_name = _required_text(name, "name", max_length=160)
        resolved_description = _optional_text(description, "description", max_length=2000)
        resolved_source = _optional_text(source_project_name, "source_project_name", max_length=240)
        snapshot_json = _dump_snapshot(snapshot, "snapshot")
        now = _now_iso()

        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO workflow_presets (
                        preset_id, user_id, name, description, source_project_name,
                        snapshot_json, version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        resolved_preset_id,
                        resolved_user_id,
                        resolved_name,
                        resolved_description,
                        resolved_source,
                        snapshot_json,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM workflow_presets WHERE preset_id = ? AND user_id = ?",
                    (resolved_preset_id, resolved_user_id),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise WorkflowConflictError("workflow preset already exists") from exc

        if row is None:
            raise WorkflowRepositoryError("workflow preset insert was not readable")
        return self._preset_from_row(row)

    def list_presets(self, user_id: object) -> list[dict[str, Any]]:
        resolved_user_id = normalize_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM workflow_presets
                WHERE user_id = ?
                ORDER BY updated_at DESC, preset_id DESC
                """,
                (resolved_user_id,),
            ).fetchall()
        return [self._preset_from_row(row) for row in rows]

    def get_preset(self, user_id: object, preset_id: object) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_preset_id = _required_text(preset_id, "preset_id", max_length=128)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_presets WHERE preset_id = ? AND user_id = ?",
                (resolved_preset_id, resolved_user_id),
            ).fetchone()
        return self._preset_from_row(row) if row is not None else None

    def update_preset(
        self,
        user_id: object,
        preset_id: object,
        *,
        expected_version: int,
        name: object | None = None,
        description: object | None = None,
        source_project_name: object | None = None,
        snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_preset_id = _required_text(preset_id, "preset_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        assignments: list[str] = []
        values: list[Any] = []

        if name is not None:
            assignments.append("name = ?")
            values.append(_required_text(name, "name", max_length=160))
        if description is not None:
            assignments.append("description = ?")
            values.append(_optional_text(description, "description", max_length=2000))
        if source_project_name is not None:
            assignments.append("source_project_name = ?")
            values.append(_optional_text(source_project_name, "source_project_name", max_length=240))
        if snapshot is not None:
            assignments.append("snapshot_json = ?")
            values.append(_dump_snapshot(snapshot, "snapshot"))
        if not assignments:
            raise WorkflowValidationError("at least one preset field must be updated")

        now = _now_iso()
        assignments.extend(["version = version + 1", "updated_at = ?"])
        values.extend([now, resolved_preset_id, resolved_user_id, resolved_version])

        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                cursor = conn.execute(
                    f"""
                    UPDATE workflow_presets
                    SET {', '.join(assignments)}
                    WHERE preset_id = ? AND user_id = ? AND version = ?
                    """,
                    values,
                )
                if cursor.rowcount != 1:
                    return None
                row = conn.execute(
                    "SELECT * FROM workflow_presets WHERE preset_id = ? AND user_id = ?",
                    (resolved_preset_id, resolved_user_id),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise WorkflowConflictError("workflow preset name already exists") from exc

        if row is None:
            raise WorkflowRepositoryError("updated workflow preset was not readable")
        return self._preset_from_row(row)

    def delete_preset(self, user_id: object, preset_id: object) -> bool:
        resolved_user_id = normalize_user_id(user_id)
        resolved_preset_id = _required_text(preset_id, "preset_id", max_length=128)
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "DELETE FROM workflow_presets WHERE preset_id = ? AND user_id = ?",
                (resolved_preset_id, resolved_user_id),
            )
            return cursor.rowcount == 1

    # -- Runs and items --------------------------------------------------

    def get_run_by_client_request_id(
        self,
        user_id: object,
        client_request_id: object,
        *,
        include_items: bool = True,
    ) -> dict[str, Any] | None:
        """Return the durable result for one client enqueue attempt.

        Deleted/archived rows deliberately remain addressable here. An
        uncertain HTTP retry must never create a second run merely because the
        first result was hidden after it committed.
        """

        resolved_user_id = normalize_user_id(user_id)
        resolved_request_id = _required_text(
            client_request_id,
            "client_request_id",
            max_length=128,
        )
        with get_connection() as conn:
            run_row = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE user_id = ? AND client_request_id = ?
                """,
                (resolved_user_id, resolved_request_id),
            ).fetchone()
            if run_row is None:
                return None
            item_rows = []
            if include_items:
                item_rows = conn.execute(
                    """
                    SELECT * FROM workflow_run_items
                    WHERE run_id = ? AND user_id = ?
                    ORDER BY item_index ASC
                    """,
                    (run_row["run_id"], resolved_user_id),
                ).fetchall()
        result = self._run_from_row(run_row)
        if include_items:
            result["items"] = [self._item_from_row(row) for row in item_rows]
        return result

    def create_run(
        self,
        user_id: object,
        *,
        preset_snapshot: Mapping[str, Any],
        items: Sequence[Mapping[str, Any]],
        name: object = "",
        preset_id: object = "",
        preset_name: object = "",
        client_request_id: object = "",
        run_id: object = "",
        status: object = "active",
        max_active_runs: int | None = None,
        max_active_items: int | None = None,
    ) -> dict[str, Any]:
        return self._create_run(
            user_id,
            preset_snapshot=preset_snapshot,
            items=items,
            name=name,
            preset_id=preset_id,
            preset_name=preset_name,
            client_request_id=client_request_id,
            run_id=run_id,
            status=status,
            load_preset_in_transaction=False,
            max_active_runs=max_active_runs,
            max_active_items=max_active_items,
        )

    def create_run_from_preset(
        self,
        user_id: object,
        *,
        preset_id: object,
        items: Sequence[Mapping[str, Any]],
        name: object = "",
        client_request_id: object = "",
        run_id: object = "",
        status: object = "active",
        max_active_runs: int | None = None,
    ) -> dict[str, Any]:
        return self._create_run(
            user_id,
            preset_snapshot=None,
            items=items,
            name=name,
            preset_id=preset_id,
            preset_name="",
            client_request_id=client_request_id,
            run_id=run_id,
            status=status,
            load_preset_in_transaction=True,
            max_active_runs=max_active_runs,
            max_active_items=None,
        )

    def _create_run(
        self,
        user_id: object,
        *,
        preset_snapshot: Mapping[str, Any] | None,
        items: Sequence[Mapping[str, Any]],
        name: object,
        preset_id: object,
        preset_name: object,
        client_request_id: object,
        run_id: object,
        status: object,
        load_preset_in_transaction: bool,
        max_active_runs: int | None,
        max_active_items: int | None,
    ) -> dict[str, Any]:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _optional_text(run_id, "run_id", max_length=128) or _new_id("wfr")
        resolved_name = _optional_text(name, "name", max_length=200)
        resolved_preset_id = _optional_text(preset_id, "preset_id", max_length=128)
        resolved_preset_name = _optional_text(preset_name, "preset_name", max_length=160)
        resolved_client_request_id = _optional_text(
            client_request_id,
            "client_request_id",
            max_length=128,
        )
        resolved_status = _status(status, RUN_STATUSES, "run status")
        if resolved_client_request_id:
            existing = self.get_run_by_client_request_id(
                resolved_user_id,
                resolved_client_request_id,
                include_items=True,
            )
            if existing is not None:
                return existing
        resolved_max_active_runs = None
        if max_active_runs is not None:
            resolved_max_active_runs = _non_negative_int(max_active_runs, "max_active_runs")
            if resolved_max_active_runs < 1:
                raise WorkflowValidationError("max_active_runs must be positive")
        resolved_max_active_items = None
        if max_active_items is not None:
            resolved_max_active_items = _non_negative_int(max_active_items, "max_active_items")
            if resolved_max_active_items < 1:
                raise WorkflowValidationError("max_active_items must be positive")
        prepared_items = self._prepare_items(items, resolved_run_id, resolved_user_id)
        snapshot_json = None if preset_snapshot is None else _dump_snapshot(preset_snapshot, "preset_snapshot")
        now = _now_iso()

        if load_preset_in_transaction and not resolved_preset_id:
            raise WorkflowValidationError("preset_id is required")
        if not load_preset_in_transaction and snapshot_json is None:
            raise WorkflowValidationError("preset_snapshot is required")

        counts = self._counts_for_statuses(item["status"] for item in prepared_items)
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if resolved_client_request_id:
                    existing_run_row = conn.execute(
                        """
                        SELECT * FROM workflow_runs
                        WHERE user_id = ? AND client_request_id = ?
                        """,
                        (resolved_user_id, resolved_client_request_id),
                    ).fetchone()
                    if existing_run_row is not None:
                        existing_item_rows = conn.execute(
                            """
                            SELECT * FROM workflow_run_items
                            WHERE run_id = ? AND user_id = ?
                            ORDER BY item_index ASC
                            """,
                            (existing_run_row["run_id"], resolved_user_id),
                        ).fetchall()
                        existing_result = self._run_from_row(existing_run_row)
                        existing_result["items"] = [
                            self._item_from_row(row) for row in existing_item_rows
                        ]
                        return existing_result
                # Claiming batch ownership starts when the durable item rows
                # are created, not later when ProjectService flips the project
                # status.  Check manual writers in this same transaction so a
                # running HTTP/ordinary task and a batch item can never overlap.
                for item in prepared_items:
                    assert_no_active_project_write_lease(
                        conn,
                        resolved_user_id,
                        item["project_name"],
                    )
                if resolved_max_active_runs is not None and resolved_status in ACTIVE_RUN_STATUSES:
                    placeholders = ",".join("?" for _ in ACTIVE_RUN_STATUSES)
                    active_row = conn.execute(
                        f"""
                        SELECT COUNT(*) AS total
                        FROM workflow_runs
                        WHERE user_id = ? AND status IN ({placeholders})
                        """,
                        (resolved_user_id, *sorted(ACTIVE_RUN_STATUSES)),
                    ).fetchone()
                    if int(active_row["total"] or 0) >= resolved_max_active_runs:
                        raise WorkflowQuotaExceededError(
                            f"active workflow run quota exceeded ({resolved_max_active_runs})"
                        )
                new_active_items = sum(
                    1 for item in prepared_items if item["status"] in ACTIVE_ITEM_STATUSES
                )
                if resolved_max_active_items is not None and new_active_items:
                    active_item_total = _count_resource_active_items(conn, resolved_user_id)
                    if active_item_total + new_active_items > resolved_max_active_items:
                        raise WorkflowQuotaExceededError(
                            f"active workflow item quota exceeded ({resolved_max_active_items})"
                        )
                if resolved_preset_id:
                    preset_row = conn.execute(
                        "SELECT name, snapshot_json FROM workflow_presets WHERE preset_id = ? AND user_id = ?",
                        (resolved_preset_id, resolved_user_id),
                    ).fetchone()
                    if preset_row is None:
                        raise WorkflowValidationError("workflow preset does not exist for this user")
                    if load_preset_in_transaction:
                        snapshot_json = str(preset_row["snapshot_json"])
                        _load_snapshot(snapshot_json, "preset snapshot")
                        resolved_preset_name = str(preset_row["name"])

                if snapshot_json is None:
                    raise WorkflowValidationError("preset_snapshot is required")

                conn.execute(
                    """
                    INSERT INTO workflow_runs (
                        run_id, user_id, name, preset_id, preset_name, client_request_id,
                        preset_snapshot_json,
                        status, item_total, item_pending, item_running, item_done, item_failed,
                        item_paused, item_cancelled, cancel_requested, cancel_reason,
                        cancelled_at, completed_at, version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', '', '', 0, ?, ?)
                    """,
                    (
                        resolved_run_id,
                        resolved_user_id,
                        resolved_name,
                        resolved_preset_id or None,
                        resolved_preset_name,
                        resolved_client_request_id,
                        snapshot_json,
                        resolved_status,
                        len(prepared_items),
                        counts["pending"],
                        counts["running"],
                        counts["completed"],
                        counts["failed"],
                        counts["paused"],
                        counts["cancelled"],
                        now,
                        now,
                    ),
                )
                conn.executemany(
                    """
                    INSERT INTO workflow_run_items (
                        item_id, run_id, user_id, item_index, project_name, copy_text,
                        generated_title, current_step, current_phase, status, failed_step,
                        failed_phase, error_summary, retry_blocked, failure_code,
                        current_task_id, task_bound_at,
                        attempt, version, cancel_requested, cancel_reason, cancelled_at,
                        takeover_requested, takeover_at, completed_at, finalized_at,
                        created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    [
                        (
                            item["item_id"],
                            resolved_run_id,
                            resolved_user_id,
                            item["item_index"],
                            item["project_name"],
                            item["copy_text"],
                            item["generated_title"],
                            item["current_step"],
                            item["current_phase"],
                            item["status"],
                            item["failed_step"],
                            item["failed_phase"],
                            item["error_summary"],
                            item["retry_blocked"],
                            item["failure_code"],
                            item["current_task_id"],
                            item["task_bound_at"],
                            item["attempt"],
                            item["cancel_requested"],
                            item["cancel_reason"],
                            item["cancelled_at"],
                            item["takeover_requested"],
                            item["takeover_at"],
                            item["completed_at"],
                            item["finalized_at"],
                            now,
                            now,
                        )
                        for item in prepared_items
                    ],
                )
                run_row = conn.execute(
                    "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                    (resolved_run_id, resolved_user_id),
                ).fetchone()
                item_rows = conn.execute(
                    """
                    SELECT * FROM workflow_run_items
                    WHERE run_id = ? AND user_id = ?
                    ORDER BY item_index ASC
                    """,
                    (resolved_run_id, resolved_user_id),
                ).fetchall()
        except ProjectWriteLeaseBusy as exc:
            raise WorkflowConflictError("workflow project has an active writer") from exc
        except sqlite3.IntegrityError as exc:
            raise WorkflowConflictError("workflow run or project already exists") from exc

        if run_row is None:
            raise WorkflowRepositoryError("workflow run insert was not readable")
        result = self._run_from_row(run_row)
        result["items"] = [self._item_from_row(row) for row in item_rows]
        return result

    def _prepare_items(
        self,
        items: Sequence[Mapping[str, Any]],
        run_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
            raise WorkflowValidationError("items must be a sequence")
        if not items or len(items) > MAX_RUN_ITEMS:
            raise WorkflowValidationError(f"a run must contain between 1 and {MAX_RUN_ITEMS} items")

        prepared: list[dict[str, Any]] = []
        seen_item_ids: set[str] = set()
        seen_projects: set[str] = set()
        for index, raw in enumerate(items):
            if not isinstance(raw, Mapping):
                raise WorkflowValidationError(f"items[{index}] must be an object")
            item_id = _optional_text(raw.get("item_id"), f"items[{index}].item_id", max_length=128)
            item_id = item_id or _new_id("wfi")
            project_name = _required_text(
                raw.get("project_name"),
                f"items[{index}].project_name",
                max_length=240,
            )
            if item_id in seen_item_ids:
                raise WorkflowValidationError("item_id must be unique within a run")
            if project_name in seen_projects:
                raise WorkflowValidationError("project_name must be unique within a run")
            seen_item_ids.add(item_id)
            seen_projects.add(project_name)

            status = _status(raw.get("status", "pending"), ITEM_STATUSES, "item status")
            failed_step = _step(raw.get("failed_step"), "failed_step", nullable=True)
            current_step = _step(raw.get("current_step", 1), "current_step")
            prepared.append(
                {
                    "item_id": item_id,
                    "run_id": run_id,
                    "user_id": user_id,
                    "item_index": index,
                    "project_name": project_name,
                    "copy_text": _required_text(
                        raw.get("copy_text"),
                        f"items[{index}].copy_text",
                        max_length=200_000,
                    ),
                    "generated_title": _optional_text(
                        raw.get("generated_title"),
                        f"items[{index}].generated_title",
                        max_length=1000,
                    ),
                    "current_step": current_step,
                    "current_phase": _required_text(
                        raw.get("current_phase", PHASE_COPY_PERSIST),
                        f"items[{index}].current_phase",
                        max_length=128,
                    ),
                    "status": status,
                    "failed_step": failed_step,
                    "failed_phase": _optional_text(
                        raw.get("failed_phase"),
                        f"items[{index}].failed_phase",
                        max_length=128,
                    ),
                    "error_summary": _optional_text(
                        raw.get("error_summary"),
                        f"items[{index}].error_summary",
                        max_length=4000,
                    ),
                    "retry_blocked": int(bool(raw.get("retry_blocked", False))),
                    "failure_code": _optional_text(
                        raw.get("failure_code"),
                        f"items[{index}].failure_code",
                        max_length=128,
                    ),
                    "current_task_id": _optional_text(
                        raw.get("current_task_id"),
                        f"items[{index}].current_task_id",
                        max_length=160,
                    ),
                    "task_bound_at": _iso_text(raw.get("task_bound_at"), "task_bound_at"),
                    "attempt": _non_negative_int(raw.get("attempt", 0), "attempt"),
                    "cancel_requested": int(bool(raw.get("cancel_requested", False))),
                    "cancel_reason": _optional_text(raw.get("cancel_reason"), "cancel_reason", max_length=2000),
                    "cancelled_at": _iso_text(raw.get("cancelled_at"), "cancelled_at"),
                    "takeover_requested": int(bool(raw.get("takeover_requested", False))),
                    "takeover_at": _iso_text(raw.get("takeover_at"), "takeover_at"),
                    "completed_at": _iso_text(raw.get("completed_at"), "completed_at"),
                    "finalized_at": _iso_text(raw.get("finalized_at"), "finalized_at"),
                }
            )
        return prepared

    def get_run(
        self,
        user_id: object,
        run_id: object,
        *,
        include_items: bool = True,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ? AND deleted_at = ''",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if row is None:
                return None
            result = self._run_from_row(row)
            if include_items:
                item_rows = conn.execute(
                    """
                    SELECT * FROM workflow_run_items
                    WHERE run_id = ? AND user_id = ?
                    ORDER BY item_index ASC
                    """,
                    (resolved_run_id, resolved_user_id),
                ).fetchall()
                result["items"] = [self._item_from_row(item_row) for item_row in item_rows]
        return result

    def list_runs(
        self,
        user_id: object,
        *,
        statuses: Iterable[str] | None = None,
        include_items: bool = False,
    ) -> list[dict[str, Any]]:
        resolved_user_id = normalize_user_id(user_id)
        normalized_statuses = self._normalize_status_filter(statuses, RUN_STATUSES, "run status")
        params: list[Any] = [resolved_user_id]
        where = "user_id = ? AND deleted_at = ''"
        if normalized_statuses:
            where += f" AND status IN ({','.join('?' for _ in normalized_statuses)})"
            params.extend(normalized_statuses)
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE {where}
                ORDER BY updated_at DESC, run_id DESC
                """,
                params,
            ).fetchall()
            results = [self._run_from_row(row) for row in rows]
            if include_items:
                for result in results:
                    item_rows = conn.execute(
                        """
                        SELECT * FROM workflow_run_items
                        WHERE run_id = ? AND user_id = ?
                        ORDER BY item_index ASC
                        """,
                        (result["run_id"], resolved_user_id),
                    ).fetchall()
                    result["items"] = [self._item_from_row(item_row) for item_row in item_rows]
        return results

    def query_runs(
        self,
        user_id: object,
        *,
        group: object = "all",
        query: object = "",
        page: int = 1,
        page_size: int = 20,
        include_items: bool = True,
    ) -> dict[str, Any]:
        """Return a stable, user-scoped page for the task-center drawer."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_group = str(group or "all").strip().lower()
        if resolved_group not in RUN_QUERY_GROUPS:
            raise WorkflowValidationError(f"invalid workflow group: {resolved_group}")
        resolved_page = _non_negative_int(page, "page")
        resolved_page_size = _non_negative_int(page_size, "page_size")
        if resolved_page < 1:
            raise WorkflowValidationError("page must be positive")
        if resolved_page_size < 1 or resolved_page_size > 100:
            raise WorkflowValidationError("page_size must be between 1 and 100")
        resolved_query = _optional_text(query, "query", max_length=240)

        clauses = ["r.user_id = ?", "r.deleted_at = ''"]
        params: list[Any] = [resolved_user_id]
        if resolved_group == "active":
            clauses.append("r.status IN ('active', 'paused') AND r.archived_at = ''")
        elif resolved_group in {"failed", "completed", "cancelled"}:
            clauses.append("r.status = ? AND r.archived_at = ''")
            params.append(resolved_group)
        elif resolved_group == "history":
            clauses.append("r.archived_at != ''")
        else:
            clauses.append("r.archived_at = ''")
        if resolved_query:
            escaped = (
                resolved_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            clauses.append(
                """
                (
                    r.name LIKE ? ESCAPE '\\' COLLATE NOCASE
                    OR r.preset_name LIKE ? ESCAPE '\\' COLLATE NOCASE
                    OR EXISTS (
                        SELECT 1 FROM workflow_run_items qi
                        WHERE qi.run_id = r.run_id AND qi.user_id = r.user_id
                          AND (
                            qi.project_name LIKE ? ESCAPE '\\' COLLATE NOCASE
                            OR qi.copy_text LIKE ? ESCAPE '\\' COLLATE NOCASE
                            OR qi.generated_title LIKE ? ESCAPE '\\' COLLATE NOCASE
                          )
                    )
                )
                """
            )
            params.extend([pattern] * 5)
        where = " AND ".join(clauses)
        offset = (resolved_page - 1) * resolved_page_size

        if resolved_group == "active":
            order_by = "r.created_at ASC, r.run_id ASC"
        elif resolved_group == "failed":
            order_by = "COALESCE(NULLIF(r.failed_at, ''), r.updated_at) DESC, r.run_id DESC"
        elif resolved_group == "completed":
            order_by = "COALESCE(NULLIF(r.completed_at, ''), r.updated_at) DESC, r.run_id DESC"
        elif resolved_group == "cancelled":
            order_by = "COALESCE(NULLIF(r.cancelled_at, ''), r.updated_at) DESC, r.run_id DESC"
        elif resolved_group == "history":
            order_by = (
                "COALESCE(NULLIF(r.completed_at, ''), NULLIF(r.cancelled_at, ''), r.created_at) "
                "DESC, r.run_id DESC"
            )
        else:
            order_by = """
                CASE r.status
                    WHEN 'active' THEN 0 WHEN 'paused' THEN 1 WHEN 'failed' THEN 2
                    WHEN 'completed' THEN 3 WHEN 'cancelled' THEN 4 ELSE 5
                END ASC,
                CASE WHEN r.status IN ('active', 'paused') THEN r.created_at END ASC,
                CASE WHEN r.status = 'failed' THEN COALESCE(NULLIF(r.failed_at, ''), r.updated_at) END DESC,
                CASE WHEN r.status = 'completed' THEN COALESCE(NULLIF(r.completed_at, ''), r.updated_at) END DESC,
                CASE WHEN r.status = 'cancelled' THEN COALESCE(NULLIF(r.cancelled_at, ''), r.updated_at) END DESC,
                r.run_id DESC
            """

        with get_connection() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS total FROM workflow_runs r WHERE {where}",
                params,
            ).fetchone()
            rows = conn.execute(
                f"""
                SELECT r.*
                FROM workflow_runs r
                WHERE {where}
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
                """,
                [*params, resolved_page_size, offset],
            ).fetchall()
            results = [self._run_from_row(row) for row in rows]
            if include_items and results:
                run_ids = [value["run_id"] for value in results]
                placeholders = ",".join("?" for _ in run_ids)
                item_rows = conn.execute(
                    f"""
                    SELECT * FROM workflow_run_items
                    WHERE user_id = ? AND run_id IN ({placeholders})
                    ORDER BY run_id ASC, item_index ASC
                    """,
                    (resolved_user_id, *run_ids),
                ).fetchall()
                grouped: dict[str, list[dict[str, Any]]] = {run_id: [] for run_id in run_ids}
                for row in item_rows:
                    grouped[str(row["run_id"])].append(self._item_from_row(row))
                for result in results:
                    result["items"] = grouped[result["run_id"]]

            count_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status = 'active' AND archived_at = '' THEN 1 ELSE 0 END) AS active,
                    SUM(CASE WHEN status = 'paused' AND archived_at = '' THEN 1 ELSE 0 END) AS paused,
                    SUM(CASE WHEN status = 'failed' AND archived_at = '' THEN 1 ELSE 0 END) AS failed,
                    SUM(CASE WHEN status = 'completed' AND archived_at = '' THEN 1 ELSE 0 END) AS completed,
                    SUM(CASE WHEN status = 'cancelled' AND archived_at = '' THEN 1 ELSE 0 END) AS cancelled,
                    SUM(CASE WHEN archived_at != '' THEN 1 ELSE 0 END) AS history,
                    SUM(CASE WHEN archived_at = '' THEN 1 ELSE 0 END) AS all_count
                FROM workflow_runs
                WHERE user_id = ? AND deleted_at = ''
                """,
                (resolved_user_id,),
            ).fetchone()

        total = int(total_row["total"] or 0) if total_row is not None else 0
        counts = {
            key: int(count_row[key] or 0) if count_row is not None else 0
            for key in ("active", "paused", "failed", "completed", "cancelled", "history")
        }
        counts["all"] = int(count_row["all_count"] or 0) if count_row is not None else 0
        return {
            "runs": results,
            "total": total,
            "page": resolved_page,
            "page_size": resolved_page_size,
            "has_more": offset + len(results) < total,
            "counts": counts,
        }

    def archive_run(
        self,
        user_id: object,
        run_id: object,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any] | None:
        return self._hide_terminal_run(
            user_id,
            run_id,
            delete_record=False,
            expected_version=expected_version,
        )

    def soft_delete_run(
        self,
        user_id: object,
        run_id: object,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any] | None:
        return self._hide_terminal_run(
            user_id,
            run_id,
            delete_record=True,
            expected_version=expected_version,
        )

    def _hide_terminal_run(
        self,
        user_id: object,
        run_id: object,
        *,
        delete_record: bool,
        expected_version: int | None,
    ) -> dict[str, Any] | None:
        """Archive/delete only fully finalized terminal records; projects are untouched."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if row is None:
                return None
            if expected_version is not None and int(row["version"] or 0) != _non_negative_int(
                expected_version,
                "expected_version",
            ):
                return None
            if str(row["status"] or "") not in {"completed", "cancelled"}:
                raise WorkflowConflictError("failed or active workflow must be cancelled before hiding")
            unfinished = conn.execute(
                """
                SELECT 1 FROM workflow_run_items
                WHERE run_id = ? AND user_id = ?
                  AND (status NOT IN ('completed', 'cancelled') OR finalized_at = '')
                LIMIT 1
                """,
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if unfinished is not None:
                raise WorkflowConflictError("workflow is still finalizing; retry after the current task ends")
            if delete_record:
                if str(row["deleted_at"] or ""):
                    return self._run_from_row(row)
                cursor = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET archived_at = CASE WHEN archived_at = '' THEN ? ELSE archived_at END,
                        deleted_at = ?, version = version + 1, updated_at = ?
                    WHERE run_id = ? AND user_id = ? AND deleted_at = '' AND version = ?
                    """,
                    (now, now, now, resolved_run_id, resolved_user_id, int(row["version"])),
                )
            else:
                if str(row["archived_at"] or ""):
                    return self._run_from_row(row)
                cursor = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET archived_at = ?, version = version + 1, updated_at = ?
                    WHERE run_id = ? AND user_id = ? AND archived_at = '' AND deleted_at = ''
                      AND version = ?
                    """,
                    (now, now, resolved_run_id, resolved_user_id, int(row["version"])),
                )
            if cursor.rowcount != 1:
                return None
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
        return self._run_from_row(updated) if updated is not None else None

    def maintain_history(
        self,
        *,
        archive_after_days: int = 7,
        delete_after_days: int = 90,
        limit: int = 500,
    ) -> dict[str, int]:
        """Archive and then physically remove old workflow records only."""

        archive_days = _non_negative_int(archive_after_days, "archive_after_days")
        delete_days = _non_negative_int(delete_after_days, "delete_after_days")
        resolved_limit = min(max(_non_negative_int(limit, "limit"), 1), 2000)
        if delete_days < archive_days:
            raise WorkflowValidationError("delete_after_days must be >= archive_after_days")
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="microseconds")
        archive_before = (now_dt - timedelta(days=archive_days)).isoformat(timespec="microseconds")
        delete_before = (now_dt - timedelta(days=delete_days)).isoformat(timespec="microseconds")
        terminal_at = "COALESCE(NULLIF(completed_at, ''), NULLIF(cancelled_at, ''), updated_at)"
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            archive_ids = conn.execute(
                f"""
                SELECT r.run_id
                FROM workflow_runs r
                WHERE r.status IN ('completed', 'cancelled')
                  AND r.archived_at = '' AND r.deleted_at = ''
                  AND {terminal_at} <= ?
                  AND NOT EXISTS (
                    SELECT 1 FROM workflow_run_items i
                    WHERE i.run_id = r.run_id AND i.user_id = r.user_id
                      AND (i.status NOT IN ('completed', 'cancelled') OR i.finalized_at = '')
                  )
                ORDER BY {terminal_at} ASC, r.run_id ASC
                LIMIT ?
                """,
                (archive_before, resolved_limit),
            ).fetchall()
            archive_run_ids = [str(row["run_id"]) for row in archive_ids]
            if archive_run_ids:
                placeholders = ",".join("?" for _ in archive_run_ids)
                conn.execute(
                    f"""
                    UPDATE workflow_runs
                    SET archived_at = ?, version = version + 1, updated_at = ?
                    WHERE run_id IN ({placeholders}) AND archived_at = '' AND deleted_at = ''
                    """,
                    (now, now, *archive_run_ids),
                )

            delete_ids = conn.execute(
                f"""
                SELECT r.run_id
                FROM workflow_runs r
                WHERE r.status IN ('completed', 'cancelled')
                  AND {terminal_at} <= ?
                  AND NOT EXISTS (
                    SELECT 1 FROM workflow_run_items i
                    WHERE i.run_id = r.run_id AND i.user_id = r.user_id
                      AND (i.status NOT IN ('completed', 'cancelled') OR i.finalized_at = '')
                  )
                ORDER BY {terminal_at} ASC, r.run_id ASC
                LIMIT ?
                """,
                (delete_before, resolved_limit),
            ).fetchall()
            delete_run_ids = [str(row["run_id"]) for row in delete_ids]
            if delete_run_ids:
                placeholders = ",".join("?" for _ in delete_run_ids)
                conn.execute(
                    f"DELETE FROM workflow_runs WHERE run_id IN ({placeholders})",
                    delete_run_ids,
                )
        return {"archived": len(archive_run_ids), "deleted": len(delete_run_ids)}

    def get_item(self, user_id: object, item_id: object) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
        return self._item_from_row(row) if row is not None else None

    def get_hard_timeout_recovery_task_status(
        self,
        user_id: object,
        item_id: object,
    ) -> str | None:
        """Return the still-bound task status only while late recovery is safe."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT t.status AS task_status
                FROM workflow_run_items i
                JOIN workflow_runs r
                  ON r.run_id = i.run_id AND r.user_id = i.user_id
                JOIN async_tasks t
                  ON t.task_id = i.current_task_id AND t.user_id = i.user_id
                WHERE i.item_id = ? AND i.user_id = ?
                  AND i.status = 'failed'
                  AND i.current_task_id != ''
                  AND i.cancel_requested = 0
                  AND i.takeover_requested = 0
                  AND r.cancel_requested = 0
                  AND r.status IN ('active', 'paused', 'failed')
                  AND (
                      i.failure_code = 'TASK_HARD_TIMEOUT'
                      OR (
                          i.failure_code = ''
                          AND i.error_summary LIKE '任务硬超时%'
                      )
                  )
                  AND t.status IN ('pending', 'queued', 'running', 'completed')
                """,
                (resolved_item_id, resolved_user_id),
            ).fetchone()
        if row is None:
            return None
        return str(row["task_status"] or "").strip().lower() or None

    def list_item_execution_tasks(
        self,
        user_id: object,
        item_id: object,
    ) -> list[dict[str, Any]]:
        """Return a safe, user-scoped task/event timeline for one workflow item."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        with get_connection() as conn:
            task_rows = conn.execute(
                """
                SELECT task_id, task_type, queue_name, worker_id, status,
                       message, step_key, created_at, started_at, finished_at,
                       context_json
                FROM async_tasks
                WHERE user_id = ? AND context_json LIKE ?
                ORDER BY datetime(created_at) ASC, task_id ASC
                """,
                (resolved_user_id, f"%{resolved_item_id}%"),
            ).fetchall()

            tasks: list[dict[str, Any]] = []
            task_ids: list[str] = []
            for row in task_rows:
                try:
                    context = json.loads(str(row["context_json"] or "{}"))
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(context, dict) or str(context.get("workflow_item_id") or "") != resolved_item_id:
                    continue
                try:
                    step_index = max(int(context.get("workflow_step_index") or 0), 0)
                except (TypeError, ValueError):
                    step_index = 0
                task_id = str(row["task_id"])
                task_ids.append(task_id)
                tasks.append(
                    {
                        "task_id": task_id,
                        "task_type": str(row["task_type"] or ""),
                        "step_index": step_index,
                        "step_key": str(row["step_key"] or ""),
                        "phase": str(context.get("workflow_phase") or ""),
                        "status": str(row["status"] or ""),
                        "queue_name": str(row["queue_name"] or ""),
                        "worker_id": str(row["worker_id"] or context.get("last_worker_id") or ""),
                        "message": str(row["message"] or ""),
                        "created_at": str(row["created_at"] or ""),
                        "started_at": str(row["started_at"] or ""),
                        "finished_at": str(row["finished_at"] or ""),
                        "internal": str(row["task_type"] or "") == "workflow_advance",
                        "events": [],
                    }
                )

            if not task_ids:
                return tasks
            placeholders = ",".join("?" for _ in task_ids)
            event_rows = conn.execute(
                f"""
                SELECT id, task_id, event, message, stage, fields_json, created_at
                FROM async_task_events
                WHERE user_id = ? AND level = 'user'
                  AND task_id IN ({placeholders})
                ORDER BY id ASC
                """,
                (resolved_user_id, *task_ids),
            ).fetchall()

        by_task_id = {task["task_id"]: task for task in tasks}
        for row in event_rows:
            task = by_task_id.get(str(row["task_id"] or ""))
            if task is None:
                continue
            try:
                raw_fields = json.loads(str(row["fields_json"] or "{}"))
            except (TypeError, json.JSONDecodeError):
                raw_fields = {}
            fields = raw_fields if isinstance(raw_fields, dict) else {}
            event: dict[str, Any] = {
                "id": int(row["id"]),
                "event": str(row["event"] or ""),
                "message": str(row["message"] or ""),
                "stage": str(row["stage"] or ""),
                "created_at": str(row["created_at"] or ""),
            }
            if bool(fields.get("progress_visible")) and "progress" in fields:
                try:
                    event["progress"] = float(fields["progress"])
                except (TypeError, ValueError):
                    pass
            task["events"].append(event)
        return tasks

    def list_run_items(self, user_id: object, run_id: object) -> list[dict[str, Any]]:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflow_run_items
                WHERE run_id = ? AND user_id = ?
                ORDER BY item_index ASC
                """,
                (resolved_run_id, resolved_user_id),
            ).fetchall()
        return [self._item_from_row(row) for row in rows]

    def list_reconcilable_items(
        self,
        *,
        limit: int = 500,
        after_user_rank: int = 0,
        after_user_id: object = "",
    ) -> list[dict[str, Any]]:
        """Return system-owned nonterminal items for the watchdog/reconciler.

        Product routes remain user-scoped.  This deliberately narrow system
        query is only for the in-process reliability scheduler, which must
        recover missed terminal hooks across every user after a restart.
        """

        resolved_limit = min(max(_non_negative_int(limit, "limit"), 1), 2000)
        resolved_after_user_rank = _non_negative_int(after_user_rank, "after_user_rank")
        resolved_after_user_id = _optional_text(
            after_user_id,
            "after_user_id",
            max_length=128,
        )
        with get_connection() as conn:
            rows = conn.execute(
                """
                WITH reconcilable AS (
                SELECT i.*,
                       CASE WHEN i.status IN ('pending', 'running') THEN 0 ELSE 1 END AS recovery_rank
                FROM workflow_run_items i
                JOIN workflow_runs r
                  ON r.run_id = i.run_id AND r.user_id = i.user_id
                WHERE (
                        i.status IN ('pending', 'running')
                        OR (
                        i.status = 'paused'
                        AND i.current_step = 1
                        AND i.current_phase = 'forbidden_check'
                        AND i.current_task_id = ''
                        AND i.pause_requested = 0
                        AND i.cancel_requested = 0
                        AND i.takeover_requested = 0
                        )
                        OR (
                        i.status IN ('paused', 'failed')
                        AND i.cancel_requested = 1
                        )
                        OR (
                        i.status = 'failed'
                        AND i.current_task_id != ''
                        AND i.cancel_requested = 0
                        AND i.takeover_requested = 0
                        AND r.cancel_requested = 0
                        AND (
                            i.failure_code = 'TASK_HARD_TIMEOUT'
                            OR (
                                i.failure_code = ''
                                AND i.error_summary LIKE '任务硬超时%'
                            )
                        )
                        AND EXISTS (
                            SELECT 1
                            FROM async_tasks t
                            WHERE t.task_id = i.current_task_id
                              AND t.user_id = i.user_id
                              AND t.status IN ('pending', 'queued', 'running', 'completed')
                        )
                        )
                        OR (
                        r.status = 'cancelled'
                        AND i.status IN ('paused', 'failed')
                        )
                  )
                  AND r.status IN ('active', 'paused', 'cancelled', 'failed')
                ),
                ranked AS (
                    SELECT reconcilable.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY user_id
                               ORDER BY recovery_rank ASC, updated_at ASC, item_id ASC
                           ) AS user_rank
                    FROM reconcilable
                )
                SELECT *
                FROM ranked
                ORDER BY CASE
                             WHEN user_rank > ?
                               OR (user_rank = ? AND user_id > ?)
                             THEN 0 ELSE 1
                         END ASC,
                         user_rank ASC,
                         user_id ASC,
                         recovery_rank ASC,
                         updated_at ASC,
                         item_id ASC
                LIMIT ?
                """,
                (
                    resolved_after_user_rank,
                    resolved_after_user_rank,
                    resolved_after_user_id,
                    resolved_limit,
                ),
            ).fetchall()
        result = []
        for row in rows:
            item = self._item_from_row(row)
            item["_reconcile_user_rank"] = int(row["user_rank"] or 0)
            result.append(item)
        return result

    def get_reconcile_cursor(self) -> tuple[int, str]:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (_RECONCILE_CURSOR_META_KEY,),
            ).fetchone()
        if row is None:
            return 0, ""
        try:
            payload = json.loads(str(row["value"] or "{}"))
            return (
                max(int(payload.get("user_rank") or 0), 0),
                _optional_text(payload.get("user_id"), "user_id", max_length=128),
            )
        except (TypeError, ValueError, json.JSONDecodeError, WorkflowValidationError):
            return 0, ""

    def set_reconcile_cursor(self, user_rank: int, user_id: object) -> None:
        resolved_rank = _non_negative_int(user_rank, "user_rank")
        resolved_user_id = _optional_text(user_id, "user_id", max_length=128)
        value = json.dumps(
            {"user_rank": resolved_rank, "user_id": resolved_user_id},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        now = _now_iso()
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (_RECONCILE_CURSOR_META_KEY, value, now),
            )

    def list_unfinalized_terminal_items(self, *, limit: int = 500) -> list[dict[str, Any]]:
        """Return terminal items whose project/run consistency is not durable."""

        resolved_limit = min(max(_non_negative_int(limit, "limit"), 1), 2000)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM workflow_run_items
                WHERE status IN ('completed', 'cancelled') AND finalized_at = ''
                ORDER BY updated_at ASC, item_id ASC
                LIMIT ?
                """,
                (resolved_limit,),
            ).fetchall()
        return [self._item_from_row(row) for row in rows]

    def get_batch_context_by_project(
        self,
        user_id: object,
        project_name: object,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_project_name = _required_text(project_name, "project_name", max_length=240)
        with get_connection() as conn:
            item_row = conn.execute(
                """
                SELECT i.*
                FROM workflow_run_items i
                JOIN workflow_runs r ON r.run_id = i.run_id AND r.user_id = i.user_id
                WHERE i.user_id = ? AND i.project_name = ? AND r.deleted_at = ''
                """,
                (resolved_user_id, resolved_project_name),
            ).fetchone()
            if item_row is None:
                return None
            run_row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (item_row["run_id"], resolved_user_id),
            ).fetchone()
        if run_row is None:
            raise WorkflowDataError("workflow item references a missing run")
        return {"run": self._run_from_row(run_row), "item": self._item_from_row(item_row)}

    # -- Compare-and-set transitions ------------------------------------

    def compare_and_set_item(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        expected_statuses: Iterable[str] | None = None,
        **changes: Any,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        normalized_expected_statuses = self._normalize_status_filter(
            expected_statuses,
            ITEM_STATUSES,
            "item status",
        )
        assignments, values = self._prepare_item_changes(changes)
        if not assignments:
            raise WorkflowValidationError("at least one item field must be updated")

        now = _now_iso()
        assignments.extend(["version = version + 1", "updated_at = ?"])
        values.append(now)
        where = "item_id = ? AND user_id = ? AND version = ?"
        values.extend([resolved_item_id, resolved_user_id, resolved_version])
        if normalized_expected_statuses:
            where += f" AND status IN ({','.join('?' for _ in normalized_expected_statuses)})"
            values.extend(normalized_expected_statuses)

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                f"UPDATE workflow_run_items SET {', '.join(assignments)} WHERE {where}",
                values,
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if row is None:
                raise WorkflowRepositoryError("updated workflow item was not readable")
            self._refresh_run_counts_in_connection(conn, str(row["run_id"]), resolved_user_id, now)
        return self._item_from_row(row)

    def retry_failed_item_with_quota(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        current_phase: object,
        max_active_items: int,
    ) -> dict[str, Any] | None:
        """Atomically claim an active-item slot and reopen one failed item.

        The active-item count and the failed -> pending transition share the
        same ``BEGIN IMMEDIATE`` transaction.  A separate pre-check would let
        concurrent retries both observe the final free slot.
        """

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        resolved_phase = _required_text(current_phase, "current_phase", max_length=80)
        resolved_limit = _non_negative_int(max_active_items, "max_active_items")
        if resolved_limit < 1:
            raise WorkflowValidationError("max_active_items must be positive")
        now = _now_iso()

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if (
                row is None
                or str(row["status"] or "") != "failed"
                or int(row["version"] or 0) != resolved_version
            ):
                return None

            if _count_resource_active_items(conn, resolved_user_id) >= resolved_limit:
                raise WorkflowQuotaExceededError(
                    f"active workflow item quota exceeded ({resolved_limit})"
                )

            run_id = str(row["run_id"] or "")
            run = conn.execute(
                "SELECT status FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (run_id, resolved_user_id),
            ).fetchone()
            if run is None or str(run["status"] or "") in {"completed", "cancelled"}:
                return None

            cursor = conn.execute(
                """
                UPDATE workflow_run_items
                SET status = 'pending', current_phase = ?, current_task_id = '',
                    task_bound_at = '', failed_step = NULL, failed_phase = '',
                    error_summary = '', retry_blocked = 0, failure_code = '',
                    failed_at = '', pause_requested = 0, pause_reason = '', paused_at = '',
                    cancel_requested = 0, cancel_reason = '', attempt = 0,
                    forbidden_rewrite_count = 0,
                    takeover_requested = 0, takeover_at = '',
                    version = version + 1, updated_at = ?
                WHERE item_id = ? AND user_id = ? AND status = 'failed' AND version = ?
                """,
                (
                    resolved_phase,
                    now,
                    resolved_item_id,
                    resolved_user_id,
                    resolved_version,
                ),
            )
            if cursor.rowcount != 1:
                return None
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'active', cancel_requested = 0, cancel_reason = '',
                    failed_at = '',
                    version = version + 1, updated_at = ?
                WHERE run_id = ? AND user_id = ? AND status IN ('failed', 'paused', 'active')
                """,
                (now, run_id, resolved_user_id),
            )
            self._refresh_run_counts_in_connection(conn, run_id, resolved_user_id, now)
            updated = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
        return self._item_from_row(updated) if updated is not None else None

    def recover_completed_hard_timeout_item(
        self,
        user_id: object,
        item_id: object,
        *,
        task_id: object,
        expected_version: int,
    ) -> dict[str, Any] | None:
        """Atomically reopen only the same late-completing hard-timeout task."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_task_id = _required_text(task_id, "task_id", max_length=160)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        now = _now_iso()

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT i.*, r.status AS run_status,
                       r.cancel_requested AS run_cancel_requested
                FROM workflow_run_items i
                JOIN workflow_runs r
                  ON r.run_id = i.run_id AND r.user_id = i.user_id
                WHERE i.item_id = ? AND i.user_id = ?
                """,
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if (
                row is None
                or str(row["status"] or "") != "failed"
                or int(row["version"] or 0) != resolved_version
                or str(row["current_task_id"] or "") != resolved_task_id
                or bool(row["cancel_requested"])
                or bool(row["takeover_requested"])
                or bool(row["run_cancel_requested"])
                or str(row["run_status"] or "") in {"completed", "cancelled"}
            ):
                return None
            failure_code = str(row["failure_code"] or "").strip().upper()
            error_summary = str(row["error_summary"] or "").strip()
            legacy_timeout = not failure_code and error_summary.startswith("任务硬超时")
            if failure_code != "TASK_HARD_TIMEOUT" and not legacy_timeout:
                return None

            cursor = conn.execute(
                """
                UPDATE workflow_run_items
                SET status = 'running', failed_step = NULL, failed_phase = '',
                    error_summary = '', retry_blocked = 0, failure_code = '',
                    failed_at = '', version = version + 1, updated_at = ?
                WHERE item_id = ? AND user_id = ? AND version = ?
                  AND status = 'failed' AND current_task_id = ?
                  AND cancel_requested = 0 AND takeover_requested = 0
                """,
                (
                    now,
                    resolved_item_id,
                    resolved_user_id,
                    resolved_version,
                    resolved_task_id,
                ),
            )
            if cursor.rowcount != 1:
                return None
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'active', failed_at = '', version = version + 1,
                    updated_at = ?
                WHERE run_id = ? AND user_id = ?
                  AND status IN ('active', 'paused', 'failed')
                  AND cancel_requested = 0
                """,
                (now, str(row["run_id"]), resolved_user_id),
            )
            self._refresh_run_counts_in_connection(
                conn,
                str(row["run_id"]),
                resolved_user_id,
                now,
            )
            updated = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
        return self._item_from_row(updated) if updated is not None else None

    def bind_task(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        task_id: object,
        current_step: int,
        current_phase: object,
        expected_statuses: Iterable[str] = ("pending",),
        increment_attempt: bool = True,
    ) -> dict[str, Any] | None:
        return self.compare_and_set_item(
            user_id,
            item_id,
            expected_version=expected_version,
            expected_statuses=expected_statuses,
            status="running",
            current_step=current_step,
            current_phase=current_phase,
            current_task_id=_required_text(task_id, "task_id", max_length=160),
            task_bound_at=_now_iso(),
            error_summary="",
            increment_attempt=increment_attempt,
        )

    def request_item_cancel(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        reason: object = "",
        wait_for_bound_task: bool = False,
    ) -> dict[str, Any] | None:
        return self._request_item_stop(
            user_id,
            item_id,
            expected_version=expected_version,
            reason=reason,
            takeover=False,
            wait_for_bound_task=wait_for_bound_task,
        )

    def request_item_pause(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        reason: object = "user_paused_item",
    ) -> dict[str, Any] | None:
        """Pause immediately when unbound, otherwise stop after the bound phase."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        resolved_reason = _optional_text(reason, "pause_reason", max_length=2000)
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                """
                SELECT * FROM workflow_run_items
                WHERE item_id = ? AND user_id = ? AND version = ?
                """,
                (resolved_item_id, resolved_user_id, resolved_version),
            ).fetchone()
            if current is None:
                return None
            status = str(current["status"] or "")
            if status not in {"pending", "running"}:
                return None
            if bool(current["cancel_requested"]) or bool(current["takeover_requested"]):
                return None
            immediate = status == "pending" and not str(current["current_task_id"] or "").strip()
            if immediate:
                cursor = conn.execute(
                    """
                    UPDATE workflow_run_items
                    SET status = 'paused', pause_requested = 1, pause_reason = ?, paused_at = ?,
                        current_task_id = '', task_bound_at = '', version = version + 1, updated_at = ?
                    WHERE item_id = ? AND user_id = ? AND version = ?
                      AND status = 'pending' AND current_task_id = ''
                      AND cancel_requested = 0 AND takeover_requested = 0
                    """,
                    (resolved_reason, now, now, resolved_item_id, resolved_user_id, resolved_version),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE workflow_run_items
                    SET pause_requested = 1, pause_reason = ?, version = version + 1, updated_at = ?
                    WHERE item_id = ? AND user_id = ? AND version = ?
                      AND status IN ('pending', 'running')
                      AND cancel_requested = 0 AND takeover_requested = 0
                    """,
                    (resolved_reason, now, resolved_item_id, resolved_user_id, resolved_version),
                )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            self._refresh_run_counts_in_connection(
                conn,
                str(current["run_id"]),
                resolved_user_id,
                now,
            )
        return self._item_from_row(row) if row is not None else None

    def pause_requested_item(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        expected_statuses: Iterable[str] = ("pending", "running"),
    ) -> dict[str, Any] | None:
        """Consume a durable pause request after the current phase is persisted."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        statuses = self._normalize_status_filter(expected_statuses, ITEM_STATUSES, "item status")
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in statuses)
            cursor = conn.execute(
                f"""
                UPDATE workflow_run_items
                SET status = 'paused', paused_at = ?, current_task_id = '', task_bound_at = '',
                    version = version + 1, updated_at = ?
                WHERE item_id = ? AND user_id = ? AND version = ?
                  AND status IN ({placeholders}) AND pause_requested = 1
                  AND current_task_id = ''
                  AND cancel_requested = 0 AND takeover_requested = 0
                """,
                (now, now, resolved_item_id, resolved_user_id, resolved_version, *statuses),
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if row is None:
                raise WorkflowRepositoryError("paused workflow item was not readable")
            self._refresh_run_counts_in_connection(conn, str(row["run_id"]), resolved_user_id, now)
        return self._item_from_row(row)

    def resume_paused_item(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                UPDATE workflow_run_items
                SET status = CASE WHEN status = 'paused' THEN 'pending' ELSE status END,
                    pause_requested = 0, pause_reason = '', paused_at = '',
                    current_task_id = CASE WHEN status = 'paused' THEN '' ELSE current_task_id END,
                    task_bound_at = CASE WHEN status = 'paused' THEN '' ELSE task_bound_at END,
                    version = version + 1, updated_at = ?
                WHERE item_id = ? AND user_id = ? AND version = ?
                  AND status IN ('pending', 'running', 'paused') AND pause_requested = 1
                  AND cancel_requested = 0 AND takeover_requested = 0
                """,
                (now, resolved_item_id, resolved_user_id, resolved_version),
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if row is None:
                raise WorkflowRepositoryError("resumed workflow item was not readable")
            self._refresh_run_counts_in_connection(conn, str(row["run_id"]), resolved_user_id, now)
        return self._item_from_row(row)

    def request_item_takeover(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        wait_for_bound_task: bool = False,
    ) -> dict[str, Any] | None:
        return self._request_item_stop(
            user_id,
            item_id,
            expected_version=expected_version,
            reason="manual_takeover",
            takeover=True,
            wait_for_bound_task=wait_for_bound_task,
        )

    def _request_item_stop(
        self,
        user_id: object,
        item_id: object,
        *,
        expected_version: int,
        reason: object,
        takeover: bool,
        wait_for_bound_task: bool,
    ) -> dict[str, Any] | None:
        """Request cancellation without unlocking a still-running project.

        A running worker cannot be killed.  Its item therefore remains
        ``running`` with the task binding intact until the completion/advance
        path observes the request and closes it.  Items without a running task
        can become terminal immediately.
        """

        resolved_user_id = normalize_user_id(user_id)
        resolved_item_id = _required_text(item_id, "item_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        resolved_reason = _optional_text(reason, "cancel_reason", max_length=2000)
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                """
                SELECT status, run_id, current_task_id
                FROM workflow_run_items
                WHERE item_id = ? AND user_id = ? AND version = ?
                """,
                (resolved_item_id, resolved_user_id, resolved_version),
            ).fetchone()
            if current is None or str(current["status"]) in {"completed", "cancelled"}:
                return None

            keep_bound = str(current["status"]) == "running" or (
                bool(wait_for_bound_task) and bool(str(current["current_task_id"] or "").strip())
            )
            if keep_bound:
                assignments = [
                    "cancel_requested = 1",
                    "cancel_reason = ?",
                    "version = version + 1",
                    "updated_at = ?",
                ]
                values: list[Any] = [resolved_reason, now]
                if takeover:
                    assignments.extend(["takeover_requested = 1", "takeover_at = ?"])
                    values.append(now)
            else:
                assignments = [
                    "status = 'cancelled'",
                    "cancel_requested = 1",
                    "cancel_reason = ?",
                    "cancelled_at = ?",
                    "current_task_id = ''",
                    "task_bound_at = ''",
                    "current_phase = ?",
                    "version = version + 1",
                    "updated_at = ?",
                ]
                values = [resolved_reason, now, "takeover" if takeover else "cancelled", now]
                if takeover:
                    assignments.extend(["takeover_requested = 1", "takeover_at = ?"])
                    values.append(now)

            values.extend([resolved_item_id, resolved_user_id, resolved_version, str(current["status"])])
            cursor = conn.execute(
                f"""
                UPDATE workflow_run_items
                SET {', '.join(assignments)}
                WHERE item_id = ? AND user_id = ? AND version = ? AND status = ?
                """,
                values,
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_run_items WHERE item_id = ? AND user_id = ?",
                (resolved_item_id, resolved_user_id),
            ).fetchone()
            if row is None:
                raise WorkflowRepositoryError("updated workflow item was not readable")
            self._refresh_run_counts_in_connection(
                conn,
                str(current["run_id"]),
                resolved_user_id,
                now,
            )
        return self._item_from_row(row)

    def _prepare_item_changes(self, changes: Mapping[str, Any]) -> tuple[list[str], list[Any]]:
        allowed_fields = {
            "copy_text",
            "generated_title",
            "current_step",
            "current_phase",
            "status",
            "failed_step",
            "failed_phase",
            "error_summary",
            "retry_blocked",
            "failure_code",
            "current_task_id",
            "task_bound_at",
            "attempt",
            "forbidden_rewrite_count",
            "pause_requested",
            "pause_reason",
            "paused_at",
            "cancel_requested",
            "cancel_reason",
            "cancelled_at",
            "takeover_requested",
            "takeover_at",
            "completed_at",
            "failed_at",
            "finalized_at",
        }
        unknown = set(changes) - allowed_fields - {"increment_attempt"}
        if unknown:
            raise WorkflowValidationError(f"unsupported item fields: {', '.join(sorted(unknown))}")
        if "attempt" in changes and changes.get("increment_attempt"):
            raise WorkflowValidationError("attempt and increment_attempt cannot be used together")

        assignments: list[str] = []
        values: list[Any] = []
        for field, raw in changes.items():
            if field == "increment_attempt":
                if raw:
                    assignments.append("attempt = attempt + 1")
                continue
            if field == "status":
                value: Any = _status(raw, ITEM_STATUSES, "item status")
            elif field in {"current_step", "failed_step"}:
                value = _step(raw, field, nullable=field == "failed_step")
            elif field in {"attempt", "forbidden_rewrite_count"}:
                value = _non_negative_int(raw, field)
            elif field in {"pause_requested", "cancel_requested", "takeover_requested", "retry_blocked"}:
                value = int(bool(raw))
            elif field in {
                "task_bound_at",
                "paused_at",
                "cancelled_at",
                "takeover_at",
                "completed_at",
                "failed_at",
                "finalized_at",
            }:
                value = _iso_text(raw, field)
            elif field == "copy_text":
                value = _required_text(raw, field, max_length=200_000)
            elif field == "generated_title":
                value = _optional_text(raw, field, max_length=1000)
            elif field in {"current_phase", "failed_phase", "failure_code"}:
                value = _required_text(raw, field, max_length=128) if field == "current_phase" else _optional_text(
                    raw,
                    field,
                    max_length=128,
                )
            elif field == "current_task_id":
                value = _optional_text(raw, field, max_length=160)
            else:
                value = _optional_text(raw, field, max_length=4000)
            assignments.append(f"{field} = ?")
            values.append(value)

        status = str(changes.get("status") or "").strip().lower()
        now = _now_iso()
        if status == "completed" and "completed_at" not in changes:
            assignments.append("completed_at = ?")
            values.append(now)
        if status == "cancelled" and "cancelled_at" not in changes:
            assignments.append("cancelled_at = ?")
            values.append(now)
        if status == "paused" and "paused_at" not in changes:
            assignments.append("paused_at = ?")
            values.append(now)
        if status == "failed" and "failed_at" not in changes:
            assignments.append("failed_at = ?")
            values.append(now)
        return assignments, values

    def compare_and_set_run_status(
        self,
        user_id: object,
        run_id: object,
        *,
        expected_version: int,
        status: object,
        expected_statuses: Iterable[str] | None = None,
        cancel_requested: bool | None = None,
        cancel_reason: object | None = None,
    ) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        resolved_version = _non_negative_int(expected_version, "expected_version")
        resolved_status = _status(status, RUN_STATUSES, "run status")
        normalized_expected_statuses = self._normalize_status_filter(
            expected_statuses,
            RUN_STATUSES,
            "run status",
        )
        now = _now_iso()
        assignments = ["status = ?", "version = version + 1", "updated_at = ?"]
        values: list[Any] = [resolved_status, now]
        if cancel_requested is not None:
            assignments.append("cancel_requested = ?")
            values.append(int(bool(cancel_requested)))
        if cancel_reason is not None:
            assignments.append("cancel_reason = ?")
            values.append(_optional_text(cancel_reason, "cancel_reason", max_length=2000))
        if resolved_status == "cancelled":
            assignments.append("cancelled_at = ?")
            values.append(now)
        if resolved_status == "completed":
            assignments.append("completed_at = ?")
            values.append(now)
        if resolved_status == "failed":
            assignments.append("failed_at = ?")
            values.append(now)
        elif resolved_status == "active":
            assignments.append("failed_at = ''")

        where = "run_id = ? AND user_id = ? AND version = ?"
        values.extend([resolved_run_id, resolved_user_id, resolved_version])
        if normalized_expected_statuses:
            where += f" AND status IN ({','.join('?' for _ in normalized_expected_statuses)})"
            values.extend(normalized_expected_statuses)

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                f"UPDATE workflow_runs SET {', '.join(assignments)} WHERE {where}",
                values,
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
        if row is None:
            raise WorkflowRepositoryError("updated workflow run was not readable")
        return self._run_from_row(row)

    def reactivate_failed_run_with_quota(
        self,
        user_id: object,
        run_id: object,
        *,
        max_active_runs: int,
    ) -> dict[str, Any] | None:
        """Reactivate one failed run under the same atomic active-run quota."""

        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        resolved_limit = _non_negative_int(max_active_runs, "max_active_runs")
        if resolved_limit < 1:
            raise WorkflowValidationError("max_active_runs must be positive")
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if row is None:
                return None
            status = str(row["status"] or "")
            if status in ACTIVE_RUN_STATUSES:
                return self._run_from_row(row)
            if status != "failed":
                return None
            placeholders = ",".join("?" for _ in ACTIVE_RUN_STATUSES)
            active = conn.execute(
                f"""
                SELECT COUNT(*) AS total
                FROM workflow_runs
                WHERE user_id = ? AND run_id != ? AND status IN ({placeholders})
                """,
                (resolved_user_id, resolved_run_id, *sorted(ACTIVE_RUN_STATUSES)),
            ).fetchone()
            if int(active["total"] or 0) >= resolved_limit:
                raise WorkflowQuotaExceededError(
                    f"active workflow run quota exceeded ({resolved_limit})"
                )
            cursor = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'active', cancel_requested = 0, cancel_reason = '',
                    failed_at = '',
                    version = version + 1, updated_at = ?
                WHERE run_id = ? AND user_id = ? AND status = 'failed' AND version = ?
                """,
                (now, resolved_run_id, resolved_user_id, int(row["version"])),
            )
            if cursor.rowcount != 1:
                return None
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
        return self._run_from_row(updated) if updated is not None else None

    # -- Counts and quota ------------------------------------------------

    def aggregate_run_counts(self, user_id: object, run_id: object) -> dict[str, int] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        with get_connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if exists is None:
                return None
            rows = conn.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM workflow_run_items
                WHERE run_id = ? AND user_id = ?
                GROUP BY status
                """,
                (resolved_run_id, resolved_user_id),
            ).fetchall()
        counts = self._counts_for_statuses([])
        for row in rows:
            counts[str(row["status"])] = int(row["count"])
        counts["total"] = sum(counts.values())
        return counts

    def refresh_run_counts(self, user_id: object, run_id: object) -> dict[str, Any] | None:
        resolved_user_id = normalize_user_id(user_id)
        resolved_run_id = _required_text(run_id, "run_id", max_length=128)
        now = _now_iso()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute(
                "SELECT 1 FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
            if exists is None:
                return None
            self._refresh_run_counts_in_connection(conn, resolved_run_id, resolved_user_id, now)
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND user_id = ?",
                (resolved_run_id, resolved_user_id),
            ).fetchone()
        return self._run_from_row(row) if row is not None else None

    def _refresh_run_counts_in_connection(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        user_id: str,
        now: str,
    ) -> None:
        rows = conn.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM workflow_run_items
            WHERE run_id = ? AND user_id = ?
            GROUP BY status
            """,
            (run_id, user_id),
        ).fetchall()
        counts = self._counts_for_statuses([])
        for row in rows:
            counts[str(row["status"])] = int(row["count"])
        conn.execute(
            """
            UPDATE workflow_runs
            SET item_total = ?, item_pending = ?, item_running = ?, item_done = ?,
                item_failed = ?, item_paused = ?, item_cancelled = ?,
                version = version + 1, updated_at = ?
            WHERE run_id = ? AND user_id = ?
            """,
            (
                sum(counts.values()),
                counts["pending"],
                counts["running"],
                counts["completed"],
                counts["failed"],
                counts["paused"],
                counts["cancelled"],
                now,
                run_id,
                user_id,
            ),
        )

    def count_active_runs(self, user_id: object) -> int:
        resolved_user_id = normalize_user_id(user_id)
        placeholders = ",".join("?" for _ in ACTIVE_RUN_STATUSES)
        with get_connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS count FROM workflow_runs WHERE user_id = ? AND status IN ({placeholders})",
                (resolved_user_id, *sorted(ACTIVE_RUN_STATUSES)),
            ).fetchone()
        return int(row["count"] if row is not None else 0)

    def count_active_items(self, user_id: object) -> int:
        resolved_user_id = normalize_user_id(user_id)
        with get_connection() as conn:
            return _count_resource_active_items(conn, resolved_user_id)

    def get_user_quota_state(
        self,
        user_id: object,
        *,
        active_item_limit: int = MAX_ACTIVE_ITEMS_PER_USER,
    ) -> dict[str, Any]:
        resolved_limit = _non_negative_int(active_item_limit, "active_item_limit")
        active_runs = self.count_active_runs(user_id)
        active_items = self.count_active_items(user_id)
        return {
            # Keep active_runs visible for operators while product admission is
            # now based on independently added workflow items.
            "active_runs": active_runs,
            "active_items": active_items,
            "active_item_limit": resolved_limit,
            "can_add_item": active_items < resolved_limit,
            "can_create_run": active_items < resolved_limit,
        }

    @staticmethod
    def _counts_for_statuses(statuses: Iterable[str]) -> dict[str, int]:
        counts = {status: 0 for status in sorted(ITEM_STATUSES)}
        for status in statuses:
            counts[status] += 1
        return counts

    @staticmethod
    def _normalize_status_filter(
        statuses: Iterable[str] | None,
        allowed: frozenset[str],
        field: str,
    ) -> tuple[str, ...]:
        if statuses is None:
            return ()
        if isinstance(statuses, str):
            raw_values = (statuses,)
        else:
            raw_values = tuple(statuses)
        return tuple(sorted({_status(value, allowed, field) for value in raw_values}))

    @staticmethod
    def _preset_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "preset_id": str(row["preset_id"]),
            "user_id": str(row["user_id"]),
            "name": str(row["name"]),
            "description": str(row["description"]),
            "source_project_name": str(row["source_project_name"]),
            "snapshot": _load_snapshot(row["snapshot_json"], "preset snapshot"),
            "version": int(row["version"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": str(row["run_id"]),
            "user_id": str(row["user_id"]),
            "name": str(row["name"]),
            "preset_id": str(row["preset_id"] or ""),
            "preset_name": str(row["preset_name"]),
            "client_request_id": str(row["client_request_id"]),
            "preset_snapshot": _load_snapshot(row["preset_snapshot_json"], "run preset snapshot"),
            "status": str(row["status"]),
            "item_total": int(row["item_total"]),
            "item_pending": int(row["item_pending"]),
            "item_running": int(row["item_running"]),
            "item_done": int(row["item_done"]),
            "item_failed": int(row["item_failed"]),
            "item_paused": int(row["item_paused"]),
            "item_cancelled": int(row["item_cancelled"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "cancel_reason": str(row["cancel_reason"]),
            "cancelled_at": str(row["cancelled_at"]),
            "completed_at": str(row["completed_at"]),
            "failed_at": str(row["failed_at"]),
            "archived_at": str(row["archived_at"]),
            "deleted_at": str(row["deleted_at"]),
            "version": int(row["version"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _item_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "item_id": str(row["item_id"]),
            "run_id": str(row["run_id"]),
            "user_id": str(row["user_id"]),
            "item_index": int(row["item_index"]),
            "project_name": str(row["project_name"]),
            "copy_text": str(row["copy_text"]),
            "generated_title": str(row["generated_title"]),
            "current_step": int(row["current_step"]),
            "current_phase": str(row["current_phase"]),
            "status": str(row["status"]),
            "failed_step": int(row["failed_step"]) if row["failed_step"] is not None else None,
            "failed_phase": str(row["failed_phase"]),
            "error_summary": str(row["error_summary"]),
            "retry_blocked": bool(row["retry_blocked"]),
            "failure_code": str(row["failure_code"]),
            "current_task_id": str(row["current_task_id"]),
            "task_bound_at": str(row["task_bound_at"]),
            "attempt": int(row["attempt"]),
            "forbidden_rewrite_count": int(row["forbidden_rewrite_count"]),
            "version": int(row["version"]),
            "pause_requested": bool(row["pause_requested"]),
            "pause_reason": str(row["pause_reason"]),
            "paused_at": str(row["paused_at"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "cancel_reason": str(row["cancel_reason"]),
            "cancelled_at": str(row["cancelled_at"]),
            "takeover_requested": bool(row["takeover_requested"]),
            "takeover_at": str(row["takeover_at"]),
            "completed_at": str(row["completed_at"]),
            "failed_at": str(row["failed_at"]),
            "finalized_at": str(row["finalized_at"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
