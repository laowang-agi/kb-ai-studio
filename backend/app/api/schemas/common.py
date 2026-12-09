"""通用响应模型"""
from typing import Any, Optional
from pydantic import BaseModel


class ApiResponse(BaseModel):
    """统一 API 响应"""
    code: int = 0
    message: str = "ok"
    data: Optional[Any] = None
