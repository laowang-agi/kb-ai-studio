from __future__ import annotations

import json
import mimetypes
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.api.task_manager import task_log
from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.reference_audio_normalizer import probe_audio, transcode_to_compatible_wav
from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path


_MIN_REFERENCE_AUDIO_SECONDS = 3.0
_MAX_REFERENCE_AUDIO_SECONDS = 10.0
_SAFE_REFERENCE_AUDIO_SECONDS = 9.0
_FFMPEG_TIMEOUT_SECONDS = 60


class VoiceLibraryService:
    """Voice library service with per-user isolation."""

    def __init__(self) -> None:
        init_local_db()
        self.data_dir = get_data_dir()
        self._base_dir = self.data_dir / "voice_library"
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
        if "voice_library" in lowered_parts:
            marker_index = lowered_parts.index("voice_library")
            relocated = self.data_dir.joinpath(*parts[marker_index:])
            if relocated.exists():
                return relocated.resolve()

        packaged_path = self._user_audio_dir(user_id) / path.name
        if packaged_path.exists():
            return packaged_path.resolve()
        return path

    def _normalize_stored_audio_paths(self) -> None:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, user_id, audio_path, tts_reference_audio_path FROM voice_library_entries"
            ).fetchall()
            for row in rows:
                stored_path = str(row["audio_path"] or "")
                resolved_path = self._resolve_stored_audio_path(stored_path, row["user_id"])
                normalized_path = self._to_stored_audio_path(resolved_path)
                if normalized_path != stored_path:
                    conn.execute(
                        "UPDATE voice_library_entries SET audio_path = ? WHERE id = ?",
                        (normalized_path, row["id"]),
                    )
                tts_stored_path = str(row["tts_reference_audio_path"] or "")
                if not tts_stored_path:
                    continue
                tts_resolved_path = self._resolve_stored_audio_path(tts_stored_path, row["user_id"])
                tts_normalized_path = self._to_stored_audio_path(tts_resolved_path)
                if tts_normalized_path != tts_stored_path:
                    conn.execute(
                        "UPDATE voice_library_entries SET tts_reference_audio_path = ? WHERE id = ?",
                        (tts_normalized_path, row["id"]),
                    )

    def prepare_reference_audio(
        self,
        uploaded_path: str,
        original_filename: str,
        enhance_audio: bool = True,
        recognize_text: bool = True,
        user_id: str = "default_user",
    ) -> Dict[str, Any]:
        from libs.kb_utils.audio_transcriber import AudioTranscriber

        resolved_user_id = self._resolve_user_id(user_id)
        self._cleanup_expired_temp_assets(resolved_user_id)
        source_path = Path(uploaded_path)
        if not source_path.exists():
            raise FileNotFoundError("上传的音频文件不存在")

        temp_id = uuid.uuid4().hex[:12]
        suffix = Path(original_filename or source_path.name).suffix or source_path.suffix or ".wav"
        temp_source_path = self._user_temp_dir(resolved_user_id) / f"{temp_id}_source{suffix.lower()}"
        transcriber = None
        prepared_path = temp_source_path
        normalized_path = self._user_temp_dir(resolved_user_id) / f"{temp_id}_normalized.wav"
        reference_input_path = normalized_path
        recognized_text = ""
        source_duration = 0.0
        prepared_duration = 0.0
        reference_optimized = False
        processing_succeeded = False

        try:
            shutil.copy2(source_path, temp_source_path)
            source_duration = self._probe_audio_duration(temp_source_path)

            if source_duration < _MIN_REFERENCE_AUDIO_SECONDS:
                raise ValueError(
                    f"参考音频时长为 {source_duration:.2f} 秒，少于 3 秒无法使用；"
                    "请上传 3–10 秒的清晰单人人声（建议 5–10 秒）"
                )

            clip_start = None
            clip_duration = None
            if source_duration > _MAX_REFERENCE_AUDIO_SECONDS:
                task_log(
                    "优化参考音频",
                    "参考音频较长，正在自动截取安全片段",
                    fields={
                        "source_duration_seconds": round(source_duration, 3),
                        "target_duration_seconds": _SAFE_REFERENCE_AUDIO_SECONDS,
                    },
                    progress=0.08,
                    progress_visible=True,
                )
                clip_start = max(0.0, (source_duration - _SAFE_REFERENCE_AUDIO_SECONDS) / 2.0)
                clip_duration = _SAFE_REFERENCE_AUDIO_SECONDS
                reference_optimized = True

            reference_input_path = transcode_to_compatible_wav(
                temp_source_path,
                normalized_path,
                start_seconds=clip_start,
                duration_seconds=clip_duration or source_duration,
            )

            should_recognize = bool(recognize_text) or reference_optimized
            task_log(
                "加载模型",
                "正在加载识别模型（首次约需 30 秒）",
                fields={"enhance_audio": bool(enhance_audio), "recognize_text": should_recognize},
                progress=0.10,
                progress_visible=True,
            )
            transcriber = AudioTranscriber(device="cuda:0")

            if enhance_audio:
                task_log(
                    "提纯",
                    "正在对参考音频进行提纯降噪",
                    fields={"enhance_audio": True},
                    progress=0.30,
                    progress_visible=True,
                )
                enhanced_path = transcriber.enhance_audio_file(reference_input_path)
                if enhanced_path:
                    prepared_path = Path(enhanced_path)
                else:
                    prepared_path = reference_input_path
            else:
                prepared_path = reference_input_path

            if should_recognize:
                task_log(
                    "识别",
                    "提纯完成，正在识别参考文本",
                    fields={"recognize_text": True},
                    progress=0.70,
                    progress_visible=True,
                )
                recognized_text = str(transcriber.transcribe(prepared_path, language="auto")).strip()
                if reference_optimized and not recognized_text:
                    raise ValueError("安全片段未识别到有效人声，请上传一段 3–10 秒的清晰人声后重试")

            prepared_duration = self._probe_audio_duration(prepared_path)

            manifest = {
                "tempId": temp_id,
                "userId": resolved_user_id,
                "originalFilename": original_filename or source_path.name,
                "originalAudioPath": str(temp_source_path.resolve()),
                "referenceInputAudioPath": str(reference_input_path.resolve()),
                "preparedAudioPath": str(prepared_path.resolve()),
                "recognizedText": recognized_text,
                "purificationEnabled": bool(enhance_audio),
                "recognitionEnabled": should_recognize,
                "sourceDurationSeconds": round(source_duration, 3),
                "preparedDurationSeconds": round(prepared_duration, 3),
                "referenceOptimized": reference_optimized,
                "createdAt": self._now_iso(),
            }
            self._write_manifest(temp_id, manifest, resolved_user_id)
            processing_succeeded = True
            task_log(
                "处理完成",
                "识别完成，音色已入库",
                fields={
                    "enhance_audio": bool(enhance_audio),
                    "recognize_text": should_recognize,
                    "recognized_chars": len(recognized_text),
                    "reference_optimized": reference_optimized,
                    "source_duration_seconds": round(source_duration, 3),
                    "prepared_duration_seconds": round(prepared_duration, 3),
                },
                progress=0.95,
                progress_visible=True,
            )
            return {
                "tempAudioId": temp_id,
                "audioUrl": f"/api/voice-library/temp-audio/{temp_id}",
                "recognizedText": recognized_text,
                "sourceAudioFilename": manifest["originalFilename"],
                "purificationEnabled": manifest["purificationEnabled"],
                "recognitionEnabled": manifest["recognitionEnabled"],
                "sourceDurationSeconds": manifest["sourceDurationSeconds"],
                "preparedDurationSeconds": manifest["preparedDurationSeconds"],
                "referenceOptimized": manifest["referenceOptimized"],
            }
        finally:
            release = getattr(transcriber, "release", None) if transcriber is not None else None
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
                self._cleanup_processing_paths(
                    temp_source_path,
                    reference_input_path,
                    prepared_path,
                    self._manifest_path(temp_id, resolved_user_id),
                )

    def create_entry(self, name: str, reference_text: str, temp_audio_id: str, user_id: str = "default_user") -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("音色名称不能为空")

        manifest = self._read_manifest(temp_audio_id, resolved_user_id)
        prepared_path = Path(str(manifest["preparedAudioPath"]))
        if not prepared_path.exists():
            raise FileNotFoundError("预处理音频不存在，请重新上传参考音频")

        requested_reference_text = str(reference_text or "").strip()
        reference_optimized = bool(manifest.get("referenceOptimized"))
        aligned_reference_text = ""
        if reference_optimized:
            aligned_reference_text = str(manifest.get("recognizedText") or "").strip()
            if not aligned_reference_text:
                raise ValueError("安全片段缺少匹配的参考文本，请重新上传一段 3–10 秒的清晰人声")

        library_source_path = prepared_path
        if reference_optimized:
            library_source_path = Path(str(manifest.get("originalAudioPath") or ""))
            if not library_source_path.exists():
                raise FileNotFoundError("原始参考音频不存在，请重新上传参考音频")
        entry_id = uuid.uuid4().hex[:12]
        suffix = library_source_path.suffix or ".wav"
        final_audio_path = self._user_audio_dir(resolved_user_id) / f"{entry_id}{suffix.lower()}"
        final_tts_reference_path: Path | None = None
        shutil.copy2(library_source_path, final_audio_path)
        if reference_optimized:
            final_tts_reference_path = self._user_audio_dir(resolved_user_id) / f"{entry_id}_tts_reference.wav"
            try:
                shutil.copy2(prepared_path, final_tts_reference_path)
            except Exception:
                self._cleanup_processing_paths(final_audio_path, final_tts_reference_path)
                raise

        now_str = self._now_display()
        supported_engines = ["indextts2", "cosyvoice3"]
        stored_tts_reference_path = (
            self._to_stored_audio_path(final_tts_reference_path) if final_tts_reference_path is not None else ""
        )
        tts_reference_duration = float(manifest.get("preparedDurationSeconds") or 0.0) if reference_optimized else 0.0

        try:
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO voice_library_entries (
                        id, user_id, name, reference_text, audio_path,
                        tts_reference_audio_path, tts_reference_text, tts_reference_duration,
                        source_audio_filename, supported_engines_json,
                        purification_enabled, recognition_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        resolved_user_id,
                        target_name,
                        requested_reference_text,
                        self._to_stored_audio_path(final_audio_path),
                        stored_tts_reference_path,
                        aligned_reference_text,
                        tts_reference_duration,
                        str(manifest.get("originalFilename", "") or ""),
                        json.dumps(supported_engines, ensure_ascii=False),
                        1 if manifest.get("purificationEnabled") else 0,
                        1 if manifest.get("recognitionEnabled") else 0,
                        now_str,
                        now_str,
                    ),
                )
        except Exception:
            cleanup_paths = [final_audio_path]
            if final_tts_reference_path is not None:
                cleanup_paths.append(final_tts_reference_path)
            self._cleanup_processing_paths(*cleanup_paths)
            raise

        self._cleanup_temp_assets(temp_audio_id, resolved_user_id)
        return self.get_entry(entry_id, resolved_user_id) or self._row_to_item(
            {
                "id": entry_id,
                "user_id": resolved_user_id,
                "name": target_name,
                "reference_text": requested_reference_text,
                "audio_path": self._to_stored_audio_path(final_audio_path),
                "tts_reference_audio_path": stored_tts_reference_path,
                "tts_reference_text": aligned_reference_text,
                "tts_reference_duration": tts_reference_duration,
                "source_audio_filename": str(manifest.get("originalFilename", "") or ""),
                "supported_engines_json": json.dumps(supported_engines, ensure_ascii=False),
                "purification_enabled": 1 if manifest.get("purificationEnabled") else 0,
                "recognition_enabled": 1 if manifest.get("recognitionEnabled") else 0,
                "created_at": now_str,
                "updated_at": now_str,
            }
        )

    def list_entries(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, reference_text, audio_path, source_audio_filename,
                       supported_engines_json, purification_enabled, recognition_enabled,
                       created_at, updated_at
                FROM voice_library_entries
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
                SELECT id, user_id, name, reference_text, audio_path, source_audio_filename,
                       supported_engines_json, purification_enabled, recognition_enabled,
                       created_at, updated_at
                FROM voice_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
        return self._row_to_item(row) if row else None

    def delete_entry(self, entry_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        entry = self.get_entry(entry_id, resolved_user_id)
        if not entry:
            return False, "音色不存在"

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT audio_path, tts_reference_audio_path
                FROM voice_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
            conn.execute(
                "DELETE FROM voice_library_entries WHERE id = ? AND user_id = ?",
                (entry_id.strip(), resolved_user_id),
            )

        if row:
            for stored_path in (row["audio_path"], row["tts_reference_audio_path"]):
                raw_path = str(stored_path or "")
                if not raw_path:
                    continue
                audio_path = self._resolve_stored_audio_path(raw_path, resolved_user_id)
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
                """
                SELECT id, audio_path, tts_reference_audio_path
                FROM voice_library_entries
                WHERE user_id = ?
                """,
                (resolved_user_id,),
            ).fetchall()
            conn.execute(
                "DELETE FROM voice_library_entries WHERE user_id = ?",
                (resolved_user_id,),
            )

        cleared_count = len(rows)
        for row in rows:
            for stored_path in (row["audio_path"], row["tts_reference_audio_path"]):
                raw_path = str(stored_path or "")
                if not raw_path:
                    continue
                audio_path = self._resolve_stored_audio_path(raw_path, resolved_user_id)
                if audio_path.exists():
                    try:
                        audio_path.unlink()
                    except Exception:
                        pass

        return True, f"已清空 {cleared_count} 个音色", cleared_count

    def update_entry(self, entry_id: str, name: str, reference_text: str, user_id: str = "default_user") -> Dict[str, Any]:
        resolved_user_id = self._resolve_user_id(user_id)
        target_id = str(entry_id or "").strip()
        if not target_id:
            raise ValueError("音色 ID 不能为空")

        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("音色名称不能为空")

        existing = self.get_entry(target_id, resolved_user_id)
        if not existing:
            raise FileNotFoundError("音色不存在")

        now_str = self._now_display()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE voice_library_entries
                SET name = ?, reference_text = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (target_name, str(reference_text or "").strip(), now_str, target_id, resolved_user_id),
            )

        updated = self.get_entry(target_id, resolved_user_id)
        if not updated:
            raise FileNotFoundError("音色更新后读取失败")
        return updated

    def get_audio_path(self, entry_id: str, user_id: str = "default_user") -> str:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT audio_path FROM voice_library_entries WHERE id = ? AND user_id = ?",
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("音色音频不存在")
        return str(self._resolve_stored_audio_path(str(row["audio_path"]), resolved_user_id))

    def get_preview_audio_path(self, entry_id: str, user_id: str = "default_user") -> str:
        """Return a browser-compatible derivative without replacing the source asset."""
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT audio_path, tts_reference_audio_path
                FROM voice_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (entry_id.strip(), resolved_user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("音色音频不存在")
        source_path = self._resolve_stored_audio_path(str(row["audio_path"]), resolved_user_id)
        preview_stored_path = str(row["tts_reference_audio_path"] or "").strip()
        if preview_stored_path:
            preview_path = self._resolve_stored_audio_path(preview_stored_path, resolved_user_id)
            if preview_path.is_file():
                return str(preview_path)
        return str(source_path)

    def get_temp_audio_path(self, temp_audio_id: str, user_id: str = "default_user") -> str:
        manifest = self._read_manifest(temp_audio_id, user_id)
        audio_path = Path(str(manifest["preparedAudioPath"]))
        if not audio_path.exists():
            raise FileNotFoundError("临时音频不存在")
        return str(audio_path)

    def ensure_safe_tts_reference(
        self,
        entry_id: str,
        user_id: str = "default_user",
        *,
        require_reference_text: bool = True,
    ) -> Dict[str, Any]:
        """Return a bounded TTS reference while preserving the user's original asset.

        Existing long entries are migrated lazily into a separate 9-second WAV plus
        an ASR transcript generated from that exact derivative. The original
        ``audio_path`` and ``reference_text`` columns are never overwritten. IndexTTS
        V2 callers can opt out of filling missing text for an already-safe short
        reference, because that engine only consumes the audio. Long references are
        still clipped and transcribed so the shared derivative remains valid for V3.
        """

        resolved_user_id = self._resolve_user_id(user_id)
        target_id = str(entry_id or "").strip()
        if not target_id:
            raise ValueError("音色 ID 不能为空")

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, audio_path, reference_text,
                       tts_reference_audio_path, tts_reference_text, tts_reference_duration
                FROM voice_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (target_id, resolved_user_id),
            ).fetchone()
        if not row:
            raise FileNotFoundError("音色不存在")

        cached_stored_path = str(row["tts_reference_audio_path"] or "")
        cached_text = str(row["tts_reference_text"] or "").strip()
        cached_duration = float(row["tts_reference_duration"] or 0.0)
        if cached_stored_path and cached_text:
            cached_path = self._resolve_stored_audio_path(cached_stored_path, resolved_user_id)
            if cached_path.is_file():
                cached_is_derivative = cached_path.resolve() != self._resolve_stored_audio_path(
                    str(row["audio_path"] or ""),
                    resolved_user_id,
                ).resolve()
                if cached_duration <= 0:
                    cached_duration = self._probe_audio_duration(cached_path)
                if cached_duration <= _MAX_REFERENCE_AUDIO_SECONDS:
                    return self._safe_reference_result(
                        cached_path,
                        cached_text,
                        source_duration=None,
                        prepared_duration=cached_duration,
                        optimized=cached_is_derivative,
                        migrated=False,
                        cached=True,
                    )

        original_path = self._resolve_stored_audio_path(str(row["audio_path"] or ""), resolved_user_id)
        if not original_path.is_file():
            raise FileNotFoundError("音色原始音频不存在，请重新添加该音色")
        source_duration = self._probe_audio_duration(original_path)
        if source_duration <= _MAX_REFERENCE_AUDIO_SECONDS:
            original_reference_text = str(row["reference_text"] or "").strip()
            if original_reference_text:
                return self._safe_reference_result(
                    original_path,
                    original_reference_text,
                    source_duration=source_duration,
                    prepared_duration=source_duration,
                    optimized=False,
                    migrated=False,
                    cached=False,
                )

            if not require_reference_text:
                return self._safe_reference_result(
                    original_path,
                    "",
                    source_duration=source_duration,
                    prepared_duration=source_duration,
                    optimized=False,
                    migrated=False,
                    cached=False,
                )

            task_log(
                "补全参考文本",
                "参考音频缺少匹配文案，正在使用本机 CPU 自动识别",
                fields={
                    "entry_id": target_id,
                    "source_duration_seconds": round(source_duration, 3),
                },
                progress=0.12,
                progress_visible=True,
            )
            aligned_text = self.transcribe_tts_reference_on_cpu(original_path)
            stored_original_path = self._to_stored_audio_path(original_path)
            with get_connection() as conn:
                cursor = conn.execute(
                    """
                    UPDATE voice_library_entries
                    SET tts_reference_audio_path = ?,
                        tts_reference_text = ?,
                        tts_reference_duration = ?
                    WHERE id = ? AND user_id = ?
                      AND tts_reference_audio_path = ? AND tts_reference_text = ?
                    """,
                    (
                        stored_original_path,
                        aligned_text,
                        source_duration,
                        target_id,
                        resolved_user_id,
                        cached_stored_path,
                        cached_text,
                    ),
                )
                cache_persisted = cursor.rowcount == 1

            if cache_persisted:
                return self._safe_reference_result(
                    original_path,
                    aligned_text,
                    source_duration=source_duration,
                    prepared_duration=source_duration,
                    optimized=False,
                    migrated=True,
                    cached=False,
                )

            concurrent_result = self._read_cached_tts_reference(
                target_id,
                resolved_user_id,
                source_duration=source_duration,
            )
            if concurrent_result is not None:
                return concurrent_result
            raise RuntimeError("音色参考文本正在被其他任务更新，请稍后重试")

        migration_id = uuid.uuid4().hex[:10]
        temp_clip_path = self._user_temp_dir(resolved_user_id) / f"{target_id}_{migration_id}_tts_reference.wav"
        final_clip_path = self._user_audio_dir(resolved_user_id) / f"{target_id}_{migration_id}_tts_reference.wav"
        migration_persisted = False
        race_lost = False

        task_log(
            "优化参考音频",
            "历史参考音频较长，正在生成安全片段并重新识别文本",
            fields={
                "entry_id": target_id,
                "source_duration_seconds": round(source_duration, 3),
                "target_duration_seconds": _SAFE_REFERENCE_AUDIO_SECONDS,
            },
            progress=0.12,
            progress_visible=True,
        )
        try:
            self._create_safe_reference_clip(original_path, source_duration, temp_clip_path)
            aligned_text = self.transcribe_tts_reference_on_cpu(temp_clip_path)
            prepared_duration = self._probe_audio_duration(temp_clip_path)
            shutil.copy2(temp_clip_path, final_clip_path)
            stored_final_path = self._to_stored_audio_path(final_clip_path)

            with get_connection() as conn:
                cursor = conn.execute(
                    """
                    UPDATE voice_library_entries
                    SET tts_reference_audio_path = ?,
                        tts_reference_text = ?,
                        tts_reference_duration = ?
                    WHERE id = ? AND user_id = ?
                      AND tts_reference_audio_path = ? AND tts_reference_text = ?
                    """,
                    (
                        stored_final_path,
                        aligned_text,
                        prepared_duration,
                        target_id,
                        resolved_user_id,
                        cached_stored_path,
                        cached_text,
                    ),
                )
                race_lost = cursor.rowcount != 1
                migration_persisted = not race_lost

            if not race_lost:
                return self._safe_reference_result(
                    final_clip_path,
                    aligned_text,
                    source_duration=source_duration,
                    prepared_duration=prepared_duration,
                    optimized=True,
                    migrated=True,
                    cached=False,
                )
        finally:
            self._cleanup_processing_paths(temp_clip_path)
            if not migration_persisted:
                self._cleanup_processing_paths(final_clip_path)

        if race_lost:
            concurrent_result = self._read_cached_tts_reference(
                target_id,
                resolved_user_id,
                source_duration=source_duration,
            )
            if concurrent_result is not None:
                return concurrent_result
            raise RuntimeError("音色安全参考正在被其他任务更新，请稍后重试")

        raise RuntimeError("生成安全参考音频失败，请重新添加一段 3–10 秒的清晰人声")

    @staticmethod
    def transcribe_tts_reference_on_cpu(audio_path: str | Path) -> str:
        from libs.kb_utils.audio_transcriber import AudioTranscriber

        transcriber = None
        try:
            # This method is called immediately before a TTS GPU task. Keep ASR
            # on CPU so missing metadata can never trigger another CUDA model.
            transcriber = AudioTranscriber(device="cpu")
            recognized_text = str(transcriber.transcribe(Path(audio_path), language="auto")).strip()
        except Exception as exc:
            raise ValueError("未能识别参考音频中的有效人声，请重新添加一段 3–10 秒的清晰人声") from exc
        finally:
            release = getattr(transcriber, "release", None) if transcriber is not None else None
            if callable(release):
                release()
        if not recognized_text:
            raise ValueError("未能识别参考音频中的有效人声，请重新添加一段 3–10 秒的清晰人声")
        return recognized_text

    def _read_cached_tts_reference(
        self,
        entry_id: str,
        user_id: str,
        *,
        source_duration: float | None,
    ) -> Dict[str, Any] | None:
        with get_connection() as conn:
            current = conn.execute(
                """
                SELECT audio_path, tts_reference_audio_path, tts_reference_text, tts_reference_duration
                FROM voice_library_entries
                WHERE id = ? AND user_id = ?
                """,
                (entry_id, user_id),
            ).fetchone()
        if not current:
            return None
        current_path = self._resolve_stored_audio_path(
            str(current["tts_reference_audio_path"] or ""),
            user_id,
        )
        current_text = str(current["tts_reference_text"] or "").strip()
        current_duration = float(current["tts_reference_duration"] or 0.0)
        if not current_path.is_file() or not current_text or not 0 < current_duration <= _MAX_REFERENCE_AUDIO_SECONDS:
            return None
        current_is_derivative = current_path.resolve() != self._resolve_stored_audio_path(
            str(current["audio_path"] or ""),
            user_id,
        ).resolve()
        return self._safe_reference_result(
            current_path,
            current_text,
            source_duration=source_duration,
            prepared_duration=current_duration,
            optimized=current_is_derivative,
            migrated=False,
            cached=True,
        )

    @staticmethod
    def _safe_reference_result(
        audio_path: Path,
        reference_text: str,
        *,
        source_duration: float | None,
        prepared_duration: float,
        optimized: bool,
        migrated: bool,
        cached: bool,
    ) -> Dict[str, Any]:
        return {
            "audio_path": str(audio_path.resolve()),
            "reference_text": str(reference_text or "").strip(),
            "source_duration_seconds": round(source_duration, 3) if source_duration is not None else None,
            "prepared_duration_seconds": round(prepared_duration, 3),
            "reference_optimized": bool(optimized),
            "migrated": bool(migrated),
            "cached": bool(cached),
        }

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
            raise FileNotFoundError("临时音频记录不存在，请重新上传参考音频")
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
            str(manifest.get("referenceInputAudioPath", "") or ""),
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

    @staticmethod
    def _cleanup_processing_paths(*paths: Path) -> None:
        for path in {Path(item) for item in paths}:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _probe_audio_duration(audio_path: Path) -> float:
        return probe_audio(audio_path).duration_seconds

    def _create_safe_reference_clip(self, source_path: Path, source_duration: float, output_path: Path) -> Path:
        clip_start = max(0.0, (float(source_duration) - _SAFE_REFERENCE_AUDIO_SECONDS) / 2.0)
        try:
            ffmpeg = resolve_ffmpeg_path()
        except Exception as exc:
            raise RuntimeError("服务器暂时无法优化长音频，请先裁剪为 3–10 秒后重新上传") from exc

        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{clip_start:.3f}",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(source_path),
            "-t",
            f"{_SAFE_REFERENCE_AUDIO_SECONDS:.3f}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]
        try:
            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=_FFMPEG_TIMEOUT_SECONDS,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            self._cleanup_processing_paths(output_path)
            raise RuntimeError("参考音频较长，自动截取安全片段失败，请先裁剪为 3–10 秒后重新上传") from exc

        if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size <= 44:
            self._cleanup_processing_paths(output_path)
            raise ValueError("参考音频较长，自动截取安全片段失败，请先裁剪为 3–10 秒后重新上传")

        try:
            clip_duration = self._probe_audio_duration(output_path)
        except Exception as exc:
            self._cleanup_processing_paths(output_path)
            raise ValueError("参考音频较长，自动截取安全片段失败，请先裁剪为 3–10 秒后重新上传") from exc
        if not 8.0 <= clip_duration <= _MAX_REFERENCE_AUDIO_SECONDS + 0.1:
            self._cleanup_processing_paths(output_path)
            raise ValueError("自动截取的参考片段时长异常，请先裁剪为 3–10 秒后重新上传")
        return output_path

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

        supported_engines_raw = get_value("supported_engines_json", '["indextts2","cosyvoice3"]')
        try:
            supported_engines = json.loads(supported_engines_raw)
        except json.JSONDecodeError:
            supported_engines = ["indextts2", "cosyvoice3"]

        return {
            "id": get_value("id"),
            "name": get_value("name"),
            "referenceText": get_value("reference_text"),
            "audioUrl": f"/api/voice-library/audio/{get_value('id')}",
            "sourceAudioFilename": get_value("source_audio_filename"),
            "supportedEngines": supported_engines,
            "purificationEnabled": bool(get_value("purification_enabled", 1)),
            "recognitionEnabled": bool(get_value("recognition_enabled", 1)),
            "createdAt": get_value("created_at"),
            "updatedAt": get_value("updated_at"),
        }

    @staticmethod
    def _now_display() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat()
