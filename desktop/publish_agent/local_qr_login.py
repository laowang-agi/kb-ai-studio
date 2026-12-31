# -*- coding: utf-8 -*-
"""Desktop-local QR login built on the server's proven embedded login engine.

The browser runs on the user's computer, so platform traffic keeps the user's
normal public/NAT egress IP.  The server engine remains the single source for
platform navigation, QR extraction, challenge detection, and login-completion
proof; this adapter only replaces persistence with a result callback and adds
desktop-window visibility control.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import ctypes.util
import hashlib
import json
import logging
import multiprocessing
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from app.services.publish_account_service import (
    DOUYIN_QR_DATA_SELECTOR,
    KUAISHOU_QR_DATA_SELECTOR,
    PLATFORM_SESSION_WARMUP_URLS,
    EmbeddedLoginDesktopRequiredError,
    EmbeddedLoginSession,
    PublishAccountService,
)


logger = logging.getLogger(__name__)

LOGIN_EVENT_MARKER = "KB_DESKTOP_LOGIN_EVENT_JSON="
SUPPORTED_PLATFORMS = {"douyin", "kuaishou", "xhs", "tencent"}
LOCAL_QR_DATA_MAX_BYTES = 6 * 1024 * 1024
LOCAL_QR_DECODE_TIMEOUT_SECONDS = 4.0
LOCAL_QR_SESSION_TIMEOUT_SECONDS = 510.0
LOCAL_QR_REVEALED_DEADLINE_SECONDS = 480.0
_CRITICAL_AUTH_COOKIE_NAMES = frozenset(
    {
        "sessionid",
        "sessionid_ss",
        "sid_tt",
        "galaxy.creator.beaker.session.id",
        "galaxy_creator_session_id",
        "access-token-creator.xiaohongshu.com",
        "customer-sso-sid",
        "x-user-id-creator.xiaohongshu.com",
        "web_session",
        "kuaishou.web.cp.api_st",
        "passToken",
        "wxuin",
        "finder_username",
        "finder_uin",
        "ticket",
    }
)
XHS_DESKTOP_QR_DATA_SELECTOR = ", ".join(
    (
        "img.css-1lhmg90[src^='data:image/']:visible",
        "img[class*='qrcode'][src^='data:image/']:visible",
        "img[src^='data:image/']:visible",
    )
)


def _decode_qr_worker(data_url: str, connection) -> None:
    """Decode one untrusted image outside the long-lived helper process."""

    try:
        connection.send(PublishAccountService._normalize_decodable_qr_data_url(data_url))
    except BaseException:
        # The subprocess boundary is intentionally opaque. The caller only
        # needs to know that this candidate was not safe/decodable.
        try:
            connection.send("")
        except BaseException:
            pass
    finally:
        try:
            connection.close()
        except BaseException:
            pass


class _WindowsBrowserWindowController:
    """Hide only Chromium windows created from the configured bundled binary."""

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _GWL_EXSTYLE = -20
    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_EX_APPWINDOW = 0x00040000
    _WS_EX_NOACTIVATE = 0x08000000
    _SW_HIDE = 0
    _SW_SHOWNOACTIVATE = 4
    _SW_RESTORE = 9
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOZORDER = 0x0004
    _SWP_NOACTIVATE = 0x0010
    _SWP_FRAMECHANGED = 0x0020

    def __init__(self) -> None:
        self._executable_path = ""
        self._baseline_handles: set[int] = set()
        self._original_styles: dict[int, int] = {}
        self._auto_hide_stop = threading.Event()

    @staticmethod
    def _normalized_path(value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        return os.path.normcase(os.path.realpath(os.path.abspath(raw)))

    def arm(self, executable_path: str) -> None:
        self._auto_hide_stop.set()
        self._executable_path = self._normalized_path(executable_path)
        self._baseline_handles = set(self._matching_handles()) if self._executable_path else set()
        self._auto_hide_stop = threading.Event()
        if sys.platform.startswith("win") and self._executable_path:
            threading.Thread(
                target=self._auto_hide_new_window,
                args=(self._auto_hide_stop,),
                name="kb-desktop-browser-hide",
                daemon=True,
            ).start()

    def _auto_hide_new_window(self, stop_event: threading.Event) -> None:
        deadline = time.monotonic() + 10.0
        while not stop_event.is_set() and time.monotonic() < deadline:
            if self.hide():
                return
            stop_event.wait(0.05)

    @property
    def is_armed(self) -> bool:
        return sys.platform.startswith("win") and bool(self._executable_path)

    def _matching_handles(self) -> list[int]:
        if not sys.platform.startswith("win") or not self._executable_path:
            return []

        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handles: list[int] = []

        def process_path(process_id: int) -> str:
            process = kernel32.OpenProcess(
                self._PROCESS_QUERY_LIMITED_INFORMATION,
                False,
                process_id,
            )
            if not process:
                return ""
            try:
                capacity = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(capacity.value)
                if not kernel32.QueryFullProcessImageNameW(
                    process,
                    0,
                    buffer,
                    ctypes.byref(capacity),
                ):
                    return ""
                return self._normalized_path(buffer.value)
            finally:
                kernel32.CloseHandle(process)

        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        @callback_type
        def enum_window(hwnd, _lparam):
            class_name = ctypes.create_unicode_buffer(256)
            if not user32.GetClassNameW(hwnd, class_name, len(class_name)):
                return True
            if class_name.value != "Chrome_WidgetWin_1":
                return True
            process_id = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            if process_id.value and process_path(process_id.value) == self._executable_path:
                handles.append(int(hwnd))
            return True

        user32.EnumWindows(enum_window, 0)
        return handles

    def _session_handles(self) -> list[int]:
        return [
            handle
            for handle in self._matching_handles()
            if handle not in self._baseline_handles
        ]

    def hide(self) -> bool:
        if not sys.platform.startswith("win"):
            return False

        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        handled = False
        for handle in self._session_handles():
            style = int(user32.GetWindowLongW(handle, self._GWL_EXSTYLE))
            self._original_styles.setdefault(handle, style)
            # Keep the window in non-minimized off-screen toolwindow mode rather
            # than SW_HIDE/minimized: SW_HIDE/minimized sets document.hidden=true
            # and freezes Chromium's requestAnimationFrame on Windows, causing
            # QR painting and Playwright element screenshots to hang/fail.
            hidden_style = (
                style | self._WS_EX_TOOLWINDOW | self._WS_EX_NOACTIVATE
            ) & ~self._WS_EX_APPWINDOW
            user32.SetWindowLongW(handle, self._GWL_EXSTYLE, hidden_style)
            user32.ShowWindow(handle, self._SW_SHOWNOACTIVATE)
            user32.SetWindowPos(
                handle,
                0,
                -32000,
                -32000,
                1280,
                920,
                self._SWP_NOZORDER
                | self._SWP_NOACTIVATE
                | self._SWP_FRAMECHANGED,
            )
            handled = True
        return handled

    def reveal(self) -> bool:
        if not sys.platform.startswith("win"):
            return False

        self._auto_hide_stop.set()

        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        swp_show = 0x0040
        handles = set(self._session_handles()) | set(self._original_styles)
        handled = False
        for handle in handles:
            original_style = self._original_styles.get(handle)
            if original_style is not None:
                user32.SetWindowLongW(handle, self._GWL_EXSTYLE, original_style)
                user32.SetWindowPos(
                    handle,
                    0,
                    0,
                    0,
                    0,
                    0,
                    self._SWP_NOSIZE
                    | self._SWP_NOMOVE
                    | self._SWP_NOZORDER
                    | self._SWP_FRAMECHANGED,
                )
            user32.ShowWindow(handle, self._SW_RESTORE)
            user32.SetWindowPos(
                handle,
                -1,
                0,
                0,
                0,
                0,
                self._SWP_NOSIZE | self._SWP_NOMOVE | swp_show,
            )
            user32.SetWindowPos(
                handle,
                -2,
                0,
                0,
                0,
                0,
                self._SWP_NOSIZE | self._SWP_NOMOVE | swp_show,
            )
            user32.SetForegroundWindow(handle)
            handled = True
        return handled


_MAC_APP_VISIBILITY_SCRIPT = r"""
function run(argv) {
  ObjC.import("AppKit");
  const pid = Number(argv[0]);
  const action = String(argv[1] || "");
  const expectedPath = String(argv[2] || "");
  if (!Number.isInteger(pid) || pid <= 0) {
    return "invalid";
  }
  let app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(pid);
  if (app.isNil()) {
    return "missing";
  }
  const processPath = String(ObjC.unwrap(app.executableURL.path) || "");
  const bundleIdentifier = String(ObjC.unwrap(app.bundleIdentifier) || "");
  if (
    Boolean(app.terminated)
    || Number(app.processIdentifier) !== pid
    || processPath !== expectedPath
    || bundleIdentifier !== "org.chromium.Chromium"
  ) {
    return "mismatch";
  }
  const expectedHidden = action === "hide";
  if (!expectedHidden && action !== "reveal") {
    return "invalid";
  }
  if (expectedHidden && Boolean(app.hidden)) {
    return "ok";
  }
  const options = Number($.NSApplicationActivateAllWindows)
    | Number($.NSApplicationActivateIgnoringOtherApps);
  for (let attempt = 0; attempt < 80; attempt += 1) {
    if (expectedHidden) {
      app.performSelector("hide");
    } else {
      app.performSelector("unhide");
      app.activateWithOptions(options);
    }
    $.NSThread.sleepForTimeInterval(0.025);
    app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(pid);
    if (app.isNil()) {
      return "missing";
    }
    const currentPath = String(ObjC.unwrap(app.executableURL.path) || "");
    const currentBundle = String(ObjC.unwrap(app.bundleIdentifier) || "");
    if (
      Boolean(app.terminated)
      || Number(app.processIdentifier) !== pid
      || currentPath !== expectedPath
      || currentBundle !== "org.chromium.Chromium"
    ) {
      return "mismatch";
    }
    if (Boolean(app.hidden) === expectedHidden) {
      return "ok";
    }
  }
  return "failed";
}
""".strip()


class _MacBrowserWindowController:
    """Hide only the bundled Chromium process created for this login session."""

    _PROC_ALL_PIDS = 1
    _PROC_PIDPATHINFO_MAXSIZE = 4096

    def __init__(self) -> None:
        self._executable_path = ""
        self._baseline_pids: set[int] = set()
        self._owned_pids: set[int] = set()
        self._explicit_claimed = False
        self._auto_hide_stop = threading.Event()
        self._visibility_lock = threading.Lock()
        self._libproc = None

    @staticmethod
    def _normalized_path(value: str) -> str:
        return os.path.realpath(os.path.abspath(str(value or "").strip()))

    @property
    def is_armed(self) -> bool:
        return sys.platform == "darwin" and bool(self._executable_path)

    @property
    def has_claimed_process(self) -> bool:
        return self._explicit_claimed and bool(self._owned_pids)

    def arm(self, executable_path: str) -> None:
        self._auto_hide_stop.set()
        self._executable_path = self._normalized_path(executable_path)
        self._baseline_pids = set(self._matching_pids()) if self.is_armed else set()
        self._owned_pids = set()
        self._explicit_claimed = False
        self._auto_hide_stop = threading.Event()
        # Chromium is launched minimized and the page window is then bound to
        # this exact process through CDP.  Do not run an application-level
        # hide watchdog on macOS: Chromium may immediately unhide itself, so a
        # periodic hide loop makes the window visibly flash between states.

    def _auto_hide_new_process(self, stop_event: threading.Event) -> None:
        deadline = time.monotonic() + 10.0
        while not stop_event.is_set() and time.monotonic() < deadline:
            hidden = self.hide(abort_event=stop_event)
            # Chromium can reactivate itself while its first page is being
            # created. Keep a short launch watchdog instead of trusting the
            # first successful hide request.
            stop_event.wait(0.2 if hidden else 0.02)

    def stop_launch_watchdog(self) -> None:
        self._auto_hide_stop.set()

    def _get_libproc(self):
        if self._libproc is not None:
            return self._libproc
        try:
            library_name = ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib"
            libproc = ctypes.CDLL(library_name)
            libproc.proc_listpids.argtypes = [
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_int,
            ]
            libproc.proc_listpids.restype = ctypes.c_int
            libproc.proc_pidpath.argtypes = [
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_uint32,
            ]
            libproc.proc_pidpath.restype = ctypes.c_int
            self._libproc = libproc
            return libproc
        except (AttributeError, OSError, TypeError, ValueError):
            logger.debug("Unable to load the macOS process library", exc_info=True)
            return None

    def _process_path(self, pid: int) -> str:
        if not self.is_armed or pid <= 0:
            return ""
        libproc = self._get_libproc()
        if libproc is None:
            return ""
        path_buffer = ctypes.create_string_buffer(self._PROC_PIDPATHINFO_MAXSIZE)
        try:
            path_size = int(
                libproc.proc_pidpath(
                    int(pid),
                    ctypes.cast(path_buffer, ctypes.c_void_p),
                    ctypes.sizeof(path_buffer),
                )
            )
        except (OSError, TypeError, ValueError):
            return ""
        if path_size <= 0:
            return ""
        try:
            return self._normalized_path(
                path_buffer.value.decode("utf-8", errors="strict")
            )
        except UnicodeDecodeError:
            return ""

    def _matching_pids(self) -> list[int]:
        if not self.is_armed:
            return []
        libproc = self._get_libproc()
        if libproc is None:
            return []
        try:
            required_bytes = max(
                int(libproc.proc_listpids(self._PROC_ALL_PIDS, 0, None, 0)),
                ctypes.sizeof(ctypes.c_int) * 1024,
            )
            capacity = (required_bytes // ctypes.sizeof(ctypes.c_int)) + 256
            process_ids = (ctypes.c_int * capacity)()
            used_bytes = int(
                libproc.proc_listpids(
                    self._PROC_ALL_PIDS,
                    0,
                    ctypes.cast(process_ids, ctypes.c_void_p),
                    ctypes.sizeof(process_ids),
                )
            )
        except (AttributeError, OSError, TypeError, ValueError):
            logger.debug("Unable to enumerate macOS browser processes", exc_info=True)
            return []

        matches: list[int] = []
        count = max(0, min(capacity, used_bytes // ctypes.sizeof(ctypes.c_int)))
        for pid in process_ids[:count]:
            if pid <= 0:
                continue
            if self._process_path(int(pid)) == self._executable_path:
                matches.append(int(pid))
        return matches

    def claim_process(self, pid: int) -> bool:
        """Bind visibility control to the browser PID proven by CDP."""

        try:
            normalized_pid = int(pid or 0)
        except (TypeError, ValueError):
            return False
        if (
            not self.is_armed
            or normalized_pid <= 0
            or normalized_pid in self._baseline_pids
            or self._process_path(normalized_pid) != self._executable_path
        ):
            return False
        with self._visibility_lock:
            self._owned_pids = {normalized_pid}
            self._explicit_claimed = True
        return True

    def _session_pids(self) -> list[int]:
        current = set(self._matching_pids())
        if not self._explicit_claimed:
            self._owned_pids.update(current - self._baseline_pids)
        return sorted(pid for pid in self._owned_pids if pid in current)

    def _set_application_visibility(self, pid: int, visible: bool) -> bool:
        if (
            sys.platform != "darwin"
            or pid <= 0
            or self._process_path(pid) != self._executable_path
        ):
            return False
        try:
            result = subprocess.run(
                [
                    "/usr/bin/osascript",
                    "-l",
                    "JavaScript",
                    "-e",
                    _MAC_APP_VISIBILITY_SCRIPT,
                    str(pid),
                    "reveal" if visible else "hide",
                    self._executable_path,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=3.0,
            )
        except (OSError, subprocess.SubprocessError):
            logger.debug("Unable to control macOS browser visibility", exc_info=True)
            return False
        return result.returncode == 0 and result.stdout.strip() == "ok"

    def hide(self, *, abort_event: threading.Event | None = None) -> bool:
        if not self.is_armed:
            return False
        with self._visibility_lock:
            # reveal() sets the watchdog event before taking this same lock.
            # Rechecking here prevents a queued watchdog turn from hiding the
            # window immediately after an explicit reveal.
            if abort_event is not None and abort_event.is_set():
                return False
            process_ids = self._session_pids()
            return bool(process_ids) and all(
                self._set_application_visibility(pid, False)
                for pid in process_ids
            )

    def reveal(self) -> bool:
        if not self.is_armed:
            return False
        self._auto_hide_stop.set()
        with self._visibility_lock:
            process_ids = self._session_pids()
            return bool(process_ids) and all(
                self._set_application_visibility(pid, True)
                for pid in process_ids
            )


class _UnsupportedBrowserWindowController:
    @property
    def is_armed(self) -> bool:
        return False

    def arm(self, _executable_path: str) -> None:
        return None

    def hide(self) -> bool:
        return False

    def reveal(self) -> bool:
        return False


async def _snapshot_context_state_without_window_restore(context) -> dict[str, Any]:
    """Read cookies/local storage without Playwright restoring a Mac window."""

    cookies = await context.cookies()
    origins: dict[str, dict[str, Any]] = {}
    for source_page in list(getattr(context, "pages", ()) or ()):
        frames = list(getattr(source_page, "frames", ()) or ())
        if not frames:
            frames = [source_page]
        for frame in frames:
            evaluate = getattr(frame, "evaluate", None)
            if not callable(evaluate):
                continue
            try:
                state = await evaluate(
                    """() => {
                      if (!['http:', 'https:'].includes(location.protocol)) return null;
                      const localStorageEntries = [];
                      for (let index = 0; index < localStorage.length; index += 1) {
                        const name = localStorage.key(index);
                        if (typeof name !== 'string') continue;
                        const value = localStorage.getItem(name);
                        localStorageEntries.push({
                          name,
                          value: value === null ? '' : String(value),
                        });
                      }
                      return {
                        origin: location.origin,
                        localStorage: localStorageEntries,
                      };
                    }"""
                )
            except Exception:
                continue
            if (
                isinstance(state, dict)
                and str(state.get("origin") or "").startswith(("http://", "https://"))
                and isinstance(state.get("localStorage"), list)
            ):
                origins[str(state["origin"])] = state
    return {
        "cookies": list(cookies or []),
        "origins": list(origins.values()),
    }


class _DesktopHeadlessLoginProbeContext:
    """Lazily validate a login without opening another headed window."""

    def __init__(self, source_context, platform_key: str) -> None:
        self._source_context = source_context
        self._platform_key = str(platform_key or "").strip().lower()
        self._browser = None
        self._context = None

    async def new_page(self):
        from social_upload.browser_runtime import get_browser_launch_options
        from social_upload.su_utils.base_social_media import set_init_script

        storage_state = await _snapshot_context_state_without_window_restore(
            self._source_context
        )
        source_browser = getattr(self._source_context, "browser", None)
        browser_type = getattr(source_browser, "browser_type", None)
        launch = getattr(browser_type, "launch", None)
        if not callable(launch):
            raise RuntimeError("The desktop login browser cannot create a headless probe")
        launch_args = (
            ["--lang=en-GB"]
            if self._platform_key in {"kuaishou", "tencent"}
            else []
        )
        options = get_browser_launch_options(
            headless=True,
            args=launch_args,
        )
        self._browser = await launch(**options)
        self._context = await self._browser.new_context(
            storage_state=storage_state,
        )
        self._context = await set_init_script(self._context)
        return await self._context.new_page()

    async def close(self) -> None:
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None

    async def storage_state(self) -> dict[str, Any]:
        if self._context is None:
            raise RuntimeError("The headless login probe has not started")
        return await self._context.storage_state()


def _create_browser_window_controller():
    if sys.platform.startswith("win"):
        return _WindowsBrowserWindowController()
    if sys.platform == "darwin":
        return _MacBrowserWindowController()
    return _UnsupportedBrowserWindowController()


class DesktopLocalQrLoginRunner(PublishAccountService):
    """Run one local QR session without initializing the server database."""

    def __init__(
        self,
        *,
        session_id: str,
        platform_key: str,
        runtime_dir: Path,
        emit_event: Callable[[dict[str, Any]], None],
        reveal_requested: threading.Event,
        cancel_requested: threading.Event | None = None,
    ) -> None:
        normalized_platform = str(platform_key or "").strip().lower()
        if normalized_platform not in SUPPORTED_PLATFORMS:
            raise ValueError("Unsupported desktop QR login platform")

        self._runtime_cookie_dir = Path(runtime_dir)
        self._runtime_cookie_dir.mkdir(parents=True, exist_ok=True)
        self._embedded_login_sessions_lock = threading.Lock()
        self._embedded_login_sessions: dict[str, EmbeddedLoginSession] = {}
        self._emit_callback = emit_event
        self._reveal_requested = reveal_requested
        self._cancel_requested = cancel_requested or threading.Event()
        self._sequence = 0
        self._last_qr_digest = ""
        self._last_event_signature: tuple[Any, ...] | None = None
        self._browser_visibility = "hidden"
        self._browser_visibility_initialized = False
        self._browser_native_hidden = False
        self._browser_page_identity: int | None = None
        self._verification_announced = False
        self._tencent_interaction_announced = False
        self._tencent_interaction_active = False
        self._tencent_scan_observed = False
        self._tencent_login_state = ""
        self._final_storage_state: dict[str, Any] | None = None
        self._original_launch_options = None
        self._window_controller = _create_browser_window_controller()
        self._decode_timed_out = False
        self._session_timed_out = False

        session = EmbeddedLoginSession(
            session_id=str(session_id),
            user_id="desktop-local",
            platform_key=normalized_platform,
            platform_label={
                "douyin": "抖音",
                "kuaishou": "快手",
                "xhs": "小红书",
                "tencent": "视频号",
            }[normalized_platform],
            account_name="desktop-local",
            status="starting",
            message="正在使用本机网络准备二维码，请稍候...",
            supported_embedded=True,
            cancel_event=self._cancel_requested,
        )
        self._embedded_login_sessions[session.session_id] = session
        self._session_id = session.session_id

    @property
    def final_storage_state(self) -> dict[str, Any] | None:
        return self._final_storage_state

    def _emit(
        self,
        status: str,
        message: str,
        *,
        qr_image_data_url: str | None = None,
        can_reveal: bool = False,
        code: str = "",
        force: bool = False,
    ) -> None:
        qr_was_provided = qr_image_data_url is not None
        qr_value = str(qr_image_data_url or "")
        qr_digest = hashlib.sha256(qr_value.encode("utf-8")).hexdigest() if qr_value else ""
        if qr_value and qr_digest == self._last_qr_digest:
            # Keep the QR already cached by Electron instead of retransmitting
            # a large base64 payload for status/countdown-only updates.
            qr_was_provided = False
            qr_value = ""
        elif qr_value:
            self._last_qr_digest = qr_digest
        signature = (
            str(status),
            str(message or ""),
            qr_digest or self._last_qr_digest,
            self._browser_visibility,
            bool(can_reveal),
            str(code or ""),
        )
        if not force and signature == self._last_event_signature:
            return
        self._last_event_signature = signature
        self._sequence += 1
        event = {
            "seq": self._sequence,
            "status": str(status),
            "message": str(message or ""),
            "browser_visibility": self._browser_visibility,
            "can_reveal": bool(can_reveal),
            "code": str(code or ""),
            "updated_at_ms": int(time.time() * 1000),
        }
        if qr_was_provided:
            event["qr_image_data_url"] = qr_value
        self._emit_callback(event)

    def _install_local_browser_launch_policy(self) -> None:
        """Keep one headed Chromium hidden so a challenge can reveal it in place."""

        from social_upload import login_handlers

        original = login_handlers.get_browser_launch_options
        self._original_launch_options = original

        def local_launch_options(*, headless: bool = False, **kwargs: Any) -> dict[str, Any]:
            requested_args = list(kwargs.pop("args", []) or [])
            requested_args.extend(
                (
                    "--window-position=-32000,-32000",
                    "--window-size=1280,920",
                    "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding",
                    "--disable-background-timer-throttling",
                    "--disable-features=CalculateNativeWinOcclusion",
                )
            )
            # Headed-but-hidden preserves one browser process/context so a
            # platform challenge can be revealed without changing fingerprint,
            # cookies, or network origin.
            options = original(headless=False, args=requested_args, **kwargs)
            executable_path = str(options.get("executable_path") or "").strip()
            if executable_path:
                # Capture any pre-existing windows from the same bundled
                # binary before Playwright starts this session. This keeps the
                # Win32 fallback scoped to the browser we are about to create.
                self._window_controller.arm(executable_path)
            return options

        login_handlers.get_browser_launch_options = local_launch_options

    def _restore_browser_launch_policy(self) -> None:
        if self._original_launch_options is None:
            return
        from social_upload import login_handlers

        login_handlers.get_browser_launch_options = self._original_launch_options
        self._original_launch_options = None

    async def _claim_macos_browser_process(self, page) -> bool:
        controller = self._window_controller
        if not isinstance(controller, _MacBrowserWindowController):
            return True
        if not controller.is_armed:
            return False
        if controller.has_claimed_process:
            return True

        browser = getattr(getattr(page, "context", None), "browser", None)
        create_session = getattr(browser, "new_browser_cdp_session", None)
        if not callable(create_session):
            return False

        cdp = None
        try:
            cdp = await create_session()
            process_result = await cdp.send("SystemInfo.getProcessInfo")
            process_entries = (
                process_result.get("processInfo", [])
                if isinstance(process_result, dict)
                else []
            )
            browser_entries = [
                process_entry
                for process_entry in process_entries
                if isinstance(process_entry, dict)
                and str(process_entry.get("type") or "").lower() == "browser"
            ]
            if len(browser_entries) != 1:
                return False
            return controller.claim_process(
                int(browser_entries[0].get("id") or 0)
            )
        except Exception:
            logger.debug("Unable to bind macOS browser PID through CDP", exc_info=True)
            return False
        finally:
            if cdp is not None:
                try:
                    await cdp.detach()
                except Exception:
                    pass

    async def _set_browser_visibility(
        self,
        page,
        visible: bool,
        *,
        require_hidden: bool = False,
        force: bool = False,
    ) -> None:
        desired = "visible" if visible else "hidden"
        page_identity = id(page)
        macos_process_claimed = await self._claim_macos_browser_process(page)
        if (
            require_hidden
            and isinstance(self._window_controller, _MacBrowserWindowController)
            and not macos_process_claimed
        ):
            raise RuntimeError("Unable to hide the local login browser")
        if (
            self._browser_visibility_initialized
            and self._browser_visibility == desired
            and self._browser_page_identity == page_identity
            and (not require_hidden or self._browser_native_hidden)
            and not force
        ):
            return
        if not visible and isinstance(
            self._window_controller,
            _MacBrowserWindowController,
        ):
            # Application-level ``hide`` is not durable for Chromium on
            # macOS: the browser unhides itself shortly afterwards.  Repeating
            # that operation caused the reported maximize/minimize loop.
            #
            # Bind the exact page window through CDP and minimize it at most
            # once per requested checkpoint (before and after navigation).
            # Login monitoring deliberately performs no periodic window
            # operation, so a stable minimized window cannot oscillate.
            cdp = None
            window_suppressed = False
            try:
                cdp = await page.context.new_cdp_session(page)
                target = await cdp.send("Browser.getWindowForTarget")
                window_id = int(target.get("windowId"))
                current = await cdp.send(
                    "Browser.getWindowBounds",
                    {"windowId": window_id},
                )
                current_bounds = (
                    current.get("bounds", {})
                    if isinstance(current, dict)
                    else {}
                )
                if str(current_bounds.get("windowState") or "").lower() != "minimized":
                    await cdp.send(
                        "Browser.setWindowBounds",
                        {
                            "windowId": window_id,
                            "bounds": {"windowState": "minimized"},
                        },
                    )
                confirmation_deadline = time.monotonic() + 1.0
                while time.monotonic() < confirmation_deadline:
                    confirmed = await cdp.send(
                        "Browser.getWindowBounds",
                        {"windowId": window_id},
                    )
                    confirmed_bounds = (
                        confirmed.get("bounds", {})
                        if isinstance(confirmed, dict)
                        else {}
                    )
                    if (
                        str(confirmed_bounds.get("windowState") or "").lower()
                        == "minimized"
                    ):
                        window_suppressed = True
                        break
                    await asyncio.sleep(0.05)
            except Exception:
                logger.debug(
                    "Unable to minimize the macOS login browser window",
                    exc_info=True,
                )
            finally:
                if cdp is not None:
                    try:
                        await cdp.detach()
                    except Exception:
                        pass
            if require_hidden and not window_suppressed:
                raise RuntimeError("Unable to hide the local login browser")
            self._browser_native_hidden = window_suppressed
            self._browser_visibility = desired
            self._browser_visibility_initialized = True
            self._browser_page_identity = page_identity
            return
        cdp = None
        try:
            cdp = await page.context.new_cdp_session(page)
            target = await cdp.send("Browser.getWindowForTarget")
            window_id = int(target.get("windowId"))
            if visible:
                await cdp.send(
                    "Browser.setWindowBounds",
                    {"windowId": window_id, "bounds": {"windowState": "normal"}},
                )
                await cdp.send(
                    "Browser.setWindowBounds",
                    {
                        "windowId": window_id,
                        "bounds": {
                            "left": 80,
                            "top": 80,
                            "width": 1280,
                            "height": 920,
                        },
                    },
                )
                if self._window_controller.is_armed:
                    if not self._window_controller.reveal():
                        raise RuntimeError("Unable to reveal the local verification browser")
                self._browser_native_hidden = False
                await page.bring_to_front()
            else:
                await cdp.send(
                    "Browser.setWindowBounds",
                    {
                        "windowId": window_id,
                        "bounds": {
                            "left": -32000,
                            "top": -32000,
                            "width": 1280,
                            "height": 920,
                        },
                    },
                )
                native_hidden = False
                if self._window_controller.is_armed:
                    hide_deadline = time.monotonic() + 2.0
                    while not native_hidden and time.monotonic() < hide_deadline:
                        native_hidden = self._window_controller.hide()
                        if not native_hidden:
                            await asyncio.sleep(0.05)
                    if require_hidden and not native_hidden:
                        raise RuntimeError("Unable to hide the local login browser")
                elif require_hidden:
                    raise RuntimeError("Unable to hide the local login browser")
                self._browser_native_hidden = native_hidden
            self._browser_visibility = desired
            self._browser_visibility_initialized = True
            self._browser_page_identity = page_identity
        except Exception:
            # Launch arguments still keep the window off-screen.  Reveal must
            # fail closed because silently continuing a challenge is confusing.
            if visible:
                raise RuntimeError("Unable to reveal the local verification browser")
            if require_hidden:
                raise RuntimeError("Unable to hide the local login browser")
            logger.debug("Unable to minimize local login browser through CDP", exc_info=True)
        finally:
            if cdp is not None:
                try:
                    await cdp.detach()
                except Exception:
                    pass

    def _emit_stage(self, code: str, message: str) -> None:
        if self._browser_visibility == "visible":
            return
        session = self._get_embedded_login_session_object(self._session_id)
        session_status = str(getattr(session, "status", "starting") or "starting")
        event_status = "starting"
        if session_status == "qr_ready":
            event_status = (
                "pending_confirm"
                if str(getattr(session, "message", "") or "").startswith("已扫码")
                else "qr_ready"
            )
        self._emit(
            event_status,
            message,
            code=f"LOCAL_QR_STAGE_{str(code or '').strip().upper()}",
            force=True,
        )

    @staticmethod
    def _validated_trusted_image_data_url(value: str) -> str:
        """Accept a bounded PNG/JPEG only after QR-specific DOM validation."""

        raw_value = str(value or "").strip()
        header, separator, payload = raw_value.partition(",")
        if (
            not separator
            or header.lower()
            not in {"data:image/png;base64", "data:image/jpeg;base64", "data:image/jpg;base64"}
            or not payload
            or len(payload) > ((LOCAL_QR_DATA_MAX_BYTES + 2) // 3) * 4
        ):
            return ""
        try:
            image_bytes = base64.b64decode(payload, validate=True)
        except (TypeError, ValueError):
            return ""
        if not (256 <= len(image_bytes) <= LOCAL_QR_DATA_MAX_BYTES):
            return ""
        if header.lower() == "data:image/png;base64":
            if len(image_bytes) < 24 or image_bytes[:8] != b"\x89PNG\r\n\x1a\n":
                return ""
            try:
                width, height = struct.unpack(">II", image_bytes[16:24])
            except struct.error:
                return ""
            smallest = min(width, height)
            largest = max(width, height)
            if smallest < 80 or largest > 4096 or largest / max(smallest, 1) > 1.18:
                return ""
        elif not (image_bytes.startswith(b"\xff\xd8\xff") and image_bytes.endswith(b"\xff\xd9")):
            return ""
        return raw_value

    async def _trusted_inline_qr(
        self,
        root,
        selector: str,
        *,
        min_natural_size: int = 80,
    ) -> str:
        """Return a DOM-proven QR without invoking native image decoders."""

        if not callable(getattr(root, "locator", None)):
            return ""
        candidates = root.locator(selector)
        try:
            count = min(await asyncio.wait_for(candidates.count(), timeout=1.5), 12)
        except Exception:
            return ""
        for index in range(count):
            if self._cancel_requested.is_set():
                return ""
            candidate = candidates.nth(index)
            try:
                metadata = await asyncio.wait_for(
                    candidate.evaluate(
                        """node => {
                          const source = node.currentSrc || node.getAttribute('src') || node.src || '';
                          const rect = node.getBoundingClientRect();
                          const naturalWidth = Number(node.naturalWidth || 0);
                          const naturalHeight = Number(node.naturalHeight || 0);
                          let qrLike = false;
                          try {
                            const size = 64;
                            const canvas = document.createElement('canvas');
                            canvas.width = size;
                            canvas.height = size;
                            const context = canvas.getContext('2d', { willReadFrequently: true });
                            context.drawImage(node, 0, 0, size, size);
                            const pixels = context.getImageData(0, 0, size, size).data;
                            const bits = new Uint8Array(size * size);
                            let dark = 0;
                            for (let i = 0; i < bits.length; i += 1) {
                              const offset = i * 4;
                              const luminance = pixels[offset] * 0.299
                                + pixels[offset + 1] * 0.587
                                + pixels[offset + 2] * 0.114;
                              bits[i] = luminance < 160 ? 1 : 0;
                              dark += bits[i];
                            }
                            let transitions = 0;
                            for (let y = 0; y < size; y += 1) {
                              for (let x = 1; x < size; x += 1) {
                                transitions += bits[y * size + x] !== bits[y * size + x - 1] ? 1 : 0;
                              }
                            }
                            for (let x = 0; x < size; x += 1) {
                              for (let y = 1; y < size; y += 1) {
                                transitions += bits[y * size + x] !== bits[(y - 1) * size + x] ? 1 : 0;
                              }
                            }
                            const darkRatio = dark / bits.length;
                            qrLike = darkRatio >= 0.08 && darkRatio <= 0.82 && transitions >= 180;
                          } catch (_) {
                            qrLike = false;
                          }
                          return {
                            source,
                            complete: Boolean(node.complete),
                            naturalWidth,
                            naturalHeight,
                            renderedWidth: Number(rect.width || 0),
                            renderedHeight: Number(rect.height || 0),
                            qrLike,
                          };
                        }"""
                    ),
                    timeout=1.5,
                )
            except Exception:
                continue
            if not isinstance(metadata, dict) or not metadata.get("complete") or not metadata.get("qrLike"):
                continue
            natural_width = int(metadata.get("naturalWidth") or 0)
            natural_height = int(metadata.get("naturalHeight") or 0)
            rendered_width = float(metadata.get("renderedWidth") or 0)
            rendered_height = float(metadata.get("renderedHeight") or 0)
            if (
                min(natural_width, natural_height) < max(int(min_natural_size), 80)
                or max(natural_width, natural_height) / max(min(natural_width, natural_height), 1) > 1.18
                or min(rendered_width, rendered_height) < 48
            ):
                continue
            validated = self._validated_trusted_image_data_url(str(metadata.get("source") or ""))
            if validated:
                return validated
        return ""

    async def _extract_trusted_direct_qr(self, page, platform_key: str, panel) -> str:
        if platform_key == "douyin":
            return await self._trusted_inline_qr(page, DOUYIN_QR_DATA_SELECTOR)
        if platform_key == "kuaishou":
            return await self._trusted_inline_qr(page, KUAISHOU_QR_DATA_SELECTOR)
        if platform_key == "xhs":
            # XHS changes hashed CSS class names periodically. The final
            # candidate stays scoped to its QR panel and requires the observed
            # QR size (196px-class), excluding the 128px mode-switch icon.
            return await self._trusted_inline_qr(
                panel,
                XHS_DESKTOP_QR_DATA_SELECTOR,
                min_natural_size=160,
            )
        if platform_key == "tencent":
            candidate = await asyncio.wait_for(
                super()._extract_embedded_login_qr_data_url(
                    page,
                    platform_key,
                    panel=panel,
                ),
                timeout=6.0,
            )
            return self._validated_trusted_image_data_url(candidate)
        return ""

    async def _normalize_qr_in_subprocess(self, data_url: str) -> str:
        """Bound OpenCV behind a killable process so the helper cannot wedge."""

        if not data_url or self._decode_timed_out or self._cancel_requested.is_set():
            return ""
        context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = context.Pipe(duplex=False)
        process = context.Process(
            target=_decode_qr_worker,
            args=(data_url, child_connection),
            name="kb-desktop-qr-decode",
            daemon=True,
        )
        process_started = False
        try:
            process.start()
            process_started = True
            child_connection.close()
            deadline = time.monotonic() + LOCAL_QR_DECODE_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if self._cancel_requested.is_set():
                    return ""
                if parent_connection.poll():
                    try:
                        return str(parent_connection.recv() or "")
                    except (EOFError, OSError):
                        return ""
                if not process.is_alive():
                    return ""
                await asyncio.sleep(0.05)
            self._decode_timed_out = True
            self._emit_stage("DECODE_TIMEOUT", "二维码校验较慢，正在切换快速方案...")
            return ""
        finally:
            try:
                child_connection.close()
            except (OSError, ValueError):
                pass
            try:
                parent_connection.close()
            except (OSError, ValueError):
                pass
            if process_started and process.is_alive():
                process.terminate()
                process.join(timeout=1.0)
                if process.is_alive() and callable(getattr(process, "kill", None)):
                    process.kill()
            if process_started:
                process.join(timeout=0.2)

    async def _capture_and_normalize_qr(self, locator) -> str:
        try:
            image_bytes = await asyncio.wait_for(locator.screenshot(type="png"), timeout=5.0)
        except Exception:
            return ""
        encoded = base64.b64encode(image_bytes).decode("ascii")
        return await self._normalize_qr_in_subprocess(f"data:image/png;base64,{encoded}")

    async def _get_embedded_login_qr_image(self, page, platform_key: str, panel) -> str:
        self._emit_stage("QR_LOCATE", "已打开登录页，正在读取二维码...")
        try:
            trusted = await asyncio.wait_for(
                self._extract_trusted_direct_qr(page, platform_key, panel),
                timeout=7.0,
            )
        except Exception:
            trusted = ""
        if trusted:
            # Navigation can reactivate Chromium after the launch-time hide.
            # Do not announce or expose the QR until the native window state
            # has been reconfirmed. An explicit challenge/account selection
            # keeps the same browser visible and must not be hidden by a later
            # periodic QR refresh.
            if self._browser_visibility != "visible":
                await self._set_browser_visibility(
                    page,
                    False,
                    require_hidden=True,
                    force=True,
                )
            self._emit_stage("QR_READY", "二维码已就绪，正在显示...")
            return trusted

        if self._browser_visibility == "visible":
            # Once the live browser is visible on the user's desktop for
            # security verification or account selection, never take fallback
            # page screenshots or spawn a QR decoder process when no inline QR
            # exists on the active page.
            raise EmbeddedLoginDesktopRequiredError(
                "qr_not_decodable",
                retryable=True,
            )

        self._emit_stage("QR_VALIDATE", "正在校验二维码，请稍候...")
        fallback_locators = []
        if platform_key == "douyin":
            try:
                fallback_locators.append(page.locator(DOUYIN_QR_DATA_SELECTOR).first)
            except Exception:
                pass
        fallback_locators.append(panel)
        for locator in fallback_locators:
            if self._cancel_requested.is_set():
                break
            normalized = await self._capture_and_normalize_qr(locator)
            if normalized:
                if self._browser_visibility != "visible":
                    await self._set_browser_visibility(
                        page,
                        False,
                        require_hidden=True,
                        force=True,
                    )
                return normalized
            if self._decode_timed_out:
                break

        verification_reason = await self._get_embedded_login_verification_reason(page, platform_key)
        raise EmbeddedLoginDesktopRequiredError(
            verification_reason or "qr_not_decodable",
            retryable=not bool(verification_reason),
        )

    async def _initialize_embedded_login_runtime(self, **kwargs: Any):
        self._emit_stage("BROWSER_LAUNCH", "正在启动本机安全浏览器...")
        runtime = await super()._initialize_embedded_login_runtime(**kwargs)
        if runtime is not None:
            await self._set_browser_visibility(runtime[2], False)
        return runtime

    async def _prepare_embedded_login_page(self, page, session: EmbeddedLoginSession):
        # Hide immediately after Playwright creates the page, before any
        # platform navigation or QR wait. This prevents an ordinary in-app QR
        # login from flashing a Chromium window on Windows or macOS.
        await self._set_browser_visibility(page, False, require_hidden=True)
        self._emit_stage("PAGE_NAVIGATION", f"正在连接{session.platform_label}登录页...")
        prepared = await super()._prepare_embedded_login_page(page, session)
        # Navigation can request foreground focus. Confirm the final native
        # state once after the QR page is ready, then let the shared monitor
        # perform low-frequency idempotent checks instead of keeping the
        # launch-time watchdog alive.
        await self._set_browser_visibility(
            page,
            False,
            require_hidden=True,
            force=True,
        )
        if isinstance(self._window_controller, _MacBrowserWindowController):
            self._window_controller.stop_launch_watchdog()
        return prepared

    async def _snapshot_embedded_login_runtime(self, session_id: str, context, page) -> None:
        if self._reveal_requested.is_set() and self._browser_visibility != "visible":
            await self._set_browser_visibility(page, True)
            self._emit(
                "browser_visible",
                "请在已打开的本机浏览器中完成安全验证。",
                can_reveal=False,
                force=True,
            )
        # The server flow snapshots storage state so it can hand a session to a
        # second browser. The desktop flow keeps the same local browser and
        # saves state only after login succeeds. On macOS,
        # ``context.storage_state()`` restores a minimized Chromium window, so
        # calling the shared snapshot every second made the hidden window
        # reappear. Keep only the non-sensitive URL heartbeat here.
        self._update_embedded_login_session(
            session_id,
            current_url=str(getattr(page, "url", "") or ""),
        )

    async def _get_tencent_embedded_login_state(self, page) -> str:
        state = await super()._get_tencent_embedded_login_state(page)
        self._tencent_login_state = state
        if state in {"pending_confirm", "interaction_required"}:
            self._tencent_scan_observed = True
        if state != "interaction_required":
            self._tencent_interaction_active = False
            return state

        # One WeChat login may own several Video Accounts.  The account picker
        # is an ordinary part of a successful login, not a security challenge,
        # so reveal the existing browser immediately instead of waiting for the
        # user to request the verification fallback.  Keep the shared monitor
        # in its confirmation state so it neither retransmits the QR nor starts
        # a second browser while the user is choosing the target account.
        self._tencent_interaction_active = True
        if self._browser_visibility != "visible":
            await self._set_browser_visibility(page, True)
        if not self._tencent_interaction_announced:
            self._tencent_interaction_announced = True
            self._emit(
                "browser_visible",
                "视频号登录需要继续选择或处理账号，请在已打开的本机浏览器中按页面提示完成操作。",
                can_reveal=False,
                code="TENCENT_ACCOUNT_SELECTION_REQUIRED",
                force=True,
            )
        return "pending_confirm"

    def _get_embedded_login_deadline_seconds(self, session: EmbeddedLoginSession) -> float:
        if (
            self._browser_visibility == "visible"
            or self._verification_announced
            or self._tencent_interaction_announced
        ):
            return LOCAL_QR_REVEALED_DEADLINE_SECONDS
        return super()._get_embedded_login_deadline_seconds(session)

    async def _is_live_creator_page_authenticated(
        self,
        context,
        page,
        normalized_platform: str,
        original_url: str,
    ) -> bool:
        """Fail-closed check when the live local browser is already inside an authenticated creator dashboard."""

        raw_url = getattr(page, "url", None)
        if not isinstance(raw_url, str):
            return False
        current_url = raw_url.strip()
        if not current_url or current_url == str(original_url or "").strip():
            return False
        parsed = urlparse(current_url)
        if parsed.scheme.lower() != "https":
            return False
        lowered_url = current_url.lower()
        if "/login" in lowered_url or "passport" in lowered_url:
            return False

        get_cookies = getattr(context, "cookies", None)
        evaluate = getattr(page, "evaluate", None)
        if not callable(get_cookies) or not callable(evaluate):
            return False

        rules: dict[str, dict[str, Any]] = {
            "douyin": {
                "host": "creator.douyin.com",
                "path_prefixes": ("/creator-micro/",),
                "domain_suffix": "douyin.com",
                "cookie_names": ("sessionid", "sessionid_ss", "sid_tt"),
                "negative_texts": (
                    "扫码登录",
                    "手机号登录",
                    "验证码登录",
                    "短信验证码",
                    "请输入验证码",
                    "滑动验证",
                ),
                "negative_selectors": ("#douyin_login_comp_flat_panel",),
                "positive_texts": ("作品发布", "发布视频", "内容管理", "数据中心", "抖音号"),
                "positive_selectors": ("input[type='file']",),
            },
            "xhs": {
                "host": "creator.xiaohongshu.com",
                "path_prefixes": ("/new", "/publish", "/creator", "/statistics", "/"),
                "domain_suffix": "xiaohongshu.com",
                "cookie_names": (
                    "galaxy.creator.beaker.session.id",
                    "galaxy_creator_session_id",
                    "access-token-creator.xiaohongshu.com",
                    "customer-sso-sid",
                    "x-user-id-creator.xiaohongshu.com",
                    "web_session",
                ),
                "negative_texts": ("APP扫一扫登录", "手机号登录", "扫码登录", "短信登录", "安全限制", "300012"),
                "negative_selectors": (),
                "positive_texts": ("发布笔记", "发布视频", "笔记管理", "内容管理", "数据看板", "账号概览"),
                "positive_selectors": ("input[type='file']", "input.upload-input"),
            },
            "kuaishou": {
                "host": "cp.kuaishou.com",
                "path_prefixes": ("/article/",),
                "domain_suffix": "kuaishou.com",
                "cookie_names": ("kuaishou.web.cp.api_st", "passToken"),
                "negative_texts": ("立即登录", "扫码登录", "手机号登录"),
                "negative_selectors": (),
                "positive_texts": ("发布作品", "作品管理", "高清发布"),
                "positive_selectors": ("input[type='file']", "button[class^='_upload-btn']"),
            },
            "tencent": {
                "host": "channels.weixin.qq.com",
                "path_prefixes": ("/platform",),
                "domain_suffix": "weixin.qq.com",
                "cookie_names": ("sessionid", "wxuin", "finder_username", "finder_uin", "ticket", "uin"),
                "allow_host_cookie_fallback": True,
                "negative_texts": ("登录视频号助手", "扫码登录", "选择视频号", "请选择视频号"),
                "negative_selectors": (".choose-finder-area", ".no-account-area"),
                "positive_texts": ("发表动态", "发表视频", "内容管理", "互动管理", "数据中心"),
                "positive_selectors": (".post-upload-wrap .ant-upload-btn", "wujie-app"),
            },
        }
        rule = rules.get(normalized_platform)
        if not rule:
            return False
        if parsed.hostname != rule["host"]:
            return False
        if not any(parsed.path.startswith(prefix) for prefix in rule["path_prefixes"]):
            return False
        if normalized_platform == "tencent" and (
            parsed.path.startswith("/platform/login")
            or parsed.path.startswith("/platform/oauth-callback")
        ):
            return False

        if await super()._get_embedded_login_verification_reason(page, normalized_platform):
            return False

        try:
            cookies = await get_cookies()
        except Exception:
            return False
        domain_suffix = rule["domain_suffix"]
        cookie_names = set(rule["cookie_names"])
        has_auth_cookie = any(
            isinstance(cookie, dict)
            and str(cookie.get("name") or "") in cookie_names
            and bool(str(cookie.get("value") or "").strip())
            and (
                str(cookie.get("domain") or "").strip().lower().lstrip(".") == domain_suffix
                or str(cookie.get("domain") or "").strip().lower().lstrip(".").endswith(f".{domain_suffix}")
            )
            for cookie in (cookies or ())
        )
        if not has_auth_cookie and rule.get("allow_host_cookie_fallback"):
            has_auth_cookie = any(
                isinstance(cookie, dict)
                and bool(str(cookie.get("value") or "").strip())
                and str(cookie.get("domain") or "").strip().lower().lstrip(".").endswith("channels.weixin.qq.com")
                for cookie in (cookies or ())
            )
        if not has_auth_cookie:
            return False

        try:
            dom_ok = await evaluate(
                """({ negativeTexts, negativeSelectors, positiveTexts, positiveSelectors }) => {
                  const isVisible = (element) => {
                    if (!element) return false;
                    let cur = element;
                    while (cur) {
                      if (cur.nodeType === Node.ELEMENT_NODE) {
                        const style = window.getComputedStyle(cur);
                        if (
                          style.display === 'none' ||
                          style.visibility === 'hidden' ||
                          style.visibility === 'collapse' ||
                          Number(style.opacity) <= 0.01 ||
                          cur.hidden ||
                          cur.getAttribute('aria-hidden') === 'true'
                        ) return false;
                      }
                      cur = cur.parentElement || (cur.getRootNode && cur.getRootNode().host) || null;
                    }
                    const rect = element.getBoundingClientRect();
                    return rect.width > 1 && rect.height > 1 && rect.bottom > 0 && rect.right > 0;
                  };
                  const queryAllDeep = (root, sel, acc = []) => {
                    if (!root || !root.querySelectorAll) return acc;
                    try {
                      acc.push(...Array.from(root.querySelectorAll(sel)));
                    } catch (_) {}
                    const allEls = root.querySelectorAll('*');
                    for (const el of allEls) {
                      if (el.shadowRoot) queryAllDeep(el.shadowRoot, sel, acc);
                    }
                    return acc;
                  };
                  const collectVisibleTextDeep = (root, out = []) => {
                    if (!root) return out;
                    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
                    let node;
                    while ((node = walker.nextNode())) {
                      const val = String(node.nodeValue || '').trim();
                      if (val && isVisible(node.parentElement)) out.push(val);
                    }
                    if (root.querySelectorAll) {
                      for (const el of root.querySelectorAll('*')) {
                        if (el.shadowRoot) collectVisibleTextDeep(el.shadowRoot, out);
                      }
                    }
                    return out;
                  };
                  for (const sel of negativeSelectors || []) {
                    if (queryAllDeep(document, sel).some(isVisible)) return false;
                  }
                  const joined = collectVisibleTextDeep(document.body || document).join(' ');
                  for (const marker of negativeTexts || []) {
                    if (joined.includes(marker)) return false;
                  }
                  for (const marker of positiveTexts || []) {
                    if (joined.includes(marker)) return true;
                  }
                  for (const sel of positiveSelectors || []) {
                    if (queryAllDeep(document, sel).length > 0) return true;
                  }
                  return false;
                }""",
                {
                    "negativeTexts": list(rule["negative_texts"]),
                    "negativeSelectors": list(rule["negative_selectors"]),
                    "positiveTexts": list(rule["positive_texts"]),
                    "positiveSelectors": list(rule["positive_selectors"]),
                },
            )
        except Exception:
            return False
        return bool(dom_ok)

    async def _is_embedded_login_complete_async(
        self,
        context,
        page,
        platform_key: str,
        original_url: str,
    ) -> bool:
        normalized_platform = str(platform_key or "").strip().lower()
        if normalized_platform == "tencent" and self._tencent_interaction_active:
            # The protected-page proof creates a temporary tab. While the
            # Video Account picker is visible, that tab would repeatedly steal
            # focus from the account the user is trying to choose.
            return False
        if normalized_platform == "tencent" and not self._tencent_scan_observed:
            raw_page_url = getattr(page, "url", None)
            if isinstance(raw_page_url, str):
                parsed_live = urlparse(raw_page_url.strip())
                if (
                    parsed_live.hostname == "channels.weixin.qq.com"
                    and parsed_live.path.startswith("/platform")
                    and not parsed_live.path.startswith("/platform/login")
                    and not parsed_live.path.startswith("/platform/oauth-callback")
                    and "/login" not in raw_page_url.lower()
                ):
                    self._tencent_scan_observed = True
            if not self._tencent_scan_observed:
                # The public QR page is not authentication evidence. Avoid even a
                # headless protected-page probe until WeChat reports that the QR
                # has actually been scanned (or top page already navigated to /platform).
                return False
        if normalized_platform == "xhs":
            # Xiaohongshu's WAF (300012) actively blocks HeadlessChrome probes.
            # Check the already-open live headed creator page first so a valid
            # QR confirmation never triggers a headless 300012 challenge.
            if await self._is_live_creator_page_authenticated(
                context,
                page,
                normalized_platform,
                original_url,
            ):
                return True
        probe_key = id(page)
        probe_timestamps = getattr(self, "_embedded_login_probe_timestamps", {})
        probe_started_at = (
            probe_timestamps.get(probe_key)
            if isinstance(probe_timestamps, dict)
            else None
        )
        probe_context = _DesktopHeadlessLoginProbeContext(
            context,
            normalized_platform,
        )
        probe_passed = False
        try:
            probe_passed = await super()._is_embedded_login_complete_async(
                probe_context,
                page,
                platform_key,
                original_url,
            )
        finally:
            await probe_context.close()
            completed_probes = getattr(self, "_embedded_login_probe_timestamps", {})
            probe_completed_at = (
                completed_probes.get(probe_key)
                if isinstance(completed_probes, dict)
                else None
            )
            probe_ran = probe_completed_at is not None and probe_completed_at != probe_started_at
            if (
                normalized_platform == "tencent"
                and self._browser_visibility == "visible"
                and probe_ran
            ):
                try:
                    await page.bring_to_front()
                except Exception:
                    logger.debug("Unable to restore the Tencent login page focus", exc_info=True)
        if probe_passed:
            return True
        return await self._is_live_creator_page_authenticated(
            context,
            page,
            normalized_platform,
            original_url,
        )

    async def _get_embedded_login_verification_reason(self, page, platform_key: str) -> str:
        reason = await super()._get_embedded_login_verification_reason(page, platform_key)
        if not reason:
            return ""

        if not self._verification_announced:
            self._verification_announced = True
            self._emit(
                "desktop_required",
                "当前账号需要安全验证，请在本机浏览器中继续。",
                qr_image_data_url="",
                can_reveal=True,
                code="PLATFORM_VERIFICATION_REQUIRED",
                force=True,
            )

        while not self._reveal_requested.is_set():
            if self._cancel_requested.is_set():
                return ""
            await asyncio.sleep(0.2)
        if self._browser_visibility != "visible":
            await self._set_browser_visibility(page, True)
            self._emit(
                "browser_visible",
                "请在已打开的本机浏览器中完成安全验证。",
                can_reveal=False,
                force=True,
            )
        verification_deadline = time.monotonic() + 300.0
        while reason:
            if self._cancel_requested.is_set():
                return ""
            if time.monotonic() >= verification_deadline:
                raise RuntimeError("Local platform verification timed out")
            await asyncio.sleep(0.5)
            reason = await super()._get_embedded_login_verification_reason(page, platform_key)
        # The shared monitor keeps checking protected-page access.  Returning
        # an empty reason after the challenge clears prevents it from closing
        # this same revealed browser while the user is completing verification.
        return ""

    async def _finalize_embedded_login_storage_state(
        self,
        *,
        context,
        page,
        platform_key: str,
        target_path: Path,
    ) -> None:
        # Exporting Playwright storage state from the headed context restores a
        # minimized Chromium window on macOS. Clone the current cookies/local
        # storage into a headless context, perform the normal protected-page
        # warmup there, and persist that result without showing a browser.
        source_state = await _snapshot_context_state_without_window_restore(
            context
        )
        final_state = source_state
        if str(platform_key or "").strip().lower() == "xhs":
            # Avoid launching a HeadlessChrome warmup browser on Xiaohongshu,
            # which triggers WAF error 300012 ("当前网络存在风险").
            wait_fn = getattr(page, "wait_for_timeout", None)
            if callable(wait_fn):
                try:
                    await wait_fn(1200)
                except Exception:
                    pass
            final_state = await _snapshot_context_state_without_window_restore(
                context
            )
            target_path.write_text(
                json.dumps(final_state, ensure_ascii=False),
                encoding="utf-8",
            )
            return
        probe_context = _DesktopHeadlessLoginProbeContext(
            context,
            platform_key,
        )
        try:
            probe_page = await probe_context.new_page()
            warmup_url = PLATFORM_SESSION_WARMUP_URLS.get(
                str(platform_key or "").strip().lower()
            )
            if warmup_url:
                try:
                    await probe_page.goto(
                        warmup_url,
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                    await probe_page.wait_for_timeout(2000)
                except Exception:
                    pass
            candidate_state = await probe_context.storage_state()
            probe_raw_url = getattr(probe_page, "url", None)
            probe_lower_url = probe_raw_url.strip().lower() if isinstance(probe_raw_url, str) else ""
            probe_redirected_to_login = bool(
                probe_lower_url
                and (
                    "/login" in probe_lower_url
                    or "passport" in probe_lower_url
                    or (
                        str(platform_key or "").strip().lower() == "douyin"
                        and urlparse(probe_lower_url).path in {"", "/"}
                    )
                )
            )
            if (
                not probe_redirected_to_login
                and isinstance(candidate_state, dict)
                and isinstance(candidate_state.get("cookies"), list)
                and bool(candidate_state.get("cookies"))
                and isinstance(candidate_state.get("origins"), list)
            ):
                source_critical_names = {
                    str(cookie.get("name") or "")
                    for cookie in (source_state.get("cookies") or ())
                    if isinstance(cookie, dict)
                    and str(cookie.get("name") or "") in _CRITICAL_AUTH_COOKIE_NAMES
                    and bool(str(cookie.get("value") or "").strip())
                }
                candidate_cookie_names = {
                    str(cookie.get("name") or "")
                    for cookie in candidate_state["cookies"]
                    if isinstance(cookie, dict)
                    and bool(str(cookie.get("value") or "").strip())
                }
                if source_critical_names and not source_critical_names.issubset(candidate_cookie_names):
                    merged_cookies: dict[tuple[str, str, str], dict[str, Any]] = {}
                    for cookie in list(source_state.get("cookies") or []) + list(candidate_state["cookies"]):
                        if not isinstance(cookie, dict):
                            continue
                        key = (
                            str(cookie.get("name") or ""),
                            str(cookie.get("domain") or ""),
                            str(cookie.get("path") or "/"),
                        )
                        merged_cookies[key] = cookie
                    merged_origins: dict[str, dict[str, Any]] = {}
                    for origin_entry in list(source_state.get("origins") or []) + list(candidate_state["origins"]):
                        if isinstance(origin_entry, dict) and isinstance(origin_entry.get("origin"), str):
                            merged_origins[origin_entry["origin"]] = origin_entry
                    final_state = {
                        "cookies": list(merged_cookies.values()),
                        "origins": list(merged_origins.values()),
                    }
                else:
                    final_state = candidate_state
        except Exception:
            logger.debug(
                "Unable to finalize desktop login state in a headless browser",
                exc_info=True,
            )
        finally:
            await probe_context.close()
        target_path.write_text(
            json.dumps(final_state, ensure_ascii=False),
            encoding="utf-8",
        )

    def _update_embedded_login_session(self, session_id: str, **updates: Any) -> bool:
        updated = super()._update_embedded_login_session(session_id, **updates)
        if not updated:
            return False
        session = self._get_embedded_login_session_object(session_id)
        if session is None:
            return False

        status = str(session.status or "starting")
        message = str(session.message or "")
        qr_value = str(session.qr_image_data_url or "")
        event_status = status
        if status == "qr_ready" and message.startswith("已扫码"):
            event_status = "pending_confirm"
        elif status == "success":
            # The Electron main process still has to submit the private storage
            # state to desktop-complete; renderer success is emitted afterwards.
            event_status = "finalizing"
            qr_value = ""
        elif status == "desktop_required":
            event_status = "desktop_required"
            qr_value = ""

        public_statuses = {
            "starting",
            "qr_ready",
            "pending_confirm",
            "desktop_required",
            "browser_visible",
            "finalizing",
            "failed",
            "expired",
            "cancelled",
        }
        suppress_visible_qr_update = bool(
            self._browser_visibility == "visible"
            and (self._tencent_interaction_announced or self._verification_announced)
            and event_status in {"starting", "qr_ready", "pending_confirm"}
        )
        if (
            not suppress_visible_qr_update
            and event_status in public_statuses
            and (qr_value or updates.get("status") is not None)
        ):
            self._emit(
                event_status,
                message,
                qr_image_data_url=qr_value,
                can_reveal=self._verification_announced,
                force=not bool(qr_value),
            )
        return True

    async def _persist_embedded_login_result(
        self,
        platform_key: str,
        account_name: str,
        storage_state_json: str,
        user_id: str,
        target_account_id: str = "",
    ) -> tuple[bool, str, dict[str, str]]:
        try:
            parsed = json.loads(storage_state_json)
        except json.JSONDecodeError as exc:
            raise ValueError("Local browser returned invalid storage state") from exc
        if not isinstance(parsed, dict) or not isinstance(parsed.get("cookies"), list):
            raise ValueError("Local browser returned incomplete storage state")
        self._final_storage_state = parsed
        return True, "本机扫码已完成，正在保存账号授权。", {"id": "desktop-local"}

    async def run(self) -> dict[str, Any]:
        self._emit("starting", "正在使用本机网络准备二维码，请稍候...", force=True)
        self._install_local_browser_launch_policy()
        try:
            try:
                await asyncio.wait_for(
                    self._run_embedded_login_session(self._session_id),
                    timeout=LOCAL_QR_SESSION_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                self._session_timed_out = True
                self._cancel_requested.set()
                self._emit(
                    "expired",
                    "本机扫码登录已超时，请重新发起授权。",
                    code="LOCAL_QR_SESSION_TIMEOUT",
                    force=True,
                )
        finally:
            self._restore_browser_launch_policy()

        session = self._get_embedded_login_session_object(self._session_id)
        if self._final_storage_state is not None:
            return {"status": "completed", "storage_state": self._final_storage_state}
        if self._session_timed_out:
            return {
                "status": "expired",
                "code": "LOCAL_QR_SESSION_TIMEOUT",
                "message": "本机扫码登录已超时，请重新发起授权。",
            }
        if self._cancel_requested.is_set():
            if str(getattr(session, "status", "") or "") != "cancelled":
                self._emit(
                    "cancelled",
                    "已取消扫码登录。",
                    code="LOCAL_QR_LOGIN_CANCELLED",
                    force=True,
                )
            return {
                "status": "cancelled",
                "code": "LOCAL_QR_LOGIN_CANCELLED",
                "message": "已取消扫码登录。",
            }
        status = str(getattr(session, "status", "failed") or "failed")
        message = str(getattr(session, "message", "本机二维码登录未完成。") or "")
        if status not in {"failed", "expired", "cancelled"}:
            status = "failed"
        return {
            "status": status,
            "code": "LOCAL_QR_LOGIN_NOT_COMPLETED",
            "message": message,
        }
