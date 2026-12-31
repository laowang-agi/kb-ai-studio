from __future__ import annotations

import math
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routers import material as material_router
from app.core import local_db
from app.core.local_db import get_connection
from app.services import material_service as material_service_module
from app.services.material_service import (
    MATERIAL_FFPROBE_TIMEOUT_SECONDS,
    MATERIAL_LIBRARY_MAX_ASSETS,
    MATERIAL_MAX_DURATION_SECONDS,
    MaterialService,
    MaterialUploadConstraintError,
)
from app.services.video_editing_service import VideoEditingService


@pytest.fixture()
def material_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    local_db.init_local_db()

    service = MaterialService(data_dir)
    monkeypatch.setattr(
        service,
        "_get_video_metadata",
        lambda _path: {"duration": 5.0, "width": 720, "height": 1280, "fps": 30.0},
    )

    def generate_thumbnail(_video_path: str, output_path: str) -> bool:
        Path(output_path).write_bytes(b"thumbnail")
        return True

    monkeypatch.setattr(service, "_generate_thumbnail", generate_thumbnail)
    try:
        yield service, tmp_path
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


def _source(root: Path, name: str) -> Path:
    path = root / "uploads" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    return path


def _upload(service: MaterialService, root: Path, library: str, index: int, user_id: str = "user-a"):
    return service.upload_material(
        str(_source(root, f"clip-{user_id}-{library}-{index}.mp4")),
        library,
        user_id,
    )


def _db_count(service: MaterialService, library: str, user_id: str) -> int:
    row = service._get_library_by_name(library, user_id)
    assert row is not None
    with get_connection() as conn:
        return service._count_library_materials(
            conn,
            library_id=str(row["id"]),
            user_id=user_id,
        )


def _asset_directories(service: MaterialService, library: str, user_id: str) -> set[str]:
    library_dir = service._user_materials_dir(user_id) / library
    if not library_dir.exists():
        return set()
    return {item.name for item in library_dir.iterdir() if item.is_dir()}


def test_ffprobe_is_bounded_and_preserves_10_001_duration_precision(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = MaterialService(tmp_path)
    calls: list[tuple[list[str], int]] = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs["timeout"]))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "streams": [
                        {
                            "width": 720,
                            "height": 1280,
                            "duration": "10.001",
                            "avg_frame_rate": "30000/1001",
                        }
                    ],
                    "format": {"duration": "10.000"},
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(material_service_module, "resolve_ffprobe_path", lambda: "ffprobe-test")
    monkeypatch.setattr(material_service_module.subprocess, "run", fake_run)
    monkeypatch.setattr(
        service,
        "_probe_video_metadata_opencv",
        lambda _path: pytest.fail("OpenCV fallback should not run after successful ffprobe"),
    )

    metadata = service._get_video_metadata(str(tmp_path / "precision.mp4"))

    assert metadata["duration"] == pytest.approx(10.001, abs=1e-12)
    assert metadata["fps"] == pytest.approx(30000 / 1001)
    assert calls[0][0][0] == "ffprobe-test"
    assert calls[0][1] == MATERIAL_FFPROBE_TIMEOUT_SECONDS
    with pytest.raises(MaterialUploadConstraintError) as raised:
        service._validated_material_duration(metadata, "precision")
    assert raised.value.code == "material_duration_exceeded"


def test_ffprobe_unavailable_falls_back_to_opencv_metadata(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = MaterialService(tmp_path)
    monkeypatch.setattr(
        material_service_module,
        "resolve_ffprobe_path",
        lambda: (_ for _ in ()).throw(OSError("ffprobe unavailable")),
    )
    monkeypatch.setattr(
        service,
        "_probe_video_metadata_opencv",
        lambda _path: {"duration": 10.0, "width": 720, "height": 1280, "fps": 30.0},
    )

    metadata = service._get_video_metadata(str(tmp_path / "fallback.mp4"))

    assert metadata == {"duration": 10.0, "width": 720, "height": 1280, "fps": 30.0}
    assert service._validated_material_duration(metadata, "fallback") == 10.0


def test_ffprobe_uses_valid_stream_duration_when_format_duration_is_na(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = MaterialService(tmp_path)
    monkeypatch.setattr(material_service_module, "resolve_ffprobe_path", lambda: "ffprobe-test")
    monkeypatch.setattr(
        material_service_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "streams": [
                        {
                            "duration": "10.000",
                            "width": 720,
                            "height": 1280,
                            "avg_frame_rate": "30/1",
                        }
                    ],
                    "format": {"duration": "N/A"},
                }
            ),
            stderr="",
        ),
    )

    metadata = service._get_video_metadata(str(tmp_path / "stream-duration.mp4"))

    assert metadata["duration"] == 10.0
    assert service._validated_material_duration(metadata, "stream-duration") == 10.0


def test_ffprobe_timeout_is_rejected_without_unbounded_opencv_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = MaterialService(tmp_path)

    def timeout_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(material_service_module, "resolve_ffprobe_path", lambda: "ffprobe-test")
    monkeypatch.setattr(material_service_module.subprocess, "run", timeout_run)
    monkeypatch.setattr(
        service,
        "_probe_video_metadata_opencv",
        lambda _path: pytest.fail("timed-out ffprobe must not enter unbounded VideoCapture"),
    )

    metadata = service._get_video_metadata(str(tmp_path / "timeout.mp4"))

    assert metadata["duration"] == 0
    with pytest.raises(MaterialUploadConstraintError) as raised:
        service._validated_material_duration(metadata, "timeout")
    assert raised.value.code == "material_duration_invalid"


def test_smart_edit_candidate_limit_uses_material_library_capacity(tmp_path: Path) -> None:
    class CaptureMaterials:
        requested_limit: int | None = None

        def get_library_list(self, _user_id: str):
            return ["shared-limit"]

        def get_matchable_materials(self, _library_name: str, limit: int, user_id: str):
            del user_id
            self.requested_limit = limit
            return []

    input_video = tmp_path / "input.mp4"
    input_video.write_bytes(b"video")
    service = VideoEditingService(tmp_path)
    capture = CaptureMaterials()
    service.material_service = capture

    result = service.apply_picture_in_picture(
        str(input_video),
        "shared-limit",
        api_key="",
        user_id="user-a",
    )

    assert result["success"] is True
    assert result["pip_status"] == "skipped"
    assert capture.requested_limit == MATERIAL_LIBRARY_MAX_ASSETS == 20


def test_twentieth_upload_is_allowed_and_twenty_first_is_rejected_without_residue(material_service) -> None:
    service, root = material_service
    assert service.create_library("library-a", "user-a")[0]

    for index in range(MATERIAL_LIBRARY_MAX_ASSETS):
        material, _message = _upload(service, root, "library-a", index)
        assert material is not None

    before_dirs = _asset_directories(service, "library-a", "user-a")
    with pytest.raises(MaterialUploadConstraintError) as raised:
        _upload(service, root, "library-a", 21)

    assert raised.value.code == "material_library_limit_exceeded"
    assert raised.value.status_code == 409
    assert raised.value.to_detail()["currentCount"] == 20
    assert _db_count(service, "library-a", "user-a") == 20
    assert _asset_directories(service, "library-a", "user-a") == before_dirs


def test_two_concurrent_uploads_at_nineteen_cannot_exceed_limit(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, root = material_service
    assert service.create_library("race-library", "user-a")[0]
    for index in range(19):
        _upload(service, root, "race-library", index)

    # Force both threads to finish the non-authoritative preflight count while
    # it is still 19. The BEGIN IMMEDIATE count remains the deciding check.
    barrier = threading.Barrier(2)
    seen_threads: set[int] = set()
    seen_lock = threading.Lock()
    original_assert = service._assert_library_capacity

    def synchronized_assert(library_name: str, current_count: int) -> None:
        original_assert(library_name, current_count)
        thread_id = threading.get_ident()
        should_wait = False
        if current_count == 19:
            with seen_lock:
                if thread_id not in seen_threads:
                    seen_threads.add(thread_id)
                    should_wait = True
        if should_wait:
            barrier.wait(timeout=10)

    monkeypatch.setattr(service, "_assert_library_capacity", synchronized_assert)

    def attempt(index: int) -> str:
        try:
            _upload(service, root, "race-library", index)
            return "created"
        except MaterialUploadConstraintError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(attempt, (100, 101)))

    assert sorted(outcomes) == ["created", "material_library_limit_exceeded"]
    assert _db_count(service, "race-library", "user-a") == 20
    assert len(_asset_directories(service, "race-library", "user-a")) == 20


def test_limit_is_isolated_by_user_and_library(material_service) -> None:
    service, root = material_service
    assert service.create_library("full", "user-a")[0]
    assert service.create_library("other", "user-a")[0]
    assert service.create_library("full", "user-b")[0]
    for index in range(20):
        _upload(service, root, "full", index, "user-a")

    with pytest.raises(MaterialUploadConstraintError):
        _upload(service, root, "full", 50, "user-a")
    assert _upload(service, root, "other", 1, "user-a")[0] is not None
    assert _upload(service, root, "full", 1, "user-b")[0] is not None

    assert _db_count(service, "full", "user-a") == 20
    assert _db_count(service, "other", "user-a") == 1
    assert _db_count(service, "full", "user-b") == 1


def test_legacy_library_above_limit_is_preserved_and_only_new_upload_is_blocked(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, root = material_service
    assert service.create_library("legacy-over-limit", "user-a")[0]
    original_assert = service._assert_library_capacity
    monkeypatch.setattr(service, "_assert_library_capacity", lambda _name, _count: None)
    for index in range(21):
        _upload(service, root, "legacy-over-limit", index)
    monkeypatch.setattr(service, "_assert_library_capacity", original_assert)
    before_dirs = _asset_directories(service, "legacy-over-limit", "user-a")

    with pytest.raises(MaterialUploadConstraintError) as raised:
        _upload(service, root, "legacy-over-limit", 99)

    assert raised.value.code == "material_library_limit_exceeded"
    assert raised.value.to_detail()["currentCount"] == 21
    assert _db_count(service, "legacy-over-limit", "user-a") == 21
    assert _asset_directories(service, "legacy-over-limit", "user-a") == before_dirs


def test_exactly_ten_seconds_is_allowed_but_10_001_is_rejected(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, root = material_service
    assert service.create_library("duration", "user-a")[0]
    durations = iter((10.0, 10.001))
    monkeypatch.setattr(
        service,
        "_get_video_metadata",
        lambda _path: {"duration": next(durations), "width": 720, "height": 1280, "fps": 30.0},
    )

    assert _upload(service, root, "duration", 1)[0] is not None
    before_dirs = _asset_directories(service, "duration", "user-a")
    with pytest.raises(MaterialUploadConstraintError) as raised:
        _upload(service, root, "duration", 2)

    assert MATERIAL_MAX_DURATION_SECONDS == 10.0
    assert raised.value.code == "material_duration_exceeded"
    assert raised.value.to_detail()["durationSeconds"] == pytest.approx(10.001)
    assert _db_count(service, "duration", "user-a") == 1
    assert _asset_directories(service, "duration", "user-a") == before_dirs


@pytest.mark.parametrize("invalid_duration", [0, -0.001, None, math.nan, math.inf])
def test_invalid_or_unreadable_duration_is_rejected_without_residue(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
    invalid_duration,
) -> None:
    service, root = material_service
    assert service.create_library("invalid-duration", "user-a")[0]
    monkeypatch.setattr(
        service,
        "_get_video_metadata",
        lambda _path: {"duration": invalid_duration, "width": 0, "height": 0, "fps": 0},
    )

    with pytest.raises(MaterialUploadConstraintError) as raised:
        _upload(service, root, "invalid-duration", 1)

    assert raised.value.code == "material_duration_invalid"
    assert raised.value.status_code == 422
    assert raised.value.to_detail()["durationSeconds"] is None
    assert _db_count(service, "invalid-duration", "user-a") == 0
    assert _asset_directories(service, "invalid-duration", "user-a") == set()


def test_failure_after_copy_rolls_back_database_and_removes_asset_directory(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, root = material_service
    assert service.create_library("cleanup", "user-a")[0]

    def fail_response(_row):
        raise RuntimeError("forced response failure")

    monkeypatch.setattr(service, "_build_material_response", fail_response)
    with pytest.raises(RuntimeError, match="forced response failure"):
        _upload(service, root, "cleanup", 1)

    assert _db_count(service, "cleanup", "user-a") == 0
    assert _asset_directories(service, "cleanup", "user-a") == set()


class _AllowAllSafetyService:
    def __init__(self) -> None:
        self.calls = 0

    def assert_media_allowed(self, *_args, **_kwargs):
        self.calls += 1
        return None


def test_material_api_returns_structured_4xx_and_limit_metadata(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, root = material_service
    assert service.create_library("api-library", "default_user")[0]
    for index in range(20):
        _upload(service, root, "api-library", index, "default_user")

    safety = _AllowAllSafetyService()
    monkeypatch.setattr(material_router, "material_service", service)
    monkeypatch.setattr(material_router, "get_content_safety_service", lambda: safety)
    app = FastAPI()
    app.include_router(material_router.router)

    with TestClient(app) as client:
        listed = client.get("/materials/api-library")
        rejected = client.post(
            "/materials/upload?library_name=api-library",
            files={"file": ("over-limit.mp4", b"video", "video/mp4")},
        )

    assert listed.status_code == 200
    assert listed.json()["limits"] == {
        "currentCount": 20,
        "maxCount": 20,
        "remaining": 0,
        "maxDurationSeconds": 10.0,
        "maxFileBytes": 200 * 1024 * 1024,
    }
    assert rejected.status_code == 409
    assert safety.calls == 0
    assert rejected.json()["detail"] == {
        "code": "material_library_limit_exceeded",
        "message": rejected.json()["detail"]["message"],
        "resource": "pip_material",
        "libraryName": "api-library",
        "maxCount": 20,
        "maxDurationSeconds": 10.0,
        "currentCount": 20,
        "remaining": 0,
        "requested": 1,
    }


def test_material_api_returns_structured_duration_error(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _root = material_service
    assert service.create_library("api-duration", "default_user")[0]
    monkeypatch.setattr(
        service,
        "_get_video_metadata",
        lambda _path: {"duration": 10.001, "width": 720, "height": 1280, "fps": 30.0},
    )
    safety = _AllowAllSafetyService()
    monkeypatch.setattr(material_router, "material_service", service)
    monkeypatch.setattr(material_router, "get_content_safety_service", lambda: safety)
    app = FastAPI()
    app.include_router(material_router.router)

    with TestClient(app) as client:
        response = client.post(
            "/materials/upload?library_name=api-duration",
            files={"file": ("too-long.mp4", b"video", "video/mp4")},
        )

    assert response.status_code == 422
    assert safety.calls == 0
    detail = response.json()["detail"]
    assert detail["code"] == "material_duration_exceeded"
    assert detail["durationSeconds"] == pytest.approx(10.001)
    assert detail["maxDurationSeconds"] == 10.0
    assert _db_count(service, "api-duration", "default_user") == 0
    assert _asset_directories(service, "api-duration", "default_user") == set()


def test_material_api_returns_structured_not_found_and_file_size_errors(
    material_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _root = material_service
    safety = _AllowAllSafetyService()
    monkeypatch.setattr(material_router, "material_service", service)
    monkeypatch.setattr(material_router, "get_content_safety_service", lambda: safety)
    app = FastAPI()
    app.include_router(material_router.router)

    with TestClient(app) as client:
        missing = client.post(
            "/materials/upload?library_name=missing-library",
            files={"file": ("clip.mp4", b"video", "video/mp4")},
        )
        oversized = client.post(
            "/materials/upload?library_name=missing-library",
            files={"file": ("clip.mp4", b"video", "video/mp4")},
            headers={"content-length": str((203 * 1024 * 1024) + 1)},
        )

    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "material_library_not_found"
    assert oversized.status_code == 413
    assert oversized.json()["detail"]["code"] == "material_file_size_exceeded"
    assert oversized.json()["detail"]["maxFileBytes"] == 200 * 1024 * 1024
    assert safety.calls == 0
