import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.api.deps import (
    get_current_user_id,
    get_task_manager,
    require_sensitive_consent,
    resolve_user_file_path,
)
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.upload_limits import VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.api.schemas.task import TaskCreated
from app.api.schemas.video_group import (
    MultiCameraLipSyncRequest,
    MultiCameraLipSyncResponse,
    VideoGroupCommitRequest,
    VideoGroupCreate,
    VideoGroupInfo,
    VideoGroupListResponse,
    VideoGroupPreparedResponse,
    VideoGroupResponse,
    VideoGroupUpdate,
    VideoInfo,
    VideoMergeRequest,
    VideoMergeResponse,
)
from app.services.lip_sync_service import get_lip_sync_service
from app.services.gpu_resource_manager import direct_gpu_requests_must_use_queue
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user
from app.services.video_group_service import get_video_group_service


router = APIRouter(prefix="/api/video-groups", tags=["video-groups"])


def _safe_user_segment(user_id: str | None) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if safe == resolved:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _save_upload_to_temp(upload: UploadFile, target_dir: str | None = None) -> str:
    suffix = Path(upload.filename or "video.mp4").suffix or ".mp4"
    target = Path(target_dir) if target_dir else get_data_dir() / "temp_uploads" / "video_groups"
    target.mkdir(parents=True, exist_ok=True)
    filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}{suffix}"
    path = target / filename
    copy_upload_to_path(upload, path, VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES, label="Video group material")
    return str(path)


def _ensure_video(upload: UploadFile) -> None:
    if not upload.content_type or not upload.content_type.startswith("video/"):
        raise HTTPException(status_code=400, detail="只支持视频文件")


@register_task_handler("video_group_prepare", queue_name="content_safety")
def _run_prepare_video_group_task(tmp_paths: List[str], user_id: str, stage_dir: Optional[str] = None):
    try:
        user_id = require_sensitive_consent_for_user(user_id)
        service = get_video_group_service()
        success, message, manifest = service.prepare_video_group(tmp_paths, user_id=user_id)
        if not success or not manifest:
            raise ValueError(message)
        return {
            "success": True,
            "message": message,
            "temp_group_id": manifest["temp_group_id"],
            "videos": [VideoInfo(**video).model_dump() for video in manifest["videos"]],
        }
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)
        if stage_dir:
            get_video_group_service().cleanup_upload_stage_dir(Path(stage_dir))


@router.post("/prepare-upload", response_model=VideoGroupPreparedResponse)
async def prepare_video_group(
    request: Request,
    videos: List[UploadFile] = File(..., description="视频组素材文件"),
):
    user_id = require_sensitive_consent(request)
    if len(videos) < 2 or len(videos) > 5:
        raise HTTPException(status_code=400, detail="视频组上传数量必须在 2 到 5 个之间")
    ensure_content_length_within(request, VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Video group material")

    service = get_video_group_service()
    service.cleanup_stale_upload_stage_dirs()
    stage_dir = service.create_upload_stage_dir(user_id)
    tmp_paths: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video, str(stage_dir)))
        success, message, manifest = await run_in_threadpool(
            service.prepare_video_group,
            tmp_paths,
            user_id,
        )
        if not success or not manifest:
            raise HTTPException(status_code=400, detail=message)
        return VideoGroupPreparedResponse(
            success=True,
            message=message,
            temp_group_id=manifest["temp_group_id"],
            videos=[VideoInfo(**video) for video in manifest["videos"]],
        )
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)
        service.cleanup_upload_stage_dir(stage_dir)


@router.post("/prepare-upload-task", response_model=TaskCreated, status_code=202)
async def prepare_video_group_task(
    request: Request,
    videos: List[UploadFile] = File(..., description="视频组素材文件"),
):
    user_id = require_sensitive_consent(request)
    if len(videos) < 2 or len(videos) > 5:
        raise HTTPException(status_code=400, detail="视频组上传数量必须在 2 到 5 个之间")
    ensure_content_length_within(request, VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Video group material")

    service = get_video_group_service()
    service.cleanup_stale_upload_stage_dirs()
    stage_dir = service.create_upload_stage_dir(user_id)
    tmp_paths: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video, str(stage_dir)))
    except Exception:
        service.cleanup_upload_stage_dir(stage_dir)
        raise

    try:
        task_id = get_task_manager().submit(
            "video_group_prepare",
            _run_prepare_video_group_task,
            tmp_paths,
            user_id,
            str(stage_dir),
            task_context={
                "user_id": user_id,
                "message": "正在处理多镜头数字分身素材",
            },
        )
    except Exception:
        service.cleanup_upload_stage_dir(stage_dir)
        raise
    return TaskCreated(task_id=task_id, status="pending", task_type="video_group_prepare")


@router.post("/commit-upload", response_model=VideoGroupResponse)
async def commit_video_group(request: Request, payload: VideoGroupCommitRequest):
    user_id = require_sensitive_consent(request)
    service = get_video_group_service()
    keep_indices = payload.keep_indices or []
    success, message, group_info = await run_in_threadpool(
        service.commit_video_group,
        payload.temp_group_id,
        payload.group_name,
        keep_indices,
        user_id,
    )
    if not success or not group_info:
        raise HTTPException(status_code=400, detail=message)
    return VideoGroupResponse(success=True, message=message, data=VideoGroupInfo(**group_info))


@router.post("/create", response_model=VideoGroupResponse)
async def create_video_group(request: Request, payload: VideoGroupCreate):
    user_id = require_sensitive_consent(request)
    service = get_video_group_service()
    video_paths = [
        str(resolve_user_file_path(video_path, user_id, label="Video group material"))
        for video_path in payload.video_paths
    ]
    success, message, group_info = await run_in_threadpool(
        service.create_video_group,
        payload.name,
        video_paths,
        user_id,
    )
    if not success or not group_info:
        raise HTTPException(status_code=400, detail=message)
    return VideoGroupResponse(success=True, message=message, data=VideoGroupInfo(**group_info))


@router.post("/upload", response_model=VideoGroupResponse)
async def upload_video_group(
    request: Request,
    videos: List[UploadFile] = File(..., description="视频组素材文件"),
    name: str = Form(..., description="视频组名称"),
):
    user_id = require_sensitive_consent(request)
    if len(videos) < 2 or len(videos) > 5:
        raise HTTPException(status_code=400, detail="视频组上传数量必须在 2 到 5 个之间")
    ensure_content_length_within(request, VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Video group material")

    tmp_paths: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video))

        service = get_video_group_service()
        success, message, group_info = await run_in_threadpool(
            service.create_video_group,
            name,
            tmp_paths,
            user_id,
        )
        if not success or not group_info:
            raise HTTPException(status_code=400, detail=message)
        return VideoGroupResponse(success=True, message=message, data=VideoGroupInfo(**group_info))
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)


@router.get("/list", response_model=VideoGroupListResponse)
async def list_video_groups(request: Request):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    groups = await run_in_threadpool(service.list_video_groups, user_id)
    return VideoGroupListResponse(total=len(groups), groups=[VideoGroupInfo(**group) for group in groups])


@router.get("/{name}", response_model=VideoGroupResponse)
async def get_video_group(request: Request, name: str):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    group_info = await run_in_threadpool(service.get_video_group, name, user_id)
    if not group_info:
        raise HTTPException(status_code=404, detail=f"视频组 '{name}' 不存在")
    return VideoGroupResponse(success=True, message="获取成功", data=VideoGroupInfo(**group_info))


@router.put("/{name}", response_model=VideoGroupResponse)
async def update_video_group(request: Request, name: str, payload: VideoGroupUpdate):
    user_id = require_sensitive_consent(request)
    service = get_video_group_service()
    success, message, group_info = await run_in_threadpool(
        service.update_video_group,
        name,
        payload.name,
        user_id,
    )
    if not success or not group_info:
        raise HTTPException(status_code=400, detail=message)
    return VideoGroupResponse(success=True, message=message, data=VideoGroupInfo(**group_info))


@router.delete("/clear", response_model=VideoGroupResponse)
async def clear_video_groups(request: Request):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    success, message, _ = await run_in_threadpool(service.clear_all_video_groups, user_id)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return VideoGroupResponse(success=True, message=message, data=None)


@router.get("/temp/{temp_group_id}/thumbnail/{filename}")
async def get_temp_video_group_thumbnail(request: Request, temp_group_id: str, filename: str):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    thumbnail_path = await run_in_threadpool(
        service.get_temp_thumbnail_path,
        temp_group_id,
        filename,
        user_id,
    )
    if not thumbnail_path:
        raise HTTPException(status_code=404, detail="临时缩略图不存在")
    return cacheable_file_response(request, thumbnail_path, media_type="image/jpeg", filename=filename)


@router.delete("/temp/{temp_group_id}", response_model=VideoGroupResponse)
async def discard_temp_video_group(request: Request, temp_group_id: str):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    await run_in_threadpool(service.discard_temp_group, temp_group_id, user_id)
    return VideoGroupResponse(success=True, message="暂存视频组已清理", data=None)


@router.get("/{name}/thumbnail/{filename}")
async def get_video_group_thumbnail(request: Request, name: str, filename: str):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    thumbnail_path = await run_in_threadpool(service.get_thumbnail_path, name, filename, user_id)
    if not thumbnail_path:
        raise HTTPException(status_code=404, detail="缩略图不存在")
    return cacheable_file_response(request, thumbnail_path, media_type="image/jpeg", filename=filename)


@router.delete("/{name}", response_model=VideoGroupResponse)
async def delete_video_group(request: Request, name: str):
    service = get_video_group_service()
    user_id = get_current_user_id(request)
    success, message = await run_in_threadpool(service.delete_video_group, name, user_id)
    if not success:
        raise HTTPException(status_code=404, detail=message)
    return VideoGroupResponse(success=True, message=message, data=None)


@router.post("/merge", response_model=VideoMergeResponse)
async def merge_videos(request: Request, payload: VideoMergeRequest):
    user_id = require_sensitive_consent(request)
    service = get_video_group_service()
    success, message, output_path, total_duration = await run_in_threadpool(
        service.merge_videos,
        payload.video_group_name,
        payload.target_duration,
        user_id,
        payload.cut_tempo or "knowledge",
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return VideoMergeResponse(
        success=True,
        message=message,
        output_path=output_path,
        total_duration=total_duration,
    )


@router.post("/multi-camera-lip-sync", response_model=MultiCameraLipSyncResponse)
async def multi_camera_lip_sync(request: Request, payload: MultiCameraLipSyncRequest):
    user_id = require_sensitive_consent(request)
    if direct_gpu_requests_must_use_queue():
        raise HTTPException(
            status_code=503,
            detail="服务端多镜头口型驱动请通过异步数字人任务提交",
        )
    import librosa

    video_group_service = get_video_group_service()
    lip_sync_service = get_lip_sync_service()
    audio_path = resolve_user_file_path(payload.audio_path, user_id, label="Driver audio")
    audio_duration = await run_in_threadpool(librosa.get_duration, path=str(audio_path))
    success, message, merged_video_path, total_duration = await run_in_threadpool(
        video_group_service.merge_videos,
        payload.video_group_name,
        audio_duration,
        user_id,
        payload.cut_tempo or "knowledge",
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = get_data_dir() / "output" / "multi_camera_lip_sync" / _safe_user_segment(user_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = str(output_dir / f"multi_camera_{payload.video_group_name}_{timestamp}.mp4")

    status_code, lip_sync_message = await run_in_threadpool(
        lip_sync_service.generate_lip_sync_video,
        video_path=merged_video_path,
        audio_path=str(audio_path),
        output_path=output_path,
        use_super_resolution=payload.use_super_resolution,
        use_action_generalization=payload.use_action_generalization,
        use_random_start=payload.use_random_start,
        pingpong_loop=payload.pingpong_loop,
        batch_size=payload.batch_size,
        paste_method=payload.paste_method,
    )
    if status_code != 0:
        raise HTTPException(status_code=500, detail=lip_sync_message)

    return MultiCameraLipSyncResponse(
        success=True,
        message="多镜头口型驱动视频生成成功",
        merged_video_path=merged_video_path,
        output_path=output_path,
    )
