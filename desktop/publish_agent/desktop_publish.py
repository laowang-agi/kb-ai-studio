# -*- coding: utf-8 -*-
"""Local desktop publishing helper.

The Electron main process downloads the generated video/cover and selected
account sessions to a temporary directory, then invokes this helper. The helper
reuses the existing social_upload platform uploaders, but does not import or run
the server FastAPI app.
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import multiprocessing
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

RESULT_MARKER = "KB_DESKTOP_PUBLISH_RESULT_JSON="
VIEW_WORKS_EVENT_MARKER = "KB_DESKTOP_VIEW_WORKS_EVENT_JSON="
LOGIN_PLATFORMS = {"douyin", "kuaishou", "xhs", "tencent"}
MAX_STORAGE_STATE_BYTES = 1024 * 1024
MAX_STORAGE_STATE_COOKIES = 500
MAX_STORAGE_STATE_ORIGINS = 200
VIEW_WORKS_COOKIE_DOMAIN_SUFFIXES = {
    "douyin": ("douyin.com", "bytedance.com", "snssdk.com"),
    "kuaishou": ("kuaishou.com", "gifshow.com"),
    "xhs": ("xiaohongshu.com",),
    "tencent": ("weixin.qq.com", "qq.com"),
}


def _configure_utf8_stdio() -> None:
    """Keep Electron's UTF-8 pipe contract stable on Chinese Windows hosts."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


_configure_utf8_stdio()

backend_libs = os.environ.get("KB_DESKTOP_BACKEND_LIBS", "").strip()
if backend_libs and backend_libs not in sys.path:
    sys.path.insert(0, backend_libs)

# Source builds import the shared account-login engine from the repo backend.
# PyInstaller resolves the same package through its explicit ``--paths`` entry.
backend_root = os.environ.get("KB_DESKTOP_BACKEND_ROOT", "").strip()
if not backend_root:
    source_backend_root = Path(__file__).resolve().parents[2] / "backend"
    if source_backend_root.is_dir():
        backend_root = str(source_backend_root)
if backend_root and backend_root not in sys.path:
    sys.path.insert(0, backend_root)

from local_qr_login import (  # noqa: E402 - paths are configured above
    LOGIN_EVENT_MARKER,
    DesktopLocalQrLoginRunner,
)


def _load_payload(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _normalize_publish_at(value: Any) -> datetime | int:
    if value in (None, "", 0):
        return 0
    raw = str(value).strip()
    if not raw:
        return 0
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _validate_storage_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("The browser login state is invalid.")
    cookies = value.get("cookies")
    origins = value.get("origins")
    if not isinstance(cookies, list) or not cookies or not isinstance(origins, list):
        raise ValueError("The browser login state is incomplete.")
    if len(cookies) > MAX_STORAGE_STATE_COOKIES or len(origins) > MAX_STORAGE_STATE_ORIGINS:
        raise ValueError("The browser login state contains too many entries.")
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_STORAGE_STATE_BYTES:
        raise ValueError("The browser login state is too large.")
    return value


def _storage_domain_matches(value: Any, allowed_suffixes: tuple[str, ...]) -> bool:
    domain = str(value or "").strip().lower().lstrip(".").rstrip(".")
    return bool(domain) and any(
        domain == suffix or domain.endswith(f".{suffix}")
        for suffix in allowed_suffixes
    )


def _sanitize_storage_state_for_platform(
    platform_key: str,
    storage_state: Any,
) -> dict[str, Any]:
    normalized_platform = str(platform_key or "").strip().lower()
    allowed_suffixes = VIEW_WORKS_COOKIE_DOMAIN_SUFFIXES.get(normalized_platform)
    if not allowed_suffixes:
        raise ValueError("This publishing platform is not supported.")
    state = _validate_storage_state(storage_state)
    cookies = [
        dict(cookie)
        for cookie in state["cookies"]
        if isinstance(cookie, dict)
        and isinstance(cookie.get("name"), str)
        and 0 < len(cookie["name"]) <= 1024
        and isinstance(cookie.get("value"), str)
        and isinstance(cookie.get("path"), str)
        and cookie["path"].startswith("/")
        and _storage_domain_matches(cookie.get("domain"), allowed_suffixes)
    ]
    if not cookies:
        raise ValueError("The browser login state does not belong to this platform.")
    origins = []
    for origin in state["origins"]:
        if not isinstance(origin, dict):
            continue
        parsed = urlparse(str(origin.get("origin") or ""))
        if parsed.scheme in {"http", "https"} and _storage_domain_matches(
            parsed.hostname,
            allowed_suffixes,
        ):
            origins.append(dict(origin))
    return _validate_storage_state({"cookies": cookies, "origins": origins})


def _try_open_win32_nonblocking_pipe_fd(stream: Any) -> tuple[int, int] | None:
    """Return ``(fd, win32_handle)`` only when ``stream`` is a real Win32 pipe.

    Holding a blocking ``ReadFile`` on ``sys.stdin`` (an anonymous Windows pipe)
    serializes kernel handle operations on ``STD_INPUT_HANDLE`` and can deadlock
    child ``CreateProcess`` / ``multiprocessing`` spawns in the same process.
    Polling with ``PeekNamedPipe`` before ``os.read`` keeps the pipe handle free
    until bytes are actually buffered or the parent closes the pipe.
    """

    if not sys.platform.startswith("win"):
        return None
    fileno = getattr(stream, "fileno", None)
    if not callable(fileno):
        return None
    try:
        import msvcrt

        fd = int(fileno())
        handle = int(msvcrt.get_osfhandle(fd))
        avail = ctypes.c_ulong(0)
        ok = ctypes.windll.kernel32.PeekNamedPipe(
            ctypes.c_void_p(handle),
            None,
            0,
            None,
            ctypes.byref(avail),
            None,
        )
        if not ok:
            err = ctypes.windll.kernel32.GetLastError()
            # 109 = ERROR_BROKEN_PIPE, 233 = ERROR_PIPE_NOT_CONNECTED (EOF pipe)
            if err in (109, 233):
                return (fd, handle)
            return None
        return (fd, handle)
    except (AttributeError, OSError, TypeError, ValueError, io.UnsupportedOperation):
        return None


def _iter_win32_pipe_chunks(fd: int, handle: int):
    """Yield available byte chunks from a Win32 pipe without blocking ReadFile."""

    kernel32 = ctypes.windll.kernel32
    avail = ctypes.c_ulong(0)
    handle_ptr = ctypes.c_void_p(handle)
    while True:
        ok = kernel32.PeekNamedPipe(
            handle_ptr,
            None,
            0,
            None,
            ctypes.byref(avail),
            None,
        )
        if not ok:
            return
        if avail.value <= 0:
            time.sleep(0.05)
            continue
        try:
            chunk = os.read(fd, min(int(avail.value), 4096))
        except OSError:
            return
        if not chunk:
            return
        yield chunk


def _start_parent_disconnect_monitor(
    disconnected: threading.Event,
    stream: Any = None,
) -> threading.Thread:
    """Set ``disconnected`` when Electron's stdin pipe reaches EOF."""

    source = stream
    if source is None:
        source = getattr(sys.stdin, "buffer", sys.stdin)
    pipe_info = _try_open_win32_nonblocking_pipe_fd(source)

    def monitor() -> None:
        try:
            if pipe_info is not None:
                for _chunk in _iter_win32_pipe_chunks(*pipe_info):
                    pass
            else:
                while source.read(1):
                    pass
        except (AttributeError, OSError, ValueError):
            pass
        finally:
            disconnected.set()

    thread = threading.Thread(
        target=monitor,
        name="kb-view-works-parent-monitor",
        daemon=True,
    )
    thread.start()
    return thread


def _runtime_self_check() -> dict[str, Any]:
    """Verify imports and static resources inside the packaged helper.

    This operation performs no network access and opens no browser.  It exists
    so the final .app can be checked as a black box before release.
    """

    from social_upload import login_handlers
    from social_upload.browser_runtime import resolve_social_upload_resource
    from social_upload.video_publisher import publish_to_platform
    from social_upload.view_works import open_account_works

    stealth_path = resolve_social_upload_resource("su_utils", "stealth.min.js")
    stealth_bytes = stealth_path.read_bytes()
    if not stealth_bytes:
        raise RuntimeError("The browser stealth resource is empty.")
    if not callable(login_handlers.douyin_login) or not callable(publish_to_platform):
        raise RuntimeError("The desktop publishing runtime is incomplete.")
    if not callable(DesktopLocalQrLoginRunner):
        raise RuntimeError("The desktop local QR login runtime is incomplete.")
    if not callable(open_account_works):
        raise RuntimeError("The desktop view-works runtime is incomplete.")
    return {
        "status": "completed",
        "checks": {
            "login_handlers_importable": True,
            "video_publisher_importable": True,
            "local_qr_login_importable": True,
            "view_works_importable": True,
            "stealth_resource_readable": True,
            "stealth_resource_bytes": len(stealth_bytes),
        },
    }


async def _view_publish_account_works(
    payload: dict[str, Any],
    *,
    parent_disconnected: threading.Event | None = None,
) -> dict[str, Any]:
    """Open one fixed platform works page using only this desktop's browser."""

    from social_upload.view_works import open_account_works

    account_id = str(payload.get("account_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", account_id):
        raise ValueError("The publishing account identifier is invalid.")
    platform_key = str(payload.get("platform_key") or "").strip().lower()
    if platform_key not in LOGIN_PLATFORMS:
        raise ValueError("This publishing platform is not supported by the desktop app.")
    account_name = str(payload.get("account_name") or "").strip()
    if not account_name or len(account_name) > 200:
        raise ValueError("The publishing account name is invalid.")
    storage_state = _sanitize_storage_state_for_platform(
        platform_key,
        payload.get("storage_state"),
    )
    opened = False

    def notify_opened() -> None:
        nonlocal opened
        if opened:
            return
        opened = True
        event = {
            "status": "opened",
            "account_id": account_id,
            "platform_key": platform_key,
        }
        print(
            VIEW_WORKS_EVENT_MARKER
            + json.dumps(event, ensure_ascii=False, separators=(",", ":")),
            flush=True,
        )

    await open_account_works(
        platform_key=platform_key,
        account_name=account_name,
        storage_state=storage_state,
        on_opened=notify_opened,
        should_close=(
            parent_disconnected.is_set
            if parent_disconnected is not None
            else None
        ),
    )
    if not opened:
        raise RuntimeError("The local works page did not open.")
    return {"status": "completed"}


async def _login_publish_account(payload: dict[str, Any]) -> dict[str, Any]:
    """Open the existing local Playwright login flow and return its storage state.

    Platform-specific navigation stays in ``social_upload.login_handlers`` so
    desktop publishing and desktop account binding cannot drift into two
    independent login implementations.
    """
    from social_upload.login_handlers import douyin_login, kuaishou_login, tencent_login, xhs_login

    platform_key = str(payload.get("platform_key") or "").strip().lower()
    if platform_key not in LOGIN_PLATFORMS:
        raise ValueError("This publishing platform is not supported by the desktop app.")
    handlers = {
        "douyin": douyin_login,
        "kuaishou": kuaishou_login,
        "xhs": xhs_login,
        "tencent": tencent_login,
    }
    with tempfile.TemporaryDirectory(prefix="kb-ai-account-login-") as login_dir:
        storage_path = Path(login_dir) / "storage-state.json"
        completed = await handlers[platform_key](str(storage_path))
        if not completed or not storage_path.is_file():
            return {
                "status": "cancelled",
                "code": "LOGIN_NOT_COMPLETED",
                "message": "登录未完成，请重新打开本机浏览器后扫码。",
            }
        try:
            storage_state = _validate_storage_state(json.loads(storage_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError("The browser returned an invalid login state.") from exc
        return {"status": "completed", "storage_state": storage_state}


def _start_login_command_reader(
    reveal_requested: threading.Event,
    cancel_requested: threading.Event | None = None,
) -> None:
    """Read control messages from Electron without ever logging their input."""

    stdin_stream = sys.stdin
    pipe_info = _try_open_win32_nonblocking_pipe_fd(stdin_stream)

    def handle_raw_line(raw_line: str) -> None:
        try:
            command = json.loads(raw_line)
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        command_name = (
            str(command.get("command") or "").strip().lower()
            if isinstance(command, dict)
            else ""
        )
        if command_name == "reveal":
            reveal_requested.set()
        elif command_name == "cancel" and cancel_requested is not None:
            cancel_requested.set()

    def read_commands() -> None:
        try:
            if pipe_info is not None:
                pending = b""
                for chunk in _iter_win32_pipe_chunks(*pipe_info):
                    pending += chunk
                    while b"\n" in pending:
                        line_bytes, pending = pending.split(b"\n", 1)
                        handle_raw_line(line_bytes.decode("utf-8", errors="replace"))
                if pending.strip():
                    handle_raw_line(pending.decode("utf-8", errors="replace"))
                return
            for raw_line in stdin_stream:
                handle_raw_line(raw_line)
        except (OSError, ValueError):
            return

    threading.Thread(
        target=read_commands,
        name="kb-desktop-login-control",
        daemon=True,
    ).start()


async def _login_publish_account_embedded(payload: dict[str, Any]) -> dict[str, Any]:
    """Run QR login entirely on this desktop's network and browser runtime."""

    platform_key = str(payload.get("platform_key") or "").strip().lower()
    if platform_key not in LOGIN_PLATFORMS:
        raise ValueError("This publishing platform is not supported by the desktop app.")
    session_id = str(payload.get("session_id") or "").strip() or uuid.uuid4().hex
    if len(session_id) > 128:
        raise ValueError("The desktop login session identifier is invalid.")

    reveal_requested = threading.Event()
    cancel_requested = threading.Event()
    _start_login_command_reader(reveal_requested, cancel_requested)

    def emit_event(event: dict[str, Any]) -> None:
        public_event = {
            "session_id": session_id,
            "platform_key": platform_key,
            **event,
        }
        print(
            LOGIN_EVENT_MARKER
            + json.dumps(public_event, ensure_ascii=False, separators=(",", ":")),
            flush=True,
        )

    with tempfile.TemporaryDirectory(prefix="kb-ai-embedded-login-") as runtime_dir:
        runner = DesktopLocalQrLoginRunner(
            session_id=session_id,
            platform_key=platform_key,
            runtime_dir=Path(runtime_dir),
            emit_event=emit_event,
            reveal_requested=reveal_requested,
            cancel_requested=cancel_requested,
        )
        return await runner.run()


async def _publish_with_state_updates(
    payload: dict[str, Any],
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, Any]]]:
    from social_upload.video_publisher import publish_to_platform

    video_path = str(payload.get("video_path") or "").strip()
    cover_path = str(payload.get("cover_path") or "").strip() or None
    title = str(payload.get("title") or "").strip()
    tags = [str(tag).strip() for tag in list(payload.get("tags") or []) if str(tag).strip()]
    publish_at = _normalize_publish_at(payload.get("publish_at"))
    declaration_type = str(payload.get("declaration_type") or "").strip() or None
    accounts = list(payload.get("accounts") or [])
    results: dict[str, dict[str, str]] = {}
    updated_states: dict[str, dict[str, Any]] = {}

    if not video_path or not Path(video_path).exists():
        raise FileNotFoundError(f"Publish video does not exist: {video_path}")

    with tempfile.TemporaryDirectory(prefix="kb-ai-publish-cookies-") as cookie_dir:
        for index, account in enumerate(accounts, start=1):
            account_id = str(account.get("id") or "").strip()
            account_name = str(account.get("account_name") or account_id or f"account_{index}").strip()
            platform_key = str(account.get("platform_key") or "").strip()
            platform_label = str(account.get("platform") or platform_key).strip()
            storage_state_json = str(account.get("storage_state_json") or "").strip()

            if not platform_key or not storage_state_json:
                results[account_name] = {
                    "platform": platform_label,
                    "status": "failed",
                    "message": "Account login state is empty. Please scan and authorize the account again.",
                }
                continue

            cookie_path = Path(cookie_dir) / f"{platform_key}_{index}.json"
            cookie_path.write_text(storage_state_json, encoding="utf-8")
            print(f"[desktop-publish] [{index}/{len(accounts)}] {platform_label} / {account_name}")

            try:
                status, message = await publish_to_platform(
                    platform=platform_key,
                    account_name=account_name,
                    cookie_file=str(cookie_path),
                    video_path=video_path,
                    title=title,
                    tags=tags,
                    thumbnail_path=cover_path,
                    publish_date=publish_at,
                    declaration_type=declaration_type,
                )
            except Exception as exc:  # pragma: no cover - defensive subprocess boundary
                status, message = "failed", str(exc)

            if account_id and cookie_path.is_file():
                try:
                    refreshed_text = cookie_path.read_text(encoding="utf-8").strip()
                    if refreshed_text and (
                        status in {"成功", "success", "completed"}
                        or refreshed_text != storage_state_json
                    ):
                        parsed_refreshed = json.loads(refreshed_text)
                        if isinstance(parsed_refreshed, dict) and isinstance(parsed_refreshed.get("cookies"), list):
                            updated_states[account_id] = parsed_refreshed
                except Exception:
                    pass

            results[account_name] = {
                "platform": platform_label,
                "status": status,
                "message": message,
            }

    return results, updated_states


async def _publish(payload: dict[str, Any]) -> dict[str, dict[str, str]]:
    results, _ = await _publish_with_state_updates(payload)
    return results


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "--runtime-self-check":
        try:
            result = _runtime_self_check()
            print(RESULT_MARKER + json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            return 0
        except Exception:
            print(
                RESULT_MARKER
                + json.dumps(
                    {
                        "status": "failed",
                        "code": "DESKTOP_RUNTIME_SELF_CHECK_FAILED",
                        "message": "The packaged desktop publishing runtime is incomplete.",
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            return 1
    if len(sys.argv) < 2:
        print("Usage: desktop_publish.py <payload.json>", file=sys.stderr)
        return 2
    try:
        payload_path = Path(sys.argv[1])
        payload = _load_payload(str(payload_path))
        operation = str(payload.get("operation") or "publish_video").strip()
        if operation == "view_publish_account_works":
            # The works browser can remain open for hours. Remove the
            # credential-bearing handoff file immediately after reading it.
            payload_path.unlink(missing_ok=True)
        if operation == "login_publish_account_embedded":
            result = asyncio.run(_login_publish_account_embedded(payload))
        elif operation == "login_publish_account":
            result = asyncio.run(_login_publish_account(payload))
        elif operation == "view_publish_account_works":
            parent_disconnected = threading.Event()
            _start_parent_disconnect_monitor(parent_disconnected)
            result = asyncio.run(
                _view_publish_account_works(
                    payload,
                    parent_disconnected=parent_disconnected,
                )
            )
        elif operation == "publish_video":
            pub_results, updated_states = asyncio.run(_publish_with_state_updates(payload))
            result = {
                "status": "completed",
                "results": pub_results,
                "updated_storage_states": updated_states,
            }
        else:
            raise ValueError("Unsupported desktop helper operation.")
        print(RESULT_MARKER + json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except Exception:
        # This process boundary is consumed by Electron. Do not expose browser
        # command lines, cookie values, local paths, or a Python traceback.
        print(
            RESULT_MARKER
            + json.dumps(
                {
                    "status": "failed",
                    "code": "DESKTOP_HELPER_FAILED",
                    "message": "本机浏览器操作失败，请关闭浏览器后重试。",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 1


if __name__ == "__main__":
    # Required for the bounded QR decoder subprocess in PyInstaller builds.
    multiprocessing.freeze_support()
    raise SystemExit(main())
