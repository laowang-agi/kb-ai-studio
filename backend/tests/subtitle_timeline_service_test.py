from app.services.subtitle_timeline_service import SubtitleTimelineService


def test_timeline_keeps_semantic_units_without_single_character_cues():
    reference_text = (
        "以前没钱用京东方，现在是没钱用京东方啊，这句话虽然有点夸张啊，"
        "但是也反映了国产手机屏幕这两年进步巨大。今天我们就聊聊国产手机屏幕的现状，以及未来。"
    )
    asr_words = [
        {"text": "以前没钱用京东方", "start": 0.0, "end": 1.4},
        {"text": "现在是没钱用京东方啊", "start": 1.4, "end": 3.1},
        {"text": "这句话虽然有点夸张啊", "start": 3.1, "end": 4.9},
        {"text": "但是也反映了国产手机屏幕这两年进步巨", "start": 4.9, "end": 7.7},
        {"text": "大", "start": 7.7, "end": 8.0},
        {"text": "今天我们就聊聊国产手机屏幕的现状", "start": 8.0, "end": 11.3},
        {"text": "以及未来", "start": 11.3, "end": 12.3},
    ]

    timeline = SubtitleTimelineService.build(
        segments=[{"text": reference_text, "start": 0.0, "end": 12.3}],
        words=asr_words,
        reference_text=reference_text,
        display_max_chars=18,
        display_max_duration=4.0,
    )

    semantic_texts = [segment["text"] for segment in timeline["semantic_segments"]]
    display_texts = [segment["text"] for segment in timeline["display_cues"]]
    all_texts = semantic_texts + display_texts

    assert "大" not in all_texts
    assert "以前没钱用京东方" in semantic_texts
    assert "现在是没钱用京东方啊" in semantic_texts
    assert any("进步巨大" in text for text in semantic_texts)
    assert all("进步巨" not in text or "进步巨大" in text for text in all_texts)
    assert all(len(text.strip()) > 1 for text in display_texts)
    assert all(segment["end"] > segment["start"] for segment in timeline["display_cues"])


def test_timeline_keeps_display_cues_shorter_than_semantic_segments():
    reference_text = "国产手机屏幕这两年进步巨大，今天我们就聊聊国产手机屏幕的现状以及未来。"
    timeline = SubtitleTimelineService.build(
        segments=[{"text": reference_text, "start": 0.0, "end": 8.0}],
        words=[
            {"text": "国产手机屏幕这两年进步巨大", "start": 0.0, "end": 3.5},
            {"text": "今天我们就聊聊国产手机屏幕的现状以及未来", "start": 3.5, "end": 8.0},
        ],
        reference_text=reference_text,
        display_max_chars=12,
        display_max_duration=4.0,
    )

    semantic_texts = [segment["text"] for segment in timeline["semantic_segments"]]
    display_texts = [segment["text"] for segment in timeline["display_cues"]]

    assert len(display_texts) > len(semantic_texts)
    assert all(len(text) <= 12 or "国产手机屏幕" in text for text in display_texts)
    assert any("进步巨大" in text for text in semantic_texts)
