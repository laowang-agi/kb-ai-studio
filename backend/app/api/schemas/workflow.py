"""Request models for chained background workflows."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class WorkflowPreflightRequest(BaseModel):
    """Validate the current creation project before enqueueing it."""

    model_config = ConfigDict(extra="forbid")

    source_project_name: str = Field(..., min_length=1, max_length=240)
    client_request_id: str | None = Field(
        default=None,
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    )

    @field_validator("source_project_name")
    @classmethod
    def _strip_source_project_name(cls, value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("源项目不能为空")
        return normalized

    @field_validator("client_request_id")
    @classmethod
    def _strip_optional_client_request_id(cls, value: str | None) -> str | None:
        return str(value or "").strip() or None


class WorkflowCreateRequest(WorkflowPreflightRequest):
    """Add the current project once, with a retry-safe client request id."""

    client_request_id: str = Field(
        ...,
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    )

class WorkflowItemActionRequest(BaseModel):
    expected_version: int = Field(..., ge=0)


class WorkflowCopyRetryRequest(WorkflowItemActionRequest):
    copy_text: str = Field(..., min_length=1, max_length=200_000)

    @field_validator("copy_text")
    @classmethod
    def _strip_copy(cls, value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("文案不能为空")
        return normalized


class WorkflowExecutionEvent(BaseModel):
    id: int
    event: str
    message: str
    stage: str
    created_at: str
    progress: float | None = None


class WorkflowExecutionTask(BaseModel):
    task_id: str
    task_type: str
    step_index: int
    step_key: str
    phase: str
    status: str
    queue_name: str
    worker_id: str
    message: str
    created_at: str
    started_at: str
    finished_at: str
    events: list[WorkflowExecutionEvent]


class WorkflowItemExecutionLog(BaseModel):
    item_id: str
    run_id: str
    project_name: str
    status: str
    current_step: int
    current_phase: str
    error_summary: str
    recovery_pending: bool
    excluded_internal_tasks: int
    tasks: list[WorkflowExecutionTask]
