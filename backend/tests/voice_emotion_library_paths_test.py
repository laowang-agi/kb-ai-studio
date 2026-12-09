import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import emotion_reference_service as emotion_module
from app.services import voice_library_service as voice_module
from app.services.emotion_reference_service import EmotionReferenceService
from app.services.voice_library_service import VoiceLibraryService


def _seed_temp_manifest(service, temp_id: str, prepared_path: Path, user_id: str = "default_user") -> None:
    service._write_manifest(
        temp_id,
        {
            "tempId": temp_id,
            "userId": user_id,
            "originalFilename": prepared_path.name,
            "originalAudioPath": str(prepared_path.resolve()),
            "preparedAudioPath": str(prepared_path.resolve()),
            "recognizedText": "hello",
            "purificationEnabled": False,
            "recognitionEnabled": True,
            "createdAt": "2026-01-01T00:00:00",
        },
        user_id,
    )


def test_voice_library_stores_relative_audio_path(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "prepared.wav"
    prepared.write_bytes(b"fake voice")
    _seed_temp_manifest(service, "voice-temp", prepared)

    item = service.create_entry("Voice", "hello", "voice-temp")

    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM voice_library_entries").fetchone()[0]

    assert stored_path.startswith("voice_library/default_user/audio/")
    assert not Path(stored_path).is_absolute()
    assert Path(service.get_audio_path(item["id"])).exists()


def test_legacy_voice_absolute_path_is_normalized(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    VoiceLibraryService()
    packaged_audio = data_dir / "voice_library" / "default_user" / "audio" / "seed.wav"
    packaged_audio.parent.mkdir(parents=True, exist_ok=True)
    packaged_audio.write_bytes(b"fake voice")
    legacy_path = str(tmp_path / "old-machine" / "voice_library" / "default_user" / "audio" / "seed.wav")

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO voice_library_entries (
                id, user_id, name, reference_text, audio_path, source_audio_filename,
                supported_engines_json, purification_enabled, recognition_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "seed",
                "default_user",
                "Seed",
                "",
                legacy_path,
                "seed.wav",
                json.dumps(["indextts2"]),
                0,
                0,
                "2026-01-01 00:00",
                "2026-01-01 00:00",
            ),
        )
        conn.commit()

    service = VoiceLibraryService()

    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM voice_library_entries WHERE id = 'seed'").fetchone()[0]

    assert stored_path == "voice_library/default_user/audio/seed.wav"
    assert Path(service.get_audio_path("seed")).resolve() == packaged_audio.resolve()


def test_emotion_reference_stores_relative_audio_path(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    service = EmotionReferenceService()
    prepared = service._user_temp_dir("default_user") / "prepared.wav"
    prepared.write_bytes(b"fake emotion")
    _seed_temp_manifest(service, "emotion-temp", prepared)

    item = service.create_entry("Happy", "", "emotion-temp")

    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM emotion_reference_entries").fetchone()[0]

    assert stored_path.startswith("emotion_reference/default_user/audio/")
    assert not Path(stored_path).is_absolute()
    assert Path(service.get_audio_path(item["id"])).exists()


def test_legacy_emotion_absolute_path_is_normalized(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    EmotionReferenceService()
    packaged_audio = data_dir / "emotion_reference" / "default_user" / "audio" / "seed.wav"
    packaged_audio.parent.mkdir(parents=True, exist_ok=True)
    packaged_audio.write_bytes(b"fake emotion")
    legacy_path = str(tmp_path / "old-machine" / "emotion_reference" / "default_user" / "audio" / "seed.wav")

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO emotion_reference_entries (
                id, user_id, name, description, audio_path, source_audio_filename,
                purification_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "seed",
                "default_user",
                "Seed",
                "",
                legacy_path,
                "seed.wav",
                0,
                "2026-01-01 00:00",
                "2026-01-01 00:00",
            ),
        )
        conn.commit()

    service = EmotionReferenceService()

    with sqlite3.connect(db_path) as conn:
        stored_path = conn.execute("SELECT audio_path FROM emotion_reference_entries WHERE id = 'seed'").fetchone()[0]

    assert stored_path == "emotion_reference/default_user/audio/seed.wav"
    assert Path(service.get_audio_path("seed")).resolve() == packaged_audio.resolve()


def test_voice_reference_processing_emits_real_milestones(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    events = []
    releases = []

    class FakeTranscriber:
        def __init__(self, device):
            self.device = device

        @staticmethod
        def enhance_audio_file(path):
            return str(path)

        @staticmethod
        def transcribe(path, language="auto"):
            return "这是一段参考文案"

        @staticmethod
        def release():
            releases.append("voice")

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))
    service = VoiceLibraryService()
    monkeypatch.setattr(service, "_probe_audio_duration", lambda _path: 3.0)
    def fake_transcode(source, output, **_kwargs):
        Path(output).write_bytes(Path(source).read_bytes())
        return Path(output)
    monkeypatch.setattr(voice_module, "transcode_to_compatible_wav", fake_transcode)
    uploaded = tmp_path / "voice.wav"
    uploaded.write_bytes(b"voice")

    result = service.prepare_reference_audio(str(uploaded), "voice.wav")

    assert result["recognizedText"] == "这是一段参考文案"
    assert result["sourceDurationSeconds"] == 3.0
    assert result["referenceOptimized"] is False
    assert [event[0] for event in events] == ["加载模型", "提纯", "识别", "处理完成"]
    assert [event[1] for event in events] == [
        "正在加载识别模型（首次约需 30 秒）",
        "正在对参考音频进行提纯降噪",
        "提纯完成，正在识别参考文本",
        "识别完成，音色已入库",
    ]
    assert [event[2]["progress"] for event in events] == [0.10, 0.30, 0.70, 0.95]
    assert all(event[2]["progress_visible"] is True for event in events)
    assert releases == ["voice"]


def test_voice_reference_shorter_than_three_seconds_is_rejected_before_model_load(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))

    class UnexpectedTranscriber:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("过短参考音频不应加载识别模型")

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", UnexpectedTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()
    monkeypatch.setattr(service, "_probe_audio_duration", lambda _path: 2.75)
    uploaded = tmp_path / "too-short.wav"
    uploaded.write_bytes(b"short")

    with pytest.raises(ValueError, match=r"2\.75 秒.*少于 3 秒.*建议 5–10 秒"):
        service.prepare_reference_audio(str(uploaded), "too-short.wav")

    assert not uploaded.exists()
    assert list(service._user_temp_dir("default_user").iterdir()) == []


def test_long_voice_reference_is_clipped_retranscribed_and_preserves_original(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    transcribed_paths = []
    released = []

    class FakeTranscriber:
        def __init__(self, device):
            self.device = device

        @staticmethod
        def transcribe(path, language="auto"):
            transcribed_paths.append(Path(path))
            return "这是安全片段对应的文案"

        @staticmethod
        def release():
            released.append("voice")

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()

    def fake_probe(path: Path) -> float:
        return 9.0 if "normalized" in Path(path).stem else 67.0

    def fake_transcode(source_path: Path, output_path: Path, **kwargs) -> Path:
        assert source_path.name.endswith("_source.amr")
        assert kwargs["start_seconds"] == 29.0
        assert kwargs["duration_seconds"] == 9.0
        output_path.write_bytes(b"safe-reference")
        return output_path

    monkeypatch.setattr(service, "_probe_audio_duration", fake_probe)
    monkeypatch.setattr(voice_module, "transcode_to_compatible_wav", fake_transcode)
    uploaded = tmp_path / "long-voice.amr"
    uploaded.write_bytes(b"original-long-reference")

    processed = service.prepare_reference_audio(
        str(uploaded),
        "long-voice.amr",
        enhance_audio=False,
        recognize_text=False,
    )

    assert processed["referenceOptimized"] is True
    assert processed["sourceDurationSeconds"] == 67.0
    assert processed["preparedDurationSeconds"] == 9.0
    assert processed["recognizedText"] == "这是安全片段对应的文案"
    assert processed["recognitionEnabled"] is True
    assert len(transcribed_paths) == 1
    assert transcribed_paths[0].name.endswith("_normalized.wav")

    item = service.create_entry("Long voice", "用户保留的原始文案", processed["tempAudioId"])
    original_library_path = Path(service.get_audio_path(item["id"]))
    assert original_library_path.read_bytes() == b"original-long-reference"
    assert original_library_path.suffix == ".amr"
    assert Path(service.get_preview_audio_path(item["id"])).suffix == ".wav"
    assert item["referenceText"] == "用户保留的原始文案"

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT reference_text, tts_reference_audio_path,
                   tts_reference_text, tts_reference_duration
            FROM voice_library_entries
            WHERE id = ?
            """,
            (item["id"],),
        ).fetchone()
    assert row[0] == "用户保留的原始文案"
    assert row[2] == "这是安全片段对应的文案"
    assert row[3] == 9.0
    safe_library_path = data_dir / row[1]
    assert safe_library_path.read_bytes() == b"safe-reference"
    assert released == ["voice"]

    ensured = service.ensure_safe_tts_reference(item["id"])
    assert Path(ensured["audio_path"]).resolve() == safe_library_path.resolve()
    assert ensured["reference_text"] == "这是安全片段对应的文案"
    assert ensured["cached"] is True


def test_existing_long_voice_is_lazily_migrated_without_changing_original(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    transcribe_calls = []

    class FakeTranscriber:
        def __init__(self, device):
            self.device = device

        @staticmethod
        def transcribe(path, language="auto"):
            transcribe_calls.append(Path(path))
            return "历史音色安全片段文案"

        @staticmethod
        def release():
            return None

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "legacy-long.wav"
    prepared.write_bytes(b"legacy-original-audio")
    _seed_temp_manifest(service, "legacy-long", prepared)
    item = service.create_entry("Legacy", "历史完整参考文案", "legacy-long")
    original_path = Path(service.get_audio_path(item["id"]))
    original_bytes = original_path.read_bytes()

    def fake_probe(path: Path) -> float:
        return 9.0 if "tts_reference" in Path(path).stem else 67.0

    def fake_clip(_source_path: Path, _source_duration: float, output_path: Path) -> Path:
        output_path.write_bytes(b"migrated-safe-reference")
        return output_path

    monkeypatch.setattr(service, "_probe_audio_duration", fake_probe)
    monkeypatch.setattr(service, "_create_safe_reference_clip", fake_clip)

    migrated = service.ensure_safe_tts_reference(item["id"])

    assert migrated["migrated"] is True
    assert migrated["reference_optimized"] is True
    assert migrated["reference_text"] == "历史音色安全片段文案"
    assert Path(migrated["audio_path"]).read_bytes() == b"migrated-safe-reference"
    assert original_path.read_bytes() == original_bytes
    assert service.get_entry(item["id"])["referenceText"] == "历史完整参考文案"

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT audio_path, reference_text, tts_reference_audio_path,
                   tts_reference_text, tts_reference_duration
            FROM voice_library_entries
            WHERE id = ?
            """,
            (item["id"],),
        ).fetchone()
    assert (data_dir / row[0]).resolve() == original_path.resolve()
    assert row[1] == "历史完整参考文案"
    assert row[2]
    assert row[3] == "历史音色安全片段文案"
    assert row[4] == 9.0

    cached = service.ensure_safe_tts_reference(item["id"])
    assert cached["cached"] is True
    assert cached["migrated"] is False
    assert cached["reference_optimized"] is True
    assert len(transcribe_calls) == 1


def test_short_voice_without_reference_text_is_cpu_transcribed_and_cached(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    transcribe_calls = []
    devices = []

    class FakeTranscriber:
        def __init__(self, device):
            devices.append(device)

        @staticmethod
        def transcribe(path, language="auto"):
            transcribe_calls.append(Path(path))
            return "短音频自动补全的参考文案"

        @staticmethod
        def release():
            return None

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "short-no-text.wav"
    prepared.write_bytes(b"short-original-audio")
    _seed_temp_manifest(service, "short-no-text", prepared)
    item = service.create_entry("Short", "", "short-no-text")
    original_path = Path(service.get_audio_path(item["id"]))
    monkeypatch.setattr(service, "_probe_audio_duration", lambda _path: 6.0)

    ensured = service.ensure_safe_tts_reference(item["id"])

    assert devices == ["cpu"]
    assert transcribe_calls == [original_path]
    assert Path(ensured["audio_path"]).resolve() == original_path.resolve()
    assert ensured["reference_text"] == "短音频自动补全的参考文案"
    assert ensured["reference_optimized"] is False
    assert ensured["migrated"] is True
    assert ensured["cached"] is False
    assert original_path.read_bytes() == b"short-original-audio"

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT audio_path, reference_text, tts_reference_audio_path,
                   tts_reference_text, tts_reference_duration
            FROM voice_library_entries
            WHERE id = ?
            """,
            (item["id"],),
        ).fetchone()
    assert row[0] == row[2]
    assert row[1] == ""
    assert row[3] == "短音频自动补全的参考文案"
    assert row[4] == 6.0

    cached = service.ensure_safe_tts_reference(item["id"])
    assert cached["cached"] is True
    assert cached["reference_text"] == "短音频自动补全的参考文案"
    assert cached["reference_optimized"] is False
    assert devices == ["cpu"]
    assert len(transcribe_calls) == 1


def test_v2_short_voice_without_reference_text_skips_cpu_transcription(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "v2-short-no-text.wav"
    prepared.write_bytes(b"short-original-audio")
    _seed_temp_manifest(service, "v2-short-no-text", prepared)
    item = service.create_entry("V2 short", "", "v2-short-no-text")
    original_path = Path(service.get_audio_path(item["id"]))
    monkeypatch.setattr(service, "_probe_audio_duration", lambda _path: 6.0)
    monkeypatch.setattr(
        service,
        "transcribe_tts_reference_on_cpu",
        lambda _path: (_ for _ in ()).throw(AssertionError("IndexTTS V2 does not need a short-reference transcript")),
    )

    ensured = service.ensure_safe_tts_reference(item["id"], require_reference_text=False)

    assert Path(ensured["audio_path"]).resolve() == original_path.resolve()
    assert ensured["reference_text"] == ""
    assert ensured["reference_optimized"] is False
    assert ensured["migrated"] is False
    assert ensured["cached"] is False

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT reference_text, tts_reference_audio_path,
                   tts_reference_text, tts_reference_duration
            FROM voice_library_entries
            WHERE id = ?
            """,
            (item["id"],),
        ).fetchone()
    assert row == ("", "", "", 0.0)


def test_v2_long_voice_without_reference_text_still_builds_transcribed_sidecar(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "v2-long-no-text.wav"
    prepared.write_bytes(b"long-original-audio")
    _seed_temp_manifest(service, "v2-long-no-text", prepared)
    item = service.create_entry("V2 long", "", "v2-long-no-text")
    original_path = Path(service.get_audio_path(item["id"]))
    transcribed_paths = []

    def fake_probe(path: Path) -> float:
        return 9.0 if "tts_reference" in Path(path).stem else 67.0

    def fake_clip(_source_path: Path, source_duration: float, output_path: Path) -> Path:
        assert source_duration == 67.0
        output_path.write_bytes(b"v2-safe-reference")
        return output_path

    def fake_transcribe(path: Path) -> str:
        transcribed_paths.append(Path(path))
        return "V2 长音频安全片段文案"

    monkeypatch.setattr(service, "_probe_audio_duration", fake_probe)
    monkeypatch.setattr(service, "_create_safe_reference_clip", fake_clip)
    monkeypatch.setattr(service, "transcribe_tts_reference_on_cpu", fake_transcribe)

    ensured = service.ensure_safe_tts_reference(item["id"], require_reference_text=False)

    assert Path(ensured["audio_path"]).resolve() != original_path.resolve()
    assert Path(ensured["audio_path"]).read_bytes() == b"v2-safe-reference"
    assert ensured["reference_text"] == "V2 长音频安全片段文案"
    assert ensured["reference_optimized"] is True
    assert ensured["migrated"] is True
    assert len(transcribed_paths) == 1
    assert transcribed_paths[0].name.endswith("_tts_reference.wav")

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT audio_path, reference_text, tts_reference_audio_path,
                   tts_reference_text, tts_reference_duration
            FROM voice_library_entries
            WHERE id = ?
            """,
            (item["id"],),
        ).fetchone()
    assert (data_dir / row[0]).resolve() == original_path.resolve()
    assert row[1] == ""
    assert row[2]
    assert row[3] == "V2 长音频安全片段文案"
    assert row[4] == 9.0


def test_voice_probe_failure_is_friendly_and_does_not_touch_existing_entries(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    service = VoiceLibraryService()
    prepared = service._user_temp_dir("default_user") / "existing.wav"
    prepared.write_bytes(b"existing-audio")
    _seed_temp_manifest(service, "existing", prepared)
    existing = service.create_entry("Existing", "existing text", "existing")
    existing_path = Path(service.get_audio_path(existing["id"]))
    uploaded = tmp_path / "broken.wav"
    uploaded.write_bytes(b"not-real-audio")

    def fail_probe(_path: Path) -> float:
        raise ValueError("无法识别参考音频时长，请确认文件完整且格式受支持后重新上传")

    monkeypatch.setattr(service, "_probe_audio_duration", fail_probe)
    with pytest.raises(ValueError, match="无法识别参考音频时长"):
        service.prepare_reference_audio(str(uploaded), "broken.wav")

    assert service.get_entry(existing["id"])["referenceText"] == "existing text"
    assert existing_path.read_bytes() == b"existing-audio"
    assert not uploaded.exists()
    assert list(service._user_temp_dir("default_user").iterdir()) == []


def test_safe_reference_clip_uses_bounded_ffmpeg_segment(monkeypatch, tmp_path: Path):
    service = object.__new__(VoiceLibraryService)
    source = tmp_path / "source.mp3"
    output = tmp_path / "safe.wav"
    source.write_bytes(b"source")
    commands = []

    def fake_run(command, **_kwargs):
        commands.append(command)
        output.write_bytes(b"x" * 100)
        return SimpleNamespace(returncode=0, stdout="", stderr=b"")

    monkeypatch.setattr(voice_module, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(voice_module.subprocess, "run", fake_run)
    monkeypatch.setattr(service, "_probe_audio_duration", lambda _path: 9.0)

    result = service._create_safe_reference_clip(source, 67.0, output)

    assert result == output
    assert commands[0][commands[0].index("-ss") + 1] == "29.000"
    assert commands[0][commands[0].index("-t") + 1] == "9.000"
    assert commands[0][commands[0].index("-ac") + 1] == "1"
    assert commands[0][commands[0].index("-ar") + 1] == "16000"


def test_emotion_reference_processing_emits_real_milestones(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    data_dir = tmp_path / "data"
    db_path = tmp_path / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    events = []
    releases = []

    class FakeTranscriber:
        def __init__(self, device):
            self.device = device

        @staticmethod
        def enhance_audio_file(path):
            return str(path)

        @staticmethod
        def release():
            releases.append("emotion")

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FakeTranscriber)
    monkeypatch.setattr(emotion_module, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))
    service = EmotionReferenceService()
    monkeypatch.setattr(
        emotion_module,
        "probe_audio",
        lambda _path: SimpleNamespace(duration_seconds=5.0),
    )
    def fake_transcode(source, output, **_kwargs):
        Path(output).write_bytes(Path(source).read_bytes())
        return Path(output)
    monkeypatch.setattr(emotion_module, "transcode_to_compatible_wav", fake_transcode)
    uploaded = tmp_path / "emotion.wav"
    uploaded.write_bytes(b"emotion")

    service.prepare_reference_audio(str(uploaded), "emotion.wav")

    assert [event[0] for event in events] == ["加载模型", "提纯", "整理", "处理完成"]
    assert [event[2]["progress"] for event in events] == [0.10, 0.30, 0.70, 0.95]
    assert all(event[2]["progress_visible"] is True for event in events)
    assert releases == ["emotion"]


def test_voice_processing_cleanup_survives_transcriber_release_error(monkeypatch, tmp_path: Path):
    from libs.kb_utils import audio_transcriber

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))

    class FailingTranscriber:
        @staticmethod
        def release():
            raise RuntimeError("release failed")

        def __init__(self, device):
            self.device = device

        @staticmethod
        def transcribe(*_args, **_kwargs):
            raise RuntimeError("processing failed")

    monkeypatch.setattr(audio_transcriber, "AudioTranscriber", FailingTranscriber)
    monkeypatch.setattr(voice_module, "task_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(voice_module, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=5.0))

    def fake_transcode(source, output, **_kwargs):
        Path(output).write_bytes(Path(source).read_bytes())
        return Path(output)

    monkeypatch.setattr(voice_module, "transcode_to_compatible_wav", fake_transcode)
    service = VoiceLibraryService()
    uploaded = tmp_path / "phone.amr"
    uploaded.write_bytes(b"amr")

    with pytest.raises(RuntimeError, match="processing failed"):
        service.prepare_reference_audio(str(uploaded), "phone.amr", enhance_audio=False)

    assert not uploaded.exists()
    assert list(service._user_temp_dir("default_user").iterdir()) == []
