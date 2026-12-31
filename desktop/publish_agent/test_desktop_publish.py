import asyncio
import base64
import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PUBLISH_AGENT_DIR = Path(__file__).resolve().parent
BACKEND_LIBS = Path(__file__).resolve().parents[2] / "backend" / "libs"
if str(PUBLISH_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_AGENT_DIR))
if str(BACKEND_LIBS) not in sys.path:
    sys.path.insert(0, str(BACKEND_LIBS))

import desktop_publish  # noqa: E402
import local_qr_login  # noqa: E402
from app.services.publish_account_service import PublishAccountService  # noqa: E402
from local_qr_login import (  # noqa: E402
    DesktopLocalQrLoginRunner,
    XHS_DESKTOP_QR_DATA_SELECTOR,
)
from social_upload import view_works  # noqa: E402


class DesktopPublishLoginStateTest(unittest.TestCase):
    def test_accepts_playwright_storage_state(self):
        state = {"cookies": [{"name": "sid", "value": "value"}], "origins": []}
        self.assertIs(desktop_publish._validate_storage_state(state), state)

    def test_rejects_incomplete_storage_state(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            desktop_publish._validate_storage_state({"cookies": []})

    def test_rejects_oversized_storage_state(self):
        with self.assertRaisesRegex(ValueError, "too large"):
            desktop_publish._validate_storage_state(
                {"cookies": [{"name": "sid", "value": "value"}], "origins": [], "extra": "x" * (2 * 1024 * 1024)}
            )

    def test_process_boundary_returns_sanitized_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload_path = Path(temp_dir) / "payload.json"
            payload_path.write_text(json.dumps({"operation": "invalid"}), encoding="utf-8")
            previous_argv = sys.argv
            output = io.StringIO()
            try:
                sys.argv = ["desktop_publish.py", str(payload_path)]
                with contextlib.redirect_stdout(output):
                    self.assertEqual(desktop_publish.main(), 1)
            finally:
                sys.argv = previous_argv
            result = output.getvalue()
            self.assertIn("DESKTOP_HELPER_FAILED", result)
            self.assertNotIn(str(payload_path), result)
            self.assertNotIn("Traceback", result)

    def test_runtime_self_check_imports_modules_and_reads_stealth_resource(self):
        result = desktop_publish._runtime_self_check()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["checks"],
            {
                "login_handlers_importable": True,
                "video_publisher_importable": True,
                "local_qr_login_importable": True,
                "view_works_importable": True,
                "stealth_resource_readable": True,
                "stealth_resource_bytes": result["checks"]["stealth_resource_bytes"],
            },
        )
        self.assertGreater(result["checks"]["stealth_resource_bytes"], 0)

    def test_view_works_filters_state_and_emits_no_private_cookie(self):
        captured = {}

        async def fake_open_account_works(**kwargs):
            captured.update(kwargs)
            kwargs["on_opened"]()

        payload = {
            "account_id": "ce86743d",
            "platform_key": "tencent",
            "account_name": "sp1",
            "storage_state": {
                "cookies": [
                    {
                        "name": "wx_sid",
                        "value": "private-cookie",
                        "domain": ".channels.weixin.qq.com",
                        "path": "/",
                    },
                    {
                        "name": "dy_sid",
                        "value": "wrong-platform",
                        "domain": ".douyin.com",
                        "path": "/",
                    },
                ],
                "origins": [
                    {"origin": "https://channels.weixin.qq.com", "localStorage": []},
                    {"origin": "https://creator.douyin.com", "localStorage": []},
                ],
            },
        }
        output = io.StringIO()
        with mock.patch(
            "social_upload.view_works.open_account_works",
            new=fake_open_account_works,
        ):
            with contextlib.redirect_stdout(output):
                result = asyncio.run(desktop_publish._view_publish_account_works(payload))

        self.assertEqual(result, {"status": "completed"})
        self.assertEqual(captured["platform_key"], "tencent")
        self.assertEqual(
            [cookie["name"] for cookie in captured["storage_state"]["cookies"]],
            ["wx_sid"],
        )
        self.assertEqual(
            [origin["origin"] for origin in captured["storage_state"]["origins"]],
            ["https://channels.weixin.qq.com"],
        )
        event_output = output.getvalue()
        self.assertIn(desktop_publish.VIEW_WORKS_EVENT_MARKER, event_output)
        self.assertIn('"status":"opened"', event_output)
        self.assertNotIn("private-cookie", event_output)
        self.assertNotIn("wrong-platform", event_output)

    def test_view_works_parent_pipe_eof_requests_browser_cleanup(self):
        disconnected = threading.Event()

        thread = desktop_publish._start_parent_disconnect_monitor(
            disconnected,
            io.BytesIO(b""),
        )

        thread.join(timeout=1)
        self.assertTrue(disconnected.is_set())

    def test_view_works_uses_fixed_urls_for_all_supported_platforms(self):
        self.assertEqual(
            view_works.PLATFORM_CREATOR_URLS,
            {
                "douyin": "https://creator.douyin.com/creator-micro/content/manage",
                "kuaishou": "https://cp.kuaishou.com/article/manage/video",
                "xhs": "https://creator.xiaohongshu.com/new/note-manager",
                "tencent": "https://channels.weixin.qq.com/platform/post/list",
            },
        )

    def test_view_works_rejects_cross_platform_or_malformed_cookie_state(self):
        with self.assertRaisesRegex(ValueError, "does not belong"):
            desktop_publish._sanitize_storage_state_for_platform(
                "tencent",
                {
                    "cookies": [
                        {
                            "name": "dy_sid",
                            "value": "wrong-platform",
                            "domain": ".douyin.com",
                            "path": "/",
                        }
                    ],
                    "origins": [],
                },
            )
        with self.assertRaisesRegex(ValueError, "does not belong"):
            desktop_publish._sanitize_storage_state_for_platform(
                "tencent",
                {
                    "cookies": [
                        {
                            "name": "",
                            "value": "malformed",
                            "domain": ".weixin.qq.com",
                            "path": "/",
                        }
                    ],
                    "origins": [],
                },
            )

    def test_view_works_payload_file_is_removed_immediately_after_read(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload_path = Path(temp_dir) / "view-works.json"
            payload_path.write_text(
                json.dumps(
                    {
                        "operation": "view_publish_account_works",
                        "account_id": "ce86743d",
                        "platform_key": "tencent",
                        "account_name": "sp1",
                        "storage_state": {
                            "cookies": [
                                {
                                    "name": "wx_sid",
                                    "value": "private-cookie",
                                    "domain": ".weixin.qq.com",
                                    "path": "/",
                                }
                            ],
                            "origins": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            previous_argv = sys.argv
            output = io.StringIO()
            try:
                sys.argv = ["desktop_publish.py", str(payload_path)]
                with mock.patch.object(
                    desktop_publish,
                    "_view_publish_account_works",
                    new=mock.AsyncMock(return_value={"status": "completed"}),
                ):
                    with contextlib.redirect_stdout(output):
                        self.assertEqual(desktop_publish.main(), 0)
            finally:
                sys.argv = previous_argv

            self.assertFalse(payload_path.exists())
            self.assertIn('"status":"completed"', output.getvalue())
            self.assertNotIn("private-cookie", output.getvalue())

    def test_shared_view_works_uses_fixed_local_platform_urls(self):
        page = mock.Mock()
        page.goto = mock.AsyncMock()
        page.wait_for_timeout = mock.AsyncMock()
        page.evaluate = mock.AsyncMock()
        page.is_closed.return_value = True

        context = mock.Mock()
        context.new_page = mock.AsyncMock(return_value=page)
        browser = mock.Mock()
        browser.new_context = mock.AsyncMock(return_value=context)
        playwright = mock.Mock()
        playwright.chromium.launch = mock.AsyncMock(return_value=browser)

        class FakePlaywrightContext:
            async def __aenter__(self):
                return playwright

            async def __aexit__(self, _exc_type, _exc, _traceback):
                return False

        opened = mock.Mock()
        state = {
            "cookies": [
                {
                    "name": "wx_sid",
                    "value": "private-cookie",
                    "domain": ".channels.weixin.qq.com",
                    "path": "/",
                }
            ],
            "origins": [],
        }
        with mock.patch.object(
            view_works,
            "async_playwright",
            return_value=FakePlaywrightContext(),
        ):
            with mock.patch.object(
                view_works,
                "get_browser_launch_options",
                return_value={"headless": False},
            ):
                with mock.patch.object(
                    view_works,
                    "set_init_script",
                    new=mock.AsyncMock(return_value=context),
                ):
                    asyncio.run(
                        view_works.open_account_works(
                            platform_key="tencent",
                            account_name="sp1",
                            storage_state=state,
                            on_opened=opened,
                        )
                    )

        playwright.chromium.launch.assert_awaited_once_with(headless=False)
        browser.new_context.assert_awaited_once_with(storage_state=state)
        self.assertEqual(
            [call.args[0] for call in page.goto.await_args_list],
            [
                view_works.PLATFORM_SESSION_WARMUP_URLS["tencent"],
                view_works.PLATFORM_CREATOR_URLS["tencent"],
            ],
        )
        opened.assert_called_once_with()

    def test_embedded_login_streams_only_public_state_and_returns_private_storage(self):
        captured_init = {}

        class FakeRunner:
            def __init__(self, **kwargs):
                captured_init.update(kwargs)

            async def run(self):
                captured_init["emit_event"](
                    {
                        "status": "qr_ready",
                        "message": "ready",
                        "qr_image_data_url": "data:image/png;base64,public",
                    }
                )
                return {
                    "status": "completed",
                    "storage_state": {
                        "cookies": [{"name": "session", "value": "private-cookie"}],
                        "origins": [],
                    },
                }

        output = io.StringIO()
        with mock.patch.object(desktop_publish, "DesktopLocalQrLoginRunner", FakeRunner):
            with mock.patch.object(sys, "stdin", io.StringIO("")):
                with contextlib.redirect_stdout(output):
                    result = asyncio.run(
                        desktop_publish._login_publish_account_embedded(
                            {"platform_key": "douyin", "session_id": "session-1"}
                        )
                    )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(captured_init["platform_key"], "douyin")
        event_output = output.getvalue()
        self.assertIn(desktop_publish.LOGIN_EVENT_MARKER, event_output)
        self.assertIn("session-1", event_output)
        self.assertIn("data:image/png;base64,public", event_output)
        self.assertNotIn("private-cookie", event_output)

    def test_login_command_reader_accepts_reveal_control_message(self):
        reveal_requested = threading.Event()
        previous_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO('{"command":"reveal"}\n')
            desktop_publish._start_login_command_reader(reveal_requested)
            deadline = time.monotonic() + 1.0
            while not reveal_requested.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            sys.stdin = previous_stdin
        self.assertTrue(reveal_requested.is_set())

    def test_login_command_reader_accepts_cancel_control_message(self):
        reveal_requested = threading.Event()
        cancel_requested = threading.Event()
        previous_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO('{"command":"cancel"}\n')
            desktop_publish._start_login_command_reader(reveal_requested, cancel_requested)
            deadline = time.monotonic() + 1.0
            while not cancel_requested.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            sys.stdin = previous_stdin
        self.assertTrue(cancel_requested.is_set())
        self.assertFalse(reveal_requested.is_set())

    def test_trusted_square_png_is_accepted_without_native_decode(self):
        png_header = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (256).to_bytes(4, "big") + (256).to_bytes(4, "big")
        png_bytes = png_header + bytes(300 - len(png_header))
        value = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

        self.assertEqual(DesktopLocalQrLoginRunner._validated_trusted_image_data_url(value), value)

    def test_non_square_png_is_not_accepted_as_trusted_qr(self):
        png_header = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (512).to_bytes(4, "big") + (128).to_bytes(4, "big")
        png_bytes = png_header + bytes(300 - len(png_header))
        value = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

        self.assertEqual(DesktopLocalQrLoginRunner._validated_trusted_image_data_url(value), "")

    def test_xhs_fast_path_does_not_use_broad_data_image_selector(self):
        self.assertIn("css-1lhmg90", XHS_DESKTOP_QR_DATA_SELECTOR)
        self.assertNotEqual(XHS_DESKTOP_QR_DATA_SELECTOR.strip(), "img[src^='data:image/']:visible")

    def test_xhs_panel_fallback_excludes_128_pixel_switch_icon(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-xhs-scope",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            with mock.patch.object(
                runner,
                "_trusted_inline_qr",
                new=mock.AsyncMock(return_value="trusted"),
            ) as trusted_inline:
                result = asyncio.run(
                    runner._extract_trusted_direct_qr(object(), "xhs", "qr-panel")
                )

        self.assertEqual(result, "trusted")
        trusted_inline.assert_awaited_once_with(
            "qr-panel",
            XHS_DESKTOP_QR_DATA_SELECTOR,
            min_natural_size=160,
        )

    def test_direct_trusted_qr_bypasses_blocking_decoder(self):
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-direct-qr",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            with mock.patch.object(
                runner,
                "_extract_trusted_direct_qr",
                new=mock.AsyncMock(return_value="data:image/png;base64,trusted"),
            ):
                with mock.patch.object(
                    runner,
                    "_set_browser_visibility",
                    new=mock.AsyncMock(),
                ) as ensure_hidden:
                    with mock.patch.object(
                        runner,
                        "_capture_and_normalize_qr",
                        new=mock.AsyncMock(),
                    ) as fallback:
                        result = asyncio.run(
                            runner._get_embedded_login_qr_image(
                                object(),
                                "douyin",
                                object(),
                            )
                        )

        self.assertEqual(result, "data:image/png;base64,trusted")
        fallback.assert_not_awaited()
        ensure_hidden.assert_awaited_once_with(
            mock.ANY,
            False,
            require_hidden=True,
            force=True,
        )
        self.assertEqual(events[-1]["code"], "LOCAL_QR_STAGE_QR_READY")

    def test_qr_refresh_does_not_hide_an_explicitly_visible_browser(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-visible-qr-refresh",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            runner._browser_visibility = "visible"
            with mock.patch.object(
                runner,
                "_extract_trusted_direct_qr",
                new=mock.AsyncMock(return_value="data:image/png;base64,refresh"),
            ):
                with mock.patch.object(
                    runner,
                    "_set_browser_visibility",
                    new=mock.AsyncMock(),
                ) as set_visibility:
                    result = asyncio.run(
                        runner._get_embedded_login_qr_image(
                            object(),
                            "tencent",
                            object(),
                        )
                    )

        self.assertEqual(result, "data:image/png;base64,refresh")
        set_visibility.assert_not_awaited()

    def test_native_decoder_process_is_terminated_at_timeout(self):
        class FakeConnection:
            def poll(self):
                return False

            def close(self):
                return None

        class FakeProcess:
            def __init__(self):
                self.alive = True
                self.terminated = False

            def start(self):
                return None

            def is_alive(self):
                return self.alive

            def terminate(self):
                self.terminated = True
                self.alive = False

            def join(self, timeout=None):
                return None

        fake_process = FakeProcess()
        fake_context = mock.Mock()
        fake_context.Pipe.return_value = (FakeConnection(), FakeConnection())
        fake_context.Process.return_value = fake_process
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-decode-timeout",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            with mock.patch("local_qr_login.multiprocessing.get_context", return_value=fake_context):
                with mock.patch("local_qr_login.LOCAL_QR_DECODE_TIMEOUT_SECONDS", 0.01):
                    result = asyncio.run(runner._normalize_qr_in_subprocess("data:image/png;base64,x"))

        self.assertEqual(result, "")
        self.assertTrue(fake_process.terminated)
        self.assertTrue(runner._decode_timed_out)
        self.assertEqual(events[-1]["code"], "LOCAL_QR_STAGE_DECODE_TIMEOUT")

    def test_local_qr_runner_reports_status_change_without_repeating_qr_bytes(self):
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-events",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            runner._emit(
                "qr_ready",
                "scan",
                qr_image_data_url="data:image/png;base64,same-qr",
            )
            runner._emit(
                "pending_confirm",
                "confirm on phone",
                qr_image_data_url="data:image/png;base64,same-qr",
            )

        self.assertEqual([event["status"] for event in events], ["qr_ready", "pending_confirm"])
        self.assertEqual(events[0]["qr_image_data_url"], "data:image/png;base64,same-qr")
        self.assertNotIn("qr_image_data_url", events[1])

    def test_local_verification_reveals_same_page_and_waits_until_challenge_clears(self):
        reveal_requested = threading.Event()
        reveal_requested.set()
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-verify",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=reveal_requested,
            )
            with mock.patch.object(
                PublishAccountService,
                "_get_embedded_login_verification_reason",
                new=mock.AsyncMock(side_effect=["douyin:captcha", "douyin:captcha", ""]),
            ):
                with mock.patch.object(
                    runner,
                    "_set_browser_visibility",
                    new=mock.AsyncMock(),
                ) as set_visibility:
                    with mock.patch("local_qr_login.asyncio.sleep", new=mock.AsyncMock()):
                        result = asyncio.run(
                            runner._get_embedded_login_verification_reason(object(), "douyin")
                        )

        self.assertEqual(result, "")
        set_visibility.assert_awaited_once_with(mock.ANY, True)
        self.assertEqual(events[0]["status"], "desktop_required")
        self.assertEqual(events[1]["status"], "browser_visible")
        self.assertTrue(events[0]["can_reveal"])
        self.assertFalse(events[1]["can_reveal"])

    def test_desktop_login_monitor_does_not_export_storage_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-periodic-native-hide",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            runner._window_controller = mock.Mock(is_armed=True)
            page = mock.Mock(url="https://channels.weixin.qq.com/login.html")
            with mock.patch.object(
                runner,
                "_set_browser_visibility",
                new=mock.AsyncMock(),
            ) as ensure_hidden:
                with mock.patch.object(
                    PublishAccountService,
                    "_snapshot_embedded_login_runtime",
                    new=mock.AsyncMock(),
                ) as shared_snapshot:
                    asyncio.run(
                        runner._snapshot_embedded_login_runtime(
                            runner._session_id,
                            object(),
                            page,
                        )
                    )

        ensure_hidden.assert_not_awaited()
        shared_snapshot.assert_not_awaited()
        session = runner._get_embedded_login_session_object(
            runner._session_id
        )
        self.assertEqual(
            session.current_url,
            "https://channels.weixin.qq.com/login.html",
        )

    def test_macos_prepare_stops_launch_watchdog_after_final_window_checkpoint(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-mac-stop-watchdog",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            controller = local_qr_login._MacBrowserWindowController()
            runner._window_controller = controller
            page = object()
            session = runner._get_embedded_login_session_object(runner._session_id)
            prepared = ("panel", "https://example.test/login", "scan")
            with mock.patch.object(
                runner,
                "_set_browser_visibility",
                new=mock.AsyncMock(),
            ) as set_visibility:
                with mock.patch.object(
                    PublishAccountService,
                    "_prepare_embedded_login_page",
                    new=mock.AsyncMock(return_value=prepared),
                ) as shared_prepare:
                    with mock.patch.object(
                        controller,
                        "stop_launch_watchdog",
                    ) as stop_watchdog:
                        result = asyncio.run(
                            runner._prepare_embedded_login_page(page, session)
                        )

        self.assertEqual(result, prepared)
        self.assertEqual(
            set_visibility.await_args_list,
            [
                mock.call(page, False, require_hidden=True),
                mock.call(
                    page,
                    False,
                    require_hidden=True,
                    force=True,
                ),
            ],
        )
        shared_prepare.assert_awaited_once_with(page, session)
        stop_watchdog.assert_called_once_with()

    def test_tencent_account_picker_reveals_browser_and_pauses_qr_refresh(self):
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-tencent-account-picker",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )

            async def reveal_browser(_page, visible, **_kwargs):
                self.assertTrue(visible)
                runner._browser_visibility = "visible"

            with mock.patch.object(
                PublishAccountService,
                "_get_tencent_embedded_login_state",
                new=mock.AsyncMock(return_value="interaction_required"),
            ):
                with mock.patch.object(
                    runner,
                    "_set_browser_visibility",
                    new=mock.AsyncMock(side_effect=reveal_browser),
                ) as set_visibility:
                    first = asyncio.run(runner._get_tencent_embedded_login_state(object()))
                    second = asyncio.run(runner._get_tencent_embedded_login_state(object()))
                    runner._update_embedded_login_session(
                        runner._session_id,
                        status="qr_ready",
                        message="已扫码，请在手机上确认视频号登录。",
                        qr_image_data_url="data:image/png;base64,stale-qr",
                    )
                    runner._tencent_interaction_active = False
                    runner._update_embedded_login_session(
                        runner._session_id,
                        status="qr_ready",
                        message="请使用微信扫码登录视频号。",
                        qr_image_data_url="data:image/png;base64,replacement-qr",
                    )

        self.assertEqual(first, "pending_confirm")
        self.assertEqual(second, "pending_confirm")
        set_visibility.assert_awaited_once_with(mock.ANY, True)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status"], "browser_visible")
        self.assertEqual(events[0]["code"], "TENCENT_ACCOUNT_SELECTION_REQUIRED")
        self.assertEqual(events[0]["browser_visibility"], "visible")
        self.assertIn("按页面提示完成操作", events[0]["message"])

    def test_tencent_account_picker_does_not_open_login_probe_tabs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-tencent-account-picker-probe",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            runner._browser_visibility = "visible"
            runner._tencent_interaction_active = True
            runner._tencent_scan_observed = True
            page = mock.Mock()
            page.bring_to_front = mock.AsyncMock()

            async def complete_login_probe(*_args):
                runner._embedded_login_probe_timestamps = {id(page): 1.0}
                return True

            with mock.patch.object(
                PublishAccountService,
                "_is_embedded_login_complete_async",
                new=mock.AsyncMock(side_effect=complete_login_probe),
            ) as shared_probe:
                while_selecting = asyncio.run(
                    runner._is_embedded_login_complete_async(
                        object(), page, "tencent", "https://channels.weixin.qq.com/login.html"
                    )
                )
                runner._tencent_interaction_active = False
                after_selection = asyncio.run(
                    runner._is_embedded_login_complete_async(
                        object(), page, "tencent", "https://channels.weixin.qq.com/login.html"
                    )
                )

        self.assertFalse(while_selecting)
        self.assertTrue(after_selection)
        shared_probe.assert_awaited_once()
        page.bring_to_front.assert_awaited_once_with()

    def test_tencent_login_does_not_probe_before_qr_scan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-tencent-before-scan",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            with mock.patch.object(
                PublishAccountService,
                "_is_embedded_login_complete_async",
                new=mock.AsyncMock(return_value=True),
            ) as shared_probe:
                result = asyncio.run(
                    runner._is_embedded_login_complete_async(
                        object(),
                        object(),
                        "tencent",
                        "https://channels.weixin.qq.com/login.html",
                    )
                )

        self.assertFalse(result)
        shared_probe.assert_not_awaited()

    def test_desktop_login_probe_uses_a_separate_headless_browser(self):
        source_context = mock.Mock()
        source_context.cookies = mock.AsyncMock(
            return_value=[{"name": "session", "value": "private"}]
        )
        source_context.pages = []
        headless_page = object()
        headless_context = mock.Mock()
        headless_context.new_page = mock.AsyncMock(return_value=headless_page)
        headless_context.close = mock.AsyncMock()
        headless_browser = mock.Mock()
        headless_browser.new_context = mock.AsyncMock(
            return_value=headless_context
        )
        headless_browser.close = mock.AsyncMock()
        browser_type = mock.Mock()
        browser_type.launch = mock.AsyncMock(return_value=headless_browser)
        source_context.browser.browser_type = browser_type
        probe_context = local_qr_login._DesktopHeadlessLoginProbeContext(
            source_context,
            "tencent",
        )

        with mock.patch(
            "social_upload.browser_runtime.get_browser_launch_options",
            return_value={
                "headless": True,
                "executable_path": "/Applications/Chromium",
            },
        ) as launch_options:
            with mock.patch(
                "social_upload.su_utils.base_social_media.set_init_script",
                new=mock.AsyncMock(return_value=headless_context),
            ) as set_init_script:
                result = asyncio.run(probe_context.new_page())
                asyncio.run(probe_context.close())

        self.assertIs(result, headless_page)
        launch_options.assert_called_once_with(
            headless=True,
            args=["--lang=en-GB"],
        )
        browser_type.launch.assert_awaited_once_with(
            headless=True,
            executable_path="/Applications/Chromium",
        )
        headless_browser.new_context.assert_awaited_once_with(
            storage_state={
                "cookies": [{"name": "session", "value": "private"}],
                "origins": [],
            },
        )
        set_init_script.assert_awaited_once_with(headless_context)
        headless_context.new_page.assert_awaited_once_with()
        headless_context.close.assert_awaited_once_with()
        headless_browser.close.assert_awaited_once_with()

    def test_desktop_login_finalizes_state_in_a_headless_browser(self):
        source_context = mock.Mock()
        source_context.cookies = mock.AsyncMock(
            return_value=[{"name": "source", "value": "private"}]
        )
        source_context.pages = []
        probe_page = mock.Mock()
        probe_page.goto = mock.AsyncMock()
        probe_page.wait_for_timeout = mock.AsyncMock()
        probe = mock.Mock()
        probe.new_page = mock.AsyncMock(return_value=probe_page)
        probe.storage_state = mock.AsyncMock(
            return_value={
                "cookies": [{"name": "final", "value": "private"}],
                "origins": [],
            }
        )
        probe.close = mock.AsyncMock()

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-headless-finalization",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            target_path = Path(temp_dir) / "final-state.json"
            with mock.patch(
                "local_qr_login._DesktopHeadlessLoginProbeContext",
                return_value=probe,
            ) as probe_type:
                asyncio.run(
                    runner._finalize_embedded_login_storage_state(
                        context=source_context,
                        page=object(),
                        platform_key="tencent",
                        target_path=target_path,
                    )
                )

            saved = json.loads(target_path.read_text(encoding="utf-8"))

        probe_type.assert_called_once_with(source_context, "tencent")
        probe.new_page.assert_awaited_once_with()
        probe_page.goto.assert_awaited_once_with(
            local_qr_login.PLATFORM_SESSION_WARMUP_URLS["tencent"],
            wait_until="domcontentloaded",
            timeout=15000,
        )
        probe_page.wait_for_timeout.assert_awaited_once_with(2000)
        probe.storage_state.assert_awaited_once_with()
        probe.close.assert_awaited_once_with()
        self.assertEqual(
            saved,
            {
                "cookies": [{"name": "final", "value": "private"}],
                "origins": [],
            },
        )

    def test_each_fresh_browser_page_is_hidden_even_after_a_retry(self):
        class FakeCdp:
            def __init__(self, window_id):
                self.window_id = window_id
                self.calls = []

            async def send(self, method, payload=None):
                self.calls.append((method, payload))
                if method == "Browser.getWindowForTarget":
                    return {"windowId": self.window_id}
                return {}

            async def detach(self):
                return None

        class FakeContext:
            def __init__(self, window_id):
                self.cdp = FakeCdp(window_id)

            async def new_cdp_session(self, _page):
                return self.cdp

        class FakePage:
            def __init__(self, window_id):
                self.context = FakeContext(window_id)

            async def bring_to_front(self):
                return None

        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-retry-hide",
                platform_key="kuaishou",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            runner._window_controller = (
                local_qr_login._UnsupportedBrowserWindowController()
            )
            first_page = FakePage(1)
            retry_page = FakePage(2)
            asyncio.run(runner._set_browser_visibility(first_page, False))
            asyncio.run(runner._set_browser_visibility(first_page, False))
            asyncio.run(runner._set_browser_visibility(retry_page, False))

        first_minimize_calls = [
            call for call in first_page.context.cdp.calls
            if call[0] == "Browser.setWindowBounds"
        ]
        retry_minimize_calls = [
            call for call in retry_page.context.cdp.calls
            if call[0] == "Browser.setWindowBounds"
        ]
        self.assertEqual(len(first_minimize_calls), 1)
        self.assertEqual(len(retry_minimize_calls), 1)

    def test_browser_window_controller_factory_selects_platform_implementation(self):
        expected = (
            ("win32", local_qr_login._WindowsBrowserWindowController),
            ("darwin", local_qr_login._MacBrowserWindowController),
            ("linux", local_qr_login._UnsupportedBrowserWindowController),
        )

        for platform, controller_type in expected:
            with self.subTest(platform=platform):
                with mock.patch("local_qr_login.sys.platform", platform):
                    controller = local_qr_login._create_browser_window_controller()
                self.assertIsInstance(controller, controller_type)

    def test_macos_controller_tracks_new_matching_process_without_starting_watchdog(self):
        controller = local_qr_login._MacBrowserWindowController()
        with mock.patch("local_qr_login.sys.platform", "darwin"):
            with mock.patch.object(
                controller,
                "_matching_pids",
                side_effect=[[101, 202], [101, 202, 303]],
            ):
                with mock.patch("local_qr_login.threading.Thread") as thread_type:
                    with mock.patch.object(
                        controller,
                        "_set_application_visibility",
                        return_value=True,
                    ) as set_visibility:
                        controller.arm(
                            "/Applications/KB.app/Contents/MacOS/Chromium"
                        )
                        hidden = controller.hide()

        self.assertTrue(hidden)
        thread_type.assert_not_called()
        set_visibility.assert_called_once_with(303, False)

    def test_macos_controller_claims_cdp_browser_pid_with_exact_path(self):
        browser_cdp = mock.Mock()
        browser_cdp.send = mock.AsyncMock(
            return_value={
                "processInfo": [
                    {"type": "renderer", "id": 404},
                    {"type": "browser", "id": 303},
                ]
            }
        )
        browser_cdp.detach = mock.AsyncMock()
        browser = mock.Mock()
        browser.new_browser_cdp_session = mock.AsyncMock(return_value=browser_cdp)
        page = mock.Mock()
        page.context.browser = browser

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-mac-pid-claim",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            controller = local_qr_login._MacBrowserWindowController()
            controller._executable_path = (
                "/Applications/KB.app/Contents/MacOS/Chromium"
            )
            runner._window_controller = controller
            with mock.patch("local_qr_login.sys.platform", "darwin"):
                with mock.patch.object(
                    controller,
                    "_process_path",
                    return_value=controller._executable_path,
                ):
                    claimed = asyncio.run(
                        runner._claim_macos_browser_process(page)
                    )

        self.assertTrue(claimed)
        self.assertTrue(controller.has_claimed_process)
        self.assertEqual(controller._owned_pids, {303})
        browser_cdp.send.assert_awaited_once_with("SystemInfo.getProcessInfo")
        browser_cdp.detach.assert_awaited_once_with()

    def test_macos_repeated_force_hide_minimizes_window_only_once(self):
        class FakeCdp:
            def __init__(self):
                self.window_state = "normal"
                self.calls = []

            async def send(self, method, payload=None):
                self.calls.append((method, payload))
                if method == "Browser.getWindowForTarget":
                    return {"windowId": 19}
                if method == "Browser.getWindowBounds":
                    return {"bounds": {"windowState": self.window_state}}
                if method == "Browser.setWindowBounds":
                    self.window_state = str(
                        (payload or {}).get("bounds", {}).get("windowState") or ""
                    )
                    return {}
                return {}

            async def detach(self):
                return None

        cdp = FakeCdp()
        page = mock.Mock()
        page.context.new_cdp_session = mock.AsyncMock(return_value=cdp)

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-mac-idempotent-hide",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            controller = local_qr_login._MacBrowserWindowController()
            controller._executable_path = (
                "/Applications/KB.app/Contents/MacOS/Chromium"
            )
            controller._owned_pids = {303}
            controller._explicit_claimed = True
            runner._window_controller = controller
            with mock.patch("local_qr_login.sys.platform", "darwin"):
                with mock.patch.object(
                    controller,
                    "_matching_pids",
                    return_value=[303],
                ):
                    with mock.patch.object(
                        controller,
                        "_set_application_visibility",
                        return_value=True,
                    ) as set_visibility:
                        asyncio.run(
                            runner._set_browser_visibility(
                                page,
                                False,
                                require_hidden=True,
                                force=True,
                            )
                        )
                        asyncio.run(
                            runner._set_browser_visibility(
                                page,
                                False,
                                require_hidden=True,
                                force=True,
                            )
                        )

        self.assertEqual(page.context.new_cdp_session.await_count, 2)
        minimize_calls = [
            call
            for call in cdp.calls
            if call[0] == "Browser.setWindowBounds"
        ]
        self.assertEqual(
            minimize_calls,
            [
                (
                    "Browser.setWindowBounds",
                    {
                        "windowId": 19,
                        "bounds": {"windowState": "minimized"},
                    },
                )
            ],
        )
        self.assertEqual(set_visibility.call_count, 0)
        self.assertTrue(runner._browser_native_hidden)
        self.assertEqual(runner._browser_visibility, "hidden")

    def test_macos_controller_never_expands_an_explicit_cdp_pid_claim(self):
        controller = local_qr_login._MacBrowserWindowController()
        controller._executable_path = (
            "/Applications/KB.app/Contents/MacOS/Chromium"
        )
        controller._owned_pids = {303}
        controller._explicit_claimed = True
        with mock.patch("local_qr_login.sys.platform", "darwin"):
            with mock.patch.object(
                controller,
                "_matching_pids",
                return_value=[303, 404],
            ):
                with mock.patch.object(
                    controller,
                    "_set_application_visibility",
                    return_value=True,
                ) as set_visibility:
                    self.assertTrue(controller.hide())

        set_visibility.assert_called_once_with(303, False)

    def test_macos_watchdog_cannot_hide_after_reveal_stops_it(self):
        controller = local_qr_login._MacBrowserWindowController()
        controller._executable_path = (
            "/Applications/KB.app/Contents/MacOS/Chromium"
        )
        controller._owned_pids = {303}
        controller._explicit_claimed = True
        stopped = threading.Event()
        stopped.set()
        with mock.patch("local_qr_login.sys.platform", "darwin"):
            with mock.patch.object(
                controller,
                "_matching_pids",
                return_value=[303],
            ):
                with mock.patch.object(
                    controller,
                    "_set_application_visibility",
                    return_value=True,
                ) as set_visibility:
                    self.assertFalse(
                        controller.hide(abort_event=stopped)
                    )

        set_visibility.assert_not_called()

    def test_macos_visibility_osascript_requires_explicit_success(self):
        controller = local_qr_login._MacBrowserWindowController()
        controller._executable_path = (
            "/Applications/KB.app/Contents/MacOS/Chromium"
        )
        success = mock.Mock(returncode=0, stdout="ok\n")
        with mock.patch("local_qr_login.sys.platform", "darwin"):
            with mock.patch.object(
                controller,
                "_process_path",
                return_value=controller._executable_path,
            ):
                with mock.patch(
                    "local_qr_login.subprocess.run",
                    return_value=success,
                ) as run:
                    self.assertTrue(
                        controller._set_application_visibility(303, False)
                    )

        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["/usr/bin/osascript", "-l", "JavaScript", "-e"])
        self.assertEqual(
            command[-3:],
            ["303", "hide", controller._executable_path],
        )
        self.assertNotIn("shell", run.call_args.kwargs)
        self.assertIn("app.isNil()", local_qr_login._MAC_APP_VISIBILITY_SCRIPT)
        self.assertIn(
            'app.performSelector("hide")',
            local_qr_login._MAC_APP_VISIBILITY_SCRIPT,
        )
        hidden_guard = 'if (expectedHidden && Boolean(app.hidden))'
        self.assertIn(hidden_guard, local_qr_login._MAC_APP_VISIBILITY_SCRIPT)
        self.assertLess(
            local_qr_login._MAC_APP_VISIBILITY_SCRIPT.index(hidden_guard),
            local_qr_login._MAC_APP_VISIBILITY_SCRIPT.index(
                'app.performSelector("hide")'
            ),
        )
        self.assertIn("org.chromium.Chromium", local_qr_login._MAC_APP_VISIBILITY_SCRIPT)

        for failed_result in (
            mock.Mock(returncode=1, stdout="ok\n"),
            mock.Mock(returncode=0, stdout="failed\n"),
        ):
            with self.subTest(
                returncode=failed_result.returncode,
                stdout=failed_result.stdout,
            ):
                with mock.patch("local_qr_login.sys.platform", "darwin"):
                    with mock.patch.object(
                        controller,
                        "_process_path",
                        return_value=controller._executable_path,
                    ):
                        with mock.patch(
                            "local_qr_login.subprocess.run",
                            return_value=failed_result,
                        ):
                            self.assertFalse(
                                controller._set_application_visibility(303, True)
                            )

    def test_required_hidden_state_fails_closed_without_native_controller(self):
        cdp = mock.Mock()
        cdp.send = mock.AsyncMock(side_effect=[{"windowId": 19}, {}])
        cdp.detach = mock.AsyncMock()
        context = mock.Mock()
        context.new_cdp_session = mock.AsyncMock(return_value=cdp)
        page = mock.Mock()
        page.context = context

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-native-hide-required",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            runner._window_controller = (
                local_qr_login._UnsupportedBrowserWindowController()
            )
            with self.assertRaisesRegex(RuntimeError, "Unable to hide"):
                asyncio.run(
                    runner._set_browser_visibility(
                        page,
                        False,
                        require_hidden=True,
                    )
                )

        self.assertFalse(runner._browser_visibility_initialized)
        cdp.detach.assert_awaited_once_with()

    def test_platform_navigation_is_not_started_when_initial_hide_fails(self):
        class BrokenContext:
            async def new_cdp_session(self, _page):
                raise RuntimeError("cdp unavailable")

        class BrokenPage:
            context = BrokenContext()

        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-hide-fails",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            with mock.patch.object(
                PublishAccountService,
                "_prepare_embedded_login_page",
                new=mock.AsyncMock(),
            ) as shared_prepare:
                with self.assertRaisesRegex(RuntimeError, "Unable to hide"):
                    asyncio.run(
                        runner._prepare_embedded_login_page(
                            BrokenPage(),
                            runner._get_embedded_login_session_object(runner._session_id),
                        )
                    )
                shared_prepare.assert_not_awaited()

    def test_visible_browser_skips_qr_fallback_decode_and_suppresses_qr_stages(self):
        events = []
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-visible-no-qr-fallback",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=events.append,
                reveal_requested=threading.Event(),
            )
            runner._browser_visibility = "visible"
            runner._verification_announced = True
            with mock.patch.object(
                runner,
                "_extract_trusted_direct_qr",
                new=mock.AsyncMock(return_value=""),
            ):
                with mock.patch.object(
                    runner,
                    "_capture_and_normalize_qr",
                    new=mock.AsyncMock(),
                ) as capture_fallback:
                    with self.assertRaises(local_qr_login.EmbeddedLoginDesktopRequiredError) as ctx:
                        asyncio.run(
                            runner._get_embedded_login_qr_image(
                                object(),
                                "douyin",
                                object(),
                            )
                        )
            runner._update_embedded_login_session(
                runner._session_id,
                status="qr_ready",
                message="正在校验二维码，请稍候...",
            )

        self.assertTrue(ctx.exception.retryable)
        capture_fallback.assert_not_awaited()
        self.assertEqual(events, [])

    def test_douyin_headless_probe_applies_full_stealth_init_script(self):
        source_context = mock.Mock()
        source_context.cookies = mock.AsyncMock(
            return_value=[{"name": "sessionid", "value": "private", "domain": ".douyin.com", "path": "/"}]
        )
        source_context.pages = []
        headless_page = object()
        headless_context = mock.Mock()
        headless_context.new_page = mock.AsyncMock(return_value=headless_page)
        headless_context.close = mock.AsyncMock()
        headless_browser = mock.Mock()
        headless_browser.new_context = mock.AsyncMock(return_value=headless_context)
        headless_browser.close = mock.AsyncMock()
        browser_type = mock.Mock()
        browser_type.launch = mock.AsyncMock(return_value=headless_browser)
        source_context.browser.browser_type = browser_type
        probe_context = local_qr_login._DesktopHeadlessLoginProbeContext(
            source_context,
            "douyin",
        )

        with mock.patch(
            "social_upload.browser_runtime.get_browser_launch_options",
            return_value={"headless": True, "executable_path": "C:/Chromium/chrome.exe"},
        ):
            with mock.patch(
                "social_upload.su_utils.base_social_media.set_init_script",
                new=mock.AsyncMock(return_value=headless_context),
            ) as set_init_script:
                result = asyncio.run(probe_context.new_page())
                asyncio.run(probe_context.close())

        self.assertIs(result, headless_page)
        set_init_script.assert_awaited_once_with(headless_context)

    def test_live_douyin_creator_home_completes_login_after_sms_verification(self):
        live_context = mock.Mock()
        live_context.cookies = mock.AsyncMock(
            return_value=[
                {
                    "name": "sessionid",
                    "value": "verified-douyin-session",
                    "domain": ".douyin.com",
                    "path": "/",
                }
            ]
        )
        live_page = mock.Mock()
        live_page.url = "https://creator.douyin.com/creator-micro/home"
        live_page.frames = []
        live_page.evaluate = mock.AsyncMock(return_value=True)

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-douyin-live-home",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            session = runner._get_embedded_login_session_object(runner._session_id)
            self.assertEqual(runner._get_embedded_login_deadline_seconds(session), 200.0)
            runner._browser_visibility = "visible"
            runner._verification_announced = True
            self.assertEqual(runner._get_embedded_login_deadline_seconds(session), 480.0)

            probe = mock.Mock()
            probe.close = mock.AsyncMock()
            with mock.patch(
                "local_qr_login._DesktopHeadlessLoginProbeContext",
                return_value=probe,
            ):
                with mock.patch.object(
                    PublishAccountService,
                    "_is_embedded_login_complete_async",
                    new=mock.AsyncMock(return_value=False),
                ):
                    with mock.patch.object(
                        PublishAccountService,
                        "_get_embedded_login_verification_reason",
                        new=mock.AsyncMock(return_value=""),
                    ):
                        completed = asyncio.run(
                            runner._is_embedded_login_complete_async(
                                live_context,
                                live_page,
                                "douyin",
                                "https://creator.douyin.com/",
                            )
                        )
                        live_page.url = "https://creator.douyin.com/"
                        on_root_login = asyncio.run(
                            runner._is_embedded_login_complete_async(
                                live_context,
                                live_page,
                                "douyin",
                                "https://creator.douyin.com/?from=init",
                            )
                        )

        self.assertTrue(completed)
        self.assertFalse(on_root_login)

    def test_headless_finalization_preserves_source_sessionid_if_warmup_redirects_to_root(self):
        source_context = mock.Mock()
        source_context.cookies = mock.AsyncMock(
            return_value=[
                {
                    "name": "sessionid",
                    "value": "live-douyin-session",
                    "domain": ".douyin.com",
                    "path": "/",
                }
            ]
        )
        source_context.pages = []
        probe_page = mock.Mock()
        probe_page.url = "https://creator.douyin.com/"
        probe_page.goto = mock.AsyncMock()
        probe_page.wait_for_timeout = mock.AsyncMock()
        probe = mock.Mock()
        probe.new_page = mock.AsyncMock(return_value=probe_page)
        probe.storage_state = mock.AsyncMock(
            return_value={"cookies": [{"name": "ttwid", "value": "anon", "domain": ".douyin.com", "path": "/"}], "origins": []}
        )
        probe.close = mock.AsyncMock()

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-preserve-douyin-cookie",
                platform_key="douyin",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            target_path = Path(temp_dir) / "final-douyin.json"
            with mock.patch(
                "local_qr_login._DesktopHeadlessLoginProbeContext",
                return_value=probe,
            ):
                asyncio.run(
                    runner._finalize_embedded_login_storage_state(
                        context=source_context,
                        page=object(),
                        platform_key="douyin",
                        target_path=target_path,
                    )
                )
            saved = json.loads(target_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["cookies"][0]["name"], "sessionid")
        self.assertEqual(saved["cookies"][0]["value"], "live-douyin-session")

    def test_xhs_live_creator_home_bypasses_headless_300012_probe_and_warmup(self):
        live_context = mock.Mock()
        live_context.cookies = mock.AsyncMock(
            return_value=[
                {
                    "name": "galaxy.creator.beaker.session.id",
                    "value": "xhs-beaker-sid",
                    "domain": "creator.xiaohongshu.com",
                    "path": "/",
                }
            ]
        )
        live_context.pages = []
        live_page = mock.Mock()
        live_page.url = "https://creator.xiaohongshu.com/new/home"
        live_page.frames = []
        live_page.evaluate = mock.AsyncMock(return_value=True)
        live_page.wait_for_timeout = mock.AsyncMock()

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-xhs-no-headless-300012",
                platform_key="xhs",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            target_path = Path(temp_dir) / "xhs-final.json"
            with mock.patch(
                "local_qr_login._DesktopHeadlessLoginProbeContext"
            ) as headless_probe_cls:
                with mock.patch.object(
                    PublishAccountService,
                    "_get_embedded_login_verification_reason",
                    new=mock.AsyncMock(return_value=""),
                ):
                    completed = asyncio.run(
                        runner._is_embedded_login_complete_async(
                            live_context,
                            live_page,
                            "xhs",
                            "https://creator.xiaohongshu.com/login",
                        )
                    )
                    asyncio.run(
                        runner._finalize_embedded_login_storage_state(
                            context=live_context,
                            page=live_page,
                            platform_key="xhs",
                            target_path=target_path,
                        )
                    )
            saved = json.loads(target_path.read_text(encoding="utf-8"))

        self.assertTrue(completed)
        headless_probe_cls.assert_not_called()
        self.assertEqual(saved["cookies"][0]["name"], "galaxy.creator.beaker.session.id")

    def test_tencent_oauth_iframe_picker_and_fast_platform_redirect_succeed(self):
        main_frame = mock.Mock(url="https://channels.weixin.qq.com/login.html")
        main_frame.locator.return_value.count = mock.AsyncMock(return_value=0)
        main_frame.evaluate = mock.AsyncMock(return_value=False)

        oauth_frame = mock.Mock(url="https://channels.weixin.qq.com/platform/oauth-callback.html?dark=1")
        oauth_frame.locator = lambda sel: mock.Mock(
            count=mock.AsyncMock(return_value=1 if ".choose-finder-area" in sel else 0)
        )
        oauth_frame.evaluate = mock.AsyncMock(return_value=False)

        page = mock.Mock()
        page.url = "https://channels.weixin.qq.com/login.html"
        page.main_frame = main_frame
        page.frames = [main_frame, oauth_frame]
        page.evaluate = mock.AsyncMock(return_value=True)

        live_context = mock.Mock()
        live_context.cookies = mock.AsyncMock(
            return_value=[
                {
                    "name": "finder_username",
                    "value": "v2_finder_123",
                    "domain": "channels.weixin.qq.com",
                    "path": "/",
                }
            ]
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            runner = DesktopLocalQrLoginRunner(
                session_id="session-tencent-iframe-picker",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            with mock.patch.object(
                runner,
                "_set_browser_visibility",
                new=mock.AsyncMock(),
            ) as reveal_fn:
                picker_state = asyncio.run(runner._get_tencent_embedded_login_state(page))

            self.assertEqual(picker_state, "pending_confirm")
            reveal_fn.assert_awaited_once_with(page, True)

            # Now simulate fast redirect to /platform even on a fresh runner without prior scan flag
            fast_runner = DesktopLocalQrLoginRunner(
                session_id="session-tencent-fast-redirect",
                platform_key="tencent",
                runtime_dir=Path(temp_dir),
                emit_event=lambda _event: None,
                reveal_requested=threading.Event(),
            )
            page.url = "https://channels.weixin.qq.com/platform"
            page.frames = []
            probe = mock.Mock()
            probe.close = mock.AsyncMock()
            with mock.patch("local_qr_login._DesktopHeadlessLoginProbeContext", return_value=probe):
                with mock.patch.object(
                    PublishAccountService,
                    "_is_embedded_login_complete_async",
                    new=mock.AsyncMock(return_value=False),
                ):
                    with mock.patch.object(
                        PublishAccountService,
                        "_get_embedded_login_verification_reason",
                        new=mock.AsyncMock(return_value=""),
                    ):
                        completed = asyncio.run(
                            fast_runner._is_embedded_login_complete_async(
                                live_context,
                                page,
                                "tencent",
                                "https://channels.weixin.qq.com/login.html",
                            )
                        )

        self.assertTrue(completed)


if __name__ == "__main__":
    unittest.main()
