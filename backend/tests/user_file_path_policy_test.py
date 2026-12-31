import pytest
from fastapi import HTTPException

from app.api.deps import resolve_user_file_path


def test_metahuman_generation_temp_audio_is_allowed_for_owner(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    user_id = "user_4323028425f04516b584235d657f3a8b"
    audio_path = data_dir / "temp_uploads" / "metahuman_generation" / user_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")

    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    resolved = resolve_user_file_path(audio_path, user_id, label="Uploaded driver audio")

    assert resolved == audio_path.resolve()


def test_metahuman_driver_audio_temp_file_is_allowed_for_owner(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    user_id = "user_4de13d9984d842bfbf8408d67b46974a"
    audio_path = data_dir / "temp_uploads" / "metahuman_driver_audio" / user_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")

    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    resolved = resolve_user_file_path(audio_path, user_id, label="Uploaded driver audio")

    assert resolved == audio_path.resolve()


def test_metahuman_driver_audio_temp_file_rejects_other_user(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    owner_id = "user_owner"
    requester_id = "user_requester"
    audio_path = data_dir / "temp_uploads" / "metahuman_driver_audio" / owner_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")

    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    with pytest.raises(HTTPException) as exc_info:
        resolve_user_file_path(audio_path, requester_id, label="Uploaded driver audio")

    assert exc_info.value.status_code == 403
