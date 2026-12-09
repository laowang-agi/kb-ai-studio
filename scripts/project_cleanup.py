"""Dry-run or apply project retention cleanup from the command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.services.project_cleanup_service import ProjectCleanupService  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run KB-AI project retention cleanup.")
    parser.add_argument("--apply", action="store_true", help="Actually delete files/projects. Default is dry-run.")
    parser.add_argument("--force", action="store_true", help="Run even when PROJECT_CLEANUP_ENABLED=false.")
    parser.add_argument("--mode", choices=("compact", "delete"), default=None, help="Override cleanup mode.")
    parser.add_argument("--retention-days", type=int, default=None, help="Override retention days.")
    parser.add_argument("--json", action="store_true", help="Print the full JSON result.")
    return parser.parse_args()


def format_bytes(value: int) -> str:
    size = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def print_summary(result: dict) -> None:
    action = "apply" if not result.get("dry_run") else "dry-run"
    print(f"project cleanup {action}: status={result.get('status')} mode={result.get('mode')}")
    print(
        "matched projects={matched}, processed={processed}, skipped={skipped}".format(
            matched=result.get("projects_matched", 0),
            processed=result.get("projects_processed", 0),
            skipped=result.get("projects_skipped", 0),
        )
    )
    print(
        "matched files={files}, matched bytes={bytes_matched}, deleted bytes={bytes_deleted}".format(
            files=result.get("files_matched", 0),
            bytes_matched=format_bytes(int(result.get("bytes_matched") or 0)),
            bytes_deleted=format_bytes(int(result.get("bytes_deleted") or 0)),
        )
    )
    if result.get("status") == "disabled":
        print(str(result.get("message") or ""))
    for item in result.get("items", [])[:20]:
        print(
            "- {project}: {action}, files={files}, bytes={size}, last_activity={last_activity}".format(
                project=item.get("project_name"),
                action=item.get("action"),
                files=item.get("files_matched", 0),
                size=format_bytes(int(item.get("bytes_matched") or 0)),
                last_activity=item.get("last_activity"),
            )
        )


def main() -> int:
    args = parse_args()
    result = ProjectCleanupService().run(
        dry_run=not args.apply,
        force=args.force,
        retention_days=args.retention_days,
        mode=args.mode,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
