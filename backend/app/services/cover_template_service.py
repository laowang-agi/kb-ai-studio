from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Tuple

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.cover_text_layout import (
    COVER_TEXT_LAYOUT_VERSION,
    MAX_COVER_TEXT_LAYER_LENGTH,
    CoverTextLayoutValidationError,
    derive_legacy_cover_style,
    normalize_cover_style,
    resolve_cover_text_layout,
)
from app.services.template_quota import (
    assert_custom_template_capacity,
    build_template_quota,
)
from app.services.workflow_defaults import get_workflow_step_defaults


_WORKFLOW_COVER_DEFAULTS = get_workflow_step_defaults()["step7_cover"]
DEFAULT_COMPOSITION_TEMPLATE = str(_WORKFLOW_COVER_DEFAULTS["composition_template"])
VALID_COMPOSITION_TEMPLATES = {"classic-title", "launch-lockup", "aurora-end-card"}
SEED_VERSION = "hf-p0-3-v1"

logger = logging.getLogger(__name__)

_COVER_TEMPLATE_CLEANUP_META_PREFIX = "cover_template_asset_cleanup:"
_COVER_TEMPLATE_IMPORT_META_PREFIX = "cover_template_import_batch:"
_COVER_TEMPLATE_IMPORT_LEASE_SECONDS = 60 * 60
MAX_COVER_TEMPLATE_ID_LENGTH = 128
_COVER_TEMPLATE_PACKAGE_MAX_MEMBERS = 512
_COVER_TEMPLATE_PACKAGE_MAX_TEMPLATES = 256
_COVER_TEMPLATE_PACKAGE_MAX_ARCHIVE_BYTES = 200 * 1024 * 1024
_COVER_TEMPLATE_PACKAGE_MAX_MANIFEST_BYTES = 2 * 1024 * 1024
_COVER_TEMPLATE_PACKAGE_MAX_MEMBER_BYTES = 16 * 1024 * 1024
_COVER_TEMPLATE_PACKAGE_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_COVER_TEMPLATE_PACKAGE_MAX_TOTAL_BYTES = 256 * 1024 * 1024
_COVER_TEMPLATE_PACKAGE_MAX_COMPRESSION_RATIO = 200.0
_COVER_TEMPLATE_PACKAGE_STREAM_CHUNK_BYTES = 1024 * 1024

DEFAULT_COVER_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "hf-lockup",
        "name": "中央锁屏",
        "description": "专业封面模板，适合口播重点标题",
        "is_default": 1,
        "preview_class_name": "hf:launch-lockup",
        "composition_template": "launch-lockup",
        "style": {
            "font_color": "#ffffff",
            "stroke_color": "#07111f",
            "stroke_width": 3,
            "shadow_alpha": 85,
            "shadow_depth": 6,
            "shadow_blur": 2,
            "bg_opacity": 0,
            "font_size": 72,
            "bold": True,
            "italic": False,
            "letter_spacing": 1,
            "position_y": -170,
            "bottom_margin": 1130,
        },
    },
    {
        "id": "hf-aurora-end-card",
        "name": "极光标题",
        "description": "专业封面模板，适合强视觉标题",
        "is_default": 0,
        "preview_class_name": "hf:aurora-end-card",
        "composition_template": "aurora-end-card",
        "style": {
            "font_color": "#ffffff",
            "stroke_color": "#06111f",
            "stroke_width": 2,
            "shadow_alpha": 75,
            "shadow_depth": 8,
            "shadow_blur": 4,
            "bg_opacity": 18,
            "bg_color": "#020617",
            "bg_width_offset": 18,
            "bg_height_offset": 10,
            "bg_radius": 18,
            "font_size": 68,
            "bold": True,
            "italic": False,
            "letter_spacing": 1,
            "position_y": -110,
            "bottom_margin": 1070,
        },
    },
    {
        "id": "bold-yellow",
        "name": "爆款黄字",
        "description": "醒目描边",
        "is_default": 1,
        "preview_class_name": "from-zinc-950 via-zinc-900 to-neutral-800",
        "style": {
            "font_color": "#ffd200",
            "stroke_color": "#000000",
            "stroke_width": 3,
            "shadow_alpha": 100,
            "shadow_depth": 4,
            "shadow_blur": 0,
            "bg_opacity": 0,
            "font_size": 56,
            "bold": True,
            "italic": False,
            "letter_spacing": 2,
        },
    },
    {
        "id": "clean-white",
        "name": "清爽白字",
        "description": "干净通用",
        "is_default": 0,
        "preview_class_name": "from-sky-500 via-cyan-500 to-emerald-400",
        "style": {
            "font_color": "#ffffff",
            "stroke_color": "#111827",
            "stroke_width": 2,
            "shadow_alpha": 80,
            "shadow_depth": 3,
            "shadow_blur": 2,
            "bg_opacity": 0,
            "font_size": 52,
            "bold": True,
            "italic": False,
            "letter_spacing": 1,
        },
    },
    {
        "id": "red-banner",
        "name": "红底强提醒",
        "description": "促销强调",
        "is_default": 0,
        "preview_class_name": "from-red-500 via-rose-500 to-orange-400",
        "style": {
            "font_color": "#ffffff",
            "stroke_color": "#7f1d1d",
            "stroke_width": 1,
            "shadow_alpha": 45,
            "shadow_depth": 2,
            "shadow_blur": 2,
            "bg_opacity": 88,
            "bg_color": "#ef4444",
            "bg_width_offset": 22,
            "bg_height_offset": 12,
            "bg_radius": 18,
            "font_size": 50,
            "bold": True,
            "italic": False,
            "letter_spacing": 1,
        },
    },
    {
        "id": "magazine-title",
        "name": "杂志标题",
        "description": "质感封面",
        "is_default": 0,
        "preview_class_name": "from-indigo-600 via-violet-500 to-fuchsia-500",
        "style": {
            "font_color": "#ffffff",
            "stroke_color": "#312e81",
            "stroke_width": 1,
            "shadow_alpha": 70,
            "shadow_depth": 5,
            "shadow_blur": 4,
            "bg_opacity": 28,
            "bg_color": "#111827",
            "bg_width_offset": 18,
            "bg_height_offset": 10,
            "bg_radius": 14,
            "font_size": 50,
            "bold": True,
            "italic": True,
            "letter_spacing": 2,
        },
    },
]

LEGACY_SEED_TEMPLATE_LABELS = (
    (
        "hf-lockup",
        "HF 中央锁屏",
        "中央锁屏",
        "HyperFrames 官方栈封面模板，适合口播重点标题",
        "专业封面模板，适合口播重点标题",
    ),
    (
        "hf-aurora-end-card",
        "HF 极光标题",
        "极光标题",
        "HyperFrames 官方栈封面模板，适合强视觉标题",
        "专业封面模板，适合强视觉标题",
    ),
)

class CoverTemplateService:
    """Persist cover templates to the local SQLite database."""

    def __init__(self) -> None:
        init_local_db()
        self.data_dir = get_data_dir()
        self.asset_root = self.data_dir / "media" / "generated" / "cover_templates"
        self.package_temp_dir = self.data_dir / "media" / "temp" / "cover_template_exports"

    def list_templates(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        owner_id = str(user_id or "default_user")
        self._ensure_seed_templates(owner_id)
        self._migrate_legacy_user_assets(owner_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, name, description, style_json, layout_version, text_layout_json,
                       source_mode, custom_cover_mode, cover_image_path,
                       preview_title_text, preview_class_name, composition_template,
                       is_default, is_system, updated_at
                FROM cover_templates
                WHERE user_id = ?
                ORDER BY is_default DESC, datetime(updated_at) DESC, datetime(created_at) DESC, id DESC
                """,
                (owner_id,),
            ).fetchall()
        return [self._row_to_template(row, owner_id) for row in rows]

    def get_template(self, template_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        owner_id = str(user_id or "default_user")
        self._ensure_seed_templates(owner_id)
        self._migrate_legacy_user_assets(owner_id)
        with get_connection() as conn:
            row = None
            for candidate_id in self._candidate_template_ids(owner_id, template_id):
                row = conn.execute(
                    """
                    SELECT id, name, description, style_json, layout_version, text_layout_json,
                           source_mode, custom_cover_mode, cover_image_path,
                           preview_title_text, preview_class_name, composition_template,
                           is_default, is_system, updated_at
                    FROM cover_templates
                    WHERE id = ? AND user_id = ?
                    """,
                    (candidate_id, owner_id),
                ).fetchone()
                if row:
                    break
        return self._row_to_template(row, owner_id) if row else None

    def create_template(
        self,
        template: Dict[str, Any],
        user_id: str = "default_user",
        *,
        server_cover_image_path: str | Path | None = None,
    ) -> Tuple[bool, str, Dict[str, Any] | None]:
        owner_id = str(user_id or "default_user")
        normalized = self._normalize_template_payload(template)
        if isinstance(normalized, str):
            return False, normalized, None

        self._ensure_seed_templates(owner_id)
        # Generic create requests are untrusted. A template image may only be
        # attached by a server-controlled workflow/import/upload path.
        normalized["coverImagePath"] = (
            self._safe_relative_path(
                self._resolve_owned_template_cover_image_path(
                    normalized["id"],
                    owner_id,
                    server_cover_image_path,
                )
            )
            if str(server_cover_image_path or "").strip()
            else ""
        )
        normalized["sourceMode"] = (
            "custom_image" if normalized["coverImagePath"] else "clean_first_frame"
        )
        storage_template_id = self._storage_template_id(owner_id, normalized["id"])
        now_str = normalized["updatedAt"] or self._now()
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._assert_custom_capacity(conn, owner_id)
                self._insert_template_record(
                    conn,
                    normalized,
                    owner_id,
                    storage_template_id=storage_template_id,
                    now_str=now_str,
                )
        except Exception as exc:
            if "UNIQUE constraint failed: cover_templates.user_id, cover_templates.name" in str(exc):
                return False, "封面模板名称已存在", None
            if "UNIQUE constraint failed: cover_templates.id" in str(exc):
                return False, "封面模板 ID 已存在", None
            raise

        saved = self.get_template(normalized["id"], owner_id)
        return True, "封面模板创建成功", saved

    def _insert_template_record(
        self,
        conn: Any,
        normalized: Dict[str, Any],
        owner_id: str,
        *,
        storage_template_id: str | None = None,
        now_str: str | None = None,
    ) -> str:
        """Insert one normalized template using the caller's transaction."""

        resolved_storage_id = (
            str(storage_template_id or "").strip()
            or self._storage_template_id(owner_id, normalized["id"])
        )
        resolved_now = str(now_str or "").strip() or self._now()
        conn.execute(
            """
            INSERT INTO cover_templates (
                id, user_id, name, description, style_json, layout_version, text_layout_json,
                source_mode, custom_cover_mode,
                cover_image_path, preview_title_text, preview_class_name, composition_template,
                is_default, is_system, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                resolved_storage_id,
                owner_id,
                normalized["name"],
                normalized["description"],
                json.dumps(normalized["style"], ensure_ascii=False),
                normalized["layoutVersion"],
                json.dumps(normalized["textLayout"], ensure_ascii=False),
                normalized["sourceMode"],
                normalized["customCoverMode"],
                normalized["coverImagePath"],
                normalized["previewTitleText"],
                normalized["previewClassName"],
                normalized["compositionTemplate"],
                1 if normalized["isDefault"] else 0,
                resolved_now,
                resolved_now,
            ),
        )
        if normalized["isDefault"]:
            conn.execute(
                """
                UPDATE cover_templates
                SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END
                WHERE user_id = ?
                """,
                (resolved_storage_id, owner_id),
            )
        return resolved_storage_id

    def update_template(
        self,
        template_id: str,
        template: Dict[str, Any],
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Dict[str, Any] | None]:
        owner_id = str(user_id or "default_user")
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not storage_template_id:
            return False, "封面模板不存在", None
        existing = self.get_template(template_id, owner_id)
        if not existing:
            return False, "封面模板不存在", None
        if existing.get("isSystem"):
            raise PermissionError("系统封面模板为只读模板，不可编辑")
        canonical_template_id = str(existing.get("id") or "").strip()
        if not canonical_template_id:
            return False, "封面模板不存在", None

        normalized = self._normalize_template_payload(
            {**template, "id": canonical_template_id}
        )
        if isinstance(normalized, str):
            return False, normalized, None
        # Metadata updates must never let the client replace a server-owned
        # image path. The one supported exception is an explicit switch back
        # to the clean first frame, which clears the current owned image.
        clear_owned_cover_image = (
            str(template.get("sourceMode") or "").strip() == "clean_first_frame"
            and not str(template.get("coverImagePath") or "").strip()
        )
        if clear_owned_cover_image:
            self.retry_pending_asset_cleanup()
        if clear_owned_cover_image:
            normalized["coverImagePath"] = ""
            normalized["sourceMode"] = "clean_first_frame"

        now_str = normalized["updatedAt"] or self._now()
        old_cover_path_to_cleanup = ""
        try:
            with get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute(
                    """
                    SELECT cover_image_path
                    FROM cover_templates
                    WHERE id = ? AND user_id = ?
                    """,
                    (storage_template_id, owner_id),
                ).fetchone()
                if current is None:
                    return False, "封面模板不存在", None
                current_cover_path = str(
                    current["cover_image_path"] or ""
                ).strip()
                if clear_owned_cover_image:
                    old_cover_path_to_cleanup = current_cover_path
                else:
                    normalized["coverImagePath"] = (
                        self._normalize_owned_template_cover_path(
                            current_cover_path,
                            canonical_template_id,
                            owner_id,
                        )
                    )
                    normalized["sourceMode"] = (
                        "custom_image"
                        if normalized["coverImagePath"]
                        else "clean_first_frame"
                    )
                cursor = conn.execute(
                    """
                    UPDATE cover_templates
                    SET name = ?, description = ?, style_json = ?, layout_version = ?, text_layout_json = ?,
                        source_mode = ?, custom_cover_mode = ?,
                        cover_image_path = ?, preview_title_text = ?, preview_class_name = ?,
                        composition_template = ?, is_default = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        normalized["name"],
                        normalized["description"],
                        json.dumps(normalized["style"], ensure_ascii=False),
                        normalized["layoutVersion"],
                        json.dumps(normalized["textLayout"], ensure_ascii=False),
                        normalized["sourceMode"],
                        normalized["customCoverMode"],
                        normalized["coverImagePath"],
                        normalized["previewTitleText"],
                        normalized["previewClassName"],
                        normalized["compositionTemplate"],
                        1 if normalized["isDefault"] else 0,
                        now_str,
                        storage_template_id,
                        owner_id,
                    ),
                )
                if cursor.rowcount != 1:
                    return False, "封面模板不存在", None
                if normalized["isDefault"]:
                    conn.execute(
                        """
                        UPDATE cover_templates
                        SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END
                        WHERE user_id = ?
                        """,
                        (storage_template_id, owner_id),
                    )
        except Exception as exc:
            if "UNIQUE constraint failed: cover_templates.user_id, cover_templates.name" in str(exc):
                return False, "封面模板名称已存在", None
            raise

        if clear_owned_cover_image and old_cover_path_to_cleanup:
            self._cleanup_cover_file_after_commit(
                old_cover_path_to_cleanup,
                reason="clear cover template image",
            )
        saved = self.get_template(canonical_template_id, owner_id)
        return True, "封面模板更新成功", saved

    def delete_template(self, template_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        self.retry_pending_asset_cleanup()
        owner_id = str(user_id or "default_user")
        target = self.get_template(template_id, owner_id)
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not target:
            return False, "封面模板不存在"
        if target.get("isSystem"):
            raise PermissionError("系统封面模板不可删除")
        old_cover_path = ""
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                """
                SELECT cover_image_path, is_default
                FROM cover_templates
                WHERE id = ? AND user_id = ?
                """,
                (storage_template_id, owner_id),
            ).fetchone()
            if current is None:
                return False, "封面模板不存在"
            old_cover_path = str(current["cover_image_path"] or "").strip()
            cursor = conn.execute(
                "DELETE FROM cover_templates WHERE id = ? AND user_id = ?",
                (storage_template_id, owner_id),
            )
            if cursor.rowcount != 1:
                return False, "封面模板不存在"
            if bool(current["is_default"]):
                row = conn.execute(
                    """
                    SELECT id
                    FROM cover_templates
                    WHERE user_id = ?
                    ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC, id DESC
                    LIMIT 1
                    """,
                    (owner_id,),
                ).fetchone()
                if row:
                    conn.execute(
                        "UPDATE cover_templates SET is_default = 1 WHERE id = ? AND user_id = ?",
                        (str(row["id"]), owner_id),
                    )
        if old_cover_path:
            self._cleanup_cover_file_after_commit(
                old_cover_path,
                reason="delete cover template",
            )
        return True, "封面模板删除成功"

    def clear_all_templates(self, user_id: str = "default_user") -> Tuple[bool, str, int]:
        self.retry_pending_asset_cleanup()
        owner_id = str(user_id or "default_user")
        self._ensure_seed_templates(owner_id)
        old_cover_paths: List[str] = []
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT cover_image_path
                FROM cover_templates
                WHERE user_id = ? AND is_system = 0
                """,
                (owner_id,),
            ).fetchall()
            count = len(rows)
            old_cover_paths = [
                str(row["cover_image_path"] or "").strip()
                for row in rows
                if str(row["cover_image_path"] or "").strip()
            ]
            conn.execute(
                "DELETE FROM cover_templates WHERE user_id = ? AND is_system = 0",
                (owner_id,),
            )
            remaining_default = conn.execute(
                """
                SELECT 1 FROM cover_templates
                WHERE user_id = ? AND is_default = 1
                LIMIT 1
                """,
                (owner_id,),
            ).fetchone()
            if remaining_default is None:
                replacement = conn.execute(
                    """
                    SELECT id FROM cover_templates
                    WHERE user_id = ?
                    ORDER BY is_system DESC, datetime(updated_at) DESC, datetime(created_at) DESC, id DESC
                    LIMIT 1
                    """,
                    (owner_id,),
                ).fetchone()
                if replacement:
                    conn.execute(
                        "UPDATE cover_templates SET is_default = 1 WHERE id = ? AND user_id = ?",
                        (str(replacement["id"]), owner_id),
                    )
        for old_cover_path in set(old_cover_paths):
            self._cleanup_cover_file_after_commit(
                old_cover_path,
                reason="clear all cover templates",
            )
        return True, f"已清空 {count} 个封面模板", count

    def set_default(self, template_id: str, user_id: str = "default_user") -> Tuple[bool, str]:
        owner_id = str(user_id or "default_user")
        storage_template_id = self._find_existing_template_id(template_id, owner_id)
        if not storage_template_id:
            return False, "封面模板不存在"

        with get_connection() as conn:
            conn.execute(
                """
                UPDATE cover_templates
                SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END, updated_at = ?
                WHERE user_id = ?
                """,
                (storage_template_id, self._now(), owner_id),
            )
        return True, "默认封面模板已更新"

    def export_templates_package(self, user_id: str = "default_user") -> Path:
        owner_id = str(user_id or "default_user")
        templates = [
            template
            for template in self.list_templates(owner_id)
            if not template.get("isSystem")
        ]
        self.package_temp_dir.mkdir(parents=True, exist_ok=True)
        package_path = self.package_temp_dir / f"cover-templates-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.kbcovertpl"

        manifest_templates: List[Dict[str, Any]] = []
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for template in templates:
                export_item = json.loads(json.dumps(template, ensure_ascii=False))
                assets: Dict[str, str] = {}
                cover_image_path = str(template.get("coverImagePath") or "").strip()
                if cover_image_path:
                    try:
                        resolved = self._resolve_owned_template_cover_image_path(
                            str(template.get("id") or ""),
                            owner_id,
                            cover_image_path,
                        )
                    except FileNotFoundError:
                        resolved = None
                    if resolved and resolved.exists() and resolved.is_file():
                        safe_id = self._safe_path_segment(str(template.get("id") or "template"))
                        suffix = resolved.suffix.lower() or ".png"
                        arcname = f"assets/{safe_id}/cover{suffix}"
                        archive.write(resolved, arcname)
                        assets["coverImagePath"] = arcname
                export_item["assets"] = assets
                manifest_templates.append(export_item)

            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schema": "kb-ai-cover-template-pack",
                        "version": COVER_TEXT_LAYOUT_VERSION,
                        "exportedAt": self._now(),
                        "templates": manifest_templates,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        return package_path

    @staticmethod
    def _validate_package_archive_members(
        archive: zipfile.ZipFile,
    ) -> dict[str, zipfile.ZipInfo]:
        infos = archive.infolist()
        if len(infos) > _COVER_TEMPLATE_PACKAGE_MAX_MEMBERS:
            raise ValueError(
                "封面模板包文件数量过多"
            )

        members: dict[str, zipfile.ZipInfo] = {}
        total_uncompressed = 0
        for info in infos:
            normalized_name = str(info.filename or "").replace("\\", "/")
            path = PurePosixPath(normalized_name)
            if (
                not normalized_name
                or path.is_absolute()
                or ".." in path.parts
            ):
                raise ValueError("封面模板包包含不安全的文件路径")
            if normalized_name in members:
                raise ValueError("封面模板包包含重复文件")
            members[normalized_name] = info

            if info.flag_bits & 0x1:
                raise ValueError("封面模板包不能包含加密文件")
            if info.compress_type not in {
                zipfile.ZIP_STORED,
                zipfile.ZIP_DEFLATED,
            }:
                raise ValueError("封面模板包使用了不支持的压缩算法")
            if info.file_size < 0 or info.compress_size < 0:
                raise ValueError("封面模板包成员大小无效")
            if info.file_size > _COVER_TEMPLATE_PACKAGE_MAX_MEMBER_BYTES:
                raise ValueError("封面模板包单个文件过大")
            total_uncompressed += int(info.file_size)
            if total_uncompressed > _COVER_TEMPLATE_PACKAGE_MAX_TOTAL_BYTES:
                raise ValueError("封面模板包解压后总体积过大")
            if (
                info.file_size > 0
                and (
                    info.compress_size <= 0
                    or (
                        float(info.file_size) / float(info.compress_size)
                        > _COVER_TEMPLATE_PACKAGE_MAX_COMPRESSION_RATIO
                    )
                )
            ):
                raise ValueError("封面模板包压缩比异常")
        return members

    @staticmethod
    def _copy_archive_member_bounded(
        archive: zipfile.ZipFile,
        info: zipfile.ZipInfo,
        target_path: Path,
        *,
        max_bytes: int,
    ) -> int:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        try:
            with archive.open(info, "r") as source, target_path.open("wb") as target:
                while True:
                    chunk = source.read(
                        min(
                            _COVER_TEMPLATE_PACKAGE_STREAM_CHUNK_BYTES,
                            max_bytes - written + 1,
                        )
                    )
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError("封面模板包成员解压后过大")
                    target.write(chunk)
        except Exception:
            target_path.unlink(missing_ok=True)
            raise
        if written != int(info.file_size):
            target_path.unlink(missing_ok=True)
            raise ValueError("封面模板包成员大小与目录记录不一致")
        return written

    @classmethod
    def _read_archive_member_bounded(
        cls,
        archive: zipfile.ZipFile,
        info: zipfile.ZipInfo,
        *,
        max_bytes: int,
        temp_dir: Path,
    ) -> bytes:
        temp_path = temp_dir / f"member-{uuid.uuid4().hex}.tmp"
        cls._copy_archive_member_bounded(
            archive,
            info,
            temp_path,
            max_bytes=max_bytes,
        )
        try:
            return temp_path.read_bytes()
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _assert_imported_cover_image_safe(
        image_path: Path,
        *,
        user_id: str,
        template_id: str,
        display_name: str,
    ) -> None:
        from app.services.content_safety_service import (
            ContentSafetyViolation,
            get_content_safety_service,
        )

        try:
            get_content_safety_service().assert_image_allowed(
                image_path,
                user_id=user_id,
                source_type="cover_template_image_upload",
                source_id=template_id,
                display_name=display_name,
            )
        except ContentSafetyViolation as exc:
            raise ValueError(str(exc)) from exc

    @staticmethod
    def _import_batch_meta_key(batch_token: str) -> str:
        return f"{_COVER_TEMPLATE_IMPORT_META_PREFIX}{batch_token}"

    def _record_import_batch(
        self,
        *,
        batch_token: str,
        owner_id: str,
        paths: List[Path],
    ) -> str:
        marker_key = self._import_batch_meta_key(batch_token)
        marker_value = json.dumps(
            {
                "version": 1,
                "batchToken": batch_token,
                "ownerId": owner_id,
                "paths": [self._safe_relative_path(path) for path in paths],
                "leaseUntil": time.time() + _COVER_TEMPLATE_IMPORT_LEASE_SECONDS,
            },
            ensure_ascii=False,
        )
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (marker_key, marker_value, self._now()),
            )
        return marker_key

    @staticmethod
    def _forget_import_batch_marker(marker_key: str) -> None:
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM app_meta WHERE key = ?",
                (marker_key,),
            )

    def _resolve_import_batch_cleanup_path(
        self,
        *,
        owner_id: str,
        batch_token: str,
        raw_path: str,
    ) -> Path:
        candidate = Path(str(raw_path or "").strip())
        if not candidate.is_absolute():
            candidate = self.data_dir / str(raw_path).replace("\\", "/").lstrip("/")
        resolved = candidate.resolve()
        resolved.relative_to(self._user_asset_dir(owner_id))
        name = resolved.name
        target_prefix = f"cover-import-{batch_token}-"
        temporary_prefix = f".cover-import-{batch_token}-"
        if not (
            name.startswith(target_prefix)
            or (name.startswith(temporary_prefix) and name.endswith(".tmp"))
        ):
            raise ValueError("Invalid cover-template import cleanup path")
        return resolved

    def _cleanup_import_batch_assets(
        self,
        *,
        owner_id: str,
        batch_token: str,
        raw_paths: List[str | Path],
    ) -> bool:
        user_root = self._user_asset_dir(owner_id)
        cleanup_paths: List[Path] = []
        try:
            for raw_path in raw_paths:
                cleanup_paths.append(
                    self._resolve_import_batch_cleanup_path(
                        owner_id=owner_id,
                        batch_token=batch_token,
                        raw_path=str(raw_path),
                    )
                )
        except (OSError, ValueError):
            logger.exception(
                "Refusing invalid cover-template import cleanup batch %s",
                batch_token,
            )
            return False

        success = True
        for cleanup_path in cleanup_paths:
            try:
                if (
                    cleanup_path.exists()
                    and self._cover_image_path_is_referenced(cleanup_path)
                ):
                    continue
                cleanup_path.unlink(missing_ok=True)
            except Exception:
                success = False
                logger.exception(
                    "Failed to verify or clean cover-template import asset %s",
                    cleanup_path,
                )
        for parent in {
            cleanup_path.parent
            for cleanup_path in cleanup_paths
        }:
            current = parent
            while current != user_root:
                try:
                    current.rmdir()
                except (FileNotFoundError, OSError):
                    break
                current = current.parent
        return success

    def recover_abandoned_import_batches(self, *, force: bool = False) -> int:
        """Remove exact orphan files recorded by expired import journals."""

        try:
            with get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT key, value
                    FROM app_meta
                    WHERE key LIKE ?
                    ORDER BY updated_at ASC
                    """,
                    (f"{_COVER_TEMPLATE_IMPORT_META_PREFIX}%",),
                ).fetchall()
        except Exception:
            logger.exception("Failed to load cover-template import journals")
            return 0

        recovered = 0
        now_timestamp = time.time()
        for row in rows:
            marker_key = str(row["key"] or "")
            try:
                payload = json.loads(str(row["value"] or "{}"))
                batch_token = str(payload["batchToken"])
                owner_id = self._resolve_user_id(payload["ownerId"])
                raw_paths = payload.get("paths")
                lease_until = float(payload.get("leaseUntil") or 0)
                if not isinstance(raw_paths, list):
                    raise ValueError("Import journal paths are invalid")
                if marker_key != self._import_batch_meta_key(batch_token):
                    raise ValueError("Import journal token does not match its key")
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                logger.exception(
                    "Dropping invalid cover-template import journal %s",
                    marker_key,
                )
                self._forget_import_batch_marker(marker_key)
                continue
            if not force and lease_until > now_timestamp:
                continue
            if not self._cleanup_import_batch_assets(
                owner_id=owner_id,
                batch_token=batch_token,
                raw_paths=raw_paths,
            ):
                continue
            self._forget_import_batch_marker(marker_key)
            recovered += 1
        return recovered

    @staticmethod
    def _select_template_row(
        conn: Any,
        *,
        storage_template_id: str,
        owner_id: str,
    ) -> Any:
        return conn.execute(
            """
            SELECT id, name, description, style_json, layout_version, text_layout_json,
                   source_mode, custom_cover_mode, cover_image_path,
                   preview_title_text, preview_class_name, composition_template,
                   is_default, is_system, updated_at
            FROM cover_templates
            WHERE id = ? AND user_id = ?
            """,
            (storage_template_id, owner_id),
        ).fetchone()

    def _commit_import_batch(
        self,
        *,
        owner_id: str,
        marker_key: str,
        prepared: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        imported_templates: List[Dict[str, Any]] = []
        storage_ids: List[str] = []
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            marker = conn.execute(
                "SELECT 1 FROM app_meta WHERE key = ?",
                (marker_key,),
            ).fetchone()
            if not marker:
                raise RuntimeError(
                    "Cover-template import journal disappeared before commit"
                )
            self._assert_custom_capacity(
                conn,
                owner_id,
                additional=len(prepared),
            )
            for item in prepared:
                normalized = item["template"]
                storage_id = self._storage_template_id(
                    owner_id,
                    normalized["id"],
                )
                self._insert_template_record(
                    conn,
                    normalized,
                    owner_id,
                    storage_template_id=storage_id,
                    now_str=normalized["updatedAt"] or self._now(),
                )
                storage_ids.append(storage_id)

            for storage_id in storage_ids:
                row = self._select_template_row(
                    conn,
                    storage_template_id=storage_id,
                    owner_id=owner_id,
                )
                if row is None:
                    raise RuntimeError(
                        "Cover-template import row disappeared before commit"
                    )
                imported_templates.append(
                    self._row_to_template(row, owner_id)
                )
            cursor = conn.execute(
                "DELETE FROM app_meta WHERE key = ?",
                (marker_key,),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "Cover-template import journal could not be committed"
                )
        return imported_templates

    def _load_committed_import_templates(
        self,
        *,
        owner_id: str,
        marker_key: str,
        expected_records: List[Tuple[str, str]],
    ) -> List[Dict[str, Any]] | None:
        """Return the committed batch, or None when the transaction rolled back."""

        with get_connection() as conn:
            if conn.execute(
                "SELECT 1 FROM app_meta WHERE key = ?",
                (marker_key,),
            ).fetchone():
                return None
            templates: List[Dict[str, Any]] = []
            for storage_id, expected_path in expected_records:
                row = self._select_template_row(
                    conn,
                    storage_template_id=storage_id,
                    owner_id=owner_id,
                )
                if row is None:
                    return None
                if (
                    str(row["cover_image_path"] or "").replace("\\", "/")
                    != str(expected_path or "").replace("\\", "/")
                ):
                    return None
                templates.append(self._row_to_template(row, owner_id))
        return templates

    def import_templates_package(self, package_path: Path, user_id: str = "default_user") -> Tuple[bool, str, Dict[str, Any]]:
        owner_id = self._resolve_user_id(user_id)
        source_path = Path(package_path)
        if not source_path.exists():
            return False, "封面模板包不存在", {"imported": 0, "templates": []}
        if source_path.stat().st_size > _COVER_TEMPLATE_PACKAGE_MAX_ARCHIVE_BYTES:
            return False, "封面模板包文件过大", {"imported": 0, "templates": []}
        self.retry_pending_asset_cleanup()
        self.recover_abandoned_import_batches()
        self.package_temp_dir.mkdir(parents=True, exist_ok=True)
        batch_token = uuid.uuid4().hex[:16]
        stage_root = (
            self.package_temp_dir
            / f"cover-template-import-stage-{batch_token}"
        )
        stage_root.mkdir(parents=True, exist_ok=False)
        marker_key = ""
        batch_cleanup_paths: List[Path] = []
        expected_import_records: List[Tuple[str, str]] = []
        commit_attempted = False
        committed = False
        try:
            archive_context = zipfile.ZipFile(source_path, "r")
        except zipfile.BadZipFile:
            shutil.rmtree(stage_root, ignore_errors=True)
            return False, "封面模板包格式不正确", {"imported": 0, "templates": []}
        except Exception:
            shutil.rmtree(stage_root, ignore_errors=True)
            raise

        try:
            with archive_context as archive:
                members = self._validate_package_archive_members(archive)
                manifest_info = members.get("manifest.json")
                if manifest_info is None or manifest_info.is_dir():
                    raise ValueError("封面模板包缺少 manifest.json")
                manifest_bytes = self._read_archive_member_bounded(
                    archive,
                    manifest_info,
                    max_bytes=_COVER_TEMPLATE_PACKAGE_MAX_MANIFEST_BYTES,
                    temp_dir=stage_root,
                )
                try:
                    manifest = json.loads(manifest_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(
                        "封面模板包 manifest.json 格式不正确"
                    ) from exc
                if not isinstance(manifest, dict):
                    raise ValueError("封面模板包 manifest.json 格式不正确")
                if manifest.get("schema") != "kb-ai-cover-template-pack":
                    raise ValueError("封面模板包类型不正确")
                raw_package_version = manifest.get("version", 1)
                if (
                    isinstance(raw_package_version, bool)
                    or not isinstance(raw_package_version, int)
                ):
                    raise ValueError("Cover template package version is invalid")
                if raw_package_version not in {1, COVER_TEXT_LAYOUT_VERSION}:
                    raise ValueError(
                        "Unsupported cover template package version: "
                        f"{raw_package_version}"
                    )

                templates = manifest.get("templates")
                if not isinstance(templates, list):
                    raise ValueError("封面模板包里没有可导入的模板")
                if len(templates) > _COVER_TEMPLATE_PACKAGE_MAX_TEMPLATES:
                    raise ValueError("封面模板包包含的模板数量过多")

                valid_template_count = sum(
                    1 for item in templates if isinstance(item, dict)
                )
                self.assert_can_create_custom_templates(
                    owner_id,
                    valid_template_count,
                )

                existing_templates = self.list_templates(owner_id)
                reserved_ids = {
                    str(item.get("id") or "") for item in existing_templates
                }
                reserved_names = {
                    str(item.get("name") or "") for item in existing_templates
                }
                prepared: List[Dict[str, Any]] = []
                extracted_total = len(manifest_bytes)

                for raw_template in templates:
                    if not isinstance(raw_template, dict):
                        continue
                    template = json.loads(
                        json.dumps(raw_template, ensure_ascii=False)
                    )
                    source_id = (
                        str(template.get("id") or "").strip()
                        or f"cover-template-{uuid.uuid4().hex[:8]}"
                    )
                    if len(source_id) > MAX_COVER_TEMPLATE_ID_LENGTH:
                        raise ValueError(
                            f"template.id cannot exceed "
                            f"{MAX_COVER_TEMPLATE_ID_LENGTH} characters"
                        )
                    base_id = self._safe_template_id(source_id)
                    unique_id = base_id
                    while unique_id in reserved_ids:
                        unique_id = f"{base_id}-{uuid.uuid4().hex[:6]}"
                    reserved_ids.add(unique_id)
                    template["id"] = unique_id

                    base_name = (
                        str(template.get("name") or "").strip()
                        or "导入封面模板"
                    )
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
                    staged_image: Path | None = None
                    staged_filename = ""
                    if isinstance(assets, dict):
                        arcname = str(
                            assets.get("coverImagePath") or ""
                        ).replace("\\", "/")
                        if arcname:
                            arc_path = PurePosixPath(arcname)
                            if (
                                not arcname.startswith("assets/")
                                or arc_path.is_absolute()
                                or ".." in arc_path.parts
                            ):
                                raise ValueError(
                                    "封面模板包包含不安全的图片路径"
                                )
                            info = members.get(arcname)
                            if info is None or info.is_dir():
                                raise ValueError("封面模板包缺少引用的封面图片")
                            suffix = Path(arcname).suffix.lower()
                            if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
                                raise ValueError("封面模板包图片格式不受支持")
                            if info.file_size > _COVER_TEMPLATE_PACKAGE_MAX_IMAGE_BYTES:
                                raise ValueError("封面模板包中的封面图片过大")
                            staged_image = (
                                stage_root
                                / self._template_asset_key(unique_id)
                                / f"cover{suffix}"
                            )
                            extracted_total += self._copy_archive_member_bounded(
                                archive,
                                info,
                                staged_image,
                                max_bytes=_COVER_TEMPLATE_PACKAGE_MAX_IMAGE_BYTES,
                            )
                            if (
                                extracted_total
                                > _COVER_TEMPLATE_PACKAGE_MAX_TOTAL_BYTES
                            ):
                                raise ValueError(
                                    "封面模板包解压后总体积过大"
                                )
                            self._assert_imported_cover_image_safe(
                                staged_image,
                                user_id=owner_id,
                                template_id=unique_id,
                                display_name=Path(arcname).name,
                            )
                            staged_filename = Path(arcname).name

                    template["coverImagePath"] = ""
                    template["sourceMode"] = (
                        "custom_image" if staged_image else "clean_first_frame"
                    )
                    if not staged_image:
                        template["customCoverMode"] = "overlay_text"
                    normalized = self._normalize_template_payload(template)
                    if isinstance(normalized, str):
                        raise ValueError(normalized)
                    prepared.append(
                        {
                            "template": normalized,
                            "image": staged_image,
                            "filename": staged_filename,
                        }
                    )

                publish_plan: List[Dict[str, Path]] = []
                for index, item in enumerate(prepared):
                    staged_image = item["image"]
                    if not isinstance(staged_image, Path):
                        continue
                    suffix = staged_image.suffix.lower()
                    target_path = (
                        self._template_asset_dir(
                            owner_id,
                            item["template"]["id"],
                        )
                        / f"cover-import-{batch_token}-{index}{suffix}"
                    )
                    temporary_path = target_path.with_name(
                        f".{target_path.name}.tmp"
                    )
                    item["template"]["coverImagePath"] = self._safe_relative_path(
                        target_path
                    )
                    item["template"]["sourceMode"] = "custom_image"
                    publish_plan.append(
                        {
                            "source": staged_image,
                            "target": target_path,
                            "temporary": temporary_path,
                        }
                    )
                    batch_cleanup_paths.extend([target_path, temporary_path])

                marker_key = self._record_import_batch(
                    batch_token=batch_token,
                    owner_id=owner_id,
                    paths=batch_cleanup_paths,
                )
                for publish_item in publish_plan:
                    self._copy_file_atomically(
                        publish_item["source"],
                        publish_item["target"],
                        temporary_path=publish_item["temporary"],
                    )

                expected_import_records = [
                    (
                        self._storage_template_id(
                            owner_id,
                            item["template"]["id"],
                        ),
                        str(
                            item["template"].get("coverImagePath") or ""
                        ).replace("\\", "/"),
                    )
                    for item in prepared
                ]
                commit_attempted = True
                imported_templates = self._commit_import_batch(
                    owner_id=owner_id,
                    marker_key=marker_key,
                    prepared=prepared,
                )
                committed = True

            return True, f"已导入 {len(imported_templates)} 个封面模板", {
                "imported": len(imported_templates),
                "templates": imported_templates,
            }
        except (ValueError, zipfile.BadZipFile) as exc:
            if marker_key and not committed and commit_attempted:
                try:
                    recovered = self._load_committed_import_templates(
                        owner_id=owner_id,
                        marker_key=marker_key,
                        expected_records=expected_import_records,
                    )
                except Exception:
                    logger.exception(
                        "Could not verify cover-template import outcome; "
                        "preserving batch %s",
                        batch_token,
                    )
                    raise
                if recovered is not None:
                    committed = True
                    return True, f"已导入 {len(recovered)} 个封面模板", {
                        "imported": len(recovered),
                        "templates": recovered,
                    }
            if marker_key and not committed:
                if self._cleanup_import_batch_assets(
                    owner_id=owner_id,
                    batch_token=batch_token,
                    raw_paths=batch_cleanup_paths,
                ):
                    self._forget_import_batch_marker(marker_key)
            return False, str(exc), {"imported": 0, "templates": []}
        except Exception:
            if marker_key and not committed and commit_attempted:
                try:
                    recovered = self._load_committed_import_templates(
                        owner_id=owner_id,
                        marker_key=marker_key,
                        expected_records=expected_import_records,
                    )
                except Exception:
                    logger.exception(
                        "Could not verify cover-template import outcome; "
                        "preserving batch %s",
                        batch_token,
                    )
                    raise
                if recovered is not None:
                    committed = True
                    return True, f"已导入 {len(recovered)} 个封面模板", {
                        "imported": len(recovered),
                        "templates": recovered,
                    }
            if marker_key and not committed:
                if self._cleanup_import_batch_assets(
                    owner_id=owner_id,
                    batch_token=batch_token,
                    raw_paths=batch_cleanup_paths,
                ):
                    self._forget_import_batch_marker(marker_key)
            raise
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)

    def _ensure_seed_templates(self, user_id: str) -> None:
        meta_key = f"cover_templates_seeded:{user_id}"
        system_flag_meta_key = f"cover_templates_system_flags:{user_id}"
        with get_connection() as conn:
            meta_row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (meta_key,)).fetchone()
            meta_value = str(meta_row["value"] or "") if meta_row else ""
            # Historical "cleared" means the user explicitly removed the old
            # per-user seed copies. They may since have reused a fixed seed ID
            # for a genuine custom template, so neither ID-based backfill nor
            # seed upsert is safe for this owner.
            if meta_value == "cleared":
                return

            now_str = self._now()
            self._migrate_legacy_seed_labels(conn, user_id, now_str)
            system_flag_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (system_flag_meta_key,),
            ).fetchone()
            if not system_flag_row or str(system_flag_row["value"] or "") != "v1":
                # Existing installations seeded these rows before is_system
                # existed. Backfill each user once; future client-created rows
                # are always written with is_system = 0 by the insert helpers.
                for template in DEFAULT_COVER_TEMPLATES:
                    conn.execute(
                        """
                        UPDATE cover_templates
                        SET is_system = 1
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            self._storage_template_id(user_id, template["id"]),
                            user_id,
                        ),
                    )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO app_meta (key, value, updated_at)
                    VALUES (?, 'v1', ?)
                    """,
                    (system_flag_meta_key, now_str),
                )
            if meta_value == SEED_VERSION:
                return

            existing_default = conn.execute(
                "SELECT id FROM cover_templates WHERE user_id = ? AND is_default = 1 LIMIT 1",
                (user_id,),
            ).fetchone()
            should_seed_default = existing_default is None
            seed_default_storage_id = ""
            for template in DEFAULT_COVER_TEMPLATES:
                storage_template_id = self._storage_template_id(user_id, template["id"])
                normalized_style = self._normalize_style(template.get("style"))
                is_default = bool(template.get("is_default")) and should_seed_default
                if is_default:
                    seed_default_storage_id = storage_template_id
                    should_seed_default = False
                conn.execute(
                    """
                    INSERT INTO cover_templates (
                        id, user_id, name, description, style_json, source_mode, custom_cover_mode,
                        cover_image_path, preview_title_text, preview_class_name, composition_template,
                        is_default, is_system, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        description = excluded.description,
                        style_json = excluded.style_json,
                        source_mode = excluded.source_mode,
                        custom_cover_mode = excluded.custom_cover_mode,
                        preview_title_text = excluded.preview_title_text,
                        preview_class_name = excluded.preview_class_name,
                        composition_template = excluded.composition_template,
                        is_system = 1,
                        updated_at = excluded.updated_at
                    """,
                    (
                        storage_template_id,
                        user_id,
                        str(template.get("name") or ""),
                        str(template.get("description") or ""),
                        json.dumps(normalized_style, ensure_ascii=False),
                        "clean_first_frame",
                        "overlay_text",
                        "",
                        str(template.get("preview_title_text") or ""),
                        str(template.get("preview_class_name") or ""),
                        self._normalize_composition_template(template.get("composition_template")),
                        1 if is_default else 0,
                        now_str,
                        now_str,
                    ),
                )
            if seed_default_storage_id:
                conn.execute(
                    """
                    UPDATE cover_templates
                    SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END
                    WHERE user_id = ?
                    """,
                    (seed_default_storage_id, user_id),
                )
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)",
                (meta_key, SEED_VERSION, now_str),
            )

    @classmethod
    def _migrate_legacy_seed_labels(cls, conn: Any, user_id: str, now_str: str) -> None:
        """Rename only untouched built-in labels; preserve all user customizations."""

        for template_id, old_name, new_name, old_description, new_description in LEGACY_SEED_TEMPLATE_LABELS:
            conn.execute(
                """
                UPDATE cover_templates
                SET name = CASE WHEN name = ? THEN ? ELSE name END,
                    description = CASE WHEN description = ? THEN ? ELSE description END,
                    updated_at = CASE WHEN name = ? OR description = ? THEN ? ELSE updated_at END
                WHERE id = ? AND user_id = ?
                """,
                (
                    old_name,
                    new_name,
                    old_description,
                    new_description,
                    old_name,
                    old_description,
                    now_str,
                    cls._storage_template_id(user_id, template_id),
                    user_id,
                ),
            )

    @staticmethod
    def _normalize_template_payload(template: Dict[str, Any]) -> Dict[str, Any] | str:
        template_id = str(template.get("id", "")).strip()
        if not template_id:
            return "template.id cannot be empty"
        if len(template_id) > MAX_COVER_TEMPLATE_ID_LENGTH:
            return (
                f"template.id cannot exceed "
                f"{MAX_COVER_TEMPLATE_ID_LENGTH} characters"
            )

        name = str(template.get("name", "")).strip()
        if not name:
            return "template.name cannot be empty"

        style = template.get("style")
        if not isinstance(style, dict):
            return "template.style must be an object"

        raw_text_layout = template.get("textLayout")
        if raw_text_layout is None:
            raw_text_layout = template.get("text_layout")
        preview_title_text = str(
            template.get(
                "previewTitleText",
                template.get("preview_title_text", template.get("title_text", "")),
            )
            or ""
        ).strip()
        if len(preview_title_text) > MAX_COVER_TEXT_LAYER_LENGTH:
            return f"previewTitleText cannot exceed {MAX_COVER_TEXT_LAYER_LENGTH} characters"
        try:
            text_layout = resolve_cover_text_layout(
                raw_text_layout,
                style,
                preview_title_text,
                style_normalizer=normalize_cover_style,
            )
            legacy_style = derive_legacy_cover_style(
                text_layout,
                style_normalizer=normalize_cover_style,
            )
        except CoverTextLayoutValidationError as exc:
            return str(exc)

        return {
            "id": CoverTemplateService._safe_template_id(template_id),
            "name": name,
            "description": str(template.get("description", "") or "").strip(),
            "style": legacy_style,
            "layoutVersion": COVER_TEXT_LAYOUT_VERSION,
            "textLayout": text_layout,
            "sourceMode": CoverTemplateService._normalize_source_mode(template.get("sourceMode")),
            "customCoverMode": CoverTemplateService._normalize_custom_cover_mode(template.get("customCoverMode")),
            "coverImagePath": str(template.get("coverImagePath", "") or "").strip(),
            "previewTitleText": preview_title_text,
            "previewClassName": str(template.get("previewClassName", "") or "").strip()
            or "from-zinc-950 via-zinc-900 to-neutral-800",
            "compositionTemplate": CoverTemplateService._normalize_composition_template(template.get("compositionTemplate")),
            "isDefault": bool(template.get("isDefault", False)),
            "updatedAt": str(template.get("updatedAt", "") or "").strip(),
        }

    @staticmethod
    def _normalize_style(style: Any) -> Dict[str, Any]:
        return normalize_cover_style(style)

    @staticmethod
    def _normalize_composition_template(value: Any) -> str:
        normalized = str(value or DEFAULT_COMPOSITION_TEMPLATE).strip() or DEFAULT_COMPOSITION_TEMPLATE
        return normalized if normalized in VALID_COMPOSITION_TEMPLATES else DEFAULT_COMPOSITION_TEMPLATE

    @staticmethod
    def _row_to_template(row: Any, user_id: str = "default_user") -> Dict[str, Any]:
        try:
            style = json.loads(str(row["style_json"] or "{}"))
        except json.JSONDecodeError:
            style = {}
        row_keys = set(row.keys())
        preview_title_text = str(
            (row["preview_title_text"] if "preview_title_text" in row_keys else "") or ""
        )[:MAX_COVER_TEXT_LAYER_LENGTH]
        stored_layout: Any = None
        if int((row["layout_version"] if "layout_version" in row_keys else 1) or 1) == COVER_TEXT_LAYOUT_VERSION:
            raw_layout_json = str(
                (row["text_layout_json"] if "text_layout_json" in row_keys else "") or ""
            ).strip()
            if raw_layout_json:
                try:
                    stored_layout = json.loads(raw_layout_json)
                except json.JSONDecodeError:
                    stored_layout = None
        try:
            text_layout = resolve_cover_text_layout(
                stored_layout,
                style,
                preview_title_text,
                style_normalizer=normalize_cover_style,
            )
        except CoverTextLayoutValidationError:
            # Keep a corrupt legacy row readable without mutating it during list/get.
            text_layout = resolve_cover_text_layout(
                None,
                style,
                preview_title_text,
                style_normalizer=normalize_cover_style,
            )
        legacy_style = derive_legacy_cover_style(
            text_layout,
            style_normalizer=normalize_cover_style,
        )
        return {
            "id": CoverTemplateService._display_template_id(user_id, str(row["id"])),
            "name": str(row["name"]),
            "description": str(row["description"] or ""),
            "style": legacy_style,
            "layoutVersion": COVER_TEXT_LAYOUT_VERSION,
            "textLayout": text_layout,
            "sourceMode": CoverTemplateService._normalize_source_mode(row["source_mode"] if "source_mode" in row_keys else ""),
            "customCoverMode": CoverTemplateService._normalize_custom_cover_mode(row["custom_cover_mode"] if "custom_cover_mode" in row_keys else ""),
            "coverImagePath": str((row["cover_image_path"] if "cover_image_path" in row_keys else "") or ""),
            "previewTitleText": preview_title_text,
            "previewClassName": str(row["preview_class_name"] or ""),
            "compositionTemplate": CoverTemplateService._normalize_composition_template(
                row["composition_template"] if "composition_template" in row_keys else ""
            ),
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
                FROM cover_templates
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
            table_name="cover_templates",
            user_id=owner_id,
            resource="cover_template",
            label="封面模板",
            additional=additional,
        )

    def create_template_from_workflow(
        self,
        *,
        template_id: str,
        name: str,
        description: str,
        style: Dict[str, Any],
        source_mode: str,
        custom_cover_path: str | None,
        custom_cover_mode: str,
        fallback_cover_path: str,
        preview_class_name: str,
        is_default: bool,
        composition_template: str = DEFAULT_COMPOSITION_TEMPLATE,
        preview_title_text: str = "",
        text_layout: Dict[str, Any] | None = None,
        layout_version: int = 1,
        user_id: str = "default_user",
    ) -> Tuple[bool, str, Dict[str, Any] | None]:
        owner_id = self._resolve_user_id(user_id)
        template_payload = {
            "id": template_id,
            "name": name,
            "description": description,
            "style": style,
            "layoutVersion": layout_version,
            "textLayout": text_layout,
            "sourceMode": self._normalize_source_mode(source_mode),
            "customCoverMode": self._normalize_custom_cover_mode(
                custom_cover_mode if custom_cover_path else "overlay_text"
            ),
            "coverImagePath": "",
            "previewTitleText": preview_title_text,
            "previewClassName": preview_class_name,
            "compositionTemplate": composition_template,
            "isDefault": is_default,
        }
        normalized = self._normalize_template_payload(template_payload)
        if isinstance(normalized, str):
            return False, normalized, None

        # Avoid copying a potentially large image when the user's custom
        # template library is already full. create_template performs the
        # authoritative transaction-level check again before insertion.
        self.assert_can_create_custom_templates(owner_id)

        # Validate the complete record and reject duplicate IDs before copying
        # into its owned directory. Otherwise a failed create could overwrite
        # the image of an existing template with the same ID.
        self._ensure_seed_templates(owner_id)
        if self._find_existing_template_id(normalized["id"], owner_id):
            return False, "封面模板 ID 已存在", None

        copied_path = ""
        if custom_cover_path:
            source_path = self._resolve_user_workflow_source_image(
                custom_cover_path,
                owner_id,
            )
            copied_path = self._copy_template_cover_image(
                normalized["id"],
                owner_id,
                source_path,
            )
        try:
            success, message, saved = self.create_template(
                normalized,
                owner_id,
                server_cover_image_path=copied_path or None,
            )
        except Exception:
            if copied_path:
                try:
                    committed = self.get_template(normalized["id"], owner_id)
                except Exception:
                    committed = None
                if (
                    committed is not None
                    and str(committed.get("coverImagePath") or "").replace("\\", "/")
                    == str(copied_path).replace("\\", "/")
                ):
                    return True, "封面模板创建成功", committed
                self._cleanup_cover_file_after_commit(
                    copied_path,
                    reason="failed workflow cover-template create",
                )
            raise
        if not success and copied_path:
            self._cleanup_cover_file_after_commit(
                copied_path,
                reason="rejected workflow cover-template create",
            )
        return success, message, saved

    def save_uploaded_cover_image(
        self,
        *,
        template_id: str,
        user_id: str,
        filename: str,
        content: bytes,
    ) -> str:
        owner_id = self._resolve_user_id(user_id)
        existing = self.get_template(template_id, owner_id)
        if not existing:
            raise FileNotFoundError("Cover template not found")
        if existing.get("isSystem"):
            raise PermissionError("系统封面模板为只读模板，不可替换图片")
        canonical_template_id = str(existing.get("id") or "").strip()
        storage_template_id = self._find_existing_template_id(
            canonical_template_id,
            owner_id,
        )
        if not canonical_template_id or not storage_template_id:
            raise FileNotFoundError("Cover template not found")
        if not content:
            raise ValueError("Uploaded cover image is empty")
        safe_id = self._safe_template_id(canonical_template_id)
        suffix = Path(filename or "").suffix.lower() or ".png"
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError("Unsupported cover image format")
        target_dir = self._template_asset_dir(owner_id, safe_id)
        # A newly uploaded image reclaims this canonical directory. An old
        # post-commit cleanup marker must not remove the replacement later.
        self._forget_pending_asset_cleanup(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        upload_token = uuid.uuid4().hex[:16]
        temporary_path = target_dir / f".cover-upload-{upload_token}.tmp"
        target_path = target_dir / f"cover-upload-{upload_token}{suffix}"
        try:
            with temporary_path.open("wb") as target:
                target.write(content)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary_path, target_path)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            target_path.unlink(missing_ok=True)
            raise
        relative_path = self._normalize_owned_template_cover_path(
            target_path,
            safe_id,
            owner_id,
        )
        if not relative_path:
            target_path.unlink(missing_ok=True)
            raise ValueError("Uploaded cover image path is outside its owned directory")
        try:
            previous_path = self._switch_uploaded_cover_image_record(
                storage_template_id=storage_template_id,
                owner_id=owner_id,
                relative_path=relative_path,
            )
        except Exception as switch_exc:
            try:
                committed = self._template_cover_path_matches(
                    storage_template_id=storage_template_id,
                    owner_id=owner_id,
                    expected_path=relative_path,
                )
            except Exception:
                # Commit may already have succeeded. If the authoritative
                # follow-up read is unavailable, preserve the durable UUID
                # file and surface the original error.
                logger.exception(
                    "Could not verify failed cover-image DB switch; "
                    "preserving %s",
                    target_path,
                )
                raise switch_exc
            if committed:
                return relative_path
            temporary_path.unlink(missing_ok=True)
            target_path.unlink(missing_ok=True)
            raise
        self._cleanup_replaced_cover_file(
            previous_path,
            replacement_path=target_path,
            owner_id=owner_id,
            template_id=safe_id,
        )
        return relative_path

    def _switch_uploaded_cover_image_record(
        self,
        *,
        storage_template_id: str,
        owner_id: str,
        relative_path: str,
    ) -> str:
        """Atomically point the template row at an already durable new file."""

        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT cover_image_path
                FROM cover_templates
                WHERE id = ? AND user_id = ?
                """,
                (storage_template_id, owner_id),
            ).fetchone()
            if not row:
                raise FileNotFoundError("Cover template not found")
            previous_path = str(row["cover_image_path"] or "").strip()
            cursor = conn.execute(
                """
                UPDATE cover_templates
                SET source_mode = 'custom_image', cover_image_path = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    relative_path,
                    self._now(),
                    storage_template_id,
                    owner_id,
                ),
            )
            if cursor.rowcount != 1:
                raise FileNotFoundError("Cover template not found")
        return previous_path

    def _template_cover_path_matches(
        self,
        *,
        storage_template_id: str,
        owner_id: str,
        expected_path: str,
    ) -> bool:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT cover_image_path
                FROM cover_templates
                WHERE id = ? AND user_id = ?
                """,
                (storage_template_id, owner_id),
            ).fetchone()
        return bool(
            row
            and str(row["cover_image_path"] or "").replace("\\", "/")
            == str(expected_path or "").replace("\\", "/")
        )

    def _cover_image_path_is_referenced(self, path: Path) -> bool:
        target = path.resolve()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT cover_image_path
                FROM cover_templates
                WHERE cover_image_path <> ''
                """
            ).fetchall()
        for row in rows:
            try:
                if self._resolve_existing_image_path(
                    str(row["cover_image_path"] or "")
                ) == target:
                    return True
            except FileNotFoundError:
                continue
        return False

    def _cleanup_replaced_cover_file(
        self,
        raw_previous_path: str | Path | None,
        *,
        replacement_path: Path,
        owner_id: str,
        template_id: str,
    ) -> None:
        if not str(raw_previous_path or "").strip():
            return
        try:
            previous_path = self._resolve_existing_image_path(raw_previous_path)
        except FileNotFoundError:
            return
        if previous_path == replacement_path.resolve():
            return

        allowed = False
        try:
            previous_path.relative_to(
                self._template_asset_dir(owner_id, template_id)
            )
            allowed = True
        except ValueError:
            legacy_root = self._legacy_user_asset_dir(owner_id)
            if legacy_root is not None and not self._legacy_user_key_has_collision(
                owner_id
            ):
                try:
                    previous_path.relative_to(legacy_root)
                    allowed = True
                except ValueError:
                    pass
        if not allowed:
            logger.warning(
                "Refusing to clean replacement cover file outside owned roots: %s",
                previous_path,
            )
            return
        self._cleanup_cover_file_after_commit(
            previous_path,
            reason="replace cover template image",
        )

    def _cleanup_cover_file_after_commit(
        self,
        raw_path: str | Path | None,
        *,
        reason: str,
    ) -> bool:
        """Best-effort exact-file cleanup after the owning DB change commits."""

        if not str(raw_path or "").strip():
            return True
        try:
            path = self._resolve_existing_image_path(raw_path)
        except FileNotFoundError:
            return True
        try:
            path.relative_to(self.asset_root.resolve())
        except ValueError:
            logger.error(
                "Refusing external cover-template file cleanup (%s): %s",
                reason,
                path,
            )
            return False
        try:
            if self._cover_image_path_is_referenced(path):
                self._forget_pending_asset_cleanup(path)
                return False
            if self._cleanup_path_has_new_owner(path):
                self._forget_pending_asset_cleanup(path)
                return False
            self._unlink_cover_asset_file(path)
            self._rmdir_empty_asset_parents(path.parent)
        except Exception:
            self._record_pending_asset_cleanup(path)
            logger.exception(
                "Cover-template file cleanup deferred (%s): %s",
                reason,
                path,
            )
            return False
        self._forget_pending_asset_cleanup(path)
        return True

    @staticmethod
    def _unlink_cover_asset_file(path: Path) -> None:
        path.unlink(missing_ok=True)

    def _rmdir_empty_asset_parents(self, directory: Path) -> None:
        asset_root = self.asset_root.resolve()
        current = directory.resolve()
        try:
            current.relative_to(asset_root)
        except ValueError:
            return
        while current != asset_root:
            try:
                current.rmdir()
            except (FileNotFoundError, OSError):
                break
            current = current.parent

    def resolve_template_cover_image_path(self, template_id: str, user_id: str = "default_user") -> Path:
        template = self.get_template(template_id, user_id)
        if not template:
            # A leftover directory is not an authorization record.
            raise FileNotFoundError("Cover template not found")
        canonical_template_id = str(template.get("id") or "").strip()
        if not canonical_template_id:
            raise FileNotFoundError("Cover template not found")

        cover_image_path = str(template.get("coverImagePath") or "").strip()
        if cover_image_path:
            return self._resolve_owned_template_cover_image_path(
                canonical_template_id,
                user_id,
                cover_image_path,
            )

        if str(template.get("sourceMode") or "").strip() == "custom_image":
            uploaded_path = self._find_uploaded_cover_image(
                canonical_template_id,
                user_id,
            )
            if uploaded_path:
                return uploaded_path
        raise FileNotFoundError("Cover template image not found")

    def _find_uploaded_cover_image(self, template_id: str, user_id: str = "default_user") -> Path | None:
        target_dir = self._template_asset_dir(user_id, template_id)
        if not target_dir.is_dir():
            return None
        for suffix in (".png", ".jpg", ".jpeg", ".webp"):
            candidate = target_dir / f"cover{suffix}"
            if candidate.is_file():
                return candidate.resolve()
        versioned_candidates = sorted(
            (
                candidate
                for candidate in target_dir.glob("cover-*")
                if candidate.is_file()
                and candidate.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            ),
            key=lambda candidate: candidate.stat().st_mtime_ns,
            reverse=True,
        )
        if versioned_candidates:
            return versioned_candidates[0].resolve()
        return None

    def _copy_template_cover_image(self, template_id: str, user_id: str, source_path: Path) -> str:
        safe_id = self._safe_template_id(template_id)
        suffix = source_path.suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            suffix = ".jpg"
        target_dir = self._template_asset_dir(user_id, safe_id)
        target_path = (
            target_dir
            / f"cover-workflow-{uuid.uuid4().hex[:16]}{suffix}"
        )
        self._copy_file_atomically(source_path, target_path)
        return self._normalize_owned_template_cover_path(
            target_path,
            safe_id,
            user_id,
        )

    @classmethod
    def _user_asset_key(cls, user_id: str | None) -> str:
        owner_id = cls._resolve_user_id(user_id)
        prefix = cls._safe_path_segment(owner_id).strip("_")[:24] or "user"
        # A 96-bit digest keeps Windows paths practical while making two raw
        # user IDs that share the readable prefix computationally distinct.
        digest = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()[:24]
        return f"{prefix}--{digest}"

    @classmethod
    def _legacy_user_asset_key(cls, user_id: str | None) -> str:
        owner_id = cls._resolve_user_id(user_id)
        safe = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "-"
            for ch in owner_id
        ).strip("-")
        # The previous implementation generated a random fallback for this
        # edge case, so there is no deterministic legacy directory to claim.
        return safe

    def _user_asset_dir(self, user_id: str | None) -> Path:
        target = (self.asset_root / self._user_asset_key(user_id)).resolve()
        try:
            target.relative_to(self.asset_root.resolve())
        except ValueError as exc:
            raise ValueError("Invalid cover template asset directory") from exc
        return target

    def _legacy_user_asset_dir(self, user_id: str | None) -> Path | None:
        legacy_key = self._legacy_user_asset_key(user_id)
        if not legacy_key:
            return None
        target = (self.asset_root / legacy_key).resolve()
        try:
            target.relative_to(self.asset_root.resolve())
        except ValueError as exc:
            raise ValueError("Invalid legacy cover template asset directory") from exc
        return target

    def _legacy_user_key_has_collision(
        self,
        user_id: str | None,
        conn: Any | None = None,
    ) -> bool:
        owner_id = self._resolve_user_id(user_id)
        legacy_key = self._legacy_user_asset_key(owner_id)
        if not legacy_key:
            return True

        def load_owners(connection: Any) -> set[str]:
            rows = connection.execute(
                """
                SELECT user_id
                FROM cover_templates
                UNION
                SELECT id AS user_id
                FROM auth_users
                """
            ).fetchall()
            return {
                self._resolve_user_id(row["user_id"])
                for row in rows
                if str(row["user_id"] or "").strip()
            }

        if conn is None:
            with get_connection() as connection:
                owners = load_owners(connection)
        else:
            owners = load_owners(conn)
        return any(
            candidate != owner_id
            and self._legacy_user_asset_key(candidate) == legacy_key
            for candidate in owners
        )

    @staticmethod
    def _copy_file_atomically(
        source_path: Path,
        target_path: Path,
        *,
        temporary_path: Path | None = None,
    ) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        staging_path = temporary_path or (
            target_path.parent / f".tmp-{uuid.uuid4().hex[:12]}"
        )
        try:
            with source_path.open("rb") as source, staging_path.open("wb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            os.replace(staging_path, target_path)
        except Exception:
            staging_path.unlink(missing_ok=True)
            raise

    def _migrate_legacy_user_assets(self, user_id: str | None) -> int:
        """Copy unambiguous legacy assets into the collision-safe user root."""

        owner_id = self._resolve_user_id(user_id)
        legacy_root = self._legacy_user_asset_dir(owner_id)
        if legacy_root is None or not legacy_root.is_dir():
            return 0
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, cover_image_path
                FROM cover_templates
                WHERE user_id = ? AND cover_image_path <> ''
                """,
                (owner_id,),
            ).fetchall()
            if not rows:
                return 0
            if self._legacy_user_key_has_collision(owner_id, conn):
                logger.warning(
                    "Refusing ambiguous legacy cover-template asset migration for user %s",
                    owner_id,
                )
                return 0

        migrated = 0
        for row in rows:
            raw_path = str(row["cover_image_path"] or "").strip()
            if not raw_path:
                continue
            try:
                source_path = self._resolve_existing_image_path(raw_path)
                source_path.relative_to(legacy_root)
            except (FileNotFoundError, ValueError):
                continue

            display_id = self._display_template_id(owner_id, str(row["id"]))
            suffix = source_path.suffix.lower()
            if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
                continue
            target_path = (
                self._template_asset_dir(owner_id, display_id)
                / f"cover-legacy-{uuid.uuid4().hex[:16]}{suffix}"
            )
            try:
                self._copy_file_atomically(source_path, target_path)
                relative_path = self._safe_relative_path(target_path)
                try:
                    switched = self._switch_legacy_cover_image_record(
                        storage_template_id=str(row["id"]),
                        owner_id=owner_id,
                        previous_path=raw_path,
                        relative_path=relative_path,
                    )
                except Exception:
                    try:
                        switched = self._template_cover_path_matches(
                            storage_template_id=str(row["id"]),
                            owner_id=owner_id,
                            expected_path=relative_path,
                        )
                    except Exception:
                        # The DB outcome is unknown. Preserve both files.
                        logger.exception(
                            "Could not verify legacy cover migration for %s/%s",
                            owner_id,
                            display_id,
                        )
                        continue
                    if not switched:
                        self._cleanup_cover_file_after_commit(
                            target_path,
                            reason="failed legacy cover-template migration",
                        )
                        logger.exception(
                            "Failed to migrate legacy cover-template asset for %s/%s",
                            owner_id,
                            display_id,
                        )
                        continue
                if not switched:
                    self._cleanup_cover_file_after_commit(
                        target_path,
                        reason="lost legacy cover-template migration race",
                    )
                    continue
                migrated += 1
                self._cleanup_cover_file_after_commit(
                    source_path,
                    reason="migrated legacy cover-template image",
                )
            except Exception:
                self._cleanup_cover_file_after_commit(
                    target_path,
                    reason="failed legacy cover-template migration",
                )
                logger.exception(
                    "Failed to migrate legacy cover-template asset for %s/%s",
                    owner_id,
                    display_id,
                )
        return migrated

    def _switch_legacy_cover_image_record(
        self,
        *,
        storage_template_id: str,
        owner_id: str,
        previous_path: str,
        relative_path: str,
    ) -> bool:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self._legacy_user_key_has_collision(owner_id, conn):
                raise RuntimeError(
                    "Legacy cover-template asset ownership became ambiguous"
                )
            cursor = conn.execute(
                """
                UPDATE cover_templates
                SET cover_image_path = ?, updated_at = ?
                WHERE id = ? AND user_id = ? AND cover_image_path = ?
                """,
                (
                    relative_path,
                    self._now(),
                    storage_template_id,
                    owner_id,
                    previous_path,
                ),
            )
        return cursor.rowcount == 1

    def _template_asset_dir(self, user_id: str | None, template_id: str | None) -> Path:
        safe_id = self._template_asset_key(str(template_id or ""))
        user_root = self._user_asset_dir(user_id)
        target = (user_root / safe_id).resolve()
        try:
            target.relative_to(user_root)
        except ValueError as exc:
            raise ValueError("Invalid cover template asset directory") from exc
        return target

    @classmethod
    def _template_asset_key(cls, template_id: str | None) -> str:
        safe_id = cls._safe_template_id(str(template_id or ""))
        if len(safe_id) <= 48 and len(safe_id.encode("utf-8")) <= 96:
            return safe_id
        prefix = safe_id[:32].rstrip("-_") or "template"
        digest = hashlib.sha256(
            str(template_id or "").encode("utf-8")
        ).hexdigest()[:24]
        return f"{prefix}--{digest}"

    def _normalize_owned_template_cover_path(
        self,
        raw_path: str | Path | None,
        template_id: str,
        user_id: str,
    ) -> str:
        if not str(raw_path or "").strip():
            return ""
        try:
            resolved = self._resolve_existing_image_path(raw_path)
        except FileNotFoundError:
            value = str(raw_path or "").strip()
            candidate = Path(value)
            resolved = (
                candidate.resolve()
                if candidate.is_absolute()
                else (self.data_dir / value.replace("\\", "/").lstrip("/")).resolve()
            )
        try:
            resolved.relative_to(self._template_asset_dir(user_id, template_id))
        except ValueError:
            legacy_root = self._legacy_user_asset_dir(user_id)
            if legacy_root is None:
                return ""
            try:
                resolved.relative_to(legacy_root)
            except ValueError:
                return ""
            if self._legacy_user_key_has_collision(user_id):
                return ""
        return self._safe_relative_path(resolved)

    def _resolve_owned_template_cover_image_path(
        self,
        template_id: str,
        user_id: str,
        raw_path: str | Path,
    ) -> Path:
        resolved = self._resolve_existing_image_path(raw_path)
        try:
            resolved.relative_to(self._template_asset_dir(user_id, template_id))
        except ValueError as exc:
            legacy_root = self._legacy_user_asset_dir(user_id)
            try:
                if legacy_root is None:
                    raise ValueError
                resolved.relative_to(legacy_root)
            except ValueError:
                raise FileNotFoundError(
                    "Cover template image is outside its owned asset directory"
                ) from exc
            if self._legacy_user_key_has_collision(user_id):
                raise FileNotFoundError(
                    "Legacy cover template image ownership is ambiguous; "
                    "please upload the image again"
                ) from exc
        return resolved

    def _resolve_user_workflow_source_image(
        self,
        raw_path: str | Path,
        user_id: str,
    ) -> Path:
        resolved = self._resolve_existing_image_path(raw_path)
        # Keep the service boundary safe even when called outside the router.
        # The shared guard owns all current and legacy user-scoped roots.
        from app.api.deps import assert_user_file_path

        return assert_user_file_path(
            resolved,
            user_id,
            label="Cover template source image",
        )

    def _remove_asset_dir(self, path: Path) -> None:
        resolved = path.resolve()
        asset_root = self.asset_root.resolve()
        try:
            resolved.relative_to(asset_root)
        except ValueError as exc:
            raise ValueError(
                "Refusing to delete an external cover template directory"
            ) from exc
        if resolved == asset_root:
            raise ValueError("Refusing to delete the cover template asset root")
        if resolved.exists():
            # Cover asset directories are reusable namespace containers.
            # They may only be removed when already empty.
            resolved.rmdir()

    def _asset_cleanup_meta_key(self, path: Path) -> str:
        resolved = str(path.resolve())
        digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()
        return f"{_COVER_TEMPLATE_CLEANUP_META_PREFIX}{digest}"

    def _record_pending_asset_cleanup(self, path: Path) -> None:
        resolved = path.resolve()
        try:
            resolved.relative_to(self.asset_root.resolve())
        except ValueError:
            logger.error(
                "Refusing to queue external cover-template cleanup path: %s",
                resolved,
            )
            return
        if resolved == self.asset_root.resolve():
            logger.error("Refusing to queue the cover-template asset root")
            return
        try:
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO app_meta (key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (
                        self._asset_cleanup_meta_key(resolved),
                        str(resolved),
                        self._now(),
                    ),
                )
        except Exception:
            # Asset cleanup happens after the product-state transaction has
            # committed. Failure to persist an operational retry marker must
            # never turn that successful business operation into a 500.
            logger.exception(
                "Failed to persist cover-template cleanup retry for %s",
                resolved,
            )

    def _forget_pending_asset_cleanup(self, path: Path) -> None:
        self._forget_pending_asset_cleanup_key(
            self._asset_cleanup_meta_key(path)
        )

    @staticmethod
    def _forget_pending_asset_cleanup_key(key: str) -> None:
        try:
            with get_connection() as conn:
                conn.execute(
                    "DELETE FROM app_meta WHERE key = ?",
                    (key,),
                )
        except Exception:
            logger.exception(
                "Failed to clear cover-template cleanup retry marker %s",
                key,
            )

    def _cleanup_path_has_new_owner(self, path: Path) -> bool:
        """Protect assets that were recreated after an earlier cleanup failed."""

        resolved = path.resolve()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, source_mode, cover_image_path
                FROM cover_templates
                """
            ).fetchall()
            auth_rows = conn.execute(
                "SELECT id AS user_id FROM auth_users"
            ).fetchall()
        known_owners = {
            self._resolve_user_id(row["user_id"])
            for row in [*rows, *auth_rows]
            if str(row["user_id"] or "").strip()
        }
        legacy_groups: dict[str, set[str]] = {}
        for owner_id in known_owners:
            legacy_key = self._legacy_user_asset_key(owner_id)
            if legacy_key:
                legacy_groups.setdefault(legacy_key, set()).add(owner_id)
        for legacy_key, owners in legacy_groups.items():
            legacy_root = (self.asset_root / legacy_key).resolve()
            if resolved == legacy_root:
                return True
            if len(owners) > 1:
                try:
                    resolved.relative_to(legacy_root)
                    return True
                except ValueError:
                    pass
        for row in rows:
            owner_id = self._resolve_user_id(row["user_id"])
            display_id = self._display_template_id(owner_id, str(row["id"]))
            if resolved == self._user_asset_dir(owner_id):
                return True
            if resolved == self._template_asset_dir(owner_id, display_id):
                return bool(
                    str(row["cover_image_path"] or "").strip()
                    or str(row["source_mode"] or "").strip() == "custom_image"
                )
            raw_cover_path = str(row["cover_image_path"] or "").strip()
            if raw_cover_path:
                try:
                    owned_file = self._resolve_existing_image_path(raw_cover_path)
                    owned_file.relative_to(resolved)
                    return True
                except (FileNotFoundError, ValueError):
                    pass
        return False

    def _cleanup_asset_dir_after_commit(self, path: Path, *, reason: str) -> bool:
        """Best-effort cleanup that cannot reverse an already committed action."""

        try:
            self._remove_asset_dir(path)
        except Exception:
            self._record_pending_asset_cleanup(path)
            logger.exception(
                "Cover-template asset cleanup deferred (%s): %s",
                reason,
                path,
            )
            return False
        self._forget_pending_asset_cleanup(path)
        return True

    def retry_pending_asset_cleanup(self) -> int:
        """Retry safe, unclaimed cleanup entries persisted in SQLite."""

        try:
            with get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT key, value
                    FROM app_meta
                    WHERE key LIKE ?
                    ORDER BY updated_at ASC
                    """,
                    (f"{_COVER_TEMPLATE_CLEANUP_META_PREFIX}%",),
                ).fetchall()
        except Exception:
            logger.exception("Failed to load pending cover-template cleanups")
            return 0

        removed = 0
        for row in rows:
            key = str(row["key"] or "")
            raw_path = str(row["value"] or "").strip()
            try:
                path = Path(raw_path).resolve()
                path.relative_to(self.asset_root.resolve())
                if path == self.asset_root.resolve():
                    raise ValueError("asset root cannot be a cleanup target")
            except (OSError, ValueError):
                logger.error(
                    "Dropping invalid cover-template cleanup marker %s=%s",
                    key,
                    raw_path,
                )
                self._forget_pending_asset_cleanup_key(key)
                continue

            try:
                if not path.exists():
                    self._forget_pending_asset_cleanup_key(key)
                    removed += 1
                    continue
                if path.is_dir():
                    try:
                        path.rmdir()
                    except OSError:
                        logger.warning(
                            "Dropping unsafe non-empty directory cleanup marker: %s",
                            path,
                        )
                    self._forget_pending_asset_cleanup_key(key)
                    continue
                if self._cover_image_path_is_referenced(
                    path
                ) or self._cleanup_path_has_new_owner(path):
                    logger.info(
                        "Dropping stale cleanup marker for reclaimed cover-template path %s",
                        path,
                    )
                    self._forget_pending_asset_cleanup_key(key)
                    continue
                self._unlink_cover_asset_file(path)
                self._rmdir_empty_asset_parents(path.parent)
            except Exception:
                logger.warning(
                    "Pending cover-template asset cleanup still blocked: %s",
                    path,
                    exc_info=True,
                )
                continue

            self._forget_pending_asset_cleanup_key(key)
            removed += 1
        return removed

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
                    "SELECT id FROM cover_templates WHERE id = ? AND user_id = ?",
                    (candidate_id, owner_id),
                ).fetchone()
                if row:
                    return str(row["id"])
        return ""

    def _resolve_existing_image_path(self, raw_path: str | Path | None) -> Path:
        value = str(raw_path or "").strip()
        if not value:
            raise FileNotFoundError("Cover source image not found")
        candidate = Path(value)
        if not candidate.is_absolute():
            relative_value = value.replace("\\", "/").lstrip("/")
            candidate = self.data_dir / relative_value
        candidate = candidate.resolve()
        if candidate.is_file():
            return candidate

        normalized = value.replace("\\", "/")
        lowered = normalized.lower()
        marker = "/data/"
        marker_index = lowered.rfind(marker)
        if marker_index >= 0:
            data_relative = normalized[marker_index + len(marker) :].lstrip("/")
            mapped = (self.data_dir / data_relative).resolve()
            if mapped.is_file():
                return mapped

        for prefix in ("data/", "backend/data/"):
            if lowered.startswith(prefix):
                data_relative = normalized[len(prefix) :].lstrip("/")
                mapped = (self.data_dir / data_relative).resolve()
                if mapped.is_file():
                    return mapped

        raise FileNotFoundError(f"Cover source image not found: {value}")

    def _safe_relative_path(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.data_dir.resolve())).replace("\\", "/")
        except ValueError:
            return str(path.resolve())

    @staticmethod
    def _normalize_source_mode(value: Any) -> str:
        return "custom_image" if str(value or "").strip() == "custom_image" else "clean_first_frame"

    @staticmethod
    def _normalize_custom_cover_mode(value: Any) -> str:
        return "overlay_text" if str(value or "").strip() == "overlay_text" else "image_only"

    @staticmethod
    def _safe_template_id(value: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in str(value or "").strip()).strip("-")
        return safe or f"cover-template-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _safe_path_segment(value: str) -> str:
        return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(value or "").strip()) or "default_user"

    def _make_unique_template_id(self, template_id: str, user_id: str) -> str:
        base = self._safe_template_id(template_id)
        candidate = base
        while self.get_template(candidate, user_id):
            candidate = f"{base}-{uuid.uuid4().hex[:6]}"
        return candidate

    def _make_unique_template_name(self, name: str, user_id: str) -> str:
        base = name.strip() or "导入封面模板"
        existing = {str(item.get("name") or "") for item in self.list_templates(user_id)}
        if base not in existing:
            return base
        index = 2
        while f"{base} ({index})" in existing:
            index += 1
        return f"{base} ({index})"

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_cover_template_service() -> CoverTemplateService:
    """Return the stateless database-backed template service."""

    return CoverTemplateService()
