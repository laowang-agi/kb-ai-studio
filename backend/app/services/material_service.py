"""
Material library service backed by SQLite metadata.

Video assets and thumbnails are stored on disk. Library and material records
are stored in SQLite and scoped by user id.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import mimetypes
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import requests

from app.core.local_db import get_connection, get_data_dir
from app.services.general_settings_service import GeneralSettingsService
from app.settings import settings
from libs.kb_utils.ffmpeg_resolver import resolve_ffprobe_path


STATUS_LABELS = {
    "pending": "待识别",
    "analyzing": "识别中",
    "completed": "已完成",
    "failed": "失败",
}

MATERIAL_LIBRARY_MAX_ASSETS = 20
MATERIAL_MAX_DURATION_SECONDS = 10.0
MATERIAL_FFPROBE_TIMEOUT_SECONDS = 10

# UModelVerse may briefly return HTTP 400 ``model_error``/``无节点`` while a
# model's inference pool is being drained or all workers are busy. Retry the
# configured model once, but never silently switch to another model: vision
# analysis must use the model selected by the user and preserve model-specific
# quality and billing expectations.
VISION_NO_NODE_RETRY_DELAY_SECONDS = 1.0
VISION_NO_NODE_RETRY_COUNT = 1


class MaterialUploadConstraintError(ValueError):
    """A stable, user-facing rejection raised by authoritative upload checks."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int,
        library_name: str,
        current_count: int | None = None,
        duration_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = int(status_code)
        self.library_name = str(library_name or "").strip()
        self.current_count = current_count
        self.duration_seconds = duration_seconds

    def to_detail(self) -> Dict[str, Any]:
        detail: Dict[str, Any] = {
            "code": self.code,
            "message": str(self),
            "resource": "pip_material",
            "libraryName": self.library_name,
            "maxCount": MATERIAL_LIBRARY_MAX_ASSETS,
            "maxDurationSeconds": MATERIAL_MAX_DURATION_SECONDS,
        }
        if self.current_count is not None:
            detail.update(
                {
                    "currentCount": max(0, int(self.current_count)),
                    "remaining": max(0, MATERIAL_LIBRARY_MAX_ASSETS - int(self.current_count)),
                    "requested": 1,
                }
            )
        if self.code.startswith("material_duration_"):
            detail["durationSeconds"] = self.duration_seconds
        return detail


def build_material_library_limits(current_count: int, *, max_file_bytes: int) -> Dict[str, Any]:
    normalized_count = max(0, int(current_count))
    return {
        "currentCount": normalized_count,
        "maxCount": MATERIAL_LIBRARY_MAX_ASSETS,
        "remaining": max(0, MATERIAL_LIBRARY_MAX_ASSETS - normalized_count),
        "maxDurationSeconds": MATERIAL_MAX_DURATION_SECONDS,
        "maxFileBytes": max(0, int(max_file_bytes)),
    }


class MaterialService:
    """Material library service with per-user isolation."""

    def __init__(self, data_dir: str | Path | None = None):
        root = Path(data_dir).resolve() if data_dir else get_data_dir()
        self.data_dir = root
        self.materials_dir = self.data_dir / "materials"
        self.materials_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or "default_user").strip() or "default_user"

    @classmethod
    def _safe_user_segment(cls, user_id: str | None) -> str:
        resolved = cls._resolve_user_id(user_id)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or "default_user"
        if safe == resolved:
            return safe
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        return f"{safe}-{digest}"

    @classmethod
    def _storage_library_name(cls, user_id: str | None, library_name: str) -> str:
        display_name = (library_name or "").strip()
        resolved_user_id = cls._resolve_user_id(user_id)
        if not display_name:
            return ""
        if resolved_user_id == "default_user":
            return display_name
        return f"{resolved_user_id}::{display_name}"

    @staticmethod
    def _display_library_name(storage_name: str) -> str:
        raw = (storage_name or "").strip()
        if "::" in raw:
            return raw.split("::", 1)[1].strip()
        return raw

    def _user_materials_dir(self, user_id: str | None) -> Path:
        resolved_user_id = self._resolve_user_id(user_id)
        target = self.materials_dir / self._safe_user_segment(resolved_user_id)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def get_library_list(self, user_id: str = "default_user") -> List[str]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_legacy_migrated()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM material_libraries
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC, name ASC
                """,
                (resolved_user_id,),
            ).fetchall()
        libraries: List[str] = []
        seen: set[str] = set()
        for row in rows:
            display_name = self._display_library_name(str(row["name"]))
            if not display_name or display_name in seen:
                continue
            seen.add(display_name)
            libraries.append(display_name)
        return libraries

    def create_library(self, library_name: str, user_id: str = "default_user") -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        display_name = self._normalize_library_name(library_name)
        if not display_name:
            return False, "素材库名称不能为空"
        storage_name = self._storage_library_name(resolved_user_id, display_name)
        now = self._now()
        library_id = self._new_library_id()
        try:
            with get_connection() as conn:
                existing = conn.execute(
                    "SELECT id FROM material_libraries WHERE user_id = ? AND name = ?",
                    (resolved_user_id, storage_name),
                ).fetchone()
                if existing:
                    return False, f"素材库 '{display_name}' 已存在"
                conn.execute(
                    """
                    INSERT INTO material_libraries (id, user_id, name, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (library_id, resolved_user_id, storage_name, now, now),
                )
            (self._user_materials_dir(resolved_user_id) / display_name).mkdir(parents=True, exist_ok=True)
            return True, f"素材库 '{display_name}' 创建成功"
        except Exception as exc:
            return False, f"创建素材库失败: {exc}"

    def delete_library(self, library_name: str, user_id: str = "default_user") -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        display_name = (library_name or "").strip()
        if not display_name:
            return False, "素材库名称不能为空"
        library = self._get_library_by_name(display_name, resolved_user_id)
        if not library:
            return False, f"素材库 '{display_name}' 不存在"

        with get_connection() as conn:
            conn.execute("DELETE FROM material_libraries WHERE id = ?", (library["id"],))

        library_dir = self._user_materials_dir(resolved_user_id) / display_name
        if library_dir.exists():
            shutil.rmtree(library_dir, ignore_errors=True)
        return True, f"素材库 '{display_name}' 删除成功"

    def clear_library(self, library_name: str, user_id: str = "default_user") -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        display_name = (library_name or "").strip()
        if not display_name:
            return False, "素材库名称不能为空"
        library = self._get_library_by_name(display_name, resolved_user_id)
        if not library:
            return False, f"素材库 '{display_name}' 不存在"

        now = self._now()
        with get_connection() as conn:
            conn.execute("DELETE FROM material_assets WHERE library_id = ?", (library["id"],))
            conn.execute(
                "UPDATE material_libraries SET updated_at = ? WHERE id = ?",
                (now, library["id"]),
            )

        library_dir = self._user_materials_dir(resolved_user_id) / display_name
        if library_dir.exists():
            shutil.rmtree(library_dir, ignore_errors=True)
        library_dir.mkdir(parents=True, exist_ok=True)
        return True, f"素材库 '{display_name}' 已清空"

    def validate_material_upload_constraints(
        self,
        file_path: str,
        library_name: str,
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        """Run cheap authoritative checks before content-safety scanning."""

        resolved_user_id = self._resolve_user_id(user_id)
        source_path = Path(file_path)
        display_name = str(library_name or "").strip()
        if not display_name or not source_path.exists() or not source_path.is_file():
            raise MaterialUploadConstraintError(
                code="material_video_invalid",
                message="上传的视频文件不存在或无法读取。",
                status_code=422,
                library_name=display_name,
            )
        library = self._get_library_by_name(display_name, resolved_user_id)
        if not library:
            raise MaterialUploadConstraintError(
                code="material_library_not_found",
                message=f"素材库“{display_name}”不存在或已被删除。",
                status_code=404,
                library_name=display_name,
            )
        stored_display_name = self._display_library_name(str(library["name"]))
        video_meta, duration_seconds = self._validate_existing_library_upload(
            source_path,
            library,
            stored_display_name,
            resolved_user_id,
        )
        return {
            "durationSeconds": duration_seconds,
            "width": int(video_meta.get("width") or 0),
            "height": int(video_meta.get("height") or 0),
            "fps": float(video_meta.get("fps") or 0),
        }

    def _validate_existing_library_upload(
        self,
        source_path: Path,
        library: Any,
        display_name: str,
        user_id: str,
    ) -> Tuple[Dict[str, Any], float]:
        # This read avoids needless processing for an already-full library.
        # It is only an optimization; the authoritative count is repeated in
        # upload_material while holding a SQLite write transaction.
        with get_connection() as conn:
            current_count = self._count_library_materials(
                conn,
                library_id=str(library["id"]),
                user_id=user_id,
            )
        self._assert_library_capacity(display_name, current_count)

        # Keep full precision so a 10.001-second video cannot be rounded down.
        video_meta = self._get_video_metadata(str(source_path))
        duration_seconds = self._validated_material_duration(video_meta, display_name)
        return video_meta, duration_seconds

    def upload_material(
        self,
        file_path: str,
        library_name: str,
        user_id: str = "default_user",
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        resolved_user_id = self._resolve_user_id(user_id)
        source_path = Path(file_path)
        if not file_path or not library_name:
            return None, "参数不完整"
        if not source_path.exists():
            return None, "文件不存在"

        library = self._get_library_by_name(library_name, resolved_user_id)
        if not library:
            display_name = str(library_name or "").strip()
            raise MaterialUploadConstraintError(
                code="material_library_not_found",
                message=f"素材库“{display_name}”不存在或已被删除。",
                status_code=404,
                library_name=display_name,
            )

        display_name = self._display_library_name(str(library["name"]))
        video_meta, duration_seconds = self._validate_existing_library_upload(
            source_path,
            library,
            display_name,
            resolved_user_id,
        )

        material_id = self._new_material_id()
        material_dir = self._user_materials_dir(resolved_user_id) / display_name / material_id
        material_dir_created = False
        persisted = False
        try:
            # Never overwrite an existing asset if an id collision occurs.
            material_dir.mkdir(parents=True, exist_ok=False)
            material_dir_created = True

            dest_video = material_dir / source_path.name
            shutil.copy2(source_path, dest_video)

            thumbnail_name = f"{material_id}.png"
            thumbnail_path = material_dir / thumbnail_name
            self._generate_thumbnail(str(dest_video), str(thumbnail_path))

            file_stat = dest_video.stat()
            user_segment = self._safe_user_segment(resolved_user_id)
            file_path_rel = f"{user_segment}/{display_name}/{material_id}/{source_path.name}"
            thumb_rel = (
                f"{user_segment}/{display_name}/{material_id}/{thumbnail_name}"
                if thumbnail_path.exists()
                else ""
            )
            mime_type = mimetypes.guess_type(dest_video.name)[0] or "video/mp4"
            now = self._now()

            # BEGIN IMMEDIATE serializes COUNT + INSERT. With 19 rows and two
            # simultaneous uploads, one insert reaches 20 and the other is
            # rejected instead of both observing stale capacity.
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current_library = conn.execute(
                    """
                    SELECT id
                    FROM material_libraries
                    WHERE id = ? AND user_id = ?
                    """,
                    (str(library["id"]), resolved_user_id),
                ).fetchone()
                if current_library is None:
                    raise MaterialUploadConstraintError(
                        code="material_library_not_found",
                        message=f"素材库“{display_name}”不存在或已被删除。",
                        status_code=404,
                        library_name=display_name,
                    )

                current_count = self._count_library_materials(
                    conn,
                    library_id=str(library["id"]),
                    user_id=resolved_user_id,
                )
                self._assert_library_capacity(display_name, current_count)

                conn.execute(
                    """
                    INSERT INTO material_assets (
                        id, library_id, user_id, file_name, file_path, thumbnail_path,
                        mime_type, size_bytes, duration_ms, width, height, fps,
                        uploaded_at, analysis_status, analysis_timestamp, analysis_model,
                        analysis_content_json, analysis_confidence, analysis_error,
                        user_tags_json, status, usage_count, last_used_at,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        material_id,
                        library["id"],
                        resolved_user_id,
                        source_path.name,
                        file_path_rel,
                        thumb_rel,
                        mime_type,
                        int(file_stat.st_size),
                        int(round(duration_seconds * 1000)),
                        int(video_meta["width"]),
                        int(video_meta["height"]),
                        float(video_meta["fps"]),
                        now,
                        "pending",
                        "",
                        "",
                        "",
                        0.0,
                        "",
                        "[]",
                        "active",
                        0,
                        "",
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE material_libraries SET updated_at = ? WHERE id = ?",
                    (now, library["id"]),
                )
                inserted_row = conn.execute(
                    "SELECT * FROM material_assets WHERE id = ? AND user_id = ?",
                    (material_id, resolved_user_id),
                ).fetchone()
                if inserted_row is None:
                    raise RuntimeError("material insert did not return a persisted row")
                response = self._build_material_response(inserted_row)

            persisted = True
            return response, "上传成功"
        except Exception:
            if material_dir_created and not persisted:
                shutil.rmtree(material_dir, ignore_errors=True)
            raise

    @staticmethod
    def _count_library_materials(conn: Any, *, library_id: str, user_id: str) -> int:
        row = conn.execute(
            """
            SELECT COUNT(1) AS total
            FROM material_assets
            WHERE library_id = ? AND user_id = ?
            """,
            (library_id, user_id),
        ).fetchone()
        return int(row["total"] or 0) if row else 0

    @staticmethod
    def _assert_library_capacity(library_name: str, current_count: int) -> None:
        normalized_count = max(0, int(current_count))
        if normalized_count < MATERIAL_LIBRARY_MAX_ASSETS:
            return
        raise MaterialUploadConstraintError(
            code="material_library_limit_exceeded",
            message=(
                f"素材库“{library_name}”最多可添加 {MATERIAL_LIBRARY_MAX_ASSETS} 个视频，"
                "请删除不再使用的素材后重试。"
            ),
            status_code=409,
            library_name=library_name,
            current_count=normalized_count,
        )

    @staticmethod
    def _validated_material_duration(video_meta: Dict[str, Any], library_name: str) -> float:
        raw_duration = video_meta.get("duration") if isinstance(video_meta, dict) else None
        try:
            duration = float(raw_duration)
        except (TypeError, ValueError):
            duration = float("nan")
        if not math.isfinite(duration) or duration <= 0:
            raise MaterialUploadConstraintError(
                code="material_duration_invalid",
                message="无法读取有效的视频时长，请确认文件可正常播放后重试。",
                status_code=422,
                library_name=library_name,
                duration_seconds=None,
            )
        if duration > MATERIAL_MAX_DURATION_SECONDS:
            raise MaterialUploadConstraintError(
                code="material_duration_exceeded",
                message=(
                    f"单个素材视频不能超过 {MATERIAL_MAX_DURATION_SECONDS:g} 秒，"
                    f"当前视频为 {duration:.3f} 秒。"
                ),
                status_code=422,
                library_name=library_name,
                duration_seconds=duration,
            )
        return duration

    def get_materials_with_stats(
        self,
        library_name: str,
        user_id: str = "default_user",
    ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        resolved_user_id = self._resolve_user_id(user_id)
        library = self._get_library_by_name(library_name, resolved_user_id)
        if not library:
            return [], self._empty_material_stats()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM material_assets
                WHERE library_id = ? AND user_id = ?
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                """,
                (library["id"], resolved_user_id),
            ).fetchall()
        return [self._build_material_response(row) for row in rows], self._build_material_stats(rows)

    def get_materials_list(self, library_name: str, user_id: str = "default_user") -> List[Dict[str, Any]]:
        materials, _stats = self.get_materials_with_stats(library_name, user_id)
        return materials

    def delete_material(
        self,
        library_name: str,
        material_id: str,
        user_id: str = "default_user",
    ) -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        library = self._get_library_by_name(library_name, resolved_user_id)
        if not library or not material_id:
            return False, "参数不完整"
        material = self._get_material_row(material_id, resolved_user_id)
        if not material or material["library_id"] != library["id"]:
            return False, "素材不存在"

        display_name = self._display_library_name(str(library["name"]))
        asset_dir = self._user_materials_dir(resolved_user_id) / display_name / material_id
        if asset_dir.exists():
            shutil.rmtree(asset_dir, ignore_errors=True)

        with get_connection() as conn:
            conn.execute("DELETE FROM material_assets WHERE id = ? AND user_id = ?", (material_id, resolved_user_id))
            conn.execute(
                "UPDATE material_libraries SET updated_at = ? WHERE id = ?",
                (self._now(), library["id"]),
            )
        return True, "删除成功"

    def analyze_material(
        self,
        library_name: str,
        material_id: str,
        api_key: str,
        model_name: Optional[str] = None,
        platform: str = "youyun",
        user_id: str = "default_user",
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> Tuple[bool, str]:
        def report(progress: float, message: str) -> None:
            if progress_callback:
                progress_callback(progress, message)
            else:
                print(f"[画中画素材识别][{material_id}] {int(progress * 100)}% {message}", flush=True)

        resolved_user_id = self._resolve_user_id(user_id)
        report(0.05, "正在检查素材信息")
        library = self._get_library_by_name(library_name, resolved_user_id)
        material = self._get_material_row(material_id, resolved_user_id)
        if not library or not material or material["library_id"] != library["id"]:
            report(1.0, "素材不存在，识别已停止")
            return False, "素材不存在"

        video_path = self._resolve_material_asset_path(
            str(material["file_path"] or ""),
            resolved_user_id,
        )
        if video_path is None:
            report(1.0, "视频文件不存在，识别已停止")
            return False, "视频文件不存在"

        platform = "youyun"
        vision_config = (
            GeneralSettingsService()
            .get_settings(resolved_user_id)
            .get("vision_configs", {})
            .get(platform, {})
        )
        vision_model = str(model_name or vision_config.get("model") or settings.YOUYUN_VISION_MODEL).strip()
        api_url = str(vision_config.get("base_url") or settings.YOUYUN_VISION_BASE_URL).strip()
        if not str(api_key or "").strip():
            api_key = str(vision_config.get("api_key") or settings.YOUYUN_API_KEY).strip()

        if not api_key.strip():
            report(1.0, "未配置视觉模型 API Key，识别已停止")
            return False, "未配置视觉模型 API Key"

        report(0.15, "正在读取并编码视频")
        with open(video_path, "rb") as file_obj:
            video_base64 = base64.b64encode(file_obj.read()).decode("utf-8")

        self._update_material_analysis_state(material_id, status="analyzing", error="", model=vision_model)
        report(0.3, f"正在请求视觉模型：{platform}/{vision_model}")

        actual_duration = float(material["duration_ms"] or 0) / 1000
        user_prompt = self._get_analysis_prompt().replace("4.5", str(actual_duration))
        system_prompt = "你是一个专业的视频内容分析专家。请详细分析上传的视频，输出结构化的 JSON 分析结果。只输出 JSON，不要输出其他内容。"
        # Keep a stable value for exception paths that happen before the
        # provider request loop has selected an effective fallback model.
        effective_model = vision_model

        try:
            video_ext = video_path.suffix.lower().lstrip(".")
            mime_type = {
                "mp4": "video/mp4",
                "mov": "video/quicktime",
                "avi": "video/x-msvideo",
                "webm": "video/webm",
            }.get(video_ext, "video/mp4")

            request_headers = {
                "Authorization": f"Bearer {api_key.strip()}",
                "Content-Type": "application/json",
            }
            candidate_models = self._vision_model_candidates(vision_model) or [vision_model]
            response = None
            last_status = 0
            last_detail = ""

            # A provider-side no-node response is transient capacity pressure,
            # not a malformed upload. Retry only the selected model once. Do
            # not substitute another model behind the user's back.
            for candidate_index, candidate_model in enumerate(candidate_models):
                effective_model = candidate_model
                candidate_had_no_node = False
                retry_count = VISION_NO_NODE_RETRY_COUNT if candidate_index == 0 else 0
                for attempt in range(retry_count + 1):
                    response = requests.post(
                        api_url,
                        headers=request_headers,
                        json={
                            "model": candidate_model,
                            "messages": [
                                {
                                    "role": "user",
                                    "content": [
                                        {"type": "video_url", "video_url": {"url": f"data:{mime_type};base64,{video_base64}"}},
                                        {"type": "text", "text": f"{system_prompt}\n\n{user_prompt}"},
                                    ],
                                }
                            ],
                            "max_tokens": self._vision_max_tokens(candidate_model),
                            "temperature": 0.8,
                            "top_p": 0.6,
                            # ModelVerse documents this OpenAI-compatible
                            # switch; the older nested ``thinking`` object is
                            # not part of its current contract.
                            "thinking_enabled": True,
                        },
                        timeout=240,
                    )
                    if response.status_code == 200:
                        break

                    last_status = int(response.status_code or 0)
                    last_detail = response.text if response.text else f"HTTP {response.status_code}"
                    trace_id = self._extract_vision_trace_id(last_detail)
                    candidate_had_no_node = self._is_vision_no_node_error(last_status, last_detail)
                    if candidate_had_no_node:
                        print(
                            f"[画中画素材识别] 视觉模型无可用节点 model={candidate_model} "
                            f"attempt={attempt + 1}/{VISION_NO_NODE_RETRY_COUNT + 1} "
                            f"trace_id={trace_id or '-'}",
                            flush=True,
                        )
                        if attempt < retry_count:
                            report(0.42, "视觉模型节点繁忙，正在重试")
                            time.sleep(VISION_NO_NODE_RETRY_DELAY_SECONDS)
                            continue
                    break

                if response is not None and response.status_code == 200:
                    break
                break

            if response is None or response.status_code != 200:
                detail = last_detail or (response.text if response is not None else "视觉模型未返回响应")
                response_status = int(response.status_code) if response is not None else 0
                friendly = self._format_vision_api_error(last_status or response_status, detail, effective_model)
                # Keep raw provider details (including trace_id) in the worker
                # log only; the material record is user-facing and should not
                # expose provider internals or opaque JSON.
                print(
                    f"[画中画素材识别] 上游失败 model={effective_model} "
                    f"status={last_status or response_status} "
                    f"trace_id={self._extract_vision_trace_id(detail) or '-'}",
                    flush=True,
                )
                self._update_material_analysis_state(material_id, status="failed", error=friendly, model=effective_model)
                report(1.0, friendly)
                return False, friendly

            report(0.75, "视觉模型已返回，正在解析结果")
            result = response.json()
            analysis_content = self._parse_vision_analysis_result(result)
            analysis_content["duration_sec"] = actual_duration

            self._update_material_analysis_state(
                material_id,
                status="completed",
                error="",
                model=effective_model,
                content_json=json.dumps(analysis_content, ensure_ascii=False),
                confidence=0.9,
            )
            report(1.0, "素材识别完成")
            return True, "分析完成"
        except json.JSONDecodeError as exc:
            self._update_material_analysis_state(material_id, status="failed", error=f"JSON 解析失败: {exc}", model=effective_model)
            report(1.0, f"JSON 解析失败: {exc}")
            return False, f"JSON 解析失败: {exc}"
        except requests.RequestException as exc:
            message = f"视觉模型请求失败：{exc}"
            self._update_material_analysis_state(material_id, status="failed", error=str(exc), model=effective_model)
            report(1.0, message)
            return False, message
        except Exception as exc:
            self._update_material_analysis_state(material_id, status="failed", error=str(exc), model=effective_model)
            report(1.0, f"分析失败: {exc}")
            return False, f"分析失败: {exc}"

    def get_matchable_materials(
        self,
        library_name: str,
        limit: int = MATERIAL_LIBRARY_MAX_ASSETS,
        user_id: str = "default_user",
    ) -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        library = self._get_library_by_name(library_name, resolved_user_id)
        if not library:
            return []
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM material_assets
                WHERE library_id = ? AND user_id = ? AND analysis_status = 'completed' AND analysis_content_json != ''
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                LIMIT ?
                """,
                (library["id"], resolved_user_id, int(limit)),
            ).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            analysis_content = self._loads_json(str(row["analysis_content_json"] or ""))
            if not analysis_content:
                continue
            material_path = self._resolve_material_asset_path(
                str(row["file_path"] or ""),
                resolved_user_id,
            )
            if material_path is None:
                continue
            results.append(
                {
                    "id": str(row["id"]),
                    "visual_description": str(analysis_content.get("visual_description") or ""),
                    "keywords": analysis_content.get("keywords", []) if isinstance(analysis_content.get("keywords"), list) else [],
                    "duration_sec": max(0, int(row["duration_ms"] or 0)) / 1000,
                    "quality_check": str(analysis_content.get("quality_check") or ""),
                    "text_ocr": str(analysis_content.get("text_ocr") or ""),
                    "material_path": str(material_path),
                }
            )
        return results

    def _ensure_legacy_migrated(self) -> None:
        default_user_id = self._resolve_user_id("default_user")
        with get_connection() as conn:
            meta = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'materials_legacy_migrated_v1'"
            ).fetchone()
            if meta and str(meta["value"]) == "1":
                return

            for library_dir in sorted(self.materials_dir.iterdir()) if self.materials_dir.exists() else []:
                if not library_dir.is_dir():
                    continue
                db_path = library_dir / "materials.json"
                if not db_path.exists():
                    continue

                display_name = library_dir.name
                storage_name = self._storage_library_name(default_user_id, display_name)
                library = conn.execute(
                    "SELECT id FROM material_libraries WHERE user_id = ? AND name = ?",
                    (default_user_id, storage_name),
                ).fetchone()
                library_id = str(library["id"]) if library else self._new_library_id()
                if not library:
                    now = self._now()
                    conn.execute(
                        """
                        INSERT INTO material_libraries (id, user_id, name, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (library_id, default_user_id, storage_name, now, now),
                    )

                try:
                    legacy = json.loads(db_path.read_text(encoding="utf-8"))
                except Exception:
                    legacy = {"materials": []}

                for item in legacy.get("materials", []):
                    material_id = str(item.get("id") or "").strip()
                    if not material_id:
                        continue
                    exists = conn.execute(
                        "SELECT id FROM material_assets WHERE id = ? AND user_id = ?",
                        (material_id, default_user_id),
                    ).fetchone()
                    if exists:
                        continue

                    resolution = str(item.get("resolution") or "0x0")
                    width, height = self._parse_resolution(resolution)
                    legacy_file_rel = str(item.get("file_path") or "").strip()
                    legacy_thumb_rel = str(item.get("thumbnail") or "").strip()
                    file_path = f"{default_user_id}/{display_name}/{legacy_file_rel}".strip("/")
                    thumb_path = f"{default_user_id}/{display_name}/{legacy_thumb_rel}".strip("/") if legacy_thumb_rel else ""
                    analysis = item.get("analysis") or {}
                    content_json = json.dumps(analysis.get("content") or {}, ensure_ascii=False) if analysis.get("content") else ""
                    uploaded_at = str(item.get("uploaded_at") or self._now())
                    conn.execute(
                        """
                        INSERT INTO material_assets (
                            id, library_id, user_id, file_name, file_path, thumbnail_path,
                            mime_type, size_bytes, duration_ms, width, height, fps,
                            uploaded_at, analysis_status, analysis_timestamp, analysis_model,
                            analysis_content_json, analysis_confidence, analysis_error,
                            user_tags_json, status, usage_count, last_used_at,
                            created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            material_id,
                            library_id,
                            default_user_id,
                            str(item.get("filename") or ""),
                            file_path,
                            thumb_path,
                            mimetypes.guess_type(str(item.get("filename") or ""))[0] or "video/mp4",
                            self._parse_size_bytes(str(item.get("file_size") or "")),
                            int(round(float(item.get("duration") or 0) * 1000)),
                            width,
                            height,
                            0.0,
                            uploaded_at,
                            str(analysis.get("status") or "pending"),
                            str(analysis.get("timestamp") or ""),
                            str(analysis.get("model_used") or ""),
                            content_json,
                            float(analysis.get("confidence") or 0),
                            str(analysis.get("error") or ""),
                            json.dumps(item.get("user_tags") or [], ensure_ascii=False),
                            str(item.get("status") or "active"),
                            int(item.get("usage_count") or 0),
                            str(item.get("last_used") or ""),
                            uploaded_at,
                            uploaded_at,
                        ),
                    )

            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES ('materials_legacy_migrated_v1', '1', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (self._now(),),
            )

    def _update_material_analysis_state(
        self,
        material_id: str,
        *,
        status: str,
        error: str,
        model: str,
        content_json: str = "",
        confidence: float = 0.0,
    ) -> None:
        now = self._now()
        last_error = error if status == "failed" and error else None
        last_failed_at = now if status == "failed" and error else None
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE material_assets
                SET analysis_status = ?,
                    analysis_timestamp = ?,
                    analysis_model = ?,
                    analysis_content_json = CASE WHEN ? != '' THEN ? ELSE analysis_content_json END,
                    analysis_confidence = ?,
                    analysis_error = ?,
                    analysis_last_error = CASE WHEN ? IS NOT NULL THEN ? ELSE analysis_last_error END,
                    analysis_last_failed_at = CASE WHEN ? IS NOT NULL THEN ? ELSE analysis_last_failed_at END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    now,
                    model,
                    content_json,
                    content_json,
                    confidence,
                    error,
                    last_error,
                    last_error,
                    last_failed_at,
                    last_failed_at,
                    now,
                    material_id,
                ),
            )

    def _get_material_row(self, material_id: str, user_id: str = "default_user"):
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            return conn.execute(
                "SELECT * FROM material_assets WHERE id = ? AND user_id = ?",
                (material_id, resolved_user_id),
            ).fetchone()

    @staticmethod
    def _is_within_path(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def validate_user_material_file_path(
        self,
        path_value: str | Path,
        user_id: str = "default_user",
    ) -> Optional[Path]:
        """Return an existing file only when it remains inside this user's material root."""

        raw = str(path_value or "").strip()
        if not raw:
            return None
        resolved_user_id = self._resolve_user_id(user_id)
        user_root = self._user_materials_dir(resolved_user_id).resolve()
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = user_root / candidate
        try:
            resolved_path = candidate.resolve()
            if not self._is_within_path(resolved_path, user_root):
                return None
            if resolved_path.exists() and resolved_path.is_file():
                return resolved_path
        except OSError:
            return None
        return None

    def _resolve_material_asset_path(self, relative_path: str, user_id: str) -> Optional[Path]:
        raw = str(relative_path or "").strip()
        if not raw:
            return None

        native_path = Path(raw)
        windows_path = PureWindowsPath(raw)
        if native_path.is_absolute() or windows_path.is_absolute() or bool(windows_path.drive):
            return None

        # Treat both slash styles as separators so a path written on Windows
        # cannot become a traversal-shaped filename when read on Linux.
        parts = [part for part in raw.replace("\\", "/").split("/") if part not in {"", "."}]
        if not parts or any(part == ".." for part in parts):
            return None

        resolved_user_id = self._resolve_user_id(user_id)
        safe_user_segment = self._safe_user_segment(resolved_user_id)
        candidate_parts: List[List[str]] = []
        if parts[0] in {resolved_user_id, safe_user_segment} and len(parts) > 1:
            # Current rows include the safe user prefix. Early rows sometimes
            # used the raw user id; both are translated into the current root.
            candidate_parts.append(parts[1:])
        # Historical rows may already be relative to the user's material root.
        candidate_parts.append(parts)

        seen: set[tuple[str, ...]] = set()
        for path_parts in candidate_parts:
            key = tuple(path_parts)
            if not path_parts or key in seen:
                continue
            seen.add(key)
            resolved = self.validate_user_material_file_path(
                Path(*path_parts),
                resolved_user_id,
            )
            if resolved is not None:
                return resolved
        return None

    def get_material_video_file_path_by_id(
        self,
        material_id: str,
        user_id: str = "default_user",
    ) -> Optional[Path]:
        """Resolve a material video by id without crossing the current user boundary."""

        resolved_user_id = self._resolve_user_id(user_id)
        material = self._get_material_row(str(material_id or "").strip(), resolved_user_id)
        if not material:
            return None
        return self._resolve_material_asset_path(str(material["file_path"] or ""), resolved_user_id)

    def get_material_file_path(
        self,
        library_name: str,
        material_id: str,
        kind: str = "thumbnail",
        user_id: str = "default_user",
    ) -> Optional[Path]:
        resolved_user_id = self._resolve_user_id(user_id)
        library = self._get_library_by_name(library_name, resolved_user_id)
        material = self._get_material_row(material_id, resolved_user_id)
        if not library or not material or material["library_id"] != library["id"]:
            return None
        relative_path = str(material["thumbnail_path"] if kind == "thumbnail" else material["file_path"] or "").strip()
        if relative_path:
            resolved_path = self._resolve_material_asset_path(relative_path, resolved_user_id)
            if resolved_path is not None:
                return resolved_path
        # 懒重建：thumbnail 缺失或不在磁盘上时，按需从源视频再生成一次（解决早期
        # cv2.imwrite Windows 中文路径 bug 留下的空缩略图）
        if kind == "thumbnail":
            return self._rebuild_thumbnail_for_material(library, material, resolved_user_id)
        return None

    def _rebuild_thumbnail_for_material(
        self,
        library: Any,
        material: Any,
        user_id: str,
    ) -> Optional[Path]:
        file_rel = str(material["file_path"] or "").strip()
        if not file_rel:
            return None
        source_video = self._resolve_material_asset_path(file_rel, user_id)
        if source_video is None:
            return None

        display_name = self._display_library_name(str(library["name"]))
        mat_id = str(material["id"])
        thumbnail_name = f"{mat_id}.png"
        thumbnail_path = (
            self._user_materials_dir(user_id)
            / self._normalize_library_name(display_name)
            / Path(mat_id).name
            / thumbnail_name
        ).resolve()
        if not self._is_within_path(thumbnail_path, self._user_materials_dir(user_id).resolve()):
            return None
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)

        if not self._generate_thumbnail(str(source_video), str(thumbnail_path)):
            return None
        if not thumbnail_path.exists():
            return None

        thumb_rel = f"{self._safe_user_segment(user_id)}/{display_name}/{mat_id}/{thumbnail_name}"
        now_str = self._now()
        with get_connection() as conn:
            conn.execute(
                "UPDATE material_assets SET thumbnail_path = ?, updated_at = ? WHERE id = ?",
                (thumb_rel, now_str, mat_id),
            )
        return thumbnail_path

    @staticmethod
    def _empty_material_stats() -> Dict[str, int]:
        return {
            "total": 0,
            "completed": 0,
            "failed": 0,
            "pending": 0,
            "analyzing": 0,
            "unknown": 0,
        }

    def _build_material_stats(self, rows) -> Dict[str, int]:
        stats = self._empty_material_stats()
        for row in rows:
            stats["total"] += 1
            status = str(row["analysis_status"] or "pending").strip().lower()
            if status in ("completed", "failed", "pending", "analyzing"):
                stats[status] += 1
            else:
                stats["unknown"] += 1
        return stats

    def _get_library_by_name(self, library_name: str, user_id: str = "default_user"):
        resolved_user_id = self._resolve_user_id(user_id)
        display_name = (library_name or "").strip()
        storage_name = self._storage_library_name(resolved_user_id, display_name)
        with get_connection() as conn:
            library = conn.execute(
                "SELECT id, name, created_at, updated_at FROM material_libraries WHERE user_id = ? AND name = ?",
                (resolved_user_id, storage_name),
            ).fetchone()
            if library:
                return library
            return conn.execute(
                "SELECT id, name, created_at, updated_at FROM material_libraries WHERE user_id = ? AND name = ?",
                (resolved_user_id, display_name),
            ).fetchone()

    def _build_material_response(self, row) -> Dict[str, Any]:
        analysis_status = str(row["analysis_status"] or "pending")
        analysis_content = self._loads_json(str(row["analysis_content_json"] or ""))
        keywords = analysis_content.get("keywords", []) if isinstance(analysis_content, dict) else []
        duration_seconds = max(0, int(row["duration_ms"] or 0)) / 1000
        return {
            "id": str(row["id"]),
            "filename": str(row["file_name"]),
            "file_name": str(row["file_name"]),
            "duration": f"{f'{duration_seconds:.2f}'.rstrip('0').rstrip('.')}s" if duration_seconds else "0s",
            "keywords": ", ".join(keywords[:3]) if keywords else "-",
            "analysis_status": analysis_status,
            "status": STATUS_LABELS.get(analysis_status, "待识别"),
            "resolution": f"{int(row['width'] or 0)}x{int(row['height'] or 0)}" if int(row["width"] or 0) and int(row["height"] or 0) else "未知",
            "file_size": self._format_size(int(row["size_bytes"] or 0)),
            "uploaded_at": str(row["uploaded_at"] or ""),
            "visual_description": analysis_content.get("visual_description", "") if isinstance(analysis_content, dict) else "",
            "description": analysis_content.get("visual_description", "") if isinstance(analysis_content, dict) else "",
            "analysis_error": str(row["analysis_error"] or ""),
            "analysis_last_error": str(row["analysis_last_error"] or ""),
            "analysis_last_failed_at": str(row["analysis_last_failed_at"] or ""),
            "analysis_model": str(row["analysis_model"] or ""),
            "quality_check": analysis_content.get("quality_check", "") if isinstance(analysis_content, dict) else "",
            "text_ocr": analysis_content.get("text_ocr", "") if isinstance(analysis_content, dict) else "",
        }

    @staticmethod
    def _normalize_library_name(library_name: str) -> str:
        name = (library_name or "").strip()
        if not name:
            return ""
        if any(char in name for char in r'\/:*?"<>|'):
            return ""
        return name

    @staticmethod
    def _new_library_id() -> str:
        return f"lib_{uuid.uuid4().hex[:12]}"

    @staticmethod
    def _new_material_id() -> str:
        return f"mat_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat()

    @staticmethod
    def _loads_json(value: str) -> Dict[str, Any]:
        if not value:
            return {}
        try:
            data = json.loads(value)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _parse_resolution(value: str) -> Tuple[int, int]:
        match = re.match(r"^\s*(\d+)\s*x\s*(\d+)\s*$", value or "")
        if not match:
            return 0, 0
        return int(match.group(1)), int(match.group(2))

    @staticmethod
    def _parse_size_bytes(value: str) -> int:
        text = (value or "").strip().upper()
        if not text:
            return 0
        try:
            if text.endswith("MB"):
                return int(float(text[:-2].strip()) * 1024 * 1024)
            if text.endswith("KB"):
                return int(float(text[:-2].strip()) * 1024)
            if text.endswith("B"):
                return int(float(text[:-1].strip()))
            return int(float(text))
        except Exception:
            return 0

    @staticmethod
    def _format_size(size_bytes: int) -> str:
        if size_bytes >= 1024 * 1024:
            return f"{size_bytes / 1024 / 1024:.2f}MB"
        if size_bytes >= 1024:
            return f"{size_bytes / 1024:.2f}KB"
        return f"{size_bytes}B"

    def _generate_thumbnail(self, video_path: str, output_path: str) -> bool:
        """Generate a thumbnail PNG from a video file.

        Why: cv2.imwrite on Windows silently fails when the target path contains
        non-ASCII characters (e.g. Chinese library names) — it returns False
        without raising. We encode to bytes in memory and write via pathlib,
        which handles any path encoding. Also seek a few frames in to avoid
        the common all-black opening frame.
        """
        try:
            cap = cv2.VideoCapture(video_path)
            if not cap.isOpened():
                return False
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
            target_frame = 0
            if total_frames > 0:
                if fps > 0:
                    target_frame = int(fps)
                target_frame = max(target_frame, total_frames // 10)
                target_frame = min(target_frame, total_frames - 1)
                if target_frame > 0:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
            ret, frame = cap.read()
            cap.release()
            if not ret or frame is None:
                return False
            success, buffer = cv2.imencode(".png", frame)
            if not success:
                return False
            Path(output_path).write_bytes(buffer.tobytes())
            return True
        except Exception as exc:
            print(f"[material_service] thumbnail generation failed for {video_path}: {exc}")
            return False

    @staticmethod
    def _parse_frame_rate(value: Any) -> float:
        text = str(value or "").strip()
        if not text:
            return 0.0
        try:
            if "/" in text:
                numerator, denominator = text.split("/", 1)
                denominator_value = float(denominator)
                rate = float(numerator) / denominator_value if denominator_value else 0.0
            else:
                rate = float(text)
        except (TypeError, ValueError, ZeroDivisionError):
            return 0.0
        return rate if math.isfinite(rate) and rate > 0 else 0.0

    @classmethod
    def _probe_video_metadata_ffprobe(
        cls,
        video_path: str,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Return precise video metadata using a hard-bounded ffprobe call."""

        try:
            ffprobe = resolve_ffprobe_path()
        except Exception:
            return "unavailable", None
        command = [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "format=duration:stream=duration,width,height,avg_frame_rate,r_frame_rate",
            "-of",
            "json",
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
                timeout=MATERIAL_FFPROBE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            return "timeout", None
        except OSError:
            return "unavailable", None
        except Exception:
            return "invalid", None
        if result.returncode != 0:
            return "invalid", None
        try:
            payload = json.loads(result.stdout or "{}")
        except (TypeError, json.JSONDecodeError):
            return "invalid", None
        streams = payload.get("streams") if isinstance(payload, dict) else None
        stream = streams[0] if isinstance(streams, list) and streams and isinstance(streams[0], dict) else None
        if stream is None:
            return "invalid", None
        format_meta = payload.get("format") if isinstance(payload.get("format"), dict) else {}
        duration_candidates: List[float] = []
        for raw_duration in (format_meta.get("duration"), stream.get("duration")):
            try:
                candidate = float(raw_duration)
            except (TypeError, ValueError):
                continue
            if math.isfinite(candidate) and candidate > 0:
                duration_candidates.append(candidate)
        if not duration_candidates:
            return "invalid", None
        # Use the longer valid declaration so a container-level rounded value
        # cannot hide a slightly longer video-stream duration.
        duration = max(duration_candidates)
        fps = cls._parse_frame_rate(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
        try:
            width = max(0, int(stream.get("width") or 0))
            height = max(0, int(stream.get("height") or 0))
        except (TypeError, ValueError):
            width = 0
            height = 0
        return (
            "ok",
            {
                "duration": duration,
                "width": width,
                "height": height,
                "fps": fps,
            },
        )

    @staticmethod
    def _probe_video_metadata_opencv(video_path: str) -> Dict[str, Any]:
        try:
            cap = cv2.VideoCapture(video_path)
            if not cap.isOpened():
                cap.release()
                return {"duration": 0, "width": 0, "height": 0, "fps": 0}
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
            frame_count = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            cap.release()
            duration = frame_count / fps if fps > 0 else 0
            return {
                "duration": duration,
                "width": width,
                "height": height,
                "fps": round(fps, 2),
            }
        except Exception:
            return {"duration": 0, "width": 0, "height": 0, "fps": 0}

    def _get_video_metadata(self, video_path: str) -> Dict[str, Any]:
        # ffprobe preserves container duration precision (for example 10.001)
        # and is bounded so a malformed upload cannot hold a worker forever.
        # OpenCV remains a compatibility fallback for environments without a
        # working ffprobe binary or for codecs ffprobe cannot inspect.
        probe_status, metadata = self._probe_video_metadata_ffprobe(video_path)
        if probe_status == "ok" and metadata is not None:
            return metadata
        if probe_status == "unavailable":
            return self._probe_video_metadata_opencv(video_path)
        # A timeout, malformed response, unsupported stream, or explicit
        # ffprobe failure is rejected. Falling through to VideoCapture for a
        # malformed upload would remove the hard time bound we just enforced.
        return {"duration": 0, "width": 0, "height": 0, "fps": 0}

    @staticmethod
    def _vision_max_tokens(model_name: str) -> int:
        # ERNIE's video endpoint rejects values above 12288. A shared 16384
        # budget made the fallback fail even when the video/model were valid.
        if str(model_name or "").strip().casefold() == "baidu/ernie-4.5-turbo-vl-32k":
            return 8192
        return 16384

    @staticmethod
    def _parse_vision_analysis_result(result: Any) -> Dict[str, Any]:
        """Require useful structured video analysis, not merely HTTP 200."""
        invalid_result = "视觉模型未返回有效的素材描述和关键词，请重新识别。"
        if not isinstance(result, dict):
            raise ValueError(invalid_result)
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError(invalid_result)
        if choices[0].get("finish_reason") == "length":
            raise ValueError("视觉模型识别结果不完整，请重新识别。")
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError(invalid_result)
        # Accept the provider's common ```json fence, but not prose, arrays,
        # or truncated JSON silently converted into a successful asset.
        clean_content = content.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", clean_content, re.IGNORECASE)
        if fenced:
            clean_content = fenced.group(1).strip()
        try:
            analysis = json.loads(clean_content)
        except (TypeError, ValueError) as exc:
            raise ValueError(invalid_result) from exc
        if not isinstance(analysis, dict):
            raise ValueError(invalid_result)
        description = analysis.get("visual_description")
        keywords = analysis.get("keywords")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(invalid_result)
        if not isinstance(keywords, list) or not keywords or any(
            not isinstance(word, str) or not word.strip() for word in keywords
        ):
            raise ValueError(invalid_result)
        analysis["visual_description"] = description.strip()
        analysis["keywords"] = [word.strip() for word in keywords]
        return analysis

    @staticmethod
    def _vision_model_candidates(model_name: str) -> List[str]:
        """Return only the user-selected model; model switching is forbidden."""

        preferred = str(model_name or "").strip()
        if not preferred:
            return []
        return [preferred]

    @staticmethod
    def _is_vision_no_node_error(status_code: int, detail: str) -> bool:
        """Identify the provider's transient no-capacity response.

        UModelVerse currently reports this condition as HTTP 400 with an
        explicit ``无节点``/``no node`` marker. ``model_error`` is also used
        for invalid-model and permission failures, so it is not sufficient on
        its own. Restrict retries to explicit node/capacity markers so a bad
        key, malformed request, or unauthorized model is not retried.
        """

        if int(status_code or 0) != 400:
            return False
        text = MaterialService._vision_error_text(detail)
        if any(
            marker in text
            for marker in (
                "无节点",
                "无可用节点",
                "没有可用节点",
                "暂无节点",
                "节点不可用",
                "节点不足",
                "节点繁忙",
                "no node",
                "no nodes",
                "no available node",
                "no available inference",
                "inference node unavailable",
                "node unavailable",
                "nodes unavailable",
                "capacity",
            )
        ):
            return True
        # Providers occasionally vary the Chinese wording while retaining
        # the same meaning (for example, “没有可用推理节点”). Keep this
        # bounded to explicit node/capacity language so ordinary parameter
        # errors are never retried as if they were transient capacity errors.
        return "节点" in text and any(
            marker in text for marker in ("无", "没有", "暂无", "不可用", "不足", "繁忙")
        )

    @staticmethod
    def _is_vision_model_access_error(status_code: int, detail: str) -> bool:
        """Identify a provider 400/404 caused by an unavailable model.

        ModelVerse uses the same ``model_error`` code for both capacity and
        model authorization, and may return either HTTP 400 or HTTP 404 for a
        model that is missing from the account's catalog. This predicate is
        deliberately separate from the transient no-node predicate: it allows
        a one-way fallback to another configured candidate, but never retries
        the same model repeatedly.
        """

        # ModelVerse returns both HTTP 400 and HTTP 404 for model access
        # failures (the latter is commonly reported as ``Model not exist``).
        # Keep this predicate limited to those statuses so ordinary transport
        # failures are not mistaken for a model-selection problem.
        status = int(status_code or 0)
        if status not in {400, 404}:
            return False
        text = MaterialService._vision_error_text(detail)
        # HTTP 400 carries the generic ``model_error`` envelope. HTTP 404 is
        # used by some ModelVerse gateways for the more specific
        # ``model_not_found``/``Model not exist`` response instead.
        if status == 400 and "model_error" not in text:
            return False
        if status == 404 and not any(
            marker in text
            for marker in (
                "model_not_found",
                "model_not_exist",
                "model not found",
                "model not exist",
                "model does not exist",
            )
        ):
            return False
        return any(
            marker in text
            for marker in (
                "permission",
                "unauthorized",
                "无权限",
                "权限",
                "模型不存在",
                "model not found",
                "model not exist",
                "model_not_found",
                "model_not_exist",
                "model does not exist",
                "unsupported model",
                "模型不可用",
                "offline",
                "下线",
            )
        )

    @staticmethod
    def _vision_error_text(detail: str) -> str:
        """Return provider error text with JSON unicode escapes decoded."""

        raw = str(detail or "").strip()
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return raw.lower()
        try:
            return f"{raw} {json.dumps(parsed, ensure_ascii=False)}".lower()
        except (TypeError, ValueError):
            return raw.lower()

    @staticmethod
    def _extract_vision_trace_id(detail: str) -> str:
        text = str(detail or "")
        for pattern in (
            r'"trace_id"\s*:\s*"([^"\s]+)"',
            r"\[trace_id:\s*([^\]\s]+)",
        ):
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return match.group(1).strip()
        return ""

    @staticmethod
    def _format_vision_api_error(status_code: int, detail: str, model_name: str = "") -> str:
        if MaterialService._is_vision_no_node_error(status_code, detail):
            model_suffix = f"（{model_name}）" if str(model_name or "").strip() else ""
            return f"视觉模型{model_suffix}当前没有可用推理节点，请稍后重试。"
        if MaterialService._is_vision_model_access_error(status_code, detail):
            model_suffix = f"（{model_name}）" if str(model_name or "").strip() else ""
            return f"视觉模型{model_suffix}当前不可用或未授权，请检查优云模型权限后重试。"
        if status_code in {401, 403}:
            return "视觉模型鉴权失败，请检查画中画素材识别 Key 是否正确或已过期。"
        if status_code == 429:
            return "视觉模型调用过于频繁或额度不足，请稍后重试或检查账号额度。"
        if 500 <= status_code < 600:
            return "视觉模型服务暂时不可用，请稍后重试。"
        clean_detail = str(detail or "").strip()
        clean_detail = re.sub(r"\[trace_id:\s*[^\]]+\]", "", clean_detail, flags=re.IGNORECASE)
        clean_detail = re.sub(r'"trace_id"\s*:\s*"[^"]+"', '"trace_id":"[redacted]"', clean_detail, flags=re.IGNORECASE)
        if len(clean_detail) > 240:
            clean_detail = clean_detail[:240] + "..."
        return f"视觉模型调用失败（HTTP {status_code}）：{clean_detail}"

    def _get_analysis_prompt(self) -> str:
        return settings.MATERIAL_ANALYSIS_PROMPT
