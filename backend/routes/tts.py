"""
TTS routes.

Supported engines:
1. IndexTTS2 V2
2. OmniVoice-backed V3
"""

from __future__ import annotations

import json
import hashlib
import logging
import math
import re
import shutil
import time
import uuid
import wave
from datetime import datetime
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.deps import (
    acquire_project_write_lease,
    get_current_user_id,
    get_task_manager,
    release_project_write_lease,
    require_project_mutable,
    require_sensitive_consent,
    resolve_user_file_path,
)
from app.api.audio_upload_validation import validate_reference_audio_upload
from app.api.schemas.task import TaskCreated
from app.api.task_manager import current_task_claim_generation, task_log
from app.api.task_registry import register_task_handler
from app.api.upload_limits import AUDIO_UPLOAD_MAX_BYTES, copy_upload_to_path, ensure_content_length_within
from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.gpu_resource_manager import GpuTaskSlotTimeout, gpu_task
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user
from app.services.project_service import ProjectService
from app.services.reference_audio_normalizer import probe_audio, transcode_to_compatible_wav
from app.services.emotion_reference_service import EmotionReferenceService
from app.services.voice_library_service import VoiceLibraryService
from libs.kb_utils.tts_service import get_tts_service


router = APIRouter(prefix="/api/tts", tags=["TTS"])
voice_library_service = VoiceLibraryService()
emotion_reference_service = EmotionReferenceService()
project_service = ProjectService()
logger = logging.getLogger(__name__)
_MIN_DIRECT_REFERENCE_SECONDS = 3.0
_V3_MAX_DIRECT_REFERENCE_SECONDS = 10.0
_HAN_CHARACTER_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_CHARACTER_PATTERN = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")


def _safe_path_segment(value: str, fallback: str = "file") -> str:
    forbidden = set('<>:"/\\|?*')
    safe = "".join("-" if ch in forbidden or ord(ch) < 32 else ch for ch in str(value or "").strip()).strip(" .-")
    return safe or fallback


def _safe_user_segment(user_id: str) -> str:
    resolved = normalize_user_id(user_id)
    safe = _safe_path_segment(resolved, "user")[:48].strip(" .-") or "user"
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:8]
    return safe if resolved == DEFAULT_USER_ID else f"{safe}-{digest}"


def _resolve_tts_reference_path(value: str | None, user_id: str, label: str) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.lower().startswith(("http://", "https://")):
        return raw
    return str(resolve_user_file_path(raw, user_id, label=label))


def _resolve_v3_language_for_text(language: str | None, text: str) -> str | None:
    """Ignore a stale English selection when the current copy is predominantly Chinese."""
    requested = str(language or "").strip()
    if not requested or requested.casefold() == "auto":
        return None
    if requested.casefold() not in {"english", "en"}:
        return requested

    source_text = str(text or "")
    han_count = len(_HAN_CHARACTER_PATTERN.findall(source_text))
    latin_count = len(_LATIN_CHARACTER_PATTERN.findall(source_text))
    if han_count >= 2 and han_count >= latin_count:
        logger.warning(
            "Ignoring stale OmniVoice English language for predominantly Chinese text "
            "(han=%s, latin=%s)",
            han_count,
            latin_count,
        )
        return None
    return requested


def _ensure_direct_tts_reference_duration(ref_audio_path: str | None) -> float | None:
    """Reject an unsafe direct reference before any GPU model is loaded."""
    raw_path = str(ref_audio_path or "").strip()
    if not raw_path:
        return None
    if raw_path.lower().startswith(("http://", "https://")):
        raise ValueError("暂不支持远程参考音频链接，请先将音频上传到当前账号后再生成配音")
    duration = probe_audio(raw_path).duration_seconds
    if duration is None:
        raise ValueError("无法读取参考音频时长，请重新上传有效音频")
    if duration < _MIN_DIRECT_REFERENCE_SECONDS:
        raise ValueError(
            f"参考音频时长为 {duration:.1f} 秒，少于 {_MIN_DIRECT_REFERENCE_SECONDS:.0f} 秒最低要求；"
            "请使用 3–10 秒的清晰单人人声"
        )
    if duration > _V3_MAX_DIRECT_REFERENCE_SECONDS:
        raise ValueError(
            f"参考音频时长为 {duration:.1f} 秒，超过 {_V3_MAX_DIRECT_REFERENCE_SECONDS:.0f} 秒安全上限；"
            "请使用 3–10 秒的清晰单人人声"
        )
    return duration


def _require_v3_reference_text(_mode: str, ref_audio_path: str | None, prompt_text: str | None) -> None:
    """Prevent OmniVoice from loading its internal GPU ASR inside a TTS slot."""
    if str(ref_audio_path or "").strip() and not str(prompt_text or "").strip():
        raise ValueError("音色缺少与参考音频匹配的文案，请重新添加音色并开启参考文本识别")


def _prepare_direct_v3_reference_text(ref_audio_path: str | None, prompt_text: str | None) -> str:
    """Fill a missing direct-reference transcript on CPU before TTS takes a GPU slot."""
    resolved_text = str(prompt_text or "").strip()
    raw_path = str(ref_audio_path or "").strip()
    if not raw_path or resolved_text:
        return resolved_text
    if raw_path.lower().startswith(("http://", "https://")):
        raise ValueError("参考音频请先上传到当前账号后再生成配音")
    return voice_library_service.transcribe_tts_reference_on_cpu(raw_path)


def _tts_upload_dir(user_id: str) -> Path:
    base = get_data_dir() / "tts_uploads"
    resolved = normalize_user_id(user_id)
    target = base if resolved == DEFAULT_USER_ID else base / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _tts_output_dir(user_id: str) -> Path:
    base = get_data_dir() / "tts_outputs"
    resolved = normalize_user_id(user_id)
    target = base if resolved == DEFAULT_USER_ID else base / "_users" / _safe_user_segment(resolved)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _validate_generated_tts_audio(output_path: str | Path) -> float:
    """Reject empty/header-only WAV files before a task is marked completed."""
    path = Path(output_path)
    try:
        if not path.is_file() or path.stat().st_size <= 44:
            raise ValueError("audio file is empty")
        with wave.open(str(path), "rb") as audio:
            frame_count = int(audio.getnframes() or 0)
            sample_rate = int(audio.getframerate() or 0)
        if frame_count <= 0 or sample_rate <= 0:
            raise ValueError("audio file contains no samples")
        duration = frame_count / sample_rate
        if duration < 0.05:
            raise ValueError("audio duration is too short")
        return duration
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise RuntimeError("生成的配音为空或无法读取，请重新生成") from exc


def _claim_standalone_tts_output(output_path: str, user_id: str) -> Path:
    source = Path(output_path)
    _validate_generated_tts_audio(source)
    resolved_user_id = normalize_user_id(user_id)
    if resolved_user_id == DEFAULT_USER_ID:
        return source
    target = _tts_output_dir(resolved_user_id) / source.name
    if source.resolve() != target.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    return target


def _clamp_task_progress(progress: float) -> float:
    return max(0.0, min(1.0, float(progress)))


_TTS_SUBMITTED_PROGRESS = 0.02
_TTS_PREPARE_START = 0.05
_TTS_PREPARE_END = 0.10
_TTS_MODEL_LOADING_PROGRESS = 0.10
_TTS_GENERATION_START = 0.30
_TTS_GENERATION_END = 0.90
_TTS_SAVING_PROGRESS = 0.95
_TTS_RESULT_SAVED_PROGRESS = 0.98
_TTS_PROGRESS_BUCKET_SIZE = 20
_TTS_PROGRESS_LOG_MIN_INTERVAL_SECONDS = 5.0
_TTS_SEGMENT_RE = re.compile(r"speech\s+synthesis\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE)
_TTS_GPU_TASK_MAX_ATTEMPTS = 3


def _map_tts_v2_model_progress(
    progress: object,
    previous_progress: float = _TTS_GENERATION_START,
) -> float | None:
    """Map IndexTTS model progress into the generation slice of the full task."""
    try:
        numeric_progress = float(progress)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(numeric_progress):
        return None

    mapped_progress = _TTS_GENERATION_START + (
        _clamp_task_progress(numeric_progress)
        * (_TTS_GENERATION_END - _TTS_GENERATION_START)
    )
    previous = max(
        _TTS_GENERATION_START,
        min(_TTS_GENERATION_END, float(previous_progress)),
    )
    return max(previous, mapped_progress)


def _normalize_tts_progress_message(desc: str) -> str:
    raw = str(desc or "").strip()
    lowered = raw.lower()
    if not raw:
        return "正在生成配音"
    if "加载音色参考" in raw or "auto-transcrib" in lowered:
        return "正在准备声音参考"
    if ("omnivoice" in lowered or "cosyvoice3" in lowered) and ("模型推理" in raw or "generat" in lowered):
        return "正在生成配音（该阶段约需 10-30 秒）"
    if "准备生成语音" in raw or (
        ("omnivoice" in lowered or "cosyvoice3" in lowered)
        and ("加载" in raw or "load" in lowered or "transcrib" in lowered or "准备" in raw)
    ):
        return "正在准备音色参考"
    if "合成音频" in raw or "音频保存" in raw:
        return "正在保存配音结果"
    if "save" in lowered or "saving" in lowered:
        return "正在保存配音结果"
    if any(
        marker in lowered
        for marker in ("text", "gpt", "latent", "diffusion", "speech synthesis", "bigvgan", "decode", "start")
    ) or "模型推理" in raw:
        return "正在生成配音"
    return "正在生成配音"


def _next_tts_step(message: str) -> str:
    if "准备" in message or "加载" in message:
        return "生成配音"
    if "生成" in message:
        return "保存配音结果"
    if "保存" in message or "同步" in message:
        return "完成"
    return "继续处理"


def _update_task_progress(
    task_id: str,
    progress: float | None = None,
    message: str = "",
    next_message: str = "",
    progress_visible: bool = False,
) -> bool:
    try:
        updates = {"progress_visible": progress_visible}
        if progress is not None:
            updates["progress"] = _clamp_task_progress(progress)
        if message:
            updates["message"] = message
        if next_message:
            updates["next_message"] = next_message
        get_task_manager()._update_task(task_id, **updates)
        return True
    except Exception:
        logger.warning("TTS progress update skipped for task %s", task_id, exc_info=True)
        return False


def _build_tts_progress_callback(
    task_id: str,
    show_progress_bar: bool,
):
    last_mapped_progress = _TTS_GENERATION_START
    last_user_progress_bucket = int(_TTS_GENERATION_START * 100) // _TTS_PROGRESS_BUCKET_SIZE * _TTS_PROGRESS_BUCKET_SIZE
    last_user_progress_log_time: float | None = None
    segment_index: int | None = None
    segment_count: int | None = None

    def report(progress=None, desc: str = "") -> None:
        nonlocal last_mapped_progress, last_user_progress_bucket, last_user_progress_log_time
        nonlocal segment_index, segment_count
        message = _normalize_tts_progress_message(desc)
        mapped_progress = _map_tts_v2_model_progress(progress, last_mapped_progress)
        if mapped_progress is not None:
            last_mapped_progress = mapped_progress

        segment_match = _TTS_SEGMENT_RE.search(str(desc or ""))
        if segment_match:
            segment_index = int(segment_match.group(1))
            segment_count = int(segment_match.group(2))

        percent: int | None = None
        status_message = message
        if mapped_progress is not None and "生成配音" in message:
            percent = max(0, min(99, int(round(mapped_progress * 100))))
            status_message = f"正在生成配音 {percent}%"
            if "该阶段约需 10-30 秒" in message:
                status_message += "（该阶段约需 10-30 秒）"
            if segment_index is not None and segment_count:
                status_message += f"（第 {segment_index}/{segment_count} 段）"
        _update_task_progress(
            task_id,
            mapped_progress,
            status_message,
            _next_tts_step(status_message),
            progress_visible=show_progress_bar,
        )

        if percent is None:
            return

        bucket = (percent // _TTS_PROGRESS_BUCKET_SIZE) * _TTS_PROGRESS_BUCKET_SIZE
        if bucket <= last_user_progress_bucket or bucket >= 100:
            return
        now = time.monotonic()
        if (
            last_user_progress_log_time is not None
            and now - last_user_progress_log_time < _TTS_PROGRESS_LOG_MIN_INTERVAL_SECONDS
        ):
            return

        event_message = f"正在生成配音 {percent}%"
        if segment_index is not None and segment_count:
            event_message += f"（第 {segment_index}/{segment_count} 段）"
        try:
            task_log(
                "生成进度",
                event_message,
                fields={
                    "source": "tts_progress_callback",
                    "model_progress": progress,
                    "segment_index": segment_index,
                    "segment_count": segment_count,
                },
                progress=mapped_progress,
                progress_visible=show_progress_bar,
                task_id=task_id,
            )
        except Exception:
            logger.warning("TTS progress milestone skipped for task %s", task_id, exc_info=True)
            return
        last_user_progress_bucket = bucket
        last_user_progress_log_time = now

    return report


def _prepare_tts_model_for_task(
    task_id: str,
    engine: str,
    *,
    low_vram: bool = True,
    tts_service=None,
) -> bool:
    """Load the process-local TTS singleton before inference and expose cold-start progress."""
    prepare_engine = getattr(tts_service, "_prepare_engine", None)
    if callable(prepare_engine):
        prepare_engine(engine)
    if engine == "indextts2":
        from libs.voicevloning.indextts2 import inference_v2

        ready = (
            getattr(inference_v2, "_tts_v2_instance", None) is not None
            and getattr(inference_v2, "_tts_v2_low_vram", None) == bool(low_vram)
        )
        loader = lambda: inference_v2.get_tts_v2_instance(low_vram=bool(low_vram))
    elif engine == "cosyvoice3":
        from libs.voicevloning.omnivoice import inference as omnivoice_inference

        ready = getattr(omnivoice_inference, "_omnivoice_instance", None) is not None
        loader = omnivoice_inference.get_omnivoice_instance
    else:
        raise ValueError(f"Unsupported TTS engine: {engine}")

    if not ready:
        _update_task_progress(
            task_id,
            progress=_TTS_MODEL_LOADING_PROGRESS,
            message="正在加载语音模型（首次约需 30-60 秒）",
            next_message="生成配音",
            progress_visible=True,
        )
        task_log(
            "加载模型",
            "正在加载语音模型（首次约需 30-60 秒）",
            fields={"engine": engine, "cold_start": True},
            progress=_TTS_MODEL_LOADING_PROGRESS,
            progress_visible=True,
            task_id=task_id,
        )
        started_at = time.monotonic()
        loader()
        elapsed_seconds = max(0.0, time.monotonic() - started_at)
        ready_message = "语音模型加载完成，开始生成配音"
        ready_stage = "模型就绪"
        fields = {"engine": engine, "cold_start": True, "load_seconds": round(elapsed_seconds, 3)}
    else:
        ready_message = "开始生成配音（该阶段约需 10-30 秒）"
        ready_stage = "开始生成"
        fields = {"engine": engine, "cold_start": False}

    _update_task_progress(
        task_id,
        progress=_TTS_GENERATION_START,
        message=ready_message,
        next_message="保存配音结果",
        progress_visible=True,
    )
    task_log(
        ready_stage,
        ready_message,
        fields=fields,
        progress=_TTS_GENERATION_START,
        progress_visible=True,
        task_id=task_id,
    )
    return not ready


def _voice_reference_text(entry: dict | None) -> str:
    """Return the stored voice transcript across service/API field shapes."""
    if not isinstance(entry, dict):
        return ""
    return str(entry.get("referenceText") or entry.get("reference_text") or "").strip()


class TTSRequestV2(BaseModel):
    ref_audio_url: str = Field(..., description="Reference audio path; remote URLs are not supported")
    project_name: Optional[str] = Field(None, description="Project name for syncing generated audio")
    text: str = Field(..., description="Text to synthesize", min_length=1)
    speaking_speed: float = Field(1.0, ge=0.1, le=2.0, description="Speaking speed")
    volume: float = Field(1.0, ge=0.0, le=5.0, description="Volume multiplier")
    emo_vector: Optional[List[float]] = Field(None, description="8-d emotion vector")
    emo_audio_url: Optional[str] = Field(None, description="Emotion reference audio path or URL")
    emo_alpha: float = Field(1.0, ge=0.0, le=1.0, description="Emotion strength")
    low_vram: bool = Field(True, description="Low VRAM mode")


class TTSRequestV3(BaseModel):
    ref_audio_url: str = Field("", description="Reference audio path; remote URLs are not supported")
    project_name: Optional[str] = Field(None, description="Project name for syncing generated audio")
    text: str = Field(..., description="Text to synthesize", min_length=1)
    prompt_text: str = Field("", description="Prompt text for zero-shot mode")
    speed: float = Field(1.0, ge=0.1, le=2.0, description="Speaking speed")
    volume: float = Field(1.0, ge=0.0, le=5.0, description="Volume multiplier")
    mode: Literal["auto", "zero_shot", "cross_lingual", "instruct"] = Field("zero_shot", description="Inference mode")
    instruct_text: str = Field("", description="Instruction text")
    dialect: Optional[str] = Field(None, description="Dialect name")
    language: Optional[str] = Field(None, description="OmniVoice language code; empty or auto lets the model infer")


class TTSLibraryRequestV3(BaseModel):
    voice_id: str = Field("", description="Voice library entry id")
    project_name: Optional[str] = Field(None, description="Project name for syncing generated audio")
    text: str = Field(..., description="Text to synthesize", min_length=1)
    prompt_text: str = Field("", description="Prompt text for zero-shot mode")
    speed: float = Field(1.0, ge=0.1, le=2.0, description="Speaking speed")
    volume: float = Field(1.0, ge=0.0, le=5.0, description="Volume multiplier")
    mode: Literal["auto", "zero_shot", "cross_lingual", "instruct"] = Field("zero_shot", description="Inference mode")
    instruct_text: str = Field("", description="Instruction text")
    dialect: Optional[str] = Field(None, description="Dialect name")
    language: Optional[str] = Field(None, description="OmniVoice language code; empty or auto lets the model infer")


class TTSLibraryRequestV2(BaseModel):
    voice_id: str = Field(..., description="Voice library entry id")
    project_name: Optional[str] = Field(None, description="Project name for syncing generated audio")
    text: str = Field(..., description="Text to synthesize", min_length=1)
    speaking_speed: float = Field(1.0, ge=0.1, le=2.0, description="Speaking speed")
    volume: float = Field(1.0, ge=0.0, le=5.0, description="Volume multiplier")
    emo_vector: Optional[List[float]] = Field(None, description="8-d emotion vector")
    emotion_reference_id: Optional[str] = Field(None, description="Emotion reference entry id")
    emo_alpha: float = Field(1.0, ge=0.0, le=1.0, description="Emotion strength")
    low_vram: bool = Field(True, description="Low VRAM mode")


class TTSResponse(BaseModel):
    audio_url: str = Field(..., description="Generated audio URL")
    engine: str = Field(..., description="Engine name")
    duration: Optional[float] = Field(None, description="Audio duration in seconds")
    project_audio_path: Optional[str] = Field(None, description="Synced project audio path")


class DialectsResponse(BaseModel):
    dialects: List[str] = Field(..., description="Supported dialect names")


class LanguagesResponse(BaseModel):
    languages: List[dict] = Field(..., description="Supported OmniVoice language options")


def _sync_generated_audio_to_project(project_name: str, source_path: str, engine: str, user_id: str = DEFAULT_USER_ID) -> Path:
    resolved_user_id = normalize_user_id(user_id)
    output_dir = project_service.get_output_dir(project_name, 1, resolved_user_id)
    source = Path(source_path)
    _validate_generated_tts_audio(source)
    target = output_dir / f"tts_audio{source.suffix.lower() or '.wav'}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    project_service.upsert_project_file(
        project_name,
        "step2_tts",
        "tts_audio",
        str(target),
        original_name=target.name,
        mime_type="audio/wav",
        size_bytes=target.stat().st_size,
        metadata={"engine": engine},
        user_id=resolved_user_id,
    )
    return target


def _build_tts_processing_updates(
    *,
    task_id: str,
    engine: str,
    source_text: str,
    voice_id: str = "",
    voice_name: str = "",
    speaking_speed: Optional[float] = None,
    volume: Optional[float] = None,
    prompt_text: str = "",
    v3_mode: str = "",
    instruct_text: str = "",
    dialect: str = "",
    v3_language: Optional[str] = None,
    emotion_reference_id: str = "",
    emotion_vector: Optional[List[float]] = None,
    emotion_alpha: Optional[float] = None,
) -> dict:
    updates = {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": f"tts_{engine}",
        "engine": engine,
        "source_text": source_text,
        "voice_id": voice_id,
        "voice_name": voice_name,
        "generated_audio_url": "",
        "generated_engine": "",
        "generated_duration": None,
        "project_audio_path": "",
        "generated_at": None,
        "error_message": "",
    }
    if speaking_speed is not None:
        updates["speaking_speed"] = speaking_speed
    if volume is not None:
        updates["volume"] = volume
    if prompt_text:
        updates["prompt_text"] = prompt_text
    if v3_mode:
        updates["v3_mode"] = v3_mode
    if instruct_text:
        updates["instruct_text"] = instruct_text
    if dialect:
        updates["dialect"] = dialect
    if v3_language is not None:
        updates["v3_language"] = v3_language
    if emotion_reference_id:
        updates["emotion_reference_id"] = emotion_reference_id
    if emotion_vector is not None:
        updates["emotion_vector"] = emotion_vector
    if emotion_alpha is not None:
        updates["emotion_alpha"] = emotion_alpha
    return updates


def _resolve_tts_claim_generation(
    task_id: str,
    claim_generation: Optional[dict] = None,
) -> dict:
    raw = (
        current_task_claim_generation()
        if claim_generation is None
        else dict(claim_generation)
    )
    bound_task_id = str(raw.get("task_id") or "").strip()
    if bound_task_id and bound_task_id != str(task_id or "").strip():
        raise RuntimeError("TTS task claim context does not match the project task")
    attempts = int(raw.get("attempts") or 0)
    return {
        "worker_id": str(raw.get("worker_id") or "").strip(),
        "attempts": attempts if attempts > 0 else None,
        "fair_claim_started_at": str(
            raw.get("fair_claim_started_at") or ""
        ).strip(),
    }


def _finalize_tts_project_state(
    project_name: str,
    task_id: str,
    engine: str,
    request_payload: dict,
    result: dict,
    user_id: str = DEFAULT_USER_ID,
    *,
    claim_generation: Optional[dict] = None,
) -> bool:
    generation = _resolve_tts_claim_generation(task_id, claim_generation)
    updated, _project = project_service.compare_and_update_step(
        project_name,
        "step2_tts",
        expected_fields={"task_id": task_id},
        updates={
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": task_id,
            "task_type": f"tts_{engine}",
            "generated_audio_url": result.get("audio_url", ""),
            "generated_engine": result.get("engine", engine),
            "generated_duration": result.get("duration"),
            "project_audio_path": result.get("project_audio_path", ""),
            "generated_at": int(datetime.now().timestamp() * 1000),
            "error_message": "",
        },
        user_id=normalize_user_id(user_id),
        reconcile_task_id=task_id,
        allowed_existing_task_statuses=("running", "failed"),
        reconcile_worker_id=generation["worker_id"],
        reconcile_attempts=generation["attempts"],
        reconcile_fair_claim_started_at=generation["fair_claim_started_at"],
    )
    if not updated:
        logger.info(
            "Skip stale TTS project completion task=%s project=%s",
            task_id,
            project_name,
        )
    return updated


def _fail_tts_project_state(
    project_name: str,
    task_id: str,
    engine: str,
    request_payload: dict,
    error_message: str,
    user_id: str = DEFAULT_USER_ID,
    *,
    require_task_record: bool = True,
    claim_generation: Optional[dict] = None,
) -> bool:
    # Project state is restored directly by desktop/mobile clients after a
    # refresh.  Never persist raw worker exceptions here: they may contain
    # CUDA diagnostics, model paths or other server-only details.
    resolved_user_id = normalize_user_id(user_id)
    safe_error_message = _friendly_tts_project_error(error_message)
    generation = _resolve_tts_claim_generation(task_id, claim_generation)
    updated, _project = project_service.compare_and_update_step(
        project_name,
        "step2_tts",
        expected_fields={"task_id": task_id},
        updates={
            **request_payload,
            "completed": False,
            "status": "error",
            "task_id": task_id,
            "task_type": f"tts_{engine}",
            "error_message": safe_error_message,
        },
        user_id=resolved_user_id,
        reconcile_task_id=task_id if require_task_record else "",
        allowed_existing_task_statuses=("running", "failed") if require_task_record else (),
        reconcile_worker_id=generation["worker_id"] if require_task_record else "",
        reconcile_attempts=generation["attempts"] if require_task_record else None,
        reconcile_fair_claim_started_at=(
            generation["fair_claim_started_at"] if require_task_record else ""
        ),
    )
    if not updated:
        logger.info(
            "Skip stale TTS project failure task=%s project=%s",
            task_id,
            project_name,
        )
    return updated


def _tts_gpu_timeout_has_retry_remaining(task_id: str) -> bool:
    """Return whether TaskManager should requeue this exact running attempt."""

    info = get_task_manager().get(str(task_id or ""))
    if info is None:
        return False
    status = getattr(info, "status", "")
    status_value = str(getattr(status, "value", status) or "").strip().lower()
    return bool(
        status_value == "running"
        and int(getattr(info, "attempts", 0) or 0)
        < max(int(getattr(info, "max_attempts", 1) or 1), 1)
    )


def _record_final_tts_gpu_admission_failure(
    task_id: str,
    payload: dict,
    engine: str,
    error: GpuTaskSlotTimeout,
) -> None:
    """Close project state only when the bounded infrastructure retries end."""

    if _tts_gpu_timeout_has_retry_remaining(task_id):
        logger.warning(
            "TTS GPU admission timed out; TaskManager will requeue task=%s engine=%s",
            task_id,
            engine,
        )
        return
    _record_tts_reference_preparation_failure(task_id, payload, engine, error)


def _friendly_tts_project_error(error: object) -> str:
    """Return an actionable TTS error that is safe to persist and display."""
    raw = str(error or "").strip()
    lower = raw.casefold()

    if any(
        marker in lower
        for marker in (
            "insufficient free gpu memory",
            "memory admission",
            "free_mb=",
        )
    ):
        return "显存资源持续未能释放，系统已自动重试。请等待 1–2 分钟后重新生成；若连续失败，请联系管理员清理异常 GPU 任务。"
    if "no compatible gpu slot" in lower:
        return "GPU 任务排队时间过长。请先确认任务中心里的其他生成任务已结束再重试；若当前没有其他任务，请联系管理员检查 GPU Worker。"
    if (
        "out of memory" in lower
        or "cuda" in lower
        or "显存" in raw
        or "内存不足" in raw
    ):
        return "生成资源暂时不足，系统已自动回收资源，请稍后重新生成。若仍失败，请重新处理所选音色。"
    if (
        ("reference" in lower and "too long" in lower)
        or "参考音频过长" in raw
        or ("参考音频时长" in raw and "安全上限" in raw)
    ):
        return "所选音色的参考音频过长，请重新处理该音色，保留 3–10 秒清晰人声后再生成。"
    if (
        "缺少与参考音频匹配的文案" in raw
        or "缺少匹配的参考文本" in raw
        or "参考文本识别" in raw
    ):
        return "所选音色缺少匹配的参考文案，请重新处理或重新添加该音色，并开启参考文本识别。"
    if (
        "未能识别参考音频" in raw
        or "未识别到有效人声" in raw
        or "清晰人声" in raw
    ):
        return "未能从所选音色中识别到清晰人声，请重新添加一段 3–10 秒的清晰单人人声。"
    if (
        ("emotion" in lower or "情感参考" in raw)
        and ("not found" in lower or "missing" in lower or "不存在" in raw)
    ):
        return "所选情感参考当前不可用，请重新选择后再试。"
    if (
        ("voice" in lower or "音色" in raw)
        and ("not found" in lower or "missing" in lower or "不存在" in raw)
    ):
        return "所选音色当前不可用，请重新选择音色后再试。"
    if "timeout" in lower or "timed out" in lower or "超时" in raw:
        return "本次配音生成等待时间过长，请稍后重新生成。"
    if (
        "onnx" in lower
        or "模型" in raw
        or (
            "model" in lower
            and any(marker in lower for marker in ("unavailable", "not found", "failed", "load", "import", "initializ"))
        )
    ):
        return "声音引擎暂时没有准备好，请稍后重试；如果仍然失败，请联系管理员。"
    if ("text" in lower and ("empty" in lower or "invalid" in lower)) or "文案为空" in raw:
        return "配音文案无效，请检查文案内容后重新生成。"
    if any(marker in lower for marker in ("network", "connection", "fetch")) or "网络" in raw or "连接" in raw:
        return "网络连接暂时不稳定，请稍后重新生成。"
    return "生成配音时遇到问题，请稍后重新生成；如果仍然失败，请联系管理员。"


def _record_tts_reference_preparation_failure(
    task_id: str,
    payload: dict,
    engine: str,
    error: BaseException,
    *,
    claim_generation: Optional[dict] = None,
) -> bool:
    """Keep project step state recoverable when pre-slot reference work fails."""
    project_name = str(payload.get("project_name") or "").strip()
    if not project_name:
        return False
    user_id = normalize_user_id(payload.get("user_id"))
    processing_kwargs = dict(
        task_id=task_id,
        engine=engine,
        source_text=str(payload.get("text") or ""),
        voice_id=str(payload.get("voice_id") or ""),
        voice_name=str(payload.get("voice_name") or ""),
        volume=float(payload.get("volume") or 1.0),
    )
    if engine == "indextts2":
        processing_kwargs.update(
            speaking_speed=float(payload.get("speaking_speed") or 1.0),
            emotion_reference_id=str(payload.get("emotion_reference_id") or ""),
            emotion_vector=payload.get("emo_vector"),
            emotion_alpha=float(payload.get("emo_alpha") or 1.0),
        )
    else:
        processing_kwargs.update(
            speaking_speed=float(payload.get("speed") or 1.0),
            prompt_text=str(payload.get("prompt_text") or ""),
            v3_mode=str(payload.get("mode") or ""),
            instruct_text=str(payload.get("instruct_text") or ""),
            dialect=str(payload.get("dialect") or ""),
            v3_language=str(payload.get("language") or ""),
        )
    request_payload = _build_tts_processing_updates(**processing_kwargs)
    return _fail_tts_project_state(
        project_name,
        task_id,
        engine,
        request_payload,
        str(error),
        user_id,
        claim_generation=claim_generation,
    )


def reconcile_terminal_tts_project_failure(task_info: object) -> bool:
    """Idempotently close a failed V2/V3 project task that never reached its handler.

    ``TaskManager`` calls this only after the exact terminal task CAS wins.  The
    project update is independently fenced by user/project/step/task ownership,
    so an old device or worker cannot overwrite a newer generation.
    """

    raw_status = getattr(task_info, "status", "")
    status = str(getattr(raw_status, "value", raw_status) or "").strip().lower()
    task_id = str(getattr(task_info, "task_id", "") or "").strip()
    task_type = str(getattr(task_info, "task_type", "") or "").strip()
    handler_name = str(getattr(task_info, "handler_name", "") or "").strip()
    step_key = str(getattr(task_info, "step_key", "") or "").strip()
    project_name = str(getattr(task_info, "project_name", "") or "").strip()
    user_id = normalize_user_id(getattr(task_info, "user_id", ""))
    engine_by_task_type = {
        "tts_v2_library_clone": "indextts2",
        "tts_v3_library_clone": "cosyvoice3",
    }
    engine = engine_by_task_type.get(task_type) or engine_by_task_type.get(handler_name)
    if (
        status != "failed"
        or not task_id
        or not engine
        or step_key != "step2_tts"
        or not project_name
    ):
        return False

    envelope = getattr(task_info, "payload", None)
    envelope = envelope if isinstance(envelope, dict) else {}
    args = envelope.get("args")
    payload = dict(args[0]) if isinstance(args, list) and args and isinstance(args[0], dict) else {}
    if not payload and "project_name" in envelope:
        payload = dict(envelope)

    payload_project = str(payload.get("project_name") or "").strip()
    payload_user = normalize_user_id(payload.get("user_id"))
    if payload_project != project_name or payload_user != user_id:
        logger.warning(
            "Skip TTS terminal reconciliation with mismatched ownership task=%s",
            task_id,
        )
        return False

    context = getattr(task_info, "context", None)
    context = context if isinstance(context, dict) else {}
    error_code = str(context.get("error_code") or "").strip().upper()
    if error_code == "GPU_MEMORY_ADMISSION_TIMEOUT":
        error_text = "GPU resource wait timed out: insufficient free GPU memory"
    elif error_code == "GPU_SLOT_WAIT_TIMEOUT":
        error_text = "GPU resource wait timed out: no compatible GPU slot"
    else:
        error_text = str(
            context.get("failure_message")
            or getattr(task_info, "error", "")
            or getattr(task_info, "message", "")
            or "TTS task failed before execution"
        )

    authoritative_payload = dict(payload)
    authoritative_payload["project_name"] = project_name
    authoritative_payload["user_id"] = user_id
    terminal_claim_generation = {
        "task_id": task_id,
        "worker_id": str(getattr(task_info, "worker_id", "") or ""),
        "attempts": int(getattr(task_info, "attempts", 0) or 0),
        "fair_claim_started_at": str(
            getattr(task_info, "fair_claim_started_at", "") or ""
        ),
    }
    return _record_tts_reference_preparation_failure(
        task_id,
        authoritative_payload,
        engine,
        RuntimeError(error_text),
        claim_generation=terminal_claim_generation,
    )


@register_task_handler("tts_v2_library_clone", queue_name="gpu")
def _run_clone_voice_v2_library_task(task_id: str, payload: dict) -> dict:
    require_sensitive_consent_for_user(normalize_user_id(payload.get("user_id")))
    prepared_payload = dict(payload)
    voice_id = str(prepared_payload.get("voice_id") or "").strip()
    if voice_id:
        try:
            prepared_payload["_safe_tts_reference"] = voice_library_service.ensure_safe_tts_reference(
                voice_id,
                user_id=normalize_user_id(prepared_payload.get("user_id")),
                require_reference_text=False,
            )
        except Exception as exc:
            _record_tts_reference_preparation_failure(task_id, prepared_payload, "indextts2", exc)
            raise
    try:
        with gpu_task("tts"):
            return _run_clone_voice_v2_library_task_impl(task_id, prepared_payload)
    except GpuTaskSlotTimeout as exc:
        _record_final_tts_gpu_admission_failure(
            task_id,
            prepared_payload,
            "indextts2",
            exc,
        )
        raise


def _run_clone_voice_v2_library_task_impl(task_id: str, payload: dict) -> dict:
    engine = "indextts2"
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    request_payload = _build_tts_processing_updates(
        task_id=task_id,
        engine=engine,
        source_text=str(payload.get("text") or ""),
        voice_id=str(payload.get("voice_id") or ""),
        voice_name=str(payload.get("voice_name") or ""),
        speaking_speed=float(payload.get("speaking_speed") or 1.0),
        volume=float(payload.get("volume") or 1.0),
        emotion_reference_id=str(payload.get("emotion_reference_id") or ""),
        emotion_vector=payload.get("emo_vector"),
        emotion_alpha=float(payload.get("emo_alpha") or 1.0),
    )
    try:
        _update_task_progress(
            task_id,
            progress=_TTS_PREPARE_START,
            message="正在准备音色和情感参考",
            next_message="准备声音参考",
            progress_visible=True,
        )
        task_log(
            "准备",
            "正在准备音色和情感参考",
            fields={"engine": engine, "text_chars": len(str(payload.get("text") or ""))},
            progress=_TTS_PREPARE_START,
            progress_visible=True,
        )
        safe_reference = payload.get("_safe_tts_reference")
        if isinstance(safe_reference, dict):
            ref_audio_path = str(safe_reference.get("audio_path") or "").strip()
        else:
            # Direct unit-level and legacy invocation fallback; registered tasks
            # always inject the guarded reference before entering the TTS slot.
            ref_audio_path = voice_library_service.get_audio_path(str(payload["voice_id"]), user_id=user_id)
        if not ref_audio_path:
            raise ValueError("音色缺少可用的安全参考音频，请重新添加该音色")
        emo_audio_path = None
        if payload.get("emotion_reference_id"):
            emo_audio_path = emotion_reference_service.get_audio_path(str(payload["emotion_reference_id"]), user_id=user_id)
        _update_task_progress(
            task_id,
            progress=_TTS_PREPARE_END,
            message="音色和情感参考准备完成",
            next_message="加载语音模型",
            progress_visible=True,
        )
        task_log(
            "准备完成",
            "音色和情感参考准备完成",
            fields={"engine": engine},
            progress=_TTS_PREPARE_END,
            progress_visible=True,
        )
        tts_service = get_tts_service()
        _prepare_tts_model_for_task(
            task_id,
            engine,
            low_vram=bool(payload.get("low_vram", True)),
            tts_service=tts_service,
        )
        output_path = tts_service.clone_voice_v2(
            ref_audio_path=ref_audio_path,
            text=str(payload["text"]),
            speaking_speed=float(payload.get("speaking_speed") or 1.0),
            volume=float(payload.get("volume") or 1.0),
            emo_vector=payload.get("emo_vector"),
            emo_audio_path=emo_audio_path,
            emo_alpha=float(payload.get("emo_alpha") or 1.0),
            low_vram=bool(payload.get("low_vram", True)),
            progress_callback=_build_tts_progress_callback(task_id, show_progress_bar=True),
        )
        _update_task_progress(
            task_id,
            progress=_TTS_SAVING_PROGRESS,
            message="配音生成完成，正在保存结果",
            next_message="保存配音结果",
            progress_visible=True,
        )
        task_log(
            "保存",
            "配音生成完成，正在保存结果",
            fields={"engine": engine},
            progress=_TTS_SAVING_PROGRESS,
            progress_visible=True,
        )
        project_audio_path = ""
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if project_name:
            synced_path = _sync_generated_audio_to_project(project_name, output_path, engine, user_id)
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        result = {
            "audio_url": audio_url,
            "engine": engine,
            "duration": None,
            "project_audio_path": project_audio_path,
        }
        if project_name:
            _finalize_tts_project_state(project_name, task_id, engine, request_payload, result, user_id)
        _update_task_progress(
            task_id,
            progress=_TTS_RESULT_SAVED_PROGRESS,
            message="配音已完成",
            next_message="完成",
            progress_visible=True,
        )
        task_log(
            "保存完成",
            "配音已完成",
            fields={"engine": engine},
            progress=_TTS_RESULT_SAVED_PROGRESS,
            progress_visible=True,
        )
        return result
    except Exception as exc:
        if project_name:
            _fail_tts_project_state(project_name, task_id, engine, request_payload, str(exc), user_id)
        raise


@register_task_handler("tts_v3_library_clone", queue_name="gpu")
def _run_clone_voice_v3_library_task(task_id: str, payload: dict) -> dict:
    require_sensitive_consent_for_user(normalize_user_id(payload.get("user_id")))
    prepared_payload = dict(payload)
    voice_id = str(prepared_payload.get("voice_id") or "").strip()
    if voice_id:
        try:
            # The service probes/migrates historical long references on CPU. Do
            # it before taking the TTS slot so ASR never becomes hidden VRAM use.
            prepared_payload["_safe_tts_reference"] = voice_library_service.ensure_safe_tts_reference(
                voice_id,
                user_id=normalize_user_id(prepared_payload.get("user_id")),
            )
        except Exception as exc:
            _record_tts_reference_preparation_failure(task_id, prepared_payload, "cosyvoice3", exc)
            raise
    try:
        with gpu_task("tts"):
            return _run_clone_voice_v3_library_task_impl(task_id, prepared_payload)
    except GpuTaskSlotTimeout as exc:
        _record_final_tts_gpu_admission_failure(
            task_id,
            prepared_payload,
            "cosyvoice3",
            exc,
        )
        raise


def _run_clone_voice_v3_library_task_impl(task_id: str, payload: dict) -> dict:
    engine = "cosyvoice3"
    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    voice_id = str(payload.get("voice_id") or "").strip()
    mode = str(payload.get("mode") or "zero_shot").strip() or "zero_shot"
    instruct_text = str(payload.get("instruct_text") or "").strip()
    dialect = str(payload.get("dialect") or "").strip()
    source_text = str(payload.get("text") or "")
    language = _resolve_v3_language_for_text(payload.get("language"), source_text)
    prompt_text = str(payload.get("prompt_text") or "").strip()
    request_payload = _build_tts_processing_updates(
        task_id=task_id,
        engine=engine,
        source_text=source_text,
        voice_id=voice_id,
        voice_name=str(payload.get("voice_name") or ""),
        speaking_speed=float(payload.get("speed") or 1.0),
        volume=float(payload.get("volume") or 1.0),
        prompt_text=prompt_text,
        v3_mode=mode,
        instruct_text=instruct_text,
        dialect=dialect,
        v3_language=language or "",
    )
    try:
        _update_task_progress(
            task_id,
            progress=_TTS_PREPARE_START,
            message="正在准备音色参考",
            next_message="准备声音参考",
            progress_visible=True,
        )
        task_log(
            "准备",
            "正在准备音色参考",
            fields={"engine": engine, "text_chars": len(str(payload.get("text") or "")), "mode": mode},
            progress=_TTS_PREPARE_START,
            progress_visible=True,
        )
        entry = None
        ref_audio_path = ""
        if voice_id:
            entry = voice_library_service.get_entry(voice_id, user_id=user_id)
            if not entry:
                raise FileNotFoundError("Voice library entry not found")
            safe_reference = payload.get("_safe_tts_reference")
            if isinstance(safe_reference, dict):
                ref_audio_path = str(safe_reference.get("audio_path") or "").strip()
                safe_prompt_text = str(safe_reference.get("reference_text") or "").strip()
                if bool(safe_reference.get("reference_optimized")) or not prompt_text:
                    prompt_text = safe_prompt_text
            else:
                # Kept for direct unit-level invocation and legacy callers; the
                # registered task handler always injects a guarded reference.
                ref_audio_path = voice_library_service.get_audio_path(voice_id, user_id=user_id)
                if not prompt_text:
                    prompt_text = _voice_reference_text(entry)
            if not ref_audio_path:
                raise ValueError("音色缺少可用的安全参考音频，请重新添加该音色")
            request_payload["prompt_text"] = prompt_text
            _require_v3_reference_text(mode, ref_audio_path, prompt_text)
            _update_task_progress(
                task_id,
                progress=_TTS_PREPARE_END,
                message="音色参考准备完成",
                next_message="加载语音模型",
                progress_visible=True,
            )
            task_log(
                "准备完成",
                "音色参考准备完成",
                fields={"engine": engine, "mode": mode},
                progress=_TTS_PREPARE_END,
                progress_visible=True,
            )
        elif mode in {"zero_shot", "cross_lingual"}:
            raise ValueError("OmniVoice zero_shot/cross_lingual mode requires a voice reference")
        else:
            _update_task_progress(
                task_id,
                progress=_TTS_PREPARE_END,
                message="声音准备完成",
                next_message="加载语音模型",
                progress_visible=True,
            )
            task_log(
                "准备完成",
                "声音准备完成",
                fields={"engine": engine, "mode": mode},
                progress=_TTS_PREPARE_END,
                progress_visible=True,
            )
        tts_service = get_tts_service()
        _prepare_tts_model_for_task(task_id, engine, tts_service=tts_service)
        output_path = tts_service.clone_voice_v3(
            ref_audio_path=ref_audio_path,
            text=source_text,
            prompt_text=prompt_text,
            speed=float(payload.get("speed") or 1.0),
            volume=float(payload.get("volume") or 1.0),
            mode=mode,
            instruct_text=instruct_text,
            dialect=dialect or None,
            language=language,
            progress_callback=_build_tts_progress_callback(task_id, show_progress_bar=True),
        )
        _update_task_progress(
            task_id,
            progress=_TTS_SAVING_PROGRESS,
            message="配音生成完成，正在保存结果",
            next_message="保存配音结果",
            progress_visible=True,
        )
        task_log(
            "保存",
            "配音生成完成，正在保存结果",
            fields={"engine": engine, "mode": mode},
            progress=_TTS_SAVING_PROGRESS,
            progress_visible=True,
        )
        project_audio_path = ""
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if project_name:
            synced_path = _sync_generated_audio_to_project(project_name, output_path, engine, user_id)
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        result = {
            "audio_url": audio_url,
            "engine": engine,
            "duration": None,
            "project_audio_path": project_audio_path,
        }
        if project_name:
            _finalize_tts_project_state(project_name, task_id, engine, request_payload, result, user_id)
        _update_task_progress(
            task_id,
            progress=_TTS_RESULT_SAVED_PROGRESS,
            message="配音已完成",
            next_message="完成",
            progress_visible=True,
        )
        task_log(
            "保存完成",
            "配音已完成",
            fields={"engine": engine, "mode": mode},
            progress=_TTS_RESULT_SAVED_PROGRESS,
            progress_visible=True,
        )
        return result
    except Exception as exc:
        if project_name:
            _fail_tts_project_state(project_name, task_id, engine, request_payload, str(exc), user_id)
        raise


@router.post("/v2/clone", response_model=TTSResponse)
async def clone_voice_v2(request: TTSRequestV2, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    lease_id = acquire_project_write_lease(request.project_name, user_id, owner_id="http:tts-v2-clone") if request.project_name else ""
    try:
        ref_audio_path = _resolve_tts_reference_path(request.ref_audio_url, user_id, "TTS reference audio")
        emo_audio_path = _resolve_tts_reference_path(request.emo_audio_url, user_id, "TTS emotion audio")
        await run_in_threadpool(_ensure_direct_tts_reference_duration, ref_audio_path)
        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v2,
            ref_audio_path=ref_audio_path,
            text=request.text,
            speaking_speed=request.speaking_speed,
            volume=request.volume,
            emo_vector=request.emo_vector,
            emo_audio_path=emo_audio_path,
            emo_alpha=request.emo_alpha,
            low_vram=request.low_vram,
        )
        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if request.project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                request.project_name,
                output_path,
                "indextts2",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{request.project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        return TTSResponse(audio_url=audio_url, engine="indextts2", project_audio_path=project_audio_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V2 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/v2/library-clone", response_model=TTSResponse)
async def clone_voice_v2_from_library(request: TTSLibraryRequestV2, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    lease_id = acquire_project_write_lease(request.project_name, user_id, owner_id="http:tts-v2-library") if request.project_name else ""
    try:
        safe_reference = await run_in_threadpool(
            voice_library_service.ensure_safe_tts_reference,
            request.voice_id,
            user_id,
            require_reference_text=False,
        )
        ref_audio_path = str(safe_reference.get("audio_path") or "").strip()
        emo_audio_path = None
        if request.emotion_reference_id:
            emo_audio_path = emotion_reference_service.get_audio_path(request.emotion_reference_id, user_id=user_id)

        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v2,
            ref_audio_path=ref_audio_path,
            text=request.text,
            speaking_speed=request.speaking_speed,
            volume=request.volume,
            emo_vector=request.emo_vector,
            emo_audio_path=emo_audio_path,
            emo_alpha=request.emo_alpha,
            low_vram=request.low_vram,
        )
        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if request.project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                request.project_name,
                output_path,
                "indextts2",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{request.project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        return TTSResponse(audio_url=audio_url, engine="indextts2", project_audio_path=project_audio_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V2 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/v2/library-clone-task", response_model=TaskCreated, status_code=202)
async def clone_voice_v2_from_library_task(http_request: Request, request: TTSLibraryRequestV2):
    user_id = require_sensitive_consent(http_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    try:
        entry = voice_library_service.get_entry(request.voice_id, user_id=user_id)
        task_manager = get_task_manager()
        task_payload = request.model_dump()
        task_payload["user_id"] = user_id
        task_payload["voice_name"] = str((entry or {}).get("name") or "")
        task_id = uuid.uuid4().hex[:12]
        processing_updates = _build_tts_processing_updates(
            task_id=task_id,
            engine="indextts2",
            source_text=request.text,
            voice_id=request.voice_id,
            voice_name=str((entry or {}).get("name") or ""),
            speaking_speed=request.speaking_speed,
            volume=request.volume,
            emotion_reference_id=str(request.emotion_reference_id or ""),
            emotion_vector=request.emo_vector,
            emotion_alpha=request.emo_alpha,
        )
        persist_processing_state = None
        if request.project_name:
            persist_processing_state = lambda conn: project_service.update_existing_step_in_transaction(
                conn,
                request.project_name,
                "step2_tts",
                processing_updates,
                user_id,
            )
        try:
            submitted_task_id = task_manager.submit(
                "tts_v2_library_clone",
                _run_clone_voice_v2_library_task,
                task_payload,
                task_context={
                    "user_id": user_id,
                    "project_name": str(request.project_name or ""),
                    "step_key": "step2_tts",
                    "message": "已提交任务，正在排队等待",
                    "next_message": "准备生成配音",
                    "progress": _TTS_SUBMITTED_PROGRESS,
                    "progress_visible": True,
                    "max_attempts": _TTS_GPU_TASK_MAX_ATTEMPTS,
                },
                pass_task_id=True,
                task_id_override=task_id,
                persist_transaction_callback=persist_processing_state,
            )
            if submitted_task_id != task_id:
                raise RuntimeError("TTS task id reservation was not honored")
        except Exception as submission_error:
            if request.project_name:
                _fail_tts_project_state(
                    request.project_name,
                    task_id,
                    "indextts2",
                    processing_updates,
                    str(submission_error),
                    user_id,
                    require_task_record=False,
                )
            raise
        return TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="tts_v2_library_clone",
            project_name=str(request.project_name or ""),
            step_key="step2_tts",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V2 task submission failed: {str(exc)}") from exc


@router.post("/v3/clone", response_model=TTSResponse)
async def clone_voice_v3(request: TTSRequestV3, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    lease_id = acquire_project_write_lease(request.project_name, user_id, owner_id="http:tts-v3-clone") if request.project_name else ""
    try:
        ref_audio_path = _resolve_tts_reference_path(request.ref_audio_url, user_id, "TTS reference audio")
        await run_in_threadpool(_ensure_direct_tts_reference_duration, ref_audio_path)
        prompt_text = await run_in_threadpool(
            _prepare_direct_v3_reference_text,
            ref_audio_path,
            request.prompt_text,
        )
        _require_v3_reference_text(request.mode, ref_audio_path, prompt_text)
        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v3,
            ref_audio_path=ref_audio_path,
            text=request.text,
            prompt_text=prompt_text,
            speed=request.speed,
            volume=request.volume,
            mode=request.mode,
            instruct_text=request.instruct_text,
            dialect=request.dialect,
            language=_resolve_v3_language_for_text(request.language, request.text),
        )
        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if request.project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                request.project_name,
                output_path,
                "cosyvoice3",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{request.project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        return TTSResponse(audio_url=audio_url, engine="cosyvoice3", project_audio_path=project_audio_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V3 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/v3/library-clone", response_model=TTSResponse)
async def clone_voice_v3_from_library(request: TTSLibraryRequestV3, raw_request: Request):
    user_id = require_sensitive_consent(raw_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    lease_id = acquire_project_write_lease(request.project_name, user_id, owner_id="http:tts-v3-library") if request.project_name else ""
    try:
        entry = voice_library_service.get_entry(request.voice_id, user_id=user_id)
        if not entry:
            raise FileNotFoundError("Voice library entry not found")

        safe_reference = await run_in_threadpool(
            voice_library_service.ensure_safe_tts_reference,
            request.voice_id,
            user_id,
        )
        ref_audio_path = str(safe_reference.get("audio_path") or "").strip()
        prompt_text = str(request.prompt_text or "").strip()
        safe_prompt_text = str(safe_reference.get("reference_text") or "").strip()
        if bool(safe_reference.get("reference_optimized")) or not prompt_text:
            prompt_text = safe_prompt_text or _voice_reference_text(entry)
        _require_v3_reference_text(request.mode, ref_audio_path, prompt_text)

        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v3,
            ref_audio_path=ref_audio_path,
            text=request.text,
            prompt_text=prompt_text,
            speed=request.speed,
            volume=request.volume,
            mode=request.mode,
            instruct_text=request.instruct_text,
            dialect=request.dialect,
            language=_resolve_v3_language_for_text(request.language, request.text),
        )
        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if request.project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                request.project_name,
                output_path,
                "cosyvoice3",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{request.project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        return TTSResponse(audio_url=audio_url, engine="cosyvoice3", project_audio_path=project_audio_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V3 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/v3/library-clone-task", response_model=TaskCreated, status_code=202)
async def clone_voice_v3_from_library_task(http_request: Request, request: TTSLibraryRequestV3):
    user_id = require_sensitive_consent(http_request)
    if request.project_name:
        require_project_mutable(request.project_name, user_id)
    try:
        voice_id = str(request.voice_id or "").strip()
        entry = voice_library_service.get_entry(voice_id, user_id=user_id) if voice_id else None
        if voice_id and not entry:
            raise FileNotFoundError("Voice library entry not found")
        if not voice_id and request.mode in {"zero_shot", "cross_lingual"}:
            raise ValueError("OmniVoice zero_shot/cross_lingual mode requires a voice reference")
        task_manager = get_task_manager()
        task_payload = request.model_dump()
        resolved_language = _resolve_v3_language_for_text(request.language, request.text)
        task_payload["language"] = resolved_language or ""
        task_payload["user_id"] = user_id
        task_payload["voice_id"] = voice_id
        task_payload["voice_name"] = str((entry or {}).get("name") or "")
        if voice_id and not str(task_payload.get("prompt_text") or "").strip():
            task_payload["prompt_text"] = _voice_reference_text(entry)
        task_id = uuid.uuid4().hex[:12]
        processing_updates = _build_tts_processing_updates(
            task_id=task_id,
            engine="cosyvoice3",
            source_text=request.text,
            voice_id=voice_id,
            voice_name=str((entry or {}).get("name") or ""),
            speaking_speed=request.speed,
            volume=request.volume,
            prompt_text=str(task_payload.get("prompt_text") or ""),
            v3_mode=request.mode,
            instruct_text=request.instruct_text,
            dialect=str(request.dialect or ""),
            v3_language=resolved_language or "",
        )
        persist_processing_state = None
        if request.project_name:
            persist_processing_state = lambda conn: project_service.update_existing_step_in_transaction(
                conn,
                request.project_name,
                "step2_tts",
                processing_updates,
                user_id,
            )
        try:
            submitted_task_id = task_manager.submit(
                "tts_v3_library_clone",
                _run_clone_voice_v3_library_task,
                task_payload,
                task_context={
                    "user_id": user_id,
                    "project_name": str(request.project_name or ""),
                    "step_key": "step2_tts",
                    "message": "已提交任务，正在排队等待",
                    "next_message": "准备生成配音",
                    "progress": _TTS_SUBMITTED_PROGRESS,
                    "progress_visible": True,
                    "max_attempts": _TTS_GPU_TASK_MAX_ATTEMPTS,
                },
                pass_task_id=True,
                task_id_override=task_id,
                persist_transaction_callback=persist_processing_state,
            )
            if submitted_task_id != task_id:
                raise RuntimeError("TTS task id reservation was not honored")
        except Exception as submission_error:
            if request.project_name:
                _fail_tts_project_state(
                    request.project_name,
                    task_id,
                    "cosyvoice3",
                    processing_updates,
                    str(submission_error),
                    user_id,
                    require_task_record=False,
                )
            raise
        return TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="tts_v3_library_clone",
            project_name=str(request.project_name or ""),
            step_key="step2_tts",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V3 task submission failed: {str(exc)}") from exc


@router.get("/v3/dialects", response_model=DialectsResponse)
async def get_dialects():
    try:
        tts_service = get_tts_service()
        return DialectsResponse(dialects=tts_service.get_supported_dialects())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Get dialects failed: {str(exc)}") from exc


@router.get("/v3/languages", response_model=LanguagesResponse)
async def get_languages():
    try:
        tts_service = get_tts_service()
        return LanguagesResponse(languages=tts_service.get_supported_languages())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Get languages failed: {str(exc)}") from exc


@router.post("/clone", response_model=TTSResponse)
async def clone_voice(request: TTSRequestV2, raw_request: Request):
    return await clone_voice_v2(request, raw_request)


@router.post("/v2/clone-upload", response_model=TTSResponse)
async def clone_voice_v2_upload(
    request: Request,
    ref_audio: UploadFile = File(..., description="Reference audio file"),
    project_name: Optional[str] = Form(None, description="Project name for syncing generated audio"),
    text: str = Form(..., description="Text to synthesize"),
    speaking_speed: float = Form(1.0, description="Speaking speed"),
    volume: float = Form(1.0, description="Volume multiplier"),
    emo_vector: Optional[str] = Form(None, description="Emotion vector JSON"),
    emo_audio: Optional[UploadFile] = File(None, description="Emotion audio file"),
    emo_alpha: float = Form(1.0, description="Emotion strength"),
    low_vram: bool = Form(True, description="Low VRAM mode"),
):
    user_id = require_sensitive_consent(request)
    if project_name:
        require_project_mutable(project_name, user_id)
    ensure_content_length_within(request, AUDIO_UPLOAD_MAX_BYTES * 2, label="TTS audio upload")
    validate_reference_audio_upload(ref_audio)
    if emo_audio is not None:
        validate_reference_audio_upload(emo_audio)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:tts-v2-upload") if project_name else ""
    ref_upload_path: Optional[Path] = None
    ref_audio_path: Optional[Path] = None
    emo_upload_path: Optional[Path] = None
    emo_audio_path: Optional[Path] = None
    try:
        upload_dir = _tts_upload_dir(user_id)

        ref_upload_path = upload_dir / f"{uuid.uuid4().hex}_ref_{_safe_path_segment(ref_audio.filename or 'reference.wav')}"
        ref_audio_path = upload_dir / f"{uuid.uuid4().hex}_ref_normalized.wav"
        copy_upload_to_path(ref_audio, ref_upload_path, AUDIO_UPLOAD_MAX_BYTES, label="Reference audio")
        ref_duration = await run_in_threadpool(_ensure_direct_tts_reference_duration, str(ref_upload_path))
        await run_in_threadpool(
            transcode_to_compatible_wav,
            ref_upload_path,
            ref_audio_path,
            duration_seconds=ref_duration,
        )

        emo_audio_path = None
        if emo_audio:
            emo_upload_path = upload_dir / f"{uuid.uuid4().hex}_emo_{_safe_path_segment(emo_audio.filename or 'emotion.wav')}"
            emo_audio_path = upload_dir / f"{uuid.uuid4().hex}_emo_normalized.wav"
            copy_upload_to_path(emo_audio, emo_upload_path, AUDIO_UPLOAD_MAX_BYTES, label="Emotion audio")
            await run_in_threadpool(transcode_to_compatible_wav, emo_upload_path, emo_audio_path)

        parsed_emo_vector = None
        if emo_vector:
            try:
                parsed_emo_vector = json.loads(emo_vector)
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=400, detail="emo_vector must be valid JSON") from exc

            if not isinstance(parsed_emo_vector, list) or len(parsed_emo_vector) != 8:
                raise HTTPException(status_code=400, detail="emo_vector must be a list of length 8")

            try:
                parsed_emo_vector = [float(value) for value in parsed_emo_vector]
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="emo_vector values must be numeric") from exc

        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v2,
            ref_audio_path=str(ref_audio_path),
            text=text,
            speaking_speed=speaking_speed,
            volume=volume,
            emo_vector=parsed_emo_vector,
            emo_audio_path=str(emo_audio_path) if emo_audio_path else None,
            emo_alpha=emo_alpha,
            low_vram=low_vram,
        )

        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                project_name,
                output_path,
                "indextts2",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"

        return TTSResponse(audio_url=audio_url, engine="indextts2", project_audio_path=project_audio_path)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V2 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)
        if ref_upload_path is not None:
            ref_upload_path.unlink(missing_ok=True)
        if ref_audio_path is not None:
            ref_audio_path.unlink(missing_ok=True)
        if emo_upload_path is not None:
            emo_upload_path.unlink(missing_ok=True)
        if emo_audio_path is not None:
            emo_audio_path.unlink(missing_ok=True)


@router.post("/v3/clone-upload", response_model=TTSResponse)
async def clone_voice_v3_upload(
    request: Request,
    ref_audio: UploadFile = File(..., description="Reference audio file"),
    project_name: Optional[str] = Form(None, description="Project name for syncing generated audio"),
    text: str = Form(..., description="Text to synthesize"),
    prompt_text: str = Form("", description="Prompt text"),
    speed: float = Form(1.0, description="Speaking speed"),
    volume: float = Form(1.0, description="Volume multiplier"),
    mode: str = Form("zero_shot", description="Inference mode"),
    instruct_text: str = Form("", description="Instruction text"),
    dialect: Optional[str] = Form(None, description="Dialect name"),
    language: Optional[str] = Form(None, description="OmniVoice language code"),
):
    user_id = require_sensitive_consent(request)
    if project_name:
        require_project_mutable(project_name, user_id)
    ensure_content_length_within(request, AUDIO_UPLOAD_MAX_BYTES, label="TTS audio upload")
    validate_reference_audio_upload(ref_audio)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:tts-v3-upload") if project_name else ""
    ref_upload_path: Optional[Path] = None
    ref_audio_path: Optional[Path] = None
    try:
        upload_dir = _tts_upload_dir(user_id)

        ref_upload_path = upload_dir / f"{uuid.uuid4().hex}_ref_{_safe_path_segment(ref_audio.filename or 'reference.wav')}"
        ref_audio_path = upload_dir / f"{uuid.uuid4().hex}_ref_normalized.wav"
        copy_upload_to_path(ref_audio, ref_upload_path, AUDIO_UPLOAD_MAX_BYTES, label="Reference audio")
        ref_duration = await run_in_threadpool(_ensure_direct_tts_reference_duration, str(ref_upload_path))
        await run_in_threadpool(
            transcode_to_compatible_wav,
            ref_upload_path,
            ref_audio_path,
            duration_seconds=ref_duration,
        )
        prompt_text = await run_in_threadpool(
            _prepare_direct_v3_reference_text,
            str(ref_audio_path),
            prompt_text,
        )
        _require_v3_reference_text(mode, str(ref_audio_path), prompt_text)

        tts_service = get_tts_service()
        output_path = await run_in_threadpool(
            tts_service.clone_voice_v3,
            ref_audio_path=str(ref_audio_path),
            text=text,
            prompt_text=prompt_text,
            speed=speed,
            volume=volume,
            mode=mode,
            instruct_text=instruct_text,
            dialect=dialect,
            language=_resolve_v3_language_for_text(language, text),
        )
        project_audio_path = None
        audio_url = f"/api/tts/audio/{Path(output_path).name}"
        if project_name:
            synced_path = await run_in_threadpool(
                _sync_generated_audio_to_project,
                project_name,
                output_path,
                "cosyvoice3",
                user_id,
            )
            project_audio_path = str(synced_path)
            audio_url = f"/api/tts/project-audio/{project_name}/{synced_path.name}"
            Path(output_path).unlink(missing_ok=True)
        else:
            standalone_audio_path = _claim_standalone_tts_output(output_path, user_id)
            audio_url = f"/api/tts/audio/{standalone_audio_path.name}"
        return TTSResponse(audio_url=audio_url, engine="cosyvoice3", project_audio_path=project_audio_path)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS V3 generation failed: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)
        if ref_upload_path is not None:
            ref_upload_path.unlink(missing_ok=True)
        if ref_audio_path is not None:
            ref_audio_path.unlink(missing_ok=True)


@router.get("/audio/{filename}")
async def get_audio(filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid audio filename")
    user_id = get_current_user_id(request)
    audio_path = _tts_output_dir(user_id) / safe_filename
    if not audio_path.exists() and normalize_user_id(user_id) == DEFAULT_USER_ID:
        audio_path = get_data_dir() / "tts_outputs" / safe_filename
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    return FileResponse(
        path=str(audio_path),
        media_type="audio/wav",
        filename=safe_filename,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "Vary": "Authorization, Cookie",
            "Accept-Ranges": "bytes",
        },
    )


@router.get("/project-audio/{project_name}/{filename}")
async def get_project_audio(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid audio filename")
    audio_path = project_service.get_output_dir(project_name, 1, get_current_user_id(request)) / safe_filename
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Project audio file not found")

    return FileResponse(
        path=str(audio_path),
        media_type="audio/wav",
        filename=safe_filename,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "Vary": "Authorization, Cookie",
            "Accept-Ranges": "bytes",
        },
    )
