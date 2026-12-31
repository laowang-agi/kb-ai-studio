"""Backward-compatible changelog route backed by the unified release database."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.services.changelog_parser import parse_changelog
from app.services.release_service import (
    changelog_from_database,
    ensure_legacy_changelog_imported,
    get_changelog_path,
)


router = APIRouter(prefix="/api/changelog", tags=["changelog"])


@router.get("")
async def get_changelog():
    # SQLite becomes authoritative after the one-time import. Markdown remains
    # a compatibility fallback only if storage is empty or unavailable.
    changelog_path = get_changelog_path()
    ensure_legacy_changelog_imported(changelog_path)
    database_payload = changelog_from_database()
    if database_payload is not None:
        return database_payload
    try:
        text = changelog_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="更新日志不存在") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"读取更新日志失败: {exc}") from exc
    return parse_changelog(text)
