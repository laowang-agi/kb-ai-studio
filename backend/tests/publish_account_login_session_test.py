from __future__ import annotations

import asyncio
import base64
import importlib
import json
import logging
import threading
import time
from pathlib import Path

import pytest


@pytest.fixture()
def account_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))

    import app.core.local_db as local_db

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    module = importlib.import_module("app.services.publish_account_service")
    yield module
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _service_with_session(
    module,
    *,
    status: str = "qr_ready",
    platform_key: str = "douyin",
    platform_label: str = "抖音",
):
    service = module.PublishAccountService.__new__(module.PublishAccountService)
    service._embedded_login_sessions_lock = threading.Lock()
    session = module.EmbeddedLoginSession(
        session_id="session-1",
        user_id="user-1",
        platform_key=platform_key,
        platform_label=platform_label,
        account_name="test-account",
        status=status,
        message="请扫描当前二维码",
        qr_image_data_url="data:image/png;base64,current",
    )
    service._embedded_login_sessions = {session.session_id: session}
    return service, session


def _valid_storage_state() -> dict:
    return {
        "cookies": [
            {
                "name": "sessionid",
                "value": "desktop-cookie",
                "domain": ".douyin.com",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        "origins": [],
    }


def _storage_state_for_cookie_domain(domain: str, *, value: str = "desktop-cookie") -> dict:
    state = _valid_storage_state()
    state["cookies"][0]["domain"] = domain
    state["cookies"][0]["value"] = value
    return state


def _qr_png_bytes(value: str = "kb-publish-login-test") -> bytes:
    import cv2

    image = cv2.QRCodeEncoder_create().encode(value)
    image = cv2.resize(image, None, fx=12, fy=12, interpolation=cv2.INTER_NEAREST)
    image = cv2.copyMakeBorder(image, 48, 48, 48, 48, cv2.BORDER_CONSTANT, value=255)
    success, buffer = cv2.imencode(".png", image)
    assert success
    return buffer.tobytes()


def _png_data_url(image_bytes: bytes) -> str:
    return f"data:image/png;base64,{base64.b64encode(image_bytes).decode('ascii')}"


def test_desktop_login_mode_returns_without_server_browser_or_qr_wait(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()

    class UnexpectedThread:
        def __init__(self, *args, **kwargs):
            raise AssertionError("desktop login mode must not create a server browser thread")

    def unexpected_wait(self, timeout=None):
        raise AssertionError("desktop login mode must not wait for a server QR code")

    monkeypatch.setattr(account_module.threading, "Thread", UnexpectedThread)
    monkeypatch.setattr(threading.Event, "wait", unexpected_wait)

    started_at = time.perf_counter()
    success, message, session = service.start_embedded_login_session(
        "douyin",
        "desktop-account",
        user_id="user-1",
        login_mode="desktop",
    )
    elapsed = time.perf_counter() - started_at

    assert success is True
    assert message == "已准备本机浏览器授权，请稍候..."
    assert session is not None
    assert session["status"] == "starting"
    assert session["qr_image_data_url"] == ""
    assert session["platform"] == "抖音"
    assert elapsed < 0.25


def test_default_embedded_login_mode_keeps_server_browser_and_qr_wait(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    thread_calls = []
    wait_calls = []

    class FakeThread:
        def __init__(self, *, target, args, daemon):
            thread_calls.append((target, args, daemon))

        def start(self):
            return None

    def fake_wait(self, timeout=None):
        wait_calls.append(timeout)
        return False

    monkeypatch.setattr(account_module.threading, "Thread", FakeThread)
    monkeypatch.setattr(threading.Event, "wait", fake_wait)

    success, message, session = service.start_embedded_login_session(
        "douyin",
        "embedded-account",
        user_id="user-1",
    )

    assert success is True
    assert message == "正在准备二维码，请稍候..."
    assert session is not None and session["status"] == "starting"
    assert len(thread_calls) == 1
    assert thread_calls[0][0] == service._run_embedded_login_session_thread
    assert thread_calls[0][1] == (session["session_id"],)
    assert thread_calls[0][2] is True
    assert wait_calls == [15]


def test_start_login_session_route_forwards_desktop_mode(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publish_router = importlib.import_module("app.api.routers.publish")
    schema_module = importlib.import_module("app.api.schemas.publish_schemas")
    calls = []

    def start_session(platform, account_name, account_id, user_id, login_mode):
        calls.append((platform, account_name, account_id, user_id, login_mode))
        return True, "ready", {
            "session_id": "desktop-session-0001",
            "platform": "抖音",
            "account_name": account_name,
            "status": "starting",
            "message": "ready",
        }

    async def fake_run_in_threadpool(func, *args):
        return func(*args)

    monkeypatch.setattr(publish_router, "get_current_user_id", lambda request: "user-1")
    monkeypatch.setattr(publish_router.account_service, "start_embedded_login_session", start_session)
    monkeypatch.setattr(publish_router, "run_in_threadpool", fake_run_in_threadpool)
    request = schema_module.AccountLoginSessionCreate(
        platform="抖音",
        account_name="desktop-account",
        login_mode="desktop",
    )

    result = asyncio.run(publish_router.start_account_login_session(request, object()))

    assert result.session_id == "desktop-session-0001"
    assert calls == [("抖音", "desktop-account", None, "user-1", "desktop")]


def _insert_publish_account(
    account_module,
    service,
    *,
    account_id: str,
    storage_state_json: str,
    status: str = "正常",
    last_validated_at: str = "2026-01-01 00:00:00",
) -> None:
    with account_module.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO publish_accounts (
                id, user_id, platform, account_name, status, storage_state_json,
                created_at, updated_at, last_validated_at, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '')
            """,
            (
                account_id,
                "user-1",
                "douyin",
                "existing-account",
                status,
                service._store_storage_state_json(storage_state_json),
                "2026-01-01 00:00:00",
                "2026-01-01 00:00:00",
                last_validated_at,
            ),
        )


def test_invalid_login_state_create_leaves_no_account_record(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    validator = importlib.import_module("social_upload.account_validator")

    async def invalid_cookie(platform_type, cookie_file, preview=False):
        assert platform_type == account_module.PLATFORM_TYPES["douyin"]
        assert json.loads(Path(cookie_file).read_text(encoding="utf-8"))["cookies"]
        assert preview is False
        return False

    async def run_directly(factory):
        return await factory()

    monkeypatch.setattr(validator, "check_cookie", invalid_cookie)
    monkeypatch.setattr(service, "_run_async_in_worker", run_directly)

    success, message, account = asyncio.run(
        service._persist_embedded_login_result(
            "douyin",
            "invalid-account",
            json.dumps(_valid_storage_state()),
            "user-1",
            "",
        )
    )

    assert success is False
    assert "有效登录状态" in message
    assert account is None
    with account_module.get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(1) AS count FROM publish_accounts WHERE user_id = ?",
            ("user-1",),
        ).fetchone()["count"]
    assert count == 0


def test_invalid_login_state_reauthorize_preserves_existing_storage(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    validator = importlib.import_module("social_upload.account_validator")
    old_state = json.dumps(_valid_storage_state())
    new_state_payload = _valid_storage_state()
    new_state_payload["cookies"][0]["value"] = "unverified-new-cookie"
    new_state = json.dumps(new_state_payload)
    _insert_publish_account(
        account_module,
        service,
        account_id="existing-1",
        storage_state_json=old_state,
    )

    async def invalid_cookie(platform_type, cookie_file, preview=False):
        return False

    async def run_directly(factory):
        return await factory()

    monkeypatch.setattr(validator, "check_cookie", invalid_cookie)
    monkeypatch.setattr(service, "_run_async_in_worker", run_directly)

    success, _, account = asyncio.run(
        service._persist_embedded_login_result(
            "douyin",
            "existing-account",
            new_state,
            "user-1",
            "existing-1",
        )
    )

    assert success is False
    assert account is None
    stored = service.get_account("existing-1", "user-1")
    assert stored is not None
    assert json.loads(stored["storage_state_json"])["cookies"][0]["value"] == "desktop-cookie"
    assert stored["status"] == "正常"
    assert stored["last_validated_at"] == "2026-01-01 00:00:00"


def test_valid_login_state_is_written_as_validated_without_second_validation(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    validator = importlib.import_module("social_upload.account_validator")
    validation_calls = []

    async def valid_cookie(platform_type, cookie_file, preview=False):
        validation_calls.append((platform_type, preview))
        return True

    async def run_directly(factory):
        return await factory()

    monkeypatch.setattr(validator, "check_cookie", valid_cookie)
    monkeypatch.setattr(service, "_run_async_in_worker", run_directly)
    monkeypatch.setattr(
        service,
        "validate_accounts",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not validate after writing")),
    )

    success, _, account = asyncio.run(
        service._persist_embedded_login_result(
            "douyin",
            "valid-account",
            json.dumps(_valid_storage_state()),
            "user-1",
            "",
        )
    )

    assert success is True
    assert account is not None
    assert account["status"] == "正常"
    assert account["last_validated_at"]
    assert validation_calls == [(account_module.PLATFORM_TYPES["douyin"], False)]


def test_embedded_completion_uses_shared_login_candidate_probe(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    context = object()

    class Page:
        url = "https://creator.douyin.com/"

    page = Page()
    calls = []
    clock = [100.0]

    async def validate_candidate(probe_context, platform_key):
        calls.append((probe_context, platform_key))
        return len(calls) > 1

    monkeypatch.setattr(login_handlers, "validate_login_candidate", validate_candidate)
    monkeypatch.setattr(account_module.time, "monotonic", lambda: clock[0])
    unchanged = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "douyin",
            "https://creator.douyin.com/",
        )
    )
    page.url = "https://creator.douyin.com/unrelated-small-navigation"
    rejected = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "douyin",
            "https://creator.douyin.com/",
        )
    )
    duplicate = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "douyin",
            "https://creator.douyin.com/",
        )
    )
    clock[0] = 105.0
    accepted = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "douyin",
            "https://creator.douyin.com/",
        )
    )

    assert unchanged is False
    assert rejected is False
    assert duplicate is False
    assert accepted is True
    assert calls == [(context, "douyin"), (context, "douyin")]

    service._clear_embedded_login_probe_state(page)
    assert id(page) not in service._embedded_login_probe_candidates


def test_tencent_embedded_completion_probe_is_rate_limited(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    context = object()

    class Page:
        url = "https://channels.weixin.qq.com/login.html"

    calls = []
    clock = [10.0]

    async def reject_candidate(probe_context, platform_key):
        calls.append((probe_context, platform_key))
        return False

    monkeypatch.setattr(login_handlers, "validate_login_candidate", reject_candidate)
    monkeypatch.setattr(account_module.time, "monotonic", lambda: clock[0])
    page = Page()
    first = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "tencent",
            "https://channels.weixin.qq.com/login.html",
        )
    )
    throttled = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "tencent",
            page.url,
        )
    )
    clock[0] = 12.0
    retried = asyncio.run(
        service._is_embedded_login_complete_async(
            context,
            page,
            "tencent",
            page.url,
        )
    )

    assert first is False
    assert throttled is False
    assert retried is False
    assert calls == [(context, "tencent"), (context, "tencent")]


def test_headed_browser_is_rejected_without_display_and_qr_session_survives(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module)
    monkeypatch.setattr(account_module.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    class UnexpectedThread:
        def __init__(self, *args, **kwargs):
            raise AssertionError("headed browser thread must not start without a display")

    monkeypatch.setattr(account_module.threading, "Thread", UnexpectedThread)

    success, message = service.open_embedded_login_session_in_browser("session-1", "user-1")

    assert success is False
    assert "直接扫描当前二维码" in message
    assert session.status == "qr_ready"
    assert session.message == "请扫描当前二维码"
    assert session.qr_image_data_url == "data:image/png;base64,current"
    assert session.manual_browser_active is False


def test_desktop_required_session_cannot_be_overwritten_by_legacy_open_browser(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(
        account_module,
        status=account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
    )
    session.message = account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
    session.qr_image_data_url = ""
    monkeypatch.setattr(service, "_has_interactive_browser_display", lambda: True)

    class UnexpectedThread:
        def __init__(self, *args, **kwargs):
            raise AssertionError("terminal desktop-required session must not start a browser")

    monkeypatch.setattr(account_module.threading, "Thread", UnexpectedThread)

    success, message = service.open_embedded_login_session_in_browser("session-1", "user-1")

    assert success is False
    assert message == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
    assert session.status == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS
    assert session.manual_browser_active is False


def test_headed_browser_launch_failure_is_sanitized_and_does_not_end_qr_session(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module)
    monkeypatch.setattr(service, "_has_interactive_browser_display", lambda: True)

    class FailedThread:
        def __init__(self, *, target, args, daemon):
            self.args = args

        def start(self):
            start_event = self.args[-2]
            start_result = self.args[-1]
            start_result["success"] = False
            start_result["message"] = "BrowserType.launch: /secret/path --private-flag"
            start_event.set()

    monkeypatch.setattr(account_module.threading, "Thread", FailedThread)

    success, message = service.open_embedded_login_session_in_browser("session-1", "user-1")

    assert success is False
    assert "BrowserType.launch" not in message
    assert "/secret/path" not in message
    assert session.status == "qr_ready"
    assert session.message == "请扫描当前二维码"
    assert session.manual_browser_active is False


def test_desktop_handoff_is_one_time_user_scoped_and_persists_login(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module)
    persist_calls = []

    async def persist(platform_key, account_name, storage_state_json, user_id, target_account_id):
        persist_calls.append((platform_key, account_name, storage_state_json, user_id, target_account_id))
        return True, "授权成功", {"id": "account-1"}

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", persist)

    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")

    assert issued is True
    assert handoff is not None
    assert handoff["platform_key"] == "douyin"
    assert len(handoff["handoff_token"]) >= 32
    assert session.desktop_handoff_token_hash != handoff["handoff_token"]
    assert session.status == "desktop_browser"
    assert session.manual_browser_active is True

    cross_user, cross_user_message, _ = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-2",
    )
    assert cross_user is False
    assert "不存在" in cross_user_message

    completed, message, payload = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )

    assert completed is True
    assert message == "授权成功"
    assert payload is not None and payload["status"] == "success"
    assert payload["account_id"] == "account-1"
    assert session.cancel_event.is_set()
    assert len(persist_calls) == 1
    assert '"sessionid"' in persist_calls[0][2]

    replayed, replay_message, _ = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )
    assert replayed is False
    assert "已结束" in replay_message or "已使用" in replay_message
    assert len(persist_calls) == 1


@pytest.mark.parametrize(
    ("platform_key", "platform_label", "cookie_domain"),
    [
        ("douyin", "抖音", ".douyin.com"),
        ("kuaishou", "快手", "cp.kuaishou.com"),
        ("xhs", "小红书", ".xiaohongshu.com"),
        ("tencent", "视频号", "channels.weixin.qq.com"),
    ],
)
def test_desktop_complete_accepts_only_cookie_domains_for_its_session_platform(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    platform_key: str,
    platform_label: str,
    cookie_domain: str,
) -> None:
    service, session = _service_with_session(
        account_module,
        platform_key=platform_key,
        platform_label=platform_label,
    )
    persist_calls = []

    async def persist(bound_platform, account_name, storage_state_json, user_id, target_account_id):
        persist_calls.append(
            (bound_platform, account_name, json.loads(storage_state_json), user_id, target_account_id)
        )
        return True, "授权成功", {"id": f"{platform_key}-account"}

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", persist)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None

    completed, _, payload = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _storage_state_for_cookie_domain(cookie_domain),
        "user-1",
    )

    assert completed is True
    assert payload is not None and payload["status"] == "success"
    assert len(persist_calls) == 1
    assert persist_calls[0][0] == platform_key
    assert persist_calls[0][2]["cookies"][0]["domain"] == cookie_domain
    assert session.desktop_handoff_used is True


@pytest.mark.parametrize(
    ("platform_key", "platform_label", "cookie_domain", "origin_url", "unrelated_domain"),
    [
        ("douyin", "抖音", ".douyin.com", "https://creator.douyin.com", "api.feelgood.cn"),
        ("kuaishou", "快手", ".kuaishou.com", "https://cp.kuaishou.com", ".xiaohongshu.com"),
        ("xhs", "小红书", ".xiaohongshu.com", "https://creator.xiaohongshu.com", ".qq.com"),
        ("tencent", "视频号", ".weixin.qq.com", "https://channels.weixin.qq.com", ".douyin.com"),
    ],
)
def test_desktop_complete_filters_unrelated_browser_state_before_persisting(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    platform_key: str,
    platform_label: str,
    cookie_domain: str,
    origin_url: str,
    unrelated_domain: str,
) -> None:
    service, session = _service_with_session(
        account_module,
        platform_key=platform_key,
        platform_label=platform_label,
    )
    persisted_states = []

    async def persist(bound_platform, account_name, storage_state_json, user_id, target_account_id):
        persisted_states.append(json.loads(storage_state_json))
        return True, "授权成功", {"id": f"{platform_key}-account"}

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", persist)
    state = _storage_state_for_cookie_domain(cookie_domain)
    state["cookies"].append(
        {
            **state["cookies"][0],
            "name": "third_party_measurement",
            "value": "not-persisted",
            "domain": unrelated_domain,
        }
    )
    state["origins"] = [
        {"origin": origin_url, "localStorage": [{"name": "platform", "value": "kept"}]},
        {
            "origin": "https://tracker.example.net",
            "localStorage": [{"name": "tracking", "value": "not-persisted"}],
        },
    ]
    original_state = json.loads(json.dumps(state))
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None

    completed, _, payload = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        state,
        "user-1",
    )

    assert completed is True
    assert payload is not None and payload["status"] == "success"
    assert state == original_state
    assert len(persisted_states) == 1
    assert [cookie["domain"] for cookie in persisted_states[0]["cookies"]] == [cookie_domain]
    assert [origin["origin"] for origin in persisted_states[0]["origins"]] == [origin_url]
    assert session.desktop_handoff_used is True


@pytest.mark.parametrize("cookie_domain", ["douyin.com.attacker.test", "attacker-douyin.com"])
def test_desktop_cookie_domain_matching_rejects_suffix_spoofing(
    account_module,
    cookie_domain: str,
) -> None:
    valid, message = account_module.PublishAccountService._validate_desktop_storage_cookie_domains(
        "douyin",
        _storage_state_for_cookie_domain(cookie_domain),
    )

    assert valid is False
    assert "不属于当前平台" in message


def test_desktop_complete_rejects_wrong_platform_cookie_domain_without_consuming_handoff(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module, platform_key="douyin")

    async def unexpected_persist(*args, **kwargs):
        raise AssertionError("wrong-platform cookies must not reach persistence")

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", unexpected_persist)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None
    token_hash = session.desktop_handoff_token_hash

    completed, message, payload = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _storage_state_for_cookie_domain(".xiaohongshu.com"),
        "user-1",
    )

    assert completed is False
    assert "不属于当前平台" in message
    assert payload is None
    assert session.status == "desktop_browser"
    assert session.desktop_handoff_used is False
    assert session.desktop_handoff_token_hash == token_hash


def test_desktop_handoff_token_cannot_be_moved_to_another_platform_session(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, douyin_session = _service_with_session(account_module, platform_key="douyin")
    xhs_session = account_module.EmbeddedLoginSession(
        session_id="session-xhs-1",
        user_id="user-1",
        platform_key="xhs",
        platform_label="小红书",
        account_name="xhs-account",
        status="qr_ready",
    )
    with service._embedded_login_sessions_lock:
        service._embedded_login_sessions[xhs_session.session_id] = xhs_session

    async def unexpected_persist(*args, **kwargs):
        raise AssertionError("a token from another platform session must not persist")

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", unexpected_persist)
    douyin_issued, _, douyin_handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    xhs_issued, _, xhs_handoff = service.issue_desktop_login_handoff("session-xhs-1", "user-1")
    assert douyin_issued is True and douyin_handoff is not None
    assert xhs_issued is True and xhs_handoff is not None

    completed, message, payload = service.complete_desktop_login_handoff(
        "session-1",
        xhs_handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )

    assert completed is False
    assert "令牌无效" in message
    assert payload is None
    assert douyin_session.desktop_handoff_used is False
    assert xhs_session.desktop_handoff_used is False


def test_cancelled_desktop_handoff_rejects_late_completion(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module)

    async def unexpected_persist(*args, **kwargs):
        raise AssertionError("a cancelled handoff must not persist")

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", unexpected_persist)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None
    cancelled, _ = service.cancel_embedded_login_session("session-1", "user-1")

    completed, message, payload = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )

    assert cancelled is True
    assert session.status == "cancelled"
    assert completed is False
    assert "已结束" in message
    assert payload is None


def test_desktop_complete_persists_without_calling_server_platform_validator(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    session = account_module.EmbeddedLoginSession(
        session_id="desktop-local-session-1",
        user_id="user-1",
        platform_key="douyin",
        platform_label="抖音",
        account_name="local-account",
        status="starting",
    )
    with service._embedded_login_sessions_lock:
        service._embedded_login_sessions[session.session_id] = session

    async def unexpected_remote_validator(*args, **kwargs):
        raise AssertionError("desktop completion must not contact a platform from the server")

    monkeypatch.setattr(
        service,
        "_validate_login_storage_state_before_persist",
        unexpected_remote_validator,
    )
    monkeypatch.setattr(
        service,
        "validate_accounts",
        unexpected_remote_validator,
    )

    issued, _, handoff = service.issue_desktop_login_handoff(session.session_id, "user-1")
    assert issued is True and handoff is not None
    completed, _, payload = service.complete_desktop_login_handoff(
        session.session_id,
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )

    assert completed is True
    assert payload is not None and payload["status"] == "success"
    account = service.get_account(str(payload["account_id"]), "user-1")
    assert account is not None
    assert account["platform_key"] == "douyin"
    assert account["status"] == "正常"
    assert json.loads(account["storage_state_json"])["cookies"][0]["domain"] == ".douyin.com"


def test_desktop_complete_reauthorizes_only_the_server_bound_target_without_remote_validation(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService()
    old_state = json.dumps(_valid_storage_state())
    _insert_publish_account(
        account_module,
        service,
        account_id="existing-desktop-1",
        storage_state_json=old_state,
    )
    new_state = _storage_state_for_cookie_domain("creator.douyin.com", value="new-local-cookie")
    session = account_module.EmbeddedLoginSession(
        session_id="desktop-reauth-session-1",
        user_id="user-1",
        platform_key="douyin",
        platform_label="抖音",
        account_name="existing-account",
        mode="reauthorize",
        target_account_id="existing-desktop-1",
        status="starting",
    )
    with service._embedded_login_sessions_lock:
        service._embedded_login_sessions[session.session_id] = session

    async def unexpected_remote_validator(*args, **kwargs):
        raise AssertionError("desktop reauthorization must stay on the user's computer")

    monkeypatch.setattr(
        service,
        "_validate_login_storage_state_before_persist",
        unexpected_remote_validator,
    )
    monkeypatch.setattr(service, "validate_accounts", unexpected_remote_validator)

    issued, _, handoff = service.issue_desktop_login_handoff(session.session_id, "user-1")
    assert issued is True and handoff is not None
    completed, _, payload = service.complete_desktop_login_handoff(
        session.session_id,
        handoff["handoff_token"],
        new_state,
        "user-1",
    )

    assert completed is True
    assert payload is not None and payload["account_id"] == "existing-desktop-1"
    stored = service.get_account("existing-desktop-1", "user-1")
    assert stored is not None
    assert json.loads(stored["storage_state_json"])["cookies"][0]["value"] == "new-local-cookie"
    assert stored["last_validated_at"] != "2026-01-01 00:00:00"
    with account_module.get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(1) AS count FROM publish_accounts WHERE user_id = ?",
            ("user-1",),
        ).fetchone()["count"]
    assert count == 1


@pytest.mark.parametrize(
    ("platform_key", "platform_label"),
    [
        ("douyin", "抖音"),
        ("kuaishou", "快手"),
        ("xhs", "小红书"),
        ("tencent", "视频号"),
    ],
)
def test_desktop_required_session_can_handoff_to_the_local_desktop_browser(
    account_module,
    platform_key: str,
    platform_label: str,
) -> None:
    service, session = _service_with_session(
        account_module,
        status=account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
        platform_key=platform_key,
        platform_label=platform_label,
    )
    session.message = account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
    session.qr_image_data_url = ""

    issued, message, handoff = service.issue_desktop_login_handoff("session-1", "user-1")

    assert issued is True
    assert message
    assert handoff is not None
    assert handoff["platform_key"] == platform_key
    assert session.status == "desktop_browser"
    assert session.manual_browser_active is True
    assert session.qr_image_data_url == ""


def test_cancelled_desktop_required_session_cannot_be_handed_off(account_module) -> None:
    service, session = _service_with_session(
        account_module,
        status=account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
    )

    cancelled, _ = service.cancel_embedded_login_session("session-1", "user-1")
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")

    assert cancelled is True
    assert session.cancel_event.is_set()
    assert issued is False
    assert handoff is None
    assert session.status == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS


def test_desktop_handoff_rejects_expired_malformed_and_oversized_state(account_module) -> None:
    service, session = _service_with_session(account_module)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None

    malformed, malformed_message, _ = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        {"cookies": "not-a-list", "origins": []},
        "user-1",
    )
    assert malformed is False
    assert "格式无效" in malformed_message
    assert session.desktop_handoff_used is False

    oversized_state = _valid_storage_state()
    oversized_state["origins"] = [
        {
            "origin": "https://creator.douyin.com",
            "localStorage": [{"name": "oversized", "value": "x" * (1024 * 1024)}],
        }
    ]
    oversized, oversized_message, _ = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        oversized_state,
        "user-1",
    )
    assert oversized is False
    assert "大小限制" in oversized_message
    assert session.desktop_handoff_used is False

    session.desktop_handoff_expires_at_ts = time.time() - 1
    expired, expired_message, _ = service.complete_desktop_login_handoff(
        "session-1",
        handoff["handoff_token"],
        _valid_storage_state(),
        "user-1",
    )
    assert expired is False
    assert "已过期" in expired_message
    assert session.desktop_handoff_used is False


def test_desktop_handoff_rejects_duplicate_issue(account_module) -> None:
    service, session = _service_with_session(account_module)

    first_issued, _, first_handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    second_issued, second_message, second_handoff = service.issue_desktop_login_handoff("session-1", "user-1")

    assert first_issued is True and first_handoff is not None
    assert second_issued is False
    assert second_handoff is None
    assert "重新发起" in second_message
    assert session.desktop_handoff_token_hash == service._hash_desktop_handoff_token(first_handoff["handoff_token"])


def test_desktop_handoff_cannot_be_reissued_while_completion_is_persisting(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, session = _service_with_session(account_module)
    persist_started = threading.Event()
    allow_persist = threading.Event()
    completion_result = []

    async def persist(platform_key, account_name, storage_state_json, user_id, target_account_id):
        persist_started.set()
        while not allow_persist.is_set():
            await asyncio.sleep(0.01)
        return True, "授权成功", {"id": "account-1"}

    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", persist)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None

    completion_thread = threading.Thread(
        target=lambda: completion_result.append(
            service.complete_desktop_login_handoff(
                "session-1",
                handoff["handoff_token"],
                _valid_storage_state(),
                "user-1",
            )
        )
    )
    completion_thread.start()
    assert persist_started.wait(timeout=2)

    reissued, reissue_message, second_handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert reissued is False
    assert second_handoff is None
    assert "重新发起" in reissue_message

    cancelled, cancel_message = service.cancel_embedded_login_session("session-1", "user-1")
    assert cancelled is False
    assert "正在保存" in cancel_message
    assert session.status == "finalizing"

    allow_persist.set()
    completion_thread.join(timeout=2)
    assert not completion_thread.is_alive()
    assert completion_result[0][0] is True
    assert session.status == "success"
    assert session.desktop_handoff_token_hash == ""
    assert session.desktop_handoff_expires_at_ts == 0.0


def test_expired_desktop_handoff_is_closed_and_cannot_leave_stale_qr(account_module) -> None:
    service, session = _service_with_session(account_module)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None
    session.desktop_handoff_expires_at_ts = time.time() - 1

    payload = service.get_embedded_login_session("session-1", "user-1")

    assert payload is not None
    assert payload["status"] == "expired"
    assert payload["qr_image_data_url"] == ""
    assert session.desktop_handoff_token_hash == ""
    assert session.desktop_handoff_expires_at_ts == 0.0
    assert session.manual_browser_active is False
    assert session.cancel_event.is_set()


def test_server_qr_update_cannot_overwrite_desktop_handoff(account_module) -> None:
    service, session = _service_with_session(account_module)
    issued, _, handoff = service.issue_desktop_login_handoff("session-1", "user-1")
    assert issued is True and handoff is not None

    updated = service._update_embedded_login_session(
        "session-1",
        status="qr_ready",
        message="stale server QR",
        qr_image_data_url="data:image/png;base64,stale",
        require_server_browser_owner=True,
    )

    assert updated is False
    assert session.status == "desktop_browser"
    assert session.message != "stale server QR"
    assert session.qr_image_data_url == ""


def test_server_finalization_claim_and_desktop_handoff_are_mutually_exclusive(account_module) -> None:
    service, session = _service_with_session(account_module)

    claimed = service._claim_embedded_login_finalization("session-1", owner="server")
    issued, message, handoff = service.issue_desktop_login_handoff("session-1", "user-1")

    assert claimed is True
    assert session.status == "finalizing"
    assert issued is False
    assert handoff is None
    assert "已结束" in message
    assert service._claim_embedded_login_finalization("session-1", owner="server") is False

    second_service, second_session = _service_with_session(account_module)
    issued_first, _, first_handoff = second_service.issue_desktop_login_handoff("session-1", "user-1")
    server_claimed_after_handoff = second_service._claim_embedded_login_finalization(
        "session-1",
        owner="server",
    )

    assert issued_first is True
    assert first_handoff is not None
    assert second_session.status == "desktop_browser"
    assert server_claimed_after_handoff is False


def test_failed_finalization_releases_session_without_overwriting_newer_result(account_module) -> None:
    service, session = _service_with_session(account_module)
    session.manual_browser_active = True
    session.status = "manual_browser"

    claimed = service._claim_embedded_login_finalization("session-1", owner="manual_finalize")
    failed = service._fail_embedded_login_finalization("session-1", "登录态保存失败，请重新授权。")

    assert claimed is True
    assert failed is True
    assert session.status == "failed"
    assert session.message == "登录态保存失败，请重新授权。"
    assert session.ready_event.is_set()

    session.status = "success"
    session.message = "授权成功"
    stale_failure = service._fail_embedded_login_finalization("session-1", "stale failure")

    assert stale_failure is False
    assert session.status == "success"
    assert session.message == "授权成功"


class _FakeQrLocator:
    def __init__(self, *, src: str = "", screenshot: bytes = b"qr-png", count: int = 1) -> None:
        self.src = src
        self.screenshot_bytes = screenshot
        self.count_value = count
        self.wait_calls = []

    @property
    def first(self):
        return self

    def nth(self, index: int):
        assert index == 0
        return self

    async def wait_for(self, **kwargs):
        self.wait_calls.append(kwargs)
        if self.count_value <= 0:
            raise TimeoutError("locator did not appear")

    async def get_attribute(self, name: str):
        assert name == "src"
        return self.src

    async def count(self):
        return self.count_value

    async def is_visible(self):
        return self.count_value > 0

    async def evaluate(self, script: str):
        assert "currentSrc" in script
        return self.src

    async def screenshot(self, **kwargs):
        assert kwargs == {"type": "png"}
        return self.screenshot_bytes


class _FakeQrPage:
    def __init__(self, locator: _FakeQrLocator) -> None:
        self.qr_locator = locator
        self.selectors = []

    def locator(self, selector: str):
        self.selectors.append(selector)
        return self.qr_locator


def test_douyin_qr_extraction_uses_stable_accessibility_selectors(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    qr_data = "data:image/png;base64,new-douyin-qr"
    locator = _FakeQrLocator(src=qr_data)
    page = _FakeQrPage(locator)

    result = asyncio.run(service._extract_embedded_login_qr_data_url(page, "douyin"))

    assert result == qr_data
    assert page.selectors == [account_module.DOUYIN_QR_DATA_SELECTOR]
    selector = page.selectors[0]
    assert "#douyin_login_comp_scan_code" in selector
    assert "aria-label='二维码'" in selector
    assert locator.wait_calls == []


@pytest.mark.parametrize(
    ("platform_key", "expected_selector"),
    [
        ("kuaishou", "KUAISHOU_QR_DATA_SELECTOR"),
        ("xhs", "XHS_QR_DATA_SELECTOR"),
    ],
)
def test_inline_platform_qr_extraction_filters_non_qr_images(
    account_module,
    platform_key: str,
    expected_selector: str,
) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    real_qr = _png_data_url(_qr_png_bytes(f"{platform_key}-login-token"))

    class Candidate:
        def __init__(self, src: str) -> None:
            self.src = src

        async def get_attribute(self, name: str):
            assert name == "src"
            return self.src

    class Candidates:
        values = [Candidate("data:image/png;base64,not-a-qr"), Candidate(real_qr)]

        async def count(self):
            return len(self.values)

        def nth(self, index: int):
            return self.values[index]

    class Page:
        def __init__(self) -> None:
            self.selector = ""

        def locator(self, selector: str):
            self.selector = selector
            return Candidates()

    page = Page()
    extraction_kwargs = {"panel": page} if platform_key == "xhs" else {}
    result = asyncio.run(
        service._extract_embedded_login_qr_data_url(
            page,
            platform_key,
            **extraction_kwargs,
        )
    )

    assert result.startswith("data:image/png;base64,")
    assert service._normalize_decodable_qr_data_url(result)
    assert page.selector == getattr(account_module, expected_selector)


def test_xhs_qr_extraction_is_scoped_to_login_panel(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    promo_qr = _png_data_url(_qr_png_bytes("promo-qr"))
    login_qr = _png_data_url(_qr_png_bytes("xhs-login-token"))

    class Candidate:
        def __init__(self, src: str) -> None:
            self.src = src

        async def get_attribute(self, name: str):
            assert name == "src"
            return self.src

    class Candidates:
        def __init__(self, src: str) -> None:
            self.value = Candidate(src)

        async def count(self):
            return 1

        def nth(self, index: int):
            assert index == 0
            return self.value

    class Region:
        def __init__(self, src: str) -> None:
            self.src = src
            self.selectors = []

        def locator(self, selector: str):
            self.selectors.append(selector)
            return Candidates(self.src)

    page = Region(promo_qr)
    panel = Region(login_qr)
    result = asyncio.run(
        service._extract_embedded_login_qr_data_url(page, "xhs", panel=panel)
    )
    without_panel = asyncio.run(
        service._extract_embedded_login_qr_data_url(page, "xhs")
    )

    import cv2
    import numpy as np

    image = cv2.imdecode(
        np.frombuffer(base64.b64decode(result.split(",", 1)[1]), dtype=np.uint8),
        cv2.IMREAD_GRAYSCALE,
    )
    assert cv2.QRCodeDetector().detectAndDecode(image)[0] == "xhs-login-token"
    assert without_panel == ""
    assert page.selectors == []
    assert panel.selectors == [account_module.XHS_QR_DATA_SELECTOR]


def test_xhs_qr_waits_for_delayed_login_image(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    login_qr = _png_data_url(_qr_png_bytes("delayed-xhs-login"))
    attempts = []

    class Candidate:
        async def get_attribute(self, name: str):
            assert name == "src"
            attempts.append(name)
            return login_qr if len(attempts) >= 3 else ""

    class Candidates:
        async def count(self):
            return 1

        def nth(self, index: int):
            assert index == 0
            return Candidate()

    class Panel:
        def locator(self, selector: str):
            assert selector == account_module.XHS_QR_DATA_SELECTOR
            return Candidates()

        async def screenshot(self, **kwargs):
            raise AssertionError("a delayed real QR must win over the panel screenshot fallback")

    class Page:
        def __init__(self) -> None:
            self.waits = []

        async def wait_for_timeout(self, timeout_ms: int):
            self.waits.append(timeout_ms)

    page = Page()
    result = asyncio.run(service._get_embedded_login_qr_image(page, "xhs", Panel()))

    assert service._normalize_decodable_qr_data_url(result)
    assert len(attempts) == 3
    assert page.waits == [250, 250]


def test_kuaishou_qr_waits_for_delayed_decodable_image(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    login_qr = _png_data_url(_qr_png_bytes("delayed-kuaishou-login"))
    attempts = []

    async def delayed_extract(page, platform_key: str, *, panel=None):
        attempts.append(platform_key)
        return login_qr if len(attempts) >= 3 else ""

    service._extract_embedded_login_qr_data_url = delayed_extract

    class Page:
        def __init__(self) -> None:
            self.waits = []

        async def wait_for_timeout(self, timeout_ms: int):
            self.waits.append(timeout_ms)

    page = Page()
    result = asyncio.run(service._get_embedded_login_qr_image(page, "kuaishou", object()))

    assert result == login_qr
    assert attempts == ["kuaishou", "kuaishou", "kuaishou"]
    assert page.waits == [250, 250]


def test_tencent_qr_uses_visible_current_image_and_fetches_full_resolution(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    qr_bytes = _qr_png_bytes("tencent-login-token")
    requested_urls = []

    class Locator:
        def __init__(self, *, visible: bool, src: str = "") -> None:
            self.visible = visible
            self.src = src

        @property
        def first(self):
            return self

        async def count(self):
            return 1

        async def is_visible(self):
            return self.visible

        async def evaluate(self, script: str):
            assert "currentSrc" in script
            return self.src

        async def get_attribute(self, name: str):
            assert name == "src"
            return self.src

    hidden_old = Locator(visible=False, src="/connect/qrcode/hidden-old")
    visible_current = Locator(visible=True, src="/connect/qrcode/current-token")

    class Frame:
        url = "https://open.weixin.qq.com/connect/qrconnect?appid=test"

        def locator(self, selector: str):
            if selector == "img.js_qrcode_img:visible":
                return visible_current
            return hidden_old

    frame = Frame()

    class Response:
        ok = True
        headers = {"content-type": "image/png", "content-length": str(len(qr_bytes))}

        async def body(self):
            return qr_bytes

    class Request:
        async def get(self, url: str, **kwargs):
            requested_urls.append((url, kwargs))
            return Response()

    class Page:
        url = "https://channels.weixin.qq.com/login.html"
        frames = [frame]
        context = type("Context", (), {"request": Request()})()

        async def wait_for_timeout(self, timeout_ms: int):
            raise AssertionError("visible QR should be found without polling")

    page = Page()
    data_url = asyncio.run(service._extract_embedded_login_qr_data_url(page, "tencent"))
    normalized = service._normalize_decodable_qr_data_url(data_url)

    assert normalized.startswith("data:image/png;base64,")
    assert requested_urls == [
        (
            "https://open.weixin.qq.com/connect/qrcode/current-token",
            {"timeout": 5000, "max_redirects": 0},
        )
    ]


def test_tencent_qr_fetch_rejects_untrusted_or_non_image_content(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    requests = []

    class Response:
        ok = True
        headers = {"content-type": "text/html", "content-length": "100"}

        async def body(self):
            raise AssertionError("non-image response body must not be read")

    class Request:
        async def get(self, url: str, **kwargs):
            requests.append(url)
            return Response()

    page = type("Page", (), {"context": type("Context", (), {"request": Request()})()})()

    untrusted = asyncio.run(
        service._fetch_tencent_qr_data_url(page, "https://example.com/private")
    )
    wrong_type = asyncio.run(
        service._fetch_tencent_qr_data_url(page, "https://open.weixin.qq.com/connect/qrcode/token")
    )

    assert untrusted == ""
    assert wrong_type == ""
    assert requests == ["https://open.weixin.qq.com/connect/qrcode/token"]


def test_tencent_qr_ignores_untrusted_frames(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    valid_qr = _png_data_url(_qr_png_bytes("trusted-tencent-login"))
    touched_frames = []

    class Locator:
        @property
        def first(self):
            return self

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        async def evaluate(self, script: str):
            return {
                "src": valid_qr,
                "complete": True,
                "naturalWidth": 256,
                "naturalHeight": 256,
            }

    class Frame:
        def __init__(self, url: str) -> None:
            self.url = url

        def locator(self, selector: str):
            touched_frames.append(self.url)
            return Locator()

    untrusted = Frame("https://ads.example.com/login")
    trusted = Frame("https://open.weixin.qq.com/connect/qrconnect")
    page = type("Page", (), {"frames": [untrusted, trusted]})()

    selected_frame, _ = asyncio.run(
        service._wait_for_visible_tencent_qr(page, timeout_ms=0)
    )

    assert selected_frame is trusted
    assert touched_frames == [trusted.url]


@pytest.mark.parametrize(
    "content_length",
    [None, "-1", "0", "63", str(6 * 1024 * 1024 + 1), "invalid"],
)
def test_tencent_qr_rejects_unbounded_response_before_reading_body(
    account_module,
    content_length: str | None,
) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)

    class Response:
        ok = True
        url = "https://open.weixin.qq.com/connect/qrcode/token"
        headers = {"content-type": "image/png"}
        if content_length is not None:
            headers["content-length"] = content_length

        async def body(self):
            raise AssertionError("unbounded response body must not be buffered")

    class Request:
        async def get(self, url: str, **kwargs):
            return Response()

    page = type("Page", (), {"context": type("Context", (), {"request": Request()})()})()
    result = asyncio.run(
        service._fetch_tencent_qr_data_url(
            page,
            "https://open.weixin.qq.com/connect/qrcode/token",
        )
    )

    assert result == ""


def test_tencent_qr_redirect_is_not_followed(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    calls = []

    class Response:
        ok = False
        url = "https://open.weixin.qq.com/connect/qrcode/token"
        headers = {"location": "http://127.0.0.1/private"}

        async def body(self):
            raise AssertionError("redirect body must not be read")

    class Request:
        async def get(self, url: str, **kwargs):
            calls.append((url, kwargs))
            return Response()

    page = type("Page", (), {"context": type("Context", (), {"request": Request()})()})()
    result = asyncio.run(
        service._fetch_tencent_qr_data_url(
            page,
            "https://open.weixin.qq.com/connect/qrcode/token",
        )
    )

    assert result == ""
    assert calls == [
        (
            "https://open.weixin.qq.com/connect/qrcode/token",
            {"timeout": 5000, "max_redirects": 0},
        )
    ]


def test_tencent_qr_exception_does_not_log_token(account_module, caplog) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    secret = "secret-qr-token-must-not-leak"

    async def fail_wait(page, *, timeout_ms: int):
        raise RuntimeError(f"https://open.weixin.qq.com/connect/qrcode/{secret}")

    service._wait_for_visible_tencent_qr = fail_wait
    caplog.set_level(logging.DEBUG)
    result = asyncio.run(
        service._extract_embedded_login_qr_data_url(object(), "tencent")
    )

    assert result == ""
    assert secret not in caplog.text


@pytest.mark.parametrize(
    ("platform_key", "state", "now", "last_capture", "expected"),
    [
        ("douyin", "", 11.99, 0.0, False),
        ("douyin", "", 12.0, 0.0, True),
        ("tencent", "unknown", 12.0, 0.0, True),
        ("tencent", "network_error", 12.0, 0.0, True),
        ("tencent", "pending_confirm", 120.0, 0.0, False),
    ],
)
def test_embedded_login_qr_refresh_policy(
    account_module,
    platform_key: str,
    state: str,
    now: float,
    last_capture: float,
    expected: bool,
) -> None:
    assert account_module._should_refresh_embedded_login_qr(
        platform_key,
        state,
        now=now,
        last_capture_ts=last_capture,
    ) is expected


@pytest.mark.parametrize(
    ("visible_selector", "frame_scope", "expected_state"),
    [
        (".js_wx_after_scan", "oauth", "pending_confirm"),
        (".qr-tip", "oauth", "pending_confirm"),
        (".js_wx_after_cancel", "oauth", "cancelled"),
        (".js_refresh_qrcode", "oauth", "expired"),
        (".js_refresh_qrcode_mask", "oauth", "expired"),
        (".refresh-tip", "oauth", "expired"),
        (".qrcode-area .mask.show .refresh-tip", "main", "network_error"),
        (".choose-finder-area", "main", "interaction_required"),
        (".no-account-area", "main", "interaction_required"),
        (".all-banned-area", "main", "interaction_required"),
        (".disabled-tip-area", "main", "interaction_required"),
    ],
)
def test_tencent_login_state_supports_current_and_legacy_dom_without_copy(
    account_module,
    visible_selector: str,
    frame_scope: str,
    expected_state: str,
) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    queried_selectors = []

    class Locator:
        def __init__(self, selector: str) -> None:
            self.selector = selector

        async def count(self) -> int:
            candidates = {
                candidate.strip().removesuffix(":visible")
                for candidate in self.selector.split(",")
            }
            return int(visible_selector in candidates)

    class Frame:
        def __init__(self, url: str, state_selector: str = "") -> None:
            self.url = url
            self.state_selector = state_selector

        def locator(self, selector: str):
            queried_selectors.append(selector)
            if self.state_selector == visible_selector:
                return Locator(selector)
            return Locator("")

    main = Frame(
        "https://channels.weixin.qq.com/login.html",
        visible_selector if frame_scope == "main" else "",
    )
    oauth = Frame(
        "https://open.weixin.qq.com/connect/qrconnect",
        visible_selector if frame_scope == "oauth" else "",
    )
    page = type("Page", (), {"main_frame": main, "frames": [main, oauth]})()

    result = asyncio.run(service._get_tencent_embedded_login_state(page))

    assert result == expected_state
    assert queried_selectors
    assert all("扫描成功" not in selector for selector in queried_selectors)
    assert all("二维码已过期" not in selector for selector in queried_selectors)


def test_tencent_initial_page_bare_refresh_tip_is_not_an_expired_qr(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)

    class Locator:
        def __init__(self, selector: str, visible_selectors: set[str]) -> None:
            self.selector = selector
            self.visible_selectors = visible_selectors

        async def count(self) -> int:
            candidates = {
                candidate.strip().removesuffix(":visible")
                for candidate in self.selector.split(",")
            }
            return int(bool(candidates.intersection(self.visible_selectors)))

    class Frame:
        def __init__(self, url: str, visible_selectors: set[str]) -> None:
            self.url = url
            self.visible_selectors = visible_selectors

        def locator(self, selector: str):
            return Locator(selector, self.visible_selectors)

    # OAuthQrcode currently leaves this child laid out on the initial page even
    # though its parent mask has not entered the ``show`` state.
    main = Frame("https://channels.weixin.qq.com/login.html", {".refresh-tip"})
    oauth = Frame("https://open.weixin.qq.com/connect/qrconnect", set())
    page = type("Page", (), {"main_frame": main, "frames": [main, oauth]})()

    assert asyncio.run(service._get_tencent_embedded_login_state(page)) == "unknown"


def test_tencent_login_state_uses_only_trusted_weixin_frames(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    queried_frames = []

    class Locator:
        def __init__(self, matches: bool) -> None:
            self.matches = matches

        async def count(self) -> int:
            return int(self.matches)

    class Frame:
        def __init__(self, url: str, visible_selector: str = "") -> None:
            self.url = url
            self.visible_selector = visible_selector

        def locator(self, selector: str):
            queried_frames.append(self.url)
            candidates = {
                candidate.strip().removesuffix(":visible")
                for candidate in selector.split(",")
            }
            return Locator(self.visible_selector in candidates)

    main = Frame("https://channels.weixin.qq.com/login")
    untrusted = Frame("https://ads.example.com/frame", ".js_refresh_qrcode")
    trusted_unknown = Frame("https://res.weixin.qq.com/qr-helper")
    trusted = Frame("https://open.weixin.qq.com/connect/qrconnect", ".js_wx_after_scan")
    page = type(
        "Page",
        (),
        {"main_frame": main, "frames": [main, untrusted, trusted_unknown, trusted]},
    )()

    result = asyncio.run(service._get_tencent_embedded_login_state(page))

    assert result == "pending_confirm"
    assert main.url in queried_frames
    assert trusted_unknown.url in queried_frames
    assert trusted.url in queried_frames
    assert untrusted.url not in queried_frames


def test_douyin_non_data_qr_is_captured_from_qr_element_not_whole_panel(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    target_locator = _FakeQrLocator(screenshot=_qr_png_bytes("douyin-element-qr"))

    class ProductionDomPage:
        def __init__(self) -> None:
            self.selectors = []

        def locator(self, selector: str):
            self.selectors.append(selector)
            if selector == account_module.DOUYIN_QR_DATA_SELECTOR:
                return _FakeQrLocator(count=0)
            assert selector == account_module.DOUYIN_QR_TARGET_SELECTOR
            return target_locator

        async def wait_for_timeout(self, timeout_ms: int):
            assert timeout_ms == 800

    page = ProductionDomPage()

    class UnexpectedPanel:
        async def screenshot(self, **kwargs):
            raise AssertionError("the whole login panel should not be captured when QR is visible")

    result = asyncio.run(service._get_embedded_login_qr_image(page, "douyin", UnexpectedPanel()))

    import cv2
    import numpy as np

    normalized_bytes = base64.b64decode(result.split(",", 1)[1])
    normalized_image = cv2.imdecode(np.frombuffer(normalized_bytes, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    assert cv2.QRCodeDetector().detectAndDecode(normalized_image)[0] == "douyin-element-qr"
    assert page.selectors[-1] == account_module.DOUYIN_QR_TARGET_SELECTOR
    assert account_module.DOUYIN_QR_TARGET_SELECTOR == "#animate_qrcode_container"
    assert target_locator.wait_calls == [{"state": "visible", "timeout": 5000}]


def test_qr_normalizer_accepts_real_qr_and_rejects_page_images(account_module) -> None:
    import cv2
    import numpy as np

    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    normalized = service._normalize_decodable_qr_data_url(
        _png_data_url(_qr_png_bytes("real-login-token"))
    )
    assert normalized.startswith("data:image/png;base64,")
    normalized_bytes = base64.b64decode(normalized.split(",", 1)[1])
    normalized_image = cv2.imdecode(
        np.frombuffer(normalized_bytes, dtype=np.uint8),
        cv2.IMREAD_GRAYSCALE,
    )
    assert cv2.QRCodeDetector().detectAndDecode(normalized_image)[0] == "real-login-token"

    page_image = np.full((320, 480, 3), 245, dtype=np.uint8)
    cv2.putText(
        page_image,
        "ACCOUNT MENU",
        (40, 150),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.0,
        (30, 30, 30),
        2,
    )
    success, page_buffer = cv2.imencode(".png", page_image)
    assert success
    assert service._normalize_decodable_qr_data_url(_png_data_url(page_buffer.tobytes())) == ""
    assert service._normalize_decodable_qr_data_url("data:image/png;base64,not-base64") == ""


def test_qr_normalizer_rejects_oversized_base64_before_decoding(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)

    def unexpected_decode(*args, **kwargs):
        raise AssertionError("oversized payload must be rejected before base64 allocation")

    monkeypatch.setattr(account_module.base64, "b64decode", unexpected_decode)
    oversized_payload = "A" * (account_module.EMBEDDED_LOGIN_QR_MAX_BASE64_CHARS + 4)

    assert (
        service._normalize_decodable_qr_data_url(
            f"data:image/png;base64,{oversized_payload}"
        )
        == ""
    )


def test_non_qr_panel_requires_desktop_instead_of_returning_screenshot(account_module) -> None:
    import cv2
    import numpy as np

    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    page_image = np.full((300, 420, 3), 255, dtype=np.uint8)
    cv2.rectangle(page_image, (20, 20), (180, 280), (230, 230, 230), -1)
    success, page_buffer = cv2.imencode(".png", page_image)
    assert success

    class Panel:
        async def screenshot(self, **kwargs):
            assert kwargs == {"type": "png"}
            return page_buffer.tobytes()

    page = type("Page", (), {})()
    with pytest.raises(account_module.EmbeddedLoginDesktopRequiredError) as caught:
        asyncio.run(service._get_embedded_login_qr_image(page, "xhs", Panel()))

    assert caught.value.reason_code == "qr_not_decodable"
    assert caught.value.retryable is True


def test_verification_detector_uses_high_confidence_visible_markers(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    seen_arguments = []
    seen_scripts = []

    class Frame:
        async def evaluate(self, script, arguments):
            seen_scripts.append(script)
            seen_arguments.append(arguments)
            return "text:请完成安全验证"

    page = type("Page", (), {"frames": [Frame()]})()
    reason = asyncio.run(service._get_embedded_login_verification_reason(page, "douyin"))

    assert reason == "douyin:text:请完成安全验证"
    assert "验证码登录" not in seen_arguments[0]["textMarkers"]
    assert "短信验证" not in seen_arguments[0]["textMarkers"]
    assert "document.body?.innerText" not in seen_scripts[0]
    assert "NodeFilter.SHOW_TEXT" in seen_scripts[0]
    assert "Number(style.opacity) <= 0.01" in seen_scripts[0]
    assert "rect.top < window.innerHeight" in seen_scripts[0]
    assert not set(account_module.TENCENT_INTERACTION_REQUIRED_SELECTORS).intersection(
        seen_arguments[0]["selectors"]
    )


def test_douyin_prepare_waits_for_delayed_qr_not_early_logo_container(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)
    events = []

    class Locator:
        def __init__(self, name: str) -> None:
            self.name = name

        @property
        def first(self):
            return self

        async def wait_for(self, **kwargs):
            events.append((self.name, kwargs))
            if self.name == "qr-image":
                assert any(name == "qr-container" for name, _ in events)

    class Page:
        url = "https://creator.douyin.com/"

        async def goto(self, url: str, **kwargs):
            events.append(("goto", kwargs))

        async def wait_for_timeout(self, timeout_ms: int):
            events.append(("timeout", timeout_ms))

        def locator(self, selector: str):
            names = {
                "#douyin_login_comp_flat_panel": "panel",
                account_module.DOUYIN_QR_TARGET_SELECTOR: "qr-container",
                account_module.DOUYIN_QR_DATA_SELECTOR: "qr-image",
            }
            return Locator(names[selector])

    session = account_module.EmbeddedLoginSession(
        session_id="session-1",
        user_id="user-1",
        platform_key="douyin",
        platform_label="抖音",
        account_name="test-account",
    )

    panel, _, _ = asyncio.run(service._prepare_embedded_login_page(Page(), session))

    assert panel.name == "panel"
    assert ("qr-container", {"state": "visible", "timeout": 15000}) in events
    assert ("qr-image", {"state": "visible", "timeout": 15000}) in events
    assert events.index(("qr-container", {"state": "visible", "timeout": 15000})) < events.index(
        ("qr-image", {"state": "visible", "timeout": 15000})
    )


def test_embedded_headless_browser_uses_shm_and_disables_douyin_webgl(account_module) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)

    douyin_args = service._get_embedded_login_launch_args("douyin")
    tencent_args = service._get_embedded_login_launch_args("tencent")

    assert douyin_args == ["--disable-gpu", "--disable-webgl", "--disable-webgl2"]
    assert tencent_args == ["--disable-gpu", "--lang=en-GB"]
    assert "--disable-dev-shm-usage" not in douyin_args


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("Locator.wait_for: Target crashed"), True),
        (RuntimeError("Target page, context or browser has been closed"), True),
        (RuntimeError("Browser disconnected while waiting"), True),
        (RuntimeError("Executable doesn't exist"), False),
        (TimeoutError("Target crashed after timeout"), True),
        (TimeoutError("Locator.wait_for exceeded 15000ms"), False),
    ],
)
def test_embedded_browser_retry_classifier(account_module, error: Exception, expected: bool) -> None:
    service = account_module.PublishAccountService.__new__(account_module.PublishAccountService)

    assert service._is_retryable_embedded_browser_error(error) is expected


def test_embedded_runtime_retries_crashed_browser_and_skips_douyin_stealth(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    base_social_media = importlib.import_module("social_upload.su_utils.base_social_media")
    service, session = _service_with_session(account_module, status="starting")
    events = []

    class FakePage:
        url = "https://creator.douyin.com/"

    class FakeContext:
        async def add_init_script(self, **kwargs):
            events.append(("permission_script", kwargs))

        async def new_page(self):
            events.append("new_page")
            return FakePage()

    class FakeBrowser:
        def __init__(self, name: str, *, crash: bool):
            self.name = name
            self.crash = crash
            self.connected = True

        async def new_context(self, **kwargs):
            events.append((self.name, "new_context", kwargs))
            if self.crash:
                raise RuntimeError("BrowserType.launch: Target page, context or browser has been closed")
            return FakeContext()

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False
            events.append((self.name, "close"))

    class FakeChromium:
        def __init__(self):
            self.launch_count = 0
            self.browsers = []

        async def launch(self, **kwargs):
            self.launch_count += 1
            browser = FakeBrowser(
                f"browser-{self.launch_count}",
                crash=self.launch_count == 1,
            )
            self.browsers.append(browser)
            events.append((browser.name, "launch", kwargs))
            return browser

    chromium = FakeChromium()
    playwright = type("FakePlaywright", (), {"chromium": chromium})()

    async def unexpected_stealth(context):
        raise AssertionError("Douyin embedded QR must not install the shared stealth script")

    async def prepare_page(page, active_session):
        events.append("prepare")
        return object(), page.url, "请扫码"

    async def snapshot(session_id, context, page):
        events.append(("snapshot", session_id))

    async def capture_qr(page, platform_key, panel):
        events.append(("capture", platform_key))
        return "data:image/png;base64,qr"

    real_launch_options = login_handlers.get_browser_launch_options
    shared_memory = tmp_path / "dev-shm"
    shared_memory.mkdir()

    def build_launch_options(**kwargs):
        return real_launch_options(
            **kwargs,
            platform="linux",
            process_environ={"KB_PLAYWRIGHT_TEMP_DIR": str(tmp_path / "tmp")},
            dev_shm_dir=shared_memory,
            resolve_executable=False,
        )

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", build_launch_options)
    monkeypatch.setattr(base_social_media, "set_init_script", unexpected_stealth)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_snapshot_embedded_login_runtime", snapshot)
    monkeypatch.setattr(service, "_get_embedded_login_qr_image", capture_qr)

    runtime = asyncio.run(
        service._initialize_embedded_login_runtime(
            playwright=playwright,
            session=session,
            session_id=session.session_id,
        )
    )

    assert runtime is not None
    assert chromium.launch_count == 2
    for browser in chromium.browsers:
        launch_event = next(item for item in events if item[:2] == (browser.name, "launch"))
        assert launch_event[2]["ignore_default_args"] == ["--disable-dev-shm-usage"]
        assert "--disable-dev-shm-usage" not in launch_event[2]["args"]
    assert ("browser-1", "close") in events
    assert any(item[0] == "permission_script" for item in events if isinstance(item, tuple))
    assert chromium.browsers[0].connected is False
    assert chromium.browsers[1].connected is True
    assert runtime[0] is chromium.browsers[1]
    assert runtime[-1] == "data:image/png;base64,qr"


def test_embedded_runtime_closes_browser_and_stops_on_visible_security_verification(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service, session = _service_with_session(account_module, status="starting")
    events = []

    class FakePage:
        url = "https://creator.douyin.com/"

    class FakeContext:
        async def add_init_script(self, **kwargs):
            return None

        async def new_page(self):
            return FakePage()

    class FakeBrowser:
        connected = True

        async def new_context(self, **kwargs):
            return FakeContext()

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False
            events.append("closed")

    class FakeChromium:
        launch_count = 0

        async def launch(self, **kwargs):
            self.launch_count += 1
            return FakeBrowser()

    chromium = FakeChromium()
    playwright = type("FakePlaywright", (), {"chromium": chromium})()

    async def prepare_page(page, active_session):
        return object(), page.url, "请扫码"

    async def detect_verification(page, platform_key):
        return "douyin:text:请完成安全验证"

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", lambda **kwargs: kwargs)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_get_embedded_login_verification_reason", detect_verification)

    with pytest.raises(account_module.EmbeddedLoginDesktopRequiredError) as caught:
        asyncio.run(
            service._initialize_embedded_login_runtime(
                playwright=playwright,
                session=session,
                session_id=session.session_id,
            )
        )

    assert caught.value.retryable is False
    assert chromium.launch_count == 1
    assert events == ["closed"]


def test_embedded_runtime_maps_prepare_timeout_verification_page_to_desktop_required(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service, session = _service_with_session(account_module, status="starting")
    events = []

    class FakePage:
        url = "https://creator.douyin.com/verify"

    class FakeContext:
        async def add_init_script(self, **kwargs):
            return None

        async def new_page(self):
            return FakePage()

    class FakeBrowser:
        connected = True

        async def new_context(self, **kwargs):
            return FakeContext()

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False
            events.append("closed")

    class FakeChromium:
        launch_count = 0

        async def launch(self, **kwargs):
            self.launch_count += 1
            return FakeBrowser()

    chromium = FakeChromium()
    playwright = type("FakePlaywright", (), {"chromium": chromium})()

    async def prepare_page(page, active_session):
        raise TimeoutError("QR container was replaced by verification page")

    async def detect_verification(page, platform_key):
        return "douyin:selector:[class*='secsdk-captcha']"

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", lambda **kwargs: kwargs)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_get_embedded_login_verification_reason", detect_verification)

    with pytest.raises(account_module.EmbeddedLoginDesktopRequiredError) as caught:
        asyncio.run(
            service._initialize_embedded_login_runtime(
                playwright=playwright,
                session=session,
                session_id=session.session_id,
            )
        )

    assert caught.value.reason_code == "douyin:selector:[class*='secsdk-captcha']"
    assert caught.value.retryable is False
    assert chromium.launch_count == 1
    assert events == ["closed"]


def test_embedded_runtime_retries_one_fresh_browser_for_undecodable_qr(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service, session = _service_with_session(account_module, status="starting")
    browsers = []
    capture_count = 0

    class FakePage:
        url = "https://creator.douyin.com/"

    class FakeContext:
        async def add_init_script(self, **kwargs):
            return None

        async def new_page(self):
            return FakePage()

    class FakeBrowser:
        connected = True

        async def new_context(self, **kwargs):
            return FakeContext()

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False

    class FakeChromium:
        async def launch(self, **kwargs):
            browser = FakeBrowser()
            browsers.append(browser)
            return browser

    async def prepare_page(page, active_session):
        return object(), page.url, "请扫码"

    async def no_verification(page, platform_key):
        return ""

    async def snapshot(session_id, context, page):
        return None

    async def capture(page, platform_key, panel):
        nonlocal capture_count
        capture_count += 1
        if capture_count == 1:
            raise account_module.EmbeddedLoginDesktopRequiredError(
                "qr_not_decodable",
                retryable=True,
            )
        return "data:image/png;base64,valid-on-second-browser"

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", lambda **kwargs: kwargs)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_get_embedded_login_verification_reason", no_verification)
    monkeypatch.setattr(service, "_snapshot_embedded_login_runtime", snapshot)
    monkeypatch.setattr(service, "_get_embedded_login_qr_image", capture)

    runtime = asyncio.run(
        service._initialize_embedded_login_runtime(
            playwright=type("Playwright", (), {"chromium": FakeChromium()})(),
            session=session,
            session_id=session.session_id,
        )
    )

    assert runtime is not None
    assert capture_count == 2
    assert len(browsers) == 2
    assert browsers[0].connected is False
    assert browsers[1].connected is True


def test_embedded_runtime_does_not_label_two_undecodable_qrs_as_security_verification(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service, session = _service_with_session(account_module, status="starting")
    browsers = []

    class FakePage:
        url = "https://creator.douyin.com/"

    class FakeContext:
        async def add_init_script(self, **kwargs):
            return None

        async def new_page(self):
            return FakePage()

    class FakeBrowser:
        connected = True

        async def new_context(self, **kwargs):
            return FakeContext()

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False

    class FakeChromium:
        async def launch(self, **kwargs):
            browser = FakeBrowser()
            browsers.append(browser)
            return browser

    async def prepare_page(page, active_session):
        return object(), page.url, "请扫码"

    async def no_verification(page, platform_key):
        return ""

    async def snapshot(session_id, context, page):
        return None

    async def reject_capture(page, platform_key, panel):
        raise account_module.EmbeddedLoginDesktopRequiredError(
            "qr_not_decodable",
            retryable=True,
        )

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", lambda **kwargs: kwargs)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_get_embedded_login_verification_reason", no_verification)
    monkeypatch.setattr(service, "_snapshot_embedded_login_runtime", snapshot)
    monkeypatch.setattr(service, "_get_embedded_login_qr_image", reject_capture)

    with pytest.raises(RuntimeError, match="not decodable after a fresh-browser retry"):
        asyncio.run(
            service._initialize_embedded_login_runtime(
                playwright=type("Playwright", (), {"chromium": FakeChromium()})(),
                session=session,
                session_id=session.session_id,
            )
        )

    assert len(browsers) == 2
    assert all(browser.connected is False for browser in browsers)


def test_server_worker_exposes_desktop_required_as_terminal_without_persisting(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    playwright_module = importlib.import_module("playwright.async_api")
    service, session = _service_with_session(account_module, status="starting")
    service._runtime_cookie_dir = tmp_path
    persist_calls = []

    class FakePlaywrightContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    async def require_desktop(**kwargs):
        raise account_module.EmbeddedLoginDesktopRequiredError("douyin:text:安全验证")

    async def unexpected_persist(*args, **kwargs):
        persist_calls.append((args, kwargs))
        raise AssertionError("desktop-required sessions must not persist an account")

    monkeypatch.setattr(playwright_module, "async_playwright", lambda: FakePlaywrightContext())
    monkeypatch.setattr(service, "_initialize_embedded_login_runtime", require_desktop)
    monkeypatch.setattr(service, "_persist_embedded_login_result", unexpected_persist)

    asyncio.run(service._run_embedded_login_session(session.session_id))

    assert session.status == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS
    assert session.message == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
    assert session.qr_image_data_url == ""
    assert session.ready_event.is_set()
    assert persist_calls == []
    assert service._claim_embedded_login_finalization(session.session_id, owner="server") is False

    success, _ = service.cancel_embedded_login_session(session.session_id, session.user_id)
    assert success is True
    assert session.cancel_event.is_set()
    assert session.status == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS


def test_web_tencent_account_selection_hands_off_without_guessing_an_account(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    playwright_module = importlib.import_module("playwright.async_api")
    service, session = _service_with_session(
        account_module,
        status="starting",
        platform_key="tencent",
        platform_label="视频号",
    )
    service._runtime_cookie_dir = tmp_path
    events = []

    class FakePlaywrightContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    class FakeBrowser:
        connected = True

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False
            events.append("browser_closed")

    class FakePage:
        url = "https://channels.weixin.qq.com/login.html"

        def is_closed(self):
            return False

    browser = FakeBrowser()
    page = FakePage()

    async def initialize(**kwargs):
        return (
            browser,
            object(),
            page,
            object(),
            page.url,
            "请使用微信扫码",
            "data:image/png;base64,qr",
        )

    async def account_selection(_page):
        events.append("account_selection_detected")
        return "interaction_required"

    async def unexpected_snapshot(*args, **kwargs):
        raise AssertionError("Web must hand off before persisting account-selection state")

    async def unexpected_persist(*args, **kwargs):
        raise AssertionError("Web must not guess or persist a Video Account")

    monkeypatch.setattr(playwright_module, "async_playwright", lambda: FakePlaywrightContext())
    monkeypatch.setattr(service, "_initialize_embedded_login_runtime", initialize)
    monkeypatch.setattr(service, "_get_tencent_embedded_login_state", account_selection)
    monkeypatch.setattr(service, "_snapshot_embedded_login_runtime", unexpected_snapshot)
    monkeypatch.setattr(service, "_persist_embedded_login_result", unexpected_persist)

    asyncio.run(service._run_embedded_login_session(session.session_id))

    assert session.status == account_module.EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS
    assert session.message == account_module.TENCENT_ACCOUNT_INTERACTION_REQUIRED_MESSAGE
    assert session.qr_image_data_url == ""
    assert session.ready_event.is_set()
    assert events == ["account_selection_detected", "browser_closed"]
    assert browser.connected is False


def test_embedded_runtime_does_not_retry_after_desktop_handoff(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    service, session = _service_with_session(account_module, status="starting")

    class FakeBrowser:
        connected = True

        async def new_context(self, **kwargs):
            session.manual_browser_active = True
            raise RuntimeError("Target crashed")

        def is_connected(self):
            return self.connected

        async def close(self):
            self.connected = False

    class FakeChromium:
        launch_count = 0

        async def launch(self, **kwargs):
            self.launch_count += 1
            return FakeBrowser()

    chromium = FakeChromium()
    playwright = type("FakePlaywright", (), {"chromium": chromium})()
    monkeypatch.setattr(login_handlers, "get_browser_launch_options", lambda **kwargs: kwargs)

    runtime = asyncio.run(
        service._initialize_embedded_login_runtime(
            playwright=playwright,
            session=session,
            session_id=session.session_id,
        )
    )

    assert runtime is None
    assert chromium.launch_count == 1


@pytest.mark.parametrize(
    ("platform_key", "platform_label", "expected_args"),
    [
        ("kuaishou", "快手", ["--disable-gpu", "--lang=en-GB"]),
        ("xhs", "小红书", ["--disable-gpu"]),
        ("tencent", "视频号", ["--disable-gpu", "--lang=en-GB"]),
    ],
)
def test_non_douyin_embedded_runtime_keeps_shared_init_script_and_uses_dev_shm(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    platform_key: str,
    platform_label: str,
    expected_args: list[str],
) -> None:
    login_handlers = importlib.import_module("social_upload.login_handlers")
    base_social_media = importlib.import_module("social_upload.su_utils.base_social_media")
    service, session = _service_with_session(account_module, status="starting")
    session.platform_key = platform_key
    session.platform_label = platform_label
    page = type("FakePage", (), {"url": "https://creator.xiaohongshu.com/"})()
    launch_options = []
    init_calls = []

    class FakeContext:
        async def new_page(self):
            return page

    context = FakeContext()

    class FakeBrowser:
        async def new_context(self, **kwargs):
            return context

        def is_connected(self):
            return True

        async def close(self):
            return None

    class FakeChromium:
        async def launch(self, **kwargs):
            launch_options.append(kwargs)
            return FakeBrowser()

    playwright = type("FakePlaywright", (), {"chromium": FakeChromium()})()

    async def apply_init_script(active_context):
        init_calls.append(active_context)
        return active_context

    async def prepare_page(active_page, active_session):
        return object(), active_page.url, "请扫码"

    async def snapshot(session_id, active_context, active_page):
        return None

    async def capture_qr(active_page, platform_key, panel):
        return "data:image/png;base64,qr"

    real_launch_options = login_handlers.get_browser_launch_options
    shared_memory = tmp_path / "dev-shm"
    shared_memory.mkdir()

    def build_launch_options(**kwargs):
        return real_launch_options(
            **kwargs,
            platform="linux",
            process_environ={"KB_PLAYWRIGHT_TEMP_DIR": str(tmp_path / "tmp")},
            dev_shm_dir=shared_memory,
            resolve_executable=False,
        )

    monkeypatch.setattr(login_handlers, "get_browser_launch_options", build_launch_options)
    monkeypatch.setattr(base_social_media, "set_init_script", apply_init_script)
    monkeypatch.setattr(service, "_prepare_embedded_login_page", prepare_page)
    monkeypatch.setattr(service, "_snapshot_embedded_login_runtime", snapshot)
    monkeypatch.setattr(service, "_get_embedded_login_qr_image", capture_qr)

    runtime = asyncio.run(
        service._initialize_embedded_login_runtime(
            playwright=playwright,
            session=session,
            session_id=session.session_id,
        )
    )

    assert runtime is not None
    assert init_calls == [context]
    assert len(launch_options) == 1
    assert launch_options[0]["args"] == expected_args
    assert launch_options[0]["ignore_default_args"] == ["--disable-dev-shm-usage"]
    assert {launch_options[0]["env"][key] for key in ("TMPDIR", "TEMP", "TMP")} == {
        str(tmp_path / "tmp")
    }


def test_open_browser_route_offloads_blocking_service_call(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publish_router = importlib.import_module("app.api.routers.publish")
    calls = []

    def open_browser(session_id: str, user_id: str):
        return True, "ok"

    async def fake_run_in_threadpool(func, *args):
        calls.append((func, args))
        return func(*args)

    monkeypatch.setattr(publish_router, "get_current_user_id", lambda request: "user-1")
    monkeypatch.setattr(publish_router.account_service, "open_embedded_login_session_in_browser", open_browser)
    monkeypatch.setattr(publish_router, "run_in_threadpool", fake_run_in_threadpool)

    result = asyncio.run(publish_router.open_account_login_session_in_browser("session-1", object()))

    assert result == {"success": True, "message": "ok"}
    assert calls == [(open_browser, ("session-1", "user-1"))]


def test_open_browser_route_does_not_expose_internal_exception(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    publish_router = importlib.import_module("app.api.routers.publish")

    async def failed_run_in_threadpool(func, *args):
        raise RuntimeError("BrowserType.launch /app/private/chrome --secret")

    monkeypatch.setattr(publish_router, "get_current_user_id", lambda request: "user-1")
    monkeypatch.setattr(publish_router, "run_in_threadpool", failed_run_in_threadpool)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(publish_router.open_account_login_session_in_browser("session-1", object()))

    assert caught.value.status_code == 500
    assert "BrowserType.launch" not in str(caught.value.detail)
    assert "/app/private" not in str(caught.value.detail)
    assert "扫描当前二维码" in str(caught.value.detail)


def test_windows_local_helper_auto_reveals_on_verification_and_persists_account(
    account_module,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import io

    service, session = _service_with_session(account_module, status="starting")
    service._runtime_cookie_dir = tmp_path
    session.allow_local_browser_handoff = True

    fake_helper = tmp_path / "desktop_publish.py"
    fake_helper.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(service, "_resolve_local_publish_agent_script", lambda: fake_helper)

    written_commands: list[str] = []
    seen_statuses: list[str] = []

    original_update = service._update_embedded_login_session

    def record_update(sid: str, **kwargs):
        if "status" in kwargs and kwargs["status"]:
            seen_statuses.append(str(kwargs["status"]))
        return original_update(sid, **kwargs)

    monkeypatch.setattr(service, "_update_embedded_login_session", record_update)

    class RecordingStdin:
        def write(self, data: str) -> int:
            written_commands.append(data.strip())
            return len(data)

        def flush(self) -> None:
            return None

    events_stdout = "\n".join(
        [
            'KB_DESKTOP_LOGIN_EVENT_JSON={"seq":1,"status":"qr_ready","message":"请扫码","qr_image_data_url":"data:image/png;base64,AAA"}',
            'KB_DESKTOP_LOGIN_EVENT_JSON={"seq":2,"status":"desktop_required","message":"需要验证","can_reveal":true}',
            'KB_DESKTOP_LOGIN_EVENT_JSON={"seq":3,"status":"browser_visible","message":"请在已打开的本机浏览器中完成安全验证。","can_reveal":false}',
            "KB_DESKTOP_PUBLISH_RESULT_JSON=" + json.dumps({"status": "completed", "storage_state": _valid_storage_state()}),
        ]
    ) + "\n"

    class FakePopen:
        def __init__(self, *args, **kwargs):
            self.stdin = RecordingStdin()
            self.stdout = io.StringIO(events_stdout)

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            return None

    persisted_calls = []

    async def fake_persist(platform_key, account_name, storage_state_json, user_id, target_account_id):
        persisted_calls.append((platform_key, account_name, user_id, target_account_id))
        return True, "账号已在本机完成验证并保存", {"id": "acc-local-1"}

    monkeypatch.setattr(account_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(service, "_persist_locally_validated_desktop_login_result", fake_persist)

    service._run_local_host_login_session_thread(session.session_id)

    assert '{"command": "reveal"}' in written_commands
    assert "desktop_required" not in seen_statuses
    assert "browser_visible" in seen_statuses
    assert session.status == "success"
    assert session.account_id == "acc-local-1"
    assert persisted_calls == [("douyin", "test-account", "user-1", "")]
