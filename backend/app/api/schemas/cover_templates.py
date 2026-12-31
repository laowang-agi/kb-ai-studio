from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from app.services.cover_text_layout import MAX_COVER_TEXT_LAYER_LENGTH


class CoverTextBindingContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["binding"] = "binding"
    key: Literal["generated_title"] = "generated_title"


class CoverTextLiteralContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["literal"] = "literal"
    text: str = Field("", max_length=MAX_COVER_TEXT_LAYER_LENGTH)


CoverTextContent = Annotated[
    Union[CoverTextBindingContent, CoverTextLiteralContent],
    Field(discriminator="type"),
]


class CoverTextLayer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=100)
    role: Literal["primary", "free"]
    visible: bool = True
    locked: bool = False
    content: CoverTextContent
    style: Dict[str, Any] = Field(default_factory=dict)


class CoverTextCanvas(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_blur_strength: int


class CoverTextLayout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = 2
    canvas: CoverTextCanvas
    layers: List[CoverTextLayer] = Field(default_factory=list, max_length=20)


class CoverTemplate(BaseModel):
    id: str = Field(..., min_length=1, max_length=128, description="Template ID")
    name: str = Field(..., description="Template name")
    description: str = Field("", description="Template description")
    style: Dict[str, Any] = Field(default_factory=dict, description="Cover style payload")
    layoutVersion: int = Field(1, ge=1, le=2, description="Stored cover text layout version")
    textLayout: Optional[CoverTextLayout] = Field(None, description="Canonical multi-layer cover text layout")
    sourceMode: Literal["clean_first_frame", "custom_image"] = Field("clean_first_frame", description="Template cover source mode")
    customCoverMode: Literal["image_only", "overlay_text"] = Field("overlay_text", description="How template cover image is rendered")
    coverImagePath: str = Field("", description="Stored template cover image path")
    previewTitleText: str = Field(
        "",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="Preview title text",
    )
    previewClassName: str = Field("", description="Gradient preview class name")
    compositionTemplate: str = Field("classic-title", description="Cover composition template")
    isDefault: bool = Field(False, description="Whether this template is the user's default")
    isSystem: bool = Field(False, description="Whether this is a read-only system template")
    updatedAt: str = Field("", description="Last update time")


class CoverTemplateListResponse(BaseModel):
    templates: List[CoverTemplate] = Field(default_factory=list, description="Cover templates")
    customCount: int = Field(0, ge=0, description="User-created template count")
    customLimit: int = Field(40, ge=0, description="User-created template limit")
    remaining: int = Field(40, ge=0, description="Remaining user-created template slots")


class CoverTemplatePreviewCompositionRequest(BaseModel):
    style: Dict[str, Any] = Field(default_factory=dict, description="Cover style payload")
    text_layout: Optional[CoverTextLayout] = Field(None, description="Canonical multi-layer cover text layout")
    title_text: str = Field(
        "封面标题",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="Preview title text",
    )
    base_image_url: str = Field(..., min_length=1, max_length=16000000, description="Same-origin or embedded preview image")
    composition_template: str = Field("classic-title", description="Cover composition template")
    overlay_text: bool = Field(True, description="Whether preview text is visible")
    width: int = Field(1080, ge=1, le=7680, description="Preview composition width")
    height: int = Field(1920, ge=1, le=7680, description="Preview composition height")


class CoverTemplatePreviewCompositionResponse(BaseModel):
    success: bool = True
    html: str
    width: int
    height: int
    composition_template: str


class SaveCoverTemplateRequest(BaseModel):
    template: CoverTemplate = Field(..., description="Cover template payload")


class SaveCoverTemplateFromWorkflowRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    template_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Template ID",
    )
    project_name: str = Field(..., description="Source project name")
    template_name: str = Field(..., description="Template name")
    description: str = Field("", description="Template description")
    style: Dict[str, Any] = Field(default_factory=dict, description="Cover style payload")
    layout_version: int = Field(1, alias="layoutVersion", ge=1, le=2, description="Cover text layout version")
    text_layout: Optional[CoverTextLayout] = Field(None, alias="textLayout", description="Canonical multi-layer cover text layout")
    source_mode: Literal["clean_first_frame"] = Field("clean_first_frame", description="Workflow cover source mode")
    custom_cover_path: Optional[str] = Field(None, description="Current project custom cover path")
    custom_cover_mode: Literal["image_only", "overlay_text"] = Field("overlay_text", description="Current custom cover mode")
    title_text: str = Field(
        "",
        max_length=MAX_COVER_TEXT_LAYER_LENGTH,
        description="Cover title text to save with template",
    )
    preview_class_name: str = Field("", description="Preview class name")
    composition_template: str = Field("classic-title", description="Cover composition template")
    is_default: bool = Field(False, description="Whether to set as default")


class SaveCoverTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether save succeeded")
    message: str = Field(..., description="Save result message")
    template: CoverTemplate = Field(..., description="Saved template")


class CoverTemplateImageUploadResponse(BaseModel):
    success: bool = Field(..., description="Whether upload succeeded")
    message: str = Field(..., description="Upload result message")
    path: str = Field(..., description="Stored cover image path")


class ImportCoverTemplatePackageResponse(BaseModel):
    success: bool = Field(..., description="Whether import succeeded")
    message: str = Field(..., description="Import result message")
    imported: int = Field(0, description="Number of imported templates")
    templates: List[CoverTemplate] = Field(default_factory=list, description="Imported cover templates")


class DeleteCoverTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether delete succeeded")
    message: str = Field(..., description="Delete result message")


class SetDefaultCoverTemplateResponse(BaseModel):
    success: bool = Field(..., description="Whether default update succeeded")
    message: str = Field(..., description="Default update result message")
    template_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Template ID now marked as default",
    )
