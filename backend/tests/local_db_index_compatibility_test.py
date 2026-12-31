import hashlib
import sqlite3
from pathlib import Path

from app.core import local_db


def _event_rows_hash(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        """
        SELECT id, task_id, user_id, project_name, step_key, task_type,
               queue_name, worker_id, event, message, detail, level, stage,
               fields_json, created_at
        FROM async_task_events
        ORDER BY id ASC
        """
    ).fetchall()
    payload = "\n".join("\t".join(str(value) for value in row) for row in rows)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def test_init_replaces_legacy_datetime_event_index_without_changing_rows(
    monkeypatch, tmp_path: Path
):
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None

    try:
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            conn.execute("DROP INDEX IF EXISTS idx_async_task_events_user_id")
            conn.execute(
                """
                CREATE INDEX idx_async_task_events_user_created
                ON async_task_events(user_id, datetime(created_at) DESC, id DESC)
                """
            )
            for task_number in range(1, 4):
                conn.execute(
                    """
                    INSERT INTO async_task_events (
                        task_id, user_id, project_name, step_key, task_type,
                        queue_name, worker_id, event, message, detail, level,
                        stage, fields_json, created_at
                    )
                    VALUES (?, 'user-1', '', '', 'test', 'default', '',
                            'progress', ?, '', 'user', '', '{}', ?)
                    """,
                    (
                        f"task-{task_number}",
                        f"event-{task_number}",
                        f"2026-07-10T10:00:0{task_number}+08:00",
                    ),
                )
            before_count = conn.execute("SELECT COUNT(*) FROM async_task_events").fetchone()[0]
            before_hash = _event_rows_hash(conn)

        local_db._db_initialized_path = None
        local_db.init_local_db()

        with sqlite3.connect(db_path) as conn:
            index_names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            key_columns = [
                (row[2], row[3])
                for row in conn.execute(
                    "PRAGMA index_xinfo('idx_async_task_events_user_id')"
                ).fetchall()
                if row[5] == 1
            ]
            after_count = conn.execute("SELECT COUNT(*) FROM async_task_events").fetchone()[0]
            after_hash = _event_rows_hash(conn)
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]

        assert "idx_async_task_events_user_created" not in index_names
        assert "idx_async_task_events_user_id" in index_names
        assert key_columns == [("user_id", 0), ("id", 1)]
        assert after_count == before_count == 3
        assert after_hash == before_hash
        assert integrity == "ok"
    finally:
        local_db._db_initialized_path = None
        local_db._storage_dirs_ready = False


def test_init_adds_task_center_lifecycle_columns_to_existing_workflow_tables(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "workflow-migration.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None

    run_columns = {"client_request_id", "failed_at", "archived_at", "deleted_at"}
    item_columns = {"pause_requested", "pause_reason", "paused_at", "failed_at"}
    try:
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            conn.execute("DROP INDEX IF EXISTS idx_workflow_runs_user_visibility_updated")
            conn.execute("DROP INDEX IF EXISTS idx_workflow_runs_user_client_request")
            for column in sorted(item_columns):
                conn.execute(f"ALTER TABLE workflow_run_items DROP COLUMN {column}")
            for column in sorted(run_columns):
                conn.execute(f"ALTER TABLE workflow_runs DROP COLUMN {column}")
            for index in range(2):
                conn.execute(
                    """
                    INSERT INTO workflow_runs (
                        run_id, user_id, name, preset_snapshot_json, status,
                        item_total, item_pending, created_at, updated_at
                    ) VALUES (?, 'legacy-user', '', '{}', 'active', 1, 1, 'now', 'now')
                    """,
                    (f"legacy-run-{index}",),
                )

        local_db._db_initialized_path = None
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            migrated_runs = {row[1] for row in conn.execute("PRAGMA table_info(workflow_runs)")}
            migrated_items = {
                row[1] for row in conn.execute("PRAGMA table_info(workflow_run_items)")
            }
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            legacy_request_ids = conn.execute(
                """
                SELECT client_request_id FROM workflow_runs
                WHERE user_id = 'legacy-user'
                ORDER BY run_id
                """
            ).fetchall()
        assert run_columns <= migrated_runs
        assert item_columns <= migrated_items
        assert "idx_workflow_runs_user_visibility_updated" in indexes
        assert "idx_workflow_runs_user_client_request" in indexes
        assert legacy_request_ids == [("",), ("",)]
    finally:
        local_db._db_initialized_path = None
        local_db._storage_dirs_ready = False


def test_init_migrates_legacy_async_tasks_before_creating_fair_scheduler_indexes(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "fair-scheduler-migration.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    fair_columns = {
        "idempotency_key",
        "admission_counted",
        "fair_cost_estimate",
        "fair_claim_started_at",
        "scheduler_delay_seconds",
        "effective_priority",
    }
    try:
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO async_tasks (
                    task_id, user_id, project_name, step_key, task_type,
                    status, created_at, updated_at
                ) VALUES (
                    'legacy-task-1', 'legacy-user', 'legacy-project',
                    'step1', 'legacy-task', 'completed', 'before', 'before'
                )
                """
            )
            conn.execute("DROP INDEX IF EXISTS idx_async_tasks_user_idempotency_active")
            conn.execute("DROP INDEX IF EXISTS idx_async_tasks_queue_user_status_created")
            conn.execute("DROP INDEX IF EXISTS idx_async_tasks_user_admission_created")
            conn.execute("DROP INDEX IF EXISTS idx_async_tasks_queue_started_delay")
            for column in sorted(fair_columns):
                conn.execute(f"ALTER TABLE async_tasks DROP COLUMN {column}")
            conn.execute("DROP TABLE IF EXISTS task_queue_user_state")
            conn.execute("DROP TABLE IF EXISTS task_type_runtime_stats")

        local_db._db_initialized_path = None
        local_db.init_local_db()
        # A second initialization is part of the migration contract.
        local_db._db_initialized_path = None
        local_db.init_local_db()

        with sqlite3.connect(db_path) as conn:
            migrated_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(async_tasks)")
            }
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            legacy_row = conn.execute(
                """
                SELECT status, idempotency_key, admission_counted,
                       fair_cost_estimate, fair_claim_started_at,
                       scheduler_delay_seconds, effective_priority
                FROM async_tasks WHERE task_id = 'legacy-task-1'
                """
            ).fetchone()
            wait_query_plan = " ".join(
                str(row[3])
                for row in conn.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT user_id, scheduler_delay_seconds
                    FROM async_tasks
                    WHERE queue_name = 'gpu'
                      AND scheduler_delay_seconds > 0
                      AND started_at >= '2026-01-01'
                    ORDER BY started_at DESC
                    LIMIT 1000
                    """
                ).fetchall()
            )
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]

        assert fair_columns <= migrated_columns
        assert {
            "idx_async_tasks_user_idempotency_active",
            "idx_async_tasks_queue_user_status_created",
            "idx_async_tasks_user_admission_created",
            "idx_async_tasks_queue_started_delay",
        } <= indexes
        assert {"task_queue_user_state", "task_type_runtime_stats"} <= tables
        assert legacy_row == ("completed", "", 1, 0.0, "", 0.0, 0)
        assert "idx_async_tasks_queue_started_delay" in wait_query_plan
        assert integrity == "ok"
    finally:
        local_db._db_initialized_path = None
        local_db._storage_dirs_ready = False
