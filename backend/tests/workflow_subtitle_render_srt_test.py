from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from app.api.routers import subtitle as subtitle_router
from app.services.workflow_orchestrator import WorkflowOrchestrator
from app.services.workflow_repository import PHASE_SUBTITLE_RENDER


class _ProjectService:
    def __init__(self, project: dict):
        self.project = deepcopy(project)

    def get_project(self, project_name: str, user_id: str) -> dict:
        return deepcopy(self.project)


def test_workflow_orchestrator_passes_generated_step5_srt_into_subtitle_render_payload(tmp_path):
    display_srt = tmp_path / "subtitle_display.srt"
    raw_srt = tmp_path / "subtitle_raw.srt"
    display_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n自动口播测试\n", encoding="utf-8")
    raw_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n自动口播测试\n", encoding="utf-8")

    project = {
        "project_name": "batch-clone-1",
        "steps": {
            "step5_subtitle": {
                "source_display_srt_path": str(display_srt),
                "source_srt_path": str(raw_srt),
                "style": {
                    "keyword_enable": True,
                    "keywords": ["口播测试"],
                },
            },
        },
    }
    orchestrator = WorkflowOrchestrator.__new__(WorkflowOrchestrator)
    orchestrator.project_service = _ProjectService(project)
    orchestrator._subtitle_render_timeout_seconds = lambda _step: 600  # type: ignore[method-assign]

    item = {
        "item_id": "item-1",
        "user_id": "user_demo",
        "project_name": "batch-clone-1",
        "current_step": 5,
        "current_phase": PHASE_SUBTITLE_RENDER,
        "generated_title": "批量测试标题",
        "copy_text": "自动口播测试",
    }
    snapshot = {
        "steps": {
            "step5_subtitle": {
                "template_id": "builtin-classic",
                "style": {"keyword_enable": True, "font_size": 68},
            },
        },
    }

    spec = orchestrator._build_task_spec(item, snapshot)
    assert spec.task_type == "subtitle_render"
    payload = spec.args[0]
    assert payload["srt_path"] == str(display_srt)
    assert payload["style"]["keywords"] == ["口播测试"]


def test_resolve_subtitle_source_falls_back_to_step5_srt_when_smart_edit_is_skipped(
    tmp_path,
    monkeypatch,
):
    step3_video = tmp_path / "metahuman_output.mp4"
    step5_srt = tmp_path / "step5_display.srt"
    other_video = tmp_path / "stale_video.mp4"
    step3_video.write_bytes(b"video")
    step5_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n跳过智能剪辑\n", encoding="utf-8")
    other_video.write_bytes(b"other")

    project = {
        "project_name": "batch-clone-skip-step4",
        "steps": {
            "step4_smart_edit": {
                "skip_smart_edit": True,
            },
            "step5_subtitle": {
                "source_video_path": str(step3_video),
                "source_display_srt_path": str(step5_srt),
            },
        },
    }
    monkeypatch.setattr(subtitle_router, "project_service", SimpleNamespace(get_project=lambda *_a, **_k: deepcopy(project)))
    monkeypatch.setattr(subtitle_router, "_resolve_step3_video_path", lambda *_a, **_k: step3_video)
    monkeypatch.setattr(
        subtitle_router,
        "try_resolve_user_file_path",
        lambda raw, _uid, *, label="": Path(raw) if raw and Path(raw).exists() else None,
    )

    resolved = subtitle_router._resolve_subtitle_source("batch-clone-skip-step4", user_id="user_demo")
    assert resolved["video_path"] == str(step3_video)
    assert resolved["srt_path"] == str(step5_srt)

    project["steps"]["step5_subtitle"]["source_video_path"] = str(other_video)
    stale_resolved = subtitle_router._resolve_subtitle_source("batch-clone-skip-step4", user_id="user_demo")
    assert stale_resolved["video_path"] == str(step3_video)
    assert stale_resolved["srt_path"] == ""
