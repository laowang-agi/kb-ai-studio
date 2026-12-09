import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app.services.project_service import ProjectDeleteBlockedError, ProjectService


def _configure_storage(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    return data_dir, db_path


def _insert_task(
    db_path: Path,
    task_id: str,
    project_name: str,
    status: str,
    user_id: str = "default_user",
) -> None:
    now = datetime.now().isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type, queue_name,
                handler_name, payload_json, priority, worker_id, lease_expires_at,
                started_at, finished_at, attempts, max_attempts, status, message,
                progress, context_json, result_json, error, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                user_id,
                project_name,
                "step3_metahuman",
                "test_task",
                "gpu",
                "",
                "{}",
                0,
                "worker-1",
                "",
                now if status == "running" else "",
                now if status in {"completed", "failed", "cancelled"} else "",
                0,
                1,
                status,
                "message",
                0.5,
                "{}",
                "null",
                "",
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO async_task_events (
                task_id, user_id, project_name, step_key, task_type, queue_name,
                worker_id, event, message, detail, level, stage, fields_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                user_id,
                project_name,
                "step3_metahuman",
                "test_task",
                "gpu",
                "worker-1",
                "开始",
                "message",
                "",
                "user",
                "",
                "{}",
                now,
            ),
        )
        conn.commit()


def _write_task_log(data_dir: Path, task_id: str) -> Path:
    path = data_dir / "logs" / "task_events" / "tasks" / f"{task_id}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"log for {task_id}", encoding="utf-8")
    return path


def test_delete_project_cleans_terminal_pending_tasks_events_and_logs(monkeypatch, tmp_path: Path):
    data_dir, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("project-a")
    project_service.create_project("project-b")

    task_ids = ["task-pending", "task-completed", "task-failed", "task-cancelled"]
    for task_id, status in zip(task_ids, ["pending", "completed", "failed", "cancelled"]):
        _insert_task(db_path, task_id, "project-a", status)
        _write_task_log(data_dir, task_id)
    _insert_task(db_path, "task-other", "project-b", "completed")
    other_log = _write_task_log(data_dir, "task-other")

    assert project_service.delete_project("project-a") is True

    with sqlite3.connect(db_path) as conn:
        remaining_tasks = {
            row[0]
            for row in conn.execute(
                "SELECT task_id FROM async_tasks ORDER BY task_id",
            ).fetchall()
        }
        remaining_events = {
            row[0]
            for row in conn.execute(
                "SELECT task_id FROM async_task_events ORDER BY task_id",
            ).fetchall()
        }
        project_count = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE name = ?",
            ("project-a",),
        ).fetchone()[0]

    assert remaining_tasks == {"task-other"}
    assert remaining_events == {"task-other"}
    assert project_count == 0
    for task_id in task_ids:
        assert not (data_dir / "logs" / "task_events" / "tasks" / f"{task_id}.log").exists()
    assert other_log.exists()


def test_delete_project_blocks_running_tasks_without_mutating_project(monkeypatch, tmp_path: Path):
    data_dir, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("busy-project")
    pending_log = _write_task_log(data_dir, "task-pending")
    _insert_task(db_path, "task-running", "busy-project", "running")
    _insert_task(db_path, "task-pending", "busy-project", "pending")

    with pytest.raises(ProjectDeleteBlockedError):
        project_service.delete_project("busy-project")

    with sqlite3.connect(db_path) as conn:
        project_count = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE name = ?",
            ("busy-project",),
        ).fetchone()[0]
        statuses = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT task_id, status FROM async_tasks ORDER BY task_id",
            ).fetchall()
        }

    assert project_count == 1
    assert statuses == {"task-pending": "pending", "task-running": "running"}
    assert pending_log.exists()


def test_delete_project_cleans_display_and_storage_named_tasks_for_user(monkeypatch, tmp_path: Path):
    data_dir, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    user_id = "user_cloud_001"
    project_name = "display-project"
    storage_name = project_service._storage_project_name(project_name, user_id)
    project_service.create_project(project_name, user_id)

    task_ids = ["task-display-pending", "task-display-completed", "task-storage-failed"]
    _insert_task(db_path, task_ids[0], project_name, "pending", user_id)
    _insert_task(db_path, task_ids[1], project_name, "completed", user_id)
    _insert_task(db_path, task_ids[2], storage_name, "failed", user_id)
    for task_id in task_ids:
        _write_task_log(data_dir, task_id)

    assert project_service.delete_project(project_name, user_id) is True

    with sqlite3.connect(db_path) as conn:
        remaining_tasks = conn.execute("SELECT COUNT(*) FROM async_tasks").fetchone()[0]
        remaining_events = conn.execute("SELECT COUNT(*) FROM async_task_events").fetchone()[0]
        project_count = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE user_id = ? AND name = ?",
            (user_id, storage_name),
        ).fetchone()[0]

    assert remaining_tasks == 0
    assert remaining_events == 0
    assert project_count == 0
    for task_id in task_ids:
        assert not (data_dir / "logs" / "task_events" / "tasks" / f"{task_id}.log").exists()


def test_delete_project_blocks_display_named_running_task_for_user(monkeypatch, tmp_path: Path):
    data_dir, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    user_id = "user_cloud_002"
    project_name = "display-busy-project"
    storage_name = project_service._storage_project_name(project_name, user_id)
    project_service.create_project(project_name, user_id)
    _insert_task(db_path, "task-running-display", project_name, "running", user_id)
    _insert_task(db_path, "task-pending-storage", storage_name, "pending", user_id)
    pending_log = _write_task_log(data_dir, "task-pending-storage")

    with pytest.raises(ProjectDeleteBlockedError):
        project_service.delete_project(project_name, user_id)

    with sqlite3.connect(db_path) as conn:
        project_count = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE user_id = ? AND name = ?",
            (user_id, storage_name),
        ).fetchone()[0]
        statuses = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT task_id, status FROM async_tasks ORDER BY task_id",
            ).fetchall()
        }

    assert project_count == 1
    assert statuses == {"task-pending-storage": "pending", "task-running-display": "running"}
    assert pending_log.exists()
