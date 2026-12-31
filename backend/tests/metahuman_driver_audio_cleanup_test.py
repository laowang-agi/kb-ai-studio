def _should_cleanup(audio_path, user_id):
    from app.api.routers.video_generation import _should_cleanup_metahuman_task_audio

    return _should_cleanup_metahuman_task_audio(audio_path, user_id)


def test_preuploaded_driver_audio_is_not_consumed(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    user_id = "user_4323028425f04516b584235d657f3a8b"
    audio_path = data_dir / "temp_uploads" / "metahuman_driver_audio" / user_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    assert _should_cleanup(audio_path, user_id) is False


def test_one_shot_generation_audio_is_consumed(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    user_id = "user_4323028425f04516b584235d657f3a8b"
    audio_path = data_dir / "temp_uploads" / "metahuman_generation" / user_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    assert _should_cleanup(audio_path, user_id) is True


def test_other_user_generation_audio_is_not_consumed(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    owner_id = "user_owner"
    requester_id = "user_requester"
    audio_path = data_dir / "temp_uploads" / "metahuman_generation" / owner_id / "driver.wav"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))

    assert _should_cleanup(audio_path, requester_id) is False
