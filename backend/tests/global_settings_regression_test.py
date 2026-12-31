"""Regression tests for multi-user publish_accounts DB re-init and material library clearing."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core import local_db
from app.services.material_service import MaterialService


class GlobalSettingsRegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.db_path = self.data_dir / "app.db"
        self._env_patch = patch.dict(
            os.environ,
            {
                "APP_DATA_DIR": str(self.data_dir),
                "APP_DB_PATH": str(self.db_path),
            },
        )
        self._env_patch.start()
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None
        local_db.init_local_db()

    def tearDown(self) -> None:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_reinit_local_db_allows_same_publish_account_name_across_different_users(self) -> None:
        with local_db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO publish_accounts (id, user_id, platform, account_name, status, created_at, updated_at)
                VALUES ('acc_u1', 'user_alpha', 'douyin', '主账号01', '正常', '2026-12-01 10:00', '2026-12-01 10:00')
                """
            )
            conn.execute(
                """
                INSERT INTO publish_accounts (id, user_id, platform, account_name, status, created_at, updated_at)
                VALUES ('acc_u2', 'user_beta', 'douyin', '主账号01', '正常', '2026-12-01 10:05', '2026-12-01 10:05')
                """
            )
            # Duplicate within the same user must still be rejected
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO publish_accounts (id, user_id, platform, account_name, status, created_at, updated_at)
                    VALUES ('acc_u1_dup', 'user_alpha', 'douyin', '主账号01', '正常', '2026-12-01 10:10', '2026-12-01 10:10')
                    """
                )

        # Simulate a fresh process restart running init_local_db() again
        local_db._db_initialized_path = None
        local_db.init_local_db()

        with local_db.get_connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM publish_accounts").fetchone()[0]
            self.assertEqual(count, 2)

    def test_clear_material_library_removes_assets_but_preserves_library(self) -> None:
        svc = MaterialService()
        ok, _ = svc.create_library("办公空镜库", user_id="user_alpha")
        self.assertTrue(ok)
        ok_other, _ = svc.create_library("办公空镜库", user_id="user_beta")
        self.assertTrue(ok_other)

        alpha_dir = svc._user_materials_dir("user_alpha") / "办公空镜库"
        beta_dir = svc._user_materials_dir("user_beta") / "办公空镜库"
        alpha_file = alpha_dir / "clip_a.mp4"
        beta_file = beta_dir / "clip_b.mp4"
        alpha_file.write_bytes(b"fake-mp4-alpha")
        beta_file.write_bytes(b"fake-mp4-beta")

        with local_db.get_connection() as conn:
            alpha_lib_id = conn.execute(
                "SELECT id FROM material_libraries WHERE user_id = ?",
                ("user_alpha",),
            ).fetchone()["id"]
            beta_lib_id = conn.execute(
                "SELECT id FROM material_libraries WHERE user_id = ?",
                ("user_beta",),
            ).fetchone()["id"]
            conn.execute(
                """
                INSERT INTO material_assets (id, library_id, user_id, file_name, file_path, uploaded_at, created_at, updated_at)
                VALUES ('mat_a1', ?, 'user_alpha', 'clip_a.mp4', ?, '2026-12-01 10:00', '2026-12-01 10:00', '2026-12-01 10:00')
                """,
                (alpha_lib_id, str(alpha_file)),
            )
            conn.execute(
                """
                INSERT INTO material_assets (id, library_id, user_id, file_name, file_path, uploaded_at, created_at, updated_at)
                VALUES ('mat_b1', ?, 'user_beta', 'clip_b.mp4', ?, '2026-12-01 10:00', '2026-12-01 10:00', '2026-12-01 10:00')
                """,
                (beta_lib_id, str(beta_file)),
            )

        cleared, msg = svc.clear_library("办公空镜库", user_id="user_alpha")
        self.assertTrue(cleared, msg)
        self.assertIn("办公空镜库", svc.get_library_list("user_alpha"))
        self.assertTrue(alpha_dir.exists())
        self.assertFalse(alpha_file.exists())
        self.assertTrue(beta_file.exists())

        with local_db.get_connection() as conn:
            alpha_assets = conn.execute(
                "SELECT COUNT(*) FROM material_assets WHERE user_id = 'user_alpha'"
            ).fetchone()[0]
            beta_assets = conn.execute(
                "SELECT COUNT(*) FROM material_assets WHERE user_id = 'user_beta'"
            ).fetchone()[0]
            self.assertEqual(alpha_assets, 0)
            self.assertEqual(beta_assets, 1)


if __name__ == "__main__":
    unittest.main()
