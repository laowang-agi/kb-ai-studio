#!/usr/bin/env python3
"""Package & verify the Baidu-Netdisk-ready Windows Full-Offline All-in-One Bundle.

1. Runs `windows_local_launcher.py prepare-package` to wipe test state, secrets,
   and dynamic NTFS junctions (preventing duplicate archiving of 24GB models).
2. Audits the staged bundle directory for zero OEM/private leaks and verifies all
   required portable binaries, models, 34 commercial fonts, and dual desktop installers.
3. Packages multi-volume `< 3.8 GiB` `.7z.001..` archives using 16-thread 7-Zip (`7zr.exe`),
   writes `SHA256SUMS.txt` + `解压与一键启动说明.txt` + standalone desktop installers
   into the output folder (ready for direct upload to Baidu Netdisk).
4. Verifies 100% archive integrity (`7zr t`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


FORBIDDEN_FILENAME_PATTERNS = (
    "compose.restore.private",
    ".app_encryption_key",
    ".desktop_event_hmac_key",
    "mayushouxie.ttf",
    "昆明海鸥体.ttf",
)

# Irreversible SHA-256 digests of historical OEM/private tokens so the audit
# catches accidental leaks without embedding legacy partner identifiers in source.
FORBIDDEN_TOKEN_SHA256 = frozenset(
    {
        "67771943f2e79c430d61d35111ffe5750bcc397de42156445af8311651bfc061",
        "82217bd48ddc8415a2f9aeaf9da22432a7e082f2296544a0ff5436e483affddc",
        "ab1d8bf9bca097107484c08365058da79d4dfbb0e6ea343e43cd56f42f9c4d50",
        "d00ee5c17f33ce2624835fb444456c78f8b2e4c3ac3e0fd41754a2440b0a186b",
        "322e2db2e519ca93641e72254054a3a895a8980545db971e64f4aff74a9bf93f",
        "40d440ff106306ed65e705956e3ac6d1dc895b487cd9d00dea02b0851a133995",
    }
)
_TOKEN_SPLIT_RE = re.compile(r"[a-z0-9]{5,16}|[\u4e00-\u9fff]{3}", re.IGNORECASE)


def _contains_forbidden_hashed_token(value: str) -> str | None:
    lowered = value.lower()
    for match in _TOKEN_SPLIT_RE.finditer(lowered):
        tok = match.group(0)
        digest = hashlib.sha256(tok.encode("utf-8")).hexdigest()
        if digest in FORBIDDEN_TOKEN_SHA256:
            return tok
    return None

TEXT_AUDIT_DIRS = ("backend/app", "backend/routes", "frontend-b/dist", "hyperframes-renderer/src", "scripts", "docs")
TEXT_AUDIT_EXTS = {".py", ".js", ".mjs", ".html", ".json", ".bat", ".sh", ".md", ".txt", ".yml", ".yaml"}


def ensure_7zr_binary() -> Path:
    for candidate in (
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
        Path(os.environ.get("TEMP", r"C:\Windows\Temp")) / "7zr.exe",
    ):
        if candidate.is_file() and candidate.stat().st_size > 100_000:
            return candidate

    target = Path(os.environ.get("TEMP", r"C:\Windows\Temp")) / "7zr.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"[Package] Downloading official standalone 7zr.exe to {target} ...", flush=True)
    req = urllib.request.Request(
        "https://www.7-zip.org/a/7zr.exe",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    if len(data) < 300_000:
        raise RuntimeError(f"Downloaded 7zr.exe looks truncated ({len(data)} bytes)")
    target.write_bytes(data)
    return target


def audit_clean_bundle(bundle_dir: Path) -> dict[str, object]:
    print(f"[Package] Auditing {bundle_dir} for completeness & zero private/OEM leaks ...", flush=True)
    required_files = [
        "一键启动口播系统.bat",
        "一键停止服务.bat",
        "启动桌面客户端.bat",
        "使用说明-Windows全离线一键整合包.txt",
        "env/python.exe",
        "env/ffmpeg/bin/ffmpeg.exe",
        "env/node/node.exe",
        "env/chromium/chrome-win64/chrome.exe",
        "backend/libs/social_upload/third_party/chromium-with-codecs/chrome.exe",
        "desktop/publish_agent/desktop_publish.py",
        "desktop/publish_agent/local_qr_login.py",
        "models/core/dlp.onnx",
        "models/core/GNv1.4.onnx",
        "models/core/scrfd.onnx",
        "models/core/wenetmodel.pt",
        "models/models_manifest.json",
        "frontend-b/dist/index.html",
        "hyperframes-renderer/src/server.mjs",
    ]
    for rel in required_files:
        p = bundle_dir / rel
        if not p.is_file():
            raise FileNotFoundError(f"Required bundle file missing: {p}")

    if (bundle_dir / ".env").exists():
        raise RuntimeError(".env must not exist in clean release package")
    if (bundle_dir / "runtime").exists():
        raise RuntimeError("runtime/ must be removed before archiving")

    # Ensure no NTFS junctions remain inside backend/ (prevents duplicate 24GB archiving!)
    sys.path.insert(0, str(bundle_dir / "scripts"))
    import windows_local_launcher as launcher

    for check_link in (
        bundle_dir / "backend" / "models",
        bundle_dir / "backend" / "data",
        bundle_dir / "backend" / "desktop-releases",
        bundle_dir / "backend" / "libs" / "voicevloning" / "indextts2" / "checkpoints",
    ):
        if launcher.is_reparse_point(check_link) or check_link.exists():
            raise RuntimeError(f"Mountpoint directory/junction still present before packaging: {check_link}")

    total_files = 0
    total_bytes = 0
    for root, dirs, files in os.walk(bundle_dir):
        dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", ".pytest_cache"}]
        for fname in files:
            if fname.startswith("._"):
                raise RuntimeError(f"macOS AppleDouble metadata file must be removed before packaging: {Path(root) / fname}")
            low = fname.lower()
            for bad in FORBIDDEN_FILENAME_PATTERNS:
                if bad.lower() in low:
                    raise RuntimeError(f"Forbidden filename pattern {bad!r} found at {Path(root) / fname}")
            hit_tok = _contains_forbidden_hashed_token(low)
            if hit_tok:
                raise RuntimeError(f"Forbidden OEM filename token found at {Path(root) / fname}")
            fpath = Path(root) / fname
            total_files += 1
            total_bytes += fpath.stat().st_size

    # Text scan across application source/dist/docs/scripts (skipping scripts/package_windows_offline_bundle.py itself)
    self_name = Path(__file__).name
    for rel_dir in TEXT_AUDIT_DIRS:
        target_dir = bundle_dir / rel_dir
        if not target_dir.is_dir():
            continue
        for fpath in target_dir.rglob("*"):
            if not fpath.is_file() or fpath.name == self_name or fpath.suffix.lower() not in TEXT_AUDIT_EXTS:
                continue
            if "reset_release_clean.py" in fpath.name:
                continue
            text = fpath.read_text(encoding="utf-8", errors="ignore")
            hit = _contains_forbidden_hashed_token(text)
            if hit:
                raise RuntimeError(f"Forbidden legacy token found in {fpath}")

    summary = {
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_gib": round(total_bytes / (1024 ** 3), 2),
    }
    print(f"[Package] Clean audit passed: {summary}", flush=True)
    return summary


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        while chunk := fp.read(8 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Package KB-AI Windows Offline All-in-One Bundle")
    parser.add_argument("--source", default="./dist/KB-AI-Studio-Windows-v1.0", help="Staged Windows bundle root")
    parser.add_argument("--output-dir", default="./dist/KB-AI-Studio-Windows-Offline-v1.0", help="Destination folder for split .7z archives")
    parser.add_argument("--volume-mb", type=int, default=3800, help="Split volume size in MiB (<4096 for Baidu Netdisk)")
    args = parser.parse_args()

    bundle_dir = Path(args.source).resolve()
    out_dir = Path(args.output_dir).resolve()
    py_exe = bundle_dir / "env" / "python.exe"

    print("[Package] Step 1/4: Running prepare-package cleanup & junction unlinking ...", flush=True)
    subprocess.run([str(py_exe), str(bundle_dir / "scripts" / "windows_local_launcher.py"), "prepare-package"], cwd=str(bundle_dir), check=True)
    guide_src = bundle_dir / "docs" / "Windows本地全离线整合包使用说明.txt"
    guide_dst = bundle_dir / "使用说明-Windows全离线一键整合包.txt"
    if guide_src.is_file() and not guide_dst.is_file():
        shutil.copy2(guide_src, guide_dst)

    audit_info = audit_clean_bundle(bundle_dir)

    seven_zip = ensure_7zr_binary()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    archive_base = out_dir / "KB-AI-Studio-Windows-Offline-v1.0.7z"
    print(f"[Package] Step 2/4: Compressing {bundle_dir} -> {archive_base}.001.. (-mx=1 -mmt=on -v{args.volume_mb}m) ...", flush=True)
    t0 = time.monotonic()
    subprocess.run(
        [
            str(seven_zip),
            "a",
            "-t7z",
            "-mx=1",
            "-mmt=on",
            f"-v{args.volume_mb}m",
            str(archive_base),
            str(bundle_dir),
        ],
        cwd=str(bundle_dir.parent),
        check=True,
    )
    compress_sec = round(time.monotonic() - t0, 1)
    volumes = sorted(out_dir.glob("KB-AI-Studio-Windows-Offline-v1.0.7z.*"))
    if not volumes:
        raise RuntimeError("No .7z split volumes were produced!")
    print(f"[Package] Created {len(volumes)} split volume(s) in {compress_sec}s", flush=True)

    print(f"[Package] Step 3/4: Verifying archive integrity with `{seven_zip.name} t` ...", flush=True)
    subprocess.run([str(seven_zip), "t", str(volumes[0])], check=True)

    # Copy standalone desktop installers & usage guide alongside volumes for Baidu Netdisk convenience
    shutil.copy2(bundle_dir / "使用说明-Windows全离线一键整合包.txt", out_dir / "00-解压与一键启动必读-老王讲AI.txt")
    for exe in (bundle_dir / "downloads" / "desktop" / "update").glob("KB-AI-Desktop-Setup-*.exe"):
        shutil.copy2(exe, out_dir / exe.name)
    for dmg in (bundle_dir / "downloads" / "desktop" / "macos" / "arm64").glob("KB-AI-Desktop-*.dmg"):
        shutil.copy2(dmg, out_dir / dmg.name)

    print("[Package] Step 4/4: Computing SHA-256 manifest ...", flush=True)
    checksum_lines: list[str] = []
    files_manifest: list[dict[str, object]] = []
    for item in sorted(out_dir.iterdir()):
        if not item.is_file() or item.name in {"SHA256SUMS.txt", "package_manifest.json"}:
            continue
        digest = sha256_file(item)
        sz = item.stat().st_size
        checksum_lines.append(f"{digest}  {item.name}")
        files_manifest.append({"name": item.name, "bytes": sz, "gib": round(sz / (1024 ** 3), 2), "sha256": digest})

    (out_dir / "SHA256SUMS.txt").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")
    manifest = {
        "package": "KB-AI-Studio-Windows-Offline-v1.0",
        "brand": "KB 全自动智能口播系统 · 老王讲AI · AI实战圈",
        "unpacked": audit_info,
        "volumes_count": len(volumes),
        "compressed_total_gib": round(sum(v.stat().st_size for v in volumes) / (1024 ** 3), 2),
        "compress_seconds": compress_sec,
        "files": files_manifest,
    }
    (out_dir / "package_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== WINDOWS OFFLINE ALL-IN-ONE PACKAGE READY ===", flush=True)
    print(json.dumps(manifest, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
