"""Schemas for general settings APIs."""

from __future__ import annotations

from typing import Dict, List, Literal

from pydantic import BaseModel, ConfigDict, Field


class TextProviderConfig(BaseModel):
    api_key: str = ""
    base_url: str = ""
    default_model: str = ""


class VisionProviderConfig(BaseModel):
    api_key: str = ""
    model: str = ""
    base_url: str = ""


class GeneralSettingsResponse(BaseModel):
    product_brand: str = "KB-口播系统"
    text_platform: str
    text_platforms: List[Dict[str, str]] = Field(default_factory=list)
    text_configs: Dict[str, TextProviderConfig] = Field(default_factory=dict)
    vision_platform: str
    vision_platforms: List[Dict[str, str]] = Field(default_factory=list)
    vision_configs: Dict[str, VisionProviderConfig] = Field(default_factory=dict)


class ModelProviderSummary(BaseModel):
    """Safe mobile-facing projection of one model provider configuration."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    provider_name: str
    model: str
    configured: bool
    available: bool
    status: Literal["ready", "incomplete", "not_configured"]


class GeneralSettingsSummaryResponse(BaseModel):
    """Read-only model summary that intentionally excludes every secret field."""

    model_config = ConfigDict(extra="forbid")

    text: ModelProviderSummary
    vision: ModelProviderSummary


class GeneralSettingsUpdateRequest(BaseModel):
    product_brand: str = ""
    text_platform: str
    text_configs: Dict[str, TextProviderConfig] = Field(default_factory=dict)
    vision_platform: str
    vision_configs: Dict[str, VisionProviderConfig] = Field(default_factory=dict)


class AppBrandingResponse(BaseModel):
    product_brand: str = "KB-口播系统"
    copyright_text: str = ""


class ConnectionTestRequest(BaseModel):
    platform: str
    api_key: str = ""
    base_url: str = ""
    model: str = ""


class ModelsResponse(BaseModel):
    models: List[str] = Field(default_factory=list)
