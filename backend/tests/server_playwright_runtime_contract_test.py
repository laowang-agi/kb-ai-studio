from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_DOCKERFILE = REPO_ROOT / "deploy" / "legacy-compose" / "Dockerfile.server"
SERVER_COMPOSE = REPO_ROOT / "deploy" / "legacy-compose" / "docker-compose.server.yml"
RELEASE_COMPOSE = REPO_ROOT / "deploy" / "legacy-compose" / "docker-compose.release.yml"
REQUIREMENTS_LOCK = REPO_ROOT / "backend" / "requirements.lock.txt"


def test_server_image_installs_locked_playwright_chromium_in_shared_path() -> None:
    requirements = REQUIREMENTS_LOCK.read_text(encoding="utf-8").splitlines()
    dockerfile = SERVER_DOCKERFILE.read_text(encoding="utf-8")

    assert "playwright==1.48.0" in requirements
    assert "PLAYWRIGHT_BROWSERS_PATH=/app/ms-playwright" in dockerfile
    assert "python -m playwright install --with-deps chromium" in dockerfile
    assert 'chmod -R a+rX "${PLAYWRIGHT_BROWSERS_PATH}"' in dockerfile

    dependency_install = dockerfile.index(
        "python -m pip install -r /tmp/requirements.deploy.txt"
    )
    browser_install = dockerfile.index(
        "python -m playwright install --with-deps chromium"
    )
    assert dependency_install < browser_install


def test_application_services_use_an_init_process_in_every_deployment_compose() -> None:
    for compose_path in (SERVER_COMPOSE, RELEASE_COMPOSE):
        compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        shared_service = compose["x-kb-ai-service"]

        assert shared_service["init"] is True, compose_path.name

        application_services = {
            name: service
            for name, service in compose["services"].items()
            if name == "kb-ai" or name.startswith("kb-ai-worker-")
        }
        assert application_services, compose_path.name
        assert all(
            service.get("init") is True for service in application_services.values()
        ), compose_path.name
