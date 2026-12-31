"""Publish account persistence and workflow service backed by SQLite."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterator, List, TypeVar
from urllib.parse import urljoin, urlparse

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.sensitive_crypto import decrypt_sensitive_text, encrypt_sensitive_text


logger = logging.getLogger(__name__)

DOUYIN_QR_TARGET_SELECTOR = "#animate_qrcode_container"
DOUYIN_QR_DATA_SELECTOR = ", ".join(
    (
        "#douyin_login_comp_scan_code img[aria-label='二维码']",
        "#animate_qrcode_container img[aria-label='二维码']",
        "#animate_qrcode_container img[src^='data:image/png']",
        "#douyin_login_comp_flat_panel img[class*='qrcode_img']",
    )
)
KUAISHOU_QR_DATA_SELECTOR = "img[alt='qrcode'][src^='data:image/']:visible"
XHS_QR_DATA_SELECTOR = "img[src^='data:image/']:visible"
TENCENT_QR_DATA_SELECTORS = (
    "img.js_qrcode_img:visible",
    "img.web_qrcode_img:visible",
    "img.qrcode:visible",
)
TENCENT_INTERACTION_REQUIRED_SELECTORS = (
    ".choose-finder-area",
    ".no-account-area",
    ".all-banned-area",
    ".disabled-tip-area",
    ".finder-account-list",
    ".account-list",
)
TENCENT_MAIN_LOGIN_STATE_SELECTORS = (
    ("interaction_required", TENCENT_INTERACTION_REQUIRED_SELECTORS),
    # The current OAuthQrcode shell applies ``show`` only when loading the
    # embedded WeChat login frame failed.  A bare child ``.refresh-tip`` can
    # still satisfy Playwright's :visible check while its mask is inactive, so
    # the top page must use this full state-bearing selector.
    ("network_error", (".qrcode-area .mask.show .refresh-tip",)),
)
TENCENT_OAUTH_LOGIN_STATE_SELECTORS = (
    ("interaction_required", TENCENT_INTERACTION_REQUIRED_SELECTORS),
    ("cancelled", (".js_wx_after_cancel",)),
    # The current WeChat iframe reveals its refresh button/mask when the QR can
    # no longer be used.  ``.refresh-tip`` keeps compatibility with the older
    # iframe DOM, but is deliberately never evaluated in the top page.
    ("expired", (".js_refresh_qrcode", ".js_refresh_qrcode_mask", ".refresh-tip")),
    ("pending_confirm", (".js_wx_after_scan", ".qr-tip", ".web_qrcode_msg_icon_success", "#wx_after_scan", ".status_succ")),
)
EMBEDDED_LOGIN_QR_MAX_BYTES = 6 * 1024 * 1024
EMBEDDED_LOGIN_QR_MAX_BASE64_CHARS = ((EMBEDDED_LOGIN_QR_MAX_BYTES + 2) // 3) * 4
EMBEDDED_LOGIN_QR_MAX_DATA_HEADER_CHARS = 128
EMBEDDED_LOGIN_QR_REFRESH_SECONDS = 12.0

EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS = "desktop_required"
EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE = "当前账号需要安全验证，请下载并使用桌面版完成授权。"
TENCENT_ACCOUNT_INTERACTION_REQUIRED_MESSAGE = (
    "该微信需要继续选择或处理视频号账号，请使用桌面版按页面提示完成授权。"
)
EMBEDDED_LOGIN_VERIFICATION_TEXT_MARKERS = (
    "请完成安全验证",
    "请先完成验证",
    "安全限制",
    "身份验证",
    "设备验证",
    "账号安全验证",
    "真人验证",
    "请完成拼图",
    "拖动滑块",
    "滑动滑块",
    "操作过于频繁",
    "访问过于频繁",
    "登录环境异常",
    "环境存在风险",
    "当前网络存在风险",
    "账号存在风险",
    "请使用常用设备",
    "安全校验",
    "人机验证",
    "complete the security verification",
    "security verification required",
    "verify your identity",
)
EMBEDDED_LOGIN_VERIFICATION_SELECTORS = (
    "iframe[src*='captcha']",
    "iframe[src*='verify']",
    "[id*='captcha']",
    "[class*='captcha']",
    "[class*='geetest']",
    "[class*='secsdk-captcha']",
    "[class*='slide-verify']",
    "[class*='slider-verify']",
    "[data-e2e*='captcha']",
)


class EmbeddedLoginDesktopRequiredError(RuntimeError):
    """Stop server-side QR login and direct the user to the desktop app."""

    def __init__(self, reason_code: str, *, retryable: bool = False) -> None:
        super().__init__(reason_code)
        self.reason_code = str(reason_code or "desktop_required")
        self.retryable = bool(retryable)


def _should_refresh_embedded_login_qr(
    platform_key: str,
    tencent_login_state: str,
    *,
    now: float,
    last_capture_ts: float,
    interval_seconds: float = EMBEDDED_LOGIN_QR_REFRESH_SECONDS,
) -> bool:
    """Return whether the visible QR should be refreshed without racing phone confirmation."""

    if now - last_capture_ts < max(float(interval_seconds), 0.0):
        return False
    return not (
        str(platform_key or "").strip().lower() == "tencent"
        and str(tencent_login_state or "").strip().lower() == "pending_confirm"
    )

# The local flow may spend up to 200 seconds waiting for a QR scan and then
# another five minutes in an interactive platform challenge. Keep the one-time
# in-memory handoff valid slightly longer than the desktop helper's end-to-end
# deadline so a legitimate late verification can still be persisted.
DESKTOP_LOGIN_HANDOFF_TTL_SECONDS = 600
DESKTOP_STORAGE_STATE_MAX_BYTES = 1024 * 1024
DESKTOP_STORAGE_STATE_MAX_COOKIES = 500
DESKTOP_STORAGE_STATE_MAX_ORIGINS = 200

# Desktop login is completed by a browser running on the user's computer.  The
# server deliberately does not replay the returned session against a protected
# platform page: doing so would turn a local login into a second login from the
# server's public IP.  Instead, accept cookies only for the platform that is
# already bound to the one-time handoff session.  A leading cookie-domain dot is
# ignored and subdomains of these registrable domains are allowed.
DESKTOP_STORAGE_COOKIE_DOMAIN_SUFFIXES = {
    "douyin": ("douyin.com", "bytedance.com", "snssdk.com"),
    "kuaishou": ("kuaishou.com", "gifshow.com"),
    "xhs": ("xiaohongshu.com",),
    "tencent": ("weixin.qq.com", "qq.com"),
}

SYSTEM_STATUS_PENDING = "未验证"
SYSTEM_STATUS_OK = "正常"
SYSTEM_STATUS_INVALID = "失效"

PLATFORM_LABELS = {
    "douyin": "抖音",
    "kuaishou": "快手",
    "xhs": "小红书",
    "tencent": "视频号",
}

PLATFORM_KEYS = {
    "douyin": "douyin",
    "抖音": "douyin",
    "kuaishou": "kuaishou",
    "快手": "kuaishou",
    "xhs": "xhs",
    "小红书": "xhs",
    "tencent": "tencent",
    "视频号": "tencent",
}

PLATFORM_TYPES = {
    "xhs": 1,
    "tencent": 2,
    "douyin": 3,
    "kuaishou": 4,
}

PLATFORM_CREATOR_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/manage",
    "kuaishou": "https://cp.kuaishou.com/article/manage/video",
    "xhs": "https://creator.xiaohongshu.com/new/note-manager",
    "tencent": "https://channels.weixin.qq.com/platform/post/list",
}

PLATFORM_SESSION_WARMUP_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "kuaishou": "https://cp.kuaishou.com/article/publish/video",
    "xhs": "https://creator.xiaohongshu.com/creator-micro/content/upload",
    "tencent": "https://channels.weixin.qq.com/platform/post/create",
}

T = TypeVar("T")


@dataclass
class EmbeddedLoginSession:
    session_id: str
    user_id: str
    platform_key: str
    platform_label: str
    account_name: str
    mode: str = "create"
    target_account_id: str = ""
    status: str = "starting"
    message: str = "Initializing QR login session"
    qr_image_data_url: str = ""
    supported_embedded: bool = False
    poll_interval_ms: int = 2000
    account_id: str = ""
    current_url: str = ""
    latest_storage_state_json: str = ""
    manual_browser_active: bool = False
    allow_local_browser_handoff: bool = False
    local_reveal_callback: Callable[[], bool] | None = field(default=None, repr=False)
    desktop_handoff_token_hash: str = ""
    desktop_handoff_expires_at_ts: float = 0.0
    desktop_handoff_used: bool = False
    created_at_ts: float = field(default_factory=time.time)
    updated_at_ts: float = field(default_factory=time.time)
    ready_event: threading.Event = field(default_factory=threading.Event, repr=False)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)


class PublishAccountService:
    """Manage publish accounts with DB persistence and legacy login adapters."""

    def __init__(self) -> None:
        self._runtime_cookie_dir = get_data_dir() / "cookies" / "publish_accounts"
        self._runtime_cookie_dir.mkdir(parents=True, exist_ok=True)
        self._legacy_accounts_file = Path(__file__).resolve().parents[2] / "libs" / "social_upload" / "accounts.json"
        self._legacy_cookies_dir = Path(__file__).resolve().parents[2] / "libs" / "social_upload" / "cookies"
        self._embedded_login_sessions: Dict[str, EmbeddedLoginSession] = {}
        self._embedded_login_sessions_lock = threading.Lock()
        self._active_view_works_accounts: set[str] = set()
        self._active_view_works_lock = threading.Lock()
        init_local_db()
        self._migrate_legacy_accounts_if_needed()

    @staticmethod
    def _resolve_user_id(user_id: str | None) -> str:
        return str(user_id or "default_user").strip() or "default_user"

    @staticmethod
    def _store_storage_state_json(storage_state_json: str) -> str:
        return encrypt_sensitive_text(storage_state_json)

    @staticmethod
    def _load_storage_state_json(storage_state_json: str) -> str:
        return decrypt_sensitive_text(storage_state_json)

    def list_accounts(self, user_id: str = "default_user") -> List[Dict[str, Any]]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, platform, account_name, status, created_at, updated_at, last_validated_at, last_error
                FROM publish_accounts
                WHERE user_id = ?
                ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC, id DESC
                """,
                (resolved_user_id,),
            ).fetchall()
        return [self._row_to_public_item(row) for row in rows]

    def get_account(self, account_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        target_id = str(account_id or "").strip()
        if not target_id:
            return None
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, platform, account_name, status, storage_state_json, created_at, updated_at, last_validated_at, last_error
                FROM publish_accounts
                WHERE id = ? AND user_id = ?
                """,
                (target_id, resolved_user_id),
            ).fetchone()
        return self._row_to_internal_item(row) if row else None

    def supports_embedded_login(self, platform: str) -> bool:
        return self._normalize_platform(platform) in {"douyin", "xhs", "kuaishou", "tencent"}

    def start_embedded_login_session(
        self,
        platform: str,
        account_name: str,
        account_id: str | None = None,
        user_id: str = "default_user",
        login_mode: str = "embedded",
        *,
        allow_local_browser_handoff: bool = False,
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        self._prune_embedded_login_sessions()
        resolved_user_id = self._resolve_user_id(user_id)
        normalized_login_mode = str(login_mode or "embedded").strip().lower()
        if normalized_login_mode not in {"embedded", "desktop"}:
            return False, "不支持的账号授权模式", None
        target_account_id = str(account_id or "").strip()
        mode = "reauthorize" if target_account_id else "create"
        if target_account_id:
            existing_account = self.get_account(target_account_id, resolved_user_id)
            if not existing_account:
                return False, "账号不存在", None
            platform_key = existing_account["platform_key"]
            label = existing_account["platform"]
            normalized_name = existing_account["account_name"]
        else:
            existing_account = None
            platform_key = self._normalize_platform(platform)
            label = PLATFORM_LABELS.get(platform_key, platform)
            normalized_name = str(account_name or "").strip()
            if not platform_key:
                return False, f"Unsupported platform: {platform}", None
            if not normalized_name:
                return False, "Account name is required", None
        if not self.supports_embedded_login(platform_key):
            return False, f"{label} 暂不支持站内扫码，当前测试版仅开放抖音、小红书、快手和视频号。", None

        if not target_account_id:
            with get_connection() as conn:
                exists = conn.execute(
                    """
                    SELECT id
                    FROM publish_accounts
                    WHERE user_id = ? AND platform = ? AND account_name = ?
                    """,
                    (resolved_user_id, platform_key, normalized_name),
                ).fetchone()
                if exists:
                    return False, f"{label} 账号 '{normalized_name}' 已存在", None

        use_local_host_helper = bool(
            normalized_login_mode == "embedded"
            and allow_local_browser_handoff
            and self._can_use_local_host_publish_helper()
        )
        session = EmbeddedLoginSession(
            session_id=uuid.uuid4().hex,
            user_id=resolved_user_id,
            platform_key=platform_key,
            platform_label=label,
            account_name=normalized_name,
            mode=mode,
            target_account_id=target_account_id,
            status="starting",
            message="正在准备二维码，请稍候...",
            supported_embedded=True,
            allow_local_browser_handoff=use_local_host_helper,
        )
        with self._embedded_login_sessions_lock:
            self._embedded_login_sessions[session.session_id] = session
        if normalized_login_mode == "desktop":
            session.message = "已准备本机浏览器授权，请稍候..."
            session.updated_at_ts = time.time()
            current = self._serialize_embedded_login_session(session)
            return True, current["message"], current
        runner_target = (
            self._run_local_host_login_session_thread
            if use_local_host_helper
            else self._run_embedded_login_session_thread
        )
        threading.Thread(
            target=runner_target,
            args=(session.session_id,),
            daemon=True,
        ).start()
        session.ready_event.wait(timeout=15)
        current = self.get_embedded_login_session(session.session_id, resolved_user_id)
        if not current:
            return False, "二维码会话初始化失败", None
        return True, current["message"], current

    def get_embedded_login_session(self, session_id: str, user_id: str = "default_user") -> Dict[str, Any] | None:
        self._prune_embedded_login_sessions()
        target_id = str(session_id or "").strip()
        if not target_id:
            return None
        resolved_user_id = self._resolve_user_id(user_id)
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return None
            return self._serialize_embedded_login_session(session)

    def cancel_embedded_login_session(self, session_id: str, user_id: str = "default_user") -> tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(str(session_id or "").strip())
            if not session or session.user_id != resolved_user_id:
                return False, "二维码会话不存在"
            if session.status == "finalizing":
                return False, "授权结果正在保存，当前无法取消。"
            session.cancel_event.set()
            if session.status not in {
                "success",
                "failed",
                "expired",
                "cancelled",
                EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
            }:
                session.status = "cancelled"
                session.message = "已取消扫码登录"
                session.updated_at_ts = time.time()
            session.ready_event.set()
        return True, "已取消扫码登录"

    def open_embedded_login_session_in_browser(self, session_id: str, user_id: str = "default_user") -> tuple[bool, str]:
        target_id = str(session_id or "").strip()
        if not target_id:
            return False, "二维码会话不存在"
        resolved_user_id = self._resolve_user_id(user_id)
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return False, "二维码会话不存在"
            local_reveal = session.local_reveal_callback
            if callable(local_reveal):
                revealed = local_reveal()
                if revealed:
                    session.status = "browser_visible"
                    session.message = f"已在本机桌面弹出 {session.platform_label} 验证窗口，请在浏览器中完成验证。"
                    session.qr_image_data_url = ""
                    session.updated_at_ts = time.time()
                    return True, session.message
            if session.status == EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS:
                return False, EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
            # A server-side headed browser is only usable when this process owns an
            # interactive desktop.  Production Linux containers normally do not.
            # Reject before changing the session state so the existing headless QR
            # browser keeps running and the QR code remains scannable.
            if not self._has_interactive_browser_display():
                return False, "服务器不能代为打开可见浏览器，请直接扫描当前二维码。"
            platform_key = session.platform_key
            platform_label = session.platform_label
            account_name = session.account_name
            current_url = session.current_url or self._get_embedded_login_default_url(platform_key)
            storage_state_json = session.latest_storage_state_json

        start_event = threading.Event()
        start_result: Dict[str, Any] = {"success": False, "message": ""}
        threading.Thread(
            target=self._open_embedded_login_session_browser_thread,
            args=(target_id, platform_key, platform_label, account_name, current_url, storage_state_json, start_event, start_result),
            daemon=True,
        ).start()
        start_event.wait(timeout=12)
        if not start_result.get("success"):
            start_result["cancelled"] = True
            return False, "未能打开可见浏览器，请继续扫描当前二维码或稍后重试。"
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                start_result["cancelled"] = True
                return False, "二维码会话不存在"
            if session.status == EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS:
                start_result["cancelled"] = True
                return False, EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
            session.manual_browser_active = True
            session.status = "manual_browser"
            session.message = "已切换到浏览器处理，请在浏览器完成验证。"
            session.updated_at_ts = time.time()
        return True, str(start_result.get("message") or f"已在浏览器中打开 {platform_label} 登录页面，请继续手动处理验证。")

    @staticmethod
    def _has_interactive_browser_display() -> bool:
        if sys.platform.startswith("win") or sys.platform == "darwin":
            return True
        return bool(str(os.environ.get("DISPLAY") or "").strip() or str(os.environ.get("WAYLAND_DISPLAY") or "").strip())

    @staticmethod
    def _resolve_local_publish_agent_script() -> Path | None:
        candidates: list[Path] = []
        for env_key in ("KB_ASCII_APP_ROOT", "KB_AI_APP_ROOT", "KB_PHYSICAL_APP_ROOT"):
            raw = str(os.environ.get(env_key) or "").strip()
            if raw:
                candidates.append(Path(raw) / "desktop" / "publish_agent" / "desktop_publish.py")
        candidates.append(Path(__file__).resolve().parents[3] / "desktop" / "publish_agent" / "desktop_publish.py")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    def _can_use_local_host_publish_helper(self) -> bool:
        return bool(
            self._has_interactive_browser_display()
            and self._resolve_local_publish_agent_script() is not None
        )

    def issue_desktop_login_handoff(
        self,
        session_id: str,
        user_id: str = "default_user",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        target_id = str(session_id or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not target_id:
            return False, "二维码会话不存在", None

        token = secrets.token_urlsafe(48)
        token_hash = self._hash_desktop_handoff_token(token)
        now_ts = time.time()
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return False, "二维码会话不存在", None
            if session.cancel_event.is_set() or session.status in {
                "success",
                "cancelled",
                "expired",
                "desktop_browser",
                "finalizing",
                "manual_browser",
            }:
                return False, "当前授权会话已结束，请重新发起授权", None
            session.desktop_handoff_token_hash = token_hash
            session.desktop_handoff_expires_at_ts = now_ts + DESKTOP_LOGIN_HANDOFF_TTL_SECONDS
            session.desktop_handoff_used = False
            # The desktop browser becomes the single owner of this login attempt.
            # This stops the server headless browser without marking the session
            # cancelled and avoids two independent browsers racing to persist it.
            session.manual_browser_active = True
            session.status = "desktop_browser"
            session.message = "已切换到本机浏览器，请在电脑上完成扫码授权。"
            session.qr_image_data_url = ""
            session.updated_at_ts = now_ts
            session.ready_event.set()
            platform_key = session.platform_key
            account_name = session.account_name

        return True, "已准备本机浏览器授权", {
            "session_id": target_id,
            "platform_key": platform_key,
            "account_name": account_name,
            "handoff_token": token,
            "expires_in_seconds": DESKTOP_LOGIN_HANDOFF_TTL_SECONDS,
        }

    def complete_desktop_login_handoff(
        self,
        session_id: str,
        handoff_token: str,
        storage_state: Any,
        user_id: str = "default_user",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        target_id = str(session_id or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        valid_state, state_message, _ = self._canonicalize_desktop_storage_state(storage_state)
        if not valid_state:
            return False, state_message, None

        token_hash = self._hash_desktop_handoff_token(handoff_token)
        now_ts = time.time()
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return False, "桌面授权会话不存在", None
            if session.status in {
                "success",
                "cancelled",
                "expired",
                EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
            }:
                return False, "当前授权会话已结束，请重新发起授权", None
            if session.desktop_handoff_used or not session.desktop_handoff_token_hash:
                return False, "桌面授权令牌已使用或无效", None
            if session.desktop_handoff_expires_at_ts < now_ts:
                session.desktop_handoff_token_hash = ""
                return False, "桌面授权令牌已过期，请重新打开本机浏览器", None
            if not hmac.compare_digest(session.desktop_handoff_token_hash, token_hash):
                return False, "桌面授权令牌无效", None

            domain_valid, domain_message, platform_storage_state = (
                self._sanitize_desktop_storage_state_for_platform(
                    session.platform_key,
                    storage_state,
                )
            )
            if not domain_valid:
                return False, domain_message, None

            valid_state, state_message, storage_state_json = (
                self._canonicalize_desktop_storage_state(platform_storage_state)
            )
            if not valid_state:
                return False, state_message, None

            source_cookie_count = len(storage_state.get("cookies") or [])
            retained_cookie_count = len(platform_storage_state["cookies"])
            if retained_cookie_count != source_cookie_count:
                logger.info(
                    "Filtered %s unrelated desktop login cookies for platform=%s",
                    source_cookie_count - retained_cookie_count,
                    session.platform_key,
                )

            # Consume before validation/persistence so concurrent or replayed
            # completion requests cannot write the same login state twice.
            session.desktop_handoff_used = True
            session.desktop_handoff_token_hash = ""
            session.desktop_handoff_expires_at_ts = 0.0
            session.status = "finalizing"
            session.message = "本机扫码及校验已完成，正在安全保存账号状态。"
            session.latest_storage_state_json = storage_state_json
            session.manual_browser_active = True
            session.cancel_event.set()
            session.updated_at_ts = now_ts
            platform_key = session.platform_key
            account_name = session.account_name
            target_account_id = session.target_account_id

        if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            success, message, account = loop.run_until_complete(
                self._persist_locally_validated_desktop_login_result(
                    platform_key,
                    account_name,
                    storage_state_json,
                    resolved_user_id,
                    target_account_id,
                )
            )
        except Exception:
            logger.exception("Failed to persist desktop publish login for platform=%s", platform_key)
            success, message, account = False, "本机登录态保存失败，请重新授权。", None
        finally:
            loop.close()
            asyncio.set_event_loop(None)

        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return False, "桌面授权会话不存在", None
            session.status = "success" if success else "failed"
            session.message = message
            session.account_id = account["id"] if success and account else ""
            session.latest_storage_state_json = storage_state_json
            session.desktop_handoff_token_hash = ""
            session.desktop_handoff_expires_at_ts = 0.0
            session.desktop_handoff_used = True
            session.updated_at_ts = time.time()
            session.ready_event.set()
            session_payload = self._serialize_embedded_login_session(session)
        return success, message, session_payload

    @staticmethod
    def _hash_desktop_handoff_token(token: str) -> str:
        return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()

    @staticmethod
    def _canonicalize_desktop_storage_state(storage_state: Any) -> tuple[bool, str, str]:
        if not isinstance(storage_state, dict):
            return False, "本机浏览器返回的登录态格式无效", ""
        cookies = storage_state.get("cookies")
        origins = storage_state.get("origins", [])
        if not isinstance(cookies, list) or not isinstance(origins, list):
            return False, "本机浏览器返回的登录态格式无效", ""
        if not cookies:
            return False, "本机浏览器未检测到登录 Cookie，请完成扫码后再试", ""
        if len(cookies) > DESKTOP_STORAGE_STATE_MAX_COOKIES or len(origins) > DESKTOP_STORAGE_STATE_MAX_ORIGINS:
            return False, "本机浏览器返回的登录态数据过多", ""

        for cookie in cookies:
            if not isinstance(cookie, dict):
                return False, "本机浏览器返回的 Cookie 格式无效", ""
            for field_name, max_length in (("name", 1024), ("value", 16384), ("domain", 512), ("path", 2048)):
                value = cookie.get(field_name)
                if not isinstance(value, str) or not value or len(value) > max_length:
                    return False, "本机浏览器返回的 Cookie 格式无效", ""

        for origin in origins:
            if not isinstance(origin, dict):
                return False, "本机浏览器返回的站点存储格式无效", ""
            origin_url = origin.get("origin")
            local_storage = origin.get("localStorage", [])
            if not isinstance(origin_url, str) or not origin_url.startswith(("https://", "http://")):
                return False, "本机浏览器返回的站点存储格式无效", ""
            if not isinstance(local_storage, list):
                return False, "本机浏览器返回的站点存储格式无效", ""

        try:
            canonical = json.dumps(
                {"cookies": cookies, "origins": origins},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False, "本机浏览器返回的登录态无法解析", ""
        if len(canonical.encode("utf-8")) > DESKTOP_STORAGE_STATE_MAX_BYTES:
            return False, "本机浏览器返回的登录态超过大小限制", ""
        return True, "", canonical

    @staticmethod
    def _merge_storage_states_preserving_auth(
        base_state: Any,
        updated_state: Any,
    ) -> dict[str, Any]:
        """Merge updated post-verification/post-publish cookies & localStorage without losing valid existing cookies."""

        base_cookies = base_state.get("cookies") if isinstance(base_state, dict) else []
        base_origins = base_state.get("origins") if isinstance(base_state, dict) else []
        new_cookies = updated_state.get("cookies") if isinstance(updated_state, dict) else []
        new_origins = updated_state.get("origins") if isinstance(updated_state, dict) else []

        now_ts = time.time()
        cookie_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        for item in list(base_cookies or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            domain = str(item.get("domain") or "")
            path = str(item.get("path") or "/")
            if not name or not domain:
                continue
            expires = item.get("expires")
            if isinstance(expires, (int, float)) and 0 < float(expires) < now_ts:
                continue
            cookie_map[(name, domain, path)] = dict(item)

        for item in list(new_cookies or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            domain = str(item.get("domain") or "")
            path = str(item.get("path") or "/")
            if not name or not domain:
                continue
            key = (name, domain, path)
            expires = item.get("expires")
            if isinstance(expires, (int, float)) and 0 < float(expires) < now_ts:
                cookie_map.pop(key, None)
                continue
            cookie_map[key] = dict(item)

        origin_map: dict[str, dict[str, str]] = {}
        for entry in list(base_origins or []):
            if not isinstance(entry, dict):
                continue
            origin_url = str(entry.get("origin") or "").strip()
            if not origin_url.startswith(("http://", "https://")):
                continue
            kv = origin_map.setdefault(origin_url, {})
            for ls_item in list(entry.get("localStorage") or []):
                if isinstance(ls_item, dict) and ls_item.get("name"):
                    kv[str(ls_item["name"])] = str(ls_item.get("value") or "")

        for entry in list(new_origins or []):
            if not isinstance(entry, dict):
                continue
            origin_url = str(entry.get("origin") or "").strip()
            if not origin_url.startswith(("http://", "https://")):
                continue
            kv = origin_map.setdefault(origin_url, {})
            for ls_item in list(entry.get("localStorage") or []):
                if isinstance(ls_item, dict) and ls_item.get("name"):
                    kv[str(ls_item["name"])] = str(ls_item.get("value") or "")

        merged_origins = [
            {
                "origin": origin_url,
                "localStorage": [{"name": k, "value": v} for k, v in kv.items()],
            }
            for origin_url, kv in origin_map.items()
        ]
        return {
            "cookies": list(cookie_map.values()),
            "origins": merged_origins,
        }

    def sync_account_storage_state_after_publish(
        self,
        account_id: str,
        candidate_storage_state: Any,
        user_id: str = "default_user",
    ) -> bool:
        """Persist refreshed cookies & device-verification tokens produced during local/desktop publishing."""

        resolved_user_id = self._resolve_user_id(user_id)
        account = self.get_account(account_id, resolved_user_id)
        if not account:
            return False

        if isinstance(candidate_storage_state, str):
            raw_text = candidate_storage_state.strip()
            if not raw_text:
                return False
            try:
                parsed_candidate = json.loads(raw_text)
            except (TypeError, ValueError):
                return False
        elif isinstance(candidate_storage_state, dict):
            parsed_candidate = candidate_storage_state
        else:
            return False

        base_state: dict[str, Any] = {"cookies": [], "origins": []}
        existing_raw = str(account.get("storage_state_json") or "").strip()
        if existing_raw:
            try:
                loaded_base = json.loads(existing_raw)
                if isinstance(loaded_base, dict):
                    base_state = loaded_base
            except (TypeError, ValueError):
                pass

        merged_state = self._merge_storage_states_preserving_auth(base_state, parsed_candidate)
        domain_ok, _, platform_state = self._sanitize_desktop_storage_state_for_platform(
            account["platform_key"],
            merged_state,
        )
        if not domain_ok:
            return False
        canon_ok, _, canonical_json = self._canonicalize_desktop_storage_state(platform_state)
        if not canon_ok or not canonical_json:
            return False

        now_str = self._now()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE publish_accounts
                SET storage_state_json = ?,
                    status = ?,
                    updated_at = ?,
                    last_validated_at = ?,
                    last_error = ''
                WHERE id = ? AND user_id = ?
                """,
                (
                    self._store_storage_state_json(canonical_json),
                    SYSTEM_STATUS_OK,
                    now_str,
                    now_str,
                    account_id,
                    resolved_user_id,
                ),
            )
        return True

    @staticmethod
    def _desktop_storage_domain_matches(
        raw_domain: Any,
        allowed_suffixes: tuple[str, ...],
    ) -> bool:
        normalized_domain = str(raw_domain or "").strip().lower().lstrip(".").rstrip(".")
        return bool(normalized_domain) and any(
            normalized_domain == suffix or normalized_domain.endswith(f".{suffix}")
            for suffix in allowed_suffixes
        )

    @staticmethod
    def _sanitize_desktop_storage_state_for_platform(
        platform_key: str,
        storage_state: Any,
    ) -> tuple[bool, str, dict[str, Any]]:
        """Keep only browser state owned by the handoff session's platform.

        Creator pages can set harmless cookies for analytics, media CDNs, or
        embedded support services. Rejecting the entire browser context when
        any such cookie is present makes a valid QR login fail. Filtering keeps
        that normal browser behavior compatible without allowing another
        platform's cookies or local storage to be persisted with the account.
        """

        normalized_platform = str(platform_key or "").strip().lower()
        allowed_suffixes = DESKTOP_STORAGE_COOKIE_DOMAIN_SUFFIXES.get(normalized_platform)
        if not allowed_suffixes:
            return False, "桌面授权会话的平台不受支持", {"cookies": [], "origins": []}

        cookies = storage_state.get("cookies") if isinstance(storage_state, dict) else None
        origins = storage_state.get("origins", []) if isinstance(storage_state, dict) else None
        if not isinstance(cookies, list) or not cookies or not isinstance(origins, list):
            return False, "本机浏览器返回的登录态格式无效", {"cookies": [], "origins": []}

        platform_cookies = [
            dict(cookie)
            for cookie in cookies
            if isinstance(cookie, dict)
            and PublishAccountService._desktop_storage_domain_matches(
                cookie.get("domain"),
                allowed_suffixes,
            )
        ]
        if not platform_cookies:
            return False, "本机浏览器返回了不属于当前平台的 Cookie", {"cookies": [], "origins": []}

        platform_origins = []
        for origin in origins:
            if not isinstance(origin, dict):
                continue
            hostname = urlparse(str(origin.get("origin") or "")).hostname
            if PublishAccountService._desktop_storage_domain_matches(hostname, allowed_suffixes):
                platform_origins.append(dict(origin))

        return True, "", {"cookies": platform_cookies, "origins": platform_origins}

    @staticmethod
    def _validate_desktop_storage_cookie_domains(
        platform_key: str,
        storage_state: Any,
    ) -> tuple[bool, str]:
        """Return whether the state contains cookies for its bound platform."""

        valid, message, _ = PublishAccountService._sanitize_desktop_storage_state_for_platform(
            platform_key,
            storage_state,
        )
        return valid, message

    def finalize_embedded_login_session(self, session_id: str, user_id: str = "default_user") -> tuple[bool, str, Dict[str, Any] | None]:
        target_id = str(session_id or "").strip()
        if not target_id:
            return False, "二维码会话不存在", None
        resolved_user_id = self._resolve_user_id(user_id)
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(target_id)
            if not session or session.user_id != resolved_user_id:
                return False, "二维码会话不存在", None
            platform_key = session.platform_key
            account_name = session.account_name
            current_url = session.current_url or self._get_embedded_login_default_url(platform_key)
            storage_state_json = session.latest_storage_state_json

        if not storage_state_json.strip():
            return False, "当前会话还没有可用登录态，请先完成扫码或浏览器验证。", None

        success, message, _account = self._run_finalize_embedded_login_session_sync(
            session_id=target_id,
            platform_key=platform_key,
            account_name=account_name,
            current_url=current_url,
            storage_state_json=storage_state_json,
            user_id=resolved_user_id,
        )
        current = self.get_embedded_login_session(target_id, resolved_user_id)
        return success, message, current

    async def add_account(self, platform: str, account_name: str, user_id: str = "default_user") -> tuple[bool, str, Dict[str, Any] | None]:
        resolved_user_id = self._resolve_user_id(user_id)
        platform_key = self._normalize_platform(platform)
        label = PLATFORM_LABELS.get(platform_key, platform)
        normalized_name = str(account_name or "").strip()
        if not platform_key:
            return False, f"不支持的平台: {platform}", None
        if not normalized_name:
            return False, "账号名称不能为空", None

        with get_connection() as conn:
            exists = conn.execute(
                """
                SELECT id
                FROM publish_accounts
                WHERE user_id = ? AND platform = ? AND account_name = ?
                """,
                (resolved_user_id, platform_key, normalized_name),
            ).fetchone()
            if exists:
                return False, f"{label} 账号 '{normalized_name}' 已存在", None

        temp_cookie_path = self._runtime_cookie_dir / f"login_{platform_key}_{uuid.uuid4().hex}.json"
        try:
            success = await self._run_login(platform_key, temp_cookie_path)
            if not success or not temp_cookie_path.exists():
                return False, f"账号 {normalized_name} 登录失败", None

            storage_state_json = temp_cookie_path.read_text(encoding="utf-8")
            now_str = self._now()
            account_id = uuid.uuid4().hex[:8]

            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO publish_accounts (
                        id, user_id, platform, account_name, status, storage_state_json,
                        created_at, updated_at, last_validated_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '')
                    """,
                    (
                        account_id,
                        resolved_user_id,
                        platform_key,
                        normalized_name,
                        SYSTEM_STATUS_PENDING,
                        self._store_storage_state_json(storage_state_json),
                        now_str,
                        now_str,
                    ),
                )

            account = self.get_account(account_id, resolved_user_id)
            return True, f"账号 {normalized_name} 登录成功", account
        except Exception as exc:
            return False, f"登录失败: {exc}", None
        finally:
            temp_cookie_path.unlink(missing_ok=True)

    async def reauthorize_account(self, account_id: str, user_id: str = "default_user") -> tuple[bool, str, Dict[str, Any] | None]:
        resolved_user_id = self._resolve_user_id(user_id)
        account = self.get_account(account_id, resolved_user_id)
        if not account:
            return False, "账号不存在", None

        temp_cookie_path = self._runtime_cookie_dir / f"reauth_{account['platform_key']}_{uuid.uuid4().hex}.json"
        try:
            success = await self._run_login(account["platform_key"], temp_cookie_path)
            if not success or not temp_cookie_path.exists():
                return False, f"账号 {account['account_name']} 重新登录失败", None

            storage_state_json = temp_cookie_path.read_text(encoding="utf-8")
            now_str = self._now()
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE publish_accounts
                    SET storage_state_json = ?, status = ?, updated_at = ?, last_error = ''
                    WHERE id = ? AND user_id = ?
                    """,
                    (self._store_storage_state_json(storage_state_json), SYSTEM_STATUS_PENDING, now_str, account_id, resolved_user_id),
                )
            results = await self.validate_accounts([account_id], resolved_user_id)
            if results:
                status = results[0]["status"]
                if status == SYSTEM_STATUS_OK:
                    message = f"账号 {account['account_name']} 重新登录成功，并已自动校验状态"
                else:
                    message = f"账号 {account['account_name']} 重新登录成功，但当前状态为{status}"
            else:
                message = f"账号 {account['account_name']} 重新登录成功"
            return True, message, self.get_account(account_id, resolved_user_id)
        except Exception as exc:
            return False, f"重新登录失败: {exc}", None
        finally:
            temp_cookie_path.unlink(missing_ok=True)

    def delete_account(self, account_id: str, user_id: str = "default_user") -> tuple[bool, str]:
        target_id = str(account_id or "").strip()
        if not target_id:
            return False, "账号ID不能为空"
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            deleted = conn.execute(
                "DELETE FROM publish_accounts WHERE id = ? AND user_id = ?",
                (target_id, resolved_user_id),
            ).rowcount
        if deleted == 0:
            return False, "账号不存在"
        return True, "账号已删除"

    def clear_accounts(self, user_id: str = "default_user") -> tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(1) AS count FROM publish_accounts WHERE user_id = ?",
                (resolved_user_id,),
            ).fetchone()
            count = int(row["count"]) if row else 0
            conn.execute("DELETE FROM publish_accounts WHERE user_id = ?", (resolved_user_id,))
        return True, f"已清空所有账号（共{count}个）"

    async def validate_accounts(self, account_ids: List[str], user_id: str = "default_user") -> List[Dict[str, str]]:
        from social_upload.account_validator import check_cookie

        resolved_user_id = self._resolve_user_id(user_id)
        semaphore = asyncio.Semaphore(4)

        async def _validate_one(account_id: str) -> Optional[Dict[str, str]]:
            account = self.get_account(account_id, resolved_user_id)
            if not account:
                return None

            platform_key = account["platform_key"]
            validated_at = self._now()
            if not account["storage_state_json"].strip():
                status = SYSTEM_STATUS_INVALID
                message = "登录态为空，需要重新登录"
                self._update_account_validation(account_id, resolved_user_id, status, validated_at, message)
                return {
                    "account_name": account["account_name"],
                    "platform": account["platform"],
                    "status": status,
                    "message": message,
                }

            async with semaphore:
                try:
                    with self._materialized_storage_state(
                        account["storage_state_json"], f"validate_{account_id}"
                    ) as cookie_file:
                        is_valid = await self._run_async_in_worker(
                            lambda cf=cookie_file, pk=platform_key: check_cookie(
                                PLATFORM_TYPES[pk], cf, preview=False
                            )
                        )
                    status = SYSTEM_STATUS_OK if is_valid else SYSTEM_STATUS_INVALID
                    message = "Cookie有效" if is_valid else "Cookie已失效，需要重新登录"
                except Exception as exc:
                    status = SYSTEM_STATUS_INVALID
                    message = f"验证失败: {exc}"

            self._update_account_validation(
                account_id, resolved_user_id, status, validated_at, "" if status == SYSTEM_STATUS_OK else message
            )
            return {
                "account_name": account["account_name"],
                "platform": account["platform"],
                "status": status,
                "message": message,
            }

        settled = await asyncio.gather(*(_validate_one(aid) for aid in account_ids))
        return [item for item in settled if item is not None]

    async def publish_video(
        self,
        video_path: str,
        title: str,
        tags: List[str] | str,
        account_ids: List[str],
        cover_path: str | None = None,
        enable_cover: bool = False,
        publish_at: datetime | str | None = None,
        declaration_type: str | None = None,
        user_id: str = "default_user",
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> Dict[str, Dict[str, str]]:
        from social_upload.su_utils.cover_utils import extract_first_frame, prepare_video_with_cover
        from social_upload.video_publisher import publish_to_platform

        prepared_tags = self._normalize_tags(tags)
        publish_date = self._normalize_publish_at(publish_at)
        final_video = video_path
        final_cover = cover_path
        if enable_cover and cover_path:
            final_video, final_cover = prepare_video_with_cover(video_path, cover_path)
        elif not cover_path:
            final_cover = extract_first_frame(video_path)

        resolved_user_id = self._resolve_user_id(user_id)
        results: Dict[str, Dict[str, str]] = {}
        total_accounts = len(account_ids)

        def emit_progress(stage: str, current: int, account: dict[str, Any] | None = None, message: str = "") -> None:
            if progress_callback is None:
                return
            try:
                progress_callback(
                    {
                        "stage": stage,
                        "current": current,
                        "total": total_accounts,
                        "account_name": str((account or {}).get("account_name") or ""),
                        "platform": str((account or {}).get("platform_key") or (account or {}).get("platform") or ""),
                        "message": message,
                    }
                )
            except Exception:
                pass

        for index, account_id in enumerate(account_ids, start=1):
            account = self.get_account(account_id, resolved_user_id)
            if not account:
                emit_progress("account_missing", index, None, "Account not found, skipped")
                continue

            if not account["storage_state_json"].strip():
                message = "登录态为空，需要重新扫码授权"
                self._mark_account_invalid_for_publish_failure(account_id, resolved_user_id, message)
                results[account["account_name"]] = {
                    "platform": account["platform_key"],
                    "status": "失败",
                    "message": message,
                }
                emit_progress("account_done", index, account, message)
                continue

            try:
                emit_progress("account_start", index, account)
                original_state_text = account["storage_state_json"].strip()
                with self._materialized_storage_state(account["storage_state_json"], f"publish_{account_id}") as cookie_file:
                    try:
                        status, message = await self._run_async_in_worker(
                            lambda: publish_to_platform(
                                platform=account["platform_key"],
                                account_name=account["account_name"],
                                cookie_file=cookie_file,
                                video_path=final_video,
                                title=title,
                                tags=prepared_tags,
                                thumbnail_path=final_cover,
                                publish_date=publish_date,
                                declaration_type=declaration_type,
                            )
                        )
                    finally:
                        try:
                            cookie_path_obj = Path(cookie_file)
                            if cookie_path_obj.is_file():
                                updated_state_text = cookie_path_obj.read_text(encoding="utf-8").strip()
                                if updated_state_text and updated_state_text != original_state_text:
                                    self.sync_account_storage_state_after_publish(
                                        account_id,
                                        updated_state_text,
                                        resolved_user_id,
                                    )
                        except Exception:
                            logger.debug("Ignored post-publish cookie sync error for account=%s", account_id, exc_info=True)
                if self._should_mark_account_invalid_from_publish_failure(status, message):
                    self._mark_account_invalid_for_publish_failure(account_id, resolved_user_id, message)
                results[account["account_name"]] = {
                    "platform": account["platform_key"],
                    "status": status,
                    "message": message,
                }
                emit_progress("account_done", index, account, message)
            except Exception as exc:
                message = str(exc)
                if self._should_mark_account_invalid_from_publish_failure("失败", message):
                    self._mark_account_invalid_for_publish_failure(account_id, resolved_user_id, message)
                results[account["account_name"]] = {
                    "platform": account["platform_key"],
                    "status": "失败",
                    "message": message,
                }
                emit_progress("account_done", index, account, message)

        return results

    def open_account_works(self, account_id: str, user_id: str = "default_user") -> tuple[bool, str]:
        resolved_user_id = self._resolve_user_id(user_id)
        account = self.get_account(account_id, resolved_user_id)
        if not account:
            return False, "账号不存在"

        raw_storage_state = account["storage_state_json"].strip()
        if not raw_storage_state:
            return False, "登录态为空，需要重新扫码授权"

        creator_url = PLATFORM_CREATOR_URLS.get(account["platform_key"])
        if not creator_url:
            return False, f"当前平台暂不支持查看作品: {account['platform']}"

        try:
            parsed_state = json.loads(raw_storage_state)
        except json.JSONDecodeError:
            return False, "登录态格式异常，请重新扫码授权"

        valid_domain, domain_msg, sanitized_state = self._sanitize_desktop_storage_state_for_platform(
            account["platform_key"],
            parsed_state,
        )
        if not valid_domain:
            return False, domain_msg or "登录态已失效，请重新扫码授权"

        active_Lock = getattr(self, "_active_view_works_lock", None)
        active_set = getattr(self, "_active_view_works_accounts", None)
        lock_key = f"{resolved_user_id}:{account['id']}"
        if active_Lock is not None and active_set is not None:
            with active_Lock:
                if lock_key in active_set:
                    return True, f"{account['platform']}作品页正在打开或已经在本机浏览器打开。"
                active_set.add(lock_key)

        opened_event = threading.Event()
        open_error: list[str] = []

        def runner() -> None:
            if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                from social_upload.view_works import open_account_works as run_view_works

                loop.run_until_complete(
                    run_view_works(
                        platform_key=account["platform_key"],
                        account_name=account["account_name"],
                        storage_state=sanitized_state,
                        on_opened=opened_event.set,
                    )
                )
            except Exception as exc:
                logger.warning("Local view-works browser failed for account=%s", account["id"], exc_info=True)
                open_error.append(str(exc))
                opened_event.set()
            finally:
                if active_Lock is not None and active_set is not None:
                    with active_Lock:
                        active_set.discard(lock_key)
                loop.close()
                asyncio.set_event_loop(None)

        threading.Thread(target=runner, daemon=True, name=f"kb-view-works-{account['id']}").start()
        opened_event.wait(timeout=20.0)
        if open_error:
            return False, "本机浏览器打开作品页失败，请稍后重试。"
        return True, f"已在本机浏览器打开 {account['account_name']} 的{account['platform']}作品页"

    async def _run_login(self, platform_key: str, target_path: Path) -> bool:
        from social_upload.login_handlers import douyin_login, kuaishou_login, tencent_login, xhs_login

        login_handlers = {
            "douyin": douyin_login,
            "kuaishou": kuaishou_login,
            "xhs": xhs_login,
            "tencent": tencent_login,
        }
        handler = login_handlers.get(platform_key)
        if not handler:
            raise ValueError(f"不支持的平台: {platform_key}")
        return await self._run_async_in_worker(lambda: handler(str(target_path)))

    async def _run_async_in_worker(self, coroutine_factory: Callable[[], Awaitable[T]]) -> T:
        def runner() -> T:
            if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                return loop.run_until_complete(coroutine_factory())
            finally:
                loop.close()
                asyncio.set_event_loop(None)

        return await asyncio.to_thread(runner)

    async def _open_account_works_browser(
        self,
        *,
        account_name: str,
        platform_key: str,
        platform_label: str,
        creator_url: str,
        storage_state_json: str,
    ) -> None:
        from playwright.async_api import async_playwright
        from social_upload.login_handlers import get_browser_launch_options
        from social_upload.su_utils.base_social_media import set_init_script

        with self._materialized_storage_state(storage_state_json, f"view_{platform_key}") as cookie_file:
            async with async_playwright() as playwright:
                options = get_browser_launch_options(headless=False)
                browser = await playwright.chromium.launch(**options)
                context = await browser.new_context(storage_state=cookie_file)
                context = await set_init_script(context)
                page = await context.new_page()
                warmup_url = PLATFORM_SESSION_WARMUP_URLS.get(platform_key)
                if warmup_url:
                    try:
                        await page.goto(warmup_url, wait_until="domcontentloaded")
                        await page.wait_for_timeout(1200)
                    except Exception:
                        pass
                await page.goto(creator_url, wait_until="domcontentloaded")
                await page.wait_for_timeout(1200)
                try:
                    await page.evaluate(
                        "(titleSuffix) => { document.title = `${document.title} - ${titleSuffix}` }",
                        f"[{platform_label}]{account_name}",
                    )
                except Exception:
                    pass
                # Keep the browser alive until the user closes it manually.
                while True:
                    if page.is_closed():
                        break
                    try:
                        await page.wait_for_timeout(1000)
                    except Exception:
                        break

    def _run_local_host_login_session_thread(self, session_id: str) -> None:
        """Run single-browser local QR login with instant in-place window reveal on challenge."""
        session = self._get_embedded_login_session_object(session_id)
        if not session:
            return
        helper_script = self._resolve_local_publish_agent_script()
        if helper_script is None:
            self._run_embedded_login_session_thread(session_id)
            return

        login_event_marker = "KB_DESKTOP_LOGIN_EVENT_JSON="
        result_marker = "KB_DESKTOP_PUBLISH_RESULT_JSON="
        payload_path = self._runtime_cookie_dir / f"local_qr_{session.platform_key}_{uuid.uuid4().hex}.json"
        backend_root = Path(__file__).resolve().parents[2]
        helper_env = dict(os.environ)
        helper_env["PYTHONUTF8"] = "1"
        helper_env["PYTHONIOENCODING"] = "utf-8"
        helper_env.setdefault("KB_DESKTOP_BACKEND_ROOT", str(backend_root))
        helper_env.setdefault("KB_DESKTOP_BACKEND_LIBS", str(backend_root / "libs"))

        proc: subprocess.Popen[str] | None = None
        stdin_lock = threading.Lock()
        stop_cancel_watcher = threading.Event()
        result_payload: Dict[str, Any] | None = None

        def send_helper_command(command_name: str) -> bool:
            target_proc = proc
            if target_proc is None or target_proc.poll() is not None or target_proc.stdin is None:
                return False
            with stdin_lock:
                try:
                    target_proc.stdin.write(json.dumps({"command": command_name}) + "\n")
                    target_proc.stdin.flush()
                    return True
                except Exception:
                    return False

        def cancel_watcher() -> None:
            while not stop_cancel_watcher.is_set():
                active = self._get_embedded_login_session_object(session_id)
                if not active or active.cancel_event.is_set():
                    send_helper_command("cancel")
                    target_proc = proc
                    if target_proc is not None and target_proc.poll() is None:
                        stop_cancel_watcher.wait(2.5)
                        if target_proc.poll() is None:
                            try:
                                target_proc.terminate()
                            except Exception:
                                pass
                    return
                stop_cancel_watcher.wait(0.2)

        try:
            payload_path.write_text(
                json.dumps(
                    {
                        "operation": "login_publish_account_embedded",
                        "platform_key": session.platform_key,
                        "session_id": session.session_id,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-u", str(helper_script), str(payload_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(backend_root),
                env=helper_env,
                creationflags=creationflags,
            )
            with self._embedded_login_sessions_lock:
                live = self._embedded_login_sessions.get(session_id)
                if live:
                    live.local_reveal_callback = lambda: send_helper_command("reveal")

            threading.Thread(
                target=cancel_watcher,
                daemon=True,
                name=f"kb-local-login-cancel-{session_id[:8]}",
            ).start()

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith(login_event_marker):
                    try:
                        event = json.loads(line[len(login_event_marker):])
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    ev_status = str(event.get("status") or "").strip()
                    ev_message = str(event.get("message") or "").strip()
                    has_qr_field = "qr_image_data_url" in event
                    ev_qr = str(event.get("qr_image_data_url") or "") if has_qr_field else None

                    if ev_status == EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS:
                        # Auto-reveal the hidden local browser immediately so the user
                        # does not have to install a separate desktop client or re-scan!
                        send_helper_command("reveal")
                        self._update_embedded_login_session(
                            session_id,
                            status="browser_visible",
                            message=(
                                f"检测到{session.platform_label}需要安全验证，已自动在本机桌面弹出浏览器窗口，"
                                "请在弹出的窗口中完成验证，完成后将自动保存账号。"
                            ),
                            qr_image_data_url="",
                            signal_ready=True,
                        )
                    elif ev_status == "browser_visible":
                        self._update_embedded_login_session(
                            session_id,
                            status="browser_visible",
                            message=ev_message or f"请在本机弹出的{session.platform_label}浏览器窗口中完成验证或账号选择，完成后自动保存。",
                            qr_image_data_url="",
                            signal_ready=True,
                        )
                    elif ev_status in {"qr_ready", "pending_confirm"}:
                        update_kwargs: Dict[str, Any] = {
                            "status": ev_status,
                            "message": ev_message,
                            "signal_ready": True,
                        }
                        if ev_qr is not None:
                            update_kwargs["qr_image_data_url"] = ev_qr
                        self._update_embedded_login_session(session_id, **update_kwargs)
                    elif ev_status == "starting":
                        self._update_embedded_login_session(
                            session_id,
                            status="starting",
                            message=ev_message or "正在使用本机网络准备二维码，请稍候...",
                        )
                    elif ev_status == "finalizing":
                        self._update_embedded_login_session(
                            session_id,
                            status="finalizing",
                            message="本机扫码及验证已完成，正在安全保存账号状态。",
                            qr_image_data_url="",
                            signal_ready=True,
                        )
                elif line.startswith(result_marker):
                    try:
                        parsed_result = json.loads(line[len(result_marker):])
                        if isinstance(parsed_result, dict):
                            result_payload = parsed_result
                    except json.JSONDecodeError:
                        pass

            proc.wait(timeout=10)
        except Exception:
            logger.exception("Local host embedded publish login failed for platform=%s", session.platform_key)
            self._update_embedded_login_session(
                session_id,
                status="failed",
                message="本机扫码授权启动失败，请稍后重试。",
                qr_image_data_url="",
                signal_ready=True,
            )
            return
        finally:
            stop_cancel_watcher.set()
            with self._embedded_login_sessions_lock:
                live = self._embedded_login_sessions.get(session_id)
                if live:
                    live.local_reveal_callback = None
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            payload_path.unlink(missing_ok=True)

        current_session = self._get_embedded_login_session_object(session_id)
        if not current_session:
            return
        if current_session.cancel_event.is_set():
            self._update_embedded_login_session(
                session_id,
                status="cancelled",
                message="已取消扫码登录",
                qr_image_data_url="",
                signal_ready=True,
            )
            return

        if isinstance(result_payload, dict) and result_payload.get("status") == "completed":
            raw_state = result_payload.get("storage_state")
            domain_ok, domain_msg, platform_state = self._sanitize_desktop_storage_state_for_platform(
                current_session.platform_key,
                raw_state,
            )
            if not domain_ok:
                self._update_embedded_login_session(
                    session_id,
                    status="failed",
                    message=domain_msg or "本机浏览器未返回有效平台登录态，请重试。",
                    qr_image_data_url="",
                    signal_ready=True,
                )
                return
            valid_state, state_msg, storage_state_json = self._canonicalize_desktop_storage_state(platform_state)
            if not valid_state:
                self._update_embedded_login_session(
                    session_id,
                    status="failed",
                    message=state_msg or "本机登录态格式无效，请重新扫码。",
                    qr_image_data_url="",
                    signal_ready=True,
                )
                return

            self._update_embedded_login_session(
                session_id,
                status="finalizing",
                message="本机扫码及验证已完成，正在安全保存账号状态。",
                qr_image_data_url="",
                signal_ready=True,
            )
            if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                success, persist_msg, account = loop.run_until_complete(
                    self._persist_locally_validated_desktop_login_result(
                        current_session.platform_key,
                        current_session.account_name,
                        storage_state_json,
                        current_session.user_id,
                        current_session.target_account_id,
                    )
                )
            finally:
                loop.close()
                asyncio.set_event_loop(None)

            self._update_embedded_login_session(
                session_id,
                status="success" if success else "failed",
                message=persist_msg,
                account_id=account["id"] if success and account else "",
                latest_storage_state_json=storage_state_json if success else "",
                qr_image_data_url="",
                signal_ready=True,
            )
            return

        final_status = str((result_payload or {}).get("status") or "failed").strip()
        if final_status not in {"failed", "expired", "cancelled"}:
            final_status = "failed"
        final_message = str(
            (result_payload or {}).get("message")
            or current_session.message
            or "本机扫码登录未完成，请重试。"
        )
        self._update_embedded_login_session(
            session_id,
            status=final_status,
            message=final_message,
            qr_image_data_url="",
            signal_ready=True,
        )

    def _run_embedded_login_session_thread(self, session_id: str) -> None:
        if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run_embedded_login_session(session_id))
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    async def _run_embedded_login_session(self, session_id: str) -> None:
        session = self._get_embedded_login_session_object(session_id)
        if not session:
            return

        from playwright.async_api import TimeoutError as PlaywrightTimeoutError, async_playwright

        def update_server_session(**updates: Any) -> bool:
            return self._update_embedded_login_session(
                session_id,
                require_server_browser_owner=True,
                **updates,
            )

        temp_cookie_path = self._runtime_cookie_dir / f"embedded_{session.platform_key}_{uuid.uuid4().hex}.json"
        browser = None
        page = None
        initialization_stage = "playwright"
        try:
            async with async_playwright() as playwright:
                runtime = await self._initialize_embedded_login_runtime(
                    playwright=playwright,
                    session=session,
                    session_id=session_id,
                )
                if runtime is None:
                    return
                (
                    browser,
                    context,
                    page,
                    panel,
                    original_url,
                    prompt_message,
                    qr_image_data_url,
                ) = runtime
                initialization_stage = "monitor"
                active_session = self._get_embedded_login_session_object(session_id)
                if not active_session or active_session.manual_browser_active or active_session.cancel_event.is_set():
                    return
                if not update_server_session(
                    status="qr_ready",
                    message=f"{prompt_message} 二维码将在约 200 秒后过期。",
                    qr_image_data_url=qr_image_data_url,
                    signal_ready=True,
                ):
                    return

                start_ts = time.monotonic()
                last_capture_ts = start_ts
                while True:
                    active_session = self._get_embedded_login_session_object(session_id)
                    if not active_session:
                        return
                    if active_session.manual_browser_active:
                        return
                    if active_session.cancel_event.is_set():
                        update_server_session(
                            status="cancelled",
                            message="已取消扫码登录。",
                            signal_ready=True,
                        )
                        return
                    if page.is_closed():
                        update_server_session(
                            status="failed",
                            message="二维码页面已关闭，请重新开始扫码。",
                            signal_ready=True,
                        )
                        return
                    tencent_login_state = ""
                    if session.platform_key == "tencent":
                        login_state = await self._get_tencent_embedded_login_state(page)
                        tencent_login_state = login_state
                        remaining_seconds = max(1, int(200 - (time.monotonic() - start_ts)))
                        if login_state == "pending_confirm":
                            update_server_session(
                                status="qr_ready",
                                message=f"已扫码，请在手机上确认视频号登录。二维码将在约 {remaining_seconds} 秒后过期。",
                            )
                        elif login_state == "expired":
                            update_server_session(
                                status="expired",
                                message="二维码已过期，请重新生成后再扫码。",
                                signal_ready=True,
                            )
                            return
                        elif login_state == "network_error":
                            update_server_session(
                                status="qr_ready",
                                message=f"视频号登录页网络不稳定，正在继续等待登录结果... 二维码将在约 {remaining_seconds} 秒后过期。",
                            )
                        elif login_state == "interaction_required":
                            # The server must not guess which Video Account to
                            # authorize.  Desktop overrides this state and
                            # reveals the same local browser for an explicit
                            # user choice; the Web flow safely hands off.
                            raise EmbeddedLoginDesktopRequiredError(
                                "tencent_account_selection_required"
                            )
                        elif login_state == "cancelled":
                            update_server_session(
                                status="cancelled",
                                message="已在微信中取消此次登录，请重新获取二维码。",
                                qr_image_data_url="",
                                signal_ready=True,
                            )
                            return
                    await self._snapshot_embedded_login_runtime(session_id, context, page)
                    verification_reason = await self._get_embedded_login_verification_reason(
                        page,
                        session.platform_key,
                    )
                    if verification_reason:
                        raise EmbeddedLoginDesktopRequiredError(verification_reason)
                    if await self._is_embedded_login_complete_async(context, page, session.platform_key, original_url):
                        if not self._claim_embedded_login_finalization(session_id, owner="server"):
                            return
                        await self._finalize_embedded_login_storage_state(
                            context=context,
                            page=page,
                            platform_key=session.platform_key,
                            target_path=temp_cookie_path,
                        )
                        if not temp_cookie_path.exists():
                            update_server_session(
                                status="failed",
                                message="登录成功，但未能保存登录态，请重试。",
                                signal_ready=True,
                            )
                            return
                        storage_state_json = temp_cookie_path.read_text(encoding="utf-8")
                        success, message, account = await self._persist_embedded_login_result(
                            session.platform_key,
                            session.account_name,
                            storage_state_json,
                            session.user_id,
                            session.target_account_id,
                        )
                        update_server_session(
                            status="success" if success else "failed",
                            message=message,
                            account_id=account["id"] if success and account else "",
                            signal_ready=True,
                        )
                        return
                    elapsed = time.monotonic() - start_ts
                    deadline_seconds = self._get_embedded_login_deadline_seconds(session)
                    if elapsed >= deadline_seconds:
                        update_server_session(
                            status="expired",
                            message="二维码已过期，请重新生成后再扫码。",
                            signal_ready=True,
                        )
                        return
                    if session.platform_key == "tencent" and tencent_login_state not in {"pending_confirm", "network_error"}:
                        remaining_seconds = max(1, int(deadline_seconds - elapsed))
                        update_server_session(
                            status="qr_ready",
                            message=f"{prompt_message} 二维码将在约 {remaining_seconds} 秒后过期。",
                        )
                    should_refresh_qr = _should_refresh_embedded_login_qr(
                        session.platform_key,
                        tencent_login_state,
                        now=time.monotonic(),
                        last_capture_ts=last_capture_ts,
                    )
                    if should_refresh_qr:
                        try:
                            refreshed_qr = await self._get_embedded_login_qr_image(page, session.platform_key, panel)
                            update_server_session(
                                status="qr_ready",
                                message=f"{prompt_message} 二维码将在约 {max(1, int(deadline_seconds - elapsed))} 秒后过期。",
                                qr_image_data_url=refreshed_qr,
                            )
                        except EmbeddedLoginDesktopRequiredError as exc:
                            # A temporarily missing QR is normal after a scan while
                            # the mobile app is waiting for confirmation.  An
                            # explicit challenge, however, must leave the server
                            # browser immediately and hand the user to the desktop.
                            if not exc.retryable:
                                raise
                        except Exception:
                            pass
                        last_capture_ts = time.monotonic()
                    await page.wait_for_timeout(1000)
        except EmbeddedLoginDesktopRequiredError as exc:
            logger.info(
                "Embedded publish login requires desktop verification for platform=%s reason=%s",
                session.platform_key,
                exc.reason_code,
            )
            update_server_session(
                status=EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
                message=(
                    TENCENT_ACCOUNT_INTERACTION_REQUIRED_MESSAGE
                    if exc.reason_code == "tencent_account_selection_required"
                    else EMBEDDED_LOGIN_DESKTOP_REQUIRED_MESSAGE
                ),
                qr_image_data_url="",
                signal_ready=True,
            )
        except PlaywrightTimeoutError:
            logger.warning(
                "Embedded publish login timed out for platform=%s stage=%s",
                session.platform_key,
                initialization_stage,
                exc_info=True,
            )
            update_server_session(
                status="failed",
                message="二维码加载超时，请检查网络后重试。",
                signal_ready=True,
            )
        except Exception:
            logger.exception(
                "Embedded publish login session failed for platform=%s stage=%s",
                session.platform_key,
                initialization_stage,
            )
            update_server_session(
                status="failed",
                message="站内扫码初始化失败，请稍后重试。",
                signal_ready=True,
            )
        finally:
            if page is not None:
                self._clear_embedded_login_probe_state(page)
            if browser is not None:
                await self._close_browser_quietly(browser)
            temp_cookie_path.unlink(missing_ok=True)

    async def _initialize_embedded_login_runtime(
        self,
        *,
        playwright,
        session: EmbeddedLoginSession,
        session_id: str,
    ):
        """Open the QR page, retrying one fresh browser after renderer crashes."""
        from social_upload.login_handlers import get_browser_launch_options
        from social_upload.su_utils.base_social_media import PERMISSION_BLOCKER_SCRIPT, set_init_script

        for attempt in range(2):
            browser = None
            page = None
            stage = "launch"
            try:
                launch_overrides: Dict[str, Any] = {
                    "args": self._get_embedded_login_launch_args(session.platform_key),
                }
                options = get_browser_launch_options(
                    headless=True,
                    **launch_overrides,
                )
                browser = await playwright.chromium.launch(**options)
                stage = "context"
                context = await browser.new_context(viewport={"width": 1280, "height": 920})
                if session.platform_key == "douyin":
                    # Douyin's current login page combines WebGL feature
                    # detection with its login shell.  The shared stealth script
                    # is unnecessary for reading the public QR and can destabilize
                    # Chromium 130's software renderer in the server container.
                    # Keep the permission blocker so the public page cannot open
                    # notification or geolocation prompts over the QR.
                    stage = "permission_script"
                    await context.add_init_script(script=PERMISSION_BLOCKER_SCRIPT)
                else:
                    stage = "init_script"
                    context = await set_init_script(context)
                stage = "page"
                page = await context.new_page()
                stage = "prepare_qr"
                panel, original_url, prompt_message = await self._prepare_embedded_login_page(page, session)
                verification_reason = await self._get_embedded_login_verification_reason(
                    page,
                    session.platform_key,
                )
                if verification_reason:
                    raise EmbeddedLoginDesktopRequiredError(verification_reason)
                stage = "snapshot"
                await self._snapshot_embedded_login_runtime(session_id, context, page)
                stage = "capture_qr"
                qr_image_data_url = await self._get_embedded_login_qr_image(
                    page,
                    session.platform_key,
                    panel,
                )
                return (
                    browser,
                    context,
                    page,
                    panel,
                    original_url,
                    prompt_message,
                    qr_image_data_url,
                )
            except EmbeddedLoginDesktopRequiredError as exc:
                if browser is not None:
                    await self._close_browser_quietly(browser)
                if attempt == 0 and exc.retryable:
                    active_session = self._get_embedded_login_session_object(session_id)
                    if (
                        not active_session
                        or active_session.manual_browser_active
                        or active_session.cancel_event.is_set()
                    ):
                        return None
                    logger.info(
                        "Embedded publish login did not yield a decodable QR; retrying once "
                        "with a fresh browser for platform=%s",
                        session.platform_key,
                    )
                    await asyncio.sleep(0.25)
                    continue
                if exc.retryable:
                    raise RuntimeError(
                        "Embedded publish login QR was not decodable after a fresh-browser retry"
                    ) from exc
                raise
            except Exception as exc:
                verification_reason = ""
                if page is not None:
                    try:
                        verification_reason = await self._get_embedded_login_verification_reason(
                            page,
                            session.platform_key,
                        )
                    except Exception:
                        logger.debug(
                            "Failed to inspect publish login page after initialization error",
                            exc_info=True,
                        )
                if browser is not None:
                    await self._close_browser_quietly(browser)
                if verification_reason:
                    raise EmbeddedLoginDesktopRequiredError(verification_reason) from exc
                if attempt == 0 and self._is_retryable_embedded_browser_error(exc):
                    active_session = self._get_embedded_login_session_object(session_id)
                    if (
                        not active_session
                        or active_session.manual_browser_active
                        or active_session.cancel_event.is_set()
                    ):
                        return None
                    logger.warning(
                        "Embedded publish login browser crashed; retrying with a fresh browser "
                        "for platform=%s stage=%s",
                        session.platform_key,
                        stage,
                        exc_info=True,
                    )
                    await asyncio.sleep(0.25)
                    continue
                logger.warning(
                    "Embedded publish login browser initialization failed for platform=%s stage=%s attempt=%s",
                    session.platform_key,
                    stage,
                    attempt + 1,
                    exc_info=True,
                )
                raise

        raise RuntimeError("Embedded publish login browser initialization exhausted retries")

    async def _prepare_embedded_login_page(
        self,
        page,
        session: EmbeddedLoginSession,
    ):
        if session.platform_key == "douyin":
            await page.goto("https://creator.douyin.com/", wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
            panel = page.locator("#douyin_login_comp_flat_panel")
            await panel.wait_for(timeout=15000)
            qr_container = page.locator(DOUYIN_QR_TARGET_SELECTOR).first
            await qr_container.wait_for(state="visible", timeout=15000)
            # The container becomes visible first with only the Douyin logo.
            # Wait for the actual accessible QR image before declaring ready.
            # If Douyin changes back to SVG/DOM-only rendering, the delayed
            # container screenshot below remains a compatibility fallback.
            try:
                qr_locator = page.locator(DOUYIN_QR_DATA_SELECTOR).first
                await qr_locator.wait_for(state="visible", timeout=15000)
            except Exception:
                await page.wait_for_timeout(800)
            await page.wait_for_timeout(400)
            return panel, page.url, f"请使用{session.platform_label} App 扫描二维码完成登录。"

        if session.platform_key == "xhs":
            await page.goto("https://creator.xiaohongshu.com/login", wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
            try:
                await page.locator("img.css-wemwzq").click(timeout=3000)
            except Exception:
                try:
                    await page.get_by_text("扫码登录").click(timeout=3000)
                except Exception:
                    pass
            panel = page.get_by_text("APP扫一扫登录").locator("xpath=..")
            await panel.wait_for(timeout=15000)
            await page.wait_for_timeout(600)
            return panel, page.url, f"请使用{session.platform_label} App 扫描二维码完成登录。"

        if session.platform_key == "kuaishou":
            await page.goto("https://cp.kuaishou.com/profile", wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
            login_link = page.get_by_role("link", name="立即登录")
            await login_link.click(timeout=5000)
            await page.wait_for_timeout(1200)
            qr_tab = page.get_by_text("扫码登录")
            await qr_tab.click(timeout=5000)
            panel = qr_tab.locator("xpath=..")
            await panel.wait_for(timeout=15000)
            await page.wait_for_timeout(600)
            return panel, page.url, f"请使用{session.platform_label} App 扫描二维码完成登录。"

        if session.platform_key == "tencent":
            await page.goto("https://channels.weixin.qq.com/login.html", wait_until="domcontentloaded")
            await page.wait_for_timeout(800)
            _, qr_locator = await self._wait_for_visible_tencent_qr(page, timeout_ms=15000)
            # Return the visible QR element as the screenshot fallback.  The
            # first ``img.qrcode`` in WeChat's iframe is a hidden legacy
            # placeholder; using it made the UI return a blank/non-QR image.
            return qr_locator, page.url, f"请使用微信扫描二维码完成{session.platform_label}登录。"

        raise ValueError(f"{session.platform_label} 暂不支持站内扫码")

    async def _snapshot_embedded_login_runtime(self, session_id: str, context, page) -> None:
        try:
            storage_state = await context.storage_state()
            storage_state_json = json.dumps(storage_state, ensure_ascii=False)
        except Exception:
            storage_state_json = ""
        self._update_embedded_login_session(
            session_id,
            current_url=page.url,
            latest_storage_state_json=storage_state_json,
        )

    async def _is_embedded_login_complete_async(self, context, page, platform_key: str, original_url: str) -> bool:
        probe_key = id(page)
        normalized_platform = str(platform_key or "").strip().lower()
        probe_timestamps = getattr(self, "_embedded_login_probe_timestamps", None)
        if probe_timestamps is None:
            probe_timestamps = {}
            self._embedded_login_probe_timestamps = probe_timestamps
        probe_candidates = getattr(self, "_embedded_login_probe_candidates", None)
        if probe_candidates is None:
            probe_candidates = {}
            self._embedded_login_probe_candidates = probe_candidates
        candidate_url = ""
        if normalized_platform == "tencent":
            # Video Accounts keeps the login flow inside an iframe, so the top
            # page URL does not reliably change after confirmation.  Probe at a
            # bounded cadence instead of opening a protected page every loop.
            now = time.monotonic()
            last_completed_at = probe_timestamps.get(probe_key)
            if last_completed_at is not None and now - float(last_completed_at) < 2.0:
                return False
        else:
            # Route changes are only a candidate signal, never proof of login.
            # Validate a candidate URL at most once per cooldown window.  A
            # failed protected-page probe may be transient, so the same URL is
            # allowed to retry later instead of being suppressed for 200 s.
            candidate_url = str(getattr(page, "url", "") or "").strip()
            if not candidate_url or candidate_url == str(original_url or "").strip():
                return False
            completed_by_url = probe_candidates.setdefault(probe_key, {})
            last_completed_at = completed_by_url.get(candidate_url)
            if last_completed_at is not None and time.monotonic() - float(last_completed_at) < 5.0:
                return False

        try:
            from social_upload.login_handlers import validate_login_candidate

            return bool(await validate_login_candidate(context, platform_key))
        except Exception:
            logger.warning(
                "Embedded publish login candidate validation failed for platform=%s",
                platform_key,
                exc_info=True,
            )
            return False
        finally:
            completed_at = time.monotonic()
            if normalized_platform == "tencent":
                probe_timestamps[probe_key] = completed_at
            elif candidate_url:
                probe_candidates.setdefault(probe_key, {})[candidate_url] = completed_at

    def _clear_embedded_login_probe_state(self, page) -> None:
        probe_key = id(page)
        for attribute_name in (
            "_embedded_login_probe_timestamps",
            "_embedded_login_probe_candidates",
        ):
            probe_state = getattr(self, attribute_name, None)
            if isinstance(probe_state, dict):
                probe_state.pop(probe_key, None)

    async def _get_tencent_embedded_login_state(self, page) -> str:
        main_frame = getattr(page, "main_frame", None)
        frames = list(getattr(page, "frames", ()) or ())
        trusted_main_frames = []
        if main_frame is not None and self._is_trusted_tencent_qr_url(
            str(getattr(main_frame, "url", "") or "")
        ):
            trusted_main_frames.append(main_frame)
        trusted_oauth_frames = [
            frame
            for frame in frames
            if frame is not main_frame
            if self._is_trusted_tencent_qr_url(
                str(getattr(frame, "url", "") or "")
            )
        ]
        for state_groups, target_frames in (
            (TENCENT_MAIN_LOGIN_STATE_SELECTORS, trusted_main_frames),
            (TENCENT_OAUTH_LOGIN_STATE_SELECTORS, trusted_oauth_frames),
        ):
            for state, selectors in state_groups:
                # Playwright's :visible pseudo-class checks rendered state
                # without relying on Tencent/WeChat copy, which varies by
                # locale and has changed independently of the OAuth DOM.
                visible_selector = ", ".join(
                    f"{selector}:visible" for selector in selectors
                )
                for frame in target_frames:
                    try:
                        if await frame.locator(visible_selector).count() > 0:
                            return state
                    except Exception:
                        continue
        # Also detect WeChat Video Account multi-account picker text inside either
        # the main frame or the self_redirect oauth-callback iframe.
        picker_markers = ("选择视频号", "请选择视频号", "选择要登录的视频号", "请选择要登录的视频号")
        for frame in [*trusted_main_frames, *trusted_oauth_frames]:
            evaluate = getattr(frame, "evaluate", None)
            if not callable(evaluate):
                continue
            try:
                has_picker_text = await evaluate(
                    """(markers) => {
                      if (!document.body) return false;
                      const text = String(document.body.innerText || '');
                      return markers.some((m) => text.includes(m));
                    }""",
                    list(picker_markers),
                )
                if has_picker_text:
                    return "interaction_required"
            except Exception:
                continue
        return "unknown"

    def _open_embedded_login_session_browser_thread(
        self,
        session_id: str,
        platform_key: str,
        platform_label: str,
        account_name: str,
        current_url: str,
        storage_state_json: str,
        start_event: threading.Event,
        start_result: Dict[str, Any],
    ) -> None:
        if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._open_embedded_login_session_browser(
                    session_id=session_id,
                    platform_key=platform_key,
                    platform_label=platform_label,
                    account_name=account_name,
                    current_url=current_url,
                    storage_state_json=storage_state_json,
                    start_event=start_event,
                    start_result=start_result,
                )
            )
        except Exception:
            logger.exception("Failed to launch headed publish login browser for platform=%s", platform_key)
            start_result["success"] = False
            start_result["message"] = "打开可见浏览器失败，请继续扫描当前二维码或稍后重试。"
            start_event.set()
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    async def _open_embedded_login_session_browser(
        self,
        *,
        session_id: str,
        platform_key: str,
        platform_label: str,
        account_name: str,
        current_url: str,
        storage_state_json: str,
        start_event: threading.Event,
        start_result: Dict[str, Any],
    ) -> None:
        from playwright.async_api import async_playwright
        from social_upload.login_handlers import get_browser_launch_options

        launch_kwargs = {"args": ["--lang=en-GB"]} if platform_key in {"tencent", "kuaishou"} else {}
        async with async_playwright() as playwright:
            options = get_browser_launch_options(headless=False, **launch_kwargs)
            browser = await playwright.chromium.launch(**options)
            try:
                if start_result.get("cancelled"):
                    return
                context = None
                target_url = current_url or self._get_embedded_login_default_url(platform_key)
                if storage_state_json.strip():
                    try:
                        with self._materialized_storage_state(storage_state_json, f"manual_{platform_key}") as state_file:
                            context = await browser.new_context(storage_state=state_file)
                    except Exception:
                        context = None
                if context is None:
                    context = await browser.new_context()
                    target_url = self._get_embedded_login_default_url(platform_key)
                    await self._keep_embedded_login_browser_open(
                        session_id=session_id,
                        context=context,
                        browser=browser,
                        platform_key=platform_key,
                        platform_label=platform_label,
                        account_name=account_name,
                        current_url=target_url,
                        start_event=start_event,
                        start_result=start_result,
                    )
                else:
                    await self._keep_embedded_login_browser_open(
                        session_id=session_id,
                        context=context,
                        browser=browser,
                        platform_key=platform_key,
                        platform_label=platform_label,
                        account_name=account_name,
                        current_url=target_url,
                        start_event=start_event,
                        start_result=start_result,
                    )
            finally:
                await self._close_browser_quietly(browser)

    async def _keep_embedded_login_browser_open(
        self,
        *,
        session_id: str,
        context,
        browser,
        platform_key: str,
        platform_label: str,
        account_name: str,
        current_url: str,
        start_event: threading.Event,
        start_result: Dict[str, Any],
    ) -> None:
        from social_upload.su_utils.base_social_media import set_init_script

        context = await set_init_script(context)
        page = await context.new_page()
        if start_result.get("cancelled"):
            return
        start_result["success"] = True
        start_result["message"] = f"已在浏览器中打开 {platform_label} 登录页面，请继续手动处理验证。"
        start_event.set()
        try:
            await page.goto(current_url, wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
        except Exception:
            fallback_url = self._get_embedded_login_default_url(platform_key)
            if fallback_url and fallback_url != current_url:
                try:
                    await page.goto(fallback_url, wait_until="domcontentloaded")
                    await page.wait_for_timeout(1200)
                except Exception:
                    pass
        try:
            await page.evaluate(
                "(titleSuffix) => { document.title = `${document.title} - ${titleSuffix}` }",
                f"[手动处理]{platform_label}-{account_name}",
            )
        except Exception:
            pass
        temp_cookie_path = self._runtime_cookie_dir / f"manual_browser_{platform_key}_{uuid.uuid4().hex}.json"
        claimed_finalization = False
        while True:
            try:
                active_session = self._get_embedded_login_session_object(session_id)
                if not active_session or active_session.cancel_event.is_set():
                    break
                await self._snapshot_embedded_login_runtime(session_id, context, page)
                if await self._is_embedded_login_complete_async(
                    context,
                    page,
                    platform_key,
                    self._get_embedded_login_default_url(platform_key),
                ):
                    if not self._claim_embedded_login_finalization(session_id, owner="manual_browser"):
                        break
                    claimed_finalization = True
                    await self._finalize_embedded_login_storage_state(
                        context=context,
                        page=page,
                        platform_key=platform_key,
                        target_path=temp_cookie_path,
                    )
                    if temp_cookie_path.exists():
                        final_storage_state_json = temp_cookie_path.read_text(encoding="utf-8")
                        session = self._get_embedded_login_session_object(session_id)
                        success, message, account = await self._persist_embedded_login_result(
                            platform_key,
                            account_name,
                            final_storage_state_json,
                            session.user_id if session else "default_user",
                            session.target_account_id if session else "",
                        )
                        self._update_embedded_login_session(
                            session_id,
                            status="success" if success else "failed",
                            message=message,
                            account_id=account["id"] if success and account else "",
                            latest_storage_state_json=final_storage_state_json,
                            current_url=page.url,
                        )
                        break
                    self._fail_embedded_login_finalization(
                        session_id,
                        "检测到登录成功，但保存登录态失败，请重新授权。",
                    )
                    break
                if page.is_closed() or not browser.is_connected():
                    self._update_embedded_login_session(
                        session_id,
                        status="failed",
                        message="浏览器已关闭，手动处理流程未完成。",
                    )
                    break
                await page.wait_for_timeout(1000)
            except Exception:
                logger.exception("Manual publish login finalization failed for platform=%s", platform_key)
                if claimed_finalization:
                    self._fail_embedded_login_finalization(
                        session_id,
                        "登录态保存失败，请重新授权。",
                    )
                break
        self._clear_embedded_login_probe_state(page)
        temp_cookie_path.unlink(missing_ok=True)

    def _run_finalize_embedded_login_session_sync(
        self,
        *,
        session_id: str,
        platform_key: str,
        account_name: str,
        current_url: str,
        storage_state_json: str,
        user_id: str = "default_user",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        if sys.platform.startswith("win") and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(
                self._finalize_embedded_login_session_async(
                    session_id=session_id,
                    platform_key=platform_key,
                    account_name=account_name,
                    current_url=current_url,
                    storage_state_json=storage_state_json,
                    user_id=user_id,
                )
            )
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    async def _finalize_embedded_login_session_async(
        self,
        *,
        session_id: str,
        platform_key: str,
        account_name: str,
        current_url: str,
        storage_state_json: str,
        user_id: str = "default_user",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        from playwright.async_api import async_playwright
        from social_upload.login_handlers import get_browser_launch_options
        from social_upload.su_utils.base_social_media import set_init_script

        launch_kwargs = {"args": ["--lang=en-GB"]} if platform_key in {"tencent", "kuaishou"} else {}
        temp_cookie_path = self._runtime_cookie_dir / f"manual_finalize_{platform_key}_{uuid.uuid4().hex}.json"
        page = None
        claimed_finalization = False
        async with async_playwright() as playwright:
            options = get_browser_launch_options(headless=True, **launch_kwargs)
            browser = await playwright.chromium.launch(**options)
            try:
                with self._materialized_storage_state(storage_state_json, f"resume_{platform_key}") as state_file:
                    context = await browser.new_context(storage_state=state_file, viewport={"width": 1280, "height": 920})
                    context = await set_init_script(context)
                    page = await context.new_page()
                    try:
                        await page.goto(current_url, wait_until="domcontentloaded", timeout=12000)
                        await page.wait_for_timeout(1200)
                    except Exception:
                        pass
                    is_complete = await self._is_embedded_login_complete_async(
                        context,
                        page,
                        platform_key,
                        self._get_embedded_login_default_url(platform_key),
                    )
                    if not is_complete:
                        self._update_embedded_login_session(
                            session_id,
                            status="qr_ready",
                            message="浏览器中的登录流程还未完成，请处理完后再点“已完成重新检测”。",
                        )
                        return False, "浏览器中的登录流程还未完成，请处理完后再点“已完成重新检测”。", None

                    if not self._claim_embedded_login_finalization(session_id, owner="manual_finalize"):
                        return False, "授权结果正在由其他流程处理，请稍候。", None
                    claimed_finalization = True

                    await self._finalize_embedded_login_storage_state(
                        context=context,
                        page=page,
                        platform_key=platform_key,
                        target_path=temp_cookie_path,
                    )
                    if not temp_cookie_path.exists():
                        self._fail_embedded_login_finalization(
                            session_id,
                            "检测到登录成功，但保存登录态失败，请重新授权。",
                        )
                        return False, "检测到登录成功，但保存登录态失败，请重新授权。", None

                    final_storage_state_json = temp_cookie_path.read_text(encoding="utf-8")
                    success, message, account = await self._persist_embedded_login_result(
                        platform_key,
                        account_name,
                        final_storage_state_json,
                        user_id,
                        self._get_embedded_login_session_object(session_id).target_account_id if self._get_embedded_login_session_object(session_id) else "",
                    )
                    self._update_embedded_login_session(
                        session_id,
                        status="success" if success else "failed",
                        message=message,
                        account_id=account["id"] if success and account else "",
                        latest_storage_state_json=final_storage_state_json,
                        current_url=page.url,
                    )
                    return success, message, account
            except Exception:
                logger.exception("Publish login completion check failed for platform=%s", platform_key)
                if claimed_finalization:
                    self._fail_embedded_login_finalization(
                        session_id,
                        "登录态保存失败，请重新授权。",
                    )
                raise
            finally:
                temp_cookie_path.unlink(missing_ok=True)
                if page is not None:
                    self._clear_embedded_login_probe_state(page)
                try:
                    if browser.is_connected():
                        await browser.close()
                except Exception:
                    pass

    async def _capture_embedded_login_qr(self, panel, page) -> str:
        # Some platforms render the QR as canvas/SVG inside a small login
        # panel.  The caller must decode and crop the QR before returning it to
        # the user; a panel screenshot is never accepted on its own.
        image_bytes = await panel.screenshot(type="png")
        encoded = base64.b64encode(image_bytes).decode("ascii")
        return f"data:image/png;base64,{encoded}"

    async def _get_embedded_login_qr_image(self, page, platform_key: str, panel) -> str:
        direct_data_url = ""
        can_wait_for_qr = callable(getattr(page, "wait_for_timeout", None))
        direct_deadline = time.monotonic() + (
            5.0 if platform_key in {"kuaishou", "xhs"} and can_wait_for_qr else 0.0
        )
        while True:
            direct_data_url = await self._extract_embedded_login_qr_data_url(
                page,
                platform_key,
                panel=panel,
            )
            if direct_data_url or time.monotonic() >= direct_deadline:
                break
            await page.wait_for_timeout(250)
        if direct_data_url:
            if platform_key in {"kuaishou", "xhs"}:
                # Inline candidates are already decode-gated and normalized by
                # _extract_decodable_inline_qr.  Running OpenCV twice caused an
                # intermittent false negative for Kuaishou's ECI QR payloads.
                return direct_data_url
            normalized = self._normalize_decodable_qr_data_url(direct_data_url)
            if normalized:
                return normalized
        if platform_key == "douyin":
            try:
                # Prefer the actual QR image: the containing element is visible
                # several hundred milliseconds earlier with only a logo.
                qr_locator = page.locator(DOUYIN_QR_DATA_SELECTOR).first
                await qr_locator.wait_for(state="visible", timeout=3000)
                image_bytes = await qr_locator.screenshot(type="png")
                encoded = base64.b64encode(image_bytes).decode("ascii")
                normalized = self._normalize_decodable_qr_data_url(
                    f"data:image/png;base64,{encoded}"
                )
                if normalized:
                    return normalized
            except Exception:
                pass
            try:
                # Compatibility candidate for a future SVG/DOM-only QR.  It is
                # still rejected unless OpenCV can decode a real QR from it.
                qr_container = page.locator(DOUYIN_QR_TARGET_SELECTOR).first
                await qr_container.wait_for(state="visible", timeout=5000)
                await page.wait_for_timeout(800)
                image_bytes = await qr_container.screenshot(type="png")
                encoded = base64.b64encode(image_bytes).decode("ascii")
                normalized = self._normalize_decodable_qr_data_url(
                    f"data:image/png;base64,{encoded}"
                )
                if normalized:
                    return normalized
            except Exception:
                pass

        try:
            panel_candidate = await self._capture_embedded_login_qr(panel, page)
        except Exception:
            panel_candidate = ""
        normalized = self._normalize_decodable_qr_data_url(panel_candidate)
        if normalized:
            return normalized

        verification_reason = await self._get_embedded_login_verification_reason(page, platform_key)
        raise EmbeddedLoginDesktopRequiredError(
            verification_reason or "qr_not_decodable",
            retryable=not bool(verification_reason),
        )

    async def _extract_embedded_login_qr_data_url(self, page, platform_key: str, *, panel=None) -> str:
        if platform_key == "douyin":
            try:
                qr_locator = page.locator(DOUYIN_QR_DATA_SELECTOR).first
                if await qr_locator.count() > 0:
                    qr_src = await qr_locator.get_attribute("src")
                    if isinstance(qr_src, str) and qr_src.startswith("data:image/"):
                        return qr_src
            except Exception:
                return ""
            return ""
        if platform_key == "kuaishou":
            return await self._extract_decodable_inline_qr(page, KUAISHOU_QR_DATA_SELECTOR)
        if platform_key == "xhs":
            if not callable(getattr(panel, "locator", None)):
                return ""
            return await self._extract_decodable_inline_qr(panel, XHS_QR_DATA_SELECTOR)
        if platform_key != "tencent":
            return ""
        try:
            frame, qr_locator = await self._wait_for_visible_tencent_qr(page, timeout_ms=5000)
            try:
                qr_src = await qr_locator.evaluate(
                    "node => node.currentSrc || node.src || node.getAttribute('src') || ''"
                )
            except Exception:
                qr_src = await qr_locator.get_attribute("src")
            if not isinstance(qr_src, str) or not qr_src.strip():
                return ""
            qr_src = qr_src.strip()
            if qr_src.startswith("data:image/"):
                return qr_src
            return await self._fetch_tencent_qr_data_url(
                page,
                urljoin(str(getattr(frame, "url", "") or page.url), qr_src),
            )
        except Exception:
            logger.debug("Tencent login QR extraction unavailable")
        return ""

    async def _extract_decodable_inline_qr(self, page, selector: str) -> str:
        """Return the first real inline QR while ignoring logos and avatars."""

        try:
            candidates = page.locator(selector)
            count = min(await candidates.count(), 16)
            for index in range(count):
                candidate = candidates.nth(index)
                qr_src = await candidate.get_attribute("src")
                if isinstance(qr_src, str) and qr_src.startswith("data:image/"):
                    normalized = self._normalize_decodable_qr_data_url(qr_src)
                    if normalized:
                        return normalized
        except Exception:
            logger.debug("Inline embedded-login QR extraction unavailable")
        return ""

    async def _wait_for_visible_tencent_qr(self, page, *, timeout_ms: int):
        """Find WeChat's current visible QR, never its hidden old template."""

        deadline = time.monotonic() + max(int(timeout_ms), 0) / 1000
        while True:
            for frame in list(getattr(page, "frames", ()) or ()):
                if not self._is_trusted_tencent_qr_url(str(getattr(frame, "url", "") or "")):
                    continue
                for selector in TENCENT_QR_DATA_SELECTORS:
                    try:
                        candidate = frame.locator(selector).first
                        if (
                            await candidate.count() > 0
                            and await candidate.is_visible()
                            and await self._get_ready_qr_source(candidate)
                        ):
                            return frame, candidate
                    except Exception:
                        continue
            if time.monotonic() >= deadline:
                raise TimeoutError("Visible Tencent login QR did not appear")
            await page.wait_for_timeout(200)

    async def _get_ready_qr_source(self, candidate) -> str:
        def validated_source(value: object) -> str:
            source = str(value or "").strip()
            if (
                source.startswith("data:image/")
                or source.startswith("/")
                or self._is_trusted_tencent_qr_url(source)
            ):
                return source
            return ""

        try:
            metadata = await candidate.evaluate(
                """node => ({
                    src: node.currentSrc || node.src || node.getAttribute('src') || '',
                    complete: Boolean(node.complete),
                    naturalWidth: Number(node.naturalWidth || 0),
                    naturalHeight: Number(node.naturalHeight || 0),
                })"""
            )
            if isinstance(metadata, dict):
                source = str(metadata.get("src") or "").strip()
                if (
                    not metadata.get("complete")
                    or min(int(metadata.get("naturalWidth") or 0), int(metadata.get("naturalHeight") or 0)) < 64
                ):
                    return ""
                return validated_source(source)
        except Exception:
            pass
        try:
            return validated_source(await candidate.get_attribute("src"))
        except Exception:
            return ""

    async def _fetch_tencent_qr_data_url(self, page, qr_url: str) -> str:
        """Fetch the full-resolution WeChat QR through the browser context."""

        if not self._is_trusted_tencent_qr_url(qr_url):
            return ""

        response = await page.context.request.get(qr_url, timeout=5000, max_redirects=0)
        if not response.ok or not self._is_trusted_tencent_qr_url(
            str(getattr(response, "url", "") or qr_url)
        ):
            return ""
        headers = {str(key).lower(): str(value) for key, value in response.headers.items()}
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not content_type.startswith("image/"):
            return ""
        content_length = headers.get("content-length", "").strip()
        try:
            declared_length = int(content_length)
            if not (64 <= declared_length <= EMBEDDED_LOGIN_QR_MAX_BYTES):
                return ""
        except (TypeError, ValueError):
            return ""
        image_bytes = await response.body()
        if not (64 <= len(image_bytes) <= EMBEDDED_LOGIN_QR_MAX_BYTES):
            return ""
        return f"data:{content_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"

    @staticmethod
    def _is_trusted_tencent_qr_url(qr_url: str) -> bool:
        parsed = urlparse(str(qr_url or "").strip())
        hostname = str(parsed.hostname or "").lower()
        return bool(
            parsed.scheme.lower() == "https"
            and hostname
            and (hostname == "weixin.qq.com" or hostname.endswith(".weixin.qq.com"))
        )

    @staticmethod
    def _normalize_decodable_qr_data_url(data_url: str) -> str:
        """Return a clean QR-only PNG, or an empty string for non-QR images."""
        raw_value = str(data_url or "").strip()
        header, separator, payload = raw_value.partition(",")
        if (
            not separator
            or not header.lower().startswith("data:image/")
            or ";base64" not in header.lower()
            or not payload
            or len(header) > EMBEDDED_LOGIN_QR_MAX_DATA_HEADER_CHARS
            or len(payload) > EMBEDDED_LOGIN_QR_MAX_BASE64_CHARS
        ):
            return ""
        try:
            image_bytes = base64.b64decode(payload, validate=True)
        except (ValueError, TypeError):
            return ""
        if not (64 <= len(image_bytes) <= EMBEDDED_LOGIN_QR_MAX_BYTES):
            return ""

        try:
            import cv2
            import numpy as np
            from PIL import Image

            with Image.open(io.BytesIO(image_bytes)) as image_header:
                header_width, header_height = image_header.size
            if (
                min(header_width, header_height) < 16
                or max(header_width, header_height) > 4096
                or header_width * header_height > 4096 * 4096
            ):
                return ""

            encoded = np.frombuffer(image_bytes, dtype=np.uint8)
            image = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
            if image is None or image.size <= 0:
                return ""
            height, width = image.shape[:2]
            if min(height, width) < 16 or max(height, width) > 4096:
                return ""

            # QR elements often omit their quiet zone and can be quite small.
            # Add a white border and enlarge with nearest-neighbour sampling
            # before detection so valid codes are not rejected as page images.
            padding = max(16, min(height, width) // 10)
            bordered = cv2.copyMakeBorder(
                image,
                padding,
                padding,
                padding,
                padding,
                cv2.BORDER_CONSTANT,
                value=255,
            )
            prepared = bordered
            prepared_height, prepared_width = bordered.shape[:2]
            smallest_side = min(prepared_height, prepared_width)
            if smallest_side < 512:
                scale = max(2, min(8, int(512 / max(smallest_side, 1)) + 1))
                prepared = cv2.resize(
                    prepared,
                    None,
                    fx=scale,
                    fy=scale,
                    interpolation=cv2.INTER_NEAREST,
                )

            # Kuaishou emits compact ECI QR images.  Some payloads decode at
            # their native 125px size but fail after nearest-neighbour scaling
            # in OpenCV, while other platforms need the padded/enlarged form.
            # Probe both forms and normalize whichever one actually decodes.
            decoded_value = ""
            points = None
            straight_qr = None
            detection_image = prepared
            for candidate_image in (image, bordered, prepared):
                candidate_value, candidate_points, candidate_straight = (
                    cv2.QRCodeDetector().detectAndDecode(candidate_image)
                )
                if str(candidate_value or "").strip() and candidate_points is not None:
                    decoded_value = candidate_value
                    points = candidate_points
                    straight_qr = candidate_straight
                    detection_image = candidate_image
                    break
            if not str(decoded_value or "").strip() or points is None:
                return ""

            if straight_qr is not None and straight_qr.size > 0:
                clean_qr = straight_qr
                if clean_qr.ndim == 3:
                    clean_qr = cv2.cvtColor(clean_qr, cv2.COLOR_BGR2GRAY)
                if int(clean_qr.max()) <= 1:
                    clean_qr = clean_qr * 255
                _, clean_qr = cv2.threshold(clean_qr, 127, 255, cv2.THRESH_BINARY)
                module_count = max(int(clean_qr.shape[0]), int(clean_qr.shape[1]))
                module_pixels = max(4, min(16, 512 // max(module_count + 8, 1)))
                clean_qr = cv2.resize(
                    clean_qr,
                    None,
                    fx=module_pixels,
                    fy=module_pixels,
                    interpolation=cv2.INTER_NEAREST,
                )
                quiet_zone = 4 * module_pixels
                clean_qr = cv2.copyMakeBorder(
                    clean_qr,
                    quiet_zone,
                    quiet_zone,
                    quiet_zone,
                    quiet_zone,
                    cv2.BORDER_CONSTANT,
                    value=255,
                )
            else:
                point_array = np.asarray(points, dtype=np.float32).reshape(-1, 2)
                min_x = max(0, int(np.floor(point_array[:, 0].min())))
                max_x = min(detection_image.shape[1], int(np.ceil(point_array[:, 0].max())) + 1)
                min_y = max(0, int(np.floor(point_array[:, 1].min())))
                max_y = min(detection_image.shape[0], int(np.ceil(point_array[:, 1].max())) + 1)
                clean_qr = detection_image[min_y:max_y, min_x:max_x]
                if clean_qr.size <= 0:
                    return ""
                quiet_zone = max(12, min(clean_qr.shape[:2]) // 8)
                clean_qr = cv2.copyMakeBorder(
                    clean_qr,
                    quiet_zone,
                    quiet_zone,
                    quiet_zone,
                    quiet_zone,
                    cv2.BORDER_CONSTANT,
                    value=255,
                )

            success, output = cv2.imencode(".png", clean_qr)
            if not success:
                return ""
            output_bytes = output.tobytes()
            # Validate the exact PNG that will be returned, not only the source
            # screenshot.  This closes the crop/normalization loop and prevents
            # a transformed but unscannable image from reaching the client.
            output_image = cv2.imdecode(
                np.frombuffer(output_bytes, dtype=np.uint8),
                cv2.IMREAD_GRAYSCALE,
            )
            output_value, _, _ = cv2.QRCodeDetector().detectAndDecode(output_image)
            if str(output_value or "").strip() != str(decoded_value or "").strip():
                # OpenCV can decode some compact ECI codes only in their
                # original raster form; converting its ``straight_qr`` matrix
                # back to PNG may make those same valid codes undecodable.
                # Preserve the already decode-verified source pixels rather
                # than rejecting a QR that phone scanners can use.
                fallback_success, fallback_output = cv2.imencode(
                    ".png",
                    detection_image,
                )
                if not fallback_success:
                    return ""
                fallback_bytes = fallback_output.tobytes()
                fallback_image = cv2.imdecode(
                    np.frombuffer(fallback_bytes, dtype=np.uint8),
                    cv2.IMREAD_GRAYSCALE,
                )
                fallback_value, _, _ = cv2.QRCodeDetector().detectAndDecode(
                    fallback_image
                )
                if str(fallback_value or "").strip() != str(decoded_value or "").strip():
                    return ""
                output_bytes = fallback_bytes
        except Exception:
            logger.warning("Failed to validate embedded login QR image", exc_info=True)
            return ""

        return f"data:image/png;base64,{base64.b64encode(output_bytes).decode('ascii')}"

    async def _get_embedded_login_verification_reason(self, page, platform_key: str) -> str:
        """Return a non-sensitive reason code when a visible challenge is shown."""
        evaluation_script = """
({ textMarkers, selectors }) => {
  const isVisible = (element) => {
    if (!element) return false;
    for (let current = element; current && current.nodeType === Node.ELEMENT_NODE; current = current.parentElement) {
      const style = window.getComputedStyle(current);
      if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        style.visibility === 'collapse' ||
        Number(style.opacity) <= 0.01 ||
        current.hidden ||
        current.getAttribute('aria-hidden') === 'true'
      ) return false;
    }
    const rect = element.getBoundingClientRect();
    return (
      rect.width > 1 &&
      rect.height > 1 &&
      rect.bottom > 0 &&
      rect.right > 0 &&
      rect.top < window.innerHeight &&
      rect.left < window.innerWidth
    );
  };
  const visibleTextParts = [];
  if (document.body) {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let textNode;
    while ((textNode = walker.nextNode())) {
      const text = String(textNode.nodeValue || '').trim();
      const parent = textNode.parentElement;
      if (!text || !isVisible(parent)) continue;
      const range = document.createRange();
      range.selectNodeContents(textNode);
      const rect = range.getBoundingClientRect();
      if (
        rect.width <= 1 ||
        rect.height <= 1 ||
        rect.bottom <= 0 ||
        rect.right <= 0 ||
        rect.top >= window.innerHeight ||
        rect.left >= window.innerWidth
      ) continue;
      visibleTextParts.push(text);
    }
  }
  const visibleText = visibleTextParts.join(' ').toLowerCase();
  const compactVisibleText = visibleText.replace(/\\s+/g, '');
  const textMarker = textMarkers.find((marker) => {
    const normalizedMarker = String(marker).toLowerCase();
    return (
      visibleText.includes(normalizedMarker) ||
      compactVisibleText.includes(normalizedMarker.replace(/\\s+/g, ''))
    );
  });
  if (textMarker) return `text:${textMarker}`;
  for (const selector of selectors) {
    try {
      if (Array.from(document.querySelectorAll(selector)).some(isVisible)) return `selector:${selector}`;
    } catch (_) {
      // Ignore a selector that a platform browser does not understand.
    }
  }
  return '';
}
"""
        frames = list(getattr(page, "frames", []) or [])
        if not frames:
            frames = [page]
        arguments = {
            "textMarkers": list(EMBEDDED_LOGIN_VERIFICATION_TEXT_MARKERS),
            "selectors": list(EMBEDDED_LOGIN_VERIFICATION_SELECTORS),
        }
        for frame in frames:
            evaluate = getattr(frame, "evaluate", None)
            if not callable(evaluate):
                continue
            try:
                reason = await evaluate(evaluation_script, arguments)
            except Exception:
                continue
            if str(reason or "").strip():
                return f"{str(platform_key or 'unknown').strip() or 'unknown'}:{reason}"
        return ""

    @staticmethod
    async def _close_browser_quietly(browser, timeout_seconds: float = 5.0) -> None:
        try:
            if browser.is_connected():
                await asyncio.wait_for(browser.close(), timeout=timeout_seconds)
        except Exception:
            logger.warning("Timed out or failed while closing publish login browser", exc_info=True)

    @staticmethod
    def _is_retryable_embedded_browser_error(exc: Exception) -> bool:
        error_text = f"{type(exc).__name__}: {exc}".lower()
        crash_markers = (
            "target crashed",
            "targetclosed",
            "target closed",
            "target page, context or browser has been closed",
            "browser has been closed",
            "browser closed",
            "browser disconnected",
            "connection closed",
        )
        if any(marker in error_text for marker in crash_markers):
            return True
        if "timeout" in type(exc).__name__.lower():
            return False
        return any(
            marker in error_text
            for marker in ("browser process exited", "browser process terminated")
        )

    @staticmethod
    def _get_embedded_login_launch_args(platform_key: str) -> List[str]:
        # The server container provides an 8 GB /dev/shm mount.  Let Chromium
        # use it instead of forcing renderer buffers into the bind-mounted temp
        # directory.  Douyin's QR shell does not need WebGL, and disabling only
        # that unstable path keeps canvas-based QR capture available.
        args = ["--disable-gpu"]
        if platform_key == "douyin":
            args.extend(["--disable-webgl", "--disable-webgl2"])
        if platform_key in {"tencent", "kuaishou"}:
            args.append("--lang=en-GB")
        return args

    async def _finalize_embedded_login_storage_state(self, *, context, page, platform_key: str, target_path: Path) -> None:
        warmup_url = PLATFORM_SESSION_WARMUP_URLS.get(platform_key)
        if warmup_url:
            try:
                await page.goto(warmup_url, wait_until="domcontentloaded")
                await page.wait_for_timeout(2000)
            except Exception:
                pass
        try:
            await page.wait_for_timeout(1200)
        except Exception:
            pass
        await context.storage_state(path=str(target_path))

    async def _persist_embedded_login_result(
        self,
        platform_key: str,
        account_name: str,
        storage_state_json: str,
        user_id: str = "default_user",
        target_account_id: str = "",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        target_id = str(target_account_id or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        validated, validation_message = await self._validate_login_storage_state_before_persist(
            platform_key,
            storage_state_json,
        )
        if not validated:
            return False, validation_message, None
        if not target_id:
            return await self._save_embedded_login_account(platform_key, account_name, storage_state_json, resolved_user_id)

        now_str = self._now()
        with get_connection() as conn:
            updated = conn.execute(
                """
                UPDATE publish_accounts
                SET platform = ?, account_name = ?, status = ?, storage_state_json = ?,
                    updated_at = ?, last_validated_at = ?, last_error = ''
                WHERE id = ? AND user_id = ?
                """,
                (
                    platform_key,
                    account_name,
                    SYSTEM_STATUS_OK,
                    self._store_storage_state_json(storage_state_json),
                    now_str,
                    now_str,
                    target_id,
                    resolved_user_id,
                ),
            ).rowcount
            if updated == 0:
                return False, "目标账号不存在，无法完成重新扫码。", None

        account = self.get_account(target_id, resolved_user_id)
        if not account:
            return False, f"账号 {account_name} 已重新扫码，但保存记录失败。", None
        return True, f"账号 {account_name} 已完成重新扫码，并已自动校验状态。", account

    async def _persist_locally_validated_desktop_login_result(
        self,
        platform_key: str,
        account_name: str,
        storage_state_json: str,
        user_id: str = "default_user",
        target_account_id: str = "",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        """Persist a login already proven by the desktop-local browser.

        This method must remain free of platform network calls. In particular,
        it must not call ``_validate_login_storage_state_before_persist`` or
        ``validate_accounts``: either would replay the new cookies from the
        server's public IP immediately after a login performed on the user's
        computer. Generic storage limits and the platform-domain binding are
        enforced before the handoff token is consumed.
        """

        target_id = str(target_account_id or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not target_id:
            return await self._save_embedded_login_account(
                platform_key,
                account_name,
                storage_state_json,
                resolved_user_id,
            )

        now_str = self._now()
        with get_connection() as conn:
            updated = conn.execute(
                """
                UPDATE publish_accounts
                SET platform = ?, account_name = ?, status = ?, storage_state_json = ?,
                    updated_at = ?, last_validated_at = ?, last_error = ''
                WHERE id = ? AND user_id = ?
                """,
                (
                    platform_key,
                    account_name,
                    SYSTEM_STATUS_OK,
                    self._store_storage_state_json(storage_state_json),
                    now_str,
                    now_str,
                    target_id,
                    resolved_user_id,
                ),
            ).rowcount
            if updated == 0:
                return False, "目标账号不存在，无法完成重新扫码。", None

        account = self.get_account(target_id, resolved_user_id)
        if not account:
            return False, f"账号 {account_name} 已重新扫码，但保存记录失败。", None
        return True, f"账号 {account_name} 已完成重新扫码，并已在本机校验状态。", account

    async def _validate_login_storage_state_before_persist(
        self,
        platform_key: str,
        storage_state_json: str,
    ) -> tuple[bool, str]:
        from social_upload.account_validator import check_cookie

        platform_type = PLATFORM_TYPES.get(platform_key)
        if not platform_type:
            return False, "不支持的账号平台，无法校验登录状态。"
        try:
            with self._materialized_storage_state(storage_state_json, f"login_verify_{platform_key}") as cookie_file:
                is_valid = await self._run_async_in_worker(
                    lambda: check_cookie(platform_type, cookie_file, preview=False)
                )
        except Exception:
            logger.exception("Publish login storage validation failed for platform=%s", platform_key)
            return False, "登录状态校验失败，请重新扫码后再试。"
        if not is_valid:
            return False, "未检测到有效登录状态，请完成扫码后再试。"
        return True, "登录状态校验通过"

    async def _save_embedded_login_account(
        self,
        platform_key: str,
        account_name: str,
        storage_state_json: str,
        user_id: str = "default_user",
    ) -> tuple[bool, str, Dict[str, Any] | None]:
        resolved_user_id = self._resolve_user_id(user_id)
        with get_connection() as conn:
            exists = conn.execute(
                """
                SELECT id
                FROM publish_accounts
                WHERE user_id = ? AND platform = ? AND account_name = ?
                """,
                (resolved_user_id, platform_key, account_name),
            ).fetchone()
            if exists:
                return False, f"{PLATFORM_LABELS.get(platform_key, platform_key)} 账号 '{account_name}' 已存在", None

        now_str = self._now()
        account_id = uuid.uuid4().hex[:8]
        with get_connection() as conn:
            conn.execute(
                """
                    INSERT INTO publish_accounts (
                        id, user_id, platform, account_name, status, storage_state_json,
                        created_at, updated_at, last_validated_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                    """,
                    (
                        account_id,
                        resolved_user_id,
                        platform_key,
                        account_name,
                        SYSTEM_STATUS_OK,
                        self._store_storage_state_json(storage_state_json),
                        now_str,
                        now_str,
                        now_str,
                    ),
            )
        account = self.get_account(account_id, resolved_user_id)
        if not account:
            return False, f"账号 {account_name} 登录成功，但创建记录失败。", None
        return True, f"账号 {account_name} 已完成扫码登录，并已自动校验状态。", account

    def _serialize_embedded_login_session(self, session: EmbeddedLoginSession) -> Dict[str, Any]:
        return {
            "session_id": session.session_id,
            "platform": session.platform_label,
            "account_name": session.account_name,
            "status": session.status,
            "message": session.message,
            "qr_image_data_url": session.qr_image_data_url,
            "supported_embedded": session.supported_embedded,
            "poll_interval_ms": session.poll_interval_ms,
            "account_id": session.account_id or None,
        }

    def _get_embedded_login_session_object(self, session_id: str) -> EmbeddedLoginSession | None:
        with self._embedded_login_sessions_lock:
            return self._embedded_login_sessions.get(session_id)

    def _claim_embedded_login_finalization(self, session_id: str, *, owner: str) -> bool:
        """Atomically reserve persistence for one login completion path."""
        normalized_owner = str(owner or "").strip().lower()
        if normalized_owner not in {"server", "manual_browser", "manual_finalize"}:
            raise ValueError(f"Unsupported embedded login finalization owner: {owner}")
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(session_id)
            if not session:
                return False
            if session.status in {
                "finalizing",
                "success",
                "failed",
                "expired",
                "cancelled",
                EMBEDDED_LOGIN_DESKTOP_REQUIRED_STATUS,
            }:
                return False
            if session.cancel_event.is_set():
                return False
            if normalized_owner == "server":
                if session.manual_browser_active or session.status not in {"starting", "qr_ready"}:
                    return False
            elif not session.manual_browser_active or session.status != "manual_browser":
                return False
            session.status = "finalizing"
            session.message = "扫码已完成，正在保存并校验账号状态。"
            session.updated_at_ts = time.time()
            return True

    def _fail_embedded_login_finalization(self, session_id: str, message: str) -> bool:
        """Fail only the still-owned finalization, never a newer success path."""
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(session_id)
            if not session or session.status != "finalizing":
                return False
            session.status = "failed"
            session.message = str(message or "登录态保存失败，请重新授权。")
            session.updated_at_ts = time.time()
            session.ready_event.set()
            return True

    def _get_embedded_login_deadline_seconds(self, session: EmbeddedLoginSession) -> float:
        _ = session
        return 200.0

    def _get_embedded_login_default_url(self, platform_key: str) -> str:
        if platform_key == "douyin":
            return "https://creator.douyin.com/"
        if platform_key == "xhs":
            return "https://creator.xiaohongshu.com/login"
        if platform_key == "kuaishou":
            return "https://cp.kuaishou.com/profile"
        if platform_key == "tencent":
            return "https://channels.weixin.qq.com/login.html"
        return "about:blank"

    def _update_embedded_login_session(
        self,
        session_id: str,
        *,
        status: str | None = None,
        message: str | None = None,
        qr_image_data_url: str | None = None,
        account_id: str | None = None,
        current_url: str | None = None,
        latest_storage_state_json: str | None = None,
        signal_ready: bool = False,
        require_server_browser_owner: bool = False,
    ) -> bool:
        with self._embedded_login_sessions_lock:
            session = self._embedded_login_sessions.get(session_id)
            if not session:
                return False
            if require_server_browser_owner and (
                session.manual_browser_active or session.cancel_event.is_set()
            ):
                return False
            if status is not None:
                session.status = status
            if message is not None:
                session.message = message
            if qr_image_data_url is not None:
                session.qr_image_data_url = qr_image_data_url
            if account_id is not None:
                session.account_id = account_id
            if current_url is not None:
                session.current_url = current_url
            if latest_storage_state_json is not None:
                session.latest_storage_state_json = latest_storage_state_json
            session.updated_at_ts = time.time()
            if signal_ready:
                session.ready_event.set()
            return True

    def _prune_embedded_login_sessions(self) -> None:
        now_ts = time.time()
        with self._embedded_login_sessions_lock:
            for session in self._embedded_login_sessions.values():
                if (
                    session.status == "desktop_browser"
                    and session.desktop_handoff_expires_at_ts > 0
                    and session.desktop_handoff_expires_at_ts <= now_ts
                ):
                    session.status = "expired"
                    session.message = "本机浏览器授权已超时，请重新发起授权。"
                    session.qr_image_data_url = ""
                    session.desktop_handoff_token_hash = ""
                    session.desktop_handoff_expires_at_ts = 0.0
                    session.desktop_handoff_used = False
                    session.manual_browser_active = False
                    session.cancel_event.set()
                    session.updated_at_ts = now_ts
                    session.ready_event.set()
            expired_ids = [
                session_id
                for session_id, session in self._embedded_login_sessions.items()
                if now_ts - session.updated_at_ts > 1800
            ]
            for session_id in expired_ids:
                session = self._embedded_login_sessions.get(session_id)
                if session:
                    session.cancel_event.set()
                self._embedded_login_sessions.pop(session_id, None)

    @staticmethod
    def _should_mark_account_invalid_from_publish_failure(status: str, message: str) -> bool:
        raw_status = str(status or "").strip()
        raw_message = str(message or "").strip()
        if not raw_message:
            return False

        normalized = raw_message.lower()
        if raw_status == "成功":
            return False

        direct_markers = (
            "登录态为空",
            "需要重新登录",
            "需要重新扫码授权",
            "请先到账号管理里重新扫码授权",
            "cookie已失效",
            "cookie 失效",
            "cookie失效",
            "扫码登录",
            "安全验证",
            "短信验证码",
            "验证码登录",
            "页面重定向到",
            "cookie失效，页面重定向到",
        )
        if any(marker in raw_message for marker in direct_markers):
            return True

        cookie_markers = ("cookie", "session", "passport", "login", "relogin", "reauthorize", "qr", "verify")
        invalid_markers = ("expired", "invalid", "redirected", "redirect", "sign in", "login required", "verify")
        return any(marker in normalized for marker in cookie_markers) and any(marker in normalized for marker in invalid_markers)

    def _mark_account_invalid_for_publish_failure(self, account_id: str, user_id: str, message: str) -> None:
        self._update_account_validation(
            account_id,
            user_id,
            SYSTEM_STATUS_INVALID,
            self._now(),
            str(message or "登录态已失效，需要重新扫码授权"),
        )

    def _update_account_validation(self, account_id: str, user_id: str, status: str, validated_at: str, last_error: str) -> None:
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE publish_accounts
                SET status = ?, updated_at = ?, last_validated_at = ?, last_error = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, validated_at, validated_at, last_error, account_id, self._resolve_user_id(user_id)),
            )

    def _migrate_legacy_accounts_if_needed(self) -> None:
        with get_connection() as conn:
            row = conn.execute("SELECT COUNT(1) AS count FROM publish_accounts").fetchone()
            if row and int(row["count"]) > 0:
                return

        if not self._legacy_accounts_file.exists():
            return

        try:
            payload = json.loads(self._legacy_accounts_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        accounts = payload.get("accounts", []) if isinstance(payload, dict) else []
        if not isinstance(accounts, list) or not accounts:
            return

        with get_connection() as conn:
            for raw in accounts:
                if not isinstance(raw, dict):
                    continue
                platform_key = self._normalize_platform(str(raw.get("platform", "") or ""))
                account_name = str(raw.get("account_name", "") or "").strip()
                if not platform_key or not account_name:
                    continue
                account_id = str(raw.get("id", "") or "").strip() or uuid.uuid4().hex[:8]
                cookie_file = str(raw.get("cookie_file", "") or "").strip()
                storage_state_json = ""
                if cookie_file:
                    cookie_path = self._legacy_cookies_dir / cookie_file
                    if cookie_path.exists():
                        try:
                            storage_state_json = cookie_path.read_text(encoding="utf-8")
                        except OSError:
                            storage_state_json = ""
                created_at = str(raw.get("create_time", "") or "").strip() or self._now()
                status = str(raw.get("status", "") or SYSTEM_STATUS_PENDING).strip() or SYSTEM_STATUS_PENDING
                conn.execute(
                    """
                    INSERT OR IGNORE INTO publish_accounts (
                        id, platform, account_name, status, storage_state_json,
                        created_at, updated_at, last_validated_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '', '')
                    """,
                    (
                        account_id,
                        platform_key,
                        account_name,
                        status,
                        self._store_storage_state_json(storage_state_json),
                        created_at,
                        created_at,
                    ),
                )

    @contextmanager
    def _materialized_storage_state(self, storage_state_json: str, prefix: str) -> Iterator[str]:
        path = self._runtime_cookie_dir / f"{prefix}_{uuid.uuid4().hex}.json"
        path.write_text(storage_state_json, encoding="utf-8")
        try:
            yield str(path)
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    def _normalize_platform(platform: str) -> str:
        return PLATFORM_KEYS.get(str(platform or "").strip(), "")

    @staticmethod
    def _normalize_tags(tags: List[str] | str) -> List[str]:
        if isinstance(tags, list):
            return [str(tag).strip() for tag in tags if str(tag).strip()]
        raw = str(tags or "").strip()
        if not raw:
            return []
        parts = raw.split(",") if "," in raw else raw.split()
        return [part.strip() for part in parts if part.strip()]

    @staticmethod
    def _normalize_publish_at(publish_at: datetime | str | None) -> datetime | int:
        if publish_at in (None, "", 0):
            return 0

        if isinstance(publish_at, datetime):
            scheduled = publish_at
        else:
            raw = str(publish_at or "").strip()
            if not raw:
                return 0
            try:
                scheduled = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                scheduled = None
                for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
                    try:
                        scheduled = datetime.strptime(raw, fmt)
                        break
                    except ValueError:
                        continue
                if scheduled is None:
                    raise ValueError("publish_at must use 'YYYY-MM-DD HH:MM' or ISO 8601 format")

        if scheduled.tzinfo is not None:
            scheduled = scheduled.astimezone().replace(tzinfo=None)

        if scheduled <= datetime.now():
            raise ValueError("publish_at must be in the future")

        return scheduled

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _row_to_public_item(row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "platform": PLATFORM_LABELS.get(row["platform"], row["platform"]),
            "account_name": row["account_name"],
            "status": row["status"],
        }

    @staticmethod
    def _row_to_internal_item(row) -> Dict[str, Any]:
        platform_key = str(row["platform"])
        return {
            "id": row["id"],
            "platform_key": platform_key,
            "platform": PLATFORM_LABELS.get(platform_key, platform_key),
            "account_name": row["account_name"],
            "status": row["status"],
            "storage_state_json": PublishAccountService._load_storage_state_json(row["storage_state_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_validated_at": row["last_validated_at"],
            "last_error": row["last_error"],
        }
