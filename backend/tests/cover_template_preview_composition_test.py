import asyncio

from fastapi import HTTPException
from starlette.requests import Request

from app.api.routers import cover_templates as router_module
from app.api.schemas.cover_templates import CoverTemplatePreviewCompositionRequest


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def test_cover_template_preview_endpoint_builds_the_shared_hyperframes_composition(monkeypatch):
    captured = {}

    def fake_build(**kwargs):
        captured.update(kwargs)
        return {
            "html": "<html>cover preview</html>",
            "width": kwargs["width"],
            "height": kwargs["height"],
            "composition_template": kwargs["style_config"]["composition_template"],
        }

    monkeypatch.setattr(router_module, "get_current_user_id", lambda request: "user-1")
    monkeypatch.setattr(router_module.CoverService, "build_cover_composition_html_from_dimensions", staticmethod(fake_build))
    monkeypatch.setattr(router_module.CoverService, "resolve_cover_font_file_url", staticmethod(lambda font: f"/fonts/{font}.ttf"))

    payload = CoverTemplatePreviewCompositionRequest(
        style={"font": "TestFont", "font_size": 88, "position_x": 40},
        text_layout={
            "schema_version": 2,
            "canvas": {"image_blur_strength": 7},
            "layers": [
                {
                    "id": "main-title",
                    "name": "主标题",
                    "role": "primary",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "binding", "key": "generated_title"},
                    "style": {"font": "LayerFont", "font_size": 90},
                },
                {
                    "id": "badge",
                    "name": "角标",
                    "role": "free",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "literal", "text": "新品"},
                    "style": {"font": "BadgeFont", "font_size": 32},
                },
            ],
        },
        title_text="真实封面标题",
        base_image_url="/api/cover-templates/template-1/cover-image",
        composition_template="launch-lockup",
        width=720,
        height=1280,
    )
    result = asyncio.run(router_module.build_cover_template_preview_composition(payload, _request()))

    assert result.html == "<html>cover preview</html>"
    assert (result.width, result.height) == (720, 1280)
    assert captured["base_image_url"] == "/api/cover-templates/template-1/cover-image"
    assert captured["title_text"] == "真实封面标题"
    assert captured["style_config"]["font_name"] == "TestFont"
    assert captured["style_config"]["position_x"] == 40
    assert captured["style_config"]["composition_template"] == "launch-lockup"
    assert captured["font_url"] == "/fonts/TestFont.ttf"
    assert captured["text_layout"]["layers"][0]["style"]["font"] == "LayerFont"
    assert captured["text_layout"]["layers"][1]["content"]["text"] == "新品"


def test_cover_template_preview_rejects_external_images():
    payload = CoverTemplatePreviewCompositionRequest(
        base_image_url="https://untrusted.example/image.png",
    )
    try:
        asyncio.run(router_module.build_cover_template_preview_composition(payload, _request()))
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("external preview image should be rejected")
