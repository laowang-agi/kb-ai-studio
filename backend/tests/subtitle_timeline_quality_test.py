from __future__ import annotations

import math

from app.services.forced_alignment_service import ForcedAlignmentService
from app.services.subtitle_timeline_service import SubtitleTimelineService


def _clean_len(text: str) -> int:
    return SubtitleTimelineService._clean_len(text)


def _assert_display_invariants(timeline: dict, *, max_chars: int = 16, max_duration: float = 5.0) -> None:
    display = timeline["display_cues"]
    assert display, "display cues should not be empty"
    previous_end = -math.inf
    for index, cue in enumerate(display):
        text = str(cue.get("text") or "").strip()
        start = float(cue.get("start") or 0)
        end = float(cue.get("end") or 0)
        duration = end - start
        clean_len = _clean_len(text)
        assert text, f"cue {index} has empty text"
        assert end > start, f"cue {index} has bad timing"
        assert start + 0.02 >= previous_end, f"cue {index} overlaps previous cue"
        assert clean_len <= max_chars, f"cue {index} exceeds max chars: {text}"
        assert duration <= max_duration + 0.05, f"cue {index} exceeds max duration: {text}"
        if len(display) > 1:
            assert clean_len > 1, f"cue {index} is a single-character subtitle: {text}"
        assert not text.endswith(("的", "地", "得")), f"cue {index} ends with dangling particle: {text}"
        assert not text.startswith(("，", "。", "、", "！", "？", ",", ".", "!", "?")), f"cue {index} starts with punctuation: {text}"
        previous_end = max(previous_end, end)


def test_unpunctuated_copy_is_split_without_mid_word_breaks():
    text = (
        "今天我们聊一个很多人都忽略的问题如果你的视频前五秒没有把重点说清楚"
        "用户就会直接划走所以开头一定要先给结论再补原因最后给一个行动建议"
    )
    words = [
        {"text": "今天我们聊一个很多人都忽略的问题", "start": 0.0, "end": 2.8},
        {"text": "如果你的视频前五秒没有把重点说清楚", "start": 2.8, "end": 6.0},
        {"text": "用户就会直接划走", "start": 6.0, "end": 7.8},
        {"text": "所以开头一定要先给结论", "start": 7.8, "end": 10.2},
        {"text": "再补原因最后给一个行动建议", "start": 10.2, "end": 13.0},
    ]

    timeline = SubtitleTimelineService.build(
        segments=[{"text": text, "start": 0.0, "end": 13.0}],
        words=words,
        reference_text=text,
        display_max_chars=16,
        display_max_duration=5.0,
    )

    _assert_display_invariants(timeline)
    display_text = "|".join(cue["text"] for cue in timeline["display_cues"])
    assert "前五秒" in display_text
    assert "说清楚" in display_text
    assert "直接划走" in display_text
    assert "先给结论" in display_text
    assert "行动建议" in display_text


def test_asr_only_path_preserves_segment_boundaries_and_gap_metadata():
    segments = [
        {"text": "今天我们测试没有精准文案时的字幕切分", "start": 0.0, "end": 2.4},
        {"text": "这时候应该以 ASR 结果为准", "start": 3.2, "end": 4.8},
        {"text": "但依然不能出现单字和空字幕", "start": 4.8, "end": 7.2},
    ]

    timeline = SubtitleTimelineService.build(
        segments=segments,
        words=[],
        reference_text=None,
        display_max_chars=16,
        display_max_duration=5.0,
    )

    _assert_display_invariants(timeline)
    semantic = timeline["semantic_segments"]
    assert any(segment.get("gap_after", 0) >= 0.7 for segment in semantic)
    assert any(segment["start"] >= 3.0 for segment in semantic)
    assert timeline["timing_source"] == "asr_text"


def test_reference_asr_mismatch_falls_back_to_asr_text():
    reference = "这是完全不相关的文案用户后来改过内容所以不能硬套到音频时间上"
    asr_segments = [
        {"text": "真实音频说的是另外一段内容", "start": 0.0, "end": 2.0},
        {"text": "如果硬套参考文案时间就会全部错位", "start": 2.0, "end": 4.5},
    ]

    timeline = SubtitleTimelineService.build(
        segments=asr_segments,
        words=asr_segments,
        reference_text=reference,
        display_max_chars=16,
        display_max_duration=5.0,
    )

    semantic_text = "".join(segment["text"] for segment in timeline["semantic_segments"])
    assert "真实音频" in semantic_text
    assert "完全不相关" not in semantic_text
    assert timeline["reference_asr_similarity"] < SubtitleTimelineService.ALIGN_MISMATCH_THRESHOLD


def test_repeated_copy_does_not_jump_across_long_gap():
    text = "先看这个重点，后面还会再说一次。中间这一段完全不同。先看这个重点，最后给结论。"
    words = [
        {"text": "先看这个重点", "start": 0.0, "end": 1.2},
        {"text": "后面还会再说一次", "start": 1.2, "end": 2.8},
        {"text": "中间这一段完全不同", "start": 12.0, "end": 14.0},
        {"text": "先看这个重点", "start": 30.0, "end": 31.2},
        {"text": "最后给结论", "start": 31.2, "end": 32.2},
    ]

    timeline = SubtitleTimelineService.build(
        segments=[{"text": text, "start": 0.0, "end": 32.2}],
        words=words,
        reference_text=text,
        display_max_chars=16,
        display_max_duration=5.0,
    )

    semantic = timeline["semantic_segments"]
    assert semantic[0]["end"] < 5.0
    assert any(segment.get("gap_after", 0) > 5.0 for segment in semantic)
    _assert_display_invariants(timeline)


def test_short_leading_and_trailing_fragments_are_merged():
    text = "好。对。行。可以。先这样。我们继续下一步。"
    words = [
        {"text": "好", "start": 0.0, "end": 0.4},
        {"text": "对", "start": 0.4, "end": 0.8},
        {"text": "行", "start": 0.8, "end": 1.2},
        {"text": "可以", "start": 1.2, "end": 2.0},
        {"text": "先这样", "start": 2.0, "end": 3.0},
        {"text": "我们继续下一步", "start": 3.0, "end": 5.0},
    ]

    timeline = SubtitleTimelineService.build(
        segments=[{"text": text, "start": 0.0, "end": 5.0}],
        words=words,
        reference_text=text,
        display_max_chars=16,
        display_max_duration=5.0,
    )

    _assert_display_invariants(timeline)
    assert all(_clean_len(segment["text"]) > 1 for segment in timeline["semantic_segments"])


def test_forced_alignment_reference_normalization_keeps_original_indices():
    units = ForcedAlignmentService().normalize_reference("DeepSeek 3090，一定要先给结论")

    assert units[0].text == "DeepSeek"
    assert units[0].romanized == "deepseek"
    assert units[0].orig_index == 0
    assert [unit.text for unit in units[1:5]] == ["3", "0", "9", "0"]
    assert [unit.romanized for unit in units[1:5]] == ["san", "ling", "jiu", "ling"]
    assert any(unit.text == "一" and unit.romanized == "yi" for unit in units)
    assert any(unit.text == "结" and unit.romanized == "jie" for unit in units)
    assert [unit.orig_index for unit in units] == sorted(unit.orig_index for unit in units)
