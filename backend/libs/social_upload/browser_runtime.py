"""Cross-platform Chromium runtime discovery for the desktop publisher.

All browser paths used by social_upload must flow through this module.  In
particular, a Windows ``chrome.exe`` path must never leak into a macOS build.
The macOS desktop package prefers its bundled Playwright Chromium and uses an
installed Google Chrome only as an explicit fallback.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Iterable, Mapping, MutableMapping, Optional, Sequence


SOCIAL_UPLOAD_DIR = Path(__file__).resolve().parent
DEFAULT_PLAYWRIGHT_BROWSER_DIR = SOCIAL_UPLOAD_DIR / "third_party" / "playwright"
DEFAULT_CODEC_BROWSER_DIR = SOCIAL_UPLOAD_DIR / "third_party" / "chromium-with-codecs"
MIN_DEV_SHM_FREE_BYTES = 256 * 1024 * 1024


def get_runtime_base_dir(
    *,
    environ: Optional[Mapping[str, str]] = None,
    default_dir: Optional[Path] = None,
) -> Path:
    """Return a writable root for browser state, logs, and temporary files.

    Source and server runs keep their historical project-local location.  The
    desktop app sets ``KB_DESKTOP_RUNTIME_DIR`` to its per-user data directory
    so an installed, read-only application bundle is never modified at runtime.
    """

    env = os.environ if environ is None else environ
    configured = str(env.get("KB_DESKTOP_RUNTIME_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return default_dir or SOCIAL_UPLOAD_DIR.parent.parent


def normalize_platform(platform: Optional[str] = None) -> str:
    value = platform or sys.platform
    if value.startswith("win"):
        return "win32"
    if value == "darwin":
        return "darwin"
    return "linux"


def get_playwright_browser_dir(
    *,
    environ: Optional[Mapping[str, str]] = None,
    default_dir: Optional[Path] = None,
) -> Path:
    env = os.environ if environ is None else environ
    configured = str(env.get("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    return Path(configured).expanduser() if configured else (default_dir or DEFAULT_PLAYWRIGHT_BROWSER_DIR)


def configure_playwright_browser_path(
    *,
    environ: Optional[MutableMapping[str, str]] = None,
    browser_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Point Playwright at packaged browsers when that directory is present."""

    env = os.environ if environ is None else environ
    resolved_dir = browser_dir or get_playwright_browser_dir(environ=env)
    if not resolved_dir.is_dir():
        return None
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(resolved_dir)
    return resolved_dir


def get_playwright_temp_dir(
    *,
    runtime_base_dir: Path,
    environ: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    linux_temp_dir: Path = Path("/tmp"),
) -> Path:
    """Resolve and create one writable Chromium temp directory per runtime.

    Linux server containers must use the system temporary directory.  Pointing
    Chromium at an application bind mount can make its sandboxed renderer
    unable to create shared-memory files and results in a misleading
    ``Target crashed`` error before a login QR is rendered.  Installed desktop
    apps keep temporary data in their per-user runtime directory instead of a
    read-only application bundle.
    """

    env = os.environ if environ is None else environ
    target_platform = normalize_platform(platform)
    configured = str(env.get("KB_PLAYWRIGHT_TEMP_DIR") or "").strip()
    if configured:
        temp_dir = Path(configured).expanduser()
    elif target_platform == "linux":
        temp_dir = Path(linux_temp_dir)
    else:
        temp_dir = Path(runtime_base_dir) / "temp_gradio" / "playwright"

    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir


def build_playwright_process_env(
    *,
    runtime_base_dir: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    overrides: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    linux_temp_dir: Path = Path("/tmp"),
) -> dict[str, str]:
    """Build Chromium's environment without mutating the Python process."""

    process_env = dict(os.environ if environ is None else environ)
    if overrides:
        process_env.update({str(key): str(value) for key, value in overrides.items()})
    resolved_runtime = runtime_base_dir or get_runtime_base_dir(environ=process_env)
    temp_dir = get_playwright_temp_dir(
        runtime_base_dir=resolved_runtime,
        environ=process_env,
        platform=platform,
        linux_temp_dir=linux_temp_dir,
    )
    for variable in ("TMPDIR", "TEMP", "TMP"):
        process_env[variable] = str(temp_dir)
    return process_env


def _merge_dev_shm_launch_option(
    options: dict,
    *,
    platform: str,
    dev_shm_dir: Path,
    min_free_bytes: int = MIN_DEV_SHM_FREE_BYTES,
) -> None:
    if platform != "linux" or not dev_shm_dir.is_dir() or not os.access(dev_shm_dir, os.W_OK):
        return
    try:
        if shutil.disk_usage(dev_shm_dir).free < max(int(min_free_bytes), 0):
            return
    except OSError:
        return
    current = options.get("ignore_default_args")
    switch = "--disable-dev-shm-usage"
    if current is True:
        return
    ignored = list(current or [])
    if switch not in ignored:
        ignored.append(switch)
    options["ignore_default_args"] = ignored


def resolve_social_upload_resource(
    *relative_parts: str,
    environ: Optional[Mapping[str, str]] = None,
    module_dir: Optional[Path] = None,
    frozen_root: Optional[Path] = None,
) -> Path:
    """Locate a non-Python resource in source and packaged desktop runtimes.

    The one-file publishing helper extracts Python modules under ``_MEIPASS``,
    while Electron supplies the complete ``social_upload`` resource tree under
    ``Contents/Resources/backend/libs``.  ``KB_DESKTOP_BACKEND_LIBS`` is the
    authoritative packaged location and therefore wins when present.
    """

    if not relative_parts or any(not str(part).strip() for part in relative_parts):
        raise ValueError("A non-empty social_upload resource path is required.")

    env = os.environ if environ is None else environ
    candidates: list[Path] = []
    desktop_backend_libs = str(env.get("KB_DESKTOP_BACKEND_LIBS") or "").strip()
    if desktop_backend_libs:
        candidates.append(Path(desktop_backend_libs).expanduser() / "social_upload")

    candidates.append(module_dir or SOCIAL_UPLOAD_DIR)

    active_frozen_root = frozen_root
    if active_frozen_root is None:
        raw_frozen_root = getattr(sys, "_MEIPASS", None)
        active_frozen_root = Path(raw_frozen_root) if raw_frozen_root else None
    if active_frozen_root is not None:
        candidates.append(Path(active_frozen_root) / "social_upload")

    checked: list[str] = []
    for root in candidates:
        candidate = root.joinpath(*relative_parts)
        checked.append(str(candidate))
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Required social_upload resource is missing: "
        + "/".join(relative_parts)
        + "; checked "
        + ", ".join(checked)
    )


def is_browser_executable(path: Path, *, platform: Optional[str] = None) -> bool:
    """Return whether *path* is a runnable browser for the requested OS."""

    target_platform = normalize_platform(platform)
    candidate = Path(path)
    if not candidate.is_file():
        return False
    if target_platform == "darwin":
        # A stale Windows path was the original macOS launch failure.
        if candidate.suffix.lower() == ".exe":
            return False
        return os.access(candidate, os.X_OK)
    if target_platform == "win32":
        return candidate.suffix.lower() == ".exe"
    return candidate.suffix.lower() != ".exe" and os.access(candidate, os.X_OK)


def _first_executable(paths: Iterable[Path], *, platform: str) -> Optional[Path]:
    for path in paths:
        candidate = Path(path)
        if is_browser_executable(candidate, platform=platform):
            return candidate
    return None


def playwright_chromium_candidates(browser_dir: Path, *, platform: Optional[str] = None) -> list[Path]:
    target_platform = normalize_platform(platform)
    root = Path(browser_dir)
    chromium_dirs = sorted(root.glob("chromium-*"), reverse=True) if root.is_dir() else []
    candidates: list[Path] = []
    for chromium_dir in chromium_dirs:
        if target_platform == "win32":
            candidates.extend(
                [
                    chromium_dir / "chrome-win" / "chrome.exe",
                    chromium_dir / "chrome-win64" / "chrome.exe",
                ]
            )
        elif target_platform == "darwin":
            candidates.extend(
                [
                    chromium_dir / "chrome-mac" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
                    chromium_dir / "chrome-mac" / "Chromium.app" / "Contents" / "MacOS" / "Chrome",
                    chromium_dir / "chrome-mac-arm64" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
                ]
            )
        else:
            candidates.extend(
                [
                    chromium_dir / "chrome-linux" / "chrome",
                    chromium_dir / "chrome-linux" / "chrome-wrapper",
                ]
            )
    return candidates


def codec_browser_candidates(codec_dir: Path, *, platform: Optional[str] = None) -> list[Path]:
    target_platform = normalize_platform(platform)
    root = Path(codec_dir)
    if target_platform == "win32":
        return [root / "chrome.exe"]
    if target_platform == "darwin":
        return [
            root / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
            root / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome",
            root / "chrome-mac" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
        ]
    return [root / "chrome", root / "chrome-wrapper"]


def system_chrome_candidates(
    *,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> list[Path]:
    target_platform = normalize_platform(platform)
    user_home = Path(home) if home is not None else Path.home()
    if target_platform == "darwin":
        return [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            user_home / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome",
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
            user_home / "Applications" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
        ]
    return []


def resolve_browser_executable(
    *,
    explicit_path: Optional[object] = None,
    platform: Optional[str] = None,
    playwright_browser_dir: Optional[Path] = None,
    codec_browser_dir: Optional[Path] = None,
    prefer_playwright: bool = True,
    allow_system_fallback: bool = False,
    system_candidates: Optional[Sequence[Path]] = None,
) -> Optional[Path]:
    """Resolve one valid browser executable without returning stale paths."""

    target_platform = normalize_platform(platform)
    if explicit_path is not None and str(explicit_path).strip():
        explicit = Path(str(explicit_path)).expanduser()
        if is_browser_executable(explicit, platform=target_platform):
            return explicit

    playwright_dir = playwright_browser_dir or get_playwright_browser_dir()
    codec_dir = codec_browser_dir or DEFAULT_CODEC_BROWSER_DIR
    groups = [
        playwright_chromium_candidates(playwright_dir, platform=target_platform),
        codec_browser_candidates(codec_dir, platform=target_platform),
    ]
    if not prefer_playwright:
        groups.reverse()
    for candidates in groups:
        resolved = _first_executable(candidates, platform=target_platform)
        if resolved:
            return resolved

    if allow_system_fallback:
        candidates = list(system_candidates) if system_candidates is not None else system_chrome_candidates(platform=target_platform)
        return _first_executable(candidates, platform=target_platform)
    return None


def get_default_local_browser_path(*, platform: Optional[str] = None) -> Optional[Path]:
    """Compatibility value for legacy callers of ``conf.LOCAL_CHROME_PATH``.

    Windows intentionally keeps its historical path even before the file is
    installed.  macOS returns only an executable discovered by this resolver,
    so it can never inherit the Windows ``chrome.exe`` value.
    """

    target_platform = normalize_platform(platform)
    if target_platform == "win32":
        return DEFAULT_CODEC_BROWSER_DIR / "chrome.exe"
    return resolve_browser_executable(
        platform=target_platform,
        prefer_playwright=True,
        allow_system_fallback=False,
    )


def get_browser_launch_options(
    headless: bool = False,
    *,
    explicit_path: Optional[object] = None,
    prefer_playwright: Optional[bool] = None,
    allow_system_fallback: Optional[bool] = None,
    platform: Optional[str] = None,
    runtime_base_dir: Optional[Path] = None,
    process_environ: Optional[Mapping[str, str]] = None,
    dev_shm_dir: Optional[Path] = None,
    resolve_executable: bool = True,
    **extra_options,
) -> dict:
    """Build Playwright launch options using the shared executable resolver."""

    target_platform = normalize_platform(platform)
    configure_playwright_browser_path()
    if prefer_playwright is None:
        # On Windows, prefer the bundled codec-enabled Chrome across QR login,
        # validation, view-works, and publishing so platforms observe one
        # consistent browser kernel/version instead of a Chrome 120 -> 141 jump.
        prefer_playwright = target_platform != "win32"
    if allow_system_fallback is None:
        allow_system_fallback = target_platform == "darwin"
    executable = None
    if resolve_executable:
        executable = resolve_browser_executable(
            explicit_path=explicit_path,
            platform=target_platform,
            prefer_playwright=prefer_playwright,
            allow_system_fallback=allow_system_fallback,
        )
    caller_env = extra_options.pop("env", None)
    effective_headless = headless
    if (
        headless
        and executable is not None
        and target_platform == "win32"
        and "chromium-with-codecs" in str(executable).lower()
    ):
        # Chrome 132+ removed --headless=old (used by Playwright 1.4x when
        # headless=True). Passing headless=False with --headless=new runs the
        # modern headless mode invisibly with zero window flash.
        effective_headless = False
        caller_args = list(extra_options.get("args") or [])
        if not any(str(arg).startswith("--headless") for arg in caller_args):
            caller_args.insert(0, "--headless=new")
        extra_options["args"] = caller_args

    options = {"headless": effective_headless, **extra_options}
    options["env"] = build_playwright_process_env(
        runtime_base_dir=runtime_base_dir,
        environ=process_environ,
        overrides=caller_env,
        platform=target_platform,
    )
    _merge_dev_shm_launch_option(
        options,
        platform=target_platform,
        dev_shm_dir=Path("/dev/shm") if dev_shm_dir is None else Path(dev_shm_dir),
    )
    if executable:
        options["executable_path"] = str(executable)
    return options
