from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routers import bgm as bgm_router
from app.api.routers import project as project_router
from app.api.schemas.bgm import GenerateBgmTaskRequest
from app.api.schemas.project import CreateProjectRequest, UpdateStepRequest
from app.services.project_service import ProjectService


def test_project_service_rejects_slashes_and_dot_segments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = ProjectService()
    svc._dir = tmp_path

    for invalid_name in ["", "   ", ".", "..", "2026/12/07-test", "2026\\12\\07-test", "line1\nline2"]:
        with pytest.raises(ValueError):
            svc._normalize_project_name(invalid_name)

    assert svc._normalize_project_name(" 1207-新品种草 ") == "1207-新品种草"


def test_project_router_maps_invalid_name_to_http_400(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_request = SimpleNamespace(state=SimpleNamespace(user_id="user-test"), headers={}, cookies={})
    monkeypatch.setattr(project_router, "get_current_user_id", lambda _req: "user-test")

    with pytest.raises(HTTPException) as create_exc:
        project_router.create_project(CreateProjectRequest(name="2026/12-test"), fake_request)
    assert create_exc.value.status_code == 400
    assert "斜杠" in str(create_exc.value.detail)

    with pytest.raises(HTTPException) as step_exc:
        project_router.update_step(
            "..",
            UpdateStepRequest(step_key="step1_copywriting", updates={"original_text": "hi"}),
            fake_request,
        )
    assert step_exc.value.status_code == 400


def test_step6_bgm_preserves_zero_volume_and_source_generated_at() -> None:
    updates = bgm_router._build_step6_bgm_processing_updates(
        task_id="task12345678",
        payload={
            "bgm_volume": 0.0,
            "random_bgm": False,
            "bgm_library_entry_id": "bgm-1",
            "source_generated_at": 1733500000123,
        },
        source_info={"video_path": "/tmp/source.mp4", "video_label": "字幕成片"},
    )
    assert updates["bgm_volume"] == 0.0
    assert updates["source_generated_at"] == 1733500000123


def test_generate_bgm_task_writes_processing_before_worker_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_steps: list[dict] = []

    class FakeProjectService:
        def update_step(self, project_name: str, step_key: str, updates: dict, user_id: str) -> dict:
            assert project_name == "1207-bgm-order"
            assert step_key == "step6_bgm"
            assert user_id == "user-test"
            recorded_steps.append(dict(updates))
            return updates

    fake_svc = FakeProjectService()

    class ImmediateTaskManager:
        def submit(self, task_type, fn, payload, *, task_context=None, pass_task_id=False, task_id_override=None):
            assert task_type == "bgm_generate"
            assert task_id_override
            # Simulate worker finishing synchronously inside submit before generate_bgm_task returns
            fake_svc.update_step(
                payload["project_name"],
                "step6_bgm",
                {
                    "completed": True,
                    "status": "completed",
                    "task_id": "",
                    "bgm_volume": bgm_router._parse_bgm_volume(payload),
                    "source_generated_at": payload.get("source_generated_at"),
                    "generated_video_url": "/api/bgm/project-video/1207-bgm-order/bgm_video.mp4",
                },
                "user-test",
            )
            return task_id_override

    monkeypatch.setattr(bgm_router, "project_service", fake_svc)
    monkeypatch.setattr(bgm_router, "get_current_user_id", lambda _req: "user-test")
    monkeypatch.setattr(
        bgm_router,
        "_resolve_bgm_source",
        lambda *_args, **_kwargs: {"video_path": "/tmp/src.mp4", "video_label": "字幕成片"},
    )
    monkeypatch.setattr(bgm_router, "get_task_manager", lambda: ImmediateTaskManager())

    req = GenerateBgmTaskRequest(
        project_name="1207-bgm-order",
        video_path="/tmp/src.mp4",
        source_generated_at=1733500000999,
        random_bgm=True,
        bgm_volume=0.0,
        original_volume=1.0,
    )
    fake_request = SimpleNamespace(state=SimpleNamespace(user_id="user-test"), headers={}, cookies={})
    created = asyncio.run(bgm_router.generate_bgm_task(fake_request, req))

    assert len(recorded_steps) == 2
    assert recorded_steps[0]["status"] == "processing"
    assert recorded_steps[0]["task_id"] == created.task_id
    assert recorded_steps[0]["bgm_volume"] == 0.0
    assert recorded_steps[1]["status"] == "completed"
    assert recorded_steps[1]["completed"] is True
    assert recorded_steps[1]["task_id"] == ""
