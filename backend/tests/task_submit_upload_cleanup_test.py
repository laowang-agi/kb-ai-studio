import atexit
import asyncio
import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

# Router imports initialize the shared task/database stack.  Give that import a
# disposable store so collecting this test can never read or seed the workspace
# app.db (which may intentionally contain local, uncommitted legal content).
_TEST_STORAGE = tempfile.TemporaryDirectory(
    prefix="kb-task-upload-cleanup-",
    ignore_cleanup_errors=True,
)
_TEST_DATA_DIR = Path(_TEST_STORAGE.name) / "data"
_TEST_DATA_DIR.mkdir(parents=True, exist_ok=True)
_ORIGINAL_STORAGE_ENV = {
    name: os.environ.get(name) for name in ("APP_DATA_DIR", "APP_DB_PATH")
}
os.environ["APP_DATA_DIR"] = str(_TEST_DATA_DIR)
os.environ["APP_DB_PATH"] = str(_TEST_DATA_DIR / "app.db")


def _cleanup_test_storage() -> None:
    _TEST_STORAGE.cleanup()


atexit.register(_cleanup_test_storage)

try:
    from app.api.routers import (  # noqa: E402 - storage env must precede router imports
        bgm,
        emotion_reference,
        extract,
        video_group,
        voice_library,
    )
finally:
    # The isolation is needed only while router module globals are created.
    # Restore the process environment immediately so collecting this module in
    # the full suite cannot redirect unrelated tests to our private database.
    for _name, _original_value in _ORIGINAL_STORAGE_ENV.items():
        if _original_value is None:
            os.environ.pop(_name, None)
        else:
            os.environ[_name] = _original_value


class _RejectingTaskManager:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def submit(self, *_args, **_kwargs):
        raise self.error


@pytest.mark.parametrize(
    ("module", "endpoint_name", "endpoint_kwargs"),
    [
        (bgm, "process_bgm_library_audio", {}),
        (
            voice_library,
            "process_voice_reference_audio",
            {"enhance_audio": True, "recognize_text": True},
        ),
        (
            emotion_reference,
            "process_emotion_reference_audio",
            {"enhance_audio": True},
        ),
    ],
)
def test_uploaded_audio_is_removed_when_task_admission_rejects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module,
    endpoint_name: str,
    endpoint_kwargs: dict,
) -> None:
    uploaded_path = tmp_path / f"{endpoint_name}.mp3"
    uploaded_path.write_bytes(b"new request upload")
    error = HTTPException(status_code=429, detail="queue limit", headers={"Retry-After": "7"})

    async def fake_save_upload(*_args, **_kwargs) -> str:
        return str(uploaded_path)

    monkeypatch.setattr(module, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    if module is bgm:
        monkeypatch.setattr(module, "get_current_user_id", lambda _request: "user-a")
    else:
        monkeypatch.setattr(module, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(module, "save_upload", fake_save_upload)
    monkeypatch.setattr(module, "get_task_manager", lambda: _RejectingTaskManager(error))
    if module is bgm:
        monkeypatch.setattr(module, "_ensure_supported_audio", lambda _filename: None)

    endpoint = getattr(module, endpoint_name)
    with pytest.raises(HTTPException) as raised:
        asyncio.run(
            endpoint(
                SimpleNamespace(),
                SimpleNamespace(filename="request.mp3"),
                **endpoint_kwargs,
            )
        )

    assert raised.value is error
    assert raised.value.headers == {"Retry-After": "7"}
    assert not uploaded_path.exists()


def test_uploaded_audio_is_removed_and_original_runtime_error_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploaded_path = tmp_path / "voice.mp3"
    uploaded_path.write_bytes(b"new request upload")
    error = RuntimeError("database locked")

    async def fake_save_upload(*_args, **_kwargs) -> str:
        return str(uploaded_path)

    monkeypatch.setattr(voice_library, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(voice_library, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(voice_library, "save_upload", fake_save_upload)
    monkeypatch.setattr(voice_library, "get_task_manager", lambda: _RejectingTaskManager(error))

    with pytest.raises(RuntimeError) as raised:
        asyncio.run(
            voice_library.process_voice_reference_audio(
                SimpleNamespace(),
                SimpleNamespace(filename="voice.mp3"),
            )
        )

    assert raised.value is error
    assert not uploaded_path.exists()


def test_cleanup_failure_does_not_mask_the_task_submission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unremovable_path = tmp_path / "not-a-file"
    unremovable_path.mkdir()
    error = HTTPException(status_code=429, detail="queue limit", headers={"Retry-After": "9"})

    async def fake_save_upload(*_args, **_kwargs) -> str:
        return str(unremovable_path)

    monkeypatch.setattr(voice_library, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(voice_library, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(voice_library, "save_upload", fake_save_upload)
    monkeypatch.setattr(voice_library, "get_task_manager", lambda: _RejectingTaskManager(error))

    with pytest.raises(HTTPException) as raised:
        asyncio.run(
            voice_library.process_voice_reference_audio(
                SimpleNamespace(),
                SimpleNamespace(filename="voice.mp3"),
            )
        )

    assert raised.value is error
    assert raised.value.headers == {"Retry-After": "9"}
    assert unremovable_path.is_dir()


class _FormRequest:
    def __init__(self, form_data: dict) -> None:
        self.form_data = form_data

    async def form(self, **_kwargs) -> dict:
        return self.form_data


@pytest.mark.parametrize(
    ("endpoint", "filename"),
    [
        (extract.extract_from_audio, "request.mp3"),
        (extract.extract_from_video, "request.mp4"),
    ],
)
def test_extract_removes_only_the_upload_created_by_this_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    endpoint,
    filename: str,
) -> None:
    uploaded_path = tmp_path / filename
    uploaded_path.write_bytes(b"new request upload")
    upload = UploadFile(BytesIO(b"payload"), filename=filename)
    error = HTTPException(status_code=429, detail="queue limit")

    async def fake_save_upload(*_args, **_kwargs) -> str:
        return str(uploaded_path)

    monkeypatch.setattr(extract, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(extract, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(extract, "save_upload", fake_save_upload)
    monkeypatch.setattr(extract, "get_task_manager", lambda: _RejectingTaskManager(error))
    request = _FormRequest({"file": upload, "project_name": "project-a"})

    with pytest.raises(HTTPException) as raised:
        asyncio.run(endpoint(request))

    assert raised.value is error
    assert not uploaded_path.exists()


def test_extract_does_not_remove_an_existing_server_file_when_submit_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing_path = tmp_path / "existing.mp3"
    existing_path.write_bytes(b"user-owned file")
    error = HTTPException(status_code=429, detail="queue limit")

    monkeypatch.setattr(extract, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(extract, "get_current_user_id", lambda _request: "default_user")
    monkeypatch.setattr(extract, "get_task_manager", lambda: _RejectingTaskManager(error))
    request = _FormRequest({"file_path": str(existing_path), "project_name": "project-a"})

    with pytest.raises(HTTPException) as raised:
        asyncio.run(extract.extract_from_audio(request))

    assert raised.value is error
    assert existing_path.read_bytes() == b"user-owned file"


def test_video_group_stage_is_removed_when_task_admission_rejects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stage_dir = tmp_path / "request-stage"
    cleanup_calls: list[Path] = []
    error = HTTPException(status_code=429, detail="queue limit", headers={"Retry-After": "5"})

    class FakeService:
        def cleanup_stale_upload_stage_dirs(self) -> None:
            return None

        def create_upload_stage_dir(self, _user_id: str) -> Path:
            stage_dir.mkdir()
            return stage_dir

        def cleanup_upload_stage_dir(self, path: Path) -> None:
            cleanup_calls.append(Path(path))
            shutil.rmtree(path, ignore_errors=True)

    def fake_save_upload(upload, target_dir: str) -> str:
        path = Path(target_dir) / str(upload.filename)
        path.write_bytes(b"new request upload")
        return str(path)

    monkeypatch.setattr(video_group, "ensure_content_length_within", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(video_group, "require_sensitive_consent", lambda _request: "user-a")
    monkeypatch.setattr(video_group, "get_video_group_service", lambda: FakeService())
    monkeypatch.setattr(video_group, "_ensure_video", lambda _upload: None)
    monkeypatch.setattr(video_group, "_save_upload_to_temp", fake_save_upload)
    monkeypatch.setattr(video_group, "get_task_manager", lambda: _RejectingTaskManager(error))
    videos = [SimpleNamespace(filename="one.mp4"), SimpleNamespace(filename="two.mp4")]

    with pytest.raises(HTTPException) as raised:
        asyncio.run(video_group.prepare_video_group_task(SimpleNamespace(), videos))

    assert raised.value is error
    assert cleanup_calls == [stage_dir]
    assert not stage_dir.exists()
