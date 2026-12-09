from __future__ import annotations

import asyncio
import importlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.schemas.video_editing import (
    SmartEditingTaskRequest,
    SmartEditStaleTaskReconcileRequest,
)
from app.services.material_service import MaterialService
from app.services.video_editing_service import VideoEditingService


@pytest.fixture(scope="module")
def video_editing_router(tmp_path_factory):
    module_name = "app.api.routers.video_editing"
    existing_module = sys.modules.get(module_name)
    if existing_module is not None:
        yield existing_module
        return

    from app.api import deps, task_registry
    from app.api import routers as routers_package
    from app.core import local_db

    original_env = {
        name: os.environ.get(name) for name in ("APP_DATA_DIR", "APP_DB_PATH")
    }
    original_db_path = local_db._db_initialized_path
    original_dirs_ready = local_db._storage_dirs_ready
    original_project_service = deps._project_service
    original_tasks = dict(task_registry._tasks_by_name)
    original_names = dict(task_registry._names_by_callable)
    test_root = tmp_path_factory.mktemp("manual-pip-router")
    test_data_dir = test_root / "data"
    test_data_dir.mkdir(parents=True, exist_ok=True)

    os.environ["APP_DATA_DIR"] = str(test_data_dir)
    os.environ["APP_DB_PATH"] = str(test_data_dir / "app.db")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    for task_name in ("smart_editing", "smart_edit_manual_timeline"):
        registered = task_registry._tasks_by_name.pop(task_name, None)
        if registered is not None:
            task_registry._names_by_callable.pop(registered.fn, None)

    imported_module = None
    try:
        imported_module = importlib.import_module(module_name)
        yield imported_module
    finally:
        if imported_module is not None:
            sys.modules.pop(module_name, None)
            if getattr(routers_package, "video_editing", None) is imported_module:
                delattr(routers_package, "video_editing")
        task_registry._tasks_by_name.clear()
        task_registry._tasks_by_name.update(original_tasks)
        task_registry._names_by_callable.clear()
        task_registry._names_by_callable.update(original_names)
        deps._project_service = original_project_service
        local_db._db_initialized_path = original_db_path
        local_db._storage_dirs_ready = original_dirs_ready
        for name, original_value in original_env.items():
            if original_value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = original_value


class _MaterialLookup:
    def __init__(self, *, owner_id: str, material_id: str, material_path: Path) -> None:
        self.owner_id = owner_id
        self.material_id = material_id
        self.material_path = material_path
        self.by_id_calls: list[tuple[str, str]] = []
        self.library_path_calls: list[tuple[str, str, str]] = []
        self.validated_path_calls: list[tuple[str, str]] = []

    def get_library_list(self, user_id: str):
        return ["测试素材库"] if user_id == self.owner_id else []

    def get_material_file_path(self, library_name: str, material_id: str, *, kind: str, user_id: str):
        self.library_path_calls.append((library_name, material_id, user_id))
        if (
            user_id == self.owner_id
            and library_name == "测试素材库"
            and material_id == self.material_id
            and kind == "video"
        ):
            return self.material_path
        return None

    def get_material_video_file_path_by_id(self, material_id: str, *, user_id: str):
        self.by_id_calls.append((material_id, user_id))
        if user_id == self.owner_id and material_id == self.material_id:
            return self.material_path
        return None

    def validate_user_material_file_path(self, path_value: str | Path, user_id: str):
        self.validated_path_calls.append((str(path_value), user_id))
        if user_id == self.owner_id and Path(path_value) == self.material_path:
            return self.material_path
        return None


def _library_match(**updates):
    match = {
        "segment_id": "seg-1",
        "material_id": "mat-1",
        "material_source": "library",
        "material_path": "",
        "start": 1.0,
        "end": 2.5,
    }
    match.update(updates)
    return match


def test_material_id_fallback_remains_scoped_to_current_user(tmp_path, monkeypatch):
    service = MaterialService(tmp_path)
    relative_path = Path("owner") / "测试素材库" / "mat-1" / "clip.mp4"
    material_path = service.materials_dir / relative_path
    material_path.parent.mkdir(parents=True)
    material_path.write_bytes(b"video")
    calls: list[tuple[str, str]] = []

    def get_row(material_id: str, user_id: str):
        calls.append((material_id, user_id))
        if material_id == "mat-1" and user_id == "owner":
            return {"file_path": str(relative_path)}
        return None

    monkeypatch.setattr(service, "_get_material_row", get_row)

    assert service.get_material_video_file_path_by_id("mat-1", "owner") == material_path
    assert service.get_material_video_file_path_by_id("mat-1", "other-user") is None
    assert calls == [("mat-1", "owner"), ("mat-1", "other-user")]


@pytest.mark.parametrize(
    "stored_path",
    [
        "../outside.mp4",
        "owner/../../outside.mp4",
        r"owner\..\other-user\clip.mp4",
    ],
)
def test_material_db_path_traversal_is_rejected(tmp_path, stored_path):
    service = MaterialService(tmp_path / "data")
    outside_path = service.materials_dir / "outside.mp4"
    outside_path.parent.mkdir(parents=True, exist_ok=True)
    outside_path.write_bytes(b"outside")

    assert service._resolve_material_asset_path(stored_path, "owner") is None


def test_material_db_absolute_path_is_rejected_even_inside_user_root(tmp_path):
    service = MaterialService(tmp_path / "data")
    inside_path = service._user_materials_dir("owner") / "library" / "mat-1" / "clip.mp4"
    inside_path.parent.mkdir(parents=True, exist_ok=True)
    inside_path.write_bytes(b"video")

    assert service._resolve_material_asset_path(str(inside_path), "owner") is None
    assert (
        service._resolve_material_asset_path("library/mat-1/clip.mp4", "owner")
        == inside_path.resolve()
    )


def test_legacy_mobile_library_match_without_library_name_uses_safe_user_fallback(tmp_path):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    lookup = _MaterialLookup(owner_id="user-a", material_id="mat-1", material_path=material_path)
    service.material_service = lookup

    result = service.resolve_manual_picture_in_picture_matches(
        None,
        [_library_match()],
        "user-a",
    )

    assert result["success"] is True
    assert result["matches"][0]["material_path"] == str(material_path)
    assert lookup.by_id_calls == [("mat-1", "user-a")]


def test_server_resolved_library_match_revalidates_path_without_second_db_lookup(tmp_path):
    material_path = tmp_path / "materials" / "user-a" / "clip.mp4"
    material_path.parent.mkdir(parents=True)
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    lookup = _MaterialLookup(owner_id="user-a", material_id="mat-1", material_path=material_path)
    service.material_service = lookup

    initial = service.resolve_manual_picture_in_picture_matches(
        "测试素材库",
        [_library_match()],
        "user-a",
    )
    prepared_match = {
        **initial["matches"][0],
        "_server_resolved": True,
    }
    worker_result = service.resolve_manual_picture_in_picture_matches(
        "测试素材库",
        [prepared_match],
        "user-a",
    )

    assert initial["success"] is True
    assert worker_result["success"] is True
    assert lookup.library_path_calls == [("测试素材库", "mat-1", "user-a")]
    assert lookup.validated_path_calls == [(str(material_path), "user-a")]


def test_library_id_fallback_never_resolves_another_users_material(tmp_path):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    lookup = _MaterialLookup(owner_id="owner", material_id="mat-1", material_path=material_path)
    service.material_service = lookup

    result = service.resolve_manual_picture_in_picture_matches(
        None,
        [_library_match()],
        "requester",
    )

    assert result["success"] is False
    assert result["code"] == "manual_pip_material_not_found"
    assert "当前账号" in result["message"]
    assert lookup.by_id_calls == [("mat-1", "requester")]


def test_project_material_uses_only_explicit_path_even_with_stale_library_name(tmp_path):
    material_path = tmp_path / "project-clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)

    class ProjectOnlyLookup:
        def get_library_list(self, _user_id: str):
            raise AssertionError("project material must not require a library lookup")

    service.material_service = ProjectOnlyLookup()
    result = service.resolve_manual_picture_in_picture_matches(
        "已删除的素材库",
        [
            _library_match(
                material_id="mpip-1",
                material_source="project",
                material_path=str(material_path),
            )
        ],
        "user-a",
    )

    assert result["success"] is True
    assert result["matches"][0]["material_path"] == str(material_path)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("not-a-number", 2),
        (1, 1),
        (-1, 2),
        (1, float("inf")),
    ],
)
def test_invalid_manual_timeline_range_has_precise_error(tmp_path, start, end):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    service.material_service = _MaterialLookup(
        owner_id="user-a",
        material_id="mat-1",
        material_path=material_path,
    )

    result = service.resolve_manual_picture_in_picture_matches(
        "测试素材库",
        [_library_match(start=start, end=end)],
        "user-a",
    )

    assert result["success"] is False
    assert result["code"] == "manual_pip_time_range_invalid"
    assert "时间范围无效" in result["message"]


def test_task_endpoint_rejects_empty_manual_matches_before_gpu_submission(
    monkeypatch,
    video_editing_router,
):
    class RejectSubmit:
        def submit(self, *_args, **_kwargs):
            raise AssertionError("invalid manual PIP must not enter the task queue")

    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(video_editing_router, "get_task_manager", lambda: RejectSubmit())
    payload = SmartEditingTaskRequest(
        project_name="project-a",
        enable_pip=True,
        pip_mode="manual",
        manual_matches=[],
    )

    with pytest.raises(HTTPException) as raised:
        asyncio.run(video_editing_router.smart_editing_task(SimpleNamespace(), payload))

    assert raised.value.status_code == 422
    assert raised.value.detail == {
        "code": "manual_pip_matches_required",
        "message": "手动画中画未选择任何素材，请先为至少一个片段选择素材",
    }


def test_task_endpoint_accepts_legacy_mobile_library_match_without_library_name(
    monkeypatch,
    tmp_path,
    video_editing_router,
):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    service.material_service = _MaterialLookup(
        owner_id="user-a",
        material_id="mat-1",
        material_path=material_path,
    )
    submitted: dict = {}

    class TaskManager:
        def submit(self, task_type, handler, payload, **kwargs):
            submitted.update(
                {
                    "task_type": task_type,
                    "handler": handler,
                    "payload": payload,
                    "kwargs": kwargs,
                }
            )
            return "task-1"

    class ProjectService:
        def update_step(self, project_name, step_key, updates, user_id):
            submitted["project_update"] = (project_name, step_key, updates, user_id)

    monkeypatch.setattr(video_editing_router, "video_editing_service", service)
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(video_editing_router, "get_task_manager", lambda: TaskManager())
    monkeypatch.setattr(video_editing_router, "project_service", ProjectService())
    monkeypatch.setattr(
        video_editing_router,
        "_resolve_smart_edit_reference_text",
        lambda _project_name, _payload, _user_id: "",
    )
    monkeypatch.setattr(
        video_editing_router,
        "_attach_smart_edit_srt_cache",
        lambda _project_name, _payload, _user_id: None,
    )
    payload = SmartEditingTaskRequest(
        project_name="project-a",
        enable_pip=True,
        pip_mode="manual",
        manual_matches=[_library_match()],
    )

    created = asyncio.run(video_editing_router.smart_editing_task(SimpleNamespace(), payload))

    assert created.task_id == "task-1"
    assert submitted["task_type"] == "smart_editing"
    assert submitted["payload"]["user_id"] == "user-a"
    assert submitted["payload"]["library_name"] is None
    assert submitted["payload"]["manual_matches"][0]["material_path"] == str(material_path)
    assert submitted["payload"]["manual_matches"][0]["_server_resolved"] is True


def test_task_endpoint_submits_named_library_match_with_user_scoped_resolved_path(
    monkeypatch,
    tmp_path,
    video_editing_router,
):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    service.material_service = _MaterialLookup(
        owner_id="user-a",
        material_id="mat-1",
        material_path=material_path,
    )
    submitted: dict = {}

    class TaskManager:
        def submit(self, task_type, handler, payload, **kwargs):
            submitted["task_type"] = task_type
            submitted["payload"] = payload
            return "task-2"

    class ProjectService:
        def update_step(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(video_editing_router, "video_editing_service", service)
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(video_editing_router, "get_task_manager", lambda: TaskManager())
    monkeypatch.setattr(video_editing_router, "project_service", ProjectService())
    monkeypatch.setattr(
        video_editing_router,
        "_resolve_smart_edit_reference_text",
        lambda _project_name, _payload, _user_id: "",
    )
    monkeypatch.setattr(
        video_editing_router,
        "_attach_smart_edit_srt_cache",
        lambda _project_name, _payload, _user_id: None,
    )
    payload = SmartEditingTaskRequest(
        project_name="project-a",
        enable_pip=True,
        pip_mode="manual",
        library_name="测试素材库",
        manual_matches=[_library_match()],
    )

    created = asyncio.run(video_editing_router.smart_editing_task(SimpleNamespace(), payload))

    assert created.task_id == "task-2"
    assert submitted["task_type"] == "smart_editing"
    assert submitted["payload"]["user_id"] == "user-a"
    assert submitted["payload"]["library_name"] == "测试素材库"
    assert submitted["payload"]["manual_matches"][0]["material_path"] == str(material_path)
    assert submitted["payload"]["manual_matches"][0]["_server_resolved"] is True


def test_task_endpoint_rejects_missing_named_library_before_gpu_submission(
    monkeypatch,
    tmp_path,
    video_editing_router,
):
    material_path = tmp_path / "clip.mp4"
    material_path.write_bytes(b"video")
    service = VideoEditingService(data_dir=tmp_path)
    service.material_service = _MaterialLookup(
        owner_id="user-a",
        material_id="mat-1",
        material_path=material_path,
    )

    class RejectSubmit:
        def submit(self, *_args, **_kwargs):
            raise AssertionError("missing material library must not enter the task queue")

    monkeypatch.setattr(video_editing_router, "video_editing_service", service)
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(video_editing_router, "get_task_manager", lambda: RejectSubmit())
    payload = SmartEditingTaskRequest(
        project_name="project-a",
        enable_pip=True,
        pip_mode="manual",
        library_name="不存在的素材库",
        manual_matches=[_library_match()],
    )

    with pytest.raises(HTTPException) as raised:
        asyncio.run(video_editing_router.smart_editing_task(SimpleNamespace(), payload))

    assert raised.value.status_code == 422
    assert raised.value.detail == {
        "code": "manual_pip_library_not_found",
        "message": "手动画中画素材库“不存在的素材库”不存在或已被删除，请重新选择素材",
    }


def test_route_preflight_rejects_other_users_project_material_path(
    monkeypatch,
    tmp_path,
    video_editing_router,
):
    data_dir = tmp_path / "data"
    owner_path = (
        data_dir
        / "projects"
        / "_users"
        / "owner"
        / "project-a"
        / "step4"
        / "manual_pip_materials"
        / "mpip-1"
        / "clip.mp4"
    )
    owner_path.parent.mkdir(parents=True)
    owner_path.write_bytes(b"video")
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    payload = {
        "enable_pip": True,
        "pip_mode": "manual",
        "manual_matches": [
            {
                "segment_id": "seg-1",
                "material_id": "mpip-1",
                "material_source": "project",
                "material_path": str(owner_path),
                "start": 1,
                "end": 2,
            }
        ],
    }

    with pytest.raises(HTTPException) as raised:
        video_editing_router._prepare_manual_pip_payload(payload, "requester")

    assert raised.value.status_code == 403


def _insert_async_task(
    *,
    task_id: str,
    user_id: str,
    project_name: str,
    status: str,
    step_key: str = "step4_smart_edit",
) -> None:
    from app.core.local_db import get_connection

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, user_id, project_name, step_key, task_type,
                status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'smart_editing', ?, ?, ?)
            """,
            (
                task_id,
                user_id,
                project_name,
                step_key,
                status,
                "2026-07-27T20:00:00+08:00",
                "2026-07-27T20:00:00+08:00",
            ),
        )


def _reconcile_payload(
    *,
    project_name: str,
    task_id: str,
    task_kind: str = "smart_editing",
    error_message: str = "任务记录已丢失",
):
    return SmartEditStaleTaskReconcileRequest(
        project_name=project_name,
        task_id=task_id,
        task_kind=task_kind,
        error_message=error_message,
    )


def test_reconcile_matching_smart_edit_task_id_clears_only_that_generation(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-smart"
    project_name = "stale-smart-same-id"
    task_id = "stale-smart-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "error_message": "",
        },
        user_id,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is True
    assert step["status"] == "error"
    assert step["task_id"] == ""
    assert step["error_message"] == "任务记录已丢失"


@pytest.mark.parametrize("task_status", ["failed", "cancelled"])
def test_reconcile_scoped_failed_or_cancelled_task_row_is_allowed(
    monkeypatch,
    video_editing_router,
    task_status,
):
    user_id = f"user-terminal-{task_status}"
    project_name = f"terminal-{task_status}"
    task_id = f"terminal-{task_status}-001"
    frontend_message = f"前端确认任务已{task_status}"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "error_message": "",
        },
        user_id,
    )
    _insert_async_task(
        task_id=task_id,
        user_id=user_id,
        project_name=project_name,
        status=task_status,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(
                project_name=project_name,
                task_id=task_id,
                error_message=frontend_message,
            ),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is True
    assert step["status"] == "error"
    assert step["task_id"] == ""
    assert step["error_message"] == frontend_message


@pytest.mark.parametrize("task_status", ["pending", "running", "completed"])
def test_reconcile_scoped_pending_running_or_completed_task_row_is_blocked(
    monkeypatch,
    video_editing_router,
    task_status,
):
    user_id = f"user-active-{task_status}"
    project_name = f"active-{task_status}"
    task_id = f"active-{task_status}-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "error_message": "",
        },
        user_id,
    )
    _insert_async_task(
        task_id=task_id,
        user_id=user_id,
        project_name=project_name,
        status=task_status,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is False
    assert step["status"] == "processing"
    assert step["task_id"] == task_id
    assert "error_message" not in step


@pytest.mark.parametrize(
    ("scope_suffix", "foreign_user", "foreign_project"),
    [
        ("other-user", "another-user", "scoped-current-other-user"),
        ("other-project", "user-scope-other-project", "another-project"),
    ],
)
def test_reconcile_same_task_id_in_another_scope_does_not_block_current_project(
    monkeypatch,
    video_editing_router,
    scope_suffix,
    foreign_user,
    foreign_project,
):
    user_id = (
        "user-scope-other-project"
        if scope_suffix == "other-project"
        else "user-scope-current"
    )
    project_name = f"scoped-current-{scope_suffix}"
    task_id = f"scoped-shared-{scope_suffix}"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
        },
        user_id,
    )
    _insert_async_task(
        task_id=task_id,
        user_id=foreign_user,
        project_name=foreign_project,
        status="running",
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is True
    assert step["status"] == "error"
    assert step["task_id"] == ""


def test_reconcile_old_smart_task_id_does_not_overwrite_new_generation(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-new"
    project_name = "stale-smart-new-id"
    current_task_id = "current-smart-002"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": current_task_id,
            "error_message": "",
        },
        user_id,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(
                project_name=project_name,
                task_id="older-smart-001",
            ),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is False
    assert step["status"] == "processing"
    assert step["task_id"] == current_task_id


def test_reconcile_same_smart_task_id_does_not_clear_nonprocessing_state(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-finished"
    project_name = "smart-task-already-finished"
    task_id = "finished-smart-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": True,
            "status": "completed",
            "task_id": task_id,
            "generated_video_url": "/api/video/final.mp4",
        },
        user_id,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is False
    assert step["completed"] is True
    assert step["status"] == "completed"
    assert step["task_id"] == task_id
    assert step["generated_video_url"] == "/api/video/final.mp4"


def test_reconcile_existing_task_never_clears_project_state(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-existing"
    project_name = "smart-task-still-exists"
    task_id = "existing-smart-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "error_message": "",
        },
        user_id,
    )
    _insert_async_task(
        task_id=task_id,
        user_id=user_id,
        project_name=project_name,
        status="running",
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is False
    assert step["status"] == "processing"
    assert step["task_id"] == task_id


def test_reconcile_manual_timeline_requires_matching_processing_generation(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-manual"
    project_name = "stale-manual-timeline"
    task_id = "manual-stale-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": True,
            "status": "completed",
            "generated_video_url": "/api/video-editing/project-video/stale-manual-timeline/final.mp4",
            "project_video_path": "/data/projects/stale-manual-timeline/04_smart_edit/final.mp4",
            "manual_timeline_task_id": task_id,
            "manual_timeline_source": "processing",
            "manual_timeline_error": "",
        },
        user_id,
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(
                project_name=project_name,
                task_id=task_id,
                task_kind="manual_timeline",
            ),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is True
    assert step["manual_timeline_task_id"] == ""
    assert step["manual_timeline_source"] == "error"
    assert step["manual_timeline_error"] == "任务记录已丢失"
    assert step["completed"] is True
    assert step["status"] == "completed"
    assert step["generated_video_url"].endswith("/final.mp4")
    assert step["project_video_path"].endswith("/final.mp4")


def test_reconcile_atomic_cas_refuses_scoped_pending_task_row(
    monkeypatch,
    video_editing_router,
):
    user_id = "user-reconcile-race"
    project_name = "stale-race-guard"
    task_id = "race-smart-001"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "error_message": "",
        },
        user_id,
    )
    _insert_async_task(
        task_id=task_id,
        user_id=user_id,
        project_name=project_name,
        status="pending",
    )
    monkeypatch.setattr(video_editing_router, "get_current_user_id", lambda _request: user_id)

    response = asyncio.run(
        video_editing_router.reconcile_stale_smart_edit_task(
            SimpleNamespace(),
            _reconcile_payload(project_name=project_name, task_id=task_id),
        )
    )

    step = response.project["steps"]["step4_smart_edit"]
    assert response.reconciled is False
    assert step["status"] == "processing"
    assert step["task_id"] == task_id


def test_reconcile_is_scoped_to_current_user(
    monkeypatch,
    video_editing_router,
):
    owner_id = "user-reconcile-owner"
    project_name = "stale-user-isolation"
    task_id = "owner-smart-001"
    service = video_editing_router.project_service
    service.create_project(project_name, owner_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
        },
        owner_id,
    )
    monkeypatch.setattr(
        video_editing_router,
        "get_current_user_id",
        lambda _request: "different-user",
    )

    with pytest.raises(HTTPException) as raised:
        asyncio.run(
            video_editing_router.reconcile_stale_smart_edit_task(
                SimpleNamespace(),
                _reconcile_payload(project_name=project_name, task_id=task_id),
            )
        )

    assert raised.value.status_code == 404
    owner_step = service.get_project(project_name, owner_id)["steps"]["step4_smart_edit"]
    assert owner_step["task_id"] == task_id
    assert owner_step["status"] == "processing"


@pytest.mark.parametrize(
    ("pip_mode", "expected_source"),
    [
        ("manual", "asr"),
        ("auto", ""),
    ],
)
def test_successful_smart_edit_clears_manual_timeline_error_and_normalizes_source(
    video_editing_router,
    pip_mode,
    expected_source,
):
    user_id = f"user-success-{pip_mode}"
    project_name = f"smart-success-{pip_mode}"
    service = video_editing_router.project_service
    service.create_project(project_name, user_id)
    service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "manual_timeline_task_id": "old-manual-task",
            "manual_timeline_source": "error",
            "manual_timeline_error": "旧时间线失败",
        },
        user_id,
    )
    request_payload = video_editing_router._build_step4_processing_updates(
        task_id="completed-smart-task",
        payload={"pip_mode": pip_mode},
    )

    video_editing_router._finalize_step4_project_state(
        project_name,
        request_payload,
        {},
        user_id,
    )

    step = service.get_project(project_name, user_id)["steps"]["step4_smart_edit"]
    assert step["status"] == "completed"
    assert step["manual_timeline_error"] == ""
    assert step["manual_timeline_task_id"] == ""
    assert step["manual_timeline_source"] == expected_source


def test_starting_new_smart_edit_clears_previous_manual_timeline_error(
    video_editing_router,
):
    updates = video_editing_router._build_step4_processing_updates(
        task_id="new-smart-task",
        payload={},
    )

    assert updates["manual_timeline_error"] == ""
