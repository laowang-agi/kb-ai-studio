"""Video editing service for smart-edit workflow."""

from __future__ import annotations

import hashlib
import math
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.general_settings_service import GeneralSettingsService
from app.services.material_service import MATERIAL_LIBRARY_MAX_ASSETS, MaterialService
from app.settings import settings
from libs.kb_utils.silence_trimmer import detect_silence, get_video_duration, trim_video_silence


ProgressCallback = Callable[[float, str], None]


class VideoEditingService:
    """Smart editing service for silence trim and picture-in-picture."""

    def __init__(self, data_dir: str | Path | None = None):
        root = Path(data_dir) if data_dir else get_data_dir()
        self.data_dir = root if root.is_absolute() else get_data_dir()
        self.output_dir = self.data_dir / "output" / "video_editing"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.material_service = MaterialService(self.data_dir)

    def _resolve_video_path(self, video_path: str | Path) -> Path:
        candidate = Path(video_path)
        return candidate if candidate.is_absolute() else self.data_dir / candidate

    @staticmethod
    def _safe_user_segment(user_id: str) -> str:
        resolved = normalize_user_id(user_id)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
        if resolved == DEFAULT_USER_ID:
            return safe
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        return f"{safe}-{digest}"

    def _user_output_dir(self, user_id: str) -> Path:
        resolved = normalize_user_id(user_id)
        target = self.output_dir if resolved == DEFAULT_USER_ID else self.output_dir / "_users" / self._safe_user_segment(resolved)
        target.mkdir(parents=True, exist_ok=True)
        return target

    @staticmethod
    def _existing_text_path(path_value: Optional[str]) -> str:
        raw = str(path_value or "").strip()
        if not raw:
            return ""
        try:
            candidate = Path(raw)
            if candidate.exists() and candidate.stat().st_size > 0:
                return str(candidate)
        except OSError:
            return ""
        return ""

    @staticmethod
    def _existing_file_path(path_value: Optional[str]) -> Optional[Path]:
        raw = str(path_value or "").strip()
        if not raw:
            return None
        try:
            candidate = Path(raw)
            if candidate.exists() and candidate.is_file():
                return candidate
        except OSError:
            return None
        return None

    def trim_silence(
        self,
        video_path: str,
        silence_threshold: float = -40,
        min_silence_duration: float = 0.5,
        keep_silence: float = 0.3,
        output_path: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        try:
            input_path = self._resolve_video_path(video_path)
            if not input_path.exists():
                return {"success": False, "message": f"视频文件不存在: {video_path}", "output_path": None}

            output_target = Path(output_path) if output_path else (self._user_output_dir(user_id) / f"{input_path.stem}_trimmed{input_path.suffix}")
            output_target.parent.mkdir(parents=True, exist_ok=True)

            original_duration = get_video_duration(str(input_path))
            silence_segments = detect_silence(
                str(input_path),
                silence_threshold=silence_threshold,
                min_silence_duration=min_silence_duration,
            )
            result_path = trim_video_silence(
                input_video=str(input_path),
                output_video=str(output_target),
                silence_threshold=silence_threshold,
                min_silence_duration=min_silence_duration,
                keep_silence=keep_silence,
                progress_callback=progress_callback,
            )
            if not result_path or not Path(result_path).exists():
                return {"success": False, "message": "剪气口处理失败", "output_path": None}

            trimmed_duration = get_video_duration(result_path)
            saved_duration = max(0.0, original_duration - trimmed_duration)
            return {
                "success": True,
                "message": "剪气口处理完成",
                "output_path": str(Path(result_path)),
                "original_duration": original_duration,
                "trimmed_duration": trimmed_duration,
                "saved_duration": saved_duration,
                "silence_segments": [
                    {"start": start, "end": end, "duration": end - start}
                    for start, end in silence_segments
                ],
            }
        except Exception as exc:
            print(f"[VideoEditingService] trim_silence failed: {exc}")
            import traceback

            traceback.print_exc()
            return {"success": False, "message": f"剪气口处理失败: {str(exc)}", "output_path": None}

    def apply_picture_in_picture(
        self,
        video_path: str,
        library_name: Optional[str],
        api_key: str,
        model: str = "deepseek-v4-flash",
        deep_match: bool = False,
        platform: str = "deepseek",
        user_id: str = "default_user",
        output_path: Optional[str] = None,
        reference_text: Optional[str] = None,
        cached_srt_path: Optional[str] = None,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        from app.services.subtitle_service import SubtitleService
        from libs.kb_utils.pip_processor import apply_pip_to_video, match_materials_with_llm

        try:
            input_path = self._resolve_video_path(video_path)
            if not input_path.exists():
                return {"success": False, "message": f"视频文件不存在: {video_path}", "output_path": None}

            output_target = Path(output_path) if output_path else (self._user_output_dir(user_id) / "pip" / f"{input_path.stem}_pip{input_path.suffix}")
            output_target.parent.mkdir(parents=True, exist_ok=True)

            def pip_skip(message: str, srt: Optional[str] = None) -> Dict[str, Any]:
                if input_path.resolve() != output_target.resolve():
                    shutil.copy2(input_path, output_target)
                skipped_path = output_target if output_target.exists() else input_path
                return {
                    "success": True,
                    "message": message,
                    "output_path": str(skipped_path),
                    "srt_path": str(Path(srt)) if srt else "",
                    "matches_count": 0,
                    "matches": [],
                    "pip_status": "skipped",
                    "pip_applied": False,
                }

            library_name = str(library_name or "").strip()
            if library_name and library_name not in self.material_service.get_library_list(user_id):
                return {"success": False, "message": f"素材库不存在: {library_name}", "output_path": None}

            materials_info = self.material_service.get_matchable_materials(
                library_name,
                limit=MATERIAL_LIBRARY_MAX_ASSETS,
                user_id=user_id,
            )
            if not materials_info:
                return pip_skip("没有已识别的素材可用于自动画中画，已跳过画中画")

            resolved_api_key = (api_key or "").strip() or self._resolve_pip_api_key(platform, user_id)
            if not resolved_api_key:
                return {"success": False, "message": "未配置画中画匹配所需的 API Key", "output_path": None}

            if progress_callback:
                progress_callback(0.1, "正在生成画中画文案时间轴")

            srt_path = self._existing_text_path(cached_srt_path)
            if not srt_path:
                subtitle_result = SubtitleService(data_dir=str(self.data_dir)).generate_subtitle(
                    video_path=str(input_path),
                    language="zh",
                    reference_text=str(reference_text or "").strip() or None,
                    output_srt_path=str(output_target.parent / f"{input_path.stem}.srt"),
                    output_profile="semantic",
                )
                if subtitle_result.get("success"):
                    srt_path = subtitle_result.get("semantic_srt_path") or subtitle_result.get("srt_path")
                else:
                    srt_path = None
            if not srt_path:
                return {"success": False, "message": "生成画中画时间轴失败", "output_path": None}

            if progress_callback:
                progress_callback(0.5, "正在进行画中画自动匹配")

            platform_key = "deepseek"
            matches = match_materials_with_llm(
                srt_path,
                materials_info,
                resolved_api_key,
                model,
                deep_match,
                platform_key,
            )
            if not matches:
                return pip_skip("没有匹配到合适的画中画素材，已跳过画中画", srt_path)

            material_path_map = {
                str(item["id"]): str(item["material_path"])
                for item in materials_info
                if item.get("id") and item.get("material_path")
            }
            enriched_matches: List[Dict[str, Any]] = []
            for match in matches:
                material_id = str(match.get("material_id") or "").strip()
                if not material_id:
                    print(f"[画中画] 跳过无素材ID的匹配: {match}")
                    continue
                material_path = material_path_map.get(material_id)
                if not material_path:
                    print(f"[画中画] 跳过素材库中不存在的匹配: material_id={material_id}")
                    continue
                current = dict(match)
                current["material_id"] = material_id
                current["material_path"] = material_path
                enriched_matches.append(current)
            if not enriched_matches:
                return pip_skip("没有匹配到可用的画中画素材，已跳过画中画", srt_path)

            if progress_callback:
                progress_callback(0.7, "正在合成画中画")

            result_path = apply_pip_to_video(
                str(input_path),
                enriched_matches,
                self.material_service._user_materials_dir(user_id) / library_name,
                str(output_target),
                progress_callback,
            )
            if not result_path or not Path(result_path).exists():
                return {"success": False, "message": "画中画合成失败", "output_path": None}

            return {
                "success": True,
                "message": "画中画处理完成",
                "output_path": str(Path(result_path)),
                "srt_path": str(Path(srt_path)) if srt_path else "",
                "matches_count": len(enriched_matches),
                "matches": enriched_matches,
            }
        except Exception as exc:
            print(f"[VideoEditingService] apply_picture_in_picture failed: {exc}")
            import traceback

            traceback.print_exc()
            return {"success": False, "message": f"画中画处理失败: {str(exc)}", "output_path": None}

    def prepare_manual_timeline(
        self,
        video_path: str,
        enable_silence_trim: bool = True,
        silence_threshold: float = -40,
        min_silence_duration: float = 0.5,
        keep_silence: float = 0.3,
        output_dir: Optional[str] = None,
        reference_text: Optional[str] = None,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        from app.services.subtitle_service import SubtitleService

        try:
            input_path = self._resolve_video_path(video_path)
            if not input_path.exists():
                return {"success": False, "message": f"视频文件不存在: {video_path}", "segments": []}
            if progress_callback:
                progress_callback(0.10, "正在检查视频并准备时间线")

            target_dir = Path(output_dir) if output_dir else (self.output_dir / "manual_timeline")
            target_dir.mkdir(parents=True, exist_ok=True)
            processing_steps: List[str] = []
            timeline_video_path = str(input_path)

            if enable_silence_trim:
                def manual_trim_progress(progress: float, message: str) -> None:
                    if progress_callback:
                        bounded = max(0.0, min(1.0, float(progress)))
                        progress_callback(0.10 + 0.35 * bounded, message)

                trim_result = self.trim_silence(
                    video_path=str(input_path),
                    silence_threshold=silence_threshold,
                    min_silence_duration=min_silence_duration,
                    keep_silence=keep_silence,
                    output_path=str(target_dir / "manual_timeline_trimmed.mp4"),
                    progress_callback=manual_trim_progress,
                )
                if not trim_result.get("success"):
                    return {"success": False, "message": str(trim_result.get("message") or "视频静音裁剪失败"), "segments": []}
                timeline_video_path = str(trim_result["output_path"])
                processing_steps.append(f"剪气口节省 {float(trim_result.get('saved_duration') or 0):.2f} 秒")

            if progress_callback:
                progress_callback(0.50 if enable_silence_trim else 0.20, "正在识别语音并生成时间线")

            def subtitle_progress(progress: float, message: str) -> None:
                if progress_callback:
                    progress_callback(0.45 + 0.40 * float(progress), message)

            timeline_result = SubtitleService(data_dir=str(self.data_dir)).generate_subtitle(
                video_path=timeline_video_path,
                language="zh",
                reference_text=str(reference_text or "").strip() or None,
                output_srt_path=str(target_dir / "manual_timeline.srt"),
                output_profile="semantic",
                progress_callback=subtitle_progress,
            )
            if not timeline_result.get("success"):
                return {"success": False, "message": str(timeline_result.get("message") or "字幕时间线生成失败"), "segments": []}

            timeline_srt_path = str(timeline_result.get("semantic_srt_path") or timeline_result.get("srt_path") or "")
            raw_segments: List[Dict[str, Any]] = []
            if timeline_srt_path:
                try:
                    raw_segments = SubtitleService._parse_srt_segments(Path(timeline_srt_path))
                except Exception as parse_exc:
                    print(f"[VideoEditingService] parse manual timeline SRT failed, fallback to memory segments: {parse_exc}")
            if not raw_segments:
                raw_segments = list(timeline_result.get("segments") or [])
            if not raw_segments:
                return {"success": False, "message": "没有识别到可用的字幕时间线", "segments": []}

            raw_segments = self._normalize_manual_timeline_segments(raw_segments)
            if not raw_segments:
                return {"success": False, "message": "字幕时间线整理失败", "segments": []}

            segments: List[Dict[str, Any]] = []
            for index, segment in enumerate(raw_segments):
                text_value = str(segment.get("text") or "").strip()
                if not text_value:
                    continue
                start = float(segment.get("start") or 0)
                end = max(float(segment.get("end") or start), start)
                segment_hash = self._manual_timeline_segment_hash(index, text_value)
                payload: Dict[str, Any] = {
                    "segment_id": f"seg_{index + 1}_{segment_hash}",
                    "legacy_segment_id": f"seg_{index + 1}",
                    "segment_hash": segment_hash,
                    "text": text_value,
                    "start": start,
                    "end": end,
                }
                for optional_key in ("word_start_index", "word_end_index", "gap_after"):
                    optional_value = segment.get(optional_key)
                    if optional_value is not None:
                        payload[optional_key] = optional_value
                segments.append(
                    payload
                )

            for seg_pos in range(len(segments)):
                if segments[seg_pos].get("gap_after") is not None:
                    continue
                if seg_pos + 1 < len(segments):
                    gap_value = max(float(segments[seg_pos + 1]["start"]) - float(segments[seg_pos]["end"]), 0.0)
                else:
                    gap_value = 0.0
                segments[seg_pos]["gap_after"] = round(gap_value, 3)

            if not segments:
                return {"success": False, "message": "字幕时间线中没有有效内容", "segments": []}

            processing_steps.append(f"语音识别生成 {len(segments)} 个时间段")
            if str(reference_text or "").strip():
                processing_steps.append("已按最终文案校正时间线")
            if progress_callback:
                progress_callback(0.94, "时间线已生成，正在整理结果")
            return {
                "success": True,
                "message": "时间线生成完成",
                "segments": segments,
                "srt_path": timeline_srt_path,
                "timeline_video_path": timeline_video_path,
                "final_duration": get_video_duration(timeline_video_path),
                "processing_steps": processing_steps,
            }
        except Exception as exc:
            print(f"[VideoEditingService] prepare_manual_timeline failed: {exc}")
            import traceback

            traceback.print_exc()
            return {"success": False, "message": f"时间线生成失败: {str(exc)}", "segments": []}

    @staticmethod
    def _manual_timeline_clean_len(text: Any) -> int:
        return len("".join(char for char in str(text or "") if char.isalnum()))

    @staticmethod
    def _manual_timeline_text_key(text: Any) -> str:
        return "".join(char.lower() for char in str(text or "") if char.isalnum())

    @classmethod
    def _manual_timeline_segment_hash(cls, index: int, text: Any) -> str:
        text_key = cls._manual_timeline_text_key(text)
        raw_key = f"{index + 1}:{text_key}".encode("utf-8", errors="ignore")
        return hashlib.sha1(raw_key).hexdigest()[:10]

    @classmethod
    def _join_manual_timeline_text(cls, left: str, right: str) -> str:
        if not left:
            return right
        if not right:
            return left
        if re.search(r"[A-Za-z0-9]$", left) and re.search(r"^[A-Za-z0-9]", right):
            return f"{left} {right}"
        return f"{left}{right}"

    @classmethod
    def _normalize_manual_timeline_segments(cls, segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for segment in segments:
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            try:
                start = float(segment.get("start") or 0)
            except (TypeError, ValueError):
                start = 0.0
            try:
                end = float(segment.get("end") or start)
            except (TypeError, ValueError):
                end = start
            if end < start:
                end = start
            normalized_segment: Dict[str, Any] = {"text": text, "start": max(start, 0.0), "end": max(end, start)}
            for key in ("word_start_index", "word_end_index"):
                value = segment.get(key)
                if value is not None:
                    try:
                        normalized_segment[key] = int(value)
                    except (TypeError, ValueError):
                        pass
            gap_after = segment.get("gap_after")
            if gap_after is not None:
                try:
                    normalized_segment["gap_after"] = max(float(gap_after), 0.0)
                except (TypeError, ValueError):
                    pass
            normalized.append(normalized_segment)

        if len(normalized) > 1 and (
            cls._manual_timeline_clean_len(normalized[0]["text"]) <= 1
            or normalized[0]["end"] - normalized[0]["start"] < 0.3
        ):
            normalized[1]["text"] = cls._join_manual_timeline_text(normalized[0]["text"], normalized[1]["text"])
            normalized[1]["start"] = normalized[0]["start"]
            if normalized[0].get("word_start_index") is not None:
                normalized[1]["word_start_index"] = normalized[0]["word_start_index"]
            print("[VideoEditingService] manual timeline merged leading tiny segment into next segment")
            normalized = normalized[1:]

        merged: List[Dict[str, Any]] = []
        for segment in normalized:
            clean_len = cls._manual_timeline_clean_len(segment["text"])
            duration = max(float(segment["end"]) - float(segment["start"]), 0.0)
            if merged and (clean_len <= 1 or duration < 0.3):
                merged[-1]["text"] = cls._join_manual_timeline_text(merged[-1]["text"], segment["text"])
                merged[-1]["end"] = max(float(merged[-1]["end"]), float(segment["end"]))
                if segment.get("word_end_index") is not None:
                    merged[-1]["word_end_index"] = segment["word_end_index"]
                if segment.get("gap_after") is not None:
                    merged[-1]["gap_after"] = segment["gap_after"]
                print("[VideoEditingService] manual timeline merged tiny segment into previous segment")
            else:
                merged.append(segment)
        return merged

    def resolve_manual_picture_in_picture_matches(
        self,
        library_name: Optional[str],
        manual_matches: List[Dict[str, Any]],
        user_id: str = DEFAULT_USER_ID,
    ) -> Dict[str, Any]:
        def failure(code: str, message: str) -> Dict[str, Any]:
            return {
                "success": False,
                "code": code,
                "message": message,
                "matches": [],
            }

        def normalize_pip_position(value: Any) -> str:
            raw = str(value or "").strip().lower()
            if raw in {"top", "bottom"}:
                return raw
            return "center"

        matches = list(manual_matches or [])
        if not matches:
            return failure(
                "manual_pip_matches_required",
                "手动画中画未选择任何素材，请先为至少一个片段选择素材",
            )

        resolved_user_id = normalize_user_id(user_id)
        resolved_library_name = str(library_name or "").strip()
        needs_selected_library = any(
            not bool(match.get("_server_resolved"))
            and (
                str(match.get("material_source") or "").strip().lower() == "library"
                or (
                    not str(match.get("material_source") or "").strip()
                    and not str(match.get("material_path") or "").strip()
                )
            )
            for match in matches
            if isinstance(match, dict)
        )
        if (
            resolved_library_name
            and needs_selected_library
            and resolved_library_name not in self.material_service.get_library_list(resolved_user_id)
        ):
            return failure(
                "manual_pip_library_not_found",
                f"手动画中画素材库“{resolved_library_name}”不存在或已被删除，请重新选择素材",
            )

        resolved_matches: List[Dict[str, Any]] = []
        for index, match in enumerate(matches, start=1):
            if not isinstance(match, dict):
                return failure(
                    "manual_pip_match_invalid",
                    f"第 {index} 个手动画中画片段配置无效，请重新选择素材",
                )

            material_id = str(match.get("material_id") or "").strip()
            if not material_id:
                return failure(
                    "manual_pip_material_id_required",
                    f"第 {index} 个手动画中画片段缺少素材标识，请重新选择素材",
                )

            material_source = str(match.get("material_source") or "").strip().lower()
            explicit_path = str(match.get("material_path") or "").strip()
            server_resolved = bool(match.get("_server_resolved"))
            resolved_source = material_source
            material_path: Optional[Path] = None
            if material_source == "project":
                # Project uploads are not material-library rows. They must use
                # the explicit path already checked at the HTTP boundary.
                material_path = self._existing_file_path(explicit_path)
            elif material_source == "library":
                if server_resolved:
                    material_path = self.material_service.validate_user_material_file_path(
                        explicit_path,
                        resolved_user_id,
                    )
                elif resolved_library_name:
                    material_path = self.material_service.get_material_file_path(
                        resolved_library_name,
                        material_id,
                        kind="video",
                        user_id=resolved_user_id,
                    )
                else:
                    # Compatibility fallback for older mobile clients that
                    # omitted library_name. This lookup is always user-scoped.
                    material_path = self.material_service.get_material_video_file_path_by_id(
                        material_id,
                        user_id=resolved_user_id,
                    )
            else:
                # Legacy callers did not send material_source. Prefer their
                # explicit project path before attempting a user-scoped library
                # lookup so a library selection cannot capture it.
                material_path = self._existing_file_path(explicit_path)
                if material_path is not None:
                    resolved_source = "project"
                if material_path is None and resolved_library_name:
                    material_path = self.material_service.get_material_file_path(
                        resolved_library_name,
                        material_id,
                        kind="video",
                        user_id=resolved_user_id,
                    )
                    if material_path is not None:
                        resolved_source = "library"
                if material_path is None and not resolved_library_name:
                    material_path = self.material_service.get_material_video_file_path_by_id(
                        material_id,
                        user_id=resolved_user_id,
                    )
                    if material_path is not None:
                        resolved_source = "library"

            if material_path is None:
                if material_source == "library" and not resolved_library_name:
                    message = (
                        f"第 {index} 个手动画中画素材缺少素材库信息，"
                        "且无法在当前账号中找到，请重新选择素材"
                    )
                elif material_source == "project":
                    message = f"第 {index} 个手动画中画项目素材文件不存在，请重新上传素材"
                elif resolved_library_name:
                    message = (
                        f"第 {index} 个手动画中画素材在素材库"
                        f"“{resolved_library_name}”中不存在或文件已丢失，请重新选择素材"
                    )
                else:
                    message = f"第 {index} 个手动画中画素材文件不存在，请重新选择或上传素材"
                return failure("manual_pip_material_not_found", message)

            try:
                start = float(match.get("start") or 0)
                end = float(match.get("end") or start)
            except (TypeError, ValueError):
                return failure(
                    "manual_pip_time_range_invalid",
                    f"第 {index} 个手动画中画片段时间范围无效，请重新生成时间线",
                )
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                return failure(
                    "manual_pip_time_range_invalid",
                    f"第 {index} 个手动画中画片段时间范围无效，请重新生成时间线",
                )

            resolved_matches.append(
                {
                    "segment_id": str(match.get("segment_id") or "").strip(),
                    "material_id": material_id,
                    "material_source": resolved_source,
                    "start": start,
                    "end": end,
                    "gap_after": match.get("gap_after"),
                    "material_path": str(material_path),
                    "pip_position": normalize_pip_position(match.get("pip_position") or match.get("position")),
                    "_manual_pip": True,
                    "_server_resolved": server_resolved,
                }
            )

        return {
            "success": True,
            "code": "",
            "message": "",
            "matches": resolved_matches,
        }

    def apply_manual_picture_in_picture(
        self,
        video_path: str,
        library_name: Optional[str],
        manual_matches: List[Dict[str, Any]],
        user_id: str = "default_user",
        output_path: Optional[str] = None,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        from libs.kb_utils.pip_processor import apply_pip_to_video

        try:
            input_path = self._resolve_video_path(video_path)
            if not input_path.exists():
                return {"success": False, "message": f"视频文件不存在: {video_path}", "output_path": None}

            library_name = str(library_name or "").strip()
            resolved = self.resolve_manual_picture_in_picture_matches(
                library_name,
                manual_matches,
                user_id,
            )
            if not resolved.get("success"):
                return {
                    "success": False,
                    "code": str(resolved.get("code") or "manual_pip_configuration_invalid"),
                    "message": str(resolved.get("message") or "手动画中画配置不可用"),
                    "output_path": None,
                }
            resolved_matches = list(resolved.get("matches") or [])

            output_target = Path(output_path) if output_path else (self.output_dir / "pip" / f"{input_path.stem}_pip{input_path.suffix}")
            output_target.parent.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                progress_callback(0.65, "正在合成手动画中画")

            result_path = apply_pip_to_video(
                str(input_path),
                resolved_matches,
                self.material_service._user_materials_dir(user_id) / library_name if library_name else output_target.parent,
                str(output_target),
                progress_callback,
            )
            if not result_path or not Path(result_path).exists():
                return {"success": False, "message": "手动画中画合成失败", "output_path": None}

            return {
                "success": True,
                "message": "手动画中画处理完成",
                "output_path": str(Path(result_path)),
                "matches_count": len(resolved_matches),
                "matches": resolved_matches,
            }
        except Exception as exc:
            print(f"[VideoEditingService] apply_manual_picture_in_picture failed: {exc}")
            import traceback

            traceback.print_exc()
            return {"success": False, "message": f"手动画中画处理失败: {str(exc)}", "output_path": None}

    def smart_editing(
        self,
        video_path: str,
        enable_silence_trim: bool = True,
        silence_threshold: float = -40,
        min_silence_duration: float = 0.5,
        keep_silence: float = 0.3,
        enable_pip: bool = False,
        library_name: Optional[str] = None,
        api_key: Optional[str] = None,
        model: str = "deepseek-v4-flash",
        deep_match: bool = False,
        platform: str = "deepseek",
        pip_mode: str = "auto",
        manual_matches: Optional[List[Dict[str, Any]]] = None,
        manual_timeline_srt_path: Optional[str] = None,
        cached_srt_path: Optional[str] = None,
        user_id: str = "default_user",
        reference_text: Optional[str] = None,
        output_dir: Optional[str] = None,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> Dict[str, Any]:
        try:
            processing_steps: List[str] = []
            current_video = video_path
            input_path = self._resolve_video_path(video_path)
            original_duration = get_video_duration(str(input_path)) if input_path.exists() else None
            silence_trim_applied = False
            pip_applied = False
            pip_status = "disabled"
            pip_error_message = ""
            pip_matches_count = 0
            srt_path = ""
            trimmed_video_path = ""
            pip_video_path = ""
            reusable_srt_path = self._existing_text_path(cached_srt_path)
            if progress_callback:
                progress_callback(0.10, "正在检查视频和剪辑设置")

            target_dir = Path(output_dir) if output_dir else self.output_dir
            target_dir.mkdir(parents=True, exist_ok=True)

            def pip_failure(message: Any) -> Dict[str, Any]:
                nonlocal pip_status, pip_error_message, pip_matches_count
                pip_status = "failed"
                pip_error_message = str(message or "画中画处理失败")
                pip_matches_count = 0
                return {
                    "success": False,
                    "message": pip_error_message,
                    "output_path": None,
                    "srt_path": srt_path,
                    "trimmed_video_path": trimmed_video_path,
                    "pip_video_path": pip_video_path,
                    "pip_status": pip_status,
                    "pip_error_message": pip_error_message,
                    "pip_matches_count": pip_matches_count,
                    "silence_trim_applied": silence_trim_applied,
                    "pip_applied": False,
                    "original_duration": original_duration,
                    "final_duration": None,
                    "processing_steps": processing_steps,
                }

            if not enable_silence_trim and not enable_pip:
                if progress_callback:
                    progress_callback(0.85, "无需额外剪辑，正在复制视频结果")
                passthrough_output = target_dir / "smart_edit_video.mp4"
                shutil.copy2(input_path, passthrough_output)
                processing_steps.append("未启用智能剪辑功能，沿用上一步视频结果")
                return {
                    "success": True,
                    "message": "智能剪辑完成",
                    "output_path": str(passthrough_output),
                    "srt_path": srt_path,
                    "trimmed_video_path": trimmed_video_path,
                    "pip_video_path": pip_video_path,
                    "pip_status": pip_status,
                    "pip_error_message": pip_error_message,
                    "pip_matches_count": pip_matches_count,
                    "silence_trim_applied": False,
                    "pip_applied": False,
                    "original_duration": original_duration,
                    "final_duration": get_video_duration(str(passthrough_output)),
                    "processing_steps": processing_steps,
                }

            if enable_silence_trim:
                def trim_progress(progress: float, message: str) -> None:
                    if progress_callback:
                        bounded = max(0.0, min(1.0, float(progress)))
                        progress_callback(0.10 + 0.40 * bounded, message)

                trim_result = self.trim_silence(
                    video_path=current_video,
                    silence_threshold=silence_threshold,
                    min_silence_duration=min_silence_duration,
                    keep_silence=keep_silence,
                    output_path=str(target_dir / "smart_edit_trimmed.mp4"),
                    progress_callback=trim_progress,
                )
                if trim_result["success"]:
                    current_video = str(trim_result["output_path"])
                    silence_trim_applied = True
                    trimmed_video_path = current_video
                    processing_steps.append(f"剪气口：节省 {trim_result['saved_duration']:.2f} 秒")
                    if progress_callback:
                        progress_callback(0.52, "静音片段处理完成")
                else:
                    processing_steps.append(f"剪气口失败：{trim_result['message']}")

            if enable_pip:
                pip_status = "processing"
                if pip_mode == "manual":
                    pip_result = self.apply_manual_picture_in_picture(
                        video_path=current_video,
                        library_name=library_name,
                        manual_matches=list(manual_matches or []),
                        user_id=user_id,
                        output_path=str(target_dir / "smart_edit_video.mp4"),
                        progress_callback=progress_callback,
                    )
                    if pip_result["success"]:
                        current_video = str(pip_result["output_path"])
                        pip_applied = True
                        pip_video_path = current_video
                        if manual_timeline_srt_path:
                            srt_path = str(Path(manual_timeline_srt_path))
                        elif reusable_srt_path:
                            srt_path = reusable_srt_path
                        pip_status = "applied"
                        pip_matches_count = int(pip_result.get("matches_count") or 0)
                        processing_steps.append(f"手动画中画：添加 {pip_matches_count} 个片段")
                    else:
                        processing_steps.append(f"手动画中画失败：{pip_result['message']}")
                        return pip_failure(pip_result.get("message") or "手动画中画合成失败")
                else:
                    if not library_name:
                        message = "画中画已开启，但未选择素材库"
                        processing_steps.append(f"画中画失败：{message}")
                        return pip_failure(message)
                    else:
                        resolved_api_key = (api_key or "").strip() or self._resolve_pip_api_key(platform, user_id)
                        if not resolved_api_key:
                            message = "画中画已开启，但未配置匹配 API Key"
                            processing_steps.append(f"画中画失败：{message}")
                            return pip_failure(message)
                        else:
                            pip_result = self.apply_picture_in_picture(
                                video_path=current_video,
                                library_name=library_name,
                                api_key=resolved_api_key,
                                model=model,
                                deep_match=deep_match,
                                platform=platform,
                                user_id=user_id,
                                output_path=str(target_dir / "smart_edit_video.mp4"),
                                reference_text=reference_text,
                                cached_srt_path=reusable_srt_path or None,
                                progress_callback=progress_callback,
                            )
                            if pip_result["success"]:
                                current_video = str(pip_result["output_path"])
                                pip_result_status = str(pip_result.get("pip_status") or "")
                                pip_matches_count = int(pip_result.get("matches_count") or 0)
                                pip_skipped = pip_result_status == "skipped"
                                pip_applied = not pip_skipped
                                srt_path = str(pip_result.get("srt_path") or "")
                                if pip_skipped:
                                    pip_video_path = ""
                                    pip_status = "skipped"
                                    pip_matches_count = 0
                                    pip_error_message = str(pip_result.get("message") or "自动画中画未匹配到可用素材，已跳过")
                                    processing_steps.append(f"画中画跳过：{pip_error_message}")
                                else:
                                    pip_video_path = current_video
                                    pip_status = "applied"
                                    processing_steps.append(f"画中画：添加 {pip_matches_count} 个片段")
                            else:
                                processing_steps.append(f"画中画失败：{pip_result['message']}")
                                return pip_failure(pip_result.get("message") or "画中画处理失败")

            # -- SRT fallback: generate SRT if none was produced by PIP --
            if not srt_path and (silence_trim_applied or enable_silence_trim):
                if reusable_srt_path:
                    srt_path = reusable_srt_path
                    processing_steps.append("复用已有字幕时间轴 (SRT)")
                else:
                    try:
                        from app.services.subtitle_service import SubtitleService

                        if progress_callback:
                            progress_callback(0.85, "正在生成字幕时间轴")
                        current_video_path = self._resolve_video_path(current_video)
                        subtitle_result = SubtitleService(data_dir=str(self.data_dir)).generate_subtitle(
                            video_path=str(current_video_path),
                            language="zh",
                            reference_text=str(reference_text or "").strip() or None,
                            output_srt_path=str(target_dir / f"{current_video_path.stem}.srt"),
                            output_profile="semantic",
                            progress_callback=(
                                lambda progress, message: progress_callback(0.85 + 0.08 * float(progress), message)
                                if progress_callback
                                else None
                            ),
                        )
                        if subtitle_result.get("success"):
                            generated_srt = subtitle_result.get("semantic_srt_path") or subtitle_result.get("srt_path")
                        else:
                            generated_srt = None
                        if generated_srt:
                            srt_path = str(Path(generated_srt))
                            processing_steps.append("已自动生成字幕时间轴 (SRT)")
                    except Exception as srt_exc:
                        print(f"[VideoEditingService] SRT fallback failed: {srt_exc}")
                        processing_steps.append(f"字幕时间轴生成失败: {srt_exc}")

            final_path = self._resolve_video_path(current_video)
            final_duration = get_video_duration(str(final_path)) if final_path.exists() else None
            if progress_callback:
                progress_callback(0.93, "剪辑处理完成，正在整理结果")
            return {
                "success": True,
                "message": "智能剪辑完成",
                "output_path": str(final_path),
                "srt_path": srt_path,
                "trimmed_video_path": trimmed_video_path,
                "pip_video_path": pip_video_path,
                "pip_status": pip_status,
                "pip_error_message": pip_error_message,
                "pip_matches_count": pip_matches_count,
                "silence_trim_applied": silence_trim_applied,
                "pip_applied": pip_applied,
                "original_duration": original_duration,
                "final_duration": final_duration,
                "processing_steps": processing_steps,
            }
        except Exception as exc:
            print(f"[VideoEditingService] smart_editing failed: {exc}")
            import traceback

            traceback.print_exc()
            return {"success": False, "message": f"智能剪辑失败: {str(exc)}", "output_path": None}

    @staticmethod
    def _resolve_pip_api_key(platform: str, user_id: str = DEFAULT_USER_ID) -> str:
        text_configs = GeneralSettingsService().get_settings(user_id).get("text_configs", {})
        config = text_configs.get("deepseek", {}) if isinstance(text_configs, dict) else {}
        return str(config.get("api_key") or settings.DEEPSEEK_API_KEY or "").strip()
