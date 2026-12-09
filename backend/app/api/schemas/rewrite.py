"""Rewrite request/response schemas."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class RewriteRequest(BaseModel):
    text: str = Field(..., description="Original text")
    template: Optional[str] = Field(None, description="Custom rewrite template")
    model: Optional[str] = Field(None, description="Model name")
    project_name: Optional[str] = Field(None, description="Project name for task tracking")
    step_key: Optional[str] = Field("step1_copywriting", description="Step key for task tracking")
    purpose: Optional[Literal["topic_ideas", "topic_copy"]] = Field(
        None,
        description="Optional mobile topic-generation stage",
    )
    generation_token: Optional[str] = Field(
        None,
        max_length=128,
        description="Client generation token used to reject stale task writes",
    )


class RewriteResult(BaseModel):
    text: str = Field("", description="Rewritten text")


class SaveTemplateRequest(BaseModel):
    name: str = Field(..., description="Template name")
    content: str = Field(..., description="Template content")
