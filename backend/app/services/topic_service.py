"""Topic template management service backed by SQLite."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.local_db import get_connection, init_local_db
from app.core.prompt_loader import load_prompt

SYSTEM_TEMPLATE_NAME = "选题生成模板"
TOPIC_COPY_TEMPLATE_NAME = "选题文案模板"
DEFAULT_USER_ID = "default_user"

DEFAULT_TOPIC_IDEAS_PROMPT = """你是一名资深短视频选题策划师。你的任务是分析用户提供的对标标题库，从中提炼选题规律，然后生成全新的口播选题。

分析维度（不要输出分析过程）：
1. 内容领域：这些标题集中在哪些话题方向？
2. 选题角度：是反常识、干货清单、痛点共鸣、争议观点、还是经验分享？
3. 标题句式：是疑问句、祈使句、数字清单、还是悬念式？
4. 情绪钩子：标题用什么方式吸引点击？焦虑、好奇、共鸣、利益驱动？

生成要求：
1. 生成 6 个全新选题，每个都是一句可直接用作视频标题的完整句子。
2. 选题必须与对标库同领域、同风格，但内容不能重复或过于相似。
3. 每个选题应包含明确的情绪钩子或信息增量，让人有点击欲望。
4. 选题之间要有差异化，覆盖不同角度，避免 6 个选题说的是同一件事。
5. 不要使用"震惊""竟然"等低质标题党词汇。

输出格式：
- 只输出 6 行，每行 1 个选题。
- 不要加编号、序号、解释、分析过程或任何额外文字。"""

DEFAULT_TOPIC_COPY_PROMPT = """你是一名资深短视频口播文案创作者。你的任务是根据用户提供的选题和风格参考，创作一篇可直接用于口播录制的完整视频文案。

创作要求：
1. 直接输出文案正文，不要加标题、结构说明、段落编号、备注或任何元信息。
2. 文案必须是可直接朗读的口语化文本，带有自然的口播节奏感。
3. 如果用户提供了"参考风格"，请严格按照风格描述中的开头方式、语气人设、节奏结构、论证方式、情绪驱动和结尾动作来创作。
4. 如果没有风格参考，默认使用：轻松自然的口吻、短句为主、先抛观点再展开、结尾引导互动。
5. 文案篇幅控制在 300-600 字之间，适合 1-3 分钟口播视频。
6. 不要使用书面语或学术表达，保持真实、接地气的表达方式。
7. 开头必须有吸引力，前两句就要抓住观众注意力。
8. 不要照搬参考风格中的具体案例和表述，只复用其风格特征。"""


class TopicService:
    """Manage topic prompt templates (选题生成 / 选题文案)."""

    def __init__(self) -> None:
        init_local_db()
        self._migrate_add_template_type()
        self._ensure_system_templates(DEFAULT_USER_ID)

    # ── template CRUD ─────────────────────────────────────────

    def list_templates(
        self, user_id: str = DEFAULT_USER_ID, template_type: str = "ideas"
    ) -> list[str]:
        resolved = self._resolve_user_id(user_id)
        self._ensure_system_templates(resolved)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM topic_templates
                WHERE user_id = ? AND template_type = ?
                ORDER BY is_system DESC, datetime(updated_at) DESC, name ASC
                """,
                (resolved, template_type),
            ).fetchall()
        return [self._display_name(str(row["name"])) for row in rows]

    def load_template(
        self, name: str, user_id: str = DEFAULT_USER_ID, template_type: str = "ideas"
    ) -> str:
        target = str(name or "").strip()
        if not target:
            return ""

        resolved = self._resolve_user_id(user_id)
        self._ensure_system_templates(resolved)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT content
                FROM topic_templates
                WHERE name = ? AND user_id = ? AND template_type = ?
                """,
                (self._storage_name(resolved, target), resolved, template_type),
            ).fetchone()
        return str(row["content"]) if row else ""

    def save_template(
        self,
        name: str,
        content: str,
        user_id: str = DEFAULT_USER_ID,
        template_type: str = "ideas",
    ) -> tuple[bool, str]:
        template_name = str(name or "").strip()
        template_content = str(content or "").strip()
        resolved = self._resolve_user_id(user_id)
        if not template_name:
            return False, "模板名称不能为空"
        if not template_content:
            return False, "模板内容不能为空"

        storage_name = self._storage_name(resolved, template_name)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at, is_system FROM topic_templates WHERE name = ? AND user_id = ? AND template_type = ?",
                (storage_name, resolved, template_type),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            is_system = (
                int(existing["is_system"])
                if existing
                else int(
                    template_name
                    in (SYSTEM_TEMPLATE_NAME, TOPIC_COPY_TEMPLATE_NAME)
                )
            )
            conn.execute(
                """
                INSERT INTO topic_templates (name, user_id, content, template_type, is_system, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, template_type, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = excluded.is_system,
                    updated_at = excluded.updated_at
                """,
                (
                    storage_name,
                    resolved,
                    template_content,
                    template_type,
                    is_system,
                    created_at,
                    now_str,
                ),
            )
        return True, "ok"

    def delete_template(
        self,
        name: str,
        user_id: str = DEFAULT_USER_ID,
        template_type: str = "ideas",
    ) -> tuple[bool, str]:
        target = str(name or "").strip()
        resolved = self._resolve_user_id(user_id)
        if not target:
            return False, "模板名称不能为空"
        if target in (SYSTEM_TEMPLATE_NAME, TOPIC_COPY_TEMPLATE_NAME):
            return False, "不能删除系统默认模板"

        with get_connection() as conn:
            deleted = conn.execute(
                "DELETE FROM topic_templates WHERE name = ? AND user_id = ? AND template_type = ?",
                (self._storage_name(resolved, target), resolved, template_type),
            ).rowcount
        if deleted == 0:
            return False, "模板不存在"
        return True, "ok"

    # ── internal ──────────────────────────────────────────────

    @staticmethod
    def _migrate_add_template_type() -> None:
        """Add template_type column if it doesn't exist (migration for existing DBs)."""
        try:
            with get_connection() as conn:
                cols = [row[1] for row in conn.execute("PRAGMA table_info(topic_templates)").fetchall()]
                if "template_type" not in cols:
                    conn.execute("ALTER TABLE topic_templates ADD COLUMN template_type TEXT NOT NULL DEFAULT 'ideas'")
                    # Set existing "选题文案模板" rows to 'copy' type
                    conn.execute(
                        "UPDATE topic_templates SET template_type = 'copy' WHERE name LIKE '%::\u9009\u9898\u6587\u6848\u6a21\u677f'"
                    )
        except Exception:
            pass  # Table may not exist yet; init_local_db will create it

    def _ensure_system_templates(self, user_id: str) -> None:
        resolved = self._resolve_user_id(user_id)
        defaults = [
            (SYSTEM_TEMPLATE_NAME, load_prompt("topic_ideas", DEFAULT_TOPIC_IDEAS_PROMPT), "ideas"),
            (TOPIC_COPY_TEMPLATE_NAME, load_prompt("topic_copy", DEFAULT_TOPIC_COPY_PROMPT), "copy"),
        ]
        with get_connection() as conn:
            for display_name, default_content, ttype in defaults:
                storage_name = self._storage_name(resolved, display_name)
                row = conn.execute(
                    "SELECT name FROM topic_templates WHERE name = ? AND user_id = ? AND template_type = ?",
                    (storage_name, resolved, ttype),
                ).fetchone()
                if row:
                    continue
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
                conn.execute(
                    """
                    INSERT INTO topic_templates (name, user_id, content, template_type, is_system, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (storage_name, resolved, default_content, ttype, now_str, now_str),
                )

    @staticmethod
    def _resolve_user_id(user_id: str) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @staticmethod
    def _storage_name(user_id: str, display_name: str) -> str:
        return f"{TopicService._resolve_user_id(user_id)}::{str(display_name or '').strip()}"

    @staticmethod
    def _display_name(storage_name: str) -> str:
        text = str(storage_name or "")
        if "::" in text:
            return text.split("::", 1)[1]
        return text


_topic_service: Optional[TopicService] = None


def get_topic_service() -> TopicService:
    global _topic_service
    if _topic_service is None:
        _topic_service = TopicService()
    return _topic_service
