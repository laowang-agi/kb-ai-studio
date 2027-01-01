#!/usr/bin/env python3
"""Windows 100% Full-Offline All-in-One Launcher & Watchdog for KB-AI Studio.

Features:
- 100% functional parity with the Cloud Server edition (auth, admin console,
  58 public changelogs, offline dual-model content safety, Step 1-8 studio,
  Step 1-7 batch workflow, dual voice-cloning V2+V3, single/dual camera digital
  human + GFPGAN super-res, 34 commercial caption/cover fonts, desktop download
  center & local portable desktop client).
- Relocation-safe NTFS Junction wiring (zero UAC/Admin requirement, survives
  moving the folder across drives or Chinese/space paths).
- Adaptive GPU concurrency & low-VRAM model lifecycle from GTX 1060 (6GB/8GB)
  through RTX 3060 (12GB) up to RTX 3090/4090/5090 (24GB+).
- Win32 Job Object lifecycle management (closing the console window with [X]
  cleanly terminates all child Python/Node/Chromium processes with zero orphans)
  plus automatic respawn on GPU worker exit-code 75 (VRAM context reset).
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path


PHYSICAL_APP_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = PHYSICAL_APP_ROOT
BACKEND_DIR = APP_ROOT / "backend"
RENDERER_DIR = APP_ROOT / "hyperframes-renderer"
GPU_WORKER_RESTART_EXIT_CODE = 75


def _abspath(path: Path) -> Path:
    """Normalize path WITHOUT resolving NTFS junctions back to non-ASCII physical paths."""
    return Path(os.path.abspath(path))


@dataclass(frozen=True)
class GpuProfile:
    available: bool
    name: str
    count: int
    major: int
    minor: int
    total_mb: int
    free_mb: int
    tier: str  # "ultra_low" (<=10G) | "low" (10-16G) | "high" (>16G)
    low_vram_mode: bool
    eager_release: bool
    gpu_slots: int
    aux_concurrency: int
    renderer_concurrency: int


def _log(msg: str) -> None:
    print(f"[KB-Windows] {msg}", flush=True)


def load_dotenv_into(env: dict[str, str], dotenv_path: Path) -> None:
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        if key:
            env.setdefault(key, val)


def is_reparse_point(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    return bool(file_attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400))


def remove_reparse_point(path: Path) -> None:
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "rmdir", str(path)],
            check=False,
            capture_output=True,
        )
        if is_reparse_point(path):
            path.unlink(missing_ok=True)
    else:
        path.unlink(missing_ok=True)


def _ascii_alias_path_for(physical_root: Path) -> Path:
    norm = os.path.normpath(str(physical_root))
    digest = hashlib.sha1(norm.lower().encode("utf-8")).hexdigest()[:8]
    pub_base = Path(os.environ.get("PUBLIC") or r"C:\Users\Public")
    return _abspath(pub_base / ".kb-ai-runtime" / f"app_{digest}")


def ensure_ascii_runtime_alias(physical_root: Path) -> Path:
    """Create a 0-byte pure-ASCII NTFS junction in C:\\Users\\Public when physical_root has Chinese/deep path.

    Many C++ engines on Windows (sentencepiece, kaldifst, OpenCV) use narrow std::ifstream and fail
    when unpacked inside Chinese folders (e.g. D:\\百度网盘下载\\...). Mapping a short pure-ASCII NTFS
    junction in C:\\Users\\Public\\.kb-ai-runtime\\app_<hash> uses 0 bytes on C: while making every C++
    loader and MAX_PATH check 100% immune to Chinese folder names and deep nesting.
    """
    norm = os.path.normpath(str(physical_root))
    if os.name != "nt" or (norm.isascii() and len(norm) <= 64):
        return _abspath(physical_root)

    candidates = [_ascii_alias_path_for(physical_root)]
    drive = os.path.splitdrive(norm)[0]
    if drive and drive.isascii():
        digest = hashlib.sha1(norm.lower().encode("utf-8")).hexdigest()[:8]
        candidates.append(_abspath(Path(f"{drive}\\.kb-ai-runtime\\app_{digest}")))

    for alias in candidates:
        try:
            ensure_directory_link(physical_root, alias)
            if (alias / "backend").is_dir():
                return _abspath(alias)
        except OSError:
            continue
    return _abspath(physical_root)


def remove_ascii_runtime_alias(physical_root: Path) -> None:
    if os.name != "nt":
        return
    alias = _ascii_alias_path_for(physical_root)
    if is_reparse_point(alias):
        remove_reparse_point(alias)


def ensure_directory_link(src: Path, dst: Path) -> None:
    """Create or refresh an NTFS directory junction (Windows) or symlink (POSIX)."""
    if not src.is_dir():
        return
    src_resolved = src.resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    if is_reparse_point(dst):
        try:
            if dst.exists() and dst.resolve() == src_resolved:
                return
        except OSError:
            pass
        remove_reparse_point(dst)
    elif dst.exists():
        if dst.is_dir():
            try:
                if dst.resolve() == src_resolved:
                    return
            except OSError:
                pass
            has_real_files = any(
                p.is_file() and p.name not in {".gitkeep", ".DS_Store"}
                for p in dst.rglob("*")
            )
            if has_real_files:
                # Existing real directory with actual files (e.g. dev repo already populated); keep safe!
                return
            shutil.rmtree(dst, ignore_errors=True)
        else:
            return

    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dst), str(src_resolved)],
            check=False,
            capture_output=True,
        )
        if proc.returncode != 0:
            os.symlink(src_resolved, dst, target_is_directory=True)
    else:
        os.symlink(src_resolved, dst)


def ensure_file_copy_or_link(src: Path, dst: Path) -> None:
    if not src.is_file():
        return
    src_resolved = src.resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        try:
            if dst.resolve() == src_resolved or dst.stat().st_size == src_resolved.stat().st_size:
                return
        except OSError:
            pass
        dst.unlink(missing_ok=True)
    elif is_reparse_point(dst):
        dst.unlink(missing_ok=True)
    try:
        os.link(src_resolved, dst)
    except OSError:
        shutil.copy2(src_resolved, dst)


def resolve_portable_binaries(app_root: Path) -> dict[str, str]:
    """Locate portable Python, FFmpeg, Node.js, and Headless Chromium inside env/."""
    env_dir = app_root / "env"
    result: dict[str, str] = {}

    py_candidates = [
        env_dir / "python.exe",
        env_dir / "Scripts" / "python.exe",
        Path(sys.executable),
    ]
    result["python"] = str(next((_abspath(p) for p in py_candidates if p.is_file()), _abspath(Path(sys.executable))))

    ffmpeg_candidates = [
        env_dir / "ffmpeg" / "bin" / "ffmpeg.exe",
        env_dir / "Library" / "bin" / "ffmpeg.exe",
    ]
    ffmpeg_hit = next((_abspath(p) for p in ffmpeg_candidates if p.is_file()), None)
    result["ffmpeg"] = str(ffmpeg_hit) if ffmpeg_hit else (shutil.which("ffmpeg") or "")

    node_candidates = [
        env_dir / "node" / "node.exe",
        env_dir / "node.exe",
    ]
    node_hit = next((_abspath(p) for p in node_candidates if p.is_file()), None)
    result["node"] = str(node_hit) if node_hit else (shutil.which("node") or "")

    chromium_candidates = [
        env_dir / "chromium" / "chrome-win64" / "chrome.exe",
        env_dir / "chromium" / "chrome-win" / "chrome.exe",
        env_dir / "chromium" / "chrome.exe",
        env_dir / "chromium" / "chrome-headless-shell-win64" / "chrome-headless-shell.exe",
    ]
    chromium_hit = next((_abspath(p) for p in chromium_candidates if p.is_file()), None)
    if not chromium_hit and os.name == "nt":
        sys_browsers = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        ]
        chromium_hit = next((_abspath(p) for p in sys_browsers if p.is_file()), None)
    result["chromium"] = str(chromium_hit) if chromium_hit else ""
    return result


def build_GpuProfile_from_values(
    *,
    available: bool,
    name: str,
    count: int,
    major: int,
    minor: int,
    total_mb: int,
    free_mb: int,
    env: dict[str, str] | None = None,
) -> GpuProfile:
    cfg = env if env is not None else os.environ
    explicit_mode = str(cfg.get("KB_LOW_VRAM_MODE") or "auto").strip().lower()
    explicit_slots = str(cfg.get("APP_GPU_SLOTS_PER_DEVICE") or "").strip()

    if not available or total_mb <= 0:
        return GpuProfile(
            available=False,
            name=name or "No CUDA GPU",
            count=0,
            major=0,
            minor=0,
            total_mb=0,
            free_mb=0,
            tier="ultra_low",
            low_vram_mode=True,
            eager_release=True,
            gpu_slots=1,
            aux_concurrency=1,
            renderer_concurrency=1,
        )

    if total_mb <= 10240:
        tier = "ultra_low"
        default_low_vram = True
        default_eager = True
        default_slots = 1
        aux_conc = 1
        rend_conc = 1
    elif total_mb <= 16384:
        tier = "low"
        default_low_vram = True
        default_eager = True
        default_slots = 1
        aux_conc = 2
        rend_conc = 1
    else:
        tier = "high"
        default_low_vram = False
        default_eager = False
        default_slots = 2
        aux_conc = 2
        rend_conc = 2

    if explicit_mode in {"1", "true", "yes", "on"}:
        low_vram = True
    elif explicit_mode in {"0", "false", "no", "off"}:
        low_vram = False
    else:
        low_vram = default_low_vram

    explicit_eager = str(cfg.get("KB_LOW_VRAM_EAGER_RELEASE") or "auto").strip().lower()
    if explicit_eager in {"1", "true", "yes", "on"}:
        eager = True
    elif explicit_eager in {"0", "false", "no", "off"}:
        eager = False
    else:
        eager = default_eager if low_vram else False

    try:
        slots = max(int(explicit_slots), 1) if explicit_slots else default_slots
    except ValueError:
        slots = default_slots

    return GpuProfile(
        available=True,
        name=name,
        count=max(count, 1),
        major=major,
        minor=minor,
        total_mb=total_mb,
        free_mb=free_mb,
        tier=tier,
        low_vram_mode=low_vram,
        eager_release=eager,
        gpu_slots=slots,
        aux_concurrency=aux_conc,
        renderer_concurrency=rend_conc,
    )


def detect_gpu_profile(env: dict[str, str] | None = None) -> GpuProfile:
    try:
        import torch

        if not torch.cuda.is_available():
            return build_GpuProfile_from_values(
                available=False,
                name="CUDA Unavailable",
                count=0,
                major=0,
                minor=0,
                total_mb=0,
                free_mb=0,
                env=env,
            )
        count = torch.cuda.device_count()
        major, minor = torch.cuda.get_device_capability(0)
        name = torch.cuda.get_device_name(0)
        free_b, total_b = torch.cuda.mem_get_info(0)
        return build_GpuProfile_from_values(
            available=True,
            name=name,
            count=count,
            major=major,
            minor=minor,
            total_mb=int(total_b // (1024 * 1024)),
            free_mb=int(free_b // (1024 * 1024)),
            env=env,
        )
    except Exception as exc:
        return build_GpuProfile_from_values(
            available=False,
            name=f"Probe error: {exc}",
            count=0,
            major=0,
            minor=0,
            total_mb=0,
            free_mb=0,
            env=env,
        )


def wire_offline_directories(app_root: Path, env: dict[str, str]) -> dict[str, Path]:
    """Wire models/, runtime/, content_safety, and desktop installers via relocation-safe links."""
    backend_dir = app_root / "backend"
    models_root_raw = env.get("KB_MODELS_ROOT") or env.get("KB_MODELS_DIR") or "models"
    models_root = Path(models_root_raw)
    if not models_root.is_absolute():
        models_root = _abspath(app_root / models_root)

    runtime_root_raw = env.get("KB_RUNTIME_DIR") or "runtime"
    runtime_root = Path(runtime_root_raw)
    if not runtime_root.is_absolute():
        runtime_root = _abspath(app_root / runtime_root)

    for sub in ("data", "logs", "downloads", "results", "temp_audio", "temp_gradio", "temp_uploads", "engines", "run", "temp"):
        (runtime_root / sub).mkdir(parents=True, exist_ok=True)

    for sub in ("data", "logs", "downloads", "results", "temp_audio", "temp_gradio", "temp_uploads"):
        ensure_directory_link(runtime_root / sub, backend_dir / sub)

    if models_root.is_dir():
        core_src = models_root / "core" if (models_root / "core").is_dir() else models_root
        ensure_directory_link(core_src, backend_dir / "models")
        ensure_directory_link(
            models_root / "indextts2",
            backend_dir / "libs" / "voicevloning" / "indextts2" / "checkpoints",
        )
        ensure_directory_link(
            models_root / "clearvoice",
            backend_dir / "libs" / "voicevloning" / "cvStudio" / "checkpoints",
        )
        ensure_directory_link(
            models_root / "sensevoice",
            backend_dir / "libs" / "models" / "sensevoice",
        )
        ensure_directory_link(
            models_root / "fonts",
            backend_dir / "libs" / "assets" / "font",
        )

        aux_root = models_root / "indextts2_aux"
        if aux_root.is_dir():
            aux_mappings = [
                (
                    aux_root / "JDC" / "bst.t7",
                    backend_dir
                    / "libs/voicevloning/indextts2/indextts/utils/maskgct/models/codec/facodec/modules/JDC/bst.t7",
                ),
                (
                    aux_root / "ckpt" / "wav2vec2bert_stats.pt",
                    backend_dir
                    / "libs/voicevloning/indextts2/indextts/utils/maskgct/models/tts/maskgct/ckpt/wav2vec2bert_stats.pt",
                ),
                (
                    aux_root / "tagger_cache" / "zh_tn_tagger.fst",
                    backend_dir / "libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_tagger.fst",
                ),
                (
                    aux_root / "tagger_cache" / "zh_tn_verbalizer.fst",
                    backend_dir / "libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_verbalizer.fst",
                ),
            ]
            for src_file, dst_file in aux_mappings:
                ensure_file_copy_or_link(src_file, dst_file)

        offline_cs_hub = models_root / "content_safety" / "hf" / "hub"
        target_hf_hub = runtime_root / "data" / "hf" / "hub"
        if offline_cs_hub.is_dir():
            target_hf_hub.mkdir(parents=True, exist_ok=True)
            for model_dir in offline_cs_hub.glob("models--*"):
                if model_dir.is_dir():
                    ensure_directory_link(model_dir, target_hf_hub / model_dir.name)

    # Auto-discover desktop installers (same search order as Cloud Edition)
    desktop_candidates = [
        app_root / "downloads" / "desktop",
        models_root / "desktop",
        runtime_root / "public-downloads" / "desktop",
        app_root / "desktop-bundle",
    ]
    desktop_root = next(
        (
            _abspath(cand)
            for cand in desktop_candidates
            if cand.is_dir()
            and (any((cand / "update").glob("*.exe")) or any((cand / "macos" / "arm64").glob("*.dmg")))
        ),
        None,
    )
    if desktop_root is not None:
        if (desktop_root / "update").is_dir():
            ensure_directory_link(desktop_root / "update", backend_dir / "desktop-releases")
        if (desktop_root / "macos" / "arm64").is_dir():
            ensure_directory_link(desktop_root / "macos" / "arm64", backend_dir / "desktop-releases-macos-arm64")

    return {
        "models_root": models_root,
        "runtime_root": runtime_root,
        "data_dir": runtime_root / "data",
        "log_dir": runtime_root / "logs",
        "run_dir": runtime_root / "run",
        "desktop_root": desktop_root or Path(""),
    }


def unlink_wired_directories_for_packaging(app_root: Path) -> list[str]:
    """Remove relocation NTFS junctions before archiving so models/ are never duplicated in .7z/.zip."""
    backend_dir = app_root / "backend"
    junction_targets = [
        backend_dir / "models",
        backend_dir / "libs" / "voicevloning" / "indextts2" / "checkpoints",
        backend_dir / "libs" / "voicevloning" / "cvStudio" / "checkpoints",
        backend_dir / "libs" / "models" / "sensevoice",
        backend_dir / "libs" / "assets" / "font",
        backend_dir / "desktop-releases",
        backend_dir / "desktop-releases-macos-arm64",
        backend_dir / "data",
        backend_dir / "logs",
        backend_dir / "downloads",
        backend_dir / "results",
        backend_dir / "temp_audio",
        backend_dir / "temp_gradio",
        backend_dir / "temp_uploads",
    ]
    removed: list[str] = []
    for dst in junction_targets:
        if is_reparse_point(dst):
            remove_reparse_point(dst)
            removed.append(str(dst.relative_to(app_root)))
        elif dst.is_dir():
            has_real_files = any(
                p.is_file() and p.name not in {".gitkeep", ".DS_Store"}
                for p in dst.rglob("*")
            )
            if not has_real_files:
                shutil.rmtree(dst, ignore_errors=True)
    return removed


def build_runtime_environment(
    app_root: Path,
    base_env: dict[str, str],
    paths: dict[str, Path],
    binaries: dict[str, str],
    gpu: GpuProfile,
) -> dict[str, str]:
    env = dict(base_env)
    backend_dir = app_root / "backend"
    data_dir = paths["data_dir"]
    runtime_root = paths["runtime_root"]
    models_root = paths["models_root"]

    # Prepend portable env directories to PATH (including torch/lib so onnxruntime-gpu
    # finds bundled CUDA 12 & cuDNN 9 DLLs on clean PCs without system CUDA Toolkit!)
    env_dir = app_root / "env"
    env.pop("PYTHONHOME", None)
    prepend_paths = [
        env_dir,
        env_dir / "Scripts",
        env_dir / "Library" / "bin",
        env_dir / "Lib" / "site-packages" / "torch" / "lib",
        env_dir / "DLLs",
        env_dir / "ffmpeg" / "bin",
        env_dir / "node",
    ]
    existing_path = env.get("PATH", "")
    clean_prepend = [str(_abspath(p)) for p in prepend_paths if p.is_dir()]
    if clean_prepend:
        env["PATH"] = os.pathsep.join(clean_prepend + ([existing_path] if existing_path else []))
    if (env_dir / "nltk_data").is_dir():
        env.setdefault("NLTK_DATA", str(_abspath(env_dir / "nltk_data")))

    temp_dir = runtime_root / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(_abspath(temp_dir))
    env["TMP"] = str(_abspath(temp_dir))

    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONPATH"] = str(_abspath(backend_dir))
    env["KB_AI_APP_ROOT"] = str(_abspath(app_root))
    env["KB_PHYSICAL_APP_ROOT"] = str(PHYSICAL_APP_ROOT)
    env["KB_ASCII_APP_ROOT"] = str(_abspath(app_root))
    env["KB_PLATFORM"] = "windows-local"
    env["KB_MODELS_ROOT"] = str(_abspath(models_root))
    env["KB_RUNTIME_DIR"] = str(_abspath(runtime_root))
    env["KB_LOG_DIR"] = str(_abspath(paths["log_dir"]))
    env["KB_RUN_DIR"] = str(_abspath(paths["run_dir"]))

    kb_port = str(env.get("KB_PORT") or "8777").strip() or "8777"
    kb_host = str(env.get("KB_BIND_HOST") or "0.0.0.0").strip() or "0.0.0.0"
    renderer_port = str(env.get("HF_COVER_INTERNAL_PORT") or "8847").strip() or "8847"
    renderer_url = f"http://127.0.0.1:{renderer_port}"

    env["KB_PORT"] = kb_port
    env["KB_BIND_HOST"] = kb_host
    env["APP_SERVE_FRONTEND"] = "true"
    env.setdefault("APP_ENABLE_AUTO_PUBLISH", "true")
    env["APP_FRONTEND_DIST"] = str(_abspath(app_root / "frontend-b" / "dist"))
    env["APP_DATA_DIR"] = str(data_dir)
    env["APP_DB_PATH"] = str(data_dir / "app.db")
    env["HF_RENDERER_URL"] = renderer_url
    env["HF_CAPTION_RENDERER_URL"] = renderer_url

    # 100% offline cache isolation inside runtime/data
    hf_home = data_dir / "hf"
    for cache_dir in (hf_home, data_dir / "modelscope", data_dir / "torch", data_dir / "matplotlib"):
        cache_dir.mkdir(parents=True, exist_ok=True)
    env["HF_HOME"] = str(hf_home)
    env["TRANSFORMERS_CACHE"] = str(hf_home / "transformers")
    env["MODELSCOPE_CACHE"] = str(data_dir / "modelscope")
    env["TORCH_HOME"] = str(data_dir / "torch")
    env["MPLCONFIGDIR"] = str(data_dir / "matplotlib")

    # Prevent Hugging Face / Transformers from hanging when offline or without proxy
    allow_online_hf = str(env.get("KB_ALLOW_ONLINE_HF") or "false").strip().lower() in {"1", "true", "yes", "on"}
    if not allow_online_hf:
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")

    if binaries.get("chromium"):
        env.setdefault("PUPPETEER_EXECUTABLE_PATH", binaries["chromium"])

    # Desktop release download center (100% parity with Cloud Edition)
    desktop_root = paths["desktop_root"]
    if str(desktop_root) and desktop_root.is_dir():
        env["APP_DESKTOP_PUBLIC_ROOT"] = str(desktop_root)
        env.setdefault("APP_DESKTOP_RELEASE_DIR", str(backend_dir / "desktop-releases"))
        env.setdefault("APP_DESKTOP_MACOS_ARM64_RELEASE_DIR", str(backend_dir / "desktop-releases-macos-arm64"))
        env.setdefault("APP_DESKTOP_RELEASE_URL_PREFIX", "/downloads/desktop/windows/update")
        env.setdefault("APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX", "/downloads/desktop/macos/arm64")
        env.setdefault("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", "true")

    # Persistent portable secrets (no absolute paths stored!)
    key_file = data_dir / ".app_encryption_key"
    enc_key = env.get("APP_ENCRYPTION_KEY", "").strip()
    if not enc_key:
        if key_file.is_file():
            enc_key = key_file.read_text(encoding="utf-8").strip()
        if not enc_key:
            enc_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
            key_file.write_text(enc_key + "\n", encoding="utf-8")
    env["APP_ENCRYPTION_KEY"] = enc_key

    hmac_file = data_dir / ".desktop_event_hmac_key"
    hmac_key = env.get("APP_DESKTOP_EVENT_HMAC_KEY", "").strip()
    if not hmac_key:
        if hmac_file.is_file():
            hmac_key = hmac_file.read_text(encoding="utf-8").strip()
        if not hmac_key:
            hmac_key = secrets.token_hex(32)
            hmac_file.write_text(hmac_key + "\n", encoding="utf-8")
    env["APP_DESKTOP_EVENT_HMAC_KEY"] = hmac_key

    keys_json = env.get("APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON", "").strip()
    if not keys_json:
        for pub_keys_file in (
            data_dir / ".desktop_update_public_keys.json",
            app_root / "desktop" / "src" / "updatePublicKeys.json",
        ):
            if pub_keys_file.is_file():
                try:
                    parsed = json.loads(pub_keys_file.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict) and parsed:
                        keys_json = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
                        env["APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON"] = keys_json
                        break
                except (OSError, ValueError):
                    pass
    if keys_json and not env.get("APP_DESKTOP_RELEASE_TRUST_MODE", "").strip():
        env["APP_DESKTOP_RELEASE_TRUST_MODE"] = "detached_ed25519"

    # Auth & admin defaults (100% identical to Cloud Edition!)
    auth_req = str(env.get("APP_AUTH_REQUIRED") or "true").strip().lower()
    env["APP_AUTH_REQUIRED"] = "false" if auth_req in {"0", "false", "no", "off"} else "true"
    env.setdefault("APP_AUTH_COOKIE_SECURE", "false")
    if env["APP_AUTH_REQUIRED"] == "true":
        env.setdefault("APP_ADMIN_USERNAME", "admin")
        env.setdefault("APP_ADMIN_PASSWORD", "admin123456")

    # GPU concurrency & low-VRAM adaptation (GTX 1060 6G/8G -> RTX 5090)
    env["KB_LOW_VRAM_MODE"] = "true" if gpu.low_vram_mode else "false"
    env["KB_LOW_VRAM_EAGER_RELEASE"] = "true" if gpu.eager_release else "false"
    env["APP_GPU_SLOTS_PER_DEVICE"] = str(gpu.gpu_slots)
    env["APP_TASK_QUEUE_CAPACITY_GPU"] = str(gpu.gpu_slots)
    env.setdefault("LIP_SYNC_TRT_ENABLED", "false")
    env.setdefault("LIP_SYNC_TRT_STRICT", "false")
    env.setdefault("SUPER_RES_TRT_ENABLED", "false")
    env.setdefault("SUPER_RES_TRT_STRICT", "false")
    env.setdefault("SUPER_RES_FALLBACK_PROVIDER", "gpu")
    env.setdefault("CONTENT_SAFETY_DEVICE", "cpu")
    env.setdefault("HF_CAPTION_VIDEO_ENCODER", "auto")
    env.setdefault("HF_CAPTION_BROWSER_GPU_MODE", "software")
    if gpu.tier == "ultra_low":
        env.setdefault("KB_DH_MOTION_FRAME_CACHE_MB", "128")
        env.setdefault("KB_DH_PIPELINE_QUEUE_BATCHES", "1")
        env.setdefault("LIP_SYNC_CUDNN_ENABLED", "false")

    # CPU thread caps to keep desktop UI snappy while rendering
    for thread_key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_MAX_THREADS"):
        env.setdefault(thread_key, "2")

    return env


def bootstrap_database_and_releases(app_root: Path, env: dict[str, str]) -> None:
    os.environ.update(env)
    backend_dir = _abspath(app_root / "backend")
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    from app.core.runtime_checks import ensure_windows_cuda_dll_directories

    ensure_windows_cuda_dll_directories()

    from app.core.local_db import get_connection, init_local_db
    from app.services.auth_service import get_auth_service

    init_local_db()
    with get_connection() as conn:
        journal = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        check = conn.execute("PRAGMA quick_check").fetchone()[0]
        if str(check).lower() != "ok":
            raise RuntimeError(f"SQLite 数据库自检失败: {check}")
        _log(f"本地数据库就绪 ({env['APP_DB_PATH']}, journal={journal}, quick_check={check})")

    get_auth_service().ensure_bootstrap_admin()
    try:
        from app.services.release_service import (
            ensure_bundled_desktop_releases_registered,
            ensure_legacy_changelog_imported,
        )

        ensure_legacy_changelog_imported()
        registered = ensure_bundled_desktop_releases_registered()
        if registered:
            _log(f"已自动挂载 {registered} 个内置桌面客户端安装包")
    except Exception as exc:
        _log(f"桌面安装包自动挂载提示: {exc}")


def run_offline_preflight(app_root: Path, env: dict[str, str], binaries: dict[str, str], gpu: GpuProfile) -> bool:
    print("\n============================================================", flush=True)
    print("  KB 全自动智能口播系统 · Windows 本地离线版环境自检", flush=True)
    print("  原创出品：老王讲AI · AI实战圈", flush=True)
    print("============================================================", flush=True)

    ok = True
    usage = shutil.disk_usage(PHYSICAL_APP_ROOT if PHYSICAL_APP_ROOT.exists() else Path(env["KB_RUNTIME_DIR"]))
    free_gb = usage.free / (1024 ** 3)
    print(f"[{'OK' if free_gb >= 10 else 'WARN'}] 磁盘剩余空间: {free_gb:.1f} GiB", flush=True)

    if not gpu.available:
        print(f"[FAIL] NVIDIA CUDA 显卡未就绪: {gpu.name} (请确认已安装 NVIDIA 显卡驱动)", flush=True)
        ok = False
    else:
        tier_label = {
            "ultra_low": "低显存单步即清模式 (6G~10G 老卡/甜品卡专属保护)",
            "low": "中等显存单队列串行模式 (12G~16G 稳健加速)",
            "high": "大显存双槽并发模式 (24G+ 满血多并发)",
        }[gpu.tier]
        print(
            f"[OK] 显卡识别: {gpu.name} (算力 sm_{gpu.major}{gpu.minor}, 总显存 {gpu.total_mb} MiB, 当前空闲 {gpu.free_mb} MiB)",
            flush=True,
        )
        print(f"[OK] 自动调度档位: {tier_label}", flush=True)

    try:
        import onnxruntime as ort

        providers = list(ort.get_available_providers())
        if "CUDAExecutionProvider" not in providers:
            print(f"[FAIL] ONNX Runtime GPU 未启用 CUDAExecutionProvider: {providers}", flush=True)
            ok = False
        else:
            print(f"[OK] ONNX Runtime GPU: CUDAExecutionProvider 已就绪 ({ort.__version__})", flush=True)
    except Exception as exc:
        print(f"[FAIL] ONNX Runtime 加载失败: {exc}", flush=True)
        ok = False

    for key, label in (("ffmpeg", "便携 FFmpeg"), ("node", "便携 Node.js"), ("chromium", "无头渲染浏览器 Chromium")):
        val = binaries.get(key, "")
        if not val or not Path(val).is_file():
            print(f"[FAIL] {label} 未找到: {val or '缺失'}", flush=True)
            ok = False
        else:
            print(f"[OK] {label}: {val}", flush=True)

    # Reuse preflight_check.check_models
    if str(app_root / "scripts") not in sys.path:
        sys.path.insert(0, str(app_root / "scripts"))
    os.environ.update(env)
    import preflight_check

    if not preflight_check.check_models(app_root, strict=True):
        ok = False

    print("============================================================\n", flush=True)
    return ok


def create_kill_on_close_job_object() -> int | None:
    """Create a Win32 Job Object that auto-terminates all children if console closes."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000 | JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x0800
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0800
        # JobObjectExtendedLimitInformation = 9
        rc = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not rc:
            kernel32.CloseHandle(job)
            return None
        return int(job)
    except Exception:
        return None


def assign_pid_to_job(job_handle: int | None, proc: subprocess.Popen) -> None:
    if os.name != "nt" or not job_handle:
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AssignProcessToJobObject(job_handle, int(proc._handle))
    except Exception:
        pass


def wait_http_ok(url: str, timeout_sec: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.5) as resp:
                if 200 <= int(resp.status) < 300:
                    return True
        except (OSError, urllib.error.URLError, ValueError):
            pass
        time.sleep(0.5)
    return False


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def stop_existing_instance(run_dir: Path, kb_port: str = "8777", renderer_port: str = "8847") -> None:
    state_file = run_dir / "windows_processes.json"
    pids: set[int] = set()
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            if launcher_pid := data.get("launcher_pid"):
                pids.add(int(launcher_pid))
            for pid in data.get("child_pids") or []:
                pids.add(int(pid))
        except Exception:
            pass

    pids.discard(os.getpid())
    if os.name == "nt":
        for pid in sorted(pids):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                check=False,
                capture_output=True,
            )
    else:
        for pid in sorted(pids):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    state_file.unlink(missing_ok=True)


@dataclass
class ManagedRole:
    name: str
    cmd: list[str]
    cwd: Path
    env: dict[str, str]
    log_path: Path
    is_gpu_worker: bool = False
    proc: subprocess.Popen | None = None
    log_handle: object | None = None
    restarts: int = 0


def spawn_role(role: ManagedRole, job_handle: int | None) -> subprocess.Popen:
    role.log_path.parent.mkdir(parents=True, exist_ok=True)
    if role.log_handle is not None:
        try:
            role.log_handle.close()
        except Exception:
            pass
    log_fp = open(role.log_path, "a", encoding="utf-8", buffering=1)
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    proc = subprocess.Popen(
        role.cmd,
        cwd=str(role.cwd),
        env=role.env,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    assign_pid_to_job(job_handle, proc)
    role.proc = proc
    role.log_handle = log_fp
    return proc


def persist_process_state(run_dir: Path, roles: list[ManagedRole]) -> None:
    state = {
        "launcher_pid": os.getpid(),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "child_pids": [r.proc.pid for r in roles if r.proc is not None and r.proc.poll() is None],
        "roles": {
            r.name: (r.proc.pid if r.proc is not None and r.proc.poll() is None else None)
            for r in roles
        },
    }
    (run_dir / "windows_processes.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def build_managed_roles(
    app_root: Path,
    env: dict[str, str],
    paths: dict[str, Path],
    binaries: dict[str, str],
    gpu: GpuProfile,
) -> list[ManagedRole]:
    py_bin = binaries["python"]
    node_bin = binaries["node"]
    log_dir = paths["log_dir"]
    data_dir = paths["data_dir"]
    models_root = paths["models_root"]
    kb_port = env["KB_PORT"]
    kb_host = env["KB_BIND_HOST"]
    renderer_port = str(env.get("HF_COVER_INTERNAL_PORT") or "8847").strip() or "8847"

    backend_dir = _abspath(app_root / "backend")
    renderer_dir = _abspath(app_root / "hyperframes-renderer")
    phys_base = os.path.normpath(str(PHYSICAL_APP_ROOT))
    raw_allowed = []
    for p in [
        data_dir,
        backend_dir / "data",
        models_root / "fonts",
        backend_dir / "libs" / "assets" / "font",
        paths["runtime_root"],
        backend_dir,
    ]:
        if p.exists():
            raw_allowed.append(str(_abspath(p)))
    for rel_sub in (
        os.path.join("runtime", "data"),
        "runtime",
        os.path.join("models", "fonts"),
        os.path.join("backend", "data"),
        os.path.join("backend", "libs", "assets", "font"),
        "backend",
    ):
        cand_phys = os.path.join(phys_base, rel_sub)
        if os.path.exists(cand_phys):
            raw_allowed.append(cand_phys)
    allowed_roots = os.pathsep.join(dict.fromkeys(raw_allowed))

    # 1. Unified zero-VRAM Hyperframes Renderer (serves BOTH cover & dynamic flower captions)
    renderer_env = dict(env)
    renderer_env["CUDA_VISIBLE_DEVICES"] = ""
    renderer_env["HF_RENDERER_HOST"] = "127.0.0.1"
    renderer_env["HF_RENDERER_PORT"] = renderer_port
    renderer_env["HF_RENDERER_DATA_ROOT"] = str(_abspath(data_dir))
    renderer_env["HF_RENDERER_FONT_ROOT"] = str(_abspath(backend_dir / "libs" / "assets" / "font"))
    renderer_env["HF_RENDERER_ALLOWED_ROOTS"] = allowed_roots
    renderer_env["HF_RENDERER_MAX_CONCURRENT"] = str(gpu.renderer_concurrency)
    renderer_env["HF_CAPTION_BROWSER_GPU_MODE"] = "software"

    roles: list[ManagedRole] = [
        ManagedRole(
            name="hf-renderer",
            cmd=[node_bin, "src/server.mjs"],
            cwd=renderer_dir,
            env=renderer_env,
            log_path=log_dir / "role-hf-renderer.log",
        )
    ]

    # 2. FastAPI Web + Static Frontend Server (zero VRAM, queue dispatch mode)
    api_env = dict(env)
    api_env["CUDA_VISIBLE_DEVICES"] = ""
    api_env["APP_TASK_EXECUTION_MODE"] = "queue"
    api_env.setdefault("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    roles.append(
        ManagedRole(
            name="kb-ai",
            cmd=[py_bin, "-m", "uvicorn", "app.main:app", "--host", kb_host, "--port", kb_port],
            cwd=backend_dir,
            env=api_env,
            log_path=log_dir / "role-kb-ai.log",
        )
    )

    # 3. GPU Worker(s) (1 slot serialized for <=16G GPUs; 2 slots for 24G+ GPUs)
    for slot_idx in range(1, gpu.gpu_slots + 1):
        worker_id = f"gpu-0-{slot_idx}"
        gpu_env = dict(env)
        gpu_env["APP_TASK_EXECUTION_MODE"] = "worker"
        gpu_env["APP_WORKER_ID"] = worker_id
        gpu_env["APP_GPU_INDEX"] = "0"
        gpu_env["CUDA_VISIBLE_DEVICES"] = "0"
        roles.append(
            ManagedRole(
                name=f"worker-{worker_id}",
                cmd=[
                    py_bin,
                    "-m",
                    "app.worker",
                    "--queues",
                    "gpu",
                    "--concurrency",
                    "1",
                    "--worker-id",
                    worker_id,
                ],
                cwd=backend_dir,
                env=gpu_env,
                log_path=log_dir / f"role-worker-{worker_id}.log",
                is_gpu_worker=True,
            )
        )

    # 4. Combined Auxiliary Worker (subtitle NVENC/x264 + cpu + offline CPU content_safety + io)
    aux_env = dict(env)
    aux_env["APP_TASK_EXECUTION_MODE"] = "worker"
    aux_env["APP_WORKER_ID"] = "local-aux-1"
    aux_env["CUDA_VISIBLE_DEVICES"] = "0"
    aux_env["CONTENT_SAFETY_DEVICE"] = "cpu"
    roles.append(
        ManagedRole(
            name="worker-local-aux",
            cmd=[
                py_bin,
                "-m",
                "app.worker",
                "--queues",
                "subtitle,cpu,content_safety,io",
                "--concurrency",
                str(gpu.aux_concurrency),
                "--worker-id",
                "local-aux-1",
            ],
            cwd=backend_dir,
            env=aux_env,
            log_path=log_dir / "role-worker-local-aux.log",
        )
    )

    return roles


def main() -> None:
    parser = argparse.ArgumentParser(description="KB-AI Studio Windows Local All-in-One Launcher")
    parser.add_argument(
        "action",
        choices=("start", "stop", "preflight", "status", "prepare-package"),
        nargs="?",
        default="start",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser on startup")
    parser.add_argument("--open-desktop", action="store_true", help="Auto-open bundled portable desktop client")
    parser.add_argument("--daemon", action="store_true", help="Spawn background watchdog and return once healthy")
    parser.add_argument("--_background-watchdog", dest="bg_watchdog", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    base_env = dict(os.environ)
    import re

    env_file = PHYSICAL_APP_ROOT / ".env"
    env_example_file = PHYSICAL_APP_ROOT / ".env.example"
    cloud_autopublish_comment = "# 服务端网页版默认关闭服务器直接自动发布"
    win_autopublish_comment = "# Windows 本地版默认开启本机网页扫码与自动发布"
    if not env_file.is_file() and env_example_file.is_file():
        tpl_text = env_example_file.read_text(encoding="utf-8")
        tpl_text = re.sub(
            r"(?m)^# 服务端网页版默认关闭服务器直接自动发布.*$",
            win_autopublish_comment,
            tpl_text,
        )
        tpl_text = re.sub(
            r"(?m)^APP_ENABLE_AUTO_PUBLISH\s*=\s*false\s*$",
            "APP_ENABLE_AUTO_PUBLISH=true",
            tpl_text,
        )
        env_file.write_text(tpl_text, encoding="utf-8")
    elif env_file.is_file():
        try:
            cur_env_text = env_file.read_text(encoding="utf-8")
            if cloud_autopublish_comment in cur_env_text and re.search(
                r"(?m)^APP_ENABLE_AUTO_PUBLISH\s*=\s*false\s*$", cur_env_text
            ):
                fixed_env_text = re.sub(
                    r"(?m)^# 服务端网页版默认关闭服务器直接自动发布.*$",
                    win_autopublish_comment,
                    cur_env_text,
                )
                fixed_env_text = re.sub(
                    r"(?m)^APP_ENABLE_AUTO_PUBLISH\s*=\s*false\s*$",
                    "APP_ENABLE_AUTO_PUBLISH=true",
                    fixed_env_text,
                )
                env_file.write_text(fixed_env_text, encoding="utf-8")
        except OSError:
            pass
    load_dotenv_into(base_env, env_file)

    # Wire internal junctions on physical root, then map pure-ASCII runtime alias if path has Chinese/deep nesting
    phys_paths = wire_offline_directories(PHYSICAL_APP_ROOT, base_env)

    if args.action == "stop":
        stop_existing_instance(phys_paths["run_dir"])
        _log("已停止全部 KB 全自动智能口播系统本地服务进程。")
        return

    if args.action == "prepare-package":
        stop_existing_instance(phys_paths["run_dir"])
        runtime_root = ensure_ascii_runtime_alias(PHYSICAL_APP_ROOT)
        reset_env = dict(os.environ)
        reset_env["KB_PHYSICAL_APP_ROOT"] = str(PHYSICAL_APP_ROOT)
        reset_env["KB_ASCII_APP_ROOT"] = str(runtime_root)
        reset_env["APP_DATA_DIR"] = str(_abspath(runtime_root / "runtime" / "data"))
        reset_env["APP_DB_PATH"] = str(_abspath(runtime_root / "runtime" / "data" / "app.db"))
        subprocess.run(
            [sys.executable, str(_abspath(runtime_root / "scripts" / "reset_release_clean.py")), "--yes"],
            cwd=str(runtime_root),
            env=reset_env,
            check=True,
        )
        # Remove HF junction pointers inside runtime/data/hf/hub before removing runtime/
        cs_hub = phys_paths["data_dir"] / "hf" / "hub"
        if cs_hub.is_dir():
            for item in cs_hub.iterdir():
                if is_reparse_point(item):
                    remove_reparse_point(item)
        removed = unlink_wired_directories_for_packaging(PHYSICAL_APP_ROOT)
        shutil.rmtree(phys_paths["runtime_root"], ignore_errors=True)
        remove_ascii_runtime_alias(PHYSICAL_APP_ROOT)
        (PHYSICAL_APP_ROOT / "logs").rmdir() if (PHYSICAL_APP_ROOT / "logs").is_dir() and not any((PHYSICAL_APP_ROOT / "logs").iterdir()) else None
        _log(f"已完成离线整合包封包前脱敏清洗与软链剥离 (移除 {len(removed)} 处动态挂载点，防止模型重复打包)。")
        return

    if args.action == "status":
        kb_port = str(base_env.get("KB_PORT") or "8777").strip() or "8777"
        renderer_port = str(base_env.get("HF_COVER_INTERNAL_PORT") or "8847").strip() or "8847"
        api_ok = wait_http_ok(f"http://127.0.0.1:{kb_port}/health", timeout_sec=3.0)
        ren_ok = wait_http_ok(f"http://127.0.0.1:{renderer_port}/health", timeout_sec=3.0)
        print(
            json.dumps(
                {
                    "ok": api_ok and ren_ok,
                    "api_healthy": api_ok,
                    "renderer_healthy": ren_ok,
                    "url": f"http://127.0.0.1:{kb_port}",
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        sys.exit(0 if (api_ok and ren_ok) else 1)

    runtime_app_root = ensure_ascii_runtime_alias(PHYSICAL_APP_ROOT)
    paths = wire_offline_directories(runtime_app_root, base_env)
    binaries = resolve_portable_binaries(runtime_app_root)
    gpu = detect_gpu_profile(base_env)
    env = build_runtime_environment(runtime_app_root, base_env, paths, binaries, gpu)

    if not run_offline_preflight(runtime_app_root, env, binaries, gpu):
        _log("环境自检存在未通过项，请按上方提示检查后重试。")
        sys.exit(1)

    if args.action == "preflight":
        _log("全离线环境与模型自检全部通过！")
        return

    stop_existing_instance(paths["run_dir"], env["KB_PORT"])

    if args.daemon and not args.bg_watchdog:
        watchdog_log = paths["log_dir"] / "launcher-watchdog.log"
        watchdog_log.parent.mkdir(parents=True, exist_ok=True)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        with open(watchdog_log, "a", encoding="utf-8", buffering=1) as wlog:
            subprocess.Popen(
                [
                    binaries["python"],
                    "-X",
                    "utf8",
                    str(_abspath(runtime_app_root / "scripts" / "windows_local_launcher.py")),
                    "start",
                    "--no-browser",
                    "--_background-watchdog",
                ],
                cwd=str(runtime_app_root),
                env=env,
                stdout=wlog,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        renderer_port = str(env.get("HF_COVER_INTERNAL_PORT") or "8847").strip() or "8847"
        local_url = f"http://127.0.0.1:{env['KB_PORT']}"
        if not wait_http_ok(f"http://127.0.0.1:{renderer_port}/health", timeout_sec=45.0):
            _log(f"后台渲染服务启动超时，请查看日志: {watchdog_log}")
            stop_existing_instance(paths["run_dir"], env["KB_PORT"])
            sys.exit(1)
        if not wait_http_ok(f"{local_url}/health", timeout_sec=60.0):
            _log(f"后台主服务启动超时，请查看日志: {watchdog_log}")
            stop_existing_instance(paths["run_dir"], env["KB_PORT"])
            sys.exit(1)
        time.sleep(2.0)
        _log("后台守护与自动显存自愈进程已启动完毕。")
        return

    bootstrap_database_and_releases(runtime_app_root, env)

    roles = build_managed_roles(runtime_app_root, env, paths, binaries, gpu)
    job_handle = create_kill_on_close_job_object()

    renderer_role = roles[0]
    api_role = roles[1]
    worker_roles = roles[2:]

    _log("正在启动无头动态花字与封面渲染服务 (0 MB 显存模式)...")
    spawn_role(renderer_role, job_handle)
    renderer_port = renderer_role.env["HF_RENDERER_PORT"]
    if not wait_http_ok(f"http://127.0.0.1:{renderer_port}/health", timeout_sec=35.0):
        _log(f"渲染服务启动超时，请查看日志: {renderer_role.log_path}")
        stop_existing_instance(paths["run_dir"])
        sys.exit(1)

    _log("正在启动 KB 口播主服务与网页端...")
    spawn_role(api_role, job_handle)
    local_url = f"http://127.0.0.1:{env['KB_PORT']}"
    if not wait_http_ok(f"{local_url}/health", timeout_sec=45.0):
        _log(f"主服务启动超时，请查看日志: {api_role.log_path}")
        stop_existing_instance(paths["run_dir"])
        sys.exit(1)

    _log(f"正在启动本地任务队列与显卡推理进程 ({len(worker_roles)} 个工作进程)...")
    for w_role in worker_roles:
        spawn_role(w_role, job_handle)

    persist_process_state(paths["run_dir"], roles)

    lan_ip = detect_lan_ip()
    portable_desktop_exe = APP_ROOT / "desktop-app" / "KB-口播系统.exe"
    print("\n============================================================", flush=True)
    print("  ✅ KB 全自动智能口播系统 (Windows 本地全离线版) 已启动！", flush=True)
    print("  原创出品：老王讲AI · AI实战圈   官方网站：https://www.laowang.wang", flush=True)
    print("------------------------------------------------------------", flush=True)
    print(f"  👉 本机网页访问地址 : {local_url}", flush=True)
    if lan_ip and lan_ip != "127.0.0.1":
        print(f"  📱 同局域网手机访问 : http://{lan_ip}:{env['KB_PORT']}", flush=True)
    if env.get("APP_AUTH_REQUIRED") == "true":
        print(
            f"  🔑 默认管理员账号   : {env.get('APP_ADMIN_USERNAME', 'admin')}   初始密码: {env.get('APP_ADMIN_PASSWORD', 'admin123456')}",
            flush=True,
        )
    if portable_desktop_exe.is_file():
        print(f"  🖥️ 免安装桌面客户端 : 双击「启动桌面客户端.bat」即可直接扫码发布", flush=True)
    print(f"  📂 日志目录         : {paths['log_dir']}", flush=True)
    print("  💡 使用期间请勿关闭本窗口；关闭窗口或双击「一键停止服务.bat」即退出", flush=True)
    print("============================================================\n", flush=True)

    if args.open_desktop and portable_desktop_exe.is_file():
        desk_env = dict(os.environ)
        desk_env.setdefault("KB_DESKTOP_DEFAULT_SERVER_URL", local_url)
        subprocess.Popen([str(portable_desktop_exe)], cwd=str(portable_desktop_exe.parent), env=desk_env)
    elif not args.no_browser and not args.bg_watchdog:
        try:
            webbrowser.open(local_url)
        except Exception:
            pass

    stop_requested = False

    def _handle_sig(_signum, _frame) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        while not stop_requested:
            for role in roles:
                if role.proc is None:
                    continue
                rc = role.proc.poll()
                if rc is None:
                    continue
                if role.is_gpu_worker and rc == GPU_WORKER_RESTART_EXIT_CODE:
                    _log(f"[{role.name}] 已完成跨模型显存彻底清零重置 (exit 75)，正在秒级拉起洁净显卡进程...")
                    spawn_role(role, job_handle)
                    persist_process_state(paths["run_dir"], roles)
                    continue
                role.restarts += 1
                if role.restarts <= 5:
                    _log(f"[{role.name}] 进程退出 (code={rc})，正在自动恢复 (第 {role.restarts} 次)...")
                    time.sleep(1.0)
                    spawn_role(role, job_handle)
                    persist_process_state(paths["run_dir"], roles)
                else:
                    _log(f"[{role.name}] 连续异常退出超过 5 次，请检查日志: {role.log_path}")
                    stop_requested = True
                    break
            time.sleep(1.0)
    finally:
        _log("正在安全关闭所有子进程并释放显存...")
        for role in reversed(roles):
            if role.proc is not None and role.proc.poll() is None:
                try:
                    role.proc.terminate()
                except Exception:
                    pass
            if role.log_handle is not None:
                try:
                    role.log_handle.close()
                except Exception:
                    pass
        time.sleep(1.0)
        stop_existing_instance(paths["run_dir"], env["KB_PORT"])
        _log("已全部安全退出。")


if __name__ == "__main__":
    main()
