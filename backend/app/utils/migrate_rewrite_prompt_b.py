"""Migrate untouched rewrite system templates to the bundled B prompt.

This script is intentionally standalone so it can run on the server host against
the mounted SQLite file before/after container restarts:

    python -m app.utils.migrate_rewrite_prompt_b --db-path ./runtime/data/app.db
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.local_db import get_data_dir, get_db_path  # noqa: E402

DEFAULT_PROMPT_PATH = BACKEND_DIR / "app" / "prompts" / "rewrite_default.txt"
LEGACY_REWRITE_PROMPT_SHA256ES = {
    # Source constant before prompt B in this branch.
    "9cd98b4cf41b49acfe0d3677e1acc4d6960080431aa8406e85fe10b6f501e096",
    # Earlier seeded DB default observed on the production server.
    "5644a2c26742f4068972e0304cf99cf887a77257cc0c9a7cdfd633139be46669",
}


def _default_db_path() -> Path:
    return get_db_path()


def _default_backup_root() -> Path:
    env_path = os.getenv("KB_AI_BACKUP_DIR")
    return Path(env_path) if env_path else get_data_dir() / "backups"


def _sha256(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _read_new_prompt(path: Path) -> str:
    prompt = path.read_text(encoding="utf-8")
    if "<<<原文>>>" not in prompt or "<<<原文完>>>" not in prompt:
        raise RuntimeError(f"new prompt missing sentinel markers: {path}")
    return prompt


def _backup_rows(rows: list[sqlite3.Row], backup_root: Path) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = backup_root / f"rewrite_templates_before_prompt_b_{timestamp}.json"
    payload = [
        {
            "rowid": int(row["rowid"]),
            "user_id": row["user_id"],
            "name": row["name"],
            "is_system": int(row["is_system"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "content_sha256": _sha256(row["content"]),
            "content": row["content"],
        }
        for row in rows
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def migrate(db_path: Path, prompt_path: Path, backup_root: Path, dry_run: bool = False) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path}")

    new_prompt = _read_new_prompt(prompt_path)
    new_hash = _sha256(new_prompt)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT rowid, user_id, name, content, is_system, created_at, updated_at
            FROM rewrite_templates
            WHERE is_system = 1
            ORDER BY user_id, name
            """
        ).fetchall()
        backup_path = _backup_rows(rows, backup_root)

        legacy_rows: list[sqlite3.Row] = []
        current_rows: list[sqlite3.Row] = []
        modified_rows: list[sqlite3.Row] = []
        for row in rows:
            content_hash = _sha256(row["content"])
            if content_hash in LEGACY_REWRITE_PROMPT_SHA256ES:
                legacy_rows.append(row)
            elif content_hash == new_hash:
                current_rows.append(row)
            else:
                modified_rows.append(row)

        if not dry_run and legacy_rows:
            with conn:
                conn.executemany(
                    """
                    UPDATE rewrite_templates
                    SET content = ?, updated_at = ?
                    WHERE rowid = ?
                    """,
                    [(new_prompt, now_str, int(row["rowid"])) for row in legacy_rows],
                )

        return {
            "db_path": str(db_path),
            "prompt_path": str(prompt_path),
            "backup_path": str(backup_path),
            "dry_run": dry_run,
            "updated": len(legacy_rows) if not dry_run else 0,
            "would_update": len(legacy_rows),
            "already_current": len(current_rows),
            "modified_skipped": len(modified_rows),
            "modified_user_ids": sorted({str(row["user_id"]) for row in modified_rows}),
            "new_prompt_sha256": new_hash,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate untouched rewrite templates to prompt B.")
    parser.add_argument("--db-path", type=Path, default=_default_db_path())
    parser.add_argument("--prompt-path", type=Path, default=DEFAULT_PROMPT_PATH)
    parser.add_argument("--backup-root", type=Path, default=_default_backup_root())
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    result = migrate(args.db_path, args.prompt_path, args.backup_root, args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
