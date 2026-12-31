"""Administrator-only model balance routes."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.api.deps import require_admin_user
from app.api.schemas.model_balances import ModelBalancesResponse
from app.services.model_balance_service import model_balance_service


router = APIRouter(prefix="/api/admin/model-balances", tags=["admin", "model-balances"])


@router.get("", response_model=ModelBalancesResponse, summary="查询服务器公共模型账户余额")
async def get_model_balances(
    request: Request,
    response: Response,
    force_refresh: bool = Query(default=False),
) -> ModelBalancesResponse:
    require_admin_user(request)
    response.headers["Cache-Control"] = "no-store"
    result = await run_in_threadpool(
        model_balance_service.get_balances,
        force_refresh=force_refresh,
    )
    return ModelBalancesResponse(**result)
