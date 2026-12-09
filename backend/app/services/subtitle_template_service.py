from __future__ import annotations

import json
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.template_quota import (
    assert_custom_template_capacity,
    build_template_quota,
)

DEFAULT_SUBTITLE_FONT_FAMILY = "Alibaba PuHuiTi 3.0"


DEFAULT_SUBTITLE_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "subtitle_template_variety_burst",
        "name": "爆款综艺风",
        "description": "大字号、厚描边，适合强观点和情绪型口播。",
        "is_default": 1,
        "style": {
            "font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "font_size": 72,
            "margin_bottom": 220,
            "margin_lr": 80,
            "font_color": "#FFFFFF",
            "stroke_color": "#111111",
            "stroke_width": 5,
            "italic": False,
            "bold": True,
            "keyword_enable": True,
            "keywords": ["别再", "重点", "方法"],
            "keyword_font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "keyword_font_size": 80,
            "keyword_font_color": "#FFD400",
            "keyword_stroke_color": "#111111",
            "keyword_stroke_width": 5,
            "keyword_italic": False,
            "keyword_bold": True,
        },
    },
    {
        "id": "subtitle_template_clean_knowledge",
        "name": "知识极简风",
        "description": "更克制的白字黑描边，适合知识分享和教程。",
        "is_default": 0,
        "style": {
            "font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "font_size": 56,
            "margin_bottom": 180,
            "margin_lr": 60,
            "font_color": "#FFFFFF",
            "stroke_color": "#000000",
            "stroke_width": 3,
            "italic": False,
            "bold": False,
            "keyword_enable": False,
            "keywords": [],
            "keyword_font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "keyword_font_size": 62,
            "keyword_font_color": "#00D2FF",
            "keyword_stroke_color": "#000000",
            "keyword_stroke_width": 3,
            "keyword_italic": False,
            "keyword_bold": True,
        },
    },
    {
        "id": "subtitle_template_yellow_focus",
        "name": "黄字强调风",
        "description": "主字幕稳住信息，关键词用黄色拉重点。",
        "is_default": 0,
        "style": {
            "font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "font_size": 64,
            "margin_bottom": 210,
            "margin_lr": 70,
            "font_color": "#FFFFFF",
            "stroke_color": "#000000",
            "stroke_width": 4,
            "italic": False,
            "bold": True,
            "keyword_enable": True,
            "keywords": ["一定", "千万", "核心"],
            "keyword_font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "keyword_font_size": 70,
            "keyword_font_color": "#FFE34D",
            "keyword_stroke_color": "#000000",
            "keyword_stroke_width": 4,
            "keyword_italic": False,
            "keyword_bold": True,
        },
    },
    {
        "id": "subtitle_template_mobile_large",
        "name": "竖屏大字风",
        "description": "为竖屏口播准备的安全边距和更大的字号。",
        "is_default": 0,
        "style": {
            "font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "font_size": 78,
            "margin_bottom": 300,
            "margin_lr": 120,
            "font_color": "#FFFFFF",
            "stroke_color": "#000000",
            "stroke_width": 5,
            "italic": False,
            "bold": True,
            "keyword_enable": False,
            "keywords": [],
            "keyword_font_name": DEFAULT_SUBTITLE_FONT_FAMILY,
            "keyword_font_size": 86,
            "keyword_font_color": "#FFD400",
            "keyword_stroke_color": "#000000",
            "keyword_stroke_width": 5,
            "keyword_italic": False,
            "keyword_bold": True,
        },
    },
]

class SubtitleTemplateService:
    """Persist subtitle templates to the local SQLite database."""

    def __init__(self) -> None:
        init_local_db()
        self.data_dir = get_data_dir()
        self.generated_root = self.data_dir / "media" / "generated" / "subtitle_templates"
        self.package_temp_dir = self.data_dir / "media" / "temp" / "subtitle_template_packages"

    def list_templates(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        owner_id = str(user_id or "default_user")
        self._ensure_seed_templates(owner_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    id,
                    name,
                    description,
                    style_json,
                    preview_mode,
                    preview_video_path,
                    preview_cover_path,
                    preview_srt_path,
                    preview_title_text,
                    preview_duration_sec,
                    is_default,
                    is_system,
                    updated_at
                FROM subtitle_templates
                WHERE user_id = ?
                ORDER BY is_default DESC, datetime(updated_at) DESC, created_at DESC, id DESC
                """,
                (owner_id,),
            ).fetchall()
        return [self._row_to_template(row, owner_id) for row in rows]

    def get_template(self, template_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        owner_id = str(user_id or "default_user")
        self._ensure_seed_templates(owner_id)
        with get_connection() as conn:
            row = None
            for candidate_id in self._candidate_template_ids(owner_id, template_id):
                row = conn.execute(
                    """
                    SELECT
                        id,
                        name,
                        description,
                        style_json,
                        preview_mode,
                        preview_video_path,
                        preview_cover_path,
                        preview_srt_path,
                        preview_title_text,
                        preview_duration_sec,
                        is_default,
                        is_system,
                        updated_at
                    FROM subtitle_templates
                    WHERE id = ? AND user_id = ?
                    """,
                    (candidate_id, owner_id),
                ).fetchone()
                if row:
                    break
        return self._row_to_template(row, owner_id) if row else None

    def create_template(self, template: Dict[str, Any], user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any] | None]:
        owner_id = str(user_id or "default_user")
        normalized = self._normalize_template_payload(template)
        if isinstance(normalized, str):
            return False, normalized, None

        self._ensure_seed_templates(owner_id)
        storage_template_id = self._storage_template_id(owner_id, normalized["id"])
        now_str = normalized["updatedAt"] or self._now()
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._assert_custom_capacity(conn, owner_id)
                conn.execute(
                    """
                    INSERT INTO subtitle_templates (
                        id, user_id, name, description, style_json,
                        preview_mode, preview_video_path, preview_cover_path, preview_srt_path,
                        preview_title_text, preview_duration_sec, is_default, is_system,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        storage_template_id,
                        owner_id,
                        normalized["name"],
                        normalized["description"],
                        json.dumps(normalized["style"], ensure_ascii=False),
                        normalized["previewMode"],
                        normalized["previewVideoPath"],
                        normalized["previewCoverPath"],
                        normalized["previewSrtPath"],
                        normalized["previewTitleText"],
                        float(normalized["previewDurationSec"] or 0),
                        1 if normalized["isDefault"] else 0,
                        now_str,
                        now_str,
                    ),
                )
                if normalized["isDefault"]:
                    conn.execute(
                        """
                        UPDATE subtitle_templates
                        SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END
                        WHERE user_id = ?
                        """,
                        (storage_template_id, owner_id),
                    )
        except Exception as exc:
            if "UNIQUE constraint failed: subtitle_templates.user_id, subtitle_templates.name" in str(exc):
                return False, "字幕模板名称已存在", None
            if "UNIQUE constraint failed: subtitle_templates.id" in str(exc):
                return False, "字幕模板 ID 已存在", None
            raise

        saved = self.get_template(normalized["id"], owner_id)
        return True, "字幕模板创建成功", saved

    def update_template(
        self,
        template_id: str,
        template: Dict[str, Any],
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Dict[str, Any] | None]:
        owner_id = str(user_id or "default_user")
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not storage_template_id:
            return False, "字幕模板不存在", None
        existing = self.get_template(template_id, owner_id)
        if existing and existing.get("isSystem"):
            raise PermissionError("系统字幕模板为只读模板，不可编辑")

        normalized = self._normalize_template_payload({**template, "id": template_id})
        if isinstance(normalized, str):
            return False, normalized, None

        now_str = normalized["updatedAt"] or self._now()
        try:
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE subtitle_templates
                    SET name = ?, description = ?, style_json = ?,
                        preview_mode = ?, preview_video_path = ?, preview_cover_path = ?, preview_srt_path = ?,
                        preview_title_text = ?, preview_duration_sec = ?, is_default = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        normalized["name"],
                        normalized["description"],
                        json.dumps(normalized["style"], ensure_ascii=False),
                        normalized["previewMode"],
                        normalized["previewVideoPath"],
                        normalized["previewCoverPath"],
                        normalized["previewSrtPath"],
                        normalized["previewTitleText"],
                        float(normalized["previewDurationSec"] or 0),
                        1 if normalized["isDefault"] else 0,
                        now_str,
                        storage_template_id,
                        owner_id,
                    ),
                )
                if normalized["isDefault"]:
                    conn.execute(
                        """
                        UPDATE subtitle_templates
                        SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END
                        WHERE user_id = ?
                        """,
                        (storage_template_id, owner_id),
                    )
        except Exception as exc:
            if "UNIQUE constraint failed: subtitle_templates.user_id, subtitle_templates.name" in str(exc):
                return False, "字幕模板名称已存在", None
            raise

        saved = self.get_template(normalized["id"], owner_id)
        return True, "字幕模板更新成功", saved

    def delete_template(self, template_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        owner_id = str(user_id or "default_user")
        target = self.get_template(template_id, owner_id)
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not target:
            return False, "字幕模板不存在"
        if target.get("isSystem"):
            raise PermissionError("系统字幕模板不可删除")

        with get_connection() as conn:
            conn.execute(
                "DELETE FROM subtitle_templates WHERE id = ? AND user_id = ?",
                (storage_template_id, owner_id),
            )
            if target.get("isDefault"):
                row = conn.execute(
                    """
                    SELECT id
                    FROM subtitle_templates
                    WHERE user_id = ?
                    ORDER BY datetime(updated_at) DESC, created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (owner_id,),
                ).fetchone()
                if row:
                    conn.execute(
                        "UPDATE subtitle_templates SET is_default = 1 WHERE id = ? AND user_id = ?",
                        (str(row["id"]), owner_id),
                    )
        return True, "字幕模板删除成功"

    def clear_all_templates(self, user_id: str = "default_user") -> Tuple[bool, str, int]:
        """Delete only custom subtitle templates and return count deleted."""
        owner_id = str(user_id or "default_user")
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT COUNT(1) AS total
                FROM subtitle_templates
                WHERE user_id = ? AND is_system = 0
                """,
                (owner_id,),
            ).fetchone()
            count = int(row["total"] or 0) if row else 0
            conn.execute(
                "DELETE FROM subtitle_templates WHERE user_id = ? AND is_system = 0",
                (owner_id,),
            )
            remaining_default = conn.execute(
                """
                SELECT 1 FROM subtitle_templates
                WHERE user_id = ? AND is_default = 1
                LIMIT 1
                """,
                (owner_id,),
            ).fetchone()
            if remaining_default is None:
                replacement = conn.execute(
                    """
                    SELECT id FROM subtitle_templates
                    WHERE user_id = ?
                    ORDER BY is_system DESC, datetime(updated_at) DESC, created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (owner_id,),
                ).fetchone()
                if replacement:
                    conn.execute(
                        "UPDATE subtitle_templates SET is_default = 1 WHERE id = ? AND user_id = ?",
                        (str(replacement["id"]), owner_id),
                    )
        return True, f"已清空 {count} 个字幕模板", count

    def set_default(self, template_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        owner_id = str(user_id or "default_user")
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not storage_template_id:
            return False, "字幕模板不存在"

        with get_connection() as conn:
            conn.execute(
                """
                UPDATE subtitle_templates
                SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END, updated_at = ?
                WHERE user_id = ?
                """,
                (storage_template_id, self._now(), owner_id),
            )
        return True, "默认字幕模板已更新"

    def export_templates_package(self, user_id: str = "default_user") -> Path:
        owner_id = str(user_id or "default_user")
        templates = [
            template
            for template in self.list_templates(owner_id)
            if not template.get("isSystem")
        ]
        self.package_temp_dir.mkdir(parents=True, exist_ok=True)
        package_path = self.package_temp_dir / f"subtitle-templates-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.kbsubtpl"

        manifest_templates: List[Dict[str, Any]] = []
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for template in templates:
                export_item = json.loads(json.dumps(template, ensure_ascii=False))
                assets: Dict[str, str] = {}
                for field, filename in (
                    ("previewVideoPath", "preview.mp4"),
                    ("previewCoverPath", "cover.jpg"),
                    ("previewSrtPath", "preview.srt"),
                ):
                    raw_path = str(template.get(field) or "").strip()
                    if not raw_path:
                        continue
                    resolved = self.resolve_storage_path(raw_path)
                    if not resolved.exists() or not resolved.is_file():
                        continue
                    arcname = f"assets/{self._safe_path_segment(str(template.get('id') or 'template'))}/{filename}"
                    archive.write(resolved, arcname)
                    assets[field] = arcname
                export_item["assets"] = assets
                manifest_templates.append(export_item)

            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schema": "kb-ai-subtitle-template-pack",
                        "version": 1,
                        "exportedAt": self._now(),
                        "templates": manifest_templates,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        return package_path

    def import_templates_package(self, package_path: Path, user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any]]:
        owner_id = str(user_id or "default_user")
        source_path = Path(package_path)
        if not source_path.exists():
            return False, "字幕模板包不存在", {"imported": 0, "templates": []}

        created_asset_dirs: List[Path] = []
        prepared_templates: List[Dict[str, Any]] = []
        with zipfile.ZipFile(source_path, "r") as archive:
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            except KeyError:
                return False, "字幕模板包缺少 manifest.json", {"imported": 0, "templates": []}
            except json.JSONDecodeError:
                return False, "字幕模板包 manifest.json 格式不正确", {"imported": 0, "templates": []}

            if manifest.get("schema") != "kb-ai-subtitle-template-pack":
                return False, "字幕模板包类型不正确", {"imported": 0, "templates": []}
            templates = manifest.get("templates")
            if not isinstance(templates, list):
                return False, "字幕模板包里没有可导入的模板", {"imported": 0, "templates": []}

            valid_templates = [item for item in templates if isinstance(item, dict)]
            self.assert_can_create_custom_templates(owner_id, len(valid_templates))
            existing_templates = self.list_templates(owner_id)
            reserved_ids = {str(item.get("id") or "") for item in existing_templates}
            reserved_names = {str(item.get("name") or "") for item in existing_templates}
            try:
                for raw_template in valid_templates:
                    template = json.loads(json.dumps(raw_template, ensure_ascii=False))
                    source_id = str(template.get("id") or "").strip() or f"subtitle-template-{uuid.uuid4().hex[:8]}"
                    base_id = self._safe_template_id(source_id)
                    unique_id = base_id
                    while unique_id in reserved_ids:
                        unique_id = f"{base_id}-{uuid.uuid4().hex[:6]}"
                    reserved_ids.add(unique_id)
                    template["id"] = unique_id

                    base_name = str(template.get("name") or "导入字幕模板").strip() or "导入字幕模板"
                    unique_name = base_name
                    name_index = 2
                    while unique_name in reserved_names:
                        unique_name = f"{base_name} ({name_index})"
                        name_index += 1
                    reserved_names.add(unique_name)
                    template["name"] = unique_name
                    template["isDefault"] = False
                    template["updatedAt"] = self._now()

                    assets = template.pop("assets", {})
                    if isinstance(assets, dict) and assets:
                        target_dir = self.generated_root / self._safe_path_segment(owner_id) / unique_id
                        target_dir.mkdir(parents=True, exist_ok=False)
                        created_asset_dirs.append(target_dir)
                        for field, arcname in assets.items():
                            if field not in {"previewVideoPath", "previewCoverPath", "previewSrtPath"}:
                                continue
                            safe_arcname = str(arcname or "").replace("\\", "/")
                            if not safe_arcname.startswith("assets/") or ".." in Path(safe_arcname).parts:
                                continue
                            try:
                                info = archive.getinfo(safe_arcname)
                            except KeyError:
                                continue
                            target_path = target_dir / Path(safe_arcname).name
                            with archive.open(info) as source, target_path.open("wb") as target:
                                shutil.copyfileobj(source, target)
                            template[field] = self._to_storage_path(target_path)

                    normalized = self._normalize_template_payload(template)
                    if isinstance(normalized, str):
                        raise ValueError(normalized)
                    prepared_templates.append(normalized)

                storage_ids: List[str] = []
                with get_connection() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    self._assert_custom_capacity(
                        conn,
                        owner_id,
                        additional=len(prepared_templates),
                    )
                    for normalized in prepared_templates:
                        storage_id = self._storage_template_id(owner_id, normalized["id"])
                        conn.execute(
                            """
                            INSERT INTO subtitle_templates (
                                id, user_id, name, description, style_json,
                                preview_mode, preview_video_path, preview_cover_path, preview_srt_path,
                                preview_title_text, preview_duration_sec, is_default, is_system,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                            """,
                            (
                                storage_id,
                                owner_id,
                                normalized["name"],
                                normalized["description"],
                                json.dumps(normalized["style"], ensure_ascii=False),
                                normalized["previewMode"],
                                normalized["previewVideoPath"],
                                normalized["previewCoverPath"],
                                normalized["previewSrtPath"],
                                normalized["previewTitleText"],
                                float(normalized["previewDurationSec"] or 0),
                                normalized["updatedAt"] or self._now(),
                                normalized["updatedAt"] or self._now(),
                            ),
                        )
                        storage_ids.append(storage_id)
            except Exception:
                for target_dir in created_asset_dirs:
                    shutil.rmtree(target_dir, ignore_errors=True)
                raise

        imported_templates = [
            template
            for normalized in prepared_templates
            if (template := self.get_template(normalized["id"], owner_id)) is not None
        ]

        return True, f"已导入 {len(imported_templates)} 个字幕模板", {
            "imported": len(imported_templates),
            "templates": imported_templates,
        }

    def _ensure_seed_templates(self, user_id: str) -> None:
        meta_key = f"subtitle_templates_seeded:{user_id}"
        with get_connection() as conn:
            meta_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (meta_key,),
            ).fetchone()
            meta_value = str(meta_row["value"] or "") if meta_row else ""
            if meta_value in {"cleared", "disabled"}:
                return
            for template in DEFAULT_SUBTITLE_TEMPLATES:
                storage_template_id = self._storage_template_id(user_id, template["id"])
                conn.execute(
                    """
                    DELETE FROM subtitle_templates
                    WHERE user_id = ?
                      AND id = ?
                      AND is_system = 0
                    """,
                    (user_id, storage_template_id),
                )
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)",
                (meta_key, "disabled", self._now()),
            )

    def resolve_storage_path(self, raw_path: str) -> Path:
        normalized = str(raw_path or "").strip()
        if not normalized:
            return Path("")
        candidate = Path(normalized)
        if candidate.is_absolute():
            return candidate
        return self.data_dir / normalized.replace("\\", "/").lstrip("/")

    def _to_storage_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.data_dir)).replace("\\", "/")
        except ValueError:
            return str(path)

    def _make_unique_template_id(self, template_id: str, user_id: str) -> str:
        base = self._safe_template_id(template_id)
        candidate = base
        while self.get_template(candidate, user_id):
            candidate = f"{base}-{uuid.uuid4().hex[:6]}"
        return candidate

    def _make_unique_template_name(self, name: str, user_id: str) -> str:
        base = name.strip() or "导入字幕模板"
        existing = {str(item.get("name") or "") for item in self.list_templates(user_id)}
        if base not in existing:
            return base
        index = 2
        while f"{base} ({index})" in existing:
            index += 1
        return f"{base} ({index})"

    @staticmethod
    def _safe_template_id(value: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in str(value or "").strip()).strip("-")
        return safe or f"subtitle-template-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _safe_path_segment(value: str) -> str:
        return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(value or "").strip()) or "default_user"

    @staticmethod
    def _normalize_template_payload(template: Dict[str, Any]) -> Dict[str, Any] | str:
        template_id = str(template.get("id", "")).strip()
        if not template_id:
            return "template.id cannot be empty"

        name = str(template.get("name", "")).strip()
        if not name:
            return "template.name cannot be empty"

        style = template.get("style")
        if not isinstance(style, dict):
            return "template.style must be an object"

        normalized_style = json.loads(json.dumps(style, ensure_ascii=False))
        if not isinstance(normalized_style.get("keywords"), list):
            normalized_style["keywords"] = []

        preview_mode = str(template.get("previewMode", "") or "standard").strip() or "standard"
        if preview_mode not in {"standard", "project_snapshot"}:
            preview_mode = "standard"

        return {
            "id": template_id,
            "name": name,
            "description": str(template.get("description", "") or "").strip(),
            "style": normalized_style,
            "previewMode": preview_mode,
            "previewVideoPath": str(template.get("previewVideoPath", "") or "").strip(),
            "previewCoverPath": str(template.get("previewCoverPath", "") or "").strip(),
            "previewSrtPath": str(template.get("previewSrtPath", "") or "").strip(),
            "previewTitleText": str(template.get("previewTitleText", "") or "").strip(),
            "previewDurationSec": float(template.get("previewDurationSec", 0) or 0),
            "isDefault": bool(template.get("isDefault", False)),
            "updatedAt": str(template.get("updatedAt", "") or "").strip(),
        }

    @staticmethod
    def _row_to_template(row: Any, user_id: str = "default_user") -> Dict[str, Any]:
        try:
            style = json.loads(str(row["style_json"] or "{}"))
        except json.JSONDecodeError:
            style = {}
        return {
            "id": SubtitleTemplateService._display_template_id(user_id, str(row["id"])),
            "name": str(row["name"]),
            "description": str(row["description"] or ""),
            "style": style,
            "previewMode": str(row["preview_mode"] or "standard"),
            "previewVideoPath": str(row["preview_video_path"] or ""),
            "previewCoverPath": str(row["preview_cover_path"] or ""),
            "previewSrtPath": str(row["preview_srt_path"] or ""),
            "previewTitleText": str(row["preview_title_text"] or ""),
            "previewDurationSec": float(row["preview_duration_sec"] or 0),
            "isDefault": bool(row["is_default"]),
            "isSystem": bool(row["is_system"]),
            "updatedAt": str(row["updated_at"] or ""),
        }

    def get_quota(self, user_id: str = "default_user") -> Dict[str, int]:
        owner_id = self._resolve_user_id(user_id)
        self._ensure_seed_templates(owner_id)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(1) AS total
                FROM subtitle_templates
                WHERE user_id = ? AND is_system = 0
                """,
                (owner_id,),
            ).fetchone()
        return build_template_quota(int(row["total"] or 0) if row else 0)

    def assert_can_create_custom_templates(
        self,
        user_id: str = "default_user",
        additional: int = 1,
    ) -> Dict[str, int]:
        owner_id = self._resolve_user_id(user_id)
        self._ensure_seed_templates(owner_id)
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            custom_count = self._assert_custom_capacity(
                conn,
                owner_id,
                additional=additional,
            )
        return build_template_quota(custom_count)

    @staticmethod
    def _assert_custom_capacity(
        conn: Any,
        owner_id: str,
        *,
        additional: int = 1,
    ) -> int:
        return assert_custom_template_capacity(
            conn,
            table_name="subtitle_templates",
            user_id=owner_id,
            resource="subtitle_template",
            label="字幕模板",
            additional=additional,
        )

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or "default_user").strip() or "default_user"

    @classmethod
    def _storage_template_id(cls, user_id: str | None, template_id: str) -> str:
        owner_id = cls._resolve_user_id(user_id)
        raw_target = str(template_id or "").strip()
        if not raw_target:
            return ""
        target = cls._safe_template_id(raw_target)
        prefix = f"{owner_id}::"
        if owner_id == "default_user" or target.startswith(prefix):
            return target
        return f"{prefix}{target}"

    @classmethod
    def _display_template_id(cls, user_id: str | None, template_id: str) -> str:
        text = str(template_id or "")
        prefix = f"{cls._resolve_user_id(user_id)}::"
        if text.startswith(prefix):
            return text[len(prefix):]
        return text

    @classmethod
    def _candidate_template_ids(cls, user_id: str | None, template_id: str | None) -> list[str]:
        target = str(template_id or "").strip()
        candidates = [cls._storage_template_id(user_id, target)] if target else []
        safe_target = cls._safe_template_id(target) if target else ""
        if safe_target and safe_target not in candidates:
            candidates.append(safe_target)
        if target and target not in candidates:
            candidates.append(target)
        return candidates

    def _find_existing_template_id(self, template_id: str | None, user_id: str | None) -> str:
        owner_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            for candidate_id in self._candidate_template_ids(owner_id, template_id):
                row = conn.execute(
                    "SELECT id FROM subtitle_templates WHERE id = ? AND user_id = ?",
                    (candidate_id, owner_id),
                ).fetchone()
                if row:
                    return str(row["id"])
        return ""
