"""Backfill reviewed user-facing release copy without changing audit records."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.local_db import get_data_dir, get_db_path  # noqa: E402
from app.services.release_public_copy_backfill import (  # noqa: E402
    apply_release_public_copy_backfill,
    plan_release_public_copy_backfill,
)


def _backup_database(backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destination = backup_dir / f"app-before-release-public-copy-{stamp}.db"
    source_conn = sqlite3.connect(get_db_path())
    destination_conn = sqlite3.connect(destination)
    try:
        source_conn.backup(destination_conn)
    finally:
        destination_conn.close()
        source_conn.close()
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply the audited backfill")
    parser.add_argument("--git-commit", default="", help="deployed commit recorded in audits")
    parser.add_argument("--actor-name", default="Codex", help="actor name recorded in audits")
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=get_data_dir() / "backups",
        help="directory for the pre-apply SQLite backup",
    )
    args = parser.parse_args()

    plan = plan_release_public_copy_backfill()
    if not args.apply or plan["status"] == "already_applied":
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    if not args.git_commit.strip():
        parser.error("--git-commit is required with --apply")

    backup_path = _backup_database(args.backup_dir.resolve())
    result = apply_release_public_copy_backfill(
        git_commit=args.git_commit,
        actor_name=args.actor_name,
    )
    result["backup_path"] = str(backup_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

