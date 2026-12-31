from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routers import subtitle_templates


@pytest.fixture()
def client(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    app = FastAPI()
    app.include_router(subtitle_templates.router)
    with TestClient(app) as test_client:
        yield test_client


def _payload(template_id: str = "subtitle-template-api-1", *, name: str = "API 模板", is_default: bool = False):
    return {
        "template": {
            "id": template_id,
            "name": name,
            "description": "接口测试模板",
            "isDefault": is_default,
            "updatedAt": "",
            "style": {
                "font_name": "Microsoft YaHei",
                "font_size": 58,
                "margin_bottom": 200,
                "margin_lr": 60,
                "font_color": "#FFFFFF",
                "stroke_color": "#000000",
                "stroke_width": 4,
                "italic": False,
                "bold": True,
                "keyword_enable": True,
                "keywords": ["关键", "方法"],
                "keyword_font_name": "Microsoft YaHei",
                "keyword_font_size": 66,
                "keyword_font_color": "#FFD400",
                "keyword_stroke_color": "#000000",
                "keyword_stroke_width": 4,
                "keyword_italic": False,
                "keyword_bold": True,
            },
        }
    }


def test_list_subtitle_templates(client: TestClient):
    response = client.get("/api/subtitle-templates")

    assert response.status_code == 200
    data = response.json()
    assert "templates" in data
    assert len(data["templates"]) >= 4


def test_create_and_set_default_subtitle_template(client: TestClient):
    create_response = client.post("/api/subtitle-templates", json=_payload(is_default=False))
    assert create_response.status_code == 200

    set_default_response = client.post("/api/subtitle-templates/subtitle-template-api-1/set-default")
    assert set_default_response.status_code == 200

    list_response = client.get("/api/subtitle-templates")
    templates = list_response.json()["templates"]
    selected = next(item for item in templates if item["id"] == "subtitle-template-api-1")
    defaults = [item for item in templates if item["isDefault"]]

    assert selected["isDefault"] is True
    assert len(defaults) == 1


def test_delete_subtitle_template(client: TestClient):
    create_response = client.post("/api/subtitle-templates", json=_payload("subtitle-template-api-2", name="待删除模板"))
    assert create_response.status_code == 200

    delete_response = client.delete("/api/subtitle-templates/subtitle-template-api-2")
    assert delete_response.status_code == 200

    list_response = client.get("/api/subtitle-templates")
    ids = [item["id"] for item in list_response.json()["templates"]]
    assert "subtitle-template-api-2" not in ids


def test_export_and_import_subtitle_template_package(client: TestClient):
    create_response = client.post("/api/subtitle-templates", json=_payload("subtitle-template-pack-1", name="包导出模板"))
    assert create_response.status_code == 200

    export_response = client.get("/api/subtitle-templates/package/export")
    assert export_response.status_code == 200
    assert export_response.headers["content-type"].startswith("application/zip")

    clear_response = client.delete("/api/subtitle-templates/clear")
    assert clear_response.status_code == 200

    import_response = client.post(
        "/api/subtitle-templates/package/import",
        files={"file": ("subtitle-templates.zip", export_response.content, "application/zip")},
    )
    assert import_response.status_code == 200
    assert import_response.json()["imported"] >= 1

    list_response = client.get("/api/subtitle-templates")
    names = [item["name"] for item in list_response.json()["templates"]]
    assert "包导出模板" in names
