"""Subtitle routes."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from app.api.deps import acquire_project_write_lease, get_current_user_id, get_project_service, get_task_manager, release_project_write_lease, require_project_mutable, resolve_user_file_path, try_resolve_user_file_path
from app.api.media_response import cacheable_file_response
from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.schemas.subtitle import (
    DeletePresetResponse,
    FontListResponse,
    GenerateSubtitleRequest,
    GenerateSubtitleResponse,
    RenderSubtitleRequest,
    SavePresetRequest,
    SavePresetResponse,
    SubtitleCompositionResponse,
    SubtitleSegmentsRequest,
    SubtitleSegmentsResponse,
)
from app.api.schemas.task import TaskCreated
from app.services.gpu_resource_manager import gpu_task
from app.services.subtitle_service import SubtitleService
from app.services.subtitle_timeline_service import SubtitleTimelineService
from app.services.subtitle_template_service import SubtitleTemplateService
from libs.kb_utils.subtitle_generator import SubtitleGenerator

router = APIRouter()
logger = logging.getLogger(__name__)

project_service = get_project_service()


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _standalone_subtitle_dir(user_id: str) -> Path:
    resolved = normalize_user_id(user_id)
    root = get_data_dir() / "output" / "subtitles"
    target = root if resolved == DEFAULT_USER_ID else root / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


_BUNDLED_SUBTITLE_PREVIEW_DIR = Path(__file__).resolve().parents[2] / "assets" / "subtitle_preview"


def _assert_user_readable_srt_path(path: Path, user_id: str) -> None:
    resolved_user_id = normalize_user_id(user_id)
    if resolved_user_id == DEFAULT_USER_ID:
        user_project_root = project_service._dir
    else:
        user_project_root = project_service._dir / "_users" / project_service._safe_user_segment(resolved_user_id)
    allowed_roots = [
        user_project_root,
        _standalone_subtitle_dir(resolved_user_id),
        get_data_dir() / "media" / "generated" / "subtitle_templates",
        _BUNDLED_SUBTITLE_PREVIEW_DIR,
    ]
    if not any(_is_relative_to(path, root) for root in allowed_roots):
        raise HTTPException(status_code=403, detail="SRT file is not available for the current user")


def get_subtitle_service() -> SubtitleService:
    return SubtitleService()


def get_subtitle_template_service() -> SubtitleTemplateService:
    return SubtitleTemplateService()


def _resolve_existing_srt_path(raw_path: str | None) -> Path | None:
    value = str(raw_path or "").strip()
    if not value:
        return None

    normalized_rel = value.replace("\\", "/").lstrip("/")
    if normalized_rel == "media/generated/subtitle_templates/__system__/greenscreen_demo_9x16.srt":
        from app.api.routers.subtitle_templates import ensure_standard_subtitle_preview_assets

        _, _, seeded_srt = ensure_standard_subtitle_preview_assets()
        if seeded_srt.exists() and seeded_srt.is_file():
            return seeded_srt

    candidate = Path(value)
    candidates = [candidate]
    if not candidate.is_absolute():
        data_dir = get_data_dir()
        candidates.extend([
            data_dir / candidate,
            data_dir.parent / candidate,
        ])
        if normalized_rel.startswith("media/generated/subtitle_templates/__system__/"):
            candidates.append(_BUNDLED_SUBTITLE_PREVIEW_DIR / Path(normalized_rel).name)

    for item in candidates:
        if item.exists() and item.is_file():
            return item
    return None


def _resolve_display_srt_path(raw_path: str | None) -> Path | None:
    resolved = _resolve_existing_srt_path(raw_path)
    if resolved is None:
        return None

    candidates: list[Path] = []
    stem = resolved.stem
    base_stem = stem
    if stem.endswith(".semantic"):
        base_stem = stem[:-len(".semantic")]
        candidates.append(resolved.with_name(f"{base_stem}.display{resolved.suffix}"))
        candidates.append(resolved.with_name(f"{base_stem}{resolved.suffix}"))
    candidates.append(resolved.with_name(f"{stem}.display{resolved.suffix}"))

    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate

    timeline_candidates = [
        resolved.with_name(f"{base_stem}.timeline.json"),
        resolved.with_suffix(".timeline.json"),
    ]
    for timeline_path in timeline_candidates:
        if not timeline_path.exists() or not timeline_path.is_file():
            continue
        try:
            timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
            display_cues = timeline.get("display_cues") if isinstance(timeline, dict) else None
            if not isinstance(display_cues, list) or not display_cues:
                continue
            output_path = resolved.with_name(f"{base_stem}.display{resolved.suffix}")
            SubtitleGenerator().generate_srt_file(
                timestamp_data=display_cues,
                output_path=str(output_path),
                max_chars=SubtitleTimelineService.default_display_max_chars(),
                max_duration=SubtitleTimelineService.default_display_max_duration(),
                remove_punctuation=True,
                preserve_segment_boundaries=True,
            )
            if output_path.exists():
                return output_path
        except Exception as exc:
            logger.warning("Failed to materialize display subtitle from timeline %s: %s", timeline_path, exc)
    if resolved.exists():
        logger.warning("Display subtitle not found for %s; falling back to semantic subtitle", resolved)
    return resolved


def _resolve_step3_video_path(project_name: str, user_id: str) -> Path:
    resolved = project_service.resolve_metahuman_video_path(project_name, user_id)
    if resolved:
        candidate = try_resolve_user_file_path(resolved, user_id, label="Step 3 video")
        if candidate is not None:
            return candidate
    raise FileNotFoundError("请先完成生成口播，当前项目还没有可用的视频结果。")


def _resolve_subtitle_source(project_name: str, explicit_video_path: str | None = None, user_id: str = DEFAULT_USER_ID) -> Dict[str, str]:
    project = project_service.get_project(project_name, user_id)
    steps = project.get("steps") or {}
    step4 = steps.get("step4_smart_edit") or {}
    step5 = steps.get("step5_subtitle") or {}
    skip_smart_edit = step4.get("skip_smart_edit", False)

    def _step5_generated_srt_for(video_str: str) -> str:
        step5_video = str(step5.get("source_video_path") or "").strip()
        if step5_video:
            try:
                if Path(step5_video).resolve() != Path(video_str).resolve():
                    return ""
            except OSError:
                if step5_video != video_str:
                    return ""
        for key in ("source_display_srt_path", "source_srt_path", "srt_path"):
            raw_srt = str(step5.get(key) or "").strip()
            if not raw_srt:
                continue
            resolved_srt = try_resolve_user_file_path(raw_srt, user_id, label="Step 5 subtitle SRT")
            if resolved_srt is not None and resolved_srt.exists():
                return str(resolved_srt)
        return ""

    if explicit_video_path:
        candidate = try_resolve_user_file_path(explicit_video_path, user_id, label="Subtitle source video")
        smart_edit_candidates = {
            str(Path(raw_path).resolve())
            for raw_path in (
                str(step4.get("pip_video_path") or "").strip(),
                str(step4.get("trimmed_video_path") or "").strip(),
                str(step4.get("project_video_path") or "").strip(),
            )
            if raw_path
        }
        resolved_candidate = str(candidate.resolve()) if candidate is not None else ""
        if candidate is not None and not (skip_smart_edit and resolved_candidate in smart_edit_candidates):
            resolved_explicit = str(candidate)
            return {
                "video_path": resolved_explicit,
                "video_label": "指定视频",
                "srt_path": _step5_generated_srt_for(resolved_explicit),
            }

    candidates: list[tuple[str, str]] = [] if skip_smart_edit else [
        (str(step4.get("pip_video_path") or "").strip(), "智能剪辑画中画结果"),
        (str(step4.get("trimmed_video_path") or "").strip(), "智能剪辑剪气口结果"),
        (str(step4.get("project_video_path") or "").strip(), "智能剪辑结果"),
    ]
    for raw_path, label in candidates:
        if not raw_path:
            continue
        candidate = try_resolve_user_file_path(raw_path, user_id, label="Step 4 video")
        if candidate is not None:
            resolved_video = str(candidate)
            step4_srt = str(step4.get("srt_path") or step4.get("manual_timeline_srt_path") or "").strip()
            return {
                "video_path": resolved_video,
                "video_label": label,
                "srt_path": step4_srt or _step5_generated_srt_for(resolved_video),
            }

    original_video = _resolve_step3_video_path(project_name, user_id)
    resolved_original = str(original_video)
    # When falling back to step3 video, don't reuse step4 SRT — its timeline
    # is based on the smart-edited video and won't match the original; only reuse
    # Step 5's own ASR SRT generated for this original video.
    return {
        "video_path": resolved_original,
        "video_label": "原始口播视频",
        "srt_path": _step5_generated_srt_for(resolved_original),
    }


def _build_step5_processing_updates(
    *,
    task_id: str,
    payload: dict[str, Any],
    source_info: dict[str, str],
) -> dict[str, Any]:
    style = payload.get("style")
    return {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "subtitle_render",
        "template_id": str(payload.get("template_id") or ""),
        "title_text": str(payload.get("title_text") or ""),
        "style": dict(style) if isinstance(style, dict) else {},
        "source_video_path": str(source_info.get("video_path") or ""),
        "source_generated_at": payload.get("source_generated_at"),
        "source_video_label": str(source_info.get("video_label") or ""),
        "source_srt_path": str(payload.get("srt_path") or source_info.get("srt_path") or ""),
        "render_engine": "hyperframes",
        "generated_video_url": "",
        "project_video_path": "",
        "generated_at": None,
        "generated_signature": "",
        "generated_stale": False,
        "error_message": "",
    }


def _build_step5_source_processing_updates(
    *,
    task_id: str,
    payload: dict[str, Any],
    source_info: dict[str, str],
    current_step: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist enough ASR state for refresh recovery before the task can run."""

    current_style = (current_step or {}).get("style")
    style = dict(current_style) if isinstance(current_style, dict) else {}
    # Keywords belong to one concrete SRT. Reusing the previous list would
    # make a refreshed client incorrectly skip extraction for this new source.
    style["keywords"] = []

    return {
        "completed": False,
        "status": "processing",
        "task_id": "",
        "task_type": "subtitle_generate",
        "source_video_path": str(source_info.get("video_path") or ""),
        "source_generated_at": payload.get("source_generated_at"),
        "source_video_label": str(source_info.get("video_label") or ""),
        "source_srt_path": "",
        "source_semantic_srt_path": "",
        "source_display_srt_path": "",
        "source_timeline_path": "",
        "source_srt_task_id": task_id,
        "source_srt_last_task_id": "",
        "source_srt_status": "processing",
        "source_srt_error": "",
        # A new source timeline invalidates any previously rendered Step 5
        # output. The worker will persist the new ready state on success.
        "generated_video_url": "",
        "project_video_path": "",
        "generated_at": None,
        "generated_signature": "",
        "generated_stale": False,
        "render_engine": "",
        "style": style,
        "error_message": "",
    }


def _update_active_step5_source_task(
    *,
    project_name: str,
    task_id: str,
    updates: dict[str, Any],
    user_id: str,
    include_retry_terminal: bool = False,
) -> bool:
    """Apply terminal ASR state only while this task still owns Step 5."""

    expected_candidates = [
        {
            "source_srt_task_id": task_id,
            "source_srt_status": "processing",
        },
        {
            "task_id": task_id,
            "task_type": "subtitle_generate",
            "status": "processing",
        },
    ]
    if include_retry_terminal:
        expected_candidates.append(
            {
                "source_srt_task_id": "",
                "source_srt_last_task_id": task_id,
                "source_srt_status": "error",
            }
        )

    for expected_fields in expected_candidates:
        updated, _ = project_service.compare_and_update_step(
            project_name,
            "step5_subtitle",
            expected_fields=expected_fields,
            updates=updates,
            user_id=user_id,
        )
        if updated:
            return True
    return False


def _fail_active_step5_source_task(
    *,
    project_name: str,
    task_id: str,
    error_message: str,
    user_id: str,
) -> None:
    """Persist ASR failure only when this task still owns Step 5."""

    _update_active_step5_source_task(
        project_name=project_name,
        task_id=task_id,
        updates={
            "completed": False,
            "status": "error",
            "task_id": "",
            "task_type": "subtitle_generate",
            "source_srt_task_id": "",
            "source_srt_last_task_id": task_id,
            "source_srt_status": "error",
            "source_srt_error": error_message,
            "error_message": "",
        },
        user_id=user_id,
        include_retry_terminal=True,
    )


def _update_active_step5_render_task(
    *,
    project_name: str,
    task_id: str,
    updates: dict[str, Any],
    user_id: str,
    include_retry_error: bool = False,
) -> bool:
    """Apply render state only while this task still owns Step 5."""

    expected_candidates = [
        {
            "task_id": task_id,
            "task_type": "subtitle_render",
            "status": "processing",
        }
    ]
    if include_retry_error:
        expected_candidates.append(
            {
                "task_id": task_id,
                "task_type": "subtitle_render",
                "status": "error",
            }
        )

    for expected_fields in expected_candidates:
        updated, _ = project_service.compare_and_update_step(
            project_name,
            "step5_subtitle",
            expected_fields=expected_fields,
            updates=updates,
            user_id=user_id,
        )
        if updated:
            return True
    return False


def _finalize_step5_render_state(
    project_name: str,
    request_payload: dict[str, Any],
    result: dict[str, Any],
    user_id: str,
) -> bool:
    task_id = str(request_payload.get("task_id") or "").strip()
    if not task_id:
        return False
    source_srt_path = (
        str(request_payload.get("source_srt_path") or "").strip()
        or str(result.get("srt_path") or "").strip()
    )
    resolved_result_style = result.get("style")
    style = (
        dict(resolved_result_style)
        if isinstance(resolved_result_style, dict) and resolved_result_style
        else dict(request_payload.get("style") or {})
    )
    result_keywords = result.get("keywords")
    if isinstance(result_keywords, list) and result_keywords:
        style = {**style, "keywords": result_keywords}
    return _update_active_step5_render_task(
        project_name=project_name,
        task_id=task_id,
        updates={
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": "",
            "generated_video_url": result.get("video_url", ""),
            "project_video_path": result.get("project_video_path", ""),
            "source_srt_path": source_srt_path,
            "render_engine": "hyperframes",
            "style": style,
            "generated_at": int(datetime.now().timestamp() * 1000),
            "generated_signature": "",
            "generated_stale": False,
            "error_message": "",
        },
        user_id=user_id,
        include_retry_error=True,
    )


def _fail_step5_render_state(
    project_name: str,
    request_payload: dict[str, Any],
    task_id: str,
    error_message: str,
    user_id: str,
    *,
    clear_task_id: bool = False,
) -> bool:
    return _update_active_step5_render_task(
        project_name=project_name,
        task_id=task_id,
        updates={
            **request_payload,
            "completed": False,
            "status": "error",
            "task_id": "" if clear_task_id else task_id,
            "generated_signature": "",
            "generated_stale": False,
            "error_message": error_message,
        },
        user_id=user_id,
        include_retry_error=True,
    )


def _resolve_template_style(payload: dict[str, Any], user_id: str) -> dict[str, Any] | None:
    style = payload.get("style")
    if isinstance(style, dict) and style:
        return style

    template_id = str(payload.get("template_id") or "").strip()
    if template_id:
        template = get_subtitle_template_service().get_template(template_id, user_id)
        if template:
            template_style = dict(template.get("style") or {})
            # Subtitle templates carry visual highlight styling only. Keywords are
            # content-specific and must be extracted from the current SRT.
            template_style["keywords"] = []
            return template_style
    return None


def _resolve_subtitle_reference_text(project_name: str, user_id: str = DEFAULT_USER_ID) -> str:
    project_name = str(project_name or "").strip()
    if not project_name:
        return ""

    project = project_service.get_project(project_name, user_id)
    step1 = (project.get("steps") or {}).get("step1_copywriting") or {}
    candidates = [
        str(step1.get("final_copy_text") or "").strip(),
        str(step1.get("rewrite_text") or "").strip(),
        str(step1.get("original_text") or "").strip(),
    ]
    for candidate in candidates:
        if candidate:
            return candidate
    return ""


@register_task_handler("subtitle_generate", queue_name="gpu")
def _run_generate_subtitle_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    try:
        with gpu_task("asr"):
            return _run_generate_subtitle_task_impl(task_id, payload)
    except Exception as exc:
        if project_name:
            _fail_active_step5_source_task(
                project_name=project_name,
                task_id=task_id,
                error_message=str(exc),
                user_id=user_id,
            )
        raise


def _run_generate_subtitle_task_impl(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    task_log("准备字幕", "正在准备视频和字幕参考", progress=0.10, progress_visible=True)
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    source_info = _resolve_subtitle_source(project_name, str(payload.get("video_path") or "").strip() or None, user_id)
    reference_text = _resolve_subtitle_reference_text(project_name, user_id)
    # 项目场景：直接输出到项目目录，固定文件名
    output_srt_path: str | None = None
    if project_name:
        output_dir = project_service.get_output_dir(project_name, 4, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        output_srt_path = str(output_dir / "source_subtitle.srt")

    svc = get_subtitle_service()
    result = svc.generate_subtitle(
        video_path=source_info["video_path"],
        language=str(payload.get("language") or "zh"),
        initial_prompt=payload.get("initial_prompt"),
        reference_text=reference_text or None,
        output_srt_path=output_srt_path,
        progress_callback=lambda progress, message: task_log(
            "字幕识别",
            message,
            progress=progress,
            progress_visible=True,
        ),
    )
    if not result.get("success"):
        raise RuntimeError(str(result.get("message") or "字幕生成失败"))

    source_srt_path = str(result.get("srt_path") or "")
    source_semantic_srt_path = str(result.get("semantic_srt_path") or "")
    source_display_srt_path = str(result.get("display_srt_path") or "")
    source_timeline_path = str(result.get("timeline_path") or "")

    # 注册文件到项目数据库
    if project_name and source_srt_path:
        task_log("保存字幕", "正在保存字幕结果", progress=0.94, progress_visible=True)
        srt_file = Path(source_srt_path)
        project_service.upsert_project_file(
            project_name,
            "step5_subtitle",
            "source_subtitle_srt",
            source_srt_path,
            original_name=srt_file.name,
            mime_type="application/x-subrip",
            size_bytes=srt_file.stat().st_size if srt_file.exists() else 0,
            metadata={
                "source_video_path": source_info["video_path"],
                "source_generated_at": payload.get("source_generated_at"),
                "semantic_srt_path": source_semantic_srt_path,
                "display_srt_path": source_display_srt_path,
                "timeline_path": source_timeline_path,
            },
            user_id=user_id,
        )

    step_payload = {
        "completed": False,
        "status": "ready",
        "task_id": "",
        "task_type": "subtitle_generate",
        "source_video_path": source_info["video_path"],
        "source_generated_at": payload.get("source_generated_at"),
        "source_video_label": source_info["video_label"],
        "source_srt_path": source_srt_path,
        "source_semantic_srt_path": source_semantic_srt_path,
        "source_display_srt_path": source_display_srt_path,
        "source_timeline_path": source_timeline_path,
        "source_srt_task_id": "",
        "source_srt_last_task_id": task_id,
        "source_srt_status": "success",
        "source_srt_error": "",
        "error_message": "",
    }
    if project_name:
        _update_active_step5_source_task(
            project_name=project_name,
            task_id=task_id,
            updates=step_payload,
            user_id=user_id,
            include_retry_terminal=True,
        )

    task_log("字幕就绪", "字幕已生成，可以继续设置样式", progress=0.98, progress_visible=True)

    return {
        "srt_path": source_srt_path,
        "semantic_srt_path": source_semantic_srt_path,
        "display_srt_path": source_display_srt_path,
        "timeline_path": source_timeline_path,
        "segments": list(result.get("segments") or []),
        "semantic_segments": list(result.get("semantic_segments") or []),
        "display_segments": list(result.get("display_segments") or []),
        "source_video_path": source_info["video_path"],
        "source_generated_at": payload.get("source_generated_at"),
        "source_video_label": source_info["video_label"],
    }


def _run_render_subtitle_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    task_log("准备渲染", "正在准备视频、字幕和样式", progress=0.10, progress_visible=True)
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    source_info = _resolve_subtitle_source(
        project_name,
        str(payload.get("video_path") or "").strip() or None,
        user_id,
    )
    output_dir = project_service.get_output_dir(project_name, 4, user_id)
    output_dir.mkdir(parents=True, exist_ok=True)

    style = _resolve_template_style(payload, user_id)
    title_text = str(payload.get("title_text") or "").strip()
    raw_srt_path = str(payload.get("srt_path") or source_info.get("srt_path") or "").strip() or None
    resolved_display_srt = _resolve_display_srt_path(raw_srt_path)
    srt_path = str(resolved_display_srt) if resolved_display_srt else raw_srt_path
    if not srt_path:
        raise FileNotFoundError("未找到可用的字幕时间轴文件，请先生成字幕后再合成字幕视频。")
    output_path = output_dir / "subtitled_video.mp4"

    svc = get_subtitle_service()
    if not isinstance(style, dict) or not style:
        style = dict(svc.get_presets(user_id)["default"]["style"])

    task_log(
        "字幕合成",
        "正在生成字幕画面并合成视频",
        progress=0.30,
        progress_visible=True,
    )
    result = svc.render_subtitle_hyperframes(
        video_path=source_info["video_path"],
        srt_path=srt_path,
        style=style,
        output_path=str(output_path),
        title_text=title_text,
        caption_overrides=payload.get("caption_overrides") if isinstance(payload.get("caption_overrides"), dict) else None,
    )
    if not result.get("success"):
        raise RuntimeError(str(result.get("message") or "字幕渲染失败"))
    if str(result.get("render_engine") or "") != "hyperframes":
        raise RuntimeError("字幕渲染器返回了无效结果")

    task_log("保存视频", "字幕视频合成完成，正在保存结果", progress=0.92, progress_visible=True)
    project_service.upsert_project_file(
        project_name,
        "step5_subtitle",
        "subtitled_video",
        str(output_path),
        original_name=output_path.name,
        mime_type="video/mp4",
        size_bytes=output_path.stat().st_size if output_path.exists() else 0,
        metadata={
            "template_id": str(payload.get("template_id") or ""),
            "source_video_path": source_info["video_path"],
            "source_generated_at": payload.get("source_generated_at"),
            "source_video_label": source_info["video_label"],
            "srt_path": srt_path or "",
            "render_engine": "hyperframes",
            "render_elapsed_ms": int(result.get("render_elapsed_ms") or 0),
            "render_metrics": result.get("render_metrics") or {},
        },
        user_id=user_id,
    )

    project_srt_path = str(result.get("srt_path") or "").strip()
    if project_srt_path:
        srt_file = Path(project_srt_path)
        project_service.upsert_project_file(
            project_name,
            "step5_subtitle",
            "subtitle_srt",
            project_srt_path,
            original_name=srt_file.name,
            mime_type="application/x-subrip",
            size_bytes=srt_file.stat().st_size if srt_file.exists() else 0,
            metadata={
                "template_id": str(payload.get("template_id") or ""),
                "source_video_path": source_info["video_path"],
                "source_generated_at": payload.get("source_generated_at"),
                "source_video_label": source_info["video_label"],
                "render_engine": "hyperframes",
            },
            user_id=user_id,
        )

    task_log("字幕完成", "字幕视频已生成", progress=0.98, progress_visible=True)
    return {
        "video_url": f"/subtitle/project-video/{project_name}/{output_path.name}",
        "project_video_path": str(output_path),
        "srt_path": project_srt_path or srt_path or "",
        "keywords": list(result.get("keywords") or style.get("keywords") or []),
        "source_video_path": source_info["video_path"],
        "source_generated_at": payload.get("source_generated_at"),
        "source_video_label": source_info["video_label"],
        "render_engine": "hyperframes",
        "render_elapsed_ms": int(result.get("render_elapsed_ms") or 0),
        "render_metrics": result.get("render_metrics") or {},
        # Keep the concrete style snapshot that actually reached the renderer.
        # This lets the project remain reproducible if a referenced template
        # is later renamed or deleted.
        "style": dict(style),
    }


@register_task_handler("subtitle_render", queue_name="subtitle")
def _run_render_subtitle_task_with_state(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    request_payload: dict[str, Any] = {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "subtitle_render",
    }

    try:
        source_info = _resolve_subtitle_source(
            project_name,
            str(payload.get("video_path") or "").strip() or None,
            user_id,
        )
        request_payload = _build_step5_processing_updates(
            task_id=task_id,
            payload=payload,
            source_info=source_info,
        )
        result = _run_render_subtitle_task(task_id, payload)
        _finalize_step5_render_state(project_name, request_payload, result, user_id)
        return result
    except Exception as exc:
        _fail_step5_render_state(project_name, request_payload, task_id, str(exc), user_id)
        raise


@router.post("/subtitle/generate", response_model=GenerateSubtitleResponse)
def generate_subtitle(req: GenerateSubtitleRequest, request: Request):
    user_id = get_current_user_id(request)
    svc = get_subtitle_service()
    project_name = str(req.project_name or "").strip()
    if project_name:
        require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:subtitle-generate") if project_name else ""
    try:
        reference_text = _resolve_subtitle_reference_text(project_name, user_id)
        if project_name:
            source_info = _resolve_subtitle_source(project_name, str(req.video_path or "").strip() or None, user_id)
            video_path = source_info["video_path"]
        else:
            video_path = str(resolve_user_file_path(req.video_path, user_id, label="Subtitle source video"))
        if project_name:
            output_dir = project_service.get_output_dir(project_name, 4, user_id)
            output_dir.mkdir(parents=True, exist_ok=True)
            output_srt_path = output_dir / "source_subtitle.srt"
        else:
            source_stem = Path(str(video_path or "subtitle")).stem or "subtitle"
            output_srt_path = _standalone_subtitle_dir(user_id) / f"{source_stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.srt"
        result = svc.generate_subtitle(
            video_path=video_path,
            language=req.language,
            initial_prompt=req.initial_prompt,
            reference_text=reference_text or None,
            output_srt_path=str(output_srt_path),
        )
        return GenerateSubtitleResponse(**result)
    finally:
        release_project_write_lease(lease_id)


@router.post("/subtitle/generate-task", response_model=TaskCreated, status_code=202)
def generate_subtitle_task(req: GenerateSubtitleRequest, request: Request):
    project_name = str(req.project_name or "").strip()
    if not project_name:
        raise HTTPException(status_code=400, detail="project_name 不能为空")

    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    payload = req.model_dump()
    payload["user_id"] = user_id
    source_info = _resolve_subtitle_source(
        project_name,
        str(req.video_path or "").strip() or None,
        user_id,
    )
    current_project = project_service.get_project(project_name, user_id)
    current_step = (current_project.get("steps") or {}).get("step5_subtitle") or {}
    task_id = uuid.uuid4().hex[:12]
    project_service.update_step(
        project_name,
        "step5_subtitle",
        _build_step5_source_processing_updates(
            task_id=task_id,
            payload=payload,
            source_info=source_info,
            current_step=current_step,
        ),
        user_id,
    )
    try:
        submitted_task_id = get_task_manager().submit(
            "subtitle_generate",
            _run_generate_subtitle_task,
            payload,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": str(req.step_key or "step5_subtitle"),
                "message": "正在生成字幕时间轴",
            },
            pass_task_id=True,
            task_id_override=task_id,
        )
    except Exception as exc:
        _fail_active_step5_source_task(
            project_name=project_name,
            task_id=task_id,
            error_message=str(exc),
            user_id=user_id,
        )
        raise
    if submitted_task_id != task_id:
        _fail_active_step5_source_task(
            project_name=project_name,
            task_id=task_id,
            error_message="字幕识别任务编号不一致",
            user_id=user_id,
        )
        raise RuntimeError("subtitle task manager returned an unexpected task id")
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="subtitle_generate",
            project_name=project_name,
            step_key=str(req.step_key or "step5_subtitle"),
        ).model_dump(),
    )


@router.post(
    "/subtitle/project/{project_name}/preview-composition",
    response_model=SubtitleCompositionResponse,
)
async def build_subtitle_preview_composition(
    project_name: str,
    req: RenderSubtitleRequest,
    request: Request,
):
    from fastapi.concurrency import run_in_threadpool

    user_id = get_current_user_id(request)
    source_info = _resolve_subtitle_source(project_name, str(req.video_path or "").strip() or None, user_id)
    raw_srt_path = str(req.srt_path or source_info.get("srt_path") or "").strip()
    resolved_srt = _resolve_existing_srt_path(raw_srt_path)
    if not resolved_srt:
        raise HTTPException(status_code=404, detail="SRT file not found")
    _assert_user_readable_srt_path(resolved_srt, user_id)
    display_srt = _resolve_display_srt_path(str(resolved_srt))
    style = req.style.model_dump() if req.style else _resolve_template_style(req.model_dump(), user_id)
    svc = get_subtitle_service()
    if not isinstance(style, dict) or not style:
        style = dict(svc.get_presets(user_id)["default"]["style"])
    try:
        result = await run_in_threadpool(
            svc.build_hyperframes_caption_preview,
            video_path=source_info["video_path"],
            srt_path=str(display_srt or resolved_srt),
            style=style,
            title_text=str(req.title_text or ""),
            caption_overrides=req.caption_overrides,
        )
        return SubtitleCompositionResponse(**result)
    except Exception as exc:
        logger.exception("Failed to build subtitle preview composition")
        raise HTTPException(status_code=500, detail=f"字幕预览生成失败: {exc}") from exc


@router.post("/subtitle/segments", response_model=SubtitleSegmentsResponse)
def get_subtitle_segments(req: SubtitleSegmentsRequest, request: Request):
    user_id = get_current_user_id(request)
    resolved_srt = _resolve_existing_srt_path(req.srt_path)
    if not resolved_srt:
        raise HTTPException(status_code=404, detail="SRT file not found")
    _assert_user_readable_srt_path(resolved_srt, user_id)
    display_srt = _resolve_display_srt_path(str(resolved_srt))
    if display_srt:
        resolved_srt = display_srt
    svc = get_subtitle_service()
    result = svc.get_srt_segments(str(resolved_srt))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=str(result.get("message") or "获取字幕段失败"))
    return SubtitleSegmentsResponse(
        srt_path=str(result.get("srt_path") or ""),
        segments=list(result.get("segments") or []),
    )


@router.post("/subtitle/render-task", response_model=TaskCreated, status_code=202)
def render_subtitle_task(req: RenderSubtitleRequest, request: Request):
    project_name = str(req.project_name or "").strip()
    if not project_name:
        raise HTTPException(status_code=400, detail="project_name 不能为空")

    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    payload = req.model_dump()
    payload["user_id"] = user_id
    source_info = _resolve_subtitle_source(project_name, str(req.video_path or "").strip() or None, user_id)
    task_id = uuid.uuid4().hex[:12]
    request_payload = _build_step5_processing_updates(
        task_id=task_id,
        payload=payload,
        source_info=source_info,
    )
    project_service.update_step(
        project_name,
        "step5_subtitle",
        request_payload,
        user_id,
    )
    try:
        submitted_task_id = get_task_manager().submit(
            "subtitle_render",
            _run_render_subtitle_task_with_state,
            payload,
            task_context={
                "user_id": user_id,
                "project_name": project_name,
                "step_key": str(req.step_key or "step5_subtitle"),
                "message": "正在渲染字幕视频",
            },
            pass_task_id=True,
            task_id_override=task_id,
        )
    except Exception as exc:
        _fail_step5_render_state(
            project_name,
            request_payload,
            task_id,
            str(exc),
            user_id,
            clear_task_id=True,
        )
        raise
    if submitted_task_id != task_id:
        _fail_step5_render_state(
            project_name,
            request_payload,
            task_id,
            "字幕渲染任务编号不一致",
            user_id,
            clear_task_id=True,
        )
        raise RuntimeError("subtitle render task manager returned an unexpected task id")
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="subtitle_render",
            project_name=project_name,
            step_key=str(req.step_key or "step5_subtitle"),
        ).model_dump(),
    )


@router.get("/subtitle/project-video/{project_name}/{filename}")
def get_project_subtitle_video(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    path = project_service.get_output_dir(project_name, 4, get_current_user_id(request)) / safe_filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="字幕结果不存在")
    return cacheable_file_response(request, path, media_type="video/mp4", filename=safe_filename)


@router.get("/subtitle/presets")
def get_presets(request: Request) -> Dict[str, Any]:
    svc = get_subtitle_service()
    presets = svc.get_presets(get_current_user_id(request))
    return {"presets": presets}


@router.get("/subtitle/presets/{preset_id}")
def get_preset(preset_id: str, request: Request) -> Dict[str, Any]:
    svc = get_subtitle_service()
    preset = svc.get_preset(preset_id, get_current_user_id(request))
    if preset is None:
        raise HTTPException(status_code=404, detail=f"预设不存在: {preset_id}")
    return {"preset_id": preset_id, "preset": preset}


@router.post("/subtitle/presets", response_model=SavePresetResponse)
def save_preset(req: SavePresetRequest, request: Request):
    svc = get_subtitle_service()
    style_dict = req.style.model_dump()
    result = svc.save_preset(
        preset_id=req.preset_id,
        name=req.name,
        style=style_dict,
        description=req.description,
        user_id=get_current_user_id(request),
    )
    return SavePresetResponse(**result)


@router.delete("/subtitle/presets/{preset_id}", response_model=DeletePresetResponse)
def delete_preset(preset_id: str, request: Request):
    svc = get_subtitle_service()
    result = svc.delete_preset(preset_id, get_current_user_id(request))
    if not result["success"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return DeletePresetResponse(**result)


@router.get("/subtitle/fonts", response_model=FontListResponse)
def get_fonts(request: Request):
    get_current_user_id(request)
    svc = get_subtitle_service()
    fonts = svc.get_available_fonts()
    return FontListResponse(
        fonts=fonts,
        fallback_family=SubtitleGenerator._get_subtitle_fallback_font_family(),
    )


def _resolve_whitelisted_font_path(font_id: str) -> Path | None:
    entry = SubtitleGenerator.get_font_file_response_entry(font_id)
    if entry and entry.get("path"):
        return Path(entry["path"]).resolve()
    return None


def _font_file_response(font_id: str, request: Request):
    get_current_user_id(request)
    resolved = _resolve_whitelisted_font_path(font_id)
    if not resolved or not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail=f"字体文件未找到: {font_id}")

    mime_map = {
        ".ttf": "font/ttf",
        ".TTF": "font/ttf",
        ".otf": "font/otf",
        ".OTF": "font/otf",
        ".ttc": "font/collection",
        ".TTC": "font/collection",
    }
    stat = resolved.stat()
    etag_seed = f"{resolved.stem}:{stat.st_mtime_ns}:{stat.st_size}".encode("utf-8")
    etag = f"\"{hashlib.sha1(etag_seed).hexdigest()}\""
    headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "ETag": etag,
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(
        str(resolved),
        media_type=mime_map.get(resolved.suffix, "application/octet-stream"),
        headers=headers,
    )


@router.get("/subtitle/fonts/{font_id}/file")
def get_font_file_by_id(font_id: str, request: Request):
    return _font_file_response(font_id, request)


@router.post("/subtitle/extract-keywords")
async def extract_keywords(request: Request):
    """AI 自动从项目字幕文本中提取关键词（用于前端预览高亮）。"""
    from fastapi.concurrency import run_in_threadpool

    body = await request.json()
    user_id = get_current_user_id(request)
    project_name = str(body.get("project_name") or "").strip()
    srt_path_str = str(body.get("srt_path") or "").strip()

    # Resolve SRT path from explicit param or project state
    resolved_srt = None
    if srt_path_str:
        resolved_srt = _resolve_existing_srt_path(srt_path_str)

    if not resolved_srt and project_name:
        try:
            project = project_service.get_project(project_name, user_id)
            step5 = (project.get("steps") or {}).get("step5_subtitle") or {}
            resolved_srt = _resolve_existing_srt_path(str(step5.get("source_srt_path") or ""))
        except Exception:
            resolved_srt = None

    if not resolved_srt and project_name:
        try:
            source_info = _resolve_subtitle_source(project_name, user_id=user_id)
            fallback_srt = str(source_info.get("srt_path") or "").strip()
            if fallback_srt:
                resolved_srt = _resolve_existing_srt_path(fallback_srt)
        except (FileNotFoundError, Exception):
            pass

    if not resolved_srt or not resolved_srt.exists():
        return {"keywords": []}

    svc = get_subtitle_service()
    full_text = svc._extract_full_text_from_srt(resolved_srt)
    if not full_text or not full_text.strip():
        return {"keywords": []}

    keywords = await run_in_threadpool(svc.extract_keywords_from_text, full_text)
    return {"keywords": keywords or []}
