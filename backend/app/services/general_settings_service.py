"""General settings service for model provider configuration."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import os
from typing import Dict, List

import requests

from app.config import AppConfig
from app.core.llm_client import LLMClient, reset_llm_client
from app.settings import settings


TEXT_PLATFORM_PRESETS = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-v4-pro",
    },
}
TEXT_PLATFORM_KEY = "deepseek"
LEGACY_TEXT_PLATFORM_KEYS = ("siliconflow",)
LEGACY_TEXT_BASE_URLS = {"https://api.siliconflow.cn/v1"}
LEGACY_TEXT_MODELS = {"deepseek-ai/DeepSeek-V3"}
DEFAULT_PRODUCT_BRAND = "KB-口播系统"
LEGACY_PRODUCT_BRANDS = {"KB智能口播系统"}

VISION_PLATFORM_PRESETS = {
    "youyun": {
        "label": "优云智算",
        # GLM-5.3-Flash is the verified video-capable default for the current
        # ModelVerse account. Stored legacy defaults are normalized below so
        # existing accounts do not silently keep using the unavailable model.
        "default_model": "glm-5.3-flash",
        "base_url": "https://api.modelverse.cn/v1/chat/completions",
    },
}

LEGACY_VISION_MODELS = {"zai-org/glm-4.6v"}


@dataclass
class TextProviderConfig:
    api_key: str = ""
    base_url: str = ""
    default_model: str = ""


@dataclass
class VisionProviderConfig:
    api_key: str = ""
    model: str = ""
    base_url: str = ""


def _normalize_text_base_url(value: str) -> str:
    preset = TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]
    normalized = str(value or "").strip().rstrip("/")
    return preset["base_url"] if normalized in LEGACY_TEXT_BASE_URLS else (normalized or preset["base_url"])


def _normalize_text_model(value: str) -> str:
    preset = TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]
    normalized = str(value or "").strip()
    return preset["default_model"] if normalized in LEGACY_TEXT_MODELS else (normalized or preset["default_model"])


def _normalize_product_brand(value: object) -> str:
    normalized = str(value or "").strip()
    return DEFAULT_PRODUCT_BRAND if not normalized or normalized in LEGACY_PRODUCT_BRANDS else normalized


def _server_text_api_key() -> str:
    return str(getattr(settings, "SERVER_DEEPSEEK_API_KEY", "") or settings.DEEPSEEK_API_KEY or "").strip()


def _server_vision_api_key() -> str:
    return str(getattr(settings, "SERVER_YOUYUN_API_KEY", "") or settings.YOUYUN_API_KEY or "").strip()


class GeneralSettingsService:
    def __init__(self, config: AppConfig | None = None) -> None:
        self._config = config or AppConfig()

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or "default_user").strip() or "default_user"

    def _config_for_user(self, user_id: str | None = None) -> AppConfig:
        resolved_user_id = self._resolve_user_id(user_id)
        if resolved_user_id == "default_user":
            return self._config
        return AppConfig(user_id=resolved_user_id)

    def get_settings(self, user_id: str = "default_user") -> dict:
        payload = self._config_for_user(user_id).load()
        vision_platform = self._normalize_vision_platform(
            payload.get("vision_platform") or payload.get("material_api_platform") or "youyun"
        )
        product_brand = _normalize_product_brand(
            payload.get("product_brand") or os.getenv("APP_PRODUCT_BRAND") or DEFAULT_PRODUCT_BRAND
        )
        text_configs = self._build_text_configs(payload)
        vision_configs = self._build_vision_configs(payload)
        return {
            "product_brand": product_brand,
            "text_platform": TEXT_PLATFORM_KEY,
            "text_platforms": [{"key": TEXT_PLATFORM_KEY, "label": TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["label"]}],
            "text_configs": {key: asdict(value) for key, value in text_configs.items()},
            "vision_platform": vision_platform,
            "vision_platforms": [{"key": key, "label": value["label"]} for key, value in VISION_PLATFORM_PRESETS.items()],
            "vision_configs": {key: asdict(value) for key, value in vision_configs.items()},
        }

    def get_summary(self, user_id: str = "default_user") -> dict:
        """Return a strict non-secret projection for read-only mobile clients.

        ``available`` means the effective configuration has all fields required
        to attempt a request. It is deliberately not a live network health
        check, so this read-only endpoint never performs external I/O.
        """

        settings_payload = self.get_settings(user_id)

        text_provider = TEXT_PLATFORM_KEY
        text_preset = TEXT_PLATFORM_PRESETS[text_provider]
        text_config = settings_payload["text_configs"].get(text_provider, {})
        text_model = str(text_config.get("default_model") or text_preset["default_model"]).strip()
        text_base_url = str(text_config.get("base_url") or text_preset["base_url"]).strip()
        text_key_configured = bool(
            str(text_config.get("api_key") or "").strip() or _server_text_api_key()
        )
        text_available = bool(text_key_configured and text_model and text_base_url)

        vision_provider = self._normalize_vision_platform(
            settings_payload.get("vision_platform") or "youyun"
        )
        vision_preset = VISION_PLATFORM_PRESETS[vision_provider]
        vision_config = settings_payload["vision_configs"].get(vision_provider, {})
        vision_model = str(vision_config.get("model") or vision_preset["default_model"]).strip()
        vision_base_url = str(vision_config.get("base_url") or vision_preset["base_url"]).strip()
        vision_key_configured = bool(
            str(vision_config.get("api_key") or "").strip() or _server_vision_api_key()
        )
        vision_available = bool(vision_key_configured and vision_model and vision_base_url)

        return {
            "text": {
                "provider": text_provider,
                "provider_name": text_preset["label"],
                "model": text_model,
                "configured": text_key_configured,
                "available": text_available,
                "status": self._summary_status(text_key_configured, text_available),
            },
            "vision": {
                "provider": vision_provider,
                "provider_name": vision_preset["label"],
                "model": vision_model,
                "configured": vision_key_configured,
                "available": vision_available,
                "status": self._summary_status(vision_key_configured, vision_available),
            },
        }

    def save_settings(self, data: dict, user_id: str = "default_user") -> dict:
        vision_platform = self._normalize_vision_platform(data.get("vision_platform") or "youyun")
        current_payload = self._config_for_user(user_id).load()
        text_configs = self._normalize_text_configs(data.get("text_configs") or {}, current_payload)
        vision_configs = self._normalize_vision_configs(data.get("vision_configs") or {}, current_payload)
        active_text = text_configs[TEXT_PLATFORM_KEY]
        product_brand = _normalize_product_brand(
            data.get("product_brand") or current_payload.get("product_brand") or os.getenv("APP_PRODUCT_BRAND") or DEFAULT_PRODUCT_BRAND
        )
        updates = {
            "product_brand": product_brand,
            "text_platform": TEXT_PLATFORM_KEY,
            "text_provider_configs": {key: asdict(value) for key, value in text_configs.items()},
            "vision_platform": vision_platform,
            "vision_provider_configs": {key: asdict(value) for key, value in vision_configs.items()},
            "llm_api_key": active_text.api_key.strip(),
            "llm_base_url": active_text.base_url.strip() or TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["base_url"],
            "selected_model": active_text.default_model.strip() or TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["default_model"],
            "material_api_platform": vision_platform,
            "youyun_api_key": vision_configs["youyun"].api_key.strip(),
            "youyun_vision_model": vision_configs["youyun"].model.strip(),
            "youyun_base_url": vision_configs["youyun"].base_url.strip(),
        }
        self._config_for_user(user_id).save(updates)
        reset_llm_client(self._resolve_user_id(user_id))
        if self._resolve_user_id(user_id) == "default_user":
            self._apply_runtime_updates(updates)
        return self.get_settings(user_id)

    def get_branding(self, user_id: str = "default_user") -> dict:
        product_brand = _normalize_product_brand(self.get_settings(user_id).get("product_brand"))
        return {
            "product_brand": product_brand,
            "copyright_text": f"© {datetime.now().year} {product_brand} · 老王讲AI · AI实战圈",
        }

    def list_text_models(self, platform: str, api_key: str = "", base_url: str = "", user_id: str = "default_user") -> List[str]:
        config = self.get_settings(user_id)["text_configs"][TEXT_PLATFORM_KEY]
        resolved_key = str(api_key or config["api_key"] or _server_text_api_key()).strip()
        if not resolved_key:
            raise ValueError("当前未配置 DeepSeek API Key")
        resolved_base_url = str(base_url or config["base_url"]).strip() or TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["base_url"]
        client = LLMClient(api_key=resolved_key, base_url=resolved_base_url)
        return client.get_available_models()

    def test_text_connection(self, platform: str, api_key: str = "", base_url: str = "", user_id: str = "default_user") -> str:
        self.list_text_models(platform=platform, api_key=api_key, base_url=base_url, user_id=user_id)
        return "连接成功"

    def test_vision_connection(self, platform: str, api_key: str = "", base_url: str = "", model: str = "", user_id: str = "default_user") -> str:
        config = self.get_settings(user_id)["vision_configs"].get(platform or "", {})
        resolved_key = str(api_key or config.get("api_key") or _server_vision_api_key()).strip()
        resolved_base_url = str(base_url or config.get("base_url") or "").strip()
        resolved_model = str(model or config.get("model") or "").strip()
        if not resolved_key:
            raise ValueError("当前未配置视觉模型 API Key")
        if not resolved_base_url:
            raise ValueError("当前未配置视觉模型 Base URL")
        if not resolved_model:
            raise ValueError("当前未配置视觉模型")

        # The settings probe must test exactly the model selected by the user;
        # it must never report success for a silently substituted model.
        from app.services.material_service import MaterialService

        candidate_models = [resolved_model]

        last_status = 0
        last_detail = ""
        for candidate_model in candidate_models:
            response = requests.post(
                resolved_base_url,
                headers={
                    "Authorization": f"Bearer {resolved_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": candidate_model,
                    "messages": [{"role": "user", "content": [{"type": "text", "text": "请回复：连接成功"}]}],
                    "max_tokens": 16,
                    "temperature": 0.1,
                    "thinking_enabled": True,
                },
                timeout=30,
            )
            if response.status_code == 200:
                return "连接成功"

            last_status = int(response.status_code or 0)
            last_detail = response.text.strip() or f"HTTP {response.status_code}"
            break

        try:
            message = MaterialService._format_vision_api_error(last_status, last_detail, candidate_model)
        except Exception:
            message = last_detail or f"HTTP {last_status}"
        raise ValueError(message)

    def _build_text_configs(self, payload: dict) -> Dict[str, TextProviderConfig]:
        stored = payload.get("text_provider_configs", {})
        raw = stored.get(TEXT_PLATFORM_KEY, {}) if isinstance(stored, dict) else {}
        if not raw and isinstance(stored, dict):
            for legacy_key in LEGACY_TEXT_PLATFORM_KEYS:
                if isinstance(stored.get(legacy_key), dict):
                    raw = stored[legacy_key]
                    break
        preset = TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]
        config = TextProviderConfig(
            api_key=str(raw.get("api_key") or payload.get("llm_api_key") or "").strip(),
            base_url=_normalize_text_base_url(str(raw.get("base_url") or payload.get("llm_base_url") or preset["base_url"])),
            default_model=_normalize_text_model(str(raw.get("default_model") or payload.get("selected_model") or preset["default_model"])),
        )
        if not config.base_url:
            config.base_url = preset["base_url"]
        if not config.default_model:
            config.default_model = preset["default_model"]
        return {TEXT_PLATFORM_KEY: config}

    def _build_vision_configs(self, payload: dict) -> Dict[str, VisionProviderConfig]:
        stored = payload.get("vision_provider_configs", {})
        configs: Dict[str, VisionProviderConfig] = {}
        for key, meta in VISION_PLATFORM_PRESETS.items():
            raw = stored.get(key, {}) if isinstance(stored, dict) else {}
            model = str(raw.get("model") or payload.get(f"{key}_vision_model") or meta["default_model"]).strip()
            if model in LEGACY_VISION_MODELS:
                model = meta["default_model"]
            configs[key] = VisionProviderConfig(
                api_key=str(raw.get("api_key") or "").strip(),
                model=model,
                base_url=str(raw.get("base_url") or payload.get(f"{key}_base_url") or meta["base_url"]).strip(),
            )

        configs["youyun"].api_key = (
            configs["youyun"].api_key
            or str(payload.get("youyun_api_key") or "").strip()
            or str(payload.get("material_api_key") or "").strip()
        )
        return configs

    def _normalize_text_configs(self, raw_configs: dict, current_payload: dict | None = None) -> Dict[str, TextProviderConfig]:
        config = self._build_text_configs(current_payload or self._config.load())[TEXT_PLATFORM_KEY]
        value = None
        if isinstance(raw_configs, dict):
            value = raw_configs.get(TEXT_PLATFORM_KEY)
            if not isinstance(value, dict):
                for legacy_key in LEGACY_TEXT_PLATFORM_KEYS:
                    if isinstance(raw_configs.get(legacy_key), dict):
                        value = raw_configs[legacy_key]
                        break
        if isinstance(value, dict):
            config = TextProviderConfig(
                api_key=str(value.get("api_key", config.api_key)).strip(),
                base_url=_normalize_text_base_url(str(value.get("base_url") or config.base_url)),
                default_model=_normalize_text_model(str(value.get("default_model") or config.default_model)),
            )
        if not config.base_url:
            config.base_url = TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["base_url"]
        if not config.default_model:
            config.default_model = TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["default_model"]
        return {TEXT_PLATFORM_KEY: config}

    def _normalize_vision_configs(self, raw_configs: dict, current_payload: dict | None = None) -> Dict[str, VisionProviderConfig]:
        configs = self._build_vision_configs(current_payload or self._config.load())
        if not isinstance(raw_configs, dict):
            return configs
        for key, value in raw_configs.items():
            if key not in configs or not isinstance(value, dict):
                continue
            configs[key] = VisionProviderConfig(
                api_key=str(value.get("api_key", configs[key].api_key)).strip(),
                model=self._normalize_vision_model(value.get("model") or configs[key].model, configs[key].model),
                base_url=str(value.get("base_url") or configs[key].base_url).strip(),
            )
        return configs

    @staticmethod
    def _normalize_vision_model(value: object, default: str) -> str:
        model = str(value or default).strip()
        return default if model in LEGACY_VISION_MODELS else model

    @staticmethod
    def _normalize_vision_platform(value: object) -> str:
        platform = str(value or "youyun").strip().lower()
        return platform if platform in VISION_PLATFORM_PRESETS else "youyun"

    @staticmethod
    def _summary_status(configured: bool, available: bool) -> str:
        if available:
            return "ready"
        return "incomplete" if configured else "not_configured"

    @staticmethod
    def _apply_runtime_updates(updates: dict) -> None:
        settings.DEEPSEEK_API_KEY = str(updates.get("llm_api_key") or getattr(settings, "SERVER_DEEPSEEK_API_KEY", "") or "").strip()
        settings.DEEPSEEK_BASE_URL = _normalize_text_base_url(str(updates.get("llm_base_url") or settings.DEEPSEEK_BASE_URL))
        settings.DEFAULT_TEXT_MODEL = _normalize_text_model(str(updates.get("selected_model") or TEXT_PLATFORM_PRESETS[TEXT_PLATFORM_KEY]["default_model"]))
        settings.MATERIAL_PLATFORM = str(updates.get("material_api_platform") or settings.MATERIAL_PLATFORM).strip().lower()
        settings.YOUYUN_API_KEY = str(updates.get("youyun_api_key") or getattr(settings, "SERVER_YOUYUN_API_KEY", "") or "").strip()
        settings.YOUYUN_VISION_MODEL = str(updates.get("youyun_vision_model") or settings.YOUYUN_VISION_MODEL).strip()
        settings.YOUYUN_VISION_BASE_URL = str(updates.get("youyun_base_url") or settings.YOUYUN_VISION_BASE_URL).strip()
