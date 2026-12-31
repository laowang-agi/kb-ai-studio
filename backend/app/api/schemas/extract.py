"""文案提取请求/响应模型"""
from typing import Optional
from pydantic import BaseModel, Field


class ExtractLinkRequest(BaseModel):
    """链接提取请求"""
    url: str = Field(..., description="分享链接（抖音/快手/小红书）")
    enhance_audio: bool = Field(True, description="是否使用 ClearVoice 提纯人声")


class ExtractResult(BaseModel):
    """提取结果"""
    text: str = Field("", description="提取的文案")
    source_type: str = Field("", description="来源类型: audio/video/link")
    platform: Optional[str] = Field(None, description="平台（仅链接提取）")
    video_path: Optional[str] = Field(None, description="视频文件路径")
