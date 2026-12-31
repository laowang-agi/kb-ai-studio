"""Task API schemas."""

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class TaskCreated(BaseModel):
    task_id: str
    status: str = "pending"
    task_type: str = ""
    project_name: str = ""
    step_key: str = ""


class TaskResult(BaseModel):
    task_id: str
    task_type: str
    status: str
    user_id: str = "default_user"
    project_name: str = ""
    step_key: str = ""
    queue_name: str = ""
    priority: int = 0
    queue_position: int = 0
    queue_ahead: int = 0
    message: str = ""
    next_message: str = ""
    progress: float = 0
    progress_visible: bool = False
    created_at: str
    updated_at: Optional[str] = None
    result: Optional[Any] = None
    error: Optional[str] = None
    error_code: str = ""


class TaskList(BaseModel):
    tasks: list[TaskResult]


class TaskEvent(BaseModel):
    id: int
    task_id: str
    user_id: str = "default_user"
    project_name: str = ""
    step_key: str = ""
    task_type: str = ""
    queue_name: str = ""
    worker_id: str = ""
    event: str
    message: str = ""
    detail: str = ""
    level: str = "user"
    stage: str = ""
    fields: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class TaskConsoleLog(BaseModel):
    task_id: str
    user_id: str = "default_user"
    log: str = ""
    source: str = "task_console"


class TaskDiagnostics(BaseModel):
    task_id: str
    user_id: str = "default_user"
    task_type: str = ""
    task_label: str = ""
    status: str = ""
    project_name: str = ""
    step_key: str = ""
    queue_name: str = ""
    worker_id: str = ""
    attempts: int = 0
    max_attempts: int = 1
    created_at: str = ""
    updated_at: str = ""
    error: str = ""
    error_code: str = ""
    diagnostics: str = ""
    technical_log: str = ""


class UserConsoleLog(BaseModel):
    user_id: str = "default_user"
    log: str = ""
    source: str = "user_console"


class TaskMaintenanceUpdate(BaseModel):
    enabled: bool
    message: str = ""


class TaskMaintenanceState(BaseModel):
    enabled: bool
    forced_by_env: bool = False
    message: str = ""
    updated_at: str = ""
    active_counts: dict[str, int] = Field(default_factory=dict)


class AdminOverviewStats(BaseModel):
    status_counts: dict[str, int] = Field(default_factory=dict)
    today_counts: dict[str, int] = Field(default_factory=dict)
    queue_active_counts: dict[str, int] = Field(default_factory=dict)
    scheduler: dict[str, Any] = Field(default_factory=dict)


class AdminTaskRecord(TaskResult):
    username: str = ""
    worker_id: str = ""
    last_worker_id: str = ""
    lease_expires_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    attempts: int = 0
    max_attempts: int = 1


class AdminTaskList(BaseModel):
    tasks: list[AdminTaskRecord]
    total: int = 0
    limit: int = 100
    offset: int = 0


class AdminTaskHistoryCleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["all_terminal", "filtered_terminal"]
    dry_run: bool = True
    status: str = ""
    queue_name: str = ""
    user_id: str = ""
    q: str = ""
    date_from: str = ""
    date_to: str = ""


class AdminTaskHistoryCleanupResult(BaseModel):
    scope: Literal["all_terminal", "filtered_terminal"]
    dry_run: bool = False
    matched_count: int = 0
    matched_event_count: int = 0
    deleted_task_count: int = 0
    deleted_event_count: int = 0
    active_skipped_count: int = 0
    workflow_protected_count: int = 0
    log_files_matched: int = 0
    log_files_deleted: int = 0
    log_files_failed: int = 0
