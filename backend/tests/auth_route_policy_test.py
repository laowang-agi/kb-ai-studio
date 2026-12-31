import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.deps import request_requires_auth, require_sensitive_consent


def _request(path: str, method: str = "GET") -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8777),
        }
    )


def test_backend_output_compatibility_route_requires_auth_when_enabled(monkeypatch):
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")

    assert request_requires_auth(_request("/backend-output")) is True
    assert request_requires_auth(_request("/backend-output", method="DELETE")) is True


def test_backend_output_route_keeps_local_fallback_when_auth_is_disabled(monkeypatch):
    monkeypatch.setenv("APP_AUTH_REQUIRED", "false")

    assert request_requires_auth(_request("/backend-output")) is False


def test_product_release_checks_are_public_but_admin_release_routes_remain_protected(monkeypatch):
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")

    for path in (
        "/api/changelog",
        "/api/releases/current",
        "/api/releases/policy",
        "/api/releases/events",
    ):
        assert request_requires_auth(_request(path)) is False
        assert request_requires_auth(_request(path + "/")) is False

    assert request_requires_auth(_request("/api/admin/releases")) is True
    assert request_requires_auth(_request("/api/releases/current/extra")) is True


def test_desktop_download_page_is_public_but_nested_download_routes_stay_protected(monkeypatch):
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")

    assert request_requires_auth(_request("/download")) is False
    assert request_requires_auth(_request("/download/")) is False
    assert request_requires_auth(_request("/download/private")) is True


class _SensitiveStatusService:
    def __init__(self, documents):
        self.documents = documents

    def get_sensitive_status(self, _user_id: str):
        return {"documents": self.documents}


def test_sensitive_consent_gate_is_dormant_without_an_active_document(monkeypatch):
    monkeypatch.setattr("app.api.deps.get_current_user_id", lambda _request: "user-1")
    monkeypatch.setattr(
        "app.services.legal_consent_service.get_legal_consent_service",
        lambda: _SensitiveStatusService([]),
    )

    assert require_sensitive_consent(_request("/api/voice-library/process-audio")) == "user-1"


def test_sensitive_consent_gate_returns_428_until_current_document_is_accepted(monkeypatch):
    monkeypatch.setattr("app.api.deps.get_current_user_id", lambda _request: "user-1")
    service = _SensitiveStatusService(
        [{"document_key": "biometric-consent", "accepted": False}]
    )
    monkeypatch.setattr(
        "app.services.legal_consent_service.get_legal_consent_service",
        lambda: service,
    )

    with pytest.raises(HTTPException) as exc_info:
        require_sensitive_consent(_request("/api/voice-library/process-audio"))

    assert exc_info.value.status_code == 428
    assert exc_info.value.detail == {
        "code": "sensitive_consent_required",
        "message": "请先阅读并单独同意声音与肖像信息处理规则",
        "document_key": "biometric-consent",
        "status_url": "/api/auth/sensitive-consents/status",
    }

    service.documents[0]["accepted"] = True
    assert require_sensitive_consent(_request("/api/voice-library/process-audio")) == "user-1"
