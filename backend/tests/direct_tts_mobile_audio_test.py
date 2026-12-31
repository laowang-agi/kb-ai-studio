from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers
from starlette.requests import Request

from routes import tts


def _audio_upload(filename: str, content_type: str = "application/octet-stream") -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(b"mobile-audio"), headers=Headers({"content-type": content_type}))


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def test_direct_v2_mobile_reference_is_normalized_and_temp_files_are_cleaned(monkeypatch, tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    output = tmp_path / "generated.wav"
    seen = {}

    def fake_normalize(source, target, **kwargs):
        seen.update(source=Path(source), target=Path(target), duration=kwargs.get("duration_seconds"))
        Path(target).write_bytes(b"wav")
        return Path(target)

    class FakeTTSService:
        @staticmethod
        def clone_voice_v2(**kwargs):
            assert Path(kwargs["ref_audio_path"]).suffix == ".wav"
            output.write_bytes(b"generated")
            return str(output)

    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(tts, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tts, "acquire_project_write_lease", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(tts, "release_project_write_lease", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tts, "_tts_upload_dir", lambda _user_id: upload_dir)
    monkeypatch.setattr(tts, "_ensure_direct_tts_reference_duration", lambda _path: 6.0)
    monkeypatch.setattr(tts, "transcode_to_compatible_wav", fake_normalize)
    monkeypatch.setattr(tts, "get_tts_service", lambda: FakeTTSService())
    monkeypatch.setattr(tts, "_claim_standalone_tts_output", lambda path, _user_id: Path(path))

    result = asyncio.run(
        tts.clone_voice_v2_upload(
            _request(), project_name=None, ref_audio=_audio_upload("phone.amr"), text="test",
            emo_audio=None, emo_vector=None,
        )
    )

    assert result.engine == "indextts2"
    assert seen["source"].suffix == ".amr"
    assert seen["target"].suffix == ".wav"
    assert seen["duration"] == 6.0
    assert list(upload_dir.iterdir()) == []


def test_direct_v3_normalization_error_is_400_and_cleans_upload(monkeypatch, tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(tts, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tts, "acquire_project_write_lease", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(tts, "release_project_write_lease", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tts, "_tts_upload_dir", lambda _user_id: upload_dir)
    monkeypatch.setattr(tts, "_ensure_direct_tts_reference_duration", lambda _path: 6.0)
    monkeypatch.setattr(
        tts,
        "transcode_to_compatible_wav",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("手机录音转换失败")),
    )

    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            tts.clone_voice_v3_upload(
                _request(), project_name=None, ref_audio=_audio_upload("phone.m4a", "audio/mp4"), text="test"
            )
        )

    assert caught.value.status_code == 400
    assert "手机录音转换失败" in str(caught.value.detail)
    assert list(upload_dir.iterdir()) == []
