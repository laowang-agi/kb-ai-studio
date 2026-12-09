from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.services.workflow_preflight_service import WorkflowPreflightService
from app.services.workflow_snapshot_service import WORKFLOW_SNAPSHOT_SCHEMA_VERSION, WORKFLOW_STEP_KEYS


USER_ID = "user-a"
NOW = datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc)


class FakeLegal:
    def __init__(self, *, acceptance_required: bool = False, fail: bool = False) -> None:
        self.acceptance_required = acceptance_required
        self.fail = fail
        self.calls: list[str] = []

    def get_status(self, user_id: str):
        self.calls.append(user_id)
        if self.fail:
            raise RuntimeError("database unavailable")
        return {
            "authenticated": True,
            "acceptance_required": self.acceptance_required,
            "current_version": "2026-07",
        }


class FakeVoices:
    def __init__(self) -> None:
        self.entries = {
            "voice-1": {
                "id": "voice-1",
                "referenceText": "参考文案",
                "supportedEngines": ["indextts2", "cosyvoice3"],
            }
        }
        self.paths = {"voice-1": "/voice-1.wav"}
        self.calls: list[tuple[str, str]] = []

    def get_entry(self, entry_id: str, user_id: str):
        self.calls.append(("entry", user_id))
        return self.entries.get(entry_id)

    def get_audio_path(self, entry_id: str, user_id: str):
        self.calls.append(("path", user_id))
        if entry_id not in self.paths:
            raise FileNotFoundError(entry_id)
        return self.paths[entry_id]


class FakeEmotionReferences:
    def __init__(self) -> None:
        self.entries = {
            "emotion-1": {"id": "emotion-1", "user_id": USER_ID},
            "other-user-emotion": {"id": "other-user-emotion", "user_id": "user-b"},
        }
        self.paths = {
            "emotion-1": "/emotion-1.wav",
            "other-user-emotion": "/other-user-emotion.wav",
        }
        self.calls: list[tuple[str, str]] = []

    def get_entry(self, entry_id: str, user_id: str):
        self.calls.append(("entry", user_id))
        entry = self.entries.get(entry_id)
        return entry if entry and entry["user_id"] == user_id else None

    def get_audio_path(self, entry_id: str, user_id: str):
        self.calls.append(("path", user_id))
        entry = self.entries.get(entry_id)
        if not entry or entry["user_id"] != user_id or entry_id not in self.paths:
            raise FileNotFoundError(entry_id)
        return self.paths[entry_id]


class FakeDigitalHumans:
    def __init__(self) -> None:
        self.entries = {"human-1": {"id": "human-1", "status": "ready"}}
        self.paths = {"human-1": "/human-1.mp4"}
        self.calls: list[tuple[str, str]] = []

    def get_digital_human(self, asset_id: str, user_id: str):
        self.calls.append(("entry", user_id))
        return self.entries.get(asset_id)

    def get_video_path(self, asset_id: str, user_id: str):
        self.calls.append(("path", user_id))
        return self.paths.get(asset_id)


class FakeVideoGroups:
    def __init__(self) -> None:
        self.groups = {
            "group-1": {
                "name": "group-1",
                "status": "ready",
                "videos": [{"path": "/group-1-a.mp4"}, {"path": "/group-1-b.mp4"}],
            }
        }
        self.calls: list[tuple[str, str]] = []

    def get_video_group(self, name: str, user_id: str):
        self.calls.append((name, user_id))
        return self.groups.get(name)


class FakeMaterials:
    def __init__(self) -> None:
        self.libraries = {"素材库A": [{"id": "material-1"}]}
        self.matchable = {"素材库A": [{"id": "material-1"}]}
        self.calls: list[tuple[str, str]] = []

    def get_library_list(self, user_id: str):
        self.calls.append(("libraries", user_id))
        return list(self.libraries)

    def get_materials_list(self, library_name: str, user_id: str):
        self.calls.append(("materials", user_id))
        return self.libraries.get(library_name, [])

    def get_matchable_materials(self, library_name: str, limit: int, user_id: str):
        self.calls.append(("matchable", user_id))
        return self.matchable.get(library_name, [])[:limit]


class FakeBgm:
    def __init__(self) -> None:
        self.entries = {"bgm-1": {"id": "bgm-1", "name": "BGM 1"}}
        self.paths = {"bgm-1": "/bgm-1.mp3"}
        self.calls: list[tuple[str, str]] = []

    def list_entries(self, user_id: str):
        self.calls.append(("list", user_id))
        return list(self.entries.values())

    def get_entry(self, entry_id: str, user_id: str):
        self.calls.append(("entry", user_id))
        return self.entries.get(entry_id)

    def get_audio_path(self, entry_id: str, user_id: str):
        self.calls.append(("path", user_id))
        if entry_id not in self.paths:
            raise FileNotFoundError(entry_id)
        return self.paths[entry_id]


class FakeTemplates:
    def __init__(self, template_id: str) -> None:
        self.templates = {template_id: {"id": template_id}}
        self.calls: list[tuple[str, str]] = []

    def get_template(self, template_id: str, user_id: str):
        self.calls.append((template_id, user_id))
        return self.templates.get(template_id)


def valid_snapshot() -> dict:
    steps = {key: {} for key in WORKFLOW_STEP_KEYS}
    steps.update(
        {
            "step2_tts": {"engine": "indextts2", "voice_id": "voice-1"},
            "step3_metahuman": {"mode": "single", "digital_human_id": "human-1"},
            "step4_smart_edit": {
                "skip_smart_edit": False,
                "enable_pip": True,
                "pip_mode": "auto",
                "library_name": "素材库A",
            },
            "step5_subtitle": {"skip_subtitle": False, "template_id": "subtitle-1"},
            "step6_bgm": {"skip_bgm": False, "use_random_bgm": True},
            "step7_cover": {"cover_enabled": True, "template_id": "cover-1"},
        }
    )
    return {"schema_version": WORKFLOW_SNAPSHOT_SCHEMA_VERSION, "steps": steps}


def build_service(
    *,
    legal: FakeLegal | None = None,
    voices: FakeVoices | None = None,
    emotion_references: FakeEmotionReferences | None = None,
    digital_humans: FakeDigitalHumans | None = None,
    video_groups: FakeVideoGroups | None = None,
    materials: FakeMaterials | None = None,
    bgm: FakeBgm | None = None,
    subtitles: FakeTemplates | None = None,
    covers: FakeTemplates | None = None,
    existing_paths: set[str] | None = None,
    user_assets: set[tuple[str, str]] | None = None,
):
    dependencies = {
        "legal": legal or FakeLegal(),
        "voices": voices or FakeVoices(),
        "emotion_references": emotion_references or FakeEmotionReferences(),
        "digital_humans": digital_humans or FakeDigitalHumans(),
        "video_groups": video_groups or FakeVideoGroups(),
        "materials": materials or FakeMaterials(),
        "bgm": bgm or FakeBgm(),
        "subtitles": subtitles or FakeTemplates("subtitle-1"),
        "covers": covers or FakeTemplates("cover-1"),
    }
    paths = existing_paths if existing_paths is not None else {
        "/voice-1.wav",
        "/emotion-1.wav",
        "/human-1.mp4",
        "/group-1-a.mp4",
        "/group-1-b.mp4",
        "/bgm-1.mp3",
    }
    allowed_assets = user_assets or set()
    service = WorkflowPreflightService(
        legal_consent_service=dependencies["legal"],
        voice_library_service=dependencies["voices"],
        emotion_reference_service=dependencies["emotion_references"],
        digital_human_service=dependencies["digital_humans"],
        video_group_service=dependencies["video_groups"],
        material_service=dependencies["materials"],
        bgm_service=dependencies["bgm"],
        subtitle_template_service=dependencies["subtitles"],
        cover_template_service=dependencies["covers"],
        path_exists=lambda path: path in paths,
        user_asset_exists=lambda path, user_id: (path, user_id) in allowed_assets,
        now=lambda: NOW,
    )
    return service, dependencies


def error_codes(result: dict) -> set[str]:
    return {item["code"] for item in result["errors"]}


def test_valid_snapshot_checks_every_user_scoped_resource() -> None:
    service, dependencies = build_service()

    result = service.check(USER_ID, valid_snapshot())

    assert result == {
        "ok": True,
        "errors": [],
        "warnings": [],
        "checked_at": "2026-07-14T12:30:00.000000Z",
    }
    assert dependencies["legal"].calls == [USER_ID]
    for key in ("voices", "digital_humans", "materials", "bgm", "subtitles", "covers"):
        assert dependencies[key].calls
        assert {call[-1] for call in dependencies[key].calls} == {USER_ID}


def test_blank_user_never_falls_back_to_default_user_or_reads_assets() -> None:
    service, dependencies = build_service()

    result = service.check("", valid_snapshot())

    assert error_codes(result) == {"user_id_required"}
    assert dependencies["legal"].calls == []
    assert dependencies["voices"].calls == []
    assert dependencies["digital_humans"].calls == []


@pytest.mark.parametrize(
    ("snapshot", "expected_code"),
    [
        ({"schema_version": 99, "steps": {}}, "snapshot_schema_unsupported"),
        ({"schema_version": WORKFLOW_SNAPSHOT_SCHEMA_VERSION, "steps": {}}, "snapshot_steps_invalid"),
        ("bad snapshot", "snapshot_invalid"),
    ],
)
def test_snapshot_schema_failures_are_structured_and_stop_resource_reads(snapshot, expected_code) -> None:
    service, dependencies = build_service()

    result = service.check(USER_ID, snapshot)

    assert expected_code in error_codes(result)
    assert dependencies["legal"].calls == [USER_ID]
    assert dependencies["voices"].calls == []


def test_legacy_v1_snapshot_remains_consumable() -> None:
    service, _ = build_service()
    snapshot = valid_snapshot()
    snapshot["schema_version"] = 1

    result = service.check(USER_ID, snapshot)

    assert "snapshot_schema_unsupported" not in error_codes(result)


def test_manual_pip_is_rejected_but_skipped_step4_bypasses_it() -> None:
    service, _ = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step4_smart_edit"].update({"pip_mode": "manual", "enable_pip": True})

    blocked = service.check(USER_ID, snapshot)
    assert "manual_pip_not_supported" in error_codes(blocked)

    snapshot["steps"]["step4_smart_edit"]["skip_smart_edit"] = True
    skipped = service.check(USER_ID, snapshot)
    assert "manual_pip_not_supported" not in error_codes(skipped)
    assert skipped["ok"] is True


@pytest.mark.parametrize(
    ("legal", "expected_code"),
    [
        (FakeLegal(acceptance_required=True), "legal_acceptance_required"),
        (FakeLegal(fail=True), "legal_status_unavailable"),
    ],
)
def test_current_legal_status_is_a_hard_preflight_gate(legal, expected_code) -> None:
    service, _ = build_service(legal=legal)

    result = service.check(USER_ID, valid_snapshot())

    assert expected_code in error_codes(result)


def test_step2_reports_invalid_missing_and_engine_incompatible_voice() -> None:
    voices = FakeVoices()
    voices.entries["voice-1"]["supportedEngines"] = ["indextts2"]
    service, _ = build_service(voices=voices)
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"] = {"engine": "unknown", "voice_id": "voice-1"}

    invalid = service.check(USER_ID, snapshot)
    assert "tts_engine_invalid" in error_codes(invalid)
    assert "voice_engine_unsupported" not in error_codes(invalid)

    snapshot["steps"]["step2_tts"] = {"engine": "cosyvoice3", "voice_id": "voice-1"}
    incompatible = service.check(USER_ID, snapshot)
    assert "voice_engine_unsupported" in error_codes(incompatible)

    snapshot["steps"]["step2_tts"] = {"engine": "indextts2", "voice_id": "missing"}
    missing = service.check(USER_ID, snapshot)
    assert "voice_not_found" in error_codes(missing)

    snapshot["steps"]["step2_tts"] = {"engine": "indextts2", "voice_id": ""}
    required = service.check(USER_ID, snapshot)
    assert "voice_required" in error_codes(required)


def test_step2_defaults_missing_engine_to_plan_two() -> None:
    voices = FakeVoices()
    voices.entries["voice-1"]["supportedEngines"] = ["cosyvoice3"]
    service, _ = build_service(voices=voices)
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"] = {"voice_id": "voice-1"}

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert "voice_engine_unsupported" not in error_codes(result)


def test_step2_checks_cosyvoice3_mode_requirements() -> None:
    voices = FakeVoices()
    voices.entries["voice-1"]["referenceText"] = ""
    service, _ = build_service(voices=voices)
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"] = {
        "engine": "cosyvoice3",
        "voice_id": "voice-1",
        "v3_mode": "zero_shot",
    }

    zero_shot = service.check(USER_ID, snapshot)
    assert "voice_reference_text_required" in error_codes(zero_shot)

    snapshot["steps"]["step2_tts"]["v3_mode"] = "instruct"
    instruct = service.check(USER_ID, snapshot)
    assert "tts_v3_instruction_required" in error_codes(instruct)


def test_step2_accepts_owned_v2_emotion_reference_with_available_audio() -> None:
    service, dependencies = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"]["emotion_reference_id"] = "emotion-1"

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert dependencies["emotion_references"].calls == [
        ("entry", USER_ID),
        ("path", USER_ID),
    ]


def test_step2_reports_deleted_v2_emotion_reference_audio() -> None:
    emotion_references = FakeEmotionReferences()
    service, _ = build_service(
        emotion_references=emotion_references,
        existing_paths={
            "/voice-1.wav",
            "/human-1.mp4",
            "/group-1-a.mp4",
            "/group-1-b.mp4",
            "/bgm-1.mp3",
        },
    )
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"]["emotion_reference_id"] = "emotion-1"

    result = service.check(USER_ID, snapshot)

    assert "emotion_reference_audio_missing" in error_codes(result)


@pytest.mark.parametrize("reference_id", ["other-user-emotion", "missing-emotion"])
def test_step2_rejects_cross_user_or_missing_v2_emotion_reference(reference_id: str) -> None:
    service, dependencies = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"]["emotion_reference_id"] = reference_id

    result = service.check(USER_ID, snapshot)

    assert "emotion_reference_not_found" in error_codes(result)
    assert dependencies["emotion_references"].calls == [("entry", USER_ID)]


def test_step2_ignores_emotion_reference_for_v3_or_when_id_is_blank() -> None:
    service, dependencies = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step2_tts"].update(
        {
            "engine": "cosyvoice3",
            "v3_mode": "cross_lingual",
            "emotion_reference_id": "missing-emotion",
        }
    )

    v3_result = service.check(USER_ID, snapshot)
    assert "emotion_reference_not_found" not in error_codes(v3_result)
    assert dependencies["emotion_references"].calls == []

    snapshot["steps"]["step2_tts"].update(
        {"engine": "indextts2", "emotion_reference_id": ""}
    )
    blank_result = service.check(USER_ID, snapshot)
    assert "emotion_reference_not_found" not in error_codes(blank_result)
    assert dependencies["emotion_references"].calls == []


def test_step3_validates_single_digital_human_and_multi_video_group() -> None:
    service, _ = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step3_metahuman"] = {"mode": "single", "digital_human_id": "missing"}

    single = service.check(USER_ID, snapshot)
    assert "digital_human_not_found" in error_codes(single)

    snapshot["steps"]["step3_metahuman"] = {"mode": "multi", "video_group_name": "group-1"}
    multi = service.check(USER_ID, snapshot)
    assert not any(item["step"] == "step3_metahuman" for item in multi["errors"])

    snapshot["steps"]["step3_metahuman"] = {"mode": "multi", "video_group_name": "missing"}
    missing_group = service.check(USER_ID, snapshot)
    assert "video_group_not_found" in error_codes(missing_group)


def test_missing_voice_digital_human_and_random_bgm_files_are_reported() -> None:
    service, _ = build_service(existing_paths=set())

    result = service.check(USER_ID, valid_snapshot())

    assert {
        "voice_audio_missing",
        "digital_human_video_missing",
        "bgm_library_unavailable",
    }.issubset(error_codes(result))


def test_multi_video_group_must_be_nonempty_and_all_files_must_exist() -> None:
    groups = FakeVideoGroups()
    service, _ = build_service(video_groups=groups)
    snapshot = valid_snapshot()
    snapshot["steps"]["step3_metahuman"] = {"mode": "multi", "video_group_name": "group-1"}

    groups.groups["group-1"]["videos"] = []
    empty = service.check(USER_ID, snapshot)
    assert "video_group_empty" in error_codes(empty)

    groups.groups["group-1"]["videos"] = [{"path": "/missing-group-video.mp4"}]
    missing_file = service.check(USER_ID, snapshot)
    assert "video_group_file_missing" in error_codes(missing_file)


def test_all_optional_step_skip_flags_bypass_resource_checks() -> None:
    materials = FakeMaterials()
    materials.libraries.clear()
    bgm = FakeBgm()
    bgm.entries.clear()
    subtitles = FakeTemplates("subtitle-1")
    subtitles.templates.clear()
    covers = FakeTemplates("cover-1")
    covers.templates.clear()
    service, dependencies = build_service(
        materials=materials,
        bgm=bgm,
        subtitles=subtitles,
        covers=covers,
    )
    snapshot = valid_snapshot()
    snapshot["steps"]["step4_smart_edit"] = {
        "skip_smart_edit": True,
        "enable_pip": True,
        "pip_mode": "auto",
        "library_name": "missing",
    }
    snapshot["steps"]["step5_subtitle"] = {"skip_subtitle": True, "template_id": "missing"}
    snapshot["steps"]["step6_bgm"] = {"skip_bgm": True, "use_random_bgm": True}
    snapshot["steps"]["step7_cover"] = {"cover_enabled": False, "template_id": "missing"}

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert dependencies["materials"].calls == []
    assert dependencies["bgm"].calls == []
    assert dependencies["subtitles"].calls == []
    assert dependencies["covers"].calls == []


def test_step4_requires_existing_nonempty_library_and_warns_when_none_are_matchable() -> None:
    materials = FakeMaterials()
    service, _ = build_service(materials=materials)
    snapshot = valid_snapshot()
    snapshot["steps"]["step4_smart_edit"]["library_name"] = ""
    assert "material_library_required" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step4_smart_edit"]["library_name"] = "missing"
    assert "material_library_not_found" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step4_smart_edit"]["library_name"] = "素材库A"
    materials.libraries["素材库A"] = []
    assert "material_library_empty" in error_codes(service.check(USER_ID, snapshot))

    materials.libraries["素材库A"] = [{"id": "material-1"}]
    materials.matchable["素材库A"] = []
    warning_result = service.check(USER_ID, snapshot)
    assert warning_result["ok"] is True
    assert [item["code"] for item in warning_result["warnings"]] == [
        "material_library_no_matchable_assets"
    ]


def test_step5_requires_usable_style_snapshot_or_existing_subtitle_template() -> None:
    service, _ = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step5_subtitle"]["template_id"] = ""
    snapshot["steps"]["step5_subtitle"]["style"] = {}
    assert "subtitle_template_required" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step5_subtitle"]["style"] = {"keywords": []}
    assert "subtitle_template_required" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step5_subtitle"]["template_id"] = "missing"
    assert "subtitle_template_not_found" in error_codes(service.check(USER_ID, snapshot))


def test_step5_style_snapshot_survives_missing_or_deleted_template() -> None:
    service, dependencies = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step5_subtitle"] = {
        "skip_subtitle": False,
        "template_id": "deleted-template",
        "style": {
            "font_name": "Alibaba PuHuiTi 3.0",
            "font_size": 60,
            "keywords": [],
        },
    }

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert not any(item["step"] == "step5_subtitle" for item in result["errors"])
    assert dependencies["subtitles"].calls == []


def test_step6_validates_random_pool_and_fixed_bgm() -> None:
    bgm = FakeBgm()
    service, _ = build_service(bgm=bgm)
    snapshot = valid_snapshot()

    bgm.entries.clear()
    assert "bgm_library_empty" in error_codes(service.check(USER_ID, snapshot))

    bgm.entries["bgm-1"] = {"id": "bgm-1"}
    snapshot["steps"]["step6_bgm"] = {
        "skip_bgm": False,
        "use_random_bgm": False,
        "bgm_library_entry_id": "",
    }
    assert "bgm_required" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step6_bgm"]["bgm_library_entry_id"] = "missing"
    assert "bgm_not_found" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step6_bgm"]["bgm_library_entry_id"] = "bgm-1"
    fixed = service.check(USER_ID, snapshot)
    assert not any(item["step"] == "step6_bgm" for item in fixed["errors"])

    bgm.paths.clear()
    missing_audio = service.check(USER_ID, snapshot)
    assert "bgm_audio_missing" in error_codes(missing_audio)


def test_step7_accepts_template_or_user_scoped_custom_asset_and_checks_each_selected_resource() -> None:
    service, _ = build_service(user_assets={("/cover/custom.png", USER_ID)})
    snapshot = valid_snapshot()
    snapshot["steps"]["step7_cover"] = {
        "cover_enabled": True,
        "template_id": "",
        "custom_cover_path": "",
    }
    assert "cover_source_required" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step7_cover"]["template_id"] = "missing"
    assert "cover_template_not_found" in error_codes(service.check(USER_ID, snapshot))

    snapshot["steps"]["step7_cover"] = {
        "cover_enabled": True,
        "custom_cover_path": "/cover/custom.png",
    }
    custom = service.check(USER_ID, snapshot)
    assert not any(item["step"] == "step7_cover" for item in custom["errors"])

    snapshot["steps"]["step7_cover"]["custom_cover_path"] = "/cover/other-user.png"
    missing = service.check(USER_ID, snapshot)
    assert "custom_cover_missing" in error_codes(missing)


def test_step7_project_snapshot_survives_deleted_global_template() -> None:
    service, dependencies = build_service()
    snapshot = valid_snapshot()
    snapshot["steps"]["step7_cover"] = {
        "cover_enabled": True,
        "template_id": "deleted-template",
        "source_mode": "clean_first_frame",
        "composition_template": "classic-title",
        "text_layout": {
            "schema_version": 2,
            "canvas": {"image_blur_strength": 0},
            "layers": [
                {
                    "id": "main-title",
                    "name": "主标题",
                    "role": "primary",
                    "visible": True,
                    "locked": False,
                    "content": {"type": "binding", "key": "generated_title"},
                    "style": {"font_size": 64},
                }
            ],
        },
    }

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert not any(item["step"] == "step7_cover" for item in result["errors"])
    assert dependencies["covers"].calls == []


def test_step7_valid_custom_project_asset_outlives_deleted_template_reference() -> None:
    custom_path = "/cover/current-project.png"
    service, dependencies = build_service(
        user_assets={(custom_path, USER_ID)},
    )
    snapshot = valid_snapshot()
    snapshot["steps"]["step7_cover"] = {
        "cover_enabled": True,
        "template_id": "deleted-template",
        "custom_cover_path": custom_path,
    }

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is True
    assert not any(item["step"] == "step7_cover" for item in result["errors"])
    assert dependencies["covers"].calls == []


def test_every_issue_has_the_stable_structured_shape() -> None:
    service, _ = build_service(legal=FakeLegal(acceptance_required=True))
    snapshot = deepcopy(valid_snapshot())
    snapshot["steps"]["step2_tts"] = {"engine": "invalid", "voice_id": ""}
    snapshot["steps"]["step5_subtitle"] = {"skip_subtitle": False, "template_id": ""}

    result = service.check(USER_ID, snapshot)

    assert result["ok"] is False
    assert result["errors"]
    assert all(set(issue) == {"code", "step", "field", "message"} for issue in result["errors"])
    assert all(all(isinstance(value, str) and value for value in issue.values()) for issue in result["errors"])
