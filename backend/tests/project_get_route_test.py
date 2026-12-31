from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routers import project as project_router


class _ProjectService:
    def __init__(self):
        self.projects = {
            ("default_user", "existing-project"): {
                "project_name": "existing-project",
                "current_step": 4,
            },
        }

    def get_existing_project(self, name: str, user_id: str):
        return self.projects.get((user_id, name))


def test_project_get_returns_404_instead_of_materializing_deleted_project(monkeypatch):
    service = _ProjectService()
    monkeypatch.setattr(project_router, "get_project_service", lambda: service)

    app = FastAPI()
    app.include_router(project_router.router)

    with TestClient(app) as client:
        missing = client.get("/project/deleted-project")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "项目不存在"}

        existing = client.get("/project/existing-project")
        assert existing.status_code == 200
        assert existing.json() == {
            "project_name": "existing-project",
            "current_step": 4,
        }
