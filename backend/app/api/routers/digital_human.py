import json
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.api.deps import (
    get_current_user_id,
    get_task_manager,
    require_sensitive_consent,
)
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.upload_limits import (
    DIGITAL_HUMAN_MAX_UPLOAD_FILES,
    DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES,
    copy_upload_to_path,
    ensure_content_length_within,
)
from app.api.schemas.digital_human import (
    DigitalHumanCommitRequest,
    DigitalHumanInfo,
    DigitalHumanListResponse,
    DigitalHumanPrepareResponse,
    DigitalHumanPreparedItem,
    DigitalHumanResponse,
    DigitalHumanUpdate,
)
from app.api.schemas.task import TaskCreated
from app.core.local_db import get_data_dir
from app.services.digital_human_service import get_digital_human_service
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user


router = APIRouter(prefix="/api/digital-humans", tags=["digital-humans"])


def _save_upload_to_temp(upload: UploadFile) -> str:
    suffix = Path(upload.filename or "video.mp4").suffix or ".mp4"
    temp_dir = get_data_dir() / "temp_uploads" / "digital_humans"
    temp_dir.mkdir(parents=True, exist_ok=True)
    path = temp_dir / f"{uuid.uuid4().hex}{suffix}"
    copy_upload_to_path(upload, path, DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES, label="Digital human video")
    return str(path)


def _ensure_video(upload: UploadFile) -> None:
    if not upload.content_type or not upload.content_type.startswith("video/"):
        raise HTTPException(status_code=400, detail="只支持视频文件")


def _ensure_video_batch(videos: List[UploadFile]) -> None:
    if not videos:
        raise HTTPException(status_code=400, detail="请至少上传一个视频文件")
    if len(videos) > DIGITAL_HUMAN_MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=413,
            detail=f"Digital human upload supports at most {DIGITAL_HUMAN_MAX_UPLOAD_FILES} files at a time",
        )


def _build_prepared_item(item: dict) -> DigitalHumanPreparedItem:
    return DigitalHumanPreparedItem(
        temp_id=item["temp_id"],
        original_name=item["original_name"],
        suggested_name=item["suggested_name"],
        thumbnail_url=f"/api/digital-humans/temp/{item['temp_id']}/thumbnail",
        duration=item.get("duration"),
        resolution=item.get("resolution"),
        fps=item.get("fps"),
        file_size=item.get("file_size"),
    )


@register_task_handler("digital_human_prepare", queue_name="content_safety")
def _run_prepare_digital_humans_task(
    tmp_paths: List[str],
    original_names: List[str],
    user_id: str,
):
    try:
        user_id = require_sensitive_consent_for_user(user_id)
        service = get_digital_human_service()
        success, message, items = service.prepare_uploads(
            tmp_paths,
            user_id,
            original_names,
        )
        if not success:
            raise ValueError(message)
        return {
            "success": True,
            "message": message,
            "items": [_build_prepared_item(item).model_dump() for item in items],
        }
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)


@router.post("/prepare-upload", response_model=DigitalHumanPrepareResponse)
async def prepare_digital_humans(
    request: Request,
    videos: List[UploadFile] = File(..., description="数字人视频文件列表"),
):
    user_id = require_sensitive_consent(request)
    _ensure_video_batch(videos)
    ensure_content_length_within(request, DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Digital human video")

    tmp_paths: List[str] = []
    original_names: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video))
            original_names.append((video.filename or "").strip())

        service = get_digital_human_service()
        success, message, items = await run_in_threadpool(
            service.prepare_uploads,
            tmp_paths,
            user_id,
            original_names,
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)

        return DigitalHumanPrepareResponse(
            success=True,
            message=message,
            items=[_build_prepared_item(item) for item in items],
        )
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)


@router.post("/commit-upload", response_model=DigitalHumanListResponse)
async def commit_digital_humans(
    request: Request,
    payload: DigitalHumanCommitRequest,
):
    user_id = require_sensitive_consent(request)
    service = get_digital_human_service()
    prepared_items = [item.model_dump() for item in payload.items]
    success, message, items = await run_in_threadpool(
        service.commit_uploads,
        prepared_items,
        user_id,
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return DigitalHumanListResponse(
        total=len(items),
        digital_humans=[DigitalHumanInfo(**item) for item in items],
    )


@router.post("/prepare-upload-task", response_model=TaskCreated, status_code=202)
async def prepare_digital_humans_task(
    request: Request,
    videos: List[UploadFile] = File(..., description="数字人视频文件列表"),
):
    user_id = require_sensitive_consent(request)
    _ensure_video_batch(videos)
    ensure_content_length_within(request, DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Digital human video")

    tmp_paths: List[str] = []
    original_names: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video))
            original_names.append((video.filename or "").strip())

        task_id = get_task_manager().submit(
            "digital_human_prepare",
            _run_prepare_digital_humans_task,
            tmp_paths,
            original_names,
            user_id,
            task_context={
                "user_id": user_id,
                "message": "正在处理数字分身素材",
            },
        )
    except Exception:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)
        raise
    return TaskCreated(
        task_id=task_id,
        status="pending",
        task_type="digital_human_prepare",
    )


@router.post("/upload", response_model=DigitalHumanResponse)
async def upload_digital_human(
    request: Request,
    video: UploadFile = File(..., description="数字人视频文件"),
    name: str = Form(..., description="数字人名称"),
    description: Optional[str] = Form(None, description="数字人描述"),
):
    user_id = require_sensitive_consent(request)
    ensure_content_length_within(request, DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES, label="Digital human video")
    _ensure_video(video)
    tmp_path = await run_in_threadpool(_save_upload_to_temp, video)
    try:
        service = get_digital_human_service()
        success, message, item = await run_in_threadpool(
            service.create_digital_human,
            name,
            tmp_path,
            user_id,
            description,
            [],
            video.filename,
        )
        if not success or not item:
            raise HTTPException(status_code=400, detail=message)
        return DigitalHumanResponse(
            success=True,
            message=message,
            data=DigitalHumanInfo(**item),
        )
    finally:
        Path(tmp_path).unlink(missing_ok=True)


@router.post("/upload-batch")
async def upload_digital_humans_batch(
    request: Request,
    videos: List[UploadFile] = File(..., description="数字人视频文件列表"),
    names_json: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
):
    user_id = require_sensitive_consent(request)
    _ensure_video_batch(videos)
    ensure_content_length_within(request, DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES * len(videos), label="Digital human video")
    names: List[str] = []
    if names_json:
        try:
            raw_names = json.loads(names_json)
            if isinstance(raw_names, list):
                names = [str(item or "").strip() for item in raw_names]
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="names_json 格式错误，应为 JSON 数组",
            ) from exc

    tmp_paths: List[str] = []
    original_names: List[str] = []
    try:
        for video in videos:
            _ensure_video(video)
            tmp_paths.append(await run_in_threadpool(_save_upload_to_temp, video))
            original_names.append((video.filename or "").strip())

        service = get_digital_human_service()
        success, message, prepared = await run_in_threadpool(
            service.prepare_uploads,
            tmp_paths,
            user_id,
            original_names,
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)

        commit_items = []
        for index, item in enumerate(prepared):
            commit_items.append(
                {
                    "temp_id": item["temp_id"],
                    "name": names[index]
                    if index < len(names) and names[index]
                    else item["suggested_name"],
                    "description": description,
                    "tags": [],
                }
            )

        success, message, created_items = await run_in_threadpool(
            service.commit_uploads,
            commit_items,
            user_id,
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return {
            "success": True,
            "created_count": len(created_items),
            "error_count": 0,
            "items": created_items,
            "errors": [],
            "message": message,
        }
    finally:
        for path in tmp_paths:
            Path(path).unlink(missing_ok=True)


@router.get("/list", response_model=DigitalHumanListResponse)
async def list_digital_humans(request: Request):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    items = await run_in_threadpool(service.list_digital_humans, user_id)
    return DigitalHumanListResponse(
        total=len(items),
        digital_humans=[DigitalHumanInfo(**item) for item in items],
    )


@router.get("/{digital_human_id}", response_model=DigitalHumanInfo)
async def get_digital_human(request: Request, digital_human_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    item = await run_in_threadpool(service.get_digital_human, digital_human_id, user_id)
    if not item:
        raise HTTPException(status_code=404, detail="数字分身不存在")
    return DigitalHumanInfo(**item)


@router.delete("/clear", response_model=DigitalHumanResponse)
async def clear_digital_humans(request: Request):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    success, message, _ = await run_in_threadpool(
        service.clear_all_digital_humans,
        user_id,
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return DigitalHumanResponse(success=True, message=message, data=None)


@router.delete("/temp/{temp_id}", response_model=DigitalHumanResponse)
async def discard_temp_digital_human(request: Request, temp_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    item = await run_in_threadpool(service.get_temp_upload, temp_id, user_id)
    if not item:
        raise HTTPException(status_code=404, detail="临时数字人素材不存在或已清理")
    await run_in_threadpool(service.discard_temp_upload, temp_id)
    return DigitalHumanResponse(success=True, message="临时数字人素材已清理", data=None)


@router.put("/{digital_human_id}", response_model=DigitalHumanResponse)
async def update_digital_human(
    request: Request,
    digital_human_id: str,
    update_data: DigitalHumanUpdate,
):
    user_id = require_sensitive_consent(request)
    service = get_digital_human_service()
    success, message = await run_in_threadpool(
        service.update_digital_human,
        digital_human_id,
        user_id,
        update_data.name,
        update_data.description,
    )
    if not success:
        raise HTTPException(status_code=404, detail=message)
    item = await run_in_threadpool(service.get_digital_human, digital_human_id, user_id)
    return DigitalHumanResponse(
        success=True,
        message=message,
        data=DigitalHumanInfo(**item) if item else None,
    )


@router.delete("/{digital_human_id}", response_model=DigitalHumanResponse)
async def delete_digital_human(request: Request, digital_human_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    success, message = await run_in_threadpool(
        service.delete_digital_human,
        digital_human_id,
        user_id,
    )
    if not success:
        raise HTTPException(status_code=404, detail=message)
    return DigitalHumanResponse(success=True, message=message, data=None)


@router.get("/{digital_human_id}/thumbnail")
async def get_digital_human_thumbnail(request: Request, digital_human_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    thumbnail_path = await run_in_threadpool(
        service.get_thumbnail_path,
        digital_human_id,
        user_id,
    )
    if not thumbnail_path or not Path(thumbnail_path).exists():
        raise HTTPException(status_code=404, detail="缩略图不存在")
    return cacheable_file_response(
        request,
        thumbnail_path,
        media_type="image/jpeg",
        filename=f"{digital_human_id}_thumbnail.jpg",
    )


@router.get("/temp/{temp_id}/thumbnail")
async def get_temp_digital_human_thumbnail(request: Request, temp_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    thumbnail_path = await run_in_threadpool(
        service.get_temp_thumbnail_path,
        temp_id,
        user_id,
    )
    if not thumbnail_path or not Path(thumbnail_path).exists():
        raise HTTPException(status_code=404, detail="临时缩略图不存在")
    return cacheable_file_response(
        request,
        thumbnail_path,
        media_type="image/jpeg",
        filename=f"{temp_id}_thumbnail.jpg",
    )


@router.get("/{digital_human_id}/video")
async def get_digital_human_video(request: Request, digital_human_id: str):
    service = get_digital_human_service()
    user_id = get_current_user_id(request)
    video_path = await run_in_threadpool(service.get_video_path, digital_human_id, user_id)
    if not video_path or not Path(video_path).exists():
        raise HTTPException(status_code=404, detail="数字分身视频不存在")
    path = Path(video_path)
    media_type = {
        ".webm": "video/webm",
        ".mov": "video/quicktime",
        ".avi": "video/x-msvideo",
        ".mkv": "video/x-matroska",
    }.get(path.suffix.lower(), "video/mp4")
    return cacheable_file_response(request, path, media_type=media_type, filename=path.name)
