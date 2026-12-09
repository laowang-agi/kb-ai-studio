from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.core.local_db as local_db
from app.api.routers import project as project_router
from app.services.project_service import (
    MetahumanGenerationConflictError,
    MetahumanTaskActiveError,
    ProjectService,
)


@pytest.fixture()
def project_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    service = ProjectService(tmp_path / "projects")
    yield service
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _publish_active_step3_task(
    service: ProjectService,
    *,
    project_name: str,
    user_id: str,
    task_id: str,
) -> None:
    now = "2026-08-12T12:00:00+00:00"
    with local_db.get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                queue_name, handler_name, status, created_at, updated_at
            ) VALUES (?, ?, ?, 'step3_metahuman', 'metahuman_generate',
                      'gpu', 'metahuman_generate', 'pending', ?, ?)
            """,
            (task_id, user_id, project_name, now, now),
        )
        service.update_existing_step_in_transaction(
            conn,
            project_name,
            "step3_metahuman",
            {
                "completed": False,
                "status": "processing",
                "task_id": task_id,
                "digital_human_id": "server-selected-avatar",
                "generated_video_url": "",
            },
            user_id,
        )


def test_ordinary_step3_write_after_atomic_task_publish_is_rejected_wholly(
    project_service: ProjectService,
) -> None:
    project_name = "step3-write-order"
    user_id = "user-a"
    task_id = "metaguard001"
    project_service.create_project(project_name, user_id)

    # An older HTTP save is allowed when it reaches SQLite before task publish.
    project_service.update_step(
        project_name,
        "step3_metahuman",
        {"status": "draft", "digital_human_id": "old-avatar", "old_only": True},
        user_id,
    )
    _publish_active_step3_task(
        project_service,
        project_name=project_name,
        user_id=user_id,
        task_id=task_id,
    )

    # The same stale save reaching SQLite after the atomic processing write is
    # fenced. No individual field from it may be merged into the worker state.
    with pytest.raises(MetahumanTaskActiveError) as raised:
        project_service.update_step(
            project_name,
            "step3_metahuman",
            {
                "status": "draft",
                "task_id": "",
                "digital_human_id": "stale-browser-avatar",
                "stale_partial_field": "must-not-land",
            },
            user_id,
        )

    assert raised.value.task_id == task_id
    step = project_service.get_project(project_name, user_id)["steps"][
        "step3_metahuman"
    ]
    assert step["status"] == "processing"
    assert step["task_id"] == task_id
    assert step["digital_human_id"] == "server-selected-avatar"
    assert "stale_partial_field" not in step

    # Task-owned transactional writes remain available and bypass the ordinary
    # HTTP guard by construction.
    with local_db.get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project_service.update_existing_step_in_transaction(
            conn,
            project_name,
            "step3_metahuman",
            {"worker_progress_marker": "still-owned"},
            user_id,
        )
    step = project_service.get_project(project_name, user_id)["steps"][
        "step3_metahuman"
    ]
    assert step["worker_progress_marker"] == "still-owned"

    compared, project = project_service.compare_and_update_step(
        project_name,
        "step3_metahuman",
        expected_fields={"task_id": task_id},
        updates={"compare_worker_marker": "claim-fenced"},
        user_id=user_id,
        reconcile_task_id=task_id,
        allowed_existing_task_statuses=("pending",),
    )
    assert compared is True
    assert project["steps"]["step3_metahuman"]["compare_worker_marker"] == "claim-fenced"


def test_project_route_returns_structured_409_without_overwriting_task_state(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_name = "step3-route-order"
    user_id = "user-a"
    task_id = "metaguard002"
    project_service.create_project(project_name, user_id)
    _publish_active_step3_task(
        project_service,
        project_name=project_name,
        user_id=user_id,
        task_id=task_id,
    )

    monkeypatch.setattr(project_router, "get_project_service", lambda: project_service)
    monkeypatch.setattr(project_router, "get_current_user_id", lambda _request: user_id)
    monkeypatch.setattr(project_router, "require_project_mutable", lambda *_args: None)
    app = FastAPI()
    app.include_router(project_router.router)

    with TestClient(app) as client:
        response = client.put(
            f"/project/{project_name}/step",
            json={
                "step_key": "step3_metahuman",
                "updates": {
                    "status": "draft",
                    "task_id": "",
                    "stale_partial_field": "must-not-land",
                },
            },
        )

    assert response.status_code == 409
    assert response.json() == {
        "detail": {
            "code": "metahuman_task_active",
            "message": "口播视频正在生成，当前设置未覆盖生成任务。",
            "project_name": project_name,
            "task_id": task_id,
        }
    }
    step = project_service.get_project(project_name, user_id)["steps"][
        "step3_metahuman"
    ]
    assert step["status"] == "processing"
    assert step["task_id"] == task_id
    assert "stale_partial_field" not in step


def test_completed_generation_rejects_stale_tab_but_accepts_exact_token(
    project_service: ProjectService,
) -> None:
    project_name = "step3-terminal-generation"
    user_id = "user-a"
    task_id = "metaguard003"
    project_service.create_project(project_name, user_id)
    _publish_active_step3_task(
        project_service,
        project_name=project_name,
        user_id=user_id,
        task_id=task_id,
    )
    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'completed' WHERE task_id = ?",
            (task_id,),
        )
        project_service.update_existing_step_in_transaction(
            conn,
            project_name,
            "step3_metahuman",
            {
                "completed": True,
                "status": "completed",
                "task_id": task_id,
                "generated_video_url": "/generated/new.mp4",
                "project_video_path": "/data/new.mp4",
            },
            user_id,
        )

    stale_updates = {
        "completed": False,
        "status": "draft",
        "task_id": "",
        "generated_video_url": "",
        "project_video_path": "",
    }
    with pytest.raises(MetahumanGenerationConflictError):
        project_service.update_step(
            project_name,
            "step3_metahuman",
            stale_updates,
            user_id,
        )
    unchanged = project_service.get_project(project_name, user_id)["steps"][
        "step3_metahuman"
    ]
    assert unchanged["completed"] is True
    assert unchanged["task_id"] == task_id
    assert unchanged["generated_video_url"] == "/generated/new.mp4"

    updated = project_service.update_step(
        project_name,
        "step3_metahuman",
        {**stale_updates, "expected_task_id": task_id},
        user_id,
    )["steps"]["step3_metahuman"]
    assert updated["status"] == "draft"
    assert updated["task_id"] == task_id
    assert "expected_task_id" not in updated

    with pytest.raises(MetahumanGenerationConflictError):
        project_service.update_step(
            project_name,
            "step3_metahuman",
            {**stale_updates, "stale_second_write": True},
            user_id,
        )
    final = project_service.get_project(project_name, user_id)["steps"][
        "step3_metahuman"
    ]
    assert final["task_id"] == task_id
    assert "stale_second_write" not in final
