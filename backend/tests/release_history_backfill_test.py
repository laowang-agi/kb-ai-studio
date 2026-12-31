from __future__ import annotations

import json
from pathlib import Path

import pytest

import app.core.local_db as local_db
from app.core.local_db import get_connection
from app.services import release_history_backfill
from app.services.release_history_backfill import ReleaseHistoryBackfillError
from app.services.release_service import changelog_from_database, get_current_release


@pytest.fixture()
def history_db(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, status, channel,
                update_policy, staging_percentage, contains_desktop_update,
                release_date, created_at, updated_at, validated_at, published_at
            ) VALUES (
                'release_current', '1.5.4', 'kb-口播-1.5.4', '当前版本',
                'published', 'stable', 'optional', 100, 0, '2026-07-20',
                '2026-07-20T01:00:00+08:00', '2026-07-20T01:00:00+08:00',
                '2026-07-20T01:00:00+08:00', '2026-07-20T01:00:00+08:00'
            )
            """
        )
    yield tmp_path
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def test_history_backfill_is_ordered_audited_and_idempotent(history_db: Path):
    plan = release_history_backfill.plan_release_history_backfill()
    assert plan["status"] == "ready"
    assert plan["release_count"] == 6
    assert plan["entry_count"] == 24

    applied = release_history_backfill.apply_release_history_backfill(git_commit="a" * 40)
    assert applied["status"] == "applied"
    assert get_current_release()["version"] == "1.5.4"

    changelog = changelog_from_database()
    assert changelog is not None
    assert [(item["date"], item["version"]) for item in changelog["releases"]] == [
        ("2026-07-20", "kb-口播-1.6"),
        ("2026-07-18", "kb-口播-1.5"),
        ("2026-07-13", "kb-口播-1.4"),
        ("2026-07-04", "kb-口播-1.3"),
        ("2026-07-01", "kb-口播-1.2"),
        ("2026-06-27", "kb-口播-1.1"),
        ("2026-06-17", "kb-口播-1.0"),
    ]
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM desktop_release_audits WHERE action = 'changelog_backfill'"
        ).fetchone()[0] == 6
        before_count = conn.execute("SELECT COUNT(1) FROM product_releases").fetchone()[0]

    repeated = release_history_backfill.apply_release_history_backfill(git_commit="b" * 40)
    assert repeated["status"] == "already_applied"
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM product_releases").fetchone()[0] == before_count
        marker = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (release_history_backfill.BACKFILL_META_KEY,),
        ).fetchone()
        assert json.loads(marker["value"])["git_commit"] == "a" * 40


def test_history_backfill_conflict_rolls_back_everything(history_db: Path):
    conflict = release_history_backfill.HISTORICAL_RELEASES[-1]
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, status, channel,
                release_date, created_at, updated_at, published_at
            ) VALUES ('conflict', ?, '冲突', '冲突', 'replaced', 'stable',
                      '2026-01-01', '2026-01-01', '2026-01-01', '2026-01-01')
            """,
            (conflict["version"],),
        )

    with pytest.raises(ReleaseHistoryBackfillError, match="identity already exists"):
        release_history_backfill.apply_release_history_backfill(git_commit="c" * 40)

    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(1) FROM product_releases WHERE id LIKE 'release_history_%'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT 1 FROM app_meta WHERE key = ?",
            (release_history_backfill.BACKFILL_META_KEY,),
        ).fetchone() is None


def test_history_backfill_rejects_changed_marker(history_db: Path):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (
                release_history_backfill.BACKFILL_META_KEY,
                json.dumps({"manifest_sha256": "changed"}),
            ),
        )

    with pytest.raises(ReleaseHistoryBackfillError, match="manifest hash changed"):
        release_history_backfill.plan_release_history_backfill()
