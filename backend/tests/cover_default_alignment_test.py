from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.api.schemas.cover_schemas import ProjectCoverApplyTaskRequest, ProjectCoverPreviewRequest
from app.api.schemas.cover_templates import (
    CoverTemplate,
    CoverTemplatePreviewCompositionRequest,
    SaveCoverTemplateFromWorkflowRequest,
)


FRONTEND_COVER_DEFAULTS = {
    "bottom_margin": 960,
    "align": "middle-center",
    "position_y": 0,
}


def _alignment_defaults(payload: ProjectCoverPreviewRequest) -> dict:
    return {key: getattr(payload, key) for key in FRONTEND_COVER_DEFAULTS}


def test_cover_request_schema_defaults_match_the_explicit_frontend_defaults():
    omitted_preview = ProjectCoverPreviewRequest()
    explicit_preview = ProjectCoverPreviewRequest(**FRONTEND_COVER_DEFAULTS)
    omitted_apply = ProjectCoverApplyTaskRequest()

    assert _alignment_defaults(omitted_preview) == FRONTEND_COVER_DEFAULTS
    assert _alignment_defaults(explicit_preview) == FRONTEND_COVER_DEFAULTS
    assert _alignment_defaults(omitted_apply) == FRONTEND_COVER_DEFAULTS


def test_cover_request_api_parses_omitted_and_explicit_defaults_to_the_same_numbers():
    app = FastAPI()

    @app.post("/cover-defaults")
    def echo_cover_defaults(payload: ProjectCoverPreviewRequest):
        return _alignment_defaults(payload)

    client = TestClient(app)
    omitted = client.post("/cover-defaults", json={})
    explicit = client.post("/cover-defaults", json=FRONTEND_COVER_DEFAULTS)

    assert omitted.status_code == 200
    assert explicit.status_code == 200
    assert omitted.json() == FRONTEND_COVER_DEFAULTS
    assert explicit.json() == FRONTEND_COVER_DEFAULTS


def test_cover_binding_override_is_project_scoped_and_normalized():
    payload = ProjectCoverApplyTaskRequest(
        binding_overrides={"generated_title": "当前项目标题"},
    )

    assert payload.binding_overrides == {"generated_title": "当前项目标题"}
    assert ProjectCoverApplyTaskRequest().binding_overrides == {}


@pytest.mark.parametrize(
    "factory",
    [
        lambda text: ProjectCoverPreviewRequest(title_text=text),
        lambda text: ProjectCoverApplyTaskRequest(manual_title_text=text),
        lambda text: ProjectCoverApplyTaskRequest(render_title_text=text),
        lambda text: CoverTemplate(
            id="too-long",
            name="超长预览",
            previewTitleText=text,
        ),
        lambda text: CoverTemplatePreviewCompositionRequest(
            title_text=text,
            base_image_url="data:image/png;base64,AA==",
        ),
        lambda text: SaveCoverTemplateFromWorkflowRequest(
            template_id="too-long",
            project_name="project",
            template_name="超长预览",
            title_text=text,
        ),
    ],
)
def test_cover_title_fields_reject_more_than_500_characters(factory):
    with pytest.raises(ValidationError):
        factory("字" * 501)
