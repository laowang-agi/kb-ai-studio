"""Startup checks for production runtime assumptions."""

from __future__ import annotations

from importlib import metadata


def verify_gpu_runtime(*, require_onnx_cuda: bool = True) -> None:
    """Fail fast when a GPU worker cannot actually use the CUDA stack."""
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
