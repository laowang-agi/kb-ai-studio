from typing import List, Optional

from pydantic import BaseModel, Field


class VideoGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    video_paths: List[str] = Field(..., min_items=2, max_items=5)


class VideoInfo(BaseModel):
    index: int
    filename: str
    path: str
    thumbnail_url: Optional[str] = None
    duration: float
    resolution: str
    fps: Optional[float] = None
    orientation: str
    file_size: Optional[int] = None


class VideoGroupInfo(BaseModel):
    id: str
    name: str
    status: str = "ready"
    video_count: int
    videos: List[VideoInfo]
    total_duration: float
    total_file_size: int
    created_at: str


class VideoGroupListResponse(BaseModel):
    total: int
    groups: List[VideoGroupInfo]


class VideoGroupResponse(BaseModel):
    success: bool
    message: str
    data: Optional[VideoGroupInfo] = None


class VideoGroupPreparedResponse(BaseModel):
    success: bool
    message: str
    temp_group_id: str
    videos: List[VideoInfo]


class VideoGroupCommitRequest(BaseModel):
    temp_group_id: str
    group_name: str = Field(..., min_length=1, max_length=100)
    keep_indices: List[int] = Field(default_factory=list)


class VideoGroupUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class VideoMergeRequest(BaseModel):
    video_group_name: str
    target_duration: float = Field(..., gt=0)
    cut_tempo: Optional[str] = Field("knowledge", description="切镜节奏预设：fast_sales / knowledge / story / news")


class VideoMergeResponse(BaseModel):
    success: bool
    message: str
    output_path: Optional[str] = None
    total_duration: Optional[float] = None


class MultiCameraLipSyncRequest(BaseModel):
    video_group_name: str
    audio_path: str
    use_super_resolution: bool = False
    use_action_generalization: bool = False
    use_random_start: bool = False
    pingpong_loop: bool = False
    batch_size: int = Field(8, ge=1, le=32)
    paste_method: str = "direct"
    cut_tempo: Optional[str] = Field("knowledge", description="切镜节奏预设：fast_sales / knowledge / story / news")


class MultiCameraLipSyncResponse(BaseModel):
    success: bool
    message: str
    merged_video_path: Optional[str] = None
    output_path: Optional[str] = None
