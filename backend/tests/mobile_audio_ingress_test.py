from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi import UploadFile
from starlette.datastructures import Headers

from app.api.routers import extract, video_generation


def _upload(filename: str, content_type: str = "application/octet-stream") -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(b"mobile-recording"), headers=Headers({"content-type": content_type}))


@contextmanager
def _gpu_slot(_kind: str):
    yield


def test_extract_mobile_audio_uses_wav_but_persists_original_then_cleans_temp(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "phone.amr"
    source.write_bytes(b"amr-original")
    seen: dict[str, Path] = {}

    class Service:
        @staticmethod
        def extract_from_audio(audio_path, **_kwargs):
            normalized = Path(audio_path)
            assert normalized.suffix == ".wav"
            assert normalized.exists()
            seen["normalized"] = normalized
            return {"text": "测试", "source_file_path": ""}

        @staticmethod
        def persist_source_upload(file_path, project_name, step_dir, user_id):
            original = Path(file_path)
            assert original == source
            assert original.exists()
            assert (project_name, step_dir, user_id) == ("project-a", "01_copywriting", "user-a")
            return "projects/project-a/uploads/phone.amr"

    monkeypatch.setattr(extract, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=5.0))

    def fake_transcode(_source, target, **kwargs):
        assert kwargs["duration_seconds"] == 5.0
        Path(target).write_bytes(b"wav-normalized")
        return Path(target)

    monkeypatch.setattr(extract, "transcode_to_compatible_wav", fake_transcode)
    monkeypatch.setattr(extract, "get_extract_service", lambda: Service())
    monkeypatch.setattr(extract, "gpu_task", _gpu_slot)

    result = extract._run_extract_audio_task(
        str(source), project_name="project-a", user_id="user-a", cleanup_source=True
    )

    assert result["source_file_path"] == "projects/project-a/uploads/phone.amr"
    assert not source.exists()
    assert not seen["normalized"].exists()


def test_metahuman_mobile_driver_is_saved_as_wav_and_one_shot_stays_consumable(monkeypatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    user_id = "user-a"
    one_shot_dir = data_dir / "temp_uploads" / "metahuman_generation" / video_generation._safe_user_segment(user_id)
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setattr(video_generation, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=6.0))

    def fake_transcode(source, target, **kwargs):
        assert Path(source).suffix == ".amr"
        assert kwargs["duration_seconds"] == 6.0
        Path(target).write_bytes(b"wav-normalized")
        return Path(target)

    monkeypatch.setattr(video_generation, "transcode_to_compatible_wav", fake_transcode)
    result = video_generation._save_driver_audio_upload(
        _upload("phone.amr"), user_id, target_dir=one_shot_dir
    )
    wav_path = one_shot_dir / f"{result['audio_id']}.wav"

    assert wav_path.read_bytes() == b"wav-normalized"
    assert list(one_shot_dir.glob("*.amr")) == []
    assert video_generation._should_cleanup_metahuman_task_audio(wav_path, user_id) is True
