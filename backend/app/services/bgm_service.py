from __future__ import annotations

import json
import hashlib
import mimetypes
import random
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id


class BgmService:
    """Background music library and video-mixing service."""

    _ALLOWED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

    def __init__(self, data_dir: str | Path | None = None) -> None:
        init_local_db()
        if data_dir is None or str(data_dir).strip() in {"", "data"}:
            self.data_dir = get_data_dir()
        else:
            self.data_dir = Path(data_dir)

        self.bgm_dir = self.data_dir / "bgm"
        self.output_dir = self.data_dir / "output" / "bgm"
        self.bgm_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._mixer = None
        self._normalize_stored_audio_paths()

    def _user_temp_dir(self, user_id: str | None) -> Path:
        target = self.data_dir / "bgm_library" / self._resolve_user_id(user_id) / "temp"
        target.mkdir(parents=True, exist_ok=True)
        return target

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return normalize_user_id(user_id)

    @staticmethod
    def _safe_user_segment(user_id: str | None) -> str:
        resolved = normalize_user_id(user_id)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
        if resolved == DEFAULT_USER_ID:
            return safe
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        return f"{safe}-{digest}"

    def _user_output_dir(self, user_id: str | None) -> Path:
        resolved = self._resolve_user_id(user_id)
        target = self.output_dir if resolved == DEFAULT_USER_ID else self.output_dir / "_users" / self._safe_user_segment(resolved)
        target.mkdir(parents=True, exist_ok=True)
        return target

    @staticmethod
    def guess_mime_type(file_path: str) -> str:
        mime_type, _ = mimetypes.guess_type(file_path)
        return mime_type or "audio/mpeg"

    def _safe_relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(Path.cwd()))
        except ValueError:
            return str(path)

    def _to_stored_audio_path(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.data_dir.resolve()).as_posix()
        except ValueError:
            return str(resolved)

    def _resolve_stored_audio_path(self, stored_path: str) -> Path:
        raw = str(stored_path or "").strip()
        if not raw:
            return self.bgm_dir / ""

        path = Path(raw)
        if not path.is_absolute():
            return (self.data_dir / path).resolve()

        if path.exists():
            return path

        packaged_path = self.bgm_dir / path.name
        if packaged_path.exists():
            return packaged_path.resolve()
        return path

    def _normalize_stored_audio_paths(self) -> None:
        with get_connection() as conn:
            rows = conn.execute("SELECT id, audio_path FROM bgm_library_entries").fetchall()
            for row in rows:
                stored_path = str(row["audio_path"] or "")
                resolved_path = self._resolve_stored_audio_path(stored_path)
                normalized_path = self._to_stored_audio_path(resolved_path)
                if normalized_path != stored_path:
                    conn.execute(
                        "UPDATE bgm_library_entries SET audio_path = ? WHERE id = ?",
                        (normalized_path, row["id"]),
                    )

    def _get_mixer(self):
        if self._mixer is None:
            from libs.kb_utils.bgm_mixer import BGMMixer

            self._mixer = BGMMixer(bgm_dir=str(self.bgm_dir))
        return self._mixer

    @staticmethod
    def _now_display() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat()

    def _row_to_item(self, row: Any) -> Dict[str, Any]:
        def get_value(key: str, default: Any = "") -> Any:
            if isinstance(row, dict):
                return row.get(key, default)
            return row[key] if row and key in row.keys() else default

        return {
            "id": get_value("id"),
            "name": get_value("name"),
            "description": get_value("description"),
            "audioUrl": f"/api/bgm-library/audio/{get_value('id')}",
            "sourceAudioFilename": get_value("source_audio_filename"),
            "createdAt": get_value("created_at"),
            "updatedAt": get_value("updated_at"),
        }

    def _sync_legacy_entries(self, user_id: str) -> None:
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id != "default_user":
            return

        for audio_file in sorted(self.bgm_dir.iterdir()):
            if not audio_file.is_file() or audio_file.suffix.lower() not in self._ALLOWED_EXTENSIONS:
                continue

            with get_connection() as conn:
                exists = conn.execute(
                    """
                    SELECT 1 FROM bgm_library_entries
                    WHERE audio_path IN (?, ?) OR source_audio_filename = ?
                    """,
                    (
                        self._to_stored_audio_path(audio_file),
                        str(audio_file.resolve()),
                        audio_file.name,
                    ),
                ).fetchone()
                if exists:
                    continue

                now_str = self._now_display()
                conn.execute(
                    """
                    INSERT INTO bgm_library_entries (
                        id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex[:12],
                        resolved_user_id,
                        audio_file.stem,
                        "",
                        self._to_stored_audio_path(audio_file),
                        audio_file.name,
                        now_str,
                        now_str,
                    ),
                )

    def list_entries(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._sync_legacy_entries(resolved_user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
                FROM bgm_library_entries
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC, id DESC
                """,
                (resolved_user_id,),
            ).fetchall()
        return [self._row_to_item(row) for row in rows]

    def get_entry(self, entry_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
                FROM bgm_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (str(entry_id or "").strip(), resolved_user_id),
            ).fetchone()
        return self._row_to_item(row) if row else None

    def get_audio_path(self, entry_id: str, user_id: str = "default_user") -> str:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT audio_path FROM bgm_library_entries WHERE id = ? AND user_id = ?",
                (str(entry_id or "").strip(), resolved_user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("BGM 不存在")
        return str(self._resolve_stored_audio_path(str(row["audio_path"])))

    def prepare_bgm_audio(
        self,
        uploaded_path: str,
        original_filename: str,
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._cleanup_expired_temp_assets(resolved_user_id)
        source_path = Path(uploaded_path)
        if not source_path.exists():
            raise FileNotFoundError("上传的 BGM 音频不存在")

        suffix = Path(original_filename or source_path.name).suffix.lower() or source_path.suffix.lower() or ".mp3"
        if suffix not in self._ALLOWED_EXTENSIONS:
            raise ValueError(f"不支持的文件格式: {suffix}")

        temp_id = uuid.uuid4().hex[:12]
        temp_source_path = self._user_temp_dir(resolved_user_id) / f"{temp_id}_source{suffix}"
        shutil.copy2(source_path, temp_source_path)

        manifest = {
            "tempId": temp_id,
            "userId": resolved_user_id,
            "originalFilename": original_filename or source_path.name,
            "originalAudioPath": str(temp_source_path.resolve()),
            "preparedAudioPath": str(temp_source_path.resolve()),
            "createdAt": self._now_iso(),
        }
        self._write_manifest(temp_id, manifest, resolved_user_id)

        try:
            return {
                "tempAudioId": temp_id,
                "audioUrl": f"/api/bgm-library/temp-audio/{temp_id}",
                "sourceAudioFilename": manifest["originalFilename"],
            }
        finally:
            if source_path.exists():
                try:
                    source_path.unlink()
                except Exception:
                    pass

    def create_entry(
        self,
        name: str,
        description: str,
        temp_audio_id: str,
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("BGM 命名不能为空")

        manifest = self._read_manifest(temp_audio_id, resolved_user_id)
        prepared_path = Path(str(manifest["preparedAudioPath"]))
        if not prepared_path.exists():
            raise FileNotFoundError("预处理音频不存在，请重新上传 BGM")

        entry_id = uuid.uuid4().hex[:12]
        suffix = prepared_path.suffix or ".mp3"
        final_audio_path = self.bgm_dir / f"{entry_id}{suffix.lower()}"
        shutil.copy2(prepared_path, final_audio_path)

        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO bgm_library_entries (
                    id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    resolved_user_id,
                    target_name,
                    str(description or "").strip(),
                    self._to_stored_audio_path(final_audio_path),
                    str(manifest.get("originalFilename", "") or ""),
                    now_str,
                    now_str,
                ),
            )

        self._cleanup_temp_assets(temp_audio_id, resolved_user_id)
        return self.get_entry(entry_id, resolved_user_id) or self._row_to_item(
            {
                "id": entry_id,
                "user_id": resolved_user_id,
                "name": target_name,
                "description": str(description or "").strip(),
                "audio_path": self._to_stored_audio_path(final_audio_path),
                "source_audio_filename": str(manifest.get("originalFilename", "") or ""),
                "created_at": now_str,
                "updated_at": now_str,
            }
        )

    def get_temp_audio_path(self, temp_audio_id: str, user_id: str = "default_user") -> str:
        manifest = self._read_manifest(temp_audio_id, user_id)
        audio_path = Path(str(manifest["preparedAudioPath"]))
        if not audio_path.exists():
            raise FileNotFoundError("临时 BGM 音频不存在")
        return str(audio_path)

    def _manifest_path(self, temp_id: str, user_id: str) -> Path:
        return self._user_temp_dir(user_id) / f"{temp_id}.json"

    def _write_manifest(self, temp_id: str, payload: Dict[str, Any], user_id: str) -> None:
        self._manifest_path(temp_id, user_id).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _read_manifest(self, temp_id: str, user_id: str) -> Dict[str, Any]:
        manifest_path = self._manifest_path(temp_id, self._resolve_user_id(user_id))
        if not manifest_path.exists():
            raise FileNotFoundError("临时 BGM 记录不存在，请重新上传音频")
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    def discard_temp_audio(self, temp_id: str, user_id: str = "default_user") -> None:
        safe_id = str(temp_id or "").strip()
        if not safe_id or "/" in safe_id or "\\" in safe_id or ".." in safe_id:
            return
        self._cleanup_temp_assets(safe_id, self._resolve_user_id(user_id))

    def _cleanup_temp_assets(self, temp_id: str, user_id: str) -> None:
        try:
            manifest = self._read_manifest(temp_id, user_id)
        except FileNotFoundError:
            return

        cleanup_targets = {
            str(manifest.get("originalAudioPath", "") or ""),
            str(manifest.get("preparedAudioPath", "") or ""),
            str(self._manifest_path(temp_id, self._resolve_user_id(user_id))),
        }
        for target in cleanup_targets:
            if not target:
                continue
            path = Path(target)
            if path.exists():
                try:
                    path.unlink()
                except Exception:
                    pass

    def _cleanup_expired_temp_assets(self, user_id: str, hours: int = 24) -> None:
        temp_dir = self._user_temp_dir(user_id)
        cutoff = datetime.now() - timedelta(hours=hours)

        for manifest_path in sorted(temp_dir.glob("*.json"), key=lambda item: str(item)):
            created_at: datetime | None = None
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                raw_created_at = str(manifest.get("createdAt") or "").strip()
                if raw_created_at:
                    created_at = datetime.fromisoformat(raw_created_at)
            except Exception:
                created_at = None

            if created_at is None:
                try:
                    created_at = datetime.fromtimestamp(manifest_path.stat().st_mtime)
                except OSError:
                    continue

            if created_at < cutoff:
                self._cleanup_temp_assets(manifest_path.stem, user_id)

        for path in sorted(temp_dir.iterdir(), key=lambda item: str(item)):
            if not path.is_file() or path.suffix.lower() == ".json":
                continue
            try:
                modified_at = datetime.fromtimestamp(path.stat().st_mtime)
            except OSError:
                continue
            if modified_at < cutoff:
                try:
                    path.unlink()
                except Exception:
                    pass

    def save_bgm(
        self,
        file_path: str,
        *,
        name: str | None = None,
        description: str = "",
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        source_path = Path(file_path)
        if not source_path.exists():
            return {
                "success": False,
                "message": f"文件不存在: {file_path}",
                "path": None,
                "item": None,
            }

        suffix = source_path.suffix.lower()
        if suffix not in self._ALLOWED_EXTENSIONS:
            return {
                "success": False,
                "message": f"不支持的文件格式: {suffix}",
                "path": None,
                "item": None,
            }

        entry_id = uuid.uuid4().hex[:12]
        final_audio_path = self.bgm_dir / f"{entry_id}{suffix}"
        shutil.copy2(source_path, final_audio_path)

        target_name = str(name or source_path.stem).strip() or source_path.stem
        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO bgm_library_entries (
                    id, user_id, name, description, audio_path, source_audio_filename, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    resolved_user_id,
                    target_name,
                    str(description or "").strip(),
                    self._to_stored_audio_path(final_audio_path),
                    source_path.name,
                    now_str,
                    now_str,
                ),
            )

        item = self.get_entry(entry_id, resolved_user_id)
        return {
            "success": True,
            "message": "BGM 保存成功",
            "path": self._safe_relative_path(final_audio_path),
            "item": item,
        }

    def update_entry(
        self,
        entry_id: str,
        *,
        name: str,
        description: str = "",
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_id = str(entry_id or "").strip()
        target_name = str(name or "").strip()
        if not target_id:
            raise ValueError("BGM ID 不能为空")
        if not target_name:
            raise ValueError("BGM 命名不能为空")

        existing = self.get_entry(target_id, resolved_user_id)
        if not existing:
            raise FileNotFoundError("BGM 不存在")

        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE bgm_library_entries
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (target_name, str(description or "").strip(), now_str, target_id, resolved_user_id),
            )

        updated = self.get_entry(target_id, resolved_user_id)
        if not updated:
            raise FileNotFoundError("BGM 更新失败")
        return updated

    def delete_entry(self, entry_id: str, user_id: str = "default_user") -> tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        existing = self.get_entry(entry_id, resolved_user_id)
        if not existing:
            return False, "BGM 不存在"

        audio_path = Path(self.get_audio_path(entry_id, resolved_user_id))
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM bgm_library_entries WHERE id = ? AND user_id = ?",
                (str(entry_id or "").strip(), resolved_user_id),
            )

        if audio_path.exists():
            try:
                audio_path.unlink()
            except Exception:
                pass

        return True, "BGM 删除成功"

    def clear_all_entries(self, user_id: str = "default_user") -> tuple[bool, str, int]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._sync_legacy_entries(resolved_user_id)
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, audio_path FROM bgm_library_entries WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            conn.execute(
                "DELETE FROM bgm_library_entries WHERE user_id = ?",
                (resolved_user_id,),
            )

        cleared_count = len(rows)
        for row in rows:
            audio_path = self._resolve_stored_audio_path(str(row["audio_path"] or ""))
            if audio_path.exists():
                try:
                    audio_path.unlink()
                except Exception:
                    pass

        return True, f"已清空 {cleared_count} 首背景音乐", cleared_count

    def list_bgm(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for item in self.list_entries(user_id):
            try:
                audio_path = Path(self.get_audio_path(item["id"], user_id))
            except FileNotFoundError:
                continue
            stat = audio_path.stat() if audio_path.exists() else None
            result.append(
                {
                    "name": item["name"],
                    "filename": audio_path.name,
                    "path": self._safe_relative_path(audio_path),
                    "ext": audio_path.suffix,
                    "size": stat.st_size if stat else 0,
                    "modified": stat.st_mtime if stat else 0,
                }
            )
        return result

    def delete_bgm(self, filename: str, user_id: str = "default_user") -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target = str(filename or "").strip()
        if not target:
            return {"success": False, "message": "文件名不能为空"}

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, audio_path
                FROM bgm_library_entries
                WHERE user_id = ?
                  AND (
                    source_audio_filename = ?
                    OR audio_path LIKE ?
                  )
                LIMIT 1
                """,
                (resolved_user_id, target, f"%{target}"),
            ).fetchone()

        if row:
            success, message = self.delete_entry(str(row["id"]), resolved_user_id)
            return {"success": success, "message": message}

        legacy_path = self.bgm_dir / target
        if not legacy_path.exists():
            return {"success": False, "message": f"文件不存在: {target}"}

        try:
            legacy_path.unlink()
            return {"success": True, "message": "BGM 删除成功"}
        except Exception as exc:
            return {"success": False, "message": f"删除 BGM 失败: {str(exc)}"}

    def get_random_bgm(self, user_id: str = "default_user") -> Dict[str, Any]:
        items = self.list_entries(user_id)
        if not items:
            return {
                "success": False,
                "message": "BGM 库中还没有音频文件",
                "bgm": None,
            }

        item = random.choice(items)
        audio_path = Path(self.get_audio_path(item["id"], user_id))
        return {
            "success": True,
            "message": "随机选择成功",
            "bgm": {
                "id": item["id"],
                "name": item["name"],
                "filename": audio_path.name,
                "path": self._safe_relative_path(audio_path),
                "ext": audio_path.suffix,
            },
        }

    def add_bgm(
        self,
        video_path: str,
        bgm_path: Optional[str] = None,
        random_bgm: bool = False,
        volume: float = 0.3,
        original_volume: float = 1.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        output_path: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> Dict[str, Any]:
        try:
            resolved_user_id = self._resolve_user_id(user_id)
            input_path = Path(video_path)
            if not input_path.is_absolute():
                input_path = Path.cwd() / input_path

            if not input_path.exists():
                return {
                    "success": False,
                    "message": f"视频文件不存在: {video_path}",
                    "output_path": None,
                    "bgm_used": None,
                }

            mixer = self._get_mixer()
            final_bgm_path: Path | None = None

            if random_bgm:
                user_entries = self.list_entries(resolved_user_id)
                if user_entries:
                    picked = random.choice(user_entries)
                    final_bgm_path = Path(self.get_audio_path(str(picked["id"]), resolved_user_id))
                elif resolved_user_id == DEFAULT_USER_ID:
                    final_bgm_path = mixer.get_random_bgm()
                if not final_bgm_path:
                    return {
                        "success": False,
                        "message": "BGM 目录中没有音频文件",
                        "output_path": None,
                        "bgm_used": None,
                    }
            elif bgm_path:
                bgm_file = Path(bgm_path)
                if not bgm_file.is_absolute():
                    bgm_file = Path.cwd() / bgm_file
                if not bgm_file.exists():
                    return {
                        "success": False,
                        "message": f"BGM 文件不存在: {bgm_path}",
                        "output_path": None,
                        "bgm_used": None,
                    }
                final_bgm_path = bgm_file
            else:
                return {
                    "success": False,
                    "message": "必须指定 bgm_path 或启用 random_bgm",
                    "output_path": None,
                    "bgm_used": None,
                }

            if output_path:
                output_path_obj = Path(output_path)
                if not output_path_obj.is_absolute():
                    output_path_obj = Path.cwd() / output_path_obj
                output_path_obj.parent.mkdir(parents=True, exist_ok=True)
            else:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                output_filename = f"{input_path.stem}_bgm_{timestamp}{input_path.suffix}"
                output_path_obj = self._user_output_dir(resolved_user_id) / output_filename

            result_path = mixer.add_bgm_to_video(
                video_path=str(input_path),
                bgm_path=str(final_bgm_path),
                output_path=str(output_path_obj),
                bgm_volume=volume,
                original_volume=original_volume,
                fade_in=fade_in,
                fade_out=fade_out,
            )

            return {
                "success": True,
                "message": "BGM 添加成功",
                "output_path": self._safe_relative_path(Path(result_path)),
                "bgm_used": self._safe_relative_path(final_bgm_path) if final_bgm_path else None,
            }
        except Exception as exc:
            import traceback

            error_details = traceback.format_exc()
            print("[ERROR] 添加 BGM 失败:")
            print(error_details)
            return {
                "success": False,
                "message": f"添加 BGM 失败: {str(exc)}",
                "output_path": None,
                "bgm_used": None,
                "error_details": error_details,
            }

