from __future__ import annotations

import json
from pathlib import Path

import pytest

import app.core.local_db as local_db
from app.core.local_db import get_connection
from app.services import release_public_copy_backfill
from app.services.release_public_copy_backfill import ReleasePublicCopyBackfillError


def _seed_reviewed_history(*, drift_title: bool = False) -> None:
    now = "2026-07-20T02:00:00+08:00"
    with get_connection() as conn:
        for release_index, item in enumerate(
            release_public_copy_backfill.PUBLIC_COPY_MANIFEST
        ):
            release_id = f"release_public_copy_source_{release_index}"
            status = "published" if release_index == 0 else "replaced"
            conn.execute(
                """
                INSERT INTO product_releases (
                    id, version, display_version, title, summary, status, channel,
                    release_date, created_at, updated_at, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'stable', ?, ?, ?, ?)
                """,
                (
                    release_id,
                    f"test.release.{release_index}",
                    item["display_version"],
                    f"原始发布标题 {release_index}",
                    f"原始发布摘要 {release_index}",
                    status,
                    item["release_date"],
                    now,
                    now,
                    now,
                ),
            )
            for entry_index, original_title in enumerate(item["expected_titles"]):
                title = original_title
                if drift_title and release_index == 0 and entry_index == 0:
                    title = f"{original_title}（发生漂移）"
                conn.execute(
                    """
                    INSERT INTO product_release_entries (
                        id, release_id, section_title, section_type, scope,
                        title, detail, section_order, entry_order, created_at
                    ) VALUES (?, ?, '原始分组', 'other', 'all', ?, ?, 0, ?, ?)
                    """,
                    (
                        f"release_public_copy_entry_{release_index}_{entry_index}",
                        release_id,
                        title,
                        f"原始详情 {release_index}-{entry_index}",
                        entry_index,
                        now,
                    ),
                )


def _prepare_db(monkeypatch, tmp_path: Path, *, drift_title: bool = False) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    _seed_reviewed_history(drift_title=drift_title)


@pytest.fixture()
def public_copy_db(monkeypatch, tmp_path: Path):
    _prepare_db(monkeypatch, tmp_path)
    yield tmp_path
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _raw_release_and_entries() -> tuple[list[tuple], list[tuple]]:
    with get_connection() as conn:
        releases = conn.execute(
            """
            SELECT id, version, display_version, title, summary, status, release_date
            FROM product_releases ORDER BY id
            """
        ).fetchall()
        entries = conn.execute(
            """
            SELECT id, release_id, section_title, section_type, scope, title, detail,
                   section_order, entry_order, created_at
            FROM product_release_entries ORDER BY id
            """
        ).fetchall()
    return ([tuple(row) for row in releases], [tuple(row) for row in entries])


def test_public_copy_backfill_is_complete_audited_idempotent_and_non_destructive(
    public_copy_db: Path,
):
    raw_before = _raw_release_and_entries()
    plan = release_public_copy_backfill.plan_release_public_copy_backfill()
    assert plan == {
        "status": "ready",
        "manifest_sha256": release_public_copy_backfill._manifest_sha256(),
        "release_count": 15,
        "entry_count": 83,
        "visible_entry_count": 51,
        "hidden_entry_count": 32,
        "dates": [
            "2026-06-11",
            "2026-06-12",
            "2026-06-13",
            "2026-06-14",
            "2026-06-15",
            "2026-06-16",
            "2026-06-17",
            "2026-06-27",
            "2026-07-01",
            "2026-07-04",
            "2026-07-13",
            "2026-07-18",
            "2026-07-19",
            "2026-07-20",
        ],
    }

    applied = release_public_copy_backfill.apply_release_public_copy_backfill(
        git_commit="a" * 40,
        actor_name="Test migration",
    )
    assert applied["status"] == "applied"
    assert applied["entry_count"] == 83
    assert _raw_release_and_entries() == raw_before

    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_public_overrides"
        ).fetchone()[0] == 15
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_entry_public_overrides"
        ).fetchone()[0] == 83
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_entry_public_overrides WHERE is_visible = 1"
        ).fetchone()[0] == 51
        assert conn.execute(
            "SELECT COUNT(1) FROM desktop_release_audits WHERE action = 'public_changelog_copy_backfill'"
        ).fetchone()[0] == 15

        current = conn.execute(
            """
            SELECT o.is_visible, o.public_title, o.public_summary
            FROM product_release_public_overrides o
            JOIN product_releases r ON r.id = o.release_id
            WHERE r.display_version = 'kb-口播-1.5.4'
            """
        ).fetchone()
        assert dict(current) == {
            "is_visible": 1,
            "public_title": "更新动态展示优化",
            "public_summary": "更新动态内容已改为更简洁、面向用户的说明。",
        }
        duplicate_baseline = conn.execute(
            """
            SELECT o.is_visible
            FROM product_release_public_overrides o
            JOIN product_releases r ON r.id = o.release_id
            WHERE r.display_version = 'kb-口播-1.5.1'
            """
        ).fetchone()
        assert duplicate_baseline["is_visible"] == 0
        marker = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (release_public_copy_backfill.BACKFILL_META_KEY,),
        ).fetchone()
        assert json.loads(marker["value"])["git_commit"] == "a" * 40

    repeated = release_public_copy_backfill.apply_release_public_copy_backfill(
        git_commit="b" * 40,
        actor_name="Second invocation",
    )
    assert repeated["status"] == "already_applied"
    assert repeated["git_commit"] == "a" * 40
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_public_overrides"
        ).fetchone()[0] == 15
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_entry_public_overrides"
        ).fetchone()[0] == 83
        assert conn.execute(
            "SELECT COUNT(1) FROM desktop_release_audits WHERE action = 'public_changelog_copy_backfill'"
        ).fetchone()[0] == 15


def test_public_copy_backfill_rejects_title_drift_without_writes(
    monkeypatch,
    tmp_path: Path,
):
    _prepare_db(monkeypatch, tmp_path, drift_title=True)
    try:
        with pytest.raises(ReleasePublicCopyBackfillError, match="release entries drifted"):
            release_public_copy_backfill.apply_release_public_copy_backfill(
                git_commit="c" * 40
            )
        with get_connection() as conn:
            assert conn.execute(
                "SELECT COUNT(1) FROM product_release_public_overrides"
            ).fetchone()[0] == 0
            assert conn.execute(
                "SELECT COUNT(1) FROM product_release_entry_public_overrides"
            ).fetchone()[0] == 0
            assert conn.execute(
                "SELECT COUNT(1) FROM desktop_release_audits WHERE action = 'public_changelog_copy_backfill'"
            ).fetchone()[0] == 0
            assert conn.execute(
                "SELECT 1 FROM app_meta WHERE key = ?",
                (release_public_copy_backfill.BACKFILL_META_KEY,),
            ).fetchone() is None
    finally:
        local_db._db_initialized_path = None
        local_db._storage_dirs_ready = False


def test_public_copy_backfill_rejects_preexisting_override(public_copy_db: Path):
    with get_connection() as conn:
        release_id = conn.execute(
            "SELECT id FROM product_releases WHERE display_version = 'kb-口播-1.5.4'"
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO product_release_public_overrides (
                id, release_id, is_visible, public_title, public_summary,
                reason, actor_type, actor_name, created_at
            ) VALUES ('manual_override', ?, 1, '人工文案', '人工摘要',
                      'manual', 'admin', 'Admin', '2026-07-20T03:00:00+08:00')
            """,
            (release_id,),
        )

    with pytest.raises(ReleasePublicCopyBackfillError, match="override already exists"):
        release_public_copy_backfill.apply_release_public_copy_backfill(
            git_commit="d" * 40
        )
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_public_overrides"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(1) FROM product_release_entry_public_overrides"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT 1 FROM app_meta WHERE key = ?",
            (release_public_copy_backfill.BACKFILL_META_KEY,),
        ).fetchone() is None

