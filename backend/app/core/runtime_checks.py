"""Startup checks for production runtime assumptions."""

from __future__ import annotations

import os
import sys
from importlib import metadata
from pathlib import Path

_WINDOWS_DLL_HANDLES: list[object] = []
_WINDOWS_UNICODE_HOOKS_INSTALLED = False


def install_windows_unicode_path_hooks() -> None:
    """Protect C++ extensions (sentencepiece, kaldifst, OpenCV, ctranslate2) from Chinese Windows paths.

    1. When KB_PHYSICAL_APP_ROOT (non-ASCII) is mapped to KB_ASCII_APP_ROOT (pure-ASCII NTFS junction
       under C:\\Users\\Public\\.kb-ai-runtime\\app_<hash>), rewrites Path.resolve() and os.path.realpath()
       prefixes back to KB_ASCII_APP_ROOT so every C++ file loader receives a short pure-ASCII path.
    2. Wraps sentencepiece.SentencePieceProcessor.Load with LoadFromSerializedProto bytes fallback
       for any remaining non-ASCII model paths on Windows.
    """
    global _WINDOWS_UNICODE_HOOKS_INSTALLED
    if os.name != "nt" or _WINDOWS_UNICODE_HOOKS_INSTALLED:
        return
    _WINDOWS_UNICODE_HOOKS_INSTALLED = True

    phys_raw = (os.environ.get("KB_PHYSICAL_APP_ROOT") or "").strip()
    ascii_raw = (os.environ.get("KB_ASCII_APP_ROOT") or "").strip()
    if phys_raw and ascii_raw and phys_raw.lower() != ascii_raw.lower():
        phys_norm = os.path.normpath(phys_raw).rstrip("\\/")
        ascii_norm = os.path.normpath(ascii_raw).rstrip("\\/")
        phys_low = phys_norm.lower()
        phys_ext_low = ("\\\\?\\" + phys_norm).lower()

        def _rewrite_prefix(text: str) -> str:
            low = text.lower()
            if low == phys_low or low.startswith(phys_low + "\\"):
                return ascii_norm + text[len(phys_norm) :]
            if low == phys_ext_low or low.startswith(phys_ext_low + "\\"):
                return ascii_norm + text[len("\\\\?\\" + phys_norm) :]
            return text

        orig_realpath = os.path.realpath

        def _patched_realpath(path, *args, **kwargs):
            res = orig_realpath(path, *args, **kwargs)
            if isinstance(res, str):
                return _rewrite_prefix(res)
            return res

        os.path.realpath = _patched_realpath  # type: ignore[assignment]

        orig_resolve = Path.resolve

        def _patched_resolve(self: Path, strict: bool = False) -> Path:
            resolved = orig_resolve(self, strict=strict)
            rewritten = _rewrite_prefix(str(resolved))
            return Path(rewritten) if rewritten != str(resolved) else resolved

        Path.resolve = _patched_resolve  # type: ignore[assignment]

    try:
        import sentencepiece as spm

        orig_load = spm.SentencePieceProcessor.Load

        def _safe_spm_load(self, model_file=None, model_proto=None):
            if model_file is not None and isinstance(model_file, (str, os.PathLike)):
                p_str = os.fspath(model_file)
                if isinstance(p_str, str) and not p_str.isascii():
                    p_obj = Path(p_str)
                    if p_obj.is_file():
                        return self.LoadFromSerializedProto(p_obj.read_bytes())
            return orig_load(self, model_file=model_file, model_proto=model_proto)

        spm.SentencePieceProcessor.Load = _safe_spm_load
    except Exception:
        pass


def ensure_windows_cuda_dll_directories() -> None:
    """Expose bundled PyTorch/Conda CUDA & cuDNN DLLs to ONNX Runtime on clean Windows PCs."""
    if os.name != "nt":
        return
    install_windows_unicode_path_hooks()
    candidates: list[Path] = []
    try:
        import torch

        candidates.append(Path(torch.__file__).resolve().parent / "lib")
    except Exception:
        pass
    py_prefix = Path(sys.prefix).resolve()
    candidates.extend([py_prefix / "Library" / "bin", py_prefix / "DLLs"])

    existing_parts = os.environ.get("PATH", "").split(os.pathsep)
    existing_lower = {p.strip().lower() for p in existing_parts if p.strip()}
    prepend: list[str] = []
    for path in candidates:
        if not path.is_dir():
            continue
        path_text = str(path)
        if path_text.lower() not in existing_lower:
            prepend.append(path_text)
            existing_lower.add(path_text.lower())
        if hasattr(os, "add_dll_directory"):
            try:
                _WINDOWS_DLL_HANDLES.append(os.add_dll_directory(path_text))
            except OSError:
                pass
    if prepend:
        os.environ["PATH"] = os.pathsep.join(prepend + existing_parts)


def verify_gpu_runtime(*, require_onnx_cuda: bool = True) -> None:
    """Fail fast when a GPU worker cannot actually use the CUDA stack."""
    ensure_windows_cuda_dll_directories()
    _verify_torch_cuda()
    if require_onnx_cuda:
        _verify_onnxruntime_cuda()


def _verify_torch_cuda() -> None:
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("PyTorch CUDA is not available; GPU worker cannot start safely")
    device_name = torch.cuda.get_device_name(0) if torch.cuda.device_count() else "unknown"
    print(f"[runtime] PyTorch CUDA available devices={torch.cuda.device_count()} first={device_name}", flush=True)


def _verify_onnxruntime_cuda() -> None:
    installed = _installed_onnxruntime_packages()
    if "onnxruntime" in installed and "onnxruntime-gpu" in installed:
        raise RuntimeError(
            "Both onnxruntime and onnxruntime-gpu are installed; remove the CPU package to avoid silent CPU fallback"
        )

    import onnxruntime as ort

    providers = list(ort.get_available_providers())
    if "CUDAExecutionProvider" not in providers:
        raise RuntimeError(
            "ONNX Runtime CUDAExecutionProvider is not available; installed providers="
            + ",".join(providers)
        )
    print(f"[runtime] ONNX Runtime providers={providers}", flush=True)


def _installed_onnxruntime_packages() -> set[str]:
    names: set[str] = set()
    for package_name in ("onnxruntime", "onnxruntime-gpu"):
        try:
            metadata.version(package_name)
        except metadata.PackageNotFoundError:
            continue
        names.add(package_name)
    return names
