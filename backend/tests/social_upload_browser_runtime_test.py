from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from social_upload.browser_runtime import (
    DEFAULT_CODEC_BROWSER_DIR,
    build_playwright_process_env,
    configure_playwright_browser_path,
    get_browser_launch_options,
    get_default_local_browser_path,
    get_playwright_temp_dir,
    get_runtime_base_dir,
    resolve_browser_executable,
    resolve_social_upload_resource,
)


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test browser executable")
    path.chmod(path.stat().st_mode | 0o755)
    return path


def test_macos_prefers_packaged_playwright_and_rejects_stale_windows_path(tmp_path: Path) -> None:
    playwright_dir = tmp_path / "playwright"
    packaged = _make_executable(
        playwright_dir
        / "chromium-1200"
        / "chrome-mac"
        / "Chromium.app"
        / "Contents"
        / "MacOS"
        / "Chromium"
    )
    stale_windows_path = _make_executable(tmp_path / "chromium-with-codecs" / "chrome.exe")
    system_chrome = _make_executable(
        tmp_path
        / "Applications"
        / "Google Chrome.app"
        / "Contents"
        / "MacOS"
        / "Google Chrome"
    )

    resolved = resolve_browser_executable(
        explicit_path=stale_windows_path,
        platform="darwin",
        playwright_browser_dir=playwright_dir,
        codec_browser_dir=tmp_path / "missing-codec-browser",
        prefer_playwright=True,
        allow_system_fallback=True,
        system_candidates=[system_chrome],
    )

    assert resolved == packaged
    assert resolved.suffix != ".exe"


def test_macos_tencent_codec_preference_still_uses_packaged_chromium(tmp_path: Path) -> None:
    playwright_dir = tmp_path / "playwright"
    packaged = _make_executable(
        playwright_dir
        / "chromium-1200"
        / "chrome-mac"
        / "Chromium.app"
        / "Contents"
        / "MacOS"
        / "Chromium"
    )

    resolved = resolve_browser_executable(
        platform="darwin",
        playwright_browser_dir=playwright_dir,
        codec_browser_dir=tmp_path / "missing-codec-browser",
        prefer_playwright=False,
        allow_system_fallback=True,
        system_candidates=[],
    )

    assert resolved == packaged


def test_macos_uses_system_chrome_only_when_packaged_browser_is_missing(tmp_path: Path) -> None:
    playwright_dir = tmp_path / "playwright"
    playwright_dir.mkdir()
    system_chrome = _make_executable(
        tmp_path
        / "Applications"
        / "Google Chrome.app"
        / "Contents"
        / "MacOS"
        / "Google Chrome"
    )

    resolved = resolve_browser_executable(
        platform="darwin",
        playwright_browser_dir=playwright_dir,
        codec_browser_dir=tmp_path / "missing-codec-browser",
        allow_system_fallback=True,
        system_candidates=[system_chrome],
    )

    assert resolved == system_chrome


def test_bad_paths_do_not_leak_into_playwright_launch_options(tmp_path: Path) -> None:
    missing = tmp_path / "missing" / "chrome.exe"

    resolved = resolve_browser_executable(
        explicit_path=missing,
        platform="darwin",
        playwright_browser_dir=tmp_path / "missing-playwright",
        codec_browser_dir=tmp_path / "missing-codec-browser",
        allow_system_fallback=True,
        system_candidates=[tmp_path / "missing-system-chrome"],
    )

    assert resolved is None


def test_windows_default_browser_path_is_unchanged() -> None:
    assert get_default_local_browser_path(platform="win32") == DEFAULT_CODEC_BROWSER_DIR / "chrome.exe"


def test_windows_keeps_codec_browser_for_headed_publish_and_playwright_for_checks(tmp_path: Path) -> None:
    codec = _make_executable(tmp_path / "codec" / "chrome.exe")
    playwright_dir = tmp_path / "playwright"
    playwright = _make_executable(
        playwright_dir / "chromium-1200" / "chrome-win" / "chrome.exe"
    )

    headed = resolve_browser_executable(
        platform="win32",
        playwright_browser_dir=playwright_dir,
        codec_browser_dir=codec.parent,
        prefer_playwright=False,
    )
    background_check = resolve_browser_executable(
        platform="win32",
        playwright_browser_dir=playwright_dir,
        codec_browser_dir=codec.parent,
        prefer_playwright=True,
    )

    assert headed == codec
    assert background_check == playwright


def test_playwright_environment_is_set_only_for_a_real_directory(tmp_path: Path) -> None:
    env: dict[str, str] = {}
    missing = tmp_path / "missing"
    packaged = tmp_path / "packaged-playwright"
    packaged.mkdir()

    assert configure_playwright_browser_path(environ=env, browser_dir=missing) is None
    assert "PLAYWRIGHT_BROWSERS_PATH" not in env
    assert configure_playwright_browser_path(environ=env, browser_dir=packaged) == packaged
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(packaged)


def test_linux_playwright_temp_uses_system_path_without_mutating_process(tmp_path: Path) -> None:
    linux_temp = tmp_path / "system-tmp"
    source_env = {"EXISTING": "value", "TMPDIR": "stale-bind-mount"}
    before = {key: os.environ.get(key) for key in ("TMPDIR", "TEMP", "TMP")}

    resolved = get_playwright_temp_dir(
        runtime_base_dir=tmp_path / "mounted-app",
        environ=source_env,
        platform="linux",
        linux_temp_dir=linux_temp,
    )
    browser_env = build_playwright_process_env(
        runtime_base_dir=tmp_path / "mounted-app",
        environ=source_env,
        platform="linux",
        linux_temp_dir=linux_temp,
    )

    assert resolved == linux_temp
    assert linux_temp.is_dir()
    assert source_env == {"EXISTING": "value", "TMPDIR": "stale-bind-mount"}
    assert {browser_env[key] for key in ("TMPDIR", "TEMP", "TMP")} == {str(linux_temp)}
    assert {key: os.environ.get(key) for key in ("TMPDIR", "TEMP", "TMP")} == before


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_desktop_playwright_temp_stays_in_user_runtime(tmp_path: Path, platform: str) -> None:
    runtime_dir = tmp_path / "user-data" / "runtime"
    browser_env = build_playwright_process_env(
        environ={"KB_DESKTOP_RUNTIME_DIR": str(runtime_dir)},
        platform=platform,
    )

    expected = runtime_dir / "temp_gradio" / "playwright"
    assert expected.is_dir()
    assert {browser_env[key] for key in ("TMPDIR", "TEMP", "TMP")} == {str(expected)}


def test_linux_launch_uses_dev_shm_and_merges_caller_options(tmp_path: Path) -> None:
    temp_dir = tmp_path / "linux-tmp"
    shared_memory = tmp_path / "dev-shm"
    shared_memory.mkdir()
    options = get_browser_launch_options(
        headless=True,
        platform="linux",
        process_environ={"KB_PLAYWRIGHT_TEMP_DIR": str(temp_dir), "BASE": "yes"},
        dev_shm_dir=shared_memory,
        env={"CALLER": "yes"},
        ignore_default_args=["--mute-audio"],
        args=["--disable-gpu"],
    )

    assert options["ignore_default_args"] == ["--mute-audio", "--disable-dev-shm-usage"]
    assert options["args"] == ["--disable-gpu"]
    assert options["env"]["BASE"] == "yes"
    assert options["env"]["CALLER"] == "yes"
    assert {options["env"][key] for key in ("TMPDIR", "TEMP", "TMP")} == {str(temp_dir)}


def test_linux_launch_keeps_safe_tmp_fallback_when_dev_shm_is_unavailable(tmp_path: Path) -> None:
    temp_dir = tmp_path / "linux-tmp"
    options = get_browser_launch_options(
        platform="linux",
        process_environ={"KB_PLAYWRIGHT_TEMP_DIR": str(temp_dir)},
        dev_shm_dir=tmp_path / "missing-dev-shm",
    )

    assert "ignore_default_args" not in options
    assert {options["env"][key] for key in ("TMPDIR", "TEMP", "TMP")} == {str(temp_dir)}


def test_linux_launch_keeps_tmp_fallback_when_dev_shm_is_too_small(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared_memory = tmp_path / "small-dev-shm"
    shared_memory.mkdir()
    usage = type("DiskUsage", (), {"free": 64 * 1024 * 1024})()
    monkeypatch.setattr("social_upload.browser_runtime.shutil.disk_usage", lambda path: usage)

    options = get_browser_launch_options(
        platform="linux",
        process_environ={"KB_PLAYWRIGHT_TEMP_DIR": str(tmp_path / "linux-tmp")},
        dev_shm_dir=shared_memory,
    )

    assert "ignore_default_args" not in options


def test_desktop_runtime_base_uses_writable_user_data_directory(tmp_path: Path) -> None:
    packaged_resources = tmp_path / "KB-AI.app" / "Contents" / "Resources"
    desktop_runtime = tmp_path / "Library" / "Application Support" / "KB-AI" / "runtime"

    assert get_runtime_base_dir(
        environ={"KB_DESKTOP_RUNTIME_DIR": str(desktop_runtime)},
        default_dir=packaged_resources,
    ) == desktop_runtime
    assert get_runtime_base_dir(environ={}, default_dir=packaged_resources) == packaged_resources


def test_account_manager_keeps_desktop_account_state_outside_app_bundle(tmp_path: Path) -> None:
    desktop_runtime = tmp_path / "Library" / "Application Support" / "KB-AI" / "runtime"
    backend_libs = Path(__file__).resolve().parents[1] / "libs"
    env = os.environ.copy()
    env["KB_DESKTOP_RUNTIME_DIR"] = str(desktop_runtime)
    env["PYTHONPATH"] = os.pathsep.join([str(backend_libs), env.get("PYTHONPATH", "")])
    script = (
        "import json; from social_upload import account_manager as module; "
        "print(json.dumps({'cookies': str(module.COOKIES_DIR), "
        "'accounts': str(module.ACCOUNTS_CONFIG_FILE)}))"
    )

    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    resolved = json.loads(completed.stdout.strip())

    assert resolved == {
        "cookies": str(desktop_runtime / "cookies"),
        "accounts": str(desktop_runtime / "accounts.json"),
    }
    assert (desktop_runtime / "cookies").is_dir()


def test_social_upload_imports_do_not_overwrite_process_temp_environment(tmp_path: Path) -> None:
    backend_libs = Path(__file__).resolve().parents[1] / "libs"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(backend_libs), env.get("PYTHONPATH", "")])
    env.update({"TMPDIR": "sentinel-tmpdir", "TEMP": "sentinel-temp", "TMP": "sentinel-tmp"})
    script = (
        "import json, os; "
        "import social_upload.login_handlers; "
        "import social_upload.su_utils.base_social_media; "
        "print(json.dumps({key: os.environ.get(key) for key in ('TMPDIR', 'TEMP', 'TMP')}))"
    )

    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )

    assert json.loads(completed.stdout.strip()) == {
        "TMPDIR": "sentinel-tmpdir",
        "TEMP": "sentinel-temp",
        "TMP": "sentinel-tmp",
    }


def test_packaged_social_upload_resource_uses_desktop_extra_resources(tmp_path: Path) -> None:
    backend_libs = tmp_path / "KB-AI.app" / "Contents" / "Resources" / "backend" / "libs"
    packaged_stealth = backend_libs / "social_upload" / "su_utils" / "stealth.min.js"
    packaged_stealth.parent.mkdir(parents=True)
    packaged_stealth.write_text("packaged stealth", encoding="utf-8")

    resolved = resolve_social_upload_resource(
        "su_utils",
        "stealth.min.js",
        environ={"KB_DESKTOP_BACKEND_LIBS": str(backend_libs)},
        module_dir=tmp_path / "fake-meipass" / "social_upload",
    )

    assert resolved == packaged_stealth
    assert resolved.read_text(encoding="utf-8") == "packaged stealth"


def test_missing_packaged_resource_fails_with_all_checked_paths(tmp_path: Path) -> None:
    backend_libs = tmp_path / "Resources" / "backend" / "libs"

    with pytest.raises(FileNotFoundError) as error:
        resolve_social_upload_resource(
            "su_utils",
            "stealth.min.js",
            environ={"KB_DESKTOP_BACKEND_LIBS": str(backend_libs)},
            module_dir=tmp_path / "fake-meipass" / "social_upload",
            frozen_root=tmp_path / "_MEIPASS",
        )

    message = str(error.value)
    assert str(backend_libs / "social_upload" / "su_utils" / "stealth.min.js") in message
    assert str(tmp_path / "_MEIPASS" / "social_upload" / "su_utils" / "stealth.min.js") in message


def test_login_handlers_and_init_script_use_packaged_social_upload_module() -> None:
    from social_upload import login_handlers
    from social_upload.su_utils import base_social_media

    assert login_handlers.set_init_script is base_social_media.set_init_script
    assert login_handlers.set_init_script.__module__ == "social_upload.su_utils.base_social_media"

    class FakeContext:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def add_init_script(self, **kwargs) -> None:
            self.calls.append(kwargs)

    context = FakeContext()
    returned = asyncio.run(base_social_media.set_init_script(context))

    assert returned is context
    stealth_path = Path(context.calls[0]["path"])
    assert stealth_path.is_file()
    assert stealth_path.name == "stealth.min.js"
    assert "script" in context.calls[1]
