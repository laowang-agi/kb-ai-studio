from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Path as PathParam, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.api.deps import get_current_user_id, resolve_user_file_path
from app.api.media_response import cacheable_file_response
from app.api.upload_limits import (
    COVER_IMAGE_UPLOAD_MAX_BYTES,
    TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES,
    copy_upload_to_path,
    ensure_content_length_within,
    read_upload_bytes,
)
from app.api.schemas.cover_templates import (
    CoverTemplate,
    CoverTemplateImageUploadResponse,
    CoverTemplateListResponse,
    CoverTemplatePreviewCompositionRequest,
    CoverTemplatePreviewCompositionResponse,
    DeleteCoverTemplateResponse,
    ImportCoverTemplatePackageResponse,
    SaveCoverTemplateFromWorkflowRequest,
    SaveCoverTemplateRequest,
    SaveCoverTemplateResponse,
    SetDefaultCoverTemplateResponse,
)
from app.core.local_db import get_data_dir
from app.services.content_safety_service import ContentSafetyViolation, get_content_safety_service
from app.services.cover_template_service import CoverTemplateService, get_cover_template_service
from app.services.cover_service import CoverService
from app.services.template_quota import TemplateQuotaExceededError

router = APIRouter(prefix="/api/cover-templates", tags=["cover-templates"])
CoverTemplateId = Annotated[
    str,
    PathParam(min_length=1, max_length=128, description="Cover template ID"),
]


def _quota_conflict(exc: TemplateQuotaExceededError) -> HTTPException:
    return HTTPException(status_code=409, detail=exc.to_detail())

def _save_cover_template_from_workflow(payload: dict, user_id: str) -> tuple[bool, str, dict | None]:
    custom_cover_path = str(payload.get("custom_cover_path") or "").strip() or None
    if custom_cover_path:
        custom_cover_path = str(resolve_user_file_path(custom_cover_path, user_id, label="Cover template source image"))
    fallback_cover_path = ""
    return get_cover_template_service().create_template_from_workflow(
        template_id=str(payload.get("template_id") or "").strip(),
        name=str(payload.get("template_name") or "").strip(),
        description=str(payload.get("description") or "").strip(),
        style=payload.get("style") if isinstance(payload.get("style"), dict) else {},
        text_layout=payload.get("text_layout") if isinstance(payload.get("text_layout"), dict) else None,
        layout_version=int(payload.get("layout_version") or 1),
        source_mode=str(payload.get("source_mode") or "clean_first_frame"),
        custom_cover_path=custom_cover_path,
        custom_cover_mode=str(payload.get("custom_cover_mode") or "overlay_text"),
        fallback_cover_path=fallback_cover_path,
        preview_class_name=str(payload.get("preview_class_name") or "").strip(),
        is_default=bool(payload.get("is_default", False)),
        composition_template=str(payload.get("composition_template") or "classic-title").strip(),
        preview_title_text=str(payload.get("title_text") or "").strip(),
        user_id=user_id,
    )


def _save_uploaded_cover_template_image(template_id: str, filename: str, content: bytes, user_id: str) -> str:
    return get_cover_template_service().save_uploaded_cover_image(
        template_id=template_id,
        user_id=user_id,
        filename=filename,
        content=content,
    )


def _assert_cover_template_upload_safe(template_id: str, filename: str, content: bytes, user_id: str) -> None:
    suffix = Path(filename or "").suffix.lower() or ".png"
    if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Unsupported cover image format")
    temp_dir = get_data_dir() / "temp_uploads" / "content_safety" / "cover_templates"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4().hex}{suffix}"
    try:
        temp_path.write_bytes(content)
        get_content_safety_service().assert_image_allowed(
            temp_path,
            user_id=user_id,
            source_type="cover_template_image_upload",
            source_id=template_id,
            display_name=filename or "cover.png",
        )
    finally:
        temp_path.unlink(missing_ok=True)


def _validate_cover_preview_image_url(value: str) -> str:
    source = str(value or "").strip()
    if source.startswith("data:image/"):
        return source
    if source.startswith("/api/cover-templates/"):
        return source
    raise ValueError("Preview image must be an embedded image or a cover-template asset URL")


@router.get("", response_model=CoverTemplateListResponse)
async def list_cover_templates(request: Request):
    try:
        service = get_cover_template_service()
        user_id = get_current_user_id(request)
        templates, quota = await run_in_threadpool(
            lambda: (service.list_templates(user_id), service.get_quota(user_id)),
        )
        return CoverTemplateListResponse(templates=templates, **quota)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list cover templates: {str(exc)}") from exc


@router.post("/preview-composition", response_model=CoverTemplatePreviewCompositionResponse)
async def build_cover_template_preview_composition(payload: CoverTemplatePreviewCompositionRequest, request: Request):
    try:
        get_current_user_id(request)
        style = CoverTemplateService._normalize_style(payload.style)
        result = await run_in_threadpool(
            CoverService.build_cover_composition_html_from_dimensions,
            width=payload.width,
            height=payload.height,
            base_image_url=_validate_cover_preview_image_url(payload.base_image_url),
            title_text=payload.title_text.strip(),
            overlay_text=bool(payload.overlay_text),
            image_blur_strength=int(style.get("image_blur_strength") or 0) if payload.overlay_text else 0,
            style_config={
                **style,
                "font_name": str(style.get("font") or "arial"),
                "composition_template": CoverTemplateService._normalize_composition_template(payload.composition_template),
            },
            font_url=CoverService.resolve_cover_font_file_url(str(style.get("font") or "arial")),
            text_layout=payload.text_layout.model_dump() if payload.text_layout is not None else None,
        )
        return CoverTemplatePreviewCompositionResponse(success=True, **result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"封面模板预览生成失败: {exc}") from exc


@router.get("/package/export")
async def export_cover_template_package(request: Request):
    try:
        user_id = get_current_user_id(request)
        package_path = await run_in_threadpool(get_cover_template_service().export_templates_package, user_id)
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
        raise HTTPException(status_code=500, detail=f"Failed to export cover templates: {str(exc)}") from exc


@router.post("/package/import", response_model=ImportCoverTemplatePackageResponse)
async def import_cover_template_package(request: Request, file: UploadFile = File(...)):
    filename = str(file.filename or "").lower()
    if not filename.endswith(".kbcovertpl"):
        raise HTTPException(status_code=400, detail="请上传 .kbcovertpl 封面模板包")
    ensure_content_length_within(request, TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, label="Template package")
    temp_dir = get_data_dir() / "media" / "temp" / "cover_template_imports"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"cover-template-import-{uuid.uuid4().hex}.kbcovertpl"
    try:
        await run_in_threadpool(copy_upload_to_path, file, temp_path, TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, label="Template package")
        success, message, result = await run_in_threadpool(
            get_cover_template_service().import_templates_package,
            temp_path,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return ImportCoverTemplatePackageResponse(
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
        raise HTTPException(status_code=500, detail=f"Failed to import cover templates: {str(exc)}") from exc
    finally:
        temp_path.unlink(missing_ok=True)


@router.get("/{template_id}", response_model=CoverTemplate)
async def get_cover_template(template_id: CoverTemplateId, request: Request):
    try:
        template = await run_in_threadpool(
            get_cover_template_service().get_template,
            template_id,
            get_current_user_id(request),
        )
        if not template:
            raise HTTPException(status_code=404, detail="Cover template not found")
        return CoverTemplate(**template)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to get cover template: {str(exc)}") from exc


@router.get("/{template_id}/cover-image")
async def get_cover_template_image(template_id: CoverTemplateId, request: Request):
    try:
        path = await run_in_threadpool(
            get_cover_template_service().resolve_template_cover_image_path,
            template_id,
            get_current_user_id(request),
        )
        return cacheable_file_response(request, path, filename=path.name, cache_control="private, no-store")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load cover template image: {str(exc)}") from exc


@router.post("/{template_id}/cover-image", response_model=CoverTemplateImageUploadResponse)
async def upload_cover_template_image(template_id: CoverTemplateId, request: Request, file: UploadFile = File(...)):
    try:
        user_id = get_current_user_id(request)
        ensure_content_length_within(request, COVER_IMAGE_UPLOAD_MAX_BYTES, label="Cover image")
        content = await read_upload_bytes(file, COVER_IMAGE_UPLOAD_MAX_BYTES, label="Cover image")
        await run_in_threadpool(
            _assert_cover_template_upload_safe,
            template_id,
            file.filename or "cover.png",
            content,
            user_id,
        )
        path = await run_in_threadpool(
            _save_uploaded_cover_template_image,
            template_id,
            file.filename or "cover.png",
            content,
            user_id,
        )
        return CoverTemplateImageUploadResponse(success=True, message="Cover template image uploaded", path=path)
    except ContentSafetyViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to upload cover template image: {str(exc)}") from exc


@router.post("", response_model=SaveCoverTemplateResponse)
async def create_cover_template(payload: SaveCoverTemplateRequest, request: Request):
    try:
        success, message, template = get_cover_template_service().create_template(
            payload.template.model_dump(),
            get_current_user_id(request),
        )
        if not success or template is None:
            raise HTTPException(status_code=400, detail=message)
        return SaveCoverTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except TemplateQuotaExceededError as exc:
        raise _quota_conflict(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create cover template: {str(exc)}") from exc


@router.post("/from-workflow", response_model=SaveCoverTemplateResponse)
async def create_cover_template_from_workflow(payload: SaveCoverTemplateFromWorkflowRequest, request: Request):
    try:
        success, message, template = await run_in_threadpool(
            _save_cover_template_from_workflow,
            payload.model_dump(),
            get_current_user_id(request),
        )
        if not success or template is None:
            raise HTTPException(status_code=400, detail=message)
        return SaveCoverTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except TemplateQuotaExceededError as exc:
        raise _quota_conflict(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to save cover template from workflow: {str(exc)}") from exc


@router.put("/{template_id}", response_model=SaveCoverTemplateResponse)
async def update_cover_template(template_id: CoverTemplateId, payload: SaveCoverTemplateRequest, request: Request):
    try:
        success, message, template = await run_in_threadpool(
            get_cover_template_service().update_template,
            template_id,
            payload.template.model_dump(),
            get_current_user_id(request),
        )
        if not success or template is None:
            status_code = 404 if "not found" in message.lower() or "不存在" in message else 400
            raise HTTPException(status_code=status_code, detail=message)
        return SaveCoverTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to update cover template: {str(exc)}") from exc


@router.delete("/clear", response_model=DeleteCoverTemplateResponse)
async def clear_cover_templates(request: Request):
    try:
        success, message, _count = await run_in_threadpool(
            get_cover_template_service().clear_all_templates,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return DeleteCoverTemplateResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to clear cover templates: {str(exc)}") from exc


@router.delete("/{template_id}", response_model=DeleteCoverTemplateResponse)
async def delete_cover_template(template_id: CoverTemplateId, request: Request):
    try:
        success, message = await run_in_threadpool(
            get_cover_template_service().delete_template,
            template_id,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteCoverTemplateResponse(success=True, message=message)
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete cover template: {str(exc)}") from exc


@router.post("/{template_id}/set-default", response_model=SetDefaultCoverTemplateResponse)
async def set_default_cover_template(template_id: CoverTemplateId, request: Request):
    try:
        success, message = get_cover_template_service().set_default(
            template_id,
            get_current_user_id(request),
        )
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return SetDefaultCoverTemplateResponse(success=True, message=message, template_id=template_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to update default cover template: {str(exc)}") from exc
