"""
素材库管理API路由
"""
import uuid
import hashlib
import re
import time

from fastapi import APIRouter, HTTPException, UploadFile, File, Request
from fastapi.concurrency import run_in_threadpool
from app.api.deps import get_current_user_id, get_task_manager
from app.api.media_response import cacheable_file_response
from app.api.task_manager import task_log
from app.api.task_registry import register_task_handler
from app.api.upload_limits import PIP_MATERIAL_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.api.schemas.task import TaskCreated
from app.api.schemas.material import (
    CreateLibraryRequest,
    CreateLibraryResponse,
    LibraryListResponse,
    UploadMaterialRequest,
    UploadMaterialResponse,
    MaterialUploadErrorResponse,
    AnalyzeMaterialRequest,
    AnalyzeMaterialResponse,
    MaterialListRequest,
    MaterialListResponse,
    DeleteMaterialRequest,
    DeleteMaterialResponse,
    SearchMaterialRequest,
    SearchMaterialResponse
)
from app.core.user_context import normalize_user_id
from app.services.content_safety_service import ContentSafetyViolation, get_content_safety_service
from app.services.material_service import (
    MATERIAL_LIBRARY_MAX_ASSETS,
    MATERIAL_MAX_DURATION_SECONDS,
    MaterialService,
    MaterialUploadConstraintError,
    build_material_library_limits,
)
from pathlib import Path

router = APIRouter(prefix="/materials", tags=["materials"])

# 创建服务实例
material_service = MaterialService()


def _safe_user_temp_segment(user_id: str | None) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or "default_user"
    if safe == resolved:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


@router.get("/libraries", response_model=LibraryListResponse)
async def list_libraries(request: Request):
    """
    获取所有素材库列表
    """
    try:
        libraries = material_service.get_library_list(get_current_user_id(request))
        return LibraryListResponse(libraries=libraries)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取素材库列表失败: {str(e)}")


@router.post("/libraries", response_model=CreateLibraryResponse)
async def create_library(request: CreateLibraryRequest, raw_request: Request):
    """
    创建新的素材库

    - **name**: 素材库名称（不能包含特殊字符）
    """
    try:
        success, message = material_service.create_library(request.name, get_current_user_id(raw_request))
        return CreateLibraryResponse(success=success, message=message)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建素材库失败: {str(e)}")


@router.delete("/libraries/{library_name}", response_model=DeleteMaterialResponse)
async def delete_library(library_name: str, request: Request):
    """
    删除素材库

    - **library_name**: 素材库名称
    """
    try:
        success, message = material_service.delete_library(library_name, get_current_user_id(request))
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteMaterialResponse(success=success, message=message)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除素材库失败: {str(e)}")


@router.post("/libraries/{library_name}/clear", response_model=DeleteMaterialResponse)
async def clear_library(library_name: str, request: Request):
    """
    清空指定素材库内的全部素材（保留素材库本身）
    """
    try:
        success, message = material_service.clear_library(library_name, get_current_user_id(request))
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteMaterialResponse(success=success, message=message)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空素材库失败: {str(e)}")


@router.post(
    "/upload",
    response_model=UploadMaterialResponse,
    responses={
        404: {"model": MaterialUploadErrorResponse},
        409: {"model": MaterialUploadErrorResponse},
        413: {"model": MaterialUploadErrorResponse},
        422: {"model": MaterialUploadErrorResponse},
    },
)
async def upload_material(
    library_name: str,
    request: Request,
    file: UploadFile = File(...),
):
    """
    上传素材到素材库

    - **library_name**: 素材库名称
    - **file**: 视频文件
    """
    temp_file: Path | None = None
    try:
        ensure_content_length_within(request, PIP_MATERIAL_UPLOAD_MAX_BYTES, label="Material upload")
        user_id = get_current_user_id(request)
        # 保存上传的文件到临时目录
        temp_dir = material_service.data_dir / "temp_uploads" / "materials" / _safe_user_temp_segment(user_id)
        temp_dir.mkdir(parents=True, exist_ok=True)

        temp_file = temp_dir / f"{uuid.uuid4().hex}_{Path(file.filename or 'material-upload').name}"
        await run_in_threadpool(copy_upload_to_path, file, temp_file, PIP_MATERIAL_UPLOAD_MAX_BYTES, label="Material upload")

        # Reject full libraries, unreadable media and videos over 10 seconds
        # before running the more expensive content-safety scan. The service
        # repeats these checks during persistence, including a transactional
        # capacity check, so this early pass cannot weaken concurrency safety.
        await run_in_threadpool(
            material_service.validate_material_upload_constraints,
            str(temp_file),
            library_name,
            user_id,
        )

        await run_in_threadpool(
            get_content_safety_service().assert_media_allowed,
            temp_file,
            user_id=user_id,
            source_type="pip_material_library_upload",
            source_id=library_name,
            display_name=file.filename or temp_file.name,
        )

        # 上传到素材库
        material, message = await run_in_threadpool(
            material_service.upload_material,
            str(temp_file),
            library_name,
            user_id,
        )

        # 清理临时文件
        if temp_file is not None:
            temp_file.unlink(missing_ok=True)

        if material is None:
            raise HTTPException(status_code=400, detail=message)

        return UploadMaterialResponse(
            success=True,
            message=message,
            material=material
        )

    except MaterialUploadConstraintError as e:
        raise HTTPException(status_code=e.status_code, detail=e.to_detail()) from e
    except ContentSafetyViolation as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException as e:
        if e.status_code == 413:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "material_file_size_exceeded",
                    "message": str(e.detail or "素材文件过大。"),
                    "resource": "pip_material",
                    "libraryName": str(library_name or "").strip(),
                    "maxCount": MATERIAL_LIBRARY_MAX_ASSETS,
                    "maxDurationSeconds": MATERIAL_MAX_DURATION_SECONDS,
                    "maxFileBytes": PIP_MATERIAL_UPLOAD_MAX_BYTES,
                },
            ) from e
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"上传素材失败: {str(e)}")


    finally:
        if temp_file is not None:
            temp_file.unlink(missing_ok=True)


@router.get("/{library_name}", response_model=MaterialListResponse)
async def list_materials(library_name: str, request: Request):
    """
    获取素材库中的所有素材

    - **library_name**: 素材库名称
    """
    try:
        user_id = get_current_user_id(request)
        materials, stats = material_service.get_materials_with_stats(library_name, user_id)
        return MaterialListResponse(
            materials=materials,
            stats=stats,
            limits=build_material_library_limits(
                stats.get("total", len(materials)),
                max_file_bytes=PIP_MATERIAL_UPLOAD_MAX_BYTES,
            ),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取素材列表失败: {str(e)}")


@router.get("/{library_name}/{material_id}/thumbnail")
async def get_material_thumbnail(library_name: str, material_id: str, request: Request):
    path = material_service.get_material_file_path(
        library_name,
        material_id,
        kind="thumbnail",
        user_id=get_current_user_id(request),
    )
    if not path:
        raise HTTPException(status_code=404, detail="缩略图不存在")
    return cacheable_file_response(request, path)


@router.get("/{library_name}/{material_id}/file")
async def get_material_file(library_name: str, material_id: str, request: Request):
    path = material_service.get_material_file_path(
        library_name,
        material_id,
        kind="file",
        user_id=get_current_user_id(request),
    )
    if not path:
        raise HTTPException(status_code=404, detail="素材文件不存在")
    return cacheable_file_response(request, path)


@router.post("/analyze", response_model=AnalyzeMaterialResponse)
async def analyze_material(request: AnalyzeMaterialRequest, raw_request: Request):
    """
    使用Vision模型分析素材

    - **library_name**: 素材库名称
    - **material_id**: 素材ID
    - **api_key**: API密钥（可选，不传则使用配置文件中的密钥）
    - **model**: 模型名称（可选）
    """
    try:
        from app.settings import settings

        # 使用配置文件中的平台设置
        platform = "youyun"

        # 如果没有传入API密钥，使用空字符串（service层会自动使用配置文件中的）
        api_key = request.api_key if request.api_key else ""

        success, message = await run_in_threadpool(
            material_service.analyze_material,
            request.library_name,
            request.material_id,
            api_key,
            request.model,
            platform,
            get_current_user_id(raw_request),
        )

        if not success:
            raise HTTPException(status_code=400, detail=message)

        return AnalyzeMaterialResponse(success=success, message=message)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"分析素材失败: {str(e)}")


def _update_material_analyze_task(task_id: str, progress: float, message: str) -> None:
    get_task_manager()._update_task(
        task_id,
        message=message,
        progress=progress,
        progress_visible=True,
    )
    print(f"[画中画素材识别][{task_id}] {int(progress * 100)}% {message}", flush=True)


def _friendly_material_analyze_message(progress: float, message: str) -> str:
    text = str(message or "").strip()
    if progress >= 1.0:
        return "素材识别完成" if "完成" in text else text
    if progress < 0.15:
        return "正在检查素材信息"
    if progress < 0.75:
        return "正在识别素材内容"
    return "正在整理素材识别结果"


def _build_material_analyze_progress_callback(task_id: str):
    last_bucket = 0
    last_log_time: float | None = None

    def report(progress: float, message: str) -> None:
        nonlocal last_bucket, last_log_time
        numeric_progress = max(0.0, min(1.0, float(progress)))
        friendly_message = _friendly_material_analyze_message(numeric_progress, message)
        _update_material_analyze_task(task_id, numeric_progress, friendly_message)
        percent = max(0, min(99, int(round(numeric_progress * 100))))
        bucket = (percent // 20) * 20
        now = time.monotonic()
        if bucket < 20 or bucket >= 100 or bucket <= last_bucket:
            return
        if last_log_time is not None and now - last_log_time < 5.0:
            return
        task_log(
            "识别进度",
            f"正在识别素材 {percent}%",
            fields={"source": "material_analysis", "detail": str(message or "")},
            progress=numeric_progress,
            progress_visible=True,
            task_id=task_id,
        )
        last_bucket = bucket
        last_log_time = now

    return report


@register_task_handler("material_analyze", queue_name="io")
def _run_material_analyze_task(task_id: str, payload: dict):
    from app.settings import settings

    platform = "youyun"
    api_key = payload.get("api_key") or ""
    material_id = str(payload.get("material_id") or "").strip()
    library_name = str(payload.get("library_name") or "").strip()
    _update_material_analyze_task(task_id, 0.01, "正在检查素材信息")
    success, message = material_service.analyze_material(
        library_name,
        material_id,
        api_key,
        payload.get("model"),
        platform,
        normalize_user_id(payload.get("user_id")),
        progress_callback=_build_material_analyze_progress_callback(task_id),
    )
    if not success:
        raise ValueError(message)
    return {"success": True, "message": message}


@router.post("/analyze-task", response_model=TaskCreated, status_code=202)
async def analyze_material_task(request: AnalyzeMaterialRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        task_id = get_task_manager().submit(
            "material_analyze",
            _run_material_analyze_task,
            {
                **request.model_dump(),
                "user_id": user_id,
            },
            task_context={
                "user_id": user_id,
                "message": "正在识别素材",
            },
            pass_task_id=True,
        )
        return TaskCreated(task_id=task_id, status="pending", task_type="material_analyze")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提交素材识别任务失败: {str(e)}") from e


@router.delete("/{library_name}/{material_id}", response_model=DeleteMaterialResponse)
async def delete_material(library_name: str, material_id: str, request: Request):
    """
    删除素材

    - **library_name**: 素材库名称
    - **material_id**: 素材ID
    """
    try:
        success, message = material_service.delete_material(library_name, material_id, get_current_user_id(request))
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteMaterialResponse(success=success, message=message)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除素材失败: {str(e)}")
