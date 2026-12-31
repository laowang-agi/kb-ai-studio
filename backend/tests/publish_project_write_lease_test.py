from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.schemas.publish_schemas import ProjectDesktopPublishResultRequest, ProjectPublishTaskRequest


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def _publish_payload(**updates):
    values = {
        "title": "test title",
        "account_ids": ["account-1"],
        "selected_platforms": ["douyin"],
    }
    values.update(updates)
    return values


@pytest.fixture()
def publish_router(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    import app.core.local_db as local_db

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    module = importlib.import_module("app.api.routers.publish")
    yield module
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _install_lease_spies(monkeypatch, publish_router, events: list[str]) -> None:
    monkeypatch.setattr(publish_router, "get_current_user_id", lambda _request: "user-1")
    monkeypatch.setattr(
        publish_router,
        "require_project_mutable",
        lambda project_name, user_id: events.append(f"guard:{user_id}:{project_name}"),
    )
    monkeypatch.setattr(
        publish_router,
        "acquire_project_write_lease",
        lambda project_name, user_id, *, owner_id: events.append(f"acquire:{owner_id}") or "lease-1",
    )
    monkeypatch.setattr(
        publish_router,
        "release_project_write_lease",
        lambda lease_id: events.append(f"release:{lease_id}"),
    )


def test_custom_video_upload_holds_lease_for_project_mutations(monkeypatch, tmp_path: Path, publish_router) -> None:
    events: list[str] = []
    _install_lease_spies(monkeypatch, publish_router, events)
    monkeypatch.setattr(publish_router, "ensure_content_length_within", lambda *_args, **_kwargs: None)

    class FakeProjectService:
        def get_output_dir(self, *_args):
            events.append("output-dir")
            return tmp_path

        def update_step(self, *_args):
            events.append("update-step")

    class FakeSafetyService:
        def assert_video_allowed(self, *_args, **_kwargs):
            events.append("content-safety")

    async def immediate_threadpool(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(publish_router, "project_service", FakeProjectService())
    monkeypatch.setattr(publish_router, "run_in_threadpool", immediate_threadpool)
    monkeypatch.setattr(
        publish_router,
        "copy_upload_to_path",
        lambda *_args, **_kwargs: events.append("copy-upload") or 12,
    )
    monkeypatch.setattr(publish_router, "get_content_safety_service", lambda: FakeSafetyService())
    monkeypatch.setattr(
        publish_router,
        "_save_project_custom_video_from_path",
        lambda *_args, **_kwargs: events.append("save-canonical") or str(tmp_path / "publish.mp4"),
    )

    result = asyncio.run(
        publish_router.upload_project_custom_video(
            "project-1",
            _request(),
            SimpleNamespace(filename="input.mp4"),
        )
    )

    assert result.success is True
    assert events.index("acquire:http:publish:custom-video") < events.index("output-dir")
    assert events.index("acquire:http:publish:custom-video") < events.index("save-canonical")
    assert events[-1] == "release:lease-1"


def test_desktop_prepare_holds_lease_until_state_is_persisted(monkeypatch, publish_router) -> None:
    events: list[str] = []
    _install_lease_spies(monkeypatch, publish_router, events)

    class FakeProjectService:
        def update_step(self, *_args):
            events.append("update-step")

    monkeypatch.setattr(publish_router, "project_service", FakeProjectService())
    monkeypatch.setattr(
        publish_router,
        "_resolve_project_publish_video",
        lambda *_args, **_kwargs: events.append("resolve-video")
        or {"video_path": "C:/project/video.mp4", "video_label": "video"},
    )
    monkeypatch.setattr(
        publish_router,
        "_resolve_project_publish_cover",
        lambda *_args, **_kwargs: events.append("resolve-cover") or "C:/project/cover.jpg",
    )

    result = asyncio.run(
        publish_router.prepare_project_desktop_publish(
            "project-1",
            ProjectPublishTaskRequest(**_publish_payload()),
            _request(),
        )
    )

    assert result.project_name == "project-1"
    assert events.index("acquire:http:publish:desktop-prepare") < events.index("resolve-video")
    assert events.index("update-step") < events.index("release:lease-1")
    assert events[-1] == "release:lease-1"


def test_desktop_result_releases_lease_when_failure_is_persisted(monkeypatch, publish_router) -> None:
    events: list[str] = []
    _install_lease_spies(monkeypatch, publish_router, events)
    monkeypatch.setattr(
        publish_router,
        "_fail_project_publish_state",
        lambda *_args, **_kwargs: events.append("persist-failure"),
    )

    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            publish_router.complete_project_desktop_publish(
                "project-1",
                ProjectDesktopPublishResultRequest(**_publish_payload(error="desktop failed")),
                _request(),
            )
        )

    assert caught.value.status_code == 400
    assert events.index("acquire:http:publish:desktop-result") < events.index("persist-failure")
    assert events[-1] == "release:lease-1"


def test_publish_write_lease_conflict_preserves_http_409(monkeypatch, publish_router) -> None:
    monkeypatch.setattr(publish_router, "get_current_user_id", lambda _request: "user-1")
    monkeypatch.setattr(publish_router, "require_project_mutable", lambda *_args: None)

    def reject_lease(*_args, **_kwargs):
        raise HTTPException(status_code=409, detail={"code": "project_write_busy"})

    monkeypatch.setattr(publish_router, "acquire_project_write_lease", reject_lease)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            publish_router.prepare_project_desktop_publish(
                "project-1",
                ProjectPublishTaskRequest(**_publish_payload()),
                _request(),
            )
        )

    assert caught.value.status_code == 409
    assert caught.value.detail == {"code": "project_write_busy"}
