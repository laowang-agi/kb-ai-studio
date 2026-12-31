"""Cover routes."""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from app.api.deps import (
    acquire_project_path_write_lease,
    acquire_project_write_lease,
    get_current_user_id,
    get_project_service,
    get_task_manager,
    release_project_write_lease,
    require_project_mutable,
)
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.upload_limits import COVER_IMAGE_UPLOAD_MAX_BYTES, ensure_content_length_within, read_upload_bytes
from app.api.schemas.cover_schemas import (
    ExtractCoverRequest,
    ExtractCoverResponse,
    ProjectCoverApplyTaskRequest,
    ProjectCoverAssetResponse,
    ProjectCoverPreviewRequest,
    ReplaceCoverRequest,
    ReplaceCoverResponse,
)
from app.api.schemas.task import TaskCreated
from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.content_safety_service import ContentSafetyViolation, get_content_safety_service
from app.services.cover_service import CoverService
from app.services.cover_template_service import get_cover_template_service
from app.services.cover_text_layout import (
    DEFAULT_COVER_STYLE,
    MAX_COVER_TEXT_LAYER_LENGTH,
    derive_legacy_cover_style,
    normalize_cover_text_layout,
    resolve_cover_text_layout,
)

router = APIRouter(prefix="/api/cover", tags=["cover"])
project_service = get_project_service()
_COVER_FLAT_STYLE_FIELDS = frozenset(DEFAULT_COVER_STYLE)
logger = logging.getLogger(__name__)


def _build_cover_render_settings(payload: dict) -> dict[str, str]:
    return {
        "custom_cover_path": str(payload.get("custom_cover_path") or ""),
        "custom_cover_asset_version": str(payload.get("custom_cover_asset_version") or ""),
        "custom_cover_mode": str(payload.get("custom_cover_mode") or "image_only"),
        "template_id": str(payload.get("template_id") or ""),
        "composition_template": str(payload.get("composition_template") or "classic-title"),
    }


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _standalone_cover_dir(user_id: str) -> Path:
    resolved = normalize_user_id(user_id)
    root = get_data_dir() / "output" / "covers"
    target = root if resolved == DEFAULT_USER_ID else root / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _allowed_user_file_roots(user_id: str) -> list[Path]:
    resolved = normalize_user_id(user_id)
    if resolved == DEFAULT_USER_ID:
        project_root = project_service._dir
    else:
        project_root = project_service._dir / "_users" / project_service._safe_user_segment(resolved)
    return [
        project_root,
        _standalone_cover_dir(resolved),
        get_data_dir() / "media" / "generated" / "cover_templates",
    ]


def _assert_user_file_path(path: Path, user_id: str) -> None:
    resolved_user_id = normalize_user_id(user_id)
    if resolved_user_id == DEFAULT_USER_ID:
        return
    if not any(_is_relative_to(path, root) for root in _allowed_user_file_roots(resolved_user_id)):
        raise HTTPException(status_code=403, detail="File path is not available for the current user")


def _resolve_user_read_path(raw_path: str, user_id: str) -> Path:
    raw = str(raw_path or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="File path is required")
    candidate = Path(raw)
    candidates = [candidate]
    if not candidate.is_absolute():
        data_dir = get_data_dir()
        candidates.extend([data_dir / candidate, data_dir.parent / candidate])
    for item in candidates:
        if item.exists() and item.is_file():
            resolved = item.resolve()
            _assert_user_file_path(resolved, user_id)
            return resolved
    raise HTTPException(status_code=404, detail="File not found")


def _resolve_user_write_path(raw_path: str | None, user_id: str, *, default_name: str) -> Path:
    raw = str(raw_path or "").strip()
    if not raw:
        return (_standalone_cover_dir(user_id) / default_name).resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = _standalone_cover_dir(user_id) / candidate.name
    resolved = candidate.resolve()
    _assert_user_file_path(resolved, user_id)
    return resolved


def _resolve_step3_video_path(project_name: str, user_id: str) -> Path:
    resolved = project_service.resolve_metahuman_video_path(project_name, user_id)
    if resolved:
        return _resolve_user_read_path(resolved, user_id)
    raise FileNotFoundError("Project has no available source video yet")


def _resolve_optional_step_video(project_name: str, step_key: str, output_dir_index: int, user_id: str) -> Path | None:
    project = project_service.get_project(project_name, user_id)
    step = (project.get("steps") or {}).get(step_key) or {}
    skip_flags = {
        "step4_smart_edit": bool(step.get("skip_smart_edit")),
        "step5_subtitle": bool(step.get("skip_subtitle")),
        "step6_bgm": bool(step.get("skip_bgm")),
    }
    if skip_flags.get(step_key):
        return None

    raw_path = str(step.get("project_video_path") or "").strip()
    if raw_path:
        try:
            candidate = _resolve_user_read_path(raw_path, user_id)
            return candidate
        except HTTPException as exc:
            if exc.status_code != 404:
                raise

    output_dir = project_service.get_output_dir(project_name, output_dir_index, user_id)
    matches = sorted(output_dir.glob("*.mp4"))
    if matches:
        return matches[0]
    return None


def _resolve_cover_source(project_name: str, explicit_video_path: str | None = None, user_id: str = DEFAULT_USER_ID) -> dict[str, str]:
    explicit = str(explicit_video_path or "").strip()
    if explicit:
        try:
            candidate = _resolve_user_read_path(explicit, user_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            candidate = None
        if candidate is not None:
            return {"video_path": str(candidate), "video_label": "指定视频"}

    bgm_video = _resolve_optional_step_video(project_name, "step6_bgm", 5, user_id)
    if bgm_video is not None:
        return {"video_path": str(bgm_video), "video_label": "背景音乐结果视频"}

    subtitle_video = _resolve_optional_step_video(project_name, "step5_subtitle", 4, user_id)
    if subtitle_video is not None:
        return {"video_path": str(subtitle_video), "video_label": "字幕结果视频"}

    smart_edit_video = _resolve_optional_step_video(project_name, "step4_smart_edit", 3, user_id)
    if smart_edit_video is not None:
        return {"video_path": str(smart_edit_video), "video_label": "智能剪辑结果"}

    original_video = _resolve_step3_video_path(project_name, user_id)
    return {"video_path": str(original_video), "video_label": "原始口播视频"}


def _build_step8_cover_processing_updates(*, task_id: str, payload: dict, source_info: dict[str, str]) -> dict:
    text_layout = payload.get("text_layout")
    render_title_text = str(payload.get("render_title_text") or payload.get("title_text") or "")
    # Every newly-started render is persisted as v2, including requests from
    # legacy single-title clients.  That leaves one authoritative layout for
    # refresh recovery while preserving the derived legacy style projection.
    v2_layout = resolve_cover_text_layout(text_layout, payload, render_title_text)
    excluded = {
        "project_name",
        "user_id",
        "cover_image_path",
        "generated_video_url",
        "project_video_path",
        "generated_at",
        "render_title_text",
        "render_text_layout",
        "render_settings",
        "render_engine",
    }
    excluded.update(_COVER_FLAT_STYLE_FIELDS)
    persisted_payload = {key: value for key, value in payload.items() if key not in excluded}
    persisted_payload["text_layout"] = v2_layout
    persisted_payload["style"] = derive_legacy_cover_style(v2_layout)
    binding_overrides = payload.get("binding_overrides")
    override_title = (
        str(binding_overrides.get("generated_title") or "")
        if isinstance(binding_overrides, dict)
        else ""
    )
    manual_title_text = override_title or str(payload.get("manual_title_text") or "")
    return {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "cover_apply",
        "source_video_path": str(source_info.get("video_path") or ""),
        "source_video_label": str(source_info.get("video_label") or ""),
        # Keep the last successful result and its render metadata visible while
        # this task runs. The current editable snapshot is persisted separately
        # and marks that prior result stale until this task succeeds.
        "generated_stale": True,
        "error_message": "",
        **persisted_payload,
        "title_text": manual_title_text,
        "manual_title_text": manual_title_text,
        "binding_overrides": {"generated_title": manual_title_text} if manual_title_text else {},
    }


def _canonicalize_cover_task_payload(payload: dict) -> dict:
    """Make v2 layout authoritative while keeping derived flat handler fields."""

    canonical = dict(payload)
    text_layout = canonical.get("text_layout")
    if isinstance(text_layout, dict):
        normalized_layout = normalize_cover_text_layout(text_layout)
        legacy_style = derive_legacy_cover_style(normalized_layout)
        canonical["text_layout"] = normalized_layout
        canonical.update(legacy_style)
        canonical["image_blur_strength"] = normalized_layout["canvas"]["image_blur_strength"]

    binding_overrides = canonical.get("binding_overrides")
    override_title = (
        str(binding_overrides.get("generated_title") or "")
        if isinstance(binding_overrides, dict)
        else ""
    )
    manual_title = override_title or str(canonical.get("manual_title_text") or "")
    effective_title = manual_title or str(canonical.get("title_text") or "")
    for field_name, value in (
        ("manual_title_text", manual_title),
        ("title_text", effective_title),
        ("render_title_text", effective_title),
    ):
        if len(value) > MAX_COVER_TEXT_LAYER_LENGTH:
            raise ValueError(f"{field_name} cannot exceed {MAX_COVER_TEXT_LAYER_LENGTH} characters")
    canonical["manual_title_text"] = manual_title
    canonical["binding_overrides"] = (
        {"generated_title": manual_title} if manual_title else {}
    )
    canonical["title_text"] = effective_title
    canonical["render_title_text"] = effective_title
    return canonical


def _build_cover_style_config(payload: ProjectCoverPreviewRequest) -> dict:
    if payload.text_layout is not None:
        return CoverService._renderer_style(
            derive_legacy_cover_style(payload.text_layout),
            composition_template=CoverService._resolve_composition_template(
                payload.template_id,
                payload.composition_template,
            ),
        )
    return {
        "font_name": payload.font,
        "left_margin": payload.left_margin,
        "font_size": payload.font_size,
        "margin_bottom": payload.bottom_margin,
        "margin_lr": payload.left_margin,
        "align": payload.align,
        "angle": payload.angle,
        "letter_spacing": payload.letter_spacing,
        "is_vertical": payload.is_vertical,
        "position_x": payload.position_x,
        "position_y": payload.position_y,
        "font_color": payload.font_color,
        "stroke_color": payload.stroke_color,
        "stroke_width": payload.stroke_width,
        "shadow_color": payload.shadow_color,
        "shadow_alpha": payload.shadow_alpha,
        "shadow_depth": payload.shadow_depth,
        "shadow_blur": payload.shadow_blur,
        "shadow_angle": payload.shadow_angle,
        "bg_opacity": payload.bg_opacity,
        "bg_color": payload.bg_color,
        "bg_width_offset": payload.bg_width_offset,
        "bg_height_offset": payload.bg_height_offset,
        "bg_radius": payload.bg_radius,
        "italic": payload.italic,
        "bold": payload.bold,
        "animation": "none",
        "keyword_enable": False,
        "keywords": [],
        "title_enable": False,
        "composition_template": CoverService._resolve_composition_template(payload.template_id, payload.composition_template),
    }


def _update_active_step8_cover_task(
    *,
    project_name: str,
    task_id: str,
    updates: dict,
    user_id: str,
    include_retry_error: bool = False,
) -> bool:
    """Apply Step 7 state only while this exact cover task still owns it."""

    expected_candidates = [
        {
            "task_id": task_id,
            "task_type": "cover_apply",
            "status": "processing",
        }
    ]
    if include_retry_error:
        expected_candidates.append(
            {
                "task_id": task_id,
                "task_type": "cover_apply",
                "status": "error",
            }
        )
    for expected_fields in expected_candidates:
        updated, _ = project_service.compare_and_update_step(
            project_name,
            "step7_cover",
            expected_fields=expected_fields,
            updates=updates,
            user_id=user_id,
        )
        if updated:
            return True
    return False


def _finalize_step8_cover_state(
    project_name: str,
    request_payload: dict,
    result: dict,
    user_id: str,
    *,
    render_payload: dict | None = None,
) -> bool:
    task_id = str(request_payload.get("task_id") or "").strip()
    if not task_id:
        return False
    resolved_render_payload = (
        render_payload if isinstance(render_payload, dict) else request_payload
    )
    manual_title_text = str(request_payload.get("manual_title_text") or "")
    render_title_text = str(
        resolved_render_payload.get("render_title_text")
        or resolved_render_payload.get("title_text")
        or ""
    )
    return _update_active_step8_cover_task(
        project_name=project_name,
        task_id=task_id,
        updates={
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": "",
            "cover_image_path": result.get("cover_image_path", ""),
            "generated_video_url": result.get("video_url", ""),
            "project_video_path": result.get("project_video_path", ""),
            "source_video_path": result.get("source_video_path", request_payload.get("source_video_path", "")),
            "source_video_label": result.get("source_video_label", request_payload.get("source_video_label", "")),
            "title_text": manual_title_text,
            "manual_title_text": manual_title_text,
            "render_title_text": render_title_text,
            "render_text_layout": normalize_cover_text_layout(request_payload["text_layout"]),
            "render_settings": _build_cover_render_settings(resolved_render_payload),
            "render_engine": "hyperframes",
            "generated_at": result.get("generated_at"),
            "generated_signature": "",
            "generated_stale": False,
            "error_message": "",
        },
        user_id=user_id,
        include_retry_error=True,
    )


def _fail_step8_cover_state(
    project_name: str,
    request_payload: dict,
    task_id: str,
    error_message: str,
    user_id: str,
    *,
    clear_task_id: bool = False,
) -> bool:
    protected_result_fields = {
        "cover_image_path",
        "generated_video_url",
        "project_video_path",
        "generated_at",
        "generated_signature",
        "render_title_text",
        "render_text_layout",
        "render_settings",
        "render_engine",
    }
    safe_request_payload = {
        key: value
        for key, value in request_payload.items()
        if key not in protected_result_fields
    }
    return _update_active_step8_cover_task(
        project_name=project_name,
        task_id=task_id,
        updates={
            **safe_request_payload,
            "completed": False,
            "status": "error",
            "task_id": "" if clear_task_id else task_id,
            "task_type": "cover_apply",
            "generated_stale": True,
            "error_message": error_message,
        },
        user_id=user_id,
        include_retry_error=True,
    )


@register_task_handler("cover_apply", queue_name="cpu")
def _run_apply_cover_task(task_id: str, payload: dict) -> dict:
    raw_payload = dict(payload)
    payload_task_id = str(raw_payload.get("task_id") or "").strip()
    if payload_task_id and payload_task_id != task_id:
        raise ValueError("cover task id does not match its persisted payload")
    raw_payload["task_id"] = task_id
    project_name = str(raw_payload.get("project_name") or "").strip()
    user_id = normalize_user_id(raw_payload.get("user_id"))
    try:
        payload = _canonicalize_cover_task_payload(raw_payload)
        project_name = str(payload.get("project_name") or "").strip()
        if not project_name:
            raise ValueError("project_name cannot be empty")
        task_log("准备封面", "正在准备视频和封面设置", progress=0.10, progress_visible=True)
        source_info = _resolve_cover_source(
            project_name,
            str(payload.get("source_video_path") or "").strip() or None,
            user_id,
        )
        request_payload = _build_step8_cover_processing_updates(
            task_id=task_id,
            payload=payload,
            source_info=source_info,
        )
    except Exception as exc:
        if project_name:
            try:
                _fail_step8_cover_state(project_name, raw_payload, task_id, str(exc), user_id)
            except Exception:
                logger.exception("Failed to persist cover task preparation error")
        raise

    try:
        custom_cover_path = None
        if payload.get("custom_cover_path"):
            custom_cover_path = str(_resolve_user_read_path(str(payload.get("custom_cover_path") or ""), user_id))
        task_log("生成封面", "正在生成封面并合成到视频", progress=0.30, progress_visible=True)
        result = CoverService.apply_project_cover(
            project_name,
            project_service,
            source_video_path=source_info["video_path"],
            title_text=str(payload.get("title_text") or ""),
            cover_enabled=bool(payload.get("cover_enabled", True)),
            source_mode=str(payload.get("source_mode") or "clean_first_frame"),
            custom_cover_path=custom_cover_path,
            custom_cover_mode=str(payload.get("custom_cover_mode") or "image_only"),
            image_blur_strength=int(payload.get("image_blur_strength") or 0),
            font=str(payload.get("font") or "arial"),
            font_size=int(payload.get("font_size") or 50),
            bottom_margin=int(payload.get("bottom_margin") or 0),
            left_margin=int(payload.get("left_margin") or 0),
            align=str(payload.get("align") or "bottom-center"),
            angle=int(payload.get("angle") or 0),
            letter_spacing=int(payload.get("letter_spacing") or 0),
            is_vertical=bool(payload.get("is_vertical", False)),
            position_x=int(payload.get("position_x") or 0),
            position_y=int(payload.get("position_y") or 0),
            font_color=str(payload.get("font_color") or "#ffffff"),
            stroke_color=str(payload.get("stroke_color") or "#000000"),
            stroke_width=int(payload.get("stroke_width") or 0),
            shadow_color=str(payload.get("shadow_color") or "#000000"),
            shadow_alpha=(
                100
                if payload.get("shadow_alpha") in (None, "")
                else int(payload["shadow_alpha"])
            ),
            shadow_depth=int(payload.get("shadow_depth") or 0),
            shadow_blur=int(payload.get("shadow_blur") or 0),
            shadow_angle=(
                315
                if payload.get("shadow_angle") in (None, "")
                else int(payload["shadow_angle"])
            ),
            bg_opacity=int(payload.get("bg_opacity") or 0),
            bg_color=str(payload.get("bg_color") or "#000000"),
            bg_width_offset=int(payload.get("bg_width_offset") or 0),
            bg_height_offset=int(payload.get("bg_height_offset") or 0),
            bg_radius=int(payload.get("bg_radius") or 0),
            italic=bool(payload.get("italic", False)),
            bold=bool(payload.get("bold", False)),
            text_layout=payload.get("text_layout"),
            template_id=str(payload.get("template_id") or ""),
            composition_template=str(payload.get("composition_template") or "classic-title"),
            user_id=user_id,
        )
        if str(result.get("render_engine") or "") != "hyperframes":
            raise RuntimeError("封面渲染器返回了无效结果")
        task_log("保存封面", "封面合成完成，正在保存结果", progress=0.90, progress_visible=True)
        output_path = Path(str(result["project_video_path"]))
        task_result = {
            "video_url": f"/api/cover/project-video/{project_name}/{output_path.name}",
            "project_video_path": str(output_path),
            "cover_image_path": str(result["cover_image_path"]),
            "render_engine": "hyperframes",
            "source_video_path": source_info["video_path"],
            "source_video_label": source_info["video_label"],
            "generated_at": int(__import__("time").time() * 1000),
        }
        _finalize_step8_cover_state(
            project_name,
            request_payload,
            task_result,
            user_id,
            render_payload=payload,
        )
        task_log("封面完成", "封面视频已生成", progress=0.98, progress_visible=True)
        return task_result
    except Exception as exc:
        _fail_step8_cover_state(project_name, request_payload, task_id, str(exc), user_id)
        raise


def _build_project_asset_url(project_name: str, asset_name: str) -> str:
    return f"/api/cover/project/{quote(project_name, safe='')}/{asset_name}"


def _cover_file_response(request: Request, path: str):
    resolved = Path(path)
    return cacheable_file_response(
        request,
        resolved,
        media_type=CoverService.guess_image_media_type(resolved),
        filename=resolved.name,
    )


@router.post("/extract", response_model=ExtractCoverResponse, summary="Extract a video cover")
async def extract_cover(payload: ExtractCoverRequest, request: Request):
    user_id = get_current_user_id(request)
    video_path = _resolve_user_read_path(payload.video_path, user_id)
    default_name = f"{video_path.stem}_cover.jpg"
    output_path = _resolve_user_write_path(payload.output_path, user_id, default_name=default_name)
    lease_id = acquire_project_path_write_lease(output_path, user_id, owner_id="http:cover-extract")
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        success, cover_path, message = await run_in_threadpool(
            CoverService.extract_cover,
            str(video_path),
            str(output_path),
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return ExtractCoverResponse(success=True, cover_path=cover_path, message=message)
    finally:
        release_project_write_lease(lease_id)


def _assert_project_cover_upload_safe(project_name: str, filename: str, content: bytes, user_id: str) -> None:
    suffix = Path(filename or "").suffix.lower() or ".png"
    if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Unsupported cover image format")
    temp_dir = get_data_dir() / "temp_uploads" / "content_safety" / "covers" / _safe_user_segment(user_id)
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4().hex}{suffix}"
    try:
        temp_path.write_bytes(content)
        get_content_safety_service().assert_image_allowed(
            temp_path,
            user_id=user_id,
            source_type="project_custom_cover_upload",
            source_id=project_name,
            display_name=filename or "custom_cover.png",
        )
    finally:
        temp_path.unlink(missing_ok=True)


@router.post("/replace", response_model=ReplaceCoverResponse, summary="Replace the first frame of a video")
async def replace_cover(payload: ReplaceCoverRequest, request: Request):
    user_id = get_current_user_id(request)
    video_path = _resolve_user_read_path(payload.video_path, user_id)
    cover_path = _resolve_user_read_path(payload.cover_path, user_id)
    default_name = f"{video_path.stem}_cover_replaced{video_path.suffix or '.mp4'}"
    output_path = _resolve_user_write_path(payload.output_path, user_id, default_name=default_name)
    lease_id = acquire_project_path_write_lease(output_path, user_id, owner_id="http:cover-replace")
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        success, video_path, message = await run_in_threadpool(
            CoverService.replace_cover,
            str(video_path),
            str(cover_path),
            str(output_path),
        )
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return ReplaceCoverResponse(success=True, video_path=video_path, message=message)
    finally:
        release_project_write_lease(lease_id)


@router.get("/project/{project_name}/default-image", summary="Get the clean first-frame project cover")
async def get_project_default_image(project_name: str, request: Request):
    user_id = get_current_user_id(request)
    try:
        path = await run_in_threadpool(
            CoverService.get_cached_project_default_cover,
            project_name,
            project_service,
            user_id,
        )
        if path:
            return _cover_file_response(request, path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:cover-default")
    try:
        path = await run_in_threadpool(
            CoverService.ensure_project_default_cover,
            project_name,
            project_service,
            user_id,
        )
        return _cover_file_response(request, path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to build default cover image: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post(
    "/project/{project_name}/custom-image",
    response_model=ProjectCoverAssetResponse,
    summary="Upload the stable project custom cover image",
)
async def upload_project_custom_image(project_name: str, request: Request, file: UploadFile = File(..., description="Custom cover image")):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:cover-custom-upload")
    try:
        ensure_content_length_within(request, COVER_IMAGE_UPLOAD_MAX_BYTES, label="Cover image")
        content = await read_upload_bytes(file, COVER_IMAGE_UPLOAD_MAX_BYTES, label="Cover image")
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded cover image is empty")
        await run_in_threadpool(
            _assert_project_cover_upload_safe,
            project_name,
            file.filename or "custom_cover.png",
            content,
            user_id,
        )
        path = await run_in_threadpool(
            CoverService.save_project_custom_cover,
            project_name,
            file.filename or "custom_cover.png",
            content,
            project_service,
            user_id,
        )
        return ProjectCoverAssetResponse(
            success=True,
            message="Custom cover uploaded successfully",
            path=path,
            url=_build_project_asset_url(project_name, "custom-image"),
            asset_version=hashlib.sha256(content).hexdigest(),
        )
    except HTTPException:
        raise
    except ContentSafetyViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to upload custom cover image: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post(
    "/project/{project_name}/template-image/{template_id}",
    response_model=ProjectCoverAssetResponse,
    summary="Copy a template cover image into immutable project storage",
)
async def copy_template_image_to_project(project_name: str, template_id: str, request: Request):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(
        project_name,
        user_id,
        owner_id="http:cover-template-copy",
    )

    def _copy() -> tuple[str, str]:
        source = get_cover_template_service().resolve_template_cover_image_path(
            template_id,
            user_id,
        )
        if source.stat().st_size > COVER_IMAGE_UPLOAD_MAX_BYTES:
            raise ValueError("Cover template image exceeds the upload limit")
        content = source.read_bytes()
        if not content:
            raise ValueError("Cover template image is empty")
        saved = CoverService.save_project_custom_cover(
            project_name,
            source.name,
            content,
            project_service,
            user_id,
        )
        return saved, hashlib.sha256(content).hexdigest()

    try:
        path, asset_version = await run_in_threadpool(_copy)
        return ProjectCoverAssetResponse(
            success=True,
            message="Cover template image copied to project",
            path=path,
            url=_build_project_asset_url(project_name, "custom-image"),
            asset_version=asset_version,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to copy cover template image: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.get("/project/{project_name}/custom-image", summary="Get the stable project custom cover image")
async def get_project_custom_image(project_name: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        path = await run_in_threadpool(CoverService.get_project_custom_cover_path, project_name, project_service, user_id)
        return _cover_file_response(request, path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load custom cover image: {exc}") from exc


@router.post(
    "/project/{project_name}/preview",
    response_model=ProjectCoverAssetResponse,
    summary="Generate the stable project cover preview",
)
async def generate_project_cover_preview(project_name: str, payload: ProjectCoverPreviewRequest, request: Request):
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:cover-preview")
    try:
        custom_cover_path = (
            str(_resolve_user_read_path(payload.custom_cover_path, user_id))
            if payload.custom_cover_path
            else None
        )
        path = await run_in_threadpool(
            CoverService.generate_project_preview,
            project_name,
            project_service,
            title_text=payload.title_text,
            cover_enabled=payload.cover_enabled,
            source_mode=payload.source_mode,
            custom_cover_path=custom_cover_path,
            custom_cover_mode=payload.custom_cover_mode,
            image_blur_strength=payload.image_blur_strength,
            font=payload.font,
            font_size=payload.font_size,
            bottom_margin=payload.bottom_margin,
            left_margin=payload.left_margin,
            align=payload.align,
            angle=payload.angle,
            letter_spacing=payload.letter_spacing,
            is_vertical=payload.is_vertical,
            position_x=payload.position_x,
            position_y=payload.position_y,
            font_color=payload.font_color,
            stroke_color=payload.stroke_color,
            stroke_width=payload.stroke_width,
            shadow_color=payload.shadow_color,
            shadow_alpha=payload.shadow_alpha,
            shadow_depth=payload.shadow_depth,
            shadow_blur=payload.shadow_blur,
            shadow_angle=payload.shadow_angle,
            bg_opacity=payload.bg_opacity,
            bg_color=payload.bg_color,
            bg_width_offset=payload.bg_width_offset,
            bg_height_offset=payload.bg_height_offset,
            bg_radius=payload.bg_radius,
            italic=payload.italic,
            bold=payload.bold,
            text_layout=payload.text_layout,
            template_id=payload.template_id,
            composition_template=payload.composition_template,
            user_id=user_id,
        )
        return ProjectCoverAssetResponse(
            success=True,
            message="Cover preview generated successfully",
            path=path,
            url=_build_project_asset_url(project_name, "preview-image"),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to generate cover preview: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post(
    "/project/{project_name}/preview-composition",
    summary="Build the project cover preview composition",
)
async def build_project_cover_preview_composition(project_name: str, payload: ProjectCoverPreviewRequest, request: Request):
    user_id = get_current_user_id(request)
    lease_id = ""
    try:
        custom_cover_path = (
            str(_resolve_user_read_path(payload.custom_cover_path, user_id))
            if payload.custom_cover_path
            else None
        )
        if custom_cover_path:
            base_cover_path = custom_cover_path
        else:
            base_cover_path = await run_in_threadpool(
                CoverService.get_cached_project_default_cover,
                project_name,
                project_service,
                user_id,
            )
            if not base_cover_path:
                require_project_mutable(project_name, user_id)
                lease_id = acquire_project_write_lease(
                    project_name,
                    user_id,
                    owner_id="http:cover-preview-composition",
                )
                try:
                    base_cover_path = await run_in_threadpool(
                        CoverService.ensure_project_default_cover,
                        project_name,
                        project_service,
                        user_id,
                    )
                finally:
                    release_project_write_lease(lease_id)
                    lease_id = ""
        overlay_text = bool(payload.cover_enabled) and (not custom_cover_path or payload.custom_cover_mode == "overlay_text")
        asset_name = "custom-image" if custom_cover_path else "default-image"
        result = await run_in_threadpool(
            CoverService.build_cover_composition_html,
            base_cover_path=base_cover_path,
            base_image_url=_build_project_asset_url(project_name, asset_name),
            title_text=payload.title_text.strip(),
            overlay_text=overlay_text,
            image_blur_strength=payload.image_blur_strength if overlay_text else 0,
            style_config=_build_cover_style_config(payload),
            font_url=CoverService.resolve_cover_font_file_url(payload.font),
            text_layout=payload.text_layout,
        )
        return {
            "success": True,
            "html": result["html"],
            "width": result["width"],
            "height": result["height"],
            "composition_template": result["composition_template"],
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to build cover composition: {exc}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post(
    "/project/{project_name}/apply-task",
    response_model=TaskCreated,
    status_code=202,
    summary="Apply cover settings and generate the covered result video",
)
async def apply_project_cover_task(project_name: str, payload: ProjectCoverApplyTaskRequest, request: Request):
    user_id = get_current_user_id(request)
    task_payload = _canonicalize_cover_task_payload(payload.model_dump())
    task_payload["project_name"] = project_name
    task_payload["user_id"] = user_id

    try:
        source_info = _resolve_cover_source(project_name, payload.source_video_path, user_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    task_id = uuid.uuid4().hex[:12]
    task_payload["task_id"] = task_id
    project_service.update_step(
        project_name,
        "step7_cover",
        _build_step8_cover_processing_updates(task_id=task_id, payload=task_payload, source_info=source_info),
        user_id,
    )
    try:
        submitted_task_id = get_task_manager().submit(
            "cover_apply",
            _run_apply_cover_task,
            task_payload,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": "step7_cover",
                "message": "正在插入封面",
            },
            pass_task_id=True,
            task_id_override=task_id,
        )
    except Exception as exc:
        _fail_step8_cover_state(
            project_name,
            {"task_id": task_id, "task_type": "cover_apply", "status": "processing"},
            task_id,
            str(exc),
            user_id,
            clear_task_id=True,
        )
        raise
    if submitted_task_id != task_id:
        _fail_step8_cover_state(
            project_name,
            {"task_id": task_id, "task_type": "cover_apply", "status": "processing"},
            task_id,
            "封面任务编号不一致",
            user_id,
            clear_task_id=True,
        )
        raise RuntimeError("cover task manager returned an unexpected task id")

    return TaskCreated(
        task_id=task_id,
        status="pending",
        task_type="cover_apply",
        project_name=project_name,
        step_key="step7_cover",
    )


@router.get("/project/{project_name}/preview-image", summary="Get the stable project cover preview image")
async def get_project_cover_preview(project_name: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        path = await run_in_threadpool(CoverService.get_project_preview_path, project_name, project_service, user_id)
        return _cover_file_response(request, path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load cover preview image: {exc}") from exc


@router.get("/project-video/{project_name}/{filename}", summary="Get the project cover result video")
async def get_cover_project_video(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    output_dir = project_service.get_output_dir(project_name, CoverService.PROJECT_STEP_INDEX, get_current_user_id(request))
    video_path = output_dir / safe_filename
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Cover result video not found")
    return cacheable_file_response(request, video_path, media_type="video/mp4", filename=safe_filename)
