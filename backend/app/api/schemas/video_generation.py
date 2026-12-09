"""Schemas for digital-human video generation."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


PasteMethod = Literal["direct", "seamless", "mask", "mask_nose"]
BackgroundType = Literal["solid_color", "image", "video"]
CutTempo = Literal["fast_sales", "knowledge", "story", "news"]


class VideoGenerationRequest(BaseModel):
    """Legacy synchronous request shape kept for compatibility."""

    project_id: str = Field(..., description="Project id")
    audio_path: str = Field(..., description="Audio file path relative to the project directory")
    digital_human_id: Optional[str] = Field(None, description="Single-camera digital human id")
    digital_human_video_path: Optional[str] = Field(None, description="Direct digital human video path")
    enable_gfpgan: bool = Field(False, description="Enable GFPGAN enhancement")
    enable_motion: bool = Field(False, description="Enable motion generalization")
    random_trim: bool = Field(False, description="Randomize the start frame")
    batch_size: int = Field(16, ge=1, le=64, description="Batch size")
    paste_method: PasteMethod = Field("direct", description="Paste method")
    pingpong_loop: bool = Field(False, description="Use ping-pong loop")
    video_mode: Literal["normal", "multi_camera"] = Field("normal", description="Video mode")
    video_group_name: Optional[str] = Field(None, description="Video group name for multi-camera mode")
    cut_tempo: CutTempo = Field("knowledge", description="Multi-camera cut tempo preset")
    enable_background_replace: bool = Field(False, description="Enable background replacement")
    bg_type: Optional[BackgroundType] = Field(None, description="Background type")
    bg_color: Optional[str] = Field(None, description="Background hex color")
    bg_image_path: Optional[str] = Field(None, description="Background image path")
    bg_video_path: Optional[str] = Field(None, description="Background video path")
    refine_foreground: bool = Field(False, description="Enable refined foreground extraction")


class VideoGenerationTaskRequest(BaseModel):
    """Workflow request shape for step3 metahuman generation."""

    project_name: str = Field(..., min_length=1, description="Project name")
    mode: Literal["single", "multi"] = Field("single", description="Generation mode")
    digital_human_id: Optional[str] = Field(None, description="Single-camera digital human id")
    video_group_name: Optional[str] = Field(None, description="Multi-camera video group name")
    cut_tempo: CutTempo = Field("knowledge", description="Multi-camera cut tempo preset")
    enable_gfpgan: bool = Field(False, description="Enable GFPGAN enhancement")
    enable_motion: bool = Field(False, description="Enable motion generalization")
    random_trim: bool = Field(False, description="Randomize the start frame")
    pingpong_loop: bool = Field(False, description="Use ping-pong loop")
    batch_size: int = Field(16, ge=1, le=64, description="Batch size")
    paste_method: PasteMethod = Field("direct", description="Paste method")
    enable_background_replace: bool = Field(False, description="Enable background replacement")
    bg_type: Optional[BackgroundType] = Field(None, description="Background type")
    bg_color: Optional[str] = Field(None, description="Background hex color")
    bg_image_path: Optional[str] = Field(None, description="Background image path")
    bg_video_path: Optional[str] = Field(None, description="Background video path")
    refine_foreground: bool = Field(False, description="Enable refined foreground extraction")


class VideoGenerationResponse(BaseModel):
    video_path: str = Field(..., description="Generated video path")
    message: str = Field(..., description="Result message")


class VideoGenerationTaskResult(BaseModel):
    video_url: str = Field(..., description="Preview URL for the generated project video")
    project_video_path: Optional[str] = Field(None, description="Stored project video path")
    duration: Optional[float] = Field(None, description="Generated video duration in seconds")


class VideoGroupInfo(BaseModel):
    name: str = Field(..., description="Video group name")
    video_count: int = Field(..., description="Number of videos")
    total_duration: float = Field(..., description="Total duration in seconds")


class VideoGroupListResponse(BaseModel):
    video_groups: list[VideoGroupInfo] = Field(..., description="Video groups")
