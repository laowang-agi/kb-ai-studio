from __future__ import annotations

import json
import mimetypes
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.api.task_manager import task_log
from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.reference_audio_normalizer import probe_audio, transcode_to_compatible_wav


class EmotionReferenceService:
    """Emotion reference service with per-user isolation."""

    def __init__(self) -> None:
        init_local_db()
        self.data_dir = get_data_dir()
        self._base_dir = self.data_dir / "emotion_reference"
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._normalize_stored_audio_paths()

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or "default_user").strip() or "default_user"

    def _user_audio_dir(self, user_id: str | None) -> Path:
        target = self._base_dir / self._resolve_user_id(user_id) / "audio"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _user_temp_dir(self, user_id: str | None) -> Path:
        target = self._base_dir / self._resolve_user_id(user_id) / "temp"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _to_stored_audio_path(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.data_dir.resolve()).as_posix()
        except ValueError:
            return str(resolved)

    def _resolve_stored_audio_path(self, stored_path: str, user_id: str | None = None) -> Path:
        raw = str(stored_path or "").strip()
        if not raw:
            return self._user_audio_dir(user_id) / ""

        path = Path(raw)
        if not path.is_absolute():
            return (self.data_dir / path).resolve()

        if path.exists():
            return path

        parts = path.parts
        lowered_parts = [part.lower() for part in parts]
        if "emotion_reference" in lowered_parts:
            marker_index = lowered_parts.index("emotion_reference")
            relocated = self.data_dir.joinpath(*parts[marker_index:])
            if relocated.exists():
                return relocated.resolve()

        packaged_path = self._user_audio_dir(user_id) / path.name
        if packaged_path.exists():
            return packaged_path.resolve()
        return path

    def _normalize_stored_audio_paths(self) -> None:
        with get_connection() as conn:
            rows = conn.execute("SELECT id, user_id, audio_path FROM emotion_reference_entries").fetchall()
            for row in rows:
                stored_path = str(row["audio_path"] or "")
                resolved_path = self._resolve_stored_audio_path(stored_path, row["user_id"])
                normalized_path = self._to_stored_audio_path(resolved_path)
                if normalized_path != stored_path:
                    conn.execute(
                        "UPDATE emotion_reference_entries SET audio_path = ? WHERE id = ?",
                        (normalized_path, row["id"]),
                    )

    def prepare_reference_audio(
        self,
        uploaded_path: str,
        original_filename: str,
        enhance_audio: bool = True,
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        from libs.kb_utils.audio_transcriber import AudioTranscriber

        resolved_user_id = self._resolve_user_id(user_id)
        self._cleanup_expired_temp_assets(resolved_user_id)
        source_path = Path(uploaded_path)
        if not source_path.exists():
            raise FileNotFoundError("上传的情感参考音频不存在")

        temp_id = uuid.uuid4().hex[:12]
        suffix = Path(original_filename or source_path.name).suffix or source_path.suffix or ".wav"
        temp_source_path = self._user_temp_dir(resolved_user_id) / f"{temp_id}_source{suffix.lower()}"
        normalized_path = self._user_temp_dir(resolved_user_id) / f"{temp_id}_normalized.wav"
        shutil.copy2(source_path, temp_source_path)
        try:
            source_duration = probe_audio(temp_source_path).duration_seconds
            transcode_to_compatible_wav(temp_source_path, normalized_path, duration_seconds=source_duration)
        except Exception:
            temp_source_path.unlink(missing_ok=True)
            normalized_path.unlink(missing_ok=True)
            source_path.unlink(missing_ok=True)
            raise

        task_log(
            "加载模型",
            "正在加载音频处理模型（首次约需 30 秒）",
            fields={"enhance_audio": bool(enhance_audio)},
            progress=0.10,
            progress_visible=True,
        )
        try:
            transcriber = AudioTranscriber(device="cuda:0")
        except Exception:
            temp_source_path.unlink(missing_ok=True)
            normalized_path.unlink(missing_ok=True)
            source_path.unlink(missing_ok=True)
            raise
        prepared_path = normalized_path
        processing_succeeded = False

        try:
            if enhance_audio:
                task_log(
                    "提纯",
                    "正在对情感参考音频进行提纯降噪",
                    fields={"enhance_audio": True},
                    progress=0.30,
                    progress_visible=True,
                )
                enhanced_path = transcriber.enhance_audio_file(normalized_path)
                if enhanced_path:
                    prepared_path = Path(enhanced_path)

            task_log(
                "整理",
                "提纯完成，正在整理情感参考音频",
                fields={"enhance_audio": bool(enhance_audio)},
                progress=0.70,
                progress_visible=True,
            )

            manifest = {
                "tempId": temp_id,
                "userId": resolved_user_id,
                "originalFilename": original_filename or source_path.name,
                "originalAudioPath": str(temp_source_path.resolve()),
                "normalizedAudioPath": str(normalized_path.resolve()),
                "preparedAudioPath": str(prepared_path.resolve()),
                "purificationEnabled": bool(enhance_audio),
                "createdAt": self._now_iso(),
            }
            self._write_manifest(temp_id, manifest, resolved_user_id)
            processing_succeeded = True
            task_log(
                "处理完成",
                "处理完成，情感参考已入库",
                fields={"enhance_audio": bool(enhance_audio)},
                progress=0.95,
                progress_visible=True,
            )
            return {
                "tempAudioId": temp_id,
                "audioUrl": f"/api/emotion-reference/temp-audio/{temp_id}",
                "sourceAudioFilename": manifest["originalFilename"],
                "purificationEnabled": manifest["purificationEnabled"],
            }
        finally:
            release = getattr(transcriber, "release", None)
            if callable(release):
                try:
                    release()
                except Exception:
                    pass
            if source_path.exists():
                try:
                    source_path.unlink()
                except Exception:
                    pass
            if not processing_succeeded:
                for cleanup_path in {temp_source_path, normalized_path, prepared_path}:
                    try:
                        cleanup_path.unlink(missing_ok=True)
                    except OSError:
                        pass

    def create_entry(self, name: str, description: str, temp_audio_id: str, user_id: str = "default_user") -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("情感名称不能为空")

        manifest = self._read_manifest(temp_audio_id, resolved_user_id)
        prepared_path = Path(str(manifest["preparedAudioPath"]))
        if not prepared_path.exists():
            raise FileNotFoundError("预处理音频不存在，请重新上传情感参考音频")

        entry_id = uuid.uuid4().hex[:12]
        suffix = prepared_path.suffix or ".wav"
        final_audio_path = self._user_audio_dir(resolved_user_id) / f"{entry_id}{suffix.lower()}"
        shutil.copy2(prepared_path, final_audio_path)

        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO emotion_reference_entries (
                    id, user_id, name, description, audio_path, source_audio_filename,
                    purification_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    resolved_user_id,
                    target_name,
                    str(description or "").strip(),
                    self._to_stored_audio_path(final_audio_path),
                    str(manifest.get("originalFilename", "") or ""),
                    1 if manifest.get("purificationEnabled") else 0,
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
                "purification_enabled": 1 if manifest.get("purificationEnabled") else 0,
                "created_at": now_str,
                "updated_at": now_str,
            }
        )

    def list_entries(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, description, audio_path, source_audio_filename,
                       purification_enabled, created_at, updated_at
                FROM emotion_reference_entries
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
                SELECT id, user_id, name, description, audio_path, source_audio_filename,
                       purification_enabled, created_at, updated_at
                FROM emotion_reference_entries
                WHERE id = ? AND user_id = ?
                """,
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
        return self._row_to_item(row) if row else None

    def delete_entry(self, entry_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        entry = self.get_entry(entry_id, resolved_user_id)
        if not entry:
            return False, "情感参考不存在"

        audio_path = Path(self.get_audio_path(entry_id, resolved_user_id))
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM emotion_reference_entries WHERE id = ? AND user_id = ?",
                (entry_id.strip(), resolved_user_id),
            )

        if audio_path.exists():
            try:
                audio_path.unlink()
            except Exception:
                pass

        return True, "删除成功"

    def clear_all_entries(self, user_id: str = "default_user") -> Tuple[bool, str, int]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, audio_path FROM emotion_reference_entries WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            conn.execute(
                "DELETE FROM emotion_reference_entries WHERE user_id = ?",
                (resolved_user_id,),
            )

        cleared_count = len(rows)
        for row in rows:
            audio_path = self._resolve_stored_audio_path(str(row["audio_path"] or ""), resolved_user_id)
            if audio_path.exists():
                try:
                    audio_path.unlink()
                except Exception:
                    pass

        return True, f"已清空 {cleared_count} 个情感参考", cleared_count

    def update_entry(self, entry_id: str, name: str, description: str, user_id: str = "default_user") -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_id = str(entry_id or "").strip()
        if not target_id:
            raise ValueError("情感参考 ID 不能为空")

        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("情感参考名称不能为空")

        existing = self.get_entry(target_id, resolved_user_id)
        if not existing:
            raise FileNotFoundError("情感参考不存在")

        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE emotion_reference_entries
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (target_name, str(description or "").strip(), now_str, target_id, resolved_user_id),
            )

        updated = self.get_entry(target_id, resolved_user_id)
        if not updated:
            raise FileNotFoundError("情感参考更新后读取失败")
        return updated

    def get_audio_path(self, entry_id: str, user_id: str = "default_user") -> str:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT audio_path FROM emotion_reference_entries WHERE id = ? AND user_id = ?",
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("情感参考音频不存在")
        return str(self._resolve_stored_audio_path(str(row["audio_path"]), resolved_user_id))

    def get_temp_audio_path(self, temp_audio_id: str, user_id: str = "default_user") -> str:
        manifest = self._read_manifest(temp_audio_id, user_id)
        audio_path = Path(str(manifest["preparedAudioPath"]))
        if not audio_path.exists():
            raise FileNotFoundError("临时情感参考音频不存在")
        return str(audio_path)

    @staticmethod
    def guess_mime_type(file_path: str) -> str:
        mime_type, _ = mimetypes.guess_type(file_path)
        return mime_type or "audio/wav"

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
            raise FileNotFoundError("临时情感参考记录不存在，请重新上传音频")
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
            str(manifest.get("normalizedAudioPath", "") or ""),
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

    @staticmethod
    def _row_to_item(row: Any) -> Dict[str, Any]:
        def get_value(key: str, default: Any = "") -> Any:
            if isinstance(row, dict):
                return row.get(key, default)
            return row[key] if row and key in row.keys() else default

        return {
            "id": get_value("id"),
            "name": get_value("name"),
            "description": get_value("description"),
            "audioUrl": f"/api/emotion-reference/audio/{get_value('id')}",
            "sourceAudioFilename": get_value("source_audio_filename"),
            "purificationEnabled": bool(get_value("purification_enabled", 1)),
            "createdAt": get_value("created_at"),
            "updatedAt": get_value("updated_at"),
        }

    @staticmethod
    def _now_display() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat()
