from pathlib import Path
from unittest.mock import patch

from app.services.bgm_service import BgmService
from app.services.emotion_reference_service import EmotionReferenceService
from app.services.video_group_service import VideoGroupService
from app.services.voice_library_service import VoiceLibraryService


def test_video_group_hydrates_encoded_thumbnail_urls(tmp_path: Path):
    svc = VideoGroupService(storage_dir=str(tmp_path / "video_groups"))
    rec = svc._hydrate_video_record(
        {
            "index": 1,
            "filename": "video_1.mp4",
            "thumbnail_filename": "video_1_thumb.jpg",
            "duration": 4.0,
            "resolution": "1080x1920",
            "fps": 25.0,
            "orientation": "portrait",
            "file_size": 1024,
        },
        user_id="user_test",
        group_name="实测双机位#1号组?v=50%",
    )
    assert rec["thumbnail_url"] is not None
    assert "#" not in rec["thumbnail_url"]
    assert "?" not in rec["thumbnail_url"]
    assert "%23" in rec["thumbnail_url"]
    assert "%3F" in rec["thumbnail_url"]
    assert "%25" in rec["thumbnail_url"]


def test_video_group_rejects_reserved_and_path_traversal_names(tmp_path: Path):
    svc = VideoGroupService(storage_dir=str(tmp_path / "video_groups"))
    for bad_name in ["", "   ", "clear", "LIST", "temp", "a/b", r"a\b", "../escape"]:
        valid_name, err = svc._validate_group_name(bad_name)
        assert valid_name == ""
        assert err is not None

    ok_name, ok_err = svc._validate_group_name("实测双机位#1号组")
    assert ok_err is None
    assert ok_name == "实测双机位#1号组"


def test_temp_audio_discard_removes_manifest_and_files_safely(tmp_path: Path):
    with patch("app.services.voice_library_service.get_data_dir", return_value=tmp_path), \
         patch("app.services.emotion_reference_service.get_data_dir", return_value=tmp_path):
        v_svc = VoiceLibraryService()
        uid = "user_discard_check"
        temp_dir = v_svc._user_temp_dir(uid)
        src_wav = temp_dir / "abc123_source.wav"
        norm_wav = temp_dir / "abc123_normalized.wav"
        src_wav.write_bytes(b"wav")
        norm_wav.write_bytes(b"wav")
        v_svc._write_manifest(
            "abc123",
            {
                "tempId": "abc123",
                "userId": uid,
                "originalAudioPath": str(src_wav),
                "referenceInputAudioPath": str(norm_wav),
                "preparedAudioPath": str(norm_wav),
            },
            uid,
        )
        # Path traversal attempt must be a safe no-op
        v_svc.discard_temp_audio("../abc123", uid)
        assert src_wav.exists()

        v_svc.discard_temp_audio("abc123", uid)
        assert not src_wav.exists()
        assert not norm_wav.exists()
        assert not (temp_dir / "abc123.json").exists()

        e_svc = EmotionReferenceService()
        e_temp = e_svc._user_temp_dir(uid)
        e_wav = e_temp / "emo456_source.wav"
        e_wav.write_bytes(b"wav")
        e_svc._write_manifest(
            "emo456",
            {
                "tempId": "emo456",
                "userId": uid,
                "originalAudioPath": str(e_wav),
                "normalizedAudioPath": str(e_wav),
                "preparedAudioPath": str(e_wav),
            },
            uid,
        )
        e_svc.discard_temp_audio("emo456", uid)
        assert not e_wav.exists()
        assert not (e_temp / "emo456.json").exists()

        b_svc = BgmService(data_dir=tmp_path)
        b_temp = b_svc._user_temp_dir(uid)
        b_mp3 = b_temp / "bgm789_source.mp3"
        b_mp3.write_bytes(b"mp3")
        b_svc._write_manifest(
            "bgm789",
            {
                "tempId": "bgm789",
                "userId": uid,
                "originalAudioPath": str(b_mp3),
                "preparedAudioPath": str(b_mp3),
            },
            uid,
        )
        b_svc.discard_temp_audio("bgm789", uid)
        assert not b_mp3.exists()
        assert not (b_temp / "bgm789.json").exists()
