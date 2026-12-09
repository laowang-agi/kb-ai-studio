from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import app.api.deps as deps
from app.api.routers import workflow as workflow_router
from app.api.task_registry import get_registered_task
from app.services.subtitle_service import SubtitleService
from app.services.workflow_orchestrator import (
    WorkflowOrchestrator,
    run_subtitle_keyword_task,
)
from app.services.workflow_repository import PHASE_SUBTITLE_RENDER


class _ProjectService:
    def __init__(self, project: dict):
        self.project = deepcopy(project)
        self.get_calls: list[tuple[str, str]] = []
        self.update_calls: list[tuple[str, str, dict, str]] = []

    def get_project(self, project_name: str, user_id: str) -> dict:
        self.get_calls.append((project_name, user_id))
        return deepcopy(self.project)

    def update_step(
        self,
        project_name: str,
        step_key: str,
        updates: dict,
        user_id: str,
    ) -> dict:
        self.update_calls.append((project_name, step_key, deepcopy(updates), user_id))
        current = dict((self.project.get("steps") or {}).get(step_key) or {})
        current.update(deepcopy(updates))
        self.project.setdefault("steps", {})[step_key] = current
        return deepcopy(self.project)


class _SubtitleService:
    def __init__(self, keywords: list[str]):
        self.keywords = list(keywords)
        self.srt_calls: list[Path] = []
        self.keyword_calls: list[str] = []

    def _extract_full_text_from_srt(self, srt_path: Path) -> str:
        self.srt_calls.append(srt_path)
        return SubtitleService._extract_full_text_from_srt(srt_path)

    def extract_keywords_from_text(self, text: str) -> list[str]:
        self.keyword_calls.append(text)
        return list(self.keywords)


def _project(srt_path: Path) -> dict:
    return {
        "project_name": "batch-project-1",
        "steps": {
            "step5_subtitle": {
                "source_srt_path": str(srt_path),
                "style": {
                    "keyword_enable": True,
                    "keywords": ["stale-keyword"],
                    "font_size": 72,
                },
            }
        },
    }


def _patch_dependencies(
    monkeypatch,
    project_service: _ProjectService,
    subtitle_service: _SubtitleService,
    srt_path: Path,
) -> list[tuple[str, str, str]]:
    resolve_calls: list[tuple[str, str, str]] = []

    def resolve(path_value: str, user_id: str, *, label: str):
        resolve_calls.append((path_value, user_id, label))
        return srt_path

    monkeypatch.setattr(deps, "get_project_service", lambda: project_service)
    monkeypatch.setattr(deps, "get_subtitle_service", lambda: subtitle_service)
    monkeypatch.setattr(deps, "try_resolve_user_file_path", resolve)
    return resolve_calls


def test_subtitle_extract_keywords_is_registered_as_an_io_task(monkeypatch):
    registered = get_registered_task("subtitle_extract_keywords")

    assert registered is not None
    assert registered.queue_name == "io"
    assert registered.fn is workflow_router._run_subtitle_extract_keywords_task

    observed: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        workflow_router,
        "run_subtitle_keyword_task",
        lambda task_id, payload: observed.append((task_id, payload)) or {"ok": True},
    )
    payload = {"project_name": "project-a", "user_id": "user-a"}

    assert registered.fn("keyword-task-1", payload) == {"ok": True}
    assert observed == [("keyword-task-1", payload)]


def test_keyword_task_reuses_subtitle_service_and_persists_render_input(
    tmp_path,
    monkeypatch,
):
    srt_path = tmp_path / "recognized.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n智能口播测试123\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n第二段字幕\n",
        encoding="utf-8",
    )
    project_service = _ProjectService(_project(srt_path))
    subtitle_service = _SubtitleService(["智能口播", "测试123"])
    resolve_calls = _patch_dependencies(
        monkeypatch,
        project_service,
        subtitle_service,
        srt_path,
    )

    result = run_subtitle_keyword_task(
        "keyword-task-7",
        {"project_name": "batch-project-1", "user_id": "tenant-user-42"},
    )

    assert result == {
        "keywords": ["智能口播", "测试123"],
        "srt_path": str(srt_path),
    }
    assert project_service.get_calls == [("batch-project-1", "tenant-user-42")]
    assert resolve_calls == [
        (str(srt_path), "tenant-user-42", "Workflow subtitle SRT")
    ]
    assert subtitle_service.srt_calls == [srt_path]
    assert subtitle_service.keyword_calls == ["智能口播测试123 第二段字幕"]

    assert len(project_service.update_calls) == 1
    project_name, step_key, updates, user_id = project_service.update_calls[0]
    assert (project_name, step_key, user_id) == (
        "batch-project-1",
        "step5_subtitle",
        "tenant-user-42",
    )
    assert updates == {
        "completed": False,
        "status": "ready",
        "task_id": "",
        "keyword_task_id": "keyword-task-7",
        "style": {
            "keyword_enable": True,
            "keywords": ["智能口播", "测试123"],
            "font_size": 72,
        },
        "keywords": ["智能口播", "测试123"],
    }

    # The next subtitle_render task consumes the persisted style keywords,
    # rather than stale keywords from the frozen preset snapshot.
    orchestrator = object.__new__(WorkflowOrchestrator)
    orchestrator.project_service = project_service
    spec = orchestrator._build_task_spec(
        {
            "current_phase": PHASE_SUBTITLE_RENDER,
            "current_step": 5,
            "project_name": "batch-project-1",
            "user_id": "tenant-user-42",
            "copy_text": "unused",
            "generated_title": "测试标题",
        },
        {
            "steps": {
                "step5_subtitle": {
                    "style": {
                        "keyword_enable": True,
                        "keywords": ["stale-keyword"],
                        "font_size": 72,
                    }
                }
            }
        },
    )
    assert spec.task_type == "subtitle_render"
    assert spec.args[0]["style"]["keywords"] == ["智能口播", "测试123"]


def test_keyword_task_accepts_an_empty_srt_without_calling_the_llm_service(
    tmp_path,
    monkeypatch,
):
    srt_path = tmp_path / "empty.srt"
    srt_path.write_text("", encoding="utf-8")
    project_service = _ProjectService(_project(srt_path))
    subtitle_service = _SubtitleService(["must-not-be-used"])
    _patch_dependencies(monkeypatch, project_service, subtitle_service, srt_path)

    result = run_subtitle_keyword_task(
        "keyword-task-empty",
        {"project_name": "batch-project-1", "user_id": "tenant-user-42"},
    )

    assert result == {"keywords": [], "srt_path": str(srt_path)}
    assert subtitle_service.srt_calls == [srt_path]
    assert subtitle_service.keyword_calls == []
    updates = project_service.update_calls[0][2]
    assert updates["keywords"] == []
    assert updates["style"]["keywords"] == []
    assert updates["status"] == "ready"
