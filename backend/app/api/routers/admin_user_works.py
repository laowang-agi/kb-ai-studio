"""Administrator-only, read-only user work browser."""

from __future__ import annotations

import mimetypes

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.api.deps import require_admin_user
from app.api.media_response import cacheable_file_response
from app.api.schemas.admin_user_works import (
    AdminUserWorkPage,
    AdminWorksUserPage,
    AdminWorkFilter,
)
from app.services.admin_user_works_service import (
    AdminUserWorksMediaError,
    AdminUserWorksNotFoundError,
    admin_user_works_service,
)


router = APIRouter(prefix="/api/admin/user-works", tags=["admin", "user-works"])


def _set_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, Cookie"


@router.get("/users", response_model=AdminWorksUserPage)
def list_admin_works_users(
    request: Request,
    response: Response,
    q: str = Query(default="", max_length=128),
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
):
    require_admin_user(request)
    _set_no_store(response)
    return admin_user_works_service.list_users(query=q, page=page, page_size=page_size)


@router.get("", response_model=AdminUserWorkPage)
def list_admin_user_works(
    request: Request,
    response: Response,
    user_id: str = Query(..., min_length=1, max_length=128),
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    status: AdminWorkFilter = Query(default="all"),
    search: str = Query(default="", max_length=200),
):
    require_admin_user(request)
    _set_no_store(response)
    try:
        return admin_user_works_service.list_works(
            user_id=user_id,
            page=page,
            page_size=page_size,
            status=status,
            search=search,
        )
    except AdminUserWorksNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/media/{project_id}/cover-thumbnail")
def get_admin_work_cover(project_id: str, request: Request):
    require_admin_user(request)
    return _media_response(project_id, "cover", request)


@router.get("/media/{project_id}/final-video")
def get_admin_work_video(project_id: str, request: Request):
    require_admin_user(request)
    return _media_response(project_id, "video", request)


def _media_response(project_id: str, media_kind: str, request: Request):
    try:
        asset = admin_user_works_service.resolve_media(project_id, media_kind)
    except (AdminUserWorksNotFoundError, AdminUserWorksMediaError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    guessed_type, _ = mimetypes.guess_type(str(asset.path))
    expected_prefix = "image/" if media_kind == "cover" else "video/"
    media_type = guessed_type if guessed_type and guessed_type.startswith(expected_prefix) else "application/octet-stream"
    response = cacheable_file_response(
        request,
        asset.path,
        media_type=media_type,
        cache_control="private, no-store",
        content_disposition_type="inline",
    )
    response.headers["Content-Disposition"] = "inline"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
