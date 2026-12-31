from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.api.deps import (
    get_current_user_id,
    get_task_manager,
    require_sensitive_consent,
    save_upload,
)
from app.api.media_response import cacheable_file_response
from app.api.audio_upload_validation import validate_reference_audio_upload
from app.api.task_registry import register_task_handler
from app.api.upload_limits import AUDIO_UPLOAD_MAX_BYTES, ensure_content_length_within
from app.api.schemas.emotion_reference import (
    CreateEmotionReferenceRequest,
    DeleteEmotionReferenceResponse,
    EmotionReferenceListResponse,
    SaveEmotionReferenceResponse,
    UpdateEmotionReferenceRequest,
)
from app.api.schemas.task import TaskCreated
from app.core.user_context import DEFAULT_USER_ID
from app.services.gpu_resource_manager import gpu_task
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user
from app.services.emotion_reference_service import EmotionReferenceService

router = APIRouter(prefix="/api/emotion-reference", tags=["emotion-reference"])

emotion_reference_service = EmotionReferenceService()


@register_task_handler("emotion_reference_process_audio", queue_name="gpu")
def _run_process_emotion_reference_audio_task(
    saved_path: str,
    filename: str,
    *,
    enhance_audio: bool = True,
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    try:
        user_id = require_sensitive_consent_for_user(user_id)
        with gpu_task("asr"):
            return emotion_reference_service.prepare_reference_audio(
                saved_path,
                filename,
                enhance_audio=enhance_audio,
                user_id=user_id,
            )
    finally:
        with suppress(OSError):
            Path(saved_path).unlink(missing_ok=True)


@router.get("", response_model=EmotionReferenceListResponse)
async def list_emotion_reference_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        return EmotionReferenceListResponse(items=emotion_reference_service.list_entries(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取情感参考库失败: {str(exc)}") from exc


@router.post("/process-audio", response_model=TaskCreated, status_code=202)
async def process_emotion_reference_audio(
    request: Request,
    file: UploadFile = File(..., description="情感参考音频文件"),
    enhance_audio: bool = Form(True, description="是否先进行声音提纯"),
):
    user_id = require_sensitive_consent(request)
    ensure_content_length_within(request, AUDIO_UPLOAD_MAX_BYTES, label="Audio upload")
    validate_reference_audio_upload(file)
    saved_path = await save_upload(file, AUDIO_UPLOAD_MAX_BYTES, "Audio upload", user_id)
    try:
        task_id = get_task_manager().submit(
            "emotion_reference_process_audio",
            _run_process_emotion_reference_audio_task,
            saved_path,
            file.filename or "",
            enhance_audio=enhance_audio,
            user_id=user_id,
            task_context={
                "user_id": user_id,
                "message": "已提交任务，正在排队等待",
                "progress": 0.02,
                "progress_visible": True,
            },
        )
    except Exception:
        with suppress(OSError):
            Path(saved_path).unlink(missing_ok=True)
        raise
    return JSONResponse(
        status_code=202,
        content=TaskCreated(task_id=task_id, status="pending").model_dump(),
    )


@router.post("", response_model=SaveEmotionReferenceResponse)
async def create_emotion_reference_entry(request: CreateEmotionReferenceRequest, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    try:
        item = await run_in_threadpool(
            emotion_reference_service.create_entry,
            name=request.name,
            description=request.description,
            temp_audio_id=request.tempAudioId,
            user_id=user_id,
        )
        return SaveEmotionReferenceResponse(success=True, message="情感参考已保存", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存情感参考失败: {str(exc)}") from exc


@router.delete("/clear", response_model=DeleteEmotionReferenceResponse)
async def clear_emotion_reference_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, _ = await run_in_threadpool(emotion_reference_service.clear_all_entries, user_id)
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return DeleteEmotionReferenceResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"清空情感参考库失败: {str(exc)}") from exc


@router.delete("/{entry_id}", response_model=DeleteEmotionReferenceResponse)
async def delete_emotion_reference_entry(entry_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = emotion_reference_service.delete_entry(entry_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteEmotionReferenceResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"删除情感参考失败: {str(exc)}") from exc


@router.put("/{entry_id}", response_model=SaveEmotionReferenceResponse)
async def update_emotion_reference_entry(entry_id: str, request: UpdateEmotionReferenceRequest, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    try:
        item = await run_in_threadpool(
            emotion_reference_service.update_entry,
            entry_id=entry_id,
            name=request.name,
            description=request.description,
            user_id=user_id,
        )
        return SaveEmotionReferenceResponse(success=True, message="情感参考信息已更新", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新情感参考失败: {str(exc)}") from exc


@router.get("/audio/{entry_id}")
async def get_emotion_reference_audio(entry_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = emotion_reference_service.get_audio_path(entry_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=emotion_reference_service.guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取情感参考音频失败: {str(exc)}") from exc


@router.get("/temp-audio/{temp_audio_id}")
async def get_temp_emotion_audio(temp_audio_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = emotion_reference_service.get_temp_audio_path(temp_audio_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=emotion_reference_service.guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取临时情感音频失败: {str(exc)}") from exc


@router.delete("/temp-audio/{temp_audio_id}", response_model=DeleteEmotionReferenceResponse)
async def discard_temp_emotion_audio(temp_audio_id: str, request: Request):
    user_id = get_current_user_id(request)
    await run_in_threadpool(emotion_reference_service.discard_temp_audio, temp_audio_id, user_id)
    return DeleteEmotionReferenceResponse(success=True, message="临时情感音频已清理")
