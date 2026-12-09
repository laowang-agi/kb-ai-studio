import random

from libs.voicevloning.multi_camera.video_merger import build_cut_segments


def _video_infos(count: int, duration: float = 120.0):
    return [
        {
            "path": f"camera_{index}.mp4",
            "duration": duration,
            "width": 720,
            "height": 1280,
        }
        for index in range(count)
    ]


def test_two_camera_schedule_switches_back_and_forth():
    random.seed(7)

    segments = build_cut_segments(_video_infos(2), 60.0, cut_tempo="knowledge")

    assert len(segments) > 10
    assert round(sum(segment["duration"] for segment in segments), 2) == 60.0
    assert {segment["camera_index"] for segment in segments} == {0, 1}

    for previous, current in zip(segments, segments[1:]):
        assert previous["camera_index"] != current["camera_index"]


def test_schedule_never_repeats_same_camera_more_than_twice():
    random.seed(11)

    segments = build_cut_segments(_video_infos(4), 90.0, cut_tempo="fast_sales")

    run_length = 1
    for previous, current in zip(segments, segments[1:]):
        if previous["camera_index"] == current["camera_index"]:
            run_length += 1
        else:
            run_length = 1
        assert run_length <= 2


def test_cut_tempo_profiles_create_different_pacing():
    random.seed(19)
    fast_segments = build_cut_segments(_video_infos(3), 60.0, cut_tempo="fast_sales")

    random.seed(19)
    news_segments = build_cut_segments(_video_infos(3), 60.0, cut_tempo="news")

    assert len(fast_segments) > len(news_segments)
    assert all(segment["duration"] >= 1.0 for segment in fast_segments)
    assert all(segment["duration"] >= 1.0 for segment in news_segments)
