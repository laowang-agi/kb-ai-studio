"""
Application configuration storage.

User-facing settings are stored in SQLite. Legacy JSON files are migrated on
first access for compatibility with older local installs.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from app.core.local_db import get_connection
from app.core.sensitive_crypto import decrypt_sensitive_text, encrypt_sensitive_text


DEFAULT_USER_ID = "default_user"


class AppConfig:
    """Application config manager backed by SQLite."""

    def __init__(self, config_path: Optional[Path] = None, user_id: Optional[str] = None):
        backend_dir = Path(__file__).resolve().parents[1]
        self._legacy_default_path = backend_dir / "config.json"
        self._legacy_user_dir = backend_dir / "data" / "user_configs"
        self._user_id = self._resolve_user_id(user_id)
        self._config_path = Path(config_path) if config_path else None
        self._data: dict[str, Any] = {}
        self._ensure_table()
        self._load()

    @staticmethod
    def _resolve_user_id(user_id: Optional[str]) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat()

    def _ensure_table(self) -> None:
        with get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS general_settings_configs (
                    user_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _legacy_path_for_user(self) -> Path:
        if self._config_path is not None:
            return self._config_path
        if self._user_id == DEFAULT_USER_ID:
            return self._legacy_default_path
        safe_user = self._user_id.replace("/", "_").replace("\\", "_")
        return self._legacy_user_dir / f"config__{safe_user}.json"

    def _load_legacy_payload(self) -> dict[str, Any]:
        path = self._legacy_path_for_user()
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _migrate_legacy_if_needed(self) -> dict[str, Any]:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT payload_json FROM general_settings_configs WHERE user_id = ?",
                (self._user_id,),
            ).fetchone()
            if row:
                try:
                    payload = json.loads(decrypt_sensitive_text(row["payload_json"] or "{}"))
                except json.JSONDecodeError:
                    payload = {}
                return payload if isinstance(payload, dict) else {}

            payload = self._load_legacy_payload()
            if payload:
                now = self._now()
                conn.execute(
                    """
                    INSERT INTO general_settings_configs (user_id, payload_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (self._user_id, encrypt_sensitive_text(json.dumps(payload, ensure_ascii=False)), now, now),
                )
            return payload if isinstance(payload, dict) else {}

    def _load(self) -> None:
        self._data = dict(self._migrate_legacy_if_needed())

    def _save(self) -> None:
        now = self._now()
        payload_json = json.dumps(self._data, ensure_ascii=False, indent=2)
        stored_payload_json = encrypt_sensitive_text(payload_json)
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO general_settings_configs (user_id, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (self._user_id, stored_payload_json, now, now),
            )

    def load(self) -> dict:
        self._load()
        return dict(self._data)

    def save(self, updates: dict) -> None:
        self._data.update(updates)
        self._save()

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self._save()

    def get_llm_api_key(self) -> str:
        return self.get("llm_api_key", "")

    def set_llm_api_key(self, key: str) -> None:
        self.set("llm_api_key", key)

    def get_selected_model(self) -> str:
        return self.get("selected_model", "deepseek-v4-pro")

    def set_selected_model(self, model: str) -> None:
        self.set("selected_model", model)

    def get_material_api_key(self) -> str:
        return self.get("material_api_key", "")

    def get_material_platform(self) -> str:
        return self.get("material_api_platform", "youyun")

    def get_youyun_api_key(self) -> str:
        return self.get("youyun_api_key", "")
