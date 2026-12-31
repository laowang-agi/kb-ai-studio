import asyncio
from pathlib import Path

from fastapi import HTTPException
from starlette.requests import Request

from app.api.routers import subtitle_templates as router_module
from app.api.schemas.subtitle import SubtitleStyle
from app.api.schemas.subtitle_templates import SubtitleTemplatePreviewCompositionRequest


def test_smart_wrap_style_defaults_on_and_allows_opt_out():
    assert SubtitleStyle().smart_wrap is True
    assert SubtitleStyle(smart_wrap=False).model_dump()["smart_wrap"] is False


def test_standard_preview_composition_uses_only_built_in_assets(tmp_path, monkeypatch):
    video_path = tmp_path / "baseline.mp4"
    srt_path = tmp_path / "baseline.srt"
    video_path.write_bytes(b"video")
    srt_path.write_text("subtitle", encoding="utf-8")
    monkeypatch.setattr(router_module, "_TEMPLATE_PREVIEW_VIDEO_PATH", video_path)
    monkeypatch.setattr(router_module, "_TEMPLATE_PREVIEW_SRT_PATH", srt_path)

    resolved = router_module._resolve_template_preview_composition_assets(
        "ignored-template-id",
        "standard",
        "user-1",
    )

    assert resolved == (video_path, srt_path)


def test_snapshot_preview_composition_resolves_user_owned_template_assets(monkeypatch):
    requested = []

    def fake_resolve(template_id: str, user_id: str, asset_field: str) -> Path:
        requested.append((template_id, user_id, asset_field))
        return Path(f"/{asset_field}")

    monkeypatch.setattr(router_module, "_resolve_template_preview_asset", fake_resolve)

    video_path, srt_path = router_module._resolve_template_preview_composition_assets(
        "template-1",
        "project_snapshot",
        "user-1",
    )

    assert video_path == Path("/previewVideoPath")
    assert srt_path == Path("/previewSrtPath")
    assert requested == [
        ("template-1", "user-1", "previewVideoPath"),
        ("template-1", "user-1", "previewSrtPath"),
    ]


def test_snapshot_preview_composition_requires_template_id():
    try:
        router_module._resolve_template_preview_composition_assets("", "project_snapshot", "user-1")
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("missing snapshot template id should be rejected")


def test_preview_composition_endpoint_builds_hyperframes_html(tmp_path, monkeypatch):
    video_path = tmp_path / "preview.mp4"
    srt_path = tmp_path / "preview.srt"
    captured = {}

    class FakeSubtitleService:
        def build_hyperframes_caption_preview(self, **kwargs):
            captured.update(kwargs)
            return {
                "success": True,
                "html": "<html>preview</html>",
                "width": 1080,
                "height": 1920,
                "fps": 30,
                "duration": 4.0,
            }

    monkeypatch.setattr(router_module, "get_current_user_id", lambda request: "user-1")
    monkeypatch.setattr(
        router_module,
        "_resolve_template_preview_composition_assets",
        lambda template_id, preview_mode, user_id: (video_path, srt_path),
    )
    monkeypatch.setattr(router_module, "get_subtitle_service", lambda: FakeSubtitleService())

    payload = SubtitleTemplatePreviewCompositionRequest(
        preview_mode="standard",
        style={"font_name": "Test Font", "font_size": 72},
        title_text="Preview title",
    )
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
    result = asyncio.run(router_module.build_subtitle_template_preview_composition(payload, request))

    assert result.html == "<html>preview</html>"
    assert captured["video_path"] == video_path
    assert captured["srt_path"] == srt_path
    assert captured["style"]["font_name"] == "Test Font"
    assert captured["style"]["smart_wrap"] is True
    assert captured["title_text"] == "Preview title"


def test_standard_preview_assets_auto_seed_into_fresh_data_dir(tmp_path, monkeypatch):
    from app.api.routers import subtitle as subtitle_router

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))

    video_path, cover_path, srt_path = router_module.ensure_standard_subtitle_preview_assets()
    assert video_path.name == "greenscreen_demo_9x16.mp4"
    assert video_path.is_file()
    assert cover_path.is_file()
    assert srt_path.is_file()

    resolved_srt = subtitle_router._resolve_existing_srt_path(
        "media/generated/subtitle_templates/__system__/greenscreen_demo_9x16.srt"
    )
    assert resolved_srt == srt_path
    subtitle_router._assert_user_readable_srt_path(resolved_srt, "isolated-test-user")
