from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class EmotionReferenceItem(BaseModel):
    id: str
    name: str
    description: str = ""
    audioUrl: str
    sourceAudioFilename: str = ""
    purificationEnabled: bool = True
    createdAt: str
    updatedAt: str


class EmotionReferenceListResponse(BaseModel):
    items: List[EmotionReferenceItem] = Field(default_factory=list)


class CreateEmotionReferenceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field("", max_length=2000)
    tempAudioId: str = Field(..., min_length=1)


class UpdateEmotionReferenceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field("", max_length=2000)


class SaveEmotionReferenceResponse(BaseModel):
    success: bool = True
    message: str = "保存成功"
    item: EmotionReferenceItem


class DeleteEmotionReferenceResponse(BaseModel):
    success: bool = True
    message: str = "删除成功"
