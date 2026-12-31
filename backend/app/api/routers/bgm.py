from __future__ import annotations

import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.api.deps import (
    get_current_user_id,
    get_project_service,
    get_task_manager,
    require_admin_user,
    save_upload,
    resolve_user_file_path,
    try_resolve_user_file_path,
)
from app.api.media_response import cacheable_file_response
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.api.upload_limits import BGM_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.api.schemas.bgm import (
    AddBgmRequest,
    AddBgmResponse,
    BgmItem,
    BgmLibraryListResponse,
    BgmListResponse,
    CreateBgmLibraryRequest,
    DeleteBgmResponse,
    GenerateBgmTaskRequest,
    RandomBgmResponse,
    SaveBgmLibraryResponse,
    UpdateBgmLibraryRequest,
    UploadBgmResponse,
)
from app.api.schemas.task import TaskCreated
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.bgm_service import BgmService

router = APIRouter()
project_service = get_project_service()


def get_bgm_service() -> BgmService:
    return BgmService()


@register_task_handler("bgm_library_process_audio", queue_name="cpu")
def _run_process_bgm_library_audio_task(saved_path: str, filename: str, *, user_id: str = DEFAULT_USER_ID) -> dict[str, Any]:
    task_log("准备音乐", "正在检查上传的背景音乐", progress=0.10, progress_visible=True)
    task_log("处理音乐", "正在整理背景音乐音频", progress=0.45, progress_visible=True)
    result = get_bgm_service().prepare_bgm_audio(saved_path, filename, user_id=user_id)
    task_log("音乐就绪", "背景音乐已处理，可以继续保存", progress=0.95, progress_visible=True)
    return result


def _resolve_step3_video_path(project_name: str, user_id: str) -> Path:
    resolved = project_service.resolve_metahuman_video_path(project_name, user_id)
    if resolved:
        candidate = try_resolve_user_file_path(resolved, user_id, label="Step 3 video")
        if candidate is not None:
            return candidate
    raise FileNotFoundError("请先完成生成口播，当前项目还没有可用的视频结果。")


def _resolve_step4_video_path(project_name: str, user_id: str) -> Path | None:
    project = project_service.get_project(project_name, user_id)
    step = (project.get("steps") or {}).get("step4_smart_edit") or {}
    if bool(step.get("skip_smart_edit")):
        return None
    raw_path = str(step.get("project_video_path") or "").strip()
    if raw_path:
        candidate = try_resolve_user_file_path(raw_path, user_id, label="Step 4 video")
        if candidate is not None:
            return candidate

    output_dir = project_service.get_output_dir(project_name, 3, user_id)
    candidate = output_dir / "smart_edit_video.mp4"
    if candidate.exists():
        return candidate

    matches = sorted(output_dir.glob("*.mp4"))
    if matches:
        return matches[0]
    return None


def _resolve_step5_video_path(project_name: str, user_id: str) -> Path | None:
    project = project_service.get_project(project_name, user_id)
    step = (project.get("steps") or {}).get("step5_subtitle") or {}
    if bool(step.get("skip_subtitle")):
        return None
    raw_path = str(step.get("project_video_path") or "").strip()
    if raw_path:
        candidate = try_resolve_user_file_path(raw_path, user_id, label="Step 5 video")
        if candidate is not None:
            return candidate

    output_dir = project_service.get_output_dir(project_name, 4, user_id)
    candidate = output_dir / "subtitled_video.mp4"
    if candidate.exists():
        return candidate

    matches = sorted(output_dir.glob("*.mp4"))
    if matches:
        return matches[0]
    return None


def _resolve_bgm_source(project_name: str, explicit_video_path: str | None = None, user_id: str = DEFAULT_USER_ID) -> dict[str, str]:
    explicit = str(explicit_video_path or "").strip()
    if explicit:
        candidate = try_resolve_user_file_path(explicit, user_id, label="BGM source video")
        if candidate is not None:
            return {
                "video_path": str(candidate),
                "video_label": "指定视频",
            }

    subtitle_video = _resolve_step5_video_path(project_name, user_id)
    if subtitle_video is not None:
        return {
            "video_path": str(subtitle_video),
            "video_label": "字幕结果视频",
        }

    smart_edit_video = _resolve_step4_video_path(project_name, user_id)
    if smart_edit_video is not None:
        return {
            "video_path": str(smart_edit_video),
            "video_label": "智能剪辑结果",
        }

    original_video = _resolve_step3_video_path(project_name, user_id)
    return {
        "video_path": str(original_video),
        "video_label": "原始口播视频",
    }


def _parse_bgm_volume(payload: dict[str, Any], default: float = 0.3) -> float:
    raw = payload.get("bgm_volume")
    if raw is None or raw == "":
        return default
    return float(raw)


def _parse_source_generated_at(payload: dict[str, Any]) -> int | None:
    raw = payload.get("source_generated_at")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return None


def _build_step6_bgm_processing_updates(*, task_id: str, payload: dict[str, Any], source_info: dict[str, str]) -> dict[str, Any]:
    return {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "bgm_generate",
        "skip_bgm": False,
        "source_video_path": str(source_info.get("video_path") or ""),
        "source_video_label": str(source_info.get("video_label") or ""),
        "source_generated_at": _parse_source_generated_at(payload),
        "bgm_library_entry_id": str(payload.get("bgm_library_entry_id") or ""),
        "bgm_name": str(payload.get("bgm_name") or ""),
        "bgm_audio_path": str(payload.get("bgm_audio_path") or ""),
        "random_bgm": bool(payload.get("random_bgm", True)),
        "original_volume": 1.0,
        "bgm_volume": _parse_bgm_volume(payload),
        "generated_video_url": "",
        "project_video_path": "",
        "generated_at": None,
        "error_message": "",
    }


def _finalize_step6_bgm_state(project_name: str, request_payload: dict[str, Any], result: dict[str, Any], user_id: str) -> None:
    project_service.update_step(
        project_name,
        "step6_bgm",
        {
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": "",
            "generated_video_url": result.get("video_url", ""),
            "project_video_path": result.get("project_video_path", ""),
            "source_video_path": result.get("source_video_path", request_payload.get("source_video_path", "")),
            "source_video_label": result.get("source_video_label", request_payload.get("source_video_label", "")),
            "source_generated_at": (
                result.get("source_generated_at")
                if result.get("source_generated_at") is not None
                else request_payload.get("source_generated_at")
            ),
            "bgm_library_entry_id": result.get("bgm_library_entry_id", request_payload.get("bgm_library_entry_id", "")),
            "bgm_name": result.get("bgm_name", request_payload.get("bgm_name", "")),
            "bgm_audio_path": result.get("bgm_audio_path", request_payload.get("bgm_audio_path", "")),
            "generated_at": int(datetime.now().timestamp() * 1000),
            "error_message": "",
        },
        user_id,
    )


def _fail_step6_bgm_state(project_name: str, request_payload: dict[str, Any], task_id: str, error_message: str, user_id: str) -> None:
    project_service.update_step(
        project_name,
        "step6_bgm",
        {
            **request_payload,
            "completed": False,
            "status": "error",
            "task_id": task_id,
            "error_message": error_message,
        },
        user_id,
    )


@register_task_handler("bgm_generate", queue_name="cpu")
def _run_generate_bgm_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    if not project_name:
        raise ValueError("project_name 不能为空")

    task_log("准备音乐", "正在准备视频和背景音乐设置", progress=0.08, progress_visible=True)
    user_id = normalize_user_id(payload.get("user_id"))
    svc = get_bgm_service()
    source_info = _resolve_bgm_source(project_name, str(payload.get("video_path") or "").strip() or None, user_id)
    request_payload = _build_step6_bgm_processing_updates(task_id=task_id, payload=payload, source_info=source_info)

    try:
        bgm_entry_id = ""
        bgm_name = ""
        bgm_audio_path = ""

        if bool(payload.get("random_bgm", True)):
            task_log("选择音乐", "正在从音乐库选择背景音乐", progress=0.20, progress_visible=True)
            random_result = svc.get_random_bgm(user_id)
            bgm_info = random_result.get("bgm") if isinstance(random_result, dict) else None
            if not random_result.get("success") or not isinstance(bgm_info, dict):
                raise ValueError(str(random_result.get("message") or "背景音乐库为空，请先在声音中心添加背景音乐。"))
            bgm_entry_id = str(bgm_info.get("id") or "")
            bgm_name = str(bgm_info.get("name") or "")
            if not bgm_entry_id:
                raise ValueError("随机背景音乐缺少条目 ID")
            bgm_audio_path = svc.get_audio_path(bgm_entry_id, user_id)
        else:
            task_log("选择音乐", "正在读取所选背景音乐", progress=0.20, progress_visible=True)
            bgm_entry_id = str(payload.get("bgm_library_entry_id") or "").strip()
            if not bgm_entry_id:
                raise ValueError("请选择一首背景音乐")
            entry = svc.get_entry(bgm_entry_id, user_id)
            if not entry:
                raise FileNotFoundError("所选背景音乐不存在，请重新选择")
            bgm_name = str(entry.get("name") or "")
            bgm_audio_path = svc.get_audio_path(bgm_entry_id, user_id)

        request_payload["bgm_library_entry_id"] = bgm_entry_id
        request_payload["bgm_name"] = bgm_name
        request_payload["bgm_audio_path"] = bgm_audio_path

        output_dir = project_service.get_output_dir(project_name, 5, user_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / "bgm_video.mp4"

        bgm_volume = _parse_bgm_volume(payload)
        task_log("合成音乐", "正在把背景音乐合成到视频", progress=0.35, progress_visible=True)
        result = svc.add_bgm(
            video_path=source_info["video_path"],
            bgm_path=bgm_audio_path,
            random_bgm=False,
            volume=bgm_volume,
            original_volume=1.0,
            fade_in=float(payload.get("fade_in") or 0.0),
            fade_out=float(payload.get("fade_out") or 0.0),
            output_path=str(output_path),
            user_id=user_id,
        )
        if not result.get("success"):
            raise RuntimeError(str(result.get("message") or "添加背景音乐失败"))

        task_log("保存视频", "背景音乐合成完成，正在保存视频", progress=0.90, progress_visible=True)
        project_service.upsert_project_file(
            project_name,
            "step6_bgm",
            "bgm_video",
            str(output_path),
            original_name=output_path.name,
            mime_type="video/mp4",
            size_bytes=output_path.stat().st_size if output_path.exists() else 0,
            metadata={
                "source_video_path": source_info["video_path"],
                "source_video_label": source_info["video_label"],
                "source_generated_at": request_payload.get("source_generated_at"),
                "bgm_library_entry_id": bgm_entry_id,
                "bgm_name": bgm_name,
                "random_bgm": bool(payload.get("random_bgm", True)),
                "original_volume": 1.0,
                "bgm_volume": bgm_volume,
            },
            user_id=user_id,
        )

        task_result = {
            "video_url": f"/api/bgm/project-video/{project_name}/{output_path.name}",
            "project_video_path": str(output_path),
            "source_video_path": source_info["video_path"],
            "source_video_label": source_info["video_label"],
            "source_generated_at": request_payload.get("source_generated_at"),
            "bgm_library_entry_id": bgm_entry_id,
            "bgm_name": bgm_name,
            "bgm_audio_path": bgm_audio_path,
        }
        _finalize_step6_bgm_state(project_name, request_payload, task_result, user_id)
        task_log("音乐完成", "背景音乐视频已生成", progress=0.98, progress_visible=True)
        return task_result
    except Exception as exc:
        _fail_step6_bgm_state(project_name, request_payload, task_id, str(exc), user_id)
        raise


def _ensure_supported_audio(file_name: str) -> None:
    file_ext = Path(file_name or "").suffix.lower()
    allowed_exts = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
    if file_ext not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件格式: {file_ext}。支持格式: {', '.join(sorted(allowed_exts))}",
        )


@router.post("/bgm/add", response_model=AddBgmResponse)
def add_bgm(req: AddBgmRequest, request: Request):
    svc = get_bgm_service()
    user_id = get_current_user_id(request)
    video_path = resolve_user_file_path(req.video_path, user_id, label="BGM source video")
    bgm_path = None
    if req.bgm_path:
        bgm_path = resolve_user_file_path(req.bgm_path, user_id, label="BGM audio")
    result = svc.add_bgm(
        video_path=str(video_path),
        bgm_path=str(bgm_path) if bgm_path is not None else None,
        random_bgm=req.random_bgm,
        volume=req.volume,
        original_volume=req.original_volume,
        fade_in=req.fade_in,
        fade_out=req.fade_out,
        user_id=user_id,
    )
    return AddBgmResponse(**result)


@router.get("/bgm", response_model=BgmListResponse)
def list_bgm(request: Request):
    user_id = get_current_user_id(request)
    svc = get_bgm_service()
    bgm_list = svc.list_bgm(user_id)
    return BgmListResponse(bgm_list=[BgmItem(**item) for item in bgm_list])


@router.post("/bgm/upload", response_model=UploadBgmResponse)
async def upload_bgm(request: Request, file: UploadFile = File(..., description="BGM 音频文件")):
    ensure_content_length_within(request, BGM_UPLOAD_MAX_BYTES, label="BGM upload")
    _ensure_supported_audio(file.filename or "")
    user_id = get_current_user_id(request)
    svc = get_bgm_service()

    temp_dir = svc.data_dir / "temp" / "bgm_uploads"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4().hex}_{Path(file.filename or 'bgm-upload').name}"

    try:
        copy_upload_to_path(file, temp_path, BGM_UPLOAD_MAX_BYTES, label="BGM upload")

        result = svc.save_bgm(
            str(temp_path),
            name=Path(file.filename or temp_path.name).stem,
            user_id=user_id,
        )
        return UploadBgmResponse(
            success=bool(result.get("success")),
            message=str(result.get("message") or ""),
            path=result.get("path"),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"上传失败: {str(exc)}") from exc
    finally:
        if temp_path.exists():
            temp_path.unlink()


@router.delete("/bgm/{filename}", response_model=DeleteBgmResponse)
def delete_bgm(filename: str, request: Request):
    svc = get_bgm_service()
    result = svc.delete_bgm(filename, get_current_user_id(request))
    if not result["success"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return DeleteBgmResponse(**result)


@router.get("/bgm/random", response_model=RandomBgmResponse)
def get_random_bgm(request: Request):
    svc = get_bgm_service()
    result = svc.get_random_bgm(get_current_user_id(request))
    return RandomBgmResponse(**result)


@router.get("/bgm/debug")
def debug_bgm(request: Request):
    require_admin_user(request)
    try:
        svc = get_bgm_service()
        mixer = svc._get_mixer()
        return {
            "cwd": str(Path.cwd()),
            "ffmpeg_path": mixer.ffmpeg_path,
            "ffmpeg_exists": Path(mixer.ffmpeg_path).exists(),
            "bgm_dir": str(svc.bgm_dir),
            "bgm_dir_exists": svc.bgm_dir.exists(),
        }
    except Exception as exc:
        import traceback

        return {"error": str(exc), "traceback": traceback.format_exc()}


@router.get("/api/bgm-library", response_model=BgmLibraryListResponse)
async def list_bgm_library_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        return BgmLibraryListResponse(items=get_bgm_service().list_entries(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取 BGM 库失败: {str(exc)}") from exc


@router.post("/api/bgm-library/process-audio", response_model=TaskCreated, status_code=202)
async def process_bgm_library_audio(request: Request, file: UploadFile = File(..., description="BGM 音频文件")):
    ensure_content_length_within(request, BGM_UPLOAD_MAX_BYTES, label="BGM upload")
    _ensure_supported_audio(file.filename or "")
    user_id = get_current_user_id(request)
    saved_path = await save_upload(file, BGM_UPLOAD_MAX_BYTES, "BGM upload", user_id)
    try:
        task_id = get_task_manager().submit(
            "bgm_library_process_audio",
            _run_process_bgm_library_audio_task,
            saved_path,
            file.filename or "",
            user_id=user_id,
            task_context={
                "user_id": user_id,
                "message": "正在处理 BGM 音频",
            },
        )
    except Exception:
        with suppress(OSError):
            Path(saved_path).unlink(missing_ok=True)
        raise
    return JSONResponse(
        status_code=202,
        content=TaskCreated(task_id=task_id, status="pending").model_dump(),
    )


@router.post("/api/bgm-library", response_model=SaveBgmLibraryResponse)
async def create_bgm_library_entry(request: CreateBgmLibraryRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        item = get_bgm_service().create_entry(
            name=request.name,
            description=request.description,
            temp_audio_id=request.tempAudioId,
            user_id=user_id,
        )
        return SaveBgmLibraryResponse(success=True, message="BGM 已保存到背景音乐库", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存 BGM 失败: {str(exc)}") from exc


@router.post("/api/bgm-library/upload", response_model=SaveBgmLibraryResponse)
async def upload_bgm_library_entry(
    request: Request,
    file: UploadFile = File(..., description="BGM 音频文件"),
    name: str = Form("", description="BGM 命名"),
    description: str = Form("", description="补充说明"),
):
    ensure_content_length_within(request, BGM_UPLOAD_MAX_BYTES, label="BGM upload")
    _ensure_supported_audio(file.filename or "")
    user_id = get_current_user_id(request)
    svc = get_bgm_service()

    temp_dir = svc.data_dir / "temp" / "bgm_uploads"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4().hex}_{Path(file.filename or 'bgm-library-upload').name}"

    try:
        copy_upload_to_path(file, temp_path, BGM_UPLOAD_MAX_BYTES, label="BGM upload")

        result = svc.save_bgm(
            str(temp_path),
            name=str(name or "").strip() or Path(file.filename or temp_path.name).stem,
            description=description,
            user_id=user_id,
        )
        if not result.get("success") or not result.get("item"):
            raise HTTPException(status_code=400, detail=str(result.get("message") or "保存 BGM 失败"))
        return SaveBgmLibraryResponse(
            success=True,
            message=str(result.get("message") or "BGM 已加入音乐库"),
            item=result["item"],
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"上传 BGM 失败: {str(exc)}") from exc
    finally:
        if temp_path.exists():
            temp_path.unlink()


@router.put("/api/bgm-library/{entry_id}", response_model=SaveBgmLibraryResponse)
async def update_bgm_library_entry(entry_id: str, request: UpdateBgmLibraryRequest, raw_request: Request):
    try:
        item = get_bgm_service().update_entry(
            entry_id,
            name=request.name,
            description=request.description,
            user_id=get_current_user_id(raw_request),
        )
        return SaveBgmLibraryResponse(success=True, message="BGM 信息已更新", item=item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"更新 BGM 失败: {str(exc)}") from exc


@router.delete("/api/bgm-library/clear", response_model=DeleteBgmResponse)
async def clear_bgm_library_entries(request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, _ = await run_in_threadpool(get_bgm_service().clear_all_entries, user_id)
        if not success:
            raise HTTPException(status_code=500, detail=message)
        return DeleteBgmResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"清空背景音乐库失败: {str(exc)}") from exc


@router.delete("/api/bgm-library/{entry_id}", response_model=DeleteBgmResponse)
async def delete_bgm_library_entry(entry_id: str, request: Request):
    try:
        success, message = get_bgm_service().delete_entry(entry_id, get_current_user_id(request))
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteBgmResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"删除 BGM 失败: {str(exc)}") from exc


@router.get("/api/bgm-library/audio/{entry_id}")
async def get_bgm_library_audio(entry_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = get_bgm_service().get_audio_path(entry_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=get_bgm_service().guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取 BGM 音频失败: {str(exc)}") from exc


@router.get("/api/bgm-library/temp-audio/{temp_audio_id}")
async def get_temp_bgm_library_audio(temp_audio_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        audio_path = get_bgm_service().get_temp_audio_path(temp_audio_id, user_id)
        return cacheable_file_response(request, audio_path, media_type=get_bgm_service().guess_mime_type(audio_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取临时 BGM 音频失败: {str(exc)}") from exc


@router.delete("/api/bgm-library/temp-audio/{temp_audio_id}", response_model=DeleteBgmResponse)
async def discard_temp_bgm_library_audio(temp_audio_id: str, request: Request):
    user_id = get_current_user_id(request)
    await run_in_threadpool(get_bgm_service().discard_temp_audio, temp_audio_id, user_id)
    return DeleteBgmResponse(success=True, message="临时 BGM 音频已清理")


@router.post("/api/bgm/task", response_model=TaskCreated, status_code=202)
async def generate_bgm_task(request: Request, payload: GenerateBgmTaskRequest):
    user_id = get_current_user_id(request)
    task_payload = payload.model_dump()
    task_payload["user_id"] = user_id

    try:
        source_info = _resolve_bgm_source(payload.project_name, payload.video_path, user_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    reserved_task_id = uuid.uuid4().hex[:12]
    processing_updates = _build_step6_bgm_processing_updates(
        task_id=reserved_task_id,
        payload=task_payload,
        source_info=source_info,
    )
    project_service.update_step(
        payload.project_name,
        "step6_bgm",
        processing_updates,
        user_id,
    )
    try:
        task_id = get_task_manager().submit(
            "bgm_generate",
            _run_generate_bgm_task,
            task_payload,
            task_context={
                "user_id": user_id,
                "project_name": payload.project_name,
                "step_key": "step6_bgm",
                "message": "正在添加背景音乐",
            },
            pass_task_id=True,
            task_id_override=reserved_task_id,
        )
    except Exception as exc:
        with suppress(Exception):
            project_service.update_step(
                payload.project_name,
                "step6_bgm",
                {
                    **processing_updates,
                    "completed": False,
                    "status": "error",
                    "task_id": "",
                    "error_message": str(exc),
                },
                user_id,
            )
        raise

    return TaskCreated(
        task_id=task_id,
        status="pending",
        task_type="bgm_generate",
        project_name=payload.project_name,
        step_key="step6_bgm",
    )


@router.get("/api/bgm/project-video/{project_name}/{filename}")
async def get_bgm_project_video(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    output_dir = project_service.get_output_dir(project_name, 5, get_current_user_id(request))
    video_path = output_dir / safe_filename
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="BGM 结果视频不存在")
    return cacheable_file_response(request, video_path, media_type="video/mp4", filename=safe_filename)
