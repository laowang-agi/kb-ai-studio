from __future__ import annotations

import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.core import local_db
from app.core.local_db import get_connection
from app.services.cover_template_service import (
    DEFAULT_COVER_TEMPLATES,
    CoverTemplateService,
)
from app.services.subtitle_template_service import SubtitleTemplateService
from app.services.subtitle_template_snapshot_service import (
    SubtitleTemplateSnapshotService,
)
from app.services.template_quota import TemplateQuotaExceededError


def test_legacy_template_tables_add_system_column_before_creating_index(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A production upgrade must not index is_system before adding the column."""

    db_path = tmp_path / "legacy-app.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE subtitle_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                preview_mode TEXT NOT NULL DEFAULT 'standard',
                preview_video_path TEXT NOT NULL DEFAULT '',
                preview_cover_path TEXT NOT NULL DEFAULT '',
                preview_srt_path TEXT NOT NULL DEFAULT '',
                preview_title_text TEXT NOT NULL DEFAULT '',
                preview_duration_sec REAL NOT NULL DEFAULT 0,
                is_default INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE cover_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                layout_version INTEGER NOT NULL DEFAULT 1,
                text_layout_json TEXT NOT NULL DEFAULT '{}',
                source_mode TEXT NOT NULL DEFAULT 'clean_first_frame',
                custom_cover_mode TEXT NOT NULL DEFAULT 'overlay_text',
                cover_image_path TEXT NOT NULL DEFAULT '',
                preview_title_text TEXT NOT NULL DEFAULT '',
                preview_class_name TEXT NOT NULL DEFAULT '',
                composition_template TEXT NOT NULL DEFAULT 'classic-title',
                is_default INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    try:
        local_db.init_local_db()
        with sqlite3.connect(db_path) as conn:
            subtitle_columns = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(subtitle_templates)")
            }
            cover_columns = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(cover_templates)")
            }
            subtitle_indexes = {
                str(row[1]) for row in conn.execute("PRAGMA index_list(subtitle_templates)")
            }
            cover_indexes = {
                str(row[1]) for row in conn.execute("PRAGMA index_list(cover_templates)")
            }
        assert "is_system" in subtitle_columns
        assert "is_system" in cover_columns
        assert "idx_subtitle_templates_user_system" in subtitle_indexes
        assert "idx_cover_templates_user_system" in cover_indexes
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


@pytest.fixture()
def services(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    subtitle = SubtitleTemplateService()
    cover = CoverTemplateService()
    try:
        yield subtitle, cover, tmp_path
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


def _subtitle_payload(template_id: str, *, name: str | None = None) -> dict:
    return {
        "id": template_id,
        "name": name or f"字幕 {template_id}",
        "description": "",
        "style": {"keywords": []},
        "isDefault": False,
        "isSystem": True,
    }


def _cover_payload(template_id: str, *, name: str | None = None) -> dict:
    return {
        "id": template_id,
        "name": name or f"封面 {template_id}",
        "description": "",
        "style": {"font_size": 50, "font_color": "#ffffff"},
        "sourceMode": "clean_first_frame",
        "customCoverMode": "overlay_text",
        "coverImagePath": "",
        "previewTitleText": "测试标题",
        "previewClassName": "test-preview",
        "compositionTemplate": "classic-title",
        "isDefault": False,
        "isSystem": True,
    }


def _insert_subtitle_custom_rows(service: SubtitleTemplateService, user_id: str, count: int) -> None:
    now = service._now()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO subtitle_templates (
                id, user_id, name, description, style_json,
                preview_mode, preview_video_path, preview_cover_path,
                preview_srt_path, preview_title_text, preview_duration_sec,
                is_default, is_system, created_at, updated_at
            ) VALUES (?, ?, ?, '', '{"keywords": []}', 'standard', '', '', '', '', 0, 0, 0, ?, ?)
            """,
            [
                (
                    service._storage_template_id(user_id, f"subtitle-{index}"),
                    user_id,
                    f"字幕 {index}",
                    now,
                    now,
                )
                for index in range(count)
            ],
        )


def _insert_cover_custom_rows(service: CoverTemplateService, user_id: str, count: int) -> None:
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
                (
                    service._storage_template_id(user_id, f"cover-{index}"),
                    user_id,
                    f"封面 {index}",
                    now,
                    now,
                )
                for index in range(count)
            ],
        )


def _insert_subtitle_system_row(service: SubtitleTemplateService, user_id: str) -> None:
    now = service._now()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO subtitle_templates (
                id, user_id, name, description, style_json,
                preview_mode, preview_video_path, preview_cover_path,
                preview_srt_path, preview_title_text, preview_duration_sec,
                is_default, is_system, created_at, updated_at
            ) VALUES (?, ?, '系统字幕', '', '{"keywords": []}', 'standard', '', '', '', '', 0, 1, 1, ?, ?)
            """,
            (
                service._storage_template_id(user_id, "system-subtitle"),
                user_id,
                now,
                now,
            ),
        )


def test_subtitle_quota_excludes_system_and_cannot_be_spoofed(services) -> None:
    subtitle, _cover, _tmp_path = services
    user_id = "subtitle-owner"
    _insert_subtitle_system_row(subtitle, user_id)
    _insert_subtitle_custom_rows(subtitle, user_id, 39)

    created, _message, saved = subtitle.create_template(
        _subtitle_payload("subtitle-last"),
        user_id,
    )

    assert created is True
    assert saved is not None
    assert saved["isSystem"] is False
    assert subtitle.get_quota(user_id) == {
        "customCount": 40,
        "customLimit": 40,
        "remaining": 0,
    }
    with pytest.raises(TemplateQuotaExceededError) as exc_info:
        subtitle.create_template(_subtitle_payload("subtitle-over"), user_id)
    assert exc_info.value.to_detail()["code"] == "template_quota_exceeded"

    saved["name"] = "满额仍可更新"
    updated, _message, updated_template = subtitle.update_template(
        "subtitle-last",
        saved,
        user_id,
    )
    assert updated is True
    assert updated_template is not None
    assert updated_template["name"] == "满额仍可更新"
    deleted, _message = subtitle.delete_template("subtitle-last", user_id)
    assert deleted is True
    assert subtitle.get_quota(user_id)["remaining"] == 1
    assert subtitle.create_template(
        _subtitle_payload("subtitle-replacement"),
        user_id,
    )[0] is True

    system = subtitle.get_template("system-subtitle", user_id)
    assert system is not None and system["isSystem"] is True
    with pytest.raises(PermissionError):
        subtitle.update_template("system-subtitle", system, user_id)
    with pytest.raises(PermissionError):
        subtitle.delete_template("system-subtitle", user_id)


def test_cover_quota_excludes_seed_templates_and_preserves_them_on_clear_export(services) -> None:
    _subtitle, cover, tmp_path = services
    user_id = "cover-owner"
    system_templates = cover.list_templates(user_id)
    assert len(system_templates) == len(DEFAULT_COVER_TEMPLATES)
    assert all(item["isSystem"] for item in system_templates)
    assert cover.get_quota(user_id)["customCount"] == 0

    _insert_cover_custom_rows(cover, user_id, 39)
    created, _message, saved = cover.create_template(
        _cover_payload("cover-last"),
        user_id,
    )
    assert created is True
    assert saved is not None and saved["isSystem"] is False
    with pytest.raises(TemplateQuotaExceededError):
        cover.create_template(_cover_payload("cover-over"), user_id)

    system = next(item for item in cover.list_templates(user_id) if item["isSystem"])
    with pytest.raises(PermissionError):
        cover.update_template(system["id"], system, user_id)
    with pytest.raises(PermissionError):
        cover.delete_template(system["id"], user_id)
    with pytest.raises(PermissionError):
        cover.save_uploaded_cover_image(
            template_id=system["id"],
            user_id=user_id,
            filename="cover.png",
            content=b"system-overwrite",
        )

    package_path = cover.export_templates_package(user_id)
    with zipfile.ZipFile(package_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert len(manifest["templates"]) == 40
    assert all(not item.get("isSystem", False) for item in manifest["templates"])
    package_path.unlink(missing_ok=True)

    cleared, _message, count = cover.clear_all_templates(user_id)
    assert cleared is True and count == 40
    remaining = cover.list_templates(user_id)
    assert len(remaining) == len(DEFAULT_COVER_TEMPLATES)
    assert all(item["isSystem"] for item in remaining)
    assert cover.get_quota(user_id)["remaining"] == 40
    assert not list((tmp_path / "data" / "media" / "generated" / "cover_templates").rglob("cover-upload-*"))


def test_legacy_cleared_owner_fixed_seed_id_remains_custom_and_unchanged(services) -> None:
    _subtitle, cover, _tmp_path = services
    user_id = "legacy-cleared-cover-owner"
    storage_id = cover._storage_template_id(user_id, "hf-lockup")
    raw_style = '{"font_size": 93, "font_color": "#123456", "custom": true}'
    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO app_meta (key, value, updated_at)
            VALUES (?, 'cleared', '2026-08-11 00:00:00')
            """,
            (f"cover_templates_seeded:{user_id}",),
        )
        conn.execute(
            """
            INSERT INTO cover_templates (
                id, user_id, name, description, style_json,
                layout_version, text_layout_json, source_mode,
                custom_cover_mode, cover_image_path, preview_title_text,
                preview_class_name, composition_template, is_default,
                is_system, created_at, updated_at
            ) VALUES (?, ?, '用户自己的固定 ID 模板', '不可被种子覆盖', ?, 1, '{}',
                      'clean_first_frame', 'overlay_text', '', '用户标题', 'custom-preview',
                      'classic-title', 0, 0, '2026-08-11 00:00:00', '2026-08-11 00:00:00')
            """,
            (storage_id, user_id, raw_style),
        )

    templates = cover.list_templates(user_id)

    assert len(templates) == 1
    assert templates[0]["id"] == "hf-lockup"
    assert templates[0]["name"] == "用户自己的固定 ID 模板"
    assert templates[0]["description"] == "不可被种子覆盖"
    assert templates[0]["isSystem"] is False
    assert cover.get_quota(user_id) == {
        "customCount": 1,
        "customLimit": 40,
        "remaining": 39,
    }
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT name, description, style_json, is_system
            FROM cover_templates
            WHERE id = ? AND user_id = ?
            """,
            (storage_id, user_id),
        ).fetchone()
        system_flag_marker = conn.execute(
            "SELECT 1 FROM app_meta WHERE key = ?",
            (f"cover_templates_system_flags:{user_id}",),
        ).fetchone()
    assert row is not None
    assert row["name"] == "用户自己的固定 ID 模板"
    assert row["description"] == "不可被种子覆盖"
    assert row["style_json"] == raw_style
    assert int(row["is_system"]) == 0
    assert system_flag_marker is None


@pytest.mark.parametrize("resource", ["subtitle", "cover"])
def test_concurrent_creates_never_exceed_custom_limit(services, resource: str) -> None:
    subtitle, cover, _tmp_path = services
    user_id = f"concurrent-{resource}"
    if resource == "subtitle":
        _insert_subtitle_custom_rows(subtitle, user_id, 39)

        def create(index: int):
            return subtitle.create_template(
                _subtitle_payload(f"concurrent-subtitle-{index}"),
                user_id,
            )

        quota = subtitle.get_quota
    else:
        _insert_cover_custom_rows(cover, user_id, 39)

        def create(index: int):
            return cover.create_template(
                _cover_payload(f"concurrent-cover-{index}"),
                user_id,
            )

        quota = cover.get_quota

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create, index) for index in range(2)]
    successes = 0
    quota_errors = 0
    for future in futures:
        try:
            successes += int(bool(future.result()[0]))
        except TemplateQuotaExceededError:
            quota_errors += 1
    assert successes == 1
    assert quota_errors == 1
    assert quota(user_id)["customCount"] == 40


def test_batch_imports_are_rejected_atomically_when_remaining_slots_are_insufficient(services) -> None:
    subtitle, cover, tmp_path = services

    subtitle_user = "subtitle-import-owner"
    _insert_subtitle_custom_rows(subtitle, subtitle_user, 39)
    subtitle_package = tmp_path / "two-subtitles.kbsubtpl"
    with zipfile.ZipFile(subtitle_package, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema": "kb-ai-subtitle-template-pack",
                    "version": 1,
                    "templates": [
                        _subtitle_payload("import-subtitle-a"),
                        _subtitle_payload("import-subtitle-b"),
                    ],
                },
                ensure_ascii=False,
            ),
        )
    with pytest.raises(TemplateQuotaExceededError):
        subtitle.import_templates_package(subtitle_package, subtitle_user)
    assert subtitle.get_quota(subtitle_user)["customCount"] == 39

    cover_user = "cover-import-owner"
    _insert_cover_custom_rows(cover, cover_user, 39)
    cover_package = tmp_path / "two-covers.kbcovertpl"
    with zipfile.ZipFile(cover_package, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema": "kb-ai-cover-template-pack",
                    "version": 2,
                    "templates": [
                        _cover_payload("import-cover-a"),
                        _cover_payload("import-cover-b"),
                    ],
                },
                ensure_ascii=False,
            ),
        )
    with pytest.raises(TemplateQuotaExceededError):
        cover.import_templates_package(cover_package, cover_user)
    assert cover.get_quota(cover_user)["customCount"] == 39


def test_workflow_preflights_run_before_heavy_asset_generation(services, monkeypatch: pytest.MonkeyPatch) -> None:
    subtitle, cover, tmp_path = services
    subtitle_user = "subtitle-workflow-full"
    cover_user = "cover-workflow-full"
    _insert_subtitle_custom_rows(subtitle, subtitle_user, 40)
    _insert_cover_custom_rows(cover, cover_user, 40)

    snapshot = SubtitleTemplateSnapshotService()
    snapshot.template_service = subtitle
    render_calls: list[str] = []
    monkeypatch.setattr(
        snapshot,
        "_render_preview_video",
        lambda *_args, **_kwargs: render_calls.append("render") or 1.0,
    )
    with pytest.raises(TemplateQuotaExceededError):
        snapshot.create_template_from_workflow_snapshot(
            user_id=subtitle_user,
            template_id="workflow-subtitle",
            template_name="工作流字幕",
            description="",
            style={"keywords": []},
            source_video_path="missing.mp4",
            source_srt_path="missing.srt",
        )
    assert render_calls == []

    source_image = tmp_path / "data" / "projects" / "_users" / cover_user / "project" / "07_cover" / "source.png"
    source_image.parent.mkdir(parents=True)
    source_image.write_bytes(b"source")
    copy_calls: list[str] = []
    monkeypatch.setattr(
        cover,
        "_copy_template_cover_image",
        lambda *_args, **_kwargs: copy_calls.append("copy") or "",
    )
    with pytest.raises(TemplateQuotaExceededError):
        cover.create_template_from_workflow(
            template_id="workflow-cover",
            name="工作流封面",
            description="",
            style={},
            source_mode="clean_first_frame",
            custom_cover_path=str(source_image),
            custom_cover_mode="overlay_text",
            fallback_cover_path="",
            preview_class_name="",
            is_default=False,
            user_id=cover_user,
        )
    assert copy_calls == []
