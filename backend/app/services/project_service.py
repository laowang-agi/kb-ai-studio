"""
项目管理服务
来源: app_kb.py L1537-2709 项目管理函数

当前策略：
- 文件产物继续落在 data/projects/<项目名>/...
- 项目元数据、步骤状态、文件索引统一进入 SQLite
"""
from __future__ import annotations

import json
import hashlib
import re
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID, get_current_user_id as get_context_user_id, normalize_user_id
from app.core.workflow_write_context import get_workflow_write_context
from app.services.project_write_lease_service import assert_no_active_project_write_lease
from libs.kb_utils.ffmpeg_resolver import resolve_ffprobe_path


_SUMMARY_FFPROBE_TIMEOUT_SECONDS = 5.0


class ProjectDeleteBlockedError(RuntimeError):
    """Raised when a project cannot be deleted because active tasks are running."""

    def __init__(self, project_name: str, running_count: int):
        self.project_name = project_name
        self.running_count = running_count
        super().__init__("项目有任务正在执行，请等待完成后再删除。")


class ProjectBatchLockedError(RuntimeError):
    """Raised when a write does not own the active batch item."""

    def __init__(self, project_name: str, *, run_id: str = "", item_id: str = ""):
        self.project_name = project_name
        self.run_id = run_id
        self.item_id = item_id
        super().__init__("该项目正在批量流水线中，接管后才能修改。")


class MetahumanTaskActiveError(RuntimeError):
    """Raised when a manual Step3 write races an active durable task."""

    code = "metahuman_task_active"

    def __init__(self, project_name: str, task_id: str):
        self.project_name = project_name
        self.task_id = task_id
        super().__init__("口播视频正在生成，当前设置未覆盖生成任务。")

    def to_detail(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": str(self),
            "project_name": self.project_name,
            "task_id": self.task_id,
        }


class MetahumanGenerationConflictError(MetahumanTaskActiveError):
    """Raised when an old browser snapshot targets an obsolete generation."""

    code = "metahuman_generation_conflict"

    def __init__(self, project_name: str, task_id: str):
        self.project_name = project_name
        self.task_id = task_id
        RuntimeError.__init__(
            self,
            "口播结果已由新的生成任务更新，当前旧页面未覆盖最新结果。",
        )


_STEP_DEFS = [
    ("step1_copywriting", "01_copywriting"),
    ("step2_tts", "02_tts_audio"),
    ("step3_metahuman", "03_metahuman_video"),
    ("step4_smart_edit", "04_smart_edit"),
    ("step5_subtitle", "05_subtitled_video"),
    ("step6_bgm", "06_bgm_video"),
    ("step7_cover", "07_cover"),
    ("step8_publish", "08_published"),
]

_STEP_KEYS = [step_key for step_key, _ in _STEP_DEFS]
_STEP_DIRS = [directory for _, directory in _STEP_DEFS]

_STEP_KEY_ALIASES = {
    "step1_copywriting": ["step1_copywriting", "step1_extraction", "step2_rewrite"],
    "step2_tts": ["step2_tts", "step3_tts"],
    "step3_metahuman": ["step3_metahuman", "step4_metahuman"],
    "step4_smart_edit": ["step4_smart_edit", "step5_smart_edit"],
    "step5_subtitle": ["step5_subtitle", "step6_subtitle"],
    "step6_bgm": ["step6_bgm", "step7_bgm"],
    "step7_cover": ["step7_cover", "step7_title", "step8_title"],
    "step8_publish": ["step8_publish", "step9_publish"],
}

_FINAL_VIDEO_PATH_FIELDS_BY_STEP = {
    "step3_metahuman": ("project_video_path",),
    "step4_smart_edit": ("project_video_path",),
    "step5_subtitle": ("project_video_path",),
    "step6_bgm": ("project_video_path",),
    "step7_cover": ("project_video_path",),
    "step8_publish": ("publish_selected_video_path", "publish_custom_video_path", "project_video_path"),
}


_LEGACY_STEP_DIR_MAP = {
    "01_extracted_text": "01_copywriting",
    "02_rewritten_text": "01_copywriting",
    "03_tts_audio": "02_tts_audio",
    "04_metahuman_video": "03_metahuman_video",
    "05_smart_edit": "04_smart_edit",
    "06_subtitled_video": "05_subtitled_video",
    "07_bgm_video": "06_bgm_video",
    "07_title_topic": "07_cover",
    "08_title_topic": "07_cover",
    "09_published": "08_published",
}


class ProjectService:
    """项目管理：目录落文件，数据库存元数据和步骤状态"""

    def __init__(self, projects_dir: Optional[Path] = None):
        init_local_db()
        self._dir = Path(projects_dir or (get_data_dir() / "projects"))
        self._dir.mkdir(parents=True, exist_ok=True)
        self._package_temp_dir = self._package_temp_root() / "project_packages"
        self._migrate_project_file_step_keys()
        self._migrate_legacy_projects()
        self._migrate_project_directories()

    def assert_project_mutable(self, name: str, user_id: Optional[str] = None) -> None:
        """Fail fast when an HTTP/manual caller targets a batch-owned project."""

        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        with get_connection() as conn:
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)

    def assert_project_path_mutable(self, path: str | Path, user_id: Optional[str] = None) -> None:
        """Apply the batch lock when an arbitrary write path lands in a project."""

        resolved_user_id = self._resolve_user_id(user_id)
        target = Path(path).resolve()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name, project_dir
                FROM projects
                WHERE user_id = ? AND status != 'deleted'
                """,
                (resolved_user_id,),
            ).fetchall()
            for row in rows:
                try:
                    target.relative_to(Path(str(row["project_dir"] or "")).resolve())
                except ValueError:
                    continue
                project_name = self._display_project_name(str(row["name"] or ""), resolved_user_id)
                self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
                return

            # A workflow item is durable before its project row/directories
            # are created. Protect that deterministic future path as well.
            item_rows = conn.execute(
                """
                SELECT project_name
                FROM workflow_run_items
                WHERE user_id = ? AND status IN ('pending', 'running', 'paused', 'failed')
                """,
                (resolved_user_id,),
            ).fetchall()
            for row in item_rows:
                project_name = str(row["project_name"] or "")
                try:
                    target.relative_to(self._project_dir(project_name, resolved_user_id).resolve())
                except ValueError:
                    continue
                self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
                return

    @staticmethod
    def _assert_ordinary_step_write_not_owned_by_active_task(
        conn: Any,
        *,
        project_name: str,
        user_id: str,
        step_key: str,
        current: dict[str, Any],
        expected_task_id: str,
    ) -> str:
        """Fence stale HTTP/autosave Step3 writes behind the durable task owner.

        Worker finalizers use ``compare_and_update_step`` or
        ``update_existing_step_in_transaction`` and never enter this guard.
        A validated workflow context also represents a trusted worker write and
        is therefore allowed after ``_assert_batch_write_allowed`` has fenced
        its exact item/claim generation.
        """

        if step_key != "step3_metahuman" or get_workflow_write_context() is not None:
            return ""
        task_id = str(current.get("task_id") or "").strip()
        if not task_id:
            return ""
        active = conn.execute(
            """
            SELECT task_id
            FROM async_tasks
            WHERE task_id = ?
              AND user_id = ?
              AND project_name = ?
              AND step_key = 'step3_metahuman'
              AND status IN ('pending', 'running')
            LIMIT 1
            """,
            (task_id, user_id, project_name),
        ).fetchone()
        if active is not None:
            raise MetahumanTaskActiveError(project_name, task_id)
        if str(expected_task_id or "").strip() != task_id:
            # The task token remains the generation version after completion or
            # failure.  A browser that loaded an older snapshot (including one
            # from before the task existed) cannot clear or replace that result.
            raise MetahumanGenerationConflictError(project_name, task_id)
        return task_id

    def resolve_project_name_for_path(self, path: str | Path, user_id: Optional[str] = None) -> str:
        """Return the owning project for a prospective write path, if any.

        The deterministic root fallback also covers a project directory before
        its database row exists, so callers can lease it before making output.
        """

        resolved_user_id = self._resolve_user_id(user_id)
        target = Path(path).resolve()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name, project_dir
                FROM projects
                WHERE user_id = ? AND status != 'deleted'
                """,
                (resolved_user_id,),
            ).fetchall()
            for row in rows:
                try:
                    target.relative_to(Path(str(row["project_dir"] or "")).resolve())
                except ValueError:
                    continue
                return self._display_project_name(str(row["name"] or ""), resolved_user_id)

            item_rows = conn.execute(
                """
                SELECT project_name
                FROM workflow_run_items
                WHERE user_id = ? AND status IN ('pending', 'running', 'paused', 'failed')
                """,
                (resolved_user_id,),
            ).fetchall()
            for row in item_rows:
                project_name = str(row["project_name"] or "")
                try:
                    target.relative_to(self._project_dir(project_name, resolved_user_id).resolve())
                except ValueError:
                    continue
                return project_name

        project_root = (
            self._dir
            if resolved_user_id == DEFAULT_USER_ID
            else self._dir / "_users" / self._safe_user_segment(resolved_user_id)
        ).resolve()
        try:
            relative = target.relative_to(project_root)
        except ValueError:
            return ""
        if resolved_user_id != DEFAULT_USER_ID:
            return ""
        if not relative.parts or relative.parts[0] == "_users":
            return ""
        try:
            return self._normalize_project_name(relative.parts[0])
        except ValueError:
            return ""

    def _assert_batch_write_allowed(
        self,
        conn: Any,
        project_name: str,
        user_id: str,
        *,
        require_status_change: bool = False,
    ) -> None:
        row = conn.execute(
            """
            SELECT item_id, run_id, status, version, current_task_id
            FROM workflow_run_items
            WHERE user_id = ? AND project_name = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id, project_name),
        ).fetchone()
        project_row = conn.execute(
            """
            SELECT status
            FROM projects
            WHERE user_id = ? AND name = ? AND status != 'deleted'
            """,
            (user_id, self._storage_project_name(project_name, user_id)),
        ).fetchone()
        item_locked = row is not None and str(row["status"] or "") in {"pending", "running", "paused", "failed"}
        project_locked = project_row is not None and str(project_row["status"] or "") == "batch_running"
        context = get_workflow_write_context()
        if not item_locked and not project_locked and context is None:
            return

        if row is None or context is None:
            raise ProjectBatchLockedError(
                project_name,
                run_id=str(row["run_id"] or "") if row is not None else "",
                item_id=str(row["item_id"] or "") if row is not None else "",
            )
        if (
            context.item_id != str(row["item_id"] or "")
            or (context.project_name and context.project_name != project_name)
            or (context.user_id and normalize_user_id(context.user_id) != user_id)
        ):
            raise ProjectBatchLockedError(
                project_name,
                run_id=str(row["run_id"] or ""),
                item_id=str(row["item_id"] or ""),
            )
        if require_status_change and not context.allow_status_change:
            raise ProjectBatchLockedError(
                project_name,
                run_id=str(row["run_id"] or ""),
                item_id=str(row["item_id"] or ""),
            )

        current_version = int(row["version"] or 0)
        if context.task_id:
            current_task_id = str(row["current_task_id"] or "")
            if current_task_id not in {context.task_id, f"dispatch:{context.task_id}"}:
                raise ProjectBatchLockedError(
                    project_name,
                    run_id=str(row["run_id"] or ""),
                    item_id=str(row["item_id"] or ""),
                )
            # ``task_id`` is stable across lease recovery.  Require the exact
            # current worker attempt in the same transaction as the project
            # mutation, otherwise a resumed old handler could overwrite the
            # result produced by the replacement worker.
            claim = conn.execute(
                """
                SELECT status, worker_id, attempts
                FROM async_tasks
                WHERE task_id = ?
                """,
                (context.task_id,),
            ).fetchone()
            if (
                claim is None
                or str(claim["status"] or "") != "running"
                or str(claim["worker_id"] or "") != context.worker_id
                or int(claim["attempts"] or 0) != context.attempts
            ):
                raise ProjectBatchLockedError(
                    project_name,
                    run_id=str(row["run_id"] or ""),
                    item_id=str(row["item_id"] or ""),
                )
            # A cancel/watchdog CAS may legitimately advance the item version
            # while the same bound handler drains. Task ownership remains the
            # stronger generation token; versions may move forward, never back.
            if context.expected_version is not None and current_version < context.expected_version:
                raise ProjectBatchLockedError(
                    project_name,
                    run_id=str(row["run_id"] or ""),
                    item_id=str(row["item_id"] or ""),
                )
            return

        # Orchestrator writes are short and must match the exact CAS version.
        if context.expected_version is None or current_version != context.expected_version:
            raise ProjectBatchLockedError(
                project_name,
                run_id=str(row["run_id"] or ""),
                item_id=str(row["item_id"] or ""),
            )

    def create_project(self, name: str, user_id: Optional[str] = None) -> dict:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        if len(project_name) > 120:
            raise ValueError("项目名称长度不能超过 120 个字符")
        with get_connection() as conn:
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
        storage_name = self._storage_project_name(project_name, resolved_user_id)
        existing = self._fetch_project_state(project_name, resolved_user_id)
        if existing:
            self._ensure_project_dirs(project_name, resolved_user_id)
            self._touch_project(project_name, resolved_user_id)
            return self.get_project(project_name, resolved_user_id)

        now = self._now()
        project_id = self._new_id("proj")
        project_dir = self._project_dir(project_name, resolved_user_id)
        self._ensure_project_dirs(project_name, resolved_user_id)

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
            conn.execute(
                """
                INSERT INTO projects (id, user_id, name, status, description, project_dir, created_at, updated_at, last_opened_at)
                VALUES (?, ?, ?, 'active', '', ?, ?, ?, ?)
                """,
                (project_id, resolved_user_id, storage_name, str(project_dir), now, now, now),
            )
            for step_key in _STEP_KEYS:
                conn.execute(
                    """
                    INSERT INTO project_steps (id, project_id, user_id, step_key, completed, status, error_message, payload_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, 'pending', '', '{}', ?, ?)
                    """,
                    (self._new_id("step"), project_id, resolved_user_id, step_key, now, now),
                )

        return self.get_project(project_name, resolved_user_id)

    def get_project(self, name: str, user_id: Optional[str] = None) -> dict:
        state = self.get_existing_project(name, user_id)
        if state is not None:
            return state
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        return self._default_state(project_name, resolved_user_id)

    def get_existing_project(
        self,
        name: str,
        user_id: Optional[str] = None,
    ) -> Optional[dict]:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        if resolved_user_id == DEFAULT_USER_ID:
            self._migrate_single_legacy_project(project_name)
        state = self._fetch_project_state(project_name, resolved_user_id)
        if state:
            self._touch_project(project_name, resolved_user_id)
            self._ensure_project_dirs(project_name, resolved_user_id)
            return state
        return None

    def list_projects(self, user_id: Optional[str] = None) -> list[dict]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.id AS project_id,
                    p.name AS project_name,
                    p.status AS project_status,
                    p.created_at AS project_created_at,
                    p.updated_at AS project_updated_at,
                    s.step_key,
                    s.completed,
                    s.status AS step_status,
                    s.error_message,
                    s.payload_json
                FROM projects p
                LEFT JOIN project_steps s ON s.project_id = p.id
                WHERE p.status != 'deleted' AND p.user_id = ?
                ORDER BY
                    datetime(p.updated_at) DESC,
                    datetime(p.created_at) DESC,
                    p.name ASC,
                    datetime(s.created_at) ASC,
                    s.step_key ASC
                """,
                (resolved_user_id,),
            ).fetchall()
        return self._compose_project_states_from_joined_rows(rows, resolved_user_id)

    def list_projects_summary(
        self,
        user_id: Optional[str] = None,
        *,
        refresh_final_video_meta: bool = True,
    ) -> list[dict]:
        """返回项目摘要列表，供作品管理页面使用"""
        projects = self.list_projects(user_id)
        summaries = []
        for project in projects:
            summary = self._build_project_summary(
                project,
                refresh_final_video_meta=refresh_final_video_meta,
            )
            if summary:
                summaries.append(summary)
        return summaries

    def get_project_summary(
        self,
        name: str,
        user_id: Optional[str] = None,
        *,
        refresh_final_video_meta: bool = True,
    ) -> Optional[dict]:
        """返回单个项目摘要"""
        project_name = self._normalize_project_name(name)
        state = self._fetch_project_state(project_name, user_id)
        if not state:
            return None
        return self._build_project_summary(
            state,
            refresh_final_video_meta=refresh_final_video_meta,
        )

    def _build_project_summary(
        self,
        project: dict,
        *,
        refresh_final_video_meta: bool = True,
    ) -> dict:
        """从项目状态构建摘要数据"""
        project_name = str(project.get("project_name", ""))
        project_user_id = str(project.get("user_id") or "")
        steps = project.get("steps", {})

        publish_step = steps.get("step8_publish", {})
        publish_results = publish_step.get("publish_results", {})
        publish_results_map = publish_results if isinstance(publish_results, dict) else {}
        has_publish_results = len(publish_results_map) > 0
        success_statuses = {"success", "succeeded", "completed", "成功", "已发布"}
        failure_statuses = {"failed", "error", "failure", "失败", "发布失败"}
        publish_status = str(publish_step.get("publish_status", "")).strip()
        publish_step_status = str(publish_step.get("status", "")).strip()
        cover_step = steps.get("step7_cover", {})
        batch_context = project.get("batch_context") if isinstance(project.get("batch_context"), dict) else None
        batch_item = (batch_context or {}).get("item") if isinstance((batch_context or {}).get("item"), dict) else {}
        workflow_delivered = str((batch_item or {}).get("status") or "") == "completed"
        cover_generated_video = str(cover_step.get("generated_video_url") or publish_step.get("generated_video_url") or "").strip()
        cover_project_video = str(cover_step.get("project_video_path") or publish_step.get("project_video_path") or "").strip()
        cover_is_enabled = bool(cover_step.get("cover_enabled", publish_step.get("cover_enabled", False)))
        cover_is_skipped = cover_step.get("cover_enabled", publish_step.get("cover_enabled")) is False
        cover_completed = bool(
            cover_step.get("completed", False)
            or (cover_is_enabled and (cover_generated_video or cover_project_video))
            or (cover_is_skipped and str(publish_step.get("publish_selected_video_path") or "").strip())
        )
        has_publish_success = any(
            isinstance(result, dict)
            and str(result.get("status", "")).strip().lower() in success_statuses
            for result in publish_results_map.values()
        ) or publish_status.lower() in success_statuses
        has_publish_failure = any(
            isinstance(result, dict)
            and str(result.get("status", "")).strip().lower() in failure_statuses
            for result in publish_results_map.values()
        )

        total_steps = len(_STEP_KEYS)
        step_statuses = {
            key: bool(steps.get(key, {}).get("completed", False))
            for key in _STEP_KEYS
        }
        publish_step_completed = bool(
            step_statuses.get("step8_publish", False)
            or publish_step.get("skip_publish", False)
            or publish_step_status.lower() in success_statuses
        )
        step_statuses["step7_cover"] = cover_completed
        step_statuses["step8_publish"] = has_publish_success or publish_step_completed
        completed_steps = sum(1 for key in _STEP_KEYS if step_statuses.get(key, False))

        if has_publish_success:
            status_label = "已发布"
        elif has_publish_failure:
            status_label = "发布失败"
        elif publish_status.lower() in failure_statuses:
            status_label = "发布失败"
        elif workflow_delivered or completed_steps >= total_steps:
            status_label = "待发布"
        else:
            status_label = "制作中"

        current_step = total_steps
        for i, key in enumerate(_STEP_KEYS):
            if not step_statuses.get(key, False):
                current_step = i + 1
                break

        cover_path = self._resolve_project_cover_path(project_name, steps, project_user_id)
        final_video_path = self._resolve_project_final_video_path(project_name, steps, project_user_id)

        step1 = steps.get("step1_copywriting", {})
        publish_title = str(publish_step.get("publish_title") or step1.get("generated_title") or "").strip()
        publish_tags = publish_step.get("publish_tags", [])
        if not isinstance(publish_tags, list):
            publish_tags = []

        if refresh_final_video_meta:
            final_video_meta = self._ensure_final_video_meta(
                project_name,
                publish_step,
                final_video_path,
                str(project.get("user_id") or ""),
            )
        else:
            # Administrator work browsing is a strictly read-only view. Reuse
            # the normal summary calculation without probing media or writing
            # a missing duration back into the project step cache.
            cached_final_video_meta = publish_step.get("final_video_meta")
            final_video_meta = (
                cached_final_video_meta
                if isinstance(cached_final_video_meta, dict)
                else None
            )
        try:
            final_video_duration_seconds = (
                float(final_video_meta["duration_seconds"])
                if final_video_meta and final_video_meta.get("duration_seconds") is not None
                else None
            )
        except (TypeError, ValueError):
            final_video_duration_seconds = None

        return {
            "project_id": str(project.get("project_id") or ""),
            "project_name": project_name,
            "created_at": str(project.get("created_at", "")),
            "updated_at": str(project.get("last_updated", "")),
            "completed_steps": completed_steps,
            "total_steps": total_steps,
            "status_label": status_label,
            "current_step": current_step,
            "step_statuses": step_statuses,
            "has_cover": bool(cover_path),
            "has_final_video": bool(final_video_path),
            "final_video_duration_seconds": final_video_duration_seconds,
            "publish_title": publish_title,
            "publish_tags": publish_tags,
            "publish_results": publish_results_map if has_publish_results else {},
            "project_status": str(project.get("project_status") or "active"),
            "batch_running": bool(project.get("batch_running", False)),
            "batch_context": batch_context,
        }

    def _ensure_final_video_meta(
        self,
        project_name: str,
        publish_step: dict,
        final_video_path: str,
        user_id: Optional[str] = None,
    ) -> Optional[dict]:
        """summary 兜底：读取或补齐 step8_publish.final_video_meta 缓存。

        缓存键：path + size_bytes + mtime_ns。任一对不上即视为失效，重新 ffprobe。
        探测失败时写"负缓存"（duration_seconds=None, probe_failed=True），下次
        stat 一致就不再重试，避免坏视频每次列表都拖 5 秒；文件被替换后 stat
        变化自然失效，触发重新探测。
        """
        if not final_video_path:
            return None
        video_path = Path(final_video_path)
        try:
            stat_result = video_path.stat()
        except OSError:
            return None
        size_bytes = int(stat_result.st_size)
        mtime_ns = int(stat_result.st_mtime_ns)

        cached = publish_step.get("final_video_meta") if isinstance(publish_step, dict) else None
        if self._final_video_meta_stat_matches(cached, video_path, size_bytes, mtime_ns):
            return cached if isinstance(cached, dict) else None

        duration_seconds = self._probe_video_duration(str(video_path))
        meta = self._build_final_video_meta(video_path, size_bytes, mtime_ns, duration_seconds)
        if duration_seconds is None:
            print(f"[project_service] final_video_meta probe failed (summary): {video_path}")
        self._save_step_meta_cache(project_name, "step8_publish", {"final_video_meta": meta}, user_id)
        return meta

    @staticmethod
    def _final_video_meta_stat_matches(
        cached: Any,
        path: Path,
        size_bytes: int,
        mtime_ns: int,
    ) -> bool:
        """缓存的 path/size/mtime 都对得上，无论成功还是负缓存都视为命中。"""
        if not isinstance(cached, dict):
            return False
        return (
            str(cached.get("path") or "") == str(path)
            and cached.get("size_bytes") == size_bytes
            and cached.get("mtime_ns") == mtime_ns
        )

    def _build_final_video_meta(
        self,
        path: Path,
        size_bytes: int,
        mtime_ns: int,
        duration_seconds: Optional[float],
    ) -> dict:
        meta: dict[str, Any] = {
            "path": str(path),
            "size_bytes": size_bytes,
            "mtime_ns": mtime_ns,
            "probed_at": self._now(),
        }
        if duration_seconds is None or duration_seconds <= 0:
            meta["duration_seconds"] = None
            meta["probe_failed"] = True
        else:
            meta["duration_seconds"] = float(duration_seconds)
        return meta

    def _maybe_refresh_final_video_meta(
        self,
        project_name: str,
        step_key: str,
        updates: dict,
        user_id: Optional[str] = None,
    ) -> None:
        """update_step 写完后的主路径 hook：白名单字段命中时主动 probe 写库。

        Why: 让 summary 路径只读缓存、不背 probe 压力；老项目/导入项目/漏网情况
        仍由 _ensure_final_video_meta 兜底。

        触发字段只作为"该项目当前有视频变更"的信号；真正缓存的路径由
        _resolve_project_final_video_path 重新计算，避免在多步骤并存时把缓存
        指向非最终视频。
        """
        fields = _FINAL_VIDEO_PATH_FIELDS_BY_STEP.get(step_key)
        if not fields:
            return
        triggered = False
        for field in fields:
            if field not in updates:
                continue
            candidate = str(updates.get(field) or "").strip()
            if candidate and self._is_project_owned_file(project_name, user_id, candidate):
                triggered = True
                break
        if not triggered:
            return
        state = self._fetch_project_state(project_name, user_id)
        if not state:
            return
        actual_final = self._resolve_project_final_video_path(project_name, state.get("steps", {}), user_id)
        if not actual_final or not Path(actual_final).is_file():
            return
        self._refresh_final_video_meta(project_name, actual_final, user_id)

    def _refresh_final_video_meta(self, project_name: str, video_path: str, user_id: Optional[str] = None) -> None:
        """主动 probe 视频时长，命中已缓存（成功或负缓存）则跳过，否则写入 step8_publish.final_video_meta。

        失败时写负缓存（duration_seconds=None, probe_failed=True），同时 print 一行 warning。
        """
        path = Path(video_path)
        try:
            stat_result = path.stat()
        except OSError:
            return
        size_bytes = int(stat_result.st_size)
        mtime_ns = int(stat_result.st_mtime_ns)

        current_step8 = self._fetch_project_step(project_name, "step8_publish", user_id) or {}
        cached = current_step8.get("final_video_meta") if isinstance(current_step8, dict) else None
        if self._final_video_meta_stat_matches(cached, path, size_bytes, mtime_ns):
            return

        duration = self._probe_video_duration(str(path))
        if duration is None:
            print(f"[project_service] final_video_meta probe failed (hook): {path}")
        meta = self._build_final_video_meta(path, size_bytes, mtime_ns, duration)
        self._save_step_meta_cache(project_name, "step8_publish", {"final_video_meta": meta}, user_id)

    @staticmethod
    def _probe_video_duration(video_path: str) -> Optional[float]:
        """调用 ffprobe 获取视频时长；超时或任何异常都返回 None，不写缓存。

        Why: summary 接口对每个项目都会走这里，必须有硬上限防止单个坏文件
        卡住 /project/summary（连带卡住作品管理 + 首页近期作品）。
        不复用 silence_trimmer.get_video_duration —— 那条工具被智剪长任务调用，
        加短超时会误杀大素材。
        """
        try:
            ffprobe = resolve_ffprobe_path()
        except Exception:
            return None
        command = [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video_path,
        ]
        try:
            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=_SUMMARY_FFPROBE_TIMEOUT_SECONDS,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        except Exception:
            return None
        if result.returncode != 0:
            return None
        try:
            duration = float((result.stdout or "").strip())
        except ValueError:
            return None
        if duration <= 0:
            return None
        return duration

    @staticmethod
    def probe_media_duration(media_path: str) -> Optional[float]:
        """Probe audio or video duration with the service's bounded ffprobe path."""

        return ProjectService._probe_video_duration(media_path)

    def _save_step_meta_cache(
        self,
        project_name: str,
        step_key: str,
        meta_patch: dict,
        user_id: Optional[str] = None,
    ) -> None:
        """直接合并写入 project_steps.payload_json 的元数据缓存字段。

        不修改 projects.updated_at（不打扰列表排序），不改 completed/status/error_message。
        """
        if step_key not in _STEP_KEYS or not meta_patch:
            return
        project = self._fetch_project_record(project_name, user_id)
        if project is None:
            return
        resolved_user_id = self._resolve_user_id(project["user_id"])
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._assert_batch_write_allowed(
                    conn,
                    self._normalize_project_name(project_name),
                    resolved_user_id,
                )
            except ProjectBatchLockedError:
                # Summary GETs may discover a missing duration cache while a
                # batch task owns the project. Keep that read available and
                # let the owning handler (or a later unlocked read) persist it.
                return
            row = conn.execute(
                "SELECT payload_json FROM project_steps WHERE project_id = ? AND step_key = ?",
                (str(project["id"]), step_key),
            ).fetchone()
            if row is None:
                return
            try:
                payload = json.loads(str(row["payload_json"] or "{}"))
            except json.JSONDecodeError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            payload.update(meta_patch)
            conn.execute(
                "UPDATE project_steps SET payload_json = ? WHERE project_id = ? AND step_key = ?",
                (
                    json.dumps(payload, ensure_ascii=False),
                    str(project["id"]),
                    step_key,
                ),
            )

    def _is_project_owned_file(self, project_name: str, user_id: Optional[str], path_value: str) -> bool:
        try:
            candidate = Path(str(path_value or "")).resolve()
            if not candidate.exists() or not candidate.is_file():
                return False
            resolved_user_id = self._resolve_user_id(user_id)
            if resolved_user_id == DEFAULT_USER_ID:
                return True
            candidate.relative_to(self._project_dir(project_name, resolved_user_id).resolve())
            return True
        except (OSError, ValueError):
            return False

    def _resolve_project_cover_path(self, project_name: str, steps: dict, user_id: Optional[str] = None) -> str:
        """从步骤数据和文件系统中查找封面路径"""
        publish_step = steps.get("step8_publish", {})
        for key in ("cover_image_path",):
            candidate = str(publish_step.get(key, "")).strip()
            if candidate and self._is_project_owned_file(project_name, user_id, candidate):
                return candidate
        for output_index in (6, 7):
            try:
                cover_dir = self.get_output_dir(project_name, output_index, user_id)
                preferred_names = (
                    "cover_final",
                    "cover_preview",
                    "custom_cover",
                    "cover_clean_first_frame",
                )
                for stem in preferred_names:
                    for suffix in (".jpg", ".jpeg", ".png", ".webp"):
                        candidate = cover_dir / f"{stem}{suffix}"
                        if candidate.exists():
                            return str(candidate)
                image_files = sorted(
                    (
                        path
                        for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp")
                        for path in cover_dir.glob(ext)
                    ),
                    key=lambda path: path.stat().st_mtime,
                    reverse=True,
                )
                if image_files:
                    return str(image_files[0])
            except (ValueError, OSError):
                pass
        for key in ("preview_path", "custom_cover_path", "publish_last_cover_path"):
            candidate = str(publish_step.get(key, "")).strip()
            if candidate and self._is_project_owned_file(project_name, user_id, candidate):
                return candidate
        return ""

    def _resolve_project_final_video_path(self, project_name: str, steps: dict, user_id: Optional[str] = None) -> str:
        """从步骤数据中逐级回退查找最终视频路径"""
        publish_step = steps.get("step8_publish", {})
        publish_video_source_mode = str(publish_step.get("publish_video_source_mode") or "").strip()
        publish_uses_custom_video = (
            publish_video_source_mode == "custom_upload"
            or bool(publish_step.get("publish_use_custom_video"))
        )
        if publish_uses_custom_video:
            for path_key in ("publish_selected_video_path", "publish_custom_video_path"):
                candidate = str(publish_step.get(path_key, "")).strip()
                if candidate and self._is_project_owned_file(project_name, user_id, candidate):
                    return candidate
            try:
                output_dir = self.get_output_dir(project_name, 7, user_id)
                custom_files = sorted(
                    output_dir.glob("publish_custom_video.*"),
                    key=lambda path: path.stat().st_mtime,
                    reverse=True,
                )
                if custom_files:
                    return str(custom_files[0])
            except (ValueError, OSError):
                pass

        # 顺序说明：当前主线最新成片优先（封面 finalize 写的 project_video_path），
        # publish_selected_video_path 次之。后者可能是用户上传的自定义发布视频，或开始
        # 发布前的快照；放后面避免重做封面后作品列表时长仍指向旧视频。
        video_candidates = [
            ("step7_cover", 6, "project_video_path"),
            ("step8_publish", 6, "project_video_path"),
            ("step8_publish", 7, "publish_selected_video_path"),
            ("step6_bgm", 5, "project_video_path"),
            ("step5_subtitle", 4, "project_video_path"),
            ("step4_smart_edit", 3, "project_video_path"),
            ("step3_metahuman", 2, "project_video_path"),
        ]
        for step_key, output_index, path_key in video_candidates:
            step_data = steps.get(step_key, {})
            step_status = str(step_data.get("status") or "").strip().lower()
            if step_status in {"pending", "queued", "processing", "running", "generating"}:
                # Long-running video tasks often write directly into their
                # project output directory. Do not expose that partial MP4 as
                # the current work preview before the step reaches a terminal
                # success state.
                continue
            if step_key == "step3_metahuman" and not (
                bool(step_data.get("completed"))
                and step_status == "completed"
            ):
                # Failed/abandoned old generations sometimes retain a path to
                # a syntactically valid but truncated file. Never expose either
                # the explicit path or legacy directory fallback until success.
                continue
            candidate = str(step_data.get(path_key, "")).strip()
            if (
                candidate
                and self._is_project_owned_file(project_name, user_id, candidate)
                and (
                    step_key != "step3_metahuman"
                    or self._is_publishable_video_candidate(
                        Path(candidate),
                        probe=True,
                    )
                )
            ):
                return candidate
            try:
                output_dir = self.get_output_dir(project_name, output_index, user_id)
                fallback_files = (
                    [output_dir / "metahuman_video_bg.mp4", output_dir / "metahuman_video.mp4"]
                    if step_key == "step3_metahuman"
                    else list(output_dir.glob("*.mp4"))
                )
                mp4_files = sorted(
                    (
                        path
                        for path in fallback_files
                        if (
                            step_key != "step3_metahuman"
                            or self._is_publishable_video_candidate(path, probe=True)
                        )
                    ),
                    key=lambda path: path.stat().st_mtime,
                    reverse=True,
                )
                if mp4_files:
                    return str(mp4_files[0])
            except (ValueError, OSError):
                pass
        return ""

    def resolve_metahuman_video_path(
        self,
        project_name: str,
        user_id: Optional[str] = None,
    ) -> str:
        """Return only a completed, validated Step 3 result.

        Downstream steps must never fall back to an older MP4 while a new
        metahuman task is processing or after it failed.  New generations
        persist an explicit task-scoped path; fixed canonical names are kept
        only as a compatibility fallback for older completed projects.
        """

        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(project_name)
        project = self.get_project(project_name, resolved_user_id)
        step = (project.get("steps") or {}).get("step3_metahuman") or {}
        status = str(step.get("status") or "").strip().lower()
        if not bool(step.get("completed")) or status != "completed":
            return ""

        raw_path = str(step.get("project_video_path") or "").strip()
        if raw_path:
            candidate = Path(raw_path)
            if (
                self._is_project_owned_file(project_name, resolved_user_id, raw_path)
                and self._is_publishable_video_candidate(candidate, probe=True)
            ):
                return str(candidate)
            # A completed row with an explicit but invalid path is corrupt; do
            # not silently substitute a stale output from an older task.
            return ""

        output_dir = self.get_output_dir(project_name, 2, resolved_user_id)
        for filename in ("metahuman_video_bg.mp4", "metahuman_video.mp4"):
            candidate = output_dir / filename
            if self._is_publishable_video_candidate(candidate, probe=True):
                return str(candidate)
        return ""

    @classmethod
    def _is_publishable_video_candidate(cls, path: Path, *, probe: bool) -> bool:
        """Keep hidden/staged and corrupt MP4 files out of work previews."""

        try:
            if (
                not path.is_file()
                or path.suffix.lower() != ".mp4"
                or path.stat().st_size < 1024
                or ".tasks" in path.parts
                or ".partial" in path.name
            ):
                return False
        except OSError:
            return False
        return not probe or cls._probe_video_duration(str(path)) is not None

    def resolve_cover_path(self, name: str, user_id: Optional[str] = None) -> str:
        """公开方法：获取项目封面路径"""
        project_name = self._normalize_project_name(name)
        state = self._fetch_project_state(project_name, user_id)
        if not state:
            return ""
        return self._resolve_project_cover_path(project_name, state.get("steps", {}), user_id)

    def resolve_final_video_path(self, name: str, user_id: Optional[str] = None) -> str:
        """公开方法：获取项目最终视频路径"""
        project_name = self._normalize_project_name(name)
        state = self._fetch_project_state(project_name, user_id)
        if not state:
            return ""
        return self._resolve_project_final_video_path(project_name, state.get("steps", {}), user_id)

    def delete_project(self, name: str, user_id: Optional[str] = None) -> bool:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        deleted_task_ids: list[str] = []
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
            row = conn.execute(
                "SELECT id, project_dir, status FROM projects WHERE user_id = ? AND name = ?",
                (resolved_user_id, self._storage_project_name(project_name, resolved_user_id)),
            ).fetchone()
            if row is None:
                return False
            if str(row["status"] or "") == "batch_running":
                raise ProjectDeleteBlockedError(project_name, 1)
            project_id = str(row["id"])
            project_dir = Path(str(row["project_dir"]))
            storage_project_name = self._storage_project_name(project_name, resolved_user_id)
            task_project_names = sorted({project_name, storage_project_name})
            task_project_placeholders = ",".join("?" for _ in task_project_names)

            running_count = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) FROM async_tasks
                    WHERE user_id = ?
                      AND project_name IN ({task_project_placeholders})
                      AND status = 'running'
                    """,
                    (resolved_user_id, *task_project_names),
                ).fetchone()[0]
            )
            if running_count:
                raise ProjectDeleteBlockedError(project_name, running_count)

            now = datetime.now().isoformat()
            conn.execute(
                f"""
                UPDATE async_tasks
                SET status = 'cancelled',
                    message = ?,
                    error = ?,
                    finished_at = ?,
                    updated_at = ?
                WHERE user_id = ?
                  AND project_name IN ({task_project_placeholders})
                  AND status = 'pending'
                """,
                (
                    "项目已删除，待执行任务已取消",
                    "项目已删除，待执行任务已取消",
                    now,
                    now,
                    resolved_user_id,
                    *task_project_names,
                ),
            )

            deleted_task_ids = [
                str(task_row["task_id"])
                for task_row in conn.execute(
                    f"""
                    SELECT task_id FROM async_tasks
                    WHERE user_id = ?
                      AND project_name IN ({task_project_placeholders})
                      AND status IN ('completed', 'failed', 'cancelled')
                    """,
                    (resolved_user_id, *task_project_names),
                ).fetchall()
            ]
            for chunk in self._chunked(deleted_task_ids, 200):
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(f"DELETE FROM async_task_events WHERE task_id IN ({placeholders})", chunk)
                conn.execute(f"DELETE FROM async_tasks WHERE task_id IN ({placeholders})", chunk)

            conn.execute("DELETE FROM project_files WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM project_steps WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

        if project_dir.exists():
            shutil.rmtree(project_dir)
        self._delete_task_console_logs(deleted_task_ids)
        return True

    def set_project_status(self, name: str, status: str, user_id: Optional[str] = None) -> bool:
        """Set the project ownership lock used by the batch orchestrator."""

        resolved_status = str(status or "").strip().lower()
        if resolved_status not in {"active", "batch_running"}:
            raise ValueError(f"不支持的项目状态: {resolved_status}")
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        now = self._now()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(
                conn,
                project_name,
                resolved_user_id,
                require_status_change=True,
            )
            if resolved_status == "batch_running":
                assert_no_active_project_write_lease(conn, resolved_user_id, project_name)
            cursor = conn.execute(
                """
                UPDATE projects
                SET status = ?, updated_at = ?
                WHERE user_id = ? AND name = ? AND status != 'deleted'
                """,
                (
                    resolved_status,
                    now,
                    resolved_user_id,
                    self._storage_project_name(project_name, resolved_user_id),
                ),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _chunked(values: list[str], size: int) -> list[list[str]]:
        return [values[index : index + size] for index in range(0, len(values), size)]

    @staticmethod
    def _safe_task_log_segment(task_id: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(task_id or "")).strip("._-")
        return safe[:80] or "unknown_task"

    def _delete_task_console_logs(self, task_ids: list[str]) -> None:
        tasks_dir = get_data_dir() / "logs" / "task_events" / "tasks"
        for task_id in task_ids:
            path = tasks_dir / f"{self._safe_task_log_segment(task_id)}.log"
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue

    def get_package_import_temp_dir(self) -> Path:
        return self._package_temp_root() / "project_imports"

    def get_package_export_temp_dir(self, user_id: Optional[str] = None) -> Path:
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id == DEFAULT_USER_ID:
            return self._package_temp_dir
        return self._package_temp_dir / self._safe_user_segment(resolved_user_id)

    def export_project_package(self, name: str, user_id: Optional[str] = None) -> Path:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        state = self._fetch_project_state(project_name, resolved_user_id)
        project = self._fetch_project_record(project_name, resolved_user_id)
        if not state or project is None:
            raise ValueError(f"项目不存在: {project_name}")

        project_dir = Path(str(project["project_dir"]))
        if not project_dir.exists():
            raise FileNotFoundError(f"项目目录不存在: {project_dir}")

        package_dir = self.get_package_export_temp_dir(resolved_user_id)
        package_dir.mkdir(parents=True, exist_ok=True)
        package_path = package_dir / f"{self._safe_package_name(project_name)}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.kbproj"
        project_files = self._list_project_files(str(project["id"]))
        file_entries: list[dict[str, Any]] = []
        external_assets = self._collect_external_assets(state, project_files, project_dir)

        # Project packages are dominated by already-compressed media files.
        # Storing entries avoids long CPU-heavy recompression and makes
        # multi-GB exports much less likely to time out or fail.
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for path in sorted((item for item in project_dir.rglob("*") if item.is_file()), key=lambda item: str(item.relative_to(project_dir))):
                rel_path = path.relative_to(project_dir).as_posix()
                archive.write(path, f"project/{rel_path}")
                file_entries.append(
                    {
                        "scope": "project",
                        "path": f"project/{rel_path}",
                        "relativePath": rel_path,
                        "size": path.stat().st_size,
                        "sha256": self._sha256_file(path),
                    }
                )

            external_manifest: dict[str, dict[str, Any]] = {}
            for source_path in external_assets:
                asset_key = uuid.uuid5(uuid.NAMESPACE_URL, str(source_path.resolve())).hex[:12]
                arcname = f"external_assets/{asset_key}/{source_path.name}"
                archive.write(source_path, arcname)
                external_manifest[str(source_path)] = {
                    "archivePath": arcname,
                    "fileName": source_path.name,
                    "size": source_path.stat().st_size,
                    "sha256": self._sha256_file(source_path),
                }
                file_entries.append(
                    {
                        "scope": "external",
                        "path": arcname,
                        "sourcePath": str(source_path),
                        "size": source_path.stat().st_size,
                        "sha256": external_manifest[str(source_path)]["sha256"],
                    }
                )

            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schema": "kb-ai-project-package",
                        "version": 1,
                        "exportedAt": self._now(),
                        "project": {
                            "name": project_name,
                            "createdAt": str(project["created_at"]),
                            "updatedAt": str(project["updated_at"]),
                            "projectDir": str(project_dir),
                            "state": state,
                            "files": project_files,
                            "externalAssets": external_manifest,
                        },
                        "files": file_entries,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        return package_path

    def import_project_package(self, package_path: Path, user_id: Optional[str] = None) -> dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        source_path = Path(package_path)
        if not source_path.exists():
            raise FileNotFoundError("项目包不存在")

        with zipfile.ZipFile(source_path, "r") as archive:
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            except KeyError as exc:
                raise ValueError("项目包缺少 manifest.json") from exc
            except json.JSONDecodeError as exc:
                raise ValueError("项目包 manifest.json 格式不正确") from exc

            if manifest.get("schema") != "kb-ai-project-package":
                raise ValueError("项目包类型不正确")

            project_payload = manifest.get("project")
            if not isinstance(project_payload, dict):
                raise ValueError("项目包缺少项目数据")

            source_name = self._safe_import_project_name(str(project_payload.get("name") or "导入项目"))
            target_name = self._make_unique_project_name(source_name, resolved_user_id)
            self.create_project(target_name, resolved_user_id)
            target_project = self._fetch_project_record(target_name, resolved_user_id)
            if target_project is None:
                raise ValueError("导入项目创建失败")

            target_dir = Path(str(target_project["project_dir"]))
            self._ensure_project_dirs(target_name, resolved_user_id)
            self._extract_archive_directory(archive, "project/", target_dir)

            old_project_dir = str(project_payload.get("projectDir") or "").strip()
            path_map: dict[str, str] = {}
            if old_project_dir:
                path_map[old_project_dir] = str(target_dir)
                path_map[old_project_dir.replace("\\", "/")] = str(target_dir).replace("\\", "/")

            external_assets = project_payload.get("externalAssets")
            if isinstance(external_assets, dict):
                external_target_dir = target_dir / "_imported_assets"
                for original_path, asset in external_assets.items():
                    if not isinstance(asset, dict):
                        continue
                    arcname = str(asset.get("archivePath") or "").replace("\\", "/")
                    if not self._is_safe_archive_member(arcname) or not arcname.startswith("external_assets/"):
                        continue
                    try:
                        info = archive.getinfo(arcname)
                    except KeyError:
                        continue
                    asset_key = Path(arcname).parent.name
                    target_path = external_target_dir / f"{asset_key}_{Path(arcname).name}"
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, target_path.open("wb") as target:
                        shutil.copyfileobj(source, target)
                    path_map[str(original_path)] = str(target_path)
                    path_map[str(original_path).replace("\\", "/")] = str(target_path).replace("\\", "/")

            state = project_payload.get("state")
            steps = state.get("steps") if isinstance(state, dict) else {}
            if not isinstance(steps, dict):
                steps = {}
            now = self._now()
            with get_connection() as conn:
                conn.execute("DELETE FROM project_files WHERE project_id = ?", (str(target_project["id"]),))
                for step_key in _STEP_KEYS:
                    step_payload = dict(steps.get(step_key) or {})
                    step_payload = self._remap_imported_project_value(step_payload, path_map, source_name, target_name)
                    completed = bool(step_payload.get("completed", False))
                    status = str(step_payload.get("status") or ("completed" if completed else "pending")).strip() or "pending"
                    error_message = str(step_payload.get("error_message") or step_payload.get("error") or "").strip()
                    step_payload["completed"] = completed
                    step_payload["status"] = status
                    if error_message:
                        step_payload["error_message"] = error_message
                    else:
                        step_payload.pop("error_message", None)
                    conn.execute(
                        """
                        UPDATE project_steps
                        SET user_id = ?, completed = ?, status = ?, error_message = ?, payload_json = ?, updated_at = ?
                        WHERE project_id = ? AND step_key = ?
                        """,
                        (
                            resolved_user_id,
                            int(completed),
                            status,
                            error_message,
                            json.dumps(step_payload, ensure_ascii=False),
                            now,
                            str(target_project["id"]),
                            step_key,
                        ),
                    )

                files = project_payload.get("files")
                if isinstance(files, list):
                    for item in files:
                        if not isinstance(item, dict):
                            continue
                        file_path = str(item.get("file_path") or "").strip()
                        remapped_path = self._remap_imported_project_value(file_path, path_map, source_name, target_name)
                        conn.execute(
                            """
                            INSERT INTO project_files (id, project_id, user_id, step_key, file_type, file_path, original_name, mime_type, size_bytes, metadata_json, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                self._new_id("file"),
                                str(target_project["id"]),
                                resolved_user_id,
                                str(item.get("step_key") or ""),
                                str(item.get("file_type") or ""),
                                str(remapped_path or ""),
                                str(item.get("original_name") or ""),
                                str(item.get("mime_type") or ""),
                                int(item.get("size_bytes") or 0),
                                json.dumps(item.get("metadata") if isinstance(item.get("metadata"), dict) else {}, ensure_ascii=False),
                                str(item.get("created_at") or now),
                                now,
                            ),
                        )

                conn.execute(
                    """
                    UPDATE projects
                    SET updated_at = ?, last_opened_at = ?, project_dir = ?
                    WHERE id = ?
                    """,
                    (now, now, str(target_dir), str(target_project["id"])),
                )

        return {
            "success": True,
            "message": f"已导入项目「{target_name}」",
            "project_name": target_name,
            "source_project_name": source_name,
            "project": self.get_project(target_name, resolved_user_id),
        }

    def update_step(
        self,
        name: str,
        step_key: str,
        updates: dict,
        user_id: Optional[str] = None,
        *,
        protect_managed_topic_task: bool = True,
    ) -> dict:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        if step_key not in _STEP_KEYS:
            raise ValueError(f"未知步骤: {step_key}")

        if resolved_user_id == DEFAULT_USER_ID:
            self._migrate_single_legacy_project(project_name)
        if self._fetch_project_step(project_name, step_key, resolved_user_id) is None:
            self.create_project(project_name, resolved_user_id)

        now = self._now()
        resolved_updates = dict(updates or {})
        expected_metahuman_task_id = str(
            resolved_updates.pop("expected_task_id", "") or ""
        ).strip()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
            project = conn.execute(
                "SELECT id FROM projects WHERE user_id = ? AND name = ?",
                (resolved_user_id, self._storage_project_name(project_name, resolved_user_id)),
            ).fetchone()
            if project is None:
                raise ValueError(f"项目不存在: {project_name}")
            conn.execute(
                """
                INSERT OR IGNORE INTO project_steps (id, project_id, user_id, step_key, completed, status, error_message, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._new_id("step"),
                    str(project["id"]),
                    resolved_user_id,
                    step_key,
                    0,
                    "pending",
                    "",
                    json.dumps({"completed": False, "status": "pending"}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT completed, status, error_message, payload_json
                FROM project_steps
                WHERE project_id = ? AND step_key = ?
                """,
                (str(project["id"]), step_key),
            ).fetchone()
            if row is None:
                raise ValueError(f"项目步骤不存在: {project_name}/{step_key}")
            current = self._decode_step_row(row)
            metahuman_generation_token = self._assert_ordinary_step_write_not_owned_by_active_task(
                conn,
                project_name=project_name,
                user_id=resolved_user_id,
                step_key=step_key,
                current=current,
                expected_task_id=expected_metahuman_task_id,
            )
            if metahuman_generation_token:
                # A successful ordinary save may change Step3 settings/result
                # state, but it cannot erase the server-issued generation
                # token. Only the next atomic task submission can replace it.
                resolved_updates["task_id"] = metahuman_generation_token
            if protect_managed_topic_task and step_key == "step1_copywriting":
                resolved_updates = self._protect_managed_topic_task(
                    dict(current),
                    resolved_updates,
                )

            # Build the merge from the row read inside this same write
            # transaction. Besides the active-task fence, this prevents a stale
            # pre-transaction snapshot from overwriting a just-finished worker.
            payload = dict(current)
            payload.pop("completed", None)
            payload.update(resolved_updates)
            completed = bool(payload.get("completed", False))
            status = str(
                payload.get("status") or ("completed" if completed else "pending")
            ).strip() or "pending"
            error_message = str(
                payload.get("error_message") or payload.get("error") or ""
            ).strip()
            payload["completed"] = completed
            payload["status"] = status
            if error_message:
                payload["error_message"] = error_message
            else:
                payload.pop("error_message", None)
            conn.execute(
                """
                UPDATE project_steps
                SET user_id = ?, completed = ?, status = ?, error_message = ?, payload_json = ?, updated_at = ?
                WHERE project_id = ? AND step_key = ?
                """,
                (
                    resolved_user_id,
                    int(completed),
                    status,
                    error_message,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                    str(project["id"]),
                    step_key,
                ),
            )
            conn.execute(
                """
                UPDATE projects
                SET updated_at = ?, last_opened_at = ?
                WHERE id = ?
                """,
                (now, now, str(project["id"])),
            )
        try:
            self._maybe_refresh_final_video_meta(
                project_name,
                step_key,
                resolved_updates,
                resolved_user_id,
            )
        except Exception as exc:
            print(f"[project_service] final_video_meta hook error: {exc}")
        return self.get_project(project_name, resolved_user_id)

    def update_existing_step_in_transaction(
        self,
        conn,
        name: str,
        step_key: str,
        updates: dict,
        user_id: Optional[str] = None,
        *,
        protect_managed_topic_task: bool = True,
    ) -> None:
        """Update an existing project step using the caller's DB transaction.

        This intentionally does not create projects, commit, or run filesystem
        hooks.  It is used when publishing a durable async task id and the
        matching project processing state must be one atomic SQLite commit.
        """

        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        if step_key not in _STEP_KEYS:
            raise ValueError(f"未知步骤: {step_key}")

        self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
        row = conn.execute(
            """
            SELECT
                p.id AS project_id,
                s.completed,
                s.status,
                s.error_message,
                s.payload_json
            FROM projects p
            JOIN project_steps s ON s.project_id = p.id
            WHERE p.user_id = ? AND p.name = ? AND s.step_key = ?
            """,
            (
                resolved_user_id,
                self._storage_project_name(project_name, resolved_user_id),
                step_key,
            ),
        ).fetchone()
        if row is None:
            raise ValueError(f"项目不存在或步骤未初始化: {project_name}/{step_key}")

        current = self._decode_step_row(row)
        resolved_updates = dict(updates or {})
        if protect_managed_topic_task and step_key == "step1_copywriting":
            resolved_updates = self._protect_managed_topic_task(
                dict(current or {}),
                resolved_updates,
            )

        payload = dict(current or {})
        payload.pop("completed", None)
        payload.update(resolved_updates)
        completed = bool(payload.get("completed", False))
        status = str(
            payload.get("status") or ("completed" if completed else "pending")
        ).strip() or "pending"
        error_message = str(
            payload.get("error_message") or payload.get("error") or ""
        ).strip()
        payload["completed"] = completed
        payload["status"] = status
        if error_message:
            payload["error_message"] = error_message
        else:
            payload.pop("error_message", None)

        now = self._now()
        conn.execute(
            """
            UPDATE project_steps
            SET user_id = ?, completed = ?, status = ?, error_message = ?,
                payload_json = ?, updated_at = ?
            WHERE project_id = ? AND step_key = ?
            """,
            (
                resolved_user_id,
                int(completed),
                status,
                error_message,
                json.dumps(payload, ensure_ascii=False),
                now,
                str(row["project_id"]),
                step_key,
            ),
        )
        conn.execute(
            """
            UPDATE projects
            SET updated_at = ?, last_opened_at = ?
            WHERE id = ?
            """,
            (now, now, str(row["project_id"])),
        )

    @staticmethod
    def _protect_managed_topic_task(
        current: dict[str, Any],
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Keep a server-owned topic generation lease out of stale UI saves.

        A PC tab opened before a mobile task starts has no task/token fields.
        Its later full topic snapshot must not clear the active lease or restore
        an older topic/final copy. Modern clients that round-trip the exact
        flat task/token pair are allowed to save normally.
        """

        lease: tuple[str, str] | None = None
        for task_field, token_field in (
            ("topic_ideas_task_id", "topic_ideas_generation_token"),
            ("topic_copy_task_id", "topic_copy_generation_token"),
        ):
            task_id = str(current.get(task_field) or "").strip()
            token = str(current.get(token_field) or "").strip()
            if task_id and token:
                lease = (task_id, token)
                incoming_task = str(updates.get(task_field) or "").strip()
                incoming_token = str(updates.get(token_field) or "").strip()
                if incoming_task == task_id and incoming_token == token:
                    return updates
                break
        if lease is None:
            return updates

        protected_exact = {
            "method",
            "topic",
            "selected_topic_idea",
            "final_copy_source",
            "final_copy_text",
            "original_text",
            "rewrite_text",
            "platform",
            "extract_status",
            "rewrite_status",
            "status",
            "completed",
            "mobile_active_task",
            "mobile_task_error",
            "error_message",
        }
        protected_keys = protected_exact | {
            key
            for key in set(current) | set(updates)
            if key.startswith("topic_")
        }
        merged = dict(updates)
        for key in protected_keys:
            if key in current:
                merged[key] = current[key]
            else:
                merged.pop(key, None)
        return merged

    def compare_and_update_step(
        self,
        name: str,
        step_key: str,
        *,
        expected_fields: dict[str, Any],
        updates: dict[str, Any],
        user_id: Optional[str] = None,
        reconcile_task_id: str = "",
        allowed_existing_task_statuses: tuple[str, ...] = (),
        allow_missing_reconcile_task: bool = False,
        reconcile_worker_id: str = "",
        reconcile_attempts: Optional[int] = None,
        reconcile_fair_claim_started_at: str = "",
        before_step_update: Optional[Callable[[], None]] = None,
    ) -> tuple[bool, dict]:
        """Atomically merge a step update only when its generation token still matches.

        ``reconcile_task_id`` is checked in the same ``BEGIN IMMEDIATE``
        transaction as the step comparison. A missing task fails closed unless
        the caller explicitly opts into stale-task cleanup. An existing task is
        eligible only when its status is explicitly allowed and its
        user/project/step ownership matches this update.
        """

        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        if step_key not in _STEP_KEYS:
            raise ValueError(f"未知步骤: {step_key}")
        if not isinstance(expected_fields, dict) or not expected_fields:
            raise ValueError("expected_fields 不能为空")

        updated = False
        now = self._now()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(conn, project_name, resolved_user_id)
            row = conn.execute(
                """
                SELECT
                    p.id AS project_id,
                    s.completed,
                    s.status,
                    s.error_message,
                    s.payload_json
                FROM projects p
                JOIN project_steps s ON s.project_id = p.id
                WHERE p.user_id = ? AND p.name = ? AND s.step_key = ?
                """,
                (
                    resolved_user_id,
                    self._storage_project_name(project_name, resolved_user_id),
                    step_key,
                ),
            ).fetchone()
            if row is not None:
                resolved_task_id = str(reconcile_task_id or "").strip()
                # A reconciliation token is an ownership fence, not merely an
                # optional status hint.  When one is supplied, a missing task
                # row is stale and must fail closed; otherwise a deleted or
                # never-persisted task could still mutate the project step.
                task_allows_update = not bool(resolved_task_id)
                if resolved_task_id:
                    task_row = conn.execute(
                        """
                        SELECT status, worker_id, attempts, fair_claim_started_at
                        FROM async_tasks
                        WHERE task_id = ?
                          AND user_id = ?
                          AND project_name = ?
                          AND step_key = ?
                        LIMIT 1
                        """,
                        (
                            resolved_task_id,
                            resolved_user_id,
                            project_name,
                            step_key,
                        ),
                    ).fetchone()
                    if task_row is not None:
                        allowed_statuses = {
                            str(status or "").strip().lower()
                            for status in allowed_existing_task_statuses
                            if str(status or "").strip()
                        }
                        task_allows_update = (
                            str(task_row["status"] or "").strip().lower() in allowed_statuses
                        )
                        resolved_worker_id = str(reconcile_worker_id or "").strip()
                        resolved_fair_claim_started_at = str(
                            reconcile_fair_claim_started_at or ""
                        ).strip()
                        if resolved_worker_id:
                            task_allows_update = task_allows_update and (
                                str(task_row["worker_id"] or "") == resolved_worker_id
                            )
                        if reconcile_attempts is not None:
                            task_allows_update = task_allows_update and (
                                int(task_row["attempts"] or 0)
                                == int(reconcile_attempts)
                            )
                        if resolved_fair_claim_started_at:
                            task_allows_update = task_allows_update and (
                                str(task_row["fair_claim_started_at"] or "")
                                == resolved_fair_claim_started_at
                            )
                    elif allow_missing_reconcile_task:
                        # Explicit stale-task cleanup endpoints may treat an
                        # already-deleted task row as terminal.  Ordinary task
                        # finalizers remain fail-closed by default.
                        task_allows_update = True

                current = self._decode_step_row(row)
                expected_matches = all(
                    current.get(field_name) == expected_value
                    for field_name, expected_value in expected_fields.items()
                )
                if task_allows_update and expected_matches:
                    # Used by media-producing tasks to atomically publish a
                    # validated, generation-scoped file only after both the
                    # durable claim and project task token have been fenced.
                    # The destination must be unique to the generation so a
                    # rare SQLite rollback can leave only an unreachable
                    # orphan, never overwrite a previous canonical result.
                    if before_step_update is not None:
                        before_step_update()
                    payload = dict(current)
                    payload.update(updates or {})
                    completed = bool(payload.get("completed", False))
                    status = str(
                        payload.get("status") or ("completed" if completed else "pending")
                    ).strip() or "pending"
                    error_message = str(
                        payload.get("error_message") or payload.get("error") or ""
                    ).strip()
                    payload["completed"] = completed
                    payload["status"] = status
                    if error_message:
                        payload["error_message"] = error_message
                    else:
                        payload.pop("error_message", None)

                    conn.execute(
                        """
                        UPDATE project_steps
                        SET user_id = ?, completed = ?, status = ?, error_message = ?,
                            payload_json = ?, updated_at = ?
                        WHERE project_id = ? AND step_key = ?
                        """,
                        (
                            resolved_user_id,
                            int(completed),
                            status,
                            error_message,
                            json.dumps(payload, ensure_ascii=False),
                            now,
                            str(row["project_id"]),
                            step_key,
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE projects
                        SET updated_at = ?, last_opened_at = ?
                        WHERE id = ?
                        """,
                        (now, now, str(row["project_id"])),
                    )
                    updated = True

        return updated, self.get_project(project_name, resolved_user_id)

    def get_progress(self, name: str, user_id: Optional[str] = None) -> dict:
        project_name = self._normalize_project_name(name)
        state = self.get_project(project_name, user_id)
        steps = state.get("steps", {})
        return {
            key: bool(steps.get(key, {}).get("completed", False))
            for key in _STEP_KEYS
        }

    def get_output_dir(
        self,
        name: str,
        step_index: int,
        user_id: Optional[str] = None,
        *,
        ensure: bool = True,
    ) -> Path:
        project_name = self._normalize_project_name(name)
        if step_index < 0 or step_index >= len(_STEP_DIRS):
            raise ValueError("step_index 超出范围")
        resolved_user_id = self._resolve_user_id(user_id)
        if ensure:
            self._ensure_project_dirs(project_name, resolved_user_id)
        return self._project_dir(project_name, resolved_user_id) / _STEP_DIRS[step_index]

    def _compose_step_payload(self, step_key: str, raw_steps: dict[str, dict[str, Any]]) -> dict[str, Any]:
        aliases = _STEP_KEY_ALIASES.get(step_key, [step_key])
        sources = [dict(raw_steps.get(alias, {})) for alias in aliases if isinstance(raw_steps.get(alias), dict)]
        if not sources:
            return {"completed": False, "status": "pending"}

        payload = dict(sources[0])
        if step_key == "step1_copywriting":
            for source in sources[1:]:
                for key, value in source.items():
                    payload.setdefault(key, value)
            completed = bool(any(source.get("completed", False) for source in sources))
            payload["completed"] = completed
            payload["status"] = (
                "completed"
                if completed
                else str(
                    next(
                        (
                            source.get("status")
                            for source in sources
                            if str(source.get("status", "")).strip() and str(source.get("status")) != "pending"
                        ),
                        payload.get("status") or "pending",
                    )
                ).strip()
                or "pending"
            )
        else:
            completed = bool(payload.get("completed", False))
            payload["completed"] = completed
            payload["status"] = str(payload.get("status") or ("completed" if completed else "pending")).strip() or "pending"

        return payload

    def upsert_project_file(
        self,
        project_name: str,
        step_key: str,
        file_type: str,
        file_path: str,
        *,
        original_name: str = "",
        mime_type: str = "",
        size_bytes: int = 0,
        metadata: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
    ) -> None:
        project = self._fetch_project_record(project_name, user_id)
        if project is None:
            raise ValueError(f"项目不存在: {project_name}")
        resolved_user_id = self._resolve_user_id(project["user_id"])
        now = self._now()
        file_path_str = str(file_path).strip()
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_batch_write_allowed(
                conn,
                self._normalize_project_name(project_name),
                resolved_user_id,
            )
            existing = conn.execute(
                """
                SELECT id
                FROM project_files
                WHERE project_id = ? AND step_key = ? AND file_type = ? AND file_path = ?
                """,
                (project["id"], step_key, file_type, file_path_str),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE project_files
                    SET user_id = ?, original_name = ?, mime_type = ?, size_bytes = ?, metadata_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        resolved_user_id,
                        original_name,
                        mime_type,
                        int(size_bytes or 0),
                        json.dumps(metadata or {}, ensure_ascii=False),
                        now,
                        str(existing["id"]),
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO project_files (id, project_id, user_id, step_key, file_type, file_path, original_name, mime_type, size_bytes, metadata_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._new_id("file"),
                        str(project["id"]),
                        resolved_user_id,
                        step_key,
                        file_type,
                        file_path_str,
                        original_name,
                        mime_type,
                        int(size_bytes or 0),
                        json.dumps(metadata or {}, ensure_ascii=False),
                        now,
                        now,
                    ),
                )

    # ---- 内部方法 ----

    def _list_project_files(self, project_id: str) -> list[dict[str, Any]]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT step_key, file_type, file_path, original_name, mime_type, size_bytes, metadata_json, created_at, updated_at
                FROM project_files
                WHERE project_id = ?
                ORDER BY datetime(updated_at) DESC, file_path ASC
                """,
                (project_id,),
            ).fetchall()
        files: list[dict[str, Any]] = []
        for row in rows:
            try:
                metadata = json.loads(str(row["metadata_json"] or "{}"))
            except json.JSONDecodeError:
                metadata = {}
            files.append(
                {
                    "step_key": str(row["step_key"] or ""),
                    "file_type": str(row["file_type"] or ""),
                    "file_path": str(row["file_path"] or ""),
                    "original_name": str(row["original_name"] or ""),
                    "mime_type": str(row["mime_type"] or ""),
                    "size_bytes": int(row["size_bytes"] or 0),
                    "metadata": metadata if isinstance(metadata, dict) else {},
                    "created_at": str(row["created_at"] or ""),
                    "updated_at": str(row["updated_at"] or ""),
                }
            )
        return files

    def _collect_external_assets(self, state: dict[str, Any], project_files: list[dict[str, Any]], project_dir: Path) -> list[Path]:
        candidates: set[Path] = set()
        for value in self._walk_string_values(state):
            path = self._existing_file_from_string(value)
            if path is not None and not self._path_is_within(path, project_dir):
                candidates.add(path)
        for item in project_files:
            path = self._existing_file_from_string(str(item.get("file_path") or ""))
            if path is not None and not self._path_is_within(path, project_dir):
                candidates.add(path)
        return sorted(candidates, key=lambda item: str(item))

    def _walk_string_values(self, value: Any) -> list[str]:
        if isinstance(value, dict):
            values: list[str] = []
            for item in value.values():
                values.extend(self._walk_string_values(item))
            return values
        if isinstance(value, list):
            values = []
            for item in value:
                values.extend(self._walk_string_values(item))
            return values
        if isinstance(value, str):
            return [value]
        return []

    @staticmethod
    def _existing_file_from_string(value: str) -> Path | None:
        raw = str(value or "").strip()
        if not raw or len(raw) > 500:
            return None
        if raw.startswith(("http://", "https://", "/api/", "data:")):
            return None
        try:
            path = Path(raw)
        except (OSError, ValueError):
            return None
        if not path.is_absolute() or not path.exists() or not path.is_file():
            return None
        return path

    @staticmethod
    def _path_is_within(path: Path, parent: Path) -> bool:
        try:
            path.resolve().relative_to(parent.resolve())
            return True
        except ValueError:
            return False

    @staticmethod
    def _sha256_file(path: Path) -> str:
        import hashlib

        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _safe_package_name(value: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in str(value or "").strip()).strip("-")
        return safe or "project"

    @staticmethod
    def _package_temp_root() -> Path:
        data_dir = get_data_dir()
        return data_dir.parent.parent / ".tmp"

    @staticmethod
    def _safe_import_project_name(value: str) -> str:
        forbidden = set('<>:"/\\|?*')
        safe = "".join("-" if ch in forbidden or ord(ch) < 32 else ch for ch in str(value or "").strip()).strip(" .-")
        return safe or "导入项目"

    def _make_unique_project_name(self, name: str, user_id: Optional[str] = None) -> str:
        base = self._normalize_project_name(name)
        candidate = base
        if self._fetch_project_record(candidate, user_id) is None:
            return candidate
        index = 2
        while True:
            candidate = f"{base} ({index})"
            if self._fetch_project_record(candidate, user_id) is None:
                return candidate
            index += 1

    def _extract_archive_directory(self, archive: zipfile.ZipFile, prefix: str, target_dir: Path) -> None:
        normalized_prefix = prefix.replace("\\", "/")
        target_root = target_dir.resolve()
        for info in archive.infolist():
            arcname = info.filename.replace("\\", "/")
            if info.is_dir() or not arcname.startswith(normalized_prefix):
                continue
            if not self._is_safe_archive_member(arcname):
                continue
            relative = arcname[len(normalized_prefix):]
            if not relative:
                continue
            target_path = (target_dir / Path(relative)).resolve()
            try:
                target_path.relative_to(target_root)
            except ValueError:
                continue
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target_path.open("wb") as target:
                shutil.copyfileobj(source, target)

    @staticmethod
    def _is_safe_archive_member(arcname: str) -> bool:
        normalized = str(arcname or "").replace("\\", "/")
        if not normalized:
            return False
        parts = Path(normalized).parts
        if normalized.startswith("/") or (parts and ":" in parts[0]):
            return False
        return ".." not in parts

    def _remap_imported_project_value(self, value: Any, path_map: dict[str, str], source_name: str, target_name: str) -> Any:
        if isinstance(value, dict):
            return {
                key: self._remap_imported_project_value(item, path_map, source_name, target_name)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._remap_imported_project_value(item, path_map, source_name, target_name) for item in value]
        if isinstance(value, str):
            remapped = value
            for old_path, new_path in sorted(path_map.items(), key=lambda item: len(item[0]), reverse=True):
                remapped = self._replace_path_prefix(remapped, old_path, new_path)
            if remapped == source_name:
                return target_name
            remapped = remapped.replace(f"/{source_name}/", f"/{target_name}/")
            remapped = remapped.replace(f"\\{source_name}\\", f"\\{target_name}\\")
            return remapped
        return value

    @staticmethod
    def _replace_path_prefix(value: str, old_path: str, new_path: str) -> str:
        if not old_path:
            return value
        if value == old_path:
            return new_path
        separators = ("\\", "/")
        for separator in separators:
            prefix = f"{old_path}{separator}"
            if value.startswith(prefix):
                return f"{new_path}{separator}{value[len(prefix):]}"
        return value

    def _migrate_project_file_step_keys(self) -> None:
        step_key_updates = {
            "step3_tts": "step2_tts",
            "step4_metahuman": "step3_metahuman",
            "step5_smart_edit": "step4_smart_edit",
            "step6_subtitle": "step5_subtitle",
            "step7_bgm": "step6_bgm",
            "step7_title": "step7_cover",
            "step8_title": "step7_cover",
            "step9_publish": "step8_publish",
        }
        now = self._now()
        with get_connection() as conn:
            for old_key, new_key in step_key_updates.items():
                conn.execute(
                    """
                    UPDATE project_files
                    SET step_key = ?, updated_at = ?
                    WHERE step_key = ?
                    """,
                    (new_key, now, old_key),
                )

    def _migrate_project_directories(self) -> None:
        if not self._dir.exists():
            return
        for project_dir in self._dir.iterdir():
            if not project_dir.is_dir():
                continue
            if project_dir.name == "_users":
                continue
            self._migrate_single_project_directories(project_dir)

    def _migrate_single_project_directories(self, project_dir: Path) -> None:
        moved_paths: dict[str, str] = {}
        for old_dir_name, new_dir_name in _LEGACY_STEP_DIR_MAP.items():
            old_dir = project_dir / old_dir_name
            if not old_dir.exists() or not old_dir.is_dir():
                continue
            new_dir = project_dir / new_dir_name
            new_dir.mkdir(parents=True, exist_ok=True)
            for child in list(old_dir.iterdir()):
                target = self._next_available_path(new_dir / child.name)
                shutil.move(str(child), str(target))
                moved_paths[str(child.resolve())] = str(target.resolve())
            try:
                old_dir.rmdir()
            except OSError:
                pass

        self._migrate_cover_files_to_cover_dir(project_dir, moved_paths)
        self._ensure_project_dirs(project_dir.name, DEFAULT_USER_ID)
        if moved_paths:
            self._rewrite_project_references(project_dir.name, moved_paths)

    def _migrate_cover_files_to_cover_dir(self, project_dir: Path, moved_paths: dict[str, str]) -> None:
        """Move cover-only artifacts out of the publish directory."""
        publish_dir = project_dir / "08_published"
        cover_dir = project_dir / "07_cover"
        if not publish_dir.exists() or not publish_dir.is_dir():
            return

        cover_dir.mkdir(parents=True, exist_ok=True)
        cover_patterns = (
            "cover_clean_first_frame.*",
            "cover_preview.*",
            "cover_final.*",
            "cover_video.mp4",
            "custom_cover.*",
        )
        for pattern in cover_patterns:
            for source in sorted(publish_dir.glob(pattern)):
                if not source.is_file():
                    continue
                target = self._next_available_path(cover_dir / source.name)
                shutil.move(str(source), str(target))
                moved_paths[str(source.resolve())] = str(target.resolve())

        for filename in (
            "cover_clean_first_frame.jpg",
            "cover_preview.jpg",
            "cover_final.jpg",
            "cover_video.mp4",
        ):
            old_path = publish_dir / filename
            new_path = cover_dir / filename
            if new_path.exists():
                moved_paths[str(old_path.resolve())] = str(new_path.resolve())

    def _rewrite_project_references(self, project_name: str, moved_paths: dict[str, str]) -> None:
        project = self._fetch_project_record(project_name, DEFAULT_USER_ID)
        if project is not None:
            with get_connection() as conn:
                for old_path, new_path in moved_paths.items():
                    conn.execute(
                        """
                        UPDATE project_files
                        SET file_path = ?, updated_at = ?
                        WHERE project_id = ? AND file_path = ?
                        """,
                        (new_path, self._now(), str(project["id"]), old_path),
                    )

                step_rows = conn.execute(
                    """
                    SELECT id, payload_json
                    FROM project_steps
                    WHERE project_id = ?
                    """,
                    (str(project["id"]),),
                ).fetchall()
                for row in step_rows:
                    try:
                        payload = json.loads(str(row["payload_json"] or "{}"))
                    except json.JSONDecodeError:
                        payload = {}
                    remapped_payload = self._remap_paths_in_value(payload, moved_paths)
                    if remapped_payload != payload:
                        conn.execute(
                            """
                            UPDATE project_steps
                            SET payload_json = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (json.dumps(remapped_payload, ensure_ascii=False), self._now(), str(row["id"])),
                        )

        state_path = self._project_dir(project_name, DEFAULT_USER_ID) / "project_state.json"
        if state_path.exists():
            try:
                payload = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = None
            if isinstance(payload, dict):
                remapped_payload = self._remap_paths_in_value(payload, moved_paths)
                if remapped_payload != payload:
                    state_path.write_text(
                        json.dumps(remapped_payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )

    def _remap_paths_in_value(self, value: Any, moved_paths: dict[str, str]) -> Any:
        if isinstance(value, dict):
            return {key: self._remap_paths_in_value(item, moved_paths) for key, item in value.items()}
        if isinstance(value, list):
            return [self._remap_paths_in_value(item, moved_paths) for item in value]
        if isinstance(value, str):
            remapped = moved_paths.get(value, value)
            if remapped != value:
                return remapped
            for old_dir_name, new_dir_name in _LEGACY_STEP_DIR_MAP.items():
                old_fragment = f"\\{old_dir_name}\\"
                if old_fragment in remapped:
                    remapped = remapped.replace(old_fragment, f"\\{new_dir_name}\\")
            return remapped
        return value

    @staticmethod
    def _next_available_path(target: Path) -> Path:
        if not target.exists():
            return target
        stem = target.stem
        suffix = target.suffix
        index = 1
        while True:
            candidate = target.with_name(f"{stem}_{index}{suffix}")
            if not candidate.exists():
                return candidate
            index += 1

    def _migrate_legacy_projects(self) -> None:
        if not self._dir.exists():
            return
        for child in self._dir.iterdir():
            if not child.is_dir():
                continue
            if child.name == "_users":
                continue
            self._migrate_single_legacy_project(child.name)

    def _migrate_single_legacy_project(self, name: str) -> None:
        project_name = self._normalize_project_name(name)
        if not project_name:
            return
        if self._fetch_project_record(project_name, DEFAULT_USER_ID) is not None:
            return

        state_path = self._project_dir(project_name, DEFAULT_USER_ID) / "project_state.json"
        if not state_path.exists():
            return

        try:
            payload = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = self._default_state(project_name, DEFAULT_USER_ID)

        created_at = str(payload.get("created_at") or self._now())
        updated_at = str(payload.get("last_updated") or created_at)
        steps = payload.get("steps", {})
        if not isinstance(steps, dict):
            steps = {}

        project_id = self._new_id("proj")
        project_dir = self._project_dir(project_name, DEFAULT_USER_ID)
        self._ensure_project_dirs(project_name, DEFAULT_USER_ID)

        with get_connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO projects (id, user_id, name, status, description, project_dir, created_at, updated_at, last_opened_at)
                VALUES (?, 'default_user', ?, 'active', '', ?, ?, ?, ?)
                """,
                (project_id, project_name, str(project_dir), created_at, updated_at, updated_at),
            )
            db_project = conn.execute(
                "SELECT id FROM projects WHERE user_id = ? AND name = ?",
                (DEFAULT_USER_ID, project_name),
            ).fetchone()
            if db_project is None:
                return
            for step_key in _STEP_KEYS:
                step_payload = self._compose_step_payload(step_key, steps)
                completed = bool(step_payload.get("completed", False))
                status = str(step_payload.get("status") or ("completed" if completed else "pending")).strip() or "pending"
                error_message = str(step_payload.get("error_message") or step_payload.get("error") or "").strip()
                step_payload["completed"] = completed
                step_payload["status"] = status
                if error_message:
                    step_payload["error_message"] = error_message
                conn.execute(
                    """
                    INSERT OR IGNORE INTO project_steps (id, project_id, user_id, step_key, completed, status, error_message, payload_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._new_id("step"),
                        str(db_project["id"]),
                        DEFAULT_USER_ID,
                        step_key,
                        int(completed),
                        status,
                        error_message,
                        json.dumps(step_payload, ensure_ascii=False),
                        created_at,
                        updated_at,
                    ),
                )

    def _fetch_project_state(self, name: str, user_id: Optional[str] = None) -> Optional[dict]:
        project = self._fetch_project_record(name, user_id)
        if project is None:
            return None

        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT step_key, completed, status, error_message, payload_json, created_at, updated_at
                FROM project_steps
                WHERE project_id = ?
                ORDER BY created_at ASC, step_key ASC
                """,
                (str(project["id"]),),
            ).fetchall()

        raw_steps = self._decode_step_rows(rows)
        return self._compose_project_state(
            self._display_project_name(str(project["name"]), str(project["user_id"] or DEFAULT_USER_ID)),
            str(project["user_id"] or DEFAULT_USER_ID),
            str(project["created_at"]),
            str(project["updated_at"]),
            raw_steps,
            project_id=str(project["id"]),
            project_status=str(project["status"] or "active"),
        )

    def _fetch_project_step(self, name: str, step_key: str, user_id: Optional[str] = None) -> Optional[dict]:
        project = self._fetch_project_record(name, user_id)
        if project is None:
            return None
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT step_key, completed, status, error_message, payload_json
                FROM project_steps
                WHERE project_id = ?
                """,
                (str(project["id"]),),
            ).fetchall()
        raw_steps = self._decode_step_rows(rows)
        return self._compose_step_payload(step_key, raw_steps)

    def _compose_project_states_from_joined_rows(
        self,
        rows: list[Any],
        user_id: Optional[str] = None,
    ) -> list[dict]:
        projects: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        resolved_user_id = self._resolve_user_id(user_id)

        for row in rows:
            project_id = str(row["project_id"])
            if project_id not in projects:
                projects[project_id] = {
                    "name": self._display_project_name(str(row["project_name"]), resolved_user_id),
                    "user_id": resolved_user_id,
                    "created_at": str(row["project_created_at"]),
                    "updated_at": str(row["project_updated_at"]),
                    "project_status": str(row["project_status"] or "active"),
                    "raw_steps": {},
                }
                order.append(project_id)

            if row["step_key"] is not None:
                projects[project_id]["raw_steps"][str(row["step_key"])] = self._decode_step_row(
                    row,
                    status_key="step_status",
                )

        return [
            self._compose_project_state(
                projects[project_id]["name"],
                projects[project_id]["user_id"],
                projects[project_id]["created_at"],
                projects[project_id]["updated_at"],
                projects[project_id]["raw_steps"],
                project_id=project_id,
                project_status=projects[project_id]["project_status"],
            )
            for project_id in order
        ]

    def _compose_project_state(
        self,
        project_name: str,
        user_id: str,
        created_at: str,
        updated_at: str,
        raw_steps: dict[str, dict[str, Any]],
        *,
        project_id: str = "",
        project_status: str = "active",
    ) -> dict:
        batch_context = self._get_batch_context(project_name, user_id)
        return {
            "project_id": str(project_id or ""),
            "project_name": project_name,
            "user_id": user_id or DEFAULT_USER_ID,
            "created_at": created_at,
            "last_updated": updated_at,
            "project_status": project_status or "active",
            "batch_running": (project_status or "active") == "batch_running",
            "batch_context": batch_context,
            "steps": {
                step_key: self._compose_step_payload(step_key, raw_steps)
                for step_key in _STEP_KEYS
            },
        }

    def _decode_step_rows(self, rows: list[Any], status_key: str = "status") -> dict[str, dict[str, Any]]:
        raw_steps: dict[str, dict[str, Any]] = {}
        for row in rows:
            raw_steps[str(row["step_key"])] = self._decode_step_row(row, status_key=status_key)
        return raw_steps

    @staticmethod
    def _decode_step_row(row: Any, status_key: str = "status") -> dict[str, Any]:
        try:
            payload = json.loads(str(row["payload_json"] or "{}"))
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload["completed"] = bool(int(row["completed"]))
        payload["status"] = str(row[status_key] or "pending")
        error_message = str(row["error_message"] or "").strip()
        if error_message:
            payload["error_message"] = error_message
        return payload

    def _fetch_project_record(self, name: str, user_id: Optional[str] = None):
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        storage_name = self._storage_project_name(project_name, resolved_user_id)
        with get_connection() as conn:
            return conn.execute(
                """
                SELECT id, user_id, name, status, description, project_dir, created_at, updated_at, last_opened_at
                FROM projects
                WHERE user_id = ? AND name = ?
                """,
                (resolved_user_id, storage_name),
            ).fetchone()

    def _touch_project(self, name: str, user_id: Optional[str] = None) -> None:
        resolved_user_id = self._resolve_user_id(user_id)
        project_name = self._normalize_project_name(name)
        now = self._now()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE projects
                SET updated_at = updated_at, last_opened_at = ?
                WHERE user_id = ? AND name = ?
                """,
                (now, resolved_user_id, self._storage_project_name(project_name, resolved_user_id)),
            )

    def _default_state(self, name: str, user_id: Optional[str] = None) -> dict:
        now = self._now()
        return {
            "project_name": name,
            "user_id": self._resolve_user_id(user_id),
            "created_at": now,
            "last_updated": now,
            "project_status": "active",
            "batch_running": False,
            "batch_context": None,
            "steps": {key: {"completed": False, "status": "pending"} for key in _STEP_KEYS},
        }

    @staticmethod
    def _get_batch_context(project_name: str, user_id: str) -> dict[str, Any] | None:
        try:
            from app.services.workflow_repository import WorkflowRepository

            context = WorkflowRepository().get_batch_context_by_project(user_id, project_name)
        except Exception:
            return None
        if not context:
            return None
        run = context.get("run") if isinstance(context.get("run"), dict) else {}
        item = context.get("item") if isinstance(context.get("item"), dict) else {}
        return {
            "run": {
                "run_id": str(run.get("run_id") or ""),
                "name": str(run.get("name") or ""),
                "source_project_name": str(
                    run.get("source_project_name") or run.get("preset_name") or ""
                ),
                "status": str(run.get("status") or ""),
            },
            "item": {
                "item_id": str(item.get("item_id") or ""),
                "status": str(item.get("status") or ""),
                "current_step": int(item.get("current_step") or 1),
                "current_phase": str(item.get("current_phase") or ""),
                "current_task_id": str(item.get("current_task_id") or ""),
                "error_summary": str(item.get("error_summary") or ""),
                "takeover_requested": bool(item.get("takeover_requested", False)),
                "version": int(item.get("version") or 0),
            },
        }

    def _ensure_project_dirs(self, name: str, user_id: Optional[str] = None) -> None:
        project_dir = self._project_dir(name, user_id)
        project_dir.mkdir(parents=True, exist_ok=True)
        for subdir in _STEP_DIRS:
            (project_dir / subdir).mkdir(exist_ok=True)

    def _project_dir(self, name: str, user_id: Optional[str] = None) -> Path:
        project_name = self._normalize_project_name(name)
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id == DEFAULT_USER_ID:
            return self._dir / project_name
        return self._dir / "_users" / self._safe_user_segment(resolved_user_id) / self._safe_project_segment(project_name)

    @staticmethod
    def _resolve_user_id(user_id: Optional[str] = None) -> str:
        return normalize_user_id(user_id or get_context_user_id())

    @staticmethod
    def _user_hash(user_id: str) -> str:
        return hashlib.sha256(str(user_id or DEFAULT_USER_ID).encode("utf-8")).hexdigest()[:16]

    def _storage_project_name(self, name: str, user_id: Optional[str] = None) -> str:
        project_name = self._normalize_project_name(name)
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id == DEFAULT_USER_ID:
            return project_name
        return f"__user_{self._user_hash(resolved_user_id)}__{project_name}"

    def _display_project_name(self, stored_name: str, user_id: Optional[str] = None) -> str:
        raw = str(stored_name or "")
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id == DEFAULT_USER_ID:
            return raw
        prefix = f"__user_{self._user_hash(resolved_user_id)}__"
        return raw[len(prefix):] if raw.startswith(prefix) else raw

    def _safe_user_segment(self, user_id: str) -> str:
        raw = str(user_id or DEFAULT_USER_ID).strip()
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in raw).strip("-_")
        safe = safe[:48].strip("-_") or "user"
        return f"{safe}-{self._user_hash(raw)[:8]}"

    @staticmethod
    def _safe_project_segment(project_name: str) -> str:
        raw = str(project_name or "project").strip()
        forbidden = set('<>:"/\\|?*')
        safe = "".join("-" if ch in forbidden or ord(ch) < 32 else ch for ch in raw).strip(" .-")
        safe = safe[:80].strip(" .-") or "project"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        return f"{safe}-{digest}"

    @staticmethod
    def _normalize_project_name(name: str) -> str:
        normalized = str(name or "").strip()
        if not normalized:
            raise ValueError("项目名称不能为空")
        if (
            normalized in {".", ".."}
            or "/" in normalized
            or "\\" in normalized
            or any(ord(ch) < 32 for ch in normalized)
        ):
            raise ValueError("项目名称不能包含斜杠（/ 或 \\）或控制字符，建议使用短横线（如 1207-新品种草）")
        return normalized

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
