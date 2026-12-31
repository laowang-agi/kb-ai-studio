from pathlib import Path

import pytest

from app.services.cover_service import CoverService


class _ProjectService:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir

    def get_output_dir(self, project_name, step_index, user_id=None):
        return self.output_dir

    def upsert_project_file(self, *args, **kwargs):
        raise AssertionError("A failed HyperFrames render must not register an output file")


def test_cover_preview_failure_propagates_and_removes_partial_output(tmp_path, monkeypatch):
    def fail_hyperframes(**kwargs):
        Path(kwargs["output_path"]).write_bytes(b"partial")
        raise RuntimeError("sidecar unavailable")

    monkeypatch.setattr(CoverService, "_resolve_base_cover_path", classmethod(lambda cls, *args: "base.jpg"))
    monkeypatch.setattr(CoverService, "_render_cover_preview_hyperframes", staticmethod(fail_hyperframes))

    with pytest.raises(RuntimeError, match="sidecar unavailable"):
        CoverService.generate_project_preview(
            "project",
            _ProjectService(tmp_path),
            title_text="title",
            cover_enabled=True,
            source_mode="clean_first_frame",
            custom_cover_path=None,
            custom_cover_mode="overlay_text",
            image_blur_strength=0,
            font="Test Font",
            font_size=80,
            bottom_margin=200,
            left_margin=0,
            align="center",
            angle=0,
            letter_spacing=0,
            is_vertical=False,
            position_x=0,
            position_y=0,
            font_color="#ffffff",
            stroke_color="#000000",
            stroke_width=2,
            shadow_color="#000000",
            shadow_alpha=100,
            shadow_depth=0,
            shadow_blur=0,
            shadow_angle=315,
            bg_opacity=0,
            bg_color="#000000",
            bg_width_offset=0,
            bg_height_offset=0,
            bg_radius=0,
            italic=False,
            bold=False,
        )

    assert not (tmp_path / CoverService.HF_PREVIEW_COVER_FILENAME).exists()
    assert not hasattr(CoverService, "_render_cover_preview_with_fallback")
    assert not hasattr(CoverService, "_render_cover_preview")
