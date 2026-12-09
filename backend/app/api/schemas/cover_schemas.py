"""Schemas for cover APIs."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.services.cover_text_layout import MAX_COVER_TEXT_LAYER_LENGTH, normalize_cover_text_layout
from app.services.workflow_defaults import get_workflow_step_defaults


_WORKFLOW_COVER_DEFAULTS = get_workflow_step_defaults()["step7_cover"]
_COVER_STYLE_DEFAULTS = _WORKFLOW_COVER_DEFAULTS["style"]


class ExtractCoverRequest(BaseModel):
    video_path: str = Field(..., description="Video file path")
    output_path: Optional[str] = Field(None, description="Optional output cover image path")


class ExtractCoverResponse(BaseModel):
    success: bool
    cover_path: Optional[str] = Field(None, description="Extracted cover image path")
    message: str


class ReplaceCoverRequest(BaseModel):
    video_path: str = Field(..., description="Source video file path")
    cover_path: str = Field(..., description="Cover image path")
    output_path: Optional[str] = Field(None, description="Optional output video path")


class ReplaceCoverResponse(BaseModel):
    success: bool
    video_path: Optional[str] = Field(None, description="Video path with replaced first frame")
    message: str


class ProjectCoverPreviewRequest(BaseModel):
    title_text: str = Field(
        "",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="Title text rendered on cover",
    )
    text_layout: Optional[dict[str, Any]] = Field(
        None,
        description="Canonical v2 multi-layer cover text layout; omitted for legacy single-title requests",
    )
    cover_enabled: bool = Field(
        _WORKFLOW_COVER_DEFAULTS["cover_enabled"],
        description="Whether cover processing is enabled",
    )
    source_mode: Literal["clean_first_frame"] = Field(
        _WORKFLOW_COVER_DEFAULTS["source_mode"],
        description="Cover source mode",
    )
    custom_cover_path: Optional[str] = Field(
        _WORKFLOW_COVER_DEFAULTS["custom_cover_path"],
        description="Stable project custom cover path",
    )
    custom_cover_asset_version: str = Field(
        _WORKFLOW_COVER_DEFAULTS.get("custom_cover_asset_version", ""),
        max_length=64,
        description="Content hash of the stable custom cover asset",
    )
    custom_cover_mode: Literal["image_only", "overlay_text"] = Field(
        _WORKFLOW_COVER_DEFAULTS["custom_cover_mode"],
        description="How to handle uploaded custom covers",
    )
    image_blur_strength: int = Field(
        _COVER_STYLE_DEFAULTS["image_blur_strength"],
        description="Background image blur strength applied before text render",
    )
    font: str = Field(_COVER_STYLE_DEFAULTS["font"], description="Font name or file name")
    font_size: int = Field(_COVER_STYLE_DEFAULTS["font_size"], description="Font size")
    bottom_margin: int = Field(
        _COVER_STYLE_DEFAULTS["bottom_margin"],
        description="Bottom margin in render pixels",
    )
    left_margin: int = Field(
        _COVER_STYLE_DEFAULTS["left_margin"],
        description="Left/right margin in render pixels",
    )
    align: str = Field(_COVER_STYLE_DEFAULTS["align"], description="Text alignment")
    angle: int = Field(_COVER_STYLE_DEFAULTS["angle"], description="Text rotation angle")
    letter_spacing: int = Field(
        _COVER_STYLE_DEFAULTS["letter_spacing"],
        description="Letter spacing",
    )
    is_vertical: bool = Field(
        _COVER_STYLE_DEFAULTS["is_vertical"],
        description="Vertical text layout",
    )
    position_x: int = Field(
        _COVER_STYLE_DEFAULTS["position_x"],
        description="Preview/final render X offset in 1080-space",
    )
    position_y: int = Field(
        _COVER_STYLE_DEFAULTS["position_y"],
        description="Preview/final render Y offset in 1920-space",
    )
    font_color: str = Field(_COVER_STYLE_DEFAULTS["font_color"], description="Hex font color")
    stroke_color: str = Field(
        _COVER_STYLE_DEFAULTS["stroke_color"],
        description="Hex stroke color",
    )
    stroke_width: int = Field(_COVER_STYLE_DEFAULTS["stroke_width"], description="Stroke width")
    shadow_color: str = Field(_COVER_STYLE_DEFAULTS["shadow_color"], description="Shadow color")
    shadow_alpha: int = Field(_COVER_STYLE_DEFAULTS["shadow_alpha"], description="Shadow opacity")
    shadow_depth: int = Field(_COVER_STYLE_DEFAULTS["shadow_depth"], description="Shadow depth")
    shadow_blur: int = Field(_COVER_STYLE_DEFAULTS["shadow_blur"], description="Shadow blur")
    shadow_angle: int = Field(_COVER_STYLE_DEFAULTS["shadow_angle"], description="Shadow angle")
    bg_opacity: int = Field(_COVER_STYLE_DEFAULTS["bg_opacity"], description="Background opacity")
    bg_color: str = Field(_COVER_STYLE_DEFAULTS["bg_color"], description="Background color")
    bg_width_offset: int = Field(
        _COVER_STYLE_DEFAULTS["bg_width_offset"],
        description="Background width offset",
    )
    bg_height_offset: int = Field(
        _COVER_STYLE_DEFAULTS["bg_height_offset"],
        description="Background height offset",
    )
    bg_radius: int = Field(_COVER_STYLE_DEFAULTS["bg_radius"], description="Background corner radius")
    italic: bool = Field(_COVER_STYLE_DEFAULTS["italic"], description="Italic text")
    bold: bool = Field(_COVER_STYLE_DEFAULTS["bold"], description="Bold text")
    template_id: str = Field(
        _WORKFLOW_COVER_DEFAULTS["template_id"],
        description="Cover template id used by the current render",
    )
    composition_template: str = Field(
        _WORKFLOW_COVER_DEFAULTS["composition_template"],
        description="Cover composition template id",
    )

    @field_validator("text_layout")
    @classmethod
    def validate_text_layout(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        return normalize_cover_text_layout(value)


class ProjectCoverApplyTaskRequest(ProjectCoverPreviewRequest):
    source_video_path: Optional[str] = Field(None, description="Optional explicit source video path")
    manual_title_text: str = Field(
        "",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="User-entered cover title override",
    )
    binding_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Project-scoped binding overrides; generated_title is cleared for batch snapshots",
    )
    render_title_text: str = Field(
        "",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="Effective title text used by the last cover render",
    )

    @field_validator("binding_overrides")
    @classmethod
    def validate_binding_overrides(cls, value: dict[str, str]) -> dict[str, str]:
        unknown = set(value) - {"generated_title"}
        if unknown:
            raise ValueError(f"Unsupported cover binding override: {sorted(unknown)[0]}")
        title = str(value.get("generated_title") or "")
        if len(title) > 500:
            raise ValueError("generated_title binding override is too long")
        return {"generated_title": title} if title else {}


class ProjectCoverAssetResponse(BaseModel):
    success: bool
    message: str
    path: str = Field(..., description="Saved project asset path on disk")
    url: str = Field(..., description="Asset fetch URL")
    asset_version: str = Field(
        default="",
        max_length=64,
        description="Content hash used to invalidate previews and rendered results",
    )
