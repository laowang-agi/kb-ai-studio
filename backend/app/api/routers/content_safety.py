from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import require_admin_user
from app.content_safety_models import (
    CONTENT_SAFETY_MODEL_SPECS,
    missing_snapshot_files,
    resolve_hf_home,
)
from app.services.content_safety_admin_service import (
    cleanup_content_safety_scans,
    get_content_safety_scan,
    get_content_safety_stats,
    list_content_safety_scans,
)
from app.services.content_safety_service import (
    get_content_safety_service,
    get_content_safety_runtime_policy,
    get_content_safety_runtime_state,
    get_latest_content_safety_config_change,
    set_content_safety_enabled_override,
    set_content_safety_runtime_policy,
)


router = APIRouter(prefix="/api/content-safety", tags=["content-safety"])
admin_router = APIRouter(prefix="/api/admin/content-safety", tags=["admin", "content-safety"])


class ContentSafetyConfigUpdate(BaseModel):
    enabled: bool | None = Field(..., description="null removes the database override")
    reason: str = Field(default="", max_length=500)


class ContentSafetyRuntimePolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device: Literal["cpu", "cuda", "auto"] | None = Field(
        ...,
        description="null restores the deployment device default",
    )
    gpu_idle_release_seconds: int | None = Field(
        ...,
        ge=0,
        le=86400,
        description="null restores deployment default; zero keeps GPU models resident",
    )
    reason: str = Field(default="", max_length=500)


class ContentSafetyScanCleanupFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(default="", max_length=32)
    source: str = Field(default="", max_length=128)
    media: str = Field(default="", max_length=32)
    user: str = Field(default="", max_length=128)
    q: str = Field(default="", max_length=200)
    date_from: date | None = None
    date_to: date | None = None


class ContentSafetyScanCleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["filtered", "all"] = "filtered"
    filters: ContentSafetyScanCleanupFilters = Field(default_factory=ContentSafetyScanCleanupFilters)
    dry_run: bool = True


def _client_ip(request: Request) -> str:
    forwarded = str(request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded[:80]
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "")[:80]


def _admin_config_response() -> dict:
    service = get_content_safety_service()
    result = {
        **service.config(),
        **get_content_safety_runtime_state(),
        **get_content_safety_runtime_policy(),
    }
    latest = get_latest_content_safety_config_change()
    result.update(
        {
            "last_changed_at": str((latest or {}).get("created_at") or ""),
            "last_changed_by": str(
                (latest or {}).get("admin_username") or (latest or {}).get("admin_user_id") or ""
            ),
            "last_change_reason": str((latest or {}).get("reason") or ""),
            "last_change_action": str((latest or {}).get("action") or ""),
        }
    )
    return result


def _validate_scan_filters(
    *,
    status: str,
    media: str,
    date_from: date | None,
    date_to: date | None,
) -> None:
    if status and status not in {"passed", "blocked", "error"}:
        raise HTTPException(status_code=422, detail="unsupported content-safety status")
    if media and media not in {"image", "video"}:
        raise HTTPException(status_code=422, detail="unsupported content-safety media type")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not be later than date_to")


@router.get("/config")
def get_content_safety_config():
    return get_content_safety_service().config()


@admin_router.get("/config")
def get_admin_content_safety_config(request: Request):
    require_admin_user(request)
    return _admin_config_response()


@admin_router.patch("/config")
def update_admin_content_safety_config(payload: ContentSafetyConfigUpdate, request: Request):
    admin = require_admin_user(request)
    if payload.enabled is True:
        hub_dir = resolve_hf_home() / "hub"
        missing_models = [
            spec.model_id
            for spec in CONTENT_SAFETY_MODEL_SPECS
            if missing_snapshot_files(hub_dir, spec)
        ]
        if missing_models:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"内容安全离线模型缺失或不完整：{'、'.join(missing_models)}。"
                    "请解压模型包并放入 models/content_safety 后重启服务，"
                    "或运行 python backend/scripts/cache_content_safety_models.py 后重试。"
                ),
            )
    set_content_safety_enabled_override(
        payload.enabled,
        admin_user_id=str(admin.get("id") or admin.get("user_id") or ""),
        admin_username=str(admin.get("username") or ""),
        reason=payload.reason,
        ip_address=_client_ip(request),
        user_agent=str(request.headers.get("user-agent") or ""),
    )
    return _admin_config_response()


@admin_router.patch("/runtime-policy")
def update_admin_content_safety_runtime_policy(
    payload: ContentSafetyRuntimePolicyUpdate,
    request: Request,
):
    admin = require_admin_user(request)
    set_content_safety_runtime_policy(
        payload.device,
        payload.gpu_idle_release_seconds,
        admin_user_id=str(admin.get("id") or admin.get("user_id") or ""),
        admin_username=str(admin.get("username") or ""),
        reason=payload.reason,
        ip_address=_client_ip(request),
        user_agent=str(request.headers.get("user-agent") or ""),
    )
    return _admin_config_response()


@admin_router.get("/stats")
def get_admin_content_safety_stats(
    request: Request,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
):
    require_admin_user(request)
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not be later than date_to")
    return get_content_safety_stats(
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
    )


@admin_router.get("/scans")
def get_admin_content_safety_scans(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    status: str = Query(default="", max_length=32),
    source: str = Query(default="", max_length=128),
    media: str = Query(default="", max_length=32),
    user: str = Query(default="", max_length=128),
    q: str = Query(default="", max_length=200),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
):
    require_admin_user(request)
    _validate_scan_filters(
        status=status,
        media=media,
        date_from=date_from,
        date_to=date_to,
    )
    return list_content_safety_scans(
        page=page,
        page_size=page_size,
        status=status,
        source=source,
        media=media,
        user=user,
        q=q,
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
    )


@admin_router.post("/scans/cleanup")
def cleanup_admin_content_safety_scans(payload: ContentSafetyScanCleanupRequest, request: Request):
    require_admin_user(request)
    filters = payload.filters
    _validate_scan_filters(
        status=filters.status,
        media=filters.media,
        date_from=filters.date_from,
        date_to=filters.date_to,
    )
    has_filters = any(
        value not in (None, "")
        for value in (
            filters.status,
            filters.source,
            filters.media,
            filters.user,
            filters.q,
            filters.date_from,
            filters.date_to,
        )
    )
    if payload.scope == "filtered" and not has_filters:
        raise HTTPException(
            status_code=422,
            detail="filtered cleanup requires at least one filter",
        )
    if payload.scope == "all" and has_filters:
        raise HTTPException(
            status_code=422,
            detail="all cleanup must not include filters",
        )

    result = cleanup_content_safety_scans(
        status=filters.status if payload.scope == "filtered" else "",
        source=filters.source if payload.scope == "filtered" else "",
        media=filters.media if payload.scope == "filtered" else "",
        user=filters.user if payload.scope == "filtered" else "",
        q=filters.q if payload.scope == "filtered" else "",
        date_from=filters.date_from.isoformat()
        if payload.scope == "filtered" and filters.date_from
        else None,
        date_to=filters.date_to.isoformat()
        if payload.scope == "filtered" and filters.date_to
        else None,
        dry_run=payload.dry_run,
    )
    return {"scope": payload.scope, **result}


@admin_router.get("/scans/{scan_id}")
def get_admin_content_safety_scan(scan_id: str, request: Request):
    require_admin_user(request)
    result = get_content_safety_scan(scan_id)
    if result is None:
        raise HTTPException(status_code=404, detail="content-safety scan not found")
    return result
