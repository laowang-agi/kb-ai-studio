from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.api.deps as deps
import app.api.task_manager as task_manager_module
import app.core.local_db as local_db
from app.api.routers import tasks
from app.api.task_manager import TaskManager
from app.core.local_db import get_connection


@pytest.fixture()
def cleanup_client(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "queue")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "0")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    deps._task_manager = TaskManager()

    app = FastAPI()

    @app.middleware("http")
    async def inject_test_user(request: Request, call_next):
        role = str(request.headers.get("x-test-role") or "")
        if role:
            request.state.current_user = {
                "id": f"{role}-id",
                "user_id": f"{role}-id",
                "username": f"{role}-operator",
                "role": role,
                "legal_acceptance_required": False,
            }
        return await call_next(request)

    app.include_router(tasks.router)
    with TestClient(app) as client:
        yield client, deps._task_manager

    deps._task_manager = None
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _admin_headers() -> dict[str, str]:
    return {"x-test-role": "admin"}


def _seed_task(
    task_id: str,
    *,
    status: str,
    user_id: str,
    queue_name: str,
    project_name: str,
    message: str,
    created_at: str,
    event_count: int = 1,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, status, message, created_at, updated_at
            ) VALUES (?, ?, ?, 'step5', 'subtitle_render', ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                user_id,
                project_name,
                queue_name,
                status,
                message,
                created_at,
                created_at,
            ),
        )
        for index in range(event_count):
            conn.execute(
                """
                INSERT INTO async_task_events (
                    task_id, user_id, project_name, task_type,
                    queue_name, event, message, created_at
                ) VALUES (?, ?, ?, 'subtitle_render', ?, 'progress', ?, ?)
                """,
                (
                    task_id,
                    user_id,
                    project_name,
                    queue_name,
                    f"event-{index}",
                    created_at,
                ),
            )


def _task_ids() -> list[str]:
    with get_connection() as conn:
        return [
            str(row["task_id"])
            for row in conn.execute("SELECT task_id FROM async_tasks ORDER BY task_id").fetchall()
        ]


def _event_task_ids() -> list[str]:
    with get_connection() as conn:
        return [
            str(row["task_id"])
            for row in conn.execute("SELECT task_id FROM async_task_events ORDER BY task_id, id").fetchall()
        ]


def _write_task_log(manager: TaskManager, task_id: str) -> Path:
    path = manager._task_console_log_path(task_id)  # noqa: SLF001
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"log for {task_id}\n", encoding="utf-8")
    return path


def _seed_business_records_for_task(task_id: str) -> Path:
    created_at = "2026-07-12T09:00:00+08:00"
    project_dir = local_db.get_data_dir() / "projects" / "project-done"
    media_path = local_db.get_data_dir() / "output" / "covers" / "project-done.png"
    media_path.parent.mkdir(parents=True, exist_ok=True)
    media_path.write_bytes(b"generated-media-must-survive")
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                id, user_id, name, project_dir, created_at, updated_at
            ) VALUES ('project-record', 'user-a', 'project-done', ?, ?, ?)
            """,
            (str(project_dir), created_at, created_at),
        )
        conn.execute(
            """
            INSERT INTO workflow_runs (
                run_id, user_id, name, preset_snapshot_json, status,
                item_total, item_pending, created_at, updated_at
            ) VALUES ('run-record', 'user-a', 'run', '{}', 'active', 1, 1, ?, ?)
            """,
            (created_at, created_at),
        )
        conn.execute(
            """
            INSERT INTO workflow_run_items (
                item_id, run_id, user_id, item_index, project_name,
                copy_text, current_task_id, created_at, updated_at
            ) VALUES ('item-record', 'run-record', 'user-a', 0, 'project-done',
                      'copy', ?, ?, ?)
            """,
            (task_id, created_at, created_at),
        )
    return media_path


def test_cleanup_endpoint_is_admin_only(cleanup_client):
    client, _manager = cleanup_client
    payload = {"scope": "all_terminal", "dry_run": True}

    assert client.post("/api/admin/tasks/cleanup", json=payload).status_code == 401
    assert (
        client.post(
            "/api/admin/tasks/cleanup",
            headers={"x-test-role": "user"},
            json=payload,
        ).status_code
        == 403
    )


def test_filtered_cleanup_dry_run_then_deletes_only_matching_terminal_history(cleanup_client):
    client, manager = cleanup_client
    _seed_task(
        "matching-completed",
        status="completed",
        user_id="user-a",
        queue_name="gpu",
        project_name="needle-project",
        message="needle result",
        created_at="2026-07-10T10:00:00+08:00",
        event_count=2,
    )
    _seed_task(
        "matching-pending",
        status="pending",
        user_id="user-a",
        queue_name="gpu",
        project_name="needle-project",
        message="needle waiting",
        created_at="2026-07-10T11:00:00+08:00",
        event_count=1,
    )
    _seed_task(
        "other-failed",
        status="failed",
        user_id="user-a",
        queue_name="cpu",
        project_name="needle-project",
        message="needle failure",
        created_at="2026-07-10T12:00:00+08:00",
        event_count=1,
    )
    _seed_task(
        "other-cancelled",
        status="cancelled",
        user_id="user-b",
        queue_name="gpu",
        project_name="other-project",
        message="unrelated",
        created_at="2026-07-11T10:00:00+08:00",
        event_count=1,
    )
    matching_log = _write_task_log(manager, "matching-completed")
    active_log = _write_task_log(manager, "matching-pending")

    payload = {
        "scope": "filtered_terminal",
        "dry_run": True,
        "user_id": "user-a",
        "queue_name": "gpu",
        "q": "needle",
        "date_from": "2026-07-10",
        "date_to": "2026-07-10",
    }
    preview = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json=payload,
    )
    assert preview.status_code == 200
    assert preview.json() == {
        "scope": "filtered_terminal",
        "dry_run": True,
        "matched_count": 1,
        "matched_event_count": 2,
        "deleted_task_count": 0,
        "deleted_event_count": 0,
        "active_skipped_count": 1,
        "workflow_protected_count": 0,
        "log_files_matched": 1,
        "log_files_deleted": 0,
        "log_files_failed": 0,
    }
    assert "matching-completed" in _task_ids()
    assert matching_log.exists()

    payload["dry_run"] = False
    response = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json=payload,
    )
    assert response.status_code == 200
    result = response.json()
    assert result["matched_count"] == 1
    assert result["matched_event_count"] == 2
    assert result["deleted_task_count"] == 1
    assert result["deleted_event_count"] == 2
    assert result["active_skipped_count"] == 1
    assert result["log_files_deleted"] == 1
    assert _task_ids() == ["matching-pending", "other-cancelled", "other-failed"]
    assert _event_task_ids() == ["matching-pending", "other-cancelled", "other-failed"]
    assert not matching_log.exists()
    assert active_log.exists()


def test_all_terminal_ignores_filters_and_preserves_active_tasks_and_events(cleanup_client):
    client, manager = cleanup_client
    for task_id, status in (
        ("done", "completed"),
        ("broken", "failed"),
        ("stopped", "cancelled"),
        ("queued", "pending"),
        ("working", "running"),
    ):
        _seed_task(
            task_id,
            status=status,
            user_id="user-a" if task_id != "stopped" else "user-b",
            queue_name="gpu",
            project_name=f"project-{task_id}",
            message=task_id,
            created_at="2026-07-12T10:00:00+08:00",
            event_count=1,
        )
        _write_task_log(manager, task_id)
    generated_media = _seed_business_records_for_task("done")

    response = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={
            "scope": "all_terminal",
            "dry_run": False,
            "status": "running",
            "user_id": "no-such-user",
            "q": "no-match",
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["matched_count"] == 2
    assert result["deleted_task_count"] == 2
    assert result["deleted_event_count"] == 2
    assert result["active_skipped_count"] == 2
    assert result["workflow_protected_count"] == 1
    assert result["log_files_deleted"] == 2
    assert _task_ids() == ["done", "queued", "working"]
    assert _event_task_ids() == ["done", "queued", "working"]
    assert manager._task_console_log_path("done").exists()  # noqa: SLF001
    assert manager._task_console_log_path("queued").exists()  # noqa: SLF001
    assert manager._task_console_log_path("working").exists()  # noqa: SLF001
    assert generated_media.read_bytes() == b"generated-media-must-survive"
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM projects WHERE id = 'project-record'").fetchone()[0] == 1
        item = conn.execute(
            "SELECT current_task_id FROM workflow_run_items WHERE item_id = 'item-record'"
        ).fetchone()
        assert item is not None
        assert item["current_task_id"] == "done"


def test_filtered_active_status_is_a_safe_noop_and_unknown_status_is_rejected(cleanup_client):
    client, _manager = cleanup_client
    _seed_task(
        "active-only",
        status="running",
        user_id="user-a",
        queue_name="io",
        project_name="active-project",
        message="working",
        created_at="2026-07-12T10:00:00+08:00",
    )
    _seed_task(
        "terminal-neighbor",
        status="completed",
        user_id="user-a",
        queue_name="io",
        project_name="active-project",
        message="done",
        created_at="2026-07-12T11:00:00+08:00",
    )

    safe_noop = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={
            "scope": "filtered_terminal",
            "status": "running",
            "queue_name": "io",
        },
    )
    assert safe_noop.status_code == 200
    assert safe_noop.json()["matched_count"] == 0
    assert safe_noop.json()["deleted_task_count"] == 0
    assert safe_noop.json()["active_skipped_count"] == 1
    assert _task_ids() == ["active-only", "terminal-neighbor"]

    missing_filter = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "filtered_terminal"},
    )
    assert missing_filter.status_code == 422
    assert _task_ids() == ["active-only", "terminal-neighbor"]

    terminal_only = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={
            "scope": "filtered_terminal",
            "dry_run": False,
            "status": "completed",
            "queue_name": "io",
        },
    )
    assert terminal_only.status_code == 200
    assert terminal_only.json()["deleted_task_count"] == 1
    assert terminal_only.json()["active_skipped_count"] == 0
    assert _task_ids() == ["active-only"]

    invalid = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "filtered_terminal", "status": "mystery"},
    )
    assert invalid.status_code == 422
    assert _task_ids() == ["active-only"]


def test_terminal_task_becomes_cleanable_after_workflow_item_is_finalized(cleanup_client):
    client, manager = cleanup_client
    _seed_task(
        "workflow-done",
        status="completed",
        user_id="user-a",
        queue_name="gpu",
        project_name="workflow-project",
        message="done",
        created_at="2026-07-12T10:00:00+08:00",
    )
    _seed_business_records_for_task("workflow-done")
    log_path = _write_task_log(manager, "workflow-done")

    protected = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "all_terminal", "dry_run": True},
    )
    assert protected.status_code == 200
    assert protected.json()["matched_count"] == 0
    assert protected.json()["workflow_protected_count"] == 1

    with get_connection() as conn:
        conn.execute(
            "UPDATE workflow_run_items SET status = 'completed' WHERE item_id = 'item-record'"
        )

    cleaned = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "all_terminal", "dry_run": False},
    )
    assert cleaned.status_code == 200
    assert cleaned.json()["deleted_task_count"] == 1
    assert cleaned.json()["workflow_protected_count"] == 0
    assert "workflow-done" not in _task_ids()
    assert not log_path.exists()


@pytest.mark.parametrize("first_lock_owner", ["cleanup", "event"])
def test_terminal_event_and_cleanup_lock_orders_cannot_resurrect_history(
    cleanup_client,
    monkeypatch,
    first_lock_owner: str,
):
    _client, manager = cleanup_client
    task_id = f"race-{first_lock_owner}-first"
    _seed_task(
        task_id,
        status="completed",
        user_id="user-a",
        queue_name="gpu",
        project_name="race-project",
        message="done",
        created_at="2026-07-12T10:00:00+08:00",
        event_count=0,
    )
    info = manager.get(task_id)
    assert info is not None
    task_log = _write_task_log(manager, task_id)

    real_get_connection = task_manager_module.get_connection
    first_has_lock = threading.Event()
    second_attempted_lock = threading.Event()
    allow_first_to_finish = threading.Event()
    failures: list[BaseException] = []

    class OrderedConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, statement, parameters=()):
            normalized = " ".join(str(statement or "").split()).upper()
            if normalized == "BEGIN IMMEDIATE":
                owner = threading.current_thread().name
                if owner == first_lock_owner:
                    cursor = self._connection.execute(statement, parameters)
                    first_has_lock.set()
                    if not allow_first_to_finish.wait(timeout=5):
                        raise TimeoutError("first transaction was not released")
                    return cursor
                second_attempted_lock.set()
            return self._connection.execute(statement, parameters)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    @contextmanager
    def ordered_get_connection():
        with real_get_connection() as connection:
            yield OrderedConnection(connection)

    monkeypatch.setattr(task_manager_module, "get_connection", ordered_get_connection)

    def publish_terminal_event() -> None:
        try:
            manager._record_task_event(  # noqa: SLF001
                info,
                "completed",
                "late terminal publication",
                stage="completed",
            )
        except BaseException as exc:  # pragma: no cover - surfaced below
            failures.append(exc)

    def cleanup_history() -> None:
        try:
            manager.cleanup_admin_task_history(scope="all_terminal", dry_run=False)
        except BaseException as exc:  # pragma: no cover - surfaced below
            failures.append(exc)

    operations = {
        "cleanup": cleanup_history,
        "event": publish_terminal_event,
    }
    second_lock_owner = "event" if first_lock_owner == "cleanup" else "cleanup"
    first_thread = threading.Thread(
        target=operations[first_lock_owner],
        name=first_lock_owner,
        daemon=True,
    )
    second_thread = threading.Thread(
        target=operations[second_lock_owner],
        name=second_lock_owner,
        daemon=True,
    )

    first_thread.start()
    assert first_has_lock.wait(timeout=5), f"{first_lock_owner} never acquired the write lock"
    second_thread.start()
    assert second_attempted_lock.wait(timeout=5), f"{second_lock_owner} never attempted the write lock"
    allow_first_to_finish.set()
    first_thread.join(timeout=10)
    second_thread.join(timeout=10)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert failures == []
    with real_get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(1) FROM async_task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0
    assert not task_log.exists()


def test_failure_diagnostics_after_cleanup_cannot_recreate_task_log(cleanup_client):
    _client, manager = cleanup_client
    task_id = "late-failure-diagnostics"
    _seed_task(
        task_id,
        status="failed",
        user_id="user-a",
        queue_name="gpu",
        project_name="diagnostics-project",
        message="failed",
        created_at="2026-07-12T10:00:00+08:00",
        event_count=1,
    )
    info = manager.get(task_id)
    assert info is not None
    task_log = _write_task_log(manager, task_id)

    result = manager.cleanup_admin_task_history(scope="all_terminal", dry_run=False)
    assert result["deleted_task_count"] == 1
    assert not task_log.exists()

    manager._append_failure_diagnostics(  # noqa: SLF001
        info,
        RuntimeError("late worker failure"),
        "late worker failure",
        "late_worker_failure",
        "traceback text",
    )

    assert not task_log.exists()
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0


def test_late_raw_stdout_after_cleanup_cannot_recreate_task_log(cleanup_client):
    _client, manager = cleanup_client
    task_id = "late-raw-stdout"
    _seed_task(
        task_id,
        status="failed",
        user_id="user-a",
        queue_name="gpu",
        project_name="stdout-project",
        message="failed",
        created_at="2026-07-12T10:00:00+08:00",
        event_count=1,
    )
    task_log = _write_task_log(manager, task_id)

    result = manager.cleanup_admin_task_history(scope="all_terminal", dry_run=False)
    assert result["deleted_task_count"] == 1
    assert not task_log.exists()

    manager._append_task_raw_console_text(  # noqa: SLF001
        task_id,
        "late worker stdout\n",
        user_id="user-a",
    )

    assert not task_log.exists()
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM async_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0


def test_cleanup_schema_rejects_dryrun_typo_and_defaults_to_preview(cleanup_client):
    client, _manager = cleanup_client
    task_id = "schema-preview-default"
    _seed_task(
        task_id,
        status="completed",
        user_id="user-a",
        queue_name="io",
        project_name="schema-project",
        message="done",
        created_at="2026-07-12T10:00:00+08:00",
        event_count=1,
    )

    typo = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "all_terminal", "dryrun": False},
    )
    assert typo.status_code == 422
    assert task_id in _task_ids()

    preview = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "all_terminal"},
    )
    assert preview.status_code == 200
    assert preview.json()["dry_run"] is True
    assert preview.json()["matched_count"] == 1
    assert preview.json()["deleted_task_count"] == 0
    assert task_id in _task_ids()
    assert task_id in _event_task_ids()


def test_admin_task_search_treats_percent_and_underscore_as_literal_text(cleanup_client):
    client, _manager = cleanup_client
    _seed_task(
        "literal-symbols",
        status="completed",
        user_id="user-a",
        queue_name="io",
        project_name="literal-project",
        message="progress 100%_done",
        created_at="2026-07-12T10:00:00+08:00",
    )
    _seed_task(
        "wildcard-neighbor",
        status="completed",
        user_id="user-a",
        queue_name="io",
        project_name="neighbor-project",
        message="progress 100XXdone",
        created_at="2026-07-12T11:00:00+08:00",
    )

    listed = client.get(
        "/api/admin/tasks",
        headers=_admin_headers(),
        params={"q": "%_"},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert [item["task_id"] for item in listed.json()["tasks"]] == ["literal-symbols"]

    preview = client.post(
        "/api/admin/tasks/cleanup",
        headers=_admin_headers(),
        json={"scope": "filtered_terminal", "dry_run": True, "q": "%_"},
    )
    assert preview.status_code == 200
    assert preview.json()["matched_count"] == 1
