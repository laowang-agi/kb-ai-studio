from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Tuple

from app.core.local_db import get_connection, init_local_db


DEFAULT_USER_ID = "default_user"


class StyleTemplateService:
    """Persist style templates to the local SQLite database."""

    def __init__(self) -> None:
        init_local_db()

    def list_templates(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        owner_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, name, source_link, prompt, notes, source_text, platform, updated_at
                FROM style_templates
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, created_at DESC, id DESC
                """,
                (owner_id,),
            ).fetchall()

            return [self._row_to_template(row, owner_id) for row in rows]

    def get_template(self, template_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        owner_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = None
            for candidate_id in self._candidate_storage_ids(owner_id, template_id):
                row = conn.execute(
                    """
                    SELECT id, name, source_link, prompt, notes, source_text, platform, updated_at
                    FROM style_templates
                    WHERE id = ? AND user_id = ?
                    """,
                    (candidate_id, owner_id),
                ).fetchone()
                if row:
                    break

            return self._row_to_template(row, owner_id) if row else None

    def save_template(self, template: Dict[str, Any], user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any]]:
        owner_id = self._resolve_user_id(user_id)
        template_id = str(template.get("id", "")).strip()
        if not template_id:
            return False, "template.id cannot be empty", template
        storage_template_id = self._storage_id(owner_id, template_id)

        name = str(template.get("name", "")).strip()
        if not name:
            return False, "template.name cannot be empty", template

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        normalized = {
            "id": template_id,
            "name": name,
            "sourceLink": str(template.get("sourceLink", "") or "").strip(),
            "prompt": str(template.get("prompt", "") or "").strip(),
            "notes": str(template.get("notes", "") or "").strip(),
            "sourceText": str(template.get("sourceText", "") or "").strip(),
            "platform": str(template.get("platform", "") or "").strip(),
            "updatedAt": str(template.get("updatedAt", "") or now_str),
        }

        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at, user_id FROM style_templates WHERE id = ?",
                (storage_template_id,),
            ).fetchone()
            if not existing and storage_template_id != template_id:
                legacy_existing = conn.execute(
                    "SELECT created_at, user_id FROM style_templates WHERE id = ? AND user_id = ?",
                    (template_id, owner_id),
                ).fetchone()
                if legacy_existing:
                    existing = legacy_existing
                    storage_template_id = template_id
            if existing and str(existing["user_id"] or DEFAULT_USER_ID) != owner_id:
                return False, "template.id already belongs to another user", template
            created_at = existing["created_at"] if existing else normalized["updatedAt"]

            conn.execute(
                """
                INSERT INTO style_templates (
                    id, user_id, name, source_link, prompt, notes, source_text, platform, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    user_id = excluded.user_id,
                    name = excluded.name,
                    source_link = excluded.source_link,
                    prompt = excluded.prompt,
                    notes = excluded.notes,
                    source_text = excluded.source_text,
                    platform = excluded.platform,
                    updated_at = excluded.updated_at
                """,
                (
                    storage_template_id,
                    owner_id,
                    normalized["name"],
                    normalized["sourceLink"],
                    normalized["prompt"],
                    normalized["notes"],
                    normalized["sourceText"],
                    normalized["platform"],
                    created_at,
                    normalized["updatedAt"],
                ),
            )

        return True, "Save succeeded", normalized

    def delete_template(self, template_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        target_id = template_id.strip()
        if not target_id:
            return False, "template_id cannot be empty"
        owner_id = self._resolve_user_id(user_id)

        with get_connection() as conn:
            deleted = 0
            for candidate_id in self._candidate_storage_ids(owner_id, target_id):
                deleted += conn.execute(
                    "DELETE FROM style_templates WHERE id = ? AND user_id = ?",
                    (candidate_id, owner_id),
                ).rowcount

        if deleted == 0:
            return False, "Style template not found"
        return True, "Delete succeeded"

    @staticmethod
    def _row_to_template(row, user_id: str = DEFAULT_USER_ID) -> Dict[str, Any]:
        return {
            "id": StyleTemplateService._display_id(row["id"], user_id),
            "name": row["name"],
            "sourceLink": row["source_link"],
            "prompt": row["prompt"],
            "notes": row["notes"],
            "sourceText": row["source_text"],
            "platform": row["platform"],
            "updatedAt": row["updated_at"],
        }

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @classmethod
    def _storage_id(cls, user_id: str | None, display_id: str) -> str:
        owner_id = cls._resolve_user_id(user_id)
        target = str(display_id or "").strip()
        prefix = f"{owner_id}::"
        if owner_id == DEFAULT_USER_ID or target.startswith(prefix):
            return target
        return f"{prefix}{target}"

    @classmethod
    def _display_id(cls, storage_id: str, user_id: str | None) -> str:
        text = str(storage_id or "")
        prefix = f"{cls._resolve_user_id(user_id)}::"
        if text.startswith(prefix):
            return text[len(prefix):]
        return text

    @classmethod
    def _candidate_storage_ids(cls, user_id: str | None, display_id: str) -> list[str]:
        target = str(display_id or "").strip()
        candidates = [cls._storage_id(user_id, target)]
        if target and target not in candidates:
            candidates.append(target)
        return candidates
