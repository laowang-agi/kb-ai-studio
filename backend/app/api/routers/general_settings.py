"""General settings routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_current_user_id, reset_model_runtime_clients
from app.api.schemas.general_settings import (
    AppBrandingResponse,
    ConnectionTestRequest,
    GeneralSettingsResponse,
    GeneralSettingsSummaryResponse,
    GeneralSettingsUpdateRequest,
    ModelsResponse,
)
from app.services.general_settings_service import GeneralSettingsService

router = APIRouter(prefix="/api/general-settings", tags=["综合设置"])
service = GeneralSettingsService()


@router.get("", response_model=GeneralSettingsResponse, summary="获取综合设置")
async def get_general_settings(request: Request):
    try:
        user_id = get_current_user_id(request)
        return GeneralSettingsResponse(**service.get_settings(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取综合设置失败: {exc}") from exc


@router.get("/summary", response_model=GeneralSettingsSummaryResponse, summary="获取安全模型配置摘要")
async def get_general_settings_summary(request: Request):
    try:
        user_id = get_current_user_id(request)
        return GeneralSettingsSummaryResponse(**service.get_summary(user_id))
    except HTTPException:
        raise
    except Exception as exc:
        # Keep failures generic so malformed legacy configuration cannot place
        # sensitive values into a mobile-facing HTTP error response.
        raise HTTPException(status_code=500, detail="获取模型配置摘要失败") from exc


@router.post("", response_model=GeneralSettingsResponse, summary="保存综合设置")
async def save_general_settings(request: GeneralSettingsUpdateRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        response = GeneralSettingsResponse(**service.save_settings(request.model_dump(), user_id))
        reset_model_runtime_clients(user_id)
        return response
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存综合设置失败: {exc}") from exc


@router.get("/branding", response_model=AppBrandingResponse, summary="获取前端品牌标识")
async def get_app_branding(request: Request):
    try:
        user_id = get_current_user_id(request)
        return AppBrandingResponse(**service.get_branding(user_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取前端品牌标识失败: {exc}") from exc


@router.post("/text-models", response_model=ModelsResponse, summary="获取文本平台模型列表")
async def get_text_models(request: ConnectionTestRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        return ModelsResponse(models=service.list_text_models(request.platform, request.api_key, request.base_url, user_id))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"获取模型列表失败: {exc}") from exc


@router.post("/test-text", summary="测试文本平台连接")
async def test_text_connection(request: ConnectionTestRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        message = service.test_text_connection(request.platform, request.api_key, request.base_url, user_id)
        return {"success": True, "message": message}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"测试连接失败: {exc}") from exc


@router.post("/test-vision", summary="测试视觉平台连接")
async def test_vision_connection(request: ConnectionTestRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        # The probe performs external HTTP I/O and may try a bounded fallback
        # model. Keep it off the event loop so a slow provider cannot block
        # unrelated API requests.
        message = await run_in_threadpool(
            service.test_vision_connection,
            request.platform,
            request.api_key,
            request.base_url,
            request.model,
            user_id,
        )
        return {"success": True, "message": message}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"测试视觉连接失败: {exc}") from exc
