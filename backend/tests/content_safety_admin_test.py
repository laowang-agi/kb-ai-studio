from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.core.local_db as local_db
import app.services.content_safety_admin_service as content_safety_admin_service
import app.services.content_safety_service as content_safety_service_module
from app.api.routers import content_safety
from app.content_safety_models import CONTENT_SAFETY_MODEL_SPECS, hub_model_dir
from app.core.local_db import get_connection
from app.services.content_safety_service import (
    CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY,
    CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,
    CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,
    ContentSafetyService,
)
from app.settings import settings


@pytest.fixture()
def content_safety_client(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(settings, "CONTENT_SAFETY_ENABLED", True)
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    content_safety_service_module._content_safety_service = None
    local_db.init_local_db()

    app = FastAPI()

    @app.middleware("http")
    async def inject_test_user(request: Request, call_next):
        role = str(request.headers.get("x-test-role") or "")
        if role:
            request.state.current_user = {
                "id": f"{role}-id",
                "user_id": f"{role}-id",
                "username": f"{role}-operator",
                "role": role,
                "legal_acceptance_required": False,
            }
        return await call_next(request)

    app.include_router(content_safety.router)
    app.include_router(content_safety.admin_router)
    with TestClient(app) as client:
        yield client

    content_safety_service_module._content_safety_service = None
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _admin_headers(**extra: str) -> dict[str, str]:
    return {"x-test-role": "admin", **extra}


def _seed_scan(
    scan_id: str,
    *,
    user_id: str,
    source_type: str,
    source_id: str,
    media_type: str,
    file_path: str,
    status: str,
    created_at: str,
    score: float = 0.01,
    error: str = "",
    details_extra: dict | None = None,
) -> None:
    details = {
        "frames": [
            {
                "frame_index": 0,
                "score": score,
                "label": "high" if status == "blocked" else "low",
                "scores": {"low": 1.0 - score, "high": score},
            }
        ],
        "sample_positions": [12],
    }
    details.update(details_extra or {})
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO content_safety_scans (
                id, user_id, source_type, source_id, media_type, file_path,
                status, model_name, device, threshold, score, label,
                sampled_frames, duration_sec, details_json, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scan_id,
                user_id,
                source_type,
                source_id,
                media_type,
                file_path,
                status,
                "Freepik/nsfw_image_detector",
                "cuda",
                0.024,
                score,
                "high" if status == "blocked" else "low",
                1,
                0.25,
                json.dumps(details),
                error,
                created_at,
            ),
        )


def test_admin_endpoints_require_admin_and_public_config_is_preserved(content_safety_client: TestClient):
    public_response = content_safety_client.get("/api/content-safety/config")
    assert public_response.status_code == 200
    public_config = public_response.json()
    assert public_config["enabled"] is True
    assert public_config["threshold"] == pytest.approx(0.024)
    assert public_config["screening_threshold"] == pytest.approx(0.024)
    assert public_config["final_threshold"] == pytest.approx(0.5)
    assert public_config["confirmation"]["threshold"] == pytest.approx(0.5)
    assert "deployment_default" not in public_config
    assert "override_enabled" not in public_config
    assert "deployment_device_default" not in public_config
    assert "device_override" not in public_config
    assert "runtime_policy_source" not in public_config
    assert "gpu_idle_release_seconds" not in public_config
    assert "resident_devices" not in public_config

    unauthenticated = content_safety_client.get("/api/admin/content-safety/config")
    assert unauthenticated.status_code == 401

    ordinary_user = content_safety_client.get(
        "/api/admin/content-safety/config",
        headers={"x-test-role": "user"},
    )
    assert ordinary_user.status_code == 403

    admin = content_safety_client.get(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
    )
    assert admin.status_code == 200
    assert admin.json()["deployment_default"] is True
    assert admin.json()["override_enabled"] is None


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", "/api/admin/content-safety/config", None),
        ("patch", "/api/admin/content-safety/config", {"enabled": False}),
        (
            "patch",
            "/api/admin/content-safety/runtime-policy",
            {"device": "cpu", "gpu_idle_release_seconds": 120},
        ),
        ("get", "/api/admin/content-safety/stats", None),
        ("get", "/api/admin/content-safety/scans", None),
        ("post", "/api/admin/content-safety/scans/cleanup", {"scope": "all", "dry_run": True}),
        ("get", "/api/admin/content-safety/scans/missing", None),
    ],
)
def test_every_admin_endpoint_enforces_admin_role(
    content_safety_client: TestClient,
    method: str,
    path: str,
    payload: dict | None,
):
    request = getattr(content_safety_client, method)
    kwargs = {"json": payload} if payload is not None else {}
    assert request(path, **kwargs).status_code == 401
    assert request(path, headers={"x-test-role": "user"}, **kwargs).status_code == 403


def test_deployment_default_false_and_both_override_values(content_safety_client: TestClient, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "CONTENT_SAFETY_ENABLED", False)
    hf_home = tmp_path / "hf"
    monkeypatch.setenv("HF_HOME", str(hf_home))
    for spec in CONTENT_SAFETY_MODEL_SPECS:
        snapshot = hub_model_dir(hf_home / "hub", spec.model_id) / "snapshots" / spec.revision
        snapshot.mkdir(parents=True)
        for filename in spec.required_files:
            (snapshot / filename).write_bytes(b"test snapshot file")
    service = ContentSafetyService()

    assert service.enabled is False
    enabled = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": True},
    )
    assert enabled.status_code == 200
    assert enabled.json()["deployment_default"] is False
    assert enabled.json()["override_enabled"] is True
    assert service.enabled is True

    disabled = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": False},
    )
    assert disabled.status_code == 200
    assert disabled.json()["override_enabled"] is False
    assert service.enabled is False

    restored = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": None},
    )
    assert restored.status_code == 200
    assert restored.json()["override_enabled"] is None
    assert restored.json()["enabled"] is False


def test_enabling_content_safety_rejects_incomplete_pinned_models(
    content_safety_client: TestClient, monkeypatch, tmp_path: Path
):
    monkeypatch.setattr(settings, "CONTENT_SAFETY_ENABLED", False)
    hf_home = tmp_path / "hf"
    monkeypatch.setenv("HF_HOME", str(hf_home))
    primary, confirmation = CONTENT_SAFETY_MODEL_SPECS
    for spec in (primary, confirmation):
        snapshot = hub_model_dir(hf_home / "hub", spec.model_id) / "snapshots" / spec.revision
        snapshot.mkdir(parents=True)
        for filename in spec.required_files:
            if spec == primary or filename != "preprocessor_config.json":
                (snapshot / filename).write_bytes(b"test snapshot file")

    rejected = content_safety_client.patch(
        "/api/admin/content-safety/config", headers=_admin_headers(), json={"enabled": True}
    )
    assert rejected.status_code == 400
    assert confirmation.model_id in rejected.json()["detail"]
    assert primary.model_id not in rejected.json()["detail"]
    assert "models/content_safety" in rejected.json()["detail"]
    assert "python backend/scripts/cache_content_safety_models.py" in rejected.json()["detail"]
    config = content_safety_client.get("/api/admin/content-safety/config", headers=_admin_headers()).json()
    assert config["override_enabled"] is None
    assert config["enabled"] is False
    assert config["last_changed_at"] == ""


def test_override_is_immediate_persistent_and_restorable(content_safety_client: TestClient):
    service_created_before_update = ContentSafetyService()
    assert service_created_before_update.enabled is True

    disabled = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(
            **{
                "x-forwarded-for": "203.0.113.8, 10.0.0.1",
                "user-agent": "content-safety-admin-test",
            }
        ),
        json={"enabled": False, "reason": "maintenance verification"},
    )
    assert disabled.status_code == 200
    disabled_config = disabled.json()
    assert disabled_config["enabled"] is False
    assert disabled_config["override_enabled"] is False
    assert disabled_config["effective_source"] == "database_override"
    assert disabled_config["last_changed_by"] == "admin-operator"
    assert disabled_config["last_change_reason"] == "maintenance verification"

    # The pre-existing object and a restart-style new instance both read the DB
    # override rather than retaining an in-memory value.
    assert service_created_before_update.enabled is False
    assert ContentSafetyService().enabled is False

    # Mimic a second process writing the shared app_meta value. The already
    # running service sees it on the very next access.
    with get_connection() as conn:
        conn.execute(
            "UPDATE app_meta SET value = 'true', updated_at = ? WHERE key = ?",
            ("2026-07-14T10:00:00", CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY),
        )
    assert service_created_before_update.enabled is True

    restored = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": None, "reason": "use deployment default"},
    )
    assert restored.status_code == 200
    restored_config = restored.json()
    assert restored_config["enabled"] is True
    assert restored_config["override_enabled"] is None
    assert restored_config["effective_source"] == "deployment_default"
    with get_connection() as conn:
        meta_row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
        ).fetchone()
    assert meta_row is None


def test_switch_audit_is_complete_and_database_enforced_append_only(content_safety_client: TestClient):
    changed = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(
            **{
                "x-forwarded-for": "198.51.100.24",
                "user-agent": "audit-test-agent",
            }
        ),
        json={"enabled": False, "reason": "administrator requested pause"},
    )
    assert changed.status_code == 200

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM content_safety_config_audit").fetchone()
    assert row is not None
    assert row["admin_user_id"] == "admin-id"
    assert row["admin_username"] == "admin-operator"
    assert row["action"] == "set_disabled"
    assert row["previous_override_value"] == ""
    assert row["new_override_value"] == "false"
    assert row["previous_enabled"] == 1
    assert row["new_enabled"] == 0
    assert row["reason"] == "administrator requested pause"
    assert row["ip_address"] == "198.51.100.24"
    assert row["user_agent"] == "audit-test-agent"
    assert row["created_at"]

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with get_connection() as conn:
            conn.execute(
                "UPDATE content_safety_config_audit SET reason = 'tampered' WHERE id = ?",
                (row["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with get_connection() as conn:
            conn.execute("DELETE FROM content_safety_config_audit WHERE id = ?", (row["id"],))


def test_runtime_policy_defaults_override_restore_and_append_only_audit(
    content_safety_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "CONTENT_SAFETY_DEVICE", "cpu")
    monkeypatch.setattr(settings, "CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS", 120)

    initial = content_safety_client.get(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
    )
    assert initial.status_code == 200
    assert initial.json()["deployment_device_default"] == "cpu"
    assert initial.json()["device_override"] is None
    assert initial.json()["effective_device"] == "cpu"
    assert initial.json()["deployment_gpu_idle_release_seconds"] == 120
    assert initial.json()["gpu_idle_release_seconds_override"] is None
    assert initial.json()["gpu_idle_release_seconds"] == 120
    assert initial.json()["runtime_policy_source"] == "deployment_default"
    assert "resident_devices" not in initial.json()
    assert initial.json()["device"] == "cpu"
    assert initial.json()["confirmation"]["device"] == "cpu"

    changed = content_safety_client.patch(
        "/api/admin/content-safety/runtime-policy",
        headers=_admin_headers(
            **{
                "x-forwarded-for": "192.0.2.44, 10.0.0.2",
                "user-agent": "runtime-policy-test",
            }
        ),
        json={
            "device": "cuda",
            "gpu_idle_release_seconds": 45,
            "reason": "temporary acceleration",
        },
    )
    assert changed.status_code == 200
    payload = changed.json()
    assert payload["device_override"] == "cuda"
    assert payload["effective_device"] == "cuda"
    assert payload["gpu_idle_release_seconds_override"] == 45
    assert payload["gpu_idle_release_seconds"] == 45
    assert payload["runtime_policy_source"] == "database_override"
    assert payload["device"] == "cuda"
    assert payload["confirmation"]["device"] == "cuda"
    assert payload["last_change_action"] == "set_runtime_policy"
    assert payload["last_change_reason"] == "temporary acceleration"

    with get_connection() as conn:
        device_row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY,),
        ).fetchone()
        ttl_row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,),
        ).fetchone()
        audit = conn.execute(
            "SELECT * FROM content_safety_runtime_policy_audit"
        ).fetchone()
    assert device_row["value"] == "cuda"
    assert ttl_row["value"] == "45"
    assert audit["admin_user_id"] == "admin-id"
    assert audit["previous_device_override"] == ""
    assert audit["new_device_override"] == "cuda"
    assert audit["previous_effective_device"] == "cpu"
    assert audit["new_effective_device"] == "cuda"
    assert audit["reason"] == "temporary acceleration"
    assert audit["ip_address"] == "192.0.2.44"
    assert audit["user_agent"] == "runtime-policy-test"

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with get_connection() as conn:
            conn.execute(
                "UPDATE content_safety_runtime_policy_audit SET reason = 'tampered' WHERE id = ?",
                (audit["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM content_safety_runtime_policy_audit WHERE id = ?",
                (audit["id"],),
            )

    restored = content_safety_client.patch(
        "/api/admin/content-safety/runtime-policy",
        headers=_admin_headers(),
        json={
            "device": None,
            "gpu_idle_release_seconds": None,
            "reason": "restore deployment policy",
        },
    )
    assert restored.status_code == 200
    restored_payload = restored.json()
    assert restored_payload["device_override"] is None
    assert restored_payload["effective_device"] == "cpu"
    assert restored_payload["gpu_idle_release_seconds_override"] is None
    assert restored_payload["gpu_idle_release_seconds"] == 120
    assert restored_payload["last_change_action"] == "restore_runtime_policy"
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT key FROM app_meta WHERE key IN (?, ?)",
            (
                CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY,
                CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,
            ),
        ).fetchall()
    assert rows == []


class _FakeCuda:
    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.empty_cache_calls = 0
        self.ipc_collect_calls = 0

    def is_available(self) -> bool:
        return self.available

    def empty_cache(self) -> None:
        self.empty_cache_calls += 1

    def ipc_collect(self) -> None:
        self.ipc_collect_calls += 1


class _FakeTorch:
    def __init__(self, *, cuda_available: bool = True) -> None:
        self.cuda = _FakeCuda(available=cuda_available)


class _FakeModel:
    def __init__(self) -> None:
        self.moves: list[str] = []

    def to(self, device: str):
        self.moves.append(device)
        return self


def _install_fake_resident_models(service: ContentSafetyService, *, device: str) -> tuple:
    primary = _FakeModel()
    confirmation = _FakeModel()
    primary_torch = _FakeTorch()
    confirmation_torch = _FakeTorch()
    service._model = primary
    service._transform = object()
    service._torch = primary_torch
    service._device = device
    service._confirmation_model = confirmation
    service._confirmation_processor = object()
    service._confirmation_torch = confirmation_torch
    service._confirmation_device = device
    return primary, confirmation, primary_torch, confirmation_torch


def _write_runtime_policy(*, device: str, ttl: int) -> None:
    now = "2026-07-18T10:00:00"
    with get_connection() as conn:
        for key, value in (
            (CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY, device),
            (CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY, str(ttl)),
        ):
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, value, now),
            )


def test_gpu_policy_falls_back_to_cpu_inside_non_gpu_processes() -> None:
    torch_module = _FakeTorch(cuda_available=False)

    assert (
        ContentSafetyService._resolve_torch_device(
            torch_module,
            "cuda",
            stage_name="content safety",
        )
        == "cpu"
    )
    assert (
        ContentSafetyService._resolve_torch_device(
            torch_module,
            "auto",
            stage_name="content safety",
        )
        == "cpu"
    )


class _FakeGpuSlot:
    def __init__(self, events: list[str], task_kind: str) -> None:
        self.events = events
        self.task_kind = task_kind

    def __enter__(self):
        self.events.append(f"enter:{self.task_kind}")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.events.append(f"exit:{self.task_kind}")


@pytest.mark.parametrize(
    ("device", "cuda_available", "expected_events"),
    [
        ("cuda", True, ["enter:other", "exit:other"]),
        ("auto", True, ["enter:other", "exit:other"]),
        ("cuda", False, []),
        ("cpu", True, []),
    ],
)
def test_content_safety_gpu_inference_uses_shared_gpu_slot(
    content_safety_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    device: str,
    cuda_available: bool,
    expected_events: list[str],
) -> None:
    service = ContentSafetyService()
    service._torch = _FakeTorch(cuda_available=cuda_available)
    events: list[str] = []
    monkeypatch.setattr(
        content_safety_service_module,
        "gpu_task",
        lambda task_kind: _FakeGpuSlot(events, task_kind),
    )
    monkeypatch.setattr(
        service,
        "_predict_images_unlocked",
        lambda frames: {"status": "passed", "frames": len(frames)},
    )
    _write_runtime_policy(device=device, ttl=120)

    result = service._predict_images([object()])

    assert result == {"status": "passed", "frames": 1}
    assert events == expected_events


def test_dual_stage_scan_pins_device_policy_until_next_scan(
    content_safety_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = ContentSafetyService()
    service._torch = _FakeTorch(cuda_available=True)
    observed_policies: list[str] = []
    slot_events: list[str] = []

    monkeypatch.setattr(
        content_safety_service_module,
        "gpu_task",
        lambda task_kind: _FakeGpuSlot(slot_events, task_kind),
    )

    def primary(frames):
        observed_policies.append(service._requested_runtime_device_policy())
        if len(observed_policies) == 1:
            _write_runtime_policy(device="cpu", ttl=120)
        return {
            "frames": [
                {
                    "frame_index": 0,
                    "score": 0.9,
                    "label": "nsfw",
                    "scores": {"nsfw": 0.9, "normal": 0.1},
                }
            ],
            "score_formula": "medium + high",
        }

    def confirmation(frames, candidate_indexes):
        observed_policies.append(service._requested_runtime_device_policy())
        return {
            "frames": [
                {
                    "frame_index": int(candidate_indexes[0]),
                    "score": 0.1,
                    "label": "normal",
                    "scores": {"nsfw": 0.1, "normal": 0.9},
                }
            ],
            "model_name": "confirmation-test",
            "device": service._requested_runtime_device_policy(),
        }

    monkeypatch.setattr(service, "_predict_primary_images", primary)
    monkeypatch.setattr(service, "_predict_confirmation_candidates", confirmation)
    _write_runtime_policy(device="cuda", ttl=120)

    first = service._predict_images([object()])
    second = service._predict_images([object()])

    assert first["status"] == "passed"
    assert second["status"] == "passed"
    assert observed_policies == ["cuda", "cuda", "cpu", "cpu"]
    assert slot_events == ["enter:other", "exit:other"]


def test_loaded_primary_and_confirmation_models_migrate_with_effective_policy(
    content_safety_client: TestClient,
):
    service = ContentSafetyService()
    primary, confirmation, primary_torch, confirmation_torch = (
        _install_fake_resident_models(service, device="cpu")
    )
    _write_runtime_policy(device="cuda", ttl=120)

    service._ensure_model()
    service._ensure_confirmation_model()
    assert service._device == "cuda"
    assert service._confirmation_device == "cuda"
    assert primary.moves == ["cuda"]
    assert confirmation.moves == ["cuda"]

    _write_runtime_policy(device="cpu", ttl=120)
    service._ensure_model()
    service._ensure_confirmation_model()
    assert service._device == "cpu"
    assert service._confirmation_device == "cpu"
    assert primary.moves == ["cuda", "cpu"]
    assert confirmation.moves == ["cuda", "cpu"]
    assert primary_torch.cuda.empty_cache_calls == 1
    assert confirmation_torch.cuda.empty_cache_calls == 1


def test_gpu_release_waits_for_inference_and_moves_both_models(
    content_safety_client: TestClient,
):
    service = ContentSafetyService()
    primary, confirmation, primary_torch, confirmation_torch = (
        _install_fake_resident_models(service, device="cuda")
    )
    started = threading.Event()

    def release() -> None:
        started.set()
        service.request_gpu_release(delay_seconds=0)

    service._inference_lock.acquire()
    thread = threading.Thread(target=release)
    thread.start()
    assert started.wait(1)
    time.sleep(0.05)
    assert thread.is_alive()
    assert service._device == "cuda"
    assert service._confirmation_device == "cuda"
    service._inference_lock.release()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert primary.moves == ["cpu"]
    assert confirmation.moves == ["cpu"]
    assert service.resident_devices() == ["cpu"]
    assert primary_torch.cuda.empty_cache_calls == 1
    assert confirmation_torch.cuda.empty_cache_calls == 1


def test_disabling_content_safety_releases_local_gpu_models_immediately(
    content_safety_client: TestClient,
):
    service = ContentSafetyService()
    primary, confirmation, _, _ = _install_fake_resident_models(
        service,
        device="cuda",
    )
    content_safety_service_module._content_safety_service = service

    response = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": False, "reason": "release GPU now"},
    )

    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert primary.moves == ["cpu"]
    assert confirmation.moves == ["cpu"]
    assert service.resident_devices() == ["cpu"]


def test_stale_timer_generation_cannot_release_new_inference_models(
    content_safety_client: TestClient,
):
    service = ContentSafetyService()
    primary, confirmation, _, _ = _install_fake_resident_models(
        service,
        device="cuda",
    )
    service._runtime_generation = 4
    service._begin_inference()

    service._runtime_timer_fired(4)

    assert service._runtime_generation == 5
    assert service._device == "cuda"
    assert service._confirmation_device == "cuda"
    assert primary.moves == []
    assert confirmation.moves == []


def test_zero_ttl_keeps_gpu_resident_but_rearms_policy_poll(
    content_safety_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    service = ContentSafetyService()
    primary, confirmation, _, _ = _install_fake_resident_models(
        service,
        device="cuda",
    )
    _write_runtime_policy(device="cuda", ttl=0)
    service._runtime_generation = 9
    service._last_inference_finished_monotonic = time.monotonic() - 500
    rearmed: list[dict] = []
    monkeypatch.setattr(
        service,
        "_arm_runtime_timer_locked",
        lambda **kwargs: rearmed.append(kwargs),
    )

    service._runtime_timer_fired(9)

    assert service._device == "cuda"
    assert service._confirmation_device == "cuda"
    assert primary.moves == []
    assert confirmation.moves == []
    assert rearmed and rearmed[0]["generation"] == 9
    assert rearmed[0]["delay_seconds"] == pytest.approx(5.0)


def test_stats_scan_filters_and_detail_hide_server_path(content_safety_client: TestClient):
    blocked_path = "/opt/kb-ai/data/uploads/private/blocked-cover.png"
    _seed_scan(
        "scan-passed",
        user_id="user-a",
        source_type="digital_human_upload",
        source_id="avatar-1",
        media_type="video",
        file_path="/opt/kb-ai/data/uploads/allowed.mp4",
        status="passed",
        created_at="2026-07-13T09:00:00",
    )
    _seed_scan(
        "scan-blocked",
        user_id="user-b",
        source_type="cover_custom_upload",
        source_id="project-109",
        media_type="image",
        file_path=blocked_path,
        status="blocked",
        score=0.82,
        error=f"rejected input {blocked_path}; related /app/private/other.png and C:\\private\\other.txt",
        details_extra={
            "file_path": "/app/private/model.bin",
            "debug": {"cache_dir": r"C:\private\cache"},
            "url": "file:///app/private/result.json",
        },
        created_at="2026-07-14T10:30:00",
    )
    _seed_scan(
        "scan-error",
        user_id="user-b",
        source_type="publish_video",
        source_id="work-2",
        media_type="video",
        file_path=r"C:\\private\\broken.mp4",
        status="error",
        error="model unavailable",
        created_at="2026-07-15T11:00:00",
    )

    stats = content_safety_client.get(
        "/api/admin/content-safety/stats?date_from=2026-07-14&date_to=2026-07-14",
        headers=_admin_headers(),
    )
    assert stats.status_code == 200
    assert stats.json()["total"] == 1
    assert stats.json()["blocked"] == 1
    assert stats.json()["blocked_rate"] == 1.0

    filtered = content_safety_client.get(
        "/api/admin/content-safety/scans",
        params={
            "status": "blocked",
            "source": "cover_custom_upload",
            "media": "image",
            "user": "user-b",
            "q": "project-109",
            "date_from": "2026-07-14",
            "date_to": "2026-07-14",
        },
        headers=_admin_headers(),
    )
    assert filtered.status_code == 200
    body = filtered.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "scan-blocked"
    assert body["items"][0]["file_name"] == "blocked-cover.png"
    assert "file_path" not in body["items"][0]
    assert blocked_path not in json.dumps(body, ensure_ascii=False)
    assert "/app/private" not in json.dumps(body, ensure_ascii=False)
    assert "C:\\private" not in json.dumps(body, ensure_ascii=False)

    detail = content_safety_client.get(
        "/api/admin/content-safety/scans/scan-blocked",
        headers=_admin_headers(),
    )
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["file_name"] == "blocked-cover.png"
    assert detail_body["frame_probabilities"][0]["scores"]["high"] == pytest.approx(0.82)
    assert "file_path" not in detail_body
    assert blocked_path not in json.dumps(detail_body, ensure_ascii=False)
    assert "debug" not in detail_body["details"]
    assert "url" not in detail_body["details"]
    assert "/app/private" not in json.dumps(detail_body, ensure_ascii=False)
    assert "C:\\private" not in json.dumps(detail_body, ensure_ascii=False)

    missing = content_safety_client.get(
        "/api/admin/content-safety/scans/does-not-exist",
        headers=_admin_headers(),
    )
    assert missing.status_code == 404


def test_legacy_single_stage_scan_details_remain_readable(content_safety_client: TestClient):
    _seed_scan(
        "scan-legacy-detail",
        user_id="legacy-user",
        source_type="pip_upload",
        source_id="legacy-project",
        media_type="video",
        file_path="/srv/legacy.mp4",
        status="passed",
        score=0.012,
        details_extra={
            "frame_count": 100,
            "fps": 25.0,
            "duration": 4.0,
            "score_formula": "medium + high",
        },
        created_at="2026-07-14T11:00:00",
    )

    response = content_safety_client.get(
        "/api/admin/content-safety/scans/scan-legacy-detail",
        headers=_admin_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["details"]["frame_count"] == 100
    assert body["details"]["fps"] == 25.0
    assert body["details"]["duration"] == 4.0
    assert body["details"]["score_formula"] == "medium + high"
    assert body["frame_probabilities"] == [
        {
            "frame_index": 0,
            "score": pytest.approx(0.012),
            "label": "low",
            "scores": {"low": pytest.approx(0.988), "high": pytest.approx(0.012)},
        }
    ]
    assert "decision_policy" not in body["details"]
    assert "primary" not in body["details"]
    assert "confirmation" not in body["details"]


def test_dual_confirm_scan_details_are_visible_and_path_sanitized(content_safety_client: TestClient):
    _seed_scan(
        "scan-dual-detail",
        user_id="dual-user",
        source_type="pip_upload",
        source_id="dual-project",
        media_type="video",
        file_path="/srv/dual.mp4",
        status="blocked",
        score=0.91,
        details_extra={
            "status": "blocked",
            "blocked": True,
            "score": 0.91,
            "threshold": 0.5,
            "label": "nsfw",
            "model_name": "Falconsai/nsfw_image_detection",
            "device": "cuda",
            "score_formula": "confirmation nsfw probability",
            "decision_policy": "dual_confirm_v1",
            "decision_reason": "confirmed_unsafe",
            "primary": {
                "model_name": "Freepik/nsfw_image_detector",
                "revision": "15b85477e4fd2000db76ae9aae0f89a72f95e2e3",
                "device": "cuda",
                "threshold": 0.024,
                "score": 0.82,
                "label": "high",
                "score_formula": "medium + high",
                "candidate_frames": [0, True, "1"],
                "cache_path": "/opt/private/freepik/model.safetensors",
            },
            "confirmation": {
                "model_name": "Falconsai/nsfw_image_detection",
                "revision": "04367978d3474804ab1a00a9bd6548b741764069 /opt/private/revision.txt",
                "device": r"cuda C:\private\device.txt",
                "threshold": 0.5,
                "score": 0.91,
                "label": "nsfw",
                "candidate_frames": [0],
                "confirmed_frames": [0],
                "reviewed_frames": 1,
                "duration_sec": 0.125,
                "frames": [
                    {
                        "frame_index": 0,
                        "score": 0.91,
                        "label": "nsfw",
                        "scores": {"normal": 0.09, "nsfw": 0.91},
                        "file_path": "/opt/private/confirmation-frame.png",
                    }
                ],
                "processor_debug": {"cache_dir": r"C:\private\cache"},
            },
            "frames": [
                {
                    "frame_index": 0,
                    "frame_position": 12,
                    "score": 0.82,
                    "label": "high",
                    "scores": {"low": 0.18, "high": 0.82},
                    "primary_candidate": True,
                    "confirmation_score": 0.91,
                    "confirmation_label": "nsfw",
                    "confirmation_scores": {"normal": 0.09, "nsfw": 0.91},
                    "confirmed": True,
                    "debug_path": "/opt/private/merged-frame.png",
                },
                {
                    "frame_index": 1,
                    "score": 0.01,
                    "label": "low",
                    "scores": {"low": 0.99, "high": 0.01},
                    "primary_candidate": False,
                    "confirmation_score": None,
                    "confirmation_label": "",
                    "confirmation_scores": {},
                    "confirmed": False,
                },
            ],
            "private_debug": {"cache_dir": "/opt/private/cache"},
        },
        created_at="2026-07-14T12:00:00",
    )

    response = content_safety_client.get(
        "/api/admin/content-safety/scans/scan-dual-detail",
        headers=_admin_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    details = body["details"]
    assert details["status"] == "blocked"
    assert details["blocked"] is True
    assert details["decision_policy"] == "dual_confirm_v1"
    assert details["decision_reason"] == "confirmed_unsafe"
    assert details["threshold"] == pytest.approx(0.5)
    assert details["primary"] == {
        "threshold": pytest.approx(0.024),
        "score": pytest.approx(0.82),
        "model_name": "Freepik/nsfw_image_detector",
        "revision": "15b85477e4fd2000db76ae9aae0f89a72f95e2e3",
        "device": "cuda",
        "label": "high",
        "score_formula": "medium + high",
        "candidate_frames": [0],
    }
    assert details["confirmation"]["model_name"] == "Falconsai/nsfw_image_detection"
    assert details["confirmation"]["threshold"] == pytest.approx(0.5)
    assert details["confirmation"]["score"] == pytest.approx(0.91)
    assert details["confirmation"]["candidate_frames"] == [0]
    assert details["confirmation"]["confirmed_frames"] == [0]
    assert details["confirmation"]["reviewed_frames"] == 1
    assert details["confirmation"]["duration_sec"] == pytest.approx(0.125)
    assert details["confirmation"]["frames"] == [
        {
            "frame_index": 0,
            "score": pytest.approx(0.91),
            "label": "nsfw",
            "scores": {"normal": pytest.approx(0.09), "nsfw": pytest.approx(0.91)},
        }
    ]
    assert body["frame_probabilities"][0]["primary_candidate"] is True
    assert body["frame_probabilities"][0]["confirmation_score"] == pytest.approx(0.91)
    assert body["frame_probabilities"][0]["confirmation_label"] == "nsfw"
    assert body["frame_probabilities"][0]["confirmation_scores"] == {
        "normal": pytest.approx(0.09),
        "nsfw": pytest.approx(0.91),
    }
    assert body["frame_probabilities"][0]["confirmed"] is True
    assert body["frame_probabilities"][1]["confirmation_score"] is None
    assert body["frame_probabilities"][1]["confirmed"] is False

    serialized = json.dumps(body, ensure_ascii=False)
    assert "/opt/private" not in serialized
    assert r"C:\private" not in serialized
    assert "private" not in serialized.lower()
    assert "cache_path" not in serialized
    assert "processor_debug" not in serialized
    assert "debug_path" not in serialized
    assert "private_debug" not in serialized


def test_dual_confirm_screening_pass_preserves_explicit_no_confirmation(
    content_safety_client: TestClient,
):
    _seed_scan(
        "scan-dual-screening-pass",
        user_id="dual-user",
        source_type="pip_upload",
        source_id="screening-pass-project",
        media_type="image",
        file_path="/srv/screening-pass.png",
        status="passed",
        score=0.01,
        details_extra={
            "status": "passed",
            "blocked": False,
            "decision_policy": "dual_confirm_v1",
            "decision_reason": "screening_below_threshold",
            "primary": {
                "model_name": "Freepik/nsfw_image_detector",
                "device": "cuda",
                "threshold": 0.024,
                "score": 0.01,
                "label": "low",
                "score_formula": "medium + high",
                "candidate_frames": [],
            },
            "confirmation": None,
        },
        created_at="2026-07-14T13:00:00",
    )

    response = content_safety_client.get(
        "/api/admin/content-safety/scans/scan-dual-screening-pass",
        headers=_admin_headers(),
    )
    assert response.status_code == 200
    details = response.json()["details"]
    assert details["decision_policy"] == "dual_confirm_v1"
    assert details["decision_reason"] == "screening_below_threshold"
    assert details["blocked"] is False
    assert details["primary"]["candidate_frames"] == []
    assert "confirmation" in details
    assert details["confirmation"] is None


@pytest.mark.parametrize(
    ("raw", "forbidden_parts", "expected_tail"),
    [
        (
            r"failed at C:\Program Files\Secret Model\weights.bin",
            ("Program Files", "Secret Model"),
            "weights.bin",
        ),
        (
            r"failed at \\server\Private Share\Secret Model\weights.bin",
            ("server", "Private Share", "Secret Model"),
            "weights.bin",
        ),
        (
            "failed at /opt/Model Cache/private/model.bin",
            ("/opt", "Model Cache", "private"),
            "model.bin",
        ),
        (
            r"failed at C:\Vendor, Inc\Secret Model\weights.bin",
            ("Vendor, Inc", "Secret Model"),
            "weights.bin",
        ),
        (
            "failed at /opt/Vendor; Team/Secret/model.bin",
            ("/opt", "Vendor; Team", "Secret"),
            "model.bin",
        ),
    ],
)
def test_path_redaction_hides_directories_with_spaces(
    raw: str,
    forbidden_parts: tuple[str, ...],
    expected_tail: str,
) -> None:
    sanitized = content_safety_admin_service._redact_absolute_paths(raw)
    assert expected_tail in sanitized
    assert all(part not in sanitized for part in forbidden_parts)


def test_sanitizer_drops_malformed_empty_stage_and_frame_objects() -> None:
    sanitized = content_safety_admin_service._sanitize_details(
        {
            "decision_policy": "dual_confirm_v1",
            "primary": {},
            "confirmation": {"threshold": 0.5},
            "frames": [{}, {"frame_index": 0, "score": float("nan")}],
        }
    )

    assert "primary" not in sanitized
    assert "confirmation" not in sanitized
    assert sanitized["frames"] == []


def test_confirmation_error_audit_keeps_primary_candidate_evidence() -> None:
    sanitized = content_safety_admin_service._sanitize_details(
        {
            "status": "error",
            "decision_policy": "dual_confirm_v1",
            "decision_reason": "confirmation_error",
            "score_stage": "screening",
            "failed_stage": "confirmation",
            "screening_threshold": 0.024,
            "final_threshold": 0.5,
            "primary": {
                "model_name": "Freepik/nsfw_image_detector",
                "revision": "15b85477e4fd2000db76ae9aae0f89a72f95e2e3",
                "device": "cuda",
                "threshold": 0.024,
                "score": 0.82,
                "label": "high",
                "score_formula": "medium + high",
                "candidate_frames": [0],
            },
            "confirmation": None,
            "frames": [
                {
                    "frame_index": 0,
                    "score": 0.82,
                    "label": "high",
                    "scores": {"high": 0.82},
                    "primary_candidate": True,
                    "confirmation_score": None,
                    "confirmed": False,
                }
            ],
        }
    )

    assert sanitized["status"] == "error"
    assert sanitized["failed_stage"] == "confirmation"
    assert sanitized["decision_reason"] == "confirmation_error"
    assert sanitized["score_stage"] == "screening"
    assert sanitized["primary"]["candidate_frames"] == [0]
    assert sanitized["frames"][0]["primary_candidate"] is True
    assert sanitized["confirmation"] is None


def test_scan_query_validation(content_safety_client: TestClient):
    headers = _admin_headers()
    assert content_safety_client.get(
        "/api/admin/content-safety/scans?status=unknown",
        headers=headers,
    ).status_code == 422
    assert content_safety_client.get(
        "/api/admin/content-safety/scans?media=audio",
        headers=headers,
    ).status_code == 422
    assert content_safety_client.get(
        "/api/admin/content-safety/scans?date_from=2026-07-15&date_to=2026-07-14",
        headers=headers,
    ).status_code == 422
    assert content_safety_client.get(
        "/api/admin/content-safety/scans?page=0",
        headers=headers,
    ).status_code == 422
    assert content_safety_client.get(
        "/api/admin/content-safety/scans?page_size=201",
        headers=headers,
    ).status_code == 422
    assert content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=headers,
        json={},
    ).status_code == 422


def test_filtered_scan_cleanup_supports_dry_run_and_preserves_config_audit(
    content_safety_client: TestClient,
):
    _seed_scan(
        "scan-delete-target",
        user_id="user-delete",
        source_type="cover_custom_upload",
        source_id="literal%target",
        media_type="image",
        file_path="/srv/delete-target.png",
        status="blocked",
        created_at="2026-07-14T08:00:00",
    )
    _seed_scan(
        "scan-keep-status",
        user_id="user-delete",
        source_type="cover_custom_upload",
        source_id="literal%target",
        media_type="image",
        file_path="/srv/keep-status.png",
        status="passed",
        created_at="2026-07-14T09:00:00",
    )
    _seed_scan(
        "scan-keep-date",
        user_id="user-delete",
        source_type="cover_custom_upload",
        source_id="literal%target",
        media_type="image",
        file_path="/srv/keep-date.png",
        status="blocked",
        created_at="2026-07-15T08:00:00",
    )
    changed = content_safety_client.patch(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
        json={"enabled": False, "reason": "cleanup preservation proof"},
    )
    assert changed.status_code == 200

    cleanup_payload = {
        "scope": "filtered",
        "filters": {
            "status": "blocked",
            "source": "cover_custom_upload",
            "media": "image",
            "user": "user-delete",
            "q": "%",
            "date_from": "2026-07-14",
            "date_to": "2026-07-14",
        },
        "dry_run": True,
    }
    preview = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json=cleanup_payload,
    )
    assert preview.status_code == 200
    assert preview.json() == {
        "scope": "filtered",
        "dry_run": True,
        "matched_count": 1,
        "deleted_count": 0,
    }
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM content_safety_scans").fetchone()[0] == 3
        override_before = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
        ).fetchone()["value"]
        audit_before = dict(conn.execute("SELECT * FROM content_safety_config_audit").fetchone())

    cleanup_payload["dry_run"] = False
    deleted = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json=cleanup_payload,
    )
    assert deleted.status_code == 200
    assert deleted.json() == {
        "scope": "filtered",
        "dry_run": False,
        "matched_count": 1,
        "deleted_count": 1,
    }
    with get_connection() as conn:
        remaining_ids = {
            str(row["id"])
            for row in conn.execute("SELECT id FROM content_safety_scans").fetchall()
        }
        override_after = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
        ).fetchone()["value"]
        audit_rows = conn.execute("SELECT * FROM content_safety_config_audit").fetchall()
    assert remaining_ids == {"scan-keep-status", "scan-keep-date"}
    assert override_after == override_before == "false"
    assert len(audit_rows) == 1
    assert dict(audit_rows[0]) == audit_before
    assert content_safety_client.get(
        "/api/admin/content-safety/config",
        headers=_admin_headers(),
    ).json()["enabled"] is False


def test_all_scan_cleanup_requires_explicit_scope_and_deletes_only_scans(
    content_safety_client: TestClient,
):
    for index in range(2):
        _seed_scan(
            f"scan-all-{index}",
            user_id="user-all",
            source_type="publish_video",
            source_id=f"work-{index}",
            media_type="video",
            file_path=f"/srv/all-{index}.mp4",
            status="passed",
            created_at=f"2026-07-14T0{index + 8}:00:00",
        )

    empty_filtered = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json={"scope": "filtered", "filters": {}, "dry_run": False},
    )
    assert empty_filtered.status_code == 422
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM content_safety_scans").fetchone()[0] == 2

    preview = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json={"scope": "all", "dry_run": True},
    )
    assert preview.status_code == 200
    assert preview.json()["matched_count"] == 2
    assert preview.json()["deleted_count"] == 0

    deleted = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json={"scope": "all", "dry_run": False},
    )
    assert deleted.status_code == 200
    assert deleted.json() == {
        "scope": "all",
        "dry_run": False,
        "matched_count": 2,
        "deleted_count": 2,
    }
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM content_safety_scans").fetchone()[0] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"scope": "filtered", "filters": {"status": "unknown"}},
        {"scope": "filtered", "filters": {"media": "audio"}},
        {
            "scope": "filtered",
            "filters": {"date_from": "2026-07-15", "date_to": "2026-07-14"},
        },
        {"scope": "all", "filters": {"status": "passed"}},
    ],
)
def test_scan_cleanup_validation(content_safety_client: TestClient, payload: dict):
    response = content_safety_client.post(
        "/api/admin/content-safety/scans/cleanup",
        headers=_admin_headers(),
        json={**payload, "dry_run": False},
    )
    assert response.status_code == 422


def test_scan_text_search_treats_sql_wildcards_as_literals(content_safety_client: TestClient):
    _seed_scan(
        "scan-percent",
        user_id="user-percent",
        source_type="cover_custom_upload",
        source_id="literal%marker",
        media_type="image",
        file_path="/srv/literal-percent.png",
        status="passed",
        created_at="2026-07-14T08:00:00",
    )
    _seed_scan(
        "scan-ordinary",
        user_id="user-ordinary",
        source_type="cover_custom_upload",
        source_id="ordinary-marker",
        media_type="image",
        file_path="/srv/ordinary.png",
        status="passed",
        created_at="2026-07-14T09:00:00",
    )
    for scan_id in ("scan-tie-a", "scan-tie-b"):
        _seed_scan(
            scan_id,
            user_id="user-tie",
            source_type="cover_custom_upload",
            source_id="stable-tie",
            media_type="image",
            file_path=f"/srv/{scan_id}.png",
            status="passed",
            created_at="2026-07-14T10:00:00",
        )

    percent = content_safety_client.get(
        "/api/admin/content-safety/scans",
        params={"q": "%"},
        headers=_admin_headers(),
    )
    assert percent.status_code == 200
    assert [item["id"] for item in percent.json()["items"]] == ["scan-percent"]

    injection_like = content_safety_client.get(
        "/api/admin/content-safety/scans",
        params={"q": "%' OR 1=1 --"},
        headers=_admin_headers(),
    )
    assert injection_like.status_code == 200
    assert injection_like.json()["total"] == 0

    stable_order = content_safety_client.get(
        "/api/admin/content-safety/scans",
        params={"q": "stable-tie"},
        headers=_admin_headers(),
    )
    assert stable_order.status_code == 200
    assert [item["id"] for item in stable_order.json()["items"]] == ["scan-tie-b", "scan-tie-a"]
