from pathlib import Path

import pytest

from app.services.subtitle_template_service import SubtitleTemplateService


@pytest.fixture()
def isolated_storage(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    return data_dir, db_path


def _sample_template(template_id: str = "custom-template-1", *, is_default: bool = False):
    return {
        "id": template_id,
        "name": "自定义模板",
        "description": "测试模板",
        "isDefault": is_default,
        "style": {
            "font_name": "Microsoft YaHei",
            "font_size": 60,
            "margin_bottom": 180,
            "margin_lr": 60,
            "font_color": "#FFFFFF",
            "stroke_color": "#000000",
            "stroke_width": 4,
            "italic": False,
            "bold": True,
            "keyword_enable": False,
            "keywords": [],
            "keyword_font_name": "Microsoft YaHei",
            "keyword_font_size": 72,
            "keyword_font_color": "#FFD400",
            "keyword_stroke_color": "#000000",
            "keyword_stroke_width": 4,
            "keyword_italic": False,
            "keyword_bold": True,
        },
    }


def test_list_templates_seeds_defaults(isolated_storage):
    service = SubtitleTemplateService()

    templates = service.list_templates("tester")

    assert len(templates) >= 4
    assert any(item["isDefault"] for item in templates)


def test_create_and_set_default_template(isolated_storage):
    service = SubtitleTemplateService()

    success, message, template = service.create_template(_sample_template(is_default=True), "tester")

    assert success is True
    assert message == "字幕模板创建成功"
    assert template is not None
    assert template["isDefault"] is True

    templates = service.list_templates("tester")
    defaults = [item for item in templates if item["isDefault"]]
    assert len(defaults) == 1
    assert defaults[0]["id"] == "custom-template-1"


def test_create_template_preserves_preview_keywords(isolated_storage):
    service = SubtitleTemplateService()
    payload = _sample_template("custom-template-keywords")
    payload["style"]["keyword_enable"] = True
    payload["style"]["keywords"] = ["alpha", "beta"]

    success, _, template = service.create_template(payload, "tester")

    assert success is True
    assert template is not None
    assert template["style"]["keywords"] == ["alpha", "beta"]


def test_delete_default_promotes_latest_template(isolated_storage):
    service = SubtitleTemplateService()
    success, _, created = service.create_template(_sample_template("custom-template-2", is_default=True), "tester")
    assert success is True
    assert created is not None

    deleted, message = service.delete_template("custom-template-2", "tester")

    assert deleted is True
    assert message == "字幕模板删除成功"
    templates = service.list_templates("tester")
    assert any(item["isDefault"] for item in templates)
    assert all(item["id"] != "custom-template-2" for item in templates)
