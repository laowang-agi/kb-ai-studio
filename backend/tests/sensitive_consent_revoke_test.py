from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import app.core.legal_documents as legal_documents
import app.core.local_db as local_db
from app.api.deps import require_sensitive_consent
from app.api.routers import auth as auth_router
from app.services.auth_service import AuthService
from app.services.legal_consent_service import LegalConsentService
from app.settings import settings


def _agreement_payload(status: dict) -> list[dict[str, str]]:
    return [
        {
            "document_id": item["document_id"],
            "document_key": item["document_key"],
            "version": item["version"],
            "content_sha256": item["content_sha256"],
        }
        for item in status["documents"]
    ]


@pytest.fixture()
def isolated_v2(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_LEGAL_AGREEMENT_VERSION", legal_documents.LEGAL_VERSION_V2)
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")
    monkeypatch.delenv("APP_SENSITIVE_CONSENTS_JSON", raising=False)
    monkeypatch.setattr(settings, "DIGITAL_HUMAN_BASE_PATH", str(data_dir / "digital_humans"))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    return data_dir, AuthService(), LegalConsentService()


def test_builtin_v2_registry_activates_three_legal_documents_and_biometric_consent(isolated_v2):
    _data_dir, _auth_service, legal_service = isolated_v2
    anonymous_status = legal_service.get_status()
    sensitive_status = legal_service.get_sensitive_status("")

    assert anonymous_status["current_version"] == legal_documents.LEGAL_VERSION_V2
    assert [item["document_key"] for item in anonymous_status["documents"]] == [
        "terms",
        "privacy",
        "ai-compliance",
    ]
    assert [item["document_key"] for item in sensitive_status["documents"]] == ["biometric-consent"]
    assert all("【" not in seed.normalized_content_json() for seed in legal_documents.get_legal_document_seeds())
    assert legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION == legal_documents.LEGAL_VERSION_V1


def test_sensitive_revoke_deletes_samples_appends_audit_and_closes_gate(isolated_v2):
    data_dir, auth_service, legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "revoke-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-revoke-user",
    )
    user_id = registration["user"]["id"]
    headers = {"Authorization": f"Bearer {registration['token']}"}

    app = FastAPI()
    app.include_router(auth_router.router)

    @app.post("/api/protected-sensitive")
    def protected_sensitive(request: Request):
        return {"user_id": require_sensitive_consent(request)}

    with TestClient(app) as client:
        status = client.get("/api/auth/sensitive-consents/status", headers=headers)
        assert status.status_code == 200
        descriptor = _agreement_payload(status.json())
        assert client.post("/api/protected-sensitive", headers=headers).status_code == 428

        accepted = client.post(
            "/api/auth/sensitive-consents/accept",
            headers={**headers, "X-Request-Id": "accept-biometric"},
            json={"agreements": descriptor},
        )
        assert accepted.status_code == 200
        assert accepted.json()["documents"][0]["accepted"] is True
        assert client.post("/api/protected-sensitive", headers=headers).status_code == 200

        voice_file = data_dir / "voice_library" / user_id / "audio" / "voice.wav"
        emotion_file = data_dir / "emotion_reference" / user_id / "audio" / "emotion.wav"
        digital_file = data_dir / "digital_humans" / user_id / "digital-1" / "video.mp4"
        digital_temp_file = data_dir / "digital_humans" / "_temp_uploads" / "temp-1" / "video.mp4"
        video_group_file = data_dir / "video_groups" / user_id / "group-1" / "video.mp4"
        video_group_temp_file = (
            data_dir / "video_groups" / "_temp_uploads" / user_id / "temp-group-1" / "video.mp4"
        )
        video_group_stage_file = (
            data_dir
            / "video_groups"
            / "_temp_uploads"
            / "_upload_staging"
            / user_id
            / "stage-1"
            / "video.mp4"
        )
        pending_voice_file = (
            data_dir
            / "uploads"
            / "_users"
            / f"{user_id}-{hashlib.sha1(user_id.encode('utf-8')).hexdigest()[:10]}"
            / "pending.wav"
        )
        bgm_file = data_dir / "bgm_library" / user_id / "keep.mp3"
        sensitive_files = (
            voice_file,
            emotion_file,
            digital_file,
            digital_temp_file,
            video_group_file,
            video_group_temp_file,
            video_group_stage_file,
            pending_voice_file,
        )
        for path in (*sensitive_files, bgm_file):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"sensitive-test-data")

        with local_db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO voice_library_entries (
                    id, user_id, name, reference_text, audio_path, source_audio_filename,
                    supported_engines_json, purification_enabled, recognition_enabled,
                    created_at, updated_at
                ) VALUES (?, ?, ?, '', ?, '', '[]', 1, 1, ?, ?)
                """,
                ("voice-1", user_id, "测试音色", voice_file.relative_to(data_dir).as_posix(), "2026-07-10", "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO emotion_reference_entries (
                    id, user_id, name, description, audio_path, source_audio_filename,
                    purification_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, '', ?, '', 1, ?, ?)
                """,
                ("emotion-1", user_id, "测试情绪", emotion_file.relative_to(data_dir).as_posix(), "2026-07-10", "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO digital_human_entries (
                    id, user_id, name, description, tags_json, status,
                    original_filename, video_path, thumbnail_path, duration,
                    resolution, fps, file_size, created_at, updated_at
                ) VALUES (?, ?, ?, '', '[]', 'ready', '', ?, '', 1, '1x1', 25, 1, ?, ?)
                """,
                ("digital-1", user_id, "测试数字人", f"{user_id}/digital-1/video.mp4", "2026-07-10", "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO digital_human_temp_uploads (
                    temp_id, user_id, original_name, suggested_name, video_path,
                    thumbnail_path, duration, resolution, fps, file_size, created_at
                ) VALUES (?, ?, '', '', ?, '', 1, '1x1', 25, 1, ?)
                """,
                ("temp-1", user_id, "_temp_uploads/temp-1/video.mp4", "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO video_group_entries (
                    id, user_id, name, status, videos_json, total_duration,
                    total_file_size, created_at, updated_at
                ) VALUES (?, ?, ?, 'ready', '[]', 1, 1, ?, ?)
                """,
                ("group-1", user_id, "group-1", "2026-07-10", "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO video_group_temp_uploads (
                    temp_group_id, user_id, videos_json, created_at
                ) VALUES (?, ?, '[]', ?)
                """,
                ("temp-group-1", user_id, "2026-07-10"),
            )
            conn.execute(
                """
                INSERT INTO async_tasks (
                    task_id, user_id, task_type, handler_name, payload_json,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    "pending-sensitive-task",
                    user_id,
                    "voice_library_process_audio",
                    "voice_library_process_audio",
                    json.dumps(
                        {
                            "args": [str(pending_voice_file), "pending.wav"],
                            "kwargs": {"user_id": user_id},
                            "pass_task_id": False,
                        }
                    ),
                    "2026-07-10",
                    "2026-07-10",
                ),
            )
            conn.execute(
                """
                INSERT INTO async_tasks (
                    task_id, user_id, task_type, handler_name, payload_json,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    "pending-bgm-task",
                    user_id,
                    "bgm_library_process_audio",
                    "bgm_library_process_audio",
                    json.dumps(
                        {
                            "args": [str(bgm_file), "keep.mp3"],
                            "kwargs": {"user_id": user_id},
                            "pass_task_id": False,
                        }
                    ),
                    "2026-07-10",
                    "2026-07-10",
                ),
            )

        revoked = client.post(
            "/api/auth/sensitive-consents/revoke",
            headers={**headers, "X-Request-Id": "revoke-biometric"},
            json={"agreements": descriptor},
        )
        assert revoked.status_code == 200
        payload = revoked.json()
        assert payload["documents"][0]["accepted"] is False
        assert payload["deletion_status"] == "completed"
        assert payload["deleted_record_count"] == 6
        assert payload["deleted_file_count"] == 8
        assert client.post("/api/protected-sensitive", headers=headers).status_code == 428

        replayed_revoke = client.post(
            "/api/auth/sensitive-consents/revoke",
            headers={**headers, "X-Request-Id": "revoke-biometric"},
            json={"agreements": descriptor},
        )
        assert replayed_revoke.status_code == 200
        assert replayed_revoke.json()["deletion_audit_id"] == payload["deletion_audit_id"]
        assert replayed_revoke.json()["deleted_record_count"] == 6

        for path in sensitive_files:
            assert not path.exists()
        assert bgm_file.exists()

        with local_db.get_connection() as conn:
            for table_name in (
                "voice_library_entries",
                "emotion_reference_entries",
                "digital_human_entries",
                "digital_human_temp_uploads",
                "video_group_entries",
                "video_group_temp_uploads",
            ):
                assert conn.execute(
                    f"SELECT COUNT(*) FROM {table_name} WHERE user_id = ?",
                    (user_id,),
                ).fetchone()[0] == 0
            pending_task = conn.execute(
                "SELECT status, error FROM async_tasks WHERE task_id = ?",
                ("pending-sensitive-task",),
            ).fetchone()
            assert pending_task["status"] == "cancelled"
            assert pending_task["error"] == "sensitive_consent_revoked"
            assert conn.execute(
                "SELECT status FROM async_tasks WHERE task_id = ?",
                ("pending-bgm-task",),
            ).fetchone()["status"] == "pending"
            audit_rows = conn.execute(
                """
                SELECT event, paths_json, errors_json
                FROM sensitive_data_deletion_audits
                WHERE audit_id = ?
                ORDER BY rowid ASC
                """,
                (payload["deletion_audit_id"],),
            ).fetchall()
            assert [row["event"] for row in audit_rows] == ["started", "completed"]
            assert json.loads(audit_rows[-1]["errors_json"]) == []
            assert json.loads(audit_rows[-1]["paths_json"])
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE sensitive_data_deletion_audits SET event = 'tampered' WHERE audit_id = ?",
                    (payload["deletion_audit_id"],),
                )

        history = legal_service.list_acceptances(user_id, category="sensitive")
        assert [item["scene"] for item in history] == ["sensitive_feature", "revoke"]

        reaccepted = client.post(
            "/api/auth/sensitive-consents/accept",
            headers={**headers, "X-Request-Id": "reaccept-biometric"},
            json={"agreements": descriptor},
        )
        assert reaccepted.status_code == 200
        assert reaccepted.json()["documents"][0]["accepted"] is True
        assert client.post("/api/protected-sensitive", headers=headers).status_code == 200


def test_sensitive_business_routes_gate_before_upload_and_task_side_effects(
    isolated_v2,
    monkeypatch,
):
    data_dir, auth_service, legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "sensitive-route-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-sensitive-route-user",
    )
    user_id = registration["user"]["id"]
    headers = {"Authorization": f"Bearer {registration['token']}"}

    from app.api.routers import (
        bgm,
        digital_human,
        emotion_reference,
        lip_sync,
        video_generation,
        video_group,
        voice_library,
        workflow,
    )

    side_effects: Counter[str] = Counter()

    class RecordingTaskManager:
        def __init__(self):
            self.task_types: list[str] = []

        def submit(self, task_type, *_args, **_kwargs):
            self.task_types.append(str(task_type))
            side_effects[f"task:{task_type}"] += 1
            return f"stub-{task_type}"

    class StubVoiceService:
        @staticmethod
        def list_entries(_user_id):
            return []

        @staticmethod
        def create_entry(**_kwargs):
            side_effects["voice_commit"] += 1
            raise AssertionError("voice commit stub should not run before consent")

        @staticmethod
        def update_entry(**_kwargs):
            side_effects["voice_update"] += 1
            raise AssertionError("voice update stub should not run before consent")

    class StubEmotionService:
        @staticmethod
        def list_entries(_user_id):
            return []

        @staticmethod
        def create_entry(**_kwargs):
            side_effects["emotion_commit"] += 1
            raise AssertionError("emotion commit stub should not run before consent")

        @staticmethod
        def update_entry(**_kwargs):
            side_effects["emotion_update"] += 1
            raise AssertionError("emotion update stub should not run before consent")

    class StubDigitalHumanService:
        @staticmethod
        def list_digital_humans(_user_id):
            return []

        @staticmethod
        def get_digital_human(_digital_human_id, _user_id):
            side_effects["digital_human_lookup"] += 1
            return {"name": "stub digital human"}

        @staticmethod
        def commit_uploads(*_args, **_kwargs):
            side_effects["digital_human_commit"] += 1
            raise AssertionError("digital-human commit stub should not run before consent")

        @staticmethod
        def update_digital_human(*_args, **_kwargs):
            side_effects["digital_human_update"] += 1
            raise AssertionError("digital-human update stub should not run before consent")

    class StubVideoGroupService:
        @staticmethod
        def list_video_groups(_user_id):
            return []

        @staticmethod
        def cleanup_stale_upload_stage_dirs():
            side_effects["video_group_stale_cleanup"] += 1

        @staticmethod
        def create_upload_stage_dir(_user_id):
            side_effects["video_group_create_stage"] += 1
            return data_dir / "stub-video-group-stage"

        @staticmethod
        def cleanup_upload_stage_dir(_stage_dir):
            side_effects["video_group_stage_cleanup"] += 1

        @staticmethod
        def commit_video_group(*_args, **_kwargs):
            side_effects["video_group_commit"] += 1
            raise AssertionError("video-group commit stub should not run before consent")

        @staticmethod
        def create_video_group(*_args, **_kwargs):
            side_effects["video_group_create"] += 1
            raise AssertionError("video-group create stub should not run before consent")

        @staticmethod
        def merge_videos(*_args, **_kwargs):
            side_effects["video_group_merge"] += 1
            raise AssertionError("video-group merge stub should not run before consent")

        @staticmethod
        def update_video_group(*_args, **_kwargs):
            side_effects["video_group_update"] += 1
            raise AssertionError("video-group update stub should not run before consent")

    class StubProjectService:
        @staticmethod
        def update_step(*_args, **_kwargs):
            side_effects["project_update"] += 1

    class StubWorkflowOrchestrator:
        @staticmethod
        def create_run(*_args, **_kwargs):
            side_effects["workflow_create"] += 1
            raise AssertionError("workflow create stub should not run before consent")

    task_manager = RecordingTaskManager()
    digital_human_service = StubDigitalHumanService()
    video_group_service = StubVideoGroupService()

    async def fake_voice_save_upload(*_args, **_kwargs):
        side_effects["voice_upload"] += 1
        return str(data_dir / "stub-voice-upload.wav")

    async def fake_emotion_save_upload(*_args, **_kwargs):
        side_effects["emotion_upload"] += 1
        return str(data_dir / "stub-emotion-upload.wav")

    async def fake_bgm_save_upload(*_args, **_kwargs):
        side_effects["bgm_upload"] += 1
        return str(data_dir / "stub-bgm-upload.mp3")

    def fake_digital_human_upload(*_args, **_kwargs):
        side_effects["digital_human_upload"] += 1
        return str(data_dir / "stub-digital-human-upload.mp4")

    def fake_video_group_upload(*_args, **_kwargs):
        side_effects["video_group_upload"] += 1
        return str(data_dir / "stub-video-group-upload.mp4")

    def fake_driver_cleanup(*_args, **_kwargs):
        side_effects["driver_cleanup"] += 1

    def fake_driver_upload(*_args, **_kwargs):
        side_effects["driver_upload"] += 1
        return {
            "audio_id": "0123456789abcdef",
            "audio_url": "/api/video-generation/driver-audio/0123456789abcdef",
            "filename": "driver.wav",
            "duration": 1.0,
        }

    def fake_lip_sync_runtime_check():
        side_effects["lip_sync_runtime_check"] += 1

    monkeypatch.setattr(voice_library, "voice_library_service", StubVoiceService())
    monkeypatch.setattr(emotion_reference, "emotion_reference_service", StubEmotionService())
    monkeypatch.setattr(voice_library, "save_upload", fake_voice_save_upload)
    monkeypatch.setattr(emotion_reference, "save_upload", fake_emotion_save_upload)
    monkeypatch.setattr(bgm, "save_upload", fake_bgm_save_upload)
    monkeypatch.setattr(voice_library, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(emotion_reference, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(bgm, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(digital_human, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(video_generation, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(video_group, "get_task_manager", lambda: task_manager)
    monkeypatch.setattr(digital_human, "_save_upload_to_temp", fake_digital_human_upload)
    monkeypatch.setattr(video_group, "_save_upload_to_temp", fake_video_group_upload)
    monkeypatch.setattr(digital_human, "get_digital_human_service", lambda: digital_human_service)
    monkeypatch.setattr(video_generation, "get_digital_human_service", lambda: digital_human_service)
    monkeypatch.setattr(video_group, "get_video_group_service", lambda: video_group_service)
    monkeypatch.setattr(video_generation, "project_service", StubProjectService())
    monkeypatch.setattr(video_generation, "_cleanup_expired_metahuman_driver_audio", fake_driver_cleanup)
    monkeypatch.setattr(video_generation, "_save_driver_audio_upload", fake_driver_upload)
    monkeypatch.setattr(workflow, "get_workflow_orchestrator", lambda: StubWorkflowOrchestrator())
    monkeypatch.setattr(lip_sync, "_require_local_direct_lip_runtime", fake_lip_sync_runtime_check)

    app = FastAPI()
    app.include_router(voice_library.router)
    app.include_router(emotion_reference.router)
    app.include_router(digital_human.router)
    app.include_router(video_generation.router)
    app.include_router(video_group.router)
    app.include_router(bgm.router)
    app.include_router(workflow.router)
    app.include_router(lip_sync.router)
    before_files = {
        path.relative_to(data_dir).as_posix()
        for path in data_dir.rglob("*")
        if path.is_file()
    }

    expected_detail = {
        "code": "sensitive_consent_required",
        "message": "请先阅读并单独同意声音与肖像信息处理规则",
        "document_key": "biometric-consent",
        "status_url": "/api/auth/sensitive-consents/status",
    }

    def assert_sensitive_gate(response):
        assert response.status_code == 428
        assert response.json() == {"detail": expected_detail}

    with TestClient(app) as client:
        protected_responses = [
            client.post(
                "/api/voice-library/process-audio",
                headers=headers,
                files={"file": ("voice.wav", b"voice", "audio/wav")},
            ),
            client.post(
                "/api/voice-library",
                headers=headers,
                json={"name": "voice", "referenceText": "text", "tempAudioId": "temp-voice"},
            ),
            client.put(
                "/api/voice-library/voice-1",
                headers=headers,
                json={"name": "voice", "referenceText": "text"},
            ),
            client.post(
                "/api/emotion-reference/process-audio",
                headers=headers,
                files={"file": ("emotion.wav", b"emotion", "audio/wav")},
            ),
            client.post(
                "/api/emotion-reference",
                headers=headers,
                json={"name": "emotion", "description": "desc", "tempAudioId": "temp-emotion"},
            ),
            client.put(
                "/api/emotion-reference/emotion-1",
                headers=headers,
                json={"name": "emotion", "description": "desc"},
            ),
            client.post(
                "/api/digital-humans/prepare-upload-task",
                headers=headers,
                files=[("videos", ("digital.mp4", b"video", "video/mp4"))],
            ),
            client.post(
                "/api/digital-humans/commit-upload",
                headers=headers,
                json={"items": [{"temp_id": "temp-digital", "name": "digital"}]},
            ),
            client.post(
                "/api/digital-humans/upload",
                headers=headers,
                data={"name": "digital"},
                files={"video": ("digital.mp4", b"video", "video/mp4")},
            ),
            client.put(
                "/api/digital-humans/digital-1",
                headers=headers,
                json={"name": "digital", "description": "desc"},
            ),
            client.post(
                "/api/video-generation/generate",
                headers=headers,
                json={
                    "project_id": "project",
                    "audio_path": "audio.wav",
                    "digital_human_id": "digital-1",
                },
            ),
            client.post(
                "/api/video-generation/generate-task",
                headers=headers,
                json={"project_name": "project", "digital_human_id": "digital-1"},
            ),
            client.post(
                "/api/video-generation/driver-audio",
                headers=headers,
                files={"audio_file": ("driver.wav", b"driver", "audio/wav")},
            ),
            client.post(
                "/api/video-generation/generate-upload-task",
                headers=headers,
                data={"digital_human_id": "digital-1"},
                files={"audio_file": ("driver.wav", b"driver", "audio/wav")},
            ),
            client.post(
                "/api/video-groups/prepare-upload-task",
                headers=headers,
                files=[
                    ("videos", ("camera-a.mp4", b"video-a", "video/mp4")),
                    ("videos", ("camera-b.mp4", b"video-b", "video/mp4")),
                ],
            ),
            client.post(
                "/api/video-groups/commit-upload",
                headers=headers,
                json={"temp_group_id": "temp-group", "group_name": "group"},
            ),
            client.post(
                "/api/video-groups/create",
                headers=headers,
                json={"name": "group", "video_paths": ["a.mp4", "b.mp4"]},
            ),
            client.put(
                "/api/video-groups/group",
                headers=headers,
                json={"name": "renamed-group"},
            ),
            client.post(
                "/api/video-groups/merge",
                headers=headers,
                json={"video_group_name": "group", "target_duration": 1.0},
            ),
            client.post(
                "/api/video-groups/multi-camera-lip-sync",
                headers=headers,
                json={"video_group_name": "group", "audio_path": "driver.wav"},
            ),
            client.post(
                "/workflows",
                headers=headers,
                json={
                    "source_project_name": "project",
                    "client_request_id": "mobile-audit-1",
                },
            ),
            client.post(
                "/api/lip-sync/generate",
                headers=headers,
                json={"video_path": "driver.mp4", "audio_path": "driver.wav"},
            ),
        ]
        for response in protected_responses:
            assert_sensitive_gate(response)

        assert side_effects == Counter()
        assert task_manager.task_types == []
        assert {
            path.relative_to(data_dir).as_posix()
            for path in data_dir.rglob("*")
            if path.is_file()
        } == before_files

        for list_path in (
            "/api/voice-library",
            "/api/emotion-reference",
            "/api/digital-humans/list",
            "/api/video-generation/digital-humans",
            "/api/video-groups/list",
        ):
            assert client.get(list_path, headers=headers).status_code == 200

        bgm_response = client.post(
            "/api/bgm-library/process-audio",
            headers=headers,
            files={"file": ("music.mp3", b"music", "audio/mpeg")},
        )
        assert bgm_response.status_code == 202
        assert side_effects["bgm_upload"] == 1
        assert task_manager.task_types == ["bgm_library_process_audio"]

        legal_service.accept_sensitive_documents(
            user_id,
            _agreement_payload(legal_service.get_sensitive_status(user_id)),
            request_id="accept-sensitive-route-user",
        )

        accepted_responses = [
            client.post(
                "/api/voice-library/process-audio",
                headers=headers,
                files={"file": ("voice.wav", b"voice", "audio/wav")},
            ),
            client.post(
                "/api/emotion-reference/process-audio",
                headers=headers,
                files={"file": ("emotion.wav", b"emotion", "audio/wav")},
            ),
            client.post(
                "/api/digital-humans/prepare-upload-task",
                headers=headers,
                files=[("videos", ("digital.mp4", b"video", "video/mp4"))],
            ),
            client.post(
                "/api/video-generation/generate-task",
                headers=headers,
                json={"project_name": "project", "digital_human_id": "digital-1"},
            ),
            client.post(
                "/api/video-generation/driver-audio",
                headers=headers,
                files={"audio_file": ("driver.wav", b"driver", "audio/wav")},
            ),
            client.post(
                "/api/video-groups/prepare-upload-task",
                headers=headers,
                files=[
                    ("videos", ("camera-a.mp4", b"video-a", "video/mp4")),
                    ("videos", ("camera-b.mp4", b"video-b", "video/mp4")),
                ],
            ),
        ]
        assert [response.status_code for response in accepted_responses] == [
            202,
            202,
            202,
            202,
            200,
            202,
        ]

    assert side_effects["voice_upload"] == 1
    assert side_effects["emotion_upload"] == 1
    assert side_effects["digital_human_upload"] == 1
    assert side_effects["digital_human_lookup"] == 1
    assert side_effects["driver_cleanup"] == 1
    assert side_effects["driver_upload"] == 1
    assert side_effects["video_group_stale_cleanup"] == 1
    assert side_effects["video_group_create_stage"] == 1
    assert side_effects["video_group_upload"] == 2
    assert side_effects["project_update"] == 1
    assert task_manager.task_types == [
        "bgm_library_process_audio",
        "voice_library_process_audio",
        "emotion_reference_process_audio",
        "digital_human_prepare",
        "metahuman_generate",
        "video_group_prepare",
    ]


def test_sensitive_tts_routes_gate_before_lookup_upload_task_or_project_side_effects(
    isolated_v2,
    monkeypatch,
):
    data_dir, auth_service, _legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "sensitive-tts-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-sensitive-tts-user",
    )
    headers = {"Authorization": f"Bearer {registration['token']}"}

    from routes import tts

    side_effects: Counter[str] = Counter()

    class StubVoiceLibraryService:
        @staticmethod
        def get_entry(*_args, **_kwargs):
            side_effects["voice_lookup"] += 1
            return {"id": "voice-1", "name": "测试音色"}

        @staticmethod
        def get_audio_path(*_args, **_kwargs):
            side_effects["voice_audio_path"] += 1
            return str(data_dir / "voice.wav")

    class StubEmotionReferenceService:
        @staticmethod
        def get_audio_path(*_args, **_kwargs):
            side_effects["emotion_audio_path"] += 1
            return str(data_dir / "emotion.wav")

    class StubTaskManager:
        @staticmethod
        def submit(*_args, **_kwargs):
            side_effects["task_submit"] += 1
            return "unexpected-task"

    class StubProjectService:
        @staticmethod
        def update_step(*_args, **_kwargs):
            side_effects["project_update"] += 1

    class StubTtsService:
        @staticmethod
        def clone_voice_v2(**_kwargs):
            side_effects["tts_v2"] += 1
            return str(data_dir / "unexpected-v2.wav")

        @staticmethod
        def clone_voice_v3(**_kwargs):
            side_effects["tts_v3"] += 1
            return str(data_dir / "unexpected-v3.wav")

    def record_project_mutable(*_args, **_kwargs):
        side_effects["project_mutable"] += 1

    def record_project_lease(*_args, **_kwargs):
        side_effects["project_lease"] += 1
        return "unexpected-lease"

    def record_upload_dir(*_args, **_kwargs):
        side_effects["upload_dir"] += 1
        return data_dir / "tts_uploads"

    def record_reference_path(*_args, **_kwargs):
        side_effects["reference_path"] += 1
        return str(data_dir / "voice.wav")

    monkeypatch.setattr(tts, "voice_library_service", StubVoiceLibraryService())
    monkeypatch.setattr(tts, "emotion_reference_service", StubEmotionReferenceService())
    monkeypatch.setattr(tts, "get_task_manager", lambda: StubTaskManager())
    monkeypatch.setattr(tts, "project_service", StubProjectService())
    monkeypatch.setattr(tts, "get_tts_service", lambda: StubTtsService())
    monkeypatch.setattr(tts, "require_project_mutable", record_project_mutable)
    monkeypatch.setattr(tts, "acquire_project_write_lease", record_project_lease)
    monkeypatch.setattr(tts, "_tts_upload_dir", record_upload_dir)
    monkeypatch.setattr(tts, "_resolve_tts_reference_path", record_reference_path)

    app = FastAPI()
    app.include_router(tts.router)
    before_files = {
        path.relative_to(data_dir).as_posix()
        for path in data_dir.rglob("*")
        if path.is_file()
    }

    expected_detail = {
        "code": "sensitive_consent_required",
        "message": "请先阅读并单独同意声音与肖像信息处理规则",
        "document_key": "biometric-consent",
        "status_url": "/api/auth/sensitive-consents/status",
    }

    with TestClient(app) as client:
        json_responses = [
            client.post(
                "/api/tts/v2/clone",
                headers=headers,
                json={
                    "ref_audio_url": "voice.wav",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/clone",
                headers=headers,
                json={
                    "ref_audio_url": "voice.wav",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/v2/library-clone",
                headers=headers,
                json={
                    "voice_id": "voice-1",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/v2/library-clone-task",
                headers=headers,
                json={
                    "voice_id": "voice-1",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/v3/clone",
                headers=headers,
                json={
                    "ref_audio_url": "voice.wav",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/v3/library-clone",
                headers=headers,
                json={
                    "voice_id": "voice-1",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
            client.post(
                "/api/tts/v3/library-clone-task",
                headers=headers,
                json={
                    "voice_id": "voice-1",
                    "project_name": "project",
                    "text": "测试配音",
                },
            ),
        ]
        upload_responses = [
            client.post(
                "/api/tts/v2/clone-upload",
                headers=headers,
                data={"project_name": "project", "text": "测试配音"},
                files={"ref_audio": ("voice.wav", b"voice", "audio/wav")},
            ),
            client.post(
                "/api/tts/v3/clone-upload",
                headers=headers,
                data={"project_name": "project", "text": "测试配音"},
                files={"ref_audio": ("voice.wav", b"voice", "audio/wav")},
            ),
        ]

    for response in [*json_responses, *upload_responses]:
        assert response.status_code == 428
        assert response.json() == {"detail": expected_detail}
    assert side_effects == Counter()
    assert {
        path.relative_to(data_dir).as_posix()
        for path in data_dir.rglob("*")
        if path.is_file()
    } == before_files


def test_sensitive_background_handlers_recheck_user_before_processing(
    isolated_v2,
    monkeypatch,
):
    data_dir, auth_service, legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "sensitive-handler-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-sensitive-handler-user",
    )
    user_id = registration["user"]["id"]

    from app.api.routers import digital_human, emotion_reference, video_generation, video_group, voice_library
    from app.services.sensitive_consent_guard import (
        SensitiveConsentRequiredError,
        require_sensitive_consent_for_user,
    )
    from routes import tts

    side_effects: Counter[str] = Counter()

    class StubAudioService:
        @staticmethod
        def prepare_reference_audio(*_args, **_kwargs):
            side_effects["audio_processing"] += 1
            raise AssertionError("audio processing must not start without consent")

    class StubVideoGroupService:
        @staticmethod
        def prepare_video_group(*_args, **_kwargs):
            side_effects["video_group_processing"] += 1
            raise AssertionError("video-group processing must not start without consent")

        @staticmethod
        def cleanup_upload_stage_dir(_stage_dir):
            side_effects["video_group_cleanup"] += 1

    def unexpected_gpu_task(*_args, **_kwargs):
        side_effects["gpu_context"] += 1
        raise AssertionError("GPU context must not be entered without consent")

    def unexpected_digital_service():
        side_effects["digital_processing"] += 1
        raise AssertionError("digital-human processing must not start without consent")

    def unexpected_metahuman(*_args, **_kwargs):
        side_effects["metahuman_processing"] += 1
        raise AssertionError("metahuman processing must not start without consent")

    monkeypatch.setattr(voice_library, "voice_library_service", StubAudioService())
    monkeypatch.setattr(emotion_reference, "emotion_reference_service", StubAudioService())
    monkeypatch.setattr(voice_library, "gpu_task", unexpected_gpu_task)
    monkeypatch.setattr(emotion_reference, "gpu_task", unexpected_gpu_task)
    monkeypatch.setattr(digital_human, "get_digital_human_service", unexpected_digital_service)
    monkeypatch.setattr(video_group, "get_video_group_service", lambda: StubVideoGroupService())
    monkeypatch.setattr(tts, "gpu_task", unexpected_gpu_task)
    monkeypatch.setattr(video_generation, "_generate_metahuman_video", unexpected_metahuman)
    monkeypatch.setattr(video_generation, "_generate_metahuman_upload_video", unexpected_metahuman)
    monkeypatch.setattr(video_generation, "_log_metahuman_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(video_generation, "_should_cleanup_metahuman_task_audio", lambda *_args: False)

    digital_input = data_dir / "temp_uploads" / "digital_humans" / "digital.mp4"
    video_group_stage = (
        data_dir
        / "video_groups"
        / "_temp_uploads"
        / "_upload_staging"
        / user_id
        / "stage"
    )
    video_group_input = video_group_stage / "group.mp4"
    upload_audio = data_dir / "temp_uploads" / "metahuman_generation" / user_id / "audio.wav"
    for path in (digital_input, video_group_input, upload_audio):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pending-sensitive-input")

    blocked_voice = data_dir / "voice.wav"
    blocked_emotion = data_dir / "emotion.wav"
    blocked_voice.write_bytes(b"voice")
    blocked_emotion.write_bytes(b"emotion")
    calls = [
        lambda: voice_library._run_process_voice_reference_audio_task(
            str(blocked_voice),
            "voice.wav",
            user_id=user_id,
        ),
        lambda: emotion_reference._run_process_emotion_reference_audio_task(
            str(blocked_emotion),
            "emotion.wav",
            user_id=user_id,
        ),
        lambda: digital_human._run_prepare_digital_humans_task(
            [str(digital_input)],
            ["digital.mp4"],
            user_id,
        ),
        lambda: video_group._run_prepare_video_group_task(
            [str(video_group_input)],
            user_id,
            str(video_group_stage),
        ),
        lambda: tts._run_clone_voice_v2_library_task("task-v2", {"user_id": user_id}),
        lambda: tts._run_clone_voice_v3_library_task("task-v3", {"user_id": user_id}),
        lambda: video_generation._run_generate_metahuman_task(
            "task-metahuman",
            {"user_id": user_id, "project_name": "project"},
        ),
        lambda: video_generation._run_generate_metahuman_upload_task(
            "task-upload",
            {"user_id": user_id, "audio_path": str(upload_audio)},
        ),
    ]
    for call in calls:
        with pytest.raises(SensitiveConsentRequiredError):
            call()

    assert side_effects == Counter({"video_group_cleanup": 1})
    assert not digital_input.exists()
    assert not video_group_input.exists()
    assert not blocked_voice.exists()
    assert not blocked_emotion.exists()
    assert upload_audio.exists()

    descriptor = _agreement_payload(legal_service.get_sensitive_status(user_id))
    legal_service.accept_sensitive_documents(
        user_id,
        descriptor,
        request_id="accept-after-handler-block",
    )
    assert require_sensitive_consent_for_user(user_id) == user_id


def test_workflow_retry_resume_and_copy_retry_require_consent_but_stop_actions_do_not(
    isolated_v2,
    monkeypatch,
):
    _data_dir, auth_service, _legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "workflow-sensitive-action-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-workflow-sensitive-action-user",
    )
    headers = {"Authorization": f"Bearer {registration['token']}"}

    from app.api.routers import workflow

    calls: Counter[str] = Counter()

    class StubWorkflowOrchestrator:
        @staticmethod
        def retry_item(*_args, **_kwargs):
            calls["retry"] += 1
            return {}

        @staticmethod
        def resume_item(*_args, **_kwargs):
            calls["resume"] += 1
            return {}

        @staticmethod
        def retry_paused_copy(*_args, **_kwargs):
            calls["copy_retry"] += 1
            return {}

        @staticmethod
        def cancel_item(*_args, **_kwargs):
            calls["cancel_item"] += 1
            return {"status": "cancelled"}

        @staticmethod
        def pause_item(*_args, **_kwargs):
            calls["pause_item"] += 1
            return {"status": "paused"}

        @staticmethod
        def takeover_item(*_args, **_kwargs):
            calls["takeover_item"] += 1
            return {"status": "takeover_pending"}

        @staticmethod
        def cancel_run(*_args, **_kwargs):
            calls["cancel_run"] += 1
            return {"run_id": "run-1", "status": "cancelled"}

        @staticmethod
        def delete_run_record(*_args, **_kwargs):
            calls["delete_run"] += 1
            return {"deleted": True}

    monkeypatch.setattr(workflow, "get_workflow_orchestrator", lambda: StubWorkflowOrchestrator())
    monkeypatch.setattr(workflow, "_ensure_item_action_target", lambda *_args, **_kwargs: None)

    app = FastAPI()
    app.include_router(workflow.router)
    with TestClient(app) as client:
        gated_responses = [
            client.post(
                "/workflows/run-1/items/item-1/retry",
                headers=headers,
                json={"expected_version": 1},
            ),
            client.post(
                "/workflows/run-1/items/item-1/resume",
                headers=headers,
                json={"expected_version": 1},
            ),
            client.post(
                "/workflows/run-1/items/item-1/copy-retry",
                headers=headers,
                json={"expected_version": 1, "copy_text": "retry copy"},
            ),
        ]
        stop_responses = [
            client.post(
                "/workflows/run-1/items/item-1/cancel",
                headers=headers,
                json={"expected_version": 1},
            ),
            client.post(
                "/workflows/run-1/items/item-1/pause",
                headers=headers,
                json={"expected_version": 1},
            ),
            client.post(
                "/workflows/run-1/items/item-1/takeover",
                headers=headers,
                json={"expected_version": 1},
            ),
            client.post("/workflows/run-1/cancel", headers=headers),
            client.post(
                "/workflows/run-1/delete-record",
                headers=headers,
                json={"expected_version": 1},
            ),
        ]

    assert [response.status_code for response in gated_responses] == [428, 428, 428]
    assert [response.status_code for response in stop_responses] == [200, 200, 200, 200, 200]
    assert calls == Counter(
        {
            "cancel_item": 1,
            "pause_item": 1,
            "takeover_item": 1,
            "cancel_run": 1,
            "delete_run": 1,
        }
    )


def test_admin_retry_rejects_sensitive_task_when_target_user_has_no_consent(
    isolated_v2,
    monkeypatch,
):
    _data_dir, auth_service, _legal_service = isolated_v2
    code = auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]
    registration = auth_service.register(
        "admin-retry-sensitive-user",
        "password8",
        code,
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.LEGAL_VERSION_V2,
        request_id="register-admin-retry-sensitive-user",
    )
    user_id = registration["user"]["id"]

    from app.api.routers import tasks

    class StubTaskManager:
        retry_count = 0

        @staticmethod
        def get(_task_id):
            return SimpleNamespace(
                task_id="sensitive-task",
                task_type="metahuman_generate",
                handler_name="metahuman_generate",
                user_id=user_id,
                status=SimpleNamespace(value="failed"),
                context={},
            )

        @classmethod
        def retry_admin_task(cls, _task_id):
            cls.retry_count += 1
            raise AssertionError("admin retry must not enqueue sensitive work without consent")

    monkeypatch.setattr(tasks, "require_admin_user", lambda _request: {"role": "admin"})
    monkeypatch.setattr(tasks, "get_task_manager", lambda: StubTaskManager())

    with pytest.raises(HTTPException) as exc_info:
        tasks.retry_admin_task("sensitive-task", object())
    assert exc_info.value.status_code == 428
    assert exc_info.value.detail["code"] == "sensitive_consent_required"
    assert StubTaskManager.retry_count == 0
