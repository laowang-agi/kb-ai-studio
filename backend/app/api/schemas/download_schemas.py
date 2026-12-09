"""
视频下载API数据模型
"""

from pydantic import BaseModel, Field
from typing import Optional, List


class VideoParseRequest(BaseModel):
    """视频解析请求"""
    share_text: str = Field(..., description="分享文本或链接")


class VideoDownloadRequest(BaseModel):
    """视频下载请求"""
    share_text: str = Field(..., description="分享文本或链接")
    save_dir: Optional[str] = Field("downloads", description="保存目录")
    filename: Optional[str] = Field(None, description="文件名（可选）")


class VideoTranscribeRequest(BaseModel):
    """视频下载并转录请求"""
    share_text: str = Field(..., description="分享文本或链接")
    save_dir: Optional[str] = Field("downloads", description="保存目录")
    language: Optional[str] = Field("auto", description="语言代码 (auto/zh/en/yue/ja/ko)")
    keep_video: Optional[bool] = Field(True, description="是否保留下载的视频文件")
    device: Optional[str] = Field("cuda:0", description="推理设备 (cuda:0/cpu)")
    verbose: Optional[bool] = Field(False, description="是否显示详细日志")


class VideoInfo(BaseModel):
    """视频信息"""
    success: bool = Field(..., description="是否成功")
    platform: Optional[str] = Field(None, description="平台名称")
    title: Optional[str] = Field(None, description="视频标题")
    author: Optional[str] = Field(None, description="作者")
    video_url: Optional[str] = Field(None, description="视频下载地址")
    video_url_raw: Optional[str] = Field(None, description="原始视频地址")
    cover_url: Optional[str] = Field(None, description="封面地址")
    desc: Optional[str] = Field(None, description="描述")
    video_id: Optional[str] = Field(None, description="视频ID")
    images: Optional[List[str]] = Field(None, description="图集图片（小红书）")
    error: Optional[str] = Field(None, description="错误信息")


class VideoDownloadResponse(BaseModel):
    """视频下载响应"""
    success: bool = Field(..., description="是否成功")
    video_path: Optional[str] = Field(None, description="视频保存路径")
    video_info: VideoInfo = Field(..., description="视频信息")
    error: Optional[str] = Field(None, description="错误信息")


class VideoTranscribeResponse(BaseModel):
    """视频转录响应"""
    success: bool = Field(..., description="是否成功")
    video_path: Optional[str] = Field(None, description="视频保存路径")
    transcript: Optional[str] = Field(None, description="转录文本")
    video_info: VideoInfo = Field(..., description="视频信息")
    language: Optional[str] = Field(None, description="语言代码")
    error: Optional[str] = Field(None, description="错误信息")


class PlatformInfo(BaseModel):
    """平台信息"""
    platform: str = Field(..., description="平台标识")
    name: str = Field(..., description="平台名称")
    keywords: List[str] = Field(..., description="识别关键词")
