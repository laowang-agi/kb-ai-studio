from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse

from app.api.deps import get_current_user_id, get_task_manager, resolve_user_file_path
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.upload_limits import TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.api.schemas.subtitle_templates import (
    DeleteSubtitleTemplateResponse,
    ImportSubtitleTemplatePackageResponse,
    SaveSubtitleTemplateRequest,
    SaveSubtitleTemplateFromWorkflowTaskRequest,
    SaveSubtitleTemplateResponse,
    SetDefaultSubtitleTemplateResponse,
    SubtitleTemplate,
    SubtitleTemplateListResponse,
    SubtitleTemplatePreviewCompositionRequest,
)
from app.api.schemas.subtitle import SubtitleCompositionResponse
from app.api.schemas.task import TaskCreated
from app.core.local_db import get_data_dir
from app.core.user_context import normalize_user_id
from app.services.cover_service import CoverService
from app.services.subtitle_template_snapshot_service import SubtitleTemplateSnapshotService
from app.services.subtitle_template_service import SubtitleTemplateService
from app.services.template_quota import TemplateQuotaExceededError
from app.services.subtitle_service import SubtitleService

router = APIRouter(prefix="/api/subtitle-templates", tags=["subtitle-templates"])

_BUNDLED_TEMPLATE_PREVIEW_DIR = Path(__file__).resolve().parents[2] / "assets" / "subtitle_preview"
_STANDARD_PREVIEW_BASENAME = "greenscreen_demo_9x16"
_DEFAULT_TEMPLATE_PREVIEW_VIDEO_PATH = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "media"
    / "generated"
    / "subtitle_templates"
    / "__system__"
    / f"{_STANDARD_PREVIEW_BASENAME}.mp4"
)
_DEFAULT_TEMPLATE_PREVIEW_COVER_PATH = _DEFAULT_TEMPLATE_PREVIEW_VIDEO_PATH.with_name(
    f"{_STANDARD_PREVIEW_BASENAME}_cover.jpg"
)
_DEFAULT_TEMPLATE_PREVIEW_SRT_PATH = _DEFAULT_TEMPLATE_PREVIEW_VIDEO_PATH.with_suffix(".srt")

_TEMPLATE_PREVIEW_VIDEO_PATH = _DEFAULT_TEMPLATE_PREVIEW_VIDEO_PATH
_TEMPLATE_PREVIEW_COVER_PATH = _DEFAULT_TEMPLATE_PREVIEW_COVER_PATH
_TEMPLATE_PREVIEW_SRT_PATH = _DEFAULT_TEMPLATE_PREVIEW_SRT_PATH
_STANDARD_PREVIEW_COMPANION_NAMES = (
    f"{_STANDARD_PREVIEW_BASENAME}.mp4",
    f"{_STANDARD_PREVIEW_BASENAME}_cover.jpg",
    f"{_STANDARD_PREVIEW_BASENAME}.srt",
)


def ensure_standard_subtitle_preview_assets() -> tuple[Path, Path, Path]:
    video_overridden = _TEMPLATE_PREVIEW_VIDEO_PATH != _DEFAULT_TEMPLATE_PREVIEW_VIDEO_PATH
    cover_overridden = _TEMPLATE_PREVIEW_COVER_PATH != _DEFAULT_TEMPLATE_PREVIEW_COVER_PATH
    srt_overridden = _TEMPLATE_PREVIEW_SRT_PATH != _DEFAULT_TEMPLATE_PREVIEW_SRT_PATH
    if video_overridden or cover_overridden or srt_overridden:
        cover_path = (
            _TEMPLATE_PREVIEW_COVER_PATH
            if cover_overridden
            else _TEMPLATE_PREVIEW_VIDEO_PATH.with_name(f"{_TEMPLATE_PREVIEW_VIDEO_PATH.stem}_cover.jpg")
        )
        srt_path = (
            _TEMPLATE_PREVIEW_SRT_PATH
            if srt_overridden
            else _TEMPLATE_PREVIEW_VIDEO_PATH.with_suffix(".srt")
        )
        return _TEMPLATE_PREVIEW_VIDEO_PATH, cover_path, srt_path

    system_dir = get_data_dir() / "media" / "generated" / "subtitle_templates" / "__system__"
    target_dir = system_dir
    try:
        system_dir.mkdir(parents=True, exist_ok=True)
        for filename in _STANDARD_PREVIEW_COMPANION_NAMES:
            target_file = system_dir / filename
            bundled_file = _BUNDLED_TEMPLATE_PREVIEW_DIR / filename
            if not target_file.exists() and bundled_file.is_file():
                shutil.copy2(bundled_file, target_file)
    except OSError:
        if (_BUNDLED_TEMPLATE_PREVIEW_DIR / f"{_STANDARD_PREVIEW_BASENAME}.mp4").is_file():
            target_dir = _BUNDLED_TEMPLATE_PREVIEW_DIR

    return (
        target_dir / f"{_STANDARD_PREVIEW_BASENAME}.mp4",
        target_dir / f"{_STANDARD_PREVIEW_BASENAME}_cover.jpg",
        target_dir / f"{_STANDARD_PREVIEW_BASENAME}.srt",
    )


def get_subtitle_template_service() -> SubtitleTemplateService:
    return SubtitleTemplateService()


def get_subtitle_template_snapshot_service() -> SubtitleTemplateSnapshotService:
    return SubtitleTemplateSnapshotService()


def _quota_conflict(exc: TemplateQuotaExceededError) -> HTTPException:
    return HTTPException(status_code=409, detail=exc.to_detail())


def get_subtitle_service() -> SubtitleService:
    return SubtitleService()


def _ensure_standard_preview_cover() -> Path:
    video_path, cover_path, _ = ensure_standard_subtitle_preview_assets()
    if cover_path.exists():
        return cover_path
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Subtitle template preview video not found")
    success, extracted_path, message = CoverService.extract_cover(
        str(video_path),
        str(cover_path),
    )
    if not success or not extracted_path:
        raise HTTPException(status_code=500, detail=message or "Failed to build subtitle template preview cover")
    return Path(extracted_path)


def _resolve_template_preview_asset(template_id: str, user_id: str, asset_field: str) -> Path:
    template = get_subtitle_template_service().get_template(template_id, user_id)
    if not template:
        raise HTTPException(status_code=404, detail="Subtitle template not found")
    stored_path = str(template.get(asset_field) or "").strip()
    if not stored_path:
        raise HTTPException(status_code=404, detail="Template preview asset not found")
    resolved = get_subtitle_template_snapshot_service().resolve_storage_path(stored_path)
    if not resolved.exists():
        raise HTTPException(status_code=404, detail="Template preview asset missing on disk")
    return resolved


def _resolve_template_preview_composition_assets(
    template_id: str,
    preview_mode: str,
    user_id: str,
) -> tuple[Path, Path]:
    if preview_mode == "project_snapshot":
        clean_template_id = str(template_id or "").strip()
        if not clean_template_id:
            raise HTTPException(status_code=400, detail="Template ID is required for a project snapshot preview")
        return (
            _resolve_template_preview_asset(clean_template_id, user_id, "previewVideoPath"),
            _resolve_template_preview_asset(clean_template_id, user_id, "previewSrtPath"),
        )

    video_path, _, srt_path = ensure_standard_subtitle_preview_assets()
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Subtitle template preview video not found")
    if not srt_path.exists():
        raise HTTPException(status_code=404, detail="Subtitle template preview SRT not found")
    return video_path, srt_path


def _cleanup_template_preview_assets(template: dict | None) -> None:
    if not template:
        return
    candidates = [
        str(template.get("previewVideoPath") or "").strip(),
        str(template.get("previewCoverPath") or "").strip(),
        str(template.get("previewSrtPath") or "").strip(),
    ]
    snapshot_service = get_subtitle_template_snapshot_service()
    for raw_path in candidates:
        if not raw_path:
            continue
        resolved = snapshot_service.resolve_storage_path(raw_path)
        target_dir = resolved.parent
        if target_dir.name and target_dir.parent.name == "subtitle_templates":
            shutil.rmtree(target_dir, ignore_errors=True)
            return


@register_task_handler("subtitle_template_save_from_workflow", queue_name="cpu")
def _run_save_subtitle_template_from_workflow_task(task_id: str, payload: dict) -> dict:
    task_log("准备模板", "正在检查字幕样式和预览素材", progress=0.10, progress_visible=True)
    user_id = normalize_user_id(payload.get("user_id"))
    source_video_path = str(resolve_user_file_path(payload.get("source_video_path"), user_id, label="Subtitle template source video"))
    source_srt_path = str(resolve_user_file_path(payload.get("source_srt_path"), user_id, label="Subtitle template source SRT"))
    task_log("生成预览", "正在生成字幕模板预览", progress=0.30, progress_visible=True)
    template = get_subtitle_template_snapshot_service().create_template_from_workflow_snapshot(
        user_id=user_id,
        template_id=str(payload.get("template_id") or "").strip(),
        template_name=str(payload.get("template_name") or "").strip(),
        description=str(payload.get("description") or "").strip(),
        style=dict(payload.get("style") or {}),
        source_video_path=source_video_path,
        source_srt_path=source_srt_path,
        title_text=str(payload.get("title_text") or "").strip(),
    )
    task_log("保存模板", "预览生成完成，正在保存字幕模板", progress=0.92, progress_visible=True)
    return {
        "template": template,
    }


@router.get("/preview-video")
async def get_subtitle_template_preview_video(request: Request):
    video_path, _, _ = ensure_standard_subtitle_preview_assets()
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Subtitle template preview video not found")
    return cacheable_file_response(
        request,
        video_path,
        media_type="video/mp4",
        filename=video_path.name,
        cache_control="public, max-age=3600",
    )


@router.get("/preview-cover")
async def get_subtitle_template_preview_cover(request: Request):
    cover_path = _ensure_standard_preview_cover()
    return cacheable_file_response(
        request,
        cover_path,
        media_type="image/jpeg",
        filename=cover_path.name,
        cache_control="public, max-age=3600",
    )


@router.post("/preview-composition", response_model=SubtitleCompositionResponse)
async def build_subtitle_template_preview_composition(
    payload: SubtitleTemplatePreviewCompositionRequest,
    request: Request,
):
    user_id = get_current_user_id(request)
    video_path, srt_path = _resolve_template_preview_composition_assets(
        payload.template_id,
        payload.preview_mode,
        user_id,
    )
    try:
        result = await run_in_threadpool(
            get_subtitle_service().build_hyperframes_caption_preview,
            video_path=video_path,
            srt_path=srt_path,
            style=payload.style.model_dump(),
            title_text=payload.title_text,
        )
        return SubtitleCompositionResponse(**result)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"字幕模板预览生成失败: {exc}") from exc


@router.post("/save-from-workflow-task", response_model=TaskCreated, status_code=202)
async def save_subtitle_template_from_workflow_task(payload: SaveSubtitleTemplateFromWorkflowTaskRequest, request: Request):
    user_id = get_current_user_id(request)
    try:
        await run_in_threadpool(
            get_subtitle_template_service().assert_can_create_custom_templates,
            user_id,
            1,
        )
    except TemplateQuotaExceededError as exc:
        raise _quota_conflict(exc) from exc
    task_id = get_task_manager().submit(
        "subtitle_template_save_from_workflow",
        _run_save_subtitle_template_from_workflow_task,
        {
            **payload.model_dump(),
            "user_id": user_id,
        },
        task_context={
            "user_id": user_id,
            "project_name": str(payload.project_name or ""),
            "step_key": str(payload.step_key or "step5_subtitle"),
            "message": "正在保存字幕模板，请稍候...",
        },
        pass_task_id=True,
    )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="subtitle_template_save_from_workflow",
            project_name=str(payload.project_name or ""),
            step_key=str(payload.step_key or "step5_subtitle"),
        ).model_dump(),
    )


@router.get("/{template_id}/preview-video")
async def get_template_preview_video(template_id: str, request: Request):
    preview_path = _resolve_template_preview_asset(template_id, get_current_user_id(request), "previewVideoPath")
    return cacheable_file_response(
        request,
        preview_path,
        media_type="video/mp4",
        filename=preview_path.name,
        cache_control="private, max-age=3600",
    )


@router.get("/{template_id}/preview-cover")
async def get_template_preview_cover(template_id: str, request: Request):
    preview_path = _resolve_template_preview_asset(template_id, get_current_user_id(request), "previewCoverPath")
    return cacheable_file_response(
        request,
        preview_path,
        media_type="image/jpeg",
        filename=preview_path.name,
        cache_control="private, max-age=3600",
    )


@router.get("", response_model=SubtitleTemplateListResponse)
async def list_subtitle_templates(request: Request):
    try:
        service = get_subtitle_template_service()
        user_id = get_current_user_id(request)
        templates = service.list_templates(user_id)
        return SubtitleTemplateListResponse(templates=templates, **service.get_quota(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list subtitle templates: {str(exc)}") from exc


@router.get("/package/export")
async def export_subtitle_template_package(request: Request):
    try:
        user_id = get_current_user_id(request)
        package_path = await run_in_threadpool(get_subtitle_template_service().export_templates_package, user_id)
        response = FileResponse(
            path=str(package_path),
            media_type="application/zip",
            filename=package_path.name,
            background=BackgroundTask(lambda: package_path.unlink(missing_ok=True)),
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Authorization, Cookie"
        return response
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to export subtitle templates: {str(exc)}") from exc


@router.post("/package/import", response_model=ImportSubtitleTemplatePackageResponse)
async def import_subtitle_template_package(request: Request, file: UploadFile = File(...)):
    filename = str(file.filename or "").lower()
    if not filename.endswith((".kbsubtpl", ".zip")):
        raise HTTPException(status_code=400, detail="请上传 .kbsubtpl 字幕模板包")
    ensure_content_length_within(request, TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, label="Template package")
    temp_dir = get_data_dir() / "media" / "temp" / "subtitle_template_imports"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"subtitle-template-import-{uuid.uuid4().hex}.kbsubtpl"
    try:
        await run_in_threadpool(copy_upload_to_path, file, temp_path, TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, label="Template package")
        success, message, result = await run_in_threadpool(
            get_subtitle_template_service().import_templates_package,
            temp_path,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return ImportSubtitleTemplatePackageResponse(
            success=True,
            message=message,
            imported=int(result.get("imported") or 0),
            templates=result.get("templates") or [],
        )
    except HTTPException:
        raise
    except TemplateQuotaExceededError as exc:
        raise _quota_conflict(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to import subtitle templates: {str(exc)}") from exc
    finally:
        temp_path.unlink(missing_ok=True)


@router.get("/{template_id}", response_model=SubtitleTemplate)
async def get_subtitle_template(template_id: str, request: Request):
    try:
        template = get_subtitle_template_service().get_template(template_id, get_current_user_id(request))
        if not template:
            raise HTTPException(status_code=404, detail="Subtitle template not found")
        return SubtitleTemplate(**template)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to get subtitle template: {str(exc)}") from exc


@router.post("", response_model=SaveSubtitleTemplateResponse)
async def create_subtitle_template(payload: SaveSubtitleTemplateRequest, request: Request):
    try:
        success, message, template = get_subtitle_template_service().create_template(
            payload.template.model_dump(),
            get_current_user_id(request),
        )
        if not success or template is None:
            raise HTTPException(status_code=400, detail=message)
        return SaveSubtitleTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except TemplateQuotaExceededError as exc:
        raise _quota_conflict(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create subtitle template: {str(exc)}") from exc


@router.put("/{template_id}", response_model=SaveSubtitleTemplateResponse)
async def update_subtitle_template(template_id: str, payload: SaveSubtitleTemplateRequest, request: Request):
    try:
        success, message, template = get_subtitle_template_service().update_template(
            template_id,
            payload.template.model_dump(),
            get_current_user_id(request),
        )
        if not success or template is None:
            status_code = 404 if "不存在" in message else 400
            raise HTTPException(status_code=status_code, detail=message)
        return SaveSubtitleTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to update subtitle template: {str(exc)}") from exc


@router.delete("/clear", response_model=DeleteSubtitleTemplateResponse)
async def clear_subtitle_templates(request: Request):
    try:
        user_id = get_current_user_id(request)
        svc = get_subtitle_template_service()
        all_templates = svc.list_templates(user_id)
        for template in all_templates:
            if not template.get("isSystem"):
                _cleanup_template_preview_assets(template)
        success, message, count = svc.clear_all_templates(user_id)
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return DeleteSubtitleTemplateResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to clear subtitle templates: {str(exc)}") from exc


@router.delete("/{template_id}", response_model=DeleteSubtitleTemplateResponse)
async def delete_subtitle_template(template_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        template = get_subtitle_template_service().get_template(template_id, user_id)
        success, message = get_subtitle_template_service().delete_template(
            template_id,
            user_id,
        )
        if not success:
            raise HTTPException(status_code=404, detail=message)
        _cleanup_template_preview_assets(template)
        return DeleteSubtitleTemplateResponse(success=True, message=message)
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete subtitle template: {str(exc)}") from exc


@router.post("/{template_id}/set-default", response_model=SetDefaultSubtitleTemplateResponse)
async def set_default_subtitle_template(template_id: str, request: Request):
    try:
        success, message = get_subtitle_template_service().set_default(
            template_id,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return SetDefaultSubtitleTemplateResponse(success=True, message=message, template_id=template_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to update default subtitle template: {str(exc)}") from exc
