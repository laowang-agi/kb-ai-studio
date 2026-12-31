from __future__ import annotations

from app.api.schemas.cover_schemas import ProjectCoverPreviewRequest
from app.api.schemas.subtitle import SubtitleStyle
from app.services.cover_template_service import DEFAULT_COMPOSITION_TEMPLATE
from app.services.cover_text_layout import DEFAULT_COVER_STYLE
from app.services.workflow_defaults import (
    WORKFLOW_DEFAULTS_PATH,
    WORKFLOW_DEFAULTS_VERSION,
    get_workflow_defaults_document,
    get_workflow_step_defaults,
)


EXPECTED_STEP_KEYS = (
    "step1_copywriting",
    "step2_tts",
    "step3_metahuman",
    "step4_smart_edit",
    "step5_subtitle",
    "step6_bgm",
    "step7_cover",
    "step8_publish",
)


def test_canonical_defaults_document_is_versioned_and_caller_owned() -> None:
    document = get_workflow_defaults_document()

    assert document["defaults_version"] == WORKFLOW_DEFAULTS_VERSION == 2
    assert tuple(document["steps"]) == EXPECTED_STEP_KEYS
    assert WORKFLOW_DEFAULTS_PATH.name == "workflow_step_defaults.v2.json"
    assert WORKFLOW_DEFAULTS_PATH.parts[-3:] == (
        "app",
        "config",
        "workflow_step_defaults.v2.json",
    )

    document["steps"]["step3_metahuman"]["batch_size"] = 999
    assert get_workflow_defaults_document()["steps"]["step3_metahuman"]["batch_size"] == 8


def test_canonical_defaults_match_visible_v2_and_metahuman_initial_values() -> None:
    defaults = get_workflow_step_defaults()

    assert defaults["step2_tts"] == {
        "engine": "cosyvoice3",
        "voice_id": "",
        "voice_name": "",
        "speaking_speed": 1,
        "volume": 1,
        "emotion_control_mode": "same_as_voice",
        "emotion_alpha": 0.5,
        "emotion_reference_id": "",
        "emotion_vector": [0, 0, 0, 0, 0, 0, 0, 0],
        "prompt_text": "",
        "v3_mode": "zero_shot",
        "v3_language": "",
        "instruct_text": "",
        "dialect": "",
    }
    assert defaults["step3_metahuman"] == {
        "mode": "single",
        "digital_human_id": "",
        "digital_human_name": "",
        "video_group_name": "",
        "cut_tempo": "knowledge",
        "enable_gfpgan": False,
        "enable_motion": False,
        "random_trim": False,
        "pingpong_loop": False,
        "batch_size": 8,
        "paste_method": "direct",
    }


def test_canonical_subtitle_and_cover_styles_define_every_visible_field() -> None:
    defaults = get_workflow_step_defaults()
    subtitle = defaults["step5_subtitle"]
    cover = defaults["step7_cover"]

    assert set(subtitle) == {"skip_subtitle", "template_id", "style", "caption_overrides"}
    assert subtitle["style"] == {
        "font_name": "Alibaba PuHuiTi 3.0",
        "font_size": 60,
        "margin_bottom": 15,
        "margin_lr": 0,
        "font_color": "#ffffff",
        "stroke_color": "#000000",
        "stroke_width": 3,
        "italic": False,
        "bold": True,
        "underline": False,
        "keyword_enable": False,
        "keywords": [],
        "shadow_color": "#000000",
        "shadow_alpha": 100,
        "shadow_depth": 4,
        "shadow_blur": 0,
        "shadow_angle": 315,
        "bg_opacity": 0,
        "bg_color": "#000000",
        "bg_width_offset": 0,
        "bg_height_offset": 0,
        "bg_radius": 12,
        "align": "bottom-center",
        "angle": 0,
        "letter_spacing": 3,
        "line_spacing": 1.45,
        "smart_wrap": True,
        "animation": "none",
        "highlight_scale": 1,
        "position_x": 0,
        "position_y": 860,
        "is_vertical": False,
        "title_enable": False,
        "title_font_name": "Alibaba PuHuiTi 3.0",
        "title_font_size": 90,
        "title_font_color": "#FFFF00",
        "title_stroke_color": "#000000",
        "title_stroke_width": 3,
        "title_bold": True,
        "title_italic": False,
        "title_shadow_color": "#000000",
        "title_shadow_alpha": 100,
        "title_shadow_depth": 4,
        "title_shadow_blur": 0,
        "title_shadow_angle": 315,
        "title_bg_opacity": 0,
        "title_bg_color": "#000000",
        "title_bg_padding": 10,
        "title_bg_width_offset": 0,
        "title_bg_height_offset": 0,
        "title_bg_radius": 12,
        "title_align": "top-center",
        "title_position_x": 0,
        "title_position_y": -740,
        "title_angle": 0,
        "title_letter_spacing": 0,
        "title_start_time": 0,
        "title_duration": 5,
        "title_animation": "none",
        "title_is_vertical": False,
        "keyword_font_name": "Alibaba PuHuiTi 3.0",
        "keyword_font_size": 70,
        "keyword_font_color": "#facc15",
        "keyword_stroke_color": "#000000",
        "keyword_stroke_width": 3,
        "keyword_bold": True,
        "keyword_italic": False,
        "keyword_shadow_color": "#000000",
        "keyword_shadow_alpha": 100,
        "keyword_shadow_depth": 4,
        "keyword_shadow_blur": 0,
        "keyword_shadow_angle": 315,
        "keyword_bg_opacity": 0,
        "keyword_bg_color": "#000000",
        "keyword_bg_padding": 10,
        "keyword_bg_width_offset": 0,
        "keyword_bg_height_offset": 0,
        "keyword_bg_radius": 12,
    }
    assert cover == {
        "cover_enabled": True,
        "source_mode": "clean_first_frame",
        "custom_cover_path": "",
        "custom_cover_asset_version": "",
        "custom_cover_mode": "image_only",
        "style": {
            "image_blur_strength": 0,
            "font": "arial",
            "font_size": 50,
            "bottom_margin": 960,
            "left_margin": 0,
            "align": "middle-center",
            "angle": 0,
            "letter_spacing": 3,
            "is_vertical": False,
            "position_x": 0,
            "position_y": 0,
            "font_color": "#ffd200",
            "stroke_color": "#000000",
            "stroke_width": 2,
            "shadow_color": "#000000",
            "shadow_alpha": 100,
            "shadow_depth": 4,
            "shadow_blur": 0,
            "shadow_angle": 315,
            "bg_opacity": 0,
            "bg_color": "#000000",
            "bg_width_offset": 0,
            "bg_height_offset": 0,
            "bg_radius": 12,
            "italic": False,
            "bold": True,
        },
        "template_id": "",
        "composition_template": "classic-title",
    }


def test_cover_service_and_request_schema_defaults_follow_canonical_fields() -> None:
    cover_defaults = get_workflow_step_defaults()["step7_cover"]
    expected_request = {
        "cover_enabled": cover_defaults["cover_enabled"],
        "source_mode": cover_defaults["source_mode"],
        "custom_cover_path": cover_defaults["custom_cover_path"],
        "custom_cover_asset_version": cover_defaults["custom_cover_asset_version"],
        "custom_cover_mode": cover_defaults["custom_cover_mode"],
        **cover_defaults["style"],
        "template_id": cover_defaults["template_id"],
        "composition_template": cover_defaults["composition_template"],
    }

    request_defaults = ProjectCoverPreviewRequest().model_dump()
    assert request_defaults.pop("title_text") == ""
    assert request_defaults.pop("text_layout") is None
    assert request_defaults == expected_request
    assert DEFAULT_COVER_STYLE == cover_defaults["style"]
    assert DEFAULT_COMPOSITION_TEMPLATE == cover_defaults["composition_template"]
    assert request_defaults["shadow_alpha"] == cover_defaults["style"]["shadow_alpha"]
    assert request_defaults["bottom_margin"] == cover_defaults["style"]["bottom_margin"]

    explicit = ProjectCoverPreviewRequest(
        shadow_alpha=7,
        bottom_margin=321,
        custom_cover_path=None,
    )
    assert explicit.shadow_alpha == 7
    assert explicit.bottom_margin == 321
    assert explicit.custom_cover_path is None


def test_subtitle_schema_defaults_follow_every_canonical_style_field() -> None:
    canonical_style = get_workflow_step_defaults()["step5_subtitle"]["style"]
    schema_defaults = SubtitleStyle().model_dump()

    # ``bg_padding`` is a deprecated request-only compatibility field. Its
    # omitted value shares the canonical background-padding baseline.
    assert schema_defaults.pop("bg_padding") == canonical_style["title_bg_padding"]
    assert schema_defaults == canonical_style
    assert schema_defaults["shadow_alpha"] == canonical_style["shadow_alpha"]
    assert schema_defaults["margin_bottom"] == canonical_style["margin_bottom"]

    explicit = SubtitleStyle(
        margin_bottom=432,
        shadow_alpha=17,
        keyword_font_color="#123456",
        bg_padding=29,
    )
    assert explicit.margin_bottom == 432
    assert explicit.shadow_alpha == 17
    assert explicit.keyword_font_color == "#123456"
    assert explicit.bg_padding == 29
