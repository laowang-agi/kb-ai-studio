from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request

import app.core.local_db as local_db
from app.api.routers import rewrite as rewrite_router
from app.api.schemas.rewrite import RewriteRequest
from app.services.project_service import ProjectService


USER_ID = "mobile-topic-user"
PROJECT_NAME = "mobile-topic-project"
STEP_KEY = "step1_copywriting"


class _RewriteService:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls: list[dict] = []

    def rewrite_text(self, text, *, template="", model="", user_id=""):
        self.calls.append(
            {
                "text": text,
                "template": template,
                "model": model,
                "user_id": user_id,
            }
        )
        if self.error is not None:
            raise self.error
        return self.result


class _TaskManager:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls: list[tuple[tuple, dict]] = []

    def submit(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return str(kwargs.get("task_id_override") or "legacytask01")


@pytest.fixture()
def project_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    service = ProjectService(tmp_path / "projects")
    service.create_project(PROJECT_NAME, USER_ID)
    monkeypatch.setattr(rewrite_router, "get_project_service", lambda: service)
    monkeypatch.setattr(rewrite_router, "task_log", lambda *_args, **_kwargs: None)
    yield service
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _step(service: ProjectService) -> dict:
    return service.get_project(PROJECT_NAME, USER_ID)["steps"][STEP_KEY]


def _start(
    service: ProjectService,
    *,
    purpose: str,
    task_id: str,
    generation_token: str,
) -> None:
    service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        rewrite_router._build_topic_processing_updates(
            _step(service),
            purpose=purpose,
            task_id=task_id,
            generation_token=generation_token,
            project_name=PROJECT_NAME,
            step_key=STEP_KEY,
        ),
        USER_ID,
        protect_managed_topic_task=False,
    )


def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    service: _RewriteService,
    purpose: str,
    task_id: str,
    generation_token: str,
):
    monkeypatch.setattr(rewrite_router, "get_rewrite_service", lambda: service)
    return rewrite_router._run_rewrite_text_task(
        "prompt",
        user_id=USER_ID,
        purpose=purpose,
        generation_token=generation_token,
        project_name=PROJECT_NAME,
        step_key=STEP_KEY,
        persisted_task_id=task_id,
    )


def test_topic_idea_parser_matches_numbered_pc_output_and_limits_to_five() -> None:
    result = rewrite_router._parse_topic_ideas(
        {
            "text": (
                "1. 第一条\n"
                "2、第二条\n"
                "3）第三条\n"
                "4: 第四条\n"
                "5. 第五条\n"
                "6. 不应保留"
            )
        }
    )

    assert result == ["第一条", "第二条", "第三条", "第四条", "第五条"]


def test_topic_idea_parser_matches_pc_bullet_cleanup() -> None:
    assert rewrite_router._parse_topic_ideas(
        {"text": "- 第一条\n    * 第二条\n\t- 第三条\n-\n*\n第四条"}
    ) == ["第一条", "第二条", "第三条", "第四条"]


def test_pc_save_without_nested_token_keeps_flat_generation_authoritative(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="mobile-pc-save-task",
        generation_token="mobile-pc-save-token",
    )
    current_topic = dict(_step(project_service)["topic"])
    current_topic.pop("ideasGenerationToken", None)
    current_topic["inputTheme"] = "PC 端保存但没有嵌套 token"
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {"topic": current_topic},
        USER_ID,
        protect_managed_topic_task=False,
    )

    _run(
        monkeypatch,
        service=_RewriteService({"text": "1. PC 保存后仍能回写"}),
        purpose="topic_ideas",
        task_id="mobile-pc-save-task",
        generation_token="mobile-pc-save-token",
    )

    step = _step(project_service)
    assert step["topic_ideas"] == ["PC 保存后仍能回写"]
    assert step["topic"]["inputTheme"] == "PC 端保存但没有嵌套 token"
    assert step["topic_ideas_task_id"] is None
    assert step["topic_ideas_generation_token"] is None


def test_stale_pc_snapshot_cannot_clear_a_managed_topic_lease(
    project_service: ProjectService,
) -> None:
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "topic": {
                "method": "input",
                "inputTheme": "任务开始时的主题",
                "styleTemplateId": "style-current",
            },
        },
        USER_ID,
    )
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="managed-mobile-task",
        generation_token="managed-mobile-token",
    )

    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "method": "custom",
            "topic": {
                "method": "input",
                "inputTheme": "陈旧 PC 页面里的旧主题",
                "ideasTaskId": None,
            },
            "topic_ideas_task_id": None,
            "topic_ideas_generation_token": "",
            "final_copy_source": "custom",
            "final_copy_text": "陈旧文案",
            "unrelated_value": "仍允许保存",
        },
        USER_ID,
    )

    step = _step(project_service)
    assert step["method"] == "topic"
    assert step["topic"]["inputTheme"] == "任务开始时的主题"
    assert step["topic"]["ideasTaskId"] == "managed-mobile-task"
    assert step["topic"]["ideasGenerationToken"] == "managed-mobile-token"
    assert step["topic_ideas_task_id"] == "managed-mobile-task"
    assert step["topic_ideas_generation_token"] == "managed-mobile-token"
    assert step.get("final_copy_text", "") == ""
    assert step["unrelated_value"] == "仍允许保存"


def test_processing_clears_only_a_current_topic_final_copy(
    project_service: ProjectService,
) -> None:
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "final_copy_source": "topic",
            "final_copy_text": "旧选题文案",
        },
        USER_ID,
    )
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="ideas-clear-topic",
        generation_token="ideas-clear-token",
    )

    step = _step(project_service)
    assert step["final_copy_source"] == "topic"
    assert step["final_copy_text"] == ""


def test_topic_ideas_worker_persists_nested_and_flat_state(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "topic": {
                "method": "input",
                "inputTheme": "国产手机",
                "styleTemplateId": "style-1",
            },
            "unrelated_value": "preserve-me",
        },
        USER_ID,
    )
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="ideas-task-1",
        generation_token="ideas-token-1",
    )

    _run(
        monkeypatch,
        service=_RewriteService(
            {
                "text": (
                    "1. 国产手机高端化的真正拐点\n"
                    "2. 折叠屏为何重新定义生产力\n"
                    "3. 自研芯片背后的长期主义"
                )
            }
        ),
        purpose="topic_ideas",
        task_id="ideas-task-1",
        generation_token="ideas-token-1",
    )

    step = _step(project_service)
    assert step["topic_ideas"] == [
        "国产手机高端化的真正拐点",
        "折叠屏为何重新定义生产力",
        "自研芯片背后的长期主义",
    ]
    assert step["selected_topic_idea"] == "国产手机高端化的真正拐点"
    assert step["topic"]["ideas"] == step["topic_ideas"]
    assert step["topic"]["selectedIdea"] == step["selected_topic_idea"]
    assert step["topic"]["inputTheme"] == "国产手机"
    assert step["topic"]["styleTemplateId"] == "style-1"
    assert step["topic"]["ideasStatus"] == "success"
    assert step["topic"]["ideasTaskId"] is None
    assert step["topic"]["ideasGenerationToken"] is None
    assert step["topic_ideas_task_id"] is None
    assert step["topic_ideas_generation_token"] is None
    assert step["mobile_active_task"] is None
    assert step["status"] == "pending"
    assert step["completed"] is False
    assert step["unrelated_value"] == "preserve-me"


def test_topic_copy_worker_persists_final_copy_and_preserves_ideas(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ideas = ["选题 A", "选题 B"]
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "topic": {
                "ideas": ideas,
                "selectedIdea": ideas[1],
                "styleTemplateId": "style-2",
                "ideasStatus": "success",
            },
            "topic_ideas": ideas,
            "selected_topic_idea": ideas[1],
        },
        USER_ID,
    )
    _start(
        project_service,
        purpose="topic_copy",
        task_id="copy-task-1",
        generation_token="copy-token-1",
    )

    _run(
        monkeypatch,
        service=_RewriteService({"text": "这是一段完整的最终口播文案。"}),
        purpose="topic_copy",
        task_id="copy-task-1",
        generation_token="copy-token-1",
    )

    step = _step(project_service)
    assert step["topic"]["ideas"] == ideas
    assert step["topic"]["selectedIdea"] == ideas[1]
    assert step["topic"]["styleTemplateId"] == "style-2"
    assert step["topic"]["generatedCopy"] == "这是一段完整的最终口播文案。"
    assert step["topic"]["copyStatus"] == "success"
    assert step["topic"]["copyTaskId"] is None
    assert step["topic"]["copyGenerationToken"] is None
    assert step["topic_generated_copy"] == "这是一段完整的最终口播文案。"
    assert step["final_copy_source"] == "topic"
    assert step["final_copy_text"] == "这是一段完整的最终口播文案。"
    assert step["original_text"] == "这是一段完整的最终口播文案。"
    assert step["topic_copy_task_id"] is None
    assert step["topic_copy_generation_token"] is None
    assert step["mobile_active_task"] is None
    assert step["status"] == "completed"
    assert step["completed"] is True


def test_topic_worker_failure_clears_only_current_stage_ownership(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ideas = ["保留的选题"]
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "topic": {
                "ideas": ideas,
                "selectedIdea": ideas[0],
                "ideasStatus": "success",
            },
            "topic_ideas": ideas,
            "selected_topic_idea": ideas[0],
        },
        USER_ID,
    )
    _start(
        project_service,
        purpose="topic_copy",
        task_id="copy-task-fail",
        generation_token="copy-token-fail",
    )

    with pytest.raises(RuntimeError, match="model unavailable"):
        _run(
            monkeypatch,
            service=_RewriteService(error=RuntimeError("model unavailable")),
            purpose="topic_copy",
            task_id="copy-task-fail",
            generation_token="copy-token-fail",
        )

    step = _step(project_service)
    assert step["topic"]["ideas"] == ideas
    assert step["topic"]["ideasStatus"] == "success"
    assert step["topic"]["copyStatus"] == "error"
    assert step["topic"]["copyError"] == "model unavailable"
    assert step["topic"]["copyTaskId"] is None
    assert step["topic"]["copyGenerationToken"] is None
    assert step["topic_copy_task_id"] is None
    assert step["topic_copy_generation_token"] is None
    assert step["mobile_active_task"] is None
    assert step["mobile_task_error"] == "model unavailable"
    assert step["status"] == "pending"
    assert step["completed"] is False


def test_stale_topic_task_cannot_overwrite_new_generation(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="old-ideas-task",
        generation_token="old-ideas-token",
    )
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="new-ideas-task",
        generation_token="new-ideas-token",
    )

    _run(
        monkeypatch,
        service=_RewriteService({"text": "1. 旧任务结果"}),
        purpose="topic_ideas",
        task_id="old-ideas-task",
        generation_token="old-ideas-token",
    )
    step = _step(project_service)
    assert step["topic_ideas_task_id"] == "new-ideas-task"
    assert step["topic_ideas_generation_token"] == "new-ideas-token"
    assert step["topic"]["ideasStatus"] == "processing"
    assert step["topic_ideas"] == []

    _run(
        monkeypatch,
        service=_RewriteService({"text": "1. 新任务结果"}),
        purpose="topic_ideas",
        task_id="new-ideas-task",
        generation_token="new-ideas-token",
    )
    step = _step(project_service)
    assert step["topic_ideas"] == ["新任务结果"]
    assert step["selected_topic_idea"] == "新任务结果"


@pytest.mark.parametrize(
    ("nested_task_id", "nested_token"),
    [
        (None, None),
        ("replacement-task", "replacement-token"),
    ],
)
def test_flat_ownership_cannot_override_pc_cleared_or_replaced_nested_generation(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    nested_task_id: str | None,
    nested_token: str | None,
) -> None:
    _start(
        project_service,
        purpose="topic_ideas",
        task_id="mobile-old-task",
        generation_token="mobile-old-token",
    )
    current_topic = dict(_step(project_service)["topic"])
    current_topic.update(
        {
            "ideasTaskId": nested_task_id,
            "ideasGenerationToken": nested_token,
            "ideasStatus": "idle" if nested_task_id is None else "processing",
            "inputTheme": "PC 端刚刚保存的新主题",
        }
    )
    # Simulate a PC save that replaces/clears the nested generation while a
    # legacy flat task id remains in the step payload.
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {"topic": current_topic},
        USER_ID,
        protect_managed_topic_task=False,
    )

    _run(
        monkeypatch,
        service=_RewriteService({"text": "1. 旧移动任务不应写回"}),
        purpose="topic_ideas",
        task_id="mobile-old-task",
        generation_token="mobile-old-token",
    )

    step = _step(project_service)
    assert step["topic_ideas_task_id"] == "mobile-old-task"
    assert step["topic_ideas_generation_token"] == "mobile-old-token"
    assert step["topic"]["ideasTaskId"] == nested_task_id
    assert step["topic"]["ideasGenerationToken"] == nested_token
    assert step["topic"]["inputTheme"] == "PC 端刚刚保存的新主题"
    assert step["topic_ideas"] == []


def test_legacy_rewrite_submission_remains_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = _TaskManager()
    monkeypatch.setattr(rewrite_router, "get_task_manager", lambda: manager)
    monkeypatch.setattr(rewrite_router, "get_current_user_id", lambda _request: USER_ID)
    monkeypatch.setattr(
        rewrite_router,
        "get_project_service",
        lambda: pytest.fail("legacy rewrite must not mutate project state"),
    )

    response = rewrite_router.rewrite_text(
        RewriteRequest(text="legacy", project_name=PROJECT_NAME),
        Request({"type": "http", "method": "POST", "path": "/rewrite", "headers": []}),
    )

    assert response.status_code == 202
    assert json.loads(response.body)["task_id"] == "legacytask01"
    _args, kwargs = manager.calls[0]
    assert "task_id_override" not in kwargs
    assert "purpose" not in kwargs
    assert "generation_token" not in kwargs


def test_legacy_rewrite_worker_does_not_touch_project_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _RewriteService("legacy result")
    monkeypatch.setattr(rewrite_router, "get_rewrite_service", lambda: service)
    monkeypatch.setattr(rewrite_router, "task_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        rewrite_router,
        "get_project_service",
        lambda: pytest.fail("legacy rewrite worker must not mutate project state"),
    )

    result = rewrite_router._run_rewrite_text_task(
        "legacy prompt",
        template="legacy template",
        user_id=USER_ID,
    )

    assert result == "legacy result"
    assert service.calls == [
        {
            "text": "legacy prompt",
            "template": "legacy template",
            "model": "",
            "user_id": USER_ID,
        }
    ]


def test_topic_endpoint_prebinds_task_and_token_before_submission(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = _TaskManager()
    monkeypatch.setattr(rewrite_router, "get_task_manager", lambda: manager)
    monkeypatch.setattr(rewrite_router, "get_current_user_id", lambda _request: USER_ID)
    monkeypatch.setattr(
        rewrite_router.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="abc123def4567890"),
    )
    project_service.update_step(
        PROJECT_NAME,
        STEP_KEY,
        {
            "final_copy_source": "custom",
            "final_copy_text": "保留的自定义文案",
        },
        USER_ID,
    )

    response = rewrite_router.rewrite_text(
        RewriteRequest(
            text="topic prompt",
            project_name=PROJECT_NAME,
            purpose="topic_ideas",
            generation_token="client-generation-1",
        ),
        Request({"type": "http", "method": "POST", "path": "/rewrite", "headers": []}),
    )

    assert response.status_code == 202
    assert json.loads(response.body)["task_id"] == "abc123def456"
    _args, kwargs = manager.calls[0]
    assert kwargs["task_id_override"] == "abc123def456"
    assert kwargs["purpose"] == "topic_ideas"
    assert kwargs["generation_token"] == "client-generation-1"
    assert kwargs["persisted_task_id"] == "abc123def456"
    assert kwargs["task_context"]["max_attempts"] == 1
    step = _step(project_service)
    assert step["topic_ideas_task_id"] == "abc123def456"
    assert step["topic_ideas_generation_token"] == "client-generation-1"
    assert step["topic"]["ideasTaskId"] == "abc123def456"
    assert step["topic"]["ideasGenerationToken"] == "client-generation-1"
    assert step["final_copy_source"] == "custom"
    assert step["final_copy_text"] == "保留的自定义文案"
    assert step["status"] == "pending"
    assert step["completed"] is False


def test_topic_submission_failure_is_persisted_and_releases_ownership(
    project_service: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = _TaskManager(error=RuntimeError("queue offline"))
    monkeypatch.setattr(rewrite_router, "get_task_manager", lambda: manager)
    monkeypatch.setattr(rewrite_router, "get_current_user_id", lambda _request: USER_ID)
    monkeypatch.setattr(
        rewrite_router.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="fff111eee2227890"),
    )

    with pytest.raises(RuntimeError, match="queue offline"):
        rewrite_router.rewrite_text(
            RewriteRequest(
                text="topic prompt",
                project_name=PROJECT_NAME,
                purpose="topic_copy",
                generation_token="client-generation-fail",
            ),
            Request({"type": "http", "method": "POST", "path": "/rewrite", "headers": []}),
        )

    step = _step(project_service)
    assert step["topic_copy_task_id"] is None
    assert step["topic_copy_generation_token"] is None
    assert step["topic"]["copyTaskId"] is None
    assert step["topic"]["copyGenerationToken"] is None
    assert step["topic"]["copyStatus"] == "error"
    assert step["mobile_task_error"] == "queue offline"
