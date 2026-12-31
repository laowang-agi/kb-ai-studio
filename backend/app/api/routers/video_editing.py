"""Video editing routes."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.core.local_db import get_data_dir
from app.core.llm_client import get_selected_text_model
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.api.deps import acquire_project_write_lease, get_current_user_id, get_project_service, get_task_manager, release_project_write_lease, require_project_mutable, resolve_user_file_path, try_resolve_user_file_path
from app.api.media_response import cacheable_file_response
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.upload_limits import PIP_MATERIAL_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.api.schemas.video_editing import (
    PictureInPictureRequest,
    PictureInPictureResponse,
    SilenceTrimRequest,
    SilenceTrimResponse,
    SmartEditManualTimelineTaskRequest,
    SmartEditStaleTaskReconcileRequest,
    SmartEditStaleTaskReconcileResponse,
    SmartEditingRequest,
    SmartEditingResponse,
    SmartEditingTaskRequest,
)
from app.services.content_safety_service import ContentSafetyViolation, get_content_safety_service
from app.services.video_editing_service import VideoEditingService

router = APIRouter(prefix="/api/video-editing", tags=["video-editing"])

video_editing_service = VideoEditingService(data_dir="data")
project_service = get_project_service()


def _resolve_pip_match_model(platform: str, requested_model: str | None = None, user_id: str = DEFAULT_USER_ID) -> str:
    explicit = str(requested_model or "").strip()
    if explicit:
        return "deepseek-v4-flash" if explicit in {"qwen3-vl-flash", "GLM-4.6"} else explicit
    return str(get_selected_text_model(user_id) or "deepseek-v4-flash").strip()


def _resolve_step3_video_path(project_name: str, user_id: str) -> Path:
    resolved = project_service.resolve_metahuman_video_path(project_name, user_id)
    if resolved:
        candidate = try_resolve_user_file_path(resolved, user_id, label="Step 3 video")
        if candidate is not None:
            return candidate
    raise FileNotFoundError("请先完成生成口播，当前项目还没有可用于智能剪辑的视频结果。")


def _resolve_project_reference_text(project_name: str, user_id: str = DEFAULT_USER_ID) -> str:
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


def _normalize_reference_for_compare(value: Any) -> str:
    return re.sub(
        r"[\s，。！？、；：,.!?;:\"'“”‘’（）()\[\]{}<>《》【】]+",
        "",
        str(value or ""),
    ).lower()


def _resolve_smart_edit_reference_text(project_name: str, payload: dict[str, Any], user_id: str = DEFAULT_USER_ID) -> str:
    project_reference = _resolve_project_reference_text(project_name, user_id)
    payload_reference = str(payload.get("reference_text") or "").strip()
    if (
        project_reference
        and payload_reference
        and _normalize_reference_for_compare(project_reference) != _normalize_reference_for_compare(payload_reference)
    ):
        print(
            "[smart_editing] reference_text mismatch, using project step1 text. "
            f"project={project_name}, payload='{payload_reference[:80]}', project_step1='{project_reference[:80]}'"
        )
    return project_reference or payload_reference


def _normalize_float_setting(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _existing_path(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    candidate = Path(raw)
    candidates = [candidate]
    if not candidate.is_absolute():
        data_dir = get_data_dir()
        candidates.extend([data_dir / candidate, data_dir.parent / candidate])
    seen: set[str] = set()
    deduped_candidates: list[Path] = []
    for item in candidates:
        key = str(item)
        if key in seen:
            continue
        seen.add(key)
        deduped_candidates.append(item)
    try:
        for item in deduped_candidates:
            if item.exists() and item.stat().st_size > 0:
                return str(item)
        return ""
    except OSError:
        return ""


def _existing_user_path(value: Any, user_id: str, label: str = "File") -> str:
    resolved = try_resolve_user_file_path(str(value or "").strip(), user_id, label=label)
    return str(resolved) if resolved is not None else ""


def _manual_pip_validation_error(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "code": str(code or "manual_pip_configuration_invalid"),
            "message": str(message or "手动画中画配置不可用，请重新选择素材"),
        },
    )


def _prepare_manual_pip_payload(
    payload: dict[str, Any],
    user_id: str,
    *,
    trust_server_resolved: bool = False,
) -> None:
    if not bool(payload.get("enable_pip", False)):
        return
    if str(payload.get("pip_mode") or "auto").strip().lower() != "manual":
        return

    normalized_matches: list[dict[str, Any]] = []
    for index, raw_match in enumerate(list(payload.get("manual_matches") or []), start=1):
        if not isinstance(raw_match, dict):
            raise _manual_pip_validation_error(
                "manual_pip_match_invalid",
                f"第 {index} 个手动画中画片段配置无效，请重新选择素材",
            )
        match = dict(raw_match)
        if not trust_server_resolved:
            match.pop("_server_resolved", None)
        material_source = str(match.get("material_source") or "").strip().lower()
        explicit_path = str(match.get("material_path") or "").strip()
        if (
            explicit_path
            and (
                material_source != "library"
                or (trust_server_resolved and bool(match.get("_server_resolved")))
            )
        ):
            resolved_path = try_resolve_user_file_path(
                explicit_path,
                user_id,
                label=f"Manual PIP material {index}",
            )
            if resolved_path is None:
                raise _manual_pip_validation_error(
                    "manual_pip_material_not_found",
                    f"第 {index} 个手动画中画素材文件不存在，请重新选择或上传素材",
                )
            match["material_path"] = str(resolved_path)
        normalized_matches.append(match)

    resolved = video_editing_service.resolve_manual_picture_in_picture_matches(
        str(payload.get("library_name") or "").strip() or None,
        normalized_matches,
        user_id,
    )
    if not resolved.get("success"):
        raise _manual_pip_validation_error(
            str(resolved.get("code") or "manual_pip_configuration_invalid"),
            str(resolved.get("message") or "手动画中画配置不可用，请重新选择素材"),
        )

    # Persist only fully resolved, user-scoped paths in task state. The worker
    # revalidates these paths at execution time without repeating a DB lookup.
    payload["manual_matches"] = [
        {
            **match,
            "_server_resolved": True,
        }
        for match in list(resolved.get("matches") or [])
    ]


def _safe_upload_filename(value: str | None) -> str:
    raw = Path(str(value or "upload.mp4")).name
    cleaned = "".join(ch for ch in raw if ch not in '<>:"/\\|?*').strip()
    return cleaned or "upload.mp4"


def _build_smart_edit_srt_cache_signature(project_name: str, payload: dict[str, Any], user_id: str = DEFAULT_USER_ID) -> str:
    input_video = _resolve_step3_video_path(project_name, user_id)
    stat = input_video.stat()
    reference_text = _resolve_smart_edit_reference_text(project_name, payload, user_id)
    signature_payload = {
        "version": 1,
        "input_video": str(input_video.resolve()),
        "input_size": stat.st_size,
        "input_mtime_ns": stat.st_mtime_ns,
        "reference_text": reference_text,
        "enable_silence_trim": bool(payload.get("enable_silence_trim", True)),
        "silence_threshold": _normalize_float_setting(payload.get("silence_threshold"), -40),
        "min_silence_duration": _normalize_float_setting(payload.get("min_silence_duration"), 0.5),
        "keep_silence": _normalize_float_setting(payload.get("keep_silence"), 0.3),
    }
    raw = json.dumps(signature_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _attach_smart_edit_srt_cache(project_name: str, payload: dict[str, Any], user_id: str = DEFAULT_USER_ID) -> None:
    try:
        cache_signature = _build_smart_edit_srt_cache_signature(project_name, payload, user_id)
    except Exception:
        return

    step4_state = (project_service.get_project(project_name, user_id).get("steps") or {}).get("step4_smart_edit") or {}
    candidates = [
        (
            step4_state.get("srt_cache_signature"),
            step4_state.get("srt_path"),
        ),
        (
            step4_state.get("manual_timeline_cache_signature"),
            step4_state.get("manual_timeline_srt_path"),
        ),
    ]
    for candidate_signature, candidate_path in candidates:
        if str(candidate_signature or "") != cache_signature:
            continue
        resolved_path = _existing_user_path(candidate_path, user_id, label="Cached smart-edit SRT")
        if resolved_path:
            payload["_cached_srt_path"] = resolved_path
            break
    payload["_srt_cache_signature"] = cache_signature


def _build_step4_processing_updates(*, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "smart_editing",
        "enable_silence_trim": bool(payload.get("enable_silence_trim", True)),
        "silence_threshold": float(payload.get("silence_threshold") or -40),
        "min_silence_duration": float(payload.get("min_silence_duration") or 0.5),
        "keep_silence": float(payload.get("keep_silence") or 0.3),
        "source_video_path": str(payload.get("source_video_path") or ""),
        "source_generated_at": payload.get("source_generated_at"),
        "enable_pip": bool(payload.get("enable_pip", False)),
        "library_name": str(payload.get("library_name") or ""),
        "platform": "deepseek",
        "pip_mode": str(payload.get("pip_mode") or "auto"),
        "deep_match": bool(payload.get("deep_match", False)),
        "manual_matches": list(payload.get("manual_matches") or []),
        "generated_video_url": "",
        "project_video_path": "",
        "srt_path": "",
        "trimmed_video_path": "",
        "pip_video_path": "",
        "pip_status": "disabled",
        "pip_error_message": "",
        "pip_matches_count": 0,
        "generated_duration": None,
        "generated_at": None,
        "processing_steps": [],
        "error_message": "",
        "manual_timeline_error": "",
    }


def _finalize_step4_project_state(project_name: str, request_payload: dict[str, Any], result: dict[str, Any], user_id: str) -> None:
    project_service.update_step(
        project_name,
        "step4_smart_edit",
        {
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": "",
            "generated_video_url": result.get("video_url", ""),
            "project_video_path": result.get("project_video_path", ""),
            "srt_path": str(result.get("srt_path") or ""),
            "srt_cache_signature": str(result.get("srt_cache_signature") or request_payload.get("_srt_cache_signature") or ""),
            "trimmed_video_path": str(result.get("trimmed_video_path") or ""),
            "pip_video_path": str(result.get("pip_video_path") or ""),
            "pip_status": str(result.get("pip_status") or "disabled"),
            "pip_error_message": str(result.get("pip_error_message") or ""),
            "pip_matches_count": int(result.get("pip_matches_count") or result.get("matches_count") or 0),
            "generated_duration": result.get("final_duration"),
            "generated_at": int(datetime.now().timestamp() * 1000),
            "processing_steps": list(result.get("processing_steps") or []),
            "error_message": "",
            "manual_timeline_error": "",
            "manual_timeline_source": (
                "asr"
                if str(request_payload.get("pip_mode") or "auto").strip().lower() == "manual"
                else ""
            ),
            "manual_timeline_task_id": "",
        },
        user_id,
    )


def _fail_step4_project_state(project_name: str, request_payload: dict[str, Any], task_id: str, error_message: str, user_id: str) -> None:
    project_service.update_step(
        project_name,
        "step4_smart_edit",
        {
            **request_payload,
            "completed": False,
            "status": "error",
            "task_id": task_id,
            "error_message": error_message,
        },
        user_id,
    )


def _merge_step4_manual_timeline_state(project_name: str, updates: dict[str, Any], user_id: str) -> None:
    project_service.update_step(project_name, "step4_smart_edit", updates, user_id)


def _clear_step4_manual_timeline_result_state() -> dict[str, Any]:
    return {
        "manual_timeline_segments": [],
        "manual_matches": [],
        "manual_timeline_srt_path": "",
        "manual_timeline_cache_signature": "",
        "manual_timeline_video_path": "",
        "manual_timeline_duration": None,
        "manual_timeline_generated_at": None,
    }


def _merge_step4_manual_project_material(project_name: str, material: dict[str, Any], user_id: str) -> None:
    material_id = str(material.get("id") or material.get("material_id") or "").strip()
    if not material_id:
        return
    step4_state = (project_service.get_project(project_name, user_id).get("steps") or {}).get("step4_smart_edit") or {}
    existing = step4_state.get("manual_project_materials")
    existing_items = existing if isinstance(existing, list) else []
    next_items = [material]
    for item in existing_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or item.get("material_id") or "").strip()
        if item_id and item_id == material_id:
            continue
        next_items.append(item)
    project_service.update_step(
        project_name,
        "step4_smart_edit",
        {
            "manual_project_materials": next_items,
        },
        user_id,
    )


def _run_smart_editing(
    project_name: str,
    payload: dict[str, Any],
    user_id: str,
    progress_callback=None,
) -> dict[str, Any]:
    _prepare_manual_pip_payload(
        payload,
        user_id,
        trust_server_resolved=True,
    )
    input_video = _resolve_step3_video_path(project_name, user_id)
    output_dir = project_service.get_output_dir(project_name, 3, user_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    step4_state = (project_service.get_project(project_name, user_id).get("steps") or {}).get("step4_smart_edit") or {}
    platform = "deepseek"
    model = _resolve_pip_match_model(platform, payload.get("model"), user_id)
    reference_text = _resolve_smart_edit_reference_text(project_name, payload, user_id)
    enable_pip = bool(payload.get("enable_pip", False))
    pip_mode = str(payload.get("pip_mode") or "auto")
    library_name = str(payload.get("library_name") or "")
    deep_match = bool(payload.get("deep_match", False))
    if enable_pip:
        print(
            f"[smart_editing][{project_name}] PIP config: "
            f"mode={pip_mode}, library={library_name or '-'}, "
            f"platform={platform}, model={model}, deep_match={deep_match}",
            flush=True,
        )

    result = video_editing_service.smart_editing(
        video_path=str(input_video),
        enable_silence_trim=bool(payload.get("enable_silence_trim", True)),
        silence_threshold=float(payload.get("silence_threshold") or -40),
        min_silence_duration=float(payload.get("min_silence_duration") or 0.5),
        keep_silence=float(payload.get("keep_silence") or 0.3),
        enable_pip=enable_pip,
        library_name=library_name or None,
        api_key=None,
        model=model,
        deep_match=deep_match,
        platform=platform,
        pip_mode=pip_mode,
        manual_matches=list(payload.get("manual_matches") or []),
        manual_timeline_srt_path=str(step4_state.get("manual_timeline_srt_path") or ""),
        cached_srt_path=str(payload.get("_cached_srt_path") or "") or None,
        user_id=user_id,
        reference_text=reference_text or None,
        output_dir=str(output_dir),
        progress_callback=progress_callback,
    )
    for step in list(result.get("processing_steps") or []):
        print(f"[smart_editing][{project_name}] {step}", flush=True)
    if not result.get("success"):
        raise RuntimeError(str(result.get("message") or "智能剪辑失败"))

    final_path = Path(str(result["output_path"]))
    if progress_callback:
        progress_callback(0.94, "剪辑处理完成，正在保存视频结果")
    project_service.upsert_project_file(
        project_name,
        "step4_smart_edit",
        "smart_edit_video",
        str(final_path),
        original_name=final_path.name,
        mime_type="video/mp4",
        size_bytes=final_path.stat().st_size if final_path.exists() else 0,
        metadata={
            "enable_silence_trim": bool(payload.get("enable_silence_trim", True)),
            "enable_pip": bool(payload.get("enable_pip", False)),
            "library_name": str(payload.get("library_name") or ""),
            "platform": "deepseek",
            "pip_mode": str(payload.get("pip_mode") or "auto"),
            "pip_status": str(result.get("pip_status") or "disabled"),
            "pip_error_message": str(result.get("pip_error_message") or ""),
            "pip_matches_count": int(result.get("pip_matches_count") or result.get("matches_count") or 0),
        },
        user_id=user_id,
    )
    return {
        "video_url": f"/api/video-editing/project-video/{project_name}/{final_path.name}",
        "project_video_path": str(final_path),
        "srt_path": str(result.get("srt_path") or ""),
        "trimmed_video_path": str(result.get("trimmed_video_path") or ""),
        "pip_video_path": str(result.get("pip_video_path") or ""),
        "final_duration": result.get("final_duration"),
        "silence_trim_applied": bool(result.get("silence_trim_applied", False)),
        "pip_applied": bool(result.get("pip_applied", False)),
        "pip_status": str(result.get("pip_status") or "disabled"),
        "pip_error_message": str(result.get("pip_error_message") or ""),
        "pip_matches_count": int(result.get("pip_matches_count") or result.get("matches_count") or 0),
        "processing_steps": list(result.get("processing_steps") or []),
        "srt_cache_signature": str(payload.get("_srt_cache_signature") or ""),
    }


def _run_prepare_manual_timeline(
    project_name: str,
    payload: dict[str, Any],
    user_id: str,
    progress_callback=None,
) -> dict[str, Any]:
    input_video = _resolve_step3_video_path(project_name, user_id)
    output_dir = project_service.get_output_dir(project_name, 3, user_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    reference_text = _resolve_smart_edit_reference_text(project_name, payload, user_id)

    result = video_editing_service.prepare_manual_timeline(
        video_path=str(input_video),
        enable_silence_trim=bool(payload.get("enable_silence_trim", True)),
        silence_threshold=float(payload.get("silence_threshold") or -40),
        min_silence_duration=float(payload.get("min_silence_duration") or 0.5),
        keep_silence=float(payload.get("keep_silence") or 0.3),
        output_dir=str(output_dir),
        reference_text=reference_text or None,
        progress_callback=progress_callback,
    )
    if not result.get("success"):
        raise RuntimeError(str(result.get("message") or "生成真实时间线失败"))

    return {
        "segments": list(result.get("segments") or []),
        "srt_path": str(result.get("srt_path") or ""),
        "timeline_video_path": str(result.get("timeline_video_path") or ""),
        "final_duration": result.get("final_duration"),
        "processing_steps": list(result.get("processing_steps") or []),
    }


def _get_cached_manual_timeline_result(project_name: str, cache_signature: str, user_id: str) -> dict[str, Any] | None:
    if not cache_signature:
        return None
    step4_state = (project_service.get_project(project_name, user_id).get("steps") or {}).get("step4_smart_edit") or {}
    if str(step4_state.get("manual_timeline_cache_signature") or "") != cache_signature:
        return None

    segments = list(step4_state.get("manual_timeline_segments") or [])
    srt_path = _existing_user_path(step4_state.get("manual_timeline_srt_path"), user_id, label="Manual timeline SRT")
    timeline_video_path = _existing_user_path(step4_state.get("manual_timeline_video_path"), user_id, label="Manual timeline video")
    if not segments or not srt_path:
        return None
    if step4_state.get("manual_timeline_video_path") and not timeline_video_path:
        return None

    return {
        "segments": segments,
        "srt_path": srt_path,
        "timeline_video_path": timeline_video_path,
        "final_duration": step4_state.get("manual_timeline_duration"),
        "processing_steps": ["复用已有手动画中画时间轴"],
    }


@register_task_handler("smart_editing", queue_name="gpu")
def _run_smart_editing_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    request_payload = _build_step4_processing_updates(task_id=task_id, payload=payload)
    try:
        task_log("准备剪辑", "正在准备视频和剪辑参数", progress=0.08, progress_visible=True)
        result = _run_smart_editing(
            project_name,
            payload,
            user_id,
            progress_callback=lambda progress, message: task_log(
                "智能剪辑",
                message,
                progress=progress,
                progress_visible=True,
            ),
        )
        _finalize_step4_project_state(project_name, request_payload, result, user_id)
        task_log("剪辑完成", "智能剪辑视频已生成", progress=0.98, progress_visible=True)
        return result
    except Exception as exc:
        _fail_step4_project_state(project_name, request_payload, task_id, str(exc), user_id)
        raise


@register_task_handler("smart_edit_manual_timeline", queue_name="gpu")
def _run_prepare_manual_timeline_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    signature = str(payload.get("signature") or "").strip()
    _merge_step4_manual_timeline_state(
        project_name,
        {
            **_clear_step4_manual_timeline_result_state(),
            "manual_timeline_task_id": task_id,
            "manual_timeline_source": "processing",
            "manual_timeline_error": "",
            "manual_timeline_signature": signature,
        },
        user_id,
    )
    try:
        task_log("准备时间线", "正在准备视频和时间线参数", progress=0.08, progress_visible=True)
        cache_signature = ""
        try:
            cache_signature = _build_smart_edit_srt_cache_signature(project_name, payload, user_id)
        except Exception:
            cache_signature = ""
        cached_result = _get_cached_manual_timeline_result(project_name, cache_signature, user_id)
        if cached_result:
            task_log("读取时间线", "已找到可复用的字幕时间线", progress=0.85, progress_visible=True)
            cached_result["signature"] = signature
            cached_result["cache_signature"] = cache_signature
            _merge_step4_manual_timeline_state(
                project_name,
                {
                    "manual_timeline_task_id": "",
                    "manual_timeline_source": "asr",
                    "manual_timeline_error": "",
                    "manual_timeline_signature": signature,
                    "manual_timeline_cache_signature": cache_signature,
                    "manual_timeline_generated_at": int(datetime.now().timestamp() * 1000),
                },
                user_id,
            )
            return cached_result

        result = _run_prepare_manual_timeline(
            project_name,
            payload,
            user_id,
            progress_callback=lambda progress, message: task_log(
                "时间线生成",
                message,
                progress=progress,
                progress_visible=True,
            ),
        )
        result["signature"] = signature
        result["cache_signature"] = cache_signature
        _merge_step4_manual_timeline_state(
            project_name,
            {
                "manual_timeline_task_id": "",
                "manual_timeline_source": "asr",
                "manual_timeline_error": "",
                "manual_timeline_signature": signature,
                "manual_timeline_segments": list(result.get("segments") or []),
                "manual_timeline_srt_path": str(result.get("srt_path") or ""),
                "manual_timeline_cache_signature": cache_signature,
                "manual_timeline_video_path": str(result.get("timeline_video_path") or ""),
                "manual_timeline_duration": result.get("final_duration"),
                "manual_timeline_generated_at": int(datetime.now().timestamp() * 1000),
            },
            user_id,
        )
        task_log("时间线完成", "自定义画中画时间线已生成", progress=0.98, progress_visible=True)
        return result
    except Exception as exc:
        _merge_step4_manual_timeline_state(
            project_name,
            {
                "manual_timeline_task_id": task_id,
                "manual_timeline_source": "error",
                "manual_timeline_error": str(exc),
            },
            user_id,
        )
        raise


def _save_manual_pip_material(project_name: str, source_path: str, original_name: str, user_id: str) -> dict[str, Any]:
    project_name = str(project_name or "").strip()
    if not project_name:
        raise ValueError("项目名不能为空")
    source = Path(source_path)
    if not source.exists() or source.stat().st_size <= 0:
        raise ValueError("上传文件不存在")

    material_id = f"mpip_{uuid.uuid4().hex[:12]}"
    filename = _safe_upload_filename(original_name or source.name)
    target_dir = project_service.get_output_dir(project_name, 3, user_id) / "manual_pip_materials" / material_id
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / filename
    shutil.copy2(source, dest_path)

    thumbnail_path = target_dir / f"{material_id}.png"
    try:
        video_editing_service.material_service._generate_thumbnail(str(dest_path), str(thumbnail_path))
    except Exception:
        pass

    return {
        "id": material_id,
        "material_id": material_id,
        "file_name": filename,
        "filename": filename,
        "title": filename,
        "file_path": str(dest_path),
        "thumbnail_path": str(thumbnail_path) if thumbnail_path.exists() else "",
        "video_url": f"/api/video-editing/manual-pip-material/{project_name}/{material_id}/file",
        "thumbnail_url": f"/api/video-editing/manual-pip-material/{project_name}/{material_id}/thumbnail" if thumbnail_path.exists() else "",
        "source": "project",
    }


@router.post("/trim-silence", response_model=SilenceTrimResponse)
async def trim_silence(request: Request, payload: SilenceTrimRequest):
    try:
        user_id = get_current_user_id(request)
        video_path = resolve_user_file_path(payload.video_path, user_id, label="Smart-edit source video")
        result = await run_in_threadpool(
            video_editing_service.trim_silence,
            str(video_path),
            payload.silence_threshold,
            payload.min_silence_duration,
            payload.keep_silence,
            None,
            user_id,
        )
        return SilenceTrimResponse(**result)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"剪气口处理失败: {str(exc)}") from exc


@router.post("/picture-in-picture", response_model=PictureInPictureResponse)
async def picture_in_picture(request: Request, payload: PictureInPictureRequest):
    try:
        user_id = get_current_user_id(request)
        video_path = resolve_user_file_path(payload.video_path, user_id, label="Picture-in-picture source video")
        model = _resolve_pip_match_model(payload.platform, payload.model, user_id)
        result = await run_in_threadpool(
            video_editing_service.apply_picture_in_picture,
            str(video_path),
            payload.library_name,
            payload.api_key,
            model,
            payload.deep_match,
            payload.platform,
            user_id,
        )
        return PictureInPictureResponse(**result)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"画中画处理失败: {str(exc)}") from exc


@router.post("/smart-editing", response_model=SmartEditingResponse)
async def smart_editing(request: Request, payload: SmartEditingRequest):
    try:
        user_id = get_current_user_id(request)
        video_path = resolve_user_file_path(payload.video_path, user_id, label="Smart-edit source video")
        request_payload = payload.model_dump()
        await run_in_threadpool(_prepare_manual_pip_payload, request_payload, user_id)
        model = _resolve_pip_match_model(payload.platform, payload.model, user_id)
        result = await run_in_threadpool(
            video_editing_service.smart_editing,
            video_path=str(video_path),
            enable_silence_trim=payload.enable_silence_trim,
            silence_threshold=payload.silence_threshold,
            min_silence_duration=payload.min_silence_duration,
            keep_silence=payload.keep_silence,
            enable_pip=payload.enable_pip,
            library_name=payload.library_name,
            api_key=payload.api_key,
            model=model,
            deep_match=payload.deep_match,
            platform=payload.platform,
            pip_mode=payload.pip_mode,
            manual_matches=list(request_payload.get("manual_matches") or []),
            user_id=user_id,
        )
        return SmartEditingResponse(**result)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"智能剪辑失败: {str(exc)}") from exc


@router.post("/smart-editing-task", response_model=TaskCreated, status_code=202)
async def smart_editing_task(request: Request, payload: SmartEditingTaskRequest):
    user_id = get_current_user_id(request)
    task_payload = payload.model_dump()
    task_payload["user_id"] = user_id
    await run_in_threadpool(_prepare_manual_pip_payload, task_payload, user_id)
    task_payload["reference_text"] = _resolve_smart_edit_reference_text(payload.project_name, task_payload, user_id)
    _attach_smart_edit_srt_cache(payload.project_name, task_payload, user_id)
    task_id = get_task_manager().submit(
        "smart_editing",
        _run_smart_editing_task,
        task_payload,
        task_context={
            "user_id": user_id,
            "project_name": payload.project_name,
            "step_key": "step4_smart_edit",
            "message": "正在执行智能剪辑",
        },
        pass_task_id=True,
    )
    project_service.update_step(
        payload.project_name,
        "step4_smart_edit",
        _build_step4_processing_updates(task_id=task_id, payload=task_payload),
        user_id,
    )
    return TaskCreated(task_id=task_id, status="pending", task_type="smart_editing")


@router.post("/manual-timeline-task", response_model=TaskCreated, status_code=202)
async def prepare_manual_timeline_task(request: Request, payload: SmartEditManualTimelineTaskRequest):
    user_id = get_current_user_id(request)
    task_payload = payload.model_dump()
    task_payload["user_id"] = user_id
    task_payload["reference_text"] = _resolve_smart_edit_reference_text(payload.project_name, task_payload, user_id)
    task_id = get_task_manager().submit(
        "smart_edit_manual_timeline",
        _run_prepare_manual_timeline_task,
        task_payload,
        task_context={
            "user_id": user_id,
            "project_name": payload.project_name,
            "step_key": "step4_smart_edit",
            "message": "正在生成自定义画中画时间线",
        },
        pass_task_id=True,
    )
    _merge_step4_manual_timeline_state(
        payload.project_name,
        {
            **_clear_step4_manual_timeline_result_state(),
            "manual_timeline_task_id": task_id,
            "manual_timeline_source": "processing",
            "manual_timeline_error": "",
            "manual_timeline_signature": str(payload.signature or "").strip(),
        },
        user_id,
    )
    return TaskCreated(task_id=task_id, status="pending", task_type="smart_edit_manual_timeline")


@router.post(
    "/reconcile-stale-task",
    response_model=SmartEditStaleTaskReconcileResponse,
)
async def reconcile_stale_smart_edit_task(
    request: Request,
    payload: SmartEditStaleTaskReconcileRequest,
):
    user_id = get_current_user_id(request)
    task_id = str(payload.task_id or "").strip()
    if not task_id:
        raise HTTPException(status_code=422, detail="task_id 不能为空")

    project = await run_in_threadpool(
        project_service.get_existing_project,
        payload.project_name,
        user_id,
    )
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")

    error_message = str(payload.error_message or "").strip()
    if payload.task_kind == "smart_editing":
        expected_fields = {
            "task_id": task_id,
            "status": "processing",
        }
        updates = {
            "completed": False,
            "status": "error",
            "task_id": "",
            "error_message": error_message or "智能剪辑任务已失效，请重新生成",
        }
    else:
        expected_fields = {
            "manual_timeline_task_id": task_id,
            "manual_timeline_source": "processing",
        }
        updates = {
            "manual_timeline_task_id": "",
            "manual_timeline_source": "error",
            "manual_timeline_error": error_message or "时间线生成任务已失效，请重试",
        }

    reconciled, project = await run_in_threadpool(
        project_service.compare_and_update_step,
        payload.project_name,
        "step4_smart_edit",
        expected_fields=expected_fields,
        updates=updates,
        user_id=user_id,
        reconcile_task_id=task_id,
        allowed_existing_task_statuses=("failed", "cancelled"),
        allow_missing_reconcile_task=True,
    )
    return SmartEditStaleTaskReconcileResponse(
        reconciled=reconciled,
        project=project,
    )


@router.post("/manual-pip-material/upload")
async def upload_manual_pip_material(
    project_name: str,
    request: Request,
    file: UploadFile = File(...),
):
    ensure_content_length_within(request, PIP_MATERIAL_UPLOAD_MAX_BYTES, label="PIP material")
    user_id = get_current_user_id(request)
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:manual-pip-upload")
    temp_path: Path | None = None
    try:
        temp_dir = get_data_dir() / "temp_uploads" / "manual_pip"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_path = temp_dir / f"{uuid.uuid4().hex}_{_safe_upload_filename(file.filename)}"
        await run_in_threadpool(copy_upload_to_path, file, temp_path, PIP_MATERIAL_UPLOAD_MAX_BYTES, label="PIP material")
        await run_in_threadpool(
            get_content_safety_service().assert_media_allowed,
            temp_path,
            user_id=user_id,
            source_type="manual_pip_material_upload",
            source_id=project_name,
            display_name=file.filename or temp_path.name,
        )
        material = await run_in_threadpool(
            _save_manual_pip_material,
            project_name,
            str(temp_path),
            file.filename or temp_path.name,
            user_id,
        )
        await run_in_threadpool(_merge_step4_manual_project_material, project_name, material, user_id)
        return {"success": True, "message": "上传成功", "material": material}
    except ContentSafetyViolation as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"上传手动画中画素材失败: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass


@router.get("/manual-pip-material/{project_name}/{material_id}/{kind}")
async def get_manual_pip_material(project_name: str, material_id: str, kind: str, request: Request):
    if kind not in {"file", "thumbnail"}:
        raise HTTPException(status_code=404, detail="素材类型不存在")
    safe_material_id = Path(material_id).name
    if safe_material_id != material_id:
        raise HTTPException(status_code=400, detail="Invalid material id")
    material_dir = project_service.get_output_dir(project_name, 3, get_current_user_id(request)) / "manual_pip_materials" / safe_material_id
    if not material_dir.exists():
        raise HTTPException(status_code=404, detail="素材不存在")
    if kind == "thumbnail":
        path = material_dir / f"{safe_material_id}.png"
    else:
        candidates = [item for item in material_dir.iterdir() if item.is_file() and item.suffix.lower() != ".png"]
        path = candidates[0] if candidates else material_dir / ""
    if not path.exists() or path.stat().st_size <= 0:
        raise HTTPException(status_code=404, detail="素材文件不存在")
    return cacheable_file_response(request, path)


@router.get("/project-video/{project_name}/{filename}")
async def get_project_video(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    path = project_service.get_output_dir(project_name, 3, get_current_user_id(request)) / safe_filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="智能剪辑结果不存在")
    return cacheable_file_response(request, path, media_type="video/mp4", filename=safe_filename)
