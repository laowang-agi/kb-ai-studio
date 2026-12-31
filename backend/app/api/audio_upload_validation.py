from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, UploadFile


# Keep this list aligned with formats decoded by the server-side ffmpeg build.
# Phone recorders commonly produce AMR/3GP on Android and M4A on iOS.
SUPPORTED_AUDIO_UPLOAD_EXTENSIONS = frozenset(
    {
        ".wav",
        ".mp3",
        ".m4a",
        ".aac",
        ".amr",
        ".3gp",
        ".3gpp",
        ".ogg",
        ".oga",
        ".opus",
        ".flac",
        ".webm",
    }
)

_AUDIO_CONTAINER_MIME_TYPES = frozenset(
    {
        "video/3gpp",
        "video/3gpp2",
        "video/mp4",
        "video/quicktime",
        "video/webm",
    }
)

SUPPORTED_AUDIO_UPLOAD_MIME_TYPES = frozenset(
    {
        "audio/aac",
        "audio/amr",
        "audio/amr-wb",
        "audio/3gpp",
        "audio/3gpp2",
        "audio/flac",
        "audio/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/opus",
        "audio/vnd.wave",
        "audio/wav",
        "audio/webm",
        "audio/x-aac",
        "audio/x-amr",
        "audio/x-flac",
        "audio/x-m4a",
        "audio/x-wav",
    }
)


def validate_reference_audio_upload(upload: UploadFile) -> None:
    """Reject clearly unsupported uploads before they enter the task queue.

    MIME and filename checks are intentionally only an early filter: mobile
    browsers are inconsistent and may report a valid recording as
    ``application/octet-stream`` or a container ``video/*`` MIME. The worker
    performs the authoritative ffprobe audio-stream validation.
    """

    filename = str(upload.filename or "").strip()
    suffix = Path(filename).suffix.lower()
    content_type = str(upload.content_type or "").split(";", 1)[0].strip().lower()
    has_explicit_audio_mime = content_type in SUPPORTED_AUDIO_UPLOAD_MIME_TYPES or content_type in _AUDIO_CONTAINER_MIME_TYPES
    if suffix and suffix not in SUPPORTED_AUDIO_UPLOAD_EXTENSIONS:
        supported = "WAV、MP3、M4A、AAC、AMR、3GP、OGG、OPUS、FLAC、WEBM"
        raise HTTPException(
            status_code=415,
            detail={"code": "audio_format_unsupported", "message": f"不支持该录音格式，请上传 {supported} 音频"},
        )
    # A known extension proceeds to authoritative ffprobe validation. Android
    # recorders frequently label AMR/3GP as text/plain or vendor-specific MIME.
    if suffix in SUPPORTED_AUDIO_UPLOAD_EXTENSIONS:
        return
    if not suffix and not has_explicit_audio_mime:
        raise HTTPException(
            status_code=415,
            detail={"code": "audio_format_unsupported", "message": "无法确认录音格式，请选择带文件类型的手机录音"},
        )

    return
