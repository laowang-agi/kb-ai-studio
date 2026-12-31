"""Public read-only HTTP routes for desktop client installers and updater manifests.

When deployed behind Nginx (e.g. ``config/nginx/kb-ai-10443.conf``), Nginx serves
``/downloads/desktop/...`` directly from ``public-downloads/desktop``.  In
single-container Docker, cloud GPU port-mapped containers, or zero-Docker
in-place deployments where FastAPI serves HTTP directly without Nginx, this
router provides identical path-confined ``GET`` / ``HEAD`` / ``Range`` behavior
strictly from the public desktop directory (never touching private user files).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.services.release_service import (
    _desktop_release_root,
    get_latest_desktop_release,
)


router = APIRouter(tags=["desktop-downloads"])

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_WINDOWS_UPDATE_ALLOWED_SUFFIXES = (
    ".exe",
    ".exe.blockmap",
    ".yml",
    ".yml.candidate",
)
_MACOS_ALLOWED_SUFFIXES = (
    ".dmg",
    ".zip",
)


def _is_within_root(candidate: Path, root: Path) -> bool:
    abs_root = Path(os.path.abspath(str(root.resolve())))
    lexical = Path(os.path.abspath(str(candidate)))
    try:
        lexical.relative_to(abs_root)
    except ValueError:
        return False
    try:
        resolved = lexical.resolve()
    except OSError:
        return False
    try:
        resolved.relative_to(abs_root)
        return True
    except ValueError:
        xgc_pool = Path("/.xgcos/.links")
        if lexical.is_symlink() and xgc_pool.is_dir():
            try:
                resolved.relative_to(xgc_pool.resolve())
                return True
            except ValueError:
                return False
        return False


def _public_desktop_root() -> Path:
    configured = os.getenv("APP_DESKTOP_PUBLIC_ROOT", "").strip()
    if configured:
        return Path(configured).resolve()
    runtime_dir = os.getenv("KB_RUNTIME_DIR", "").strip()
    if runtime_dir:
        candidate = Path(runtime_dir) / "public-downloads" / "desktop"
        if candidate.is_dir():
            return candidate.resolve()
    win_update_root = _desktop_release_root("windows", "x64")
    if win_update_root.name == "update":
        return win_update_root.parent.resolve()
    return win_update_root.resolve()


def _validate_single_filename(filename: str, allowed_suffixes: tuple[str, ...]) -> str:
    value = str(filename or "").strip()
    if (
        not value
        or "/" in value
        or "\\" in value
        or ".." in value
        or not _SAFE_FILENAME_RE.fullmatch(value)
    ):
        raise HTTPException(status_code=404, detail="Not found")
    lower = value.lower()
    if not any(lower.endswith(suffix) for suffix in allowed_suffixes):
        raise HTTPException(status_code=404, detail="Not found")
    return value


def _resolve_confined_file(root: Path, filename: str) -> Path:
    resolved_root = root.resolve()
    lexical_target = resolved_root / filename
    if not _is_within_root(lexical_target, resolved_root) or not lexical_target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return lexical_target.resolve()


@router.api_route(
    "/downloads/desktop/windows/latest",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
def download_windows_latest_installer():
    public_root = _public_desktop_root()
    alias_file = public_root / "KB-AI-Desktop-Setup-latest.exe"
    target: Path | None = None
    if alias_file.is_file() and _is_within_root(alias_file, public_root):
        target = alias_file.resolve()
    else:
        latest = get_latest_desktop_release(
            channel="stable", platform="windows", architecture="x64"
        )
        raw_installer = str((latest or {}).get("installer_path") or "").strip()
        if raw_installer:
            win_root = _desktop_release_root("windows", "x64")
            candidate = Path(raw_installer)
            if candidate.is_file() and _is_within_root(candidate, win_root):
                target = candidate.resolve()
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        target,
        media_type="application/vnd.microsoft.portable-executable",
        filename="KB-AI-Desktop-Setup.exe",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.api_route(
    "/downloads/desktop/windows/latest.json",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
def download_windows_latest_manifest_json():
    target = _resolve_confined_file(_public_desktop_root(), "latest.json")
    return FileResponse(
        target,
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.api_route(
    "/downloads/desktop/windows/update/{filename}",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
def download_windows_update_artifact(filename: str):
    safe_name = _validate_single_filename(filename, _WINDOWS_UPDATE_ALLOWED_SUFFIXES)
    win_root = _desktop_release_root("windows", "x64")
    target = _resolve_confined_file(win_root, safe_name)
    lower = safe_name.lower()

    if lower.endswith(".yml") or lower.endswith(".yml.candidate"):
        return FileResponse(
            target,
            media_type="application/yaml",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    if lower.endswith(".exe"):
        return FileResponse(
            target,
            media_type="application/vnd.microsoft.portable-executable",
            filename=safe_name,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    return FileResponse(
        target,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.api_route(
    "/downloads/desktop/macos/arm64/{filename}",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
def download_macos_arm64_artifact(filename: str):
    safe_name = _validate_single_filename(filename, _MACOS_ALLOWED_SUFFIXES)
    mac_root = _desktop_release_root("macos", "arm64")
    target = _resolve_confined_file(mac_root, safe_name)
    media_type = (
        "application/x-apple-diskimage"
        if safe_name.lower().endswith(".dmg")
        else "application/octet-stream"
    )
    return FileResponse(
        target,
        media_type=media_type,
        filename=safe_name,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
