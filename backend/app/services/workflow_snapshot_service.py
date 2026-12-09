"""Pure helpers for immutable batch-workflow configuration snapshots.

The workflow orchestrator must only copy configuration from a source project.  It
must never inherit task state or media produced by that project, and it must not
try to resolve the source media for later steps.  Existing step handlers remain
the single source of truth for their normal 5 -> 4 -> 3 media fallback chain.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from app.services.cover_text_layout import (
    derive_legacy_cover_style,
    resolve_cover_text_layout,
)
from app.services.workflow_defaults import (
    WORKFLOW_DEFAULTS_VERSION,
    get_workflow_step_defaults,
)


WORKFLOW_SNAPSHOT_SCHEMA_VERSION = 2
SUPPORTED_WORKFLOW_SNAPSHOT_SCHEMA_VERSIONS = frozenset({1, WORKFLOW_SNAPSHOT_SCHEMA_VERSION})

WORKFLOW_STEP_KEYS = (
    "step1_copywriting",
    "step2_tts",
    "step3_metahuman",
    "step4_smart_edit",
    "step5_subtitle",
    "step6_bgm",
    "step7_cover",
    "step8_publish",
)

_STEP_NUMBER_TO_KEY = {index: key for index, key in enumerate(WORKFLOW_STEP_KEYS, start=1)}

# Runtime fields shared by the current f5 step payloads.  This is intentionally
# explicit: configuration paths such as ``custom_cover_path`` and nested
# template/composition data must survive snapshotting.
_RUNTIME_FIELDS = frozenset(
    {
        "completed",
        "status",
        "error",
        "error_message",
        "message",
        "progress",
        "task_id",
        "task_type",
        "generated_audio_url",
        "generated_video_url",
        "generated_duration",
        "generated_engine",
        "generated_at",
        "generated_signature",
        "generated_stale",
        "project_audio_path",
        "project_video_path",
        "source_text",
        "source_audio_path",
        "source_video_path",
        "source_video_label",
        "source_generated_at",
        "source_file_path",
        "source_signature",
        "source_srt_path",
        "source_srt_task_id",
        "source_srt_last_task_id",
        "source_srt_status",
        "source_srt_error",
        "srt_path",
        "semantic_srt_path",
        "display_srt_path",
        "timeline_path",
        "timeline_video_path",
        "segments",
        "semantic_segments",
        "display_segments",
        "trimmed_video_path",
        "pip_video_path",
        "pip_status",
        "pip_error_message",
        "pip_matches_count",
        "processing_steps",
        "render_engine",
        "render_elapsed_ms",
        "render_metrics",
        "render_settings",
        "render_title_text",
        "render_text_layout",
        "cover_image_path",
        "output_path",
        "output_url",
        "video_url",
        "audio_url",
        "video_path",
        "publish_selected_video_path",
        "publish_selected_video_label",
        "publish_custom_video_path",
        "publish_custom_video_name",
        "custom_video_path",
        "custom_video_name",
        "bgm_audio_path",
        "original_duration",
        "final_duration",
        "source_duration",
        "trimmed_duration",
        "saved_duration",
        "results",
        "publish_results",
        "publish_result_count",
        "publish_status",
        "publish_error",
        "publish_error_message",
        "publish_completed_at",
        "publish_last_run_at",
        "publish_last_video_path",
        "publish_last_cover_path",
        "final_video_meta",
    }
)

# Content belongs to the new workflow item, not to the reusable preset.  Step 1
# is rebuilt by ``build_step1_payload`` after the user supplies each final copy.
_STEP_RUNTIME_FIELDS = {
    "step1_copywriting": frozenset(
        {
            "method",
            "link_url",
            "video_file_name",
            "audio_file_name",
            "custom_text",
            "custom_rewrite_text",
            "custom_rewrite_status",
            "custom_rewrite_error",
            "final_copy_source",
            "final_copy_text",
            "generated_title",
            "generated_topics",
            "title_source_text",
            "last_checked_final_copy_text",
            "last_translated_final_copy_text",
            "topic_ideas",
            "selected_topic_idea",
            "topic_generated_copy",
            "topic",
            "mode_drafts",
            "original_text",
            "rewrite_text",
            "platform",
            "topic",
        }
    ),
    "step4_smart_edit": frozenset(
        {
            "manual_timeline_source",
            "manual_timeline_signature",
            "manual_timeline_segments",
            "manual_matches",
            "manual_project_materials",
        }
    ),
    "step5_subtitle": frozenset({"title_text"}),
    "step7_cover": frozenset({"title_text", "manual_title_text", "binding_overrides"}),
}


class WorkflowSnapshotError(ValueError):
    """Raised when a project cannot safely become a workflow snapshot."""


def build_snapshot(source_state: Mapping[str, Any]) -> dict[str, Any]:
    """Build a JSON-safe, configuration-only snapshot of all eight steps.

    The returned value shares no mutable objects with ``source_state``.  Manual
    PIP is rejected for P0 because it depends on per-copy segment bindings that
    cannot be reused safely in a headless batch.
    """

    if not isinstance(source_state, Mapping):
        raise WorkflowSnapshotError("source project state must be an object")

    raw_steps = source_state.get("steps") or {}
    if not isinstance(raw_steps, Mapping):
        raise WorkflowSnapshotError("source project steps must be an object")

    defaults = get_workflow_step_defaults()
    if tuple(defaults) != WORKFLOW_STEP_KEYS:
        raise WorkflowSnapshotError("workflow defaults must define all eight steps in order")

    cleaned_steps: dict[str, dict[str, Any]] = {}
    resolution_steps: dict[str, dict[str, Any]] = {}
    for step_key in WORKFLOW_STEP_KEYS:
        raw_step = raw_steps.get(step_key) or {}
        if not isinstance(raw_step, Mapping):
            raise WorkflowSnapshotError(f"{step_key} configuration must be an object")
        cleaned = _clean_step_config(step_key, raw_step)
        step_defaults = defaults[step_key]
        defaulted_fields = sorted(_find_defaulted_fields(step_defaults, cleaned))
        resolved_step = _deep_merge(step_defaults, cleaned)
        if step_key == "step7_cover":
            legacy_style = resolved_step.get("style")
            canonical_layout = resolve_cover_text_layout(
                resolved_step.get("text_layout"),
                legacy_style,
                "",
            )
            resolved_step["text_layout"] = canonical_layout
            # Compatibility output is always projected from the primary layer;
            # it never becomes a second writable source for v2 snapshots.
            projected_style = derive_legacy_cover_style(canonical_layout)
            if isinstance(legacy_style, Mapping):
                for key, value in legacy_style.items():
                    if key not in projected_style:
                        projected_style[key] = deepcopy(value)
            resolved_step["style"] = projected_style
        cleaned_steps[step_key] = resolved_step
        resolution_steps[step_key] = {
            "source": (
                "default"
                if not cleaned
                else "mixed"
                if defaulted_fields
                else "persisted"
            ),
            "defaulted_fields": defaulted_fields,
        }

    step4 = cleaned_steps["step4_smart_edit"]
    if (
        not bool(step4.get("skip_smart_edit", False))
        and bool(step4.get("enable_pip", False))
        and str(step4.get("pip_mode") or "auto").strip().lower() == "manual"
    ):
        raise WorkflowSnapshotError("P0 batch workflows do not support manual PIP")

    snapshot = {
        "schema_version": WORKFLOW_SNAPSHOT_SCHEMA_VERSION,
        "source_project": str(source_state.get("project_name") or ""),
        "source_updated_at": str(source_state.get("last_updated") or ""),
        "steps": cleaned_steps,
        "resolution": {
            "defaults_version": WORKFLOW_DEFAULTS_VERSION,
            "steps": resolution_steps,
        },
    }
    _assert_json_serializable(snapshot)
    return snapshot


def build_step1_payload(
    copy_text: str,
    *,
    workflow_run_id: str,
    workflow_item_id: str,
    workflow_version: int,
) -> dict[str, Any]:
    """Create the initial persisted Step 1 payload for one pasted final copy.

    This mirrors the current ``serializeStep1`` custom-copy shape.  It is kept
    incomplete until title generation and the forbidden-word gate both finish;
    only then may the orchestrator mark Step 1 complete and advance to Step 2.
    """

    final_copy = str(copy_text or "").strip()
    if not final_copy:
        raise WorkflowSnapshotError("workflow item copy text cannot be empty")

    run_id = str(workflow_run_id or "").strip()
    item_id = str(workflow_item_id or "").strip()
    if not run_id or not item_id:
        raise WorkflowSnapshotError("workflow run id and item id are required")
    if isinstance(workflow_version, bool) or not isinstance(workflow_version, int) or workflow_version < 1:
        raise WorkflowSnapshotError("workflow version must be a positive integer")

    empty_draft = {
        "originalText": "",
        "rewriteText": "",
        "platform": "",
        "extractStatus": "idle",
        "rewriteStatus": "idle",
        "extractError": "",
        "rewriteError": "",
        "extractTaskId": None,
        "rewriteTaskId": None,
    }
    empty_topic = {
        "method": "input",
        "inputTheme": "",
        "benchmarkLibraryId": "",
        "styleTemplateId": "",
        "ideas": [],
        "selectedIdea": "",
        "generatedCopy": "",
        "ideasStatus": "idle",
        "copyStatus": "idle",
        "ideasError": "",
        "copyError": "",
        "ideasTaskId": None,
        "copyTaskId": None,
    }
    payload: dict[str, Any] = {
        "completed": False,
        "status": "draft",
        "method": "custom",
        "link_url": "",
        "video_file_name": "",
        "audio_file_name": "",
        "custom_text": final_copy,
        "custom_rewrite_text": "",
        "custom_rewrite_status": "idle",
        "custom_rewrite_error": "",
        "custom_rewrite_task_id": None,
        "final_copy_source": "custom",
        "final_copy_text": final_copy,
        "generated_title": "",
        "generated_topics": [],
        "title_source_text": final_copy,
        "title_task_id": "",
        "last_checked_final_copy_text": "",
        "last_translated_final_copy_text": "",
        "topic_benchmark_library_id": "",
        "topic_style_template_id": "",
        "topic_ideas": [],
        "selected_topic_idea": "",
        "topic_generated_copy": "",
        "topic_ideas_task_id": None,
        "topic_copy_task_id": None,
        "extract_task_id": None,
        "rewrite_task_id": None,
        "topic": empty_topic,
        "mode_drafts": {
            "link": deepcopy(empty_draft),
            "video": deepcopy(empty_draft),
            "audio": deepcopy(empty_draft),
        },
        "original_text": final_copy,
        "rewrite_text": "",
        "platform": "",
        "extract_status": "skipped",
        "rewrite_status": "skipped",
        "workflow_run_id": run_id,
        "workflow_item_id": item_id,
        "workflow_version": workflow_version,
    }
    _assert_json_serializable(payload)
    return payload


def get_step_config(snapshot: Mapping[str, Any], step: int | str) -> dict[str, Any]:
    """Return an isolated copy of one already-cleaned step configuration."""

    step_key = _normalize_step_key(step)
    steps = snapshot.get("steps") if isinstance(snapshot, Mapping) else None
    if not isinstance(steps, Mapping):
        raise WorkflowSnapshotError("workflow snapshot steps must be an object")
    value = steps.get(step_key) or {}
    if not isinstance(value, Mapping):
        raise WorkflowSnapshotError(f"{step_key} configuration must be an object")
    return deepcopy(dict(value))


def should_skip_step(snapshot: Mapping[str, Any], step: int | str) -> bool:
    """Read optional-step skip semantics without resolving any media path."""

    step_key = _normalize_step_key(step)
    config = get_step_config(snapshot, step_key)
    if step_key == "step4_smart_edit":
        return bool(config.get("skip_smart_edit", False))
    if step_key == "step5_subtitle":
        return bool(config.get("skip_subtitle", False))
    if step_key == "step6_bgm":
        return bool(config.get("skip_bgm", False))
    if step_key == "step7_cover":
        return config.get("cover_enabled", True) is False
    # P0 deliberately stops after delivery at Step 7.  Keeping Step 8 in the
    # snapshot supports future/manual publishing without making it executable.
    if step_key == "step8_publish":
        return True
    return False


def flatten_cover_style(step_config: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten the persisted nested cover ``style`` into a handler payload.

    Step 7 persists one nested style object, while ``ProjectCoverApplyTaskRequest``
    consumes those style fields at the top level.  Nested values win over stale
    legacy top-level style values.  The input mapping is never modified.
    """

    if not isinstance(step_config, Mapping):
        raise WorkflowSnapshotError("cover configuration must be an object")
    outer = deepcopy(dict(step_config))
    raw_style = outer.pop("style", None)
    if raw_style is None:
        return outer
    if not isinstance(raw_style, Mapping):
        raise WorkflowSnapshotError("cover style must be an object")
    outer.update(deepcopy(dict(raw_style)))
    _assert_json_serializable(outer)
    return outer


def _clean_step_config(step_key: str, raw_step: Mapping[str, Any]) -> dict[str, Any]:
    step_specific_runtime = _STEP_RUNTIME_FIELDS.get(step_key, frozenset())
    return _clean_mapping(raw_step, step_specific_runtime)


def _deep_merge(defaults: Mapping[str, Any], persisted: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively overlay persisted configuration on caller-owned defaults."""

    merged = deepcopy(dict(defaults))
    for raw_key, raw_value in persisted.items():
        key = str(raw_key)
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(raw_value, Mapping):
            merged[key] = _deep_merge(current, raw_value)
        else:
            merged[key] = deepcopy(raw_value)
    return merged


def _find_defaulted_fields(
    defaults: Mapping[str, Any],
    persisted: Mapping[str, Any],
    prefix: str = "",
) -> list[str]:
    """Return default leaf paths absent from persisted configuration.

    An explicitly persisted value, including ``None`` or a non-object value for
    an object default, is an override rather than a missing field.  Downstream
    validation remains responsible for rejecting invalid explicit values.
    """

    missing: list[str] = []
    for raw_key, default_value in defaults.items():
        key = str(raw_key)
        path = f"{prefix}.{key}" if prefix else key
        if key not in persisted:
            if isinstance(default_value, Mapping) and default_value:
                missing.extend(_find_defaulted_fields(default_value, {}, path))
            else:
                missing.append(path)
            continue
        persisted_value = persisted[key]
        if isinstance(default_value, Mapping) and isinstance(persisted_value, Mapping):
            if default_value:
                missing.extend(_find_defaulted_fields(default_value, persisted_value, path))
    return missing


def _clean_mapping(
    value: Mapping[str, Any],
    step_specific_runtime: frozenset[str],
) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key)
        if _is_runtime_field(key, step_specific_runtime):
            continue
        if isinstance(raw_value, Mapping):
            cleaned[key] = _clean_mapping(raw_value, step_specific_runtime)
        elif isinstance(raw_value, list):
            cleaned[key] = [
                _clean_mapping(item, step_specific_runtime) if isinstance(item, Mapping) else deepcopy(item)
                for item in raw_value
            ]
        else:
            cleaned[key] = deepcopy(raw_value)
    return cleaned


def _is_runtime_field(key: str, step_specific_runtime: frozenset[str]) -> bool:
    if key in _RUNTIME_FIELDS or key in step_specific_runtime:
        return True
    if key.startswith("generated_") or key.startswith("output_"):
        return True
    if key.startswith("source_") and key != "source_mode":
        return True
    if key.endswith("_task_id"):
        return True
    if key.endswith("_status"):
        return True
    if key.endswith("_error") or key.endswith("_error_message"):
        return True
    if key.endswith("_render_metrics") or key.endswith("_render_elapsed_ms"):
        return True
    return key in {
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
        "completed_at",
    }


def _normalize_step_key(step: int | str) -> str:
    if isinstance(step, bool):
        raise WorkflowSnapshotError("workflow step must be between 1 and 8")
    if isinstance(step, int):
        step_key = _STEP_NUMBER_TO_KEY.get(step, "")
    else:
        candidate = str(step or "").strip()
        if candidate.isdigit():
            step_key = _STEP_NUMBER_TO_KEY.get(int(candidate), "")
        else:
            step_key = candidate
    if step_key not in WORKFLOW_STEP_KEYS:
        raise WorkflowSnapshotError(f"unknown workflow step: {step}")
    return step_key


def _assert_json_serializable(value: Any) -> None:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise WorkflowSnapshotError(f"workflow snapshot contains non-JSON data: {exc}") from exc
