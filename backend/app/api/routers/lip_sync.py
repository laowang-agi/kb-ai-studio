"""
数字人口型驱动 API 路由
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pathlib import Path
import hashlib
import re
from datetime import datetime
from moviepy.editor import AudioFileClip

from app.api.deps import get_current_user_id, require_sensitive_consent, resolve_user_file_path
from app.api.schemas.lip_sync import (
    LipSyncRequest,
    LipSyncResponse
)
from app.api.upload_limits import LIP_SYNC_MAX_INFERENCE_SECONDS
from app.services.lip_sync_service import get_lip_sync_service
from app.services.gpu_resource_manager import (
    direct_gpu_requests_must_use_queue,
    gpu_task,
    release_lip_sync_models,
)
from app.api.media_response import cacheable_file_response
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id


router = APIRouter(prefix="/api/lip-sync", tags=["lip-sync"])


def _check_lip_sync_model_readiness(service) -> bool:
    with gpu_task("lip_sync"):
        return bool(service.initialize_models())


def _require_local_direct_lip_runtime() -> None:
    if direct_gpu_requests_must_use_queue():
        raise HTTPException(
            status_code=503,
            detail="服务端口型驱动请通过数字人口播异步任务提交，当前直连接口不执行 GPU 推理",
        )


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe[:48]}-{digest}"


def _lip_sync_output_dir(user_id: str) -> Path:
    resolved = normalize_user_id(user_id)
    root = Path("data/output/lip_sync")
    target = root if resolved == DEFAULT_USER_ID else root / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _safe_filename(filename: str) -> str:
    value = Path(str(filename or "")).name
    if not value or value != str(filename or ""):
        raise HTTPException(status_code=400, detail="Invalid filename")
    return value


def _ensure_lip_sync_duration_within_limit(audio_path: str) -> None:
    clip = AudioFileClip(audio_path)
    try:
        duration = float(clip.duration or 0)
    finally:
        clip.close()
    if duration > LIP_SYNC_MAX_INFERENCE_SECONDS:
        minutes = LIP_SYNC_MAX_INFERENCE_SECONDS / 60
        raise HTTPException(
            status_code=400,
            detail=(
                f"Lip-sync inference duration cannot exceed {minutes:.0f} minutes. "
                f"Current audio is {duration / 60:.1f} minutes."
            ),
        )


@router.post("/generate", response_model=LipSyncResponse)
async def generate_lip_sync_video(request: LipSyncRequest, raw_request: Request):
    """
    生成口型驱动视频

    根据输入的视频和音频，生成口型同步的数字人视频。

    参数说明：
    - video_path: 驱动视频路径（数字人视频）
    - audio_path: 音频文件路径
    - use_super_resolution: 是否开启画质增强（GFPGAN）
    - use_action_generalization: 是否开启动作泛化
    - use_random_start: 是否随机选择起始帧
    - pingpong_loop: 是否开启正序倒序循环
    - batch_size: 批处理大小（1-32）
    - paste_method: 贴回方式（direct/poisson）

    返回：
    - success: 是否成功
    - message: 响应消息
    - output_path: 输出视频路径
    """
    user_id = require_sensitive_consent(raw_request)
    _require_local_direct_lip_runtime()
    try:
        service = get_lip_sync_service()
        video_path = resolve_user_file_path(request.video_path, user_id, label="Lip-sync source video")
        audio_path = resolve_user_file_path(request.audio_path, user_id, label="Lip-sync driver audio")
        bg_image_path = (
            str(resolve_user_file_path(request.bg_image_path, user_id, label="Background image"))
            if request.bg_image_path
            else None
        )
        bg_video_path = (
            str(resolve_user_file_path(request.bg_video_path, user_id, label="Background video"))
            if request.bg_video_path
            else None
        )

        # 生成输出文件路径
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = _lip_sync_output_dir(user_id)
        output_path = str(output_dir / f"lip_sync_{timestamp}.mp4")
        _ensure_lip_sync_duration_within_limit(str(audio_path))

        # 执行口型驱动
        status_code, message = await run_in_threadpool(
            service.generate_lip_sync_video,
            video_path=str(video_path),
            audio_path=str(audio_path),
            output_path=output_path,
            use_super_resolution=request.use_super_resolution,
            use_action_generalization=request.use_action_generalization,
            use_random_start=request.use_random_start,
            pingpong_loop=request.pingpong_loop,
            batch_size=request.batch_size,
            paste_method=request.paste_method.value,
            # 背景替换参数
            enable_background_replace=request.enable_background_replace,
            bg_type=request.bg_type,
            bg_color=request.bg_color,
            bg_image_path=bg_image_path,
            bg_video_path=bg_video_path,
            refine_foreground=request.refine_foreground
        )

        if status_code != 0:
            raise HTTPException(status_code=500, detail=message)

        return LipSyncResponse(
            success=True,
            message=message,
            output_path=output_path
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成失败: {str(e)}")


@router.get("/download/{filename}")
async def download_lip_sync_video(filename: str, request: Request):
    """
    下载生成的口型驱动视频

    根据文件名下载生成的视频文件
    """
    try:
        safe_filename = _safe_filename(filename)
        output_dir = _lip_sync_output_dir(get_current_user_id(request))
        file_path = output_dir / safe_filename

        if not file_path.exists():
            raise HTTPException(status_code=404, detail="文件不存在")

        # 安全检查：确保文件在允许的目录内
        if not str(file_path.resolve()).startswith(str(output_dir.resolve())):
            raise HTTPException(status_code=403, detail="无权访问该文件")

        return cacheable_file_response(request, file_path, media_type="video/mp4", filename=safe_filename)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"下载失败: {str(e)}")


@router.post("/initialize", response_model=LipSyncResponse)
async def initialize_models():
    """
    检查口型驱动模型是否可以初始化

    该接口只做就绪检查；检查后释放模型，实际任务按需加载。
    """
    _require_local_direct_lip_runtime()
    try:
        service = get_lip_sync_service()
        success = await run_in_threadpool(_check_lip_sync_model_readiness, service)

        if not success:
            raise HTTPException(status_code=500, detail="模型初始化失败")

        return LipSyncResponse(
            success=True,
            message="模型就绪检查成功，实际任务将按需加载"
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"初始化失败: {str(e)}")
    finally:
        await run_in_threadpool(release_lip_sync_models)
