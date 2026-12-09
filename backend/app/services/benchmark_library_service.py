"""Benchmark library persistence service backed by SQLite."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.core.business_logging import get_business_logger, log_step
from app.core.local_db import get_connection, get_data_dir, init_local_db


logger = get_business_logger(__name__)
DEFAULT_USER_ID = "default_user"
LOG_SCOPE = "选题库"


class BenchmarkLibraryService:
    """Persist benchmark libraries to the local SQLite database."""

    def __init__(self, data_dir: str | None = None):
        self.data_dir = Path(data_dir).resolve() if data_dir else get_data_dir()
        self.legacy_json_path = self.data_dir / "benchmark_libraries.json"
        init_local_db()
        self._migrate_legacy_json_if_needed()

    def list_libraries(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        log_step(logger, LOG_SCOPE, "开始读取选题库列表")
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, name, platform, source_creator_url, updated_at
                FROM benchmark_libraries
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, created_at DESC, id DESC
                """,
                (resolved_user_id,),
            ).fetchall()

            libraries: List[Dict[str, Any]] = []
            for row in rows:
                title_rows = conn.execute(
                    """
                    SELECT title
                    FROM benchmark_titles
                    WHERE library_id = ?
                    ORDER BY order_no ASC, id ASC
                    """,
                    (row["id"],),
                ).fetchall()
                libraries.append(
                    {
                        "id": self._display_id(row["id"], resolved_user_id),
                        "name": row["name"],
                        "platform": row["platform"],
                        "sourceCreatorUrl": row["source_creator_url"],
                        "titles": [self._normalize_title(title_row["title"]) for title_row in title_rows],
                        "updatedAt": row["updated_at"],
                    }
                )

            log_step(logger, LOG_SCOPE, "选题库列表读取完成，共 %s 个", len(libraries))
            return libraries

    def save_library(self, library: Dict[str, Any], user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any]]:
        log_step(logger, LOG_SCOPE, "开始保存选题库")
        with get_connection() as conn:
            success, message, normalized = self._save_library_conn(conn, library, self._resolve_user_id(user_id))
            if success:
                self._set_meta(conn, "benchmark_last_updated", normalized["updatedAt"])
                log_step(
                    logger,
                    LOG_SCOPE,
                    "选题库保存完成，名称=%s，标题数=%s",
                    normalized["name"],
                    len(normalized["titles"]),
                )
            return success, message, normalized

    def _save_library_conn(self, conn, library: Dict[str, Any], user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any]]:
        library_id = str(library.get("id", "")).strip()
        storage_library_id = self._storage_id(user_id, library_id)
        if not library_id:
            return False, "library.id 不能为空", library

        name = str(library.get("name", "")).strip()
        if not name:
            return False, "library.name 不能为空", library

        clean_titles = []
        for value in library.get("titles") or []:
            normalized_title = self._normalize_title(value)
            if normalized_title:
                clean_titles.append(normalized_title)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        normalized = {
            "id": library_id,
            "name": name,
            "platform": str(library.get("platform", "抖音") or "抖音"),
            "sourceCreatorUrl": str(library.get("sourceCreatorUrl", "") or ""),
            "titles": clean_titles,
            "updatedAt": str(library.get("updatedAt", "") or now_str),
        }

        existing = conn.execute(
            "SELECT created_at, user_id FROM benchmark_libraries WHERE id = ?",
            (storage_library_id,),
        ).fetchone()
        if existing and str(existing["user_id"] or "default_user") != user_id:
            return False, "library.id 宸插瓨鍦ㄤ簬鍏朵粬鐢ㄦ埛", library
        created_at = existing["created_at"] if existing else normalized["updatedAt"]

        conn.execute(
            """
            INSERT INTO benchmark_libraries (
                id, user_id, name, platform, source_creator_url, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                user_id = excluded.user_id,
                name = excluded.name,
                platform = excluded.platform,
                source_creator_url = excluded.source_creator_url,
                updated_at = excluded.updated_at
            """,
            (
                storage_library_id,
                user_id,
                normalized["name"],
                normalized["platform"],
                normalized["sourceCreatorUrl"],
                created_at,
                normalized["updatedAt"],
            ),
        )
        conn.execute("DELETE FROM benchmark_titles WHERE library_id = ?", (storage_library_id,))
        for index, title in enumerate(clean_titles):
            conn.execute(
                """
                INSERT INTO benchmark_titles (library_id, title, order_no, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (storage_library_id, title, index, now_str),
            )
        return True, "保存成功", normalized

    def delete_library(self, library_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        target_id = library_id.strip()
        if not target_id:
            return False, "library_id 不能为空"

        log_step(logger, LOG_SCOPE, "开始删除选题库，ID=%s", target_id)
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            deleted = 0
            for candidate_id in self._candidate_storage_ids(resolved_user_id, target_id):
                deleted += conn.execute(
                    "DELETE FROM benchmark_libraries WHERE id = ? AND user_id = ?",
                    (candidate_id, resolved_user_id),
                ).rowcount
            if deleted == 0:
                return False, "未找到对应选题库"
            self._set_meta(conn, "benchmark_last_deleted_id", target_id)

        log_step(logger, LOG_SCOPE, "选题库删除完成，ID=%s", target_id)
        return True, "删除成功"

    def _migrate_legacy_json_if_needed(self) -> None:
        if not self.legacy_json_path.exists():
            return

        try:
            with open(self.legacy_json_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            return

        libraries = payload.get("libraries", []) if isinstance(payload, dict) else []
        if not isinstance(libraries, list) or not libraries:
            return

        with get_connection() as conn:
            has_rows = conn.execute("SELECT COUNT(1) AS count FROM benchmark_libraries").fetchone()
            if has_rows and int(has_rows["count"]) > 0:
                return

            for item in libraries:
                if not isinstance(item, dict):
                    continue
                self._save_library_conn(conn, item, "default_user")

            self._set_meta(
                conn,
                "benchmark_legacy_json_migrated_at",
                datetime.now().isoformat(timespec="seconds"),
            )

    def _set_meta(self, conn, key: str, value: str) -> None:
        now_iso = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO app_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, now_iso),
        )

    @staticmethod
    def _normalize_title(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        text = re.sub(r"(?:\s*#[^\s#]*)+\s*$", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @classmethod
    def _storage_id(cls, user_id: str | None, display_id: str) -> str:
        resolved_user_id = cls._resolve_user_id(user_id)
        target = str(display_id or "").strip()
        prefix = f"{resolved_user_id}::"
        if resolved_user_id == DEFAULT_USER_ID or target.startswith(prefix):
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
