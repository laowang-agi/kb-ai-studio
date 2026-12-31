"""Cover processing and project-scoped cover helpers."""

from __future__ import annotations

import logging
import hashlib
import os
import sys
import time
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import quote

import cv2
import numpy as np

from app.core.local_db import get_data_dir
from app.services.cover_text_layout import (
    derive_legacy_cover_style,
    normalize_cover_style,
    resolve_cover_text_layout,
    resolve_cover_text_layers,
)
from app.services.hyperframes_font_subset import (
    COVER_FONT_PUNCTUATION_SAFETY_TEXT,
    build_hyperframes_font_subsets,
)
from app.services.hyperframes_renderer_client import build_cover_composition, render_cover_snapshot

backend_dir = Path(__file__).resolve().parents[2]
libs_dir = backend_dir / "libs"
if str(libs_dir) not in sys.path:
    sys.path.insert(0, str(libs_dir))

from kb_utils.subtitle_generator import SubtitleGenerator  # noqa: E402
from social_upload.su_utils.cover_utils import (  # noqa: E402
    extract_first_frame,
    prepare_video_with_cover,
    replace_video_first_frame,
)

logger = logging.getLogger(__name__)


def _read_image_file(path: str):
    """Read an OpenCV image through Python IO so Windows Unicode paths work."""
    try:
        data = np.frombuffer(Path(path).read_bytes(), dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except OSError:
        return None


def _write_image_file(path: str, image, params: list[int] | None = None) -> bool:
    """Write an OpenCV image through Python IO so Windows Unicode paths work."""
    suffix = Path(path).suffix.lower() or ".jpg"
    success, buffer = cv2.imencode(suffix, image, params or [])
    if not success:
        return False
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(buffer.tobytes())
    return target.exists() and target.stat().st_size > 0


def _resolve_current_data_file(raw_path: str | Path | None) -> Path | None:
    value = str(raw_path or "").strip()
    if not value:
        return None

    candidate = Path(value)
    if not candidate.is_absolute():
        relative_value = value.replace("\\", "/").lstrip("/")
        candidate = get_data_dir() / relative_value
    candidate = candidate.resolve()
    if candidate.is_file():
        return candidate

    normalized = value.replace("\\", "/")
    lowered = normalized.lower()
    marker = "/data/"
    marker_index = lowered.rfind(marker)
    if marker_index >= 0:
        data_relative = normalized[marker_index + len(marker) :].lstrip("/")
        mapped = (get_data_dir() / data_relative).resolve()
        if mapped.is_file():
            return mapped

    for prefix in ("data/", "backend/data/"):
        if lowered.startswith(prefix):
            data_relative = normalized[len(prefix) :].lstrip("/")
            mapped = (get_data_dir() / data_relative).resolve()
            if mapped.is_file():
                return mapped
    return None


class CoverService:
    """Service helpers for cover extraction, preview rendering, and safe replacement."""

    PROJECT_STEP_KEY = "step7_cover"
    PROJECT_STEP_INDEX = 6
    DEFAULT_COVER_FILENAME = "cover_clean_first_frame.jpg"
    CUSTOM_COVER_BASENAME = "custom_cover"
    HF_PREVIEW_COVER_FILENAME = "cover_preview_hf.png"
    HF_FINAL_COVER_FILENAME = "cover_final_hf.png"
    COVER_VIDEO_FILENAME = "cover_video.mp4"
    DEFAULT_COMPOSITION_TEMPLATE = "classic-title"
    OFFICIAL_COMPOSITION_TEMPLATES = {
        "hf-lockup": "launch-lockup",
        "hf-aurora-end-card": "aurora-end-card",
        "launch-lockup": "launch-lockup",
        "aurora-end-card": "aurora-end-card",
    }

    @staticmethod
    def _canonical_legacy_style(
        *,
        image_blur_strength: int,
        font: str,
        font_size: int,
        bottom_margin: int,
        left_margin: int,
        align: str,
        angle: int,
        letter_spacing: int,
        is_vertical: bool,
        position_x: int,
        position_y: int,
        font_color: str,
        stroke_color: str,
        stroke_width: int,
        shadow_color: str,
        shadow_alpha: int,
        shadow_depth: int,
        shadow_blur: int,
        shadow_angle: int,
        bg_opacity: int,
        bg_color: str,
        bg_width_offset: int,
        bg_height_offset: int,
        bg_radius: int,
        italic: bool,
        bold: bool,
    ) -> dict:
        return normalize_cover_style(
            {
                "image_blur_strength": image_blur_strength,
                "font": font,
                "font_size": font_size,
                "bottom_margin": bottom_margin,
                "left_margin": left_margin,
                "align": align,
                "angle": angle,
                "letter_spacing": letter_spacing,
                "is_vertical": is_vertical,
                "position_x": position_x,
                "position_y": position_y,
                "font_color": font_color,
                "stroke_color": stroke_color,
                "stroke_width": stroke_width,
                "shadow_color": shadow_color,
                "shadow_alpha": shadow_alpha,
                "shadow_depth": shadow_depth,
                "shadow_blur": shadow_blur,
                "shadow_angle": shadow_angle,
                "bg_opacity": bg_opacity,
                "bg_color": bg_color,
                "bg_width_offset": bg_width_offset,
                "bg_height_offset": bg_height_offset,
                "bg_radius": bg_radius,
                "italic": italic,
                "bold": bold,
            }
        )

    @staticmethod
    def _renderer_style(style: dict, *, composition_template: str) -> dict:
        """Translate canonical persisted style names to the renderer contract."""

        normalized = normalize_cover_style(style)
        return {
            "font_name": normalized["font"],
            "left_margin": normalized["left_margin"],
            "font_size": normalized["font_size"],
            "margin_bottom": normalized["bottom_margin"],
            "margin_lr": normalized["left_margin"],
            "align": normalized["align"],
            "angle": normalized["angle"],
            "letter_spacing": normalized["letter_spacing"],
            "is_vertical": normalized["is_vertical"],
            "position_x": normalized["position_x"],
            "position_y": normalized["position_y"],
            "font_color": normalized["font_color"],
            "stroke_color": normalized["stroke_color"],
            "stroke_width": normalized["stroke_width"],
            "shadow_color": normalized["shadow_color"],
            "shadow_alpha": normalized["shadow_alpha"],
            "shadow_depth": normalized["shadow_depth"],
            "shadow_blur": normalized["shadow_blur"],
            "shadow_angle": normalized["shadow_angle"],
            "bg_opacity": normalized["bg_opacity"],
            "bg_color": normalized["bg_color"],
            "bg_width_offset": normalized["bg_width_offset"],
            "bg_height_offset": normalized["bg_height_offset"],
            "bg_radius": normalized["bg_radius"],
            "italic": normalized["italic"],
            "bold": normalized["bold"],
            "animation": "none",
            "keyword_enable": False,
            "keywords": [],
            "title_enable": False,
            "composition_template": composition_template,
        }

    @staticmethod
    def extract_cover(video_path: str, output_path: Optional[str] = None) -> Tuple[bool, Optional[str], str]:
        try:
            if not os.path.exists(video_path):
                return False, None, f"Video file not found: {video_path}"

            cover_path = extract_first_frame(video_path, output_path)
            if cover_path:
                return True, cover_path, "Cover extracted successfully"
            return False, None, "Failed to extract cover"
        except Exception as exc:
            return False, None, f"Failed to extract cover: {exc}"

    @staticmethod
    def replace_cover(video_path: str, cover_path: str, output_path: Optional[str] = None) -> Tuple[bool, Optional[str], str]:
        try:
            if not os.path.exists(video_path):
                return False, None, f"Video file not found: {video_path}"
            if not os.path.exists(cover_path):
                return False, None, f"Cover file not found: {cover_path}"

            result_path = replace_video_first_frame(video_path, cover_path, output_path)
            if result_path:
                return True, result_path, "Cover replaced successfully"
            return False, None, "Failed to replace cover"
        except Exception as exc:
            return False, None, f"Failed to replace cover: {exc}"

    @staticmethod
    def prepare_video_with_cover_safe(video_path: str, cover_path: Optional[str] = None) -> Tuple[bool, str, Optional[str], str]:
        try:
            final_video, final_cover = prepare_video_with_cover(video_path, cover_path)
            if not final_video:
                return False, video_path, cover_path, "Failed to prepare video with cover"
            return True, final_video, final_cover, "Prepared video with cover successfully"
        except Exception as exc:
            return False, video_path, cover_path, f"Failed to prepare video with cover: {exc}"

    @classmethod
    def ensure_project_default_cover(cls, project_name: str, project_service, user_id: str | None = None) -> str:
        source_video_path = cls._get_clean_source_video_path(project_name, project_service, user_id)
        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        cover_path = output_dir / cls.DEFAULT_COVER_FILENAME

        source_mtime = Path(source_video_path).stat().st_mtime if Path(source_video_path).exists() else 0
        if not cover_path.exists() or source_mtime > cover_path.stat().st_mtime:
            temp_cover_path = output_dir / f".{cls.DEFAULT_COVER_FILENAME}.{os.getpid()}.{int(time.time() * 1000000)}.jpg"
            try:
                success, result_path, message = cls.extract_cover(source_video_path, str(temp_cover_path))
                if not success or not result_path:
                    raise RuntimeError(message)
                os.replace(result_path, cover_path)
            finally:
                temp_cover_path.unlink(missing_ok=True)
        cls._upsert_project_file(project_service, project_name, "cover_default_image", str(cover_path), "image/jpeg", user_id)
        return str(cover_path)

    @classmethod
    def get_cached_project_default_cover(
        cls,
        project_name: str,
        project_service,
        user_id: str | None = None,
    ) -> str:
        """Return an already-fresh default cover without touching disk or DB."""

        source_video_path = cls._get_clean_source_video_path(project_name, project_service, user_id)
        output_dir = project_service.get_output_dir(
            project_name,
            cls.PROJECT_STEP_INDEX,
            user_id,
            ensure=False,
        )
        cover_path = output_dir / cls.DEFAULT_COVER_FILENAME
        if not cover_path.is_file():
            return ""
        try:
            if Path(source_video_path).stat().st_mtime > cover_path.stat().st_mtime:
                return ""
        except OSError:
            return ""
        return str(cover_path)

    @classmethod
    def get_project_custom_cover_path(cls, project_name: str, project_service, user_id: str | None = None) -> str:
        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        candidates = [
            path
            for path in output_dir.glob(f"{cls.CUSTOM_COVER_BASENAME}*.*")
            if path.is_file()
        ]
        if candidates:
            return str(max(candidates, key=lambda path: (path.stat().st_mtime_ns, path.name)))
        raise FileNotFoundError("Custom cover image not found")

    @classmethod
    def save_project_custom_cover(cls, project_name: str, filename: str, content: bytes, project_service, user_id: str | None = None) -> str:
        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)

        suffix = Path(filename or "").suffix.lower() or ".png"
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError("Unsupported cover image format")

        # Content-addressed files keep an already-queued workflow snapshot
        # immutable when the source project uploads another cover later.
        digest = hashlib.sha256(content).hexdigest()
        target_path = output_dir / f"{cls.CUSTOM_COVER_BASENAME}_{digest[:20]}{suffix}"

        existing_max_ns = max(
            (
                path.stat().st_mtime_ns
                for path in output_dir.glob(f"{cls.CUSTOM_COVER_BASENAME}*.*")
                if path.is_file()
            ),
            default=0,
        )
        target_path.write_bytes(content)
        current_ns = target_path.stat().st_mtime_ns
        if current_ns <= existing_max_ns:
            bumped_ns = existing_max_ns + 1_000_000
            os.utime(target_path, ns=(bumped_ns, bumped_ns))
        mime_type = cls.guess_image_media_type(target_path)
        cls._upsert_project_file(project_service, project_name, "custom_cover_image", str(target_path), mime_type, user_id)
        return str(target_path)

    @classmethod
    def get_project_preview_path(cls, project_name: str, project_service, user_id: str | None = None) -> str:
        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        # The interactive preview is normally the freshest image. Mobile
        # creation can render the final cover directly from an HTML
        # composition, though, so no standalone preview file is guaranteed to
        # exist. In that completed state the final cover image is the stable
        # thumbnail and must remain available to Works and Publish screens.
        for filename in (
            cls.HF_PREVIEW_COVER_FILENAME,
            cls.HF_FINAL_COVER_FILENAME,
        ):
            candidate = output_dir / filename
            if candidate.is_file():
                return str(candidate)
        raise FileNotFoundError("Cover preview not found")

    @classmethod
    def generate_project_preview(
        cls,
        project_name: str,
        project_service,
        *,
        title_text: str,
        cover_enabled: bool,
        source_mode: str,
        custom_cover_path: Optional[str],
        custom_cover_mode: str,
        image_blur_strength: int,
        font: str,
        font_size: int,
        bottom_margin: int,
        left_margin: int,
        align: str,
        angle: int,
        letter_spacing: int,
        is_vertical: bool,
        position_x: int,
        position_y: int,
        font_color: str,
        stroke_color: str,
        stroke_width: int,
        shadow_color: str,
        shadow_alpha: int,
        shadow_depth: int,
        shadow_blur: int,
        shadow_angle: int,
        bg_opacity: int,
        bg_color: str,
        bg_width_offset: int,
        bg_height_offset: int,
        bg_radius: int,
        italic: bool,
        bold: bool,
        text_layout: Optional[dict] = None,
        template_id: str = "",
        composition_template: str = DEFAULT_COMPOSITION_TEMPLATE,
        user_id: str | None = None,
    ) -> str:
        del source_mode  # v1 is fixed to clean_first_frame, kept only for payload stability
        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        preview_path = output_dir / cls.HF_PREVIEW_COVER_FILENAME

        base_cover_path = cls._resolve_base_cover_path(project_name, project_service, custom_cover_path, user_id)
        overlay_text = bool(cover_enabled) and (not custom_cover_path or custom_cover_mode == "overlay_text")
        resolved_composition_template = cls._resolve_composition_template(template_id, composition_template)
        legacy_style = cls._canonical_legacy_style(
            image_blur_strength=image_blur_strength,
            font=font,
            font_size=font_size,
            bottom_margin=bottom_margin,
            left_margin=left_margin,
            align=align,
            angle=angle,
            letter_spacing=letter_spacing,
            is_vertical=is_vertical,
            position_x=position_x,
            position_y=position_y,
            font_color=font_color,
            stroke_color=stroke_color,
            stroke_width=stroke_width,
            shadow_color=shadow_color,
            shadow_alpha=shadow_alpha,
            shadow_depth=shadow_depth,
            shadow_blur=shadow_blur,
            shadow_angle=shadow_angle,
            bg_opacity=bg_opacity,
            bg_color=bg_color,
            bg_width_offset=bg_width_offset,
            bg_height_offset=bg_height_offset,
            bg_radius=bg_radius,
            italic=italic,
            bold=bold,
        )
        canonical_layout = resolve_cover_text_layout(
            text_layout,
            legacy_style,
            title_text,
        )
        preview_path.unlink(missing_ok=True)
        try:
            cls._render_cover_preview_hyperframes(
                base_cover_path=base_cover_path,
                output_path=preview_path,
                title_text=title_text.strip(),
                overlay_text=overlay_text,
                image_blur_strength=canonical_layout["canvas"]["image_blur_strength"] if overlay_text else 0,
                style_config=cls._renderer_style(
                    derive_legacy_cover_style(canonical_layout),
                    composition_template=resolved_composition_template,
                ),
                text_layout=canonical_layout,
            )
        except Exception:
            preview_path.unlink(missing_ok=True)
            raise
        mime_type = cls.guess_image_media_type(preview_path)
        cls._upsert_project_file(project_service, project_name, "cover_preview_image", str(preview_path), mime_type, user_id)
        logger.info("Cover preview rendered successfully project=%s", project_name)
        return str(preview_path)

    @classmethod
    def apply_project_cover(
        cls,
        project_name: str,
        project_service,
        *,
        source_video_path: str,
        title_text: str,
        cover_enabled: bool,
        source_mode: str,
        custom_cover_path: Optional[str],
        custom_cover_mode: str,
        image_blur_strength: int,
        font: str,
        font_size: int,
        bottom_margin: int,
        left_margin: int,
        align: str,
        angle: int,
        letter_spacing: int,
        is_vertical: bool,
        position_x: int,
        position_y: int,
        font_color: str,
        stroke_color: str,
        stroke_width: int,
        shadow_color: str,
        shadow_alpha: int,
        shadow_depth: int,
        shadow_blur: int,
        shadow_angle: int,
        bg_opacity: int,
        bg_color: str,
        bg_width_offset: int,
        bg_height_offset: int,
        bg_radius: int,
        italic: bool,
        bold: bool,
        text_layout: Optional[dict] = None,
        template_id: str = "",
        composition_template: str = DEFAULT_COMPOSITION_TEMPLATE,
        user_id: str | None = None,
    ) -> dict:
        del source_mode  # v1 is fixed to clean_first_frame, kept only for payload stability
        source_video = Path(str(source_video_path or "").strip())
        if not source_video.exists():
            raise FileNotFoundError(f"Cover source video not found: {source_video_path}")

        output_dir = project_service.get_output_dir(project_name, cls.PROJECT_STEP_INDEX, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        final_cover_path = output_dir / cls.HF_FINAL_COVER_FILENAME
        final_video_path = output_dir / cls.COVER_VIDEO_FILENAME

        base_cover_path = cls._resolve_base_cover_path(project_name, project_service, custom_cover_path, user_id)
        overlay_text = bool(cover_enabled) and (not custom_cover_path or custom_cover_mode == "overlay_text")
        resolved_composition_template = cls._resolve_composition_template(template_id, composition_template)
        legacy_style = cls._canonical_legacy_style(
            image_blur_strength=image_blur_strength,
            font=font,
            font_size=font_size,
            bottom_margin=bottom_margin,
            left_margin=left_margin,
            align=align,
            angle=angle,
            letter_spacing=letter_spacing,
            is_vertical=is_vertical,
            position_x=position_x,
            position_y=position_y,
            font_color=font_color,
            stroke_color=stroke_color,
            stroke_width=stroke_width,
            shadow_color=shadow_color,
            shadow_alpha=shadow_alpha,
            shadow_depth=shadow_depth,
            shadow_blur=shadow_blur,
            shadow_angle=shadow_angle,
            bg_opacity=bg_opacity,
            bg_color=bg_color,
            bg_width_offset=bg_width_offset,
            bg_height_offset=bg_height_offset,
            bg_radius=bg_radius,
            italic=italic,
            bold=bold,
        )
        canonical_layout = resolve_cover_text_layout(
            text_layout,
            legacy_style,
            title_text,
        )
        final_cover_path.unlink(missing_ok=True)
        try:
            cls._render_cover_preview_hyperframes(
                base_cover_path=base_cover_path,
                output_path=final_cover_path,
                title_text=title_text.strip(),
                overlay_text=overlay_text,
                image_blur_strength=canonical_layout["canvas"]["image_blur_strength"] if overlay_text else 0,
                style_config=cls._renderer_style(
                    derive_legacy_cover_style(canonical_layout),
                    composition_template=resolved_composition_template,
                ),
                text_layout=canonical_layout,
            )
        except Exception:
            final_cover_path.unlink(missing_ok=True)
            raise

        replaced_video_path = replace_video_first_frame(str(source_video), str(final_cover_path), str(final_video_path))
        if not replaced_video_path:
            raise RuntimeError("Failed to insert cover into the video")

        mime_type = cls.guess_image_media_type(final_cover_path)
        cls._upsert_project_file(project_service, project_name, "cover_final_image", str(final_cover_path), mime_type, user_id)
        cls._upsert_project_file(project_service, project_name, "cover_video", str(replaced_video_path), "video/mp4", user_id)
        return {
            "cover_image_path": str(final_cover_path),
            "project_video_path": str(replaced_video_path),
            "render_engine": "hyperframes",
        }

    @staticmethod
    def guess_image_media_type(path: str | Path) -> str:
        suffix = Path(path).suffix.lower()
        if suffix == ".png":
            return "image/png"
        if suffix == ".webp":
            return "image/webp"
        return "image/jpeg"

    @staticmethod
    def resolve_cover_font_file_url(font: str) -> str:
        font_file = SubtitleGenerator.find_font_file(str(font or "arial"))
        if not font_file:
            return ""
        return f"/subtitle/fonts/{quote(Path(font_file).stem)}/file"

    @classmethod
    def _resolve_base_cover_path(cls, project_name: str, project_service, custom_cover_path: Optional[str], user_id: str | None = None) -> str:
        resolved = _resolve_current_data_file(custom_cover_path)
        if resolved is not None:
            return str(resolved)
        return cls.ensure_project_default_cover(project_name, project_service, user_id)

    @classmethod
    def _resolve_composition_template(cls, template_id: str | None = "", composition_template: str | None = "") -> str:
        explicit = str(composition_template or "").strip().lower()
        if explicit in {"classic-title", "launch-lockup", "aurora-end-card"}:
            return explicit
        return cls.OFFICIAL_COMPOSITION_TEMPLATES.get(str(template_id or "").strip().lower(), cls.DEFAULT_COMPOSITION_TEMPLATE)

    @staticmethod
    def _render_cover_preview_hyperframes(
        *,
        base_cover_path: str,
        output_path: Path,
        title_text: str,
        overlay_text: bool,
        image_blur_strength: int,
        style_config: dict,
        text_layout: Optional[dict] = None,
    ) -> None:
        frame = _read_image_file(base_cover_path)
        if frame is None:
            raise RuntimeError(f"Failed to load base cover image: {base_cover_path}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_canonical_style = normalize_cover_style(
            {
                **style_config,
                "font": style_config.get("font") or style_config.get("font_name"),
                "bottom_margin": style_config.get("bottom_margin", style_config.get("margin_bottom")),
                "image_blur_strength": image_blur_strength,
            }
        )
        canonical_layout = resolve_cover_text_layout(
            text_layout,
            legacy_canonical_style,
            title_text,
        )
        resolved_layers = resolve_cover_text_layers(canonical_layout, title_text)
        has_visible_text = any(
            bool(layer.get("visible", True)) and bool(str(layer.get("text") or "").strip())
            for layer in resolved_layers
        )
        if not overlay_text or (
            not has_visible_text and int(canonical_layout["canvas"]["image_blur_strength"] or 0) <= 0
        ):
            if not _write_image_file(str(output_path), frame):
                raise RuntimeError(f"Failed to write cover preview: {output_path}")
            return

        height, width = frame.shape[:2]
        composition_template = str(
            style_config.get("composition_template") or CoverService.DEFAULT_COMPOSITION_TEMPLATE
        )
        render_layers: list[dict] = []
        role_fonts: dict[str, dict[str, str]] = {}
        role_texts: dict[str, str] = {}
        font_sources: dict[str, str] = {}
        for order, layer in enumerate(resolved_layers):
            layer_style = normalize_cover_style(layer.get("style"))
            safe_font = str(layer_style.get("font") or "arial")
            role = f"cover:{layer['id']}"
            font_family = SubtitleGenerator.resolve_font_display_name(safe_font)
            needs_font = bool(layer.get("visible", True)) and bool(
                str(layer.get("text") or "").strip()
            )
            font_file = SubtitleGenerator.find_font_file(safe_font) if needs_font else None
            render_layer = {
                **layer,
                "order": order,
                "style": CoverService._renderer_style(
                    layer_style,
                    composition_template=composition_template,
                ),
                "fontFamily": font_family,
            }
            if font_file:
                source_font_path = str(Path(font_file).resolve())
                role_fonts[role] = {"path": source_font_path}
                role_texts[role] = str(layer.get("text") or "") + COVER_FONT_PUNCTUATION_SAFETY_TEXT
                font_sources[role] = source_font_path
            render_layers.append(render_layer)

        font_paths: dict[str, str] = {}
        font_subset_metrics: list[dict] = []
        if role_fonts:
            font_paths, font_subset_metrics = build_hyperframes_font_subsets(
                data_dir=get_data_dir(),
                role_fonts=role_fonts,
                role_texts=role_texts,
                event_logger=logger,
            )
        for render_layer in render_layers:
            role = f"cover:{render_layer['id']}"
            source_font_path = font_sources.get(role, "")
            resolved_font_path = font_paths.get(role) or source_font_path
            if resolved_font_path:
                render_layer["fontPath"] = str(Path(resolved_font_path).resolve())

        primary_layer = next(
            (layer for layer in render_layers if layer.get("role") == "primary"),
            render_layers[0] if render_layers else None,
        )
        payload = {
            "jobId": f"cover-{int(time.time() * 1000)}",
            "baseImagePath": str(Path(base_cover_path).resolve()),
            "outputPath": str(output_path.resolve()),
            "width": width,
            "height": height,
            "titleText": title_text,
            "overlayText": overlay_text,
            "imageBlurStrength": int(image_blur_strength or 0),
            "style": style_config,
            "fontFamily": str((primary_layer or {}).get("fontFamily") or "KBHF Cover Font"),
            "textLayers": render_layers,
            "compositionTemplate": composition_template,
        }
        if primary_layer and primary_layer.get("fontPath"):
            payload["fontPath"] = str(primary_layer["fontPath"])
        for metric in font_subset_metrics:
            fallback_full_font = bool(metric.get("error"))
            log_method = logger.warning if fallback_full_font else logger.info
            log_method(
                "Cover font prepared roles=%s source_bytes=%s payload_bytes=%s "
                "cache_hit=%s elapsed_ms=%s fallback_full_font=%s error=%s",
                metric.get("roles", []),
                metric.get("source_bytes", 0),
                metric.get("subset_bytes", 0),
                bool(metric.get("cache_hit")),
                metric.get("elapsed_ms", 0),
                fallback_full_font,
                metric.get("error", ""),
            )
        result = render_cover_snapshot(payload)
        rendered_path = Path(str(result.get("outputPath") or output_path))
        if not rendered_path.exists() or rendered_path.stat().st_size <= 0:
            raise RuntimeError(f"封面渲染器未生成输出文件: {rendered_path}")

    @staticmethod
    def build_cover_composition_html(
        *,
        base_cover_path: str,
        base_image_url: str,
        title_text: str,
        overlay_text: bool,
        image_blur_strength: int,
        style_config: dict,
        font_url: str = "",
        text_layout: Optional[dict] = None,
    ) -> dict:
        frame = _read_image_file(base_cover_path)
        if frame is None:
            raise RuntimeError(f"Failed to load base cover image: {base_cover_path}")
        height, width = frame.shape[:2]
        return CoverService.build_cover_composition_html_from_dimensions(
            width=width,
            height=height,
            base_image_url=base_image_url,
            title_text=title_text,
            overlay_text=overlay_text,
            image_blur_strength=image_blur_strength,
            style_config=style_config,
            font_url=font_url,
            text_layout=text_layout,
        )

    @staticmethod
    def build_cover_composition_html_from_dimensions(
        *,
        width: int,
        height: int,
        base_image_url: str,
        title_text: str,
        overlay_text: bool,
        image_blur_strength: int,
        style_config: dict,
        font_url: str = "",
        text_layout: Optional[dict] = None,
    ) -> dict:
        safe_width = max(1, int(width or 1080))
        safe_height = max(1, int(height or 1920))
        legacy_single_title_request = text_layout is None
        legacy_canonical_style = normalize_cover_style(
            {
                **style_config,
                "font": style_config.get("font") or style_config.get("font_name"),
                "bottom_margin": style_config.get("bottom_margin", style_config.get("margin_bottom")),
                "image_blur_strength": image_blur_strength,
            }
        )
        canonical_layout = resolve_cover_text_layout(
            text_layout,
            legacy_canonical_style,
            title_text,
        )
        resolved_layers = resolve_cover_text_layers(canonical_layout, title_text)
        composition_template = str(
            style_config.get("composition_template") or CoverService.DEFAULT_COMPOSITION_TEMPLATE
        )
        render_layers: list[dict] = []
        for order, layer in enumerate(resolved_layers):
            layer_style = normalize_cover_style(layer.get("style"))
            safe_font = str(layer_style.get("font") or "arial")
            layer_font_url = (
                font_url
                if legacy_single_title_request and layer.get("role") == "primary" and font_url
                else CoverService.resolve_cover_font_file_url(safe_font)
            )
            render_layers.append(
                {
                    **layer,
                    "order": order,
                    "style": CoverService._renderer_style(
                        layer_style,
                        composition_template=composition_template,
                    ),
                    "fontFamily": SubtitleGenerator.resolve_font_display_name(safe_font),
                    "fontUrl": layer_font_url,
                }
            )
        primary_layer = next(
            (layer for layer in render_layers if layer.get("role") == "primary"),
            render_layers[0] if render_layers else None,
        )
        payload = {
            "baseImageUrl": base_image_url,
            "fontUrl": str((primary_layer or {}).get("fontUrl") or font_url),
            "width": safe_width,
            "height": safe_height,
            "titleText": title_text,
            "overlayText": overlay_text,
            "imageBlurStrength": int(canonical_layout["canvas"]["image_blur_strength"] if overlay_text else 0),
            "style": style_config,
            "fontFamily": str((primary_layer or {}).get("fontFamily") or "KBHF Cover Font"),
            "textLayers": render_layers,
            "compositionTemplate": composition_template,
        }
        result = build_cover_composition(payload)
        return {
            "html": str(result.get("html") or ""),
            "width": int(result.get("width") or safe_width),
            "height": int(result.get("height") or safe_height),
            "composition_template": str(result.get("compositionTemplate") or payload["compositionTemplate"]),
        }

    @classmethod
    def _get_clean_source_video_path(cls, project_name: str, project_service, user_id: str | None = None) -> str:
        project = project_service.get_project(project_name, user_id)
        step = project.get("steps", {}).get("step3_metahuman", {})
        source_video_path = str(step.get("project_video_path") or "").strip()
        if not source_video_path:
            raise FileNotFoundError("Project metahuman source video is not ready yet")
        if hasattr(project_service, "_is_project_owned_file"):
            if not project_service._is_project_owned_file(project_name, user_id, source_video_path):
                raise FileNotFoundError(f"Source video missing on disk: {source_video_path}")
        elif not Path(source_video_path).exists():
            raise FileNotFoundError(f"Source video missing on disk: {source_video_path}")
        return source_video_path

    @staticmethod
    def _upsert_project_file(project_service, project_name: str, file_type: str, file_path: str, mime_type: str, user_id: str | None = None) -> None:
        project_service.upsert_project_file(
            project_name,
            CoverService.PROJECT_STEP_KEY,
            file_type,
            file_path,
            original_name=Path(file_path).name,
            mime_type=mime_type,
            size_bytes=Path(file_path).stat().st_size if Path(file_path).exists() else 0,
            user_id=user_id,
        )
