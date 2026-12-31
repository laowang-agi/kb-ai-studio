"""素材库请求/响应模型。"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CreateLibraryRequest(BaseModel):
    name: str = Field(..., description="素材库名称")


class CreateLibraryResponse(BaseModel):
    success: bool
    message: str


class LibraryListResponse(BaseModel):
    libraries: List[str]


class UploadMaterialRequest(BaseModel):
    library_name: str = Field(..., description="素材库名称")
    file_path: str = Field(..., description="视频文件路径")


class UploadMaterialResponse(BaseModel):
    success: bool
    message: str
    material: Optional[Dict[str, Any]] = None


class MaterialUploadErrorDetail(BaseModel):
    code: str
    message: str
    resource: str = "pip_material"
    libraryName: str
    maxCount: int = 20
    maxDurationSeconds: float = 10.0
    maxFileBytes: Optional[int] = None
    currentCount: Optional[int] = None
    remaining: Optional[int] = None
    requested: Optional[int] = None
    durationSeconds: Optional[float] = None


class MaterialUploadErrorResponse(BaseModel):
    detail: MaterialUploadErrorDetail


class AnalyzeMaterialRequest(BaseModel):
    library_name: str = Field(..., description="素材库名称")
    material_id: str = Field(..., description="素材 ID")
    api_key: Optional[str] = Field(None, description="覆盖当前平台的 API Key")
    model: Optional[str] = Field(None, description="覆盖当前平台的模型名称")
    platform: Optional[str] = Field(None, description="视觉识别平台")


class AnalyzeMaterialResponse(BaseModel):
    success: bool
    message: str


class MaterialListRequest(BaseModel):
    library_name: str = Field(..., description="素材库名称")


class MaterialLibraryLimits(BaseModel):
    currentCount: int
    maxCount: int = 20
    remaining: int
    maxDurationSeconds: float = 10.0
    maxFileBytes: int


class MaterialListResponse(BaseModel):
    materials: List[Dict[str, Any]]
    stats: Dict[str, int] = Field(default_factory=dict)
    limits: MaterialLibraryLimits


class DeleteMaterialRequest(BaseModel):
    library_name: str = Field(..., description="素材库名称")
    material_id: str = Field(..., description="素材 ID")


class DeleteMaterialResponse(BaseModel):
    success: bool
    message: str


class SearchMaterialRequest(BaseModel):
    library_name: str = Field(..., description="素材库名称")
    keywords: List[str] = Field(default_factory=list, description="搜索关键词")


class SearchMaterialResponse(BaseModel):
    materials: List[Dict[str, Any]]
