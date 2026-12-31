from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List

from app.services.subtitle_service import SubtitleService
from app.services.subtitle_template_service import SubtitleTemplateService
from libs.kb_utils.subtitle_generator import _find_ffmpeg, _find_ffprobe


class SubtitleTemplateSnapshotService:
    """Generate lightweight preview assets for workflow-saved subtitle templates."""

    def __init__(self) -> None:
        self.backend_dir = Path(__file__).resolve().parents[2]
        self.repo_dir = self.backend_dir.parent
        self.data_dir = self.backend_dir / "data"
        self.generated_root = self.data_dir / "media" / "generated" / "subtitle_templates"
        self.template_service = SubtitleTemplateService()

    def create_template_from_workflow_snapshot(
        self,
        *,
        user_id: str,
        template_id: str,
        template_name: str,
        description: str,
        style: Dict[str, Any],
        source_video_path: str,
        source_srt_path: str,
        title_text: str = "",
    ) -> Dict[str, Any]:
        owner_id = str(user_id or "default_user").strip() or "default_user"
        normalized_id = str(template_id or "").strip() or f"subtitle-template-{uuid.uuid4().hex[:8]}"
        normalized_name = str(template_name or "").strip()
        if not normalized_name:
            raise RuntimeError("模板名称不能为空")

        # Rendering the preview can take several seconds. Fail fast when the
        # user's custom-template library is already full; create_template
        # repeats the authoritative check in its insert transaction.
        self.template_service.assert_can_create_custom_templates(owner_id)

        resolved_video = self._resolve_input_path(source_video_path)
        resolved_srt = self._resolve_input_path(source_srt_path)
        if not resolved_video.exists():
            raise RuntimeError(f"模板预览源视频不存在: {source_video_path}")
        if not resolved_srt.exists():
            raise RuntimeError(f"模板预览源字幕不存在: {source_srt_path}")

        target_dir = self.generated_root / self._safe_path_segment(owner_id) / normalized_id
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=True)

        preview_video_path = target_dir / "preview.mp4"
        preview_cover_path = target_dir / "cover.jpg"
        preview_srt_path = target_dir / "preview.srt"

        try:
            preview_duration = self._render_preview_video(resolved_video, preview_video_path)
            self._render_preview_cover(preview_video_path, preview_cover_path)
            self._write_preview_srt(resolved_srt, preview_srt_path, preview_duration)

            success, message, template = self.template_service.create_template(
                {
                    "id": normalized_id,
                    "name": normalized_name,
                    "description": str(description or "").strip(),
                    "style": style,
                    "previewMode": "project_snapshot",
                    "previewVideoPath": self._to_storage_path(preview_video_path),
                    "previewCoverPath": self._to_storage_path(preview_cover_path),
                    "previewSrtPath": self._to_storage_path(preview_srt_path),
                    "previewTitleText": str(title_text or "").strip(),
                    "previewDurationSec": preview_duration,
                    "isDefault": False,
                    "updatedAt": "",
                },
                owner_id,
            )
            if not success or template is None:
                raise RuntimeError(message or "保存模板失败")
            return template
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise

    def _render_preview_video(self, source_video_path: Path, output_path: Path) -> float:
        meta = self._probe_video(source_video_path)
        width = int(meta["width"])
        height = int(meta["height"])
        duration = max(0.1, min(float(meta["duration"]), 15.0))
        target_width, target_height = (1280, 720) if width >= height else (720, 1280)
        ffmpeg_path = _find_ffmpeg()
        vf = (
            f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
            f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
        )
        cmd = [
            ffmpeg_path,
            "-y",
            "-i",
            str(source_video_path),
            "-t",
            f"{duration:.3f}",
            "-vf",
            vf,
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-b:v",
            "1000k",
            "-maxrate",
            "1200k",
            "-bufsize",
            "2400k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        self._run_command(cmd, "模板预览视频生成失败")
        return duration

    def _render_preview_cover(self, preview_video_path: Path, output_path: Path) -> None:
        ffmpeg_path = _find_ffmpeg()
        commands = [
            [
                ffmpeg_path,
                "-y",
                "-ss",
                "0.5",
                "-i",
                str(preview_video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_path),
            ],
            [
                ffmpeg_path,
                "-y",
                "-i",
                str(preview_video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_path),
            ],
        ]
        last_error: Exception | None = None
        for cmd in commands:
            try:
                self._run_command(cmd, "模板封面抽帧失败")
                return
            except Exception as exc:  # pragma: no cover - fallback path
                last_error = exc
        raise RuntimeError(str(last_error or "模板封面抽帧失败"))

    def _write_preview_srt(self, source_srt_path: Path, output_path: Path, duration: float) -> None:
        segments = SubtitleService._parse_srt_segments(source_srt_path)
        clipped: List[Dict[str, Any]] = []
        for segment in segments:
            start = max(0.0, float(segment.get("start") or 0))
            end = min(duration, float(segment.get("end") or 0))
            if end <= 0 or start >= duration or end <= start:
                continue
            clipped.append(
                {
                    "start": start,
                    "end": end,
                    "text": str(segment.get("text") or "").strip(),
                }
            )

        if not clipped:
            raise RuntimeError("模板预览字幕裁剪失败：前 15 秒内没有可用字幕")

        lines: List[str] = []
        for index, segment in enumerate(clipped, start=1):
            lines.extend(
                [
                    str(index),
                    f"{self._format_srt_timestamp(segment['start'])} --> {self._format_srt_timestamp(segment['end'])}",
                    str(segment["text"]),
                    "",
                ]
            )
        output_path.write_text("\n".join(lines), encoding="utf-8")

    def _probe_video(self, source_video_path: Path) -> Dict[str, Any]:
        ffprobe_path = _find_ffprobe()
        cmd = [
            ffprobe_path,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(source_video_path),
        ]
        completed = self._run_command(cmd, "视频信息读取失败", capture_output=True)
        data = json.loads(completed.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
        duration = float((data.get("format") or {}).get("duration") or 0)
        if width <= 0 or height <= 0 or duration <= 0:
            raise RuntimeError("模板预览源视频分辨率或时长无效")
        return {"width": width, "height": height, "duration": duration}

    def _resolve_input_path(self, raw_path: str) -> Path:
        normalized = str(raw_path or "").strip()
        if not normalized:
            return Path("")
        candidate = Path(normalized)
        if candidate.is_absolute():
            return candidate

        relative_value = normalized.replace("\\", "/").lstrip("/")
        search_roots = [
            self.data_dir,
            self.backend_dir,
            self.repo_dir,
            Path.cwd(),
        ]
        for root in search_roots:
            resolved = root / relative_value
            if resolved.exists():
                return resolved
        return self.data_dir / relative_value

    def resolve_storage_path(self, raw_path: str) -> Path:
        return self._resolve_input_path(raw_path)

    def _to_storage_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.data_dir)).replace("\\", "/")
        except ValueError:
            return str(path)

    @staticmethod
    def _safe_path_segment(value: str) -> str:
        return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(value or "").strip()) or "default_user"

    @staticmethod
    def _format_srt_timestamp(value: float) -> str:
        total_ms = max(0, int(round(float(value) * 1000)))
        hours = total_ms // 3_600_000
        minutes = (total_ms % 3_600_000) // 60_000
        seconds = (total_ms % 60_000) // 1000
        milliseconds = total_ms % 1000
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"

    @staticmethod
    def _run_command(cmd: List[str], error_prefix: str, capture_output: bool = True) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                cmd,
                check=True,
                text=True,
                capture_output=capture_output,
                encoding="utf-8",
                errors="ignore",
            )
        except subprocess.CalledProcessError as exc:
            stderr = (exc.stderr or "").strip()
            stdout = (exc.stdout or "").strip()
            details = stderr or stdout or str(exc)
            raise RuntimeError(f"{error_prefix}: {details}") from exc
