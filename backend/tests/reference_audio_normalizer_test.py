from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from app.api.audio_upload_validation import validate_reference_audio_upload
from app.services import reference_audio_normalizer as normalizer


def _upload(filename: str, content_type: str) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(b"audio"), headers={"content-type": content_type})


@pytest.mark.parametrize("filename", ["record.amr", "record.3gp", "record.3gpp", "record.m4a"])
def test_mobile_recording_extensions_are_accepted(filename: str) -> None:
    validate_reference_audio_upload(_upload(filename, "application/octet-stream"))


@pytest.mark.parametrize("content_type", ["audio/amr", "audio/3gpp", "audio/3gpp2"])
def test_extensionless_explicit_audio_mime_is_accepted(content_type: str) -> None:
    validate_reference_audio_upload(_upload("recording", content_type))


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [("recording", "application/octet-stream"), ("record.exe", "audio/amr")],
)
def test_unsupported_or_ambiguous_upload_is_rejected(filename: str, content_type: str) -> None:
    with pytest.raises(HTTPException) as caught:
        validate_reference_audio_upload(_upload(filename, content_type))
    assert caught.value.status_code == 415
    assert caught.value.detail["code"] == "audio_format_unsupported"


def test_known_mobile_extension_ignores_unreliable_mime() -> None:
    validate_reference_audio_upload(_upload("record.amr", "text/plain"))


def test_probe_requires_audio_stream_and_restricts_protocols(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "record.amr"
    source.write_bytes(b"amr")
    commands = []

    def fake_run(command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {"duration": "6.25", "format_name": "amr"},
                    "streams": [{"codec_type": "audio", "codec_name": "amr_nb"}],
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(normalizer, "resolve_ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(normalizer.subprocess, "run", fake_run)
    result = normalizer.probe_audio(source)

    assert result.duration_seconds == 6.25
    assert commands[0][commands[0].index("-protocol_whitelist") + 1] == "file,pipe"
    assert commands[0][-1] == str(source)


def test_probe_prefers_audio_stream_duration_over_container(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "record.3gp"
    source.write_bytes(b"3gp")
    monkeypatch.setattr(normalizer, "resolve_ffprobe_path", lambda: "ffprobe")
    monkeypatch.setattr(
        normalizer.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {"duration": "99", "format_name": "3gp"},
                    "streams": [{"codec_type": "audio", "codec_name": "amr_nb", "duration": "7.5"}],
                }
            ),
            stderr="",
        ),
    )
    assert normalizer.probe_audio(source).duration_seconds == 7.5


def test_transcode_writes_pcm_wav_with_bounded_clip_and_protocols(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "record.amr"
    target = tmp_path / "record.wav"
    source.write_bytes(b"amr")
    commands = []

    def fake_run(command, **_kwargs):
        commands.append(command)
        Path(command[-1]).write_bytes(b"x" * 100)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(normalizer, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(normalizer.subprocess, "run", fake_run)
    monkeypatch.setattr(
        normalizer,
        "probe_audio",
        lambda _path: normalizer.AudioProbeResult(9.0, "pcm_s16le", "wav"),
    )

    result = normalizer.transcode_to_compatible_wav(source, target, start_seconds=20.5, duration_seconds=9)

    assert result == target
    command = commands[0]
    assert command[command.index("-protocol_whitelist") + 1] == "file,pipe"
    assert command[command.index("-ss") + 1] == "20.500"
    assert command[command.index("-t") + 1] == "9.000"
    assert command[command.index("-ac") + 1] == "1"
    assert command[command.index("-ar") + 1] == "16000"
    assert command[command.index("-c:a") + 1] == "pcm_s16le"


def test_transcode_failure_removes_partial_and_target(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "broken.amr"
    target = tmp_path / "broken.wav"
    source.write_bytes(b"broken")
    target.write_bytes(b"stale")
    monkeypatch.setattr(normalizer, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(
        normalizer.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad"),
    )

    with pytest.raises(ValueError):
        normalizer.transcode_to_compatible_wav(source, target)

    assert not target.exists()
    assert list(tmp_path.glob("*.partial.wav")) == []


def test_transcode_rejects_predicted_pcm_expansion_before_ffmpeg(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "compressed.amr"
    target = tmp_path / "expanded.wav"
    source.write_bytes(b"tiny")
    monkeypatch.setattr(normalizer, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(
        normalizer,
        "probe_audio",
        lambda _path: normalizer.AudioProbeResult(100.0, "amr_nb", "amr"),
    )
    monkeypatch.setattr(
        normalizer.subprocess,
        "run",
        lambda *_args, **_kwargs: pytest.fail("ffmpeg must not run for oversized PCM output"),
    )

    with pytest.raises(ValueError, match="安全上限"):
        normalizer.transcode_to_compatible_wav(source, target, max_output_bytes=1024)

    assert not target.exists()
