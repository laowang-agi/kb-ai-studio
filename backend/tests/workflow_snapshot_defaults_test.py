from __future__ import annotations

import json
from copy import deepcopy

import pytest

from app.services.cover_text_layout import build_legacy_cover_text_layout
from app.services.workflow_defaults import WORKFLOW_DEFAULTS_VERSION, get_workflow_step_defaults
from app.services.workflow_snapshot_service import (
    WORKFLOW_STEP_KEYS,
    WorkflowSnapshotError,
    build_snapshot,
    get_step_config,
)


def _project(steps: dict | None = None) -> dict:
    return {
        "project_name": "source-project",
        "last_updated": "2026-07-15T12:00:00+08:00",
        "steps": steps or {},
    }


def test_empty_project_resolves_all_eight_steps_from_canonical_defaults() -> None:
    defaults = get_workflow_step_defaults()

    snapshot = build_snapshot(_project())

    expected_steps = deepcopy(defaults)
    expected_steps["step7_cover"]["text_layout"] = build_legacy_cover_text_layout(
        expected_steps["step7_cover"]["style"],
        "",
    )
    assert snapshot["steps"] == expected_steps
    assert snapshot["resolution"]["defaults_version"] == WORKFLOW_DEFAULTS_VERSION == 2
    assert snapshot["steps"]["step2_tts"]["engine"] == "cosyvoice3"
    assert tuple(snapshot["resolution"]["steps"]) == WORKFLOW_STEP_KEYS
    for step_key in WORKFLOW_STEP_KEYS:
        resolution = snapshot["resolution"]["steps"][step_key]
        assert resolution["source"] == "default"
        assert resolution["defaulted_fields"] == sorted(resolution["defaulted_fields"])
        assert resolution["defaulted_fields"]

    # Required assets remain visibly empty so preflight, not snapshotting,
    # remains the gate that explains what the user still has to configure.
    assert snapshot["steps"]["step2_tts"]["voice_id"] == ""
    assert snapshot["steps"]["step3_metahuman"]["digital_human_id"] == ""
    assert snapshot["steps"]["step4_smart_edit"]["library_name"] == ""
    assert snapshot["steps"]["step5_subtitle"]["template_id"] == ""
    assert snapshot["steps"]["step7_cover"]["template_id"] == ""


def test_partial_nested_configuration_deep_merges_and_marks_only_missing_leaves() -> None:
    source = _project(
        {
            "step5_subtitle": {
                "skip_subtitle": False,
                "style": {
                    "font_size": 88,
                    "keyword_enable": True,
                    "custom_extension": {"scale": 1.2},
                },
            },
            "step7_cover": {
                "style": {
                    "bottom_margin": 777,
                    "custom_config": {"badge": "new"},
                }
            },
        }
    )
    original = deepcopy(source)

    snapshot = build_snapshot(source)

    assert source == original
    subtitle = snapshot["steps"]["step5_subtitle"]
    assert subtitle["style"]["font_size"] == 88
    assert subtitle["style"]["keyword_enable"] is True
    assert subtitle["style"]["shadow_alpha"] == 100
    assert subtitle["style"]["custom_extension"] == {"scale": 1.2}
    subtitle_resolution = snapshot["resolution"]["steps"]["step5_subtitle"]
    assert subtitle_resolution["source"] == "mixed"
    assert "style.font_size" not in subtitle_resolution["defaulted_fields"]
    assert "style.keyword_enable" not in subtitle_resolution["defaulted_fields"]
    assert "style.shadow_alpha" in subtitle_resolution["defaulted_fields"]
    assert subtitle_resolution["defaulted_fields"] == sorted(
        subtitle_resolution["defaulted_fields"]
    )

    cover = snapshot["steps"]["step7_cover"]
    assert cover["style"]["bottom_margin"] == 777
    assert cover["style"]["font_size"] == 50
    assert cover["style"]["custom_config"] == {"badge": "new"}


def test_fully_persisted_canonical_configuration_has_no_default_markers() -> None:
    snapshot = build_snapshot(_project(get_workflow_step_defaults()))

    for step_key in WORKFLOW_STEP_KEYS:
        assert snapshot["resolution"]["steps"][step_key] == {
            "source": "persisted",
            "defaulted_fields": [],
        }


def test_step1_copy_content_is_not_part_of_reusable_configuration_snapshot() -> None:
    snapshot = build_snapshot(
        _project(
            {
                "step1_copywriting": {
                    "method": "custom",
                    "custom_text": "current copy",
                    "custom_rewrite_text": "rewritten copy",
                    "final_copy_text": "rewritten copy",
                    "generated_title": "old generated title",
                    "topic": {"generatedCopy": "old topic copy"},
                    "mode_drafts": {"link": {"originalText": "old linked copy"}},
                    "selected_rewrite_template_name": "口播模板",
                }
            }
        )
    )

    assert snapshot["steps"]["step1_copywriting"] == {
        "selected_rewrite_template_name": "口播模板"
    }
    encoded = json.dumps(snapshot, ensure_ascii=False)
    assert "current copy" not in encoded
    assert "rewritten copy" not in encoded
    assert "old generated title" not in encoded
    assert "old topic copy" not in encoded
    assert "old linked copy" not in encoded


def test_default_resolution_metadata_never_enters_handler_step_config() -> None:
    snapshot = build_snapshot(_project())

    config = get_step_config(snapshot, "step5_subtitle")

    assert config == get_workflow_step_defaults()["step5_subtitle"]
    assert "resolution" not in config
    assert "defaults_version" not in config


def test_manual_pip_check_runs_after_default_enable_pip_is_resolved() -> None:
    with pytest.raises(WorkflowSnapshotError, match="manual PIP"):
        build_snapshot(_project({"step4_smart_edit": {"pip_mode": "manual"}}))

    snapshot = build_snapshot(
        _project(
            {
                "step4_smart_edit": {
                    "skip_smart_edit": True,
                    "pip_mode": "manual",
                }
            }
        )
    )
    assert snapshot["steps"]["step4_smart_edit"]["enable_pip"] is True
    assert snapshot["steps"]["step4_smart_edit"]["skip_smart_edit"] is True
