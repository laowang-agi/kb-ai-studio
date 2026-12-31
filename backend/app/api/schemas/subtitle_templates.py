from __future__ import annotations

from typing import List, Literal

from pydantic import BaseModel, Field

from app.api.schemas.subtitle import SubtitleStyle


class SubtitleTemplate(BaseModel):
    id: str = Field(..., description="Template ID")
    name: str = Field(..., description="Template name")
    description: str = Field("", description="Template description")
    style: SubtitleStyle = Field(..., description="Subtitle style payload")
    previewMode: str = Field("standard", description="Template preview source mode")
    previewVideoPath: str = Field("", description="Preview video asset path")
    previewCoverPath: str = Field("", description="Preview cover asset path")
    previewSrtPath: str = Field("", description="Preview SRT asset path")
    previewTitleText: str = Field("", description="Preview title text")
    previewDurationSec: float = Field(0, description="Preview duration in seconds")
    isDefault: bool = Field(False, description="Whether this template is the user's default")
    isSystem: bool = Field(False, description="Whether this is a read-only system template")
    updatedAt: str = Field("", description="Last update time")


class SubtitleTemplateListResponse(BaseModel):
    templates: List[SubtitleTemplate] = Field(default_factory=list, description="Subtitle templates")
    customCount: int = Field(0, ge=0, description="User-created template count")
    customLimit: int = Field(40, ge=0, description="User-created template limit")
    remaining: int = Field(40, ge=0, description="Remaining user-created template slots")


class SaveSubtitleTemplateRequest(BaseModel):
    template: SubtitleTemplate = Field(..., description="Subtitle template payload")


class SaveSubtitleTemplateFromWorkflowTaskRequest(BaseModel):
    template_id: str = Field("", description="Target template ID")
    project_name: str = Field(..., description="Project name")
    step_key: str = Field("step5_subtitle", description="Workflow step key")
    template_name: str = Field(..., description="Template name")
    description: str = Field("", description="Template description")
    style: SubtitleStyle = Field(..., description="Subtitle style payload")
    source_video_path: str = Field(..., description="Source video path")
    source_srt_path: str = Field(..., description="Source SRT path")
    title_text: str = Field("", description="Optional preview title text")


class SubtitleTemplatePreviewCompositionRequest(BaseModel):
    template_id: str = Field("", description="Stored template ID when previewing a workflow snapshot")
    preview_mode: Literal["standard", "project_snapshot"] = Field(
        "standard",
        description="Whether to use the built-in preview scene or the stored template snapshot",
    )
    style: SubtitleStyle = Field(..., description="Current draft subtitle style")
    title_text: str = Field("", description="Optional title rendered by the caption composition")


class SaveSubtitleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether save succeeded")
    message: str = Field(..., description="Save result message")
    template: SubtitleTemplate = Field(..., description="Saved template")


class DeleteSubtitleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether delete succeeded")
    message: str = Field(..., description="Delete result message")


class SetDefaultSubtitleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether default update succeeded")
    message: str = Field(..., description="Default update result message")
    template_id: str = Field(..., description="Template ID now marked as default")


class ImportSubtitleTemplatePackageResponse(BaseModel):
    success: bool = Field(..., description="Whether import succeeded")
    message: str = Field(..., description="Import result message")
    imported: int = Field(0, description="Number of imported templates")
    templates: List[SubtitleTemplate] = Field(default_factory=list, description="Imported templates")
