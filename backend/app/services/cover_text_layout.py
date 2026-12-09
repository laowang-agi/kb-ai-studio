"""Canonical multi-layer cover text layout helpers.

The layout intentionally keeps background blur on ``canvas`` and text rendering
properties on each layer.  Legacy ``style`` remains a compatibility projection
and is always derived from the primary layer for v2 layouts.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.services.workflow_defaults import get_workflow_step_defaults


COVER_TEXT_LAYOUT_VERSION = 2
MAX_COVER_TEXT_LAYERS = 20
MAX_COVER_TEXT_LAYER_LENGTH = 500
MAX_COVER_TEXT_TOTAL_LENGTH = 4000
PRIMARY_COVER_TEXT_LAYER_ID = "main-title"
MIN_COVER_TEMPLATE_FONT_SIZE = 12
_GLOBAL_STYLE_KEYS = frozenset({"image_blur_strength"})
DEFAULT_COVER_STYLE: dict[str, Any] = dict(
    get_workflow_step_defaults()["step7_cover"]["style"]
)

StyleNormalizer = Callable[[Any], dict[str, Any]]


class CoverTextLayoutValidationError(ValueError):
    """Raised when a cover text layout cannot be normalized safely."""


def normalize_cover_style(style: Any) -> dict[str, Any]:
    """Normalize legacy/layer style using the workflow defaults as one source."""

    normalized = dict(DEFAULT_COVER_STYLE)
    if isinstance(style, Mapping):
        for key, value in style.items():
            if key in normalized:
                normalized[key] = value
    for key in (
        "image_blur_strength",
        "font_size",
        "bottom_margin",
        "left_margin",
        "angle",
        "letter_spacing",
        "position_x",
        "position_y",
        "stroke_width",
        "shadow_alpha",
        "shadow_depth",
        "shadow_blur",
        "shadow_angle",
        "bg_opacity",
        "bg_width_offset",
        "bg_height_offset",
        "bg_radius",
    ):
        normalized[key] = int(float(normalized.get(key) or 0))
    for key in ("is_vertical", "italic", "bold"):
        normalized[key] = bool(normalized.get(key))
    # Preserve historical single-title/template pixels.  The legacy writer
    # accepted integer values outside today's editor sliders, so silently
    # clamping old rows during their in-memory v2 upgrade would alter output.
    # New UI input is constrained at the editor boundary; backend normalization
    # keeps the old numeric contract and only retains the longstanding font
    # size floor.
    normalized["font_size"] = max(
        MIN_COVER_TEMPLATE_FONT_SIZE,
        int(normalized.get("font_size") or DEFAULT_COVER_STYLE["font_size"]),
    )

    return normalized


def _normalize_style(style: Any, style_normalizer: StyleNormalizer) -> dict[str, Any]:
    try:
        normalized = style_normalizer(dict(style) if isinstance(style, Mapping) else {})
    except (TypeError, ValueError, OverflowError) as exc:
        raise CoverTextLayoutValidationError(f"Invalid cover text layer style: {exc}") from exc
    if not isinstance(normalized, dict):
        raise CoverTextLayoutValidationError("Cover style normalizer must return an object")
    return normalized


def _layer_style(style: Any, style_normalizer: StyleNormalizer) -> dict[str, Any]:
    normalized = _normalize_style(style, style_normalizer)
    return {key: value for key, value in normalized.items() if key not in _GLOBAL_STYLE_KEYS}


def _normalize_blur(value: Any, style_normalizer: StyleNormalizer) -> int:
    # Reuse the existing backend style normalizer (and therefore its single
    # workflow-default source) instead of defining another default or range.
    normalized = _normalize_style({"image_blur_strength": value}, style_normalizer)
    return int(normalized.get("image_blur_strength") or 0)


def build_legacy_cover_text_layout(
    legacy_style: Any,
    preview_title_text: Any,
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> dict[str, Any]:
    """Upgrade the legacy single-title fields in memory without touching storage."""

    normalized_style = _normalize_style(legacy_style, style_normalizer)
    blur = int(normalized_style.get("image_blur_strength") or 0)
    layer_style = {
        key: value for key, value in normalized_style.items() if key not in _GLOBAL_STYLE_KEYS
    }
    return {
        "schema_version": COVER_TEXT_LAYOUT_VERSION,
        "canvas": {"image_blur_strength": blur},
        "layers": [
            {
                "id": PRIMARY_COVER_TEXT_LAYER_ID,
                "name": "主标题",
                "role": "primary",
                "visible": True,
                "locked": False,
                "content": {"type": "binding", "key": "generated_title"},
                "style": layer_style,
            }
        ],
    }


def normalize_cover_text_layout(
    value: Any,
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> dict[str, Any]:
    """Validate and normalize a v2 layout into its canonical JSON shape."""

    if not isinstance(value, Mapping):
        raise CoverTextLayoutValidationError("textLayout must be an object")
    unknown_layout_fields = set(value) - {"schema_version", "canvas", "layers"}
    if unknown_layout_fields:
        raise CoverTextLayoutValidationError(
            f"Unknown textLayout field: {sorted(unknown_layout_fields)[0]}"
        )
    schema_version = value.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise CoverTextLayoutValidationError("textLayout.schema_version must be 2")
    if schema_version != COVER_TEXT_LAYOUT_VERSION:
        raise CoverTextLayoutValidationError(
            f"Unsupported text layout version: {schema_version}; expected {COVER_TEXT_LAYOUT_VERSION}"
        )

    canvas = value.get("canvas")
    if not isinstance(canvas, Mapping):
        raise CoverTextLayoutValidationError("textLayout.canvas must be an object")
    unknown_canvas_fields = set(canvas) - {"image_blur_strength"}
    if unknown_canvas_fields:
        raise CoverTextLayoutValidationError(
            f"Unknown textLayout.canvas field: {sorted(unknown_canvas_fields)[0]}"
        )
    blur = _normalize_blur(canvas.get("image_blur_strength"), style_normalizer)

    raw_layers = value.get("layers")
    if not isinstance(raw_layers, list):
        raise CoverTextLayoutValidationError("textLayout.layers must be an array")
    if len(raw_layers) > MAX_COVER_TEXT_LAYERS:
        raise CoverTextLayoutValidationError(
            f"textLayout.layers cannot contain more than {MAX_COVER_TEXT_LAYERS} layers"
        )

    layers: list[dict[str, Any]] = []
    ids: set[str] = set()
    primary_count = 0
    total_literal_length = 0
    for index, raw_layer in enumerate(raw_layers):
        path = f"textLayout.layers[{index}]"
        if not isinstance(raw_layer, Mapping):
            raise CoverTextLayoutValidationError(f"{path} must be an object")
        unknown_layer_fields = set(raw_layer) - {
            "id",
            "name",
            "role",
            "visible",
            "locked",
            "content",
            "style",
        }
        if unknown_layer_fields:
            raise CoverTextLayoutValidationError(
                f"Unknown {path} field: {sorted(unknown_layer_fields)[0]}"
            )

        layer_id = str(raw_layer.get("id") or "").strip()
        if not layer_id:
            raise CoverTextLayoutValidationError(f"{path}.id cannot be empty")
        if len(layer_id) > 128:
            raise CoverTextLayoutValidationError(f"{path}.id is too long")
        if layer_id in ids:
            raise CoverTextLayoutValidationError(f"Duplicate cover text layer id: {layer_id}")
        ids.add(layer_id)

        name = str(raw_layer.get("name") or "").strip()
        if not name:
            raise CoverTextLayoutValidationError(f"{path}.name cannot be empty")
        if len(name) > 100:
            raise CoverTextLayoutValidationError(f"{path}.name is too long")

        role = str(raw_layer.get("role") or "").strip()
        if role not in {"primary", "free"}:
            raise CoverTextLayoutValidationError(f"{path}.role must be primary or free")
        if role == "primary":
            primary_count += 1
            if primary_count > 1:
                raise CoverTextLayoutValidationError("textLayout can contain at most one primary layer")

        content = raw_layer.get("content")
        if not isinstance(content, Mapping):
            raise CoverTextLayoutValidationError(f"{path}.content must be an object")
        content_type = str(content.get("type") or "").strip()
        if content_type == "binding":
            unknown_content_fields = set(content) - {"type", "key"}
            if unknown_content_fields:
                raise CoverTextLayoutValidationError(
                    f"Unknown {path}.content field: {sorted(unknown_content_fields)[0]}"
                )
            if role != "primary" or str(content.get("key") or "") != "generated_title":
                raise CoverTextLayoutValidationError(
                    f"{path} binding content is only valid for the primary generated_title layer"
                )
            normalized_content = {"type": "binding", "key": "generated_title"}
        elif content_type == "literal":
            unknown_content_fields = set(content) - {"type", "text"}
            if unknown_content_fields:
                raise CoverTextLayoutValidationError(
                    f"Unknown {path}.content field: {sorted(unknown_content_fields)[0]}"
                )
            if role != "free":
                raise CoverTextLayoutValidationError(
                    f"{path} primary layer must bind to generated_title"
                )
            text = str(content.get("text") or "")
            if len(text) > MAX_COVER_TEXT_LAYER_LENGTH:
                raise CoverTextLayoutValidationError(f"{path}.content.text is too long")
            total_literal_length += len(text)
            if total_literal_length > MAX_COVER_TEXT_TOTAL_LENGTH:
                raise CoverTextLayoutValidationError(
                    f"textLayout literal text cannot exceed {MAX_COVER_TEXT_TOTAL_LENGTH} characters in total"
                )
            normalized_content = {"type": "literal", "text": text}
        else:
            raise CoverTextLayoutValidationError(
                f"{path}.content.type must be binding or literal"
            )

        style = raw_layer.get("style")
        if not isinstance(style, Mapping):
            raise CoverTextLayoutValidationError(f"{path}.style must be an object")
        for flag_name in ("visible", "locked"):
            if flag_name in raw_layer and not isinstance(raw_layer[flag_name], bool):
                raise CoverTextLayoutValidationError(f"{path}.{flag_name} must be a boolean")

        layers.append(
            {
                "id": layer_id,
                "name": name,
                "role": role,
                "visible": bool(raw_layer.get("visible", True)),
                "locked": bool(raw_layer.get("locked", False)),
                "content": normalized_content,
                "style": _layer_style(style, style_normalizer),
            }
        )

    return {
        "schema_version": COVER_TEXT_LAYOUT_VERSION,
        "canvas": {"image_blur_strength": blur},
        "layers": layers,
    }


def resolve_cover_text_layout(
    value: Any,
    legacy_style: Any,
    preview_title_text: Any,
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> dict[str, Any]:
    """Use a supplied v2 layout, otherwise upgrade legacy fields in memory."""

    if value is None:
        return build_legacy_cover_text_layout(
            legacy_style,
            preview_title_text,
            style_normalizer=style_normalizer,
        )
    return normalize_cover_text_layout(value, style_normalizer=style_normalizer)


def derive_legacy_cover_style(
    layout: Any,
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> dict[str, Any]:
    """Project the v2 layout to the legacy style from the primary layer only."""

    normalized_layout = normalize_cover_text_layout(layout, style_normalizer=style_normalizer)
    primary_style: dict[str, Any] = {}
    for layer in normalized_layout["layers"]:
        if layer["role"] == "primary":
            primary_style = layer["style"]
            break
    projected = _normalize_style(primary_style, style_normalizer)
    projected["image_blur_strength"] = normalized_layout["canvas"]["image_blur_strength"]
    return projected


def resolve_cover_text_layers(
    layout: Any,
    generated_title: Any,
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> list[dict[str, Any]]:
    """Resolve binding/literal content to render-ready layer ``text`` values."""

    normalized_layout = normalize_cover_text_layout(layout, style_normalizer=style_normalizer)
    title = str(generated_title or "")
    resolved: list[dict[str, Any]] = []
    for layer in normalized_layout["layers"]:
        content = layer["content"]
        text = title if content["type"] == "binding" else str(content.get("text") or "")
        resolved.append({**layer, "text": text})
    return resolved


def derive_legacy_cover_title(
    layout: Any,
    generated_title: Any,
    preview_title_text: Any = "",
    *,
    style_normalizer: StyleNormalizer = normalize_cover_style,
) -> str:
    """Project the primary binding to the legacy single-title value."""

    normalized_layout = normalize_cover_text_layout(layout, style_normalizer=style_normalizer)
    for layer in normalized_layout["layers"]:
        if layer["role"] != "primary":
            continue
        content = layer["content"]
        if content["type"] == "binding":
            return str(generated_title or preview_title_text or "")
        return str(content.get("text") or "")
    return ""
