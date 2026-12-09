from __future__ import annotations

import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.routers import subtitle as subtitle_router
from app.api.schemas.subtitle import GenerateSubtitleRequest, RenderSubtitleRequest


class _ProjectService:
    def __init__(self, step5: dict | None = None, *, output_dir: Path | None = None) -> None:
        self.step5 = dict(step5 or {})
        self.output_dir = output_dir
        self.files: list[tuple[tuple, dict]] = []

    def get_project(self, project_name: str, user_id: str) -> dict:
        return {"project_name": project_name, "steps": {"step5_subtitle": deepcopy(self.step5)}}

    def update_step(self, project_name: str, step_key: str, updates: dict, user_id: str) -> dict:
        assert step_key == "step5_subtitle"
        self.step5.update(deepcopy(updates))
        return self.get_project(project_name, user_id)

    def compare_and_update_step(
        self,
        project_name: str,
        step_key: str,
        *,
        expected_fields: dict,
        updates: dict,
        user_id: str,
        **_kwargs,
    ) -> tuple[bool, dict]:
        assert step_key == "step5_subtitle"
        matches = all(self.step5.get(key) == value for key, value in expected_fields.items())
        if matches:
            self.step5.update(deepcopy(updates))
        return matches, self.get_project(project_name, user_id)

    def get_output_dir(self, project_name: str, step_index: int, user_id: str) -> Path:
        assert step_index == 4
        assert self.output_dir is not None
        return self.output_dir

    def upsert_project_file(self, *args, **kwargs) -> None:
        self.files.append((args, kwargs))


def test_generate_task_persists_recoverable_state_before_submission(monkeypatch) -> None:
    project_service = _ProjectService(
        {
            "style": {
                "font_name": "Snapshot Font",
                "font_size": 72,
                "keywords": ["旧关键词"],
            },
            "generated_signature": "old-signature",
            "generated_stale": True,
        }
    )
    submitted: dict = {}

    class _TaskManager:
        def submit(self, task_type, handler, payload, **kwargs):
            task_id = kwargs["task_id_override"]
            assert project_service.step5["source_srt_task_id"] == task_id
            assert project_service.step5["source_srt_status"] == "processing"
            assert project_service.step5["style"]["keywords"] == []
            submitted.update(
                task_type=task_type,
                handler=handler,
                payload=payload,
                kwargs=kwargs,
            )
            return task_id

    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    monkeypatch.setattr(subtitle_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(
        subtitle_router,
        "require_project_mutable",
        lambda project_name, user_id: submitted.update(mutable=(project_name, user_id)),
    )
    monkeypatch.setattr(
        subtitle_router,
        "_resolve_subtitle_source",
        lambda project_name, video_path, user_id: {
            "video_path": "/projects/project-a/source.mp4",
            "video_label": "source",
            "srt_path": "",
        },
    )
    monkeypatch.setattr(subtitle_router, "get_task_manager", lambda: _TaskManager())
    monkeypatch.setattr(
        subtitle_router.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="abc123def4567890"),
    )

    response = subtitle_router.generate_subtitle_task(
        GenerateSubtitleRequest(
            project_name="project-a",
            video_path="/projects/project-a/source.mp4",
            source_generated_at=1234,
        ),
        object(),
    )

    body = json.loads(response.body.decode("utf-8"))
    assert response.status_code == 202
    assert body["task_id"] == "abc123def456"
    assert submitted["mutable"] == ("project-a", "user-a")
    assert submitted["payload"]["user_id"] == "user-a"
    assert submitted["kwargs"]["task_id_override"] == "abc123def456"
    assert project_service.step5["generated_signature"] == ""
    assert project_service.step5["generated_stale"] is False
    assert project_service.step5["style"] == {
        "font_name": "Snapshot Font",
        "font_size": 72,
        "keywords": [],
    }


def test_generate_success_and_failure_do_not_clobber_a_newer_source_task(
    tmp_path,
    monkeypatch,
) -> None:
    old_task_id = "oldtask000001"
    new_task_id = "newtask000002"
    project_service = _ProjectService(
        {
            "status": "processing",
            "task_id": "",
            "task_type": "subtitle_generate",
            "source_srt_task_id": new_task_id,
            "source_srt_status": "processing",
        },
        output_dir=tmp_path,
    )

    class _SubtitleService:
        def generate_subtitle(self, *, output_srt_path, **_kwargs):
            Path(output_srt_path).write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
            return {
                "success": True,
                "srt_path": output_srt_path,
                "semantic_srt_path": "",
                "display_srt_path": "",
                "timeline_path": "",
                "segments": [{"text": "测试", "start": 0, "end": 1}],
            }

    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    monkeypatch.setattr(
        subtitle_router,
        "_resolve_subtitle_source",
        lambda *_args: {
            "video_path": str(tmp_path / "source.mp4"),
            "video_label": "source",
            "srt_path": "",
        },
    )
    monkeypatch.setattr(subtitle_router, "_resolve_subtitle_reference_text", lambda *_args: "")
    monkeypatch.setattr(subtitle_router, "get_subtitle_service", lambda: _SubtitleService())
    monkeypatch.setattr(subtitle_router, "task_log", lambda *_args, **_kwargs: None)

    result = subtitle_router._run_generate_subtitle_task_impl(
        old_task_id,
        {"project_name": "project-a", "user_id": "user-a"},
    )

    assert result["srt_path"]
    assert project_service.step5["source_srt_task_id"] == new_task_id
    assert project_service.step5["source_srt_status"] == "processing"

    monkeypatch.setattr(subtitle_router, "gpu_task", lambda _scope: nullcontext())
    monkeypatch.setattr(
        subtitle_router,
        "_run_generate_subtitle_task_impl",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("ASR failed")),
    )
    with pytest.raises(RuntimeError, match="ASR failed"):
        subtitle_router._run_generate_subtitle_task(
            old_task_id,
            {"project_name": "project-a", "user_id": "user-a"},
        )

    assert project_service.step5["source_srt_task_id"] == new_task_id
    assert project_service.step5["source_srt_status"] == "processing"


def test_generate_worker_failure_is_persisted_and_retry_can_finalize(
    tmp_path,
    monkeypatch,
) -> None:
    task_id = "sourcetask001"
    project_service = _ProjectService(
        {
            "status": "processing",
            "task_id": "",
            "task_type": "subtitle_generate",
            "source_srt_task_id": task_id,
            "source_srt_status": "processing",
        },
        output_dir=tmp_path,
    )
    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    monkeypatch.setattr(subtitle_router, "gpu_task", lambda _scope: nullcontext())
    monkeypatch.setattr(
        subtitle_router,
        "_run_generate_subtitle_task_impl",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("ASR failed")),
    )

    with pytest.raises(RuntimeError, match="ASR failed"):
        subtitle_router._run_generate_subtitle_task(
            task_id,
            {"project_name": "project-a", "user_id": "user-a"},
        )

    assert project_service.step5["status"] == "error"
    assert project_service.step5["source_srt_task_id"] == ""
    assert project_service.step5["source_srt_last_task_id"] == task_id
    assert project_service.step5["source_srt_status"] == "error"
    assert project_service.step5["source_srt_error"] == "ASR failed"

    applied = subtitle_router._update_active_step5_source_task(
        project_name="project-a",
        task_id=task_id,
        updates={
            "status": "ready",
            "source_srt_task_id": "",
            "source_srt_last_task_id": task_id,
            "source_srt_status": "success",
            "source_srt_error": "",
            "source_srt_path": str(tmp_path / "source_subtitle.srt"),
        },
        user_id="user-a",
        include_retry_terminal=True,
    )

    assert applied is True
    assert project_service.step5["status"] == "ready"
    assert project_service.step5["source_srt_status"] == "success"


def test_render_task_persists_processing_state_before_submission(monkeypatch) -> None:
    project_service = _ProjectService(
        {
            "generated_signature": "old-signature",
            "generated_stale": True,
        }
    )
    submitted: dict = {}

    class _TaskManager:
        def submit(self, task_type, handler, payload, **kwargs):
            task_id = kwargs["task_id_override"]
            assert project_service.step5["task_id"] == task_id
            assert project_service.step5["task_type"] == "subtitle_render"
            assert project_service.step5["status"] == "processing"
            submitted.update(
                task_type=task_type,
                handler=handler,
                payload=payload,
                kwargs=kwargs,
            )
            return task_id

    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    monkeypatch.setattr(subtitle_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(
        subtitle_router,
        "require_project_mutable",
        lambda project_name, user_id: submitted.update(mutable=(project_name, user_id)),
    )
    monkeypatch.setattr(
        subtitle_router,
        "_resolve_subtitle_source",
        lambda *_args: {
            "video_path": "/projects/project-a/source.mp4",
            "video_label": "source",
            "srt_path": "/projects/project-a/source.srt",
        },
    )
    monkeypatch.setattr(subtitle_router, "get_task_manager", lambda: _TaskManager())
    monkeypatch.setattr(
        subtitle_router.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="render1234567890"),
    )

    response = subtitle_router.render_subtitle_task(
        RenderSubtitleRequest(
            project_name="project-a",
            video_path="/projects/project-a/source.mp4",
            srt_path="/projects/project-a/source.srt",
        ),
        object(),
    )

    body = json.loads(response.body.decode("utf-8"))
    assert response.status_code == 202
    assert body["task_id"] == "render123456"
    assert submitted["mutable"] == ("project-a", "user-a")
    assert submitted["payload"]["user_id"] == "user-a"
    assert submitted["kwargs"]["task_id_override"] == "render123456"
    assert project_service.step5["task_id"] == "render123456"
    assert project_service.step5["status"] == "processing"
    assert project_service.step5["generated_signature"] == ""
    assert project_service.step5["generated_stale"] is False


def test_render_task_submission_failure_is_persisted(monkeypatch) -> None:
    project_service = _ProjectService()

    class _TaskManager:
        def submit(self, *_args, **_kwargs):
            assert project_service.step5["task_id"] == "renderfail12"
            assert project_service.step5["status"] == "processing"
            raise RuntimeError("queue unavailable")

    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    monkeypatch.setattr(subtitle_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(subtitle_router, "require_project_mutable", lambda *_args: None)
    monkeypatch.setattr(
        subtitle_router,
        "_resolve_subtitle_source",
        lambda *_args: {
            "video_path": "/projects/project-a/source.mp4",
            "video_label": "source",
            "srt_path": "/projects/project-a/source.srt",
        },
    )
    monkeypatch.setattr(subtitle_router, "get_task_manager", lambda: _TaskManager())
    monkeypatch.setattr(
        subtitle_router.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="renderfail123456"),
    )

    with pytest.raises(RuntimeError, match="queue unavailable"):
        subtitle_router.render_subtitle_task(
            RenderSubtitleRequest(
                project_name="project-a",
                video_path="/projects/project-a/source.mp4",
                srt_path="/projects/project-a/source.srt",
            ),
            object(),
        )

    assert project_service.step5["status"] == "error"
    assert project_service.step5["task_id"] == ""
    assert project_service.step5["task_type"] == "subtitle_render"
    assert project_service.step5["error_message"] == "queue unavailable"


def test_old_render_task_cannot_finalize_or_fail_a_newer_render(monkeypatch) -> None:
    old_task_id = "oldrender001"
    new_task_id = "newrender002"
    project_service = _ProjectService(
        {
            "completed": False,
            "status": "processing",
            "task_id": new_task_id,
            "task_type": "subtitle_render",
            "generated_video_url": "",
        }
    )
    monkeypatch.setattr(subtitle_router, "project_service", project_service)
    before = deepcopy(project_service.step5)
    old_request = {
        "completed": False,
        "status": "processing",
        "task_id": old_task_id,
        "task_type": "subtitle_render",
        "style": {"font_name": "Old Font", "font_size": 60},
        "source_srt_path": "/project/old.srt",
    }

    finalized = subtitle_router._finalize_step5_render_state(
        "project-a",
        old_request,
        {
            "video_url": "/subtitle/old.mp4",
            "project_video_path": "/project/old.mp4",
            "style": {"font_name": "Old Font", "font_size": 60},
        },
        "user-a",
    )
    failed = subtitle_router._fail_step5_render_state(
        "project-a",
        old_request,
        old_task_id,
        "old render failed",
        "user-a",
    )

    assert finalized is False
    assert failed is False
    assert project_service.step5 == before


def test_render_finalizer_persists_resolved_template_style(monkeypatch) -> None:
    task_id = "rendertask001"
    project_service = _ProjectService(
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "task_type": "subtitle_render",
            "generated_signature": "old-signature",
            "generated_stale": True,
        }
    )
    monkeypatch.setattr(subtitle_router, "project_service", project_service)

    finalized = subtitle_router._finalize_step5_render_state(
        "project-a",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "task_type": "subtitle_render",
            "template_id": "template-a",
            "style": {},
            "source_srt_path": "/project/source.srt",
        },
        {
            "video_url": "/subtitle/result.mp4",
            "project_video_path": "/project/result.mp4",
            "style": {
                "font_name": "Template Font",
                "font_size": 138,
                "keywords": [],
            },
            "keywords": ["AI"],
        },
        "user-a",
    )

    assert finalized is True
    assert project_service.step5["status"] == "completed"
    assert project_service.step5["task_id"] == ""
    assert project_service.step5["generated_signature"] == ""
    assert project_service.step5["generated_stale"] is False
    assert project_service.step5["style"] == {
        "font_name": "Template Font",
        "font_size": 138,
        "keywords": ["AI"],
    }
