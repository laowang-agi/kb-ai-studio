from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from app.api.schemas.cover_templates import CoverTemplate
from app.core import local_db
from app.services.cover_template_service import CoverTemplateService
from app.services.cover_text_layout import (
    COVER_TEXT_LAYOUT_VERSION,
    derive_legacy_cover_title,
    normalize_cover_style,
    resolve_cover_text_layers,
)


@pytest.fixture()
def cover_template_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    service = CoverTemplateService()
    try:
        yield service, tmp_path / "app.db"
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


def _layout(*, free_layers: int = 1) -> dict:
    primary_style = normalize_cover_style({"font_size": 66, "font_color": "#123456"})
    primary_style.pop("image_blur_strength", None)
    free_style = normalize_cover_style({"font_size": 38, "font_color": "#abcdef"})
    free_style.pop("image_blur_strength", None)
    layers = [
        {
            "id": "main-title",
            "name": "主标题",
            "role": "primary",
            "visible": True,
            "locked": False,
            "content": {"type": "binding", "key": "generated_title"},
            "style": primary_style,
        }
    ]
    for index in range(free_layers):
        layers.append(
            {
                "id": f"free-{index}",
                "name": f"自由文字 {index}",
                "role": "free",
                "visible": index % 2 == 0,
                "locked": index % 2 == 1,
                "content": {"type": "literal", "text": f"固定内容 {index}"},
                "style": {**free_style, "font_size": 38 + index},
            }
        )
    return {
        "schema_version": 2,
        "canvas": {"image_blur_strength": 7},
        "layers": layers,
    }


def _template(template_id: str, name: str, *, layout: dict | None = None) -> dict:
    return {
        "id": template_id,
        "name": name,
        "description": "",
        "style": {"font_size": 14, "image_blur_strength": 0},
        "layoutVersion": 2 if layout is not None else 1,
        "textLayout": layout,
        "sourceMode": "clean_first_frame",
        "customCoverMode": "overlay_text",
        "coverImagePath": "",
        "previewTitleText": "模板预览标题",
        "previewClassName": "test-preview",
        "compositionTemplate": "classic-title",
        "isDefault": False,
        "updatedAt": "",
    }


def test_template_image_paths_are_server_owned_and_metadata_updates_preserve_them(
    cover_template_service,
    tmp_path: Path,
) -> None:
    service, _db_path = cover_template_service
    user_id = "asset-owner"
    service.clear_all_templates(user_id)
    outside_image = tmp_path / "outside-secret.png"
    outside_image.write_bytes(b"not-owned")
    payload = _template("owned-template", "安全模板")
    payload["sourceMode"] = "custom_image"
    payload["coverImagePath"] = str(outside_image)

    created, _message, template = service.create_template(payload, user_id)

    assert created is True
    assert template is not None
    assert template["coverImagePath"] == ""
    assert template["sourceMode"] == "clean_first_frame"

    stored_path = service.save_uploaded_cover_image(
        template_id="owned-template",
        user_id=user_id,
        filename="cover.png",
        content=b"owned-image",
    )
    payload["name"] = "更新后的安全模板"
    payload["coverImagePath"] = str(outside_image)
    updated, _message, saved = service.update_template(
        "owned-template",
        payload,
        user_id,
    )

    assert updated is True
    assert saved is not None
    assert saved["coverImagePath"] == stored_path
    assert saved["sourceMode"] == "custom_image"
    assert service.resolve_template_cover_image_path(
        "owned-template",
        user_id,
    ).read_bytes() == b"owned-image"


def test_explicit_clean_first_frame_update_clears_owned_template_image(
    cover_template_service,
) -> None:
    service, _db_path = cover_template_service
    user_id = "clear-image-owner"
    service.clear_all_templates(user_id)
    payload = _template("clear-image-template", "可清除图片模板")
    created, _message, _saved = service.create_template(payload, user_id)
    assert created is True
    service.save_uploaded_cover_image(
        template_id="clear-image-template",
        user_id=user_id,
        filename="cover.png",
        content=b"owned-image",
    )
    asset_dir = service._template_asset_dir(user_id, "clear-image-template")
    assert asset_dir.is_dir()

    clear_payload = {
        **payload,
        "sourceMode": "clean_first_frame",
        "coverImagePath": "",
    }
    updated, _message, saved = service.update_template(
        "clear-image-template",
        clear_payload,
        user_id,
    )

    assert updated is True
    assert saved is not None
    assert saved["sourceMode"] == "clean_first_frame"
    assert saved["coverImagePath"] == ""
    assert not asset_dir.exists()
    with pytest.raises(FileNotFoundError, match="Cover template image not found"):
        service.resolve_template_cover_image_path(
            "clear-image-template",
            user_id,
        )


def test_upload_requires_existing_template_and_deleted_records_cannot_read_residual_assets(
    cover_template_service,
) -> None:
    service, _db_path = cover_template_service
    user_id = "lifecycle-owner"
    service.clear_all_templates(user_id)

    with pytest.raises(FileNotFoundError, match="Cover template not found"):
        service.save_uploaded_cover_image(
            template_id="missing-template",
            user_id=user_id,
            filename="cover.png",
            content=b"orphan",
        )
    assert not service._template_asset_dir(user_id, "missing-template").exists()

    created, _message, _template_result = service.create_template(
        _template("delete-me", "待删除模板"),
        user_id,
    )
    assert created is True
    service.save_uploaded_cover_image(
        template_id="delete-me",
        user_id=user_id,
        filename="cover.png",
        content=b"owned",
    )
    asset_dir = service._template_asset_dir(user_id, "delete-me")
    assert asset_dir.is_dir()

    deleted, _message = service.delete_template("delete-me", user_id)

    assert deleted is True
    assert not asset_dir.exists()
    asset_dir.mkdir(parents=True)
    (asset_dir / "cover.png").write_bytes(b"residual")
    with pytest.raises(FileNotFoundError, match="Cover template not found"):
        service.resolve_template_cover_image_path("delete-me", user_id)


def test_clear_all_templates_removes_only_the_current_users_asset_tree(
    cover_template_service,
) -> None:
    service, _db_path = cover_template_service
    owner_a = "clear-owner-a"
    owner_b = "clear-owner-b"
    for owner in (owner_a, owner_b):
        service.clear_all_templates(owner)
        created, _message, _saved = service.create_template(
            _template(f"template-{owner[-1]}", f"模板 {owner[-1]}"),
            owner,
        )
        assert created is True
        service.save_uploaded_cover_image(
            template_id=f"template-{owner[-1]}",
            user_id=owner,
            filename="cover.png",
            content=owner.encode("utf-8"),
        )

    service.clear_all_templates(owner_a)

    assert not service._user_asset_dir(owner_a).exists()
    assert service._user_asset_dir(owner_b).is_dir()
    assert service.resolve_template_cover_image_path(
        "template-b",
        owner_b,
    ).read_bytes() == owner_b.encode("utf-8")


def test_workflow_template_copy_accepts_only_current_user_project_assets(
    cover_template_service,
    tmp_path: Path,
) -> None:
    service, _db_path = cover_template_service
    user_id = "workflow-owner"
    service.clear_all_templates(user_id)
    project_image = (
        service.data_dir
        / "projects"
        / "_users"
        / user_id
        / "project-a"
        / "07_cover"
        / "custom.png"
    )
    project_image.parent.mkdir(parents=True)
    project_image.write_bytes(b"project-owned")

    created, _message, saved = service.create_template_from_workflow(
        template_id="workflow-template",
        name="项目模板",
        description="",
        style={},
        source_mode="clean_first_frame",
        custom_cover_path=str(project_image),
        custom_cover_mode="overlay_text",
        fallback_cover_path="",
        preview_class_name="",
        is_default=False,
        user_id=user_id,
    )

    assert created is True
    assert saved is not None
    assert saved["sourceMode"] == "custom_image"
    copied = service.resolve_template_cover_image_path(
        "workflow-template",
        user_id,
    )
    assert copied.read_bytes() == b"project-owned"
    assert copied.is_relative_to(service._template_asset_dir(user_id, "workflow-template"))

    outside_image = tmp_path / "outside-project.png"
    outside_image.write_bytes(b"not-current-user")
    with pytest.raises(Exception) as exc_info:
        service.create_template_from_workflow(
            template_id="blocked-template",
            name="越权模板",
            description="",
            style={},
            source_mode="clean_first_frame",
            custom_cover_path=str(outside_image),
            custom_cover_mode="overlay_text",
            fallback_cover_path="",
            preview_class_name="",
            is_default=False,
            user_id=user_id,
        )
    assert getattr(exc_info.value, "status_code", None) == 403


def test_workflow_duplicate_template_id_does_not_replace_existing_image(
    cover_template_service,
) -> None:
    service, _db_path = cover_template_service
    user_id = "workflow-duplicate-owner"
    service.clear_all_templates(user_id)
    payload = _template("duplicate-template", "已有模板")
    created, _message, _saved = service.create_template(payload, user_id)
    assert created is True
    service.save_uploaded_cover_image(
        template_id="duplicate-template",
        user_id=user_id,
        filename="cover.png",
        content=b"original-image",
    )
    replacement = (
        service.data_dir
        / "projects"
        / "_users"
        / user_id
        / "project-a"
        / "07_cover"
        / "replacement.png"
    )
    replacement.parent.mkdir(parents=True)
    replacement.write_bytes(b"replacement-image")

    created, message, saved = service.create_template_from_workflow(
        template_id="duplicate-template",
        name="重复模板",
        description="",
        style={},
        source_mode="clean_first_frame",
        custom_cover_path=str(replacement),
        custom_cover_mode="overlay_text",
        fallback_cover_path="",
        preview_class_name="",
        is_default=False,
        user_id=user_id,
    )

    assert created is False
    assert "ID 已存在" in message
    assert saved is None
    assert service.resolve_template_cover_image_path(
        "duplicate-template",
        user_id,
    ).read_bytes() == b"original-image"


def test_invalid_workflow_template_does_not_create_an_asset_directory(
    cover_template_service,
) -> None:
    service, _db_path = cover_template_service
    user_id = "workflow-invalid-owner"
    service.clear_all_templates(user_id)
    source = (
        service.data_dir
        / "projects"
        / "_users"
        / user_id
        / "project-a"
        / "07_cover"
        / "source.png"
    )
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source-image")

    created, message, saved = service.create_template_from_workflow(
        template_id="invalid-template",
        name="",
        description="",
        style={},
        source_mode="clean_first_frame",
        custom_cover_path=str(source),
        custom_cover_mode="overlay_text",
        fallback_cover_path="",
        preview_class_name="",
        is_default=False,
        user_id=user_id,
    )

    assert created is False
    assert "name cannot be empty" in message
    assert saved is None
    assert not service._template_asset_dir(
        user_id,
        "invalid-template",
    ).exists()


def test_legacy_row_upgrades_in_memory_then_first_save_persists_v2(
    cover_template_service,
) -> None:
    service, db_path = cover_template_service
    user_id = "legacy-user"
    storage_id = service._storage_template_id(user_id, "legacy-template")
    legacy_style = normalize_cover_style(
        {"font_size": 73, "font_color": "#fedcba", "image_blur_strength": 5}
    )
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO cover_templates (
                id, user_id, name, description, style_json, source_mode,
                custom_cover_mode, cover_image_path, preview_title_text,
                preview_class_name, composition_template, is_default,
                created_at, updated_at
            ) VALUES (?, ?, '旧模板', '', ?, 'clean_first_frame', 'overlay_text',
                      '', '旧标题', 'legacy', 'classic-title', 0,
                      '2026-07-18 00:00:00', '2026-07-18 00:00:00')
            """,
            (storage_id, user_id, json.dumps(legacy_style, ensure_ascii=False)),
        )

    loaded = service.get_template("legacy-template", user_id)
    assert loaded is not None
    assert loaded["layoutVersion"] == COVER_TEXT_LAYOUT_VERSION
    assert loaded["textLayout"]["schema_version"] == 2
    assert loaded["textLayout"]["canvas"] == {"image_blur_strength": 5}
    assert loaded["textLayout"]["layers"][0]["role"] == "primary"
    assert loaded["textLayout"]["layers"][0]["content"] == {
        "type": "binding",
        "key": "generated_title",
    }
    assert loaded["style"]["font_size"] == 73

    with sqlite3.connect(db_path) as conn:
        stored_before_save = conn.execute(
            "SELECT layout_version, text_layout_json FROM cover_templates WHERE id = ?",
            (storage_id,),
        ).fetchone()
    assert stored_before_save == (1, "{}")

    success, _message, saved = service.update_template("legacy-template", loaded, user_id)
    assert success is True
    assert saved is not None
    with sqlite3.connect(db_path) as conn:
        stored_after_save = conn.execute(
            "SELECT layout_version, text_layout_json FROM cover_templates WHERE id = ?",
            (storage_id,),
        ).fetchone()
    assert stored_after_save[0] == 2
    assert json.loads(stored_after_save[1]) == saved["textLayout"]


def test_v2_round_trip_and_legacy_style_is_derived_only_from_primary(
    cover_template_service,
) -> None:
    service, db_path = cover_template_service
    user_id = "roundtrip-user"
    service.clear_all_templates(user_id)
    layout = _layout(free_layers=2)
    payload = _template("roundtrip", "往返模板", layout=layout)
    payload["style"] = {"font_size": 12, "font_color": "#000000", "image_blur_strength": 0}

    success, _message, saved = service.create_template(payload, user_id)
    assert success is True
    assert saved is not None
    assert saved["textLayout"]["layers"][1]["content"]["text"] == "固定内容 0"
    assert saved["textLayout"]["layers"][2]["locked"] is True
    assert saved["style"]["font_size"] == 66
    assert saved["style"]["font_color"] == "#123456"
    assert saved["style"]["image_blur_strength"] == 7
    assert CoverTemplate(**saved).model_dump()["textLayout"]["schema_version"] == 2

    loaded = service.get_template("roundtrip", user_id)
    assert loaded == saved
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT layout_version, text_layout_json, style_json FROM cover_templates WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    assert row[0] == 2
    assert json.loads(row[1]) == saved["textLayout"]
    assert json.loads(row[2]) == saved["style"]


def test_binding_and_literal_layers_resolve_without_changing_bottom_to_top_order() -> None:
    layout = _layout(free_layers=2)
    resolved = resolve_cover_text_layers(layout, "项目自动标题")
    assert [layer["id"] for layer in resolved] == ["main-title", "free-0", "free-1"]
    assert [layer["text"] for layer in resolved] == [
        "项目自动标题",
        "固定内容 0",
        "固定内容 1",
    ]
    assert derive_legacy_cover_title(layout, "", "模板预览标题") == "模板预览标题"


@pytest.mark.parametrize(
    "mutate, error_fragment",
    [
        (lambda layout: layout["layers"].append(dict(layout["layers"][0])), "Duplicate"),
        (
            lambda layout: layout["layers"].append(
                {**layout["layers"][0], "id": "second-primary"}
            ),
            "at most one primary",
        ),
        (
            lambda layout: layout.update(
                {"layers": [_layout(free_layers=0)["layers"][0]] + [
                    {
                        "id": f"free-overflow-{index}",
                        "name": "自由文字",
                        "role": "free",
                        "visible": True,
                        "locked": False,
                        "content": {"type": "literal", "text": "x"},
                        "style": {},
                    }
                    for index in range(20)
                ]}
            ),
            "more than 20",
        ),
        (
            lambda layout: layout["layers"].append(
                {
                    "id": "free-too-long",
                    "name": "自由文字",
                    "role": "free",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "literal", "text": "x" * 501},
                    "style": {},
                }
            ),
            "too long",
        ),
        (
            lambda layout: layout.update(
                {"layers": [layout["layers"][0]] + [
                    {
                        "id": f"free-total-{index}",
                        "name": "自由文字",
                        "role": "free",
                        "visible": True,
                        "locked": False,
                        "content": {"type": "literal", "text": "x" * 500},
                        "style": {},
                    }
                    for index in range(9)
                ]}
            ),
            "4000",
        ),
    ],
)
def test_illegal_text_layout_is_rejected(cover_template_service, mutate, error_fragment) -> None:
    service, _db_path = cover_template_service
    layout = _layout(free_layers=0)
    mutate(layout)
    success, message, saved = service.create_template(
        _template("invalid", "非法模板", layout=layout),
        "invalid-user",
    )
    assert success is False
    assert error_fragment in message
    assert saved is None


def test_cover_style_preserves_legacy_numeric_values_for_pixel_compatibility() -> None:
    normalized = normalize_cover_style(
        {
            "image_blur_strength": 999,
            "font_size": 9999,
            "position_x": -9999,
            "stroke_width": 99,
            "shadow_alpha": -3,
            "bg_radius": 200,
            "align": "not-an-alignment",
            "font_color": "bad-color",
        }
    )

    assert normalized["image_blur_strength"] == 999
    assert normalized["font_size"] == 9999
    assert normalized["position_x"] == -9999
    assert normalized["stroke_width"] == 99
    assert normalized["shadow_alpha"] == -3
    assert normalized["bg_radius"] == 200
    assert normalized["align"] == "not-an-alignment"
    assert normalized["font_color"] == "bad-color"


def test_package_v2_round_trip_v1_upgrade_and_future_version_rejection(
    cover_template_service,
    tmp_path: Path,
) -> None:
    service, _db_path = cover_template_service
    service.clear_all_templates("export-user")
    success, _message, original = service.create_template(
        _template("package-v2", "多图层包", layout=_layout(free_layers=2)),
        "export-user",
    )
    assert success and original is not None

    package_path = service.export_templates_package("export-user")
    with zipfile.ZipFile(package_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["version"] == 2
    assert manifest["templates"][0]["textLayout"] == original["textLayout"]

    service.clear_all_templates("import-user")
    imported_ok, _message, imported = service.import_templates_package(
        package_path, "import-user"
    )
    assert imported_ok is True
    assert imported["imported"] == 1
    assert imported["templates"][0]["textLayout"] == original["textLayout"]

    legacy_package = tmp_path / "legacy.kbcovertpl"
    legacy_template = _template("package-v1", "旧包模板")
    legacy_template.pop("textLayout")
    legacy_template.pop("layoutVersion")
    legacy_template["style"] = {"font_size": 81, "image_blur_strength": 4}
    with zipfile.ZipFile(legacy_package, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema": "kb-ai-cover-template-pack",
                    "version": 1,
                    "templates": [legacy_template],
                },
                ensure_ascii=False,
            ),
        )
    service.clear_all_templates("legacy-import-user")
    legacy_ok, _message, legacy_result = service.import_templates_package(
        legacy_package, "legacy-import-user"
    )
    assert legacy_ok is True
    assert legacy_result["templates"][0]["layoutVersion"] == 2
    assert legacy_result["templates"][0]["style"]["font_size"] == 81

    future_package = tmp_path / "future.kbcovertpl"
    with zipfile.ZipFile(future_package, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema": "kb-ai-cover-template-pack",
                    "version": 3,
                    "templates": [],
                }
            ),
        )
    future_ok, future_message, future_result = service.import_templates_package(
        future_package, "future-user"
    )
    assert future_ok is False
    assert "Unsupported cover template package version: 3" in future_message
    assert future_result["imported"] == 0


def test_existing_cover_template_table_receives_layout_columns_without_row_rewrite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "migration.db"
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    try:
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            conn.execute("ALTER TABLE cover_templates DROP COLUMN text_layout_json")
            conn.execute("ALTER TABLE cover_templates DROP COLUMN layout_version")
            conn.execute(
                """
                INSERT INTO cover_templates (
                    id, user_id, name, description, style_json, source_mode,
                    custom_cover_mode, cover_image_path, preview_title_text,
                    preview_class_name, composition_template, is_default,
                    created_at, updated_at
                ) VALUES ('legacy-row', 'migration-user', '旧数据', '', '{}',
                          'clean_first_frame', 'overlay_text', '', '', '',
                          'classic-title', 0, 'before', 'before')
                """
            )

        local_db._db_initialized_path = None
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(cover_templates)")}
            row = conn.execute(
                "SELECT name, layout_version, text_layout_json FROM cover_templates WHERE id = 'legacy-row'"
            ).fetchone()
        assert {"layout_version", "text_layout_json"} <= columns
        assert row == ("旧数据", 1, "{}")
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None
