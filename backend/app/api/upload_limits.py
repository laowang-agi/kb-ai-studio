from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile

MB = 1024 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 2 * MB


def _env_limit_mb(name: str, default_mb: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default_mb * MB
    try:
        value = float(raw)
    except ValueError:
        return default_mb * MB
    if value <= 0:
        return default_mb * MB
    return int(value * MB)


def _env_int(name: str, default_value: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default_value
    try:
        value = int(raw)
    except ValueError:
        return default_value
    return value if value > 0 else default_value


AUDIO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_AUDIO_MB", 50)
METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_METAHUMAN_DRIVER_AUDIO_MB", 200)
COVER_IMAGE_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_COVER_IMAGE_MB", 10)
BGM_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_BGM_MB", 50)
PIP_MATERIAL_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_PIP_MATERIAL_MB", 200)
DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_DIGITAL_HUMAN_VIDEO_MB", 500)
DIGITAL_HUMAN_MAX_UPLOAD_FILES = _env_int("APP_DIGITAL_HUMAN_MAX_UPLOAD_FILES", 5)
VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_VIDEO_GROUP_VIDEO_MB", 500)
EXTRACT_VIDEO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_EXTRACT_VIDEO_MB", 500)
PUBLISH_VIDEO_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_PUBLISH_VIDEO_MB", 500)
TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_TEMPLATE_PACKAGE_MB", 200)
PROJECT_PACKAGE_UPLOAD_MAX_BYTES = _env_limit_mb("APP_UPLOAD_MAX_PROJECT_PACKAGE_MB", 2048)
LIP_SYNC_MAX_INFERENCE_SECONDS = _env_int("APP_LIP_SYNC_MAX_INFERENCE_SECONDS", 600)


def format_size(size_bytes: int) -> str:
    if size_bytes % MB == 0:
        return f"{size_bytes // MB}MB"
    return f"{size_bytes / MB:.1f}MB"


def upload_too_large(label: str, max_bytes: int) -> HTTPException:
    return HTTPException(
        status_code=413,
        detail=f"{label} is too large. Max {format_size(max_bytes)}.",
    )


def ensure_content_length_within(
    request: Request,
    max_bytes: int,
    *,
    label: str = "Upload",
    overhead_bytes: int = MULTIPART_OVERHEAD_BYTES,
) -> None:
    raw = request.headers.get("content-length")
    if not raw:
        return
    try:
        content_length = int(raw)
    except ValueError:
        return
    if content_length > max_bytes + overhead_bytes:
        raise upload_too_large(label, max_bytes)


def resolve_content_length_limit(path: str) -> tuple[int, str] | None:
    if path == "/api/video-generation/driver-audio":
        return METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES, "Driver audio upload"
    if path == "/api/video-generation/generate-upload-task":
        return METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES, "Driver audio upload"
    if path in {"/extract/audio"}:
        return AUDIO_UPLOAD_MAX_BYTES, "Audio upload"
    if path in {
        "/api/voice-library/process-audio",
        "/api/emotion-reference/process-audio",
        "/api/tts/v3/clone-upload",
    }:
        return AUDIO_UPLOAD_MAX_BYTES, "Audio upload"
    if path == "/api/tts/v2/clone-upload":
        return AUDIO_UPLOAD_MAX_BYTES * 2, "TTS audio upload"
    if path == "/extract/video":
        return EXTRACT_VIDEO_UPLOAD_MAX_BYTES, "Extract video upload"
    if path in {"/bgm/upload", "/api/bgm-library/process-audio", "/api/bgm-library/upload"}:
        return BGM_UPLOAD_MAX_BYTES, "BGM upload"
    if path.startswith("/api/cover/project/") and path.endswith("/custom-image"):
        return COVER_IMAGE_UPLOAD_MAX_BYTES, "Cover image"
    if path.startswith("/api/cover-templates/") and path.endswith("/cover-image"):
        return COVER_IMAGE_UPLOAD_MAX_BYTES, "Cover image"
    if path == "/materials/upload":
        return PIP_MATERIAL_UPLOAD_MAX_BYTES, "Material upload"
    if path == "/api/video-editing/manual-pip-material/upload":
        return PIP_MATERIAL_UPLOAD_MAX_BYTES, "PIP material"
    if path.startswith("/api/publish/project/") and path.endswith("/custom-video"):
        return PUBLISH_VIDEO_UPLOAD_MAX_BYTES, "Publish video"
    if path in {"/api/cover-templates/package/import", "/api/subtitle-templates/package/import"}:
        return TEMPLATE_PACKAGE_UPLOAD_MAX_BYTES, "Template package"
    if path == "/project/package/import":
        return PROJECT_PACKAGE_UPLOAD_MAX_BYTES, "Project package"
    if path == "/api/digital-humans/upload":
        return DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES, "Digital human video"
    if path in {
        "/api/digital-humans/prepare-upload",
        "/api/digital-humans/prepare-upload-task",
        "/api/digital-humans/upload-batch",
    }:
        return DIGITAL_HUMAN_VIDEO_UPLOAD_MAX_BYTES * DIGITAL_HUMAN_MAX_UPLOAD_FILES, "Digital human video"
    if path in {
        "/api/video-groups/prepare-upload",
        "/api/video-groups/prepare-upload-task",
        "/api/video-groups/upload",
    }:
        return VIDEO_GROUP_VIDEO_UPLOAD_MAX_BYTES * 5, "Video group material"
    return None


def ensure_upload_file_size(upload: UploadFile, max_bytes: int, *, label: str = "File") -> None:
    size = getattr(upload, "size", None)
    if isinstance(size, int) and size > max_bytes:
        raise upload_too_large(label, max_bytes)


def copy_upload_to_path(upload: UploadFile, target_path: str | Path, max_bytes: int, *, label: str = "File") -> int:
    ensure_upload_file_size(upload, max_bytes, label=label)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with target.open("wb") as output:
            while True:
                chunk = upload.file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise upload_too_large(label, max_bytes)
                output.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return total


async def read_upload_bytes(upload: UploadFile, max_bytes: int, *, label: str = "File") -> bytes:
    ensure_upload_file_size(upload, max_bytes, label=label)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise upload_too_large(label, max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)
