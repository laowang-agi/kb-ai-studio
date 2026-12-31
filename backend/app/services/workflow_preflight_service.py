"""Read-only preflight checks for frozen batch-workflow snapshots.

The preflight is deliberately synchronous and lightweight: it performs only
local SQLite/service lookups and file-existence checks.  It never invokes an
LLM, media processing, browser automation, or any existing step handler.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.cover_text_layout import (
    CoverTextLayoutValidationError,
    normalize_cover_text_layout,
)
from app.services.workflow_snapshot_service import (
    SUPPORTED_WORKFLOW_SNAPSHOT_SCHEMA_VERSIONS,
    WORKFLOW_STEP_KEYS,
)
from app.services.workflow_defaults import get_workflow_step_defaults


Issue = dict[str, str]
_DEFAULT_TTS_ENGINE = str(get_workflow_step_defaults()["step2_tts"]["engine"])


def _issue(code: str, step: str, field: str, message: str) -> Issue:
    return {
        "code": code,
        "step": step,
        "field": field,
        "message": message,
    }


def _default_path_exists(path_value: str) -> bool:
    try:
        path = Path(str(path_value or "").strip())
        return bool(str(path_value or "").strip()) and path.is_file()
    except (OSError, ValueError):
        return False


def _default_user_asset_exists(path_value: str, user_id: str) -> bool:
    """Resolve a product asset through the existing user-scoped path guard."""

    try:
        # Lazy import keeps unit tests independent from the FastAPI app graph.
        from app.api.deps import try_resolve_user_file_path

        return try_resolve_user_file_path(
            path_value,
            user_id,
            label="Workflow cover asset",
        ) is not None
    except Exception:
        return False


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _has_usable_subtitle_style_snapshot(style: Any) -> bool:
    """Return whether a frozen style can render independently of its template."""

    if not isinstance(style, Mapping):
        return False
    font_name = str(style.get("font_name") or "").strip()
    font_size = style.get("font_size")
    if not font_name or isinstance(font_size, bool):
        return False
    try:
        resolved_font_size = float(font_size)
    except (TypeError, ValueError):
        return False
    return math.isfinite(resolved_font_size) and resolved_font_size > 0


def _has_usable_cover_snapshot(step: Mapping[str, Any]) -> bool:
    """Return whether Step 7 can render without consulting a global template."""

    raw_layout = step.get("text_layout")
    if not isinstance(raw_layout, Mapping):
        return False
    try:
        normalized = normalize_cover_text_layout(raw_layout)
    except CoverTextLayoutValidationError:
        return False
    return (
        normalized.get("schema_version") == 2
        and isinstance(normalized.get("canvas"), Mapping)
        and isinstance(normalized.get("layers"), list)
    )


class WorkflowPreflightService:
    """Validate one immutable project-settings snapshot against current user data.

    Dependencies are injected so tests can prove user scoping without touching
    SQLite or the filesystem.  Production obtains the singleton through
    :func:`get_workflow_preflight_service` below.
    """

    def __init__(
        self,
        *,
        legal_consent_service: Any,
        voice_library_service: Any,
        emotion_reference_service: Any,
        digital_human_service: Any,
        video_group_service: Any,
        material_service: Any,
        bgm_service: Any,
        subtitle_template_service: Any,
        cover_template_service: Any,
        path_exists: Callable[[str], bool] = _default_path_exists,
        user_asset_exists: Callable[[str, str], bool] = _default_user_asset_exists,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._legal = legal_consent_service
        self._voices = voice_library_service
        self._emotion_references = emotion_reference_service
        self._digital_humans = digital_human_service
        self._video_groups = video_group_service
        self._materials = material_service
        self._bgm = bgm_service
        self._subtitle_templates = subtitle_template_service
        self._cover_templates = cover_template_service
        self._path_exists = path_exists
        self._user_asset_exists = user_asset_exists
        self._now = now

    def check(self, user_id: str, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        """Return a structured, non-throwing validation result.

        An empty user id is never silently converted to ``default_user``.  This
        prevents a malformed caller from checking another user's local assets.
        """

        errors: list[Issue] = []
        warnings: list[Issue] = []
        checked_at = _utc_text(self._now())
        owner_id = str(user_id or "").strip()

        steps = self._validate_snapshot(snapshot, errors)
        if steps is not None:
            self._check_manual_pip(steps, errors)

        if not owner_id:
            errors.append(
                _issue(
                    "user_id_required",
                    "workflow",
                    "user_id",
                    "无法确认当前用户，不能校验用户素材。",
                )
            )
            return self._result(errors, warnings, checked_at)

        self._check_legal(owner_id, errors)
        if steps is None:
            return self._result(errors, warnings, checked_at)

        self._check_step2(owner_id, steps["step2_tts"], errors)
        self._check_step3(owner_id, steps["step3_metahuman"], errors)
        self._check_step4(owner_id, steps["step4_smart_edit"], errors, warnings)
        self._check_step5(owner_id, steps["step5_subtitle"], errors)
        self._check_step6(owner_id, steps["step6_bgm"], errors)
        self._check_step7(owner_id, steps["step7_cover"], errors)
        return self._result(errors, warnings, checked_at)

    @staticmethod
    def _result(errors: list[Issue], warnings: list[Issue], checked_at: str) -> dict[str, Any]:
        return {
            "ok": not errors,
            "errors": errors,
            "warnings": warnings,
            "checked_at": checked_at,
        }

    @staticmethod
    def _validate_snapshot(
        snapshot: Mapping[str, Any],
        errors: list[Issue],
    ) -> dict[str, Mapping[str, Any]] | None:
        if not isinstance(snapshot, Mapping):
            errors.append(
                _issue(
                    "snapshot_invalid",
                    "workflow",
                    "snapshot",
                    "当前项目设置快照格式无效，请重新保存设置。",
                )
            )
            return None

        schema_version = snapshot.get("schema_version")
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version not in SUPPORTED_WORKFLOW_SNAPSHOT_SCHEMA_VERSIONS
        ):
            errors.append(
                _issue(
                    "snapshot_schema_unsupported",
                    "workflow",
                    "schema_version",
                    "当前项目设置版本不受支持，请重新保存设置。",
                )
            )
            return None

        raw_steps = snapshot.get("steps")
        if not isinstance(raw_steps, Mapping):
            errors.append(
                _issue(
                    "snapshot_steps_invalid",
                    "workflow",
                    "steps",
                    "当前项目缺少步骤配置，请重新保存设置。",
                )
            )
            return None

        missing_or_invalid = [
            step_key
            for step_key in WORKFLOW_STEP_KEYS
            if step_key not in raw_steps or not isinstance(raw_steps.get(step_key), Mapping)
        ]
        if missing_or_invalid:
            errors.append(
                _issue(
                    "snapshot_steps_invalid",
                    "workflow",
                    "steps",
                    f"当前项目步骤配置不完整：{', '.join(missing_or_invalid)}。",
                )
            )
            return None

        return {step_key: raw_steps[step_key] for step_key in WORKFLOW_STEP_KEYS}

    @staticmethod
    def _check_manual_pip(steps: Mapping[str, Mapping[str, Any]], errors: list[Issue]) -> None:
        step = steps["step4_smart_edit"]
        if bool(step.get("skip_smart_edit", False)):
            return
        if bool(step.get("enable_pip", False)) and str(step.get("pip_mode") or "auto").strip().lower() == "manual":
            errors.append(
                _issue(
                    "manual_pip_not_supported",
                    "step4_smart_edit",
                    "pip_mode",
                    "批量流水线暂不支持手动画中画，请改为自动画中画或跳过智能剪辑。",
                )
            )

    def _check_legal(self, user_id: str, errors: list[Issue]) -> None:
        try:
            status = self._legal.get_status(user_id)
        except Exception:
            errors.append(
                _issue(
                    "legal_status_unavailable",
                    "workflow",
                    "legal_agreement",
                    "暂时无法核验当前协议状态，请稍后重试。",
                )
            )
            return
        if not isinstance(status, Mapping):
            errors.append(
                _issue(
                    "legal_status_unavailable",
                    "workflow",
                    "legal_agreement",
                    "当前协议状态无效，请刷新后重试。",
                )
            )
            return
        if bool(status.get("acceptance_required")):
            errors.append(
                _issue(
                    "legal_acceptance_required",
                    "workflow",
                    "legal_agreement",
                    "协议已更新，请先阅读并同意当前协议后再提交批量任务。",
                )
            )

    def _check_step2(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        engine = str(step.get("engine") or _DEFAULT_TTS_ENGINE).strip().lower()
        engine_is_valid = engine in {"indextts2", "cosyvoice3"}
        if not engine_is_valid:
            errors.append(
                _issue(
                    "tts_engine_invalid",
                    "step2_tts",
                    "engine",
                    "TTS 方案无效，请重新选择配音方案。",
                )
            )

        voice_id = str(step.get("voice_id") or "").strip()
        if not voice_id:
            errors.append(
                _issue(
                    "voice_required",
                    "step2_tts",
                    "voice_id",
                    "请先选择一个音色。",
                )
            )
            return

        try:
            entry = self._voices.get_entry(voice_id, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "voice_check_failed",
                    "step2_tts",
                    "voice_id",
                    "暂时无法核验所选音色，请稍后重试。",
                )
            )
            return
        if not entry:
            errors.append(
                _issue(
                    "voice_not_found",
                    "step2_tts",
                    "voice_id",
                    "所选音色不存在或不属于当前用户，请重新选择。",
                )
            )
            return

        supported = entry.get("supportedEngines") if isinstance(entry, Mapping) else None
        if supported is None and isinstance(entry, Mapping):
            supported = entry.get("supported_engines")
        if engine_is_valid and isinstance(supported, (list, tuple, set)) and supported:
            normalized_supported = {str(value or "").strip().lower() for value in supported}
            if engine not in normalized_supported:
                errors.append(
                    _issue(
                        "voice_engine_unsupported",
                        "step2_tts",
                        "engine",
                        "所选音色不支持当前 TTS 方案，请重新选择音色或方案。",
                    )
                )

        try:
            voice_path = str(self._voices.get_audio_path(voice_id, user_id=user_id) or "").strip()
        except Exception:
            voice_path = ""
        if not voice_path or not self._path_exists(voice_path):
            errors.append(
                _issue(
                    "voice_audio_missing",
                    "step2_tts",
                    "voice_id",
                    "所选音色的参考音频不存在，请重新上传或重新选择。",
                )
            )

        self._check_v2_emotion_reference(user_id, engine, step, errors)

        if engine == "cosyvoice3":
            mode = str(step.get("v3_mode") or "zero_shot").strip().lower()
            if mode not in {"auto", "zero_shot", "cross_lingual", "instruct"}:
                errors.append(
                    _issue(
                        "tts_v3_mode_invalid",
                        "step2_tts",
                        "v3_mode",
                        "方案二模式无效，请重新选择。",
                    )
                )
            if mode == "zero_shot":
                reference_text = str(
                    step.get("prompt_text")
                    or (entry.get("referenceText") if isinstance(entry, Mapping) else "")
                    or ""
                ).strip()
                if not reference_text:
                    errors.append(
                        _issue(
                            "voice_reference_text_required",
                            "step2_tts",
                            "voice_id",
                            "方案二零样本模式需要音色参考文案，请先补全音色信息。",
                        )
                    )
            if mode == "instruct" and not str(step.get("dialect") or step.get("instruct_text") or "").strip():
                errors.append(
                    _issue(
                        "tts_v3_instruction_required",
                        "step2_tts",
                        "dialect",
                        "方案二指令模式需要先选择方言或填写指令。",
                    )
                )

    def _check_v2_emotion_reference(
        self,
        user_id: str,
        engine: str,
        step: Mapping[str, Any],
        errors: list[Issue],
    ) -> None:
        """Validate the optional V2 emotion audio through its user-scoped service."""

        reference_id = str(step.get("emotion_reference_id") or "").strip()
        if engine != "indextts2" or not reference_id:
            return

        try:
            entry = self._emotion_references.get_entry(reference_id, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "emotion_reference_check_failed",
                    "step2_tts",
                    "emotion_reference_id",
                    "暂时无法核验所选情感参考，请稍后重试。",
                )
            )
            return
        if not entry:
            errors.append(
                _issue(
                    "emotion_reference_not_found",
                    "step2_tts",
                    "emotion_reference_id",
                    "所选情感参考不存在或不属于当前用户，请重新选择。",
                )
            )
            return

        try:
            audio_path = str(
                self._emotion_references.get_audio_path(reference_id, user_id=user_id) or ""
            ).strip()
        except Exception:
            audio_path = ""
        if not audio_path or not self._path_exists(audio_path):
            errors.append(
                _issue(
                    "emotion_reference_audio_missing",
                    "step2_tts",
                    "emotion_reference_id",
                    "所选情感参考的音频文件不存在，请重新上传或重新选择。",
                )
            )

    def _check_step3(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        mode = str(step.get("mode") or "single").strip().lower()
        if mode not in {"single", "multi"}:
            errors.append(
                _issue(
                    "metahuman_mode_invalid",
                    "step3_metahuman",
                    "mode",
                    "数字人口播模式无效，请重新选择。",
                )
            )
            return

        if mode == "multi":
            self._check_video_group(user_id, step, errors)
            return

        asset_id = str(step.get("digital_human_id") or "").strip()
        if not asset_id:
            errors.append(
                _issue(
                    "digital_human_required",
                    "step3_metahuman",
                    "digital_human_id",
                    "请先选择一个数字人。",
                )
            )
            return
        try:
            asset = self._digital_humans.get_digital_human(asset_id, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "digital_human_check_failed",
                    "step3_metahuman",
                    "digital_human_id",
                    "暂时无法核验所选数字人，请稍后重试。",
                )
            )
            return
        if not asset:
            errors.append(
                _issue(
                    "digital_human_not_found",
                    "step3_metahuman",
                    "digital_human_id",
                    "所选数字人不存在或不属于当前用户，请重新选择。",
                )
            )
            return
        if str(asset.get("status") or "ready").strip().lower() in {"failed", "blocked", "rejected"}:
            errors.append(
                _issue(
                    "digital_human_unavailable",
                    "step3_metahuman",
                    "digital_human_id",
                    "所选数字人当前不可用，请重新选择。",
                )
            )
            return
        try:
            video_path = str(self._digital_humans.get_video_path(asset_id, user_id=user_id) or "").strip()
        except Exception:
            video_path = ""
        if not video_path or not self._path_exists(video_path):
            errors.append(
                _issue(
                    "digital_human_video_missing",
                    "step3_metahuman",
                    "digital_human_id",
                    "所选数字人的视频文件不存在，请重新上传或重新选择。",
                )
            )

    def _check_video_group(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        group_name = str(step.get("video_group_name") or "").strip()
        if not group_name:
            errors.append(
                _issue(
                    "video_group_required",
                    "step3_metahuman",
                    "video_group_name",
                    "多镜头模式需要先选择一个视频组。",
                )
            )
            return
        try:
            group = self._video_groups.get_video_group(group_name, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "video_group_check_failed",
                    "step3_metahuman",
                    "video_group_name",
                    "暂时无法核验所选视频组，请稍后重试。",
                )
            )
            return
        if not group:
            errors.append(
                _issue(
                    "video_group_not_found",
                    "step3_metahuman",
                    "video_group_name",
                    "所选视频组不存在或不属于当前用户，请重新选择。",
                )
            )
            return
        if str(group.get("status") or "ready").strip().lower() in {"failed", "blocked", "rejected"}:
            errors.append(
                _issue(
                    "video_group_unavailable",
                    "step3_metahuman",
                    "video_group_name",
                    "所选视频组当前不可用，请重新选择。",
                )
            )
            return
        videos = group.get("videos")
        if not isinstance(videos, list) or not videos:
            errors.append(
                _issue(
                    "video_group_empty",
                    "step3_metahuman",
                    "video_group_name",
                    "所选视频组没有可用视频，请重新上传或重新选择。",
                )
            )
            return
        missing_file = any(
            not isinstance(video, Mapping)
            or not str(video.get("path") or "").strip()
            or not self._path_exists(str(video.get("path") or ""))
            for video in videos
        )
        if missing_file:
            errors.append(
                _issue(
                    "video_group_file_missing",
                    "step3_metahuman",
                    "video_group_name",
                    "所选视频组包含缺失的视频文件，请重新上传或重新选择。",
                )
            )

    def _check_step4(
        self,
        user_id: str,
        step: Mapping[str, Any],
        errors: list[Issue],
        warnings: list[Issue],
    ) -> None:
        if bool(step.get("skip_smart_edit", False)) or not bool(step.get("enable_pip", False)):
            return
        if str(step.get("pip_mode") or "auto").strip().lower() != "auto":
            return  # Manual mode already has one precise structural error.

        library_name = str(step.get("library_name") or "").strip()
        if not library_name:
            errors.append(
                _issue(
                    "material_library_required",
                    "step4_smart_edit",
                    "library_name",
                    "自动画中画需要先选择一个素材库。",
                )
            )
            return
        try:
            libraries = self._materials.get_library_list(user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "material_library_check_failed",
                    "step4_smart_edit",
                    "library_name",
                    "暂时无法核验所选素材库，请稍后重试。",
                )
            )
            return
        if library_name not in {str(value) for value in (libraries or [])}:
            errors.append(
                _issue(
                    "material_library_not_found",
                    "step4_smart_edit",
                    "library_name",
                    "所选素材库不存在或不属于当前用户，请重新选择。",
                )
            )
            return
        try:
            materials = self._materials.get_materials_list(library_name, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "material_library_check_failed",
                    "step4_smart_edit",
                    "library_name",
                    "暂时无法核验素材库内容，请稍后重试。",
                )
            )
            return
        if not materials:
            errors.append(
                _issue(
                    "material_library_empty",
                    "step4_smart_edit",
                    "library_name",
                    "所选素材库为空，请先上传素材或关闭画中画。",
                )
            )
            return

        matcher = getattr(self._materials, "get_matchable_materials", None)
        if callable(matcher):
            try:
                matchable = matcher(library_name, limit=1, user_id=user_id)
            except Exception:
                matchable = None
            if matchable == []:
                warnings.append(
                    _issue(
                        "material_library_no_matchable_assets",
                        "step4_smart_edit",
                        "library_name",
                        "素材库暂时没有已识别素材，自动画中画可能会跳过。",
                    )
                )

    def _check_step5(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        if bool(step.get("skip_subtitle", False)):
            return
        style = step.get("style")
        # Rendering treats a persisted style snapshot as authoritative. Keep
        # frozen workflows runnable if their source template is later renamed
        # or deleted.
        if _has_usable_subtitle_style_snapshot(style):
            return
        template_id = str(step.get("template_id") or "").strip()
        if not template_id:
            errors.append(
                _issue(
                    "subtitle_template_required",
                    "step5_subtitle",
                    "template_id",
                    "请先选择一个字幕模板。",
                )
            )
            return
        try:
            template = self._subtitle_templates.get_template(template_id, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "subtitle_template_check_failed",
                    "step5_subtitle",
                    "template_id",
                    "暂时无法核验所选字幕模板，请稍后重试。",
                )
            )
            return
        if not template:
            errors.append(
                _issue(
                    "subtitle_template_not_found",
                    "step5_subtitle",
                    "template_id",
                    "所选字幕模板不存在或不属于当前用户，请重新选择。",
                )
            )

    def _check_step6(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        if bool(step.get("skip_bgm", False)):
            return
        use_random = bool(step.get("use_random_bgm", step.get("random_bgm", True)))
        if use_random:
            try:
                entries = list(self._bgm.list_entries(user_id=user_id) or [])
            except Exception:
                errors.append(
                    _issue(
                        "bgm_library_check_failed",
                        "step6_bgm",
                        "use_random_bgm",
                        "暂时无法核验背景音乐库，请稍后重试。",
                    )
                )
                return
            if not entries:
                errors.append(
                    _issue(
                        "bgm_library_empty",
                        "step6_bgm",
                        "use_random_bgm",
                        "背景音乐设为随机，但当前音乐库为空，请先上传音乐或跳过本步骤。",
                    )
                )
                return
            if not any(self._bgm_entry_is_available(entry, user_id) for entry in entries):
                errors.append(
                    _issue(
                        "bgm_library_unavailable",
                        "step6_bgm",
                        "use_random_bgm",
                        "背景音乐库中的音频文件均不可用，请重新上传。",
                    )
                )
            return

        entry_id = str(step.get("bgm_library_entry_id") or "").strip()
        if not entry_id:
            errors.append(
                _issue(
                    "bgm_required",
                    "step6_bgm",
                    "bgm_library_entry_id",
                    "关闭随机背景音乐后，需要选择一首固定音乐。",
                )
            )
            return
        try:
            entry = self._bgm.get_entry(entry_id, user_id=user_id)
        except Exception:
            errors.append(
                _issue(
                    "bgm_check_failed",
                    "step6_bgm",
                    "bgm_library_entry_id",
                    "暂时无法核验所选背景音乐，请稍后重试。",
                )
            )
            return
        if not entry:
            errors.append(
                _issue(
                    "bgm_not_found",
                    "step6_bgm",
                    "bgm_library_entry_id",
                    "所选背景音乐不存在或不属于当前用户，请重新选择。",
                )
            )
            return
        if not self._bgm_entry_is_available(entry, user_id):
            errors.append(
                _issue(
                    "bgm_audio_missing",
                    "step6_bgm",
                    "bgm_library_entry_id",
                    "所选背景音乐文件不存在，请重新上传或重新选择。",
                )
            )

    def _bgm_entry_is_available(self, entry: Any, user_id: str) -> bool:
        entry_id = str(entry.get("id") or "").strip() if isinstance(entry, Mapping) else ""
        if not entry_id:
            return False
        try:
            path = str(self._bgm.get_audio_path(entry_id, user_id=user_id) or "").strip()
        except Exception:
            return False
        return bool(path) and self._path_exists(path)

    def _check_step7(self, user_id: str, step: Mapping[str, Any], errors: list[Issue]) -> None:
        if step.get("cover_enabled", True) is False:
            return
        if step.get("text_layout") is not None:
            try:
                normalize_cover_text_layout(step.get("text_layout"))
            except CoverTextLayoutValidationError as exc:
                errors.append(
                    _issue(
                        "cover_text_layout_invalid",
                        "step7_cover",
                        "text_layout",
                        f"封面文字图层设置无效：{exc}",
                    )
                )
                return
        template_id = str(step.get("template_id") or "").strip()
        custom_cover_path = str(step.get("custom_cover_path") or "").strip()
        has_cover_snapshot = _has_usable_cover_snapshot(step)
        custom_cover_available = False
        if custom_cover_path:
            custom_cover_available = self._user_asset_exists(custom_cover_path, user_id)
            if not custom_cover_available:
                errors.append(
                    _issue(
                        "custom_cover_missing",
                        "step7_cover",
                        "custom_cover_path",
                        "自定义封面文件不存在或不属于当前用户，请重新上传。",
                    )
                )

        if not template_id and not custom_cover_available and not has_cover_snapshot:
            errors.append(
                _issue(
                    "cover_source_required",
                    "step7_cover",
                    "template_id",
                    "请先选择一个封面模板或上传自定义封面。",
                )
            )
            return

        # A frozen project-local layout or a valid project-owned custom image is
        # authoritative. Historical projects stay runnable after their global
        # template is renamed or deleted.
        if template_id and not custom_cover_available and not has_cover_snapshot:
            try:
                template = self._cover_templates.get_template(template_id, user_id=user_id)
            except Exception:
                errors.append(
                    _issue(
                        "cover_template_check_failed",
                        "step7_cover",
                        "template_id",
                        "暂时无法核验所选封面模板，请稍后重试。",
                    )
                )
            else:
                if not template:
                    errors.append(
                        _issue(
                            "cover_template_not_found",
                            "step7_cover",
                            "template_id",
                            "所选封面模板不存在或不属于当前用户，请重新选择。",
                        )
                    )


_workflow_preflight_service: WorkflowPreflightService | None = None


def get_workflow_preflight_service() -> WorkflowPreflightService:
    """Return the production singleton used by the workflow router/orchestrator."""

    global _workflow_preflight_service
    if _workflow_preflight_service is None:
        # Lazy imports keep this module's pure unit tests fast and avoid creating
        # service directories before the application requests the singleton.
        from app.services.bgm_service import BgmService
        from app.services.cover_template_service import CoverTemplateService
        from app.services.digital_human_service import get_digital_human_service
        from app.services.emotion_reference_service import EmotionReferenceService
        from app.services.legal_consent_service import get_legal_consent_service
        from app.services.material_service import MaterialService
        from app.services.subtitle_template_service import SubtitleTemplateService
        from app.services.video_group_service import get_video_group_service
        from app.services.voice_library_service import VoiceLibraryService

        _workflow_preflight_service = WorkflowPreflightService(
            legal_consent_service=get_legal_consent_service(),
            voice_library_service=VoiceLibraryService(),
            emotion_reference_service=EmotionReferenceService(),
            digital_human_service=get_digital_human_service(),
            video_group_service=get_video_group_service(),
            material_service=MaterialService(),
            bgm_service=BgmService(),
            subtitle_template_service=SubtitleTemplateService(),
            cover_template_service=CoverTemplateService(),
        )
    return _workflow_preflight_service
