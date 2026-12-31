"""Read-only administrator views over users and their project works."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID
from app.services.project_service import ProjectService


LEGACY_USER_LABEL = "本地历史数据"
_STEP_KEYS = (
    "step1_copywriting",
    "step2_tts",
    "step3_metahuman",
    "step4_smart_edit",
    "step5_subtitle",
    "step6_bgm",
    "step7_cover",
    "step8_publish",
)


class AdminUserWorksNotFoundError(LookupError):
    """Raised when an administrator selects an unknown user or project."""


class AdminUserWorksMediaError(LookupError):
    """Raised when a work has no safe media asset of the requested kind."""


@dataclass(frozen=True)
class AdminWorkMedia:
    path: Path
    project_id: str


class AdminUserWorksService:
    """Compose existing project summaries into a strictly safe admin view."""

    def __init__(self, project_service: ProjectService | None = None) -> None:
        self._project_service = project_service

    @property
    def project_service(self) -> ProjectService:
        if self._project_service is None:
            # Lazy construction avoids running project migrations at module
            # import time and reuses the same storage rules as product routes.
            from app.api.deps import get_project_service

            self._project_service = get_project_service()
        return self._project_service

    def list_users(self, *, query: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
        init_local_db()
        safe_page, safe_page_size = self._normalize_page(page, page_size)
        normalized_query = str(query or "").strip()[:128]
        like_pattern = f"%{self._escape_like(normalized_query)}%"
        where_sql = ""
        params: list[Any] = []
        if normalized_query:
            where_sql = "WHERE (id LIKE ? ESCAPE '\\' OR username LIKE ? ESCAPE '\\')"
            params.extend((like_pattern, like_pattern))

        selectable_users_cte = """
            WITH selectable_users AS (
                SELECT
                    u.id,
                    u.username,
                    u.role,
                    u.status,
                    u.created_at,
                    u.last_login_at,
                    0 AS is_legacy,
                    (
                        SELECT COUNT(1)
                        FROM projects p
                        WHERE p.user_id = u.id AND p.status != 'deleted'
                    ) AS work_count
                FROM auth_users u
                UNION ALL
                SELECT
                    'default_user' AS id,
                    ? AS username,
                    'user' AS role,
                    'active' AS status,
                    '' AS created_at,
                    '' AS last_login_at,
                    1 AS is_legacy,
                    COUNT(1) AS work_count
                FROM projects p
                WHERE p.user_id = 'default_user'
                  AND p.status != 'deleted'
                  AND NOT EXISTS (SELECT 1 FROM auth_users u WHERE u.id = 'default_user')
                HAVING COUNT(1) > 0
            )
        """

        with get_connection() as conn:
            total_row = conn.execute(
                f"{selectable_users_cte} SELECT COUNT(1) AS total FROM selectable_users {where_sql}",
                (LEGACY_USER_LABEL, *params),
            ).fetchone()
            total = int(total_row["total"] if total_row else 0)
            rows = conn.execute(
                f"""
                {selectable_users_cte}
                SELECT id, username, role, status, created_at, last_login_at, is_legacy, work_count
                FROM selectable_users
                {where_sql}
                ORDER BY work_count DESC, datetime(created_at) DESC, username COLLATE NOCASE ASC, id ASC
                LIMIT ? OFFSET ?
                """,
                (
                    LEGACY_USER_LABEL,
                    *params,
                    safe_page_size,
                    (safe_page - 1) * safe_page_size,
                ),
            ).fetchall()

        return {
            "items": [self._safe_user(row) for row in rows],
            "total": total,
            "page": safe_page,
            "page_size": safe_page_size,
            "total_pages": math.ceil(total / safe_page_size) if total else 0,
        }

    def list_works(
        self,
        *,
        user_id: str,
        page: int = 1,
        page_size: int = 20,
        status: Literal["all", "published", "unpublished"] = "all",
        search: str = "",
    ) -> dict[str, Any]:
        selected_user = self.get_selectable_user(user_id)
        safe_page, safe_page_size = self._normalize_page(page, page_size)
        normalized_search = str(search or "").strip().casefold()[:200]
        normalized_status = status if status in {"all", "published", "unpublished"} else "all"

        summaries = self.project_service.list_projects_summary(
            selected_user["id"],
            refresh_final_video_meta=False,
        )
        safe_items = [self._safe_work_item(item) for item in summaries]
        if normalized_search:
            safe_items = [
                item
                for item in safe_items
                if normalized_search in item["project_name"].casefold()
                or normalized_search in item["publish_title"].casefold()
            ]

        published_count = sum(1 for item in safe_items if item["status_label"] == "已发布")
        counts = {
            "all": len(safe_items),
            "published": published_count,
            "unpublished": len(safe_items) - published_count,
        }
        if normalized_status == "published":
            filtered_items = [item for item in safe_items if item["status_label"] == "已发布"]
        elif normalized_status == "unpublished":
            filtered_items = [item for item in safe_items if item["status_label"] != "已发布"]
        else:
            filtered_items = safe_items

        total = len(filtered_items)
        offset = (safe_page - 1) * safe_page_size
        return {
            "user": {
                "id": selected_user["id"],
                "username": selected_user["username"],
                "role": selected_user["role"],
                "status": selected_user["status"],
                "is_legacy": selected_user["is_legacy"],
            },
            "items": filtered_items[offset : offset + safe_page_size],
            "total": total,
            "page": safe_page,
            "page_size": safe_page_size,
            "total_pages": math.ceil(total / safe_page_size) if total else 0,
            "counts": counts,
        }

    def get_selectable_user(self, user_id: str) -> dict[str, Any]:
        init_local_db()
        target_id = str(user_id or "").strip()
        if not target_id:
            raise AdminUserWorksNotFoundError("用户不存在")
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, username, role, status, created_at, last_login_at,
                       0 AS is_legacy,
                       (SELECT COUNT(1) FROM projects p WHERE p.user_id = u.id AND p.status != 'deleted') AS work_count
                FROM auth_users u
                WHERE u.id = ?
                """,
                (target_id,),
            ).fetchone()
            if row is None and target_id == DEFAULT_USER_ID:
                row = conn.execute(
                    """
                    SELECT 'default_user' AS id, ? AS username, 'user' AS role,
                           'active' AS status, '' AS created_at, '' AS last_login_at,
                           1 AS is_legacy, COUNT(1) AS work_count
                    FROM projects
                    WHERE user_id = 'default_user' AND status != 'deleted'
                    HAVING COUNT(1) > 0
                    """,
                    (LEGACY_USER_LABEL,),
                ).fetchone()
        if row is None:
            raise AdminUserWorksNotFoundError("用户不存在")
        return self._safe_user(row)

    def resolve_media(self, project_id: str, media_kind: Literal["cover", "video"]) -> AdminWorkMedia:
        """Resolve media using DB ownership plus strict project-root containment."""

        init_local_db()
        target_project_id = str(project_id or "").strip()
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, name, project_dir
                FROM projects
                WHERE id = ? AND status != 'deleted'
                """,
                (target_project_id,),
            ).fetchone()
        if row is None:
            raise AdminUserWorksNotFoundError("作品不存在")

        owner_id = str(row["user_id"] or DEFAULT_USER_ID)
        stored_name = str(row["name"] or "")
        project_name = self.project_service._display_project_name(stored_name, owner_id)
        project_root = (get_data_dir() / "projects").resolve()
        project_dir = Path(str(row["project_dir"] or "")).resolve()
        expected_project_dir = self.project_service._project_dir(project_name, owner_id).resolve()
        try:
            project_dir.relative_to(project_root)
        except ValueError as exc:
            raise AdminUserWorksMediaError("作品媒体不可用") from exc
        if project_dir == project_root or project_dir != expected_project_dir:
            raise AdminUserWorksMediaError("作品媒体不可用")

        if media_kind == "cover":
            candidate = self.project_service.resolve_cover_path(project_name, owner_id)
        else:
            candidate = self.project_service.resolve_final_video_path(project_name, owner_id)
        if not candidate:
            raise AdminUserWorksMediaError("作品媒体不存在")

        media_path = Path(candidate).resolve()
        try:
            media_path.relative_to(project_dir)
        except ValueError as exc:
            raise AdminUserWorksMediaError("作品媒体不可用") from exc
        if not media_path.is_file():
            raise AdminUserWorksMediaError("作品媒体不存在")
        return AdminWorkMedia(path=media_path, project_id=target_project_id)

    @staticmethod
    def _safe_user(row: Any) -> dict[str, Any]:
        return {
            "id": str(row["id"] or "")[:128],
            "username": str(row["username"] or "")[:128],
            "role": str(row["role"] or "user")[:32],
            "status": str(row["status"] or "active")[:32],
            "created_at": str(row["created_at"] or "")[:64],
            "last_login_at": str(row["last_login_at"] or "")[:64],
            "work_count": max(0, int(row["work_count"] or 0)),
            "is_legacy": bool(row["is_legacy"]),
        }

    @staticmethod
    def _safe_work_item(summary: dict[str, Any]) -> dict[str, Any]:
        project_id = str(summary.get("project_id") or "")[:128]
        duration = summary.get("final_video_duration_seconds")
        try:
            normalized_duration = float(duration) if duration is not None else None
            if normalized_duration is not None and (
                not math.isfinite(normalized_duration) or normalized_duration < 0
            ):
                normalized_duration = None
        except (TypeError, ValueError):
            normalized_duration = None
        raw_step_statuses = summary.get("step_statuses")
        step_statuses = raw_step_statuses if isinstance(raw_step_statuses, dict) else {}
        raw_tags = summary.get("publish_tags")
        tags = raw_tags if isinstance(raw_tags, list) else []
        has_cover = bool(summary.get("has_cover")) and bool(project_id)
        has_final_video = bool(summary.get("has_final_video")) and bool(project_id)
        encoded_project_id = quote(project_id, safe="")
        return {
            "project_id": project_id,
            "project_name": str(summary.get("project_name") or "")[:240],
            "created_at": str(summary.get("created_at") or "")[:64],
            "updated_at": str(summary.get("updated_at") or "")[:64],
            "completed_steps": AdminUserWorksService._bounded_int(
                summary.get("completed_steps"), default=0, minimum=0, maximum=8
            ),
            "total_steps": AdminUserWorksService._bounded_int(
                summary.get("total_steps"), default=8, minimum=0, maximum=8
            ),
            "status_label": str(summary.get("status_label") or "")[:32],
            "current_step": AdminUserWorksService._bounded_int(
                summary.get("current_step"), default=1, minimum=1, maximum=8
            ),
            "step_statuses": {key: bool(step_statuses.get(key, False)) for key in _STEP_KEYS},
            "has_cover": has_cover,
            "has_final_video": has_final_video,
            "final_video_duration_seconds": normalized_duration,
            "publish_title": str(summary.get("publish_title") or "")[:500],
            "publish_tags": [str(tag)[:100] for tag in tags[:50]],
            "project_status": str(summary.get("project_status") or "active")[:32],
            "batch_running": bool(summary.get("batch_running", False)),
            "cover_thumbnail_url": (
                f"/api/admin/user-works/media/{encoded_project_id}/cover-thumbnail"
                if has_cover
                else None
            ),
            "final_video_url": (
                f"/api/admin/user-works/media/{encoded_project_id}/final-video"
                if has_final_video
                else None
            ),
        }

    @staticmethod
    def _normalize_page(page: int, page_size: int) -> tuple[int, int]:
        return min(max(1, int(page or 1)), 1_000_000), max(1, min(int(page_size or 20), 100))

    @staticmethod
    def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
        try:
            resolved = int(value)
        except (TypeError, ValueError, OverflowError):
            resolved = default
        return max(minimum, min(resolved, maximum))

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


admin_user_works_service = AdminUserWorksService()
