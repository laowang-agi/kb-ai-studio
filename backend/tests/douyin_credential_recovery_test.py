from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app.utils import douyin_credential as credential
from app.core import sensitive_crypto


@pytest.fixture()
def credential_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(tmp_path / "credentials.db")
    connection.row_factory = sqlite3.Row

    class _Context:
        def __enter__(self) -> sqlite3.Connection:
            return connection

        def __exit__(self, *_exc: object) -> bool:
            connection.commit()
            return False

    monkeypatch.setattr(credential, "get_connection", lambda: _Context())
    monkeypatch.setattr(credential, "encrypt_sensitive_text", lambda value: value)
    monkeypatch.setattr(credential, "decrypt_sensitive_text", lambda value: value)
    monkeypatch.setattr(credential, "_TABLE_READY", False)
    credential._ensure_table()
    return connection


def _seed(connection: sqlite3.Connection, *, uifid: str = "old", ttwid: str = "old") -> None:
    now = datetime.now().isoformat(timespec="seconds")
    connection.execute(
        """
        INSERT INTO douyin_web_credentials
            (scope, cookie_cipher, uifid, ttwid, minted_at, last_ok_at,
             failure_count, last_error, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, '', 0, '', ?, ?)
        """,
        (
            credential.CREDENTIAL_SCOPE,
            json.dumps({"UIFID": uifid, "ttwid": ttwid}),
            uifid,
            ttwid,
            now,
            now,
            now,
        ),
    )
    connection.commit()


def test_invalidated_row_is_not_reused(credential_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(credential_db)
    credential.invalidate_credentials("403", expected_uifid="old")
    replacement = credential.DouyinCredentials("ttwid=new; UIFID=new", "new", "new", "now", "minted")
    calls: list[bool] = []
    monkeypatch.setattr(credential, "mint_credentials", lambda **kwargs: calls.append(True) or replacement)

    result = credential.get_credentials()

    assert result.uifid == "new"
    assert calls == [True]


def test_force_refresh_does_not_return_fresh_cache(
    credential_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(credential_db)
    monkeypatch.setattr(
        credential,
        "_harvest_cookies_with_browser",
        lambda _timeout, _settle: {"UIFID": "new", "ttwid": "new"},
    )

    result = credential.get_credentials(force_refresh=True, expected_uifid="old")

    assert result.uifid == "new"
    row = credential._read_row()
    assert row["uifid"] == "new"
    assert row["ttwid"] == "new"


def test_stale_request_cannot_invalidate_new_generation(
    credential_db: sqlite3.Connection,
) -> None:
    _seed(credential_db, uifid="new", ttwid="new")
    credential.invalidate_credentials("late 403", expected_uifid="old")

    row = credential._read_row()
    assert row["minted_at"]
    assert row["uifid"] == "new"
    assert row["failure_count"] == 0


def test_stale_request_cannot_mark_new_generation_ok(
    credential_db: sqlite3.Connection,
) -> None:
    _seed(credential_db, uifid="new", ttwid="new")
    before = credential._read_row()["minted_at"]
    credential.mark_credentials_ok(expected_uifid="old")

    assert credential._read_row()["minted_at"] == before


def test_minted_session_cookies_are_encrypted_at_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    connection = sqlite3.connect(tmp_path / "encrypted-credentials.db")
    connection.row_factory = sqlite3.Row

    class _Context:
        def __enter__(self) -> sqlite3.Connection:
            return connection

        def __exit__(self, *_exc: object) -> bool:
            connection.commit()
            return False

    monkeypatch.setenv("APP_ENCRYPTION_KEY", "douyin-credential-test-secret")
    monkeypatch.setenv("APP_DOUYIN_CREDENTIAL_ENABLED", "true")
    sensitive_crypto._get_fernet.cache_clear()
    monkeypatch.setattr(credential, "get_connection", lambda: _Context())
    monkeypatch.setattr(credential, "_TABLE_READY", False)
    try:
        credential._ensure_table()
        assert credential._write_credentials(
            {"UIFID": "session-id", "ttwid": "session-cookie"},
            uifid="session-id", ttwid="session-cookie",
        )

        row = credential._read_row()
        assert row["cookie_cipher"].startswith("enc:v1:")
        assert row["ttwid"].startswith("enc:v1:")
        assert "session-cookie" not in row["cookie_cipher"]
        assert "session-cookie" not in row["ttwid"]
        assert credential.get_credentials().ttwid == "session-cookie"
    finally:
        sensitive_crypto._get_fernet.cache_clear()
        connection.close()
