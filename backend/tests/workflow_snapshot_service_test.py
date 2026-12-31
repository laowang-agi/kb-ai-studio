from __future__ import annotations

import json
from copy import deepcopy

import pytest

from app.services.workflow_snapshot_service import (
    WORKFLOW_SNAPSHOT_SCHEMA_VERSION,
    WorkflowSnapshotError,
    build_snapshot,
    build_step1_payload,
    flatten_cover_style,
    get_step_config,
    should_skip_step,
)


def _source_project() -> dict:
    return {
        "project_name": "测109",
        "last_updated": "2026-07-14T20:10:00+08:00",
        "steps": {
            "step1_copywriting": {
                "completed": True,
                "status": "completed",
                "task_id": "old-step1-task",
                "selected_rewrite_template_name": "口播模板A",
                "custom_text": "旧文案",
                "custom_rewrite_status": "success",
                "final_copy_text": "旧文案",
                "generated_title": "旧标题",
                "generated_topics": ["旧话题"],
                "title_source_text": "旧文案",
                "mode_drafts": {"link": {"originalText": "旧内容", "extractTaskId": "old"}},
            },
            "step2_tts": {
                "completed": True,
                "status": "completed",
                "task_id": "old-tts-task",
                "engine": "cosyvoice3",
                "voice_id": "voice-1",
                "voice_name": "测试音色",
                "speaking_speed": 1.1,
                "volume": 0.9,
                "v3_mode": "zero_shot",
                "source_text": "旧文案",
                "generated_audio_url": "/api/old.wav",
                "project_audio_path": "D:/projects/old.wav",
                "generated_at": 123,
                "error_message": "old error",
            },
            "step3_metahuman": {
                "status": "completed",
                "task_id": "old-human-task",
                "mode": "single",
                "digital_human_id": "human-1",
                "cut_tempo": "knowledge",
                "enable_gfpgan": True,
                "batch_size": 8,
                "paste_method": "direct",
                "source_audio_path": "D:/projects/old.wav",
                "source_generated_at": 123,
                "generated_video_url": "/api/old.mp4",
                "project_video_path": "D:/projects/old.mp4",
            },
            "step4_smart_edit": {
                "status": "completed",
                "skip_smart_edit": False,
                "enable_silence_trim": True,
                "silence_threshold": -38,
                "enable_pip": True,
                "pip_mode": "auto",
                "library_name": "自动素材库",
                "platform": "deepseek",
                "deep_match": True,
                "task_id": "old-edit-task",
                "source_video_path": "D:/projects/step3.mp4",
                "source_generated_at": 456,
                "srt_path": "D:/projects/old.srt",
                "timeline_path": "D:/projects/old-timeline.json",
                "manual_timeline_segments": [{"material_path": "D:/old-material.mp4"}],
                "processing_steps": ["trim", "pip"],
                "render_metrics": {"frames": 30},
            },
            "step5_subtitle": {
                "status": "completed",
                "skip_subtitle": False,
                "template_id": "subtitle-template-1",
                "title_text": "旧标题",
                "style": {
                    "font_name": "Alibaba PuHuiTi 3.0",
                    "font_size": 72,
                    "keyword_enable": True,
                    "keywords": ["重点"],
                },
                "caption_overrides": {"0:1": {"font_size": 88, "scale": 1.1}},
                "task_id": "old-subtitle-render",
                "source_srt_task_id": "old-subtitle-asr",
                "source_srt_path": "D:/projects/old.srt",
                "source_srt_status": "success",
                "timeline_path": "D:/projects/timeline.json",
                "generated_video_url": "/api/subtitled.mp4",
                "project_video_path": "D:/projects/subtitled.mp4",
                "render_elapsed_ms": 980,
                "render_metrics": {"frame_count": 10},
            },
            "step6_bgm": {
                "status": "completed",
                "skip_bgm": False,
                "use_random_bgm": False,
                "bgm_library_entry_id": "bgm-1",
                "bgm_name": "轻快音乐",
                "bgm_audio_path": "D:/library/resolved.mp3",
                "bgm_volume": 0.25,
                "task_id": "old-bgm-task",
                "source_video_path": "D:/projects/subtitled.mp4",
                "project_video_path": "D:/projects/bgm.mp4",
            },
            "step7_cover": {
                "status": "completed",
                "cover_enabled": True,
                "source_mode": "clean_first_frame",
                "custom_cover_path": "D:/project-assets/custom-cover.png",
                "custom_cover_mode": "overlay_text",
                "template_id": "cover-template-1",
                "composition_template": "launch-lockup",
                "style": {
                    "font": "YAF-Subset",
                    "font_size": 96,
                    "stroke_width": 15,
                    "custom_config": {"badge": "新品", "layout": ["title", "badge"]},
                },
                "title_text": "旧标题",
                "manual_title_text": "旧标题",
                "render_title_text": "旧标题",
                "task_id": "old-cover-task",
                "source_video_path": "D:/projects/bgm.mp4",
                "cover_image_path": "D:/projects/cover.png",
                "project_video_path": "D:/projects/covered.mp4",
                "render_engine": "hyperframes",
            },
            "step8_publish": {
                "status": "completed",
                "skip_publish": True,
                "selected_platforms": ["douyin"],
                "account_ids": ["account-1"],
                "publish_mode": "immediate",
                "declaration_type": "ai_generated",
                "task_id": "old-publish-task",
                "publish_results": {"account-1": {"status": "success"}},
                "publish_selected_video_path": "D:/projects/covered.mp4",
                "error_message": "old publish error",
            },
        },
    }


def test_build_snapshot_deep_copies_configuration_and_removes_runtime_state() -> None:
    source = _source_project()
    original = deepcopy(source)

    snapshot = build_snapshot(source)

    assert source == original
    assert snapshot["schema_version"] == WORKFLOW_SNAPSHOT_SCHEMA_VERSION
    assert snapshot["source_project"] == "测109"
    assert snapshot["source_updated_at"] == "2026-07-14T20:10:00+08:00"
    assert list(snapshot["steps"]) == [f"step{index}_{suffix}" for index, suffix in (
        (1, "copywriting"),
        (2, "tts"),
        (3, "metahuman"),
        (4, "smart_edit"),
        (5, "subtitle"),
        (6, "bgm"),
        (7, "cover"),
        (8, "publish"),
    )]

    steps = snapshot["steps"]
    assert steps["step1_copywriting"] == {"selected_rewrite_template_name": "口播模板A"}
    assert steps["step2_tts"]["voice_id"] == "voice-1"
    assert steps["step2_tts"]["engine"] == "cosyvoice3"
    assert steps["step3_metahuman"]["digital_human_id"] == "human-1"
    assert steps["step3_metahuman"]["enable_gfpgan"] is True
    assert steps["step4_smart_edit"]["library_name"] == "自动素材库"
    assert "manual_timeline_segments" not in steps["step4_smart_edit"]
    assert steps["step5_subtitle"]["template_id"] == "subtitle-template-1"
    assert steps["step5_subtitle"]["style"]["font_size"] == 72
    assert steps["step5_subtitle"]["caption_overrides"]["0:1"]["font_size"] == 88
    assert steps["step6_bgm"]["bgm_library_entry_id"] == "bgm-1"
    assert steps["step6_bgm"]["bgm_volume"] == 0.25
    assert steps["step7_cover"]["template_id"] == "cover-template-1"
    assert steps["step7_cover"]["composition_template"] == "launch-lockup"
    assert steps["step7_cover"]["custom_cover_path"] == "D:/project-assets/custom-cover.png"
    assert steps["step7_cover"]["style"]["custom_config"]["badge"] == "新品"
    assert steps["step8_publish"]["selected_platforms"] == ["douyin"]

    encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    assert "old-step1-task" not in encoded
    assert "D:/projects/old.wav" not in encoded
    assert "D:/projects/subtitled.mp4" not in encoded
    assert "D:/projects/timeline.json" not in encoded
    assert "D:/projects/covered.mp4" not in encoded
    assert "render_metrics" not in encoded
    assert "old publish error" not in encoded

    snapshot["steps"]["step5_subtitle"]["style"]["font_size"] = 999
    snapshot["steps"]["step7_cover"]["style"]["custom_config"]["badge"] = "changed"
    assert source["steps"]["step5_subtitle"]["style"]["font_size"] == 72
    assert source["steps"]["step7_cover"]["style"]["custom_config"]["badge"] == "新品"


def test_build_snapshot_rejects_manual_pip() -> None:
    source = _source_project()
    source["steps"]["step4_smart_edit"].update({"enable_pip": True, "pip_mode": "manual"})

    with pytest.raises(WorkflowSnapshotError, match="manual PIP"):
        build_snapshot(source)


@pytest.mark.parametrize("bad_value", [{"not-json"}, float("nan")])
def test_build_snapshot_fails_fast_for_non_json_configuration(bad_value: object) -> None:
    source = _source_project()
    source["steps"]["step2_tts"]["voice_config"] = bad_value

    with pytest.raises(WorkflowSnapshotError, match="non-JSON"):
        build_snapshot(source)


def test_build_step1_payload_matches_custom_serializer_shape_and_stays_incomplete() -> None:
    payload = build_step1_payload(
        "  这是一条最终口播文案。  ",
        workflow_run_id="run-1",
        workflow_item_id="item-1",
        workflow_version=3,
    )

    assert payload["method"] == "custom"
    assert payload["custom_text"] == "这是一条最终口播文案。"
    assert payload["final_copy_source"] == "custom"
    assert payload["final_copy_text"] == "这是一条最终口播文案。"
    assert payload["original_text"] == "这是一条最终口播文案。"
    assert payload["rewrite_text"] == ""
    assert payload["extract_status"] == "skipped"
    assert payload["rewrite_status"] == "skipped"
    assert payload["generated_title"] == ""
    assert payload["generated_topics"] == []
    assert payload["title_source_text"] == "这是一条最终口播文案。"
    assert payload["title_task_id"] == ""
    assert payload["last_checked_final_copy_text"] == ""
    assert payload["completed"] is False
    assert payload["status"] == "draft"
    assert payload["workflow_run_id"] == "run-1"
    assert payload["workflow_item_id"] == "item-1"
    assert payload["workflow_version"] == 3
    assert set(payload["mode_drafts"]) == {"link", "video", "audio"}
    assert payload["mode_drafts"]["link"]["extractTaskId"] is None
    json.dumps(payload, ensure_ascii=False, allow_nan=False)


@pytest.mark.parametrize(
    ("copy_text", "run_id", "item_id", "version"),
    [
        ("   ", "run-1", "item-1", 1),
        ("文案", "", "item-1", 1),
        ("文案", "run-1", "", 1),
        ("文案", "run-1", "item-1", 0),
    ],
)
def test_build_step1_payload_rejects_invalid_identity_or_copy(
    copy_text: str,
    run_id: str,
    item_id: str,
    version: int,
) -> None:
    with pytest.raises(WorkflowSnapshotError):
        build_step1_payload(
            copy_text,
            workflow_run_id=run_id,
            workflow_item_id=item_id,
            workflow_version=version,
        )


def test_step_config_and_skip_helpers_use_snapshot_flags_only() -> None:
    snapshot = build_snapshot(_source_project())
    snapshot["steps"]["step4_smart_edit"]["skip_smart_edit"] = True
    snapshot["steps"]["step5_subtitle"]["skip_subtitle"] = True
    snapshot["steps"]["step6_bgm"]["skip_bgm"] = True
    snapshot["steps"]["step7_cover"]["cover_enabled"] = False

    assert should_skip_step(snapshot, 1) is False
    assert should_skip_step(snapshot, "step4_smart_edit") is True
    assert should_skip_step(snapshot, 5) is True
    assert should_skip_step(snapshot, "6") is True
    assert should_skip_step(snapshot, "step7_cover") is True
    assert should_skip_step(snapshot, 8) is True

    config = get_step_config(snapshot, 4)
    config["library_name"] = "mutated"
    assert snapshot["steps"]["step4_smart_edit"]["library_name"] == "自动素材库"
    assert "source_video_path" not in config


def test_cover_style_flattening_preserves_custom_config_without_mutation() -> None:
    snapshot = build_snapshot(_source_project())
    cover = get_step_config(snapshot, "step7_cover")
    cover["font_size"] = 48  # stale legacy top-level style field
    before = deepcopy(cover)

    flattened = flatten_cover_style(cover)

    assert cover == before
    assert "style" not in flattened
    assert flattened["font"] == "YAF-Subset"
    assert flattened["font_size"] == 96
    assert flattened["stroke_width"] == 15
    assert flattened["custom_config"] == {"badge": "新品", "layout": ["title", "badge"]}
    assert flattened["template_id"] == "cover-template-1"
    assert flattened["composition_template"] == "launch-lockup"
    assert flattened["custom_cover_path"] == "D:/project-assets/custom-cover.png"
