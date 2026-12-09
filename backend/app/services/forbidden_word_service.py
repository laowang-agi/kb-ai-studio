"""Forbidden-word detection prompt template management backed by SQLite."""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Optional
import logging

from app.core.local_db import get_connection, init_local_db
from app.core.llm_client import LLMClient, get_llm_client, get_selected_text_model
from app.settings import settings

SYSTEM_TEMPLATE_NAME = "系统默认模板"
DEFAULT_USER_ID = "default_user"
logger = logging.getLogger(__name__)


class ForbiddenWordService:
    """Manage forbidden-word detection prompt templates."""

    def __init__(self, llm_client: Optional[LLMClient] = None) -> None:
        self._llm = llm_client
        init_local_db()
        self._ensure_system_template(DEFAULT_USER_ID)

    def list_templates(self, user_id: str = DEFAULT_USER_ID) -> list[str]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_system_template(resolved_user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM forbidden_word_templates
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
                FROM forbidden_word_templates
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
                "SELECT created_at, is_system FROM forbidden_word_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            is_system = int(existing["is_system"]) if existing else int(template_name == SYSTEM_TEMPLATE_NAME)
            conn.execute(
                """
                INSERT INTO forbidden_word_templates (name, user_id, content, is_system, created_at, updated_at)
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
                "DELETE FROM forbidden_word_templates WHERE name = ? AND user_id = ?",
                (self._storage_name(resolved_user_id, target), resolved_user_id),
            ).rowcount
        if deleted == 0:
            return False, "模板不存在"
        return True, "ok"

    def check_text(
        self,
        text: str,
        user_id: str = DEFAULT_USER_ID,
        model: Optional[str] = None,
    ) -> dict:
        """对文案进行违禁词检测，返回结构化结果。

        组装：E. 系统默认模板（系统提示词） + F. 词库（拼成"自定义违禁词库"
        markdown 块作为用户消息一部分） + 用户文案。调 LLM 后解析返回的 markdown
        表格（按系统提示词 5.1 节"标准输出结构"）。

        Returns:
            { revised_text: str, replacements: [{original, replacement, category,
              risk_level}], is_clean: bool, raw: str }
        """
        source_text = str(text or "").strip()
        if not source_text:
            return {"revised_text": "", "replacements": [], "is_clean": True, "raw": ""}

        template = self.load_template(SYSTEM_TEMPLATE_NAME, user_id) or settings.FORBIDDEN_WORD_PROMPT
        words = self.list_words(user_id)

        user_message_parts: list[str] = []
        if words:
            lines = "\n".join(f"- {w}" for w in words)
            user_message_parts.append(f"自定义违禁词库：\n{lines}\n")
        user_message_parts.append(source_text)
        user_message = "\n".join(user_message_parts)

        resolved_model = model or get_selected_text_model(user_id) or settings.FORBIDDEN_WORD_MODEL
        max_tokens = self._max_tokens_for_check(source_text)
        started_at = time.perf_counter()
        response = self._llm_for_user(user_id).chat(
            messages=[
                {"role": "system", "content": template},
                {"role": "user", "content": user_message},
            ],
            model=resolved_model,
            temperature=0.3,
            max_tokens=max_tokens,
        )
        logger.info(
            "Forbidden-word check LLM completed in %.2fs model=%s text_chars=%d template_chars=%d dictionary_words=%d max_tokens=%d",
            time.perf_counter() - started_at,
            resolved_model,
            len(source_text),
            len(template),
            len(words),
            max_tokens,
        )
        raw_text = str(response or "")
        revised, replacements = self._parse_check_response(raw_text, source_text)
        return {
            "revised_text": revised,
            "replacements": replacements,
            "is_clean": not replacements,
            "raw": raw_text,
        }

    def _llm_for_user(self, user_id: str = DEFAULT_USER_ID) -> LLMClient:
        return self._llm or get_llm_client(user_id)

    @staticmethod
    def _max_tokens_for_check(source_text: str) -> int:
        text_len = len(str(source_text or ""))
        return min(8192, max(2048, text_len + 1024))

    @staticmethod
    def _parse_check_response(raw: str, fallback_text: str) -> tuple[str, list[dict]]:
        """从 LLM markdown 输出里提取"修改后完整文案"和"替换对照表"。

        提示词 5.1 节定义的输出结构：
          ## 一、修改后完整文案
          [文案]
          ## 二、违禁词替换对照表
          | 序号 | 原违规词/表述 | 替换后合规词/表述 | 违规类型 | 风险等级 |
          | ... |
        无违规时输出"您的文案很健康..."，对照表缺失。
        """
        if not raw.strip():
            return fallback_text, []

        # 提取"修改后完整文案"段
        revised = fallback_text
        text_section_match = re.search(
            r"##\s*一[、\.]?[^\n]*\n+(.*?)(?=\n##\s*二|$)",
            raw,
            flags=re.DOTALL,
        )
        if text_section_match:
            section_body = text_section_match.group(1).strip()
            # 去掉常见的占位符/无违规提示
            if section_body and "无需修改" not in section_body and "很健康" not in section_body:
                revised = section_body
            elif section_body and ("无需修改" in section_body or "很健康" in section_body):
                # 无违规情况，文案保留原文
                revised = fallback_text

        # 提取对照表行（| ... | ... | ... | ... | ... |）
        replacements: list[dict] = []
        table_section_match = re.search(
            r"##\s*二[、\.]?[^\n]*\n+(.*?)$",
            raw,
            flags=re.DOTALL,
        )
        if table_section_match:
            table_body = table_section_match.group(1)
            for line in table_body.splitlines():
                line = line.strip()
                if not line.startswith("|") or not line.endswith("|"):
                    continue
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                if len(cells) < 5:
                    continue
                # 跳过表头和分隔线
                if cells[0] in ("序号", "#") or set(cells[0]) <= {"-", ":", " "}:
                    continue
                if not cells[1] or not cells[2]:
                    continue
                replacements.append({
                    "index": cells[0],
                    "original": cells[1],
                    "replacement": cells[2],
                    "category": cells[3],
                    "risk_level": cells[4],
                })

        valid_replacements = [
            item
            for item in replacements
            if ForbiddenWordService._replacement_matches_text(item, fallback_text, revised)
        ]
        if replacements and not valid_replacements:
            revised = fallback_text

        return revised, valid_replacements

    @staticmethod
    def _replacement_matches_text(item: dict, source_text: str, revised_text: str) -> bool:
        original = str(item.get("original") or "").strip()
        replacement = str(item.get("replacement") or "").strip()
        source = str(source_text or "")
        revised = str(revised_text or "")
        return bool(
            (original and original in source)
            or (replacement and replacement in revised)
        )

    def list_words(self, user_id: str = DEFAULT_USER_ID) -> list[str]:
        """List the user's custom forbidden words, newest first."""
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT word
                FROM forbidden_word_dictionary
                WHERE user_id = ?
                ORDER BY datetime(created_at) DESC, id ASC
                """,
                (resolved_user_id,),
            ).fetchall()
        return [str(row["word"]) for row in rows]

    def replace_words(self, words: list[str], user_id: str = DEFAULT_USER_ID) -> list[str]:
        """Transactional bulk-replace: clear current words then insert the cleaned list.

        Why: dictionary 是平铺词清单，前端用 textarea 直接整段编辑后整段提交，
        bulk-replace 比逐条 diff 简单稳妥。返回的是清洗后实际落库的词序，前端可
        据此重渲染并同步 savedWords。
        """
        resolved_user_id = self._resolve_user_id(user_id)
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in words or []:
            text = str(raw or "").strip()
            # 容忍粘贴时带上 markdown 项目符号 / 中文连字符
            while text and text[0] in "-*•·—":
                text = text[1:].strip()
            if not text or text in seen:
                continue
            seen.add(text)
            cleaned.append(text)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM forbidden_word_dictionary WHERE user_id = ?",
                (resolved_user_id,),
            )
            for word in cleaned:
                conn.execute(
                    "INSERT INTO forbidden_word_dictionary (user_id, word, created_at) VALUES (?, ?, ?)",
                    (resolved_user_id, word, now_str),
                )
        return cleaned

    def reset_system_template(self, user_id: str = DEFAULT_USER_ID) -> str:
        """Overwrite the user's system template with the bundled factory default."""
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at FROM forbidden_word_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            conn.execute(
                """
                INSERT INTO forbidden_word_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(user_id, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = 1,
                    updated_at = excluded.updated_at
                """,
                (storage_name, resolved_user_id, settings.FORBIDDEN_WORD_PROMPT, created_at, now_str),
            )
        return settings.FORBIDDEN_WORD_PROMPT

    def _ensure_system_template(self, user_id: str) -> None:
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT name FROM forbidden_word_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            if row:
                return
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            conn.execute(
                """
                INSERT INTO forbidden_word_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (storage_name, resolved_user_id, settings.FORBIDDEN_WORD_PROMPT, now_str, now_str),
            )

    @staticmethod
    def _resolve_user_id(user_id: str) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @staticmethod
    def _storage_name(user_id: str, display_name: str) -> str:
        return f"{ForbiddenWordService._resolve_user_id(user_id)}::{str(display_name or '').strip()}"

    @staticmethod
    def _display_name(storage_name: str) -> str:
        text = str(storage_name or "")
        if "::" in text:
            return text.split("::", 1)[1]
        return text


_forbidden_word_service: Optional[ForbiddenWordService] = None


def get_forbidden_word_service() -> ForbiddenWordService:
    global _forbidden_word_service
    if _forbidden_word_service is None:
        _forbidden_word_service = ForbiddenWordService()
    return _forbidden_word_service
