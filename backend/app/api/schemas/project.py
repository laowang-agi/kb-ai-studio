"""项目管理请求/响应模型"""
from typing import Optional
from pydantic import BaseModel, Field


class CreateProjectRequest(BaseModel):
    name: str = Field(..., description="项目名称")


class UpdateStepRequest(BaseModel):
    step_key: str = Field(..., description="步骤标识，如 step1_copywriting")
    updates: dict = Field(..., description="步骤更新内容")


class ProjectCleanupRunRequest(BaseModel):
    dry_run: bool = Field(True, description="Only report what would be cleaned.")
    force: bool = Field(False, description="Run even when PROJECT_CLEANUP_ENABLED is false.")
    retention_days: Optional[int] = Field(None, ge=1, description="Override retention days for this run.")
    mode: Optional[str] = Field(None, description="Cleanup mode: compact or delete.")
