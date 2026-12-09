"""Erase user-scoped biometric samples while preserving an append-only audit trail."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.sensitive_consent_guard import is_sensitive_task
from app.settings import settings


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if safe == resolved:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _safe_tts_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    forbidden = set('<>:"/\\|?*')
    safe = "".join("-" if char in forbidden or ord(char) < 32 else char for char in resolved)
    safe = safe.strip(" .-")[:48] or "user"
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:8]
    return safe if resolved == DEFAULT_USER_ID else f"{safe}-{digest}"


def _safe_upload_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


class SensitiveDataErasureService:
    """Delete stored voice/face samples and record every erasure attempt."""

    def erase_biometric_data(
        self,
        user_id: str,
        *,
        document_key: str,
        request_id: str,
        audit_id: str | None = None,
    ) -> dict[str, Any]:
        init_local_db()
        resolved_user_id = normalize_user_id(user_id)
        resolved_audit_id = str(audit_id or f"erasure_{uuid.uuid4().hex}")
        existing_result = self._get_completed_audit_result(resolved_audit_id, resolved_user_id)
        if existing_result is not None:
            return existing_result
        self._append_audit(
            audit_id=resolved_audit_id,
            user_id=resolved_user_id,
            document_key=document_key,
            event="started",
            request_id=request_id,
        )

        deleted_labels: list[str] = []
        errors: list[str] = []
        deleted_file_count = 0
        deleted_record_count = 0

        data_dir = get_data_dir().resolve()
        digital_human_base = Path(settings.DIGITAL_HUMAN_BASE_PATH).resolve()
        safe_user = _safe_user_segment(resolved_user_id)
        tts_user = _safe_tts_user_segment(resolved_user_id)

        with get_connection() as conn:
            voice_rows = conn.execute(
                "SELECT audio_path FROM voice_library_entries WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            emotion_rows = conn.execute(
                "SELECT audio_path FROM emotion_reference_entries WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            digital_rows = conn.execute(
                "SELECT video_path, thumbnail_path FROM digital_human_entries WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            digital_temp_rows = conn.execute(
                "SELECT temp_id, video_path, thumbnail_path FROM digital_human_temp_uploads WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchall()
            pending_task_rows = conn.execute(
                """
                SELECT task_id, task_type, handler_name, payload_json
                FROM async_tasks
                WHERE user_id = ? AND status = 'pending'
                """,
                (resolved_user_id,),
            ).fetchall()
            pending_sensitive_tasks = [
                row
                for row in pending_task_rows
                if is_sensitive_task(
                    str(row["task_type"] or ""),
                    str(row["handler_name"] or ""),
                )
            ]
            if pending_sensitive_tasks:
                now = _now_text()
                placeholders = ", ".join("?" for _ in pending_sensitive_tasks)
                conn.execute(
                    f"""
                    UPDATE async_tasks
                    SET status = 'cancelled',
                        message = '敏感授权已撤回，任务已取消',
                        error = 'sensitive_consent_revoked',
                        finished_at = ?,
                        updated_at = ?
                    WHERE task_id IN ({placeholders}) AND status = 'pending'
                    """,
                    (
                        now,
                        now,
                        *(str(row["task_id"] or "") for row in pending_sensitive_tasks),
                    ),
                )

        file_targets: list[tuple[str, Path, Path]] = []
        for index, row in enumerate(voice_rows):
            if str(row["audio_path"] or "").strip():
                file_targets.append((f"voice_reference_{index}", self._resolve_data_path(row["audio_path"], data_dir), data_dir))
        for index, row in enumerate(emotion_rows):
            if str(row["audio_path"] or "").strip():
                file_targets.append((f"emotion_reference_{index}", self._resolve_data_path(row["audio_path"], data_dir), data_dir))
        for index, row in enumerate(digital_rows):
            if str(row["video_path"] or "").strip():
                file_targets.append(
                    (f"digital_human_video_{index}", self._resolve_storage_path(row["video_path"], digital_human_base), digital_human_base)
                )
            if str(row["thumbnail_path"] or "").strip():
                file_targets.append(
                    (f"digital_human_thumbnail_{index}", self._resolve_storage_path(row["thumbnail_path"], digital_human_base), digital_human_base)
                )
        for index, row in enumerate(digital_temp_rows):
            if str(row["video_path"] or "").strip():
                file_targets.append(
                    (f"digital_human_temp_video_{index}", self._resolve_storage_path(row["video_path"], digital_human_base), digital_human_base)
                )
            if str(row["thumbnail_path"] or "").strip():
                file_targets.append(
                    (f"digital_human_temp_thumbnail_{index}", self._resolve_storage_path(row["thumbnail_path"], digital_human_base), digital_human_base)
                )
        file_targets.extend(
            self._pending_task_file_targets(
                pending_sensitive_tasks,
                data_dir=data_dir,
                user_id=resolved_user_id,
                safe_user=safe_user,
            )
        )

        seen_files: set[Path] = set()
        for label, path, boundary in file_targets:
            if not str(path):
                continue
            try:
                resolved_path = self._assert_within(path, boundary)
                if resolved_path in seen_files or not resolved_path.exists():
                    continue
                if resolved_path.is_dir():
                    raise ValueError("expected a file but found a directory")
                resolved_path.unlink()
                seen_files.add(resolved_path)
                deleted_file_count += 1
                deleted_labels.append(label)
            except (OSError, ValueError) as exc:
                errors.append(f"{label}: {exc}")

        tree_targets = [
            ("voice_library", data_dir / "voice_library" / resolved_user_id, data_dir / "voice_library"),
            ("emotion_reference", data_dir / "emotion_reference" / resolved_user_id, data_dir / "emotion_reference"),
            ("digital_humans", digital_human_base / safe_user, digital_human_base),
            ("video_groups", data_dir / "video_groups" / safe_user, data_dir / "video_groups"),
            (
                "video_group_temp_uploads",
                data_dir / "video_groups" / "_temp_uploads" / safe_user,
                data_dir / "video_groups" / "_temp_uploads",
            ),
            (
                "video_group_upload_staging",
                data_dir / "video_groups" / "_temp_uploads" / "_upload_staging" / safe_user,
                data_dir / "video_groups" / "_temp_uploads" / "_upload_staging",
            ),
            (
                "tts_uploads",
                data_dir / "tts_uploads" if resolved_user_id == DEFAULT_USER_ID else data_dir / "tts_uploads" / "_users" / tts_user,
                data_dir,
            ),
            ("metahuman_driver_audio", data_dir / "temp_uploads" / "metahuman_driver_audio" / safe_user, data_dir),
            ("metahuman_generation_temp", data_dir / "temp_uploads" / "metahuman_generation" / safe_user, data_dir),
        ]
        for temp_row in digital_temp_rows:
            temp_id = str(temp_row["temp_id"] or "").strip()
            if temp_id:
                tree_targets.append(
                    (f"digital_human_temp_{temp_id}", digital_human_base / "_temp_uploads" / temp_id, digital_human_base)
                )

        for label, path, boundary in tree_targets:
            try:
                resolved_path = self._assert_within(path, boundary)
                if not resolved_path.exists():
                    continue
                deleted_file_count += sum(1 for item in resolved_path.rglob("*") if item.is_file() or item.is_symlink())
                shutil.rmtree(resolved_path)
                if resolved_path.exists():
                    raise OSError("directory still exists after deletion")
                deleted_labels.append(label)
            except (OSError, ValueError) as exc:
                errors.append(f"{label}: {exc}")

        with get_connection() as conn:
            for table_name in (
                "voice_library_entries",
                "emotion_reference_entries",
                "digital_human_entries",
                "digital_human_temp_uploads",
                "video_group_entries",
                "video_group_temp_uploads",
            ):
                cursor = conn.execute(f"DELETE FROM {table_name} WHERE user_id = ?", (resolved_user_id,))
                deleted_record_count += max(0, int(cursor.rowcount or 0))

        event = "completed" if not errors else "partial"
        self._append_audit(
            audit_id=resolved_audit_id,
            user_id=resolved_user_id,
            document_key=document_key,
            event=event,
            deleted_record_count=deleted_record_count,
            deleted_file_count=deleted_file_count,
            paths=deleted_labels,
            errors=errors,
            request_id=request_id,
        )
        return {
            "deletion_audit_id": resolved_audit_id,
            "deletion_status": event,
            "deleted_record_count": deleted_record_count,
            "deleted_file_count": deleted_file_count,
            "deletion_errors": errors,
        }

    @staticmethod
    def _get_completed_audit_result(audit_id: str, user_id: str) -> dict[str, Any] | None:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT event, deleted_record_count, deleted_file_count, errors_json
                FROM sensitive_data_deletion_audits
                WHERE audit_id = ? AND user_id = ? AND event IN ('completed', 'partial')
                ORDER BY rowid DESC
                LIMIT 1
                """,
                (audit_id, user_id),
            ).fetchone()
        if row is None:
            return None
        try:
            errors = json.loads(str(row["errors_json"] or "[]"))
        except (json.JSONDecodeError, TypeError):
            errors = ["删除审计中的错误列表无法解析"]
        return {
            "deletion_audit_id": audit_id,
            "deletion_status": str(row["event"] or "partial"),
            "deleted_record_count": int(row["deleted_record_count"] or 0),
            "deleted_file_count": int(row["deleted_file_count"] or 0),
            "deletion_errors": list(errors) if isinstance(errors, list) else [str(errors)],
        }

    @staticmethod
    def _resolve_data_path(value: Any, data_dir: Path) -> Path:
        raw = str(value or "").strip()
        if not raw:
            return data_dir / ".missing"
        path = Path(raw)
        return path.resolve() if path.is_absolute() else (data_dir / path).resolve()

    @staticmethod
    def _resolve_storage_path(value: Any, storage_dir: Path) -> Path:
        raw = str(value or "").strip()
        if not raw:
            return storage_dir / ".missing"
        path = Path(raw)
        return path.resolve() if path.is_absolute() else (storage_dir / path).resolve()

    @classmethod
    def _pending_task_file_targets(
        cls,
        rows: list[Any],
        *,
        data_dir: Path,
        user_id: str,
        safe_user: str,
    ) -> list[tuple[str, Path, Path]]:
        """Return only explicit pending-task inputs inside known sensitive roots."""

        targets: list[tuple[str, Path, Path]] = []
        uploads_root = (
            data_dir / "uploads"
            if normalize_user_id(user_id) == DEFAULT_USER_ID
            else data_dir / "uploads" / "_users" / _safe_upload_user_segment(user_id)
        )
        digital_upload_root = data_dir / "temp_uploads" / "digital_humans"
        video_stage_root = data_dir / "video_groups" / "_temp_uploads" / "_upload_staging" / safe_user
        metahuman_roots = (
            data_dir / "temp_uploads" / "metahuman_driver_audio" / safe_user,
            data_dir / "temp_uploads" / "metahuman_generation" / safe_user,
        )

        def append_file(label: str, raw_path: Any, boundaries: tuple[Path, ...]) -> None:
            raw = str(raw_path or "").strip()
            if not raw:
                return
            path = Path(raw)
            resolved = path.resolve() if path.is_absolute() else (data_dir / path).resolve()
            for boundary in boundaries:
                try:
                    cls._assert_within(resolved, boundary)
                except ValueError:
                    continue
                targets.append((label, resolved, boundary))
                return

        for row in rows:
            task_id = str(row["task_id"] or "")
            handler_name = str(row["handler_name"] or row["task_type"] or "")
            try:
                payload = json.loads(str(row["payload_json"] or "{}"))
            except (json.JSONDecodeError, TypeError):
                continue
            args = list(payload.get("args") or []) if isinstance(payload, dict) else []
            if handler_name in {"voice_library_process_audio", "emotion_reference_process_audio"}:
                append_file(f"pending_task_input_{task_id}", args[0] if args else "", (uploads_root,))
            elif handler_name == "digital_human_prepare":
                for index, raw_path in enumerate(args[0] if args and isinstance(args[0], list) else []):
                    append_file(
                        f"pending_task_input_{task_id}_{index}",
                        raw_path,
                        (digital_upload_root,),
                    )
            elif handler_name == "video_group_prepare":
                for index, raw_path in enumerate(args[0] if args and isinstance(args[0], list) else []):
                    append_file(
                        f"pending_task_input_{task_id}_{index}",
                        raw_path,
                        (video_stage_root,),
                    )
            elif handler_name == "metahuman_upload_generate":
                task_payload = args[0] if args and isinstance(args[0], dict) else {}
                append_file(
                    f"pending_task_input_{task_id}",
                    task_payload.get("audio_path"),
                    metahuman_roots,
                )
        return targets

    @staticmethod
    def _assert_within(path: Path, boundary: Path) -> Path:
        resolved_boundary = boundary.resolve()
        resolved_path = path.resolve()
        if resolved_path == resolved_boundary or resolved_boundary not in resolved_path.parents:
            raise ValueError("refusing to delete a path outside the expected user storage boundary")
        return resolved_path

    @staticmethod
    def _append_audit(
        *,
        audit_id: str,
        user_id: str,
        document_key: str,
        event: str,
        request_id: str,
        deleted_record_count: int = 0,
        deleted_file_count: int = 0,
        paths: list[str] | None = None,
        errors: list[str] | None = None,
    ) -> None:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO sensitive_data_deletion_audits (
                    id, audit_id, user_id, document_key, event, occurred_at,
                    deleted_record_count, deleted_file_count, paths_json,
                    errors_json, request_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"deletion_event_{uuid.uuid4().hex}",
                    audit_id,
                    user_id,
                    str(document_key or ""),
                    event,
                    _now_text(),
                    int(deleted_record_count),
                    int(deleted_file_count),
                    json.dumps(paths or [], ensure_ascii=False, sort_keys=True),
                    json.dumps(errors or [], ensure_ascii=False, sort_keys=True),
                    str(request_id or "")[:200],
                ),
            )


_sensitive_data_erasure_service: SensitiveDataErasureService | None = None


def get_sensitive_data_erasure_service() -> SensitiveDataErasureService:
    global _sensitive_data_erasure_service
    if _sensitive_data_erasure_service is None:
        _sensitive_data_erasure_service = SensitiveDataErasureService()
    return _sensitive_data_erasure_service
