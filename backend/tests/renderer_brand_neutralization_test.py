from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager

import pytest

from app.services import cover_template_service as cover_template_module
from app.services.hyperframes_renderer_client import _neutralize_renderer_error


_VISIBLE_RENDERER_BRAND_RE = re.compile(r"(?:HyperFrames|\bHF\b)", re.IGNORECASE)


@pytest.mark.parametrize(
    "raw_message",
    [
        "HyperFrames producer did not write PNG frames",
        "HF preview failed: HyperFrames renderer timed out",
        "hyperframes / hf request failed",
        "@hyperframes/player failed in hyperframes_renderer_client.py",
    ],
)
def test_renderer_error_neutralization_hides_internal_brand(raw_message: str) -> None:
    visible_message = _neutralize_renderer_error(raw_message)

    assert visible_message
    assert not _VISIBLE_RENDERER_BRAND_RE.search(visible_message)


def test_renderer_error_neutralization_only_replaces_standalone_internal_names() -> None:
    visible_message = _neutralize_renderer_error("HFS cache and HF renderer")

    assert "HFS cache" in visible_message
    assert not _VISIBLE_RENDERER_BRAND_RE.search(visible_message)


def test_current_seed_version_migrates_only_exact_legacy_cover_labels(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "cover-template-labels.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE cover_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                style_json TEXT NOT NULL,
                is_system INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            """
        )
        for owner_id in ("legacy-user", "customized-user"):
            conn.execute(
                "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)",
                (
                    f"cover_templates_seeded:{owner_id}",
                    cover_template_module.SEED_VERSION,
                    "2026-07-17 10:00:00",
                ),
            )
        conn.executemany(
            """
            INSERT INTO cover_templates (id, user_id, name, description, style_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "legacy-user::hf-lockup",
                    "legacy-user",
                    "HF 中央锁屏",
                    "HyperFrames 官方栈封面模板，适合口播重点标题",
                    '{"font_size": 81, "custom": true}',
                    "2026-07-17 10:00:00",
                ),
                (
                    "customized-user::hf-lockup",
                    "customized-user",
                    "HF 中央锁屏",
                    "用户自定义描述",
                    '{"font_size": 93, "custom": true}',
                    "2026-07-17 10:00:00",
                ),
                (
                    "customized-user::hf-aurora-end-card",
                    "customized-user",
                    "用户自定义名称",
                    "HyperFrames 官方栈封面模板，适合强视觉标题",
                    '{"font_size": 71, "custom": true}',
                    "2026-07-17 10:00:00",
                ),
            ],
        )

    @contextmanager
    def isolated_connection():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(cover_template_module, "get_connection", isolated_connection)
    service = object.__new__(cover_template_module.CoverTemplateService)

    service._ensure_seed_templates("legacy-user")
    service._ensure_seed_templates("customized-user")

    with isolated_connection() as conn:
        rows = {
            (row["user_id"], row["id"]): row
            for row in conn.execute(
                "SELECT id, user_id, name, description, style_json, is_system FROM cover_templates"
            ).fetchall()
        }

    exact = rows[("legacy-user", "legacy-user::hf-lockup")]
    assert exact["name"] == "中央锁屏"
    assert exact["description"] == "专业封面模板，适合口播重点标题"
    assert exact["style_json"] == '{"font_size": 81, "custom": true}'
    assert int(exact["is_system"]) == 1

    custom_description = rows[("customized-user", "customized-user::hf-lockup")]
    assert custom_description["name"] == "中央锁屏"
    assert custom_description["description"] == "用户自定义描述"
    assert custom_description["style_json"] == '{"font_size": 93, "custom": true}'
    assert int(custom_description["is_system"]) == 1

    custom_name = rows[("customized-user", "customized-user::hf-aurora-end-card")]
    assert custom_name["name"] == "用户自定义名称"
    assert custom_name["description"] == "专业封面模板，适合强视觉标题"
    assert custom_name["style_json"] == '{"font_size": 71, "custom": true}'
    assert int(custom_name["is_system"]) == 1
