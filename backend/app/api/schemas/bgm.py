from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AddBgmRequest(BaseModel):
    video_path: str = Field(..., description="视频文件路径")
    bgm_path: Optional[str] = Field(None, description="BGM 文件路径")
    random_bgm: bool = Field(False, description="是否随机选择 BGM")
    volume: float = Field(0.3, description="BGM 音量", ge=0.0, le=5.0)
    original_volume: float = Field(1.0, description="原视频音量", ge=0.0, le=5.0)
    fade_in: float = Field(0.0, description="BGM 淡入时长（秒）", ge=0.0)
    fade_out: float = Field(0.0, description="BGM 淡出时长（秒）", ge=0.0)


class AddBgmResponse(BaseModel):
    success: bool
    message: str
    output_path: Optional[str] = None
    bgm_used: Optional[str] = None


class BgmItem(BaseModel):
    name: str = Field(..., description="BGM 名称")
    filename: str = Field(..., description="文件名")
    path: str = Field(..., description="文件路径")
    ext: str = Field(..., description="文件扩展名")
    size: int = Field(..., description="文件大小（字节）")
    modified: float = Field(..., description="修改时间戳")


class BgmListResponse(BaseModel):
    bgm_list: List[BgmItem] = Field(default_factory=list)


class UploadBgmResponse(BaseModel):
    success: bool
    message: str
    path: Optional[str] = None


class DeleteBgmResponse(BaseModel):
    success: bool
    message: str


class RandomBgmResponse(BaseModel):
    success: bool
    message: str
    bgm: Optional[Dict[str, Any]] = None


class BgmLibraryItem(BaseModel):
    id: str
    name: str
    description: str = ""
    audioUrl: str
    sourceAudioFilename: str = ""
    createdAt: str
    updatedAt: str


class BgmLibraryListResponse(BaseModel):
    items: List[BgmLibraryItem] = Field(default_factory=list)


class CreateBgmLibraryRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field("", max_length=5000)
    tempAudioId: str = Field(..., min_length=1)


class SaveBgmLibraryResponse(BaseModel):
    success: bool = True
    message: str = "保存成功"
    item: BgmLibraryItem


class UpdateBgmLibraryRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field("", max_length=5000)


class GenerateBgmTaskRequest(BaseModel):
    project_name: str = Field(..., min_length=1, description="项目名称")
    video_path: Optional[str] = Field(None, description="源视频路径，可选")
    source_generated_at: Optional[int] = Field(None, description="源视频生成时间戳")
    random_bgm: bool = Field(True, description="是否随机选择背景音乐")
    bgm_library_entry_id: str = Field("", description="背景音乐库条目 ID")
    bgm_volume: float = Field(0.3, description="背景音乐音量", ge=0.0, le=5.0)
    original_volume: float = Field(1.0, description="原视频音量", ge=0.0, le=5.0)
    fade_in: float = Field(0.0, description="淡入时长（秒）", ge=0.0)
    fade_out: float = Field(0.0, description="淡出时长（秒）", ge=0.0)


class GenerateBgmTaskResult(BaseModel):
    video_url: str
    project_video_path: str
    source_video_path: str
    source_video_label: str
    source_generated_at: Optional[int] = None
    bgm_library_entry_id: str = ""
    bgm_name: str = ""
    bgm_audio_path: str = ""
