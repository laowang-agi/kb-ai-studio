"""Title/topic request and response schemas."""

from typing import List, Optional

from pydantic import BaseModel, Field


class TitleRequest(BaseModel):
    """Title/topic generation request."""

    text: str = Field(..., description="Text content")
    template: Optional[str] = Field(None, description="Custom template")
    model: Optional[str] = Field(None, description="Model name")
    project_name: Optional[str] = Field(None, description="Project name for task tracking")
    step_key: Optional[str] = Field("step1_copywriting", description="Step key for task tracking")


class TitleResult(BaseModel):
    """Title/topic generation result."""

    title: str = Field("", description="Generated title")
    topics: List[str] = Field(default_factory=list, description="Generated topic list")
    raw: str = Field("", description="Raw LLM response")
