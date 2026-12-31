from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.core.legal_documents as legal_documents
import app.core.local_db as local_db
import app.services.auth_service as auth_service_module
from app.api.deps import _is_public_auth_path, get_current_user_id
from app.api.routers import auth as auth_router
from app.api.schemas.auth import AuthRegisterRequest
from app.services.auth_service import AuthService, AuthServiceError
from app.services.legal_consent_service import LegalConsentError, LegalConsentService


@pytest.fixture()
def isolated_auth(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.delenv("APP_LEGAL_AGREEMENT_VERSION", raising=False)
    monkeypatch.delenv("APP_SENSITIVE_CONSENTS_JSON", raising=False)
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    return AuthService(), LegalConsentService()


def _activation_code(auth_service: AuthService) -> str:
    return auth_service.create_activation_codes(1, created_by="test-admin")[0]["code"]


def _register(auth_service: AuthService, *, request_id: str = "registration-request"):
    return auth_service.register(
        "legal-user",
        "password8",
        _activation_code(auth_service),
        legal_agreement_accepted=True,
        legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
        user_agent="pytest-agent",
        ip_address="127.0.0.1",
        request_id=request_id,
    )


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


def test_registration_requires_eight_char_password_and_exact_nonempty_version(isolated_auth):
    auth_service, _legal_service = isolated_auth
    code = _activation_code(auth_service)

    with pytest.raises(ValidationError):
        AuthRegisterRequest(
            username="schema-user",
            password="1234567",
            activation_code=code,
            legal_agreement_accepted=True,
            legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
        )
    with pytest.raises(ValidationError):
        AuthRegisterRequest(
            username="schema-user",
            password="password8",
            activation_code=code,
            legal_agreement_accepted=True,
        )
    for weak_password in ("abcdefgh", "12345678"):
        with pytest.raises(ValidationError):
            AuthRegisterRequest(
                username="schema-user",
                password=weak_password,
                activation_code=code,
                legal_agreement_accepted=True,
                legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
            )

    with pytest.raises(AuthServiceError) as short_password:
        auth_service.register(
            "short-password",
            "1234567",
            code,
            legal_agreement_accepted=True,
            legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
        )
    assert short_password.value.status_code == 400

    for index, weak_password in enumerate(("abcdefgh", "12345678")):
        with pytest.raises(AuthServiceError) as weak:
            auth_service.register(
                f"weak-password-{index}",
                weak_password,
                code,
                legal_agreement_accepted=True,
                legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
            )
        assert weak.value.status_code == 400

    for invalid_version in ("", "kb-ai-legal-outdated"):
        with pytest.raises(AuthServiceError) as invalid:
            auth_service.register(
                f"invalid-{len(invalid_version)}",
                "password8",
                code,
                legal_agreement_accepted=True,
                legal_agreement_version=invalid_version,
            )
        assert invalid.value.status_code == 400


def test_invalid_activation_code_is_rejected_before_password_hash(isolated_auth, monkeypatch):
    auth_service, _legal_service = isolated_auth

    def unexpected_hash(_password: str) -> str:
        raise AssertionError("invalid activation code must not trigger PBKDF")

    monkeypatch.setattr(auth_service_module, "_hash_password", unexpected_hash)
    with pytest.raises(AuthServiceError) as invalid:
        auth_service.register(
            "invalid-code-user",
            "password8",
            "KB-NOT-A-REAL-CODE",
            legal_agreement_accepted=True,
            legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
        )
    assert invalid.value.status_code == 400


def test_register_and_login_http_responses_are_cookie_only(isolated_auth):
    auth_service, _legal_service = isolated_auth
    app = FastAPI()
    app.include_router(auth_router.router)
    code = _activation_code(auth_service)

    with TestClient(app) as client:
        registered = client.post(
            "/api/auth/register",
            json={
                "username": "http-cookie-user",
                "password": "password8",
                "activation_code": code,
                "legal_agreement_accepted": True,
                "legal_agreement_version": legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
            },
        )
        assert registered.status_code == 200
        assert set(registered.json()) == {"user"}
        assert "token" not in registered.json()
        assert "httponly" in registered.headers["set-cookie"].lower()

        logged_in = client.post(
            "/api/auth/login",
            json={"username": "http-cookie-user", "password": "password8"},
        )
        assert logged_in.status_code == 200
        assert set(logged_in.json()) == {"user"}
        assert "token" not in logged_in.json()
        assert "httponly" in logged_in.headers["set-cookie"].lower()

    response_properties = app.openapi()["components"]["schemas"]["AuthSessionResponse"]["properties"]
    assert set(response_properties) == {"user"}
    assert "token" not in response_properties


def test_concurrent_registration_claims_one_activation_code_exactly_once(
    isolated_auth,
    monkeypatch,
):
    auth_service, legal_service = isolated_auth
    code = _activation_code(auth_service)
    barrier = threading.Barrier(2)

    def synchronized_hash(_password: str) -> str:
        barrier.wait(timeout=10)
        return "concurrency-test-hash"

    monkeypatch.setattr(auth_service_module, "_hash_password", synchronized_hash)

    def attempt(username: str):
        try:
            return (
                "success",
                auth_service.register(
                    username,
                    "password8",
                    code,
                    legal_agreement_accepted=True,
                    legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
                    request_id=f"request-{username}",
                ),
            )
        except AuthServiceError as exc:
            return ("error", exc.status_code)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ("concurrent-a", "concurrent-b")))

    successes = [value for status, value in results if status == "success"]
    errors = [value for status, value in results if status == "error"]
    assert len(successes) == 1
    assert errors == [400]
    winner_id = successes[0]["user"]["id"]

    with local_db.get_connection() as conn:
        users = conn.execute("SELECT id FROM auth_users").fetchall()
        code_row = conn.execute("SELECT status, user_id FROM activation_codes").fetchone()
    assert [str(row["id"]) for row in users] == [winner_id]
    assert tuple(code_row) == ("used", winner_id)
    assert len(legal_service.list_acceptances(winner_id, category="legal")) == 3


def test_concurrent_same_username_returns_conflict_without_consuming_loser_code(
    isolated_auth,
    monkeypatch,
):
    auth_service, legal_service = isolated_auth
    codes = [item["code"] for item in auth_service.create_activation_codes(2, created_by="test-admin")]
    barrier = threading.Barrier(2)

    def synchronized_hash(_password: str) -> str:
        barrier.wait(timeout=10)
        return "concurrency-test-hash"

    monkeypatch.setattr(auth_service_module, "_hash_password", synchronized_hash)

    def attempt(code: str):
        try:
            return (
                "success",
                auth_service.register(
                    "same-concurrent-user",
                    "password8",
                    code,
                    legal_agreement_accepted=True,
                    legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
                    request_id=f"request-{code[-5:]}",
                ),
            )
        except AuthServiceError as exc:
            return ("error", exc.status_code)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, codes))

    successes = [value for status, value in results if status == "success"]
    errors = [value for status, value in results if status == "error"]
    assert len(successes) == 1
    assert errors == [409]
    winner_id = successes[0]["user"]["id"]

    with local_db.get_connection() as conn:
        users = conn.execute("SELECT id FROM auth_users").fetchall()
        code_rows = conn.execute(
            "SELECT status, user_id FROM activation_codes ORDER BY status, id"
        ).fetchall()
    assert [str(row["id"]) for row in users] == [winner_id]
    assert sorted(tuple(row) for row in code_rows) == [("active", ""), ("used", winner_id)]
    assert len(legal_service.list_acceptances(winner_id, category="legal")) == 3


def test_canonical_document_hash_is_deterministic_and_covers_visible_metadata(isolated_auth):
    _auth_service, legal_service = isolated_auth
    seed = legal_documents.V1_LEGAL_DOCUMENTS[0]
    normalized = seed.normalized_content_json()
    payload = json.loads(normalized)

    assert payload["document_key"] == seed.document_key
    assert payload["version"] == seed.version
    assert payload["title"] == seed.title
    assert payload["subtitle"] == seed.subtitle
    assert payload["category"] == seed.category
    assert payload["required_for_session"] is seed.required_for_session
    assert payload["sort_order"] == seed.sort_order
    assert payload["effective_at"] == seed.effective_at
    assert payload["published_at"] == seed.published_at
    assert payload["created_at"] == seed.created_at
    assert payload["sections"]
    assert seed.content_sha256() == hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    assert seed.content_sha256() == seed.content_sha256()
    assert replace(seed, title=seed.title + "（修订）").content_sha256() != seed.content_sha256()
    for field_name, changed_value in (
        ("category", "legal-updated"),
        ("required_for_session", False),
        ("sort_order", seed.sort_order + 1),
        ("effective_at", "2026-08-01T00:00:00Z"),
        ("published_at", "2026-08-01T00:00:00Z"),
        ("created_at", "2026-08-01T00:00:00Z"),
    ):
        assert replace(seed, **{field_name: changed_value}).content_sha256() != seed.content_sha256()

    stored = legal_service.get_document(seed.document_key)
    assert stored is not None
    assert stored["content_sha256"] == seed.content_sha256()
    assert stored["content"]["sections"] == payload["sections"]


def test_same_version_snapshot_metadata_change_is_rejected(isolated_auth, monkeypatch):
    _auth_service, _legal_service = isolated_auth
    original_seeds = legal_documents.V1_LEGAL_DOCUMENTS
    changed_terms = replace(
        original_seeds[0],
        effective_at="2026-08-01T00:00:00Z",
        sort_order=original_seeds[0].sort_order + 1,
    )
    monkeypatch.setattr(
        legal_documents,
        "V1_LEGAL_DOCUMENTS",
        (changed_terms, *original_seeds[1:]),
    )
    local_db._db_initialized_path = None
    with pytest.raises(RuntimeError, match="changed immutable fields"):
        local_db.init_local_db()

    with local_db.get_connection() as conn:
        stored = conn.execute(
            "SELECT effective_at, sort_order FROM legal_documents WHERE document_key = 'terms'"
        ).fetchone()
    assert tuple(stored) == (original_seeds[0].effective_at, original_seeds[0].sort_order)


@pytest.mark.parametrize("drift", ["missing", "incomplete_keys", "multiple_versions"])
def test_required_active_document_drift_fails_closed(isolated_auth, drift):
    _auth_service, legal_service = isolated_auth
    with local_db.get_connection() as conn:
        if drift == "missing":
            conn.execute("UPDATE legal_documents SET status = 'retired' WHERE document_key = 'terms'")
        elif drift == "incomplete_keys":
            conn.execute(
                "UPDATE legal_documents SET required_for_session = 0 WHERE document_key = 'privacy'"
            )
        else:
                conn.execute(
                    "UPDATE legal_documents SET version = 'db-drift-v3' WHERE document_key = 'privacy' AND status = 'active'"
                )

    with pytest.raises(LegalConsentError) as blocked:
        legal_service.get_status("configured-user")
    assert blocked.value.status_code == 503


def test_registration_rolls_back_code_user_and_acceptances_when_active_version_drifts(
    isolated_auth,
    monkeypatch,
):
    auth_service, _legal_service = isolated_auth
    code = _activation_code(auth_service)
    monkeypatch.setattr(auth_service_module, "_hash_password", lambda _password: "test-hash")
    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE legal_documents SET version = 'db-drift-v3' WHERE document_key = 'privacy' AND status = 'active'"
        )

    with pytest.raises(AuthServiceError) as blocked:
        auth_service.register(
            "drift-registration",
            "password8",
            code,
            legal_agreement_accepted=True,
            legal_agreement_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
            request_id="drift-registration-request",
        )
    assert blocked.value.status_code == 503

    with local_db.get_connection() as conn:
        user_count = conn.execute("SELECT COUNT(*) FROM auth_users").fetchone()[0]
        acceptance_count = conn.execute("SELECT COUNT(*) FROM legal_acceptances").fetchone()[0]
        code_row = conn.execute("SELECT status, user_id FROM activation_codes").fetchone()
    assert user_count == 0
    assert acceptance_count == 0
    assert tuple(code_row) == ("active", "")


def test_registration_writes_document_linked_append_only_history_and_idempotent_retry(isolated_auth):
    auth_service, legal_service = isolated_auth
    result = _register(auth_service)
    user_id = result["user"]["id"]
    status = legal_service.get_status(user_id)

    assert status["acceptance_required"] is False
    assert status["pending_document_keys"] == []
    history = legal_service.list_acceptances(user_id, category="legal")
    assert len(history) == 3
    assert {item["scene"] for item in history} == {"registration"}
    assert all(item["document_id"] and len(item["content_sha256"]) == 64 for item in history)

    agreements = _agreement_payload(status)
    legal_service.accept_current_legal_documents(
        user_id,
        agreements,
        ip_address="10.0.0.10",
        user_agent="first-reaccept-agent",
        request_id="repeatable-reacceptance",
    )
    assert len(legal_service.list_acceptances(user_id, category="legal")) == 6

    with local_db.get_connection() as conn:
        summary_before_replay = dict(
            conn.execute("SELECT * FROM auth_users WHERE id = ?", (user_id,)).fetchone()
        )
        original_replay_rows = conn.execute(
            """
            SELECT accepted_at, ip_address, user_agent
            FROM legal_acceptances
            WHERE user_id = ? AND request_id = ?
            """,
            (user_id, "repeatable-reacceptance"),
        ).fetchall()
    assert {tuple(row) for row in original_replay_rows} == {
        (
            summary_before_replay["legal_agreement_accepted_at"],
            "10.0.0.10",
            "first-reaccept-agent",
        )
    }

    legal_service.accept_current_legal_documents(
        user_id,
        agreements,
        ip_address="10.0.0.99",
        user_agent="replay-must-not-overwrite",
        request_id="repeatable-reacceptance",
    )
    assert len(legal_service.list_acceptances(user_id, category="legal")) == 6
    with local_db.get_connection() as conn:
        summary_after_replay = dict(
            conn.execute("SELECT * FROM auth_users WHERE id = ?", (user_id,)).fetchone()
        )
    assert summary_after_replay == summary_before_replay

    with local_db.get_connection() as conn:
        with pytest.raises(LegalConsentError) as conflicting_scene:
            legal_service.record_registration_acceptance(
                conn,
                user_id=user_id,
                accepted_at="2099-01-01T00:00:00Z",
                ip_address="10.0.0.99",
                user_agent="conflicting-scene",
                request_id="repeatable-reacceptance",
                expected_version=legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
            )
    assert conflicting_scene.value.status_code == 409

    with local_db.get_connection() as conn:
        linked = conn.execute(
            """
            SELECT COUNT(*)
            FROM legal_acceptances a
            JOIN legal_documents d ON d.id = a.document_id
            WHERE a.user_id = ?
              AND a.document_key = d.document_key
              AND a.document_version = d.version
              AND a.content_sha256 = d.content_sha256
            """,
            (user_id,),
        ).fetchone()[0]
    assert linked == 6


def test_legal_acceptance_ledger_rejects_update_and_delete_at_database_level(isolated_auth):
    auth_service, legal_service = isolated_auth
    user_id = _register(auth_service)["user"]["id"]
    acceptance_id = legal_service.list_acceptances(user_id, category="legal")[0]["id"]

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with local_db.get_connection() as conn:
            conn.execute(
                "UPDATE legal_acceptances SET ip_address = 'tampered' WHERE id = ?",
                (acceptance_id,),
            )
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with local_db.get_connection() as conn:
            conn.execute("DELETE FROM legal_acceptances WHERE id = ?", (acceptance_id,))

    history = legal_service.list_acceptances(user_id, category="legal")
    assert len(history) == 3
    assert all(item["ip_address"] != "tampered" for item in history)


@pytest.mark.parametrize(
    ("conflict_field", "conflict_value"),
    [
        ("document_key", "tampered-key"),
        ("document_version", "tampered-version"),
        ("content_sha256", "0" * 64),
        ("category", "tampered-category"),
        ("scene", "registration"),
        ("metadata_json", '{"different":true}'),
    ],
)
def test_request_id_replay_rejects_conflicting_ledger_identity(
    isolated_auth,
    conflict_field,
    conflict_value,
):
    auth_service, legal_service = isolated_auth
    user_id = _register(auth_service)["user"]["id"]
    status = legal_service.get_status(user_id)
    request_id = f"conflict-{conflict_field}"
    accepted_at = "2026-07-10T00:00:00Z"
    with local_db.get_connection() as conn:
        for index, document in enumerate(status["documents"]):
            values = {
                "document_key": document["document_key"],
                "document_version": document["version"],
                "content_sha256": document["content_sha256"],
                "category": document["category"],
                "scene": "reacceptance",
                "metadata_json": "{}",
            }
            if index == 0:
                values[conflict_field] = conflict_value
            conn.execute(
                """
                INSERT INTO legal_acceptances (
                    id, user_id, document_id, document_key, document_version,
                    content_sha256, category, accepted_at, ip_address,
                    user_agent, request_id, scene, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"conflict-{conflict_field}-{index}",
                    user_id,
                    document["document_id"],
                    values["document_key"],
                    values["document_version"],
                    values["content_sha256"],
                    values["category"],
                    accepted_at,
                    "127.0.0.1",
                    "conflict-agent",
                    request_id,
                    values["scene"],
                    values["metadata_json"],
                ),
            )

    with pytest.raises(LegalConsentError) as conflict:
        legal_service.accept_current_legal_documents(
            user_id,
            _agreement_payload(status),
            request_id=request_id,
        )
    assert conflict.value.status_code == 409


def test_legacy_summary_migration_is_idempotent_and_marks_reconstructed_evidence(isolated_auth):
    _auth_service, legal_service = isolated_auth
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_users (
                id, username, password_hash, role, status, created_at, updated_at,
                legal_agreement_version, legal_agreement_accepted_at,
                legal_agreement_ip, legal_agreement_user_agent
            )
            VALUES (?, ?, ?, 'user', 'active', ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-user-id",
                "legacy-user",
                "legacy-password-hash",
                "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:00Z",
                legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
                "2099-01-02T00:00:00Z",
                "10.0.0.8",
                "legacy-agent",
            ),
        )

    local_db._db_initialized_path = None
    local_db.init_local_db()
    local_db._db_initialized_path = None
    local_db.init_local_db()

    history = legal_service.list_acceptances("legacy-user-id", category="legal")
    assert len(history) == 3
    assert {item["accepted_at"] for item in history} == {"2099-01-02T00:00:00Z"}
    assert {item["ip_address"] for item in history} == {"10.0.0.8"}
    for item in history:
        metadata = json.loads(item["metadata_json"])
        assert metadata["evidence_level"] == "legacy_summary"
        assert metadata["content_hash_source"] == "reconstructed_from_seed_at_migration"
    legacy_status = legal_service.get_status("legacy-user-id")
    assert legacy_status["acceptance_required"] is True
    assert legacy_status["pending_document_keys"] == ["terms", "privacy", "ai-compliance"]

    confirmed = legal_service.accept_current_legal_documents(
        "legacy-user-id",
        _agreement_payload(legacy_status),
        request_id="legacy-user-modern-confirmation",
        ip_address="10.0.0.9",
        user_agent="modern-agent",
    )
    assert confirmed["acceptance_required"] is False
    assert len(legal_service.list_acceptances("legacy-user-id", category="legal")) == 6


def test_v2_activation_retires_v1_gates_session_and_allows_same_request_id(
    isolated_auth,
    monkeypatch,
):
    auth_service, legal_service = isolated_auth
    shared_request_id = "client-reused-request-id"
    registration = _register(auth_service, request_id=shared_request_id)
    user_id = registration["user"]["id"]
    token = registration["token"]

    monkeypatch.setenv("APP_LEGAL_AGREEMENT_VERSION", "kb-ai-legal-v2")
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")
    local_db._db_initialized_path = None
    local_db.init_local_db()

    with local_db.get_connection() as conn:
        versions = conn.execute(
            """
            SELECT version, status, required_for_session, COUNT(*) AS count
            FROM legal_documents
            GROUP BY version, status, required_for_session
            ORDER BY version
            """
        ).fetchall()
    assert {tuple(row) for row in versions} == {
        (legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION, "retired", 0, 3),
        ("kb-ai-legal-v2", "active", 0, 1),
        ("kb-ai-legal-v2", "active", 1, 3),
    }
    pending_user = auth_service.get_user_by_token(token)
    assert pending_user is not None
    assert pending_user["legal_acceptance_required"] is True

    app = FastAPI()
    app.include_router(auth_router.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/protected")
    def protected(request: Request):
        return {"user_id": get_current_user_id(request)}

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/health", headers=headers).status_code == 200
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        status_response = client.get("/api/auth/legal/status", headers=headers)
        assert status_response.status_code == 200
        status = status_response.json()
        assert status["current_version"] == "kb-ai-legal-v2"
        assert status["acceptance_required"] is True
        assert len(status["pending_document_keys"]) == 3
        assert client.get("/api/auth/legal/documents/terms", headers=headers).status_code == 200
        assert client.get(
            "/api/auth/sensitive-consents/documents/biometric-consent",
            headers=headers,
        ).status_code == 200

        blocked = client.get("/api/protected", headers=headers)
        assert blocked.status_code == 428
        assert blocked.json()["detail"] == {
            "code": "legal_acceptance_required",
            "message": "请阅读并重新确认当前协议后继续使用",
            "current_version": "kb-ai-legal-v2",
            "pending_document_keys": ["terms", "privacy", "ai-compliance"],
            "status_url": "/api/auth/legal/status",
        }

        wrong_agreements = _agreement_payload(status)
        wrong_agreements[0]["content_sha256"] = "0" * 64
        rejected = client.post(
            "/api/auth/legal/accept",
            headers=headers,
            json={"agreements": wrong_agreements},
        )
        assert rejected.status_code == 400

        accepted = client.post(
            "/api/auth/legal/accept",
            headers={**headers, "X-Request-Id": shared_request_id},
            json={"agreements": _agreement_payload(status)},
        )
        assert accepted.status_code == 200
        assert accepted.json()["acceptance_required"] is False
        assert client.get("/api/protected", headers=headers).status_code == 200

    history = legal_service.list_acceptances(user_id, category="legal")
    assert len(history) == 6
    assert {item["document_version"] for item in history} == {
        legal_documents.DEFAULT_LEGAL_AGREEMENT_VERSION,
        "kb-ai-legal-v2",
    }
    assert _is_public_auth_path("/api/auth/logout") is True
    assert _is_public_auth_path("/legal/terms") is True


def test_sensitive_consent_framework_is_dormant_without_approved_documents(isolated_auth):
    auth_service, legal_service = isolated_auth
    registration = _register(auth_service)
    user_id = registration["user"]["id"]
    status = legal_service.get_sensitive_status(user_id)
    assert status["documents"] == []
    assert status["acceptance_required"] is False

    with pytest.raises(LegalConsentError) as unknown_user:
        legal_service.accept_sensitive_documents(
            "unknown-user",
            [
                {
                    "document_id": "missing",
                    "document_key": "sensitive.face",
                    "version": "v1",
                    "content_sha256": "0" * 64,
                }
            ],
        )
    assert unknown_user.value.status_code == 404

    content_json = json.dumps(
        {
            "document_key": "sensitive.face",
            "version": "face-v1",
            "title": "测试人脸敏感信息同意",
            "subtitle": "仅用于后端框架测试",
            "sections": [{"title": "用途", "body": ["测试正文"]}],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    content_sha256 = hashlib.sha256(content_json.encode("utf-8")).hexdigest()
    with local_db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO legal_documents (
                id, document_key, version, category, title, subtitle,
                content_json, content_sha256, status, required_for_session,
                sort_order, effective_at, published_at, created_at
            )
            VALUES (?, ?, ?, 'sensitive', ?, ?, ?, ?, 'active', 0, 10, ?, ?, ?)
            """,
            (
                "sensitive-face-v1",
                "sensitive.face",
                "face-v1",
                "测试人脸敏感信息同意",
                "仅用于后端框架测试",
                content_json,
                content_sha256,
                "2026-08-01T00:00:00Z",
                "2026-07-20T00:00:00Z",
                "2026-07-20T00:00:00Z",
            ),
        )

    status = legal_service.get_sensitive_status(user_id)
    assert status["documents"][0]["content_url"] == (
        "/api/auth/sensitive-consents/documents/sensitive.face"
    )
    descriptor = _agreement_payload(status)[0]
    with pytest.raises(LegalConsentError) as unknown_key:
        legal_service.accept_sensitive_documents(
            user_id,
            [{**descriptor, "document_key": "sensitive.unknown"}],
        )
    assert unknown_key.value.status_code == 400

    app = FastAPI()
    app.include_router(auth_router.router)
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {registration['token']}"}
        anonymous_document_response = client.get(
            "/api/auth/sensitive-consents/documents/sensitive.face",
        )
        assert anonymous_document_response.status_code == 200
        assert anonymous_document_response.json()["category"] == "sensitive"

        document_response = client.get(
            "/api/auth/sensitive-consents/documents/sensitive.face",
            headers=headers,
        )
        assert document_response.status_code == 200
        assert document_response.json()["category"] == "sensitive"
        assert client.get(
            "/api/auth/sensitive-consents/documents/unknown",
            headers=headers,
        ).status_code == 404

    accepted = legal_service.accept_sensitive_documents(user_id, [descriptor])
    assert accepted["documents"][0]["accepted"] is True
