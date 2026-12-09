from pathlib import Path

from app.services.project_service import ProjectService


def test_compare_and_update_step_rejects_missing_reconcile_task(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    service = ProjectService(projects_dir=tmp_path / "projects")
    service.create_project("missing-task-project", "user-1")
    service.update_step(
        "missing-task-project",
        "step2_tts",
        {
            "completed": False,
            "status": "processing",
            "task_id": "missingtask1",
            "source_text": "当前文案",
        },
        "user-1",
    )

    updated, project = service.compare_and_update_step(
        "missing-task-project",
        "step2_tts",
        expected_fields={"task_id": "missingtask1"},
        updates={
            "completed": False,
            "status": "error",
            "error_message": "不应写入",
        },
        user_id="user-1",
        reconcile_task_id="missingtask1",
        allowed_existing_task_statuses=("running", "failed"),
    )

    assert updated is False
    step = project["steps"]["step2_tts"]
    assert step["task_id"] == "missingtask1"
    assert step["status"] == "processing"
    assert step["source_text"] == "当前文案"
    assert "error_message" not in step
