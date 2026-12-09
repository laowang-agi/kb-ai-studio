from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.core.local_db as local_db
import app.core.sensitive_crypto as sensitive_crypto
from app.api.routers import general_settings as general_settings_router
from app.services import general_settings_service as general_settings_service_module
from app.services.general_settings_service import GeneralSettingsService


def _settings_payload(
    *,
    text_model: str,
    vision_model: str,
    text_secret: str,
    vision_secret: str,
    credential_marker: str,
) -> dict:
    return {
        "product_brand": "KB-口播系统",
        "text_platform": "deepseek",
        "text_configs": {
            "deepseek": {
                "api_key": text_secret,
                "base_url": f"https://user:{credential_marker}@models.example.test/v1",
                "default_model": text_model,
            }
        },
        "vision_platform": "youyun",
        "vision_configs": {
            "youyun": {
                "api_key": vision_secret,
                "base_url": f"https://token:{credential_marker}@vision.example.test/v1",
                "model": vision_model,
            }
        },
    }


@pytest.fixture()
def summary_client(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_ENCRYPTION_KEY", "general-settings-summary-test-key")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    sensitive_crypto._get_fernet.cache_clear()
    local_db.init_local_db()

    monkeypatch.setattr(
        general_settings_service_module,
        "_server_text_api_key",
        lambda: "",
    )
    monkeypatch.setattr(
        general_settings_service_module,
        "_server_vision_api_key",
        lambda: "",
    )

    service = GeneralSettingsService()
    service.save_settings(
        _settings_payload(
            text_model="text-model-user-a",
            vision_model="vision-model-user-a",
            text_secret="text-secret-user-a",
            vision_secret="vision-secret-user-a",
            credential_marker="embedded-credential-user-a",
        ),
        "user-a",
    )
    service.save_settings(
        _settings_payload(
            text_model="text-model-user-b",
            vision_model="vision-model-user-b",
            text_secret="text-secret-user-b",
            vision_secret="vision-secret-user-b",
            credential_marker="embedded-credential-user-b",
        ),
        "user-b",
    )

    monkeypatch.setattr(general_settings_router, "service", service)
    monkeypatch.setattr(
        general_settings_router,
        "get_current_user_id",
        lambda request: str(request.headers.get("x-test-user-id") or "default_user"),
    )

    app = FastAPI()
    app.include_router(general_settings_router.router)
    with TestClient(app) as client:
        yield client

    sensitive_crypto._get_fernet.cache_clear()
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def test_model_summary_is_user_scoped_and_contains_only_safe_fields(
    summary_client: TestClient,
):
    user_a = summary_client.get(
        "/api/general-settings/summary",
        headers={"x-test-user-id": "user-a"},
    )
    user_b = summary_client.get(
        "/api/general-settings/summary",
        headers={"x-test-user-id": "user-b"},
    )

    assert user_a.status_code == 200
    assert user_b.status_code == 200
    payload_a = user_a.json()
    payload_b = user_b.json()

    assert set(payload_a) == {"text", "vision"}
    expected_provider_fields = {
        "provider",
        "provider_name",
        "model",
        "configured",
        "available",
        "status",
    }
    assert set(payload_a["text"]) == expected_provider_fields
    assert set(payload_a["vision"]) == expected_provider_fields

    assert payload_a["text"] == {
        "provider": "deepseek",
        "provider_name": "DeepSeek",
        "model": "text-model-user-a",
        "configured": True,
        "available": True,
        "status": "ready",
    }
    assert payload_a["vision"] == {
        "provider": "youyun",
        "provider_name": "优云智算",
        "model": "vision-model-user-a",
        "configured": True,
        "available": True,
        "status": "ready",
    }
    assert payload_b["text"]["model"] == "text-model-user-b"
    assert payload_b["vision"]["model"] == "vision-model-user-b"
    assert "user-a" not in payload_b["text"]["model"]
    assert "user-a" not in payload_b["vision"]["model"]

    serialized = json.dumps(payload_a, ensure_ascii=False).lower()
    for forbidden in (
        "api_key",
        "base_url",
        "text-secret-user-a",
        "vision-secret-user-a",
        "embedded-credential-user-a",
        "user:embedded",
        "token:embedded",
    ):
        assert forbidden not in serialized


def test_model_summary_does_not_claim_live_availability_without_credentials(
    summary_client: TestClient,
):
    response = summary_client.get(
        "/api/general-settings/summary",
        headers={"x-test-user-id": "user-without-model-credentials"},
    )

    assert response.status_code == 200
    payload = response.json()
    for section in ("text", "vision"):
        assert payload[section]["configured"] is False
        assert payload[section]["available"] is False
        assert payload[section]["status"] == "not_configured"
