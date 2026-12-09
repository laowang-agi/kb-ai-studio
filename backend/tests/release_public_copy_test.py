from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import app.core.local_db as local_db
from app.core.local_db import get_connection
from app.services.release_service import (
    ReleaseServiceError,
    changelog_from_database,
    get_current_release,
    get_update_policy,
    public_release_snapshot,
    validate_release,
)


@pytest.fixture()
def public_copy_db(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, summary, status, channel,
                update_policy, staging_percentage, contains_desktop_update,
                release_date, online_commit, created_at, updated_at,
                validated_at, published_at
            ) VALUES (
                'release_public_test', '2.0.0', 'kb-口播-2.0.0',
                '内部发布标题', '内部后端说明', 'published', 'stable',
                'optional', 100, 0, '2026-07-20', 'secret-commit',
                '2026-07-20T12:00:00+08:00', '2026-07-20T12:00:00+08:00',
                '2026-07-20T12:00:00+08:00', '2026-07-20T12:00:00+08:00'
            )
            """
        )
        for entry_id, title, order in (
            ("entry_visible", "GPU 显存调度", 0),
            ("entry_hidden", "数据库迁移", 1),
        ):
            conn.execute(
                """
                INSERT INTO product_release_entries (
                    id, release_id, section_title, section_type, scope,
                    title, detail, section_order, entry_order, created_at
                ) VALUES (?, 'release_public_test', '内部维护', 'maintenance',
                          'backend', ?, '内部实现详情', 0, ?, '2026-07-20T12:00:00+08:00')
                """,
                (entry_id, title, order),
            )
        conn.execute(
            """
            INSERT INTO product_release_public_overrides (
                id, release_id, is_visible, public_title, public_summary,
                reason, actor_type, actor_name, created_at
            ) VALUES ('release_copy_1', 'release_public_test', 1,
                      '多人制作更加稳定', '多人同时制作时等待更顺畅。',
                      '用户文案清理', 'migration', 'test', '2026-07-20T12:01:00+08:00')
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_entry_public_overrides (
                id, entry_id, is_visible, public_section_title, public_section_type,
                public_title, public_detail, reason, actor_type, actor_name, created_at
            ) VALUES ('entry_copy_1', 'entry_visible', 1, '体验优化', 'improvement',
                      '多人、多任务制作更加稳定', '多人同时制作时，生成过程更加稳定顺畅。',
                      '用户文案清理', 'migration', 'test', '2026-07-20T12:01:00+08:00')
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_entry_public_overrides (
                id, entry_id, is_visible, reason, actor_type, actor_name, created_at
            ) VALUES ('entry_copy_2', 'entry_hidden', 0,
                      '内部维护不公开', 'migration', 'test', '2026-07-20T12:01:00+08:00')
            """
        )
    yield tmp_path
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def test_public_copy_overrides_all_public_release_surfaces_without_mutating_raw(public_copy_db: Path):
    raw = get_current_release()
    assert raw is not None
    assert raw["title"] == "内部发布标题"
    assert [entry["title"] for entry in raw["entries"]] == ["GPU 显存调度", "数据库迁移"]

    public = public_release_snapshot(raw)
    assert public is not None
    assert public["version"] == "2.0.0"
    assert public["title"] == "多人制作更加稳定"
    assert public["summary"] == "多人同时制作时等待更顺畅。"
    assert "online_commit" not in public
    assert public["entries"] == [
        {
            "section_title": "体验优化",
            "section_type": "improvement",
            "title": "多人、多任务制作更加稳定",
            "detail": "多人同时制作时，生成过程更加稳定顺畅。",
        }
    ]
    policy = get_update_policy(product_version="1.0.0")
    assert policy["target_product_version"] == "2.0.0"
    assert policy["current_release"]["title"] == "多人制作更加稳定"
    assert policy["current_release"]["entries"] == public["entries"]

    changelog = changelog_from_database()
    assert changelog is not None
    assert changelog["total_entries"] == 1
    assert changelog["section_counts"] == {"improvement": 1}
    assert changelog["releases"][0]["sections"][0]["entries"] == [
        {
            "title": "多人、多任务制作更加稳定",
            "detail": "多人同时制作时，生成过程更加稳定顺畅。",
        }
    ]

    # The immutable release truth remains unchanged for the admin/audit path.
    raw_after = get_current_release()
    assert raw_after is not None
    assert raw_after["title"] == "内部发布标题"
    assert raw_after["entries"][0]["title"] == "GPU 显存调度"


def test_public_copy_tables_are_append_only(public_copy_db: Path):
    with get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "UPDATE product_release_public_overrides SET public_title = 'tampered'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM product_release_entry_public_overrides")


def test_release_validation_rejects_internal_implementation_copy(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    now = "2026-07-20T12:00:00+08:00"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, summary, status, channel,
                update_policy, staging_percentage, contains_desktop_update,
                release_date, created_at, updated_at
            ) VALUES ('release_draft_internal', '3.0.0', 'kb-口播-3.0.0',
                      '字幕生成优化', '改用 GPU 和 CUDA', 'draft', 'stable',
                      'optional', 100, 0, '2026-07-20', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO product_release_entries (
                id, release_id, section_title, section_type, scope,
                title, detail, section_order, entry_order, created_at
            ) VALUES ('entry_draft_internal', 'release_draft_internal', '优化',
                      'improvement', 'all', '字幕更快', '用户等待时间缩短。', 0, 0, ?)
            """,
            (now,),
        )

    with pytest.raises(ReleaseServiceError, match="用户能感知"):
        validate_release(
            "release_draft_internal",
            actor={"actor_type": "admin", "actor_name": "test"},
        )
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
