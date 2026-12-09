"""Subtitle request and response schemas."""

from copy import deepcopy
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.services.workflow_defaults import get_workflow_step_defaults


_SUBTITLE_STYLE_DEFAULTS = get_workflow_step_defaults()["step5_subtitle"]["style"]


def _subtitle_style_default(field_name: str) -> Any:
    return deepcopy(_SUBTITLE_STYLE_DEFAULTS[field_name])


DEFAULT_SUBTITLE_FONT_FAMILY = str(_subtitle_style_default("font_name"))


class SubtitleStyle(BaseModel):
    font_name: str = Field(DEFAULT_SUBTITLE_FONT_FAMILY, description="Font family.")
    font_size: int = Field(_subtitle_style_default("font_size"), description="Font size.")
    margin_bottom: int = Field(
        _subtitle_style_default("margin_bottom"),
        description="Bottom margin in px.",
    )
    margin_lr: int = Field(
        _subtitle_style_default("margin_lr"),
        description="Left and right margin in px.",
    )
    font_color: str = Field(
        _subtitle_style_default("font_color"),
        description="Primary font color.",
    )
    stroke_color: str = Field(
        _subtitle_style_default("stroke_color"),
        description="Outline color.",
    )
    stroke_width: float = Field(
        _subtitle_style_default("stroke_width"),
        description="Outline width.",
    )
    italic: bool = Field(_subtitle_style_default("italic"), description="Italic switch.")
    bold: bool = Field(_subtitle_style_default("bold"), description="Bold switch.")
    underline: bool = Field(_subtitle_style_default("underline"), description="Underline switch.")
    keyword_enable: bool = Field(
        _subtitle_style_default("keyword_enable"),
        description="Enable keyword highlighting.",
    )
    keywords: List[str] = Field(
        default_factory=lambda: _subtitle_style_default("keywords"),
        description="Highlight keywords.",
    )
    shadow_color: str = Field(
        _subtitle_style_default("shadow_color"),
        description="Shadow color.",
    )
    shadow_alpha: int = Field(
        _subtitle_style_default("shadow_alpha"),
        description="Shadow alpha 0-100.",
    )
    shadow_depth: float = Field(
        _subtitle_style_default("shadow_depth"),
        description="Shadow distance.",
    )
    shadow_blur: float = Field(
        _subtitle_style_default("shadow_blur"),
        description="Shadow blur amount.",
    )
    shadow_angle: int = Field(
        _subtitle_style_default("shadow_angle"),
        description="Shadow angle.",
    )
    bg_opacity: int = Field(
        _subtitle_style_default("bg_opacity"),
        description="Background opacity 0-100.",
    )
    bg_color: str = Field(
        _subtitle_style_default("bg_color"),
        description="Background color.",
    )
    # Deprecated compatibility field. It shares the canonical background-padding
    # baseline instead of maintaining an independent default value.
    bg_padding: int = Field(
        _subtitle_style_default("title_bg_padding"),
        description="Background padding.",
    )
    bg_width_offset: int = Field(
        _subtitle_style_default("bg_width_offset"),
        description="Background horizontal padding / width offset.",
    )
    bg_height_offset: int = Field(
        _subtitle_style_default("bg_height_offset"),
        description="Background vertical padding / height offset.",
    )
    bg_radius: int = Field(
        _subtitle_style_default("bg_radius"),
        description="Background corner radius.",
    )
    align: str = Field(
        _subtitle_style_default("align"),
        description="Alignment: top-left/top-center/top-right/middle-left/middle-center/middle-right/bottom-left/bottom-center/bottom-right.",
    )
    position_x: int = Field(_subtitle_style_default("position_x"), description="X offset.")
    position_y: int = Field(_subtitle_style_default("position_y"), description="Y offset.")
    is_vertical: bool = Field(
        _subtitle_style_default("is_vertical"),
        description="Vertical layout.",
    )
    angle: int = Field(_subtitle_style_default("angle"), description="Rotation angle.")
    letter_spacing: int = Field(
        _subtitle_style_default("letter_spacing"),
        description="Letter spacing.",
    )
    line_spacing: float = Field(
        _subtitle_style_default("line_spacing"),
        description="Line spacing ratio.",
    )
    smart_wrap: bool = Field(
        _subtitle_style_default("smart_wrap"),
        description="Enable BudouX phrase-aware line wrapping.",
    )

    title_enable: bool = Field(
        _subtitle_style_default("title_enable"),
        description="Enable title style on first subtitle line.",
    )
    title_font_name: str = Field(
        _subtitle_style_default("title_font_name"),
        description="Title font family.",
    )
    title_font_size: int = Field(
        _subtitle_style_default("title_font_size"),
        description="Title font size.",
    )
    title_font_color: str = Field(
        _subtitle_style_default("title_font_color"),
        description="Title color.",
    )
    title_stroke_color: str = Field(
        _subtitle_style_default("title_stroke_color"),
        description="Title outline color.",
    )
    title_stroke_width: float = Field(
        _subtitle_style_default("title_stroke_width"),
        description="Title outline width.",
    )
    title_bold: bool = Field(
        _subtitle_style_default("title_bold"),
        description="Title bold switch.",
    )
    title_italic: bool = Field(
        _subtitle_style_default("title_italic"),
        description="Title italic switch.",
    )
    title_shadow_color: str = Field(
        _subtitle_style_default("title_shadow_color"),
        description="Title shadow color.",
    )
    title_shadow_alpha: int = Field(
        _subtitle_style_default("title_shadow_alpha"),
        description="Title shadow alpha.",
    )
    title_shadow_depth: float = Field(
        _subtitle_style_default("title_shadow_depth"),
        description="Title shadow distance.",
    )
    title_shadow_blur: float = Field(
        _subtitle_style_default("title_shadow_blur"),
        description="Title shadow blur.",
    )
    title_shadow_angle: int = Field(
        _subtitle_style_default("title_shadow_angle"),
        description="Title shadow angle.",
    )
    title_bg_opacity: int = Field(
        _subtitle_style_default("title_bg_opacity"),
        description="Title background opacity.",
    )
    title_bg_color: str = Field(
        _subtitle_style_default("title_bg_color"),
        description="Title background color.",
    )
    title_bg_padding: int = Field(
        _subtitle_style_default("title_bg_padding"),
        description="Title background padding.",
    )
    title_bg_width_offset: int = Field(
        _subtitle_style_default("title_bg_width_offset"),
        description="Title background horizontal padding / width offset.",
    )
    title_bg_height_offset: int = Field(
        _subtitle_style_default("title_bg_height_offset"),
        description="Title background vertical padding / height offset.",
    )
    title_bg_radius: int = Field(
        _subtitle_style_default("title_bg_radius"),
        description="Title background corner radius.",
    )
    title_align: str = Field(
        _subtitle_style_default("title_align"),
        description="Title alignment.",
    )
    title_position_x: int = Field(
        _subtitle_style_default("title_position_x"),
        description="Title X offset.",
    )
    title_position_y: int = Field(
        _subtitle_style_default("title_position_y"),
        description="Title Y offset.",
    )
    title_angle: int = Field(
        _subtitle_style_default("title_angle"),
        description="Title rotation angle.",
    )
    title_letter_spacing: int = Field(
        _subtitle_style_default("title_letter_spacing"),
        description="Title letter spacing.",
    )
    title_start_time: float = Field(
        _subtitle_style_default("title_start_time"),
        description="Title start time in seconds.",
    )
    title_duration: int = Field(
        _subtitle_style_default("title_duration"),
        description="Title duration in seconds.",
    )
    title_animation: str = Field(
        _subtitle_style_default("title_animation"),
        description="Title animation.",
    )
    title_is_vertical: bool = Field(
        _subtitle_style_default("title_is_vertical"),
        description="Title vertical layout.",
    )

    animation: str = Field(_subtitle_style_default("animation"), description="Subtitle animation.")
    highlight_scale: float = Field(
        _subtitle_style_default("highlight_scale"),
        description="Keyword highlight scale.",
    )

    keyword_font_name: Optional[str] = Field(
        _subtitle_style_default("keyword_font_name"),
        description="Keyword font family.",
    )
    keyword_font_size: Optional[int] = Field(
        _subtitle_style_default("keyword_font_size"),
        description="Keyword font size.",
    )
    keyword_font_color: Optional[str] = Field(
        _subtitle_style_default("keyword_font_color"),
        description="Keyword color.",
    )
    keyword_stroke_color: Optional[str] = Field(
        _subtitle_style_default("keyword_stroke_color"),
        description="Keyword outline color.",
    )
    keyword_stroke_width: Optional[float] = Field(
        _subtitle_style_default("keyword_stroke_width"),
        description="Keyword outline width.",
    )
    keyword_italic: bool = Field(
        _subtitle_style_default("keyword_italic"),
        description="Keyword italic switch.",
    )
    keyword_bold: bool = Field(
        _subtitle_style_default("keyword_bold"),
        description="Keyword bold switch.",
    )
    keyword_shadow_color: Optional[str] = Field(
        _subtitle_style_default("keyword_shadow_color"),
        description="Keyword shadow color.",
    )
    keyword_shadow_alpha: Optional[int] = Field(
        _subtitle_style_default("keyword_shadow_alpha"),
        description="Keyword shadow alpha.",
    )
    keyword_shadow_depth: Optional[float] = Field(
        _subtitle_style_default("keyword_shadow_depth"),
        description="Keyword shadow distance.",
    )
    keyword_shadow_blur: Optional[float] = Field(
        _subtitle_style_default("keyword_shadow_blur"),
        description="Keyword shadow blur.",
    )
    keyword_shadow_angle: Optional[int] = Field(
        _subtitle_style_default("keyword_shadow_angle"),
        description="Keyword shadow angle.",
    )
    keyword_bg_opacity: Optional[int] = Field(
        _subtitle_style_default("keyword_bg_opacity"),
        description="Keyword background opacity.",
    )
    keyword_bg_color: Optional[str] = Field(
        _subtitle_style_default("keyword_bg_color"),
        description="Keyword background color.",
    )
    keyword_bg_padding: Optional[int] = Field(
        _subtitle_style_default("keyword_bg_padding"),
        description="Keyword background padding.",
    )
    keyword_bg_width_offset: Optional[int] = Field(
        _subtitle_style_default("keyword_bg_width_offset"),
        description="Keyword background horizontal padding / width offset.",
    )
    keyword_bg_height_offset: Optional[int] = Field(
        _subtitle_style_default("keyword_bg_height_offset"),
        description="Keyword background vertical padding / height offset.",
    )
    keyword_bg_radius: Optional[int] = Field(
        _subtitle_style_default("keyword_bg_radius"),
        description="Keyword background corner radius.",
    )


class GenerateSubtitleRequest(BaseModel):
    video_path: str = Field("", description="Input video path.")
    source_generated_at: Optional[int] = Field(None, description="Generation timestamp of the source video.")
    language: str = Field("zh", description="Language code.")
    initial_prompt: Optional[str] = Field(None, description="Optional ASR prompt.")
    project_name: Optional[str] = Field(None, description="Project name for task mode.")
    step_key: Optional[str] = Field("step5_subtitle", description="Project step key.")


class GenerateSubtitleResponse(BaseModel):
    success: bool
    message: str
    srt_path: Optional[str] = None
    semantic_srt_path: Optional[str] = None
    display_srt_path: Optional[str] = None
    timeline_path: Optional[str] = None
    segments: Optional[List[Dict[str, Any]]] = None
    semantic_segments: Optional[List[Dict[str, Any]]] = None
    display_segments: Optional[List[Dict[str, Any]]] = None


class RenderSubtitleRequest(BaseModel):
    video_path: str = Field("", description="Input video path.")
    source_generated_at: Optional[int] = Field(None, description="Generation timestamp of the source video.")
    srt_path: Optional[str] = Field(None, description="Optional SRT path.")
    style: Optional[SubtitleStyle] = Field(None, description="Subtitle style.")
    project_name: Optional[str] = Field(None, description="Project name for task mode.")
    step_key: Optional[str] = Field("step5_subtitle", description="Project step key.")
    template_id: Optional[str] = Field(None, description="Subtitle template id.")
    title_text: Optional[str] = Field(None, description="Optional title text for future extension.")
    caption_overrides: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description="Per-word caption style overrides keyed by word id or group:word index.",
    )


class SubtitleCompositionResponse(BaseModel):
    success: bool = True
    html: str = ""
    width: int = 1080
    height: int = 1920
    fps: int = 30
    duration: float = 0.0


class GenerateSubtitleTaskResult(BaseModel):
    srt_path: str = ""
    semantic_srt_path: str = ""
    display_srt_path: str = ""
    timeline_path: str = ""
    segments: List[Dict[str, Any]] = Field(default_factory=list)
    semantic_segments: List[Dict[str, Any]] = Field(default_factory=list)
    display_segments: List[Dict[str, Any]] = Field(default_factory=list)
    source_video_path: str = ""
    source_generated_at: Optional[int] = None
    source_video_label: str = ""


class RenderSubtitleTaskResult(BaseModel):
    video_url: str = ""
    project_video_path: str = ""
    srt_path: str = ""
    keywords: List[str] = Field(default_factory=list)
    source_video_path: str = ""
    source_generated_at: Optional[int] = None
    source_video_label: str = ""
    render_engine: str = "hyperframes"
    render_elapsed_ms: int = 0
    render_metrics: Dict[str, Any] = Field(default_factory=dict)


class SubtitleSegmentsRequest(BaseModel):
    srt_path: str = Field(..., description="Relative or absolute SRT path.")


class SubtitleSegmentsResponse(BaseModel):
    srt_path: str = ""
    segments: List[Dict[str, Any]] = Field(default_factory=list)


class SubtitlePreset(BaseModel):
    name: str = Field(..., description="Preset name.")
    description: str = Field("", description="Preset description.")
    style: SubtitleStyle = Field(..., description="Style config.")


class SavePresetRequest(BaseModel):
    preset_id: str = Field(..., description="Preset id.")
    name: str = Field(..., description="Preset name.")
    description: str = Field("", description="Preset description.")
    style: SubtitleStyle = Field(..., description="Style config.")


class SavePresetResponse(BaseModel):
    success: bool
    message: str
    preset_id: Optional[str] = None


class DeletePresetResponse(BaseModel):
    success: bool
    message: str


class FontInfo(BaseModel):
    display_name: str = Field(..., description="Display font name.")
    file_name: str = Field(..., description="Stored font identifier.")
    family: Optional[str] = Field(None, description="Font family name used by CSS and UI display.")
    source: str = Field("project", description="Font source.")
    supports_cjk: bool = Field(False, description="Whether this family covers common CJK glyphs.")
    files: List[Dict[str, Any]] = Field(default_factory=list, description="Font files in this family.")


class FontListResponse(BaseModel):
    fonts: List[FontInfo]
    fallback_family: str = Field(DEFAULT_SUBTITLE_FONT_FAMILY, description="Default CJK fallback font family.")
