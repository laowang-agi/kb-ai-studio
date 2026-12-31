from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.routers import subtitle as subtitle_router
from app.services import subtitle_service as subtitle_service_module
from app.services import hyperframes_renderer_client
from app.services import transcode_progress
from app.services.subtitle_service import SubtitleService
from app.services.caption_video_encoder import CaptionVideoEncoderSelection
from libs.kb_utils import subtitle_generator


def test_caption_requests_use_dedicated_renderer_url(monkeypatch):
    calls = []

    def fake_post(url, payload, *, timeout_seconds):
        calls.append((url, payload, timeout_seconds))
        return {"ok": True}

    monkeypatch.setenv("HF_RENDERER_URL", "http://cover-renderer:8847")
    monkeypatch.setenv("HF_CAPTION_RENDERER_URL", "http://caption-renderer:8847/")
    monkeypatch.setattr(hyperframes_renderer_client, "_post_renderer_json", fake_post)

    hyperframes_renderer_client.render_cover_snapshot({"kind": "cover"})
    hyperframes_renderer_client.render_caption_layer({"kind": "caption"})
    hyperframes_renderer_client.build_caption_composition({"kind": "preview"})

    assert [call[0] for call in calls] == [
        "http://cover-renderer:8847/render/cover-snapshot",
        "http://caption-renderer:8847/render/caption-layer",
        "http://caption-renderer:8847/build/caption-composition",
    ]


def test_local_renderer_default_does_not_require_docker_dns(monkeypatch):
    monkeypatch.delenv("HF_RENDERER_URL", raising=False)
    assert (
        hyperframes_renderer_client.get_hyperframes_renderer_url()
        == "http://127.0.0.1:8847"
    )


def make_service(tmp_path: Path) -> SubtitleService:
    service = SubtitleService.__new__(SubtitleService)
    service.data_dir = tmp_path
    return service


def test_caption_payload_accepts_string_font_paths(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    video_path = tmp_path / "input.mp4"
    video_path.write_bytes(b"video")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    font_path = tmp_path / "font.ttf"
    font_path.write_bytes(b"font")

    monkeypatch.setattr(
        service,
        "_load_caption_timeline",
        lambda path: {"display_cues": [{"text": "test", "start": 0.0, "end": 1.0}], "asr_words": []},
    )
    monkeypatch.setattr(service, "_probe_video_duration", lambda path: 1.0)
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "_get_video_resolution", lambda path: (720, 1280))
    monkeypatch.setattr(
        subtitle_generator.SubtitleGenerator,
        "resolve_effective_family",
        lambda requested, sample: ("Test Font", None),
    )
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "find_font_file", lambda family: str(font_path))
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "resolve_font_entry", lambda family: None)

    payload = service._build_hyperframes_caption_payload(
        video_path=video_path,
        srt_path=srt_path,
        style={"font_name": "Test Font"},
        output_dir=tmp_path,
    )

    assert payload["fontPaths"] == {
        "main": str(font_path.resolve()),
        "title": str(font_path.resolve()),
        "keyword": str(font_path.resolve()),
    }


def test_caption_payload_preserves_explicit_font_file_selection(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    video_path = tmp_path / "input.mp4"
    video_path.write_bytes(b"video")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    selected_font = tmp_path / "family-black.ttf"
    selected_font.write_bytes(b"font")

    monkeypatch.setattr(
        service,
        "_load_caption_timeline",
        lambda path: {"display_cues": [{"text": "test", "start": 0.0, "end": 1.0}], "asr_words": []},
    )
    monkeypatch.setattr(service, "_probe_video_duration", lambda path: 1.0)
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "_get_video_resolution", lambda path: (720, 1280))
    monkeypatch.setattr(
        subtitle_generator.SubtitleGenerator,
        "get_font_file_response_entry",
        lambda font_id: {
            "id": "family-black",
            "family": "Family",
            "path": selected_font,
        } if font_id == "family-black" else None,
    )
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "font_supports_text", lambda path, text: True)

    style = {"font_name": "family-black"}
    preview_payload = service._build_hyperframes_caption_payload(
        video_path=video_path,
        srt_path=srt_path,
        style=style,
        preview=True,
    )

    assert preview_payload["fontFamily"] == "Family"
    assert preview_payload["fontSources"] == {
        "main": "subtitle/fonts/family-black/file",
        "title": "subtitle/fonts/family-black/file",
        "keyword": "subtitle/fonts/family-black/file",
    }

    monkeypatch.setattr(
        service,
        "_build_hyperframes_font_subsets",
        lambda role_fonts, role_texts: (
            {role: info["path"] for role, info in role_fonts.items()},
            [],
        ),
    )
    render_payload = service._build_hyperframes_caption_payload(
        video_path=video_path,
        srt_path=srt_path,
        style=style,
        output_dir=tmp_path,
    )
    assert render_payload["fontPaths"] == {
        "main": str(selected_font.resolve()),
        "title": str(selected_font.resolve()),
        "keyword": str(selected_font.resolve()),
    }


def test_caption_payload_makes_subset_paths_absolute(tmp_path, monkeypatch):
    service = make_service(Path("data"))
    video_path = tmp_path / "input.mp4"
    video_path.write_bytes(b"video")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    font_path = tmp_path / "font.ttf"
    font_path.write_bytes(b"font")
    relative_subset = Path("data/cache/hyperframes_font_subsets/subset.woff2")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        service,
        "_load_caption_timeline",
        lambda path: {"display_cues": [{"text": "test", "start": 0.0, "end": 1.0}], "asr_words": []},
    )
    monkeypatch.setattr(service, "_probe_video_duration", lambda path: 1.0)
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "_get_video_resolution", lambda path: (720, 1280))
    monkeypatch.setattr(
        subtitle_generator.SubtitleGenerator,
        "resolve_effective_family",
        lambda requested, sample: ("Test Font", None),
    )
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "find_font_file", lambda family: str(font_path))
    monkeypatch.setattr(subtitle_generator.SubtitleGenerator, "resolve_font_entry", lambda family: None)
    monkeypatch.setattr(
        service,
        "_build_hyperframes_font_subsets",
        lambda role_fonts, role_texts: (
            {"main": str(relative_subset), "title": str(relative_subset), "keyword": str(relative_subset)},
            [],
        ),
    )

    payload = service._build_hyperframes_caption_payload(
        video_path=video_path,
        srt_path=srt_path,
        style={"font_name": "Test Font"},
        output_dir=tmp_path,
    )

    expected = str((tmp_path / relative_subset).resolve())
    assert payload["fontPaths"] == {"main": expected, "title": expected, "keyword": expected}


def test_hyperframes_overlay_replaces_output_atomically_and_cleans_workspace(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"source")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    output_path = tmp_path / "output.mp4"
    output_path.write_bytes(b"old-output")
    workspace = tmp_path / "workspace"
    frames = workspace / "frames"
    frames.mkdir(parents=True)
    (frames / "frame_000001.png").write_bytes(b"png")

    monkeypatch.setattr(service, "_resolve_display_srt_for_render", lambda path: path)
    monkeypatch.setattr(service, "_build_hyperframes_caption_payload", lambda **kwargs: {"payload": True})
    monkeypatch.setattr(
        subtitle_service_module,
        "render_caption_layer",
        lambda payload: {
            "framePattern": str(frames / "frame_%06d.png"),
            "workspaceDir": str(workspace),
            "elapsedMs": 12,
            "frameCount": 1,
            "fps": 30,
        },
    )
    monkeypatch.setattr(subtitle_generator, "_find_ffmpeg", lambda: "ffmpeg")

    captured_command = []

    def fake_run(command, **kwargs):
        captured_command.extend(command)
        Path(command[-1]).write_bytes(b"new-output")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setenv("HF_CAPTION_FFMPEG_THREADS", "8")
    monkeypatch.setattr(subtitle_service_module.subprocess, "run", fake_run)

    result = service.render_subtitle_hyperframes(
        video_path=input_path,
        srt_path=srt_path,
        style={},
        output_path=output_path,
    )

    assert result["success"] is True
    assert result["render_engine"] == "hyperframes"
    assert result["render_metrics"]["video_encoder"]["selected"] == "libx264"
    assert output_path.read_bytes() == b"new-output"
    thread_index = captured_command.index("-threads")
    assert captured_command[thread_index + 1] == "8"
    assert not workspace.exists()
    assert not list(tmp_path.glob("*.tmp.mp4"))


def test_hyperframes_nvenc_runtime_failure_retries_libx264(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"source")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    output_path = tmp_path / "output.mp4"
    workspace = tmp_path / "workspace"
    frames = workspace / "frames"
    frames.mkdir(parents=True)
    (frames / "frame_000001.png").write_bytes(b"png")

    monkeypatch.setattr(service, "_resolve_display_srt_for_render", lambda path: path)
    monkeypatch.setattr(
        service,
        "_build_hyperframes_caption_payload",
        lambda **kwargs: {"payload": True, "duration": 1},
    )
    monkeypatch.setattr(
        subtitle_service_module,
        "render_caption_layer",
        lambda payload: {
            "framePattern": str(frames / "frame_%06d.png"),
            "workspaceDir": str(workspace),
            "elapsedMs": 12,
            "frameCount": 1,
            "fps": 30,
        },
    )
    monkeypatch.setattr(subtitle_generator, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        subtitle_service_module,
        "resolve_caption_video_encoder",
        lambda path: CaptionVideoEncoderSelection(
            requested="auto",
            selected="h264_nvenc",
            probe_available=True,
        ),
    )

    captured_commands = []

    def fake_run_with_progress(command, **kwargs):
        captured_commands.append(command[:])
        if len(captured_commands) == 1:
            raise transcode_progress.FfmpegTranscodeError("NVENC session unavailable")
        Path(command[-1]).write_bytes(b"fallback-output")

    monkeypatch.setattr(transcode_progress, "run_ffmpeg_with_task_progress", fake_run_with_progress)

    result = service.render_subtitle_hyperframes(
        video_path=input_path,
        srt_path=srt_path,
        style={},
        output_path=output_path,
    )

    assert output_path.read_bytes() == b"fallback-output"
    assert [command[command.index("-c:v") + 1] for command in captured_commands] == ["h264_nvenc", "libx264"]
    encoder_metrics = result["render_metrics"]["video_encoder"]
    assert encoder_metrics["selected"] == "libx264"
    assert encoder_metrics["fallback"] is True
    assert "NVENC session unavailable" in encoder_metrics["fallback_reason"]


def test_hyperframes_nvenc_does_not_retry_non_ffmpeg_errors(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"source")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    output_path = tmp_path / "output.mp4"
    workspace = tmp_path / "workspace"
    frames = workspace / "frames"
    frames.mkdir(parents=True)
    (frames / "frame_000001.png").write_bytes(b"png")

    monkeypatch.setattr(service, "_resolve_display_srt_for_render", lambda path: path)
    monkeypatch.setattr(
        service,
        "_build_hyperframes_caption_payload",
        lambda **kwargs: {"payload": True, "duration": 1},
    )
    monkeypatch.setattr(
        subtitle_service_module,
        "render_caption_layer",
        lambda payload: {
            "framePattern": str(frames / "frame_%06d.png"),
            "workspaceDir": str(workspace),
            "elapsedMs": 12,
            "frameCount": 1,
            "fps": 30,
        },
    )
    monkeypatch.setattr(subtitle_generator, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        subtitle_service_module,
        "resolve_caption_video_encoder",
        lambda path: CaptionVideoEncoderSelection(
            requested="auto",
            selected="h264_nvenc",
            probe_available=True,
        ),
    )
    calls = []

    def fail_before_ffmpeg_result(command, **kwargs):
        calls.append(command[:])
        raise ValueError("task logging failed")

    monkeypatch.setattr(transcode_progress, "run_ffmpeg_with_task_progress", fail_before_ffmpeg_result)

    with pytest.raises(ValueError, match="task logging failed"):
        service.render_subtitle_hyperframes(
            video_path=input_path,
            srt_path=srt_path,
            style={},
            output_path=output_path,
        )

    assert len(calls) == 1
    assert calls[0][calls[0].index("-c:v") + 1] == "h264_nvenc"


def test_hyperframes_overlay_failure_preserves_previous_output(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"source")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")
    output_path = tmp_path / "output.mp4"
    output_path.write_bytes(b"old-output")
    workspace = tmp_path / "workspace"
    frames = workspace / "frames"
    frames.mkdir(parents=True)

    monkeypatch.setattr(service, "_resolve_display_srt_for_render", lambda path: path)
    monkeypatch.setattr(service, "_build_hyperframes_caption_payload", lambda **kwargs: {"payload": True})
    monkeypatch.setattr(
        subtitle_service_module,
        "render_caption_layer",
        lambda payload: {
            "framePattern": str(frames / "frame_%06d.png"),
            "workspaceDir": str(workspace),
            "elapsedMs": 12,
            "frameCount": 1,
            "fps": 30,
        },
    )
    monkeypatch.setattr(subtitle_generator, "_find_ffmpeg", lambda: "ffmpeg")

    def fake_run(command, **kwargs):
        Path(command[-1]).write_bytes(b"partial-output")
        return SimpleNamespace(returncode=1, stdout="", stderr="overlay failed")

    monkeypatch.setattr(subtitle_service_module.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="overlay failed"):
        service.render_subtitle_hyperframes(
            video_path=input_path,
            srt_path=srt_path,
            style={},
            output_path=output_path,
        )

    assert output_path.read_bytes() == b"old-output"
    assert not workspace.exists()
    assert not list(tmp_path.glob("*.tmp.mp4"))


def test_hyperframes_task_failure_propagates_without_fallback(tmp_path, monkeypatch):
    video_path = tmp_path / "input.mp4"
    video_path.write_bytes(b"video")
    srt_path = tmp_path / "input.srt"
    srt_path.write_text("subtitle", encoding="utf-8")

    class FakeService:
        def render_subtitle_hyperframes(self, **kwargs):
            raise RuntimeError("sidecar unavailable")

    monkeypatch.setattr(
        subtitle_router,
        "_resolve_subtitle_source",
        lambda project, video, user: {
            "video_path": str(video_path),
            "srt_path": str(srt_path),
            "video_label": "test",
        },
    )
    monkeypatch.setattr(subtitle_router.project_service, "get_output_dir", lambda project, step, user: tmp_path)
    monkeypatch.setattr(subtitle_router.project_service, "upsert_project_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(subtitle_router, "_resolve_template_style", lambda payload, user: {"font_name": "Test Font"})
    monkeypatch.setattr(subtitle_router, "_resolve_display_srt_path", lambda value: srt_path)
    monkeypatch.setattr(subtitle_router, "get_subtitle_service", lambda: FakeService())

    with pytest.raises(RuntimeError, match="sidecar unavailable"):
        subtitle_router._run_render_subtitle_task(
            "task-1",
            {
                "project_name": "project",
                "user_id": "default_user",
                "srt_path": str(srt_path),
            },
        )

    assert not (tmp_path / "subtitled_video.mp4").exists()
    assert not hasattr(FakeService, "render_subtitle")
