from __future__ import annotations

import io
import asyncio
import subprocess
from pathlib import Path

import pytest

from app.api.routers import forbidden_word, style_templates, title, translation
from app.api.task_registry import get_registered_task
from app.services import benchmark_service, transcode_progress
from app.services.extract_service import ExtractService
from app.services import video_editing_service as video_editing_service_module
from app.services.video_editing_service import VideoEditingService


@pytest.mark.parametrize(
    ("module", "handler_name", "service_getter", "service_method", "args", "kwargs"),
    [
        (title, "_run_generate_title_task", "get_title_service", "generate_title_topic", ("测试文案",), {}),
        (translation, "_run_translate_task", "get_translation_service", "translate_text", ("测试文案", "en"), {}),
        (forbidden_word, "_run_forbidden_word_check_task", "get_forbidden_word_service", "check_text", ("测试文案",), {}),
    ],
)
def test_text_handlers_emit_real_stage_boundaries(
    monkeypatch,
    module,
    handler_name,
    service_getter,
    service_method,
    args,
    kwargs,
):
    events = []
    calls = []

    class Service:
        def __getattr__(self, name):
            assert name == service_method

            def run(*call_args, **call_kwargs):
                calls.append((call_args, call_kwargs))
                return {"success": True}

            return run

    monkeypatch.setattr(module, service_getter, lambda: Service())
    monkeypatch.setattr(module, "task_log", lambda stage, message, **data: events.append((stage, message, data)))

    result = getattr(module, handler_name)(*args, **kwargs)

    assert result["success"] is True
    assert len(calls) == 1
    assert len(events) == 3
    assert [event[2]["progress"] for event in events] == sorted(event[2]["progress"] for event in events)
    assert all(event[2]["progress_visible"] is True for event in events)


def test_extract_service_reports_actual_audio_video_and_link_stages(tmp_path):
    class Transcriber:
        def transcribe(self, path, language="auto"):
            assert Path(path).exists()
            return "音频原文"

        def transcribe_video(self, path, language="auto", enhance_audio=True):
            assert Path(path).exists()
            return "视频原文"

    class Downloader:
        @staticmethod
        def detect_platform(url):
            return "测试平台"

        @staticmethod
        def download_video(share_text, save_dir):
            path = Path(save_dir) / "downloaded.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"video")
            return True, str(path), {
                "title": "测试视频",
                "video_url": "https://cdn.example/signed.mp4?token=secret",
                "video_url_raw": "https://cdn.example/raw.mp4?token=secret",
                "video_url_candidates": ["https://cdn.example/backup.mp4"],
                "cover_url": "https://cdn.example/cover.jpg?token=secret",
                "images": ["https://cdn.example/image.jpg?token=secret"],
            }

    service = ExtractService(transcriber=Transcriber(), downloader=Downloader())

    audio = tmp_path / "source.wav"
    audio.write_bytes(b"audio")
    audio_events = []
    audio_result = service.extract_from_audio(
        str(audio),
        progress_callback=lambda progress, message: audio_events.append((progress, message)),
    )
    assert audio_result["text"] == "音频原文"
    assert [progress for progress, _ in audio_events] == [0.10, 0.55, 0.85, 0.95]

    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    video_events = []
    video_result = service.extract_from_video(
        str(video),
        enhance_audio=False,
        progress_callback=lambda progress, message: video_events.append((progress, message)),
    )
    assert video_result["text"] == "视频原文"
    assert [progress for progress, _ in video_events] == [0.10, 0.30, 0.85, 0.95]

    link_events = []
    link_result = service.extract_from_link(
        "https://example.test/share",
        save_dir=str(tmp_path / "downloads"),
        enhance_audio=False,
        progress_callback=lambda progress, message: link_events.append((progress, message)),
    )
    assert link_result["text"] == "视频原文"
    assert [progress for progress, _ in link_events] == [0.10, 0.25, 0.55, 0.85, 0.95]
    assert link_result["video_info"] == {"title": "测试视频"}


def test_benchmark_service_reports_each_real_page(monkeypatch):
    async def fake_extract_sec_user_id(url):
        return "resolved-user"

    class Client:
        async def get_user_profile(self, sec_user_id, cookie):
            return {"user": {"nickname": "测试账号", "aweme_count": 1}}

        async def get_account_videos(self, sec_user_id, cookie, cursor, count=18):
            assert count == benchmark_service.BENCHMARK_PAGE_SIZE
            return {
                "aweme_list": [{"aweme_id": "1", "create_time": 0}],
                "max_cursor": 0,
                "has_more": 0,
            }

    monkeypatch.setattr(benchmark_service, "extract_sec_user_id", fake_extract_sec_user_id)
    service = benchmark_service.BenchmarkService()
    service.client = Client()
    events = []

    result = asyncio.run(
        service.get_account_videos(
            "https://example.test/account",
            max_pages=3,
            progress_callback=lambda progress, message: events.append((progress, message)),
        )
    )

    assert result["total_videos"] == 1
    assert any("正在获取第 1/3 页作品" == message for _, message in events)
    assert any("已获取 1/3 页作品" == message for _, message in events)
    assert [progress for progress, _ in events] == sorted(progress for progress, _ in events)


def test_transcode_progress_maps_real_ffmpeg_time_into_task_range(monkeypatch):
    events = []

    class Process:
        stdout = iter(
            [
                "out_time=00:00:02.000000\n",
                "out_time=00:00:04.000000\n",
                "out_time=00:00:06.000000\n",
                "out_time=00:00:08.000000\n",
                "progress=end\n",
            ]
        )
        stderr = io.StringIO("")

        @staticmethod
        def wait(timeout=None):
            return 0

        @staticmethod
        def poll():
            return 0

        @staticmethod
        def kill():
            return None

    monkeypatch.setattr(transcode_progress.subprocess, "Popen", lambda *args, **kwargs: Process())
    monkeypatch.setattr(
        transcode_progress,
        "task_log",
        lambda stage, message, **data: events.append((stage, message, data)),
    )

    transcode_progress.run_ffmpeg_with_task_progress(
        ["ffmpeg", "-i", "input", "output"],
        total_duration=10,
        stage="字幕合成",
        message_prefix="正在合成字幕视频",
        progress_range=(0.40, 0.90),
    )

    assert [event[1] for event in events] == [
        "正在合成字幕视频 …",
        "正在合成字幕视频 20%",
        "正在合成字幕视频 40%",
        "正在合成字幕视频 60%",
        "正在合成字幕视频 80%",
    ]
    assert [event[2]["progress"] for event in events] == pytest.approx([0.40, 0.50, 0.60, 0.70, 0.80])


def test_transcode_progress_merges_ffmpeg_stderr_to_avoid_pipe_deadlock(monkeypatch):
    popen_kwargs = {}

    class Process:
        stdout = iter(["decoder warning\n", "out_time=00:00:01.000000\n", "progress=end\n"])

        @staticmethod
        def wait(timeout=None):
            return 0

        @staticmethod
        def poll():
            return 0

        @staticmethod
        def kill():
            return None

    def fake_popen(*args, **kwargs):
        popen_kwargs.update(kwargs)
        return Process()

    monkeypatch.setattr(transcode_progress.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(transcode_progress, "task_log", lambda *args, **kwargs: None)

    transcode_progress.run_ffmpeg_with_task_progress(
        ["ffmpeg", "-i", "input", "output"],
        total_duration=1,
    )

    assert popen_kwargs["stderr"] is subprocess.STDOUT


def test_transcode_progress_failure_keeps_diagnostics_without_progress_noise(monkeypatch):
    class Process:
        stdout = iter(
            [
                "frame=1\n",
                "fps=0.0\n",
                "encoder rejected the session\n",
                "progress=end\n",
            ]
        )

        @staticmethod
        def wait(timeout=None):
            return 1

        @staticmethod
        def poll():
            return 1

        @staticmethod
        def kill():
            return None

    monkeypatch.setattr(transcode_progress.subprocess, "Popen", lambda *args, **kwargs: Process())
    monkeypatch.setattr(transcode_progress, "task_log", lambda *args, **kwargs: None)

    with pytest.raises(transcode_progress.FfmpegTranscodeError) as exc_info:
        transcode_progress.run_ffmpeg_with_task_progress(
            ["ffmpeg", "-i", "input", "output"],
            total_duration=1,
        )

    message = str(exc_info.value)
    assert "encoder rejected the session" in message
    assert "frame=1" not in message
    assert "fps=0.0" not in message


def test_style_analysis_uses_gpu_queue_for_its_real_audio_recognition_stage():
    registered = get_registered_task("style_template_analyze")

    assert registered is not None
    assert registered.fn is style_templates._run_style_template_analyze_task
    assert registered.queue_name == "gpu"


def test_smart_edit_trim_progress_is_scaled_before_later_subtitle_work(tmp_path, monkeypatch):
    service = VideoEditingService(data_dir=str(tmp_path))
    input_video = tmp_path / "input.mp4"
    input_video.write_bytes(b"video")
    cached_srt = tmp_path / "cached.srt"
    cached_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
    events = []

    def fake_trim(**kwargs):
        callback = kwargs["progress_callback"]
        callback(0.10, "正在检测静音片段")
        callback(0.70, "正在重编码裁剪视频")
        callback(1.0, "剪气口完成")
        output = Path(kwargs["output_path"])
        output.write_bytes(b"trimmed")
        return {"success": True, "output_path": str(output), "saved_duration": 0.2}

    monkeypatch.setattr(service, "trim_silence", fake_trim)
    monkeypatch.setattr(video_editing_service_module, "get_video_duration", lambda path: 1.0)

    result = service.smart_editing(
        str(input_video),
        enable_silence_trim=True,
        enable_pip=False,
        cached_srt_path=str(cached_srt),
        output_dir=str(tmp_path / "output"),
        progress_callback=lambda progress, message: events.append((progress, message)),
    )

    assert result["success"] is True
    progresses = [progress for progress, _ in events]
    assert progresses == sorted(progresses)
    assert progresses[progresses.index(0.52) - 1] == pytest.approx(0.50)
    assert all(progress < 1.0 for progress in progresses)
