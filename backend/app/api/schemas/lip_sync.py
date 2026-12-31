"""
数字人口型驱动 API Schemas
"""

from pydantic import BaseModel, Field
from typing import Optional, Literal
from enum import Enum


class PasteMethod(str, Enum):
    """贴回方式"""
    DIRECT = "direct"  # 直接贴回
    POISSON = "poisson"  # 泊松融合


class LipSyncRequest(BaseModel):
    """口型驱动请求"""
    video_path: str = Field(..., description="驱动视频路径（数字人视频）")
    audio_path: str = Field(..., description="音频文件路径")
    use_super_resolution: bool = Field(False, description="是否开启画质增强（GFPGAN）")
    use_action_generalization: bool = Field(False, description="是否开启动作泛化")
    use_random_start: bool = Field(False, description="是否随机选择起始帧")
    pingpong_loop: bool = Field(False, description="是否开启正序倒序循环")
    batch_size: int = Field(8, description="批处理大小", ge=1, le=32)
    paste_method: PasteMethod = Field(PasteMethod.DIRECT, description="贴回方式")

    # 背景替换（绿幕抠像）
    enable_background_replace: bool = Field(False, description="是否启用背景替换（绿幕抠像）")
    bg_type: Optional[Literal["solid_color", "image", "video"]] = Field(None, description="背景类型")
    bg_color: Optional[str] = Field(None, description="背景颜色（十六进制，如 #FFFFFF）")
    bg_image_path: Optional[str] = Field(None, description="背景图片路径")
    bg_video_path: Optional[str] = Field(None, description="背景视频路径")
    refine_foreground: bool = Field(False, description="是否启用精细抠像")


class LipSyncResponse(BaseModel):
    """口型驱动响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(..., description="响应消息")
    output_path: Optional[str] = Field(None, description="输出视频路径")
    task_id: Optional[str] = Field(None, description="任务ID（异步模式）")
