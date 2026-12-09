from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
import requests

from app.api.routers import model_balances as model_balances_router
from app.services.model_balance_service import (
    BALANCE_CACHE_TTL_SECONDS,
    DEEPSEEK_BALANCE_URL,
    ModelBalanceService,
)
from app.settings import settings


class _FakeResponse:
    def __init__(self, payload: object, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> object:
        return self._payload


class _MalformedJsonResponse:
    status_code = 200

    def json(self) -> object:
        raise ValueError("raw malformed body with sk-upstream-secret")


def _configure_server_models(
    monkeypatch: pytest.MonkeyPatch,
    *,
    deepseek_key: str = "server-deepseek-secret",
    deepseek_base_url: str = "https://api.deepseek.com/v1",
    youyun_key: str = "server-youyun-secret",
) -> None:
    monkeypatch.setattr(settings, "SERVER_DEEPSEEK_API_KEY", deepseek_key)
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "fallback-deepseek-secret")
    monkeypatch.setattr(settings, "DEEPSEEK_BASE_URL", deepseek_base_url)
    monkeypatch.setattr(settings, "DEFAULT_TEXT_MODEL", "deepseek-chat")
    monkeypatch.setattr(settings, "SERVER_YOUYUN_API_KEY", youyun_key)
    monkeypatch.setattr(settings, "YOUYUN_API_KEY", "fallback-youyun-secret")
    monkeypatch.setattr(settings, "YOUYUN_VISION_BASE_URL", "https://api.modelverse.cn/v1/chat/completions")
    monkeypatch.setattr(settings, "YOUYUN_VISION_MODEL", "zai-org/glm-4.6v")


def _admin_test_client(monkeypatch: pytest.MonkeyPatch, service: ModelBalanceService) -> TestClient:
    def require_test_admin(request):
        role = request.headers.get("x-test-role", "")
        if not role:
            raise HTTPException(status_code=401, detail="sign in required")
        if role != "admin":
            raise HTTPException(status_code=403, detail="admin required")
        return {"id": "test-admin", "role": "admin"}

    monkeypatch.setattr(model_balances_router, "require_admin_user", require_test_admin)
    monkeypatch.setattr(model_balances_router, "model_balance_service", service)
    app = FastAPI()
    app.include_router(model_balances_router.router)
    return TestClient(app)


def test_admin_balance_route_requires_admin_and_uses_threadpool(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_server_models(monkeypatch, deepseek_key="")
    service = ModelBalanceService()
    client = _admin_test_client(monkeypatch, service)
    threadpool_calls: list[dict] = []

    async def fake_run_in_threadpool(func, *args, **kwargs):
        threadpool_calls.append(dict(kwargs))
        return func(*args, **kwargs)

    monkeypatch.setattr(model_balances_router, "run_in_threadpool", fake_run_in_threadpool)

    assert client.get("/api/admin/model-balances").status_code == 401
    assert client.get(
        "/api/admin/model-balances", headers={"x-test-role": "user"}
    ).status_code == 403
    response = client.get(
        "/api/admin/model-balances?force_refresh=true",
        headers={"x-test-role": "admin"},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert threadpool_calls == [{"force_refresh": True}]


def test_deepseek_balance_supports_multiple_currencies_and_never_returns_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "server-deepseek-secret-that-must-not-leak"
    _configure_server_models(monkeypatch, deepseek_key=secret)
    calls: list[tuple[str, dict, float, bool]] = []

    def fake_get(url: str, *, headers: dict, timeout: float, allow_redirects: bool):
        calls.append((url, headers, timeout, allow_redirects))
        return _FakeResponse(
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "123.45",
                        "granted_balance": "3.45",
                        "topped_up_balance": "120.00",
                    },
                    {
                        "currency": "USD",
                        "total_balance": "8.90",
                        "granted_balance": "0.00",
                        "topped_up_balance": "8.90",
                    },
                ],
            }
        )

    monkeypatch.setattr(requests, "get", fake_get)
    result = ModelBalanceService(timeout_seconds=4.5).get_balances()

    assert calls == [
        (
            DEEPSEEK_BALANCE_URL,
            {"Accept": "application/json", "Authorization": f"Bearer {secret}"},
            4.5,
            False,
        )
    ]
    deepseek = result["providers"][0]
    assert deepseek["status"] == "ok"
    assert deepseek["is_available"] is True
    assert deepseek["balances"] == [
        {
            "currency": "CNY",
            "total_balance": "123.45",
            "granted_balance": "3.45",
            "topped_up_balance": "120.00",
        },
        {
            "currency": "USD",
            "total_balance": "8.90",
            "granted_balance": "0.00",
            "topped_up_balance": "8.90",
        },
    ]
    serialized = json.dumps(result, ensure_ascii=False)
    assert secret not in serialized
    assert "api_key" not in serialized
    assert "base_url" not in serialized


def test_missing_deepseek_key_does_not_make_a_request(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_server_models(monkeypatch, deepseek_key="")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "")

    def unexpected_request(*_args, **_kwargs):
        raise AssertionError("an unconfigured provider must not make a network request")

    monkeypatch.setattr(requests, "get", unexpected_request)
    result = ModelBalanceService().get_balances()

    deepseek, youyun = result["providers"]
    assert deepseek["status"] == "unconfigured"
    assert deepseek["configured"] is False
    assert youyun["status"] == "unsupported"
    assert youyun["configured"] is True


def test_empty_deepseek_balance_list_is_reported_as_invalid_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_server_models(monkeypatch)
    monkeypatch.setattr(
        requests,
        "get",
        lambda *_args, **_kwargs: _FakeResponse(
            {"is_available": True, "balance_infos": []}
        ),
    )

    result = ModelBalanceService().get_balances()
    deepseek = result["providers"][0]
    assert deepseek["status"] == "error"
    assert deepseek["is_available"] is None
    assert deepseek["balances"] == []
    assert "无法识别" in deepseek["message"]


@pytest.mark.parametrize(
    ("status_code", "expected_message"),
    [
        (401, "DeepSeek 余额查询认证失败，请检查服务器公共 API Key。"),
        (402, "DeepSeek 账户余额不足或存在账单问题，请前往官方控制台查看。"),
        (403, "DeepSeek 拒绝了余额查询，请检查账户权限或账单状态。"),
        (429, "DeepSeek 余额查询过于频繁，请稍后重试。"),
        (500, "DeepSeek 余额服务暂时不可用，请稍后重试。"),
        (599, "DeepSeek 余额服务暂时不可用，请稍后重试。"),
    ],
)
def test_deepseek_http_errors_use_fixed_sanitized_messages(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_message: str,
) -> None:
    secret = "sk-http-error-secret"
    _configure_server_models(monkeypatch, deepseek_key=secret)
    response = _FakeResponse({"error": f"raw upstream detail {secret}"}, status_code=status_code)
    response.text = f"raw response body contains {secret}"
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response)

    result = ModelBalanceService().get_balances()
    deepseek = result["providers"][0]

    assert deepseek["status"] == "error"
    assert deepseek["message"] == expected_message
    serialized = json.dumps(result, ensure_ascii=False)
    assert secret not in serialized
    assert "raw upstream" not in serialized
    assert "raw response body" not in serialized


@pytest.mark.parametrize(
    "response",
    [
        _MalformedJsonResponse(),
        _FakeResponse({}),
        _FakeResponse({"is_available": True}),
        _FakeResponse({"is_available": True, "balance_infos": []}),
        _FakeResponse(
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "NaN",
                        "granted_balance": "0.00",
                        "topped_up_balance": "0.00",
                    }
                ],
            }
        ),
        _FakeResponse(
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "1e3",
                        "granted_balance": "0.00",
                        "topped_up_balance": "0.00",
                    }
                ],
            }
        ),
        _FakeResponse(
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "1.00",
                        "granted_balance": "0.00",
                    }
                ],
            }
        ),
    ],
    ids=[
        "malformed-json",
        "missing-all-fields",
        "missing-balances",
        "empty-balances",
        "non-finite-amount",
        "scientific-notation-amount",
        "missing-amount",
    ],
)
def test_deepseek_malformed_success_payloads_fail_safely(
    monkeypatch: pytest.MonkeyPatch,
    response: object,
) -> None:
    secret = "sk-malformed-response-secret"
    _configure_server_models(monkeypatch, deepseek_key=secret)
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response)

    result = ModelBalanceService().get_balances()
    deepseek = result["providers"][0]

    assert deepseek["status"] == "error"
    assert deepseek["is_available"] is None
    assert deepseek["balances"] == []
    assert deepseek["message"] == "DeepSeek 返回了无法识别的余额数据，请稍后重试。"
    serialized = json.dumps(result, ensure_ascii=False)
    assert secret not in serialized
    assert "raw malformed body" not in serialized


def test_deepseek_timeout_fails_safely_without_leaking_exception_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-timeout-secret"
    _configure_server_models(monkeypatch, deepseek_key=secret)

    def timeout(*_args, **_kwargs):
        raise requests.Timeout(f"timed out while sending Bearer {secret}")

    monkeypatch.setattr(requests, "get", timeout)
    result = ModelBalanceService().get_balances()
    deepseek = result["providers"][0]

    assert deepseek["status"] == "error"
    assert deepseek["message"] == "DeepSeek 余额服务暂时无法连接，请稍后重试。"
    serialized = json.dumps(result, ensure_ascii=False)
    assert secret not in serialized
    assert "timed out" not in serialized


def test_custom_proxy_key_is_never_sent_to_official_deepseek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy_secret = "proxy-only-secret"
    _configure_server_models(
        monkeypatch,
        deepseek_key=proxy_secret,
        deepseek_base_url="https://proxy.example.com/openai/v1",
    )

    def unexpected_request(*_args, **_kwargs):
        raise AssertionError("a proxy credential must never be sent to DeepSeek")

    monkeypatch.setattr(requests, "get", unexpected_request)
    result = ModelBalanceService().get_balances()
    deepseek = result["providers"][0]

    assert deepseek["configured"] is True
    assert deepseek["balance_query_supported"] is False
    assert deepseek["status"] == "unsupported"
    assert proxy_secret not in json.dumps(result, ensure_ascii=False)


def test_provider_failure_is_sanitized_and_aggregate_route_still_returns_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-raw-secret-in-exception"
    _configure_server_models(monkeypatch, deepseek_key=secret)

    def failing_get(*_args, **_kwargs):
        raise requests.ConnectionError(f"Authorization: Bearer {secret}; upstream failed")

    monkeypatch.setattr(requests, "get", failing_get)
    service = ModelBalanceService()
    client = _admin_test_client(monkeypatch, service)
    response = client.get(
        "/api/admin/model-balances",
        headers={"x-test-role": "admin"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert [provider["status"] for provider in payload["providers"]] == ["error", "unsupported"]
    assert secret not in response.text
    assert "upstream failed" not in response.text


def test_balance_response_is_cached_for_sixty_seconds_and_force_refresh_bypasses_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_server_models(monkeypatch)
    calls = 0

    def fake_get(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return _FakeResponse(
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": str(calls),
                        "granted_balance": "0",
                        "topped_up_balance": str(calls),
                    }
                ],
            }
        )

    monkeypatch.setattr(requests, "get", fake_get)
    service = ModelBalanceService()
    first = service.get_balances()
    second = service.get_balances()
    refreshed = service.get_balances(force_refresh=True)

    assert BALANCE_CACHE_TTL_SECONDS == 60
    assert calls == 2
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["providers"][0]["balances"][0]["total_balance"] == "1"
    assert refreshed["cached"] is False
    assert refreshed["providers"][0]["balances"][0]["total_balance"] == "2"


def test_youyun_is_explicitly_unsupported_and_never_uses_its_bearer_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    youyun_secret = "youyun-bearer-must-never-be-used-for-balance"
    _configure_server_models(monkeypatch, deepseek_key="", youyun_key=youyun_secret)
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "")

    def unexpected_request(*_args, **_kwargs):
        raise AssertionError("Youyun has no documented balance endpoint")

    monkeypatch.setattr(requests, "get", unexpected_request)
    result = ModelBalanceService().get_balances()
    youyun = result["providers"][1]

    assert youyun == {
        "provider": "youyun",
        "provider_name": "优云智算",
        "kind": "vision",
        "model": "glm-5.3-flash",
        "configured": True,
        "balance_query_supported": False,
        "status": "unsupported",
        "is_available": None,
        "balances": [],
        "message": "优云智算暂未提供公开余额查询接口，请前往官方控制台查看。",
        "checked_at": result["checked_at"],
        "console_url": "https://console.compshare.cn",
    }
    assert youyun_secret not in json.dumps(result, ensure_ascii=False)
