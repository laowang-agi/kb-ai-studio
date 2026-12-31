"""Async task query endpoints."""

from fastapi import APIRouter, HTTPException, Query, Request

from app.api.deps import get_current_user_id, get_task_manager, require_admin_user
from app.api.schemas.task import (
    AdminTaskHistoryCleanupRequest,
    AdminTaskHistoryCleanupResult,
    AdminTaskList,
    AdminOverviewStats,
    AdminTaskRecord,
    TaskConsoleLog,
    TaskDiagnostics,
    TaskEvent,
    TaskList,
    TaskMaintenanceState,
    TaskMaintenanceUpdate,
    TaskResult,
    UserConsoleLog,
)
from app.core.local_db import get_connection
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.sensitive_consent_guard import (
    SensitiveConsentRequiredError,
    is_sensitive_task,
    require_sensitive_consent_for_user,
)

router = APIRouter()


def _load_task_queue_states(task_manager, tasks: list) -> dict[str, dict[str, int]]:
    bulk_queue_state = getattr(task_manager, "get_queue_states", None)
    if callable(bulk_queue_state):
        return bulk_queue_state(tasks)
    return {
        str(getattr(task, "task_id", "") or ""): task_manager.get_queue_state(task)
        for task in tasks
    }


def _to_task_result(info, queue_state: dict[str, int] | None = None) -> TaskResult:
    context = getattr(info, "context", None)
    if not isinstance(context, dict):
        context = {}
    queue_state = queue_state or get_task_manager().get_queue_state(info)
    return TaskResult(
        task_id=info.task_id,
        task_type=info.task_type,
        status=info.status.value,
        user_id=getattr(info, "user_id", DEFAULT_USER_ID),
        project_name=info.project_name,
        step_key=info.step_key,
        queue_name=getattr(info, "queue_name", ""),
        priority=getattr(info, "priority", 0),
        queue_position=queue_state["queue_position"],
        queue_ahead=queue_state["queue_ahead"],
        message=info.message,
        next_message=getattr(info, "next_message", ""),
        progress=info.progress,
        progress_visible=getattr(info, "progress_visible", False),
        created_at=info.created_at,
        updated_at=info.updated_at,
        result=info.result,
        error=info.error,
        error_code=str(context.get("error_code") or ""),
    )


def _to_admin_task_record(
    info,
    usernames: dict[str, str] | None = None,
    queue_states: dict[str, dict[str, int]] | None = None,
) -> AdminTaskRecord:
    context = getattr(info, "context", None)
    if not isinstance(context, dict):
        context = {}
    task_id = str(getattr(info, "task_id", "") or "")
    queue_state = (queue_states or {}).get(task_id)
    base = _to_task_result(info, queue_state)
    base_payload = base.model_dump() if hasattr(base, "model_dump") else base.dict()
    user_id = normalize_user_id(getattr(info, "user_id", DEFAULT_USER_ID))
    return AdminTaskRecord(
        **base_payload,
        username=str((usernames or {}).get(user_id) or ""),
        worker_id=getattr(info, "worker_id", ""),
        last_worker_id=str(context.get("last_worker_id") or ""),
        lease_expires_at=getattr(info, "lease_expires_at", ""),
        started_at=getattr(info, "started_at", ""),
        finished_at=getattr(info, "finished_at", ""),
        attempts=int(getattr(info, "attempts", 0) or 0),
        max_attempts=int(getattr(info, "max_attempts", 1) or 1),
    )


def _load_admin_task_extras(
    tasks: list,
) -> tuple[dict[str, str], dict[str, dict[str, int]]]:
    user_ids = sorted({normalize_user_id(getattr(task, "user_id", DEFAULT_USER_ID)) for task in tasks})
    usernames: dict[str, str] = {}
    with get_connection() as conn:
        if user_ids:
            placeholders = ",".join("?" for _ in user_ids)
            rows = conn.execute(
                f"SELECT id, username FROM auth_users WHERE id IN ({placeholders})",
                tuple(user_ids),
            ).fetchall()
            usernames = {str(row["id"]): str(row["username"] or "") for row in rows}

    queue_states = _load_task_queue_states(get_task_manager(), tasks)
    return usernames, queue_states


def _ensure_task_owner(info, user_id: str) -> None:
    task_user_id = normalize_user_id(getattr(info, "user_id", DEFAULT_USER_ID))
    current_user_id = normalize_user_id(user_id)
    if task_user_id != current_user_id:
        raise HTTPException(status_code=404, detail="任务不存在")


@router.get("/backend-output", response_model=UserConsoleLog)
@router.get("/api/backend-output", response_model=UserConsoleLog, include_in_schema=False)
def get_user_backend_output(request: Request, friendly: bool = Query(True)):
    user_id = get_current_user_id(request)
    use_friendly = bool(friendly)
    return UserConsoleLog(
        user_id=normalize_user_id(user_id),
        log=get_task_manager().get_user_console_log(user_id, friendly=use_friendly, tail_bytes=1024 * 1024),
        source="user_console_friendly" if use_friendly else "user_console_raw",
    )


@router.delete("/backend-output")
@router.delete("/api/backend-output", include_in_schema=False)
def clear_user_backend_output(request: Request):
    user_id = get_current_user_id(request)
    get_task_manager().clear_user_console_log(user_id)
    return {"message": "后端输出已清空"}


@router.get("/tasks", response_model=TaskList)
@router.get("/api/tasks", response_model=TaskList, include_in_schema=False)
def list_my_tasks(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    status: str = "",
):
    user_id = get_current_user_id(request)
    task_manager = get_task_manager()
    tasks = task_manager.list_recent(limit=limit, user_id=user_id, status=status)
    queue_states = _load_task_queue_states(task_manager, tasks)
    return TaskList(
        tasks=[
            _to_task_result(
                info,
                queue_states.get(str(getattr(info, "task_id", "") or "")),
            )
            for info in tasks
        ]
    )


@router.get("/tasks/{task_id}", response_model=TaskResult)
@router.get("/api/tasks/{task_id}", response_model=TaskResult, include_in_schema=False)
def get_task(task_id: str, request: Request):
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    _ensure_task_owner(info, get_current_user_id(request))
    return _to_task_result(info)


@router.get("/tasks/{task_id}/events", response_model=list[TaskEvent])
@router.get("/api/tasks/{task_id}/events", response_model=list[TaskEvent], include_in_schema=False)
def get_task_events(task_id: str, request: Request):
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    user_id = get_current_user_id(request)
    _ensure_task_owner(info, user_id)
    return tm.list_events(task_id, user_id)


@router.get("/tasks/{task_id}/console-log", response_model=TaskConsoleLog)
@router.get("/api/tasks/{task_id}/console-log", response_model=TaskConsoleLog, include_in_schema=False)
def get_task_console_log(task_id: str, request: Request):
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    user_id = get_current_user_id(request)
    _ensure_task_owner(info, user_id)
    return TaskConsoleLog(
        task_id=task_id,
        user_id=normalize_user_id(getattr(info, "user_id", DEFAULT_USER_ID)),
        log=tm.get_console_log(task_id, user_id, friendly=True, tail_bytes=256 * 1024),
        source="task_console_friendly",
    )


@router.get("/tasks/{task_id}/diagnostics", response_model=TaskDiagnostics)
@router.get("/api/tasks/{task_id}/diagnostics", response_model=TaskDiagnostics, include_in_schema=False)
def get_task_diagnostics(task_id: str, request: Request):
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    user_id = get_current_user_id(request)
    _ensure_task_owner(info, user_id)
    return TaskDiagnostics(**tm.get_task_diagnostics(task_id, user_id))


@router.get("/projects/{project_name}/active-task", response_model=TaskResult)
@router.get("/api/projects/{project_name}/active-task", response_model=TaskResult, include_in_schema=False)
def get_project_active_task(project_name: str, request: Request):
    tm = get_task_manager()
    info = tm.get_active_for_project(project_name, get_current_user_id(request))
    if info is None:
        raise HTTPException(status_code=404, detail="项目当前没有进行中的任务")
    return _to_task_result(info)


@router.get("/api/admin/tasks", response_model=AdminTaskList)
def list_admin_tasks(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user_id: str = "",
    status: str = "",
    queue: str = "",
    q: str = "",
    date_from: str = "",
    date_to: str = "",
):
    require_admin_user(request)
    tasks, total = get_task_manager().list_admin_tasks(
        limit=limit,
        offset=offset,
        user_id=user_id,
        status=status,
        queue_name=queue,
        q=q,
        date_from=date_from,
        date_to=date_to,
    )
    usernames, queue_states = _load_admin_task_extras(tasks)
    return AdminTaskList(
        tasks=[_to_admin_task_record(info, usernames, queue_states) for info in tasks],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/api/admin/tasks/cleanup", response_model=AdminTaskHistoryCleanupResult)
def cleanup_admin_task_history(payload: AdminTaskHistoryCleanupRequest, request: Request):
    require_admin_user(request)
    try:
        result = get_task_manager().cleanup_admin_task_history(
            scope=payload.scope,
            dry_run=payload.dry_run,
            status=payload.status,
            queue_name=payload.queue_name,
            user_id=payload.user_id,
            q=payload.q,
            date_from=payload.date_from,
            date_to=payload.date_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AdminTaskHistoryCleanupResult(**result)


@router.get("/api/admin/overview", response_model=AdminOverviewStats)
def get_admin_overview(request: Request):
    require_admin_user(request)
    return AdminOverviewStats(**get_task_manager().admin_overview_counts())


@router.get("/api/admin/task-maintenance", response_model=TaskMaintenanceState)
def get_admin_task_maintenance(request: Request):
    require_admin_user(request)
    return TaskMaintenanceState(**get_task_manager().get_submission_maintenance_state())


@router.post("/api/admin/task-maintenance", response_model=TaskMaintenanceState)
def update_admin_task_maintenance(payload: TaskMaintenanceUpdate, request: Request):
    require_admin_user(request)
    return TaskMaintenanceState(
        **get_task_manager().set_submission_maintenance_state(
            bool(payload.enabled),
            payload.message,
        )
    )


@router.get("/api/admin/tasks/{task_id}/events", response_model=list[TaskEvent])
def list_admin_task_events(task_id: str, request: Request):
    require_admin_user(request)
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return tm.list_events(task_id)


@router.get("/api/admin/tasks/{task_id}/console-log", response_model=TaskConsoleLog)
def get_admin_task_console_log(task_id: str, request: Request):
    require_admin_user(request)
    tm = get_task_manager()
    info = tm.get(task_id)
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return TaskConsoleLog(
        task_id=task_id,
        user_id=normalize_user_id(getattr(info, "user_id", DEFAULT_USER_ID)),
        log=tm.get_console_log(task_id),
    )


@router.post("/api/admin/tasks/{task_id}/retry", response_model=AdminTaskRecord)
def retry_admin_task(task_id: str, request: Request):
    require_admin_user(request)
    tm = get_task_manager()
    existing = tm.get(task_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    existing_status = getattr(existing, "status", "")
    existing_status = str(getattr(existing_status, "value", existing_status) or "")
    existing_context = getattr(existing, "context", None)
    is_workflow_task = bool(
        isinstance(existing_context, dict)
        and str(existing_context.get("workflow_item_id") or "").strip()
    )
    if (
        existing_status in {"failed", "cancelled"}
        and not is_workflow_task
        and is_sensitive_task(
            str(getattr(existing, "task_type", "") or ""),
            str(getattr(existing, "handler_name", "") or ""),
        )
    ):
        try:
            require_sensitive_consent_for_user(
                normalize_user_id(getattr(existing, "user_id", DEFAULT_USER_ID))
            )
        except SensitiveConsentRequiredError as exc:
            raise HTTPException(status_code=428, detail=exc.detail) from exc
    try:
        info = tm.retry_admin_task(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    usernames, queue_states = _load_admin_task_extras([info])
    return _to_admin_task_record(info, usernames, queue_states)


@router.post("/api/admin/tasks/{task_id}/cancel", response_model=AdminTaskRecord)
def cancel_admin_task(task_id: str, request: Request):
    require_admin_user(request)
    tm = get_task_manager()
    try:
        info = tm.cancel_admin_task(task_id)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}. 当前版本只支持安全取消排队任务，运行中的 GPU 推理任务不会被强制中断。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if info is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    usernames, queue_states = _load_admin_task_extras([info])
    return _to_admin_task_record(info, usernames, queue_states)
