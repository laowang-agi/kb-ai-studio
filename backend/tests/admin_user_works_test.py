from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.core.local_db as local_db
from app.api.routers import admin_user_works as admin_user_works_router
from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.services.admin_user_works_service import AdminUserWorksService
from app.services.project_service import ProjectService


class _FakeProjectService:
    def __init__(self, summaries: dict[str, list[dict]] | None = None) -> None:
        self.summaries = summaries or {}
        self.summary_calls: list[tuple[str, bool]] = []
        self.cover_paths: dict[str, str] = {}
        self.video_paths: dict[str, str] = {}

    def list_projects_summary(self, user_id: str, *, refresh_final_video_meta: bool = True):
        self.summary_calls.append((user_id, refresh_final_video_meta))
        return list(self.summaries.get(user_id, []))

    @staticmethod
    def _display_project_name(stored_name: str, _user_id: str) -> str:
        return stored_name

    def _project_dir(self, project_name: str, user_id: str) -> Path:
        root = get_data_dir() / "projects"
        if user_id == "default_user":
            return root / project_name
        return root / "_users" / user_id / project_name

    def resolve_cover_path(self, project_name: str, _user_id: str) -> str:
        return self.cover_paths.get(project_name, "")

    def resolve_final_video_path(self, project_name: str, _user_id: str) -> str:
        return self.video_paths.get(project_name, "")


@pytest.fixture()
def admin_works_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    init_local_db()

    fake_projects = _FakeProjectService()
    service = AdminUserWorksService(project_service=fake_projects)
    monkeypatch.setattr(admin_user_works_router, "admin_user_works_service", service)

    app = FastAPI()

    @app.middleware("http")
    async def inject_user(request: Request, call_next):
        role = str(request.headers.get("x-test-role") or "")
        if role:
            request.state.current_user = {
                "id": f"{role}-operator",
                "username": f"{role}-operator",
                "role": role,
                "legal_acceptance_required": False,
            }
        return await call_next(request)

    app.include_router(admin_user_works_router.router)
    with TestClient(app) as client:
        yield client, service, fake_projects

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _admin_headers() -> dict[str, str]:
    return {"x-test-role": "admin"}


def _seed_user(user_id: str, username: str, *, role: str = "user", status: str = "active") -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_users (
                id, username, password_hash, role, status,
                activated_at, created_at, updated_at, last_login_at
            ) VALUES (?, ?, 'hash', ?, ?, '', '2026-08-01 10:00:00', '2026-08-01 10:00:00', '')
            """,
            (user_id, username, role, status),
        )


def _seed_project(
    project_id: str,
    user_id: str,
    name: str,
    project_dir: Path,
    *,
    status: str = "active",
) -> None:
    project_dir.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                id, user_id, name, status, description, project_dir,
                created_at, updated_at, last_opened_at
            ) VALUES (?, ?, ?, ?, '', ?, '2026-08-02 10:00:00', '2026-08-02 11:00:00', '')
            """,
            (project_id, user_id, name, status, str(project_dir)),
        )


def _summary(
    project_id: str,
    name: str,
    status_label: str,
    *,
    title: str = "",
    has_cover: bool = False,
    has_video: bool = False,
) -> dict:
    return {
        "project_id": project_id,
        "project_name": name,
        "created_at": "2026-08-02 10:00:00",
        "updated_at": "2026-08-02 11:00:00",
        "completed_steps": 8 if status_label == "已发布" else 3,
        "total_steps": 8,
        "status_label": status_label,
        "current_step": 8 if status_label == "已发布" else 4,
        "step_statuses": {"step1_copywriting": True},
        "has_cover": has_cover,
        "has_final_video": has_video,
        "final_video_duration_seconds": 62.5 if has_video else None,
        "publish_title": title,
        "publish_tags": ["知识", "口播"],
        "project_status": "active",
        "batch_running": False,
        # These internal fields must never survive the admin response model.
        "publish_results": {"douyin": {"message": "C:/secret/api-key.txt"}},
        "batch_context": {"item": {"error_summary": "/opt/kb-ai/private"}},
        "project_dir": "C:/private/project",
        "steps": {"step8_publish": {"api_key": "secret"}},
    }


def test_admin_routes_require_an_authenticated_admin(admin_works_env) -> None:
    client, _service, _projects = admin_works_env

    assert client.get("/api/admin/user-works/users").status_code == 401
    assert client.get(
        "/api/admin/user-works/users", headers={"x-test-role": "user"}
    ).status_code == 403
    assert client.get(
        "/api/admin/user-works?user_id=user-a", headers={"x-test-role": "user"}
    ).status_code == 403
    assert client.get(
        "/api/admin/user-works/users?page=1000001", headers=_admin_headers()
    ).status_code == 422


def test_user_picker_is_server_paginated_searchable_and_includes_legacy_projects(admin_works_env) -> None:
    client, _service, _projects = admin_works_env
    _seed_user("user-a", "Alice")
    _seed_user("user-b", "Bob")
    root = get_data_dir() / "projects"
    _seed_project("project-a-1", "user-a", "alpha", root / "_users" / "user-a" / "alpha")
    _seed_project("project-a-2", "user-a", "beta", root / "_users" / "user-a" / "beta")
    _seed_project("project-b-deleted", "user-b", "gone", root / "_users" / "user-b" / "gone", status="deleted")
    _seed_project("legacy-project", "default_user", "legacy", root / "legacy")

    first_page = client.get(
        "/api/admin/user-works/users?page=1&page_size=2",
        headers=_admin_headers(),
    )
    assert first_page.status_code == 200
    assert first_page.headers["cache-control"] == "private, no-store"
    assert first_page.headers["vary"] == "Authorization, Cookie"
    payload = first_page.json()
    assert payload["total"] == 3
    assert payload["total_pages"] == 2
    assert payload["items"][0]["id"] == "user-a"
    assert payload["items"][0]["work_count"] == 2

    legacy = client.get(
        "/api/admin/user-works/users?q=%E6%9C%AC%E5%9C%B0%E5%8E%86%E5%8F%B2",
        headers=_admin_headers(),
    ).json()
    assert legacy["total"] == 1
    assert legacy["items"] == [
        {
            "id": "default_user",
            "username": "本地历史数据",
            "role": "user",
            "status": "active",
            "created_at": "",
            "last_login_at": "",
            "work_count": 1,
            "is_legacy": True,
        }
    ]

    # LIKE wildcards are escaped and are not treated as an all-users query.
    wildcard = client.get(
        "/api/admin/user-works/users?q=%25", headers=_admin_headers()
    ).json()
    assert wildcard["total"] == 0


def test_user_picker_can_reach_users_beyond_the_legacy_200_row_limit(admin_works_env) -> None:
    client, _service, _projects = admin_works_env
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO auth_users (
                id, username, password_hash, role, status,
                activated_at, created_at, updated_at, last_login_at
            ) VALUES (?, ?, 'hash', 'user', 'active', '', ?, ?, '')
            """,
            [
                (
                    f"user-{index:03d}",
                    f"member-{index:03d}",
                    f"2026-08-01 10:{index % 60:02d}:00",
                    f"2026-08-01 10:{index % 60:02d}:00",
                )
                for index in range(205)
            ],
        )

    response = client.get(
        "/api/admin/user-works/users?page=11&page_size=20",
        headers=_admin_headers(),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 205
    assert payload["total_pages"] == 11
    assert len(payload["items"]) == 5


def test_admin_can_filter_search_and_page_only_the_selected_users_safe_works(admin_works_env) -> None:
    client, _service, projects = admin_works_env
    _seed_user("user-a", "Alice")
    _seed_user("user-b", "Bob")
    projects.summaries = {
        "user-a": [
            _summary("p-a-1", "已发布项目", "已发布", title="专业知识", has_cover=True, has_video=True),
            _summary("p-a-2", "制作中项目", "制作中", title="日常分享"),
            _summary("p-a-3", "另一个项目", "待发布", title="专业复盘"),
        ],
        "user-b": [_summary("p-b-1", "Bob 的私有项目", "已发布")],
    }

    response = client.get(
        "/api/admin/user-works",
        params={
            "user_id": "user-a",
            "status": "unpublished",
            "search": "专业",
            "page": 1,
            "page_size": 1,
        },
        headers=_admin_headers(),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["user"]["id"] == "user-a"
    assert payload["counts"] == {"all": 2, "published": 1, "unpublished": 1}
    assert payload["total"] == 1
    assert [item["project_id"] for item in payload["items"]] == ["p-a-3"]
    assert projects.summary_calls == [("user-a", False)]
    serialized = response.text
    assert "Bob 的私有项目" not in serialized
    assert "C:/private" not in serialized
    assert "/opt/kb-ai" not in serialized
    assert "api_key" not in serialized
    assert "publish_results" not in serialized
    assert "batch_context" not in serialized

    published = client.get(
        "/api/admin/user-works",
        params={"user_id": "user-a", "status": "published"},
        headers=_admin_headers(),
    ).json()
    item = published["items"][0]
    assert item["cover_thumbnail_url"] == "/api/admin/user-works/media/p-a-1/cover-thumbnail"
    assert item["final_video_url"] == "/api/admin/user-works/media/p-a-1/final-video"


def test_unknown_user_returns_404_instead_of_falling_back_to_default_user(admin_works_env) -> None:
    client, _service, projects = admin_works_env
    projects.summaries["default_user"] = [_summary("legacy", "legacy", "已发布")]

    response = client.get(
        "/api/admin/user-works?user_id=missing-user",
        headers=_admin_headers(),
    )
    assert response.status_code == 404
    assert projects.summary_calls == []


def test_admin_media_is_streamed_with_private_headers_and_strict_project_containment(admin_works_env) -> None:
    client, _service, projects = admin_works_env
    _seed_user("user-a", "Alice")
    root = get_data_dir() / "projects"
    project_dir = root / "_users" / "user-a" / "alpha"
    _seed_project("project-a", "user-a", "alpha", project_dir)
    cover = project_dir / "cover.png"
    video = project_dir / "final.mp4"
    cover.write_bytes(b"safe-cover")
    video.write_bytes(b"safe-video")
    projects.cover_paths["alpha"] = str(cover)
    projects.video_paths["alpha"] = str(video)

    cover_response = client.get(
        "/api/admin/user-works/media/project-a/cover-thumbnail",
        headers=_admin_headers(),
    )
    assert cover_response.status_code == 200
    assert cover_response.content == b"safe-cover"
    assert cover_response.headers["cache-control"] == "private, no-store"
    assert cover_response.headers["vary"] == "Authorization, Cookie"
    assert cover_response.headers["content-disposition"] == "inline"
    assert cover_response.headers["x-content-type-options"] == "nosniff"
    assert cover_response.headers["content-type"].startswith("image/png")

    video_response = client.get(
        "/api/admin/user-works/media/project-a/final-video",
        headers=_admin_headers(),
    )
    assert video_response.status_code == 200
    assert video_response.content == b"safe-video"
    assert video_response.headers["content-type"].startswith("video/mp4")
    assert video_response.headers["accept-ranges"] == "bytes"

    range_response = client.get(
        "/api/admin/user-works/media/project-a/final-video",
        headers={**_admin_headers(), "range": "bytes=0-3"},
    )
    assert range_response.status_code == 206
    assert range_response.content == b"safe"
    assert range_response.headers["content-range"] == "bytes 0-3/10"

    assert client.get(
        "/api/admin/user-works/media/project-a/final-video",
        headers={"x-test-role": "user"},
    ).status_code == 403

    # Even if the legacy resolver returns a real file belonging to another
    # project, the admin route must reject it instead of trusting default-user
    # ownership fallbacks.
    sibling_dir = root / "_users" / "user-a" / "sibling"
    sibling_dir.mkdir(parents=True)
    sibling_video = sibling_dir / "other.mp4"
    sibling_video.write_bytes(b"other-user-work")
    projects.video_paths["alpha"] = str(sibling_video)
    escaped = client.get(
        "/api/admin/user-works/media/project-a/final-video",
        headers=_admin_headers(),
    )
    assert escaped.status_code == 404
    assert str(sibling_video) not in escaped.text


def test_admin_media_rejects_corrupt_project_directory_outside_projects_root(admin_works_env, tmp_path: Path) -> None:
    client, _service, projects = admin_works_env
    _seed_user("user-a", "Alice")
    outside_dir = tmp_path / "outside-project"
    _seed_project("corrupt-project", "user-a", "corrupt", outside_dir)
    outside_video = outside_dir / "private.mp4"
    outside_video.write_bytes(b"private")
    projects.video_paths["corrupt"] = str(outside_video)

    response = client.get(
        "/api/admin/user-works/media/corrupt-project/final-video",
        headers=_admin_headers(),
    )
    assert response.status_code == 404
    assert str(outside_dir) not in response.text


def test_legacy_default_user_media_cannot_escape_its_exact_project_directory(admin_works_env) -> None:
    client, _service, projects = admin_works_env
    root = get_data_dir() / "projects"
    legacy_dir = root / "legacy-alpha"
    _seed_project("legacy-alpha-id", "default_user", "legacy-alpha", legacy_dir)
    other_dir = root / "legacy-beta"
    other_dir.mkdir(parents=True)
    other_video = other_dir / "other.mp4"
    other_video.write_bytes(b"must-not-cross-projects")
    projects.video_paths["legacy-alpha"] = str(other_video)

    response = client.get(
        "/api/admin/user-works/media/legacy-alpha-id/final-video",
        headers=_admin_headers(),
    )
    assert response.status_code == 404
    assert b"must-not-cross-projects" not in response.content
    assert str(other_video) not in response.text


def test_read_only_project_summary_mode_never_probes_or_writes_metadata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    service = ProjectService(projects_dir=tmp_path / "projects")
    state = service._default_state("read-only", "user-a")
    state["project_id"] = "project-read-only"
    state["steps"]["step8_publish"]["final_video_meta"] = {"duration_seconds": 12.5}
    monkeypatch.setattr(service, "list_projects", lambda _user_id: [state])
    monkeypatch.setattr(service, "_resolve_project_cover_path", lambda *_args: "")
    monkeypatch.setattr(service, "_resolve_project_final_video_path", lambda *_args: "cached.mp4")
    monkeypatch.setattr(
        service,
        "_ensure_final_video_meta",
        lambda *_args, **_kwargs: pytest.fail("read-only summary must not probe media"),
    )
    monkeypatch.setattr(
        service,
        "_save_step_meta_cache",
        lambda *_args, **_kwargs: pytest.fail("read-only summary must not write metadata"),
    )

    result = service.list_projects_summary("user-a", refresh_final_video_meta=False)
    assert result[0]["project_id"] == "project-read-only"
    assert result[0]["final_video_duration_seconds"] == 12.5
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
