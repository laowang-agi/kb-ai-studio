"""Project retention cleanup service."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.project_service import ProjectService
from app.settings import settings


logger = logging.getLogger(__name__)

PROJECT_CLEANUP_MODES = {"compact", "delete"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
COMPACT_STEP_DIRS = (
    "03_metahuman_video",
    "04_smart_edit",
    "05_subtitled_video",
    "06_bgm_video",
    "07_cover",
)
COMPACT_SKIP_DIR_NAMES = {"manual_pip_materials"}
METAHUMAN_TRANSIENT_RETENTION_HOURS = 24
LIBRARY_TEMP_RETENTION_HOURS = 24

_scheduler_task: asyncio.Task | None = None


class ProjectCleanupService:
    """Clean old project storage according to the configured retention policy."""

    def __init__(self, project_service: Optional[ProjectService] = None):
        init_local_db()
        self.project_service = project_service or ProjectService()

    def get_policy(self) -> dict[str, Any]:
        mode = self._normalize_mode(settings.PROJECT_CLEANUP_MODE)
        return {
            "enabled": bool(settings.PROJECT_CLEANUP_ENABLED),
            "retention_days": int(settings.PROJECT_CLEANUP_RETENTION_DAYS),
            "mode": mode,
            "interval_hours": int(settings.PROJECT_CLEANUP_INTERVAL_HOURS),
            "startup_delay_seconds": int(settings.PROJECT_CLEANUP_STARTUP_DELAY_SECONDS),
            "api_apply_enabled": bool(settings.PROJECT_CLEANUP_API_APPLY_ENABLED),
            "video_extensions": sorted(VIDEO_EXTENSIONS),
            "compact_step_dirs": list(COMPACT_STEP_DIRS),
        }

    def run(
        self,
        *,
        dry_run: bool = True,
        force: bool = False,
        retention_days: Optional[int] = None,
        mode: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        policy = self.get_policy()
        enabled = bool(policy["enabled"])
        effective_mode = self._normalize_mode(mode or str(policy["mode"]))
        effective_retention_days = self._normalize_retention_days(
            retention_days if retention_days is not None else int(policy["retention_days"])
        )
        effective_now = now or datetime.now()
        cutoff = effective_now - timedelta(days=effective_retention_days)

        result: dict[str, Any] = {
            "enabled": enabled,
            "forced": bool(force),
            "dry_run": bool(dry_run),
            "mode": effective_mode,
            "retention_days": effective_retention_days,
            "cutoff": self._format_datetime(cutoff),
            "projects_scanned": 0,
            "projects_matched": 0,
            "projects_processed": 0,
            "projects_skipped": 0,
            "files_matched": 0,
            "files_deleted": 0,
            "bytes_matched": 0,
            "bytes_deleted": 0,
            "items": [],
            "skipped": [],
        }

        if not enabled and not force:
            result["status"] = "disabled"
            result["message"] = "Project cleanup is disabled. Set PROJECT_CLEANUP_ENABLED=true or run with force=true."
            return result

        projects = self._list_project_records()
        result["projects_scanned"] = len(projects)
        expired = [
            project
            for project in projects
            if self._project_last_activity(project) <= cutoff
        ]
        result["projects_matched"] = len(expired)

        for project in expired:
            project_name = self._project_display_name(project)
            active_task_count = self._active_task_count(project_name, str(project.get("user_id") or "default_user"))
            if active_task_count > 0:
                result["projects_skipped"] += 1
                result["skipped"].append(
                    {
                        "project_name": project_name,
                        "reason": "active_tasks",
                        "active_task_count": active_task_count,
                    }
                )
                continue

            if effective_mode == "delete":
                item = self._delete_project(project, dry_run=dry_run)
            else:
                item = self._compact_project(project, dry_run=dry_run)

            result["items"].append(item)
            result["projects_processed"] += 1
            result["files_matched"] += int(item.get("files_matched") or 0)
            result["files_deleted"] += int(item.get("files_deleted") or 0)
            result["bytes_matched"] += int(item.get("bytes_matched") or 0)
            result["bytes_deleted"] += int(item.get("bytes_deleted") or 0)

        log_item = self._cleanup_task_event_logs(cutoff, dry_run=dry_run)
        if int(log_item.get("files_matched") or 0) > 0:
            result["items"].append(log_item)
            result["files_matched"] += int(log_item.get("files_matched") or 0)
            result["files_deleted"] += int(log_item.get("files_deleted") or 0)
            result["bytes_matched"] += int(log_item.get("bytes_matched") or 0)
            result["bytes_deleted"] += int(log_item.get("bytes_deleted") or 0)

        transient_cutoff = effective_now - timedelta(hours=METAHUMAN_TRANSIENT_RETENTION_HOURS)
        transient_item = self._cleanup_metahuman_transient_assets(transient_cutoff, dry_run=dry_run)
        if int(transient_item.get("files_matched") or 0) > 0:
            result["items"].append(transient_item)
            result["files_matched"] += int(transient_item.get("files_matched") or 0)
            result["files_deleted"] += int(transient_item.get("files_deleted") or 0)
            result["bytes_matched"] += int(transient_item.get("bytes_matched") or 0)
            result["bytes_deleted"] += int(transient_item.get("bytes_deleted") or 0)

        library_temp_cutoff = effective_now - timedelta(hours=LIBRARY_TEMP_RETENTION_HOURS)
        library_temp_item = self._cleanup_library_temp_assets(library_temp_cutoff, dry_run=dry_run)
        if int(library_temp_item.get("files_matched") or 0) > 0:
            result["items"].append(library_temp_item)
            result["files_matched"] += int(library_temp_item.get("files_matched") or 0)
            result["files_deleted"] += int(library_temp_item.get("files_deleted") or 0)
            result["bytes_matched"] += int(library_temp_item.get("bytes_matched") or 0)
            result["bytes_deleted"] += int(library_temp_item.get("bytes_deleted") or 0)

        result["status"] = "ok"
        return result

    def _compact_project(self, project: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
        project_name = self._project_display_name(project)
        project_id = str(project["id"])
        user_id = str(project.get("user_id") or "default_user")
        project_dir = Path(str(project["project_dir"]))
        protected_paths = self._protected_project_paths(project_name, project_dir, user_id)
        candidates = self._compact_candidates(project_dir, protected_paths)
        files = []
        matched_bytes = 0
        deleted_count = 0
        deleted_bytes = 0

        for path in candidates:
            try:
                size_bytes = path.stat().st_size
            except OSError:
                size_bytes = 0
            matched_bytes += int(size_bytes)
            files.append(
                {
                    "path": str(path),
                    "relative_path": self._relative_path(path, project_dir),
                    "size_bytes": int(size_bytes),
                }
            )
            if dry_run:
                continue
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            self._delete_project_file_rows(project_id, path)
            deleted_count += 1
            deleted_bytes += int(size_bytes)

        if not dry_run and deleted_count > 0:
            self._write_compact_marker(project_name, deleted_count, deleted_bytes, user_id)

        return {
            "project_name": project_name,
            "project_dir": str(project_dir),
            "action": "compact",
            "last_activity": self._format_datetime(self._project_last_activity(project)),
            "files_matched": len(files),
            "files_deleted": 0 if dry_run else deleted_count,
            "bytes_matched": matched_bytes,
            "bytes_deleted": 0 if dry_run else deleted_bytes,
            "files": files,
        }

    def _delete_project(self, project: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
        project_name = self._project_display_name(project)
        user_id = str(project.get("user_id") or "default_user")
        project_dir = Path(str(project["project_dir"]))
        files = self._list_files(project_dir)
        matched_bytes = sum(item["size_bytes"] for item in files)
        if not dry_run:
            self.project_service.delete_project(project_name, user_id)
        return {
            "project_name": project_name,
            "project_dir": str(project_dir),
            "action": "delete",
            "last_activity": self._format_datetime(self._project_last_activity(project)),
            "files_matched": len(files),
            "files_deleted": 0 if dry_run else len(files),
            "bytes_matched": matched_bytes,
            "bytes_deleted": 0 if dry_run else matched_bytes,
            "files": files,
        }

    def _cleanup_task_event_logs(self, cutoff: datetime, *, dry_run: bool) -> dict[str, Any]:
        log_root = get_data_dir() / "logs" / "task_events"
        files: list[dict[str, Any]] = []
        matched_bytes = 0
        deleted_count = 0
        deleted_bytes = 0
        if not log_root.exists():
            return {
                "project_name": "__task_logs__",
                "project_dir": str(log_root),
                "action": "cleanup_task_logs",
                "last_activity": self._format_datetime(cutoff),
                "files_matched": 0,
                "files_deleted": 0,
                "bytes_matched": 0,
                "bytes_deleted": 0,
                "files": [],
            }

        root = log_root.resolve()
        for path in sorted((item for item in log_root.rglob("*.log") if item.is_file()), key=lambda item: str(item)):
            try:
                resolved = path.resolve()
                resolved.relative_to(root)
                stat = path.stat()
                modified_at = datetime.fromtimestamp(stat.st_mtime)
            except (OSError, ValueError):
                continue
            if modified_at > cutoff:
                continue
            size_bytes = int(stat.st_size)
            matched_bytes += size_bytes
            files.append(
                {
                    "path": str(path),
                    "relative_path": self._relative_path(path, log_root),
                    "size_bytes": size_bytes,
                }
            )
            if dry_run:
                continue
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            deleted_count += 1
            deleted_bytes += size_bytes

        return {
            "project_name": "__task_logs__",
            "project_dir": str(log_root),
            "action": "cleanup_task_logs",
            "last_activity": self._format_datetime(cutoff),
            "files_matched": len(files),
            "files_deleted": 0 if dry_run else deleted_count,
            "bytes_matched": matched_bytes,
            "bytes_deleted": 0 if dry_run else deleted_bytes,
            "files": files[:200],
        }

    def _cleanup_metahuman_transient_assets(self, cutoff: datetime, *, dry_run: bool) -> dict[str, Any]:
        data_dir = get_data_dir()
        roots = [
            data_dir / "temp_uploads" / "metahuman_driver_audio",
            data_dir / "temp_uploads" / "metahuman_generation",
            data_dir / "output" / "metahuman_upload",
        ]
        files: list[dict[str, Any]] = []
        matched_bytes = 0
        deleted_count = 0
        deleted_bytes = 0

        for root in roots:
            if not root.exists():
                continue
            try:
                resolved_root = root.resolve()
            except OSError:
                continue
            for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: str(item)):
                try:
                    resolved = path.resolve()
                    resolved.relative_to(resolved_root)
                    stat = path.stat()
                    modified_at = datetime.fromtimestamp(stat.st_mtime)
                except (OSError, ValueError):
                    continue
                if modified_at > cutoff:
                    continue
                size_bytes = int(stat.st_size)
                matched_bytes += size_bytes
                files.append(
                    {
                        "path": str(path),
                        "relative_path": self._relative_path(path, data_dir),
                        "size_bytes": size_bytes,
                    }
                )
                if dry_run:
                    continue
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
                deleted_count += 1
                deleted_bytes += size_bytes

            if not dry_run:
                self._prune_empty_dirs(root)

        return {
            "project_name": "__metahuman_transient__",
            "project_dir": str(data_dir),
            "action": "cleanup_metahuman_transient_assets",
            "last_activity": self._format_datetime(cutoff),
            "retention_hours": METAHUMAN_TRANSIENT_RETENTION_HOURS,
            "files_matched": len(files),
            "files_deleted": 0 if dry_run else deleted_count,
            "bytes_matched": matched_bytes,
            "bytes_deleted": 0 if dry_run else deleted_bytes,
            "files": files[:200],
        }

    def _cleanup_library_temp_assets(self, cutoff: datetime, *, dry_run: bool) -> dict[str, Any]:
        data_dir = get_data_dir()
        library_roots = [
            data_dir / "voice_library",
            data_dir / "emotion_reference",
            data_dir / "bgm_library",
        ]
        temp_dirs: list[Path] = []
        for library_root in library_roots:
            if not library_root.exists():
                continue
            temp_dirs.extend(path for path in library_root.glob("*/temp") if path.is_dir())

        files: list[dict[str, Any]] = []
        matched_bytes = 0
        deleted_count = 0
        deleted_bytes = 0

        for root in sorted(temp_dirs, key=lambda item: str(item)):
            try:
                resolved_root = root.resolve()
            except OSError:
                continue
            for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: str(item)):
                try:
                    resolved = path.resolve()
                    resolved.relative_to(resolved_root)
                    stat = path.stat()
                    modified_at = datetime.fromtimestamp(stat.st_mtime)
                except (OSError, ValueError):
                    continue
                if modified_at > cutoff:
                    continue
                size_bytes = int(stat.st_size)
                matched_bytes += size_bytes
                files.append(
                    {
                        "path": str(path),
                        "relative_path": self._relative_path(path, data_dir),
                        "size_bytes": size_bytes,
                    }
                )
                if dry_run:
                    continue
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
                deleted_count += 1
                deleted_bytes += size_bytes

            if not dry_run:
                self._prune_empty_dirs(root)

        return {
            "project_name": "__library_temp_assets__",
            "project_dir": str(data_dir),
            "action": "cleanup_library_temp_assets",
            "last_activity": self._format_datetime(cutoff),
            "retention_hours": LIBRARY_TEMP_RETENTION_HOURS,
            "files_matched": len(files),
            "files_deleted": 0 if dry_run else deleted_count,
            "bytes_matched": matched_bytes,
            "bytes_deleted": 0 if dry_run else deleted_bytes,
            "files": files[:200],
        }

    @staticmethod
    def _prune_empty_dirs(root: Path) -> None:
        if not root.exists():
            return
        for path in sorted((item for item in root.rglob("*") if item.is_dir()), key=lambda item: len(item.parts), reverse=True):
            with contextlib.suppress(OSError):
                path.rmdir()

    def _protected_project_paths(self, project_name: str, project_dir: Path, user_id: str) -> set[Path]:
        state = self.project_service._fetch_project_state(project_name, user_id) or {}
        steps = state.get("steps", {}) if isinstance(state, dict) else {}
        protected: set[Path] = set()
        for candidate in (
            self.project_service._resolve_project_final_video_path(project_name, steps, user_id),
            self.project_service._resolve_project_cover_path(project_name, steps, user_id),
        ):
            path = self._resolve_existing_path(candidate)
            if path and self._is_inside(path, project_dir):
                protected.add(path)
        return protected

    def _compact_candidates(self, project_dir: Path, protected_paths: set[Path]) -> list[Path]:
        if not project_dir.exists():
            return []
        project_root = project_dir.resolve()
        candidates: list[Path] = []
        for dirname in COMPACT_STEP_DIRS:
            step_dir = project_dir / dirname
            if not step_dir.exists():
                continue
            for path in step_dir.rglob("*"):
                if not path.is_file():
                    continue
                if path.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                if any(part in COMPACT_SKIP_DIR_NAMES for part in path.parts):
                    continue
                resolved = path.resolve()
                if resolved in protected_paths:
                    continue
                try:
                    resolved.relative_to(project_root)
                except ValueError:
                    continue
                candidates.append(path)
        return sorted(candidates, key=lambda item: str(item))

    def _list_project_records(self) -> list[dict[str, Any]]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, project_dir, created_at, updated_at, last_opened_at
                FROM projects
                WHERE status != 'deleted'
                ORDER BY datetime(updated_at) ASC, name ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def _active_task_count(self, project_name: str, user_id: str) -> int:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM async_tasks
                WHERE project_name = ? AND user_id = ? AND status IN ('pending', 'running')
                """,
                (project_name, user_id),
            ).fetchone()
        return int(row["count"] if row else 0)

    def _delete_project_file_rows(self, project_id: str, path: Path) -> None:
        path_values = {str(path), str(path.resolve())}
        with get_connection() as conn:
            for value in path_values:
                conn.execute(
                    "DELETE FROM project_files WHERE project_id = ? AND file_path = ?",
                    (project_id, value),
                )

    def _write_compact_marker(self, project_name: str, file_count: int, bytes_deleted: int, user_id: str) -> None:
        self.project_service._save_step_meta_cache(
            project_name,
            "step8_publish",
            {
                "storage_cleanup": {
                    "mode": "compact",
                    "last_compacted_at": self._format_datetime(datetime.now()),
                    "files_deleted": int(file_count),
                    "bytes_deleted": int(bytes_deleted),
                }
            },
            user_id,
        )

    def _project_display_name(self, project: dict[str, Any]) -> str:
        return self.project_service._display_project_name(
            str(project.get("name") or ""),
            str(project.get("user_id") or "default_user"),
        )

    def _list_files(self, project_dir: Path) -> list[dict[str, Any]]:
        if not project_dir.exists():
            return []
        files: list[dict[str, Any]] = []
        for path in sorted((item for item in project_dir.rglob("*") if item.is_file()), key=lambda item: str(item)):
            try:
                size_bytes = path.stat().st_size
            except OSError:
                size_bytes = 0
            files.append(
                {
                    "path": str(path),
                    "relative_path": self._relative_path(path, project_dir),
                    "size_bytes": int(size_bytes),
                }
            )
        return files

    @staticmethod
    def _project_last_activity(project: dict[str, Any]) -> datetime:
        activity_values = [
            ProjectCleanupService._parse_datetime(str(project.get("updated_at") or "")),
            ProjectCleanupService._parse_datetime(str(project.get("last_opened_at") or "")),
        ]
        parsed_activity = [item for item in activity_values if item is not None]
        if parsed_activity:
            return max(parsed_activity)
        created_at = ProjectCleanupService._parse_datetime(str(project.get("created_at") or ""))
        return created_at or datetime.min

    @staticmethod
    def _parse_datetime(value: str) -> Optional[datetime]:
        raw = str(value or "").strip()
        if not raw:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                continue
        try:
            return datetime.strptime(raw[:10], "%Y-%m-%d")
        except ValueError:
            pass
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(raw)
        return None

    @staticmethod
    def _normalize_mode(mode: str) -> str:
        normalized = str(mode or "compact").strip().lower()
        if normalized not in PROJECT_CLEANUP_MODES:
            return "compact"
        return normalized

    @staticmethod
    def _normalize_retention_days(value: int) -> int:
        try:
            days = int(value)
        except (TypeError, ValueError):
            days = 7
        return max(days, 1)

    @staticmethod
    def _resolve_existing_path(value: str) -> Optional[Path]:
        raw = str(value or "").strip()
        if not raw:
            return None
        path = Path(raw)
        if not path.exists():
            return None
        return path.resolve()

    @staticmethod
    def _is_inside(path: Path, root: Path) -> bool:
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except ValueError:
            return False

    @staticmethod
    def _relative_path(path: Path, root: Path) -> str:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return path.name

    @staticmethod
    def _format_datetime(value: datetime) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S")


def start_project_cleanup_scheduler() -> None:
    global _scheduler_task
    if not settings.PROJECT_CLEANUP_ENABLED:
        return
    if _scheduler_task and not _scheduler_task.done():
        return
    _scheduler_task = asyncio.create_task(_project_cleanup_loop())


async def stop_project_cleanup_scheduler() -> None:
    global _scheduler_task
    task = _scheduler_task
    _scheduler_task = None
    if not task:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _project_cleanup_loop() -> None:
    startup_delay = max(int(settings.PROJECT_CLEANUP_STARTUP_DELAY_SECONDS), 0)
    interval_seconds = max(int(settings.PROJECT_CLEANUP_INTERVAL_HOURS), 1) * 3600
    if startup_delay > 0:
        await asyncio.sleep(startup_delay)
    while True:
        try:
            result = await asyncio.to_thread(ProjectCleanupService().run, dry_run=False, force=False)
            logger.info(
                "Project cleanup finished: processed=%s files=%s bytes=%s",
                result.get("projects_processed"),
                result.get("files_deleted"),
                result.get("bytes_deleted"),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Project cleanup failed")
        await asyncio.sleep(interval_seconds)
