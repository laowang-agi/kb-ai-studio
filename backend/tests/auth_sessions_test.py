from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.core.local_db as local_db
from app.api.routers import auth as auth_router
from app.core.legal_documents import get_current_legal_version
from app.services.auth_service import AuthService, AuthServiceError


SAFARI_IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
    "AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"
)
CHROME_WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"
)


@pytest.fixture()
def isolated_auth_sessions(monkeypatch, tmp_path: Path) -> AuthService:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.delenv("APP_SINGLE_ACTIVE_SESSION", raising=False)
    monkeypatch.delenv("APP_LEGAL_AGREEMENT_VERSION", raising=False)
    monkeypatch.delenv("APP_SENSITIVE_CONSENTS_JSON", raising=False)
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    return AuthService()


def _register(
    service: AuthService,
    username: str,
    *,
    user_agent: str = SAFARI_IPHONE_UA,
    ip_address: str = "203.0.113.21",
) -> dict:
    activation_code = service.create_activation_codes(
        1,
        created_by="auth-session-test",
    )[0]["code"]
    return service.register(
        username,
        "password8",
        activation_code,
        legal_agreement_accepted=True,
        legal_agreement_version=get_current_legal_version(),
        user_agent=user_agent,
        ip_address=ip_address,
        request_id=f"register-{username}",
    )


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _session_id_for_token(token: str) -> str:
    with local_db.get_connection() as conn:
        row = conn.execute(
            "SELECT session_id FROM auth_sessions WHERE token_hash = ?",
            (_token_hash(token),),
        ).fetchone()
    assert row is not None
    return str(row["session_id"])


def test_sessions_coexist_by_default_and_expose_only_safe_metadata(
    isolated_auth_sessions: AuthService,
):
    service = isolated_auth_sessions
    registered = _register(service, "multi-device-user")
    logged_in = service.login(
        "multi-device-user",
        "password8",
        user_agent=CHROME_WINDOWS_UA,
        ip_address="198.51.100.77",
    )
    user_id = registered["user"]["id"]

    assert service.get_user_by_token(registered["token"]) is not None
    assert service.get_user_by_token(logged_in["token"]) is not None

    sessions = service.list_active_sessions(user_id, logged_in["token"])
    assert len(sessions) == 2
    assert sum(session["is_current"] for session in sessions) == 1
    assert {
        "session_id",
        "is_current",
        "device_label",
        "platform",
        "browser",
        "masked_ip",
        "created_at",
        "last_seen_at",
        "expires_at",
    } == set(sessions[0])
    assert {session["platform"] for session in sessions} == {"iOS", "Windows"}
    assert {session["masked_ip"] for session in sessions} == {
        "203.0.113.*",
        "198.51.100.*",
    }
    serialized = repr(sessions)
    assert SAFARI_IPHONE_UA not in serialized
    assert CHROME_WINDOWS_UA not in serialized
    assert "203.0.113.21" not in serialized
    assert "198.51.100.77" not in serialized
    assert "token_hash" not in serialized


def test_explicit_single_session_mode_still_revokes_the_previous_session(
    isolated_auth_sessions: AuthService,
    monkeypatch,
):
    service = isolated_auth_sessions
    registered = _register(service, "single-device-user")
    monkeypatch.setenv("APP_SINGLE_ACTIVE_SESSION", "1")

    logged_in = service.login(
        "single-device-user",
        "password8",
        user_agent=CHROME_WINDOWS_UA,
        ip_address="198.51.100.20",
    )

    assert service.get_user_by_token(registered["token"]) is None
    assert service.get_user_by_token(logged_in["token"]) is not None
    sessions = service.list_active_sessions(
        registered["user"]["id"],
        logged_in["token"],
    )
    assert len(sessions) == 1
    assert sessions[0]["is_current"] is True


def test_session_api_is_user_scoped_and_protects_the_current_session(
    isolated_auth_sessions: AuthService,
):
    service = isolated_auth_sessions
    first_a = _register(service, "session-user-a")
    current_a = service.login(
        "session-user-a",
        "password8",
        user_agent=CHROME_WINDOWS_UA,
        ip_address="198.51.100.40",
    )
    only_b = _register(service, "session-user-b")

    app = FastAPI()
    app.include_router(auth_router.router)
    authorization = {"Authorization": f"Bearer {current_a['token']}"}
    current_a_session_id = _session_id_for_token(current_a["token"])
    first_a_session_id = _session_id_for_token(first_a["token"])
    user_b_session_id = _session_id_for_token(only_b["token"])

    with TestClient(app) as client:
        listed = client.get("/api/auth/sessions", headers=authorization)
        assert listed.status_code == 200
        payload = listed.json()
        assert {item["session_id"] for item in payload["sessions"]} == {
            current_a_session_id,
            first_a_session_id,
        }
        assert user_b_session_id not in {
            item["session_id"] for item in payload["sessions"]
        }
        assert all("token_hash" not in item for item in payload["sessions"])
        assert all("user_agent" not in item for item in payload["sessions"])
        assert all("ip_address" not in item for item in payload["sessions"])

        cross_user = client.delete(
            f"/api/auth/sessions/{user_b_session_id}",
            headers=authorization,
        )
        assert cross_user.status_code == 404
        assert service.get_user_by_token(only_b["token"]) is not None

        current = client.delete(
            f"/api/auth/sessions/{current_a_session_id}",
            headers=authorization,
        )
        assert current.status_code == 409
        assert service.get_user_by_token(current_a["token"]) is not None

        other_device = client.delete(
            f"/api/auth/sessions/{first_a_session_id}",
            headers=authorization,
        )
        assert other_device.status_code == 200
        assert other_device.json() == {
            "success": True,
            "session_id": first_a_session_id,
        }

    assert service.get_user_by_token(first_a["token"]) is None
    assert service.get_user_by_token(current_a["token"]) is not None


def test_revoked_and_expired_sessions_are_hidden(
    isolated_auth_sessions: AuthService,
):
    service = isolated_auth_sessions
    expired = _register(service, "hidden-session-user")
    revoked = service.login("hidden-session-user", "password8")
    current = service.login("hidden-session-user", "password8")

    with local_db.get_connection() as conn:
        conn.execute(
            "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ?",
            ("2000-01-01T00:00:00Z", _token_hash(expired["token"])),
        )
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ?",
            ("2026-01-01T00:00:00Z", _token_hash(revoked["token"])),
        )

    sessions = service.list_active_sessions(
        expired["user"]["id"],
        current["token"],
    )
    assert [session["session_id"] for session in sessions] == [
        _session_id_for_token(current["token"])
    ]
    assert sessions[0]["is_current"] is True


def test_legacy_auth_sessions_receive_unique_opaque_session_ids(
    isolated_auth_sessions: AuthService,
):
    service = isolated_auth_sessions
    registered = _register(service, "legacy-session-user")
    user_id = registered["user"]["id"]
    legacy_token_hashes = ("a" * 64, "b" * 64)

    with local_db.get_connection() as conn:
        conn.execute("DROP INDEX IF EXISTS idx_auth_sessions_session_id")
        conn.execute("DROP TABLE auth_sessions")
        conn.execute(
            """
            CREATE TABLE auth_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL DEFAULT '',
                revoked_at TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                ip_address TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (user_id) REFERENCES auth_users(id) ON DELETE CASCADE
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO auth_sessions (
                token_hash, user_id, created_at, expires_at, last_seen_at,
                revoked_at, user_agent, ip_address
            )
            VALUES (?, ?, ?, ?, ?, '', '', '')
            """,
            [
                (
                    token_hash,
                    user_id,
                    "2026-01-01T00:00:00Z",
                    "2099-01-01T00:00:00Z",
                    "2026-01-01T00:00:00Z",
                )
                for token_hash in legacy_token_hashes
            ],
        )

    local_db._db_initialized_path = None
    local_db.init_local_db()

    with local_db.get_connection() as conn:
        rows = conn.execute(
            "SELECT token_hash, session_id FROM auth_sessions ORDER BY token_hash"
        ).fetchall()
    session_ids = [str(row["session_id"]) for row in rows]
    assert len(session_ids) == 2
    assert len(set(session_ids)) == 2
    assert all(session_id.startswith("sess_") for session_id in session_ids)
    assert not set(session_ids).intersection(legacy_token_hashes)

    with pytest.raises(sqlite3.IntegrityError):
        with local_db.get_connection() as conn:
            conn.execute(
                "UPDATE auth_sessions SET session_id = ? WHERE token_hash = ?",
                (session_ids[0], legacy_token_hashes[1]),
            )


def test_revoke_session_service_rejects_current_session(
    isolated_auth_sessions: AuthService,
):
    service = isolated_auth_sessions
    current = _register(service, "service-current-session")
    session_id = _session_id_for_token(current["token"])

    with pytest.raises(AuthServiceError) as error:
        service.revoke_session(
            current["user"]["id"],
            session_id,
            current_token=current["token"],
        )

    assert error.value.status_code == 409
    assert service.get_user_by_token(current["token"]) is not None
