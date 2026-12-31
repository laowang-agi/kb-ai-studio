"""Copywriting extraction endpoints."""

from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.responses import JSONResponse

from app.api.deps import (
    get_current_user_id,
    get_extract_service,
    get_task_manager,
    save_upload,
)
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.audio_upload_validation import validate_reference_audio_upload
from app.api.upload_limits import (
    AUDIO_UPLOAD_MAX_BYTES,
    EXTRACT_VIDEO_UPLOAD_MAX_BYTES,
    ensure_content_length_within,
)
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.gpu_resource_manager import gpu_task
from app.services.reference_audio_normalizer import probe_audio, transcode_to_compatible_wav

router = APIRouter()


def _parse_form_bool(value: object, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


@register_task_handler("extract_audio", queue_name="gpu")
def _run_extract_audio_task(
    audio_path: str,
    *,
    enhance_audio: bool = False,
    project_name: str = "",
    user_id: str = DEFAULT_USER_ID,
    cleanup_source: bool = False,
) -> dict:
    source_path = Path(audio_path)
    normalized_path = source_path.with_name(f".{source_path.stem}_extract_normalized.wav")
    try:
        duration = probe_audio(source_path).duration_seconds
        transcode_to_compatible_wav(source_path, normalized_path, duration_seconds=duration)
        audio_path = str(normalized_path)
        result = _run_extract_audio_normalized(
            audio_path,
            enhance_audio=enhance_audio,
            project_name="",
            user_id=user_id,
        )
        if project_name.strip():
            result["source_file_path"] = get_extract_service().persist_source_upload(
                str(source_path), project_name, "01_copywriting", user_id
            )
        return result
    finally:
        with suppress(OSError):
            normalized_path.unlink(missing_ok=True)
        if cleanup_source:
            with suppress(OSError):
                source_path.unlink(missing_ok=True)


def _run_extract_audio_normalized(
    audio_path: str,
    *,
    enhance_audio: bool,
    project_name: str,
    user_id: str,
) -> dict:
    with gpu_task("asr"):
        return get_extract_service().extract_from_audio(
            audio_path,
            enhance_audio=enhance_audio,
            project_name=project_name,
            user_id=user_id,
            progress_callback=lambda progress, message: task_log(
                "音频提取",
                message,
                progress=progress,
                progress_visible=True,
            ),
        )


@register_task_handler("extract_video", queue_name="gpu")
def _run_extract_video_task(
    video_path: str,
    *,
    enhance_audio: bool = True,
    project_name: str = "",
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    with gpu_task("asr"):
        return get_extract_service().extract_from_video(
            video_path,
            enhance_audio=enhance_audio,
            project_name=project_name,
            user_id=user_id,
            progress_callback=lambda progress, message: task_log(
                "视频提取",
                message,
                progress=progress,
                progress_visible=True,
            ),
        )


@register_task_handler("extract_link", queue_name="gpu")
def _run_extract_link_task(
    url: str,
    *,
    enhance_audio: bool = True,
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    with gpu_task("asr"):
        return get_extract_service().extract_from_link(
            url,
            enhance_audio=enhance_audio,
            user_id=user_id,
            progress_callback=lambda progress, message: task_log(
                "链接提取",
                message,
                progress=progress,
                progress_visible=True,
            ),
        )


@router.post("/extract/audio", response_model=TaskCreated, status_code=202)
async def extract_from_audio(
    request: Request,
):
    user_id = get_current_user_id(request)
    ensure_content_length_within(request, AUDIO_UPLOAD_MAX_BYTES, label="Audio upload")
    form = await request.form(max_part_size=AUDIO_UPLOAD_MAX_BYTES)
    file = form.get("file")
    file_path = str(form.get("file_path") or "").strip()
    enhance_audio = _parse_form_bool(form.get("enhance_audio"), False)
    project_name = str(form.get("project_name") or "").strip()

    # 支持两种模式：上传文件 或 使用服务端已有文件路径
    uploaded_path: Path | None = None
    if isinstance(file, UploadFile):
        validate_reference_audio_upload(file)
        saved_path = await save_upload(file, AUDIO_UPLOAD_MAX_BYTES, "Audio upload", user_id)
        uploaded_path = Path(saved_path)
    elif file_path:
        if normalize_user_id(user_id) != DEFAULT_USER_ID:
            raise HTTPException(status_code=400, detail="Server-side file paths are not allowed for authenticated users; upload the file instead.")
        saved_path = file_path
    else:
        raise HTTPException(status_code=400, detail="缺少音频文件")

    tm = get_task_manager()
    try:
        task_id = tm.submit(
            "extract_audio",
            _run_extract_audio_task,
            saved_path,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": "step1_copywriting",
                "message": "正在提取原文",
            },
            enhance_audio=enhance_audio,
            project_name=project_name,
            user_id=user_id,
            cleanup_source=uploaded_path is not None,
        )
    except Exception:
        if uploaded_path is not None:
            with suppress(OSError):
                uploaded_path.unlink(missing_ok=True)
        raise
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="extract_audio",
            project_name=project_name,
            step_key="step1_copywriting",
        ).model_dump(),
    )


@router.post("/extract/video", response_model=TaskCreated, status_code=202)
async def extract_from_video(
    request: Request,
):
    user_id = get_current_user_id(request)
    ensure_content_length_within(request, EXTRACT_VIDEO_UPLOAD_MAX_BYTES, label="Extract video upload")
    form = await request.form(max_part_size=EXTRACT_VIDEO_UPLOAD_MAX_BYTES)
    file = form.get("file")
    file_path = str(form.get("file_path") or "").strip()
    enhance_audio = _parse_form_bool(form.get("enhance_audio"), True)
    project_name = str(form.get("project_name") or "").strip()

    # 支持两种模式：上传文件 或 使用服务端已有文件路径
    uploaded_path: Path | None = None
    if isinstance(file, UploadFile):
        saved_path = await save_upload(file, EXTRACT_VIDEO_UPLOAD_MAX_BYTES, "Extract video upload", user_id)
        uploaded_path = Path(saved_path)
    elif file_path:
        if normalize_user_id(user_id) != DEFAULT_USER_ID:
            raise HTTPException(status_code=400, detail="Server-side file paths are not allowed for authenticated users; upload the file instead.")
        saved_path = file_path
    else:
        raise HTTPException(status_code=400, detail="缺少视频文件")

    tm = get_task_manager()
    try:
        task_id = tm.submit(
            "extract_video",
            _run_extract_video_task,
            saved_path,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": "step1_copywriting",
                "message": "正在提取原文",
            },
            enhance_audio=enhance_audio,
            project_name=project_name,
            user_id=user_id,
        )
    except Exception:
        if uploaded_path is not None:
            with suppress(OSError):
                uploaded_path.unlink(missing_ok=True)
        raise
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="extract_video",
            project_name=project_name,
            step_key="step1_copywriting",
        ).model_dump(),
    )


@router.post("/extract/link", response_model=TaskCreated, status_code=202)
async def extract_from_link(
    request: Request,
    url: str = Form(..., description="Shared link"),
    enhance_audio: bool = Form(True, description="Whether to enhance voice"),
    project_name: str = Form("", description="Project name for task tracking"),
):
    user_id = get_current_user_id(request)
    tm = get_task_manager()
    task_id = tm.submit(
        "extract_link",
        _run_extract_link_task,
        url,
        task_context={
            "user_id": user_id,
            "project_name": project_name,
            "step_key": "step1_copywriting",
            "message": "正在提取原文",
        },
        enhance_audio=enhance_audio,
        user_id=user_id,
    )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="extract_link",
            project_name=project_name,
            step_key="step1_copywriting",
        ).model_dump(),
    )
