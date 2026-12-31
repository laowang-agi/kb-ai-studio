#!/usr/bin/env python3
"""Export and import public product changelog & desktop release metadata cleanly.

Syncs ONLY user-facing product release tables and public desktop artifact metadata
between servers WITHOUT copying any private user accounts, projects, sessions,
consent logs, operator IP addresses, or user-scoped app_meta keys.

Usage:
  python3 scripts/sync_public_releases.py export \
      --db /opt/kb-ai/runtime/data/app.db \
      --out /tmp/public_releases_bundle.json

  python3 scripts/sync_public_releases.py import \
      --db /app/runtime/data/app.db \
      --bundle /tmp/public_releases_bundle.json \
      --app-root /app
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any


RELEASE_TABLES_IN_ORDER = (
    "product_releases",
    "product_release_entries",
    "product_release_public_overrides",
    "product_release_entry_public_overrides",
    "desktop_releases",
)

TRIGGER_GUARDED_TABLES = (
    "product_releases",
    "product_release_entries",
    "product_release_public_overrides",
    "product_release_entry_public_overrides",
    "desktop_releases",
    "desktop_release_audits",
)

PUBLIC_RELEASE_META_KEYS = (
    "product_release_legacy_changelog_import_v1",
    "product_release_history_backfill_20260617_20260718_v1",
    "product_release_public_copy_backfill_20260720_v1",
)


def _scrub_private_actor_ids(obj: Any) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if k in {"actor_id", "created_by_actor_id", "admin_user_id"} and isinstance(v, str):
                cleaned[k] = "" if v.startswith("user_") else v
            elif k in {"ip_address", "user_agent"} and isinstance(v, str):
                cleaned[k] = ""
            else:
                cleaned[k] = _scrub_private_actor_ids(v)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_private_actor_ids(item) for item in obj]
    return obj


def _sanitize_json_column(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "{}"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text
    return json.dumps(
        _scrub_private_actor_ids(parsed),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _remap_desktop_path(raw_path: str, app_root: str) -> str:
    value = str(raw_path or "").strip()
    if not value:
        return ""
    target_root = app_root.rstrip("/") or "/app"
    for prefix in ("/app/backend/desktop-releases-macos-arm64/", "/app/backend/desktop-releases/"):
        if value.startswith(prefix):
            return target_root + value[len("/app") :]
    return value


def _compute_active_desktop_files(conn: sqlite3.Connection) -> list[str]:
    """Return relative paths under public-downloads/desktop for active installers."""

    files: list[str] = ["KB-AI-Desktop-Setup-latest.exe", "latest.json"]
    for platform, arch, subdir in (
        ("windows", "x64", "update"),
        ("macos", "arm64", "macos/arm64"),
    ):
        row = conn.execute(
            """
            SELECT d.installer_path, d.blockmap_path, d.metadata_path
            FROM desktop_releases d
            JOIN product_releases p ON p.id = d.release_id
            WHERE p.channel = 'stable'
              AND d.platform = ?
              AND d.architecture = ?
              AND p.status IN ('published', 'paused', 'replaced')
              AND p.paused_at = ''
              AND p.withdrawn_at = ''
              AND d.signature_status IN ('valid', 'unsigned')
            ORDER BY datetime(p.published_at) DESC, p.rowid DESC
            LIMIT 1
            """,
            (platform, arch),
        ).fetchone()
        if row is None:
            continue
        for col in ("installer_path", "blockmap_path", "metadata_path"):
            raw = str(row[col] or "").strip()
            if raw:
                files.append(f"{subdir}/{Path(raw).name}")
        if platform == "windows":
            files.append("update/latest.yml")
    return list(dict.fromkeys(files))


def export_public_releases(db_path: Path) -> dict[str, Any]:
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        tables: dict[str, list[dict[str, Any]]] = {}
        for table in RELEASE_TABLES_IN_ORDER:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                tables[table] = []
                continue
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid ASC").fetchall()
            exported_rows: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                if "created_by_actor_id" in item and str(item["created_by_actor_id"] or "").startswith("user_"):
                    item["created_by_actor_id"] = ""
                if "actor_name" in item and str(item["actor_name"] or "").startswith("user_"):
                    item["actor_name"] = "admin"
                if "validation_json" in item:
                    item["validation_json"] = _sanitize_json_column(item["validation_json"])
                exported_rows.append(item)
            tables[table] = exported_rows

        placeholders = ",".join("?" for _ in PUBLIC_RELEASE_META_KEYS)
        meta_rows = conn.execute(
            f"SELECT key, value, updated_at FROM app_meta WHERE key IN ({placeholders}) ORDER BY rowid ASC",
            PUBLIC_RELEASE_META_KEYS,
        ).fetchall()
        active_files = _compute_active_desktop_files(conn)
    finally:
        conn.close()

    return {
        "schema": "kb-ai-public-releases-sync/v1",
        "tables": tables,
        "app_meta": [dict(r) for r in meta_rows],
        "active_desktop_files": active_files,
    }


def import_public_releases(
    db_path: Path,
    bundle: dict[str, Any],
    *,
    app_root: str = "/app",
) -> dict[str, int]:
    if bundle.get("schema") != "kb-ai-public-releases-sync/v1":
        raise ValueError(f"Unsupported bundle schema: {bundle.get('schema')!r}")

    repo_backend = Path(__file__).resolve().parents[1] / "backend"
    if (repo_backend / "app" / "core" / "local_db.py").is_file():
        if str(repo_backend) not in sys.path:
            sys.path.insert(0, str(repo_backend))
        import os

        os.environ["APP_DB_PATH"] = str(db_path.resolve())
        os.environ["APP_DATA_DIR"] = str(db_path.resolve().parent)
        import app.core.local_db as local_db

        local_db._db_initialized_path = None
        local_db._storage_dirs_ready = False
        local_db.init_local_db()

    tables_data: dict[str, list[dict[str, Any]]] = bundle.get("tables") or {}
    meta_rows: list[dict[str, Any]] = bundle.get("app_meta") or []

    conn = sqlite3.connect(str(db_path.resolve()), timeout=30.0)
    conn.row_factory = sqlite3.Row
    counts: dict[str, int] = {}
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        placeholders = ",".join("?" for _ in TRIGGER_GUARDED_TABLES)
        trigger_rows = conn.execute(
            f"""
            SELECT name, sql FROM sqlite_master
            WHERE type = 'trigger' AND tbl_name IN ({placeholders}) AND sql IS NOT NULL
            ORDER BY name ASC
            """,
            TRIGGER_GUARDED_TABLES,
        ).fetchall()
        saved_triggers = [(str(r["name"]), str(r["sql"])) for r in trigger_rows]

        for trig_name, _ in saved_triggers:
            escaped = trig_name.replace('"', '""')
            conn.execute(f'DROP TRIGGER IF EXISTS "{escaped}"')

        # Delete strictly in reverse FK dependency order; never touch auth_users or projects.
        for table in (
            "product_release_entry_public_overrides",
            "product_release_public_overrides",
            "desktop_releases",
            "product_release_entries",
            "product_releases",
            "desktop_release_audits",
        ):
            conn.execute(f"DELETE FROM {table}")

        for table in RELEASE_TABLES_IN_ORDER:
            rows = tables_data.get(table) or []
            if not rows:
                counts[table] = 0
                continue
            target_cols = [
                str(c[1]) for c in conn.execute(f"PRAGMA table_info({table})").fetchall()
            ]
            col_list_sql = ", ".join(target_cols)
            val_placeholders = ", ".join("?" for _ in target_cols)
            sql = f"INSERT INTO {table} ({col_list_sql}) VALUES ({val_placeholders})"
            for raw_row in rows:
                row = _scrub_private_actor_ids(dict(raw_row))
                if table == "desktop_releases":
                    for p_col in ("installer_path", "blockmap_path", "metadata_path"):
                        if p_col in row:
                            row[p_col] = _remap_desktop_path(str(row.get(p_col) or ""), app_root)
                values = [row.get(col) for col in target_cols]
                conn.execute(sql, values)
            counts[table] = len(rows)

        for meta in meta_rows:
            key = str(meta.get("key") or "")
            if key not in PUBLIC_RELEASE_META_KEYS:
                continue
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, str(meta.get("value") or ""), str(meta.get("updated_at") or "")),
            )

        for _, trig_sql in saved_triggers:
            conn.execute(trig_sql)

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise RuntimeError(f"Foreign key violations after sync: {[ tuple(x) for x in fk_violations ]}")

        quick_check = conn.execute("PRAGMA quick_check").fetchone()[0]
        if str(quick_check).lower() != "ok":
            raise RuntimeError(f"SQLite quick_check failed after sync: {quick_check}")

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Export/import public changelog and desktop releases")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="Export public release tables from source SQLite DB")
    p_exp.add_argument("--db", required=True, help="Source app.db path")
    p_exp.add_argument("--out", required=True, help="Output JSON bundle path ('-' for stdout)")
    p_exp.add_argument(
        "--print-active-files",
        action="store_true",
        help="Print newline-separated active desktop artifact paths to stdout after writing bundle",
    )

    p_imp = sub.add_parser("import", help="Import public release bundle into target SQLite DB")
    p_imp.add_argument("--db", required=True, help="Target app.db path")
    p_imp.add_argument("--bundle", required=True, help="Input JSON bundle path ('-' for stdin)")
    p_imp.add_argument("--app-root", default="/app", help="Target KB_AI_APP_ROOT (default: /app)")

    args = parser.parse_args()

    if args.cmd == "export":
        bundle = export_public_releases(Path(args.db))
        serialized = json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"
        if args.out == "-":
            sys.stdout.write(serialized)
        else:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(serialized, encoding="utf-8")
            if args.print_active_files:
                for rel in bundle["active_desktop_files"]:
                    print(rel)
            else:
                summary = {k: len(v) for k, v in bundle["tables"].items()}
                print(f"[sync_public_releases] exported {summary} -> {out_path}")
        return 0

    if args.cmd == "import":
        if args.bundle == "-":
            bundle = json.loads(sys.stdin.read())
        else:
            bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
        counts = import_public_releases(Path(args.db), bundle, app_root=args.app_root)
        print(f"[sync_public_releases] imported {counts} into {args.db}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
