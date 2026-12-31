from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class DigitalHumanUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None)


class DigitalHumanInfo(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    status: str = "ready"
    original_filename: Optional[str] = None
    video_path: str
    thumbnail_path: Optional[str] = None
    duration: Optional[float] = None
    resolution: Optional[str] = None
    fps: Optional[float] = None
    file_size: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class DigitalHumanListResponse(BaseModel):
    total: int
    digital_humans: List[DigitalHumanInfo]


class DigitalHumanResponse(BaseModel):
    success: bool
    message: str
    data: Optional[DigitalHumanInfo] = None


class DigitalHumanPreparedItem(BaseModel):
    temp_id: str
    original_name: str
    suggested_name: str
    thumbnail_url: str
    duration: Optional[float] = None
    resolution: Optional[str] = None
    fps: Optional[float] = None
    file_size: Optional[int] = None


class DigitalHumanPrepareResponse(BaseModel):
    success: bool
    message: str
    items: List[DigitalHumanPreparedItem]


class DigitalHumanCommitItem(BaseModel):
    temp_id: str
    name: str = Field(min_length=1, max_length=100)
    tags: List[str] = Field(default_factory=list)
    description: Optional[str] = None


class DigitalHumanCommitRequest(BaseModel):
    items: List[DigitalHumanCommitItem]
