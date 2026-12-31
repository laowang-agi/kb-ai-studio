"""
视频下载API路由
支持抖音、快手、小红书视频下载
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from typing import List
import os
import hashlib
import re
from pathlib import Path

from app.api.schemas.download_schemas import (
    VideoParseRequest,
    VideoDownloadRequest,
    VideoTranscribeRequest,
    VideoInfo,
    VideoDownloadResponse,
    VideoTranscribeResponse,
    PlatformInfo
)

# 导入视频下载器
import sys
sys.path.append(str(Path(__file__).parent.parent.parent.parent / "libs"))
from kb_utils.video_downloader import VideoDownloader
from app.api.deps import get_current_user_id
from app.api.media_response import cacheable_file_response
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id

router = APIRouter(prefix="/api/download", tags=["视频下载"])

# 创建全局下载器实例
downloader = VideoDownloader()


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe[:48]}-{digest}"


def _download_root() -> Path:
    return Path(os.getenv("APP_DOWNLOAD_DIR", "downloads")).resolve()


def _user_download_dir(user_id: str) -> Path:
    resolved = normalize_user_id(user_id)
    root = _download_root()
    target = root if resolved == DEFAULT_USER_ID else root / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _safe_filename(filename: str) -> str:
    raw_value = str(filename or "")
    value = Path(raw_value).name
    if (
        not value
        or value in {".", ".."}
        or value != raw_value
        or "/" in raw_value
        or "\\" in raw_value
        or "\x00" in raw_value
    ):
        raise HTTPException(status_code=400, detail="Invalid filename")
    return value


@router.get("/platforms", response_model=List[PlatformInfo])
async def get_platforms():
    """获取支持的平台列表"""
    platforms = [
        {
            "platform": "douyin",
            "name": "抖音",
            "keywords": ["douyin.com", "iesdouyin.com", "v.douyin.com"]
        },
        {
            "platform": "kuaishou",
            "name": "快手",
            "keywords": ["kuaishou.com", "chenzhongtech.com", "ksurl.cn", "gifshow.com"]
        },
        {
            "platform": "redbook",
            "name": "小红书",
            "keywords": ["xiaohongshu.com", "xhslink.com"]
        }
    ]
    return platforms


@router.post("/parse", response_model=VideoInfo)
async def parse_video(request: VideoParseRequest):
    """
    解析视频信息（不下载）
    
    支持平台：
    - 抖音
    - 快手
    - 小红书
    """
    try:
        video_info = await run_in_threadpool(downloader.parse_video, request.share_text)
        return video_info
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析失败: {str(e)}")


@router.post("/download", response_model=VideoDownloadResponse)
async def download_video(request: VideoDownloadRequest, raw_request: Request):
    """
    下载视频
    
    支持平台：
    - 抖音（无水印）
    - 快手（无水印）
    - 小红书（无水印）
    """
    # Validate before entering the generic download error wrapper so malformed
    # client filenames remain a 400 response instead of being rewritten as 500.
    requested_filename = _safe_filename(request.filename) if request.filename else None
    try:
        # 确保保存目录存在
        user_id = get_current_user_id(raw_request)
        save_dir = _user_download_dir(user_id)
        
        # 下载视频
        success, video_path, video_info = await run_in_threadpool(
            downloader.download_video,
            request.share_text,
            save_dir=str(save_dir),
            filename=requested_filename
        )
        
        if success:
            return {
                "success": True,
                "video_path": video_path,
                "video_info": video_info
            }
        else:
            return {
                "success": False,
                "video_path": None,
                "video_info": video_info,
                "error": video_info.get("error", "下载失败")
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"下载失败: {str(e)}")


@router.post("/transcribe", response_model=VideoTranscribeResponse)
async def download_and_transcribe(request: VideoTranscribeRequest, raw_request: Request):
    """
    下载视频并转录为文字
    
    完整流程：
    1. 下载视频
    2. 提取音频
    3. ASR转录
    4. 返回文本
    """
    try:
        # 确保保存目录存在
        user_id = get_current_user_id(raw_request)
        save_dir = _user_download_dir(user_id)
        
        # 下载并转录
        result = await run_in_threadpool(
            downloader.download_and_transcribe,
            request.share_text,
            save_dir=str(save_dir),
            language=request.language,
            keep_video=request.keep_video,
            device=request.device,
            verbose=request.verbose
        )
        
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"处理失败: {str(e)}")


@router.get("/file/{filename}")
async def get_downloaded_file(filename: str, request: Request):
    """
    获取已下载的视频文件
    
    Args:
        filename: 文件名
        directory: 目录（默认downloads）
    """
    safe_filename = _safe_filename(filename)
    file_path = _user_download_dir(get_current_user_id(request)) / safe_filename
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    
    return cacheable_file_response(request, file_path, media_type="video/mp4", filename=safe_filename)


@router.delete("/file/{filename}")
async def delete_downloaded_file(filename: str, request: Request):
    """
    删除已下载的视频文件
    
    Args:
        filename: 文件名
        directory: 目录（默认downloads）
    """
    safe_filename = _safe_filename(filename)
    file_path = _user_download_dir(get_current_user_id(request)) / safe_filename
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    
    try:
        os.remove(file_path)
        return {"success": True, "message": "文件已删除"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除失败: {str(e)}")
