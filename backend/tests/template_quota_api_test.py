from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routers import cover_templates, subtitle_templates
from app.core import local_db
from app.core.local_db import get_connection
from app.services.cover_template_service import CoverTemplateService
from app.services.subtitle_template_service import SubtitleTemplateService


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    app = FastAPI()
    app.include_router(subtitle_templates.router)
    app.include_router(cover_templates.router)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


def _fill_subtitle_limit(user_id: str = "default_user") -> None:
    service = SubtitleTemplateService()
    now = service._now()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO subtitle_templates (
                id, user_id, name, description, style_json,
                preview_mode, preview_video_path, preview_cover_path,
                preview_srt_path, preview_title_text, preview_duration_sec,
                is_default, is_system, created_at, updated_at
            ) VALUES (?, ?, ?, '', '{}', 'standard', '', '', '', '', 0, 0, 0, ?, ?)
            """,
            [
                (f"api-subtitle-{index}", user_id, f"API 字幕 {index}", now, now)
                for index in range(40)
            ],
        )


def _fill_cover_limit(user_id: str = "default_user") -> None:
    service = CoverTemplateService()
    service.list_templates(user_id)
    now = service._now()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO cover_templates (
                id, user_id, name, description, style_json,
                layout_version, text_layout_json, source_mode,
                custom_cover_mode, cover_image_path, preview_title_text,
                preview_class_name, composition_template, is_default,
                is_system, created_at, updated_at
            ) VALUES (?, ?, ?, '', '{}', 1, '{}', 'clean_first_frame', 'overlay_text', '', '', '', 'classic-title', 0, 0, ?, ?)
            """,
            [
                (f"api-cover-{index}", user_id, f"API 封面 {index}", now, now)
                for index in range(40)
            ],
        )


def _subtitle_request(template_id: str) -> dict:
    return {
        "template": {
            "id": template_id,
            "name": template_id,
            "style": {},
            "isSystem": True,
        }
    }


def _cover_request(template_id: str) -> dict:
    return {
        "template": {
            "id": template_id,
            "name": template_id,
            "style": {},
            "sourceMode": "clean_first_frame",
            "customCoverMode": "overlay_text",
            "isSystem": True,
        }
    }


def test_list_endpoints_return_camel_case_quota_metadata(client: TestClient) -> None:
    subtitle_response = client.get("/api/subtitle-templates")
    cover_response = client.get("/api/cover-templates")

    assert subtitle_response.status_code == 200
    assert subtitle_response.json() == {
        "templates": [],
        "customCount": 0,
        "customLimit": 40,
        "remaining": 40,
    }
    assert cover_response.status_code == 200
    cover_data = cover_response.json()
    assert cover_data["customCount"] == 0
    assert cover_data["customLimit"] == 40
    assert cover_data["remaining"] == 40
    assert cover_data["templates"]
    assert all(template["isSystem"] for template in cover_data["templates"])


@pytest.mark.parametrize(
    "resource,path,payload_factory,fill_limit",
    [
        (
            "subtitle_template",
            "/api/subtitle-templates",
            _subtitle_request,
            _fill_subtitle_limit,
        ),
        (
            "cover_template",
            "/api/cover-templates",
            _cover_request,
            _fill_cover_limit,
        ),
    ],
)
def test_create_returns_structured_409_at_limit(
    client: TestClient,
    resource: str,
    path: str,
    payload_factory,
    fill_limit,
) -> None:
    fill_limit()

    response = client.post(path, json=payload_factory("api-over-limit"))

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail == {
        "code": "template_quota_exceeded",
        "message": detail["message"],
        "resource": resource,
        "customCount": 40,
        "customLimit": 40,
        "remaining": 0,
        "requested": 1,
    }
    assert "系统模板不计入上限" in detail["message"]


def test_workflow_entrypoints_fail_fast_with_409_at_limit(client: TestClient) -> None:
    _fill_subtitle_limit()
    _fill_cover_limit()

    subtitle_response = client.post(
        "/api/subtitle-templates/save-from-workflow-task",
        json={
            "project_name": "quota-project",
            "template_name": "已满字幕",
            "style": {},
            "source_video_path": "missing.mp4",
            "source_srt_path": "missing.srt",
        },
    )
    cover_response = client.post(
        "/api/cover-templates/from-workflow",
        json={
            "template_id": "workflow-cover-over",
            "project_name": "quota-project",
            "template_name": "已满封面",
            "style": {},
        },
    )

    assert subtitle_response.status_code == 409
    assert subtitle_response.json()["detail"]["resource"] == "subtitle_template"
    assert cover_response.status_code == 409
    assert cover_response.json()["detail"]["resource"] == "cover_template"


def test_system_cover_templates_are_read_only_but_can_be_default(client: TestClient) -> None:
    templates = client.get("/api/cover-templates").json()["templates"]
    system = next(item for item in templates if item["isSystem"])

    update_response = client.put(
        f"/api/cover-templates/{system['id']}",
        json={"template": system},
    )
    delete_response = client.delete(f"/api/cover-templates/{system['id']}")
    default_response = client.post(
        f"/api/cover-templates/{system['id']}/set-default"
    )

    assert update_response.status_code == 403
    assert delete_response.status_code == 403
    assert default_response.status_code == 200
