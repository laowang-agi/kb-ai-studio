"""Background workflow orchestration routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_current_user_id, require_sensitive_consent
from app.api.schemas.workflow import (
    WorkflowCreateRequest,
    WorkflowCopyRetryRequest,
    WorkflowItemActionRequest,
    WorkflowItemExecutionLog,
    WorkflowPreflightRequest,
)
from app.api.task_registry import register_task_handler
from app.services.workflow_orchestrator import (
    WorkflowOrchestratorError,
    WorkflowPreflightError,
    WorkflowQuotaError,
    get_workflow_orchestrator,
    run_subtitle_keyword_task,
)
from app.services.workflow_repository import WorkflowRepository


router = APIRouter()


def _public_run(value: dict) -> dict:
    """Keep the 2.5s queue poll compact and free of frozen configuration blobs."""

    result = dict(value)
    result["source_project_name"] = str(
        result.get("source_project_name") or result.get("preset_name") or ""
    )
    result.pop("preset_snapshot", None)
    result.pop("user_id", None)
    result.pop("client_request_id", None)
    result["items"] = [
        {key: field for key, field in dict(item).items() if key != "user_id"}
        for item in result.get("items") or []
        if isinstance(item, dict)
    ]
    return result


@register_task_handler("workflow_advance", queue_name="io")
def _run_workflow_advance_task(_task_id: str, payload: dict) -> dict:
    return get_workflow_orchestrator().advance_from_task(
        workflow_item_id=str(payload.get("workflow_item_id") or ""),
        source_task_id=str(payload.get("source_task_id") or ""),
        source_task_status=str(payload.get("source_task_status") or ""),
    )


@register_task_handler("subtitle_extract_keywords", queue_name="io")
def _run_subtitle_extract_keywords_task(task_id: str, payload: dict) -> dict:
    return run_subtitle_keyword_task(task_id, payload)


@router.post("/workflows/preflight")
async def preflight_workflow(payload: WorkflowPreflightRequest, request: Request):
    user_id = get_current_user_id(request)
    try:
        result = await run_in_threadpool(
            get_workflow_orchestrator().preflight,
            user_id,
            payload.source_project_name,
            payload.client_request_id or "",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (WorkflowOrchestratorError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {**result, "item_count": 1}


@router.post("/workflows", status_code=202)
async def create_workflow(payload: WorkflowCreateRequest, request: Request):
    user_id = require_sensitive_consent(request)
    try:
        run = await run_in_threadpool(
            get_workflow_orchestrator().create_run,
            user_id,
            source_project_name=payload.source_project_name,
            client_request_id=payload.client_request_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowQuotaError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except WorkflowPreflightError as exc:
        raise HTTPException(status_code=422, detail=exc.result) from exc
    except (WorkflowOrchestratorError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _public_run(run)


@router.get("/workflows")
def list_workflows(
    request: Request,
    group: str = "all",
    query: str = "",
    page: int = 1,
    page_size: int = 20,
):
    try:
        result = get_workflow_orchestrator().query_runs(
            get_current_user_id(request),
            group=group,
            query=query,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**result, "runs": [_public_run(run) for run in result["runs"]]}


@router.get("/workflows/{run_id}")
def get_workflow(run_id: str, request: Request):
    try:
        return _public_run(
            get_workflow_orchestrator().get_run(get_current_user_id(request), run_id)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/workflows/{run_id}/items/{item_id}/execution-log",
    response_model=WorkflowItemExecutionLog,
)
def get_workflow_item_execution_log(run_id: str, item_id: str, request: Request):
    try:
        return get_workflow_orchestrator().get_item_execution_log(
            get_current_user_id(request),
            run_id,
            item_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/cancel")
async def cancel_workflow(run_id: str, request: Request):
    try:
        run = await run_in_threadpool(
            get_workflow_orchestrator().cancel_run,
            get_current_user_id(request),
            run_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _public_run(run)


@router.post("/workflows/{run_id}/archive")
def archive_workflow(
    run_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    try:
        return _public_run(
            get_workflow_orchestrator().archive_run(
                get_current_user_id(request),
                run_id,
                expected_version=payload.expected_version,
            )
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/delete-record")
def delete_workflow_record(
    run_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    try:
        return get_workflow_orchestrator().delete_run_record(
            get_current_user_id(request),
            run_id,
            expected_version=payload.expected_version,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/retry")
def retry_workflow_item(
    run_id: str,
    item_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    user_id = require_sensitive_consent(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().retry_item(
            user_id,
            item_id,
            expected_version=payload.expected_version,
        )
    except WorkflowQuotaError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/cancel")
def cancel_workflow_item(
    run_id: str,
    item_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    user_id = get_current_user_id(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().cancel_item(
            user_id,
            item_id,
            expected_version=payload.expected_version,
        )
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/pause")
def pause_workflow_item(
    run_id: str,
    item_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    user_id = get_current_user_id(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().pause_item(
            user_id,
            item_id,
            expected_version=payload.expected_version,
        )
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/resume")
def resume_workflow_item(
    run_id: str,
    item_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    user_id = require_sensitive_consent(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().resume_item(
            user_id,
            item_id,
            expected_version=payload.expected_version,
        )
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/takeover")
def takeover_workflow_item(
    run_id: str,
    item_id: str,
    payload: WorkflowItemActionRequest,
    request: Request,
):
    user_id = get_current_user_id(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().takeover_item(
            user_id,
            item_id,
            expected_version=payload.expected_version,
        )
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/workflows/{run_id}/items/{item_id}/copy-retry")
def retry_workflow_paused_copy(
    run_id: str,
    item_id: str,
    payload: WorkflowCopyRetryRequest,
    request: Request,
):
    user_id = require_sensitive_consent(request)
    _ensure_item_action_target(user_id, run_id, item_id, payload.expected_version)
    try:
        return get_workflow_orchestrator().retry_paused_copy(
            user_id,
            item_id,
            payload.copy_text,
            expected_version=payload.expected_version,
        )
    except WorkflowOrchestratorError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _ensure_item_action_target(user_id: str, run_id: str, item_id: str, expected_version: int) -> None:
    item = WorkflowRepository().get_item(user_id, item_id)
    if item is None or item["run_id"] != run_id:
        raise HTTPException(status_code=404, detail="批量条目不存在")
    if item["version"] != expected_version:
        raise HTTPException(status_code=409, detail="条目状态已变化，请刷新后重试")
