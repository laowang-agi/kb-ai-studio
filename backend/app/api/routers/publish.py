"""Publish and account management routes."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.api.deps import (
    acquire_project_write_lease,
    get_current_user_id,
    get_project_service,
    get_task_manager,
    release_project_write_lease,
    require_project_mutable,
    resolve_user_file_path,
    try_resolve_user_file_path,
)
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.upload_limits import PUBLISH_VIDEO_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.core.user_context import normalize_user_id
from app.api.schemas.publish_schemas import (
    AccountCreate,
    AccountListResponse,
    AccountLoginSessionCancelResponse,
    AccountLoginSessionCreate,
    AccountLoginSessionResponse,
    DesktopLoginCompleteRequest,
    DesktopLoginHandoffResponse,
    DesktopAccountExportRequest,
    DesktopAccountExportResponse,
    DesktopAccountSession,
    DesktopAccountStateSyncRequest,
    ProjectDesktopPublishPrepareResponse,
    ProjectDesktopPublishResultRequest,
    ProjectPublishAssetResponse,
    ProjectPublishTaskResult,
    ProjectPublishTaskRequest,
    PublishRequest,
    PublishResponse,
    PublishResult,
    ValidateAccountRequest,
    ValidateResponse,
    ValidateResult,
)
from app.api.schemas.task import TaskCreated
from app.services.content_safety_service import ContentSafetyViolation, get_content_safety_service
from app.services.publish_account_service import PublishAccountService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/publish", tags=["publish"])
account_service = PublishAccountService()
project_service = get_project_service()

PROJECT_STEP_KEY = "step8_publish"
PROJECT_OUTPUT_INDEX = 7
DEFAULT_DECLARATION_TYPE = ""
DEFAULT_DESKTOP_DOWNLOAD_URL = "/downloads/desktop/windows/latest"
AUTO_PUBLISH_DISABLED_MESSAGE = "网页版暂不支持自动发布。请下载并安装 PC 桌面版，在桌面版中继续使用自动发布。"

_TRUE_VALUES = {"1", "true", "yes", "on", "enabled"}
_FALSE_VALUES = {"0", "false", "no", "off", "disabled"}

PLATFORM_OPTIONS = [
    {"key": "douyin", "name": "\u6296\u97f3"},
    {"key": "kuaishou", "name": "\u5feb\u624b"},
    {"key": "xhs", "name": "\u5c0f\u7ea2\u4e66"},
    {"key": "tencent", "name": "\u89c6\u9891\u53f7"},
]

PROJECT_VIDEO_CANDIDATES = [
    ("step7_cover", 6, "\u5c01\u9762\u7ed3\u679c\u89c6\u9891"),
    ("step6_bgm", 5, "\u80cc\u666f\u97f3\u4e50\u7ed3\u679c\u89c6\u9891"),
    ("step5_subtitle", 4, "\u5b57\u5e55\u7ed3\u679c\u89c6\u9891"),
    ("step4_smart_edit", 3, "\u667a\u80fd\u526a\u8f91\u7ed3\u679c\u89c6\u9891"),
    ("step3_metahuman", 2, "\u539f\u59cb\u53e3\u64ad\u89c6\u9891"),
]


_CLOUD_SERVER_PLATFORMS = {
    "autodl",
    "xiangongyun",
    "onethingai",
    "compshare",
    "generic",
    "linux-cloud",
}


def _auto_publish_enabled() -> bool:
    raw = os.getenv("APP_ENABLE_AUTO_PUBLISH", "").strip().lower()
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    if os.getenv("KB_PLATFORM", "").strip().lower() in _CLOUD_SERVER_PLATFORMS:
        return False
    return True


def _desktop_download_url() -> str:
    return os.getenv("APP_DESKTOP_DOWNLOAD_URL", "").strip() or DEFAULT_DESKTOP_DOWNLOAD_URL


def _macos_desktop_download_url() -> str:
    configured = os.getenv("APP_DESKTOP_MACOS_ARM64_DOWNLOAD_URL", "").strip()
    if configured:
        return configured
    try:
        from app.services.release_service import get_latest_desktop_release

        artifact = get_latest_desktop_release(
            channel="stable", platform="macos", architecture="arm64"
        )
        return str((artifact or {}).get("installer_url") or "")
    except Exception:
        logger.exception("Failed to resolve the latest macOS desktop download")
        return ""


_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"}


def _is_local_interactive_host_request(request: Request | object | None) -> bool:
    """Return True only when running as a local desktop bundle accessed from this same PC."""
    if os.getenv("KB_PLATFORM", "").strip().lower() != "windows-local":
        return False
    if not account_service._has_interactive_browser_display():
        return False
    if request is None:
        return False
    headers = getattr(request, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        forwarded_for = str(headers.get("x-forwarded-for") or "").strip()
        if forwarded_for:
            hops = [part.strip().lower() for part in forwarded_for.split(",") if part.strip()]
            if not hops or any(hop not in _LOOPBACK_HOSTS for hop in hops):
                return False
    client = getattr(request, "client", None)
    client_host = str(getattr(client, "host", "") or "").strip().lower()
    return client_host in _LOOPBACK_HOSTS


def _publish_capability_payload(request: Request | object | None = None) -> dict[str, Any]:
    enabled = _auto_publish_enabled()
    windows_url = _desktop_download_url()
    macos_url = _macos_desktop_download_url()
    local_browser_available = _is_local_interactive_host_request(request)
    return {
        "auto_publish_enabled": enabled,
        "local_browser_available": local_browser_available,
        "message": "" if enabled else AUTO_PUBLISH_DISABLED_MESSAGE,
        # Kept for older web/desktop clients; it always means Windows x64.
        "desktop_download_url": windows_url,
        "desktop_downloads": {
            "windows_x64": {
                "platform": "windows",
                "architecture": "x64",
                "available": bool(windows_url),
                "url": windows_url,
            },
            "macos_arm64": {
                "platform": "macos",
                "architecture": "arm64",
                "available": bool(macos_url),
                "url": macos_url,
                "install_mode": "manual",
            },
        },
    }


def _ensure_auto_publish_enabled() -> None:
    if not _auto_publish_enabled():
        raise HTTPException(status_code=403, detail=AUTO_PUBLISH_DISABLED_MESSAGE)


def _build_project_custom_video_url(project_name: str) -> str:
    return f"/api/publish/project/{project_name}/custom-video"


def _build_project_desktop_video_url(project_name: str) -> str:
    return f"/api/publish/project/{quote(project_name, safe='')}/desktop-video?t={int(time.time() * 1000)}"


def _build_project_desktop_cover_url(project_name: str, cover_path: str) -> str:
    if not cover_path:
        return ""
    return f"/api/publish/project/{quote(project_name, safe='')}/desktop-cover?t={int(time.time() * 1000)}"


def _guess_media_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _coerce_publish_results(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}

    normalized: dict[str, dict[str, str]] = {}
    for account_name, result in sorted(raw.items(), key=lambda item: str(item[0])):
        result_dict = result if isinstance(result, dict) else {}
        normalized[str(account_name)] = {
            "platform": str(result_dict.get("platform") or ""),
            "status": str(result_dict.get("status") or ""),
            "message": str(result_dict.get("message") or ""),
        }
    return normalized


def _get_project_step_payload(project_name: str, step_key: str = PROJECT_STEP_KEY, user_id: str | None = None) -> dict[str, Any]:
    project = project_service.get_project(project_name, user_id)
    steps = project.get("steps") or {}
    payload = steps.get(step_key) or {}
    return dict(payload) if isinstance(payload, dict) else {}


def _resolve_existing_file(path_value: str | None, user_id: str | None = None, label: str = "File") -> Path | None:
    raw = str(path_value or "").strip()
    if not raw:
        return None
    if user_id:
        return try_resolve_user_file_path(raw, user_id, label=label)
    candidate = Path(raw)
    if candidate.exists():
        return candidate
    return None


def _normalize_path_for_compare(path_value: str | None) -> str:
    return str(path_value or "").replace("\\", "/").split("?", 1)[0].split("#", 1)[0].strip()


def _video_path_matches_source(source_path: str | None, expected_path: str | None) -> bool:
    source = _normalize_path_for_compare(source_path)
    expected = _normalize_path_for_compare(expected_path)
    if not source:
        return True
    if not expected:
        return False
    if source == expected:
        return True
    return Path(source).name == Path(expected).name


def _read_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        raw = str(value or "").strip()
        return float(raw) if raw else None
    except (TypeError, ValueError):
        return None


def _step_generated_at(step_payload: dict[str, Any]) -> float | None:
    return _read_number(step_payload.get("generated_at"))


def _step_source_generated_at(step_payload: dict[str, Any]) -> float | None:
    return _read_number(step_payload.get("source_generated_at"))


def _source_version_matches(step_payload: dict[str, Any], expected_generated_at: float | None) -> bool:
    if expected_generated_at is None:
        return True
    source_generated_at = _step_source_generated_at(step_payload)
    if source_generated_at is not None:
        return source_generated_at == expected_generated_at
    generated_at = _step_generated_at(step_payload)
    return generated_at is not None and generated_at >= expected_generated_at


def _step_video_path(step_payload: dict[str, Any]) -> str:
    return str(step_payload.get("project_video_path") or step_payload.get("generated_video_url") or "").strip()


def _resolve_current_workflow_publish_video(project_name: str, user_id: str | None = None) -> dict[str, str] | None:
    project = project_service.get_project(project_name, user_id)
    steps = project.get("steps") or {}
    step3 = dict(steps.get("step3_metahuman") or {})
    step4 = dict(steps.get("step4_smart_edit") or {})
    step5 = dict(steps.get("step5_subtitle") or {})
    step6 = dict(steps.get("step6_bgm") or {})
    step7 = dict(steps.get("step7_cover") or {})

    metahuman_path = _step_video_path(step3)
    metahuman_at = _step_generated_at(step3)
    smart_edit_path = _step_video_path(step4)
    smart_edit_at = _step_generated_at(step4)
    subtitle_path = _step_video_path(step5)
    subtitle_at = _step_generated_at(step5)
    bgm_path = _step_video_path(step6)
    bgm_at = _step_generated_at(step6)
    cover_path = _step_video_path(step7)
    cover_at = _step_generated_at(step7)

    smart_edit_usable = (
        not bool(step4.get("skip_smart_edit"))
        and bool(_resolve_existing_file(smart_edit_path, user_id, "Smart-edit video"))
        and _video_path_matches_source(str(step4.get("source_video_path") or ""), metahuman_path)
        and _source_version_matches(step4, metahuman_at)
    )
    subtitle_expected_path = smart_edit_path if smart_edit_usable else metahuman_path
    subtitle_expected_at = smart_edit_at if smart_edit_usable else metahuman_at
    subtitle_usable = (
        not bool(step5.get("skip_subtitle"))
        and bool(_resolve_existing_file(subtitle_path, user_id, "Subtitle video"))
        and _video_path_matches_source(str(step5.get("source_video_path") or ""), subtitle_expected_path)
        and _source_version_matches(step5, subtitle_expected_at)
    )
    bgm_expected_path = subtitle_path if subtitle_usable else smart_edit_path if smart_edit_usable else metahuman_path
    bgm_expected_at = subtitle_at if subtitle_usable else smart_edit_at if smart_edit_usable else metahuman_at
    bgm_usable = (
        not bool(step6.get("skip_bgm"))
        and bool(_resolve_existing_file(bgm_path, user_id, "BGM video"))
        and _video_path_matches_source(str(step6.get("source_video_path") or ""), bgm_expected_path)
        and _source_version_matches(step6, bgm_expected_at)
    )
    cover_expected_path = bgm_path if bgm_usable else subtitle_path if subtitle_usable else smart_edit_path if smart_edit_usable else metahuman_path
    cover_expected_at = bgm_at if bgm_usable else subtitle_at if subtitle_usable else smart_edit_at if smart_edit_usable else metahuman_at
    cover_usable = (
        step7.get("cover_enabled") is not False
        and bool(_resolve_existing_file(cover_path, user_id, "Cover video"))
        and _video_path_matches_source(str(step7.get("source_video_path") or ""), cover_expected_path)
        and _source_version_matches(step7, cover_expected_at)
        and (cover_expected_at is None or cover_at is None or cover_at >= cover_expected_at)
    )

    candidates: list[tuple[bool, str, str]] = [
        (cover_usable, cover_path, "\u5c01\u9762\u7ed3\u679c\u89c6\u9891"),
        (bgm_usable, bgm_path, "\u80cc\u666f\u97f3\u4e50\u7ed3\u679c\u89c6\u9891"),
        (subtitle_usable, subtitle_path, "\u5b57\u5e55\u7ed3\u679c\u89c6\u9891"),
        (smart_edit_usable, smart_edit_path, "\u667a\u80fd\u526a\u8f91\u7ed3\u679c\u89c6\u9891"),
        (bool(_resolve_existing_file(metahuman_path, user_id, "Metahuman video")), metahuman_path, "\u539f\u59cb\u53e3\u64ad\u89c6\u9891"),
    ]
    for usable, path_value, label in candidates:
        if usable:
            path = _resolve_existing_file(path_value, user_id, "Publish workflow video")
            if path is not None:
                return {"video_path": str(path), "video_label": label}
    return None


def _resolve_project_publish_video(
    project_name: str,
    explicit_video_path: str | None = None,
    *,
    allow_saved_custom_video: bool = True,
    user_id: str | None = None,
) -> dict[str, str]:
    explicit = _resolve_existing_file(explicit_video_path, user_id, "Publish video")
    if explicit is not None:
        return {"video_path": str(explicit), "video_label": "\u6307\u5b9a\u89c6\u9891"}

    publish_step = _get_project_step_payload(project_name, user_id=user_id)
    publish_uses_custom_video = bool(publish_step.get("publish_use_custom_video") or publish_step.get("use_custom_video"))
    if allow_saved_custom_video and publish_uses_custom_video:
        for key in ("publish_selected_video_path", "publish_custom_video_path", "custom_video_path"):
            custom_video = _resolve_existing_file(str(publish_step.get(key) or ""), user_id, "Custom publish video")
            if custom_video is not None:
                return {
                    "video_path": str(custom_video),
                    "video_label": str(publish_step.get("publish_selected_video_label") or "\u81ea\u5b9a\u4e49\u4e0a\u4f20\u89c6\u9891"),
                }

    workflow_video = _resolve_current_workflow_publish_video(project_name, user_id)
    if workflow_video is not None:
        return workflow_video

    for step_key, output_index, label in PROJECT_VIDEO_CANDIDATES:
        if step_key == "step7_cover":
            continue
        step_payload = _get_project_step_payload(project_name, step_key, user_id)
        candidate = _resolve_existing_file(str(step_payload.get("project_video_path") or ""), user_id, f"{step_key} video")
        if candidate is not None:
            return {"video_path": str(candidate), "video_label": label}

        output_dir = project_service.get_output_dir(project_name, output_index, user_id)
        matches = sorted(output_dir.glob("*.mp4"))
        if matches:
            return {"video_path": str(matches[0]), "video_label": label}

    raise FileNotFoundError("Project has no available publish video yet")


def _resolve_project_publish_cover(project_name: str, explicit_cover_path: str | None = None, user_id: str | None = None) -> str:
    explicit = _resolve_existing_file(explicit_cover_path, user_id, "Publish cover")
    if explicit is not None:
        return str(explicit)

    publish_step = _get_project_step_payload(project_name, user_id=user_id)
    for key in ("preview_path", "custom_cover_path"):
        candidate = _resolve_existing_file(str(publish_step.get(key) or ""), user_id, "Publish cover")
        if candidate is not None:
            return str(candidate)

    return ""


def _get_project_custom_video_path(project_name: str, user_id: str | None = None) -> Path:
    publish_step = _get_project_step_payload(project_name, user_id=user_id)
    candidate = _resolve_existing_file(str(publish_step.get("publish_custom_video_path") or ""), user_id, "Custom publish video")
    if candidate is not None:
        return candidate

    output_dir = project_service.get_output_dir(project_name, PROJECT_OUTPUT_INDEX, user_id)
    matches = sorted(output_dir.glob("publish_custom_video.*"))
    if matches:
        return matches[0]

    raise FileNotFoundError("Project custom publish video not found")


def _get_project_desktop_video_path(project_name: str, user_id: str) -> Path:
    publish_step = _get_project_step_payload(project_name, user_id=user_id)
    candidate = _resolve_existing_file(str(publish_step.get("publish_selected_video_path") or ""), user_id, "Desktop publish video")
    if candidate is not None:
        return candidate
    return Path(_resolve_project_publish_video(project_name, user_id=user_id)["video_path"])


def _get_project_desktop_cover_path(project_name: str, user_id: str) -> Path:
    publish_step = _get_project_step_payload(project_name, user_id=user_id)
    for value in (
        str(publish_step.get("publish_last_cover_path") or ""),
        str(publish_step.get("cover_path") or ""),
        str(publish_step.get("preview_path") or ""),
        str(publish_step.get("custom_cover_path") or ""),
    ):
        candidate = _resolve_existing_file(value, user_id, "Desktop publish cover")
        if candidate is not None:
            return candidate
    raise FileNotFoundError("Project publish cover not found")


def _save_project_custom_video(project_name: str, filename: str, content: bytes, user_id: str) -> str:
    project_service.create_project(project_name, user_id)
    output_dir = project_service.get_output_dir(project_name, PROJECT_OUTPUT_INDEX, user_id)
    suffix = Path(filename or "").suffix.lower() or ".mp4"

    for existing in output_dir.glob("publish_custom_video.*"):
        try:
            existing.unlink()
        except OSError:
            pass

    target = output_dir / f"publish_custom_video{suffix}"
    target.write_bytes(content)
    project_service.upsert_project_file(
        project_name,
        PROJECT_STEP_KEY,
        "publish_custom_video",
        str(target),
        original_name=filename or target.name,
        mime_type=_guess_media_type(target),
        size_bytes=target.stat().st_size,
        metadata={"uploaded_by": user_id, "source": "publish_page"},
        user_id=user_id,
    )
    return str(target)


def _save_project_custom_video_from_path(project_name: str, filename: str, source_path: str, user_id: str) -> str:
    project_service.create_project(project_name, user_id)
    output_dir = project_service.get_output_dir(project_name, PROJECT_OUTPUT_INDEX, user_id)
    suffix = Path(filename or "").suffix.lower() or ".mp4"

    for existing in output_dir.glob("publish_custom_video.*"):
        try:
            existing.unlink()
        except OSError:
            pass

    target = output_dir / f"publish_custom_video{suffix}"
    shutil.copyfile(source_path, target)
    project_service.upsert_project_file(
        project_name,
        PROJECT_STEP_KEY,
        "publish_custom_video",
        str(target),
        original_name=filename or target.name,
        mime_type=_guess_media_type(target),
        size_bytes=target.stat().st_size,
        metadata={"uploaded_by": user_id, "source": "publish_page"},
        user_id=user_id,
    )
    return str(target)


def _run_publish_video_sync(
    payload: dict[str, Any],
    progress_callback: Any | None = None,
) -> dict[str, dict[str, str]]:
    if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            account_service.publish_video(
                video_path=str(payload.get("video_path") or "").strip(),
                title=str(payload.get("title") or "").strip(),
                tags=list(payload.get("tags") or []),
                account_ids=list(payload.get("account_ids") or []),
                cover_path=str(payload.get("cover_path") or "").strip() or None,
                enable_cover=False,
                publish_at=str(payload.get("publish_at") or "").strip() or None,
                declaration_type=str(payload.get("declaration_type") or "").strip() or None,
                user_id=normalize_user_id(payload.get("user_id")),
                progress_callback=progress_callback,
            )
        )
    finally:
        loop.close()
        asyncio.set_event_loop(None)


def _build_project_publish_processing_updates(
    *,
    task_id: str,
    payload: dict[str, Any],
    source_info: dict[str, str],
    cover_path: str,
) -> dict[str, Any]:
    publish_mode = str(payload.get("publish_mode") or "now")
    publish_at = str(payload.get("publish_at") or "").strip()
    tags = [str(tag).strip() for tag in list(payload.get("tags") or []) if str(tag).strip()]
    account_ids = [str(account_id).strip() for account_id in list(payload.get("account_ids") or []) if str(account_id).strip()]
    selected_platforms = [str(platform).strip() for platform in list(payload.get("selected_platforms") or []) if str(platform).strip()]

    return {
        "publish_title": str(payload.get("title") or "").strip(),
        "publish_tags": tags,
        "publish_tags_text": " ".join(tags),
        "publish_mode": publish_mode,
        "publish_schedule_enabled": publish_mode == "scheduled",
        "publish_scheduled_time": publish_at,
        "publish_at": publish_at,
        "publish_platforms": selected_platforms,
        "publish_selected_account_ids": account_ids,
        "publish_custom_video_path": str(payload.get("custom_video_path") or "").strip(),
        "publish_custom_video_url": str(payload.get("custom_video_url") or "").strip(),
        "publish_custom_video_name": str(payload.get("custom_video_name") or "").strip(),
        "publish_use_custom_video": bool(payload.get("use_custom_video", False)),
        "publish_selected_video_path": source_info["video_path"],
        "publish_selected_video_label": str(payload.get("selected_video_label") or source_info["video_label"]),
        "publish_task_id": task_id,
        "publish_status": "processing",
        "publish_error_message": "",
        "publish_results": {},
        "publish_result_count": 0,
        "publish_completed_at": None,
        "publish_last_run_at": None,
        "publish_last_video_path": source_info["video_path"],
        "publish_last_cover_path": cover_path,
        "publish_last_declaration_type": str(payload.get("declaration_type") or ""),
        "publish_error": "",
    }


def _finalize_project_publish_state(project_name: str, request_payload: dict[str, Any], result: dict[str, Any]) -> None:
    results = _coerce_publish_results(result.get("results"))
    user_id = str(request_payload.get("user_id") or "").strip() or None
    project_service.update_step(
        project_name,
        PROJECT_STEP_KEY,
        {
            **request_payload,
            "completed": True,
            "status": "completed",
            "publish_task_id": "",
            "publish_status": "completed",
            "publish_error_message": "",
            "publish_results": results,
            "publish_result_count": len(results),
            "publish_completed_at": result.get("completed_at"),
            "publish_last_run_at": result.get("completed_at"),
            "publish_last_video_path": str(result.get("video_path") or request_payload.get("publish_selected_video_path") or ""),
            "publish_last_cover_path": str(result.get("cover_path") or request_payload.get("publish_last_cover_path") or ""),
            "publish_last_declaration_type": str(result.get("declaration_type") or request_payload.get("publish_last_declaration_type") or ""),
            "publish_selected_video_path": str(result.get("video_path") or request_payload.get("publish_selected_video_path") or ""),
            "publish_selected_video_label": str(result.get("selected_video_label") or request_payload.get("publish_selected_video_label") or ""),
            "publish_error": "",
        },
        user_id,
    )


def _fail_project_publish_state(project_name: str, request_payload: dict[str, Any], error_message: str) -> None:
    user_id = str(request_payload.get("user_id") or "").strip() or None
    project_service.update_step(
        project_name,
        PROJECT_STEP_KEY,
        {
            **request_payload,
            "publish_task_id": "",
            "publish_status": "failed",
            "publish_error_message": error_message,
            "publish_error": error_message,
        },
        user_id,
    )


def _update_publish_task_progress(task_id: str, event: dict[str, Any]) -> None:
    current = max(0, int(event.get("current") or 0))
    total = max(1, int(event.get("total") or 0))
    account_name = str(event.get("account_name") or "").strip()
    stage = str(event.get("stage") or "").strip()
    event_message = str(event.get("message") or "").strip()

    if stage == "account_start":
        progress = max(0.01, (current - 1) / total)
        message = f"正在发布到第 {current}/{total} 个账号"
        if account_name:
            message += f"：{account_name}"
    elif stage == "account_done":
        progress = current / total
        message = f"已完成第 {current}/{total} 个账号"
        if account_name:
            message += f"：{account_name}"
    else:
        progress = max(0.01, min(0.99, current / total if current else 0.01))
        message = event_message or f"正在处理发布账号 {current}/{total}"

    get_task_manager()._update_task(
        task_id,
        message=message,
        progress=min(0.99, float(progress)),
        progress_visible=True,
    )


@register_task_handler("publish_video", queue_name="io")
def _run_publish_video_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not _auto_publish_enabled():
        raise RuntimeError(AUTO_PUBLISH_DISABLED_MESSAGE)

    project_name = str(payload.get("project_name") or "").strip()
    if not project_name:
        raise ValueError("project_name cannot be empty")
    user_id = normalize_user_id(payload.get("user_id"))

    publish_mode = str(payload.get("publish_mode") or "now")
    publish_at = str(payload.get("publish_at") or "").strip()
    if publish_mode == "scheduled" and not publish_at:
        raise ValueError("publish_at is required when publish_mode is scheduled")

    use_custom_video = bool(payload.get("use_custom_video", False))
    explicit_video_path = str(payload.get("video_path") or "").strip() if use_custom_video else None
    source_info = _resolve_project_publish_video(
        project_name,
        explicit_video_path or None,
        allow_saved_custom_video=use_custom_video,
        user_id=user_id,
    )
    cover_path = _resolve_project_publish_cover(project_name, str(payload.get("cover_path") or "").strip() or None, user_id)
    request_payload = _build_project_publish_processing_updates(
        task_id=task_id,
        payload=payload,
        source_info=source_info,
        cover_path=cover_path,
    )

    task_payload = dict(payload)
    task_payload["video_path"] = source_info["video_path"]
    task_payload["cover_path"] = cover_path
    task_payload["selected_video_label"] = str(payload.get("selected_video_label") or source_info["video_label"])
    task_payload["declaration_type"] = str(payload.get("declaration_type") or DEFAULT_DECLARATION_TYPE).strip()

    try:
        account_count = len(list(task_payload.get("account_ids") or []))
        get_task_manager()._update_task(
            task_id,
            message=f"准备发布到 0/{account_count} 个账号",
            progress=0.01,
            progress_visible=True,
        )
        results = _run_publish_video_sync(
            task_payload,
            progress_callback=lambda event: _update_publish_task_progress(task_id, event),
        )
        completed_at = int(time.time() * 1000)
        task_result = {
            "project_name": project_name,
            "step_key": PROJECT_STEP_KEY,
            "video_path": source_info["video_path"],
            "cover_path": cover_path,
            "title": str(task_payload.get("title") or "").strip(),
            "tags": [str(tag).strip() for tag in list(task_payload.get("tags") or []) if str(tag).strip()],
            "publish_at": publish_at or None,
            "selected_video_label": str(task_payload.get("selected_video_label") or source_info["video_label"]),
            "declaration_type": str(task_payload.get("declaration_type") or ""),
            "results": _coerce_publish_results(results),
            "completed_at": completed_at,
        }
        _finalize_project_publish_state(project_name, request_payload, task_result)
        get_task_manager()._update_task(
            task_id,
            message=f"发布完成，共 {len(task_result['results'])}/{account_count} 个账号",
            progress=1.0,
            progress_visible=True,
        )
        return task_result
    except Exception as exc:
        _fail_project_publish_state(project_name, request_payload, str(exc))
        raise


@router.get("/platforms", summary="Get supported publish platforms")
async def get_platforms():
    return {"platforms": PLATFORM_OPTIONS}


@router.get("/capability", summary="Get publish capability")
def get_publish_capability(request: Request):
    return _publish_capability_payload(request)


@router.get("/accounts", response_model=AccountListResponse, summary="Get publish accounts")
async def get_accounts(request: Request):
    try:
        user_id = get_current_user_id(request)
        return AccountListResponse(accounts=account_service.list_accounts(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list publish accounts: {exc}") from exc


@router.post("/accounts", summary="Add publish account")
async def add_account(request: AccountCreate, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        success, message, _account = await account_service.add_account(request.platform, request.account_name, user_id)
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to add publish account: {exc}") from exc


@router.post("/accounts/login-session", response_model=AccountLoginSessionResponse, summary="Start embedded QR login")
async def start_account_login_session(request: AccountLoginSessionCreate, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        if _is_local_interactive_host_request(raw_request):
            success, message, session = await run_in_threadpool(
                lambda: account_service.start_embedded_login_session(
                    request.platform,
                    request.account_name,
                    request.account_id,
                    user_id,
                    request.login_mode,
                    allow_local_browser_handoff=True,
                )
            )
        else:
            success, message, session = await run_in_threadpool(
                account_service.start_embedded_login_session,
                request.platform,
                request.account_name,
                request.account_id,
                user_id,
                request.login_mode,
            )
        if not success or not session:
            raise HTTPException(status_code=400, detail=message)
        return AccountLoginSessionResponse(**session)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create login session: {exc}") from exc


@router.get("/accounts/login-session/{session_id}", response_model=AccountLoginSessionResponse, summary="Get embedded QR login session")
async def get_account_login_session(session_id: str, request: Request):
    user_id = get_current_user_id(request)
    session = account_service.get_embedded_login_session(session_id, user_id)
    if not session:
        raise HTTPException(status_code=404, detail="Login session was not found or has expired")
    return AccountLoginSessionResponse(**session)


@router.delete("/accounts/login-session/{session_id}", response_model=AccountLoginSessionCancelResponse, summary="Cancel embedded QR login session")
async def cancel_account_login_session(session_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = account_service.cancel_embedded_login_session(session_id, user_id)
        if not success:
            status_code = 409 if "正在保存" in message else 404
            raise HTTPException(status_code=status_code, detail=message)
        return AccountLoginSessionCancelResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to cancel login session: {exc}") from exc


@router.post("/accounts/login-session/{session_id}/open-browser", summary="Open embedded QR login session in browser")
async def open_account_login_session_in_browser(session_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = await run_in_threadpool(
            account_service.open_embedded_login_session_in_browser,
            session_id,
            user_id,
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to open publish account login session in browser")
        raise HTTPException(status_code=500, detail="无法打开登录浏览器，请继续扫描当前二维码或稍后重试。") from exc


@router.post(
    "/accounts/login-session/{session_id}/desktop-handoff",
    response_model=DesktopLoginHandoffResponse,
    summary="Issue a one-time desktop login handoff",
)
async def issue_account_login_desktop_handoff(session_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, payload = await run_in_threadpool(
            account_service.issue_desktop_login_handoff,
            session_id,
            user_id,
        )
        if not success or not payload:
            raise HTTPException(status_code=400, detail=message)
        return DesktopLoginHandoffResponse(**payload)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to issue desktop publish login handoff")
        raise HTTPException(status_code=500, detail="无法启动本机浏览器授权，请稍后重试。") from exc


@router.post(
    "/accounts/login-session/{session_id}/desktop-complete",
    response_model=AccountLoginSessionResponse,
    summary="Complete a desktop browser login handoff",
)
async def complete_account_login_desktop_handoff(
    session_id: str,
    payload: DesktopLoginCompleteRequest,
    request: Request,
):
    try:
        user_id = get_current_user_id(request)
        success, message, session = await run_in_threadpool(
            account_service.complete_desktop_login_handoff,
            session_id,
            payload.handoff_token,
            payload.storage_state,
            user_id,
        )
        if not success or not session:
            raise HTTPException(status_code=400, detail=message)
        return AccountLoginSessionResponse(**session)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to complete desktop publish login handoff")
        raise HTTPException(status_code=500, detail="本机浏览器授权保存失败，请重新授权。") from exc


@router.post("/accounts/login-session/{session_id}/finalize", summary="Finalize embedded QR login session after manual handling")
async def finalize_account_login_session(session_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, session = await run_in_threadpool(
            account_service.finalize_embedded_login_session,
            session_id,
            user_id,
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return AccountLoginSessionResponse(**session) if session else {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to finalize login session: {exc}") from exc


@router.delete("/accounts/{account_id}", summary="Delete publish account")
async def remove_account(account_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = account_service.delete_account(account_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete publish account: {exc}") from exc


@router.post("/accounts/{account_id}/reauthorize", summary="Reauthorize publish account")
async def reauthorize_account(account_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, _account = await account_service.reauthorize_account(account_id, user_id)
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to reauthorize publish account: {exc}") from exc


@router.post("/accounts/{account_id}/view-works", summary="Open account works page")
async def view_account_works(account_id: str, request: Request):
    # On remote cloud servers, keep this endpoint fail-closed so a web client
    # never opens an off-device browser on the server's network.  On the
    # Windows local all-in-one bundle accessed via 127.0.0.1/localhost, the
    # backend IS the user's own Windows desktop, so open the local browser directly.
    if not _is_local_interactive_host_request(request):
        raise HTTPException(
            status_code=403,
            detail="查看作品仅支持 Windows/macOS 桌面版在本机打开",
        )
    try:
        user_id = get_current_user_id(request)
        success, message = await run_in_threadpool(
            account_service.open_account_works,
            account_id,
            user_id,
        )
        if not success:
            status_code = 404 if "不存在" in message else 400
            raise HTTPException(status_code=status_code, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to open local publish account works browser")
        raise HTTPException(status_code=500, detail="本机浏览器打开作品页失败，请稍后重试。") from exc


@router.delete("/accounts", summary="Clear publish accounts")
async def clear_accounts(request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = account_service.clear_accounts(user_id)
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return {"success": True, "message": message}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to clear publish accounts: {exc}") from exc


@router.post(
    "/project/{project_name}/custom-video",
    response_model=ProjectPublishAssetResponse,
    summary="Upload the stable custom publish video for a project",
)
async def upload_project_custom_video(project_name: str, request: Request, file: UploadFile = File(..., description="Custom publish video")):
    ensure_content_length_within(request, PUBLISH_VIDEO_UPLOAD_MAX_BYTES, label="Publish video")
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(
        project_name,
        user_id,
        owner_id="http:publish:custom-video",
    )
    temp_path: Path | None = None
    try:
        temp_dir = project_service.get_output_dir(project_name, PROJECT_OUTPUT_INDEX, user_id) / "_uploads"
        temp_path = temp_dir / f"{uuid.uuid4().hex}_{Path(file.filename or 'publish_custom_video.mp4').name}"
        written = await run_in_threadpool(
            copy_upload_to_path,
            file,
            temp_path,
            PUBLISH_VIDEO_UPLOAD_MAX_BYTES,
            label="Publish video",
        )
        if written <= 0:
            raise HTTPException(status_code=400, detail="Uploaded video is empty")

        await run_in_threadpool(
            get_content_safety_service().assert_video_allowed,
            temp_path,
            user_id=user_id,
            source_type="publish_custom_video_upload",
            source_id=project_name,
            display_name=file.filename or temp_path.name,
        )

        path = await run_in_threadpool(
            _save_project_custom_video_from_path,
            project_name,
            file.filename or "publish_custom_video.mp4",
            str(temp_path),
            user_id,
        )
        url = _build_project_custom_video_url(project_name)
        project_service.update_step(
            project_name,
            PROJECT_STEP_KEY,
            {
                "publish_custom_video_path": path,
                "publish_custom_video_url": url,
                "publish_custom_video_name": file.filename or Path(path).name,
                "publish_use_custom_video": True,
                "publish_selected_video_path": path,
                "publish_selected_video_label": "\u81ea\u5b9a\u4e49\u4e0a\u4f20\u89c6\u9891",
            },
            user_id,
        )
        return ProjectPublishAssetResponse(
            success=True,
            message="Custom publish video uploaded successfully",
            path=path,
            url=url,
            filename=file.filename or Path(path).name,
        )
    except HTTPException:
        raise
    except ContentSafetyViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to upload custom publish video: {exc}") from exc
    finally:
        try:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        finally:
            release_project_write_lease(lease_id)


@router.get("/project/{project_name}/custom-video", summary="Get the stable custom publish video for a project")
async def get_project_custom_video(project_name: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        path = await run_in_threadpool(_get_project_custom_video_path, project_name, user_id)
        return cacheable_file_response(request, path, media_type=_guess_media_type(path), filename=path.name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load custom publish video: {exc}") from exc


@router.post(
    "/accounts/desktop-export",
    response_model=DesktopAccountExportResponse,
    summary="Export selected publish account sessions for authenticated desktop publishing",
)
async def export_desktop_publish_accounts(
    payload: DesktopAccountExportRequest,
    request: Request,
    response: Response,
):
    # These responses contain decrypted browser session state intended only for
    # the authenticated desktop main process. Never allow browsers or proxies
    # to cache them.
    response.headers["Cache-Control"] = "no-store, private, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    user_id = get_current_user_id(request)
    accounts: list[DesktopAccountSession] = []
    seen_account_ids: set[str] = set()
    for account_id in payload.account_ids:
        normalized_id = str(account_id or "").strip()
        if (
            not normalized_id
            or len(normalized_id) > 128
            or normalized_id in seen_account_ids
        ):
            continue
        seen_account_ids.add(normalized_id)
        account = account_service.get_account(normalized_id, user_id)
        if not account or not str(account.get("storage_state_json") or "").strip():
            continue
        accounts.append(
            DesktopAccountSession(
                id=str(account.get("id") or normalized_id),
                platform_key=str(account.get("platform_key") or ""),
                platform=str(account.get("platform") or ""),
                account_name=str(account.get("account_name") or ""),
                storage_state_json=str(account.get("storage_state_json") or ""),
            )
        )
    return DesktopAccountExportResponse(accounts=accounts)


@router.post(
    "/project/{project_name}/desktop-prepare",
    response_model=ProjectDesktopPublishPrepareResponse,
    summary="Resolve publish assets for desktop-local publishing",
)
async def prepare_project_desktop_publish(project_name: str, payload: ProjectPublishTaskRequest, request: Request):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(
        project_name,
        user_id,
        owner_id="http:publish:desktop-prepare",
    )
    try:
        task_payload = payload.model_dump()
        task_payload["project_name"] = project_name
        task_payload["user_id"] = user_id
        task_payload["declaration_type"] = str(task_payload.get("declaration_type") or DEFAULT_DECLARATION_TYPE).strip()

        source_info = _resolve_project_publish_video(
            project_name,
            payload.video_path if payload.use_custom_video else None,
            allow_saved_custom_video=payload.use_custom_video,
            user_id=user_id,
        )
        cover_path = _resolve_project_publish_cover(project_name, payload.cover_path, user_id)
        task_payload["video_path"] = source_info["video_path"]
        task_payload["cover_path"] = cover_path
        task_payload["selected_video_label"] = str(payload.selected_video_label or source_info["video_label"])

        updates = _build_project_publish_processing_updates(
            task_id=f"desktop-{uuid.uuid4().hex[:12]}",
            payload=task_payload,
            source_info=source_info,
            cover_path=cover_path,
        )
        updates["publish_status"] = "desktop_processing"
        project_service.update_step(project_name, PROJECT_STEP_KEY, updates, user_id)

        return ProjectDesktopPublishPrepareResponse(
            project_name=project_name,
            step_key=PROJECT_STEP_KEY,
            video_path=source_info["video_path"],
            video_url=_build_project_desktop_video_url(project_name),
            cover_path=cover_path,
            cover_url=_build_project_desktop_cover_url(project_name, cover_path),
            selected_video_label=str(payload.selected_video_label or source_info["video_label"]),
            title=str(payload.title or "").strip(),
            tags=[str(tag).strip() for tag in list(payload.tags or []) if str(tag).strip()],
            account_ids=[str(account_id).strip() for account_id in list(payload.account_ids or []) if str(account_id).strip()],
            selected_platforms=[str(platform).strip() for platform in list(payload.selected_platforms or []) if str(platform).strip()],
            publish_at=str(payload.publish_at or "").strip() or None,
            declaration_type=str(task_payload.get("declaration_type") or "").strip() or None,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to prepare desktop publish: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.get("/project/{project_name}/desktop-video", summary="Download the prepared desktop publish video")
async def get_project_desktop_publish_video(project_name: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        path = await run_in_threadpool(_get_project_desktop_video_path, project_name, user_id)
        return cacheable_file_response(request, path, media_type=_guess_media_type(path), filename=path.name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load desktop publish video: {exc}") from exc


@router.get("/project/{project_name}/desktop-cover", summary="Download the prepared desktop publish cover")
async def get_project_desktop_publish_cover(project_name: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        path = await run_in_threadpool(_get_project_desktop_cover_path, project_name, user_id)
        return cacheable_file_response(request, path, media_type=_guess_media_type(path), filename=path.name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load desktop publish cover: {exc}") from exc


@router.post("/accounts/desktop-sync-states", summary="Sync refreshed storage states after desktop publishing")
async def sync_desktop_account_states(payload: DesktopAccountStateSyncRequest, request: Request):
    user_id = get_current_user_id(request)
    updated_count = 0
    for account_id, state_obj in list((payload.states or {}).items())[:32]:
        clean_id = str(account_id or "").strip()
        if not clean_id or not isinstance(state_obj, dict):
            continue
        if await run_in_threadpool(
            account_service.sync_account_storage_state_after_publish,
            clean_id,
            state_obj,
            user_id,
        ):
            updated_count += 1
    return {"success": True, "updated": updated_count}


@router.post(
    "/project/{project_name}/desktop-result",
    response_model=ProjectPublishTaskResult,
    summary="Persist a desktop-local publish result",
)
async def complete_project_desktop_publish(project_name: str, payload: ProjectDesktopPublishResultRequest, request: Request):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(
        project_name,
        user_id,
        owner_id="http:publish:desktop-result",
    )
    try:
        task_payload = payload.model_dump()
        task_payload["project_name"] = project_name
        task_payload["user_id"] = user_id

        if str(payload.error or "").strip():
            _fail_project_publish_state(project_name, task_payload, str(payload.error).strip())
            raise HTTPException(status_code=400, detail=str(payload.error).strip())

        source_info = _resolve_project_publish_video(
            project_name,
            payload.video_path if payload.use_custom_video or payload.video_path else None,
            allow_saved_custom_video=True,
            user_id=user_id,
        )
        cover_path = _resolve_project_publish_cover(project_name, payload.cover_path, user_id)
        request_payload = _build_project_publish_processing_updates(
            task_id="",
            payload=task_payload,
            source_info=source_info,
            cover_path=cover_path,
        )
        request_payload["user_id"] = user_id

        completed_at = payload.completed_at or int(time.time() * 1000)
        task_result = {
            "project_name": project_name,
            "step_key": PROJECT_STEP_KEY,
            "video_path": source_info["video_path"],
            "cover_path": cover_path,
            "title": str(payload.title or "").strip(),
            "tags": [str(tag).strip() for tag in list(payload.tags or []) if str(tag).strip()],
            "publish_at": str(payload.publish_at or "").strip() or None,
            "selected_video_label": str(payload.selected_video_label or source_info["video_label"]),
            "declaration_type": str(payload.declaration_type or ""),
            "results": _coerce_publish_results(payload.model_dump().get("results")),
            "completed_at": completed_at,
        }
        _finalize_project_publish_state(project_name, request_payload, task_result)
        return ProjectPublishTaskResult(**task_result)
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to complete desktop publish: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/validate", response_model=ValidateResponse, summary="Validate publish accounts")
async def validate_account_status(request: ValidateAccountRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        results = await account_service.validate_accounts(request.account_ids, user_id)
        return ValidateResponse(results=[ValidateResult(**item) for item in results])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to validate publish accounts: {exc}") from exc


@router.post(
    "/project/{project_name}/task",
    response_model=TaskCreated,
    status_code=202,
    summary="Create an async workflow publish task",
)
async def create_project_publish_task(project_name: str, payload: ProjectPublishTaskRequest, request: Request):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    try:
        _ensure_auto_publish_enabled()
        task_payload = payload.model_dump()
        task_payload["project_name"] = project_name
        task_payload["user_id"] = user_id
        task_payload["declaration_type"] = str(task_payload.get("declaration_type") or DEFAULT_DECLARATION_TYPE).strip()

        source_info = _resolve_project_publish_video(
            project_name,
            payload.video_path if payload.use_custom_video else None,
            allow_saved_custom_video=payload.use_custom_video,
            user_id=user_id,
        )
        cover_path = _resolve_project_publish_cover(project_name, payload.cover_path, user_id)
        task_payload["video_path"] = source_info["video_path"]
        task_payload["cover_path"] = cover_path
        task_payload["selected_video_label"] = str(payload.selected_video_label or source_info["video_label"])

        task_id = get_task_manager().submit(
            "publish_video",
            _run_publish_video_task,
            task_payload,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": PROJECT_STEP_KEY,
                "message": "正在准备发布视频",
                "progress_visible": True,
            },
            pass_task_id=True,
        )

        project_service.update_step(
            project_name,
            PROJECT_STEP_KEY,
            _build_project_publish_processing_updates(
                task_id=task_id,
                payload=task_payload,
                source_info=source_info,
                cover_path=cover_path,
            ),
            user_id,
        )

        return TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="publish_video",
            project_name=project_name,
            step_key=PROJECT_STEP_KEY,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create publish task: {exc}") from exc


@router.post("/publish", response_model=PublishResponse, summary="Publish video")
async def publish_video(request: PublishRequest, raw_request: Request):
    try:
        _ensure_auto_publish_enabled()
        user_id = get_current_user_id(raw_request)
        video_path = resolve_user_file_path(request.video_path, user_id, label="Publish video")
        cover_path = (
            str(resolve_user_file_path(request.cover_path, user_id, label="Publish cover"))
            if request.cover_path
            else None
        )
        results = await account_service.publish_video(
            video_path=str(video_path),
            title=request.title,
            tags=request.tags,
            account_ids=request.account_ids,
            cover_path=cover_path,
            enable_cover=request.enable_cover,
            publish_at=request.publish_at,
            declaration_type=request.declaration_type,
            user_id=user_id,
        )
        publish_results = {
            account_name: PublishResult(
                platform=result["platform"],
                status=result["status"],
                message=result["message"],
            )
            for account_name, result in results.items()
        }
        return PublishResponse(results=publish_results)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to publish video: {exc}") from exc
