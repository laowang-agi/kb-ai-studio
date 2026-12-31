from typing import List

from pydantic import BaseModel, Field


class StyleTemplate(BaseModel):
    id: str = Field(..., description="Template ID")
    name: str = Field(..., description="Template name")
    sourceLink: str = Field("", description="Short video share link")
    prompt: str = Field("", description="Generated style prompt")
    notes: str = Field("", description="Template notes")
    sourceText: str = Field("", description="Extracted source copy")
    platform: str = Field("", description="Detected platform")
    updatedAt: str = Field("", description="Last update time")


class StyleTemplateListResponse(BaseModel):
    templates: List[StyleTemplate] = Field(default_factory=list, description="Style templates")


class SaveStyleTemplateRequest(BaseModel):
    template: StyleTemplate = Field(..., description="Style template payload")


class SaveStyleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether save succeeded")
    message: str = Field(..., description="Save result message")
    template: StyleTemplate = Field(..., description="Saved template")


class DeleteStyleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether delete succeeded")
    message: str = Field(..., description="Delete result message")


class AnalyzeStyleTemplateRequest(BaseModel):
    sourceLink: str = Field(..., min_length=1, description="Short video share link")


class AnalyzeStyleTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether analyze succeeded")
    prompt: str = Field("", description="Generated style prompt")
    sourceText: str = Field("", description="Extracted source copy")
    platform: str = Field("", description="Detected platform")
    model: str = Field("", description="LLM model used")

