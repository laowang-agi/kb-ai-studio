import json
import sqlite3
from contextlib import contextmanager

from app.api.schemas.subtitle import SubtitleStyle
from app.services import subtitle_template_service as service_module


def test_subtitle_template_persists_smart_wrap_in_style_json(tmp_path, monkeypatch):
    db_path = tmp_path / "app.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE subtitle_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                preview_mode TEXT NOT NULL DEFAULT 'standard',
                preview_video_path TEXT NOT NULL DEFAULT '',
                preview_cover_path TEXT NOT NULL DEFAULT '',
                preview_srt_path TEXT NOT NULL DEFAULT '',
                preview_title_text TEXT NOT NULL DEFAULT '',
                preview_duration_sec REAL NOT NULL DEFAULT 0,
                is_default INTEGER NOT NULL DEFAULT 0,
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    @contextmanager
    def isolated_connection():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(service_module, "init_local_db", lambda: None)
    monkeypatch.setattr(service_module, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(service_module, "get_connection", isolated_connection)

    service = service_module.SubtitleTemplateService()
    monkeypatch.setattr(service, "_ensure_seed_templates", lambda user_id: None)
    style = SubtitleStyle(smart_wrap=False).model_dump()
    success, _, created = service.create_template(
        {
            "id": "smart-wrap-template",
            "name": "Smart wrap persistence",
            "style": style,
        },
        "user-1",
    )

    assert success is True
    assert created["style"]["smart_wrap"] is False
    assert service.get_template("smart-wrap-template", "user-1")["style"]["smart_wrap"] is False
    with isolated_connection() as conn:
        stored = conn.execute(
            "SELECT style_json FROM subtitle_templates WHERE id = ? AND user_id = ?",
            ("user-1::smart-wrap-template", "user-1"),
        ).fetchone()
    assert json.loads(stored["style_json"])["smart_wrap"] is False
