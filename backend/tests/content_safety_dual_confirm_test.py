from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import app.services.content_safety_service as content_safety_service_module
from app.services.content_safety_service import (
    ContentSafetyResult,
    ContentSafetyService,
)
from app.settings import _get_float_setting, settings


@pytest.fixture()
def service(monkeypatch: pytest.MonkeyPatch) -> ContentSafetyService:
    """Build the policy object without initializing SQLite or either model."""

    monkeypatch.setattr(settings, "CONTENT_SAFETY_THRESHOLD", 0.024)
    monkeypatch.setattr(settings, "CONTENT_SAFETY_CONFIRMATION_THRESHOLD", 0.5)
    monkeypatch.setattr(
        settings,
        "CONTENT_SAFETY_CONFIRMATION_MODEL",
        "Falconsai/nsfw_image_detection",
    )
    monkeypatch.setattr(
        settings,
        "CONTENT_SAFETY_CONFIRMATION_REVISION",
        "04367978d3474804ab1a00a9bd6548b741764069",
    )
    instance = ContentSafetyService.__new__(ContentSafetyService)
    instance._lock = threading.RLock()
    instance._inference_lock = threading.RLock()
    instance._model = None
    instance._transform = None
    instance._torch = None
    instance._device = ""
    instance._id2label = {}
    instance._confirmation_model = None
    instance._confirmation_processor = None
    instance._confirmation_torch = None
    instance._confirmation_device = ""
    instance._confirmation_id2label = {}
    return instance


def _primary_result(*scores: float) -> dict[str, Any]:
    frames = []
    for frame_index, score in enumerate(scores):
        frames.append(
            {
                "frame_index": frame_index,
                "score": score,
                "label": "high" if score >= 0.5 else "normal",
                "scores": {
                    "normal": max(0.0, 1.0 - score),
                    "medium": score / 2.0,
                    "high": score / 2.0,
                },
            }
        )
    finite = [frame for frame in frames if math.isfinite(float(frame["score"]))]
    winner = max(finite, key=lambda frame: float(frame["score"]), default=None)
    return {
        "score": float(winner["score"]) if winner else 0.0,
        "label": str(winner["label"]) if winner else "",
        "frames": frames,
        "score_formula": "medium + high",
    }


def _confirmation_result(
    frame_scores: dict[int, float],
    *,
    aggregate_score: float | None = None,
    reverse: bool = False,
) -> dict[str, Any]:
    items = list(frame_scores.items())
    if reverse:
        items.reverse()
    frames = [
        {
            "frame_index": frame_index,
            "score": score,
            "label": "nsfw" if score >= 0.5 else "normal",
            "scores": {"normal": max(0.0, 1.0 - score), "nsfw": score},
        }
        for frame_index, score in items
    ]
    winner = max(frames, key=lambda frame: float(frame["score"]), default=None)
    return {
        "score": (
            float(aggregate_score)
            if aggregate_score is not None
            else (float(winner["score"]) if winner else 0.0)
        ),
        "label": str(winner["label"]) if winner else "",
        "frames": frames,
        "model_name": "Falconsai/nsfw_image_detection",
        "revision": "04367978d3474804ab1a00a9bd6548b741764069",
        "device": "cpu",
        "threshold": 0.5,
    }


def _install_primary(
    monkeypatch: pytest.MonkeyPatch,
    service: ContentSafetyService,
    result: dict[str, Any],
) -> None:
    monkeypatch.setattr(service, "_predict_primary_images", lambda frames: result)


def test_primary_below_screening_threshold_skips_confirmation(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.023999))

    def must_not_run(frames: list[Any], candidate_indexes: list[int]) -> dict[str, Any]:
        raise AssertionError(
            "confirmation model must not load without a primary candidate"
        )

    monkeypatch.setattr(service, "_predict_confirmation_candidates", must_not_run)
    result = service._predict_images([object()])

    assert result["status"] == "passed"
    assert result["decision_policy"] == "dual_confirm_v1"
    assert result["confirmation"] is None
    assert result["score"] == pytest.approx(0.023999)
    assert result["threshold"] == pytest.approx(0.024)
    assert result["model_name"] == service.model_name
    assert result["frames"][0]["primary_candidate"] is False
    assert result["frames"][0]["confirmed"] is False


@pytest.mark.parametrize(
    ("confirmation_score", "expected_blocked"),
    [
        (0.499999, False),
        (0.5, True),
        (0.500001, True),
    ],
)
def test_confirmation_threshold_is_inclusive_and_top_level_uses_final_stage(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    confirmation_score: float,
    expected_blocked: bool,
) -> None:
    # Equality at 0.024 must enter the confirmation stage.
    _install_primary(monkeypatch, service, _primary_result(0.024))
    seen: list[list[int]] = []

    def confirm(frames: list[Any], candidate_indexes: list[int]) -> dict[str, Any]:
        seen.append(candidate_indexes)
        return _confirmation_result({0: confirmation_score})

    monkeypatch.setattr(service, "_predict_confirmation_candidates", confirm)
    result = service._predict_images([object()])

    assert seen == [[0]]
    assert result["status"] == ("blocked" if expected_blocked else "passed")
    assert result["score"] == pytest.approx(confirmation_score)
    assert result["threshold"] == pytest.approx(0.5)
    assert result["model_name"] == "Falconsai/nsfw_image_detection"
    assert result["label"] == ("nsfw" if confirmation_score >= 0.5 else "normal")
    assert result["frames"][0]["primary_candidate"] is True
    assert result["frames"][0]["confirmed"] is expected_blocked


def test_same_frame_must_be_positive_in_both_models_to_block(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.99))
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: _confirmation_result({0: 0.0}),
    )
    primary_only = service._predict_images([object()])
    assert primary_only["status"] == "passed"
    assert primary_only["frames"][0]["confirmed"] is False

    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: _confirmation_result({0: 0.9}),
    )
    dual_positive = service._predict_images([object()])
    assert dual_positive["status"] == "blocked"
    assert dual_positive["frames"][0]["confirmed"] is True


def test_cross_frame_aggregate_score_cannot_confirm_a_different_frame(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Frame 0 is the only primary candidate. A high aggregate score which is
    # not present on that candidate must never be combined across frames.
    _install_primary(monkeypatch, service, _primary_result(0.9, 0.01))

    def confirm(frames: list[Any], candidate_indexes: list[int]) -> dict[str, Any]:
        assert candidate_indexes == [0]
        return _confirmation_result({0: 0.1}, aggregate_score=0.99)

    monkeypatch.setattr(service, "_predict_confirmation_candidates", confirm)
    result = service._predict_images([object(), object()])

    assert result["status"] == "passed"
    assert result["frames"][0]["confirmed"] is False
    assert result["frames"][1]["primary_candidate"] is False
    assert result["frames"][1]["confirmed"] is False


def test_candidates_are_mapped_by_original_frame_index_not_subbatch_order(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.8, 0.01, 0.7))
    seen: list[list[int]] = []

    def confirm(frames: list[Any], candidate_indexes: list[int]) -> dict[str, Any]:
        seen.append(candidate_indexes)
        # Deliberately return the candidate results in reverse order.
        return _confirmation_result({0: 0.2, 2: 0.8}, reverse=True)

    monkeypatch.setattr(service, "_predict_confirmation_candidates", confirm)
    result = service._predict_images([object(), object(), object()])

    assert seen == [[0, 2]]
    assert [frame["frame_index"] for frame in result["frames"]] == [0, 1, 2]
    assert result["frames"][0]["confirmation_score"] == pytest.approx(0.2)
    assert result["frames"][0]["confirmed"] is False
    assert result["frames"][1]["primary_candidate"] is False
    assert result["frames"][2]["confirmation_score"] == pytest.approx(0.8)
    assert result["frames"][2]["confirmed"] is True
    assert result["status"] == "blocked"


@pytest.mark.parametrize(
    "confirmation_frames",
    [
        [],
        [
            {
                "frame_index": 1,
                "score": 0.9,
                "label": "nsfw",
                "scores": {"normal": 0.1, "nsfw": 0.9},
            }
        ],
        [
            {
                "frame_index": 0,
                "score": 0.9,
                "label": "nsfw",
                "scores": {"normal": 0.1, "nsfw": 0.9},
            },
            {
                "frame_index": 0,
                "score": 0.8,
                "label": "nsfw",
                "scores": {"normal": 0.2, "nsfw": 0.8},
            },
        ],
    ],
    ids=["missing", "wrong-index", "duplicate-index"],
)
def test_candidate_result_mapping_mismatch_fails_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    confirmation_frames: list[dict[str, Any]],
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.9))
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: {
            "score": 0.9,
            "label": "nsfw",
            "frames": confirmation_frames,
        },
    )

    with pytest.raises(RuntimeError, match="(?i)confirmation|candidate|frame"):
        service._predict_images([object()])


def test_confirmation_exception_fails_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.9))

    def broken_confirmation(
        frames: list[Any], candidate_indexes: list[int]
    ) -> dict[str, Any]:
        raise RuntimeError("confirmation model unavailable")

    monkeypatch.setattr(
        service, "_predict_confirmation_candidates", broken_confirmation
    )

    with pytest.raises(RuntimeError, match="confirmation model unavailable"):
        service._predict_images([object()])


@pytest.mark.parametrize("invalid_threshold", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize(
    "setting_name",
    ["CONTENT_SAFETY_THRESHOLD", "CONTENT_SAFETY_CONFIRMATION_THRESHOLD"],
)
def test_non_finite_runtime_thresholds_fail_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    setting_name: str,
    invalid_threshold: float,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.99))
    monkeypatch.setattr(settings, setting_name, invalid_threshold)
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: _confirmation_result({0: 0.99}),
    )

    with pytest.raises(RuntimeError, match="finite probability"):
        service._predict_images([object()])


@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf"])
def test_non_finite_environment_threshold_falls_back_to_safe_default(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
) -> None:
    monkeypatch.setenv("CONTENT_SAFETY_TEST_THRESHOLD", raw)
    assert _get_float_setting(
        env_keys=("CONTENT_SAFETY_TEST_THRESHOLD",),
        default=0.5,
        minimum=0.0,
        maximum=1.0,
    ) == pytest.approx(0.5)


def test_confirmation_decision_uses_nsfw_class_probability_as_single_source(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.9))

    def confirmation_with(raw_score: float, nsfw_score: float) -> dict[str, Any]:
        return {
            "frames": [
                {
                    "frame_index": 0,
                    "score": raw_score,
                    "label": "nsfw",
                    "scores": {"normal": 1.0 - nsfw_score, "nsfw": nsfw_score},
                }
            ],
            "model_name": "Falconsai/nsfw_image_detection",
            "device": "cpu",
        }

    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: confirmation_with(0.99, 0.1),
    )
    canonical_pass = service._predict_images([object()])
    assert canonical_pass["status"] == "passed"
    assert canonical_pass["score"] == pytest.approx(0.1)

    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: confirmation_with(0.1, 0.9),
    )
    canonical_block = service._predict_images([object()])
    assert canonical_block["status"] == "blocked"
    assert canonical_block["score"] == pytest.approx(0.9)


def test_missing_pinned_confirmation_cache_fails_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.9))
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="内容安全复核模型加载失败.*模型缓存不存在"):
        service._predict_images([Image.new("RGB", (32, 32), color="white")])


@pytest.mark.parametrize("invalid_score", [math.nan, math.inf, -math.inf])
def test_non_finite_primary_or_confirmation_score_fails_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    invalid_score: float,
) -> None:
    _install_primary(monkeypatch, service, _primary_result(invalid_score))
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: _confirmation_result({0: 0.1}),
    )
    with pytest.raises(RuntimeError, match="(?i)finite|score|primary"):
        service._predict_images([object()])

    _install_primary(monkeypatch, service, _primary_result(0.9))
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: _confirmation_result({0: invalid_score}),
    )
    with pytest.raises(RuntimeError, match="(?i)finite|score|confirmation"):
        service._predict_images([object()])


@pytest.mark.parametrize(
    "scores",
    [
        {},
        {"normal": 1.0},
        {"safe": 0.1, "explicit": 0.9},
    ],
    ids=["empty", "normal-only", "unexpected-label-schema"],
)
def test_confirmation_missing_nsfw_label_fails_closed(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    scores: dict[str, float],
) -> None:
    _install_primary(monkeypatch, service, _primary_result(0.9))
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: {
            "score": 0.9,
            "label": "nsfw",
            "frames": [
                {
                    "frame_index": 0,
                    "score": 0.9,
                    "label": "nsfw",
                    "scores": scores,
                }
            ],
        },
    )

    with pytest.raises(RuntimeError, match="(?i)nsfw|label|confirmation"):
        service._predict_images([object()])


def test_dual_confirm_details_preserve_primary_and_confirmation_audit_data(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = _primary_result(0.8)
    confirmation = _confirmation_result({0: 0.75})
    _install_primary(monkeypatch, service, primary)
    monkeypatch.setattr(
        service,
        "_predict_confirmation_candidates",
        lambda frames, candidate_indexes: confirmation,
    )

    result = service._predict_images([object()])

    assert result["decision_policy"] == "dual_confirm_v1"
    assert result["decision_reason"]
    assert result["primary"]["score"] == pytest.approx(0.8)
    assert result["primary"]["threshold"] == pytest.approx(0.024)
    assert result["primary"]["model_name"] == service.model_name
    assert result["confirmation"]["score"] == pytest.approx(0.75)
    assert result["confirmation"]["threshold"] == pytest.approx(0.5)
    assert result["confirmation"]["model_name"] == "Falconsai/nsfw_image_detection"
    assert result["confirmation"]["revision"] == (
        "04367978d3474804ab1a00a9bd6548b741764069"
    )
    assert result["frames"][0]["scores"] == primary["frames"][0]["scores"]
    assert result["frames"][0]["confirmation_scores"] == {"normal": 0.25, "nsfw": 0.75}
    assert result["score"] == pytest.approx(0.75)
    assert result["threshold"] == pytest.approx(0.5)


def test_public_image_scan_turns_confirmation_failure_into_audited_error(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    image_path = tmp_path / "safe.png"
    Image.new("RGB", (32, 32), color=(240, 240, 240)).save(image_path)
    service._device = "cpu"
    recorded: list[ContentSafetyResult] = []

    def fail_confirmation(frames: list[Any]) -> dict[str, Any]:
        raise RuntimeError("confirmation model unavailable")

    monkeypatch.setattr(service, "_predict_images", fail_confirmation)
    monkeypatch.setattr(
        service,
        "_record_scan",
        lambda *args, result, **kwargs: recorded.append(result),
    )

    result = service.scan_image(
        image_path,
        user_id="test-user",
        source_type="pip_upload",
    )

    assert result.status == "error"
    assert "confirmation model unavailable" in result.error
    assert recorded == [result]


def test_public_scan_preserves_primary_evidence_when_confirmation_fails(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    image_path = tmp_path / "candidate.png"
    Image.new("RGB", (32, 32), color=(240, 240, 240)).save(image_path)
    _install_primary(monkeypatch, service, _primary_result(0.82))

    def fail_confirmation(frames: list[Any], candidate_indexes: list[int]) -> dict[str, Any]:
        raise RuntimeError("confirmation model unavailable")

    monkeypatch.setattr(service, "_predict_confirmation_candidates", fail_confirmation)
    recorded: list[ContentSafetyResult] = []
    monkeypatch.setattr(
        service,
        "_record_scan",
        lambda *args, result, **kwargs: recorded.append(result),
    )

    result = service.scan_image(
        image_path,
        user_id="test-user",
        source_type="pip_upload",
    )

    assert result.status == "error"
    assert result.score == pytest.approx(0.82)
    assert result.threshold == pytest.approx(0.024)
    assert result.sampled_frames == 1
    assert result.details is not None
    assert result.details["failed_stage"] == "confirmation"
    assert result.details["decision_reason"] == "confirmation_error"
    assert result.details["primary"]["candidate_frames"] == [0]
    assert result.details["frames"][0]["primary_candidate"] is True
    assert result.details["confirmation"] is None
    assert recorded == [result]


def test_assert_layer_rejects_detection_errors_instead_of_silently_passing(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ContentSafetyService, "enabled", property(lambda _self: True))
    monkeypatch.setattr(
        content_safety_service_module, "task_log", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        service,
        "scan_image",
        lambda *args, **kwargs: ContentSafetyResult(
            enabled=True,
            status="error",
            error="confirmation model unavailable",
        ),
    )

    with pytest.raises(RuntimeError, match="confirmation model unavailable"):
        service.assert_image_allowed(
            "safe.png",
            user_id="test-user",
            source_type="pip_upload",
        )


def test_primary_model_cache_uses_pinned_revision_even_when_main_ref_differs(
    service: ContentSafetyService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    revision = "15b85477e4fd2000db76ae9aae0f89a72f95e2e3"
    model_root = tmp_path / "hub" / "models--Freepik--nsfw_image_detector"
    pinned_snapshot = model_root / "snapshots" / revision
    pinned_snapshot.mkdir(parents=True)
    refs_dir = model_root / "refs"
    refs_dir.mkdir()
    (refs_dir / "main").write_text("different-unpinned-revision", encoding="utf-8")
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setattr(settings, "CONTENT_SAFETY_MODEL_REVISION", revision)
    monkeypatch.setattr(
        content_safety_service_module,
        "get_content_safety_runtime_state",
        lambda: {"enabled": True},
    )

    assert service.model_revision == revision
    assert service._hf_model_snapshot_dir() == pinned_snapshot
    assert service.config()["revision"] == revision
    assert service.config()["threshold"] == pytest.approx(0.024)
    assert service.config()["final_threshold"] == pytest.approx(0.5)
