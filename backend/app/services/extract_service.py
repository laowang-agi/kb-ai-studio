"""
文案提取服务
来源: app_kb.py L3313-3755
  - _extract_text_from_video (L3313)
  - _extract_text_from_audio (L3446)
  - _extract_text_from_link  (L3579)

链路:
  音频: SenseVoice 直接识别
  短视频: FFmpeg提取音频 → ClearVoice提纯(可选) → SenseVoice识别
  长视频: Faster-Whisper 分段完整识别
  链接: 下载视频 → 同视频链路
"""
import gc
import json
import hashlib
import logging
import math
import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from app.services.gpu_resource_manager import gpu_task
from libs.kb_utils.ffmpeg_resolver import resolve_ffprobe_path

logger = logging.getLogger("uvicorn.error")
ProgressCallback = Callable[[float, str], None]

_DEFAULT_LONG_FORM_THRESHOLD_SECONDS = 60.0
_LONG_FORM_MODEL_SIZE = "large-v3-turbo"

_LINK_EXTRACTION_SAFE_ERRORS = {
    "unsupported_url": "仅支持有效的平台分享链接",
    "invalid_video_id": "无法识别该抖音作品，请检查分享链接是否完整",
    "unsafe_redirect": "分享链接跳转到了不受支持的页面",
    "redirect_missing": "分享链接未返回有效的作品地址",
    "redirect_loop": "分享链接跳转次数过多，请重新复制后再试",
    "content_unavailable": "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
    "verification_required": "抖音要求进行安全验证，暂时无法自动解析，请稍后重试",
    "browser_unavailable": "服务器抖音解析组件暂不可用，请稍后重试",
    "browser_busy": "抖音解析任务较多，请稍后重试",
    "browser_timeout": "抖音页面加载超时，请稍后重试",
    "content_mismatch": "抖音页面作品与原分享链接不一致",
    "browser_failed": "抖音页面加载失败，请稍后重试",
    "douyin_parse_failed": "抖音链接解析失败，请稍后重试",
    "kuaishou_invalid_video_id": "无法识别该快手作品，请检查分享链接是否完整",
    "kuaishou_content_unavailable": "该快手作品暂时无法访问，可能已删除、设为私密或分享链接已失效",
    "kuaishou_verification_required": "快手要求进行安全验证，暂时无法自动解析，请稍后重试",
    "kuaishou_parse_failed": "快手链接解析失败，请稍后重试",
    "redbook_invalid_video_id": "无法识别该小红书作品，请检查分享链接是否完整",
    "redbook_token_required": "小红书链接缺少安全令牌，请从手机小红书或网页端点击「分享-复制链接」粘贴完整分享口令",
    "redbook_content_unavailable": "该小红书作品暂时无法访问，可能已删除、设为私密或分享链接已过期",
    "redbook_verification_required": "小红书要求进行安全验证，暂时无法自动解析，请重新复制最新分享链接后再试",
    "redbook_image_note_unsupported": "该小红书链接为图文笔记，暂不支持提取口播视频，请粘贴视频笔记链接",
    "redbook_parse_failed": "小红书链接解析失败，请稍后重试",
}


class ExtractLinkError(RuntimeError):
    """A classified, user-safe link extraction failure."""

    def __init__(self, error_code: str) -> None:
        normalized_code = str(error_code or "").strip().lower()
        if normalized_code not in _LINK_EXTRACTION_SAFE_ERRORS:
            normalized_code = "link_extract_failed"
        safe_message = _LINK_EXTRACTION_SAFE_ERRORS.get(
            normalized_code, "视频链接解析失败，请稍后重试"
        )
        super().__init__(f"视频下载失败: {safe_message}")
        self.error_code = normalized_code.upper()


class ExtractService:
    """文案提取：从视频/音频/链接中提取文本"""

    def __init__(self, transcriber=None, downloader=None):
        """
        Args:
            transcriber: AudioTranscriber 实例（或兼容接口），需提供:
                         - transcribe(audio_path, language=...) -> str
                         - transcribe_video(video_path, language=..., enhance_audio=...) -> str
            downloader: VideoDownloader 实例（或兼容接口）
        """
        self._transcriber = transcriber
        self._owns_transcriber = transcriber is None
        self._downloader = downloader

    def _get_transcriber(self):
        if self._transcriber is None:
            from kb_utils.audio_transcriber import AudioTranscriber
            self._transcriber = AudioTranscriber(device="cuda:0")
            self._owns_transcriber = True
        return self._transcriber

    def release_transcriber(self) -> None:
        """Release the transient CUDA ASR model after a queued extraction task."""
        transcriber = self._transcriber
        if transcriber is not None and not self._owns_transcriber:
            return
        self._transcriber = None
        if transcriber is None:
            return

        release = getattr(transcriber, "release", None)
        if callable(release):
            try:
                release()
            except Exception:
                logger.warning("[文案提取] ASR 模型显式释放失败，继续清理引用", exc_info=True)

        for attribute in ("model", "_model"):
            if hasattr(transcriber, attribute):
                try:
                    setattr(transcriber, attribute, None)
                except Exception:
                    pass
        if hasattr(transcriber, "_model_loaded"):
            try:
                setattr(transcriber, "_model_loaded", False)
            except Exception:
                pass
        del transcriber
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            logger.warning("[文案提取] 清理 ASR CUDA 缓存失败", exc_info=True)

    @contextmanager
    def _asr_session(self):
        """Keep model cleanup inside the ASR slot for every caller."""
        with gpu_task("asr"):
            try:
                yield self._get_transcriber()
            finally:
                self.release_transcriber()

    def _get_downloader(self):
        if self._downloader is None:
            from kb_utils.video_downloader import VideoDownloader
            self._downloader = VideoDownloader()
        return self._downloader

    @staticmethod
    def _long_form_threshold_seconds() -> float:
        raw = os.getenv(
            "APP_EXTRACT_LONG_FORM_THRESHOLD_SECONDS",
            str(_DEFAULT_LONG_FORM_THRESHOLD_SECONDS),
        )
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = _DEFAULT_LONG_FORM_THRESHOLD_SECONDS
        if not math.isfinite(value):
            value = _DEFAULT_LONG_FORM_THRESHOLD_SECONDS
        return max(30.0, min(value, 3600.0))

    @staticmethod
    def _probe_media_duration_seconds(media_path: str | Path) -> float:
        """Read authoritative media duration without loading the file into memory."""

        try:
            result = subprocess.run(
                [
                    resolve_ffprobe_path(),
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration:stream=codec_type,duration",
                    "-of",
                    "json",
                    str(media_path),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            payload = json.loads(result.stdout or "{}")
            values: list[float] = []
            for stream in payload.get("streams") or []:
                if str(stream.get("codec_type") or "") != "audio":
                    continue
                try:
                    duration = float(stream.get("duration"))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(duration) and duration > 0:
                    values.append(duration)
            try:
                format_duration = float((payload.get("format") or {}).get("duration"))
            except (TypeError, ValueError):
                format_duration = 0.0
            if math.isfinite(format_duration) and format_duration > 0:
                values.append(format_duration)
            return max(values, default=0.0)
        except Exception:
            logger.warning(
                "[文案提取] 无法读取媒体时长，回退短音频识别链路",
                exc_info=True,
            )
            return 0.0

    @staticmethod
    def _create_long_form_transcriber():
        from libs.kb_utils.faster_whisper_transcriber import FasterWhisperTranscriber

        return FasterWhisperTranscriber(
            model_size=_LONG_FORM_MODEL_SIZE,
            device="cuda",
            compute_type=None,
            download_root=FasterWhisperTranscriber.get_default_download_root(),
            beam_size=5,
            vad_filter=True,
            verbose=False,
        )

    @staticmethod
    def _release_long_form_transcriber(transcriber) -> None:
        if transcriber is not None and hasattr(transcriber, "_model"):
            try:
                transcriber._model = None
            except Exception:
                pass
        del transcriber
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            logger.warning("[文案提取] 清理长音频识别显存失败", exc_info=True)

    def _transcribe_media(
        self,
        media_path: str,
        *,
        enhance_audio: bool,
        initial_prompt: str = "",
        progress_callback: Optional[ProgressCallback] = None,
    ) -> tuple[str, dict]:
        """Choose a complete long-form path while preserving short-form speed."""

        duration = self._probe_media_duration_seconds(media_path)
        threshold = self._long_form_threshold_seconds()
        use_long_form = (
            duration >= threshold
            and (self._transcriber is None or self._owns_transcriber)
        )
        if not use_long_form:
            with self._asr_session() as transcriber:
                raw_text = transcriber.transcribe_video(
                    media_path,
                    language="auto",
                    enhance_audio=enhance_audio,
                )
            return raw_text, {
                "recognition_engine": "sensevoice",
                "media_duration_seconds": duration,
            }

        logger.info(
            "[文案提取] 媒体时长 %.3f 秒，切换长音频完整识别",
            duration,
        )
        if progress_callback:
            progress_callback(0.60, "视频较长，正在分段识别完整内容")
        transcriber = None
        prompt = str(initial_prompt or "").strip()[:500]
        language = "zh" if re.search(r"[\u3400-\u9fff]", prompt) else None
        with gpu_task("asr"):
            try:
                transcriber = self._create_long_form_transcriber()
                result = transcriber.transcribe_with_timestamps(
                    media_path,
                    language=language,
                    initial_prompt=prompt or None,
                )
            finally:
                self._release_long_form_transcriber(transcriber)

        raw_text = str((result or {}).get("text") or "").strip()
        segments = list((result or {}).get("segments") or [])
        if not raw_text or not segments:
            raise RuntimeError("长音频识别结果为空，请稍后重试")
        try:
            recognized_until = float(segments[-1].get("end") or 0.0)
        except (AttributeError, TypeError, ValueError):
            recognized_until = 0.0
        if not math.isfinite(recognized_until) or recognized_until <= 0:
            raise RuntimeError("长音频识别未返回有效时间范围，请稍后重试")
        logger.info(
            "[文案提取] 长音频识别完成：%s 段，覆盖至 %.3f/%.3f 秒，文本长度=%s",
            len(segments),
            recognized_until,
            duration,
            len(raw_text),
        )
        return raw_text, {
            "recognition_engine": "faster_whisper_long_form",
            "media_duration_seconds": duration,
            "recognized_until_seconds": recognized_until,
            "recognition_segment_count": len(segments),
        }

    def extract_from_audio(
        self,
        audio_path: str,
        output_dir: str = None,
        enhance_audio: bool = False,
        project_name: str = "",
        user_id: str = "",
        progress_callback: Optional[ProgressCallback] = None,
    ) -> dict:
        """
        从音频文件提取文案。
        链路: ClearVoice提纯(可选) → SenseVoice识别。

        Args:
            audio_path: 音频文件路径
            output_dir: 可选，保存结果的目录
            enhance_audio: 是否使用 ClearVoice 提纯人声
            project_name: 项目名称，用于持久化上传文件

        Returns:
            {"text": str, "source_type": "audio", "file_paths": dict, "source_file_path": str}
        """
        if progress_callback:
            progress_callback(0.10, "正在准备音频识别")
        enhanced_audio_path = None
        text = ""
        try:
            with self._asr_session() as transcriber:
                transcribe_path = audio_path
                if enhance_audio:
                    if progress_callback:
                        progress_callback(0.30, "正在提纯音频中的人声")
                    enhanced_audio_path = transcriber.enhance_audio_file(
                        audio_path, target_sr=16000
                    )
                    if enhanced_audio_path:
                        transcribe_path = enhanced_audio_path

                if progress_callback:
                    progress_callback(0.55, "正在识别音频内容")
                raw_text = transcriber.transcribe(transcribe_path, language="auto")
            text = self.clean_text(raw_text)
            if progress_callback:
                progress_callback(0.85, "识别完成，正在整理原文")
        finally:
            if enhanced_audio_path and Path(enhanced_audio_path).exists():
                try:
                    Path(enhanced_audio_path).unlink()
                except Exception:
                    pass
            # 将上传文件持久化到项目目录，而非删除
            source_file_path = self._persist_upload(
                audio_path, project_name, "01_copywriting", user_id
            )
        if progress_callback:
            progress_callback(0.95, "原文已提取完成")

        file_paths = {}
        if output_dir and text:
            file_paths = self._save_result(
                text=text,
                output_dir=output_dir,
                base_name=Path(audio_path).stem,
                metadata={
                    "source_type": "audio",
                    "original_filename": Path(audio_path).name,
                    "extraction_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                },
            )

        return {
            "text": text,
            "source_type": "audio",
            "enhance_audio": enhance_audio,
            "file_paths": file_paths,
            "source_file_path": source_file_path,
        }

    def persist_source_upload(
        self,
        file_path: str,
        project_name: str,
        step_dir: str,
        user_id: str = "",
    ) -> str:
        """Persist the original user upload, never a transient normalized derivative."""
        return self._persist_upload(file_path, project_name, step_dir, user_id)

    def extract_from_video(self, video_path: str,
                           output_dir: str = None,
                           enhance_audio: bool = True,
                           project_name: str = "",
                           user_id: str = "",
                           progress_callback: Optional[ProgressCallback] = None) -> dict:
        """
        从视频文件提取文案。
        链路: 短视频使用 SenseVoice；长视频自动使用 Faster-Whisper 分段完整识别

        Args:
            video_path: 视频文件路径
            output_dir: 可选，保存结果的目录
            enhance_audio: 是否使用 ClearVoice 提纯人声（默认开启）
            project_name: 项目名称，用于持久化上传文件

        Returns:
            {"text": str, "source_type": "video", "video_path": str, "file_paths": dict, "source_file_path": str}
        """
        if progress_callback:
            progress_callback(0.10, "正在准备视频识别")
        logger.info("[文案提取] 开始转写视频音频")
        text = ""
        file_paths = {}
        source_file_path = ""
        try:
            if progress_callback:
                progress_callback(0.30, "正在提取并识别视频声音")
            raw_text, recognition = self._transcribe_media(
                video_path,
                enhance_audio=enhance_audio,
                progress_callback=progress_callback,
            )
            text = self.clean_text(raw_text)
            if progress_callback:
                progress_callback(0.85, "识别完成，正在整理原文")
            logger.info("[文案提取] 文案提取完成，文本长度=%s字", len(text))

            if output_dir and text:
                file_paths = self._save_result(
                    text=text,
                    output_dir=output_dir,
                    base_name=Path(video_path).stem,
                    metadata={
                        "source_type": "video",
                        "original_filename": Path(video_path).name,
                        "extraction_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                )
        finally:
            # 将上传文件持久化到项目目录，而非删除
            source_file_path = self._persist_upload(
                video_path, project_name, "01_copywriting", user_id
            )
        if progress_callback:
            progress_callback(0.95, "原文已提取完成")

        return {
            "text": text,
            "source_type": "video",
            "video_path": None,
            "file_paths": file_paths,
            "source_file_path": source_file_path,
            **recognition,
        }

    def extract_from_link(self, share_url: str,
                          save_dir: str = "downloads",
                          output_dir: str = None,
                          enhance_audio: bool = True,
                          user_id: str = "",
                          progress_callback: Optional[ProgressCallback] = None) -> dict:
        """
        从短视频分享链接下载视频并提取文案。
        链路: 下载视频 → 短视频快速识别 / 长视频分段完整识别

        Args:
            share_url: 分享链接（抖音/快手/小红书）
            save_dir: 视频下载保存目录
            output_dir: 可选，保存结果的目录
            enhance_audio: 是否使用 ClearVoice 提纯人声（默认开启）

        Returns:
            {"text": str, "source_type": "link", "platform": str,
             "video_path": str, "video_info": dict, "file_paths": dict}
        """
        if progress_callback:
            progress_callback(0.10, "正在解析分享链接")
        downloader = self._get_downloader()
        save_dir = self._resolve_link_download_dir(save_dir, user_id)
        logger.info("[文案提取] 开始解析分享链接")

        # 检测平台
        platform = downloader.detect_platform(share_url)
        if not platform:
            raise ValueError(
                "无法识别视频平台，请确保链接来自抖音、快手或小红书"
            )

        # 下载视频
        logger.info("[文案提取] 已识别平台: %s", platform)
        if progress_callback:
            progress_callback(0.25, "链接解析完成，正在获取视频")
        success, video_path, video_info = downloader.download_video(
            share_text=share_url,
            save_dir=save_dir,
        )
        if not success:
            error_code = (
                str(video_info.get("error_code") or "").strip().lower()
                if isinstance(video_info, dict)
                else ""
            )
            if error_code:
                raise ExtractLinkError(error_code)
            error_msg = video_info.get("error", "下载失败") if isinstance(video_info, dict) else "下载失败"
            raise RuntimeError(f"视频下载失败: {error_msg}")

        # 转录（FFmpeg提取音频 → ClearVoice提纯 → SenseVoice识别）
        text = ""
        file_paths = {}
        try:
            if progress_callback:
                progress_callback(0.55, "视频已获取，正在识别内容")
            prompt = " ".join(
                str(video_info.get(field) or "").strip()
                for field in ("title", "desc")
                if isinstance(video_info, dict)
            ).strip()
            raw_text, recognition = self._transcribe_media(
                video_path,
                enhance_audio=enhance_audio,
                initial_prompt=prompt,
                progress_callback=progress_callback,
            )
            text = self.clean_text(raw_text)
            if progress_callback:
                progress_callback(0.85, "识别完成，正在整理原文")

            if output_dir and text:
                file_paths = self._save_result(
                    text=text,
                    output_dir=output_dir,
                    base_name=Path(video_path).stem,
                    metadata={
                        "source_type": "link",
                        "source_url": share_url,
                        "platform": platform,
                        "original_filename": video_info.get("title", Path(video_path).name)
                            if isinstance(video_info, dict) else Path(video_path).name,
                        "extraction_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                )
        finally:
            downloaded_video = Path(video_path)
            if downloaded_video.exists():
                try:
                    downloaded_video.unlink()
                    logger.info("[文案提取] 已清理临时下载视频: %s", downloaded_video.name)
                except Exception:
                    logger.warning("[文案提取] 清理临时下载视频失败: %s", downloaded_video)
        if progress_callback:
            progress_callback(0.95, "原文已提取完成")

        safe_video_info = dict(video_info) if isinstance(video_info, dict) else {}
        # CDN URLs are short-lived signed credentials used only by the
        # downloader.  They are not needed by the copywriting UI and must not
        # be persisted in async task results.
        for remote_field in (
            "video_url",
            "video_url_raw",
            "video_url_candidates",
            "cover_url",
            "images",
        ):
            safe_video_info.pop(remote_field, None)

        return {
            "text": text,
            "source_type": "link",
            "platform": platform,
            "video_path": None,
            "video_info": safe_video_info,
            "file_paths": file_paths,
            **recognition,
        }

    # ---- 工具方法 ----

    @staticmethod
    def clean_text(text: str) -> str:
        """
        清理转录文本：去除 emoji 和特殊字符。
        来源: parser/douyin.py clean_text()
        """
        if not text:
            return ""
        # 移除 emoji 和特殊 Unicode 字符（注意不能覆盖 CJK 汉字区块）
        emoji_pattern = re.compile(
            "["
            "\U0001F600-\U0001F64F"  # 表情符号
            "\U0001F300-\U0001F5FF"  # 符号和象形文字
            "\U0001F680-\U0001F6FF"  # 交通和地图
            "\U0001F700-\U0001F77F"  # 炼金术符号
            "\U0001F780-\U0001F7FF"  # 几何形状扩展
            "\U0001F800-\U0001F8FF"  # 补充箭头-C
            "\U0001F900-\U0001F9FF"  # 补充符号和象形文字
            "\U0001FA00-\U0001FA6F"  # 国际象棋符号
            "\U0001FA70-\U0001FAFF"  # 符号和象形文字扩展-A
            "\U0001F1E0-\U0001F1FF"  # 旗帜（区域指示符号）
            "\U00002702-\U000027B0"  # 装饰符号
            "\U000024C2-\U000024FF"  # 带圈字母数字（不越过 CJK）
            "\U0000FE00-\U0000FE0F"  # 变体选择符
            "\U0000200D"             # 零宽连接符（emoji 组合用）
            "\U000020E3"             # 组合用包围键帽
            "\U00002600-\U000026FF"  # 杂项符号
            "\U00002300-\U000023FF"  # 杂项技术符号
            "]+",
            flags=re.UNICODE,
        )
        return emoji_pattern.sub("", text).strip()

    def _persist_upload(
        self, file_path: str, project_name: str, step_dir: str, user_id: str = ""
    ) -> str:
        """
        将上传的临时文件移动到项目目录中持久化保存。
        如果无法移动（如无项目名），则回退为删除临时文件。

        Returns:
            持久化后的文件路径，失败时返回空字符串
        """
        src = Path(file_path)
        if not src.exists():
            return ""

        if not project_name.strip():
            # 没有项目名称，仍然清理临时文件
            try:
                src.unlink()
                logger.info("[文案提取] 无项目名，已清理临时文件: %s", src.name)
            except Exception:
                logger.warning("[文案提取] 清理临时文件失败: %s", src)
            return ""

        try:
            from app.services.project_service import ProjectService

            project_uploads_dir = ProjectService().get_output_dir(project_name.strip(), 0, user_id) / "uploads"
            project_uploads_dir.mkdir(parents=True, exist_ok=True)

            # 去掉 UUID 前缀，恢复原始文件名
            original_name = src.name
            if "_" in original_name:
                maybe_prefix, remainder = original_name.split("_", 1)
                if re.fullmatch(r"[0-9a-fA-F]{8,32}", maybe_prefix):
                    original_name = remainder

            dest = project_uploads_dir / original_name
            # 如果同名文件已存在，添加时间戳后缀
            if dest.exists():
                stem = dest.stem
                suffix = dest.suffix
                ts = datetime.now().strftime("%H%M%S")
                dest = project_uploads_dir / f"{stem}_{ts}{suffix}"

            shutil.move(str(src), str(dest))
            logger.info("[文案提取] 已持久化上传文件: %s -> %s", src.name, dest)
            return str(dest)
        except Exception:
            logger.warning("[文案提取] 持久化上传文件失败，回退清理: %s", src, exc_info=True)
            try:
                src.unlink()
            except Exception:
                pass
            return ""

    @staticmethod
    def _resolve_link_download_dir(save_dir: str, user_id: str = "") -> str:
        from app.core.local_db import get_data_dir
        from app.core.user_context import DEFAULT_USER_ID, normalize_user_id

        resolved_user_id = normalize_user_id(user_id)
        if resolved_user_id == DEFAULT_USER_ID:
            return str(Path(save_dir or "downloads"))
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved_user_id).strip("._-") or "user"
        if safe != resolved_user_id:
            digest = hashlib.sha1(resolved_user_id.encode("utf-8")).hexdigest()[:10]
            safe = f"{safe}-{digest}"
        target = get_data_dir() / "downloads" / "_users" / safe
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    @staticmethod
    def _save_result(text: str, output_dir: str, base_name: str,
                     metadata: dict) -> dict:
        """保存提取结果到文件"""
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        file_paths = {}

        # 保存文案
        txt_path = out / f"{base_name}.txt"
        txt_path.write_text(text, encoding="utf-8")
        file_paths["text"] = str(txt_path)

        # 保存元数据
        metadata["text_file"] = f"{base_name}.txt"
        meta_path = out / f"{base_name}_info.json"
        meta_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        file_paths["metadata"] = str(meta_path)

        return file_paths
