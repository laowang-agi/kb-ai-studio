from pathlib import Path

import cv2
import numpy as np
from fontTools import subset

from app.services import cover_service as cover_service_module
from app.services.cover_service import CoverService
from app.services.hyperframes_font_subset import COVER_FONT_PUNCTUATION_SAFETY_TEXT


FONT_PATH = Path(__file__).resolve().parents[1] / "libs" / "assets" / "font" / "arial.ttf"


def _write_base_image(path: Path) -> None:
    image = np.zeros((128, 72, 3), dtype=np.uint8)
    assert cv2.imwrite(str(path), image)


def _render_with_captured_payload(tmp_path, monkeypatch, *, fail_subset: bool = False):
    data_dir = tmp_path / "data"
    base_path = tmp_path / "base.png"
    output_path = tmp_path / "rendered.png"
    _write_base_image(base_path)
    captured_payload = {}

    monkeypatch.setattr(cover_service_module, "get_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        cover_service_module.SubtitleGenerator,
        "find_font_file",
        lambda font_name: str(FONT_PATH),
    )
    monkeypatch.setattr(
        cover_service_module.SubtitleGenerator,
        "resolve_font_display_name",
        lambda font_name: "Arial",
    )
    if fail_subset:
        monkeypatch.setattr(
            subset,
            "load_font",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("bad font table")),
        )

    def fake_render(payload):
        captured_payload.update(payload)
        Path(payload["outputPath"]).write_bytes(b"rendered")
        return {"outputPath": payload["outputPath"]}

    monkeypatch.setattr(cover_service_module, "render_cover_snapshot", fake_render)

    CoverService._render_cover_preview_hyperframes(
        base_cover_path=str(base_path),
        output_path=output_path,
        title_text="智能口播测试123",
        overlay_text=True,
        image_blur_strength=0,
        style_config={"font_name": "arial", "composition_template": "classic-title"},
    )
    return captured_payload, output_path


def test_cover_payload_uses_shared_woff2_subset_with_title_and_safety_chars(tmp_path, monkeypatch):
    captured_payload, output_path = _render_with_captured_payload(tmp_path, monkeypatch)

    subset_path = Path(captured_payload["fontPath"])
    assert output_path.is_file()
    assert subset_path.is_file()
    assert subset_path.suffix == ".woff2"
    assert subset_path.parent == (tmp_path / "data" / "cache" / "hyperframes_font_subsets").resolve()

    # A title-only call must produce the same cache entry as an explicit call
    # using the product's cover punctuation safety set.
    expected_paths, expected_metrics = cover_service_module.build_hyperframes_font_subsets(
        data_dir=tmp_path / "data",
        role_fonts={"cover": {"path": str(FONT_PATH.resolve())}},
        role_texts={"cover": "智能口播测试123" + COVER_FONT_PUNCTUATION_SAFETY_TEXT},
    )
    assert captured_payload["fontPath"] == expected_paths["cover"]
    assert expected_metrics[0]["cache_hit"] is True


def test_cover_subset_failure_falls_back_to_full_font_without_failing_render(
    tmp_path,
    monkeypatch,
    caplog,
):
    captured_payload, output_path = _render_with_captured_payload(
        tmp_path,
        monkeypatch,
        fail_subset=True,
    )

    assert output_path.is_file()
    assert captured_payload["fontPath"] == str(FONT_PATH.resolve())
    assert "bad font table" in caplog.text
    assert "fallback_full_font=True" in caplog.text


def test_multilayer_same_font_unions_all_layer_characters_into_one_subset(
    tmp_path,
    monkeypatch,
):
    data_dir = tmp_path / "data"
    base_path = tmp_path / "base.png"
    output_path = tmp_path / "rendered.png"
    _write_base_image(base_path)
    captured_payload = {}
    subset_calls = []
    real_subset_builder = cover_service_module.build_hyperframes_font_subsets

    monkeypatch.setattr(cover_service_module, "get_data_dir", lambda: data_dir)
    monkeypatch.setattr(
        cover_service_module.SubtitleGenerator,
        "find_font_file",
        lambda _font_name: str(FONT_PATH),
    )
    monkeypatch.setattr(
        cover_service_module.SubtitleGenerator,
        "resolve_font_display_name",
        lambda _font_name: "Arial",
    )

    def spy_subset_builder(**kwargs):
        subset_calls.append(kwargs)
        return real_subset_builder(**kwargs)

    def fake_render(payload):
        captured_payload.update(payload)
        Path(payload["outputPath"]).write_bytes(b"rendered")
        return {"outputPath": payload["outputPath"]}

    monkeypatch.setattr(cover_service_module, "build_hyperframes_font_subsets", spy_subset_builder)
    monkeypatch.setattr(cover_service_module, "render_cover_snapshot", fake_render)

    layout = {
        "schema_version": 2,
        "canvas": {"image_blur_strength": 0},
        "layers": [
            {
                "id": "main-title",
                "name": "主标题",
                "role": "primary",
                "visible": True,
                "locked": False,
                "content": {"type": "binding", "key": "generated_title"},
                "style": {"font": "Font-A", "font_size": 66},
            },
            {
                "id": "badge",
                "name": "角标",
                "role": "free",
                "visible": True,
                "locked": False,
                "content": {"type": "literal", "text": "固定角标乙"},
                "style": {"font": "Font-A", "font_size": 30},
            },
        ],
    }
    CoverService._render_cover_preview_hyperframes(
        base_cover_path=str(base_path),
        output_path=output_path,
        title_text="自动主标题甲",
        overlay_text=True,
        image_blur_strength=0,
        style_config={"font_name": "Font-A", "composition_template": "classic-title"},
        text_layout=layout,
    )

    assert len(subset_calls) == 1
    assert set(subset_calls[0]["role_fonts"]) == {"cover:main-title", "cover:badge"}
    assert "自动主标题甲" in subset_calls[0]["role_texts"]["cover:main-title"]
    assert "固定角标乙" in subset_calls[0]["role_texts"]["cover:badge"]
    layer_paths = {layer["fontPath"] for layer in captured_payload["textLayers"]}
    assert len(layer_paths) == 1
    assert next(iter(layer_paths)).endswith(".woff2")


def test_blur_only_layout_still_uses_renderer_when_no_text_is_visible(
    tmp_path,
    monkeypatch,
):
    base_path = tmp_path / "base.png"
    output_path = tmp_path / "blurred.png"
    _write_base_image(base_path)
    captured_payload = {}

    def fake_render(payload):
        captured_payload.update(payload)
        Path(payload["outputPath"]).write_bytes(b"blurred")
        return {"outputPath": payload["outputPath"]}

    monkeypatch.setattr(cover_service_module, "render_cover_snapshot", fake_render)
    CoverService._render_cover_preview_hyperframes(
        base_cover_path=str(base_path),
        output_path=output_path,
        title_text="",
        overlay_text=True,
        image_blur_strength=20,
        style_config={"font_name": "arial", "composition_template": "classic-title"},
        text_layout={
            "schema_version": 2,
            "canvas": {"image_blur_strength": 20},
            "layers": [],
        },
    )

    assert output_path.read_bytes() == b"blurred"
    assert captured_payload["imageBlurStrength"] == 20
    assert captured_payload["textLayers"] == []


def test_hidden_or_empty_layers_do_not_trigger_font_lookup_or_subsetting(
    tmp_path,
    monkeypatch,
):
    base_path = tmp_path / "base.png"
    output_path = tmp_path / "rendered.png"
    _write_base_image(base_path)
    find_calls: list[str] = []
    subset_calls: list[dict] = []
    captured_payload = {}

    def find_font(font_name):
        find_calls.append(font_name)
        return str(FONT_PATH)

    def fake_subset(**kwargs):
        subset_calls.append(kwargs)
        return (
            {role: str(FONT_PATH.resolve()) for role in kwargs["role_fonts"]},
            [],
        )

    def fake_render(payload):
        captured_payload.update(payload)
        Path(payload["outputPath"]).write_bytes(b"rendered")
        return {"outputPath": payload["outputPath"]}

    monkeypatch.setattr(cover_service_module.SubtitleGenerator, "find_font_file", find_font)
    monkeypatch.setattr(
        cover_service_module.SubtitleGenerator,
        "resolve_font_display_name",
        lambda font_name: font_name,
    )
    monkeypatch.setattr(cover_service_module, "build_hyperframes_font_subsets", fake_subset)
    monkeypatch.setattr(cover_service_module, "render_cover_snapshot", fake_render)
    CoverService._render_cover_preview_hyperframes(
        base_cover_path=str(base_path),
        output_path=output_path,
        title_text="",
        overlay_text=True,
        image_blur_strength=0,
        style_config={"font_name": "VisibleFont", "composition_template": "classic-title"},
        text_layout={
            "schema_version": 2,
            "canvas": {"image_blur_strength": 0},
            "layers": [
                {
                    "id": "visible",
                    "name": "可见文字",
                    "role": "free",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "literal", "text": "需要字体"},
                    "style": {"font": "VisibleFont"},
                },
                {
                    "id": "hidden",
                    "name": "隐藏文字",
                    "role": "free",
                    "visible": False,
                    "locked": False,
                    "content": {"type": "literal", "text": "不应处理"},
                    "style": {"font": "HiddenFont"},
                },
                {
                    "id": "empty",
                    "name": "空文字",
                    "role": "free",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "literal", "text": ""},
                    "style": {"font": "EmptyFont"},
                },
            ],
        },
    )

    assert find_calls == ["VisibleFont"]
    assert len(subset_calls) == 1
    assert set(subset_calls[0]["role_fonts"]) == {"cover:visible"}
    layers_by_id = {layer["id"]: layer for layer in captured_payload["textLayers"]}
    assert "fontPath" in layers_by_id["visible"]
    assert "fontPath" not in layers_by_id["hidden"]
    assert "fontPath" not in layers_by_id["empty"]
