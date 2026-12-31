from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class VoiceLibraryItem(BaseModel):
    id: str
    name: str
    referenceText: str = ""
    audioUrl: str
    sourceAudioFilename: str = ""
    supportedEngines: List[str] = Field(default_factory=lambda: ["indextts2", "cosyvoice3"])
    purificationEnabled: bool = True
    recognitionEnabled: bool = True
    createdAt: str
    updatedAt: str


class VoiceLibraryListResponse(BaseModel):
    items: List[VoiceLibraryItem] = Field(default_factory=list)


class CreateVoiceLibraryRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    referenceText: str = Field("", max_length=5000)
    tempAudioId: str = Field(..., min_length=1)


class UpdateVoiceLibraryRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    referenceText: str = Field("", max_length=5000)


class SaveVoiceLibraryResponse(BaseModel):
    success: bool = True
    message: str = "保存成功"
    item: VoiceLibraryItem


class DeleteVoiceLibraryResponse(BaseModel):
    success: bool = True
    message: str = "删除成功"
