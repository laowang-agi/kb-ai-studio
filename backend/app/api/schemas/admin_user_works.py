"""Safe response models for administrator user-work browsing."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


AdminWorkFilter = Literal["all", "published", "unpublished"]


class AdminWorksUserItem(BaseModel):
    id: str
    username: str
    role: str = "user"
    status: str = "active"
    created_at: str = ""
    last_login_at: str = ""
    work_count: int = Field(default=0, ge=0)
    is_legacy: bool = False


class AdminWorksUserPage(BaseModel):
    items: list[AdminWorksUserItem] = Field(default_factory=list)
    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1)
    total_pages: int = Field(default=0, ge=0)


class AdminWorksSelectedUser(BaseModel):
    id: str
    username: str
    role: str = "user"
    status: str = "active"
    is_legacy: bool = False


class AdminWorkItem(BaseModel):
    project_id: str
    project_name: str
    created_at: str = ""
    updated_at: str = ""
    completed_steps: int = Field(default=0, ge=0)
    total_steps: int = Field(default=8, ge=0)
    status_label: str = ""
    current_step: int = Field(default=1, ge=1)
    step_statuses: dict[str, bool] = Field(default_factory=dict)
    has_cover: bool = False
    has_final_video: bool = False
    final_video_duration_seconds: float | None = None
    publish_title: str = ""
    publish_tags: list[str] = Field(default_factory=list)
    project_status: str = "active"
    batch_running: bool = False
    cover_thumbnail_url: str | None = None
    final_video_url: str | None = None


class AdminWorkCounts(BaseModel):
    all: int = Field(default=0, ge=0)
    published: int = Field(default=0, ge=0)
    unpublished: int = Field(default=0, ge=0)


class AdminUserWorkPage(BaseModel):
    user: AdminWorksSelectedUser
    items: list[AdminWorkItem] = Field(default_factory=list)
    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1)
    total_pages: int = Field(default=0, ge=0)
    counts: AdminWorkCounts
