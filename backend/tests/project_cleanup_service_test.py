import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from app.services.project_cleanup_service import ProjectCleanupService
from app.services.project_service import ProjectService


def _configure_storage(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    return data_dir, db_path


def _mark_project_old(db_path: Path, project_name: str, days: int = 8) -> None:
    old = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE projects SET updated_at = ?, last_opened_at = ? WHERE name = ?",
            (old, old, project_name),
        )
        conn.commit()


def _replace_with_valid_test_video(path: Path) -> None:
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        5.0,
        (32, 32),
    )
    assert writer.isOpened()
    rng = np.random.default_rng(11)
    for _ in range(10):
        writer.write(rng.integers(0, 255, (32, 32, 3), dtype=np.uint8))
    writer.release()


def test_project_cleanup_compact_dry_run_then_apply(monkeypatch, tmp_path: Path):
    _, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("old-project")

    intermediate = project_service.get_output_dir("old-project", 2) / "metahuman_video.mp4"
    intermediate.write_bytes(b"intermediate video")
    final_video = project_service.get_output_dir("old-project", 6) / "cover_video.mp4"
    final_video.write_bytes(b"final video")

    project_service.update_step(
        "old-project",
        "step7_cover",
        {
            "completed": True,
            "status": "completed",
            "project_video_path": str(final_video),
        },
    )
    project_service.upsert_project_file(
        "old-project",
        "step3_metahuman",
        "metahuman_video",
        str(intermediate),
        mime_type="video/mp4",
        size_bytes=intermediate.stat().st_size,
    )
    _mark_project_old(db_path, "old-project")

    cleanup = ProjectCleanupService(project_service)
    dry_run = cleanup.run(dry_run=True, force=True, retention_days=7, mode="compact")

    assert dry_run["status"] == "ok"
    assert dry_run["projects_processed"] == 1
    assert dry_run["files_matched"] == 1
    assert dry_run["bytes_deleted"] == 0
    assert intermediate.exists()
    assert final_video.exists()

    applied = cleanup.run(dry_run=False, force=True, retention_days=7, mode="compact")

    assert applied["files_deleted"] == 1
    assert not intermediate.exists()
    assert final_video.exists()
    assert project_service.get_project("old-project")["project_name"] == "old-project"
    with sqlite3.connect(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM project_files WHERE file_path = ?",
            (str(intermediate),),
        ).fetchone()[0]
        assert count == 0


def test_project_summary_does_not_expose_in_progress_video_as_final(monkeypatch, tmp_path: Path):
    _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("rendering-project")

    partial_video = (
        project_service.get_output_dir("rendering-project", 2)
        / "metahuman_video.mp4"
    )
    partial_video.write_bytes(b"partial mp4 still being written")
    project_service.update_step(
        "rendering-project",
        "step3_metahuman",
        {
            "completed": False,
            "status": "processing",
            "project_video_path": str(partial_video),
            "task_id": "task-rendering",
        },
    )

    summary = project_service.get_project_summary("rendering-project")
    assert summary is not None
    assert summary["has_final_video"] is False
    assert project_service.resolve_final_video_path("rendering-project") == ""
    assert project_service.resolve_metahuman_video_path("rendering-project") == ""

    _replace_with_valid_test_video(partial_video)
    project_service.update_step(
        "rendering-project",
        "step3_metahuman",
        {
            "completed": True,
            "status": "completed",
                "project_video_path": str(partial_video),
                "task_id": "",
                "expected_task_id": "task-rendering",
        },
    )
    completed_summary = project_service.get_project_summary("rendering-project")
    assert completed_summary is not None
    assert completed_summary["has_final_video"] is True
    assert project_service.resolve_final_video_path("rendering-project") == str(partial_video)
    assert project_service.resolve_metahuman_video_path("rendering-project") == str(partial_video)


def test_step3_resolver_never_substitutes_old_video_for_active_or_failed_task(
    monkeypatch,
    tmp_path: Path,
):
    _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("stale-step3-project")
    output_dir = project_service.get_output_dir("stale-step3-project", 2)
    old_task_video = output_dir / "metahuman_video.oldtask.mp4"
    old_legacy_video = output_dir / "metahuman_video.mp4"
    _replace_with_valid_test_video(old_task_video)
    _replace_with_valid_test_video(old_legacy_video)

    for status in ("processing", "error"):
        project_service.update_step(
            "stale-step3-project",
            "step3_metahuman",
            {
                "completed": False,
                "status": status,
                "task_id": "current-task",
                "project_video_path": "",
                "expected_task_id": "current-task" if status == "error" else "",
            },
        )
        assert project_service.resolve_metahuman_video_path("stale-step3-project") == ""

    # An explicit completed path is authoritative. If it becomes invalid, an
    # older canonical output must not silently replace it downstream.
    invalid_current = output_dir / "metahuman_video.current.mp4"
    invalid_current.write_bytes(b"broken")
    project_service.update_step(
        "stale-step3-project",
        "step3_metahuman",
        {
            "completed": True,
            "status": "completed",
                "task_id": "current-task",
                "project_video_path": str(invalid_current),
                "expected_task_id": "current-task",
            },
    )
    assert project_service.resolve_metahuman_video_path("stale-step3-project") == ""


def test_project_cleanup_skips_active_project_tasks(monkeypatch, tmp_path: Path):
    _, db_path = _configure_storage(monkeypatch, tmp_path)
    project_service = ProjectService()
    project_service.create_project("busy-project")
    intermediate = project_service.get_output_dir("busy-project", 2) / "metahuman_video.mp4"
    intermediate.write_bytes(b"intermediate video")
    _mark_project_old(db_path, "busy-project")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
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
                "task-running",
                "default_user",
                "busy-project",
                "step3_metahuman",
                "test",
                "gpu",
                "",
                "{}",
                0,
                "",
                "",
                now,
                "",
                0,
                1,
                "running",
                "",
                0,
                "{}",
                "null",
                "",
                now,
                now,
            ),
        )
        conn.commit()

    result = ProjectCleanupService(project_service).run(dry_run=False, force=True, retention_days=7, mode="compact")

    assert result["projects_skipped"] == 1
    assert result["skipped"][0]["reason"] == "active_tasks"
    assert intermediate.exists()
