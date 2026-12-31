from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from app.services.title_service import TEXT_SENTINEL_END, TEXT_SENTINEL_START, TitleService
from app.utils.migrate_title_prompt import LEGACY_TITLE_PROMPT_SHA256ES, migrate


BACKEND_DIR = Path(__file__).resolve().parents[1]
PROMPT_PATH = BACKEND_DIR / "app" / "prompts" / "title_topic_default.txt"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _create_title_templates_db(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE title_templates (
                name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                content TEXT NOT NULL,
                is_system INTEGER NOT NULL,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )


def test_bundled_prompt_uses_requested_title_and_topic_contract() -> None:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")

    assert "# 短视频标题与话题生成提示词" in prompt
    assert "字数严格控制在2-12个字" in prompt
    assert "每个文案生成2-5个话题" in prompt
    assert "每个话题严格控制在2-6个字" in prompt
    assert "标题：[生成的标题文本]" in prompt
    assert "话题：[话题1] [话题2] [话题3]..." in prompt
    assert TEXT_SENTINEL_START in prompt
    assert TEXT_SENTINEL_END in prompt


def test_prompt_output_format_is_parsed_for_manual_and_queued_title_calls() -> None:
    service = object.__new__(TitleService)
    response = "标题：女性经济独立是必修课\n话题：女性成长 女性独立 女性智慧 人间清醒 认知"

    parsed = service._parse_response(response)

    assert parsed["title"] == "女性经济独立是必修课"
    assert parsed["topics"] == ["女性成长", "女性独立", "女性智慧", "人间清醒", "认知"]


def test_migration_updates_untouched_previous_default_and_preserves_custom_template(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    backup_root = tmp_path / "backups"
    _create_title_templates_db(db_path)
    previous_prompt = "previous bundled prompt"
    previous_hash = _sha256(previous_prompt)
    custom_prompt = "我的自定义标题规则"
    new_prompt = PROMPT_PATH.read_text(encoding="utf-8")

    LEGACY_TITLE_PROMPT_SHA256ES.add(previous_hash)
    try:
        with sqlite3.connect(db_path) as conn:
            conn.executemany(
                """
                INSERT INTO title_templates(name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, '2026-07-01', '2026-07-01')
                """,
                [
                    ("default_user::系统默认模板", "default_user", previous_prompt),
                    ("custom_user::系统默认模板", "custom_user", custom_prompt),
                ],
            )

        result = migrate(db_path, PROMPT_PATH, backup_root)
    finally:
        LEGACY_TITLE_PROMPT_SHA256ES.discard(previous_hash)

    assert result["updated"] == 1
    assert result["modified_skipped"] == 1
    assert Path(result["backup_path"]).exists()
    with sqlite3.connect(db_path) as conn:
        rows = dict(conn.execute("SELECT user_id, content FROM title_templates").fetchall())
    assert rows["default_user"] == new_prompt
    assert rows["custom_user"] == custom_prompt
