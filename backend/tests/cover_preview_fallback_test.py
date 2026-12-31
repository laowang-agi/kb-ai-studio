from pathlib import Path

import pytest

from app.services.cover_service import CoverService


class _ProjectService:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir

    def get_output_dir(
        self,
        project_name: str,
        step_index: int,
        user_id: str | None = None,
    ) -> Path:
        assert project_name == "mobile-project"
        assert step_index == CoverService.PROJECT_STEP_INDEX
        assert user_id == "user-1"
        return self.output_dir


def test_project_cover_preview_prefers_the_interactive_preview(tmp_path: Path):
    service = _ProjectService(tmp_path)
    preview = tmp_path / CoverService.HF_PREVIEW_COVER_FILENAME
    final = tmp_path / CoverService.HF_FINAL_COVER_FILENAME
    preview.write_bytes(b"preview")
    final.write_bytes(b"final")

    assert CoverService.get_project_preview_path(
        "mobile-project",
        service,
        "user-1",
    ) == str(preview)


def test_project_cover_preview_falls_back_to_the_rendered_final_cover(tmp_path: Path):
    service = _ProjectService(tmp_path)
    final = tmp_path / CoverService.HF_FINAL_COVER_FILENAME
    final.write_bytes(b"final")

    assert CoverService.get_project_preview_path(
        "mobile-project",
        service,
        "user-1",
    ) == str(final)


def test_project_cover_preview_still_returns_not_found_without_an_image(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="Cover preview not found"):
        CoverService.get_project_preview_path(
            "mobile-project",
            _ProjectService(tmp_path),
            "user-1",
        )
