import json
import hashlib
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.content_safety_service import get_content_safety_service
from app.services.transcode_progress import run_ffmpeg_with_task_progress
from libs.voicevloning.multi_camera.video_merger import VideoMerger
from libs.voicevloning.multi_camera.video_utils import (
    check_videos_orientation_consistent,
    get_ffmpeg_path,
    get_video_info,
)


class VideoGroupService:
    def __init__(self, storage_dir: Optional[str] = None):
        init_local_db()
        self.storage_dir = Path(storage_dir) if storage_dir else get_data_dir() / "video_groups"
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.temp_root = self.storage_dir / "_temp_uploads"
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.upload_stage_root = self.temp_root / "_upload_staging"
        self.upload_stage_root.mkdir(parents=True, exist_ok=True)
        self.legacy_config_file = self.storage_dir / "video_groups.json"
        self.legacy_temp_file = self.storage_dir / "temp_uploads.json"
        self._migrate_legacy_storage()

    def _now_iso(self) -> str:
        return datetime.now().isoformat()

    def _user_dir(self, user_id: str) -> Path:
        user_dir = self.storage_dir / self._safe_user_segment(user_id)
        user_dir.mkdir(parents=True, exist_ok=True)
        return user_dir

    def _user_temp_root(self, user_id: str) -> Path:
        temp_root = self.temp_root / self._safe_user_segment(user_id)
        temp_root.mkdir(parents=True, exist_ok=True)
        return temp_root

    def _user_upload_stage_root(self, user_id: str) -> Path:
        stage_root = self.upload_stage_root / self._safe_user_segment(user_id)
        stage_root.mkdir(parents=True, exist_ok=True)
        return stage_root

    def create_upload_stage_dir(self, user_id: str = "default_user") -> Path:
        stage_dir = self._user_upload_stage_root(user_id) / str(uuid.uuid4())
        stage_dir.mkdir(parents=True, exist_ok=True)
        return stage_dir

    def cleanup_upload_stage_dir(self, stage_dir: Optional[Path]) -> None:
        if not stage_dir:
            return
        shutil.rmtree(Path(stage_dir), ignore_errors=True)

    def cleanup_stale_upload_stage_dirs(self, hours: int = 24) -> None:
        cutoff = datetime.now() - timedelta(hours=hours)
        for user_root in self.upload_stage_root.iterdir():
            if not user_root.is_dir():
                continue
            for stage_dir in user_root.iterdir():
                if not stage_dir.is_dir():
                    continue
                try:
                    modified_at = datetime.fromtimestamp(stage_dir.stat().st_mtime)
                except OSError:
                    modified_at = datetime.min
                if modified_at < cutoff:
                    shutil.rmtree(stage_dir, ignore_errors=True)

    def _merged_root(self, user_id: str) -> Path:
        output_dir = get_data_dir() / "output" / "merged_videos" / self._safe_user_segment(user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    @staticmethod
    def _safe_user_segment(user_id: str | None) -> str:
        resolved = normalize_user_id(user_id)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
        if safe == resolved:
            return safe
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        return f"{safe}-{digest}"

    def _relative(self, path: Path) -> str:
        return str(path.relative_to(self.storage_dir)).replace("\\", "/")

    def _resolve_storage_path(self, path_value: str) -> Path:
        path = Path(path_value)
        return path if path.is_absolute() else self.storage_dir / path

    def _generate_thumbnail(self, video_path: Path, thumbnail_path: Path) -> None:
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        last_stderr = ""
        for seek_seconds in ("1.0", "0"):
            thumbnail_path.unlink(missing_ok=True)
            cmd = [
                get_ffmpeg_path(),
                "-y",
                "-ss",
                seek_seconds,
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-update",
                "1",
                "-vf",
                "scale=320:-1",
                str(thumbnail_path),
            ]
            try:
                result = subprocess.run(
                    cmd,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                )
            except FileNotFoundError as exc:
                raise RuntimeError("ffmpeg not found; cannot generate thumbnail") from exc
            except subprocess.CalledProcessError as exc:
                last_stderr = (exc.stderr or "").strip()
                if seek_seconds == "0":
                    raise RuntimeError(f"thumbnail generation failed: {last_stderr or exc}") from exc
                continue

            last_stderr = (result.stderr or "").strip()
            if thumbnail_path.exists() and thumbnail_path.stat().st_size > 0:
                return

        detail = f": {last_stderr}" if last_stderr else ""
        raise RuntimeError(f"thumbnail was not written{detail}")

    def _extract_video_record(
        self,
        index: int,
        filename: str,
        thumbnail_filename: str,
        file_path: Path,
    ) -> Dict[str, Any]:
        info = get_video_info(str(file_path))
        return {
            "index": index,
            "filename": filename,
            "thumbnail_filename": thumbnail_filename,
            "duration": float(info.get("duration") or 0),
            "resolution": str(info.get("resolution") or ""),
            "fps": float(info.get("fps") or 0),
            "orientation": str(info.get("orientation") or "unknown"),
            "file_size": int(file_path.stat().st_size),
        }

    def _normalize_uploaded_video(
        self,
        source: Path,
        stored_path: Path,
        item_index: int | None = None,
        item_total: int | None = None,
    ) -> Path:
        info = get_video_info(str(source))
        fps = float(info.get("fps") or 0)
        if abs(fps - 25.0) <= 0.01:
            shutil.copy2(source, stored_path)
            return stored_path

        target_path = stored_path.with_suffix(".mp4")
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
            str(target_path),
        ]
        try:
            run_ffmpeg_with_task_progress(
                cmd,
                total_duration=float(info.get("duration") or 0),
                item_index=item_index,
                item_total=item_total,
                failure_prefix="视频组素材转码失败",
            )
        except FileNotFoundError as exc:
            raise RuntimeError("ffmpeg 不存在，无法转码视频组素材") from exc

        if not target_path.exists():
            raise RuntimeError("视频组素材转码失败: 未生成输出文件")
        return target_path

    def _hydrate_video_record(
        self,
        record: Dict[str, Any],
        *,
        user_id: str,
        group_name: Optional[str] = None,
        temp_group_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        filename = str(record.get("filename") or "")
        thumb_name = str(record.get("thumbnail_filename") or "")
        if temp_group_id:
            file_path = self._user_temp_root(user_id) / temp_group_id / filename
            thumbnail_url = (
                f"/api/video-groups/temp/{quote(str(temp_group_id), safe='')}/thumbnail/{quote(thumb_name, safe='')}"
                if thumb_name
                else None
            )
        else:
            file_path = self._user_dir(user_id) / str(group_name or "") / filename
            thumbnail_url = (
                f"/api/video-groups/{quote(str(group_name or ''), safe='')}/thumbnail/{quote(thumb_name, safe='')}"
                if thumb_name
                else None
            )

        return {
            "index": int(record.get("index") or 0),
            "filename": filename,
            "path": str(file_path).replace("\\", "/"),
            "thumbnail_url": thumbnail_url,
            "duration": float(record.get("duration") or 0),
            "resolution": str(record.get("resolution") or ""),
            "fps": float(record.get("fps") or 0) or None,
            "orientation": str(record.get("orientation") or "unknown"),
            "file_size": int(record.get("file_size") or 0) or None,
        }

    def _serialize_videos(self, videos: List[Dict[str, Any]]) -> str:
        return json.dumps(videos, ensure_ascii=False)

    def _deserialize_videos(self, raw_value: str) -> List[Dict[str, Any]]:
        try:
            value = json.loads(raw_value or "[]")
        except json.JSONDecodeError:
            return []
        return value if isinstance(value, list) else []

    def _row_to_group_info(self, row: Any) -> Dict[str, Any]:
        data = dict(row) if not isinstance(row, dict) else row
        user_id = str(data.get("user_id") or "default_user")
        name = str(data.get("name") or "")
        videos = [
            self._hydrate_video_record(video, user_id=user_id, group_name=name)
            for video in self._deserialize_videos(str(data.get("videos_json") or "[]"))
        ]
        return {
            "id": str(data.get("id") or ""),
            "name": name,
            "status": str(data.get("status") or "ready"),
            "video_count": len(videos),
            "videos": videos,
            "total_duration": float(data.get("total_duration") or 0),
            "total_file_size": int(data.get("total_file_size") or 0),
            "created_at": str(data.get("created_at") or self._now_iso()),
        }

    def _get_group_row(self, user_id: str, name: str):
        with get_connection() as conn:
            return conn.execute(
                """
                SELECT *
                FROM video_group_entries
                WHERE user_id = ? AND name = ?
                """,
                (user_id, name),
            ).fetchone()

    def _get_temp_row(self, user_id: str, temp_group_id: str):
        with get_connection() as conn:
            return conn.execute(
                """
                SELECT *
                FROM video_group_temp_uploads
                WHERE user_id = ? AND temp_group_id = ?
                """,
                (user_id, temp_group_id),
            ).fetchone()

    def _cleanup_expired_temps(self, hours: int = 24) -> None:
        cutoff = datetime.now() - timedelta(hours=hours)
        stale_keys: List[Tuple[str, str]] = []
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT temp_group_id, user_id, created_at
                FROM video_group_temp_uploads
                """
            ).fetchall()
        for row in rows:
            created_at = str(row["created_at"] or "")
            try:
                created_time = datetime.fromisoformat(created_at)
            except ValueError:
                stale_keys.append((str(row["user_id"] or "default_user"), str(row["temp_group_id"])))
                continue
            if created_time < cutoff:
                stale_keys.append((str(row["user_id"] or "default_user"), str(row["temp_group_id"])))
        for user_id, temp_group_id in stale_keys:
            self.discard_temp_group(temp_group_id, user_id=user_id)

    def _migrate_legacy_storage(self) -> None:
        should_archive_legacy = self.legacy_config_file.exists() or self.legacy_temp_file.exists()
        with get_connection() as conn:
            group_count = conn.execute("SELECT COUNT(1) AS count FROM video_group_entries").fetchone()["count"]
            temp_count = conn.execute("SELECT COUNT(1) AS count FROM video_group_temp_uploads").fetchone()["count"]
            if group_count or temp_count:
                if should_archive_legacy:
                    self._archive_legacy_storage()
                return

            if self.legacy_config_file.exists():
                try:
                    payload = json.loads(self.legacy_config_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    payload = {}
                for name, group in (payload.get("groups") or {}).items():
                    if not isinstance(group, dict):
                        continue
                    group_dir = self.storage_dir / name
                    videos_payload: List[Dict[str, Any]] = []
                    for index, video in enumerate(group.get("videos") or [], start=1):
                        if not isinstance(video, dict):
                            continue
                        filename = str(video.get("filename") or "")
                        thumb_name = str(video.get("thumbnail") or video.get("thumbnail_filename") or "")
                        file_path = group_dir / filename
                        if not filename or not file_path.exists():
                            continue
                        videos_payload.append(
                            {
                                "index": int(video.get("index") or index),
                                "filename": filename,
                                "thumbnail_filename": thumb_name,
                                "duration": float(video.get("duration") or 0),
                                "resolution": str(video.get("resolution") or ""),
                                "fps": float(video.get("fps") or 0),
                                "orientation": str(video.get("orientation") or "unknown"),
                                "file_size": int(file_path.stat().st_size),
                            }
                        )
                    now = self._now_iso()
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO video_group_entries (
                            id, user_id, name, status, videos_json,
                            total_duration, total_file_size, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(group.get("id") or uuid.uuid4()),
                            "default_user",
                            str(name),
                            str(group.get("status") or "ready"),
                            self._serialize_videos(videos_payload),
                            float(group.get("total_duration") or sum(video.get("duration", 0) for video in videos_payload)),
                            int(group.get("total_file_size") or sum(video.get("file_size", 0) or 0 for video in videos_payload)),
                            str(group.get("created_at") or now),
                            str(group.get("created_at") or now),
                        ),
                    )

            if self.legacy_temp_file.exists():
                try:
                    payload = json.loads(self.legacy_temp_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    payload = {}
                for temp_group_id, manifest in payload.items():
                    if not isinstance(manifest, dict):
                        continue
                    videos_payload: List[Dict[str, Any]] = []
                    for index, video in enumerate(manifest.get("videos") or [], start=1):
                        if not isinstance(video, dict):
                            continue
                        filename = Path(str(video.get("path") or "")).name or str(video.get("filename") or "")
                        thumb_name = Path(str(video.get("thumbnail_url") or "")).name or str(video.get("thumbnail_filename") or "")
                        if not filename:
                            continue
                        videos_payload.append(
                            {
                                "index": int(video.get("index") or index),
                                "filename": filename,
                                "thumbnail_filename": thumb_name,
                                "duration": float(video.get("duration") or 0),
                                "resolution": str(video.get("resolution") or ""),
                                "fps": float(video.get("fps") or 0),
                                "orientation": str(video.get("orientation") or "unknown"),
                                "file_size": int(video.get("file_size") or 0),
                            }
                        )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO video_group_temp_uploads (
                            temp_group_id, user_id, videos_json, created_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            str(temp_group_id),
                            "default_user",
                            self._serialize_videos(videos_payload),
                            str(manifest.get("created_at") or self._now_iso()),
                        ),
                    )
        if should_archive_legacy:
            self._archive_legacy_storage()

    def _archive_legacy_storage(self) -> None:
        for legacy_file in (self.legacy_config_file, self.legacy_temp_file):
            if not legacy_file.exists():
                continue
            backup_path = legacy_file.with_suffix(f"{legacy_file.suffix}.migrated")
            if backup_path.exists():
                backup_path = legacy_file.with_name(
                    f"{legacy_file.name}.migrated.{datetime.now().strftime('%Y%m%d%H%M%S')}"
                )
            try:
                legacy_file.replace(backup_path)
            except OSError:
                pass

    def _remove_legacy_storage_for_user(self, user_id: str) -> None:
        if self.legacy_config_file.exists() and user_id == "default_user":
            try:
                payload = json.loads(self.legacy_config_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = {}
            groups = payload.get("groups")
            if isinstance(groups, dict) and groups:
                payload["groups"] = {}
                try:
                    self.legacy_config_file.write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except OSError:
                    pass

        if not self.legacy_temp_file.exists():
            return
        try:
            payload = json.loads(self.legacy_temp_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return
        stale_ids = [
            temp_group_id
            for temp_group_id, manifest in payload.items()
            if isinstance(manifest, dict) and str(manifest.get("user_id") or "default_user") == user_id
        ]
        if not stale_ids:
            return
        for temp_group_id in stale_ids:
            payload.pop(temp_group_id, None)
        try:
            self.legacy_temp_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def prepare_video_group(
        self,
        video_paths: List[str],
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        self._cleanup_expired_temps()
        if len(video_paths) < 2 or len(video_paths) > 5:
            return False, "视频组上传数量必须在 2 到 5 个之间", None

        is_consistent, error_message = check_videos_orientation_consistent(video_paths)
        if not is_consistent:
            return False, error_message, None

        temp_group_id = str(uuid.uuid4())
        temp_dir = self._user_temp_root(user_id) / temp_group_id
        temp_dir.mkdir(parents=True, exist_ok=True)

        video_records: List[Dict[str, Any]] = []
        total_videos = len(video_paths)
        for index, source_path in enumerate(video_paths, start=1):
            source = Path(source_path)
            stored_name = f"video_{index}{source.suffix or '.mp4'}"
            stored_path = temp_dir / stored_name
            try:
                stored_path = self._normalize_uploaded_video(source, stored_path, index, total_videos)
                get_content_safety_service().assert_video_allowed(
                    stored_path,
                    user_id=user_id,
                    source_type="video_group_temp_upload",
                    source_id=temp_group_id,
                    display_name=source.name,
                )
                stored_name = stored_path.name
                thumb_name = f"video_{index}_thumb.jpg"
                thumb_path = temp_dir / thumb_name
                self._generate_thumbnail(stored_path, thumb_path)
                video_records.append(
                    self._extract_video_record(
                        index=index,
                        filename=stored_name,
                        thumbnail_filename=thumb_name,
                        file_path=stored_path,
                    )
                )
            except Exception:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise

        manifest = {
            "temp_group_id": temp_group_id,
            "created_at": self._now_iso(),
            "videos": [
                self._hydrate_video_record(
                    video,
                    user_id=user_id,
                    temp_group_id=temp_group_id,
                )
                for video in video_records
            ],
        }
        with get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO video_group_temp_uploads (
                    temp_group_id, user_id, videos_json, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    temp_group_id,
                    user_id,
                    self._serialize_videos(video_records),
                    manifest["created_at"],
                ),
            )
        return True, "视频组解析完成", manifest

    def get_temp_group(
        self,
        temp_group_id: str,
        user_id: str = "default_user",
    ) -> Optional[Dict[str, Any]]:
        row = self._get_temp_row(user_id, temp_group_id)
        if not row:
            return None
        videos = [
            self._hydrate_video_record(video, user_id=user_id, temp_group_id=temp_group_id)
            for video in self._deserialize_videos(str(row["videos_json"] or "[]"))
        ]
        return {
            "temp_group_id": temp_group_id,
            "created_at": str(row["created_at"] or self._now_iso()),
            "videos": videos,
        }

    @staticmethod
    def _validate_group_name(raw_name: str) -> Tuple[str, Optional[str]]:
        normalized = str(raw_name or "").strip()
        if not normalized:
            return "", "请输入视频组名称"
        if any(sep in normalized for sep in ("/", "\\")) or normalized in {".", ".."} or ".." in normalized:
            return "", "视频组名称不能包含斜杠或相对路径符号"
        if any(ord(ch) < 32 for ch in normalized):
            return "", "视频组名称不能包含控制字符"
        if normalized.lower() in {"list", "clear", "temp", "upload", "create", "merge"}:
            return "", f"视频组名称 '{normalized}' 为系统保留词，请更换其他名称"
        return normalized, None

    def discard_temp_group(self, temp_group_id: str, user_id: str = "default_user") -> None:
        safe_temp_id = str(temp_group_id or "").strip()
        if not safe_temp_id or "/" in safe_temp_id or "\\" in safe_temp_id or ".." in safe_temp_id:
            return
        with get_connection() as conn:
            conn.execute(
                """
                DELETE FROM video_group_temp_uploads
                WHERE user_id = ? AND temp_group_id = ?
                """,
                (user_id, safe_temp_id),
            )
        temp_dir = self._user_temp_root(user_id) / safe_temp_id
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)

    def get_temp_thumbnail_path(
        self,
        temp_group_id: str,
        filename: str,
        user_id: str = "default_user",
    ) -> Optional[str]:
        path = self._user_temp_root(user_id) / temp_group_id / filename
        return str(path) if path.exists() else None

    def create_video_group(
        self,
        name: str,
        video_paths: List[str],
        user_id: str = "default_user",
        scan_content: bool = True,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        normalized_name, name_error = self._validate_group_name(name)
        if name_error:
            return False, name_error, None
        if len(video_paths) < 2 or len(video_paths) > 5:
            return False, "视频组上传数量必须在 2 到 5 个之间", None
        if self._get_group_row(user_id, normalized_name):
            return False, f"视频组 '{normalized_name}' 已经存在", None

        is_consistent, error_message = check_videos_orientation_consistent(video_paths)
        if not is_consistent:
            return False, error_message, None

        group_id = str(uuid.uuid4())
        group_dir = self._user_dir(user_id) / normalized_name
        group_dir.mkdir(parents=True, exist_ok=True)
        try:
            video_records: List[Dict[str, Any]] = []
            for index, source_path in enumerate(video_paths, start=1):
                source = Path(source_path)
                stored_name = f"video_{index}{source.suffix or '.mp4'}"
                stored_path = group_dir / stored_name
                shutil.copy2(source, stored_path)
                if scan_content:
                    get_content_safety_service().assert_video_allowed(
                        stored_path,
                        user_id=user_id,
                        source_type="video_group_entry",
                        source_id=group_id,
                        display_name=source.name,
                    )
                thumb_name = f"video_{index}_thumb.jpg"
                thumb_path = group_dir / thumb_name
                self._generate_thumbnail(stored_path, thumb_path)
                video_records.append(
                    self._extract_video_record(
                        index=index,
                        filename=stored_name,
                        thumbnail_filename=thumb_name,
                        file_path=stored_path,
                    )
                )

            total_duration = sum(float(video.get("duration") or 0) for video in video_records)
            total_file_size = sum(int(video.get("file_size") or 0) for video in video_records)
            now = self._now_iso()
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO video_group_entries (
                        id, user_id, name, status, videos_json,
                        total_duration, total_file_size, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        group_id,
                        user_id,
                        normalized_name,
                        "ready",
                        self._serialize_videos(video_records),
                        total_duration,
                        total_file_size,
                        now,
                        now,
                    ),
                )
            row = self._get_group_row(user_id, normalized_name)
            return True, f"视频组 '{normalized_name}' 创建成功", self._row_to_group_info(row) if row else None
        except Exception as exc:
            if group_dir.exists():
                shutil.rmtree(group_dir, ignore_errors=True)
            message = str(exc).strip() or "创建视频组失败"
            return False, message, None

    def commit_video_group(
        self,
        temp_group_id: str,
        group_name: str,
        keep_indices: Optional[List[int]] = None,
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        row = self._get_temp_row(user_id, temp_group_id)
        if not row:
            return False, "暂存视频组不存在", None

        raw_videos = self._deserialize_videos(str(row["videos_json"] or "[]"))
        if keep_indices:
            keep_set = set(keep_indices)
            raw_videos = [video for video in raw_videos if int(video.get("index") or 0) in keep_set]
        if len(raw_videos) < 2 or len(raw_videos) > 5:
            return False, "视频组保留数量必须在 2 到 5 个之间", None

        temp_dir = self._user_temp_root(user_id) / temp_group_id
        source_paths = [str(temp_dir / str(video.get("filename") or "")) for video in raw_videos]
        success, message, group_info = self.create_video_group(
            group_name,
            source_paths,
            user_id=user_id,
            scan_content=False,
        )
        if success:
            self.discard_temp_group(temp_group_id, user_id=user_id)
        return success, message, group_info

    def list_video_groups(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM video_group_entries
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
                """,
                (user_id,),
            ).fetchall()
        return [self._row_to_group_info(row) for row in rows]

    def get_video_group(
        self,
        name: str,
        user_id: str = "default_user",
    ) -> Optional[Dict[str, Any]]:
        row = self._get_group_row(user_id, name)
        if not row:
            return None
        return self._row_to_group_info(row)

    def update_video_group(
        self,
        name: str,
        new_name: str,
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        row = self._get_group_row(user_id, name)
        if not row:
            return False, f"视频组 '{name}' 不存在", None

        normalized_name, name_error = self._validate_group_name(new_name)
        if name_error:
            return False, name_error, None
        if normalized_name != name and self._get_group_row(user_id, normalized_name):
            return False, f"视频组 '{normalized_name}' 已经存在", None

        source_dir = self._user_dir(user_id) / name
        target_dir = self._user_dir(user_id) / normalized_name
        try:
            if normalized_name != name and source_dir.exists():
                shutil.move(str(source_dir), str(target_dir))
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE video_group_entries
                    SET name = ?, updated_at = ?
                    WHERE user_id = ? AND name = ?
                    """,
                    (normalized_name, self._now_iso(), user_id, name),
                )
            updated = self._get_group_row(user_id, normalized_name)
            return True, "视频组信息已更新", self._row_to_group_info(updated) if updated else None
        except Exception as exc:
            return False, str(exc).strip() or "更新视频组失败", None

    def delete_video_group(
        self,
        name: str,
        user_id: str = "default_user",
    ) -> Tuple[bool, str]:
        row = self._get_group_row(user_id, name)
        if not row:
            return False, f"视频组 '{name}' 不存在"
        group_dir = self._user_dir(user_id) / name
        if group_dir.exists():
            shutil.rmtree(group_dir, ignore_errors=True)
        with get_connection() as conn:
            conn.execute(
                """
                DELETE FROM video_group_entries
                WHERE user_id = ? AND name = ?
                """,
                (user_id, name),
            )
        return True, f"视频组 '{name}' 删除成功"

    def clear_all_video_groups(self, user_id: str = "default_user") -> Tuple[bool, str, int]:
        groups = self.list_video_groups(user_id)
        cleared_count = len(groups)
        try:
            for group in groups:
                group_dir = self._user_dir(user_id) / str(group.get("name") or "")
                if group_dir.exists():
                    shutil.rmtree(group_dir, ignore_errors=True)

            temp_root = self._user_temp_root(user_id)
            if temp_root.exists():
                shutil.rmtree(temp_root, ignore_errors=True)
            temp_root.mkdir(parents=True, exist_ok=True)

            with get_connection() as conn:
                conn.execute(
                    "DELETE FROM video_group_entries WHERE user_id = ?",
                    (user_id,),
                )
                conn.execute(
                    "DELETE FROM video_group_temp_uploads WHERE user_id = ?",
                    (user_id,),
                )
            self._remove_legacy_storage_for_user(user_id)
            return True, f"已清空 {cleared_count} 个多镜头数字人", cleared_count
        except Exception as exc:
            return False, str(exc).strip() or "清空多镜头数字人失败", 0

    def get_thumbnail_path(
        self,
        name: str,
        filename: str,
        user_id: str = "default_user",
    ) -> Optional[str]:
        path = self._user_dir(user_id) / name / filename
        if not path.exists():
            row = self._get_group_row(user_id, name)
            if row:
                for video in self._deserialize_videos(str(row["videos_json"] or "[]")):
                    if str(video.get("thumbnail_filename") or "") != filename:
                        continue
                    video_path = self._user_dir(user_id) / name / str(video.get("filename") or "")
                    if video_path.exists():
                        self._generate_thumbnail(video_path, path)
                    break
        return str(path) if path.exists() else None

    def merge_videos(
        self,
        video_group_name: str,
        target_duration: float,
        user_id: str = "default_user",
        cut_tempo: Optional[str] = "knowledge",
    ) -> Tuple[bool, str, Optional[str], Optional[float]]:
        group = self.get_video_group(video_group_name, user_id=user_id)
        if not group:
            return False, f"视频组 '{video_group_name}' 不存在", None, None
        video_paths = [str(self._user_dir(user_id) / video_group_name / str(video.get("filename") or "")) for video in group.get("videos") or []]
        video_paths = [path for path in video_paths if Path(path).exists()]
        if not video_paths:
            return False, f"视频组 '{video_group_name}' 中没有有效视频文件", None, None
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = self._merged_root(user_id)
        output_path = output_dir / f"merged_{video_group_name}_{timestamp}.mp4"
        try:
            merger = VideoMerger(output_dir=str(output_dir))
            result = merger.merge_videos(
                video_paths=video_paths,
                target_duration=target_duration,
                output_path=str(output_path),
                cut_tempo=cut_tempo,
            )
            return True, "视频拼接成功", result["output_path"], result["total_duration"]
        except Exception as exc:
            return False, f"视频拼接失败: {str(exc)}", None, None


_video_group_service: Optional[VideoGroupService] = None


def get_video_group_service() -> VideoGroupService:
    global _video_group_service
    if _video_group_service is None:
        _video_group_service = VideoGroupService()
    return _video_group_service
