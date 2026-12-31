"""Client helpers for the HyperFrames renderer sidecar."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any


class HyperframesRendererError(RuntimeError):
    """Raised when the HyperFrames sidecar rejects or fails a render."""


_INTERNAL_RENDERER_NAME_RE = re.compile(r"(?:HyperFrames|\bHF\b)", re.IGNORECASE)


def _neutralize_renderer_error(value: object) -> str:
    """Keep renderer diagnostics useful without exposing the engine brand in product UI."""

    return _INTERNAL_RENDERER_NAME_RE.sub("渲染服务", str(value or "").strip())


def get_hyperframes_renderer_url() -> str:
    # Compose explicitly supplies the sidecar hostname. A backend started
    # directly on Windows/Linux should use the locally launched renderer
    # instead of trying to resolve a Docker-only DNS name.
    return str(os.getenv("HF_RENDERER_URL") or "http://127.0.0.1:8847").rstrip("/")


def get_hyperframes_caption_renderer_url() -> str:
    return str(os.getenv("HF_CAPTION_RENDERER_URL") or get_hyperframes_renderer_url()).rstrip("/")


def render_cover_snapshot(payload: dict[str, Any], *, timeout_seconds: int = 240) -> dict[str, Any]:
    url = f"{get_hyperframes_renderer_url()}/render/cover-snapshot"
    return _post_renderer_json(url, payload, timeout_seconds=timeout_seconds)


def build_cover_composition(payload: dict[str, Any], *, timeout_seconds: int = 60) -> dict[str, Any]:
    url = f"{get_hyperframes_renderer_url()}/build/cover-composition"
    return _post_renderer_json(url, payload, timeout_seconds=timeout_seconds)


def render_caption_layer(payload: dict[str, Any], *, timeout_seconds: int = 600) -> dict[str, Any]:
    url = f"{get_hyperframes_caption_renderer_url()}/render/caption-layer"
    return _post_renderer_json(url, payload, timeout_seconds=timeout_seconds)


def build_caption_composition(payload: dict[str, Any], *, timeout_seconds: int = 60) -> dict[str, Any]:
    url = f"{get_hyperframes_caption_renderer_url()}/build/caption-composition"
    return _post_renderer_json(url, payload, timeout_seconds=timeout_seconds)


def _post_renderer_json(url: str, payload: dict[str, Any], *, timeout_seconds: int) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"content-type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = _neutralize_renderer_error(exc.read().decode("utf-8", errors="replace"))
        raise HyperframesRendererError(f"渲染服务返回 HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise HyperframesRendererError(f"渲染服务暂时不可用: {_neutralize_renderer_error(exc)}") from exc

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HyperframesRendererError(f"渲染服务返回了无效数据: {_neutralize_renderer_error(raw[:200])}") from exc
    if not isinstance(result, dict) or not result.get("ok"):
        detail = result.get("error") if isinstance(result, dict) else result
        raise HyperframesRendererError(_neutralize_renderer_error(detail) or "渲染服务执行失败")
    return result
