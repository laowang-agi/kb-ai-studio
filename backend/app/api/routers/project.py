"""Project management API."""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask

from app.api.deps import get_current_user_id, get_project_service, require_admin_user, require_project_mutable
from app.api.media_response import cacheable_file_response
from app.api.schemas.project import CreateProjectRequest, ProjectCleanupRunRequest, UpdateStepRequest
from app.api.upload_limits import PROJECT_PACKAGE_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.settings import settings
from app.services.project_cleanup_service import ProjectCleanupService
from app.services.project_service import (
    MetahumanGenerationConflictError,
    MetahumanTaskActiveError,
    ProjectBatchLockedError,
    ProjectDeleteBlockedError,
)

router = APIRouter()


@router.post("/project")
def create_project(req: CreateProjectRequest, request: Request):
    svc = get_project_service()
    try:
        return svc.create_project(req.name, get_current_user_id(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProjectBatchLockedError as exc:
        _raise_batch_locked(exc)


@router.get("/project")
def list_projects(request: Request):
    svc = get_project_service()
    return {"projects": svc.list_projects(get_current_user_id(request))}


@router.get("/project/summary")
def list_projects_summary(request: Request):
    svc = get_project_service()
    return {"projects": svc.list_projects_summary(get_current_user_id(request))}


@router.get("/api/project-cleanup/policy")
def get_project_cleanup_policy():
    return ProjectCleanupService(get_project_service()).get_policy()


@router.post("/api/project-cleanup/run")
async def run_project_cleanup(req: ProjectCleanupRunRequest, request: Request):
    require_admin_user(request)
    if not req.dry_run and not settings.PROJECT_CLEANUP_API_APPLY_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Project cleanup apply is disabled for HTTP API. Use dry_run=true or run scripts/project_cleanup.py on the server.",
        )
    service = ProjectCleanupService(get_project_service())
    return await run_in_threadpool(
        service.run,
        dry_run=req.dry_run,
        force=req.force,
        retention_days=req.retention_days,
        mode=req.mode,
    )


@router.post("/project/package/import")
async def import_project_package(request: Request, file: UploadFile = File(...)):
    filename = str(file.filename or "").lower()
    if not filename.endswith((".kbproj", ".zip")):
        raise HTTPException(status_code=400, detail="请上传 .kbproj 项目包")
    ensure_content_length_within(request, PROJECT_PACKAGE_UPLOAD_MAX_BYTES, label="Project package")
    temp_dir = get_project_service().get_package_import_temp_dir()
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"project-import-{uuid.uuid4().hex}.kbproj"
    try:
        await run_in_threadpool(copy_upload_to_path, file, temp_path, PROJECT_PACKAGE_UPLOAD_MAX_BYTES, label="Project package")
        return await run_in_threadpool(
            get_project_service().import_project_package,
            temp_path,
            get_current_user_id(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导入项目包失败: {str(exc)}") from exc
    finally:
        temp_path.unlink(missing_ok=True)


@router.get("/project/{name}")
def get_project(name: str, request: Request):
    svc = get_project_service()
    try:
        project = svc.get_existing_project(name, get_current_user_id(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@router.delete("/project/{name}")
def delete_project(name: str, request: Request):
    svc = get_project_service()
    try:
        ok = svc.delete_project(name, get_current_user_id(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ProjectDeleteBlockedError, ProjectBatchLockedError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not ok:
        return JSONResponse(status_code=404, content={"detail": "项目不存在"})
    return {"message": "ok"}


@router.get("/project/{name}/package/export")
async def export_project_package(name: str, request: Request):
    try:
        package_path = await run_in_threadpool(
            get_project_service().export_project_package,
            name,
            get_current_user_id(request),
        )
        response = FileResponse(
            path=str(package_path),
            media_type="application/octet-stream",
            filename=package_path.name,
            background=BackgroundTask(lambda: package_path.unlink(missing_ok=True)),
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Authorization, Cookie"
        return response
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导出项目包失败: {str(exc)}") from exc


@router.post("/project/{name}/package/export/prepare")
async def prepare_project_package_export(name: str, request: Request):
    try:
        package_path = await run_in_threadpool(
            get_project_service().export_project_package,
            name,
            get_current_user_id(request),
        )
        package_name = package_path.name
        return {
            "filename": package_name,
            "size_bytes": package_path.stat().st_size,
            "download_url": f"/project/{quote(name, safe='')}/package/export/prepared/{quote(package_name, safe='')}",
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导出项目包失败: {str(exc)}") from exc


@router.get("/project/{name}/package/export/prepared/{filename}")
async def download_prepared_project_package(name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename or not safe_filename.endswith(".kbproj"):
        raise HTTPException(status_code=400, detail="Invalid project package filename")
    package_path = get_project_service().get_package_export_temp_dir(get_current_user_id(request)) / safe_filename
    if not package_path.exists():
        raise HTTPException(status_code=404, detail="Project package is not ready or has expired")
    response = FileResponse(
        path=str(package_path),
        media_type="application/octet-stream",
        filename=package_path.name,
        background=BackgroundTask(lambda: package_path.unlink(missing_ok=True)),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization, Cookie"
    return response


@router.get("/project/{name}/progress")
def get_progress(name: str, request: Request):
    svc = get_project_service()
    try:
        return svc.get_progress(name, get_current_user_id(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/project/{name}/step")
def update_step(name: str, req: UpdateStepRequest, request: Request):
    svc = get_project_service()
    user_id = get_current_user_id(request)
    try:
        require_project_mutable(name, user_id)
        return svc.update_step(name, req.step_key, req.updates, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (MetahumanTaskActiveError, MetahumanGenerationConflictError) as exc:
        raise HTTPException(status_code=409, detail=exc.to_detail()) from exc
    except ProjectBatchLockedError as exc:
        _raise_batch_locked(exc)


def _raise_batch_locked(exc: ProjectBatchLockedError) -> None:
    raise HTTPException(
        status_code=409,
        detail={
            "code": "batch_project_locked",
            "message": str(exc),
            "run_id": exc.run_id,
            "item_id": exc.item_id,
        },
    ) from exc


@router.get("/project-summary")
def list_projects_summary_legacy(request: Request):
    return list_projects_summary(request)


@router.get("/project/{name}/cover-thumbnail")
def get_project_cover_thumbnail(name: str, request: Request):
    svc = get_project_service()
    cover_path = svc.resolve_cover_path(name, get_current_user_id(request))
    if not cover_path:
        raise HTTPException(status_code=404, detail="项目封面不存在")
    path = Path(cover_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="封面文件不存在")
    media_type, _ = mimetypes.guess_type(str(path))
    return cacheable_file_response(request, path, media_type=media_type or "image/png", filename=path.name)


@router.get("/project/{name}/final-video")
def get_project_final_video(name: str, request: Request):
    svc = get_project_service()
    video_path = svc.resolve_final_video_path(name, get_current_user_id(request))
    if not video_path:
        raise HTTPException(status_code=404, detail="项目视频不存在")
    path = Path(video_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    media_type, _ = mimetypes.guess_type(str(path))
    return cacheable_file_response(request, path, media_type=media_type or "video/mp4", filename=path.name)
