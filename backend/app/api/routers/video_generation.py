"""Digital-human video generation routes."""

from __future__ import annotations

import contextlib
import random
import hashlib
import mimetypes
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from moviepy.editor import AudioFileClip

from app.api.deps import (
    acquire_project_write_lease,
    get_current_user_id,
    get_project_service,
    get_task_manager,
    release_project_write_lease,
    require_project_mutable,
    require_sensitive_consent,
    resolve_user_file_path,
    try_resolve_user_file_path,
)
from app.api.media_response import cacheable_file_response
from app.api.audio_upload_validation import validate_reference_audio_upload
from app.api.schemas.task import TaskCreated
from app.api.task_manager import current_task_claim_generation, task_log
from app.api.task_registry import register_task_handler
from app.api.upload_limits import (
    LIP_SYNC_MAX_INFERENCE_SECONDS,
    METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES,
    copy_upload_to_path,
    ensure_content_length_within,
)
from app.api.schemas.video_generation import (
    VideoGenerationRequest,
    VideoGenerationResponse,
    VideoGenerationTaskRequest,
    VideoGroupInfo,
    VideoGroupListResponse,
)
from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.content_safety_service import get_content_safety_service
from app.services.digital_human_service import get_digital_human_service
from app.services.gpu_resource_manager import direct_gpu_requests_must_use_queue
from app.services.sensitive_consent_guard import require_sensitive_consent_for_user
from app.services.reference_audio_normalizer import probe_audio, transcode_to_compatible_wav
from app.services.video_generation_service import get_video_generation_service
from app.services.video_group_service import get_video_group_service
from libs.kb_utils.video_utils import get_video_info

router = APIRouter(prefix="/api/video-generation", tags=["video-generation"])

project_service = get_project_service()


def _log_metahuman_progress(
    scope: str,
    message: str,
    *,
    user_message: str | None = None,
    fields: dict[str, Any] | None = None,
) -> None:
    visible_message = message if user_message is None else user_message
    print(f"[口播生成][{scope}] {message}", flush=True)
    event_fields = {"scope": str(scope or "")}
    if fields:
        event_fields.update(fields)
    task_log(
        _metahuman_stage_for_message(visible_message),
        visible_message,
        fields=event_fields,
        progress_visible=True,
    )


def _log_metahuman_technical(scope: str, message: str) -> None:
    print(f"[口播生成][{scope}] {message}", flush=True)


def _assert_generated_video_safe(
    video_path: Path,
    *,
    user_id: str,
    source_type: str,
    source_id: str,
) -> None:
    try:
        get_content_safety_service().assert_video_allowed(
            video_path,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            display_name=video_path.name,
        )
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            video_path.unlink()
        raise


def _validate_generated_video_file(
    video_path: Path,
    *,
    expected_duration_seconds: float | None = None,
) -> tuple[float, str, str, int]:
    """Reject empty/truncated containers before they become project media."""

    if not video_path.is_file() or video_path.stat().st_size < 1024:
        raise RuntimeError("Generated video is empty or incomplete")
    fps, resolution, duration, frame_count = get_video_info(str(video_path))
    if fps <= 0 or frame_count <= 0 or resolution == "0x0":
        raise RuntimeError("Generated video container is invalid")
    actual_duration_seconds = frame_count / fps
    expected = float(expected_duration_seconds or 0)
    # TYSync uses independent producer/consumer threads. A producer failure can
    # still let FFmpeg close a syntactically valid short MP4. Reject it even if
    # the writer reports success; the lip-sync result must cover the audio.
    minimum_duration = max(0.0, expected - max(2.0, expected * 0.05))
    if expected > 0 and actual_duration_seconds < minimum_duration:
        raise RuntimeError(
            "Generated video is incomplete: output ended before the driver audio"
        )
    return fps, resolution, duration, frame_count


def _is_publishable_project_video(video_path: Path) -> bool:
    """Cheap path guard plus a real media probe for externally served files."""

    try:
        if ".tasks" in video_path.parts or ".partial" in video_path.name:
            return False
        _validate_generated_video_file(video_path)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _metahuman_task_generation_id(
    task_id: str,
    claim_generation: dict[str, Any] | None = None,
) -> str:
    if not str(task_id or "").strip():
        return f"sync-{uuid.uuid4().hex[:12]}"
    generation = (
        current_task_claim_generation()
        if claim_generation is None
        else dict(claim_generation)
    )
    fingerprint = hashlib.sha256(
        (
            f"{generation.get('worker_id', '')}:"
            f"{int(generation.get('attempts') or 0)}:"
            f"{generation.get('fair_claim_started_at', '')}"
        ).encode("utf-8", errors="replace")
    ).hexdigest()[:16]
    return f"{task_id}-{fingerprint}"


def _metahuman_stage_for_message(message: str) -> str:
    text = str(message or "")
    if "失败" in text:
        return "失败"
    if "背景替换" in text:
        return "背景替换"
    if "生成设置" in text:
        return "口型推理"
    if "口型" in text or "推理" in text:
        return "口型推理"
    if "拼接多镜头视频" in text:
        return "数字人素材"
    if "数字人" in text or "driver=" in text or "视频组" in text:
        return "数字人素材"
    if "音频" in text:
        return "音频准备"
    if "完成" in text or "已更新" in text:
        return "完成"
    return "处理"


ProgressCallback = Callable[[float | None, str], None]
METAHUMAN_TRANSIENT_RETENTION_SECONDS = 24 * 60 * 60


def _safe_user_segment(user_id: str | None) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if safe == resolved:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _clamp_task_progress(progress: float) -> float:
    return max(0.0, min(1.0, float(progress)))


def _update_task_progress(
    task_id: str,
    progress: float | None = None,
    message: str = "",
    next_message: str = "",
    progress_visible: bool = False,
) -> None:
    updates: dict[str, Any] = {"progress_visible": progress_visible}
    if progress is not None:
        updates["progress"] = _clamp_task_progress(progress)
    if message:
        updates["message"] = message
    if next_message:
        updates["next_message"] = next_message
    if updates:
        get_task_manager()._update_task(task_id, **updates)


def _next_metahuman_step(message: str) -> str:
    if "项目音频" in message or "上传音频" in message:
        return "准备数字人素材"
    if "拼接多镜头视频" in message or "多镜头视频拼接" in message:
        return "开始口型推理"
    if "数字人素材" in message:
        return "开始口型推理"
    if "开始口型推理" in message:
        return "等待推理进度"
    if "口型模型" in message:
        return "等待推理进度"
    if "口型生成中" in message:
        return "保存口播结果"
    if "口型" in message and ("完成" in message or "%" in message):
        return "保存口播结果"
    if "背景替换中" in message:
        return "背景替换完成"
    if "背景替换完成" in message:
        return "保存口播结果"
    if "保存" in message:
        return "完成"
    return "继续处理"


def _switch_label(enabled: bool) -> str:
    return "开" if enabled else "关"


def _paste_method_label(method: Any) -> str:
    labels = {
        "direct": "直接贴回",
        "seamless": "无缝贴回",
        "mask": "口部遮罩",
        "mask_nose": "保留鼻子遮罩",
    }
    key = str(method or "direct").strip() or "direct"
    return labels.get(key, key)


def _format_metahuman_settings_message(payload: dict[str, Any]) -> str:
    return (
        "生成设置："
        f"超清人像 {_switch_label(bool(payload.get('enable_gfpgan', False)))} · "
        f"动作衍生 {_switch_label(bool(payload.get('enable_motion', False)))} · "
        f"随机起始 {_switch_label(bool(payload.get('random_trim', False)))} · "
        f"正序循环 {_switch_label(bool(payload.get('pingpong_loop', False)))} · "
        f"贴回 {_paste_method_label(payload.get('paste_method'))}"
    )


def _scale_progress_callback(
    callback: ProgressCallback | None,
    start: float,
    end: float,
) -> ProgressCallback | None:
    if callback is None:
        return None

    def report(progress: float | None, message: str) -> None:
        if progress is None:
            callback(None, message)
            return
        callback(start + _clamp_task_progress(progress) * (end - start), message)

    return report


def _run_with_progress_pulse(
    callback: ProgressCallback | None,
    *,
    start: float,
    end: float,
    message: str,
    interval_seconds: float,
    cap_seconds: float,
    work: Callable[[], Any],
) -> Any:
    if callback is None:
        return work()

    stop_event = threading.Event()

    def pulse() -> None:
        started_at = time.monotonic()
        callback(start, message)
        while not stop_event.wait(interval_seconds):
            elapsed = min(max(time.monotonic() - started_at, 0.0), cap_seconds)
            ratio = elapsed / cap_seconds if cap_seconds > 0 else 1.0
            callback(start + (end - start) * ratio, message)

    thread = threading.Thread(target=pulse, name="metahuman-merge-progress", daemon=True)
    thread.start()
    try:
        return work()
    finally:
        stop_event.set()
        if thread.is_alive():
            thread.join(timeout=2)


class _LipSyncProgressReporter:
    def __init__(
        self,
        callback: ProgressCallback,
        start: float,
        end: float,
        initial_floor: float = 0.02,
        task_id: str | None = None,
    ):
        self._callback = callback
        self._start = start
        self._end = end
        self._task_id = str(task_id or "").strip()
        self._transfer_fallback_end = start + (end - start) * 0.10
        self._writer_seen = False
        self._engine_seen = False
        self._enhancement_active = False
        self._loading_message = "首次加载口型模型，约需 10-20 秒"
        self._pulse_cap = max(0.02, start - 0.01)
        self._pulse_anchor_progress = min(self._pulse_cap, max(0.02, float(initial_floor or 0.02)))
        self._pulse_anchor_time: float | None = None
        self._writer_started_at: float | None = None
        self._last_user_progress_bucket = 0
        self._last_user_progress_log_time: float | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pulse_thread = threading.Thread(
            target=self._pulse_until_engine_progress,
            name="lip-sync-engine-load-progress",
            daemon=True,
        )
        self._pulse_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._pulse_thread.is_alive():
            self._pulse_thread.join(timeout=2)

    def _mark_engine_seen(self) -> None:
        with self._lock:
            self._engine_seen = True
        self._stop_event.set()

    def _pulse_progress_locked(self, now: float) -> float:
        if self._pulse_anchor_time is None:
            self._pulse_anchor_time = now
        elapsed = min(max(now - self._pulse_anchor_time, 0.0), 20.0)
        span = max(self._pulse_cap - self._pulse_anchor_progress, 0.0)
        return min(self._pulse_cap, self._pulse_anchor_progress + elapsed / 20.0 * span)

    def _raise_loading_floor(self, progress: float) -> None:
        with self._lock:
            if self._engine_seen:
                return
            now = time.monotonic()
            current = self._pulse_progress_locked(now)
            floor = min(self._pulse_cap, max(0.02, progress))
            if floor > current:
                self._pulse_anchor_progress = floor
                self._pulse_anchor_time = now
                current = floor
            self._callback(current, self._loading_message)

    def _pulse_until_engine_progress(self) -> None:
        if self._stop_event.wait(0.8):
            return
        with self._lock:
            if self._engine_seen or self._stop_event.is_set():
                return
            current = self._pulse_progress_locked(time.monotonic())
            self._callback(current, self._loading_message)
        while not self._stop_event.wait(1.0):
            with self._lock:
                if self._engine_seen or self._stop_event.is_set():
                    return
                current = self._pulse_progress_locked(time.monotonic())
                self._callback(current, self._loading_message)

    def _maybe_log_user_progress_milestone(self, value: float) -> None:
        if not self._task_id:
            return
        now = time.monotonic()
        if self._writer_started_at is None:
            self._writer_started_at = now
        elapsed = now - self._writer_started_at
        if value <= 0:
            return
        estimated_total = elapsed / max(value, 0.01)
        if estimated_total < 12 and elapsed < 8:
            return
        percent = max(0, min(99, int(value * 100)))
        bucket = (percent // 20) * 20
        if bucket < 20 or bucket >= 100 or bucket <= self._last_user_progress_bucket:
            return
        if self._last_user_progress_log_time is not None and now - self._last_user_progress_log_time < 5:
            return
        self._last_user_progress_bucket = bucket
        self._last_user_progress_log_time = now
        message = f"口型生成中{'（画质增强中）' if self._enhancement_active else ''} {bucket}%"
        task_log(
            "口型推理",
            message,
            fields={"source": "lip_sync_writer"},
            task_id=self._task_id,
        )

    def __call__(self, progress: float | None, message: str) -> None:
        label = str(message or "")
        if progress is None:
            if label.startswith("排队进度"):
                self._callback(None, "口型生成中" if self._engine_seen else self._loading_message)
                return
            if "获取驱动视频信息" in label or "任务入池" in label:
                self._raise_loading_floor(0.03)
                return
            if "开始提取音频特征" in label:
                self._raise_loading_floor(0.06)
                return
            if "音频特征提取完成" in label:
                self._raise_loading_floor(0.10)
                return
            if "提交驱动" in label or "等待推理结果输出" in label:
                self._raise_loading_floor(self._pulse_cap)
                return
            if ("任务结束" in label and "status_code" in label) or ("推理完成" in label and "output=" in label):
                self._callback(None, "即将完成")
                return
            if "画质增强已开启" in label or "强制超分" in label or "跳过超分" in label:
                self._enhancement_active = True
                self._mark_engine_seen()
                self._callback(None, "口型生成中（画质增强中）")
                return
            self._callback(None, message)
            return
        value = _clamp_task_progress(progress)
        if "首次加载口型模型" in label or "口型模型加载完成" in label:
            self._callback(min(self._start, value), label)
            return
        if label.startswith("排队进度"):
            self._callback(None, "口型生成中" if self._engine_seen else self._loading_message)
            return
        if label.startswith("写入进度"):
            self._mark_engine_seen()
            self._writer_seen = True
            self._callback(self._start + value * (self._end - self._start), "口型生成中")
            self._maybe_log_user_progress_milestone(value)
            return
        if label.startswith("进度"):
            self._mark_engine_seen()
            if not self._writer_seen:
                self._callback(self._start + value * (self._transfer_fallback_end - self._start), "口型生成中")
            else:
                self._callback(None, "口型生成中")
            return
        if not self._writer_seen:
            self._mark_engine_seen()
            self._callback(self._start + value * (self._transfer_fallback_end - self._start), "口型生成中")
            return
        self._mark_engine_seen()
        self._callback(None, "口型生成中")


def _scale_lip_sync_progress_callback(
    callback: ProgressCallback | None,
    start: float,
    end: float,
    initial_floor: float = 0.02,
    task_id: str | None = None,
) -> _LipSyncProgressReporter | None:
    if callback is None:
        return None
    return _LipSyncProgressReporter(callback, start, end, initial_floor=initial_floor, task_id=task_id)


def _get_audio_duration(audio_path: Path) -> float:
    clip = AudioFileClip(str(audio_path))
    try:
        return float(clip.duration or 0)
    finally:
        clip.close()


def _ensure_lip_sync_duration_within_limit(audio_path: Path) -> float:
    duration = _get_audio_duration(audio_path)
    if duration > LIP_SYNC_MAX_INFERENCE_SECONDS + 0.5:
        minutes = LIP_SYNC_MAX_INFERENCE_SECONDS / 60
        raise ValueError(
            f"驱动音频不能超过 {minutes:.0f} 分钟，当前音频约 {duration / 60:.1f} 分钟。"
        )
    return duration


def _ensure_audio_upload(upload: UploadFile) -> None:
    validate_reference_audio_upload(upload)


def _save_upload_to_temp_dir(upload: UploadFile, target_dir: str) -> str:
    suffix = Path(upload.filename or "audio.wav").suffix or ".wav"
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:8]}{suffix}"
    copy_upload_to_path(upload, path, METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES, label="Driver audio")
    return str(path)


def _driver_audio_upload_dir(user_id: str) -> Path:
    return get_data_dir() / "temp_uploads" / "metahuman_driver_audio" / _safe_user_segment(user_id)


def _prune_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    for path in sorted((item for item in root.rglob("*") if item.is_dir()), key=lambda item: len(item.parts), reverse=True):
        with contextlib.suppress(OSError):
            path.rmdir()


def _cleanup_expired_files(root: Path, *, max_age_seconds: int = METAHUMAN_TRANSIENT_RETENTION_SECONDS) -> None:
    if not root.exists():
        return
    cutoff = time.time() - max_age_seconds
    resolved_root = root.resolve()
    for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: str(item)):
        try:
            path.resolve().relative_to(resolved_root)
            if path.stat().st_mtime > cutoff:
                continue
        except (OSError, ValueError):
            continue
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
    _prune_empty_dirs(root)


def _cleanup_expired_metahuman_driver_audio(user_id: str) -> None:
    safe_user = _safe_user_segment(user_id)
    data_dir = get_data_dir()
    for root in (
        data_dir / "temp_uploads" / "metahuman_driver_audio" / safe_user,
        data_dir / "temp_uploads" / "metahuman_generation" / safe_user,
    ):
        _cleanup_expired_files(root)


def _cleanup_expired_metahuman_upload_outputs(user_id: str) -> None:
    _cleanup_expired_files(get_data_dir() / "output" / "metahuman_upload" / _safe_user_segment(user_id))


def _should_cleanup_metahuman_task_audio(audio_path: Path, user_id: str) -> bool:
    """Only one-shot task uploads should be consumed after a generation task."""
    if not str(audio_path or "").strip():
        return False
    try:
        resolved_audio = audio_path.resolve()
        one_shot_root = (
            get_data_dir()
            / "temp_uploads"
            / "metahuman_generation"
            / _safe_user_segment(user_id)
        ).resolve()
        resolved_audio.relative_to(one_shot_root)
        return True
    except (OSError, ValueError):
        return False


def _normalize_driver_audio_id(audio_id: str | None) -> str:
    normalized = str(audio_id or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{12,32}", normalized):
        raise HTTPException(status_code=400, detail="驱动音频标识无效，请重新上传音频")
    return normalized


def _resolve_driver_audio_path(audio_id: str, user_id: str) -> Path:
    normalized_id = _normalize_driver_audio_id(audio_id)
    upload_dir = _driver_audio_upload_dir(user_id)
    matches = sorted(path for path in upload_dir.glob(f"{normalized_id}.*") if path.is_file())
    if not matches:
        raise HTTPException(status_code=404, detail="驱动音频不存在或已过期，请重新上传")
    return matches[0]


def _save_driver_audio_upload(
    upload: UploadFile,
    user_id: str,
    *,
    target_dir: Path | None = None,
) -> dict[str, Any]:
    _ensure_audio_upload(upload)
    audio_id = uuid.uuid4().hex[:16]
    suffix = Path(upload.filename or "audio.wav").suffix.lower() or ".wav"
    resolved_target_dir = target_dir or _driver_audio_upload_dir(user_id)
    resolved_target_dir.mkdir(parents=True, exist_ok=True)
    raw_audio_path = resolved_target_dir / f".{audio_id}_source{suffix}"
    audio_path = resolved_target_dir / f"{audio_id}.wav"
    try:
        file_size = copy_upload_to_path(
            upload,
            raw_audio_path,
            METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES,
            label="Driver audio",
        )
        duration = probe_audio(raw_audio_path).duration_seconds
        if duration > LIP_SYNC_MAX_INFERENCE_SECONDS + 0.5:
            minutes = LIP_SYNC_MAX_INFERENCE_SECONDS / 60
            raise ValueError(f"驱动音频不能超过 {minutes:.0f} 分钟，当前约 {duration / 60:.1f} 分钟")
        transcode_to_compatible_wav(raw_audio_path, audio_path, duration_seconds=duration)
    except ValueError as exc:
        raw_audio_path.unlink(missing_ok=True)
        audio_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        raw_audio_path.unlink(missing_ok=True)
        audio_path.unlink(missing_ok=True)
        raise
    finally:
        raw_audio_path.unlink(missing_ok=True)

    return {
        "audio_id": audio_id,
        "filename": Path(upload.filename or audio_path.name).name,
        "file_size": file_size,
        "duration": duration,
        "audio_url": f"/api/video-generation/driver-audio/{audio_id}",
    }


def _resolve_project_audio_path(project_name: str, user_id: str) -> Path:
    project = project_service.get_project(project_name, user_id)
    step = (project.get("steps") or {}).get("step2_tts") or {}
    raw_path = str(step.get("project_audio_path") or "").strip()
    if raw_path:
        candidate = try_resolve_user_file_path(raw_path, user_id, label="Project TTS audio")
        if candidate is not None:
            return candidate

    output_dir = project_service.get_output_dir(project_name, 1, user_id)
    direct_candidates = sorted(output_dir.glob("tts_audio.*"))
    if direct_candidates:
        return direct_candidates[0]

    for extension in ("wav", "mp3", "m4a"):
        path = output_dir / f"tts_audio.{extension}"
        if path.exists():
            return path

    raise FileNotFoundError("请先完成 TTS 配音，当前项目还没有可用的配音结果。")


def _resolve_metahuman_driver(
    *,
    payload: dict[str, Any],
    user_id: str,
    audio_path: Path,
    scope: str,
    progress_callback: ProgressCallback | None = None,
) -> tuple[str, Path, str]:
    digital_human_service = get_digital_human_service()
    video_group_service = get_video_group_service()

    mode = str(payload.get("mode") or "single").strip() or "single"
    if mode == "multi":
        video_group_name = str(payload.get("video_group_name") or "").strip()
        if not video_group_name:
            raise ValueError("请选择多镜头数字人资产")
        audio_duration = _get_audio_duration(audio_path)
        _log_metahuman_progress(
            scope,
            f"多镜头模式，视频组={video_group_name}，音频时长={audio_duration:.2f}s",
            user_message="正在拼接多镜头视频…",
            fields={"video_group_name": video_group_name, "audio_duration": audio_duration},
        )
        if audio_duration < 20:
            raise ValueError(f"多镜头模式需要音频时长不少于 20 秒，当前时长为 {audio_duration:.1f} 秒")
        cut_tempo = str(payload.get("cut_tempo") or "knowledge").strip() or "knowledge"
        print(f"[口播生成][{scope}] 多镜头拼接参数已确认", flush=True)

        def merge_group_videos() -> tuple[bool, str, str | None, float | None]:
            return video_group_service.merge_videos(
                video_group_name,
                audio_duration,
                user_id,
                cut_tempo=cut_tempo,
            )

        success, message, merged_video_path, _ = _run_with_progress_pulse(
            progress_callback,
            start=0.02,
            end=0.08,
            message="正在拼接多镜头视频…",
            interval_seconds=1.0,
            cap_seconds=30.0,
            work=merge_group_videos,
        )
        if not success or not merged_video_path:
            raise ValueError(message or "多镜头视频拼接失败")
        driver_video_path = Path(merged_video_path)
        asset_name = video_group_name
        if progress_callback:
            progress_callback(0.08, "多镜头视频拼接完成")
        _log_metahuman_progress(
            scope,
            f"多镜头素材拼接完成，driver={driver_video_path.name}",
            user_message="多镜头数字人素材准备完成",
            fields={"driver_video": driver_video_path.name},
        )
        return mode, driver_video_path, asset_name

    digital_human_id = str(payload.get("digital_human_id") or "").strip()
    if not digital_human_id:
        raise ValueError("请选择单镜头数字人")
    resolved_video_path = digital_human_service.get_video_path(digital_human_id, user_id)
    if not resolved_video_path:
        raise FileNotFoundError("所选数字人视频不存在")
    item = digital_human_service.get_digital_human(digital_human_id, user_id) or {}
    driver_video_path = Path(resolved_video_path)
    asset_name = str(item.get("name") or "")
    _log_metahuman_progress(
        scope,
        f"单镜头模式，数字人={asset_name or digital_human_id}，driver={driver_video_path.name}",
        user_message="数字人素材准备完成",
        fields={
            "digital_human_id": digital_human_id,
            "digital_human_name": asset_name,
            "driver_video": driver_video_path.name,
        },
    )
    return mode, driver_video_path, asset_name


def _build_metahuman_processing_updates(
    *,
    task_id: str,
    payload: dict[str, Any],
    asset_name: str = "",
) -> dict[str, Any]:
    return {
        "completed": False,
        "status": "processing",
        "task_id": task_id,
        "task_type": "metahuman_generate",
        "mode": str(payload.get("mode") or "single"),
        "digital_human_id": str(payload.get("digital_human_id") or ""),
        "digital_human_name": asset_name if str(payload.get("mode") or "single") == "single" else "",
        "video_group_name": str(payload.get("video_group_name") or ""),
        "cut_tempo": str(payload.get("cut_tempo") or "knowledge"),
        "enable_gfpgan": bool(payload.get("enable_gfpgan", False)),
        "enable_motion": bool(payload.get("enable_motion", False)),
        "random_trim": bool(payload.get("random_trim", False)),
        "pingpong_loop": bool(payload.get("pingpong_loop", False)),
        "batch_size": int(payload.get("batch_size") or 16),
        "paste_method": str(payload.get("paste_method") or "direct"),
        "generated_video_url": "",
        "project_video_path": "",
        "generated_duration": None,
        "generated_at": None,
        "error_message": "",
    }


def _resolve_metahuman_claim_generation(
    task_id: str,
    claim_generation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = (
        current_task_claim_generation()
        if claim_generation is None
        else dict(claim_generation)
    )
    bound_task_id = str(raw.get("task_id") or "").strip()
    if bound_task_id and bound_task_id != str(task_id or "").strip():
        raise RuntimeError("Metahuman task claim does not match project task")
    attempts = int(raw.get("attempts") or 0)
    return {
        "worker_id": str(raw.get("worker_id") or "").strip(),
        "attempts": attempts if attempts > 0 else None,
        "fair_claim_started_at": str(raw.get("fair_claim_started_at") or "").strip(),
    }


def _friendly_metahuman_project_error(error: object) -> str:
    raw = str(error or "").strip()
    lower = raw.casefold()
    if "cancelled" in lower or "canceled" in lower or "取消" in raw:
        return "口播生成任务已取消，可重新生成。"
    if "out of memory" in lower or "oom" in lower or "cuda" in lower:
        return "生成资源不足，系统已自动回收资源，请稍后重新生成。"
    if "timeout" in lower or "timed out" in lower:
        return "本次口播生成等待时间过长，请稍后重新生成。"
    if "incomplete" in lower or "invalid" in lower or "empty" in lower:
        return "生成的视频文件不完整，系统已丢弃无效结果，请重新生成。"
    return "口播生成遇到问题，任务已安全结束，请重新生成。"


def _finalize_metahuman_project_state(
    project_name: str,
    task_id: str,
    request_payload: dict[str, Any],
    result: dict[str, Any],
    user_id: str,
    *,
    claim_generation: dict[str, Any] | None = None,
) -> bool:
    generation = _resolve_metahuman_claim_generation(task_id, claim_generation)
    staged_path = Path(
        str(result.get("staged_video_path") or result.get("project_video_path") or "")
    )
    _validate_generated_video_file(staged_path)
    output_dir = project_service.get_output_dir(project_name, 2, user_id)
    published_stem = (
        "metahuman_video_bg"
        if staged_path.name == "metahuman_video_bg.mp4"
        else "metahuman_video"
    )
    published_path = output_dir / f"{published_stem}.{task_id}.mp4"
    published_url = (
        f"/api/video-generation/project-video/{project_name}/{published_path.name}"
    )

    def publish_validated_file() -> None:
        _validate_generated_video_file(staged_path)
        staged_path.replace(published_path)

    updated, _project = project_service.compare_and_update_step(
        project_name,
        "step3_metahuman",
        expected_fields={"task_id": task_id},
        updates={
            **request_payload,
            "completed": True,
            "status": "completed",
            "task_id": task_id,
            "generated_video_url": published_url,
            "project_video_path": str(published_path),
            "generated_duration": result.get("duration"),
            "generated_at": int(datetime.now().timestamp() * 1000),
            "error_message": "",
        },
        user_id=user_id,
        reconcile_task_id=task_id,
        allowed_existing_task_statuses=("running",),
        reconcile_worker_id=generation["worker_id"],
        reconcile_attempts=generation["attempts"],
        reconcile_fair_claim_started_at=generation["fair_claim_started_at"],
        before_step_update=publish_validated_file,
    )
    if not updated:
        _log_metahuman_technical(task_id, "Skip stale metahuman project completion")
        return False
    result["video_url"] = published_url
    result["project_video_path"] = str(published_path)
    result.pop("staged_video_path", None)
    if published_path.is_file():
        project_service.upsert_project_file(
            project_name,
            "step3_metahuman",
            "metahuman_video",
            str(published_path),
            original_name=published_path.name,
            mime_type="video/mp4",
            size_bytes=published_path.stat().st_size,
            metadata={
                "mode": str(request_payload.get("mode") or "single"),
                "digital_human_id": str(request_payload.get("digital_human_id") or ""),
                "digital_human_name": str(request_payload.get("digital_human_name") or ""),
                "video_group_name": str(request_payload.get("video_group_name") or ""),
                "cut_tempo": str(request_payload.get("cut_tempo") or "knowledge"),
                "task_id": task_id,
            },
            user_id=user_id,
        )
    return True


def _fail_metahuman_project_state(
    project_name: str,
    task_id: str,
    request_payload: dict[str, Any],
    error_message: str,
    user_id: str,
    *,
    require_task_record: bool = True,
    claim_generation: dict[str, Any] | None = None,
) -> bool:
    generation = _resolve_metahuman_claim_generation(task_id, claim_generation)
    updated, _project = project_service.compare_and_update_step(
        project_name,
        "step3_metahuman",
        expected_fields={"task_id": task_id},
        updates={
            **request_payload,
            "completed": False,
            "status": "error",
            "task_id": task_id,
            "generated_video_url": "",
            "project_video_path": "",
            "error_message": _friendly_metahuman_project_error(error_message),
        },
        user_id=user_id,
        reconcile_task_id=task_id if require_task_record else "",
        allowed_existing_task_statuses=("running", "failed", "cancelled") if require_task_record else (),
        reconcile_worker_id=generation["worker_id"] if require_task_record else "",
        reconcile_attempts=generation["attempts"] if require_task_record else None,
        reconcile_fair_claim_started_at=(
            generation["fair_claim_started_at"] if require_task_record else ""
        ),
    )
    if not updated:
        _log_metahuman_technical(task_id, "Skip stale metahuman project failure")
    return updated


def reconcile_terminal_metahuman_project_failure(task_info: object) -> bool:
    """Close step 3 when a task fails or is cancelled before its handler runs."""

    raw_status = getattr(task_info, "status", "")
    status = str(getattr(raw_status, "value", raw_status) or "").strip().lower()
    task_id = str(getattr(task_info, "task_id", "") or "").strip()
    task_type = str(getattr(task_info, "task_type", "") or "").strip()
    handler_name = str(getattr(task_info, "handler_name", "") or "").strip()
    project_name = str(getattr(task_info, "project_name", "") or "").strip()
    step_key = str(getattr(task_info, "step_key", "") or "").strip()
    user_id = normalize_user_id(getattr(task_info, "user_id", ""))
    if (
        status not in {"failed", "cancelled"}
        or not task_id
        or "metahuman_generate" not in {task_type, handler_name}
        or step_key != "step3_metahuman"
        or not project_name
    ):
        return False

    envelope = getattr(task_info, "payload", None)
    envelope = envelope if isinstance(envelope, dict) else {}
    args = envelope.get("args")
    payload = (
        dict(args[0])
        if isinstance(args, list) and args and isinstance(args[0], dict)
        else {}
    )
    if not payload and "project_name" in envelope:
        payload = dict(envelope)
    if (
        str(payload.get("project_name") or "").strip() != project_name
        or normalize_user_id(payload.get("user_id")) != user_id
    ):
        _log_metahuman_technical(task_id, "Skip terminal reconciliation with mismatched ownership")
        return False

    context = getattr(task_info, "context", None)
    context = context if isinstance(context, dict) else {}
    error_text = str(
        context.get("failure_message")
        or getattr(task_info, "error", "")
        or getattr(task_info, "message", "")
        or (
            "Metahuman task cancelled before execution"
            if status == "cancelled"
            else "Metahuman task failed before execution"
        )
    )
    request_payload = _build_metahuman_processing_updates(
        task_id=task_id,
        payload=payload,
        asset_name=str(payload.get("digital_human_name") or ""),
    )
    return _fail_metahuman_project_state(
        project_name,
        task_id,
        request_payload,
        error_text,
        user_id,
        claim_generation={
            "task_id": task_id,
            "worker_id": str(getattr(task_info, "worker_id", "") or ""),
            "attempts": int(getattr(task_info, "attempts", 0) or 0),
            "fair_claim_started_at": str(
                getattr(task_info, "fair_claim_started_at", "") or ""
            ),
        },
    )


def _generate_metahuman_video(
    payload: dict[str, Any],
    user_id: str,
    task_id: str | None = None,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    if not project_name:
        raise ValueError("project_name 不能为空")

    service = get_video_generation_service()
    if progress_callback:
        progress_callback(None, "准备项目音频")

    audio_path = _resolve_project_audio_path(project_name, user_id)
    audio_duration = _ensure_lip_sync_duration_within_limit(audio_path)
    if progress_callback:
        progress_callback(None, "准备数字人素材")
    mode = str(payload.get("mode") or "single").strip() or "single"
    _log_metahuman_progress(
        project_name,
        f"开始准备生成，mode={mode}，audio={audio_path.name}，duration={audio_duration:.2f}s",
        user_message="开始准备口播生成",
        fields={"mode": mode, "audio": audio_path.name, "duration": audio_duration},
    )
    mode, driver_video_path, asset_name = _resolve_metahuman_driver(
        payload=payload,
        user_id=user_id,
        audio_path=audio_path,
        scope=project_name,
        progress_callback=progress_callback,
    )

    start_frame = 0
    if bool(payload.get("random_trim", False)):
        _, _, _, frame_count = get_video_info(str(driver_video_path))
        start_frame = random.randint(0, max(0, frame_count - 1))
        _log_metahuman_technical(project_name, f"随机模式已启用，start_frame={start_frame}")

    output_dir = project_service.get_output_dir(project_name, 2, user_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_expired_files(output_dir / ".tasks")
    generation_id = _metahuman_task_generation_id(str(task_id or ""))
    task_output_dir = output_dir / ".tasks" / generation_id
    task_output_dir.mkdir(parents=True, exist_ok=True)
    output_path = task_output_dir / "metahuman_video.mp4"
    _log_metahuman_progress(
        project_name,
        _format_metahuman_settings_message(payload),
        user_message="口播生成参数已确认",
        fields={
            "enable_gfpgan": bool(payload.get("enable_gfpgan", False)),
            "enable_motion": bool(payload.get("enable_motion", False)),
            "batch_size": int(payload.get("batch_size") or 16),
            "paste_method": str(payload.get("paste_method") or "direct"),
        },
    )
    _log_metahuman_progress(
        project_name,
        "开始口型推理，"
        f"gfpgan={bool(payload.get('enable_gfpgan', False))}，"
        f"motion={bool(payload.get('enable_motion', False))}，"
        f"batch_size={int(payload.get('batch_size') or 16)}，"
        f"paste_method={str(payload.get('paste_method') or 'direct')}",
        user_message="开始口型推理",
        fields={
            "enable_gfpgan": bool(payload.get("enable_gfpgan", False)),
            "enable_motion": bool(payload.get("enable_motion", False)),
            "batch_size": int(payload.get("batch_size") or 16),
            "paste_method": str(payload.get("paste_method") or "direct"),
        },
    )
    lip_initial_floor = 0.08 if mode == "multi" else 0.02
    if progress_callback:
        progress_callback(lip_initial_floor, "开始口型推理")
    lip_progress_callback = _scale_lip_sync_progress_callback(
        progress_callback,
        0.12,
        0.92,
        initial_floor=lip_initial_floor,
        task_id=task_id,
    )
    try:
        success, result = service.generate_video(
            audio_path=str(audio_path),
            digital_human_video_path=str(driver_video_path),
            output_path=str(output_path),
            enable_gfpgan=bool(payload.get("enable_gfpgan", False)),
            enable_motion=bool(payload.get("enable_motion", False)),
            start_frame=start_frame,
            batch_size=int(payload.get("batch_size") or 16),
            paste_method=str(payload.get("paste_method") or "direct"),
            pingpong_loop=bool(payload.get("pingpong_loop", False)),
            progress_callback=lip_progress_callback,
        )
    finally:
        if lip_progress_callback is not None:
            lip_progress_callback.stop()
    if not success:
        _log_metahuman_progress(
            project_name,
            f"口型推理失败：{result}",
            user_message="口型处理出现异常",
            fields={"error": str(result or "")},
        )
        raise RuntimeError(str(result or "生成口播失败"))

    final_path = output_path
    _log_metahuman_progress(
        project_name,
        f"口型推理完成，output={output_path.name}",
        user_message="口型推理完成",
        fields={"output": output_path.name},
    )
    if progress_callback:
        progress_callback(None, "口型推理完成")

    if bool(payload.get("enable_background_replace", False)):
        bg_type = payload.get("bg_type")
        if not bg_type:
            raise ValueError("启用背景替换时必须指定背景类型")
        _log_metahuman_progress(
            project_name,
            f"开始背景替换，bg_type={bg_type}",
            user_message="开始替换视频背景",
            fields={"background_type": bg_type},
        )
        if progress_callback:
            progress_callback(0.93, "背景替换中")
        bg_image_path = None
        bg_video_path = None
        if payload.get("bg_image_path"):
            bg_image_path = str(resolve_user_file_path(payload.get("bg_image_path"), user_id, label="Background image"))
        if payload.get("bg_video_path"):
            bg_video_path = str(resolve_user_file_path(payload.get("bg_video_path"), user_id, label="Background video"))
        bg_output_path = task_output_dir / "metahuman_video_bg.mp4"
        success, result = service.replace_background(
            input_video_path=str(output_path),
            output_video_path=str(bg_output_path),
            bg_type=str(bg_type),
            bg_color=str(payload.get("bg_color") or "") or None,
            bg_image_path=bg_image_path,
            bg_video_path=bg_video_path,
            refine_foreground=bool(payload.get("refine_foreground", False)),
        )
        if not success:
            _log_metahuman_progress(
                project_name,
                f"背景替换失败：{result}",
                user_message="背景替换出现异常",
                fields={"error": str(result or "")},
            )
            raise RuntimeError(str(result or "背景替换失败"))
        final_path = bg_output_path
        _log_metahuman_progress(
            project_name,
            f"背景替换完成，output={bg_output_path.name}",
            user_message="背景替换完成",
            fields={"output": bg_output_path.name},
        )
        if progress_callback:
            progress_callback(0.96, "背景替换完成")

    if progress_callback:
        progress_callback(0.95, "保存口播结果")
    try:
        _validate_generated_video_file(
            final_path,
            expected_duration_seconds=audio_duration,
        )
        _assert_generated_video_safe(
            final_path,
            user_id=user_id,
            source_type="metahuman_project_result",
            source_id=task_id or project_name,
        )
    except Exception:
        for candidate in {output_path, final_path}:
            with contextlib.suppress(FileNotFoundError):
                candidate.unlink()
        raise

    _, _, duration, _ = _validate_generated_video_file(
        final_path,
        expected_duration_seconds=audio_duration,
    )
    if task_id:
        # The handler finalizer performs the claim/step CAS and publishes this
        # validated task-scoped file.  Never expose this staging path directly.
        return {
            "staged_video_path": str(final_path),
            "duration": duration,
            "asset_name": asset_name,
        }

    # Compatibility for explicitly enabled synchronous/local inference.  It
    # still validates first and publishes with an atomic same-filesystem move.
    published_name = (
        "metahuman_video_bg.mp4"
        if final_path.name == "metahuman_video_bg.mp4"
        else "metahuman_video.mp4"
    )
    published_path = output_dir / published_name
    final_path.replace(published_path)
    project_service.upsert_project_file(
        project_name,
        "step3_metahuman",
        "metahuman_video",
        str(published_path),
        original_name=published_path.name,
        mime_type="video/mp4",
        size_bytes=published_path.stat().st_size,
        metadata={
            "mode": mode,
            "digital_human_id": str(payload.get("digital_human_id") or ""),
            "digital_human_name": asset_name if mode == "single" else "",
            "video_group_name": str(payload.get("video_group_name") or ""),
            "cut_tempo": str(payload.get("cut_tempo") or "knowledge"),
        },
        user_id=user_id,
    )
    _log_metahuman_technical(
        project_name,
        f"生成完成，duration={duration}，final={published_path.name}",
    )
    return {
        "video_url": f"/api/video-generation/project-video/{project_name}/{published_path.name}",
        "project_video_path": str(published_path),
        "duration": duration,
        "asset_name": asset_name,
    }


@register_task_handler("metahuman_generate", queue_name="gpu")
def _run_generate_metahuman_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    project_name = str(payload.get("project_name") or "").strip()
    user_id = require_sensitive_consent_for_user(normalize_user_id(payload.get("user_id")))
    request_payload = _build_metahuman_processing_updates(task_id=task_id, payload=payload)
    try:
        _log_metahuman_progress(
            task_id,
            f"任务开始，project={project_name}，user={user_id}",
            user_message="口播生成任务开始",
            fields={"project_name": project_name, "user_id": user_id},
        )
        _update_task_progress(task_id, message="准备生成口播", next_message="准备项目音频")
        result = _generate_metahuman_video(
            payload,
            user_id,
            task_id,
            progress_callback=lambda progress, message: _update_task_progress(
                task_id,
                progress,
                message,
                _next_metahuman_step(message),
                progress_visible=progress is not None,
            ),
        )
        request_payload["digital_human_name"] = str(result.get("asset_name") or request_payload.get("digital_human_name") or "")
        if project_name:
            if not _finalize_metahuman_project_state(
                project_name,
                task_id,
                request_payload,
                result,
                user_id,
            ):
                raise RuntimeError(
                    "Metahuman project generation was replaced by a newer task"
                )
        _log_metahuman_technical(task_id, "任务完成，项目步骤已更新")
        return result
    except Exception as exc:
        if project_name:
            _fail_metahuman_project_state(project_name, task_id, request_payload, str(exc), user_id)
        _log_metahuman_progress(
            task_id,
            f"任务失败：{exc}",
            user_message="口播生成出现异常",
            fields={"error": str(exc)},
        )
        raise


def _generate_metahuman_upload_video(
    payload: dict[str, Any],
    user_id: str,
    task_id: str,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    service = get_video_generation_service()
    if progress_callback:
        progress_callback(None, "准备上传音频")
    audio_path = resolve_user_file_path(payload.get("audio_path"), user_id, label="Uploaded driver audio")
    if not audio_path.exists():
        raise FileNotFoundError("上传音频不存在，请重新选择音频")
    audio_duration = _ensure_lip_sync_duration_within_limit(audio_path)

    scope = f"upload:{task_id}"
    mode = str(payload.get("mode") or "single").strip() or "single"
    _log_metahuman_progress(
        scope,
        f"开始准备上传音频生成，mode={mode}，audio={audio_path.name}，duration={audio_duration:.2f}s",
        user_message="开始准备上传音频生成",
        fields={"mode": mode, "audio": audio_path.name, "duration": audio_duration},
    )
    if progress_callback:
        progress_callback(None, "准备数字人素材")
    mode, driver_video_path, asset_name = _resolve_metahuman_driver(
        payload=payload,
        user_id=user_id,
        audio_path=audio_path,
        scope=scope,
        progress_callback=progress_callback,
    )

    start_frame = 0
    if bool(payload.get("random_trim", False)):
        _, _, _, frame_count = get_video_info(str(driver_video_path))
        start_frame = random.randint(0, max(0, frame_count - 1))
        _log_metahuman_technical(scope, f"随机模式已启用，start_frame={start_frame}")

    output_dir = get_data_dir() / "output" / "metahuman_upload" / _safe_user_segment(user_id) / task_id
    output_dir.mkdir(parents=True, exist_ok=True)
    # A reclaimed task keeps the public task id but receives a new claim
    # generation. Isolate each attempt so a late writer can never overwrite the
    # currently claimed attempt's output.
    upload_generation = _metahuman_task_generation_id(task_id)
    output_path = output_dir / f"metahuman_video.{upload_generation}.mp4"
    _log_metahuman_progress(
        scope,
        _format_metahuman_settings_message(payload),
        user_message="口播生成参数已确认",
        fields={
            "enable_gfpgan": bool(payload.get("enable_gfpgan", False)),
            "enable_motion": bool(payload.get("enable_motion", False)),
            "batch_size": int(payload.get("batch_size") or 16),
            "paste_method": str(payload.get("paste_method") or "direct"),
        },
    )
    _log_metahuman_progress(
        scope,
        "开始口型推理，"
        f"gfpgan={bool(payload.get('enable_gfpgan', False))}，"
        f"motion={bool(payload.get('enable_motion', False))}，"
        f"batch_size={int(payload.get('batch_size') or 16)}，"
        f"paste_method={str(payload.get('paste_method') or 'direct')}",
        user_message="开始口型推理",
        fields={
            "enable_gfpgan": bool(payload.get("enable_gfpgan", False)),
            "enable_motion": bool(payload.get("enable_motion", False)),
            "batch_size": int(payload.get("batch_size") or 16),
            "paste_method": str(payload.get("paste_method") or "direct"),
        },
    )
    lip_initial_floor = 0.08 if mode == "multi" else 0.02
    if progress_callback:
        progress_callback(lip_initial_floor, "开始口型推理")
    lip_progress_callback = _scale_lip_sync_progress_callback(
        progress_callback,
        0.12,
        0.92,
        initial_floor=lip_initial_floor,
        task_id=task_id,
    )
    try:
        success, result = service.generate_video(
            audio_path=str(audio_path),
            digital_human_video_path=str(driver_video_path),
            output_path=str(output_path),
            enable_gfpgan=bool(payload.get("enable_gfpgan", False)),
            enable_motion=bool(payload.get("enable_motion", False)),
            start_frame=start_frame,
            batch_size=int(payload.get("batch_size") or 16),
            paste_method=str(payload.get("paste_method") or "direct"),
            pingpong_loop=bool(payload.get("pingpong_loop", False)),
            progress_callback=lip_progress_callback,
        )
    finally:
        if lip_progress_callback is not None:
            lip_progress_callback.stop()
    if not success:
        _log_metahuman_progress(
            scope,
            f"口型推理失败：{result}",
            user_message="口型处理出现异常",
            fields={"error": str(result or "")},
        )
        raise RuntimeError(str(result or "生成数字人口播失败"))

    if progress_callback:
        progress_callback(0.95, "保存口播结果")
    try:
        _, _, duration, _ = _validate_generated_video_file(
            output_path,
            expected_duration_seconds=audio_duration,
        )
        _assert_generated_video_safe(
            output_path,
            user_id=user_id,
            source_type="metahuman_upload_result",
            source_id=task_id,
        )
    except Exception:
        # Never leave a truncated but syntactically playable upload result for
        # the generated-video endpoint to expose.
        with contextlib.suppress(FileNotFoundError):
            output_path.unlink()
        raise
    _log_metahuman_technical(
        scope,
        f"上传音频生成完成，duration={duration}，final={output_path.name}",
    )
    return {
        "video_url": f"/api/video-generation/generated-video/{task_id}/{output_path.name}",
        "project_video_path": str(output_path),
        "duration": duration,
        "asset_name": asset_name,
        "mode": mode,
    }


@register_task_handler("metahuman_upload_generate", queue_name="gpu")
def _run_generate_metahuman_upload_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    user_id = normalize_user_id(payload.get("user_id"))
    audio_path = Path(str(payload.get("audio_path") or ""))
    try:
        user_id = require_sensitive_consent_for_user(user_id)
        _log_metahuman_progress(
            task_id,
            f"上传音频任务开始，user={user_id}",
            user_message="上传音频口播任务开始",
            fields={"user_id": user_id},
        )
        _update_task_progress(task_id, message="准备生成口播", next_message="准备上传音频")
        return _generate_metahuman_upload_video(
            payload,
            user_id,
            task_id,
            progress_callback=lambda progress, message: _update_task_progress(
                task_id,
                progress,
                message,
                _next_metahuman_step(message),
                progress_visible=progress is not None,
            ),
        )
    except Exception as exc:
        _log_metahuman_progress(
            task_id,
            f"上传音频任务失败：{exc}",
            user_message="上传音频口播生成出现异常",
            fields={"error": str(exc)},
        )
        raise
    finally:
        if _should_cleanup_metahuman_task_audio(audio_path, user_id) and audio_path.exists():
            audio_path.unlink(missing_ok=True)


@router.post("/generate", response_model=VideoGenerationResponse)
async def generate_digital_human_video(request: Request, payload: VideoGenerationRequest):
    user_id = require_sensitive_consent(request)
    if direct_gpu_requests_must_use_queue():
        raise HTTPException(
            status_code=503,
            detail="服务端请使用异步口播生成接口 /api/video-generation/generate-task",
        )
    project_name = str(payload.project_id or "").strip()
    if not project_name:
        raise HTTPException(status_code=400, detail="project_id 不能为空")
    require_project_mutable(project_name, user_id)
    lease_id = acquire_project_write_lease(project_name, user_id, owner_id="http:metahuman-generate")
    try:
        result = await run_in_threadpool(
            _generate_metahuman_video,
            {
                "project_name": project_name,
                "mode": "multi" if payload.video_mode == "multi_camera" else "single",
                "digital_human_id": payload.digital_human_id,
                "video_group_name": payload.video_group_name,
                "cut_tempo": payload.cut_tempo,
                "enable_gfpgan": payload.enable_gfpgan,
                "enable_motion": payload.enable_motion,
                "random_trim": payload.random_trim,
                "pingpong_loop": payload.pingpong_loop,
                "batch_size": payload.batch_size,
                "paste_method": payload.paste_method,
                "enable_background_replace": payload.enable_background_replace,
                "bg_type": payload.bg_type,
                "bg_color": payload.bg_color,
                "bg_image_path": payload.bg_image_path,
                "bg_video_path": payload.bg_video_path,
                "refine_foreground": payload.refine_foreground,
            },
            user_id,
        )
        return VideoGenerationResponse(video_path=str(result["project_video_path"]), message="数字人口播生成成功")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"生成口播失败: {str(exc)}") from exc
    finally:
        release_project_write_lease(lease_id)


@router.post("/generate-task", response_model=TaskCreated, status_code=202)
async def generate_digital_human_video_task(request: Request, payload: VideoGenerationTaskRequest):
    user_id = require_sensitive_consent(request)
    require_project_mutable(payload.project_name, user_id)
    task_payload = payload.model_dump()
    task_payload["user_id"] = user_id

    asset_name = ""
    if payload.mode == "single" and payload.digital_human_id:
        item = get_digital_human_service().get_digital_human(payload.digital_human_id, user_id) or {}
        asset_name = str(item.get("name") or "")
    task_payload["digital_human_name"] = asset_name
    task_id = uuid.uuid4().hex[:12]
    processing_updates = _build_metahuman_processing_updates(
        task_id=task_id,
        payload=task_payload,
        asset_name=asset_name,
    )

    submitted_task_id = get_task_manager().submit(
        "metahuman_generate",
        _run_generate_metahuman_task,
        task_payload,
        task_context={
            "user_id": user_id,
            "project_name": payload.project_name,
            "step_key": "step3_metahuman",
            "message": "等待后端开始处理",
            "next_message": "准备生成口播",
            "progress_visible": False,
            # This route reserves the id before persisting the project step so
            # both rows can commit atomically. It is also safe to reuse the
            # existing active task for a retry/double tap on this exact step.
            "allow_reserved_id_idempotency": True,
            # One active writer per project/step. Network retries, double taps,
            # and a second device all recover the same durable task id.
            "idempotency_key": (
                f"metahuman-generate:{user_id}:{payload.project_name}:step3"
            ),
        },
        pass_task_id=True,
        task_id_override=task_id,
        persist_transaction_callback=lambda conn: project_service.update_existing_step_in_transaction(
            conn,
            payload.project_name,
            "step3_metahuman",
            processing_updates,
            user_id,
        ),
    )
    task_id = submitted_task_id

    return TaskCreated(
        task_id=task_id,
        status="pending",
        task_type="metahuman_generate",
        project_name=payload.project_name,
        step_key="step3_metahuman",
    )


@router.post("/driver-audio")
async def upload_driver_audio_for_metahuman(
    request: Request,
    audio_file: UploadFile = File(..., description="驱动音频文件"),
):
    user_id = require_sensitive_consent(request)
    ensure_content_length_within(request, METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES, label="Driver audio")
    await run_in_threadpool(_cleanup_expired_metahuman_driver_audio, user_id)
    return await run_in_threadpool(_save_driver_audio_upload, audio_file, user_id)


@router.get("/driver-audio/{audio_id}")
async def get_driver_audio_for_metahuman(request: Request, audio_id: str):
    user_id = get_current_user_id(request)
    await run_in_threadpool(_cleanup_expired_metahuman_driver_audio, user_id)
    audio_path = _resolve_driver_audio_path(audio_id, user_id)
    media_type = mimetypes.guess_type(str(audio_path))[0] or "audio/mpeg"
    return cacheable_file_response(
        request,
        audio_path,
        media_type=media_type,
        filename=audio_path.name,
        content_disposition_type="inline",
    )


@router.post("/generate-upload-task", response_model=TaskCreated, status_code=202)
async def generate_digital_human_video_upload_task(
    request: Request,
    audio_file: UploadFile | None = File(None, description="驱动音频文件"),
    audio_id: str | None = Form(None),
    mode: str = Form("single"),
    digital_human_id: str | None = Form(None),
    video_group_name: str | None = Form(None),
    cut_tempo: str = Form("knowledge"),
    enable_gfpgan: bool = Form(False),
    enable_motion: bool = Form(False),
    random_trim: bool = Form(False),
    pingpong_loop: bool = Form(False),
    batch_size: int = Form(16),
    paste_method: str = Form("direct"),
):
    user_id = require_sensitive_consent(request)
    ensure_content_length_within(request, METAHUMAN_DRIVER_AUDIO_UPLOAD_MAX_BYTES, label="Driver audio")
    await run_in_threadpool(_cleanup_expired_metahuman_driver_audio, user_id)
    await run_in_threadpool(_cleanup_expired_metahuman_upload_outputs, user_id)
    mode_value = "multi" if mode == "multi" else "single"
    if mode_value == "single" and not str(digital_human_id or "").strip():
        raise HTTPException(status_code=400, detail="请选择单镜头数字人")
    if mode_value == "multi" and not str(video_group_name or "").strip():
        raise HTTPException(status_code=400, detail="请选择多镜头数字人资产")
    if batch_size < 1 or batch_size > 64:
        raise HTTPException(status_code=400, detail="batch_size 必须在 1 到 64 之间")
    if paste_method not in {"direct", "seamless", "mask", "mask_nose"}:
        raise HTTPException(status_code=400, detail="不支持的贴回方式")
    if cut_tempo not in {"fast_sales", "knowledge", "story", "news"}:
        raise HTTPException(status_code=400, detail="不支持的切镜节奏")

    if str(audio_id or "").strip():
        audio_path = str(_resolve_driver_audio_path(str(audio_id), user_id))
    elif audio_file is not None:
        upload_dir = get_data_dir() / "temp_uploads" / "metahuman_generation" / _safe_user_segment(user_id)
        uploaded = await run_in_threadpool(
            _save_driver_audio_upload,
            audio_file,
            user_id,
            target_dir=upload_dir,
        )
        audio_path = str(upload_dir / f"{uploaded['audio_id']}.wav")
    else:
        raise HTTPException(status_code=400, detail="请先上传驱动音频")

    task_payload = {
        "user_id": user_id,
        "audio_path": audio_path,
        "mode": mode_value,
        "digital_human_id": str(digital_human_id or "").strip(),
        "video_group_name": str(video_group_name or "").strip(),
        "cut_tempo": cut_tempo,
        "enable_gfpgan": enable_gfpgan,
        "enable_motion": enable_motion,
        "random_trim": random_trim,
        "pingpong_loop": pingpong_loop,
        "batch_size": batch_size,
        "paste_method": paste_method,
    }

    try:
        task_id = get_task_manager().submit(
            "metahuman_upload_generate",
            _run_generate_metahuman_upload_task,
            task_payload,
            task_context={
                "user_id": user_id,
                "message": "等待后端开始处理",
                "next_message": "准备生成口播",
                "progress_visible": False,
            },
            pass_task_id=True,
        )
    except Exception:
        candidate_audio = Path(audio_path)
        if _should_cleanup_metahuman_task_audio(candidate_audio, user_id):
            candidate_audio.unlink(missing_ok=True)
        raise

    return TaskCreated(
        task_id=task_id,
        status="pending",
        task_type="metahuman_upload_generate",
    )


@router.get("/digital-humans")
async def list_digital_humans(request: Request):
    user_id = get_current_user_id(request)
    items = await run_in_threadpool(get_digital_human_service().list_digital_humans, user_id)
    return {"digital_humans": items}


@router.get("/video-groups", response_model=VideoGroupListResponse)
async def list_video_groups(request: Request):
    user_id = get_current_user_id(request)
    groups = await run_in_threadpool(get_video_group_service().list_video_groups, user_id)
    return VideoGroupListResponse(
        video_groups=[
            VideoGroupInfo(
                name=str(group.get("name") or ""),
                video_count=int(group.get("video_count") or 0),
                total_duration=float(group.get("total_duration") or 0),
            )
            for group in groups
        ]
    )


@router.get("/generated-video/{task_id}/{filename}")
async def get_generated_upload_video(request: Request, task_id: str, filename: str):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    user_id = get_current_user_id(request)
    await run_in_threadpool(_cleanup_expired_metahuman_upload_outputs, user_id)
    video_path = get_data_dir() / "output" / "metahuman_upload" / _safe_user_segment(user_id) / task_id / safe_filename
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Generated metahuman video not found")

    return cacheable_file_response(request, video_path, media_type="video/mp4", filename=safe_filename)


@router.get("/project-video/{project_name}/{filename}")
async def get_project_generated_video(project_name: str, filename: str, request: Request):
    safe_filename = Path(filename).name
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="Invalid video filename")
    user_id = get_current_user_id(request)
    video_path = project_service.get_output_dir(project_name, 2, user_id) / safe_filename
    project = project_service.get_project(project_name, user_id)
    step = (project.get("steps") or {}).get("step3_metahuman") or {}
    referenced_path = Path(str(step.get("project_video_path") or ""))
    step_completed = bool(
        step.get("completed")
        and str(step.get("status") or "").strip().lower() == "completed"
    )
    is_referenced_completed_result = bool(
        step_completed and referenced_path.name == safe_filename
    )
    resolved_legacy_path = ""
    if step_completed and not str(step.get("project_video_path") or "").strip():
        resolved_legacy_path = project_service.resolve_metahuman_video_path(
            project_name, user_id
        )
    is_legacy_canonical = bool(
        step_completed
        and safe_filename
        in {"metahuman_video.mp4", "metahuman_video_bg.mp4"}
        and resolved_legacy_path
        and Path(resolved_legacy_path).resolve(strict=False)
        == video_path.resolve(strict=False)
    )
    if (
        not (is_referenced_completed_result or is_legacy_canonical)
        or not _is_publishable_project_video(video_path)
    ):
        raise HTTPException(status_code=404, detail="Project metahuman video not found")

    return cacheable_file_response(request, video_path, media_type="video/mp4", filename=safe_filename)
