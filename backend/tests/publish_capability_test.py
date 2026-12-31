from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError


@pytest.fixture()
def publish_router(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))

    import app.core.local_db as local_db

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    module = importlib.import_module("app.api.routers.publish")
    yield module
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def test_enabled_capability_keeps_existing_fields_and_adds_default_download_url(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENABLE_AUTO_PUBLISH", "true")
    monkeypatch.delenv("APP_DESKTOP_DOWNLOAD_URL", raising=False)

    payload = publish_router._publish_capability_payload()
    assert payload["auto_publish_enabled"] is True
    assert payload["message"] == ""
    assert payload["desktop_download_url"] == "/downloads/desktop/windows/latest"
    assert payload["desktop_downloads"]["windows_x64"]["url"] == payload["desktop_download_url"]
    assert payload["desktop_downloads"]["macos_arm64"] == {
        "platform": "macos",
        "architecture": "arm64",
        "available": False,
        "url": "",
        "install_mode": "manual",
    }


def test_disabled_capability_keeps_disabled_message_and_default_download_url(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENABLE_AUTO_PUBLISH", "false")
    monkeypatch.delenv("APP_DESKTOP_DOWNLOAD_URL", raising=False)

    payload = publish_router._publish_capability_payload()
    assert payload["auto_publish_enabled"] is False
    assert payload["message"] == publish_router.AUTO_PUBLISH_DISABLED_MESSAGE
    assert payload["desktop_download_url"] == "/downloads/desktop/windows/latest"
    assert payload["desktop_downloads"]["windows_x64"]["available"] is True
    assert payload["desktop_downloads"]["macos_arm64"]["available"] is False


def test_capability_uses_trimmed_desktop_download_url_override(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENABLE_AUTO_PUBLISH", "false")
    monkeypatch.setenv(
        "APP_DESKTOP_DOWNLOAD_URL",
        "  https://downloads.example.test/desktop/latest.exe  ",
    )

    payload = publish_router._publish_capability_payload()

    assert payload["desktop_download_url"] == "https://downloads.example.test/desktop/latest.exe"
    assert payload["desktop_downloads"]["windows_x64"]["url"] == payload["desktop_download_url"]
    assert payload["auto_publish_enabled"] is False


def test_capability_exposes_configured_macos_manual_download_without_changing_legacy_url(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "APP_DESKTOP_MACOS_ARM64_DOWNLOAD_URL",
        " /downloads/desktop/macos/arm64/KB-AI-Desktop-1.6.0-arm64.dmg ",
    )

    payload = publish_router._publish_capability_payload()

    assert payload["desktop_download_url"] == "/downloads/desktop/windows/latest"
    assert payload["desktop_downloads"]["macos_arm64"] == {
        "platform": "macos",
        "architecture": "arm64",
        "available": True,
        "url": "/downloads/desktop/macos/arm64/KB-AI-Desktop-1.6.0-arm64.dmg",
        "install_mode": "manual",
    }


def test_web_view_works_endpoint_never_opens_a_server_browser(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_if_called(*_args, **_kwargs):
        pytest.fail("the web endpoint must not start a server-side browser")

    monkeypatch.setattr(publish_router.account_service, "open_account_works", fail_if_called)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(publish_router.view_account_works("account-1", object()))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "查看作品仅支持 Windows/macOS 桌面版在本机打开"


def test_desktop_account_export_is_bounded_deduplicated_and_not_cacheable(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested_ids: list[tuple[str, str]] = []

    def get_account(account_id: str, user_id: str):
        requested_ids.append((account_id, user_id))
        if account_id == "missing":
            return None
        return {
            "id": account_id,
            "platform_key": "tencent",
            "platform": "视频号",
            "account_name": account_id,
            "storage_state_json": '{"cookies":[{"name":"sid","value":"secret"}],"origins":[]}',
        }

    monkeypatch.setattr(publish_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(publish_router.account_service, "get_account", get_account)
    payload = publish_router.DesktopAccountExportRequest(
        account_ids=[" first ", "missing", "first", "", "second"],
    )
    response = Response()

    result = asyncio.run(
        publish_router.export_desktop_publish_accounts(payload, object(), response)
    )

    assert requested_ids == [
        ("first", "user-a"),
        ("missing", "user-a"),
        ("second", "user-a"),
    ]
    assert [account.id for account in result.accounts] == ["first", "second"]
    assert response.headers["cache-control"] == "no-store, private, max-age=0"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["expires"] == "0"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_desktop_account_export_rejects_more_than_one_hundred_ids(
    publish_router,
) -> None:
    with pytest.raises(ValidationError):
        publish_router.DesktopAccountExportRequest(
            account_ids=[f"account-{index}" for index in range(101)],
        )

    accepted = publish_router.DesktopAccountExportRequest(
        account_ids=[f"account-{index}" for index in range(100)],
    )
    assert len(accepted.account_ids) == 100


def test_windows_local_loopback_enables_local_browser_capability_and_view_works(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeClient:
        def __init__(self, host: str):
            self.host = host

    class FakeRequest:
        def __init__(self, host: str, headers: dict[str, str] | None = None):
            self.client = FakeClient(host)
            self.headers = headers or {}

    monkeypatch.setenv("KB_PLATFORM", "windows-local")
    monkeypatch.setattr(
        publish_router.account_service,
        "_has_interactive_browser_display",
        lambda: True,
    )
    monkeypatch.setattr(publish_router, "get_current_user_id", lambda _req: "user-local")

    opened_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        publish_router.account_service,
        "open_account_works",
        lambda acc_id, uid: (opened_calls.append((acc_id, uid)) or True, "已打开作品页"),
    )

    local_req = FakeRequest("127.0.0.1")
    cap_local = publish_router._publish_capability_payload(local_req)
    assert cap_local["local_browser_available"] is True

    res = asyncio.run(publish_router.view_account_works("acc-01", local_req))
    assert res == {"success": True, "message": "已打开作品页"}
    assert opened_calls == [("acc-01", "user-local")]

    # Non-loopback LAN or proxied requests must remain fail-closed even on windows-local
    lan_req = FakeRequest("192.168.1.88")
    assert publish_router._publish_capability_payload(lan_req)["local_browser_available"] is False
    with pytest.raises(HTTPException) as lan_exc:
        asyncio.run(publish_router.view_account_works("acc-01", lan_req))
    assert lan_exc.value.status_code == 403

    proxied_req = FakeRequest("127.0.0.1", {"x-forwarded-for": "203.0.113.9"})
    assert publish_router._publish_capability_payload(proxied_req)["local_browser_available"] is False


@pytest.mark.parametrize(
    ("kb_platform", "expected_enabled"),
    [
        ("compshare", False),
        ("xiangongyun", False),
        ("onethingai", False),
        ("autodl", False),
        ("generic", False),
        ("windows-local", True),
    ],
)
def test_cloud_platforms_default_auto_publish_off_while_windows_local_stays_on(
    publish_router,
    monkeypatch: pytest.MonkeyPatch,
    kb_platform: str,
    expected_enabled: bool,
) -> None:
    monkeypatch.delenv("APP_ENABLE_AUTO_PUBLISH", raising=False)
    monkeypatch.setenv("KB_PLATFORM", kb_platform)

    payload = publish_router._publish_capability_payload()
    assert payload["auto_publish_enabled"] is expected_enabled
    if not expected_enabled:
        assert payload["message"] == publish_router.AUTO_PUBLISH_DISABLED_MESSAGE
