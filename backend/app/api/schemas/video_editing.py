"""Schemas for video editing APIs."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class SilenceTrimRequest(BaseModel):
    video_path: str = Field(..., description="Input video path.")
    silence_threshold: float = Field(-40, description="Silence threshold in dB.")
    min_silence_duration: float = Field(0.5, description="Minimum silence duration in seconds.")
    keep_silence: float = Field(0.3, description="Silence padding to keep in seconds.")


class SilenceTrimResponse(BaseModel):
    success: bool
    message: str
    output_path: Optional[str] = None
    original_duration: Optional[float] = None
    trimmed_duration: Optional[float] = None
    saved_duration: Optional[float] = None
    silence_segments: Optional[List[Dict[str, float]]] = None


class PictureInPictureRequest(BaseModel):
    video_path: str = Field(..., description="Input video path.")
    library_name: str = Field(..., description="Material library name.")
    api_key: Optional[str] = Field(None, description="LLM API key.")
    model: str = Field("", description="LLM model name.")
    deep_match: bool = Field(False, description="Whether to enable deep matching.")
    platform: str = Field("deepseek", description="Material matching platform.")


class PictureInPictureResponse(BaseModel):
    success: bool
    message: str
    output_path: Optional[str] = None
    matches_count: Optional[int] = None
    matches: Optional[List[Dict[str, Any]]] = None


class SmartEditingRequest(BaseModel):
    video_path: str = Field(..., description="Input video path.")
    enable_silence_trim: bool = Field(True, description="Whether to trim silence.")
    silence_threshold: float = Field(-40, description="Silence threshold in dB.")
    min_silence_duration: float = Field(0.5, description="Minimum silence duration in seconds.")
    keep_silence: float = Field(0.3, description="Silence padding to keep in seconds.")
    source_video_path: Optional[str] = Field(None, description="Source step3 video path used by this edit state.")
    source_generated_at: Optional[float] = Field(None, description="Source step3 generation timestamp.")
    enable_pip: bool = Field(False, description="Whether to enable picture-in-picture.")
    library_name: Optional[str] = Field(None, description="Material library name.")
    api_key: Optional[str] = Field(None, description="LLM API key.")
    model: str = Field("", description="LLM model name.")
    deep_match: bool = Field(False, description="Whether to enable deep matching.")
    platform: str = Field("deepseek", description="Material matching platform.")
    pip_mode: str = Field("auto", description="PIP mode, auto or manual.")
    manual_matches: Optional[List[Dict[str, Any]]] = Field(None, description="Manual PIP matches.")


class SmartEditingTaskRequest(BaseModel):
    project_name: str = Field(..., description="Project name.")
    reference_text: Optional[str] = Field(None, description="Final copy text used to correct generated SRT timeline.")
    enable_silence_trim: bool = Field(True, description="Whether to trim silence.")
    silence_threshold: float = Field(-40, description="Silence threshold in dB.")
    min_silence_duration: float = Field(0.5, description="Minimum silence duration in seconds.")
    keep_silence: float = Field(0.3, description="Silence padding to keep in seconds.")
    source_video_path: Optional[str] = Field(None, description="Source step3 video path used by this edit state.")
    source_generated_at: Optional[float] = Field(None, description="Source step3 generation timestamp.")
    enable_pip: bool = Field(False, description="Whether to enable picture-in-picture.")
    library_name: Optional[str] = Field(None, description="Material library name.")
    platform: str = Field("deepseek", description="Material matching platform.")
    deep_match: bool = Field(False, description="Whether to enable deep matching.")
    pip_mode: str = Field("auto", description="PIP mode, auto or manual.")
    manual_matches: Optional[List[Dict[str, Any]]] = Field(None, description="Manual PIP matches.")


class SmartEditManualTimelineTaskRequest(BaseModel):
    project_name: str = Field(..., description="Project name.")
    signature: Optional[str] = Field(None, description="Signature for the current manual timeline source state.")
    reference_text: Optional[str] = Field(None, description="Final copy text used to correct the generated timeline.")
    enable_silence_trim: bool = Field(True, description="Whether to trim silence before generating the timeline.")
    silence_threshold: float = Field(-40, description="Silence threshold in dB.")
    min_silence_duration: float = Field(0.5, description="Minimum silence duration in seconds.")
    keep_silence: float = Field(0.3, description="Silence padding to keep in seconds.")


class SmartEditStaleTaskReconcileRequest(BaseModel):
    project_name: str = Field(..., description="Project name.")
    task_id: str = Field(..., min_length=1, description="Task id currently stored in the project step.")
    task_kind: Literal["smart_editing", "manual_timeline"]
    error_message: str = Field(..., description="User-facing stale task message.")


class SmartEditStaleTaskReconcileResponse(BaseModel):
    reconciled: bool
    project: Dict[str, Any]


class SmartEditingResponse(BaseModel):
    success: bool
    message: str
    output_path: Optional[str] = None
    srt_path: Optional[str] = None
    trimmed_video_path: Optional[str] = None
    pip_video_path: Optional[str] = None
    silence_trim_applied: bool = False
    pip_applied: bool = False
    pip_status: str = "disabled"
    pip_error_message: str = ""
    pip_matches_count: int = 0
    original_duration: Optional[float] = None
    final_duration: Optional[float] = None
    processing_steps: Optional[List[str]] = None


class SmartEditingTaskResult(BaseModel):
    video_url: str
    project_video_path: str
    srt_path: str = ""
    trimmed_video_path: str = ""
    pip_video_path: str = ""
    final_duration: Optional[float] = None
    silence_trim_applied: bool = False
    pip_applied: bool = False
    pip_status: str = "disabled"
    pip_error_message: str = ""
    pip_matches_count: int = 0
    processing_steps: List[str] = Field(default_factory=list)


class SmartEditManualTimelineTaskResult(BaseModel):
    segments: List[Dict[str, Any]] = Field(default_factory=list)
    srt_path: str = ""
    timeline_video_path: str = ""
    final_duration: Optional[float] = None
    processing_steps: List[str] = Field(default_factory=list)
