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
from app.api.schemas.task import TaskCreated
from app.api.schemas.voice_library import (
    CreateVoiceLibraryRequest,
    DeleteVoiceLibraryResponse,
    SaveVoiceLibraryResponse,
    UpdateVoiceLibraryRequest,
    VoiceLibraryListResponse,
)
from app.core.user_context import DEFAULT_USER_ID
from app.services.gpu_resource_manager import gpu_task
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user
from app.services.voice_library_service import VoiceLibraryService

router = APIRouter(prefix="/api/voice-library", tags=["voice-library"])

voice_library_service = VoiceLibraryService()


@register_task_handler("voice_library_process_audio", queue_name="gpu")
def _run_process_voice_reference_audio_task(
    saved_path: str,
    filename: str,
    *,
    enhance_audio: bool = True,
    recognize_text: bool = True,
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    try:
        user_id = require_sensitive_consent_for_user(user_id)
        with gpu_task("asr"):
            return voice_library_service.prepare_reference_audio(
                saved_path,
                filename,
                enhance_audio=enhance_audio,
                recognize_text=recognize_text,
                user_id=user_id,
            )
    finally:
        with suppress(OSError):
            Path(saved_path).unlink(missing_ok=True)


@router.get("", response_model=VoiceLibraryListResponse)
async def list_voice_library_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        return VoiceLibraryListResponse(items=voice_library_service.list_entries(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取音色库失败: {str(exc)}") from exc


@router.post("/process-audio", response_model=TaskCreated, status_code=202)
async def process_voice_reference_audio(
    request: Request,
    file: UploadFile = File(..., description="参考音频文件"),
    enhance_audio: bool = Form(True, description="是否先进行声音提纯"),
    recognize_text: bool = Form(True, description="是否自动识别参考音频文本"),
):
    user_id = require_sensitive_consent(request)
    ensure_content_length_within(request, AUDIO_UPLOAD_MAX_BYTES, label="Audio upload")
    validate_reference_audio_upload(file)
    saved_path = await save_upload(file, AUDIO_UPLOAD_MAX_BYTES, "Audio upload", user_id)
    try:
        task_id = get_task_manager().submit(
            "voice_library_process_audio",
            _run_process_voice_reference_audio_task,
            saved_path,
            file.filename or "",
            enhance_audio=enhance_audio,
            recognize_text=recognize_text,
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


@router.post("", response_model=SaveVoiceLibraryResponse)
async def create_voice_library_entry(request: CreateVoiceLibraryRequest, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    try:
        item = await run_in_threadpool(
            voice_library_service.create_entry,
            name=request.name,
            reference_text=request.referenceText,
            temp_audio_id=request.tempAudioId,
            user_id=user_id,
        )
        return SaveVoiceLibraryResponse(success=True, message="音色已保存到音色库", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存音色失败: {str(exc)}") from exc


@router.delete("/clear", response_model=DeleteVoiceLibraryResponse)
async def clear_voice_library_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, _ = await run_in_threadpool(voice_library_service.clear_all_entries, user_id)
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return DeleteVoiceLibraryResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"清空音色库失败: {str(exc)}") from exc


@router.delete("/{entry_id}", response_model=DeleteVoiceLibraryResponse)
async def delete_voice_library_entry(entry_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = voice_library_service.delete_entry(entry_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteVoiceLibraryResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"删除音色失败: {str(exc)}") from exc


@router.put("/{entry_id}", response_model=SaveVoiceLibraryResponse)
async def update_voice_library_entry(entry_id: str, request: UpdateVoiceLibraryRequest, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    try:
        item = await run_in_threadpool(
            voice_library_service.update_entry,
            entry_id=entry_id,
            name=request.name,
            reference_text=request.referenceText,
            user_id=user_id,
        )
        return SaveVoiceLibraryResponse(success=True, message="音色信息已更新", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新音色失败: {str(exc)}") from exc


@router.get("/audio/{entry_id}")
async def get_voice_library_audio(entry_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = voice_library_service.get_preview_audio_path(entry_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=voice_library_service.guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取音色音频失败: {str(exc)}") from exc


@router.get("/temp-audio/{temp_audio_id}")
async def get_temp_voice_audio(temp_audio_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = voice_library_service.get_temp_audio_path(temp_audio_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=voice_library_service.guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取临时音频失败: {str(exc)}") from exc


@router.delete("/temp-audio/{temp_audio_id}", response_model=DeleteVoiceLibraryResponse)
async def discard_temp_voice_audio(temp_audio_id: str, request: Request):
    user_id = get_current_user_id(request)
    await run_in_threadpool(voice_library_service.discard_temp_audio, temp_audio_id, user_id)
    return DeleteVoiceLibraryResponse(success=True, message="临时参考音频已清理")
