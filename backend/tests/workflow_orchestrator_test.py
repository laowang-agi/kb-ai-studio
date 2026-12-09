from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from threading import Barrier

import pytest

import app.core.local_db as local_db
import app.services.workflow_orchestrator as orchestrator_module
from app.api.task_manager import WorkflowGpuTaskQuotaExceeded
from app.services.workflow_orchestrator import WorkflowOrchestrator, WorkflowOrchestratorError
from app.services.workflow_repository import (
    PHASE_COPY_UPDATE,
    PHASE_FORBIDDEN_CHECK,
    PHASE_STEP_TASK,
    PHASE_SUBTITLE_GENERATE,
    PHASE_SUBTITLE_KEYWORDS,
    PHASE_SUBTITLE_RENDER,
    WorkflowRepository,
)
from app.services.workflow_snapshot_service import build_snapshot


class _FakeProjectService:
    def __init__(self):
        self.projects: dict[str, dict] = {}
        self.statuses: dict[str, str] = {}

    def list_projects(self, _user_id: str) -> list[dict]:
        return [deepcopy(value) for value in self.projects.values()]

    def create_project(self, name: str, user_id: str) -> dict:
        self.projects.setdefault(
            name,
            {
                "project_name": name,
                "user_id": user_id,
                "created_at": "created",
                "last_updated": "created",
                "steps": {},
            },
        )
        self.statuses.setdefault(name, "active")
        return deepcopy(self.projects[name])

    def set_project_status(self, name: str, status: str, _user_id: str) -> bool:
        assert name in self.projects
        self.statuses[name] = status
        return True

    def update_step(self, name: str, step_key: str, updates: dict, user_id: str) -> dict:
        self.create_project(name, user_id)
        current = dict(self.projects[name]["steps"].get(step_key) or {})
        current.update(deepcopy(updates))
        self.projects[name]["steps"][step_key] = current
        self.projects[name]["last_updated"] = f"updated-{len(self.projects[name]['steps'])}"
        return deepcopy(self.projects[name])

    def get_project(self, name: str, user_id: str) -> dict:
        self.create_project(name, user_id)
        return deepcopy(self.projects[name])


class _FakeTaskManager:
    def __init__(self):
        self.tasks: dict[str, SimpleNamespace] = {}
        self.submissions: list[dict] = []
        self.cancelled: list[str] = []
        self.on_submit = None
        self.on_cancel = None
        self.bulk_queue_state_calls = 0

    def submit(
        self,
        task_type,
        fn,
        *args,
        task_context,
        pass_task_id=False,
        task_id_override=None,
        **kwargs,
    ):
        task_id = str(task_id_override or f"task-{len(self.submissions) + 1}")
        task = SimpleNamespace(
            task_id=task_id,
            task_type=task_type,
            status="pending",
            result=None,
            error="",
            message=str(task_context.get("message") or ""),
            progress=0.0,
            started_at="",
            updated_at=datetime.now(timezone.utc).isoformat(),
            context=deepcopy(task_context),
            user_id=str(task_context.get("user_id") or ""),
            project_name=str(task_context.get("project_name") or ""),
            step_key=str(task_context.get("step_key") or ""),
        )
        self.tasks[task_id] = task
        self.submissions.append(
            {
                "task_id": task_id,
                "task_type": task_type,
                "fn": fn,
                "args": args,
                "kwargs": kwargs,
                "context": deepcopy(task_context),
                "pass_task_id": pass_task_id,
            }
        )
        if self.on_submit is not None:
            self.on_submit(self.submissions[-1])
        return task_id

    def get(self, task_id: str):
        return self.tasks.get(task_id)

    def complete(self, task_id: str, result: dict | None = None) -> None:
        self.tasks[task_id].status = "completed"
        self.tasks[task_id].result = result or {}
        self.tasks[task_id].updated_at = datetime.now(timezone.utc).isoformat()

    def fail(self, task_id: str, error: str = "expected failure") -> None:
        self.tasks[task_id].status = "failed"
        self.tasks[task_id].error = error
        self.tasks[task_id].updated_at = datetime.now(timezone.utc).isoformat()

    def start(self, task_id: str, *, seconds_ago: int = 0) -> None:
        self.tasks[task_id].status = "running"
        self.tasks[task_id].started_at = (
            datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
        ).isoformat()

    def get_queue_state(self, task) -> dict[str, int]:
        return {"queue_position": 1 if task and task.status == "pending" else 0, "queue_ahead": 0}

    def get_queue_states(self, tasks) -> dict[str, dict[str, int]]:
        self.bulk_queue_state_calls += 1
        return {task.task_id: self.get_queue_state(task) for task in tasks}

    def cancel_admin_task(self, task_id: str):
        task = self.tasks[task_id]
        if task.status != "pending":
            raise RuntimeError("not pending")
        task.status = "cancelled"
        self.cancelled.append(task_id)
        if self.on_cancel is not None:
            self.on_cancel(task_id)
        return task


@pytest.fixture()
def workflow(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    repository = WorkflowRepository()
    task_manager = _FakeTaskManager()
    project_service = _FakeProjectService()
    service = WorkflowOrchestrator(repository, task_manager, project_service)
    service._check_snapshot_preflight = lambda _user_id, _snapshot: {  # noqa: SLF001
        "ok": True,
        "errors": [],
        "warnings": [],
    }

    queues = {
        "forbidden_word_check": "io",
        "title": "io",
        "tts_v2_library_clone": "gpu",
        "tts_v3_library_clone": "gpu",
        "metahuman_generate": "gpu",
        "smart_editing": "gpu",
        "subtitle_generate": "gpu",
        "subtitle_extract_keywords": "io",
        "subtitle_render": "subtitle",
        "bgm_generate": "cpu",
        "cover_apply": "cpu",
        "workflow_advance": "io",
    }

    def registered(name: str):
        if name not in queues:
            return None
        return SimpleNamespace(fn=lambda *_args, **_kwargs: {}, queue_name=queues[name])

    monkeypatch.setattr(orchestrator_module, "get_registered_task", registered)
    monkeypatch.setattr(service, "_legal_acceptance_required", lambda _user_id: False)
    monkeypatch.setattr(service, "_sensitive_consent_required", lambda _user_id: False)
    yield service, repository, task_manager, project_service
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _snapshot(*, keyword_enable: bool = False, skip_after_step3: bool = False) -> dict:
    return {
        "schema_version": 1,
        "steps": {
            "step1_copywriting": {},
            "step2_tts": {
                "engine": "cosyvoice3",
                "voice_id": "voice-1",
                "speaking_speed": 1.1,
                "v3_mode": "zero_shot",
            },
            "step3_metahuman": {"mode": "single", "digital_human_id": "human-1"},
            "step4_smart_edit": {"skip_smart_edit": skip_after_step3},
            "step5_subtitle": {
                "skip_subtitle": skip_after_step3,
                "template_id": "subtitle-1",
                "style": {"keyword_enable": keyword_enable, "keywords": []},
            },
            "step6_bgm": {"skip_bgm": skip_after_step3, "use_random_bgm": True},
            "step7_cover": {"cover_enabled": not skip_after_step3, "template_id": "cover-1", "style": {}},
            "step8_publish": {"skip_publish": True},
        },
    }


def _create_preset(repository: WorkflowRepository, snapshot: dict) -> str:
    return repository.create_preset(
        "user-a",
        name=f"preset-{len(repository.list_presets('user-a'))}",
        snapshot=snapshot,
    )["preset_id"]


def _create_source_run(
    service: WorkflowOrchestrator,
    projects: _FakeProjectService,
    snapshot: dict,
    copy_text: str,
    *,
    name: str = "",
    client_request_id: str = "",
) -> dict:
    source_name = f"source-{len(projects.projects) + 1}"
    steps = deepcopy(snapshot.get("steps") or {})
    step1 = dict(steps.get("step1_copywriting") or {})
    step1.update(
        {
            "method": "custom",
            "custom_text": copy_text,
            "final_copy_source": "custom",
            "final_copy_text": copy_text,
        }
    )
    steps["step1_copywriting"] = step1
    projects.projects[source_name] = {
        "project_name": source_name,
        "user_id": "user-a",
        "created_at": "created",
        "last_updated": "updated",
        "project_status": "active",
        "batch_running": False,
        "steps": steps,
    }
    projects.statuses[source_name] = "active"
    return service.create_run(
        "user-a",
        source_project_name=source_name,
        client_request_id=client_request_id,
        name=name,
    )


def _current_item(repository: WorkflowRepository, run: dict) -> dict:
    return repository.get_item("user-a", run["items"][0]["item_id"])


def _persist_fake_task_record(task: SimpleNamespace) -> None:
    status = str(getattr(getattr(task, "status", ""), "value", task.status) or "")
    now = datetime.now(timezone.utc).isoformat()
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type, queue_name,
                status, message, context_json, result_json, error,
                created_at, updated_at, started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, 'test', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                status = excluded.status,
                context_json = excluded.context_json,
                result_json = excluded.result_json,
                error = excluded.error,
                updated_at = excluded.updated_at,
                started_at = excluded.started_at,
                finished_at = excluded.finished_at
            """,
            (
                task.task_id,
                task.user_id,
                task.project_name,
                task.step_key,
                task.task_type,
                status,
                str(getattr(task, "message", "") or ""),
                json.dumps(task.context or {}, ensure_ascii=False),
                json.dumps(task.result, ensure_ascii=False),
                str(getattr(task, "error", "") or ""),
                now,
                str(getattr(task, "updated_at", "") or now),
                str(getattr(task, "started_at", "") or ""),
                now if status in {"completed", "failed", "cancelled"} else "",
            ),
        )


def _insert_live_gpu_slot(task_id: str, *, acquired_seconds_ago: int) -> None:
    now = datetime.now()
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES (?, ?, 'workflow-test', '0', ?, ?)
            """,
            (
                "gpu-test-worker",
                task_id,
                (now - timedelta(seconds=acquired_seconds_ago)).isoformat(),
                (now + timedelta(minutes=10)).isoformat(),
            ),
        )


def test_item_execution_log_is_user_scoped_and_excludes_internal_advances(
    workflow,
    monkeypatch,
) -> None:
    service, repository, _tm, projects = workflow
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "execution log copy",
    )
    item = _current_item(repository, run)
    task_fields = {
        "step_index": 1,
        "step_key": "step1_copywriting",
        "phase": "forbidden_check",
        "status": "completed",
        "queue_name": "io",
        "worker_id": "io-1:1",
        "message": "任务已完成",
        "created_at": "2026-07-15T01:00:00+00:00",
        "started_at": "2026-07-15T01:00:01+00:00",
        "finished_at": "2026-07-15T01:00:02+00:00",
        "events": [],
    }
    monkeypatch.setattr(
        repository,
        "list_item_execution_tasks",
        lambda _user_id, _item_id: [
            {
                "task_id": "task-business",
                "task_type": "forbidden_word_check",
                "internal": False,
                **task_fields,
            },
            {
                "task_id": "task-advance",
                "task_type": "workflow_advance",
                "internal": True,
                **task_fields,
            },
        ],
    )

    result = service.get_item_execution_log("user-a", run["run_id"], item["item_id"])

    assert result["item_id"] == item["item_id"]
    assert result["excluded_internal_tasks"] == 1
    assert result["recovery_pending"] is False
    assert [task["task_id"] for task in result["tasks"]] == ["task-business"]
    assert "internal" not in result["tasks"][0]
    with pytest.raises(LookupError):
        service.get_item_execution_log("user-b", run["run_id"], item["item_id"])
    with pytest.raises(LookupError):
        service.get_item_execution_log("user-a", "wrong-run", item["item_id"])

    other_run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "other execution log copy",
    )
    with pytest.raises(LookupError):
        service.get_item_execution_log("user-a", other_run["run_id"], item["item_id"])

    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE workflow_runs SET deleted_at = ? WHERE run_id = ? AND user_id = ?",
            (datetime.now(timezone.utc).isoformat(), run["run_id"], "user-a"),
        )
    with pytest.raises(LookupError):
        service.get_item_execution_log("user-a", run["run_id"], item["item_id"])


def test_item_execution_log_rereads_item_after_recovery_status_race(
    workflow,
    monkeypatch,
) -> None:
    service, repository, _tm, projects = workflow
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "execution log recovery race",
    )
    item = _current_item(repository, run)
    failed = service._fail_item(
        item,
        "任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="TASK_HARD_TIMEOUT",
    )
    assert failed is not None and failed["status"] == "failed"
    raced: dict[str, dict] = {}

    def recover_between_reads(_user_id: str, _item_id: str) -> None:
        raced["item"] = repository.compare_and_set_item(
            "user-a",
            item["item_id"],
            expected_version=failed["version"],
            expected_statuses=("failed",),
            status="running",
            current_step=2,
            current_phase=PHASE_STEP_TASK,
            error_summary="",
            failure_code="",
        )
        return None

    monkeypatch.setattr(
        repository,
        "get_hard_timeout_recovery_task_status",
        recover_between_reads,
    )

    result = service.get_item_execution_log(
        "user-a",
        run["run_id"],
        item["item_id"],
    )

    assert raced["item"] is not None
    assert result["status"] == "running"
    assert result["current_step"] == 2
    assert result["current_phase"] == PHASE_STEP_TASK
    assert result["error_summary"] == ""
    assert result["recovery_pending"] is False


def _complete_and_advance(service, repository, tm, run, result: dict) -> dict:
    item = _current_item(repository, run)
    tm.complete(item["current_task_id"], result)
    service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=item["current_task_id"],
        source_task_status="completed",
    )
    return _current_item(repository, run)


def test_step1_requires_copy_forbidden_and_title_before_step2_dispatch(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "真实口播文案",
        name="测试后台任务",
    )
    item = _current_item(repository, run)
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert tm.submissions[-1]["context"]["priority_class"] == "workflow_start"
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["completed"] is False


def test_add_task_reads_source_once_leaves_it_unlocked_and_locks_seeded_clone(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    snapshot = _snapshot(skip_after_step3=True)
    source_name = "editable-source"
    steps = deepcopy(snapshot["steps"])
    steps["step1_copywriting"] = {
        "method": "custom",
        "custom_text": "new final copy",
        "final_copy_text": "new final copy",
        "generated_title": "stale source title",
        "selected_rewrite_template_name": "口播改写模板 A",
    }
    projects.projects[source_name] = {
        "project_name": source_name,
        "user_id": "user-a",
        "created_at": "created",
        "last_updated": "updated",
        "project_status": "active",
        "batch_running": False,
        "steps": steps,
    }
    projects.statuses[source_name] = "active"
    original_get = projects.get_project
    source_reads = {"count": 0}

    def counted_get(name: str, user_id: str) -> dict:
        if name == source_name:
            source_reads["count"] += 1
        return original_get(name, user_id)

    monkeypatch.setattr(projects, "get_project", counted_get)
    run = service.create_run("user-a", source_project_name=source_name)
    item = run["items"][0]

    assert source_reads["count"] == 1
    assert item["copy_text"] == "new final copy"
    assert run["preset_snapshot"]["steps"]["step1_copywriting"].get("final_copy_text") is None
    assert repository.get_batch_context_by_project("user-a", source_name) is None
    assert projects.statuses[source_name] == "active"
    assert projects.statuses[item["project_name"]] == "batch_running"
    assert (
        projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
        ["selected_rewrite_template_name"]
        == "口播改写模板 A"
    )
    assert projects.projects[item["project_name"]]["steps"]["step2_tts"]["voice_id"] == "voice-1"

    item = _complete_and_advance(service, repository, tm, run, {"is_clean": True, "replacements": []})
    assert item["current_step"] == 1
    assert item["current_phase"] == "title_generate"
    assert tm.submissions[-1]["task_type"] == "title"
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["completed"] is False

    item = _complete_and_advance(service, repository, tm, run, {"title": "最终标题", "topics": ["#口播"]})
    assert item["current_step"] == 2
    assert item["generated_title"] == "最终标题"
    assert tm.submissions[-1]["task_type"] == "tts_v3_library_clone"
    tts_payload = tm.submissions[-1]["args"][0]
    assert tts_payload["text"] == "new final copy"
    assert tts_payload["speed"] == 1.1
    step1 = projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
    assert step1["completed"] is True
    assert step1["generated_title"] == "最终标题"
    assert step1["last_checked_final_copy_text"] == "new final copy"


def test_generated_title_over_cover_limit_fails_at_step1_boundary(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "合规文案",
    )
    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"is_clean": True, "replacements": []},
    )
    assert item["current_phase"] == "title_generate"
    title_task_id = item["current_task_id"]
    tm.complete(title_task_id, {"title": "题" * 501, "topics": []})

    result = service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=title_task_id,
        source_task_status="completed",
    )
    failed = _current_item(repository, run)

    assert result["advanced"] is False
    assert result["failed"] is True
    assert failed["status"] == "failed"
    assert failed["current_step"] == 1
    assert "500" in failed["error_summary"]
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["completed"] is False


def test_same_source_can_enqueue_multiple_independent_background_tasks(workflow) -> None:
    service, repository, tm, projects = workflow
    source_name = "repeatable-source"
    snapshot = _snapshot(skip_after_step3=True)
    steps = deepcopy(snapshot["steps"])
    steps["step1_copywriting"] = {
        "method": "custom",
        "custom_text": "第一条文案",
        "final_copy_text": "第一条文案",
    }
    projects.projects[source_name] = {
        "project_name": source_name,
        "user_id": "user-a",
        "created_at": "created",
        "last_updated": "updated",
        "project_status": "active",
        "batch_running": False,
        "steps": steps,
    }
    projects.statuses[source_name] = "active"

    first_run = service.create_run("user-a", source_project_name=source_name)
    projects.projects[source_name]["steps"]["step1_copywriting"]["final_copy_text"] = "第二条文案"
    projects.projects[source_name]["steps"]["step1_copywriting"]["custom_text"] = "第二条文案"
    second_run = service.create_run("user-a", source_project_name=source_name)

    first_item = first_run["items"][0]
    second_item = second_run["items"][0]
    assert first_item["project_name"] != second_item["project_name"]
    assert first_item["copy_text"] == "第一条文案"
    assert second_item["copy_text"] == "第二条文案"
    assert projects.statuses[source_name] == "active"
    assert repository.get_batch_context_by_project("user-a", source_name) is None
    assert projects.statuses[first_item["project_name"]] == "batch_running"
    assert projects.statuses[second_item["project_name"]] == "batch_running"
    assert len(repository.list_runs("user-a")) == 2

    tm.bulk_queue_state_calls = 0
    result = service.query_runs("user-a", group="active", page=1, page_size=20)
    assert result["total"] == 2
    assert tm.bulk_queue_state_calls == 1


def test_client_request_replay_returns_existing_run_without_rereading_source(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    source_name = "idempotent-source"
    snapshot = _snapshot(skip_after_step3=True)
    steps = deepcopy(snapshot["steps"])
    steps["step1_copywriting"] = {
        "method": "custom",
        "custom_text": "first copy",
        "final_copy_text": "first copy",
    }
    projects.projects[source_name] = {
        "project_name": source_name,
        "user_id": "user-a",
        "created_at": "created",
        "last_updated": "updated",
        "project_status": "active",
        "batch_running": False,
        "steps": steps,
    }
    projects.statuses[source_name] = "active"

    first = service.create_run(
        "user-a",
        source_project_name=source_name,
        client_request_id="enqueue-orchestrator-0001",
    )
    first_submission_count = len(tm.submissions)
    monkeypatch.setattr(
        service,
        "_prepare_source_project",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("source reread")),
    )

    replay_preflight = service.preflight(
        "user-a",
        "source-may-have-been-deleted",
        "enqueue-orchestrator-0001",
    )

    replay = service.create_run(
        "user-a",
        source_project_name="source-may-have-been-deleted",
        client_request_id="enqueue-orchestrator-0001",
    )

    assert replay["run_id"] == first["run_id"]
    assert replay["items"][0]["item_id"] == first["items"][0]["item_id"]
    assert replay_preflight["idempotent_replay"] is True
    assert len(tm.submissions) == first_submission_count
    assert repository.count_active_items("user-a") == 1


def test_concurrent_same_client_request_dispatches_only_one_real_task(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    source_name = "idempotent-concurrent-source"
    snapshot = _snapshot(skip_after_step3=True)
    steps = deepcopy(snapshot["steps"])
    steps["step1_copywriting"] = {
        "method": "custom",
        "custom_text": "concurrent copy",
        "final_copy_text": "concurrent copy",
    }
    projects.projects[source_name] = {
        "project_name": source_name,
        "user_id": "user-a",
        "created_at": "created",
        "last_updated": "updated",
        "project_status": "active",
        "batch_running": False,
        "steps": steps,
    }
    projects.statuses[source_name] = "active"
    barrier = Barrier(2)
    original_prepare = service._prepare_source_project

    def synchronized_prepare(*args, **kwargs):
        prepared = original_prepare(*args, **kwargs)
        barrier.wait(timeout=5)
        return prepared

    monkeypatch.setattr(service, "_prepare_source_project", synchronized_prepare)

    def enqueue(_index: int):
        return service.create_run(
            "user-a",
            source_project_name=source_name,
            client_request_id="enqueue-orchestrator-race-0001",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(enqueue, (1, 2)))

    assert outcomes[0]["run_id"] == outcomes[1]["run_id"]
    assert outcomes[0]["items"][0]["item_id"] == outcomes[1]["items"][0]["item_id"]
    assert repository.count_active_items("user-a") == 1
    assert len(tm.submissions) == 1
    assert tm.submissions[0]["task_type"] == "forbidden_word_check"
    clone_names = [name for name in projects.projects if name != source_name]
    assert clone_names == [outcomes[0]["items"][0]["project_name"]]


def test_forbidden_hit_auto_applies_revised_copy_and_continues_to_title(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")

    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {
            "is_clean": False,
            "revised_text": "合规文案",
            "replacements": [{"original": "违规", "replacement": "合规"}],
        },
    )
    assert item["status"] == "running"
    assert item["current_phase"] == "forbidden_check"
    assert item["copy_text"] == "合规文案"
    assert [value["task_type"] for value in tm.submissions] == [
        "forbidden_word_check",
        "forbidden_word_check",
    ]
    assert tm.submissions[-1]["args"] == ("合规文案",)
    assert projects.statuses[item["project_name"]] == "batch_running"
    assert projects.projects[run["preset_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "违规文案"

    step1 = projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
    assert step1["custom_text"] == "合规文案"
    assert step1["final_copy_text"] == "合规文案"
    assert step1["original_text"] == "合规文案"
    assert step1["title_source_text"] == "合规文案"
    assert step1["generated_title"] == ""
    assert step1["workflow_forbidden_auto_applied"] is True
    assert step1["workflow_forbidden_auto_original_text"] == "违规文案"
    assert step1["workflow_forbidden_result"]["revised_text"] == "合规文案"
    assert step1["workflow_forbidden_auto_rewrite_count"] == 1

    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"is_clean": True, "revised_text": "合规文案", "replacements": []},
    )
    assert item["status"] == "running"
    assert item["current_phase"] == "title_generate"
    assert tm.submissions[-1]["task_type"] == "title"
    assert tm.submissions[-1]["args"] == ("合规文案",)

    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"title": "合规标题", "topics": ["#合规"]},
    )
    assert item["current_step"] == 2
    assert item["generated_title"] == "合规标题"
    assert tm.submissions[-1]["task_type"] == "tts_v3_library_clone"
    assert tm.submissions[-1]["args"][0]["text"] == "合规文案"


@pytest.mark.parametrize("revised_text", [None, "", "违规文案"])
def test_forbidden_hit_without_valid_rewrite_fails_safely(workflow, revised_text) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")

    result = {
        "is_clean": False,
        "replacements": [{"original": "违规", "replacement": "合规"}],
    }
    if revised_text is not None:
        result["revised_text"] = revised_text
    item = _complete_and_advance(service, repository, tm, run, result)

    assert item["status"] == "failed"
    assert item["failed_phase"] == "forbidden_check"
    assert item["failure_code"] == "FORBIDDEN_AUTO_REWRITE_INVALID"
    assert item["copy_text"] == "违规文案"
    assert len(tm.submissions) == 1
    step1 = projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
    assert step1["status"] == "failed"
    assert "自动" in step1["error_message"]


def test_forbidden_auto_rewrite_is_rechecked_and_bounded(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")

    first = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {
            "is_clean": False,
            "revised_text": "违规文案。",
            "replacements": [{"original": "违规", "replacement": "合规"}],
        },
    )
    assert first["status"] == "running"
    assert first["current_phase"] == "forbidden_check"
    assert first["forbidden_rewrite_count"] == 1

    second = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {
            "is_clean": False,
            "revised_text": "违规文案。！",
            "replacements": [{"original": "违规", "replacement": "合规"}],
        },
    )
    assert second["status"] == "running"
    assert second["current_phase"] == "forbidden_check"
    assert second["forbidden_rewrite_count"] == 2

    failed = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {
            "is_clean": False,
            "revised_text": "违规文案。！？",
            "replacements": [{"original": "违规", "replacement": "合规"}],
        },
    )
    assert failed["status"] == "failed"
    assert failed["failure_code"] == "FORBIDDEN_AUTO_REWRITE_INVALID"
    assert all(value["task_type"] == "forbidden_word_check" for value in tm.submissions)
    assert len(tm.submissions) == 3


def test_clean_result_with_changed_text_is_rechecked_before_title(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "可能违规文案")

    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"is_clean": True, "revised_text": "安全文案", "replacements": []},
    )
    assert item["status"] == "running"
    assert item["current_phase"] == "forbidden_check"
    assert item["copy_text"] == "安全文案"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"

    item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"is_clean": True, "revised_text": "安全文案", "replacements": []},
    )
    assert item["status"] == "running"
    assert item["current_phase"] == "title_generate"
    assert tm.submissions[-1]["task_type"] == "title"
    assert tm.submissions[-1]["args"] == ("安全文案",)


def test_reconciler_auto_resumes_legacy_forbidden_pause(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规旧文案")
    running = _current_item(repository, run)
    result = {
        "is_clean": False,
        "revised_text": "合规新文案",
        "replacements": [{"original": "违规", "replacement": "合规"}],
    }
    projects.update_step(
        running["project_name"],
        "step1_copywriting",
        {"status": "paused", "workflow_forbidden_result": result},
        running["user_id"],
    )
    tm.complete(running["current_task_id"], result)
    paused = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
        error_summary="命中违禁词: 违规",
    )
    assert paused is not None

    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", paused["item_id"])

    assert stats["recovered"] == 1
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert recovered["copy_text"] == "违规旧文案"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert tm.submissions[-1]["args"] == ("违规旧文案",)
    assert projects.projects[run["preset_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "违规旧文案"

    rewritten = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        result,
    )
    assert rewritten["current_phase"] == "forbidden_check"
    assert rewritten["copy_text"] == "合规新文案"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert tm.submissions[-1]["args"] == ("合规新文案",)


def test_reconciler_rechecks_legacy_forbidden_pause_without_saved_result(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规旧文案")
    running = _current_item(repository, run)
    paused = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    assert paused is not None

    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", paused["item_id"])

    assert stats["recovered"] == 1
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert recovered["copy_text"] == "违规旧文案"
    assert len(tm.submissions) == 2
    assert tm.submissions[-1]["args"] == ("违规旧文案",)


def test_legacy_forbidden_pause_waits_for_legal_acceptance(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规旧文案")
    running = _current_item(repository, run)
    paused = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    assert paused is not None
    current_run = repository.get_run("user-a", run["run_id"], include_items=False)
    paused_run = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=current_run["version"],
        expected_statuses=("active",),
        status="paused",
    )
    assert paused_run is not None
    monkeypatch.setattr(service, "_legal_acceptance_required", lambda _user_id: True)

    stats = service.reconcile_once()
    unchanged = repository.get_item("user-a", paused["item_id"])

    assert stats["dispatched"] == 0
    assert unchanged["status"] == "paused"
    assert len(tm.submissions) == 1


def test_legacy_forbidden_recovery_reactivates_run_before_item_cas(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "blocked copy")
    running = _current_item(repository, run)
    paused = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    assert paused is not None
    active_run = repository.get_run("user-a", run["run_id"], include_items=False)
    failed_run = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=active_run["version"],
        expected_statuses=("active",),
        status="failed",
    )
    assert failed_run is not None

    original_compare_and_set = repository.compare_and_set_item

    def crash_before_item_cas(*_args, **_kwargs):
        raise RuntimeError("simulated crash before legacy item CAS")

    monkeypatch.setattr(repository, "compare_and_set_item", crash_before_item_cas)
    with pytest.raises(RuntimeError, match="simulated crash"):
        service._recover_paused_forbidden_item(  # noqa: SLF001
            paused,
            {"recovered": 0, "dispatched": 0},
        )

    reactivated = repository.get_run("user-a", run["run_id"], include_items=False)
    unchanged = repository.get_item("user-a", paused["item_id"])
    assert reactivated["status"] == "active"
    assert unchanged["status"] == "paused"

    monkeypatch.setattr(repository, "compare_and_set_item", original_compare_and_set)
    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", paused["item_id"])

    assert stats["recovered"] == 1
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"


def test_reconciler_completes_durable_forbidden_auto_rewrite_lease(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    result = {
        "is_clean": False,
        "revised_text": "合规文案",
        "replacements": [{"original": "违规", "replacement": "合规"}],
    }
    tm.complete(source_task_id, result)
    staged = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="running",
        copy_text="合规文案",
        generated_title="",
        current_phase="forbidden_check",
        current_task_id=f"{orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}{source_task_id}",
        task_bound_at=datetime.now(timezone.utc).isoformat(),
        attempt=0,
        forbidden_rewrite_count=1,
    )
    assert staged is not None
    assert projects.projects[staged["project_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "违规文案"

    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", staged["item_id"])

    assert stats["recovered"] == 1
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert recovered["copy_text"] == "合规文案"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert tm.submissions[-1]["args"] == ("合规文案",)
    step1 = projects.projects[staged["project_name"]]["steps"]["step1_copywriting"]
    assert step1["final_copy_text"] == "合规文案"
    assert step1["workflow_forbidden_auto_rewrite_count"] == 1


def test_forbidden_rewrite_lease_replay_preserves_checked_source_and_history(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "blocked copy")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    result = {
        "is_clean": False,
        "revised_text": "safe copy",
        "replacements": [{"original": "blocked", "replacement": "safe"}],
    }
    tm.complete(source_task_id, result)
    staged = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="running",
        copy_text="safe copy",
        current_phase="forbidden_check",
        current_task_id=f"{orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}{source_task_id}",
        task_bound_at=datetime.now(timezone.utc).isoformat(),
        attempt=0,
        forbidden_rewrite_count=1,
    )
    assert staged is not None

    original_compare_and_set = repository.compare_and_set_item
    dropped = {"done": False}

    def drop_first_final_cas(user_id, item_id, *, expected_version, expected_statuses, **changes):
        if (
            not dropped["done"]
            and expected_version == staged["version"]
            and changes.get("status") == "pending"
            and changes.get("current_task_id") == ""
        ):
            dropped["done"] = True
            return None
        return original_compare_and_set(
            user_id,
            item_id,
            expected_version=expected_version,
            expected_statuses=expected_statuses,
            **changes,
        )

    monkeypatch.setattr(repository, "compare_and_set_item", drop_first_final_cas)
    stranded = service._complete_forbidden_auto_rewrite(staged, result)  # noqa: SLF001
    assert stranded["current_task_id"] == staged["current_task_id"]
    step1 = projects.projects[staged["project_name"]]["steps"]["step1_copywriting"]
    assert step1["final_copy_text"] == "safe copy"
    assert step1["last_checked_final_copy_text"] == "blocked copy"
    assert len(step1["workflow_forbidden_auto_history"]) == 1

    monkeypatch.setattr(repository, "compare_and_set_item", original_compare_and_set)
    stats = service.reconcile_once()
    recovered = repository.get_item(staged["user_id"], staged["item_id"])
    replayed_step1 = projects.projects[staged["project_name"]]["steps"]["step1_copywriting"]

    assert stats["recovered"] == 1
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert replayed_step1["last_checked_final_copy_text"] == "blocked copy"
    assert len(replayed_step1["workflow_forbidden_auto_history"]) == 1


def test_stale_forbidden_rewrite_lease_error_does_not_fail_new_recheck(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "blocked copy")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    result = {
        "is_clean": False,
        "revised_text": "safe copy",
        "replacements": [{"original": "blocked", "replacement": "safe"}],
    }
    tm.complete(source_task_id, result)
    staged = repository.compare_and_set_item(
        running["user_id"],
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="running",
        copy_text="safe copy",
        current_phase="forbidden_check",
        current_task_id=f"{orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}{source_task_id}",
        task_bound_at=datetime.now(timezone.utc).isoformat(),
        attempt=0,
        forbidden_rewrite_count=1,
    )
    assert staged is not None

    won = service._complete_forbidden_auto_rewrite(staged, result)  # noqa: SLF001
    assert won["status"] == "pending"
    service._advance_skips_and_dispatch(won["user_id"], won["item_id"])  # noqa: SLF001
    replacement = repository.get_item(won["user_id"], won["item_id"])
    assert replacement["status"] == "running"
    assert replacement["current_task_id"] != staged["current_task_id"]

    failed, stopped = service._handle_phase_error(  # noqa: SLF001
        staged,
        "stale duplicate lease completion",
        failure_code="STALE_TEST",
    )
    latest = repository.get_item(won["user_id"], won["item_id"])

    assert failed is None
    assert stopped is False
    assert latest["status"] == "running"
    assert latest["current_task_id"] == replacement["current_task_id"]
    assert latest["failure_code"] == ""


def test_forbidden_rewrite_project_error_fails_only_its_internal_lease(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "blocked copy")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    tm.complete(
        source_task_id,
        {
            "is_clean": False,
            "revised_text": "safe copy",
            "replacements": [{"original": "blocked", "replacement": "safe"}],
        },
    )

    def fail_update(*_args, **_kwargs):
        raise RuntimeError("project write failed")

    monkeypatch.setattr(projects, "update_step", fail_update)
    advanced = service.advance_from_task(
        workflow_item_id=running["item_id"],
        source_task_id=source_task_id,
        source_task_status="completed",
    )
    failed = repository.get_item("user-a", running["item_id"])

    assert advanced["failed"] is True
    assert failed["status"] == "failed"
    assert failed["current_task_id"].startswith(
        orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX
    )
    assert failed["failure_code"] == ""
    assert len(tm.submissions) == 1


@pytest.mark.parametrize("stop_action", ["cancel_item", "takeover_item"])
def test_forbidden_auto_rewrite_lease_honors_concurrent_stop(
    workflow,
    monkeypatch,
    stop_action,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    before = deepcopy(projects.projects[running["project_name"]]["steps"]["step1_copywriting"])
    original_get = projects.get_project
    stopped = {"done": False}

    def get_and_stop(name: str, user_id: str) -> dict:
        project = original_get(name, user_id)
        if not stopped["done"]:
            stopped["done"] = True
            getattr(service, stop_action)(user_id, running["item_id"])
        return project

    monkeypatch.setattr(projects, "get_project", get_and_stop)
    result = {
        "is_clean": False,
        "revised_text": "合规文案",
        "replacements": [{"original": "违规", "replacement": "合规"}],
    }
    tm.complete(source_task_id, result)
    advanced = service.advance_from_task(
        workflow_item_id=running["item_id"],
        source_task_id=source_task_id,
        source_task_status="completed",
    )

    closed = repository.get_item("user-a", running["item_id"])
    assert advanced == {"advanced": True, "reason": "stop_requested"}
    assert closed["status"] == "cancelled"
    assert len(tm.submissions) == 1
    assert projects.projects[running["project_name"]]["steps"]["step1_copywriting"] == before


def test_item_actions_reject_a_stale_client_version_before_mutating(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规文案")
    running = _current_item(repository, run)
    tm.complete(running["current_task_id"], {"is_clean": False})
    paused = repository.compare_and_set_item(
        "user-a",
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    assert paused is not None
    stale_version = paused["version"]
    latest = repository.compare_and_set_item(
        "user-a",
        paused["item_id"],
        expected_version=stale_version,
        expected_statuses=("paused",),
        error_summary="another client refreshed this item",
    )
    assert latest is not None and latest["version"] > stale_version

    with pytest.raises(WorkflowOrchestratorError, match="状态已变化"):
        service.retry_paused_copy(
            "user-a",
            paused["item_id"],
            "合规文案",
            expected_version=stale_version,
        )
    with pytest.raises(WorkflowOrchestratorError, match="状态已变化"):
        service.cancel_item("user-a", paused["item_id"], expected_version=stale_version)
    with pytest.raises(WorkflowOrchestratorError, match="状态已变化"):
        service.takeover_item("user-a", paused["item_id"], expected_version=stale_version)

    unchanged = repository.get_item("user-a", paused["item_id"])
    assert unchanged["status"] == "paused"
    assert unchanged["copy_text"] == "违规文案"
    assert unchanged["version"] == latest["version"]


def test_step5_subtasks_are_generate_keywords_render_and_only_render_completes_step(workflow) -> None:
    service, repository, tm, projects = workflow
    snapshot = _snapshot(keyword_enable=True)
    snapshot["steps"]["step6_bgm"]["skip_bgm"] = True
    snapshot["steps"]["step7_cover"]["cover_enabled"] = False
    preset_id = _create_preset(repository, snapshot)
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "step5-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 5,
                "current_phase": PHASE_SUBTITLE_GENERATE,
            }
        ],
    )
    projects.create_project("step5-project", "user-a")
    projects.set_project_status("step5-project", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])

    item = _current_item(repository, run)
    assert tm.submissions[-1]["task_type"] == "subtitle_generate"
    item = _complete_and_advance(service, repository, tm, run, {"srt_path": "source.srt"})
    assert item["current_step"] == 5 and item["current_phase"] == PHASE_SUBTITLE_KEYWORDS
    assert tm.submissions[-1]["task_type"] == "subtitle_extract_keywords"

    item = _complete_and_advance(service, repository, tm, run, {"keywords": ["重点"]})
    assert item["current_step"] == 5 and item["current_phase"] == PHASE_SUBTITLE_RENDER
    assert tm.submissions[-1]["task_type"] == "subtitle_render"
    assert item["status"] == "running"

    item = _complete_and_advance(service, repository, tm, run, {"project_video_path": "subtitled.mp4"})
    assert item["status"] == "completed"
    step6 = projects.projects["step5-project"]["steps"]["step6_bgm"]
    step7 = projects.projects["step5-project"]["steps"]["step7_cover"]
    assert step6["skip_bgm"] is True
    assert step7["cover_enabled"] is False
    assert step6["workflow_item_id"] == item["item_id"]
    assert step7["workflow_item_id"] == item["item_id"]
    assert step7["workflow_version"] == step6["workflow_version"] + 1
    assert projects.statuses["step5-project"] == "active"


def test_step5_keyword_disabled_dispatches_render_without_keyword_task(workflow) -> None:
    service, repository, tm, projects = workflow
    snapshot = _snapshot(keyword_enable=False)
    snapshot["steps"]["step6_bgm"]["skip_bgm"] = True
    snapshot["steps"]["step7_cover"]["cover_enabled"] = False
    preset_id = _create_preset(repository, snapshot)
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "step5-keywords-disabled",
                "copy_text": "copy",
                "generated_title": "title",
                "current_step": 5,
                "current_phase": PHASE_SUBTITLE_GENERATE,
            }
        ],
    )
    projects.create_project("step5-keywords-disabled", "user-a")
    projects.set_project_status("step5-keywords-disabled", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])

    assert tm.submissions[-1]["task_type"] == "subtitle_generate"
    item = _complete_and_advance(service, repository, tm, run, {"srt_path": "source.srt"})

    assert item["current_step"] == 5
    assert item["current_phase"] == PHASE_SUBTITLE_RENDER
    assert tm.submissions[-1]["task_type"] == "subtitle_render"
    assert "subtitle_extract_keywords" not in {
        submission["task_type"] for submission in tm.submissions
    }


def test_step5_keyword_failure_degrades_to_empty_keywords_and_still_completes(workflow) -> None:
    service, repository, tm, projects = workflow
    snapshot = _snapshot(keyword_enable=True)
    snapshot["steps"]["step6_bgm"]["skip_bgm"] = True
    snapshot["steps"]["step7_cover"]["cover_enabled"] = False
    preset_id = _create_preset(repository, snapshot)
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "step5-keyword-degrade",
                "copy_text": "copy",
                "generated_title": "title",
                "current_step": 5,
                "current_phase": PHASE_SUBTITLE_GENERATE,
            }
        ],
    )
    projects.create_project("step5-keyword-degrade", "user-a")
    projects.set_project_status("step5-keyword-degrade", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    _complete_and_advance(service, repository, tm, run, {"srt_path": "source.srt"})

    keyword_item = _current_item(repository, run)
    keyword_task_id = keyword_item["current_task_id"]
    assert keyword_item["current_phase"] == PHASE_SUBTITLE_KEYWORDS
    tm.fail(keyword_task_id, "keyword provider unavailable")
    result = service.advance_from_task(
        workflow_item_id=keyword_item["item_id"],
        source_task_id=keyword_task_id,
        source_task_status="failed",
    )

    rendering = _current_item(repository, run)
    assert result["advanced"] is True and result["degraded"] is True
    assert rendering["status"] == "running"
    assert rendering["current_phase"] == PHASE_SUBTITLE_RENDER
    assert tm.submissions[-1]["task_type"] == "subtitle_render"
    assert tm.submissions[-1]["args"][0]["style"]["keywords"] == []
    step5 = projects.projects["step5-keyword-degrade"]["steps"]["step5_subtitle"]
    assert step5["workflow_keyword_degraded"] is True
    assert step5["workflow_keyword_error"] == "keyword provider unavailable"
    assert step5["keywords"] == []

    completed = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"project_video_path": "subtitled.mp4"},
    )
    assert completed["status"] == "completed"
    assert projects.statuses["step5-keyword-degrade"] == "active"


def test_running_cancel_waits_for_terminal_then_never_dispatches_next(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "文案")
    item = _current_item(repository, run)
    tm.start(item["current_task_id"])
    submissions_before = len(tm.submissions)

    requested = service.cancel_item("user-a", item["item_id"])
    assert requested["status"] == "running"
    assert requested["cancel_requested"] is True
    assert projects.statuses[item["project_name"]] == "batch_running"

    tm.complete(item["current_task_id"], {"is_clean": True})
    result = service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=item["current_task_id"],
        source_task_status="completed",
    )
    closed = _current_item(repository, run)
    assert result["reason"] == "stop_requested"
    assert closed["status"] == "cancelled"
    assert len(tm.submissions) == submissions_before
    assert projects.statuses[item["project_name"]] == "active"


def test_cancel_run_retries_item_cas_with_the_fresh_version(workflow, monkeypatch) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[{"project_name": "cancel-cas-project", "copy_text": "文案"}],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    paused = repository.compare_and_set_item(
        item["user_id"],
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="paused",
        current_phase="forbidden_check",
    )
    assert paused is not None

    original = repository.request_item_cancel
    expected_versions: list[int] = []

    def race_once(user_id, item_id, *, expected_version, reason="", wait_for_bound_task=False):
        expected_versions.append(expected_version)
        if len(expected_versions) == 1:
            bumped = repository.compare_and_set_item(
                user_id,
                item_id,
                expected_version=expected_version,
                expected_statuses=("paused",),
                error_summary="concurrent watchdog update",
            )
            assert bumped is not None
            return None
        return original(
            user_id,
            item_id,
            expected_version=expected_version,
            reason=reason,
            wait_for_bound_task=wait_for_bound_task,
        )

    monkeypatch.setattr(repository, "request_item_cancel", race_once)
    cancelled_run = service.cancel_run("user-a", run["run_id"])

    cancelled_item = repository.get_item("user-a", item["item_id"])
    assert expected_versions == [paused["version"], paused["version"] + 1]
    assert cancelled_run["status"] == "cancelled"
    assert cancelled_item["status"] == "cancelled"
    assert cancelled_item["finalized_at"]
    assert projects.statuses[item["project_name"]] == "active"


def test_reconciler_finishes_paused_and_failed_items_after_cancel_run_crash(workflow) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {"project_name": "cancel-crash-paused", "copy_text": "文案一"},
            {"project_name": "cancel-crash-failed", "copy_text": "文案二"},
        ],
    )
    paused_source, failed_source = run["items"]
    for item in run["items"]:
        projects.create_project(item["project_name"], item["user_id"])
        projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    paused = repository.compare_and_set_item(
        "user-a",
        paused_source["item_id"],
        expected_version=paused_source["version"],
        expected_statuses=("pending",),
        status="paused",
        current_phase="forbidden_check",
    )
    failed = repository.compare_and_set_item(
        "user-a",
        failed_source["item_id"],
        expected_version=failed_source["version"],
        expected_statuses=("pending",),
        status="failed",
        error_summary="expected failure before cancel",
    )
    assert paused is not None and failed is not None
    current_run = repository.get_run("user-a", run["run_id"], include_items=False)
    cancelled = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=current_run["version"],
        expected_statuses=("active",),
        status="cancelled",
        cancel_requested=True,
        cancel_reason="user_cancelled_run",
    )
    assert cancelled is not None

    # This is the crash window: the run is durable-cancelled, while neither
    # item has received its own cancellation request yet.
    reconcilable_ids = {
        value["item_id"] for value in repository.list_reconcilable_items(limit=100)
    }
    assert {paused["item_id"], failed["item_id"]} <= reconcilable_ids

    stats = service.reconcile_once()

    assert stats["recovered"] == 2
    for source in (paused_source, failed_source):
        item = repository.get_item("user-a", source["item_id"])
        assert item["status"] == "cancelled"
        assert item["cancel_requested"] is True
        assert item["finalized_at"]
        assert projects.statuses[source["project_name"]] == "active"


def test_cancelled_run_recovery_keeps_running_task_zombie_guard(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "文案")
    item = _current_item(repository, run)
    source_task_id = item["current_task_id"]
    tm.start(source_task_id)
    submissions_before = len(tm.submissions)
    current_run = repository.get_run("user-a", run["run_id"], include_items=False)
    cancelled = repository.compare_and_set_run_status(
        "user-a",
        run["run_id"],
        expected_version=current_run["version"],
        expected_statuses=("active",),
        status="cancelled",
        cancel_requested=True,
        cancel_reason="user_cancelled_run",
    )
    assert cancelled is not None

    service.reconcile_once()
    stopping = repository.get_item("user-a", item["item_id"])
    assert stopping["status"] == "running"
    assert stopping["cancel_requested"] is True
    assert stopping["current_task_id"] == source_task_id

    tm.complete(source_task_id, {"is_clean": True})
    result = service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=source_task_id,
        source_task_status="completed",
    )

    closed = repository.get_item("user-a", item["item_id"])
    assert result == {"advanced": True, "reason": "stop_requested"}
    assert closed["status"] == "cancelled"
    assert len(tm.submissions) == submissions_before
    assert projects.statuses[item["project_name"]] == "active"


def test_gpu_hard_timeout_does_not_start_while_claimed_task_waits_for_slot(workflow) -> None:
    service, _repository, _tm, _projects = workflow
    old_claim = (datetime.now(timezone.utc) - timedelta(seconds=900)).isoformat()
    task = SimpleNamespace(
        task_id="gpu-waiting-for-slot",
        task_type="subtitle_generate",
        queue_name="gpu",
        started_at=old_claim,
        updated_at=old_claim,
    )

    assert service._task_runtime_seconds(task) == 0.0


def test_gpu_hard_timeout_runtime_starts_at_live_slot_acquisition(workflow) -> None:
    service, _repository, _tm, _projects = workflow
    old_claim = (datetime.now(timezone.utc) - timedelta(seconds=900)).isoformat()
    task = SimpleNamespace(
        task_id="gpu-with-live-slot",
        task_type="subtitle_generate",
        queue_name="gpu",
        started_at=old_claim,
        updated_at=old_claim,
    )
    _insert_live_gpu_slot(task.task_id, acquired_seconds_ago=301)

    assert service._task_runtime_seconds(task) >= 300


def test_gpu_task_without_persistent_slot_still_uses_task_started_at(workflow) -> None:
    service, _repository, _tm, _projects = workflow
    old_start = (datetime.now(timezone.utc) - timedelta(seconds=301)).isoformat()
    task = SimpleNamespace(
        task_id="smart-edit-without-slot",
        task_type="smart_editing",
        queue_name="gpu",
        started_at=old_start,
        updated_at=old_start,
    )

    assert service._task_runtime_seconds(task) >= 300


def test_non_gpu_hard_timeout_still_uses_task_started_at(workflow) -> None:
    service, _repository, _tm, _projects = workflow
    old_start = (datetime.now(timezone.utc) - timedelta(seconds=301)).isoformat()
    task = SimpleNamespace(
        task_id="cpu-running-task",
        queue_name="cpu",
        started_at=old_start,
        updated_at=old_start,
    )

    assert service._task_runtime_seconds(task) >= 300


def test_watchdog_marks_failed_without_killing_and_late_completion_safely_recovers(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "watchdog-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("watchdog-project", "user-a")
    projects.set_project_status("watchdog-project", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    item = _current_item(repository, run)
    tm.start(item["current_task_id"], seconds_ago=301)
    tm.get(item["current_task_id"]).queue_name = "gpu"
    _insert_live_gpu_slot(item["current_task_id"], acquired_seconds_ago=301)

    stats = service.reconcile_once()
    timed_out = _current_item(repository, run)
    assert stats["timed_out"] == 1
    assert timed_out["status"] == "failed"
    assert timed_out["failure_code"] == "TASK_HARD_TIMEOUT"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "failed"
    assert tm.get(item["current_task_id"]).status == "running"
    assert tm.cancelled == []

    tm.complete(item["current_task_id"], {"project_video_path": "late.mp4"})
    late = service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=item["current_task_id"],
        source_task_status="completed",
    )
    assert late["advanced"] is True
    stored = _current_item(repository, run)
    assert stored["status"] == "running"
    assert stored["current_step"] == 5
    assert stored["current_phase"] == PHASE_SUBTITLE_GENERATE
    assert tm.get(stored["current_task_id"]).task_type == "subtitle_generate"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "active"


def test_retry_consumes_completed_hard_timeout_without_resubmitting_same_step(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "retry-late-completion",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("retry-late-completion", "user-a")
    projects.set_project_status("retry-late-completion", "batch_running", "user-a")
    item_id = run["items"][0]["item_id"]
    service._advance_skips_and_dispatch("user-a", item_id)
    bound = repository.get_item("user-a", item_id)
    source_task_id = bound["current_task_id"]
    tm.complete(source_task_id, {"project_video_path": "late-step4.mp4"})
    _persist_fake_task_record(tm.get(source_task_id))
    failed = service._fail_item(
        bound,
        "任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="TASK_HARD_TIMEOUT",
    )
    assert failed is not None
    before = len(tm.submissions)
    assert service.get_item_execution_log(
        "user-a",
        run["run_id"],
        item_id,
    )["recovery_pending"] is True

    retried = service.retry_item(
        "user-a",
        item_id,
        expected_version=failed["version"],
    )

    assert retried["status"] == "running"
    assert retried["current_step"] == 5
    assert retried["current_phase"] == PHASE_SUBTITLE_GENERATE
    assert retried["current_task_id"] != source_task_id
    assert len(tm.submissions) == before + 1
    assert [entry["task_type"] for entry in tm.submissions].count("smart_editing") == 1
    assert tm.submissions[-1]["task_type"] == "subtitle_generate"
    assert service.get_item_execution_log(
        "user-a",
        run["run_id"],
        item_id,
    )["recovery_pending"] is False


@pytest.mark.parametrize("stop_field", ["cancel_requested", "takeover_requested"])
def test_retry_never_recovers_stopped_hard_timeout(
    workflow,
    stop_field: str,
) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": f"stopped-timeout-{stop_field}",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project(f"stopped-timeout-{stop_field}", "user-a")
    projects.set_project_status(
        f"stopped-timeout-{stop_field}",
        "batch_running",
        "user-a",
    )
    service._advance_skips_and_dispatch("user-a", item_id)
    bound = repository.get_item("user-a", item_id)
    tm.complete(bound["current_task_id"], {"project_video_path": "late.mp4"})
    _persist_fake_task_record(tm.get(bound["current_task_id"]))
    failed = service._fail_item(
        bound,
        "任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="TASK_HARD_TIMEOUT",
    )
    stopped = repository.compare_and_set_item(
        "user-a",
        item_id,
        expected_version=failed["version"],
        expected_statuses=("failed",),
        **{stop_field: True},
    )
    before = len(tm.submissions)

    with pytest.raises(WorkflowOrchestratorError, match="取消或申请人工接管"):
        service.retry_item(
            "user-a",
            item_id,
            expected_version=stopped["version"],
        )

    latest = repository.get_item("user-a", item_id)
    assert latest["status"] == "failed"
    assert latest[stop_field] is True
    assert latest["current_task_id"] == bound["current_task_id"]
    assert len(tm.submissions) == before
    assert service.get_item_execution_log(
        "user-a",
        run["run_id"],
        item_id,
    )["recovery_pending"] is False


def test_retry_does_not_recover_a_stale_completed_task_binding(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "stale-timeout-binding",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project("stale-timeout-binding", "user-a")
    projects.set_project_status("stale-timeout-binding", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", item_id)
    bound = repository.get_item("user-a", item_id)
    source_task_id = bound["current_task_id"]
    tm.complete(source_task_id, {"project_video_path": "late.mp4"})
    _persist_fake_task_record(tm.get(source_task_id))
    failed = service._fail_item(
        bound,
        "任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="TASK_HARD_TIMEOUT",
    )
    raced: dict[str, dict] = {}

    def replace_binding(_user_id: str, _item_id: str) -> str:
        raced["item"] = repository.compare_and_set_item(
            "user-a",
            item_id,
            expected_version=failed["version"],
            expected_statuses=("failed",),
            current_task_id="replacement-task",
        )
        return "completed"

    monkeypatch.setattr(
        repository,
        "get_hard_timeout_recovery_task_status",
        replace_binding,
    )
    before = len(tm.submissions)

    with pytest.raises(WorkflowOrchestratorError, match="状态已变化"):
        service.retry_item(
            "user-a",
            item_id,
            expected_version=failed["version"],
        )

    latest = repository.get_item("user-a", item_id)
    assert raced["item"] is not None
    assert latest["status"] == "failed"
    assert latest["current_task_id"] == "replacement-task"
    assert len(tm.submissions) == before


def test_reconciler_recovers_legacy_completed_subtitle_timeout_into_step6(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "legacy-subtitle-timeout",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 5,
                "current_phase": PHASE_SUBTITLE_RENDER,
            }
        ],
    )
    projects.create_project("legacy-subtitle-timeout", "user-a")
    projects.set_project_status("legacy-subtitle-timeout", "batch_running", "user-a")
    item_id = run["items"][0]["item_id"]
    service._advance_skips_and_dispatch("user-a", item_id)
    bound = repository.get_item("user-a", item_id)
    task_id = bound["current_task_id"]
    tm.complete(task_id, {"project_video_path": "subtitle.mp4"})
    _persist_fake_task_record(tm.get(task_id))
    legacy_timeout = repository.compare_and_set_item(
        "user-a",
        item_id,
        expected_version=bound["version"],
        expected_statuses=("running",),
        status="failed",
        failed_step=5,
        failed_phase=PHASE_SUBTITLE_RENDER,
        error_summary="任务硬超时（300 秒），原任务仍可能在后台结束",
        failure_code="",
    )
    assert legacy_timeout is not None
    service._sync_run_status("user-a", run["run_id"])
    assert legacy_timeout["item_id"] in {
        value["item_id"] for value in repository.list_reconcilable_items(limit=100)
    }

    stats = service.reconcile_once()

    recovered = repository.get_item("user-a", item_id)
    assert stats["recovered"] == 1
    assert stats["advanced"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_step"] == 6
    assert recovered["current_phase"] == PHASE_STEP_TASK
    assert tm.get(recovered["current_task_id"]).task_type == "bgm_generate"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "active"


def test_late_completion_never_recovers_ordinary_failure(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "ordinary-failure",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("ordinary-failure", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    bound = _current_item(repository, run)
    tm.complete(bound["current_task_id"], {"project_video_path": "late.mp4"})
    failed = repository.compare_and_set_item(
        "user-a",
        bound["item_id"],
        expected_version=bound["version"],
        expected_statuses=("running",),
        status="failed",
        error_summary="普通业务失败",
        failure_code="BUSINESS_FAILURE",
    )
    assert failed is not None

    result = service.advance_from_task(
        workflow_item_id=bound["item_id"],
        source_task_id=bound["current_task_id"],
        source_task_status="completed",
    )

    assert result == {"advanced": False, "reason": "item_failed"}
    assert repository.get_item("user-a", bound["item_id"])["status"] == "failed"


def test_subtitle_render_timeout_is_frozen_once_and_duration_scaled(workflow, monkeypatch) -> None:
    service, _repository, _tm, projects = workflow
    monkeypatch.delenv("WORKFLOW_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS", raising=False)
    projects.create_project("long-subtitle", "user-a")
    projects.update_step(
        "long-subtitle",
        "step5_subtitle",
        {"source_video_path": "long.mp4"},
        "user-a",
    )
    probe_calls: list[str] = []

    def probe(path: str) -> float:
        probe_calls.append(path)
        return 180.0

    projects.probe_media_duration = probe
    spec = service._build_task_spec(
        {
            "user_id": "user-a",
            "project_name": "long-subtitle",
            "generated_title": "标题",
            "current_step": 5,
            "current_phase": PHASE_SUBTITLE_RENDER,
        },
        _snapshot(skip_after_step3=False),
    )

    assert spec.hard_timeout_seconds == 1740
    assert "workflow_hard_timeout_seconds" not in spec.args[0]
    task = SimpleNamespace(
        task_type="subtitle_render",
        context={"workflow_hard_timeout_seconds": spec.hard_timeout_seconds},
    )
    assert [service._hard_timeout_seconds({}, task) for _ in range(3)] == [1740, 1740, 1740]
    assert probe_calls == ["long.mp4"]


def test_step7_v2_dispatch_binds_item_title_and_preserves_fixed_layers(workflow) -> None:
    service, _repository, _tm, _projects = workflow
    source_steps = deepcopy(_snapshot()["steps"])
    source_steps["step7_cover"].update(
        {
            "text_layout": {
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
                        "style": {"font_size": 88},
                    },
                    {
                        "id": "fixed-kicker",
                        "name": "固定角标",
                        "role": "free",
                        "visible": True,
                        "locked": False,
                        "content": {"type": "literal", "text": "每天更新"},
                        "style": {"font_size": 36},
                    },
                ],
            },
            "binding_overrides": {"generated_title": "源项目手动标题"},
            "manual_title_text": "旧手动标题",
            "render_settings": {"custom_cover_path": "stale/runtime.png"},
            "render_text_layout": {"runtime": True},
        }
    )
    snapshot = build_snapshot(
        {
            "project_name": "source-project",
            "last_updated": "2026-07-18T00:00:00Z",
            "steps": source_steps,
        }
    )

    assert snapshot["schema_version"] == 2
    frozen_cover = snapshot["steps"]["step7_cover"]
    assert "binding_overrides" not in frozen_cover
    assert "manual_title_text" not in frozen_cover
    assert "render_settings" not in frozen_cover
    assert "render_text_layout" not in frozen_cover

    spec = service._build_task_spec(
        {
            "user_id": "user-a",
            "project_name": "workflow-project",
            "generated_title": "本条自动标题",
            "current_step": 7,
            "current_phase": PHASE_STEP_TASK,
        },
        snapshot,
    )
    payload = spec.args[0]
    assert spec.task_type == "cover_apply"
    assert payload["title_text"] == "本条自动标题"
    assert payload["render_title_text"] == "本条自动标题"
    assert payload["manual_title_text"] == ""
    assert payload["binding_overrides"] == {}
    assert payload["text_layout"]["layers"][0]["content"] == {
        "type": "binding",
        "key": "generated_title",
    }
    assert payload["text_layout"]["layers"][1]["content"] == {
        "type": "literal",
        "text": "每天更新",
    }

    legacy_snapshot = _snapshot()
    legacy_snapshot["steps"]["step7_cover"].update(
        {
            "manual_title_text": "旧快照手动标题",
            "binding_overrides": {"generated_title": "旧覆盖值"},
            "render_settings": {"custom_cover_path": "legacy/runtime.png"},
            "render_text_layout": {"stale": True},
        }
    )
    legacy_payload = service._build_task_spec(
        {
            "user_id": "user-a",
            "project_name": "legacy-project",
            "generated_title": "旧快照本条标题",
            "current_step": 7,
            "current_phase": PHASE_STEP_TASK,
        },
        legacy_snapshot,
    ).args[0]
    assert legacy_payload["title_text"] == "旧快照本条标题"
    assert legacy_payload["manual_title_text"] == ""
    assert legacy_payload["binding_overrides"] == {}
    assert "render_settings" not in legacy_payload
    assert "render_text_layout" not in legacy_payload


def test_subtitle_render_timeout_env_is_configurable_with_safe_floor(workflow, monkeypatch) -> None:
    service, _repository, _tm, _projects = workflow
    task = SimpleNamespace(task_type="subtitle_render", context={})
    monkeypatch.setenv("WORKFLOW_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS", "1500")
    assert service._hard_timeout_seconds({}, task) == 1500
    monkeypatch.setenv("WORKFLOW_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS", "600")
    assert service._hard_timeout_seconds({}, task) == 900


def test_running_subtitle_render_at_398_seconds_is_not_timed_out(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    monkeypatch.delenv("WORKFLOW_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS", raising=False)
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "subtitle-within-budget",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 5,
                "current_phase": PHASE_SUBTITLE_RENDER,
            }
        ],
    )
    projects.create_project("subtitle-within-budget", "user-a")
    projects.set_project_status("subtitle-within-budget", "batch_running", "user-a")
    item_id = run["items"][0]["item_id"]
    service._advance_skips_and_dispatch("user-a", item_id)
    bound = repository.get_item("user-a", item_id)
    task_id = bound["current_task_id"]
    tm.start(task_id, seconds_ago=398)

    stats = service.reconcile_once()

    current = repository.get_item("user-a", item_id)
    assert stats["timed_out"] == 0
    assert current["status"] == "running"
    assert current["current_task_id"] == task_id
    assert tm.get(task_id).context["workflow_hard_timeout_seconds"] == 1200


def test_metahuman_watchdog_uses_real_audio_duration_when_tts_duration_is_missing(workflow) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "long-audio-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 3,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.update_step(
        item["project_name"],
        "step2_tts",
        {"generated_duration": None, "project_audio_path": "long.wav"},
        item["user_id"],
    )
    projects.probe_media_duration = lambda path: 180.0 if path == "long.wav" else None

    timeout = service._hard_timeout_seconds(
        item,
        SimpleNamespace(task_type="metahuman_generate"),
    )
    assert timeout == 900


def test_submit_cancel_race_binds_real_task_and_waits_for_terminal(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "submit-race-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project("submit-race-project", "user-a")
    projects.set_project_status("submit-race-project", "batch_running", "user-a")

    observed: dict[str, str] = {}

    def cancel_during_submit(submission: dict) -> None:
        step = projects.projects["submit-race-project"]["steps"]["step4_smart_edit"]
        observed["status"] = step["status"]
        observed["task_id"] = step["task_id"]
        current = repository.get_item("user-a", item_id)
        stopped = repository.request_item_cancel(
            "user-a",
            item_id,
            expected_version=current["version"],
            reason="cancel_during_submit",
        )
        assert stopped is not None and stopped["status"] == "running"

    tm.on_submit = cancel_during_submit
    service._advance_skips_and_dispatch("user-a", item_id)
    tm.on_submit = None

    bound = repository.get_item("user-a", item_id)
    real_task_id = tm.submissions[0]["task_id"]
    assert observed["status"] == "processing"
    assert observed["task_id"] == real_task_id
    assert not observed["task_id"].startswith("dispatch:")
    assert bound["current_task_id"] == real_task_id
    assert bound["cancel_requested"] is True
    assert tm.get(real_task_id).status == "cancelled"
    assert projects.statuses["submit-race-project"] == "batch_running"

    result = service.advance_from_task(
        workflow_item_id=item_id,
        source_task_id=real_task_id,
        source_task_status="cancelled",
    )
    assert result == {"advanced": True, "reason": "stop_requested"}
    assert repository.get_item("user-a", item_id)["status"] == "cancelled"
    assert projects.statuses["submit-race-project"] == "active"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "cancelled"


def test_submit_reconciler_bind_race_keeps_same_pending_task(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "submit-reconcile-race-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project("submit-reconcile-race-project", "user-a")
    projects.set_project_status("submit-reconcile-race-project", "batch_running", "user-a")

    recovered_during_submit: dict[str, object] = {}

    def reconcile_during_submit(submission: dict) -> None:
        current = repository.get_item("user-a", item_id)
        assert current is not None
        assert current["current_task_id"] == f"dispatch:{submission['task_id']}"
        recovered = service._recover_dispatch_binding(current)
        assert recovered is not None
        recovered_during_submit.update(recovered)

    tm.on_submit = reconcile_during_submit
    service._advance_skips_and_dispatch("user-a", item_id)
    tm.on_submit = None

    real_task_id = tm.submissions[0]["task_id"]
    bound = repository.get_item("user-a", item_id)
    assert recovered_during_submit["current_task_id"] == real_task_id
    assert bound is not None
    assert bound["status"] == "running"
    assert bound["current_task_id"] == real_task_id
    assert bound["attempt"] == 1
    assert tm.get(real_task_id).status == "pending"
    assert tm.cancelled == []

    # Repeating the local bind after the reconciler won must remain
    # idempotent and return the already-bound item.
    rebound = service._bind_submitted_task(
        bound,
        f"dispatch:{real_task_id}",
        real_task_id,
    )
    assert rebound is not None
    assert rebound["current_task_id"] == real_task_id
    assert tm.cancelled == []


def test_submit_reconciler_bind_then_cancel_still_stops_real_task(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "submit-reconcile-cancel-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project("submit-reconcile-cancel-project", "user-a")
    projects.set_project_status("submit-reconcile-cancel-project", "batch_running", "user-a")

    def reconcile_then_cancel_during_submit(submission: dict) -> None:
        current = repository.get_item("user-a", item_id)
        assert current is not None
        recovered = service._recover_dispatch_binding(current)
        assert recovered is not None
        stopped = repository.request_item_cancel(
            "user-a",
            item_id,
            expected_version=recovered["version"],
            reason="cancel_after_reconciler_bind",
            wait_for_bound_task=True,
        )
        assert stopped is not None
        assert stopped["status"] == "running"
        assert stopped["cancel_requested"] is True
        assert stopped["current_task_id"] == submission["task_id"]

    tm.on_submit = reconcile_then_cancel_during_submit
    service._advance_skips_and_dispatch("user-a", item_id)
    tm.on_submit = None

    real_task_id = tm.submissions[0]["task_id"]
    stopped = repository.get_item("user-a", item_id)
    assert stopped is not None
    assert stopped["status"] == "running"
    assert stopped["current_task_id"] == real_task_id
    assert stopped["cancel_requested"] is True
    assert tm.get(real_task_id).status == "cancelled"
    assert tm.cancelled == [real_task_id]
    assert projects.statuses["submit-reconcile-cancel-project"] == "batch_running"

    result = service.advance_from_task(
        workflow_item_id=item_id,
        source_task_id=real_task_id,
        source_task_status="cancelled",
    )
    assert result == {"advanced": True, "reason": "stop_requested"}
    assert repository.get_item("user-a", item_id)["status"] == "cancelled"
    assert projects.statuses["submit-reconcile-cancel-project"] == "active"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "cancelled"


def test_reconciler_recovers_crash_after_submit_before_item_binding(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "submit-crash-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("submit-crash-project", "user-a")
    projects.set_project_status("submit-crash-project", "batch_running", "user-a")
    item = run["items"][0]
    planned_task_id = "abc123def456"
    reservation_id = f"dispatch:{planned_task_id}"
    reserved = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id=reservation_id,
        task_bound_at=datetime.now(timezone.utc).isoformat(),
    )
    assert reserved is not None

    # This is the exact durable state left by a process exit after submit()
    # persisted the task but before _bind_submitted_task() could run.
    tm.submit(
        "smart_edit",
        lambda: None,
        task_context={
            "user_id": "user-a",
            "project_name": "submit-crash-project",
            "step_key": "step4_smart_edit",
            "workflow_id": run["run_id"],
            "workflow_item_id": item["item_id"],
            "workflow_dispatch_id": reservation_id,
        },
        task_id_override=planned_task_id,
    )

    stats = service.reconcile_once()
    rebound = repository.get_item("user-a", item["item_id"])
    assert stats["recovered"] >= 1
    assert rebound["status"] == "running"
    assert rebound["current_task_id"] == planned_task_id
    assert rebound["attempt"] == 1
    assert len(tm.submissions) == 1

    # Cancellation also resolves the reservation first, so the real task is
    # cancelled and the project remains locked until its terminal callback.
    stopped = service.cancel_item("user-a", item["item_id"])
    assert stopped["status"] == "running"
    assert stopped["cancel_requested"] is True
    assert tm.get(planned_task_id).status == "cancelled"
    assert projects.statuses["submit-crash-project"] == "batch_running"
    service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=planned_task_id,
        source_task_status="cancelled",
    )
    assert repository.get_item("user-a", item["item_id"])["status"] == "cancelled"
    assert projects.statuses["submit-crash-project"] == "active"


def test_failed_terminal_task_closes_run_status(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "failed-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("failed-project", "user-a")
    projects.set_project_status("failed-project", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    item = _current_item(repository, run)
    tm.fail(item["current_task_id"], "真实任务失败")

    result = service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=item["current_task_id"],
        source_task_status="failed",
    )
    assert result["failed"] is True
    assert repository.get_item("user-a", item["item_id"])["status"] == "failed"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "failed"
    assert projects.statuses["failed-project"] == "batch_running"


def test_content_safety_failure_is_terminal_and_not_retryable(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "unsafe-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 3,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("unsafe-project", "user-a")
    projects.set_project_status("unsafe-project", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    item = _current_item(repository, run)
    tm.fail(item["current_task_id"], "内容安全检测未通过，请更换素材后重试。")

    service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=item["current_task_id"],
        source_task_status="failed",
    )

    failed = repository.get_item("user-a", item["item_id"])
    assert failed["status"] == "failed"
    assert failed["retry_blocked"] is True
    assert failed["failure_code"] == "CONTENT_SAFETY_VIOLATION"
    assert "终态，不可重试" in failed["error_summary"]
    enriched = service.get_run("user-a", run["run_id"])["items"][0]
    assert enriched["can_retry"] is False
    with pytest.raises(WorkflowOrchestratorError, match="不能自动重试"):
        service.retry_item("user-a", item["item_id"])


def test_missing_bound_task_fails_instead_of_waiting_forever(workflow) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "missing-task-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("missing-task-project", "user-a")
    projects.set_project_status("missing-task-project", "batch_running", "user-a")
    item = run["items"][0]
    bound = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="running",
        current_task_id="task-that-does-not-exist",
        task_bound_at=(datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
    )
    assert bound is not None

    stats = service.reconcile_once()

    failed = repository.get_item("user-a", item["item_id"])
    assert stats["recovered"] == 1
    assert failed["status"] == "failed"
    assert failed["failure_code"] == "TASK_RECORD_MISSING"
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "failed"


def test_stale_paused_copy_retry_does_not_mutate_project_document(workflow) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[{"project_name": "stale-copy-project", "copy_text": "旧文案"}],
    )
    projects.create_project("stale-copy-project", "user-a")
    item = run["items"][0]
    paused = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="paused",
        current_phase="forbidden_check",
    )
    assert paused is not None
    cancelled = repository.request_item_cancel(
        "user-a",
        item["item_id"],
        expected_version=paused["version"],
    )
    assert cancelled is not None
    before = deepcopy(projects.projects["stale-copy-project"]["steps"])
    service._require_item = lambda _user_id, _item_id: paused

    with pytest.raises(WorkflowOrchestratorError, match="状态已变化"):
        service.retry_paused_copy("user-a", item["item_id"], "新文案")

    assert projects.projects["stale-copy-project"]["steps"] == before


def test_cancel_flag_is_durable_before_pending_task_becomes_terminal(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "cancel-order-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    projects.create_project("cancel-order-project", "user-a")
    projects.set_project_status("cancel-order-project", "batch_running", "user-a")
    service._advance_skips_and_dispatch("user-a", run["items"][0]["item_id"])
    item = _current_item(repository, run)
    seen: list[dict] = []

    def advance_immediately(task_id: str) -> None:
        current = repository.get_item("user-a", item["item_id"])
        seen.append(current)
        service.advance_from_task(
            workflow_item_id=item["item_id"],
            source_task_id=task_id,
            source_task_status="cancelled",
        )

    tm.on_cancel = advance_immediately
    stopped = service.cancel_item("user-a", item["item_id"])

    assert seen and seen[0]["cancel_requested"] is True
    assert stopped["status"] == "cancelled"
    assert repository.get_item("user-a", item["item_id"])["status"] == "cancelled"
    assert projects.statuses["cancel-order-project"] == "active"


def test_reconciler_recovers_run_inserted_before_project_initialization(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[{"project_name": "init-crash-project", "copy_text": "崩溃恢复文案"}],
    )
    item = run["items"][0]
    assert item["status"] == "pending"
    assert item["current_phase"] == "copy_persist"
    assert "init-crash-project" not in projects.projects

    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", item["item_id"])
    assert stats["dispatched"] == 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert len(tm.submissions) == 1
    assert projects.statuses["init-crash-project"] == "batch_running"
    assert projects.projects["init-crash-project"]["steps"]["step1_copywriting"]["final_copy_text"] == "崩溃恢复文案"


def test_reconciler_completes_durable_paused_copy_update_lease(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "违规旧文案")
    running = _current_item(repository, run)
    tm.complete(running["current_task_id"], {"is_clean": False})
    paused = repository.compare_and_set_item(
        "user-a",
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    assert paused is not None
    staged = repository.compare_and_set_item(
        "user-a",
        paused["item_id"],
        expected_version=paused["version"],
        expected_statuses=("paused",),
        status="running",
        copy_text="恢复后的合规文案",
        current_phase=PHASE_COPY_UPDATE,
        current_task_id="internal:copy-update:crash",
        task_bound_at=datetime.now(timezone.utc).isoformat(),
    )
    assert staged is not None
    submissions_before = len(tm.submissions)

    stats = service.reconcile_once()
    recovered = repository.get_item("user-a", paused["item_id"])
    assert stats["recovered"] >= 1
    assert recovered["status"] == "running"
    assert recovered["current_phase"] == "forbidden_check"
    assert len(tm.submissions) == submissions_before + 1
    step1 = projects.projects[paused["project_name"]]["steps"]["step1_copywriting"]
    assert step1["final_copy_text"] == "恢复后的合规文案"
    assert step1["status"] == "processing"


def test_reconciler_repairs_terminal_unlock_and_finalization_crash_window(workflow) -> None:
    service, repository, _tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[{"project_name": "finalize-crash-project", "copy_text": "文案"}],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    completed = repository.compare_and_set_item(
        item["user_id"],
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="completed",
        current_step=7,
        current_phase="completed",
    )
    assert completed is not None and completed["finalized_at"] == ""

    stats = service.reconcile_once()
    finalized = repository.get_item(item["user_id"], item["item_id"])
    assert stats["finalized"] == 1
    assert finalized["finalized_at"]
    assert projects.statuses[item["project_name"]] == "active"
    assert repository.get_run(item["user_id"], run["run_id"], include_items=False)["status"] == "completed"


def test_reconciler_isolates_one_item_failure_and_continues_other_items(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {"project_name": "broken-reconcile-project", "copy_text": "文案一"},
            {"project_name": "healthy-reconcile-project", "copy_text": "文案二"},
        ],
    )
    broken_id = run["items"][0]["item_id"]
    original = service._reconcile_item

    def fail_one(item: dict, stats: dict) -> None:
        if item["item_id"] == broken_id:
            raise RuntimeError("isolated reconcile failure")
        original(item, stats)

    monkeypatch.setattr(service, "_reconcile_item", fail_one)
    service.reconcile_once()

    assert repository.get_item("user-a", broken_id)["status"] == "failed"
    healthy = repository.get_item("user-a", run["items"][1]["item_id"])
    assert healthy["status"] == "running"
    assert healthy["current_phase"] == "forbidden_check"
    assert projects.statuses["healthy-reconcile-project"] == "batch_running"
    assert len(tm.submissions) == 1


def test_reconciler_stale_exception_does_not_fail_replacement_generation(
    workflow,
    monkeypatch,
) -> None:
    service, repository, _tm, _projects = workflow
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=True),
        items=[{"project_name": "reconcile-generation-race", "copy_text": "copy"}],
    )
    original_item = run["items"][0]
    replacement: dict[str, dict] = {}

    def replace_then_fail(observed: dict, _stats: dict) -> None:
        reserved = repository.compare_and_set_item(
            observed["user_id"],
            observed["item_id"],
            expected_version=observed["version"],
            expected_statuses=("pending",),
            status="running",
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="dispatch:replacement02",
        )
        assert reserved is not None
        replacement["item"] = reserved
        raise RuntimeError("stale reconciler after replacement won")

    monkeypatch.setattr(service, "_reconcile_item", replace_then_fail)

    service.reconcile_once()
    latest = repository.get_item(original_item["user_id"], original_item["item_id"])

    assert latest == replacement["item"]
    assert latest["status"] == "running"
    assert latest["current_phase"] == PHASE_FORBIDDEN_CHECK
    assert latest["current_task_id"] == "dispatch:replacement02"
    assert latest["failure_code"] == ""
    assert latest["error_summary"] == ""


def test_reconciler_stale_exception_preserves_forbidden_rewrite_generation(
    workflow,
    monkeypatch,
) -> None:
    service, repository, _tm, _projects = workflow
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=True),
        items=[{"project_name": "reconcile-rewrite-race", "copy_text": "copy"}],
    )
    pending = run["items"][0]
    observed = repository.compare_and_set_item(
        pending["user_id"],
        pending["item_id"],
        expected_version=pending["version"],
        expected_statuses=("pending",),
        status="running",
        current_phase=PHASE_FORBIDDEN_CHECK,
        current_task_id="source-forbidden-task",
    )
    assert observed is not None
    rewrite_task_id = (
        f"{orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}"  # noqa: SLF001
        "source-forbidden-task"
    )
    replacement = repository.compare_and_set_item(
        observed["user_id"],
        observed["item_id"],
        expected_version=observed["version"],
        expected_statuses=("running",),
        current_task_id=rewrite_task_id,
    )
    assert replacement is not None

    monkeypatch.setattr(
        repository,
        "list_reconcilable_items",
        lambda **_kwargs: [observed],
    )

    def fail_stale(_item: dict, _stats: dict) -> None:
        raise RuntimeError("stale forbidden task reconcile failure")

    monkeypatch.setattr(service, "_reconcile_item", fail_stale)

    service.reconcile_once()
    latest = repository.get_item(observed["user_id"], observed["item_id"])

    assert latest == replacement
    assert latest["status"] == "running"
    assert latest["current_phase"] == PHASE_FORBIDDEN_CHECK
    assert latest["current_task_id"] == rewrite_task_id
    assert latest["failure_code"] == ""
    assert latest["error_summary"] == ""


def test_dispatch_submit_failures_are_bounded_and_close_the_run(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "submit-failure-project",
                "copy_text": "文案",
                "generated_title": "标题",
                "current_step": 4,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item_id = run["items"][0]["item_id"]
    projects.create_project("submit-failure-project", "user-a")
    projects.set_project_status("submit-failure-project", "batch_running", "user-a")
    calls = {"count": 0}

    def always_fail(*_args, **_kwargs):
        calls["count"] += 1
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(tm, "submit", always_fail)
    for _ in range(5):
        service._advance_skips_and_dispatch("user-a", item_id)

    failed = repository.get_item("user-a", item_id)
    assert calls["count"] == 3
    assert failed["status"] == "failed"
    assert failed["failure_code"] == "TASK_SUBMIT_FAILED"
    assert failed["attempt"] == 2
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "failed"


def test_retry_copy_persist_failure_creates_and_locks_missing_project(workflow) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=True))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[{"project_name": "retry-missing-project", "copy_text": "copy"}],
    )
    item = run["items"][0]
    failed = service._fail_item(item, "simulated crash before project creation")
    assert failed is not None and failed["current_phase"] == "copy_persist"
    assert "retry-missing-project" not in projects.projects

    retried = service.retry_item("user-a", item["item_id"])

    assert retried["status"] == "running"
    assert retried["current_phase"] == "forbidden_check"
    assert retried["failure_code"] == ""
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert projects.statuses["retry-missing-project"] == "batch_running"
    assert projects.projects["retry-missing-project"]["steps"]["step1_copywriting"]["final_copy_text"] == "copy"


@pytest.mark.parametrize("failed_phase", ["forbidden", "title"])
def test_step1_task_failure_mirrors_real_task_id_and_is_retryable(
    workflow,
    failed_phase: str,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "copy")
    if failed_phase == "title":
        _complete_and_advance(
            service,
            repository,
            tm,
            run,
            {"is_clean": True, "replacements": []},
        )
    item = _current_item(repository, run)
    task_id = item["current_task_id"]
    step1 = projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
    assert step1["task_id"] == task_id
    assert not str(step1["task_id"]).startswith("dispatch:")

    tm.fail(task_id, f"{failed_phase} failed")
    service.advance_from_task(
        workflow_item_id=item["item_id"],
        source_task_id=task_id,
        source_task_status="failed",
    )

    failed = _current_item(repository, run)
    step1 = projects.projects[item["project_name"]]["steps"]["step1_copywriting"]
    assert failed["status"] == "failed"
    assert step1["status"] == "failed"
    assert step1["task_id"] == task_id
    assert step1["error_message"] == f"{failed_phase} failed"

    retried = service.retry_item("user-a", item["item_id"])
    retry_task_id = retried["current_task_id"]
    assert retried["status"] == "running"
    assert retry_task_id != task_id
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["task_id"] == retry_task_id


def test_create_run_persists_single_item_initial_dispatch_prewrite_failure(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    original_update = projects.update_step
    failed_once = {"value": False}

    def fail_first_processing(name: str, step_key: str, updates: dict, user_id: str) -> dict:
        if updates.get("status") == "processing" and not failed_once["value"]:
            failed_once["value"] = True
            raise RuntimeError("project prewrite unavailable")
        return original_update(name, step_key, updates, user_id)

    monkeypatch.setattr(projects, "update_step", fail_first_processing)
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "first copy",
    )

    persisted = repository.get_run("user-a", run["run_id"], include_items=True)
    assert persisted is not None and len(persisted["items"]) == 1
    failed = persisted["items"][0]
    assert failed["failure_code"] == "INITIAL_DISPATCH_FAILED"
    assert "project prewrite unavailable" in failed["error_summary"]
    failed_step = projects.projects[failed["project_name"]]["steps"]["step1_copywriting"]
    assert failed_step["status"] == "failed"
    assert "project prewrite unavailable" in failed_step["error_message"]
    assert tm.submissions == []
    assert persisted["status"] == "failed"


def test_create_run_persists_single_item_initial_queue_submit_failure(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    original_submit = tm.submit
    failed_once = {"value": False}

    def fail_first_submit(*args, **kwargs):
        if not failed_once["value"]:
            failed_once["value"] = True
            raise RuntimeError("queue unavailable during create")
        return original_submit(*args, **kwargs)

    monkeypatch.setattr(tm, "submit", fail_first_submit)
    run = _create_source_run(
        service,
        projects,
        _snapshot(skip_after_step3=True),
        "first copy",
    )

    persisted = repository.get_run("user-a", run["run_id"], include_items=True)
    assert persisted is not None
    assert len(persisted["items"]) == 1
    failed = persisted["items"][0]
    assert failed["failure_code"] == "INITIAL_DISPATCH_FAILED"
    assert "queue unavailable during create" in failed["error_summary"]
    assert tm.submissions == []
    failed_view = next(
        item
        for item in service.get_run("user-a", run["run_id"])["items"]
        if item["item_id"] == failed["item_id"]
    )
    assert failed_view["can_retry"] is True
    failed_step = projects.projects[failed["project_name"]]["steps"]["step1_copywriting"]
    assert failed_step["status"] == "failed"
    assert failed_step["task_id"]
    assert not failed_step["task_id"].startswith("dispatch:")


def test_atomic_gpu_quota_backpressure_releases_reservation_without_attempt(workflow, monkeypatch) -> None:
    service, repository, tm, projects = workflow
    preset_id = _create_preset(repository, _snapshot(skip_after_step3=False))
    run = repository.create_run_from_preset(
        "user-a",
        preset_id=preset_id,
        items=[
            {
                "project_name": "gpu-capacity-project",
                "copy_text": "copy",
                "generated_title": "title",
                "current_step": 2,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    now = datetime.now(timezone.utc).isoformat()
    with local_db.get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO async_tasks (
                task_id, user_id, task_type, queue_name, status,
                context_json, created_at, updated_at
            ) VALUES (?, ?, 'quota-fixture', 'gpu', ?, ?, ?, ?)
            """,
            [
                ("quota-pending", "user-a", "pending", '{"workflow_item_id":"other-a"}', now, now),
                ("quota-running", "user-a", "running", '{"workflow_item_id":"other-b"}', now, now),
                ("quota-complete", "user-a", "completed", '{"workflow_item_id":"other-c"}', now, now),
            ],
        )
    assert service._pending_workflow_gpu_count("user-a") == 1
    monkeypatch.setattr(
        tm,
        "submit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(WorkflowGpuTaskQuotaExceeded()),
    )

    assert service._dispatch_pending_item("user-a", item["item_id"]) == ""

    waiting = repository.get_item("user-a", item["item_id"])
    assert waiting["status"] == "pending"
    assert waiting["current_task_id"] == ""
    assert waiting["task_bound_at"] == ""
    assert waiting["attempt"] == 0
    assert waiting["failure_code"] == ""
    step2 = projects.projects[item["project_name"]]["steps"]["step2_tts"]
    assert step2["status"] == "draft"
    assert step2["task_id"] == ""


@pytest.mark.parametrize(
    ("current_step", "expected_task_type"),
    [
        (2, "tts_v3_library_clone"),
        (3, "metahuman_generate"),
    ],
)
def test_sensitive_dispatch_pauses_and_reacceptance_resumes_without_losing_item(
    workflow,
    monkeypatch,
    current_step,
    expected_task_type,
) -> None:
    service, repository, tm, projects = workflow
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=False),
        items=[
            {
                "project_name": f"sensitive-step-{current_step}",
                "copy_text": "copy",
                "generated_title": "title",
                "current_step": current_step,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    consent_state = {"required": True}
    monkeypatch.setattr(
        service,
        "_sensitive_consent_required",
        lambda _user_id: consent_state["required"],
    )

    assert service._dispatch_pending_item("user-a", item["item_id"]) == ""
    waiting = repository.get_item("user-a", item["item_id"])
    paused_run = repository.get_run("user-a", run["run_id"], include_items=False)
    assert waiting["status"] == "pending"
    assert waiting["current_task_id"] == ""
    assert waiting["attempt"] == 0
    assert paused_run["status"] == "paused"
    assert tm.submissions == []

    blocked_stats = service.reconcile_once()
    assert blocked_stats["dispatched"] == 0
    assert repository.get_run("user-a", run["run_id"], include_items=False)["status"] == "paused"
    assert tm.submissions == []

    consent_state["required"] = False
    resumed_stats = service.reconcile_once()
    resumed = repository.get_item("user-a", item["item_id"])
    resumed_run = repository.get_run("user-a", run["run_id"], include_items=False)
    assert resumed_stats["dispatched"] == 1
    assert resumed_run["status"] == "active"
    assert resumed["status"] == "running"
    assert resumed["attempt"] == 1
    assert tm.submissions[-1]["task_type"] == expected_task_type


def test_gpu_pending_wip_delays_advance_without_attempt_then_reconciles(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    monkeypatch.setenv("WORKFLOW_GPU_PENDING_LIMIT", "1")
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=False),
        items=[
            {
                "project_name": "gpu-wip-delayed-project",
                "copy_text": "copy",
                "generated_title": "title",
                "current_step": 2,
                "current_phase": PHASE_STEP_TASK,
            }
        ],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.set_project_status(item["project_name"], "batch_running", item["user_id"])
    now = datetime.now(timezone.utc).isoformat()
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, task_type, queue_name, status,
                context_json, created_at, updated_at
            ) VALUES (?, ?, 'quota-fixture', 'gpu', 'pending', ?, ?, ?)
            """,
            ("quota-blocker", "user-a", '{"workflow_item_id":"other"}', now, now),
        )

    assert service._dispatch_pending_item("user-a", item["item_id"]) == ""
    waiting = repository.get_item("user-a", item["item_id"])
    assert waiting["status"] == "pending"
    assert waiting["attempt"] == 0
    assert tm.submissions == []

    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET status = 'completed', updated_at = ? WHERE task_id = ?",
            (datetime.now(timezone.utc).isoformat(), "quota-blocker"),
        )
    stats = service.reconcile_once()
    dispatched = repository.get_item("user-a", item["item_id"])

    assert stats["dispatched"] == 1
    assert dispatched["status"] == "running"
    assert dispatched["attempt"] == 1
    assert len(tm.submissions) == 1


def test_running_phase_pause_stops_at_next_phase_without_new_submission(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "copy")
    title_item = _complete_and_advance(
        service,
        repository,
        tm,
        run,
        {"is_clean": True, "revised_text": "copy", "replacements": []},
    )
    assert title_item["current_phase"] == "title_generate"
    assert len(tm.submissions) == 2

    requested = service.pause_item(
        "user-a",
        title_item["item_id"],
        expected_version=title_item["version"],
    )
    assert requested["status"] == "running"
    assert requested["pause_requested"] is True
    tm.complete(requested["current_task_id"], {"title": "safe title", "topics": []})
    result = service.advance_from_task(
        workflow_item_id=requested["item_id"],
        source_task_id=requested["current_task_id"],
        source_task_status="completed",
    )
    paused = repository.get_item("user-a", requested["item_id"])

    assert result["paused"] is True
    assert paused["status"] == "paused"
    assert paused["current_step"] == 2
    assert paused["current_phase"] == PHASE_STEP_TASK
    assert len(tm.submissions) == 2
    assert projects.projects[paused["project_name"]]["steps"]["step1_copywriting"]["generated_title"] == "safe title"

    resumed = service.resume_item(
        "user-a",
        paused["item_id"],
        expected_version=paused["version"],
    )
    assert resumed["status"] == "running"
    assert resumed["pause_requested"] is False
    assert tm.submissions[-1]["task_type"].startswith("tts_")


def test_unbound_item_pause_and_resume_dispatches_same_phase(workflow) -> None:
    service, repository, tm, projects = workflow
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=True),
        items=[{"project_name": "unbound-pause", "copy_text": "copy"}],
    )
    item = run["items"][0]
    paused = service.pause_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
    )
    assert paused["status"] == "paused"
    assert paused["current_phase"] == "copy_persist"
    assert tm.submissions == []

    resumed = service.resume_item(
        "user-a",
        item["item_id"],
        expected_version=paused["version"],
    )
    assert resumed["status"] == "running"
    assert resumed["current_phase"] == "forbidden_check"
    assert tm.submissions[-1]["task_type"] == "forbidden_word_check"
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "copy"


def test_pause_before_copy_persist_write_replays_lease_and_preserves_snapshot(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    snapshot = _snapshot(skip_after_step3=True)
    run = repository.create_run(
        "user-a",
        preset_snapshot=snapshot,
        items=[{"project_name": "pause-copy-persist", "copy_text": "persist me"}],
    )
    item = run["items"][0]
    original_create = service._create_project  # noqa: SLF001
    raced = {"done": False}

    def pause_then_reject_stale(staged):
        if not raced["done"]:
            raced["done"] = True
            service.pause_item(
                staged["user_id"],
                staged["item_id"],
                expected_version=staged["version"],
            )
            raise RuntimeError("simulated exact-version project guard")
        return original_create(staged)

    monkeypatch.setattr(service, "_create_project", pause_then_reject_stale)
    service._advance_skips_and_dispatch("user-a", item["item_id"])  # noqa: SLF001
    paused = repository.get_item("user-a", item["item_id"])
    project = projects.projects[item["project_name"]]

    assert paused["status"] == "paused"
    assert paused["current_phase"] == "forbidden_check"
    assert paused["failure_code"] == ""
    assert project["steps"]["step1_copywriting"]["final_copy_text"] == "persist me"
    assert "step2_tts" in project["steps"]
    assert tm.submissions == []


def test_pause_during_forbidden_rewrite_lease_persists_copy_before_stopping(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "blocked copy")
    running = _current_item(repository, run)
    source_task_id = running["current_task_id"]
    result = {
        "is_clean": False,
        "revised_text": "safe copy",
        "replacements": [{"original": "blocked", "replacement": "safe"}],
    }
    original_get = projects.get_project
    raced = {"done": False}

    def get_and_pause(name: str, user_id: str):
        project = original_get(name, user_id)
        latest = repository.get_item(user_id, running["item_id"])
        if (
            not raced["done"]
            and str(latest["current_task_id"]).startswith(
                orchestrator_module._FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX
            )
        ):
            raced["done"] = True
            service.pause_item(user_id, latest["item_id"], expected_version=latest["version"])
        return project

    monkeypatch.setattr(projects, "get_project", get_and_pause)
    tm.complete(source_task_id, result)
    service.advance_from_task(
        workflow_item_id=running["item_id"],
        source_task_id=source_task_id,
        source_task_status="completed",
    )
    service.reconcile_once()
    paused = repository.get_item("user-a", running["item_id"])

    assert paused["status"] == "paused"
    assert paused["current_phase"] == "forbidden_check"
    assert paused["current_task_id"] == ""
    assert paused["copy_text"] == "safe copy"
    assert projects.projects[paused["project_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "safe copy"
    assert len(tm.submissions) == 1


def test_pause_during_copy_update_lease_replays_write_before_stopping(
    workflow,
    monkeypatch,
) -> None:
    service, repository, tm, projects = workflow
    run = repository.create_run(
        "user-a",
        preset_snapshot=_snapshot(skip_after_step3=True),
        items=[{"project_name": "copy-update-pause", "copy_text": "old copy"}],
    )
    item = run["items"][0]
    projects.create_project(item["project_name"], item["user_id"])
    projects.update_step(
        item["project_name"],
        "step1_copywriting",
        {"final_copy_text": "old copy", "status": "paused"},
        item["user_id"],
    )
    paused = repository.compare_and_set_item(
        "user-a",
        item["item_id"],
        expected_version=item["version"],
        expected_statuses=("pending",),
        status="paused",
        current_phase="forbidden_check",
        current_task_id="",
        task_bound_at="",
    )
    original_update = projects.update_step
    raced = {"done": False}

    def pause_then_reject_stale(name, step_key, updates, user_id):
        latest = repository.get_item(user_id, item["item_id"])
        if (
            not raced["done"]
            and str(latest["current_task_id"]).startswith("internal:copy-update:")
        ):
            raced["done"] = True
            service.pause_item(user_id, item["item_id"], expected_version=latest["version"])
            raise RuntimeError("simulated exact-version project guard")
        return original_update(name, step_key, updates, user_id)

    monkeypatch.setattr(projects, "update_step", pause_then_reject_stale)
    result = service.retry_paused_copy(
        "user-a",
        item["item_id"],
        "new safe copy",
        expected_version=paused["version"],
    )

    assert result["status"] == "paused"
    assert result["pause_requested"] is True
    assert result["current_phase"] == "forbidden_check"
    assert projects.projects[item["project_name"]]["steps"]["step1_copywriting"]["final_copy_text"] == "new safe copy"
    assert tm.submissions == []


def test_pause_then_failure_retry_clears_pause_metadata(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "copy")
    running = _current_item(repository, run)
    requested = service.pause_item(
        "user-a",
        running["item_id"],
        expected_version=running["version"],
    )
    tm.fail(requested["current_task_id"], "temporary failure")
    service.advance_from_task(
        workflow_item_id=requested["item_id"],
        source_task_id=requested["current_task_id"],
        source_task_status="failed",
    )
    failed = repository.get_item("user-a", running["item_id"])
    assert failed["status"] == "failed"
    assert failed["pause_requested"] is True
    assert failed["failed_at"]

    retried = service.retry_item(
        "user-a",
        failed["item_id"],
        expected_version=failed["version"],
    )
    assert retried["status"] == "running"
    assert retried["pause_requested"] is False
    assert retried["pause_reason"] == ""
    assert retried["failed_at"] == ""


def test_failed_run_must_cancel_and_finalize_before_record_delete(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "copy")
    running = _current_item(repository, run)
    tm.fail(running["current_task_id"], "expected failure")
    service.advance_from_task(
        workflow_item_id=running["item_id"],
        source_task_id=running["current_task_id"],
        source_task_status="failed",
    )
    failed = repository.get_item("user-a", running["item_id"])
    failed_run = repository.get_run("user-a", run["run_id"], include_items=False)
    assert failed["status"] == "failed"
    assert failed_run["status"] == "failed"
    with pytest.raises(WorkflowOrchestratorError, match="cancelled before hiding"):
        service.delete_run_record(
            "user-a",
            run["run_id"],
            expected_version=failed_run["version"],
        )

    cancelled = service.cancel_item(
        "user-a",
        failed["item_id"],
        expected_version=failed["version"],
    )
    assert cancelled["status"] == "cancelled"
    cancelled = repository.get_item("user-a", failed["item_id"])
    assert cancelled["finalized_at"]
    cancelled_run = repository.get_run("user-a", run["run_id"], include_items=False)
    project_name = running["project_name"]
    deleted = service.delete_run_record(
        "user-a",
        run["run_id"],
        expected_version=cancelled_run["version"],
    )
    assert deleted["deleted"] is True
    assert repository.get_run("user-a", run["run_id"]) is None
    assert project_name in projects.projects


def test_ninety_day_record_purge_keeps_generated_project(workflow) -> None:
    service, repository, tm, projects = workflow
    run = _create_source_run(service, projects, _snapshot(skip_after_step3=True), "copy")
    running = _current_item(repository, run)
    tm.complete(running["current_task_id"], {})
    completed = repository.compare_and_set_item(
        "user-a",
        running["item_id"],
        expected_version=running["version"],
        expected_statuses=("running",),
        status="completed",
        current_phase="completed",
        current_task_id="",
        task_bound_at="",
    )
    assert completed is not None
    assert service._finalize_terminal_item(completed) is True  # noqa: SLF001
    current_run = repository.get_run("user-a", run["run_id"], include_items=False)
    assert current_run["status"] == "completed"
    project_name = running["project_name"]
    assert projects.statuses[project_name] == "active"
    old = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE workflow_runs SET completed_at = ?, updated_at = ? WHERE run_id = ?",
            (old, old, run["run_id"]),
        )

    maintained = repository.maintain_history(archive_after_days=7, delete_after_days=90)
    assert maintained == {"archived": 1, "deleted": 1}
    assert repository.get_run("user-a", run["run_id"]) is None
    assert project_name in projects.projects
    assert projects.statuses[project_name] == "active"
