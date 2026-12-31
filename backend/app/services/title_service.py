"""Title/topic generation service backed by SQLite templates."""

from __future__ import annotations

from datetime import datetime
from typing import Generator, Optional

from app.core.local_db import get_connection, init_local_db
from app.core.llm_client import LLMClient, get_llm_client, get_selected_text_model
from app.settings import settings

SYSTEM_TEMPLATE_NAME = "系统默认模板"
DEFAULT_USER_ID = "default_user"
TEXT_SENTINEL_START = "<<<文案>>>"
TEXT_SENTINEL_END = "<<<文案完>>>"


class TitleService:
    """Generate titles/topics and manage title templates."""

    def __init__(self, llm_client: Optional[LLMClient] = None):
        self._llm = llm_client
        init_local_db()
        self._ensure_system_template(DEFAULT_USER_ID)

    def generate_title_topic(
        self,
        text: str,
        template: Optional[str] = None,
        model: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> dict:
        messages = self._build_messages(text, template, user_id)
        response = self._llm_for_user(user_id).chat(
            messages=messages,
            model=model or get_selected_text_model(user_id),
        )
        return self._parse_response(response)

    def generate_title_topic_stream(
        self,
        text: str,
        template: Optional[str] = None,
        model: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> Generator[str, None, None]:
        messages = self._build_messages(text, template, user_id)
        return self._llm_for_user(user_id).chat(
            messages=messages,
            model=model or get_selected_text_model(user_id),
            stream=True,
        )

    def _llm_for_user(self, user_id: str = DEFAULT_USER_ID) -> LLMClient:
        return self._llm or get_llm_client(user_id)

    def _build_messages(
        self,
        text: str,
        template: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> list[dict[str, str]]:
        system_prompt = self._resolve_system_prompt(template, user_id)
        user_message = self._build_user_message(text, system_prompt)
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]

    def _resolve_system_prompt(self, template: Optional[str] = None, user_id: str = DEFAULT_USER_ID) -> str:
        return str(template or self.load_template(SYSTEM_TEMPLATE_NAME, user_id) or settings.TITLE_TOPIC_PROMPT)

    @staticmethod
    def _build_user_message(text: str, system_prompt: str) -> str:
        source = str(text or "")
        if TEXT_SENTINEL_START not in str(system_prompt or ""):
            return source
        return f"{TEXT_SENTINEL_START}\n{source}\n{TEXT_SENTINEL_END}"

    def _parse_response(self, response: str) -> dict:
        title = ""
        topics: list[str] = []

        for raw_line in response.strip().splitlines():
            line = raw_line.strip()
            title_value = self._extract_labeled_value(line, "标题")
            if title_value is not None:
                title = title_value
                continue

            topics_value = self._extract_labeled_value(line, "话题")
            if topics_value is not None:
                raw_topics = self._normalize_topic_separators(topics_value)
                topics = [item.strip() for item in raw_topics.split() if item.strip()]

        return {"title": title, "topics": topics, "raw": response}

    @staticmethod
    def _extract_labeled_value(line: str, label: str) -> str | None:
        text = str(line or "").strip()
        for separator in ("：", ":"):
            prefix = f"{label}{separator}"
            if text.startswith(prefix):
                return text.partition(separator)[2].strip()
        return None

    @staticmethod
    def _normalize_topic_separators(text: str) -> str:
        normalized = str(text or "").replace("#", " ")
        for separator in ("、", "，", ",", "；", ";", "｜", "|"):
            normalized = normalized.replace(separator, " ")
        return normalized

    def list_templates(self, user_id: str = DEFAULT_USER_ID) -> list[str]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_system_template(resolved_user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM title_templates
                WHERE user_id = ?
                ORDER BY is_system DESC, datetime(updated_at) DESC, name ASC
                """,
                (resolved_user_id,),
            ).fetchall()
        return [self._display_name(str(row["name"])) for row in rows]

    def load_template(self, name: str, user_id: str = DEFAULT_USER_ID) -> str:
        target = str(name or "").strip()
        if not target:
            return ""

        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_system_template(resolved_user_id)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT content
                FROM title_templates
                WHERE name = ? AND user_id = ?
                """,
                (self._storage_name(resolved_user_id, target), resolved_user_id),
            ).fetchone()
        return str(row["content"]) if row else ""

    def save_template(self, name: str, content: str, user_id: str = DEFAULT_USER_ID) -> tuple[bool, str]:
        template_name = str(name or "").strip()
        template_content = str(content or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not template_name:
            return False, "模板名称不能为空"
        if not template_content:
            return False, "模板内容不能为空"

        storage_name = self._storage_name(resolved_user_id, template_name)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at, is_system FROM title_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            is_system = int(existing["is_system"]) if existing else int(template_name == SYSTEM_TEMPLATE_NAME)
            conn.execute(
                """
                INSERT INTO title_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = excluded.is_system,
                    updated_at = excluded.updated_at
                """,
                (storage_name, resolved_user_id, template_content, is_system, created_at, now_str),
            )
        return True, "ok"

    def delete_template(self, name: str, user_id: str = DEFAULT_USER_ID) -> tuple[bool, str]:
        target = str(name or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not target:
            return False, "模板名称不能为空"
        if target == SYSTEM_TEMPLATE_NAME:
            return False, "不能删除系统默认模板"

        with get_connection() as conn:
            deleted = conn.execute(
                "DELETE FROM title_templates WHERE name = ? AND user_id = ?",
                (self._storage_name(resolved_user_id, target), resolved_user_id),
            ).rowcount
        if deleted == 0:
            return False, "模板不存在"
        return True, "ok"

    def reset_system_template(self, user_id: str = DEFAULT_USER_ID) -> str:
        """Overwrite the user's title system template with the bundled factory default."""
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at FROM title_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            conn.execute(
                """
                INSERT INTO title_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(user_id, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = 1,
                    updated_at = excluded.updated_at
                """,
                (storage_name, resolved_user_id, settings.TITLE_TOPIC_PROMPT, created_at, now_str),
            )
        return settings.TITLE_TOPIC_PROMPT

    def _ensure_system_template(self, user_id: str) -> None:
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT name FROM title_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            if row:
                return
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            conn.execute(
                """
                INSERT INTO title_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (storage_name, resolved_user_id, settings.TITLE_TOPIC_PROMPT, now_str, now_str),
            )

    @staticmethod
    def _resolve_user_id(user_id: str) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @staticmethod
    def _storage_name(user_id: str, display_name: str) -> str:
        return f"{TitleService._resolve_user_id(user_id)}::{str(display_name or '').strip()}"

    @staticmethod
    def _display_name(storage_name: str) -> str:
        text = str(storage_name or "")
        if "::" in text:
            return text.split("::", 1)[1]
        return text


_title_service: Optional[TitleService] = None


def get_title_service() -> TitleService:
    global _title_service
    if _title_service is None:
        _title_service = TitleService()
    return _title_service
