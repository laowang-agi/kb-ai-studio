import json
import hashlib
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2

from app.core.local_db import get_connection, init_local_db
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.content_safety_service import get_content_safety_service
from app.services.transcode_progress import run_ffmpeg_with_task_progress
from app.settings import settings
from libs.kb_utils.video_utils import get_video_info
from libs.voicevloning.multi_camera.video_utils import get_ffmpeg_path


class DigitalHumanService:
    def __init__(self, storage_dir: Optional[str] = None):
        init_local_db()
        self.storage_dir = Path(storage_dir or settings.DIGITAL_HUMAN_BASE_PATH)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.temp_root = self.storage_dir / "_temp_uploads"
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.legacy_metadata_file = self.storage_dir / "metadata.json"
        self._migrate_legacy_metadata()

    def _migrate_legacy_metadata(self) -> None:
        if not self.legacy_metadata_file.exists():
            return

        with get_connection() as conn:
            entry_count = conn.execute("SELECT COUNT(1) AS count FROM digital_human_entries").fetchone()["count"]
            temp_count = conn.execute("SELECT COUNT(1) AS count FROM digital_human_temp_uploads").fetchone()["count"]
            if entry_count or temp_count:
                return

            try:
                payload = json.loads(self.legacy_metadata_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return

            for user_id, items in (payload.get("digital_humans") or {}).items():
                if not isinstance(items, dict):
                    continue
                for item_id, item in items.items():
                    if not isinstance(item, dict):
                        continue
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO digital_human_entries (
                            id, user_id, name, description, tags_json, status,
                            original_filename, video_path, thumbnail_path,
                            duration, resolution, fps, file_size, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(item.get("id") or item_id),
                            str(item.get("user_id") or user_id or "default_user"),
                            str(item.get("name") or ""),
                            str(item.get("description") or ""),
                            json.dumps(item.get("tags") or [], ensure_ascii=False),
                            str(item.get("status") or "ready"),
                            str(item.get("original_filename") or ""),
                            str(item.get("video_path") or ""),
                            str(item.get("thumbnail_path") or ""),
                            float(item.get("duration") or 0),
                            str(item.get("resolution") or ""),
                            float(item.get("fps") or 0),
                            int(item.get("file_size") or 0),
                            str(item.get("created_at") or self._now_iso()),
                            str(item.get("updated_at") or item.get("created_at") or self._now_iso()),
                        ),
                    )

            for temp_id, item in (payload.get("temp_uploads") or {}).items():
                if not isinstance(item, dict):
                    continue
                conn.execute(
                    """
                    INSERT OR IGNORE INTO digital_human_temp_uploads (
                        temp_id, user_id, original_name, suggested_name, video_path,
                        thumbnail_path, duration, resolution, fps, file_size, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(item.get("temp_id") or temp_id),
                        str(item.get("user_id") or "default_user"),
                        str(item.get("original_name") or ""),
                        str(item.get("suggested_name") or ""),
                        str(item.get("video_path") or ""),
                        str(item.get("thumbnail_path") or ""),
                        float(item.get("duration") or 0),
                        str(item.get("resolution") or ""),
                        float(item.get("fps") or 0),
                        int(item.get("file_size") or 0),
                        str(item.get("created_at") or self._now_iso()),
                    ),
                )

        try:
            backup_path = self.legacy_metadata_file.with_suffix(".json.migrated")
            self.legacy_metadata_file.replace(backup_path)
        except OSError:
            pass

    def _remove_legacy_metadata_for_user(self, user_id: str) -> None:
        if not self.legacy_metadata_file.exists():
            return
        try:
            payload = json.loads(self.legacy_metadata_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        changed = False
        digital_humans = payload.get("digital_humans")
        if isinstance(digital_humans, dict) and user_id in digital_humans:
            digital_humans.pop(user_id, None)
            changed = True

        temp_uploads = payload.get("temp_uploads")
        if isinstance(temp_uploads, dict):
            stale_temp_ids = [
                temp_id
                for temp_id, item in temp_uploads.items()
                if isinstance(item, dict) and str(item.get("user_id") or "default_user") == user_id
            ]
            for temp_id in stale_temp_ids:
                temp_uploads.pop(temp_id, None)
                changed = True

        if not changed:
            return
        try:
            self.legacy_metadata_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _user_dir(self, user_id: str) -> Path:
        user_dir = self.storage_dir / self._safe_user_segment(user_id)
        user_dir.mkdir(parents=True, exist_ok=True)
        return user_dir

    @staticmethod
    def _safe_user_segment(user_id: str | None) -> str:
        resolved = normalize_user_id(user_id)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
        if safe == resolved:
            return safe
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        return f"{safe}-{digest}"

    def _generate_thumbnail(self, video_path: Path, thumbnail_path: Path) -> None:
        cap = cv2.VideoCapture(str(video_path))
        ret, frame = cap.read()
        cap.release()
        if not ret:
            raise RuntimeError("无法读取视频帧生成缩略图")
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(thumbnail_path), frame)

    def _parse_resolution(self, resolution: Optional[str]) -> Optional[Tuple[int, int]]:
        if not resolution:
            return None
        parts = str(resolution).lower().replace(" ", "").split("x", 1)
        if len(parts) != 2:
            return None
        try:
            width = int(parts[0])
            height = int(parts[1])
        except ValueError:
            return None
        if width <= 0 or height <= 0:
            return None
        return width, height

    def _is_legacy_thumbnail(self, thumbnail_path: Path, resolution: Optional[str]) -> bool:
        if not thumbnail_path.exists():
            return True
        source_size = self._parse_resolution(resolution)
        if not source_size:
            return False
        thumbnail = cv2.imread(str(thumbnail_path))
        if thumbnail is None:
            return True
        thumb_height, thumb_width = thumbnail.shape[:2]
        source_width, source_height = source_size
        is_legacy_size = thumb_width == settings.THUMBNAIL_WIDTH and thumb_height == settings.THUMBNAIL_HEIGHT
        return is_legacy_size and (source_width != thumb_width or source_height != thumb_height)

    def _ensure_thumbnail(self, video_path: Path, thumbnail_path: Path, resolution: Optional[str]) -> None:
        if not video_path.exists():
            return
        if not self._is_legacy_thumbnail(thumbnail_path, resolution):
            return
        self._generate_thumbnail(video_path, thumbnail_path)

    def _extract_metadata(self, video_path: Path) -> Dict[str, Any]:
        fps, resolution, _, total_frames = get_video_info(str(video_path))
        duration = total_frames / fps if fps > 0 else 0
        return {
            "duration": duration,
            "resolution": resolution,
            "fps": fps,
            "file_size": video_path.stat().st_size,
        }

    def _normalize_uploaded_video(
        self,
        source: Path,
        target_dir: Path,
        item_index: int | None = None,
        item_total: int | None = None,
    ) -> Path:
        fps, _, _, total_frames = get_video_info(str(source))
        if abs(float(fps) - 25.0) <= 0.01:
            stored_video = target_dir / f"video{source.suffix or '.mp4'}"
            shutil.copy2(source, stored_video)
            return stored_video

        duration = total_frames / fps if fps > 0 else 0
        stored_video = target_dir / "video.mp4"
        cmd = [
            get_ffmpeg_path(),
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-r",
            "25",
            "-ar",
            "16000",
            "-c:v",
            "libx264",
            "-crf",
            "15",
            "-preset",
            "medium",
            "-c:a",
            "aac",
            str(stored_video),
        ]
        try:
            run_ffmpeg_with_task_progress(
                cmd,
                total_duration=duration,
                item_index=item_index,
                item_total=item_total,
                failure_prefix="数字人视频转码失败",
            )
        except FileNotFoundError as exc:
            raise RuntimeError("ffmpeg 不存在，无法将数字人视频转换为 25fps / 16000Hz") from exc

        if not stored_video.exists():
            raise RuntimeError("数字人视频转码失败: 未生成输出文件")
        return stored_video

    def _normalize_tags(self, tags: Optional[List[str]]) -> List[str]:
        if not tags:
            return []
        result: List[str] = []
        for tag in tags:
            for piece in str(tag).split(","):
                cleaned = piece.strip()
                if cleaned and cleaned not in result:
                    result.append(cleaned)
        return result

    def _relative(self, path: Path) -> str:
        return str(path.relative_to(self.storage_dir)).replace("\\", "/")

    def _resolve_storage_path(self, path_value: str) -> Path:
        path = Path(path_value)
        return path if path.is_absolute() else self.storage_dir / path

    def _cleanup_expired_temp_uploads(self, hours: int = 24) -> None:
        cutoff = datetime.now() - timedelta(hours=hours)
        stale_ids: List[str] = []
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT temp_id, created_at
                FROM digital_human_temp_uploads
                """
            ).fetchall()
        for row in rows:
            created_at = str(row["created_at"] or "")
            if not created_at:
                stale_ids.append(str(row["temp_id"]))
                continue
            try:
                created_time = datetime.fromisoformat(created_at)
            except ValueError:
                stale_ids.append(str(row["temp_id"]))
                continue
            if created_time < cutoff:
                stale_ids.append(str(row["temp_id"]))
        for temp_id in stale_ids:
            self.discard_temp_upload(temp_id)

    def _row_to_item(self, row: Any) -> Dict[str, Any]:
        if row is None:
            raise FileNotFoundError("数字人记录不存在")

        data = dict(row) if not isinstance(row, dict) else row
        try:
            tags = json.loads(str(data.get("tags_json") or "[]"))
        except json.JSONDecodeError:
            tags = []

        description = str(data.get("description") or "").strip() or None
        original_filename = str(data.get("original_filename") or "").strip() or None
        thumbnail_path = str(data.get("thumbnail_path") or "").strip() or None
        resolution = str(data.get("resolution") or "").strip() or None
        duration = float(data.get("duration") or 0)
        fps = float(data.get("fps") or 0)
        file_size = int(data.get("file_size") or 0)

        return {
            "id": str(data.get("id") or ""),
            "name": str(data.get("name") or ""),
            "description": description,
            "tags": tags if isinstance(tags, list) else [],
            "status": str(data.get("status") or "ready"),
            "original_filename": original_filename,
            "video_path": str(data.get("video_path") or ""),
            "thumbnail_path": thumbnail_path,
            "duration": duration if duration > 0 else None,
            "resolution": resolution,
            "fps": fps if fps > 0 else None,
            "file_size": file_size if file_size > 0 else None,
            "user_id": str(data.get("user_id") or "default_user"),
            "created_at": str(data.get("created_at") or self._now_iso()),
            "updated_at": str(data.get("updated_at") or data.get("created_at") or self._now_iso()),
        }

    def prepare_uploads(
        self,
        source_paths: List[str],
        user_id: str = "default_user",
        original_names: Optional[List[Optional[str]]] = None,
    ) -> Tuple[bool, str, List[Dict]]:
        self._cleanup_expired_temp_uploads()
        manifests: List[Dict[str, Any]] = []
        total_sources = len(source_paths)
        for index, source_path in enumerate(source_paths):
            source = Path(source_path)
            original_name = ""
            if original_names and index < len(original_names):
                original_name = str(original_names[index] or "").strip()
            display_name = original_name or source.name
            suggested_name = Path(display_name).stem or source.stem
            temp_id = str(uuid.uuid4())
            temp_dir = self.temp_root / temp_id
            temp_dir.mkdir(parents=True, exist_ok=True)
            try:
                stored_video = self._normalize_uploaded_video(source, temp_dir, index + 1, total_sources)
                get_content_safety_service().assert_video_allowed(
                    stored_video,
                    user_id=user_id,
                    source_type="digital_human_temp_upload",
                    source_id=temp_id,
                    display_name=display_name,
                )
                thumbnail_path = temp_dir / "thumbnail.jpg"
                self._generate_thumbnail(stored_video, thumbnail_path)
                media_info = self._extract_metadata(stored_video)
                manifests.append(
                    {
                        "temp_id": temp_id,
                        "user_id": user_id,
                        "original_name": display_name,
                        "suggested_name": suggested_name,
                        "video_path": self._relative(stored_video),
                        "thumbnail_path": self._relative(thumbnail_path),
                        "created_at": self._now_iso(),
                        **media_info,
                    }
                )
            except Exception:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise

        with get_connection() as conn:
            for manifest in manifests:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO digital_human_temp_uploads (
                        temp_id, user_id, original_name, suggested_name, video_path,
                        thumbnail_path, duration, resolution, fps, file_size, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        manifest["temp_id"],
                        manifest["user_id"],
                        manifest["original_name"],
                        manifest["suggested_name"],
                        manifest["video_path"],
                        manifest["thumbnail_path"],
                        float(manifest.get("duration") or 0),
                        str(manifest.get("resolution") or ""),
                        float(manifest.get("fps") or 0),
                        int(manifest.get("file_size") or 0),
                        manifest["created_at"],
                    ),
                )

        return True, "上传解析完成", manifests

    def commit_uploads(self, items: List[Dict], user_id: str = "default_user") -> Tuple[bool, str, List[Dict]]:
        if not items:
            return False, "没有可提交的数字人资产", []

        created_items: List[Dict] = []
        temp_ids_to_cleanup: List[str] = []
        with get_connection() as conn:
            for item in items:
                temp_id = str(item["temp_id"])
                row = conn.execute(
                    """
                    SELECT temp_id, user_id, original_name, suggested_name, video_path,
                           thumbnail_path, duration, resolution, fps, file_size, created_at
                    FROM digital_human_temp_uploads
                    WHERE temp_id = ?
                    """,
                    (temp_id,),
                ).fetchone()
                if not row or str(row["user_id"]) != user_id:
                    return False, f"暂存资源不存在: {temp_id}", []

                manifest = dict(row)
                asset_id = str(uuid.uuid4())
                asset_dir = self._user_dir(user_id) / asset_id
                asset_dir.mkdir(parents=True, exist_ok=True)

                source_video = self._resolve_storage_path(str(manifest["video_path"]))
                source_thumb = self._resolve_storage_path(str(manifest["thumbnail_path"]))
                video_ext = source_video.suffix or ".mp4"
                final_video = asset_dir / f"video{video_ext}"
                final_thumb = asset_dir / "thumbnail.jpg"

                shutil.move(str(source_video), str(final_video))
                if source_thumb.exists():
                    shutil.move(str(source_thumb), str(final_thumb))

                now = self._now_iso()
                info = {
                    "id": asset_id,
                    "user_id": user_id,
                    "name": str(item["name"]).strip(),
                    "description": item.get("description") or None,
                    "tags": self._normalize_tags(item.get("tags")),
                    "status": "ready",
                    "original_filename": str(manifest.get("original_name") or ""),
                    "video_path": self._relative(final_video),
                    "thumbnail_path": self._relative(final_thumb) if final_thumb.exists() else None,
                    "duration": float(manifest.get("duration") or 0),
                    "resolution": str(manifest.get("resolution") or ""),
                    "fps": float(manifest.get("fps") or 0),
                    "file_size": int(manifest.get("file_size") or 0),
                    "created_at": now,
                    "updated_at": now,
                }
                conn.execute(
                    """
                    INSERT INTO digital_human_entries (
                        id, user_id, name, description, tags_json, status,
                        original_filename, video_path, thumbnail_path,
                        duration, resolution, fps, file_size, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        info["id"],
                        info["user_id"],
                        info["name"],
                        str(info["description"] or ""),
                        json.dumps(info["tags"], ensure_ascii=False),
                        info["status"],
                        str(info["original_filename"] or ""),
                        info["video_path"],
                        str(info["thumbnail_path"] or ""),
                        float(info["duration"] or 0),
                        str(info["resolution"] or ""),
                        float(info["fps"] or 0),
                        int(info["file_size"] or 0),
                        info["created_at"],
                        info["updated_at"],
                    ),
                )
                conn.execute("DELETE FROM digital_human_temp_uploads WHERE temp_id = ?", (temp_id,))
                created_items.append(self._row_to_item({**info, "tags_json": json.dumps(info["tags"], ensure_ascii=False)}))
                temp_ids_to_cleanup.append(temp_id)

        for temp_id in temp_ids_to_cleanup:
            temp_dir = self.temp_root / temp_id
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)

        return True, "数字人资产已创建", created_items

    def discard_temp_upload(self, temp_id: str, save: bool = True) -> None:
        manifest = self.get_temp_upload(temp_id)
        with get_connection() as conn:
            conn.execute("DELETE FROM digital_human_temp_uploads WHERE temp_id = ?", (temp_id,))

        temp_dir = self.temp_root / temp_id
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        elif manifest:
            video_path = manifest.get("video_path")
            if video_path:
                parent = self._resolve_storage_path(str(video_path)).parent
                if parent.exists():
                    shutil.rmtree(parent, ignore_errors=True)

    def get_temp_upload(self, temp_id: str, user_id: str = "default_user") -> Optional[Dict]:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT temp_id, user_id, original_name, suggested_name, video_path,
                       thumbnail_path, duration, resolution, fps, file_size, created_at
                FROM digital_human_temp_uploads
                WHERE temp_id = ?
                """,
                (temp_id,),
            ).fetchone()
        if not row or str(row["user_id"]) != user_id:
            return None
        return {
            "temp_id": str(row["temp_id"]),
            "user_id": str(row["user_id"]),
            "original_name": str(row["original_name"] or ""),
            "suggested_name": str(row["suggested_name"] or ""),
            "video_path": str(row["video_path"] or ""),
            "thumbnail_path": str(row["thumbnail_path"] or ""),
            "duration": float(row["duration"] or 0),
            "resolution": str(row["resolution"] or ""),
            "fps": float(row["fps"] or 0),
            "file_size": int(row["file_size"] or 0),
            "created_at": str(row["created_at"] or ""),
        }

    def create_digital_human(
        self,
        name: str,
        video_file_path: str,
        user_id: str = "default_user",
        description: Optional[str] = None,
        tags: Optional[List[str]] = None,
        original_name: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict]]:
        success, message, prepared = self.prepare_uploads([video_file_path], user_id, [original_name])
        if not success or not prepared:
            return False, message, None
        success, message, created_items = self.commit_uploads(
            [{"temp_id": prepared[0]["temp_id"], "name": name, "description": description, "tags": tags or []}],
            user_id,
        )
        if not success or not created_items:
            return False, message, None
        return True, message, created_items[0]

    def get_digital_human(self, digital_human_id: str, user_id: str = "default_user") -> Optional[Dict]:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, name, description, tags_json, status,
                       original_filename, video_path, thumbnail_path,
                       duration, resolution, fps, file_size, created_at, updated_at
                FROM digital_human_entries
                WHERE id = ? AND user_id = ?
                """,
                (digital_human_id, user_id),
            ).fetchone()
        if not row:
            return None
        return self._row_to_item(row)

    def list_digital_humans(self, user_id: str = "default_user") -> List[Dict]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, description, tags_json, status,
                       original_filename, video_path, thumbnail_path,
                       duration, resolution, fps, file_size, created_at, updated_at
                FROM digital_human_entries
                WHERE user_id = ?
                ORDER BY updated_at DESC, created_at DESC, id DESC
                """,
                (user_id,),
            ).fetchall()
        return [self._row_to_item(row) for row in rows]

    def update_digital_human(
        self,
        digital_human_id: str,
        user_id: str = "default_user",
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Tuple[bool, str]:
        item = self.get_digital_human(digital_human_id, user_id)
        if not item:
            return False, "数字人不存在"

        next_name = str(name if name is not None else item["name"]).strip()
        next_description = description if description is not None else item["description"]
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE digital_human_entries
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    next_name,
                    str(next_description or ""),
                    self._now_iso(),
                    digital_human_id,
                    user_id,
                ),
            )
        return True, "更新成功"

    def delete_digital_human(self, digital_human_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        item = self.get_digital_human(digital_human_id, user_id)
        if not item:
            return False, "数字人不存在"

        asset_dir = self._user_dir(user_id) / digital_human_id
        if asset_dir.exists():
            shutil.rmtree(asset_dir, ignore_errors=True)
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM digital_human_entries WHERE id = ? AND user_id = ?",
                (digital_human_id, user_id),
            )
        return True, "删除成功"

    def clear_all_digital_humans(self, user_id: str = "default_user") -> Tuple[bool, str, int]:
        items = self.list_digital_humans(user_id)

        with get_connection() as conn:
            conn.execute(
                "DELETE FROM digital_human_temp_uploads WHERE user_id = ?",
                (user_id,),
            )
            conn.execute(
                "DELETE FROM digital_human_entries WHERE user_id = ?",
                (user_id,),
            )

        user_dir = self._user_dir(user_id)
        if user_dir.exists():
            shutil.rmtree(user_dir, ignore_errors=True)
            user_dir.mkdir(parents=True, exist_ok=True)

        self._remove_legacy_metadata_for_user(user_id)

        for temp_dir in self.temp_root.iterdir():
            if temp_dir.is_dir():
                shutil.rmtree(temp_dir, ignore_errors=True)

        return True, f"已清空 {len(items)} 个数字人", len(items)

    def get_video_path(self, digital_human_id: str, user_id: str = "default_user") -> Optional[str]:
        item = self.get_digital_human(digital_human_id, user_id)
        if not item or not item.get("video_path"):
            return None
        return str(self._resolve_storage_path(str(item["video_path"])))

    def get_thumbnail_path(self, digital_human_id: str, user_id: str = "default_user") -> Optional[str]:
        item = self.get_digital_human(digital_human_id, user_id)
        if not item or not item.get("thumbnail_path"):
            return None
        thumbnail_path = self._resolve_storage_path(str(item["thumbnail_path"]))
        video_path = self._resolve_storage_path(str(item["video_path"])) if item.get("video_path") else None
        if video_path is not None:
            self._ensure_thumbnail(video_path, thumbnail_path, item.get("resolution"))
        return str(thumbnail_path)

    def get_temp_thumbnail_path(self, temp_id: str, user_id: str = "default_user") -> Optional[str]:
        item = self.get_temp_upload(temp_id, user_id)
        if not item or not item.get("thumbnail_path"):
            return None
        thumbnail_path = self._resolve_storage_path(str(item["thumbnail_path"]))
        video_path = self._resolve_storage_path(str(item["video_path"])) if item.get("video_path") else None
        if video_path is not None:
            self._ensure_thumbnail(video_path, thumbnail_path, item.get("resolution"))
        return str(thumbnail_path)

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat()


_digital_human_service: Optional[DigitalHumanService] = None


def get_digital_human_service() -> DigitalHumanService:
    global _digital_human_service
    if _digital_human_service is None:
        _digital_human_service = DigitalHumanService()
    return _digital_human_service
