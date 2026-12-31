#!/usr/bin/env python3
"""Zero-dependency multi-mirror model & desktop bundle auto-downloader for KB-AI Studio.

Automatically speed-tests domestic ModelScope (阿里魔搭社区) and global Hugging Face
(plus HF-Mirror fallback), downloads missing model weights / commercial fonts /
optional desktop installers with HTTP Range resume, SHA-256 verification, and
automatic mirror failover using only the Python 3 standard library.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import posixpath
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence


DEFAULT_MODELSCOPE_REPO = "laowangAGI/kb-ai-studio"
DEFAULT_HF_REPO = "laowang-agi/kb-ai-studio"
SKIP_EXACT_PATHS = frozenset(
    {
        ".gitattributes",
        ".gitignore",
        ".ms_upload_cache",
        "README.md",
        "LICENSE",
        "NOTICE",
        "THIRD_PARTY_LICENSES.md",
        "configuration.json",
    }
)
SKIP_PREFIXES = ("docs/", ".git/", ".cache/", ".huggingface/")
CHUNK_SIZE = 1024 * 1024  # 1 MiB


@dataclass(frozen=True)
class RemoteFileEntry:
    path: str
    size: int
    sha256: str = ""


@dataclass(frozen=True)
class MirrorSource:
    name: str
    kind: str  # "modelscope" | "huggingface"
    base_url: str
    repo_id: str
    revision: str = "main"
    token: str = ""


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Support HTTP 308 redirects and strip Authorization on cross-host CDN redirects."""

    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_307

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        orig_host = urllib.parse.urlsplit(req.full_url).netloc.lower()
        new_host = urllib.parse.urlsplit(newurl).netloc.lower()
        if orig_host != new_host:
            redirected.headers.pop("Authorization", None)
            redirected.unredirected_hdrs.pop("Authorization", None)
        return redirected


def build_url_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(SafeRedirectHandler())


def is_safe_relative_repo_path(raw_path: str) -> bool:
    if not raw_path or "\\" in raw_path or raw_path.startswith("/"):
        return False
    normalized = posixpath.normpath(raw_path)
    if normalized in ("", ".") or normalized.startswith("../") or normalized == "..":
        return False
    parts = normalized.split("/")
    return all(part and part not in (".", "..") for part in parts)


def should_include_repo_file(rel_path: str, *, include_desktop: bool) -> bool:
    if not is_safe_relative_repo_path(rel_path):
        return False
    normalized = posixpath.normpath(rel_path)
    if normalized in SKIP_EXACT_PATHS:
        return False
    if any(normalized.startswith(prefix) for prefix in SKIP_PREFIXES):
        return False
    if not include_desktop and (normalized == "desktop" or normalized.startswith("desktop/")):
        return False
    return True


def parse_modelscope_files(payload: dict, *, include_desktop: bool) -> list[RemoteFileEntry]:
    if int(payload.get("Code") or 0) != 200:
        raise ValueError(f"ModelScope returned non-200 Code: {payload.get('Code')}")
    raw_files = (payload.get("Data") or {}).get("Files") or []
    entries: list[RemoteFileEntry] = []
    for item in raw_files:
        if str(item.get("Type") or "").lower() not in ("blob", "file"):
            continue
        rel_path = str(item.get("Path") or "").strip()
        if not should_include_repo_file(rel_path, include_desktop=include_desktop):
            continue
        size = int(item.get("Size") or 0)
        sha256 = str(item.get("Sha256") or "").strip().lower()
        if len(sha256) != 64:
            sha256 = ""
        entries.append(RemoteFileEntry(path=posixpath.normpath(rel_path), size=size, sha256=sha256))
    return sorted(entries, key=lambda item: item.path)


def parse_huggingface_files(payload: list, *, include_desktop: bool) -> list[RemoteFileEntry]:
    if not isinstance(payload, list):
        raise ValueError("Hugging Face tree response must be a JSON list")
    entries: list[RemoteFileEntry] = []
    for item in payload:
        if not isinstance(item, dict) or str(item.get("type") or "").lower() != "file":
            continue
        rel_path = str(item.get("path") or "").strip()
        if not should_include_repo_file(rel_path, include_desktop=include_desktop):
            continue
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else None
        size = int((lfs.get("size") if lfs else None) or item.get("size") or 0)
        sha256 = str((lfs.get("oid") if lfs else "") or "").strip().lower()
        if len(sha256) != 64:
            sha256 = ""
        entries.append(RemoteFileEntry(path=posixpath.normpath(rel_path), size=size, sha256=sha256))
    return sorted(entries, key=lambda item: item.path)


def build_list_url(source: MirrorSource) -> str:
    base = source.base_url.rstrip("/")
    if source.kind == "modelscope":
        rev = urllib.parse.quote(source.revision, safe="")
        return f"{base}/api/v1/models/{source.repo_id}/repo/files?Revision={rev}&Recursive=True"
    rev = urllib.parse.quote(source.revision, safe="")
    return f"{base}/api/models/{source.repo_id}/tree/{rev}?recursive=true"


def build_file_download_url(source: MirrorSource, rel_path: str) -> str:
    base = source.base_url.rstrip("/")
    if source.kind == "modelscope":
        rev = urllib.parse.quote(source.revision, safe="")
        encoded_file = urllib.parse.quote(rel_path, safe="")
        return f"{base}/api/v1/models/{source.repo_id}/repo?Revision={rev}&FilePath={encoded_file}"
    rev = urllib.parse.quote(source.revision, safe="")
    quoted_path = "/".join(urllib.parse.quote(part, safe="") for part in rel_path.split("/"))
    return f"{base}/{source.repo_id}/resolve/{rev}/{quoted_path}"


def _auth_headers(source: MirrorSource) -> dict[str, str]:
    headers = {"User-Agent": "kb-ai-studio-downloader/1.0"}
    if source.token:
        headers["Authorization"] = f"Bearer {source.token}"
    return headers


def fetch_source_manifest(
    source: MirrorSource,
    *,
    include_desktop: bool,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = 12.0,
) -> tuple[float, list[RemoteFileEntry]]:
    active_opener = opener or build_url_opener()
    t0 = time.monotonic()
    req = urllib.request.Request(build_list_url(source), headers=_auth_headers(source))
    with active_opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    elapsed = time.monotonic() - t0
    data = json.loads(raw)
    if source.kind == "modelscope":
        entries = parse_modelscope_files(data, include_desktop=include_desktop)
    else:
        entries = parse_huggingface_files(data, include_desktop=include_desktop)
    paths = {entry.path for entry in entries}
    if "core/dlp.onnx" not in paths:
        raise RuntimeError(f"{source.name} 仓库尚未包含完整核心模型 (缺少 core/dlp.onnx)")
    return elapsed, entries


def default_mirror_sources() -> list[MirrorSource]:
    ms_repo = (os.environ.get("KB_MODELSCOPE_REPO") or DEFAULT_MODELSCOPE_REPO).strip()
    ms_endpoint = (os.environ.get("KB_MODELSCOPE_ENDPOINT") or "https://www.modelscope.cn").strip()
    ms_token = (os.environ.get("KB_MODELSCOPE_TOKEN") or os.environ.get("MODELSCOPE_API_TOKEN") or "").strip()

    hf_repo = (os.environ.get("KB_HF_REPO") or DEFAULT_HF_REPO).strip()
    hf_token = (os.environ.get("KB_HF_TOKEN") or os.environ.get("HF_TOKEN") or "").strip()
    hf_mirror = (os.environ.get("KB_HF_MIRROR_ENDPOINT") or "https://hf-mirror.com").strip()

    preferred = (os.environ.get("KB_MODEL_SOURCE") or "auto").strip().lower()
    sources = [
        MirrorSource(
            name=f"阿里魔搭 ModelScope ({ms_repo})",
            kind="modelscope",
            base_url=ms_endpoint,
            repo_id=ms_repo,
            revision="master",
            token=ms_token,
        ),
        MirrorSource(
            name=f"Hugging Face 官方 ({hf_repo})",
            kind="huggingface",
            base_url="https://huggingface.co",
            repo_id=hf_repo,
            revision="main",
            token=hf_token,
        ),
        MirrorSource(
            name=f"HF-Mirror 国内加速 ({hf_repo})",
            kind="huggingface",
            base_url=hf_mirror,
            repo_id=hf_repo,
            revision="main",
            token=hf_token,
        ),
    ]
    if preferred == "modelscope":
        return [s for s in sources if s.kind == "modelscope"]
    if preferred in ("huggingface", "hf"):
        return [s for s in sources if s.base_url == "https://huggingface.co"]
    if preferred in ("hf-mirror", "mirror"):
        return [s for s in sources if s.base_url == hf_mirror]
    return sources


def select_ranked_sources(
    candidates: Sequence[MirrorSource],
    *,
    include_desktop: bool,
    opener: urllib.request.OpenerDirector | None = None,
) -> tuple[list[MirrorSource], list[RemoteFileEntry]]:
    active_opener = opener or build_url_opener()
    valid: list[tuple[float, float, MirrorSource, list[RemoteFileEntry]]] = []
    errors: list[str] = []

    for src in candidates:
        try:
            latency, entries = fetch_source_manifest(src, include_desktop=include_desktop, opener=active_opener)
            # Slight preference for ModelScope when domestic latency is comparable (<0.6s)
            score = latency * (0.75 if src.kind == "modelscope" else 1.0)
            valid.append((score, latency, src, entries))
            print(f"[测速] {src.name}: 可用 ({latency * 1000:.0f} ms, 共 {len(entries)} 个文件)", flush=True)
        except Exception as exc:
            errors.append(f"{src.name}: {exc}")

    if not valid:
        detail = " | ".join(errors) if errors else "未配置任何可用模型源"
        raise RuntimeError(f"无法连接国内外模型仓库 ({detail})")

    valid.sort(key=lambda item: item[0])
    ranked_sources = [item[2] for item in valid]
    primary_entries = valid[0][3]
    print(f"[选源] 已自动选用最快大宽带源: {ranked_sources[0].name}", flush=True)
    return ranked_sources, primary_entries


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _response_supports_resume(status: int, content_range: str | None, offset: int) -> bool:
    if offset <= 0:
        return False
    if content_range and content_range.strip().lower().startswith(f"bytes {offset}-"):
        return True
    return status == 206


def download_single_file(
    entry: RemoteFileEntry,
    target_dir: Path,
    sources: Sequence[MirrorSource],
    *,
    opener: urllib.request.OpenerDirector | None = None,
    on_bytes: Callable[[int, str], None] | None = None,
    max_attempts_per_source: int = 3,
    timeout: float = 60.0,
) -> None:
    active_opener = opener or build_url_opener()
    dest = (target_dir / entry.path).resolve()
    target_root = target_dir.resolve()
    if target_root not in dest.parents:
        raise RuntimeError(f"Unsafe destination path rejected: {entry.path}")

    if dest.is_file() and (entry.size <= 0 or dest.stat().st_size == entry.size):
        if on_bytes and entry.size > 0:
            on_bytes(entry.size, entry.path)
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.parent / f".{dest.name}.kbpart"
    last_error: Exception | None = None

    for source in sources:
        url = build_file_download_url(source, entry.path)
        for attempt in range(1, max_attempts_per_source + 1):
            reported_in_attempt = 0
            existing_offset = part_path.stat().st_size if part_path.is_file() else 0
            if entry.size > 0 and existing_offset > entry.size:
                part_path.unlink(missing_ok=True)
                existing_offset = 0

            headers = _auth_headers(source)
            if existing_offset > 0:
                headers["Range"] = f"bytes={existing_offset}-"

            try:
                req = urllib.request.Request(url, headers=headers)
                with active_opener.open(req, timeout=timeout) as resp:
                    resumed = _response_supports_resume(
                        getattr(resp, "status", 200),
                        resp.headers.get("Content-Range"),
                        existing_offset,
                    )
                    mode = "ab" if resumed else "wb"
                    if resumed and on_bytes and existing_offset > 0:
                        on_bytes(existing_offset, entry.path)
                        reported_in_attempt += existing_offset
                    elif not resumed:
                        existing_offset = 0

                    with part_path.open(mode) as out_f:
                        while True:
                            chunk = resp.read(CHUNK_SIZE)
                            if not chunk:
                                break
                            out_f.write(chunk)
                            if on_bytes:
                                on_bytes(len(chunk), entry.path)
                                reported_in_attempt += len(chunk)

                final_size = part_path.stat().st_size
                if entry.size > 0 and final_size != entry.size:
                    raise IOError(f"文件大小不匹配 ({entry.path}: 期望 {entry.size}, 实际 {final_size})")
                if entry.sha256:
                    actual_sha = compute_sha256(part_path)
                    if actual_sha != entry.sha256:
                        part_path.unlink(missing_ok=True)
                        raise IOError(f"SHA256 校验未通过 ({entry.path}: 期望 {entry.sha256}, 实际 {actual_sha})")

                os.replace(part_path, dest)
                return
            except Exception as exc:
                last_error = exc
                if on_bytes and reported_in_attempt > 0:
                    on_bytes(-reported_in_attempt, entry.path)
                if attempt < max_attempts_per_source:
                    time.sleep(min(2 * attempt, 6))

    raise RuntimeError(f"下载失败 {entry.path}: {last_error}")


def has_local_desktop_packages(models_dir: Path) -> bool:
    win_ok = any((models_dir / "desktop" / "update").glob("KB-AI-Desktop-Setup-*.exe"))
    mac_ok = any((models_dir / "desktop" / "macos" / "arm64").glob("KB-AI-Desktop-*-mac-arm64.dmg"))
    return win_ok and mac_ok


def check_local_ready(models_dir: Path, *, require_desktop: bool) -> bool:
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root / "scripts"))
    sys.path.insert(0, str(project_root / "backend"))
    from preflight_check import CORE_MODEL_CANDIDATES, CONTENT_SAFETY_HUB  # noqa: E402
    from app.content_safety_models import CONTENT_SAFETY_MODEL_SPECS, missing_snapshot_files  # noqa: E402

    for _label, candidates in CORE_MODEL_CANDIDATES:
        rel = candidates[0]
        sub = rel[len("models/") :] if rel.startswith("models/") else rel
        target = models_dir / sub
        if rel == CONTENT_SAFETY_HUB:
            if any(missing_snapshot_files(target, spec) for spec in CONTENT_SAFETY_MODEL_SPECS):
                return False
            continue
        if target.suffix:
            if not target.is_file():
                return False
        else:
            if not (target.is_dir() and any(target.iterdir())):
                return False

    if require_desktop and not has_local_desktop_packages(models_dir):
        return False
    return True


def sync_all_models(
    target_dir: Path,
    *,
    include_desktop: bool = True,
    workers: int = 4,
    sources: Sequence[MirrorSource] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
) -> None:
    active_opener = opener or build_url_opener()
    candidate_sources = list(sources) if sources is not None else default_mirror_sources()
    ranked_sources, entries = select_ranked_sources(
        candidate_sources,
        include_desktop=include_desktop,
        opener=active_opener,
    )

    target_dir.mkdir(parents=True, exist_ok=True)
    pending: list[RemoteFileEntry] = []
    already_bytes = 0
    total_bytes = sum(max(item.size, 0) for item in entries)

    for item in entries:
        local_file = target_dir / item.path
        if local_file.is_file() and (item.size <= 0 or local_file.stat().st_size == item.size):
            already_bytes += max(item.size, 0)
        else:
            pending.append(item)

    if not pending:
        print(f"[就绪] 模型与资源文件已全部完整存在 ({total_bytes / (1024 ** 3):.2f} GiB)，无需重复下载。", flush=True)
        return

    need_gib = (total_bytes - already_bytes) / (1024 ** 3)
    free_gib = os.statvfs(target_dir).f_bavail * os.statvfs(target_dir).f_frsize / (1024 ** 3) if hasattr(os, "statvfs") else 999.0
    if free_gib < need_gib + 2.0:
        raise RuntimeError(
            f"磁盘剩余空间不足: 还需下载 {need_gib:.1f} GiB，但 {target_dir} 所在分区仅剩 {free_gib:.1f} GiB"
        )

    print(
        f"[拉取] 共需补齐 {len(pending)} 个文件 ({need_gib:.2f} GiB)，启用 {workers} 线程断点续传...",
        flush=True,
    )

    lock = threading.Lock()
    downloaded_bytes = already_bytes
    start_ts = time.monotonic()
    start_base = already_bytes
    last_print_ts = 0.0

    def on_bytes(delta: int, current_path: str) -> None:
        nonlocal downloaded_bytes, last_print_ts
        with lock:
            downloaded_bytes = max(start_base, downloaded_bytes + delta)
            now = time.monotonic()
            if now - last_print_ts >= 1.5 or downloaded_bytes >= total_bytes:
                elapsed = max(now - start_ts, 0.001)
                speed_mbs = max(downloaded_bytes - start_base, 0) / (1024 ** 2) / elapsed
                pct = (downloaded_bytes / total_bytes * 100.0) if total_bytes > 0 else 100.0
                print(
                    f"[进度] {downloaded_bytes / (1024 ** 3):.2f} / {total_bytes / (1024 ** 3):.2f} GiB "
                    f"({pct:.1f}%) · {speed_mbs:.1f} MB/s · {current_path}",
                    flush=True,
                )
                last_print_ts = now

    # Download larger files first so worker threads stay evenly saturated
    ordered_pending = sorted(pending, key=lambda item: item.size, reverse=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [
            pool.submit(
                download_single_file,
                entry,
                target_dir,
                ranked_sources,
                opener=active_opener,
                on_bytes=on_bytes,
            )
            for entry in ordered_pending
        ]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()

    total_dt = max(time.monotonic() - start_ts, 0.01)
    avg_mbs = max(total_bytes - start_base, 0) / (1024 ** 2) / total_dt
    print(
        f"[完成] 全部模型与资源拉取校验完毕！总计 {total_bytes / (1024 ** 3):.2f} GiB (平均速度 {avg_mbs:.1f} MB/s)",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="KB-AI Studio zero-manual-download model & desktop syncer")
    parser.add_argument("--target-dir", default="./models", help="Target models directory (default: ./models)")
    parser.add_argument(
        "--skip-desktop",
        action="store_true",
        help="Skip downloading desktop/ installers (used when prebuilt Docker image already bundles them)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Exit 0 if required local models (and desktop if not --skip-desktop) are present, else exit 1",
    )
    parser.add_argument("--workers", type=int, default=int(os.environ.get("KB_DOWNLOAD_WORKERS") or "4"))
    args = parser.parse_args()

    target_dir = Path(args.target_dir).expanduser().resolve()
    include_desktop = not args.skip_desktop

    if args.check_only:
        sys.exit(0 if check_local_ready(target_dir, require_desktop=False) else 1)

    try:
        sync_all_models(target_dir, include_desktop=include_desktop, workers=args.workers)
    except KeyboardInterrupt:
        print("\n[中断] 已暂停下载；下次运行 ./start_server.sh 将自动从断点继续。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"[KB-AI] 自动拉取模型未成功: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
