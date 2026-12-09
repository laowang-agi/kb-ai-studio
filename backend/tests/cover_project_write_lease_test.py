from __future__ import annotations

import asyncio
import hashlib
import importlib
import sys
from pathlib import Path

import pytest

import app.api.deps as deps
import app.core.local_db as local_db
from app.services.cover_service import CoverService


async def _inline_threadpool(fn, *args, **kwargs):
    return fn(*args, **kwargs)


@pytest.fixture(scope="module")
def cover_router(tmp_path_factory):
    module_root = tmp_path_factory.mktemp("cover-router")
    module_patch = pytest.MonkeyPatch()
    module_patch.setenv("APP_DATA_DIR", str(module_root / "data"))
    module_patch.setenv("APP_DB_PATH", str(module_root / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    deps._project_service = None
    module = sys.modules.get("app.api.routers.cover") or importlib.import_module("app.api.routers.cover")
    yield module
    deps._project_service = None
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    module_patch.undo()


def test_cached_default_cover_remains_readable_without_mutation_guard(cover_router, monkeypatch, tmp_path: Path) -> None:
    cached = tmp_path / "cover.jpg"
    cached.write_bytes(b"cached")
    monkeypatch.setattr(cover_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(cover_router, "run_in_threadpool", _inline_threadpool)
    monkeypatch.setattr(
        CoverService,
        "get_cached_project_default_cover",
        classmethod(lambda _cls, _project, _service, _user: str(cached)),
    )
    monkeypatch.setattr(
        cover_router,
        "require_project_mutable",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("cached read must not check write lock")),
    )
    monkeypatch.setattr(cover_router, "_cover_file_response", lambda _request, path: path)

    result = asyncio.run(cover_router.get_project_default_image("batch-project", object()))

    assert result == str(cached)


def test_default_cover_generation_holds_lease_until_response_is_ready(cover_router, monkeypatch, tmp_path: Path) -> None:
    generated = tmp_path / "generated.jpg"
    generated.write_bytes(b"generated")
    events: list[str] = []
    monkeypatch.setattr(cover_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(cover_router, "run_in_threadpool", _inline_threadpool)
    monkeypatch.setattr(
        CoverService,
        "get_cached_project_default_cover",
        classmethod(lambda _cls, _project, _service, _user: ""),
    )
    monkeypatch.setattr(
        CoverService,
        "ensure_project_default_cover",
        classmethod(lambda _cls, _project, _service, _user: events.append("generate") or str(generated)),
    )
    monkeypatch.setattr(cover_router, "require_project_mutable", lambda *_args: events.append("guard"))
    monkeypatch.setattr(
        cover_router,
        "acquire_project_write_lease",
        lambda *_args, **_kwargs: events.append("acquire") or "lease-1",
    )
    monkeypatch.setattr(
        cover_router,
        "release_project_write_lease",
        lambda lease_id: events.append(f"release:{lease_id}"),
    )
    monkeypatch.setattr(
        cover_router,
        "_cover_file_response",
        lambda _request, path: events.append("response") or path,
    )

    result = asyncio.run(cover_router.get_project_default_image("manual-project", object()))

    assert result == str(generated)
    assert events == ["guard", "acquire", "generate", "response", "release:lease-1"]


def test_extract_cover_acquires_path_lease_before_creating_parent(cover_router, monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    output = tmp_path / "projects" / "future" / "07_cover" / "cover.jpg"
    events: list[str] = []
    monkeypatch.setattr(cover_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(cover_router, "run_in_threadpool", _inline_threadpool)
    monkeypatch.setattr(cover_router, "_resolve_user_read_path", lambda *_args: source)
    monkeypatch.setattr(cover_router, "_resolve_user_write_path", lambda *_args, **_kwargs: output)

    def _acquire(path, *_args, **_kwargs):
        assert path == output
        assert not output.parent.exists()
        events.append("acquire")
        return "lease-path"

    monkeypatch.setattr(cover_router, "acquire_project_path_write_lease", _acquire)
    monkeypatch.setattr(
        CoverService,
        "extract_cover",
        staticmethod(lambda *_args: events.append("render") or (True, str(output), "ok")),
    )
    monkeypatch.setattr(
        cover_router,
        "release_project_write_lease",
        lambda lease_id: events.append(f"release:{lease_id}"),
    )
    payload = type("Payload", (), {"video_path": str(source), "output_path": str(output)})()

    result = asyncio.run(cover_router.extract_cover(payload, object()))

    assert result.cover_path == str(output)
    assert output.parent.is_dir()
    assert events == ["acquire", "render", "release:lease-path"]


def test_cover_task_finalizer_persists_render_layout_without_frontend_polling(
    cover_router,
    monkeypatch,
) -> None:
    updates: list[dict] = []
    expectations: list[dict] = []

    class _ProjectService:
        @staticmethod
        def compare_and_update_step(
            _project_name,
            _step_key,
            *,
            expected_fields,
            updates: dict,
            user_id,
        ):
            assert user_id == "user-a"
            expectations.append(expected_fields)
            updates_copy = dict(updates)
            # Keep the captured payload caller-owned like ProjectService does.
            captured.append(updates_copy)
            return True, {"steps": {"step7_cover": updates_copy}}

    captured = updates
    monkeypatch.setattr(cover_router, "project_service", _ProjectService())
    request_payload = cover_router._build_step8_cover_processing_updates(
        task_id="cover-task-1",
        payload={
            "project_name": "cover-project",
            "user_id": "user-a",
            "title_text": "自动标题",
            "render_title_text": "自动标题",
            "font_size": 73,
            "image_blur_strength": 6,
            "custom_cover_path": "custom-cover.png",
            "custom_cover_asset_version": "sha256-a",
        },
        source_info={"video_path": "source.mp4", "video_label": "字幕成片"},
    )

    assert request_payload["text_layout"]["schema_version"] == 2
    assert request_payload["text_layout"]["layers"][0]["style"]["font_size"] == 73
    assert request_payload["generated_stale"] is True
    assert "generated_video_url" not in request_payload
    assert "project_video_path" not in request_payload
    assert "generated_at" not in request_payload
    assert "render_title_text" not in request_payload
    assert "render_text_layout" not in request_payload
    assert "render_settings" not in request_payload

    cover_router._finalize_step8_cover_state(
        "cover-project",
        request_payload,
        {
            "video_url": "/api/cover/project-video/cover-project/final.mp4",
            "project_video_path": "final.mp4",
            "cover_image_path": "cover.jpg",
            "generated_at": 123456,
        },
        "user-a",
        render_payload={
            "render_title_text": "自动标题",
            "custom_cover_path": "custom-cover.png",
            "custom_cover_asset_version": "sha256-a",
        },
    )

    assert len(updates) == 1
    completed = updates[0]
    assert completed["status"] == "completed"
    assert completed["render_title_text"] == "自动标题"
    assert completed["render_text_layout"] == completed["text_layout"]
    assert completed["render_text_layout"] is not request_payload["text_layout"]
    assert completed["render_settings"]["custom_cover_asset_version"] == "sha256-a"
    assert completed["generated_stale"] is False
    assert expectations == [
        {
            "task_id": "cover-task-1",
            "task_type": "cover_apply",
            "status": "processing",
        }
    ]


def test_cover_task_compare_and_set_rejects_stale_success_and_failure(
    cover_router,
    monkeypatch,
) -> None:
    state = {
        "task_id": "cover-task-new",
        "task_type": "cover_apply",
        "status": "processing",
        "completed": False,
        "marker": "new",
    }

    class _ProjectService:
        @staticmethod
        def compare_and_update_step(
            _project_name,
            _step_key,
            *,
            expected_fields,
            updates,
            user_id,
        ):
            assert user_id == "user-a"
            if not all(state.get(key) == value for key, value in expected_fields.items()):
                return False, {"steps": {"step7_cover": dict(state)}}
            state.update(updates)
            return True, {"steps": {"step7_cover": dict(state)}}

    monkeypatch.setattr(cover_router, "project_service", _ProjectService())
    old_request = cover_router._build_step8_cover_processing_updates(
        task_id="cover-task-old",
        payload={
            "project_name": "cover-project",
            "user_id": "user-a",
            "title_text": "旧标题",
        },
        source_info={"video_path": "old.mp4", "video_label": "旧视频"},
    )
    new_request = cover_router._build_step8_cover_processing_updates(
        task_id="cover-task-new",
        payload={
            "project_name": "cover-project",
            "user_id": "user-a",
            "title_text": "新标题",
        },
        source_info={"video_path": "new.mp4", "video_label": "新视频"},
    )
    old_result = {
        "video_url": "/old.mp4",
        "project_video_path": "old.mp4",
        "cover_image_path": "old.jpg",
        "generated_at": 1,
    }
    new_result = {
        "video_url": "/new.mp4",
        "project_video_path": "new.mp4",
        "cover_image_path": "new.jpg",
        "generated_at": 2,
    }

    assert cover_router._finalize_step8_cover_state(
        "cover-project",
        old_request,
        old_result,
        "user-a",
    ) is False
    assert cover_router._fail_step8_cover_state(
        "cover-project",
        old_request,
        "cover-task-old",
        "old failure",
        "user-a",
    ) is False
    assert state["marker"] == "new"
    assert state["status"] == "processing"

    assert cover_router._finalize_step8_cover_state(
        "cover-project",
        new_request,
        new_result,
        "user-a",
    ) is True
    assert state["status"] == "completed"
    assert state["project_video_path"] == "new.mp4"
    assert cover_router._fail_step8_cover_state(
        "cover-project",
        old_request,
        "cover-task-old",
        "late old failure",
        "user-a",
    ) is False
    assert state["status"] == "completed"
    assert state["project_video_path"] == "new.mp4"


def test_active_cover_failure_preserves_previous_successful_result_metadata(
    cover_router,
    monkeypatch,
) -> None:
    state = {
        "task_id": "cover-task-current",
        "task_type": "cover_apply",
        "status": "processing",
        "completed": False,
        "generated_video_url": "/previous.mp4",
        "project_video_path": "previous.mp4",
        "cover_image_path": "previous.jpg",
        "generated_at": 100,
        "generated_signature": "previous-signature",
        "render_title_text": "上一版标题",
        "render_text_layout": {"previous": "layout"},
        "render_settings": {"template_id": "previous-template"},
        "render_engine": "hyperframes",
    }

    class _ProjectService:
        @staticmethod
        def compare_and_update_step(
            _project_name,
            _step_key,
            *,
            expected_fields,
            updates,
            user_id,
        ):
            assert user_id == "user-a"
            if not all(state.get(key) == value for key, value in expected_fields.items()):
                return False, {"steps": {"step7_cover": dict(state)}}
            state.update(updates)
            return True, {"steps": {"step7_cover": dict(state)}}

    monkeypatch.setattr(cover_router, "project_service", _ProjectService())
    request_payload = cover_router._build_step8_cover_processing_updates(
        task_id="cover-task-current",
        payload={
            "project_name": "cover-project",
            "user_id": "user-a",
            "title_text": "新版标题",
            "render_title_text": "新版标题",
            "template_id": "new-template",
        },
        source_info={"video_path": "new-source.mp4", "video_label": "新视频"},
    )
    request_payload["render_title_text"] = "不得写入旧结果"
    request_payload["render_settings"] = {"template_id": "must-not-overwrite"}

    assert cover_router._fail_step8_cover_state(
        "cover-project",
        request_payload,
        "cover-task-current",
        "render failed",
        "user-a",
    ) is True

    assert state["status"] == "error"
    assert state["generated_stale"] is True
    assert state["generated_video_url"] == "/previous.mp4"
    assert state["project_video_path"] == "previous.mp4"
    assert state["cover_image_path"] == "previous.jpg"
    assert state["generated_signature"] == "previous-signature"
    assert state["render_title_text"] == "上一版标题"
    assert state["render_text_layout"] == {"previous": "layout"}
    assert state["render_settings"] == {"template_id": "previous-template"}


def test_cover_task_canonicalization_prefers_project_binding_override(cover_router) -> None:
    payload = cover_router._canonicalize_cover_task_payload(
        {
            "title_text": "自动标题 A",
            "render_title_text": "自动标题 A",
            "manual_title_text": "旧手动标题",
            "binding_overrides": {"generated_title": "当前手动标题 B"},
        }
    )

    assert payload["title_text"] == "当前手动标题 B"
    assert payload["render_title_text"] == "当前手动标题 B"
    assert payload["manual_title_text"] == "当前手动标题 B"
    assert payload["binding_overrides"] == {"generated_title": "当前手动标题 B"}


def test_project_custom_cover_is_content_addressed_and_keeps_prior_snapshot(tmp_path: Path) -> None:
    class _ProjectService:
        @staticmethod
        def get_output_dir(_project_name, _step_index, _user_id):
            return tmp_path / "07_cover"

        @staticmethod
        def upsert_project_file(*_args, **_kwargs):
            return None

    service = _ProjectService()
    first = CoverService.save_project_custom_cover(
        "project",
        "cover.png",
        b"first-cover",
        service,
        "user-a",
    )
    repeated = CoverService.save_project_custom_cover(
        "project",
        "cover.png",
        b"first-cover",
        service,
        "user-a",
    )
    second = CoverService.save_project_custom_cover(
        "project",
        "cover.png",
        b"second-cover",
        service,
        "user-a",
    )

    assert first == repeated
    assert first != second
    assert hashlib.sha256(b"first-cover").hexdigest()[:20] in Path(first).name
    assert hashlib.sha256(b"second-cover").hexdigest()[:20] in Path(second).name
    assert Path(first).read_bytes() == b"first-cover"
    assert Path(second).read_bytes() == b"second-cover"
    assert CoverService.get_project_custom_cover_path("project", service, "user-a") == second


def test_copy_template_image_creates_project_owned_asset_with_hash(
    cover_router,
    monkeypatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "template.png"
    source.write_bytes(b"template-cover-bytes")
    events: list[str] = []
    saved: dict[str, object] = {}

    class _Templates:
        @staticmethod
        def resolve_template_cover_image_path(template_id, user_id):
            assert (template_id, user_id) == ("template-a", "user-a")
            return source

    monkeypatch.setattr(cover_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(cover_router, "require_project_mutable", lambda *_args: events.append("guard"))
    monkeypatch.setattr(
        cover_router,
        "acquire_project_write_lease",
        lambda *_args, **_kwargs: events.append("acquire") or "lease-copy",
    )
    monkeypatch.setattr(
        cover_router,
        "release_project_write_lease",
        lambda lease_id: events.append(f"release:{lease_id}"),
    )
    monkeypatch.setattr(cover_router, "run_in_threadpool", _inline_threadpool)
    monkeypatch.setattr(cover_router, "get_cover_template_service", lambda: _Templates())

    def _save(_cls, project_name, filename, content, _service, user_id):
        saved.update(
            project_name=project_name,
            filename=filename,
            content=content,
            user_id=user_id,
        )
        target = tmp_path / "project" / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return str(target)

    monkeypatch.setattr(CoverService, "save_project_custom_cover", classmethod(_save))

    result = asyncio.run(
        cover_router.copy_template_image_to_project("project-a", "template-a", object())
    )

    assert result.asset_version == hashlib.sha256(b"template-cover-bytes").hexdigest()
    assert Path(result.path).read_bytes() == b"template-cover-bytes"
    assert saved == {
        "project_name": "project-a",
        "filename": "template.png",
        "content": b"template-cover-bytes",
        "user_id": "user-a",
    }
    assert events == ["guard", "acquire", "release:lease-copy"]


def test_legacy_cover_task_preserves_explicit_zero_shadow_values(
    cover_router,
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr(cover_router, "task_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        cover_router,
        "_resolve_cover_source",
        lambda *_args, **_kwargs: {"video_path": "source.mp4", "video_label": "source"},
    )
    monkeypatch.setattr(
        cover_router,
        "_finalize_step8_cover_state",
        lambda *_args, **_kwargs: None,
    )

    def _apply(_cls, _project_name, _service, **kwargs):
        captured.update(kwargs)
        return {
            "render_engine": "hyperframes",
            "project_video_path": "final.mp4",
            "cover_image_path": "cover.png",
        }

    monkeypatch.setattr(CoverService, "apply_project_cover", classmethod(_apply))

    cover_router._run_apply_cover_task(
        "task-zero",
        {
            "project_name": "project-a",
            "user_id": "user-a",
            "title_text": "legacy title",
            "shadow_alpha": 0,
            "shadow_angle": 0,
        },
    )

    assert captured["shadow_alpha"] == 0
    assert captured["shadow_angle"] == 0


@pytest.mark.parametrize("failure_kind", ["title", "source"])
def test_cover_task_preparation_failure_is_persisted(
    cover_router,
    monkeypatch,
    failure_kind: str,
) -> None:
    failures: list[dict[str, object]] = []
    monkeypatch.setattr(cover_router, "task_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        cover_router,
        "_fail_step8_cover_state",
        lambda project, payload, task_id, error, user_id: failures.append(
            {
                "project": project,
                "payload": payload,
                "task_id": task_id,
                "error": error,
                "user_id": user_id,
            }
        ),
    )
    payload = {
        "project_name": "project-a",
        "user_id": "user-a",
        "title_text": "x" * (501 if failure_kind == "title" else 1),
    }
    if failure_kind == "source":
        monkeypatch.setattr(
            cover_router,
            "_resolve_cover_source",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("source missing")),
        )

    with pytest.raises((ValueError, FileNotFoundError)):
        cover_router._run_apply_cover_task("task-fail", payload)

    assert len(failures) == 1
    assert failures[0]["project"] == "project-a"
    assert failures[0]["task_id"] == "task-fail"
    assert failures[0]["user_id"] == "user-a"
    assert failures[0]["error"]


def test_preview_composition_releases_write_lease_before_html_render(
    cover_router,
    monkeypatch,
    tmp_path: Path,
) -> None:
    generated = tmp_path / "cover_clean_first_frame.jpg"
    generated.write_bytes(b"frame")
    events: list[str] = []
    monkeypatch.setattr(cover_router, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(cover_router, "run_in_threadpool", _inline_threadpool)
    monkeypatch.setattr(
        CoverService,
        "get_cached_project_default_cover",
        classmethod(lambda _cls, _project, _service, _user: ""),
    )
    monkeypatch.setattr(
        CoverService,
        "ensure_project_default_cover",
        classmethod(lambda _cls, _project, _service, _user: events.append("ensure_default") or str(generated)),
    )
    monkeypatch.setattr(cover_router, "require_project_mutable", lambda *_args: events.append("guard"))
    monkeypatch.setattr(
        cover_router,
        "acquire_project_write_lease",
        lambda *_args, **_kwargs: events.append("acquire") or "lease-comp",
    )
    monkeypatch.setattr(
        cover_router,
        "release_project_write_lease",
        lambda lease_id: events.append(f"release:{lease_id}") if lease_id else None,
    )
    monkeypatch.setattr(
        CoverService,
        "build_cover_composition_html",
        staticmethod(
            lambda **_kwargs: events.append("build_html")
            or {"html": "<html/>", "width": 1080, "height": 1920, "composition_template": "classic-title"}
        ),
    )

    from app.api.schemas.cover_schemas import ProjectCoverPreviewRequest

    payload = ProjectCoverPreviewRequest(title_text="测试封面")
    result = asyncio.run(
        cover_router.build_project_cover_preview_composition("manual-project", payload, object())
    )

    assert result["success"] is True
    assert events == ["guard", "acquire", "ensure_default", "release:lease-comp", "build_html"]


def test_task_lease_waits_briefly_for_transient_cover_preview_lease(cover_router) -> None:
    import threading
    import time
    from app.services.project_write_lease_service import (
        acquire_project_write_lease,
        release_project_write_lease,
    )

    del cover_router
    transient_lease = acquire_project_write_lease(
        "user-a",
        "race-project",
        owner_id="http:cover-preview-composition",
    )

    def _release_soon() -> None:
        time.sleep(0.08)
        release_project_write_lease(transient_lease)

    releaser = threading.Thread(target=_release_soon, daemon=True)
    releaser.start()
    task_lease = acquire_project_write_lease(
        "user-a",
        "race-project",
        owner_id="task:cover-apply-1:cpu-0:1",
    )
    try:
        assert task_lease.startswith("pwl-")
    finally:
        release_project_write_lease(task_lease)
        releaser.join(timeout=1.0)

