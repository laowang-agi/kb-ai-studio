"""Public update policy and administrator release-management APIs."""

from __future__ import annotations

import hmac
import os
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_task_manager, require_admin_user
from app.api.task_registry import register_task_handler
from app.services.release_service import (
    ReleaseServiceError,
    create_release,
    delete_release_draft,
    ensure_legacy_changelog_imported,
    get_current_release,
    get_latest_desktop_release,
    get_release,
    get_update_policy,
    list_release_audits,
    list_releases,
    list_update_events,
    public_release_snapshot,
    public_desktop_snapshot,
    publish_release,
    record_update_event,
    remove_desktop_artifact,
    reopen_release_draft,
    set_desktop_artifact,
    set_release_paused,
    update_release_draft,
    update_rollout,
    validate_release,
    withdraw_replaced_release,
)


router = APIRouter(prefix="/api/releases", tags=["releases"])
admin_router = APIRouter(prefix="/api/admin/releases", tags=["admin", "releases"])


class ReleaseEntryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_title: str = Field(default="更新内容", min_length=1, max_length=200)
    section_type: str = Field(default="other", min_length=1, max_length=64)
    scope: Literal[
        "all", "frontend", "backend", "desktop", "performance", "security", "maintenance"
    ] = "all"
    title: str = Field(min_length=1, max_length=500)
    detail: str = Field(default="", max_length=5000)
    section_order: int | None = Field(default=None, ge=0, le=1000)
    entry_order: int | None = Field(default=None, ge=0, le=1000)


class ReleaseCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=128)
    display_version: str = Field(default="", max_length=128)
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=5000)
    channel: Literal["stable", "beta"] = "stable"
    update_policy: Literal["optional", "recommended", "required"] = "optional"
    min_supported_desktop_version: str = Field(default="", max_length=128)
    force_after: str = Field(default="", max_length=64)
    force_scope: Literal["local_features", "client"] = "local_features"
    staging_percentage: int = Field(default=100, ge=0, le=100)
    online_commit: str = Field(default="", max_length=128)
    desktop_commit: str = Field(default="", max_length=128)
    contains_desktop_update: bool = False
    entries: list[ReleaseEntryPayload] = Field(default_factory=list, max_length=500)
    actor_type: Literal["admin", "codex", "ci"] = "admin"
    reason: str = Field(default="", max_length=1000)


class ReleasePatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str | None = Field(default=None, min_length=1, max_length=128)
    display_version: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    summary: str | None = Field(default=None, max_length=5000)
    channel: Literal["stable", "beta"] | None = None
    update_policy: Literal["optional", "recommended", "required"] | None = None
    min_supported_desktop_version: str | None = Field(default=None, max_length=128)
    force_after: str | None = Field(default=None, max_length=64)
    force_scope: Literal["local_features", "client"] | None = None
    staging_percentage: int | None = Field(default=None, ge=0, le=100)
    online_commit: str | None = Field(default=None, max_length=128)
    desktop_commit: str | None = Field(default=None, max_length=128)
    contains_desktop_update: bool | None = None
    entries: list[ReleaseEntryPayload] | None = Field(default=None, max_length=500)
    actor_type: Literal["admin", "codex", "ci"] = "admin"
    reason: str = Field(default="", max_length=1000)


class DesktopArtifactPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desktop_version: str = Field(min_length=1, max_length=128)
    platform: Literal["windows", "macos"] = "windows"
    architecture: Literal["x64", "arm64"] = "x64"
    installer_path: str = Field(min_length=1, max_length=2000)
    installer_filename: str = Field(default="", max_length=500)
    installer_size: int = Field(default=0, ge=0)
    installer_sha256: str = Field(default="", max_length=128)
    installer_sha512: str = Field(default="", max_length=256)
    installer_url: str = Field(default="", max_length=2000)
    blockmap_path: str = Field(default="", max_length=2000)
    blockmap_size: int = Field(default=0, ge=0)
    blockmap_sha512: str = Field(default="", max_length=256)
    blockmap_url: str = Field(default="", max_length=2000)
    metadata_path: str = Field(default="", max_length=2000)
    metadata_url: str = Field(default="", max_length=2000)
    signature_status: Literal["unknown", "unsigned", "valid", "invalid"] = "unknown"
    signer_subject: str = Field(default="", max_length=500)
    desktop_commit: str = Field(default="", max_length=128)
    actor_type: Literal["admin", "codex", "ci"] = "admin"
    reason: str = Field(default="", max_length=1000)


class ReleaseActionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_type: Literal["admin", "codex", "ci"] = "admin"
    reason: str = Field(default="", max_length=1000)
    approve_unsigned_desktop_version: str = Field(default="", max_length=128)


class RolloutUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    update_policy: Literal["optional", "recommended", "required"] | None = None
    min_supported_desktop_version: str | None = Field(default=None, max_length=128)
    force_after: str | None = Field(default=None, max_length=64)
    force_scope: Literal["local_features", "client"] | None = None
    staging_percentage: int | None = Field(default=None, ge=0, le=100)
    actor_type: Literal["admin", "codex", "ci"] = "admin"
    reason: str = Field(default="", max_length=1000)


class DesktopUpdateEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation_id: str = Field(default="", max_length=500)
    from_version: str = Field(default="", max_length=128)
    to_version: str = Field(default="", max_length=128)
    event: Literal[
        "update_detected",
        "download_started",
        "download_completed",
        "install_succeeded",
        "install_failed",
    ]
    error_code: str = Field(default="", max_length=128)
    error_summary: str = Field(default="", max_length=1000)
    occurred_at: str = Field(default="", max_length=64)


def _client_ip(request: Request) -> str:
    forwarded = str(request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded[:80]
    return str(getattr(getattr(request, "client", None), "host", "") or "")[:80]


def _automation_actor_type(request: Request, requested: str) -> str:
    """Only a configured machine credential may identify a non-human actor."""

    desired = str(requested or "admin").strip().lower()
    configured = os.getenv("APP_RELEASE_AUTOMATION_TOKEN", "")
    supplied = str(request.headers.get("x-release-automation-token") or "")
    if desired in {"codex", "ci"} and configured and supplied and hmac.compare_digest(supplied, configured):
        return desired
    return "admin"


def _actor(request: Request, actor_type: str) -> dict[str, str]:
    admin = require_admin_user(request)
    return {
        "actor_type": _automation_actor_type(request, actor_type),
        "actor_id": str(admin.get("id") or admin.get("user_id") or ""),
        "actor_name": str(admin.get("username") or ""),
        "ip_address": _client_ip(request),
        "user_agent": str(request.headers.get("user-agent") or ""),
    }


@register_task_handler("release_validate", queue_name="io")
def _run_release_validate_task(
    release_id: str,
    actor: dict[str, Any],
    reason: str,
    approve_unsigned_desktop_version: str = "",
) -> dict[str, Any]:
    """Persisted task handler: installer hashing must not occupy an HTTP request."""

    return validate_release(
        release_id,
        actor=actor,
        reason=reason,
        approve_unsigned_desktop_version=approve_unsigned_desktop_version,
    )


def _raise_service_error(exc: ReleaseServiceError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/current")
def get_public_current_release(
    channel: Literal["stable", "beta"] = "stable",
    platform: Literal["windows", "macos"] = "windows",
    architecture: Literal["x64", "arm64"] = "x64",
):
    ensure_legacy_changelog_imported()
    try:
        return {
            "release": public_release_snapshot(get_current_release(channel=channel)),
            "latest_desktop_release": public_desktop_snapshot(
                get_latest_desktop_release(
                    channel=channel, platform=platform, architecture=architecture
                )
            ),
        }
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@router.get("/policy")
def get_public_release_policy(
    desktop_version: str = Query(default="", max_length=128),
    product_version: str = Query(default="", max_length=128),
    installation_id: str = Query(default="", max_length=500),
    channel: Literal["stable", "beta"] = "stable",
    platform: Literal["windows", "macos"] = "windows",
    architecture: Literal["x64", "arm64"] = "x64",
):
    ensure_legacy_changelog_imported()
    try:
        return get_update_policy(
            desktop_version=desktop_version,
            product_version=product_version,
            installation_id=installation_id,
            channel=channel,
            platform=platform,
            architecture=architecture,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@router.post("/events", status_code=202)
def post_desktop_update_event(payload: DesktopUpdateEventPayload, request: Request):
    try:
        return record_update_event(payload.model_dump(), source_ip=_client_ip(request))
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.get("")
def get_admin_releases(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: str = Query(default="", max_length=32),
    channel: str = Query(default="", max_length=32),
):
    require_admin_user(request)
    ensure_legacy_changelog_imported()
    try:
        return list_releases(page=page, page_size=page_size, status=status, channel=channel)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("", status_code=201)
def create_admin_release(payload: ReleaseCreatePayload, request: Request):
    body = payload.model_dump()
    actor_type = str(body.pop("actor_type"))
    reason = str(body.pop("reason"))
    try:
        return create_release(body, actor=_actor(request, actor_type), reason=reason)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.get("/audits")
def get_admin_release_audits(
    request: Request,
    release_id: str = Query(default="", max_length=128),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    require_admin_user(request)
    return list_release_audits(release_id=release_id, page=page, page_size=page_size)


@admin_router.get("/update-events")
def get_admin_update_events(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    to_version: str = Query(default="", max_length=128),
    event: str = Query(default="", max_length=64),
):
    require_admin_user(request)
    try:
        return list_update_events(
            page=page,
            page_size=page_size,
            to_version=to_version,
            event=event,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.get("/{release_id}")
def get_admin_release(release_id: str, request: Request):
    require_admin_user(request)
    try:
        return get_release(release_id)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.patch("/{release_id}")
def patch_admin_release(release_id: str, payload: ReleasePatchPayload, request: Request):
    body = {
        key: value
        for key, value in payload.model_dump(exclude_unset=True).items()
        if value is not None
    }
    actor_type = str(body.pop("actor_type", "admin"))
    reason = str(body.pop("reason", ""))
    try:
        return update_release_draft(release_id, body, actor=_actor(request, actor_type), reason=reason)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.delete("/{release_id}", status_code=204)
def delete_admin_release(
    release_id: str,
    request: Request,
    reason: str = Query(default="", max_length=1000),
):
    try:
        delete_release_draft(release_id, actor=_actor(request, "admin"), reason=reason)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.put("/{release_id}/desktop-artifact")
def put_admin_desktop_artifact(
    release_id: str,
    payload: DesktopArtifactPayload,
    request: Request,
):
    body = payload.model_dump()
    actor_type = str(body.pop("actor_type"))
    reason = str(body.pop("reason"))
    try:
        return set_desktop_artifact(release_id, body, actor=_actor(request, actor_type), reason=reason)
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.delete("/{release_id}/desktop-artifact")
def delete_admin_desktop_artifact(
    release_id: str,
    request: Request,
    reason: str = Query(default="", max_length=1000),
    platform: Literal["windows", "macos"] = "windows",
    architecture: Literal["x64", "arm64"] = "x64",
):
    try:
        return remove_desktop_artifact(
            release_id,
            platform=platform,
            architecture=architecture,
            actor=_actor(request, "admin"),
            reason=reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/validate")
async def validate_admin_release(
    release_id: str,
    payload: ReleaseActionPayload,
    request: Request,
):
    actor = _actor(request, payload.actor_type)
    try:
        # Installer hashing can take seconds for a 400 MB package and must not
        # block the FastAPI event loop.
        return await run_in_threadpool(
            validate_release,
            release_id,
            actor=actor,
            reason=payload.reason,
            approve_unsigned_desktop_version=payload.approve_unsigned_desktop_version,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/validate-task", status_code=202)
def create_validate_admin_release_task(
    release_id: str,
    payload: ReleaseActionPayload,
    request: Request,
):
    """Submit long artifact validation to the shared persisted task manager."""

    actor = _actor(request, payload.actor_type)
    try:
        task_id = get_task_manager().submit(
            "release_validate",
            _run_release_validate_task,
            release_id,
            actor,
            payload.reason,
            payload.approve_unsigned_desktop_version,
            task_context={
                "user_id": str(actor["actor_id"]),
                "project_name": "",
                "step_key": "release_validate",
                "queue_name": "io",
                "message": "Validating release artifacts",
                "progress": 0,
                "progress_visible": True,
            },
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)
    return {
        "task_id": task_id,
        "task_type": "release_validate",
        "status": "pending",
        "project_name": "",
        "step_key": "release_validate",
        "user_id": str(actor["actor_id"]),
        "message": "Release validation queued",
        "progress": 0,
        "result": None,
        "error": None,
    }


@admin_router.post("/{release_id}/publish")
async def publish_admin_release(
    release_id: str,
    payload: ReleaseActionPayload,
    request: Request,
):
    try:
        # Publish re-hashes the artifact to close the validate/publish window.
        return await run_in_threadpool(
            publish_release,
            release_id,
            actor=_actor(request, payload.actor_type),
            reason=payload.reason,
            approve_unsigned_desktop_version=payload.approve_unsigned_desktop_version,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/reopen")
def reopen_admin_release(release_id: str, payload: ReleaseActionPayload, request: Request):
    try:
        return reopen_release_draft(
            release_id,
            actor=_actor(request, payload.actor_type),
            reason=payload.reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/pause")
def pause_admin_release(release_id: str, payload: ReleaseActionPayload, request: Request):
    try:
        return set_release_paused(
            release_id,
            paused=True,
            actor=_actor(request, payload.actor_type),
            reason=payload.reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/resume")
def resume_admin_release(release_id: str, payload: ReleaseActionPayload, request: Request):
    try:
        return set_release_paused(
            release_id,
            paused=False,
            actor=_actor(request, payload.actor_type),
            reason=payload.reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.post("/{release_id}/withdraw")
def withdraw_admin_release(release_id: str, payload: ReleaseActionPayload, request: Request):
    try:
        return withdraw_replaced_release(
            release_id,
            actor=_actor(request, payload.actor_type),
            reason=payload.reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)


@admin_router.patch("/{release_id}/rollout")
def patch_admin_release_rollout(
    release_id: str,
    payload: RolloutUpdatePayload,
    request: Request,
):
    body = {
        key: value
        for key, value in payload.model_dump(exclude_unset=True).items()
        if value is not None
    }
    actor_type = str(body.pop("actor_type", "admin"))
    reason = str(body.pop("reason", ""))
    try:
        return update_rollout(
            release_id,
            body,
            actor=_actor(request, actor_type),
            reason=reason,
        )
    except ReleaseServiceError as exc:
        _raise_service_error(exc)
