from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import stat
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))
from app.core.local_db import get_data_dir, get_db_path  # noqa: E402

RUNTIME_TABLES = [
    "activation_codes",
    "async_task_events",
    "async_tasks",
    "auth_sessions",
    "auth_users",
    "benchmark_libraries",
    "benchmark_titles",
    "content_safety_config_audit",
    "content_safety_runtime_policy_audit",
    "content_safety_scans",
    "cover_templates",
    "desktop_release_audits",
    "desktop_releases",
    "desktop_update_event_dedup",
    "desktop_update_event_rate_limits",
    "desktop_update_events",
    "digital_human_entries",
    "digital_human_temp_uploads",
    "douyin_web_credential_leases",
    "douyin_web_credentials",
    "emotion_reference_entries",
    "general_settings_configs",
    "gpu_task_slots",
    "legal_acceptances",
    "material_assets",
    "material_libraries",
    "product_release_entries",
    "product_release_entry_public_overrides",
    "product_release_public_overrides",
    "product_releases",
    "project_files",
    "project_steps",
    "project_write_leases",
    "projects",
    "publish_accounts",
    "sensitive_data_deletion_audits",
    "style_templates",
    "task_queue_user_state",
    "task_type_runtime_stats",
    "video_assets",
    "video_group_entries",
    "video_group_temp_uploads",
    "voice_library_entries",
    "workflow_presets",
    "workflow_queue_fairness",
    "workflow_run_items",
    "workflow_runs",
]

FULL_RESET_TABLES = [
    *RUNTIME_TABLES,
]

USER_TEMPLATE_TABLES = [
    "rewrite_templates",
    "title_templates",
    "topic_templates",
    "subtitle_templates",
]

RESET_DIRS = [
    "logs",
    "backend/downloads",
    "backend/logs",
    "backend/results",
    "backend/temp_audio",
    "backend/temp_gradio",
    "backend/temp_uploads",
    "backend/data/cookies",
    "backend/data/backups",
    "backend/data/digital_humans",
    "backend/data/emotion_reference",
    "backend/data/exports",
    "backend/data/materials",
    "backend/data/metahuman_driving_audio",
    "backend/data/metahuman_generations",
    "backend/data/output",
    "backend/data/projects",
    "backend/data/tts_outputs",
    "backend/data/tts_uploads",
    "backend/data/uploads",
    "backend/data/users",
    "backend/data/video_groups",
    "backend/data/voice_library",
    "backend/libs/social_upload/cookies",
]

RESET_DROP_PATHS = [
    ".playwright-mcp",
    ".tmp",
    ".env",
    "output",
    "server.log",
    "backend/app.db",
    "backend/.env",
    "backend/config.json",
    "backend/data/.app_encryption_key",
    "backend/data/.desktop_event_hmac_key",
    "backend/data/.desktop_update_public_keys.json",
    "backend/data/.initial_admin_credentials",
    "backend/data/.runtime.env",
    "backend/data/user_configs",
    "backend/server.log",
    "backend/libs/social_upload/accounts.json",
    "frontend-b/build_error.log",
    "frontend-b/frontend-b-vite.err.log",
    "frontend-b/frontend-b-vite.out.log",
]

RESET_DIRS_WITH_PRESERVE = {
    "backend/data/media": [
        "generated/subtitle_templates/__system__",
    ],
}

CACHE_DIR_NAMES = {
    ".pytest_cache",
    "__pycache__",
}

SKIP_CACHE_SCAN_PARTS = {
    ".git",
    "env",
    "node_modules",
}

SECRET_KEY_PARTS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "cookie",
    "authorization",
    "password",
)

SENSITIVE_VERIFY_PARTS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "cookie",
    "authorization",
    "password",
)


class ResetCleaner:
    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run
        self.actions: list[str] = []
        self.data_dir = get_data_dir().resolve()
        self.db_path = get_db_path().resolve()
        runtime_dir = os.environ.get("KB_RUNTIME_DIR")
        self.runtime_dir = Path(runtime_dir).resolve() if runtime_dir else None
        self.allowed_roots = {PROJECT_ROOT, self.data_dir}
        if self.runtime_dir:
            self.allowed_roots.add(self.runtime_dir)
        if any(path == path.parent or path == Path.home().resolve() for path in self.allowed_roots):
            raise RuntimeError("APP_DATA_DIR and KB_RUNTIME_DIR must point to dedicated runtime directories")

    def runtime_path(self, relative: str) -> Path:
        if relative.startswith("backend/data/"):
            return self.data_dir / relative.removeprefix("backend/data/")
        return PROJECT_ROOT / relative

    def reset_dirs(self) -> list[Path]:
        paths = [self.runtime_path(relative) for relative in RESET_DIRS]
        if self.runtime_dir:
            paths.extend(
                self.runtime_dir / name
                for name in ("logs", "downloads", "results", "temp_audio", "temp_gradio", "temp_uploads")
            )
        return list(dict.fromkeys(path.resolve() for path in paths))

    def drop_paths(self) -> list[Path]:
        paths = [
            self.runtime_path(relative)
            for relative in RESET_DROP_PATHS
            if self.runtime_path(relative).resolve() != self.db_path
        ]
        paths.extend(self.data_dir.glob(".runtime.env.*"))
        return paths

    def log(self, message: str) -> None:
        prefix = "[DRY-RUN]" if self.dry_run else "[RESET]"
        line = f"{prefix} {message}"
        self.actions.append(line)
        print(line)

    def ensure_project_root(self) -> None:
        expected = PROJECT_ROOT / "backend" / "app" / "main.py"
        if not expected.exists():
            raise RuntimeError(f"Unexpected project root: {PROJECT_ROOT}")

    @staticmethod
    def _win_fs_str(path: Path | str) -> str:
        raw = str(path)
        if os.name != "nt" or raw.startswith("\\\\?\\"):
            return raw
        abs_raw = os.path.abspath(raw)
        if abs_raw.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_raw[2:]
        return "\\\\?\\" + abs_raw

    def delete_path(self, path: Path) -> None:
        resolved = path.resolve()
        target = path.parent.resolve() / path.name if path.is_symlink() else resolved
        if not any(self._is_parent_of(root, target) and root != target for root in self.allowed_roots):
            raise RuntimeError(f"Refusing to delete outside project or configured runtime directories: {target}")
        if self._is_parent_of(target, self.db_path):
            raise RuntimeError(f"Refusing to delete the configured database: {self.db_path}")

        fs_target = self._win_fs_str(path)
        if not os.path.exists(fs_target) and not os.path.islink(fs_target):
            return
        self.log(f"delete {resolved}")
        if self.dry_run:
            return
        if os.path.isdir(fs_target) and not os.path.islink(fs_target):
            shutil.rmtree(fs_target, onerror=self._handle_remove_error)
        else:
            self._unlink_file(path)

    def _unlink_file(self, path: Path) -> None:
        fs_target = self._win_fs_str(path)
        try:
            os.unlink(fs_target)
        except FileNotFoundError:
            return
        except PermissionError:
            self._make_writable(path)
            os.unlink(fs_target)

    def _handle_remove_error(self, function: Any, path: str, exc_info: tuple) -> None:
        error = exc_info[1]
        if isinstance(error, FileNotFoundError):
            return
        if not isinstance(error, PermissionError):
            raise error
        self._make_writable(Path(path))
        function(path)

    def _make_writable(self, path: Path) -> None:
        try:
            os.chmod(self._win_fs_str(path), stat.S_IREAD | stat.S_IWRITE | stat.S_IEXEC)
        except FileNotFoundError:
            return

    def clear_dir(self, directory: Path) -> None:
        if not any(self._is_parent_of(root, directory.resolve()) for root in self.allowed_roots):
            raise RuntimeError(f"Refusing to clear a directory outside the configured runtime: {directory}")
        if directory.exists():
            for child in directory.iterdir():
                self.delete_path(child)
        self.log(f"ensure dir {directory.resolve()}")
        if not self.dry_run:
            directory.mkdir(parents=True, exist_ok=True)

    def clear_dir_with_preserve(self, directory: Path, preserve_relatives: list[str]) -> None:
        preserve_roots = [(directory / item).resolve() for item in preserve_relatives]
        if not directory.exists():
            self.log(f"ensure dir {directory.resolve()}")
            if not self.dry_run:
                directory.mkdir(parents=True, exist_ok=True)
            return
        self._clear_tree_preserving(directory, preserve_roots)

    def _clear_tree_preserving(self, directory: Path, preserve_roots: list[Path]) -> None:
        for child in directory.iterdir():
            resolved_child = child.resolve()
            if any(resolved_child == preserve or self._is_parent_of(resolved_child, preserve) for preserve in preserve_roots):
                if child.is_dir():
                    self._clear_tree_preserving(child, preserve_roots)
                continue
            if any(self._is_parent_of(preserve, resolved_child) for preserve in preserve_roots):
                continue
            self.delete_path(child)

    @staticmethod
    def _is_parent_of(parent: Path, child: Path) -> bool:
        try:
            child.relative_to(parent)
            return True
        except ValueError:
            return False

    def clear_cache_dirs(self) -> None:
        for directory in PROJECT_ROOT.rglob("*"):
            if not directory.is_dir() or directory.name not in CACHE_DIR_NAMES:
                continue
            if any(part in SKIP_CACHE_SCAN_PARTS for part in directory.relative_to(PROJECT_ROOT).parts):
                continue
            self.delete_path(directory)

    @staticmethod
    def _table_columns(cursor: sqlite3.Cursor, table: str) -> set[str]:
        return {str(row[1]) for row in cursor.execute(f"pragma table_info({table})").fetchall()}

    def clean_database(self) -> None:
        if not self.db_path.exists():
            self.log(f"database not found: {self.db_path}")
            return

        self.log(f"clean database {self.db_path}")
        if self.dry_run:
            self._print_database_plan()
            return

        connection = sqlite3.connect(self.db_path)
        try:
            connection.row_factory = sqlite3.Row
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys = OFF")
            existing_tables = {
                row[0]
                for row in cursor.execute(
                    "select name from sqlite_master where type='table'"
                ).fetchall()
            }

            saved_triggers: list[tuple[str, str]] = [
                (str(row["name"]), str(row["sql"]))
                for row in cursor.execute(
                    "select name, sql from sqlite_master where type='trigger' and sql is not null"
                ).fetchall()
                if str(row["name"])
            ]
            for trigger_name, _trigger_sql in saved_triggers:
                escaped_trigger = trigger_name.replace('"', '""')
                cursor.execute(f'DROP TRIGGER IF EXISTS "{escaped_trigger}"')

            for table in FULL_RESET_TABLES:
                if table in existing_tables:
                    cursor.execute(f"delete from {table}")

            for table in USER_TEMPLATE_TABLES:
                if table in existing_tables:
                    columns = self._table_columns(cursor, table)
                    if "is_system" in columns:
                        cursor.execute(f"delete from {table} where coalesce(is_system, 0) = 0")
                    else:
                        cursor.execute(f"delete from {table}")

            if "general_settings_configs" in existing_tables:
                rows = cursor.execute(
                    "select user_id, payload_json from general_settings_configs"
                ).fetchall()
                for row in rows:
                    payload = self._sanitize_json_payload(row["payload_json"])
                    cursor.execute(
                        "update general_settings_configs set payload_json = ? where user_id = ?",
                        (json.dumps(payload, ensure_ascii=False, indent=2), row["user_id"]),
                    )

            if "app_meta" in existing_tables:
                cursor.execute("delete from app_meta where key like 'benchmark_%'")
                cursor.execute("delete from app_meta where key like 'cover_templates_seeded:%'")
                cursor.execute(
                    "DELETE FROM app_meta WHERE key IN (?, ?, ?, ?)",
                    (
                        "content_safety_enabled_override",
                        "content_safety_device_override",
                        "content_safety_gpu_idle_release_seconds_override",
                        "product_release_legacy_changelog_import_v1",
                    ),
                )

            if "sqlite_sequence" in existing_tables:
                sequence_tables = [*FULL_RESET_TABLES, *USER_TEMPLATE_TABLES]
                placeholders = ",".join("?" for _ in sequence_tables)
                cursor.execute(
                    f"delete from sqlite_sequence where name in ({placeholders})",
                    sequence_tables,
                )

            for _trigger_name, trigger_sql in saved_triggers:
                cursor.execute(trigger_sql)

            connection.commit()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute('VACUUM')
            busy, _, _ = cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise RuntimeError("SQLite checkpoint blocked. Stop processes using the configured database.")
        finally:
            connection.close()

    def _print_database_plan(self) -> None:
        connection = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True)
        try:
            cursor = connection.cursor()
            existing_tables = {
                row[0]
                for row in cursor.execute(
                    "select name from sqlite_master where type='table'"
                ).fetchall()
            }
            for table in FULL_RESET_TABLES:
                if table not in existing_tables:
                    continue
                count = cursor.execute(f"select count(*) from {table}").fetchone()[0]
                self.log(f"would clear table {table}: {count} rows")
            for table in USER_TEMPLATE_TABLES:
                if table not in existing_tables:
                    continue
                columns = self._table_columns(cursor, table)
                if "is_system" in columns:
                    count = cursor.execute(
                        f"select count(*) from {table} where coalesce(is_system, 0) = 0"
                    ).fetchone()[0]
                    self.log(f"would clear non-system templates {table}: {count} rows")
                else:
                    count = cursor.execute(f"select count(*) from {table}").fetchone()[0]
                    self.log(f"would clear templates {table}: {count} rows")
            if "general_settings_configs" in existing_tables:
                count = cursor.execute("select count(*) from general_settings_configs").fetchone()[0]
                self.log(f"would sanitize settings secrets: {count} rows")
        finally:
            connection.close()

    def _sanitize_json_payload(self, raw_payload: str | None) -> Any:
        if not raw_payload:
            return {}
        try:
            payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            return {}
        return self._sanitize_value(payload)

    def _sanitize_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            sanitized: dict[str, Any] = {}
            for key, item in value.items():
                normalized_key = key.lower().replace("-", "_")
                if any(part in normalized_key for part in SECRET_KEY_PARTS):
                    sanitized[key] = ""
                else:
                    sanitized[key] = self._sanitize_value(item)
            return sanitized
        if isinstance(value, list):
            return [self._sanitize_value(item) for item in value]
        return value

    def verify_clean_state(self) -> None:
        problems: list[str] = []
        problems.extend(self._verify_database_clean())
        problems.extend(self._verify_dirs_clean())
        if problems:
            for problem in problems:
                self.log(f"verify failed: {problem}")
            raise RuntimeError("Release reset verification failed")
        self.log("verified clean release state")

    def _verify_database_clean(self) -> list[str]:
        if not self.db_path.exists():
            return []

        problems: list[str] = []
        connection = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True)
        try:
            connection.row_factory = sqlite3.Row
            cursor = connection.cursor()
            existing_tables = {
                row[0]
                for row in cursor.execute(
                    "select name from sqlite_master where type='table'"
                ).fetchall()
            }

            for table in FULL_RESET_TABLES:
                if table not in existing_tables:
                    continue
                count = int(cursor.execute(f"select count(*) from {table}").fetchone()[0] or 0)
                if count:
                    problems.append(f"table {table} still has {count} rows")

            for table in USER_TEMPLATE_TABLES:
                if table not in existing_tables:
                    continue
                columns = self._table_columns(cursor, table)
                if "is_system" in columns:
                    count = int(
                        cursor.execute(
                            f"select count(*) from {table} where coalesce(is_system, 0) = 0"
                        ).fetchone()[0]
                        or 0
                    )
                    if count:
                        problems.append(f"table {table} still has {count} user rows")

            if "general_settings_configs" in existing_tables:
                rows = cursor.execute("select user_id, payload_json from general_settings_configs").fetchall()
                for row in rows:
                    try:
                        payload = json.loads(row["payload_json"] or "{}")
                    except json.JSONDecodeError:
                        payload = {}
                    if self._has_sensitive_value(payload):
                        problems.append(f"settings for {row['user_id']} still contain sensitive values")
        finally:
            connection.close()
        return problems

    def _verify_dirs_clean(self) -> list[str]:
        problems: list[str] = []
        for directory in self.reset_dirs():
            if not directory.exists():
                continue
            leftovers = [item for item in directory.iterdir()]
            if leftovers:
                problems.append(f"directory {directory} still has {len(leftovers)} entries")
        for path in self.drop_paths():
            if path.exists() or path.is_symlink():
                problems.append(f"path {path} still exists")
        return problems

    def _has_sensitive_value(self, value: Any) -> bool:
        if isinstance(value, dict):
            for key, item in value.items():
                normalized_key = key.lower().replace("-", "_")
                if any(part in normalized_key for part in SENSITIVE_VERIFY_PARTS):
                    if isinstance(item, str) and item.strip():
                        return True
                    if item not in ("", None, [], {}):
                        return True
                if self._has_sensitive_value(item):
                    return True
            return False
        if isinstance(value, list):
            return any(self._has_sensitive_value(item) for item in value)
        return False

    def run(self) -> None:
        self.ensure_project_root()
        self.clean_database()
        for path in self.drop_paths():
            self.delete_path(path)
        for directory in self.reset_dirs():
            self.clear_dir(directory)
        for relative_path, preserve_relatives in RESET_DIRS_WITH_PRESERVE.items():
            self.clear_dir_with_preserve(self.runtime_path(relative_path), preserve_relatives)
        self.clear_cache_dirs()
        if not self.dry_run:
            self.verify_clean_state()
            from app.services.release_service import (
                ensure_bundled_desktop_releases_registered,
                seed_public_changelog_from_bundle,
            )

            seeded = seed_public_changelog_from_bundle()
            if seeded:
                self.log(f"re-seeded {seeded} sanitized public changelog releases")
            registered = ensure_bundled_desktop_releases_registered()
            if registered:
                self.log(f"re-registered {registered} bundled desktop release artifact(s)")
        self.log("release reset clean finished")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reset runtime data and secrets before creating a clean release package."
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Actually perform cleanup. Without this flag the script only prints a dry-run plan.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the cleanup plan without deleting files or changing the database.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    dry_run = args.dry_run or not args.yes
    cleaner = ResetCleaner(dry_run=dry_run)
    cleaner.run()


if __name__ == "__main__":
    main()
