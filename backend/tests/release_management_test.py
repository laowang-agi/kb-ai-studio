from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import struct
import subprocess
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import app.core.local_db as local_db
import app.services.release_service as release_service
from app.api.routers import changelog, releases
from app.core.local_db import get_connection
from app.services.changelog_parser import parse_changelog, public_timeline_version


@pytest.fixture()
def release_client(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "data"
    artifact_dir = tmp_path / "desktop-releases"
    artifact_dir.mkdir()
    mac_artifact_dir = tmp_path / "desktop-releases-macos-arm64"
    mac_artifact_dir.mkdir()
    missing_changelog = tmp_path / "missing-changelog.md"
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_DESKTOP_RELEASE_DIR", str(artifact_dir))
    monkeypatch.setenv("APP_DESKTOP_MACOS_ARM64_RELEASE_DIR", str(mac_artifact_dir))
    monkeypatch.delenv("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", raising=False)
    monkeypatch.delenv("APP_DESKTOP_RELEASE_TRUST_MODE", raising=False)
    monkeypatch.delenv("APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON", raising=False)
    monkeypatch.delenv("APP_DESKTOP_EXPECTED_SIGNER_SUBJECT", raising=False)
    monkeypatch.delenv("APP_DESKTOP_EXPECTED_SIGNER_SHA1", raising=False)
    monkeypatch.setattr(
        release_service,
        "_verify_windows_signature",
        lambda _path: {
            "status": "valid",
            "method": "test-authenticode",
            "signer_subject": "CN=KB AI Software Ltd",
        },
    )
    monkeypatch.setattr(release_service, "LEGACY_CHANGELOG_PATH", missing_changelog)
    monkeypatch.setattr(release_service, "CHANGELOG_PATH", missing_changelog)
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()

    app = FastAPI()

    @app.middleware("http")
    async def inject_user(request: Request, call_next):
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

    app.include_router(changelog.router)
    app.include_router(releases.router)
    app.include_router(releases.admin_router)
    with TestClient(app) as client:
        yield client, artifact_dir, tmp_path

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False


def _admin_headers() -> dict[str, str]:
    return {"x-test-role": "admin", "user-agent": "release-test/1"}


def _entry(title: str = "改进任务队列") -> dict[str, str]:
    return {
        "section_title": "功能优化",
        "section_type": "improvement",
        "scope": "all",
        "title": title,
        "detail": "网页与桌面端共用这条产品更新日志。",
    }


def _write_latest_yml(metadata: Path, installer: Path, version: str) -> None:
    digest = base64.b64encode(hashlib.sha512(installer.read_bytes()).digest()).decode("ascii")
    metadata.write_text(
        "\n".join(
            (
                f"version: {version}",
                "files:",
                f"  - url: {installer.name}",
                f"    sha512: {digest}",
                f"    size: {installer.stat().st_size}",
                f"path: {installer.name}",
                f"sha512: {digest}",
                "",
            )
        ),
        encoding="utf-8",
    )


def _configure_detached_signing(monkeypatch) -> tuple[str, Ed25519PrivateKey]:
    key_id = "kb-update-test-01"
    private_key = Ed25519PrivateKey.generate()
    public_der = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    monkeypatch.setenv("APP_DESKTOP_RELEASE_TRUST_MODE", "detached_ed25519")
    monkeypatch.setenv(
        "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON",
        json.dumps({key_id: base64.b64encode(public_der).decode("ascii")}),
    )
    return key_id, private_key


def _minimal_unsigned_pe(payload: bytes = b"") -> bytes:
    data = bytearray(512 + len(payload))
    data[:2] = b"MZ"
    pe_offset = 0x80
    struct.pack_into("<I", data, 0x3C, pe_offset)
    data[pe_offset : pe_offset + 4] = b"PE\0\0"
    struct.pack_into("<H", data, pe_offset + 4, 0x8664)
    struct.pack_into("<H", data, pe_offset + 20, 240)
    optional_offset = pe_offset + 24
    struct.pack_into("<H", data, optional_offset, 0x20B)
    struct.pack_into("<I", data, optional_offset + 108, 16)
    data[512:] = payload
    return bytes(data)


def _write_detached_latest_yml(
    metadata: Path,
    installer: Path,
    version: str,
    *,
    key_id: str,
    private_key: Ed25519PrivateKey,
) -> None:
    digest = base64.b64encode(hashlib.sha512(installer.read_bytes()).digest()).decode("ascii")
    payload = {
        "schema": "kb-ai-desktop-update/v1",
        "channel": "stable",
        "version": version,
        "filename": installer.name,
        "size": installer.stat().st_size,
        "sha512": digest,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    encoded_payload = base64.urlsafe_b64encode(canonical).decode("ascii").rstrip("=")
    signature = base64.urlsafe_b64encode(private_key.sign(canonical)).decode("ascii").rstrip("=")
    metadata.write_text(
        yaml.safe_dump(
            {
                "version": version,
                "files": [
                    {
                        "url": installer.name,
                        "sha512": digest,
                        "size": installer.stat().st_size,
                    }
                ],
                "path": installer.name,
                "sha512": digest,
                "kbSignedPayload": encoded_payload,
                "kbSignatures": [
                    {
                        "keyId": key_id,
                        "algorithm": "ed25519",
                        "signature": signature,
                    }
                ],
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _create(client: TestClient, version: str = "1.5.2", **extra) -> dict:
    payload = {
        "version": version,
        "title": f"产品版本 {version}",
        "summary": "统一版本发布",
        "entries": [_entry()],
        **extra,
    }
    response = client.post("/api/admin/releases", headers=_admin_headers(), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _validate(client: TestClient, release_id: str, actor_type: str = "admin") -> dict:
    response = client.post(
        f"/api/admin/releases/{release_id}/validate",
        headers=_admin_headers(),
        json={"actor_type": actor_type, "reason": "自动验收通过"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _publish(client: TestClient, release_id: str, actor_type: str = "admin") -> dict:
    response = client.post(
        f"/api/admin/releases/{release_id}/publish",
        headers=_admin_headers(),
        json={"actor_type": actor_type, "reason": "批准发布"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_legacy_markdown_is_imported_once_and_changelog_shape_stays_compatible(
    release_client,
    monkeypatch,
):
    client, _, tmp_path = release_client
    markdown = """# 更新日志

## 2026-07-19

### BUG 修复

1. 登录问题：修复桌面浏览器启动失败。

### 验证

1. 内部验证：不应该展示。

## 2026-07-18

### 性能优化

1. 下载速度：支持差分更新。
"""
    legacy = tmp_path / "legacy.md"
    legacy.write_text(markdown, encoding="utf-8")
    monkeypatch.setattr(release_service, "LEGACY_CHANGELOG_PATH", legacy)

    first = client.get("/api/changelog")
    assert first.status_code == 200
    payload = first.json()
    parsed = parse_changelog(markdown)
    assert payload["version"] == parsed["version"]
    assert payload["latest_date"] == "2026-07-19"
    assert payload["total_entries"] == 2
    assert payload["section_counts"] == {"bugfix": 1, "performance": 1}
    assert payload["releases"][0]["sections"][0]["entries"][0]["title"] == "登录问题"
    assert all(section["title"] != "验证" for section in payload["releases"][0]["sections"])

    second = client.get("/api/changelog")
    assert second.json() == payload
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM product_releases").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(1) FROM desktop_release_audits").fetchone()[0] == 2


def test_public_timeline_version_uses_one_decimal_and_rolls_over_every_ten():
    assert public_timeline_version(-1) == "kb-口播-1.0"
    assert public_timeline_version(0) == "kb-口播-1.0"
    assert public_timeline_version(9) == "kb-口播-1.9"
    assert public_timeline_version(10) == "kb-口播-2.0"
    assert public_timeline_version(44) == "kb-口播-5.4"
    assert public_timeline_version(45) == "kb-口播-5.5"


def test_repository_changelog_takes_precedence_over_legacy_file(tmp_path, monkeypatch):
    current = tmp_path / "CHANGELOG.md"
    legacy = tmp_path / "CHANGELOG.local.md"
    current.write_text("current", encoding="utf-8")
    legacy.write_text("legacy", encoding="utf-8")
    monkeypatch.setattr(release_service, "CHANGELOG_PATH", current)
    monkeypatch.setattr(release_service, "LEGACY_CHANGELOG_PATH", legacy)

    assert release_service.get_changelog_path() == current
    current.unlink()
    assert release_service.get_changelog_path() == legacy


def test_empty_and_same_day_legacy_timeline_labels_are_contiguous():
    assert parse_changelog("") == {
        "version": "kb-口播-1.0",
        "latest_date": "",
        "total_entries": 0,
        "section_counts": {},
        "releases": [],
    }

    markdown = "# 更新日志\n\n" + "\n\n".join(
        "\n".join(
            (
                "## 2026-08-11",
                "",
                "### 功能更新",
                "",
                f"1. 同日更新 {index + 1}：验证公共时间线编号。",
            )
        )
        for index in range(46)
    )
    payload = parse_changelog(markdown)

    assert payload["version"] == "kb-口播-5.5"
    assert len(payload["releases"]) == 46
    assert payload["releases"][0]["version"] == "kb-口播-5.5"
    assert payload["releases"][1]["version"] == "kb-口播-5.4"
    assert payload["releases"][-1]["version"] == "kb-口播-1.0"
    assert {item["date"] for item in payload["releases"]} == {"2026-08-11"}


def test_database_changelog_numbers_only_visible_records_without_mutating_semver(
    release_client,
    monkeypatch,
):
    client, _, _ = release_client
    published_at = "2026-08-11T12:00:00+08:00"
    with get_connection() as conn:
        for index in range(46):
            conn.execute(
                """
                INSERT INTO product_releases (
                    id, version, display_version, title, status, channel,
                    update_policy, staging_percentage, contains_desktop_update,
                    release_date, created_at, updated_at, validated_at, published_at
                ) VALUES (?, ?, ?, ?, 'published', 'stable', 'optional', 100, 0,
                          '2026-08-11', ?, ?, ?, ?)
                """,
                (
                    f"same_day_{index:02d}",
                    f"1.0.{index}",
                    f"kb-口播-1.0.{index}",
                    f"同日发布 {index + 1}",
                    published_at,
                    published_at,
                    published_at,
                    published_at,
                ),
            )

    all_visible = client.get("/api/changelog").json()
    assert all_visible["version"] == "kb-口播-1.0.45"
    assert len(all_visible["releases"]) == 46
    assert all_visible["releases"][0]["version"] == "kb-口播-5.5"
    assert all_visible["releases"][-1]["version"] == "kb-口播-1.0"

    original_override_reader = release_service._latest_release_public_override

    def hide_one_release(conn, release_id):
        if release_id == "same_day_20":
            return {"is_visible": 0}
        return original_override_reader(conn, release_id)

    monkeypatch.setattr(
        release_service,
        "_latest_release_public_override",
        hide_one_release,
    )
    one_hidden = client.get("/api/changelog").json()
    assert one_hidden["version"] == "kb-口播-1.0.45"
    assert len(one_hidden["releases"]) == 45
    assert one_hidden["releases"][0]["version"] == "kb-口播-5.4"
    assert one_hidden["releases"][-1]["version"] == "kb-口播-1.0"

    with get_connection() as conn:
        newest_internal = conn.execute(
            "SELECT version FROM product_releases ORDER BY rowid DESC LIMIT 1"
        ).fetchone()["version"]
    assert newest_internal == "1.0.45"


def test_admin_auth_draft_lifecycle_public_current_and_pause_resume(release_client):
    client, _, _ = release_client
    assert client.get("/api/admin/releases").status_code == 401
    assert client.get("/api/admin/releases", headers={"x-test-role": "user"}).status_code == 403

    draft = _create(
        client,
        update_policy="recommended",
        online_commit="abc123",
        staging_percentage=30,
    )
    assert draft["status"] == "draft"
    assert draft["display_version"] == "kb-口播-1.5.2"
    assert draft["desktop_release"] is None

    patched = client.patch(
        f"/api/admin/releases/{draft['id']}",
        headers=_admin_headers(),
        json={"summary": "管理员修订后的统一日志", "actor_type": "codex", "reason": "按审查意见修改"},
    )
    assert patched.status_code == 200
    assert patched.json()["summary"] == "管理员修订后的统一日志"

    validated = _validate(client, draft["id"], "codex")
    assert validated["status"] == "validated"
    published = _publish(client, draft["id"], "codex")
    assert published["status"] == "published"
    assert published["release_date"]

    current = client.get("/api/releases/current").json()["release"]
    assert current["version"] == "1.5.2"
    assert "created_by_actor_id" not in current
    assert "validation" not in current

    paused = client.post(
        f"/api/admin/releases/{draft['id']}/pause",
        headers=_admin_headers(),
        json={"reason": "暂停灰度"},
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    policy = client.get(
        "/api/releases/policy?desktop_version=1.0.0&product_version=1.0.0&installation_id=test-a"
    ).json()
    assert policy["desktop_update_available"] is False
    assert policy["online_update_available"] is False
    assert policy["available"] is False
    assert policy["reason"] == "release_paused"

    resumed = client.post(
        f"/api/admin/releases/{draft['id']}/resume",
        headers=_admin_headers(),
        json={"reason": "恢复灰度"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "published"

    rollout = client.patch(
        f"/api/admin/releases/{draft['id']}/rollout",
        headers=_admin_headers(),
        json={
            "staging_percentage": 100,
            "update_policy": "required",
            "min_supported_desktop_version": "",
            "force_after": "2020-01-01T00:00:00+00:00",
            "force_scope": "local_features",
            "reason": "全量强制",
        },
    )
    assert rollout.status_code == 200
    assert rollout.json()["staging_percentage"] == 100

    audits = client.get(
        f"/api/admin/releases/audits?release_id={draft['id']}", headers=_admin_headers()
    ).json()
    assert audits["total"] == 7
    assert {item["action"] for item in audits["items"]} >= {
        "create_draft",
        "update_draft",
        "validate_release",
        "publish_release",
        "pause_release",
        "resume_release",
        "update_rollout",
    }
    assert {item["actor_type"] for item in audits["items"]} == {"admin"}


def test_semver_duplicate_and_published_identity_are_protected(release_client):
    client, _, _ = release_client
    invalid = client.post(
        "/api/admin/releases",
        headers=_admin_headers(),
        json={"version": "1.5", "title": "bad", "entries": [_entry()]},
    )
    assert invalid.status_code == 422

    release = _create(client)
    duplicate = client.post(
        "/api/admin/releases",
        headers=_admin_headers(),
        json={"version": "1.5.2", "title": "duplicate", "entries": [_entry()]},
    )
    assert duplicate.status_code == 409
    _validate(client, release["id"])
    _publish(client, release["id"])

    assert client.patch(
        f"/api/admin/releases/{release['id']}",
        headers=_admin_headers(),
        json={"title": "不允许覆盖"},
    ).status_code == 409
    assert client.delete(
        f"/api/admin/releases/{release['id']}", headers=_admin_headers()
    ).status_code == 409

    with get_connection() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE product_releases SET version = '9.9.9' WHERE id = ?", (release["id"],)
            )
        entry_id = conn.execute(
            "SELECT id FROM product_release_entries WHERE release_id = ?", (release["id"],)
        ).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM product_release_entries WHERE id = ?", (entry_id,))


def test_release_display_version_is_always_aligned_with_product_history(release_client):
    client, _, _ = release_client
    assert release_service.normalize_release_display_version("1.5.3", "1.5.3") == "kb-口播-1.5.3"
    assert (
        release_service.normalize_release_display_version(
            "1.5.1+baseline.1", "KB-AI 1.5.1（统一发布基线）"
        )
        == "kb-口播-1.5.1"
    )
    assert (
        release_service.normalize_release_display_version(
            "0.0.6+legacy.20260616", "kb-口播-1.5"
        )
        == "kb-口播-1.5"
    )
    release = _create(
        client,
        "1.5.2",
        display_version="KB-AI 1.5.2（统一发布基线）",
    )
    assert release["display_version"] == "kb-口播-1.5.2"

    version_only_patch = client.patch(
        f"/api/admin/releases/{release['id']}",
        headers=_admin_headers(),
        json={"version": "1.5.3", "reason": "调整草稿版本号"},
    )
    assert version_only_patch.status_code == 200, version_only_patch.text
    assert version_only_patch.json()["display_version"] == "kb-口播-1.5.3"

    # Simulate a draft created before display-name normalization was deployed.
    # Validation must compare the raw database snapshot. The public changelog
    # uses its own chronological label without changing that release identity.
    with get_connection() as conn:
        conn.execute(
            "UPDATE product_releases SET display_version = ? WHERE id = ?",
            ("KB-AI 1.5.3（统一发布基线）", release["id"]),
        )

    _validate(client, release["id"])
    _publish(client, release["id"])
    history = client.get("/api/changelog").json()
    assert history["releases"][0]["version"] == "kb-口播-1.0"
    assert release_service.get_current_release()["version"] == "1.5.3"


def test_replaced_online_release_can_be_withdrawn_without_losing_admin_audit(release_client):
    client, _, _ = release_client
    first = _create(client, "1.5.2")
    _validate(client, first["id"])
    _publish(client, first["id"])

    still_current = client.post(
        f"/api/admin/releases/{first['id']}/withdraw",
        headers=_admin_headers(),
        json={"reason": "encoding recovery"},
    )
    assert still_current.status_code == 409

    second = _create(client, "1.5.3", title="correct replacement")
    _validate(client, second["id"])
    _publish(client, second["id"])
    assert client.get(
        f"/api/admin/releases/{first['id']}", headers=_admin_headers()
    ).json()["status"] == "replaced"

    missing_reason = client.post(
        f"/api/admin/releases/{first['id']}/withdraw",
        headers=_admin_headers(),
        json={"reason": ""},
    )
    assert missing_reason.status_code == 422

    withdrawn = client.post(
        f"/api/admin/releases/{first['id']}/withdraw",
        headers=_admin_headers(),
        json={"actor_type": "codex", "reason": "published text was irrecoverably corrupted"},
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "replaced"
    assert withdrawn.json()["withdrawn_at"]
    assert withdrawn.json()["entries"]

    public_history = client.get("/api/changelog").json()
    assert [release["version"] for release in public_history["releases"]] == [
        "kb-口播-1.0"
    ]
    current = client.get("/api/releases/current").json()["release"]
    assert current["id"] == second["id"]
    assert client.post(
        "/api/releases/events",
        json={"to_version": "1.5.2", "event": "update_detected"},
    ).status_code == 422

    listed = client.get("/api/admin/releases", headers=_admin_headers()).json()["items"]
    historical = next(item for item in listed if item["id"] == first["id"])
    assert historical["withdrawn_at"]
    audits = client.get(
        f"/api/admin/releases/audits?release_id={first['id']}", headers=_admin_headers()
    ).json()["items"]
    withdrawal = next(item for item in audits if item["action"] == "withdraw_release")
    assert withdrawal["reason"] == "published text was irrecoverably corrupted"
    assert withdrawal["before"]["withdrawn_at"] == ""
    assert withdrawal["after"]["withdrawn_at"]

    repeated = client.post(
        f"/api/admin/releases/{first['id']}/withdraw",
        headers=_admin_headers(),
        json={"reason": "repeat"},
    )
    assert repeated.status_code == 409

    with get_connection() as conn:
        entry_id = conn.execute(
            "SELECT id FROM product_release_entries WHERE release_id = ?", (first["id"],)
        ).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM product_release_entries WHERE id = ?", (entry_id,))


def test_release_with_desktop_artifact_cannot_be_withdrawn(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "KB-AI-Desktop-Setup-1.5.2.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"signed-installer" * 4096)
    _write_latest_yml(metadata, installer, "1.5.2")
    first = _create(client, "1.5.2", contains_desktop_update=True)
    artifact = client.put(
        f"/api/admin/releases/{first['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "1.5.2",
            "installer_path": installer.name,
            "installer_url": "/downloads/desktop/windows/latest",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
            "signature_status": "valid",
        },
    )
    assert artifact.status_code == 200
    _validate(client, first["id"])
    _publish(client, first["id"])
    second = _create(client, "1.5.3")
    _validate(client, second["id"])
    _publish(client, second["id"])

    response = client.post(
        f"/api/admin/releases/{first['id']}/withdraw",
        headers=_admin_headers(),
        json={"reason": "must retain updater history"},
    )
    assert response.status_code == 409


def test_desktop_artifact_is_hashed_not_stored_and_old_client_jumps_to_latest(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "KB-AI-Desktop-Setup-1.5.2.exe"
    blockmap = artifact_dir / "KB-AI-Desktop-Setup-1.5.2.exe.blockmap"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"signed-installer" * 4096)
    blockmap.write_bytes(b"blockmap-v1")
    _write_latest_yml(metadata, installer, "1.5.2")
    release = _create(
        client,
        contains_desktop_update=True,
        update_policy="required",
        min_supported_desktop_version="1.5.1",
        staging_percentage=0,
    )
    artifact_response = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "1.5.2",
            "installer_path": installer.name,
            "installer_url": "/downloads/desktop/windows/latest",
            "blockmap_path": blockmap.name,
            "blockmap_url": f"/downloads/desktop/windows/{blockmap.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
            "signature_status": "valid",
            "signer_subject": "KB AI",
            "desktop_commit": "desktop123",
            "reason": "登记已构建产物",
        },
    )
    assert artifact_response.status_code == 200, artifact_response.text
    validated = _validate(client, release["id"])
    desktop = validated["desktop_release"]
    assert desktop["installer_size"] == installer.stat().st_size
    assert desktop["installer_sha256"] == hashlib.sha256(installer.read_bytes()).hexdigest()
    assert desktop["validation"]["desktop_artifact_checked"] is True
    _publish(client, release["id"])

    public = client.get("/api/releases/current").json()["release"]
    public_desktop = public["desktop_release"]
    assert public_desktop["installer_url"] == "/downloads/desktop/windows/latest"
    assert "installer_path" not in public_desktop
    assert "blockmap_path" not in public_desktop
    assert "signer_subject" not in public_desktop

    policy = client.get(
        "/api/releases/policy",
        params={"desktop_version": "0.1.0", "installation_id": "old-install"},
    ).json()
    assert policy["desktop_update_available"] is True
    assert policy["target_desktop_version"] == "1.5.2"
    assert policy["required"] is True
    assert policy["effective_policy"] == "required"
    assert policy["staging_eligible"] is False
    assert policy["minimum_version_rollout_override"] is True

    immutable = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={"desktop_version": "1.5.2", "installer_path": installer.name},
    )
    assert immutable.status_code == 409
    with get_connection() as conn:
        assert conn.execute(
            "SELECT length(installer_path), installer_size FROM desktop_releases WHERE release_id = ?",
            (release["id"],),
        ).fetchone()[1] == installer.stat().st_size
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE desktop_releases SET installer_filename = 'other.exe' WHERE release_id = ?",
                (release["id"],),
            )


def test_release_replacement_update_event_privacy_and_append_only_audit(release_client):
    client, _, _ = release_client
    first = _create(client, "2.0.0")
    _validate(client, first["id"])
    _publish(client, first["id"])
    second = _create(client, "2.0.1", entries=[_entry("修复升级流程")])
    _validate(client, second["id"])
    _publish(client, second["id"])
    assert client.get(f"/api/admin/releases/{first['id']}", headers=_admin_headers()).json()["status"] == "replaced"
    assert client.get("/api/releases/current").json()["release"]["version"] == "2.0.1"

    event = client.post(
        "/api/releases/events",
        json={
            "installation_id": "device-secret-id",
            "from_version": "1.5.2",
            "to_version": "2.0.1",
            "event": "install_failed",
            "error_code": "E_INSTALL",
            "error_summary": "installer exited with code 1",
        },
    )
    assert event.status_code == 202
    event_stats = client.get(
        "/api/admin/releases/update-events?to_version=2.0.1", headers=_admin_headers()
    )
    assert event_stats.status_code == 200
    assert event_stats.json()["counts"] == {"install_failed": 1}
    assert event_stats.json()["installation_success_rate"] == 0.0
    with get_connection() as conn:
        stored = conn.execute("SELECT * FROM desktop_update_events").fetchone()
        assert stored["installation_id_hash"] == hashlib.sha256(b"device-secret-id").hexdigest()
        assert "device-secret-id" not in json.dumps(dict(stored))
        audit_id = conn.execute("SELECT id FROM desktop_release_audits LIMIT 1").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE desktop_release_audits SET action = 'tampered' WHERE id = ?", (audit_id,))
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM desktop_release_audits WHERE id = ?", (audit_id,))


def test_online_only_release_still_offers_latest_desktop_binary_to_very_old_client(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-2.1.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop-2.1.0")
    _write_latest_yml(metadata, installer, "2.1.0")
    desktop_product = _create(client, "2.1.0", contains_desktop_update=True)
    artifact = client.put(
        f"/api/admin/releases/{desktop_product['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "2.1.0",
            "installer_path": installer.name,
            "installer_url": "/downloads/desktop/windows/desktop-2.1.0.exe",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert artifact.status_code == 200
    _validate(client, desktop_product["id"])
    _publish(client, desktop_product["id"])

    online_only = _create(client, "2.1.1", contains_desktop_update=False)
    _validate(client, online_only["id"])
    _publish(client, online_only["id"])

    current = client.get("/api/releases/current").json()
    assert current["release"]["version"] == "2.1.1"
    assert current["release"]["desktop_release"] is None
    assert current["latest_desktop_release"]["desktop_version"] == "2.1.0"
    assert "installer_path" not in current["latest_desktop_release"]

    policy = client.get(
        "/api/releases/policy",
        params={"desktop_version": "1.0.0", "product_version": "2.1.0", "installation_id": "old"},
    ).json()
    assert policy["online_update_available"] is True
    assert policy["desktop_update_available"] is True
    assert policy["target_product_version"] == "2.1.1"
    assert policy["target_desktop_version"] == "2.1.0"


def test_online_only_release_does_not_override_desktop_owner_rollout_policy(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-2.2.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop-2.2.0")
    _write_latest_yml(metadata, installer, "2.2.0")
    desktop_product = _create(
        client,
        "2.2.0",
        contains_desktop_update=True,
        staging_percentage=0,
        update_policy="required",
        force_scope="client",
    )
    artifact = client.put(
        f"/api/admin/releases/{desktop_product['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "2.2.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert artifact.status_code == 200
    _validate(client, desktop_product["id"])
    _publish(client, desktop_product["id"])

    online_only = _create(client, "2.2.1", contains_desktop_update=False)
    _validate(client, online_only["id"])
    _publish(client, online_only["id"])

    policy = client.get(
        "/api/releases/policy",
        params={
            "desktop_version": "1.0.0",
            "product_version": "2.2.0",
            "installation_id": "not-in-zero-percent",
        },
    ).json()
    assert policy["online_update_available"] is True
    assert policy["desktop_update_available"] is False
    assert policy["staging_percentage"] == 0
    assert policy["configured_policy"] == "required"
    assert policy["effective_policy"] == "recommended"
    assert policy["force_scope"] == "client"
    assert policy["reason"] == "outside_staging_rollout"


def test_replaced_desktop_owner_can_be_revoked_and_resumed(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-2.3.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop-2.3.0")
    _write_latest_yml(metadata, installer, "2.3.0")
    desktop_product = _create(client, "2.3.0", contains_desktop_update=True)
    artifact = client.put(
        f"/api/admin/releases/{desktop_product['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "2.3.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert artifact.status_code == 200
    _validate(client, desktop_product["id"])
    _publish(client, desktop_product["id"])

    online_only = _create(client, "2.3.1", contains_desktop_update=False)
    _validate(client, online_only["id"])
    _publish(client, online_only["id"])
    historical = client.get(
        f"/api/admin/releases/{desktop_product['id']}",
        headers=_admin_headers(),
    ).json()
    assert historical["status"] == "replaced"

    revoked = client.post(
        f"/api/admin/releases/{desktop_product['id']}/pause",
        headers=_admin_headers(),
        json={"reason": "revoke faulty historical desktop binary"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "replaced"
    assert revoked.json()["paused_at"]
    assert client.get("/api/releases/current").json()["latest_desktop_release"] is None

    resumed = client.post(
        f"/api/admin/releases/{desktop_product['id']}/resume",
        headers=_admin_headers(),
        json={"reason": "artifact verified safe again"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "replaced"
    assert resumed.json()["paused_at"] == ""
    current = client.get("/api/releases/current").json()
    assert current["latest_desktop_release"]["desktop_version"] == "2.3.0"


def test_bad_artifact_hash_fails_validation_without_changing_draft(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "bad-hash.exe"
    installer.write_bytes(b"real bytes")
    release = _create(client, contains_desktop_update=True)
    registered = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "1.5.2",
            "installer_path": installer.name,
            "installer_sha256": "0" * 64,
        },
    )
    assert registered.status_code == 200
    failed = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "校验坏文件"},
    )
    assert failed.status_code == 422
    assert "SHA-256" in failed.json()["detail"]
    assert client.get(
        f"/api/admin/releases/{release['id']}", headers=_admin_headers()
    ).json()["status"] == "draft"


def test_release_artifact_urls_signature_claims_and_minimum_version_are_hardened(
    release_client,
    monkeypatch,
):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-3.0.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop-3")
    _write_latest_yml(metadata, installer, "3.0.0")
    release = _create(
        client,
        "3.0.0",
        contains_desktop_update=True,
        min_supported_desktop_version="3.0.1",
    )
    unsafe = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "3.0.0",
            "installer_path": installer.name,
            "installer_url": "https://attacker.invalid/desktop.exe",
        },
    )
    assert unsafe.status_code == 422
    artifact = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "3.0.0",
            "installer_path": installer.name,
            "installer_url": "/downloads/desktop/windows/desktop-3.0.0.exe",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
            "signature_status": "valid",
            "signer_subject": "untrusted browser claim",
        },
    )
    assert artifact.status_code == 200
    rejected_minimum = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "minimum exceeds offered binary"},
    )
    assert rejected_minimum.status_code == 422
    assert "cannot exceed" in rejected_minimum.json()["detail"]
    stored = artifact.json()["desktop_release"]
    assert stored["signature_status"] == "unknown"
    assert stored["signer_subject"] == ""

    patched = client.patch(
        f"/api/admin/releases/{release['id']}",
        headers=_admin_headers(),
        json={"min_supported_desktop_version": "3.0.0"},
    )
    assert patched.status_code == 200
    key_id, private_key = _configure_detached_signing(monkeypatch)
    monkeypatch.delenv("APP_DESKTOP_RELEASE_TRUST_MODE", raising=False)
    _write_detached_latest_yml(
        metadata,
        installer,
        "3.0.0",
        key_id=key_id,
        private_key=private_key,
    )
    monkeypatch.setenv("APP_ENV", "production")
    signature_failure = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "production verifier is required"},
    )
    assert signature_failure.status_code == 503
    assert "signer identity is not configured" in signature_failure.json()["detail"]

    monkeypatch.setenv("APP_DESKTOP_EXPECTED_SIGNER_SUBJECT", "CN=KB AI Software Ltd")
    monkeypatch.setattr(
        release_service,
        "_verify_windows_signature",
        lambda _path: {"status": "invalid", "method": "test-authenticode"},
    )
    invalid_signature = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "production signature itself is required"},
    )
    assert invalid_signature.status_code == 422
    assert "locally verified" in invalid_signature.json()["detail"]


def test_detached_ed25519_release_requires_explicit_approval_and_never_forces_update(
    release_client,
    monkeypatch,
):
    client, artifact_dir, _ = release_client
    key_id, private_key = _configure_detached_signing(monkeypatch)
    installer = artifact_dir / "KB-AI-Desktop-Setup-5.0.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(_minimal_unsigned_pe(b"unsigned-but-detached-signed-installer" * 1024))
    _write_detached_latest_yml(
        metadata,
        installer,
        "5.0.0",
        key_id=key_id,
        private_key=private_key,
    )
    release = _create(
        client,
        "5.0.0",
        contains_desktop_update=True,
        update_policy="recommended",
    )
    artifact = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "5.0.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert artifact.status_code == 200, artifact.text
    assert artifact.json()["desktop_release"]["trust_mode"] == "detached_ed25519"
    assert artifact.json()["desktop_release"]["unsigned_approval_required"] is True

    missing_approval = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "operator reviewed unsigned release"},
    )
    assert missing_approval.status_code == 422
    assert "exactly match" in missing_approval.json()["detail"]
    missing_reason = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"approve_unsigned_desktop_version": "5.0.0", "reason": "  "},
    )
    assert missing_reason.status_code == 422
    assert "non-empty reason" in missing_reason.json()["detail"]

    validated_response = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={
            "approve_unsigned_desktop_version": "5.0.0",
            "reason": "operator reviewed unsigned release 5.0.0",
        },
    )
    assert validated_response.status_code == 200, validated_response.text
    validated = validated_response.json()
    desktop = validated["desktop_release"]
    assert desktop["signature_status"] == "unsigned"
    assert desktop["validation"]["trust_mode"] == "detached_ed25519"
    evidence = desktop["validation"]["signature_verification"]
    assert evidence["detached_signature_valid"] is True
    assert evidence["verified_key_ids"] == [key_id]
    assert evidence["payload_schema"] == "kb-ai-desktop-update/v1"
    approval_evidence = desktop["validation"]["unsigned_desktop_approval"]
    assert approval_evidence["desktop_version"] == "5.0.0"
    assert approval_evidence["actor_type"] == "admin"
    assert approval_evidence["actor_id"] == "admin-id"
    assert approval_evidence["actor_name"] == "admin-operator"
    assert approval_evidence["approved_at"]

    rejected_publish = client.post(
        f"/api/admin/releases/{release['id']}/publish",
        headers=_admin_headers(),
        json={"reason": "publish without repeated exact approval"},
    )
    assert rejected_publish.status_code == 422
    assert "exactly match" in rejected_publish.json()["detail"]
    published_response = client.post(
        f"/api/admin/releases/{release['id']}/publish",
        headers=_admin_headers(),
        json={
            "approve_unsigned_desktop_version": "5.0.0",
            "reason": "publish approved unsigned release 5.0.0",
        },
    )
    assert published_response.status_code == 200, published_response.text
    publish_approval = published_response.json()["validation"]["publish_revalidation"][
        "unsigned_desktop_approval"
    ]
    assert publish_approval["desktop_version"] == "5.0.0"
    assert publish_approval["actor_id"] == "admin-id"

    required = client.patch(
        f"/api/admin/releases/{release['id']}/rollout",
        headers=_admin_headers(),
        json={"update_policy": "required", "reason": "must remain non-forcing"},
    )
    assert required.status_code == 422
    minimum = client.patch(
        f"/api/admin/releases/{release['id']}/rollout",
        headers=_admin_headers(),
        json={"min_supported_desktop_version": "5.0.0", "reason": "must remain non-forcing"},
    )
    assert minimum.status_code == 422

    policy = client.get(
        "/api/releases/policy",
        params={"desktop_version": "4.0.0", "installation_id": "detached-client"},
    ).json()
    assert policy["desktop_update_available"] is True
    assert policy["required"] is False
    assert policy["effective_policy"] == "recommended"

    monkeypatch.setenv("APP_DESKTOP_RELEASE_TRUST_MODE", "authenticode")
    current = client.get("/api/releases/current").json()
    assert current["release"]["desktop_release"] is None
    assert current["latest_desktop_release"] is None
    hidden_policy = client.get(
        "/api/releases/policy",
        params={"desktop_version": "4.0.0", "installation_id": "detached-client"},
    ).json()
    assert hidden_policy["desktop_update_available"] is False


def test_detached_mode_does_not_treat_an_online_only_release_as_unsigned_desktop(
    release_client,
    monkeypatch,
):
    client, _, _ = release_client
    _configure_detached_signing(monkeypatch)
    release = _create(
        client,
        "5.0.1",
        contains_desktop_update=False,
        update_policy="required",
    )

    validated = _validate(client, release["id"])
    published = _publish(client, release["id"])

    assert validated["status"] == "validated"
    assert published["status"] == "published"
    assert published["desktop_release"] is None
    assert published["update_policy"] == "required"


def test_detached_ed25519_rejects_tampering_and_invalid_trust_configuration(
    monkeypatch,
    tmp_path: Path,
):
    key_id, private_key = _configure_detached_signing(monkeypatch)
    installer = tmp_path / "KB-AI-Desktop-Setup-6.0.0.exe"
    metadata = tmp_path / "latest.yml"
    installer.write_bytes(_minimal_unsigned_pe(b"detached release"))
    _write_detached_latest_yml(
        metadata,
        installer,
        "6.0.0",
        key_id=key_id,
        private_key=private_key,
    )
    document = release_service._load_updater_metadata(metadata)
    document["kbSignatures"][0]["signature"] = base64.urlsafe_b64encode(
        private_key.sign(b"different payload")
    ).decode("ascii").rstrip("=")
    digest = hashlib.sha512(installer.read_bytes()).hexdigest()
    with pytest.raises(release_service.ReleaseServiceError, match="signature is invalid"):
        release_service._verify_detached_ed25519_metadata(
            document,
            desktop_version="6.0.0",
            installer_name=installer.name,
            installer_size=installer.stat().st_size,
            installer_sha512=digest,
        )

    document = release_service._load_updater_metadata(metadata)
    decoded_payload = release_service._decode_base64url_no_padding(
        document["kbSignedPayload"], field="kbSignedPayload", max_bytes=4096
    )
    document["kbSignedPayload"] = base64.urlsafe_b64encode(
        decoded_payload + b" "
    ).decode("ascii").rstrip("=")
    with pytest.raises(release_service.ReleaseServiceError, match="exact canonical"):
        release_service._verify_detached_ed25519_metadata(
            document,
            desktop_version="6.0.0",
            installer_name=installer.name,
            installer_size=installer.stat().st_size,
            installer_sha512=digest,
        )

    signed_pe = bytearray(_minimal_unsigned_pe())
    optional_offset = 0x80 + 24
    struct.pack_into("<II", signed_pe, optional_offset + 112 + (4 * 8), 400, 32)
    signed_pe_path = tmp_path / "signed.exe"
    signed_pe_path.write_bytes(signed_pe)
    with pytest.raises(release_service.ReleaseServiceError, match="strictly unsigned"):
        release_service._verify_pe_certificate_directory_is_empty(signed_pe_path)

    monkeypatch.setenv("APP_DESKTOP_RELEASE_TRUST_MODE", "hash_only")
    with pytest.raises(release_service.ReleaseServiceError, match="must be authenticode or detached_ed25519"):
        release_service._desktop_release_trust_mode()


def test_validate_task_propagates_unsigned_version_approval(release_client, monkeypatch):
    client, _, _ = release_client
    observed: dict[str, object] = {}

    class Manager:
        def submit(self, *args, **kwargs):
            observed["args"] = args
            observed["kwargs"] = kwargs
            return "release-validation-task"

    monkeypatch.setattr(releases, "get_task_manager", lambda: Manager())
    response = client.post(
        "/api/admin/releases/release-test/validate-task",
        headers=_admin_headers(),
        json={
            "reason": "approve queued validation",
            "approve_unsigned_desktop_version": "7.0.0",
        },
    )
    assert response.status_code == 202, response.text
    assert observed["args"][-1] == "7.0.0"


def test_linux_authenticode_verification_uses_trusted_ca_and_records_signer(
    monkeypatch,
    tmp_path: Path,
):
    installer = tmp_path / "signed-installer.exe"
    installer.write_bytes(b"signed fixture")
    ca_file = tmp_path / "trusted-ca.pem"
    ca_file.write_text("test trust bundle", encoding="utf-8")
    observed: dict[str, object] = {}

    monkeypatch.setenv("APP_DESKTOP_SIGNATURE_CA_FILE", str(ca_file))
    monkeypatch.setattr(release_service.shutil, "which", lambda name: "/usr/bin/osslsigncode")
    monkeypatch.setattr(release_service, "_osslsigncode_runtime_status", lambda verifier: (True, "2.13"))

    def fake_run(command, **kwargs):
        observed["command"] = command
        observed["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            command,
            0,
            stdout="Signature verification: ok\nSigner #0:\n  Subject: CN=KB AI Software Ltd\n",
            stderr="",
        )

    monkeypatch.setattr(release_service.subprocess, "run", fake_run)
    result = release_service._verify_windows_signature_with_osslsigncode(installer)

    assert result == {
        "status": "valid",
        "method": "osslsigncode",
        "signer_subject": "CN=KB AI Software Ltd",
    }
    assert observed["command"] == [
        "/usr/bin/osslsigncode",
        "verify",
        "-CAfile",
        str(ca_file.resolve()),
        "-TSA-CAfile",
        str(ca_file.resolve()),
        "-in",
        str(installer),
    ]
    assert observed["kwargs"] == {
        "check": False,
        "capture_output": True,
        "text": True,
        "timeout": 60,
    }


def test_linux_authenticode_verification_fails_closed(monkeypatch, tmp_path: Path):
    installer = tmp_path / "unsigned-installer.exe"
    installer.write_bytes(b"unsigned fixture")
    ca_file = tmp_path / "trusted-ca.pem"
    ca_file.write_text("test trust bundle", encoding="utf-8")
    monkeypatch.setenv("APP_DESKTOP_SIGNATURE_CA_FILE", str(ca_file))
    monkeypatch.setattr(release_service.shutil, "which", lambda name: "/usr/bin/osslsigncode")
    monkeypatch.setattr(release_service, "_osslsigncode_runtime_status", lambda verifier: (True, "2.13"))
    monkeypatch.setattr(
        release_service.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            1,
            stdout="Signature verification: failed\n",
            stderr="Failed to verify signature",
        ),
    )

    rejected = release_service._verify_windows_signature_with_osslsigncode(installer)
    assert rejected["status"] == "invalid"
    assert rejected["method"] == "osslsigncode"
    assert "exit 1" in rejected["detail"]

    monkeypatch.setenv("APP_DESKTOP_SIGNATURE_CA_FILE", str(tmp_path / "missing.pem"))
    monkeypatch.setattr(release_service.Path, "is_file", lambda self: False)
    unavailable = release_service._verify_windows_signature_with_osslsigncode(installer)
    assert unavailable == {
        "status": "unavailable",
        "method": "osslsigncode",
        "detail": "trusted CA bundle unavailable",
    }


def test_linux_authenticode_pins_the_leaf_certificate_thumbprint(monkeypatch, tmp_path: Path):
    installer = tmp_path / "signed-installer.exe"
    installer.write_bytes(b"signed fixture")
    ca_file = tmp_path / "trusted-ca.pem"
    ca_file.write_text("test trust bundle", encoding="utf-8")
    expected = "AB" * 20
    observed: dict[str, object] = {}
    monkeypatch.setenv("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", "true")
    monkeypatch.setenv("APP_DESKTOP_SIGNATURE_CA_FILE", str(ca_file))
    monkeypatch.setenv("APP_DESKTOP_EXPECTED_SIGNER_SHA1", expected)
    monkeypatch.setattr(release_service.shutil, "which", lambda name: "/usr/bin/osslsigncode")
    monkeypatch.setattr(release_service, "_osslsigncode_runtime_status", lambda verifier: (True, "2.13"))

    def fake_run(command, **kwargs):
        observed["command"] = command
        return subprocess.CompletedProcess(
            command,
            0,
            stdout="Signer #0:\n  Subject: /CN=KB AI Software Ltd\nLeaf hash match: ok\n",
            stderr="",
        )

    monkeypatch.setattr(release_service.subprocess, "run", fake_run)
    result = release_service._verify_windows_signature_with_osslsigncode(installer)

    assert result["status"] == "valid"
    assert result["signer_thumbprint"] == expected
    assert result["identity_pinned"] is True
    command = observed["command"]
    assert command[command.index("-require-leaf-hash") + 1] == f"sha1:{expected}"
    release_service._enforce_expected_signer(result)


def test_linux_authenticode_rejects_vulnerable_osslsigncode(monkeypatch, tmp_path: Path):
    installer = tmp_path / "untrusted-installer.exe"
    installer.write_bytes(b"untrusted fixture")
    monkeypatch.setattr(release_service.shutil, "which", lambda name: "/usr/bin/osslsigncode")
    monkeypatch.setattr(
        release_service.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            stdout="osslsigncode 2.8, OpenSSL 3.0\n",
            stderr="",
        ),
    )

    result = release_service._verify_windows_signature_with_osslsigncode(installer)

    assert result["status"] == "unavailable"
    assert "below the secure minimum 2.12" in result["detail"]


def test_production_signature_identity_is_pinned(monkeypatch):
    monkeypatch.setenv("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", "true")
    monkeypatch.setenv("APP_DESKTOP_EXPECTED_SIGNER_SUBJECT", "CN=KB AI Software Ltd")
    monkeypatch.delenv("APP_DESKTOP_EXPECTED_SIGNER_SHA1", raising=False)

    release_service._enforce_expected_signer(
        {"status": "valid", "signer_subject": "CN=KB AI Software Ltd"}
    )
    with pytest.raises(release_service.ReleaseServiceError, match="subject") as rejected:
        release_service._enforce_expected_signer(
            {"status": "valid", "signer_subject": "CN=Different Publisher"}
        )
    assert rejected.value.status_code == 422

    monkeypatch.delenv("APP_DESKTOP_EXPECTED_SIGNER_SUBJECT", raising=False)
    with pytest.raises(release_service.ReleaseServiceError, match="not configured") as missing:
        release_service._enforce_expected_signer({"status": "valid"})
    assert missing.value.status_code == 503


def test_updater_metadata_binds_hash_and_size_to_the_matching_file_entry(tmp_path: Path):
    installer = tmp_path / "KB-AI-Desktop-Setup-9.0.0.exe"
    metadata = tmp_path / "latest.yml"
    installer.write_bytes(b"signed installer fixture")
    digest = hashlib.sha512(installer.read_bytes()).hexdigest()
    digest_base64 = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
    wrong_base64 = base64.b64encode(hashlib.sha512(b"wrong file").digest()).decode("ascii")
    desktop = {
        "desktop_version": "9.0.0",
        "installer_path": str(installer),
        "installer_size": installer.stat().st_size,
    }
    metadata.write_text(
        "\n".join(
            (
                "version: 9.0.0",
                "files:",
                f"  - url: {installer.name}",
                f"    sha512: {wrong_base64}",
                f"    size: {installer.stat().st_size}",
                "  - url: unrelated.exe",
                f"    sha512: {digest_base64}",
                f"    size: {installer.stat().st_size}",
                f"path: {installer.name}",
                f"sha512: {digest_base64}",
                "",
            )
        ),
        encoding="utf-8",
    )
    with pytest.raises(release_service.ReleaseServiceError, match="exactly one full installer"):
        release_service._validate_metadata_coherence(metadata, desktop, digest)

    _write_latest_yml(metadata, installer, "9.0.0")
    content = metadata.read_text(encoding="utf-8").replace(
        f"size: {installer.stat().st_size}",
        f"size: {installer.stat().st_size + 1}",
    )
    metadata.write_text(content, encoding="utf-8")
    with pytest.raises(release_service.ReleaseServiceError, match="size does not match"):
        release_service._validate_metadata_coherence(metadata, desktop, digest)

    _write_latest_yml(metadata, installer, "9.0.0")
    web_installer_document = release_service._load_updater_metadata(metadata)
    web_installer_document["packages"] = {
        "x64": {
            "path": "untrusted-package.7z",
            "sha512": digest_base64,
        }
    }
    with pytest.raises(release_service.ReleaseServiceError, match="web-installer packages"):
        release_service._validate_metadata_coherence(
            metadata,
            desktop,
            digest,
            document=web_installer_document,
        )

    _write_latest_yml(metadata, installer, "9.0.0")
    privilege_document = release_service._load_updater_metadata(metadata)
    privilege_document["files"][0]["isAdminRightsRequired"] = True
    with pytest.raises(release_service.ReleaseServiceError, match="only url, sha512, and size"):
        release_service._validate_metadata_coherence(
            metadata,
            desktop,
            digest,
            document=privilege_document,
        )


def test_production_desktop_artifact_path_and_url_share_one_configured_root(
    monkeypatch,
    tmp_path: Path,
):
    artifact_root = tmp_path / "public-downloads" / "desktop" / "update"
    artifact_root.mkdir(parents=True)
    installer = artifact_root / "KB-AI-Desktop-Setup-1.5.2.exe"
    installer.write_bytes(b"installer")
    monkeypatch.setenv("APP_DESKTOP_RELEASE_DIR", str(artifact_root))
    monkeypatch.setenv(
        "APP_DESKTOP_RELEASE_URL_PREFIX",
        "/downloads/desktop/windows/update",
    )

    resolved = release_service._resolve_artifact_path(installer.name, required=True)
    served_url = release_service._validate_served_url(
        "/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.2.exe",
        path=resolved,
        kind="installer",
        required=True,
    )

    assert resolved == installer.resolve()
    assert served_url == "/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.2.exe"


def test_publish_order_and_update_event_idempotency_are_enforced(release_client, monkeypatch):
    client, _, _ = release_client
    first = _create(client, "4.0.0")
    _validate(client, first["id"])
    _publish(client, first["id"])

    older = _create(client, "3.9.9")
    _validate(client, older["id"])
    rejected = client.post(
        f"/api/admin/releases/{older['id']}/publish",
        headers=_admin_headers(),
        json={"reason": "must not roll back"},
    )
    assert rejected.status_code == 409

    monkeypatch.setenv("APP_DESKTOP_EVENT_HMAC_KEY", "test-event-secret")
    payload = {
        "installation_id": "unique-device",
        "from_version": "3.9.9",
        "to_version": "4.0.0",
        "event": "install_succeeded",
        "occurred_at": "2026-07-19T00:00:00+00:00",
    }
    first_event = client.post("/api/releases/events", json=payload)
    duplicate = client.post("/api/releases/events", json=payload)
    assert first_event.status_code == 202
    assert duplicate.status_code == 202
    assert duplicate.json()["idempotent"] is True
    assert duplicate.json()["id"] == first_event.json()["id"]
    assert client.post(
        "/api/releases/events",
        json={**payload, "to_version": "9.9.9", "event": "update_detected"},
    ).status_code == 422
    with get_connection() as conn:
        stored = conn.execute("SELECT installation_id_hash FROM desktop_update_events").fetchone()[0]
    expected = hmac.new(
        b"test-event-secret", b"installation:unique-device", hashlib.sha256
    ).hexdigest()
    assert stored == expected


def test_real_electron_builder_base64_sha512_is_required_and_cross_checked(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "KB-AI-Desktop-Setup-5.0.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"signed desktop fixture" * 512)
    release = _create(client, "5.0.0", contains_desktop_update=True)

    without_metadata = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "5.0.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
        },
    )
    assert without_metadata.status_code == 200
    missing = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "metadata is a hard gate"},
    )
    assert missing.status_code == 422
    assert "latest.yml is required" in missing.json()["detail"]

    wrong_digest = base64.b64encode(hashlib.sha512(b"other installer").digest()).decode("ascii")
    metadata.write_text(
        f"version: 5.0.0\npath: {installer.name}\nsha512: {wrong_digest}\n",
        encoding="utf-8",
    )
    with_metadata = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "5.0.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert with_metadata.status_code == 200
    mismatch = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "reject wrong channel manifest"},
    )
    assert mismatch.status_code == 422
    assert "SHA-512" in mismatch.json()["detail"]

    _write_latest_yml(metadata, installer, "5.0.0")
    validated = _validate(client, release["id"])
    assert validated["validation"]["metadata"]["installer_sha512_matched"] is True


def test_paused_desktop_binary_is_not_reenabled_by_later_online_only_release(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-6.0.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop-6.0.0")
    _write_latest_yml(metadata, installer, "6.0.0")
    desktop_release = _create(client, "6.0.0", contains_desktop_update=True)
    registered = client.put(
        f"/api/admin/releases/{desktop_release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "6.0.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert registered.status_code == 200
    _validate(client, desktop_release["id"])
    _publish(client, desktop_release["id"])
    paused = client.post(
        f"/api/admin/releases/{desktop_release['id']}/pause",
        headers=_admin_headers(),
        json={"reason": "desktop rollback"},
    )
    assert paused.status_code == 200

    online_release = _create(client, "6.0.1", contains_desktop_update=False)
    _validate(client, online_release["id"])
    _publish(client, online_release["id"])

    current = client.get("/api/releases/current").json()
    assert current["release"]["version"] == "6.0.1"
    assert current["latest_desktop_release"] is None
    policy = client.get(
        "/api/releases/policy",
        params={
            "desktop_version": "1.0.0",
            "product_version": "6.0.0",
            "installation_id": "old-client",
        },
    ).json()
    assert policy["online_update_available"] is True
    assert policy["desktop_update_available"] is False
    assert policy["target_desktop_version"] == ""


def test_desktop_auto_update_rejects_non_stable_channel(release_client):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-7.0.0-beta.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop beta fixture")
    _write_latest_yml(metadata, installer, "7.0.0")
    release = _create(
        client,
        "7.0.0",
        channel="beta",
        contains_desktop_update=True,
    )
    registered = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "7.0.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert registered.status_code == 200

    rejected = client.post(
        f"/api/admin/releases/{release['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "desktop updater is stable-only"},
    )
    assert rejected.status_code == 422
    assert "stable channel" in rejected.json()["detail"]


def test_desktop_version_cannot_move_backwards_across_product_releases(release_client):
    client, artifact_dir, _ = release_client
    metadata = artifact_dir / "latest.yml"
    first_installer = artifact_dir / "desktop-8.0.0.exe"
    first_installer.write_bytes(b"desktop 8.0.0 fixture")
    _write_latest_yml(metadata, first_installer, "8.0.0")
    first = _create(client, "8.0.0", contains_desktop_update=True)
    registered_first = client.put(
        f"/api/admin/releases/{first['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "8.0.0",
            "installer_path": first_installer.name,
            "installer_url": f"/downloads/desktop/windows/{first_installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert registered_first.status_code == 200
    _validate(client, first["id"])
    _publish(client, first["id"])

    older_installer = artifact_dir / "desktop-7.9.9.exe"
    older_installer.write_bytes(b"desktop 7.9.9 fixture")
    _write_latest_yml(metadata, older_installer, "7.9.9")
    next_product = _create(client, "8.0.1", contains_desktop_update=True)
    registered_older = client.put(
        f"/api/admin/releases/{next_product['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "7.9.9",
            "installer_path": older_installer.name,
            "installer_url": f"/downloads/desktop/windows/{older_installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert registered_older.status_code == 200

    rejected = client.post(
        f"/api/admin/releases/{next_product['id']}/validate",
        headers=_admin_headers(),
        json={"reason": "desktop downgrade must be blocked"},
    )
    assert rejected.status_code == 409
    assert "desktop release version" in rejected.json()["detail"]


def test_publish_revalidates_large_artifact_without_holding_sqlite_write_lock(
    release_client,
    monkeypatch,
):
    client, artifact_dir, _ = release_client
    installer = artifact_dir / "desktop-8.1.0.exe"
    metadata = artifact_dir / "latest.yml"
    installer.write_bytes(b"desktop 8.1.0 fixture")
    _write_latest_yml(metadata, installer, "8.1.0")
    release = _create(client, "8.1.0", contains_desktop_update=True)
    registered = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "8.1.0",
            "installer_path": installer.name,
            "installer_url": f"/downloads/desktop/windows/{installer.name}",
            "metadata_path": metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert registered.status_code == 200
    _validate(client, release["id"])
    original_verify = release_service._verify_desktop_artifact

    def verify_with_concurrent_writer(desktop):
        with get_connection() as other:
            other.execute(
                "CREATE TABLE IF NOT EXISTS release_publish_lock_probe "
                "(id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
            )
            other.execute(
                "INSERT INTO release_publish_lock_probe(value) VALUES (?)",
                ("writer was not blocked",),
            )
        return original_verify(desktop)

    monkeypatch.setattr(
        release_service,
        "_verify_desktop_artifact",
        verify_with_concurrent_writer,
    )
    published = _publish(client, release["id"])
    assert published["status"] == "published"
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(1) FROM release_publish_lock_probe").fetchone()[0] == 1


def test_windows_and_macos_artifacts_coexist_and_public_queries_never_cross_targets(
    release_client,
    monkeypatch,
):
    client, windows_dir, tmp_path = release_client
    mac_dir = tmp_path / "desktop-releases-macos-arm64"
    windows_installer = windows_dir / "KB-AI-Desktop-Setup-9.0.0.exe"
    windows_metadata = windows_dir / "latest.yml"
    mac_installer = mac_dir / "KB-AI-Desktop-9.0.0-arm64.dmg"
    windows_installer.write_bytes(b"windows-x64" * 2048)
    _write_latest_yml(windows_metadata, windows_installer, "9.0.0")
    mac_installer.write_bytes(b"macos-arm64" * 2048)
    release = _create(client, "9.0.0", contains_desktop_update=True)

    windows_response = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "9.0.0",
            "platform": "windows",
            "architecture": "x64",
            "installer_path": windows_installer.name,
            "installer_url": f"/downloads/desktop/windows/{windows_installer.name}",
            "metadata_path": windows_metadata.name,
            "metadata_url": "/downloads/desktop/windows/latest.yml",
        },
    )
    assert windows_response.status_code == 200, windows_response.text
    mac_response = client.put(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
        json={
            "desktop_version": "9.0.0",
            "platform": "macos",
            "architecture": "arm64",
            "installer_path": mac_installer.name,
            "installer_url": f"/downloads/desktop/macos/arm64/{mac_installer.name}",
        },
    )
    assert mac_response.status_code == 200, mac_response.text
    body = mac_response.json()
    assert body["desktop_release"]["platform"] == "windows"
    assert {
        (item["platform"], item["architecture"])
        for item in body["desktop_releases"]
    } == {("windows", "x64"), ("macos", "arm64")}

    _validate(client, release["id"])
    _publish(client, release["id"])

    legacy_current = client.get("/api/releases/current").json()
    assert legacy_current["latest_desktop_release"]["platform"] == "windows"
    assert legacy_current["latest_desktop_release"]["installer_filename"].endswith(".exe")
    mac_current = client.get(
        "/api/releases/current?platform=macos&architecture=arm64"
    ).json()
    assert mac_current["latest_desktop_release"]["platform"] == "macos"
    assert mac_current["latest_desktop_release"]["installer_filename"].endswith(".dmg")
    invalid_target = client.get(
        "/api/releases/current?platform=windows&architecture=arm64"
    )
    assert invalid_target.status_code == 422

    legacy_policy = client.get(
        "/api/releases/policy?desktop_version=1.0.0&installation_id=legacy"
    ).json()
    assert legacy_policy["desktop_release"]["platform"] == "windows"
    assert legacy_policy["desktop_update_available"] is True
    mac_policy = client.get(
        "/api/releases/policy?desktop_version=1.0.0&installation_id=mac"
        "&platform=macos&architecture=arm64"
    ).json()
    assert mac_policy["desktop_release"]["platform"] == "macos"
    assert mac_policy["desktop_update_available"] is False
    assert mac_policy["manual_download_available"] is True
    assert mac_policy["available"] is True
    assert mac_policy["reason"] == "manual_download_available"

    current_mac_policy = client.get(
        "/api/releases/policy?desktop_version=9.0.0&installation_id=mac-current"
        "&platform=macos&architecture=arm64"
    ).json()
    assert current_mac_policy["manual_download_available"] is False
    assert current_mac_policy["available"] is False
    assert current_mac_policy["reason"] == "desktop_current"

    monkeypatch.setattr(release_service, "_staging_eligible", lambda *_args: False)
    outside_rollout = client.get(
        "/api/releases/policy?desktop_version=1.0.0&installation_id=mac-outside"
        "&platform=macos&architecture=arm64"
    ).json()
    assert outside_rollout["manual_download_available"] is False
    assert outside_rollout["available"] is False
    assert outside_rollout["reason"] == "outside_staging_rollout"


def test_delete_without_target_defaults_to_windows_and_keeps_macos(release_client):
    client, windows_dir, tmp_path = release_client
    windows_installer = windows_dir / "KB-AI-Desktop-Setup-9.1.0.exe"
    mac_installer = tmp_path / "desktop-releases-macos-arm64" / "KB-AI-Desktop-9.1.0-arm64.dmg"
    windows_installer.write_bytes(b"win")
    mac_installer.write_bytes(b"mac")
    release = _create(client, "9.1.0", contains_desktop_update=True)
    for platform, architecture, installer, url in (
        ("windows", "x64", windows_installer, f"/downloads/desktop/windows/{windows_installer.name}"),
        ("macos", "arm64", mac_installer, f"/downloads/desktop/macos/arm64/{mac_installer.name}"),
    ):
        response = client.put(
            f"/api/admin/releases/{release['id']}/desktop-artifact",
            headers=_admin_headers(),
            json={
                "desktop_version": "9.1.0",
                "platform": platform,
                "architecture": architecture,
                "installer_path": installer.name,
                "installer_url": url,
            },
        )
        assert response.status_code == 200, response.text

    removed = client.delete(
        f"/api/admin/releases/{release['id']}/desktop-artifact",
        headers=_admin_headers(),
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["desktop_release"] is None
    assert body["contains_desktop_update"] is True
    assert [(item["platform"], item["architecture"]) for item in body["desktop_releases"]] == [
        ("macos", "arm64")
    ]


def test_legacy_desktop_release_constraints_migrate_to_target_scoped_uniqueness(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE product_releases (id TEXT PRIMARY KEY);
        INSERT INTO product_releases(id) VALUES ('release-old');
        CREATE TABLE desktop_releases (
            id TEXT PRIMARY KEY,
            release_id TEXT NOT NULL UNIQUE,
            desktop_version TEXT NOT NULL UNIQUE,
            platform TEXT NOT NULL DEFAULT 'windows',
            architecture TEXT NOT NULL DEFAULT 'x64',
            installer_path TEXT NOT NULL,
            installer_filename TEXT NOT NULL,
            installer_size INTEGER NOT NULL DEFAULT 0,
            installer_sha256 TEXT NOT NULL DEFAULT '',
            installer_sha512 TEXT NOT NULL DEFAULT '',
            installer_url TEXT NOT NULL DEFAULT '',
            blockmap_path TEXT NOT NULL DEFAULT '',
            blockmap_size INTEGER NOT NULL DEFAULT 0,
            blockmap_sha512 TEXT NOT NULL DEFAULT '',
            blockmap_url TEXT NOT NULL DEFAULT '',
            metadata_path TEXT NOT NULL DEFAULT '',
            metadata_url TEXT NOT NULL DEFAULT '',
            signature_status TEXT NOT NULL DEFAULT 'unknown',
            signer_subject TEXT NOT NULL DEFAULT '',
            validation_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO desktop_releases (
            id, release_id, desktop_version, platform, architecture,
            installer_path, installer_filename, created_at, updated_at
        ) VALUES ('desktop-old', 'release-old', '1.5.3', '', '', 'old.exe', 'old.exe', 'now', 'now');
        """
    )
    local_db._migrate_desktop_releases_multi_target(conn)
    row = conn.execute("SELECT * FROM desktop_releases").fetchone()
    assert (row["platform"], row["architecture"]) == ("windows", "x64")
    assert local_db._has_unique_constraint(
        conn, "desktop_releases", ("release_id", "platform", "architecture")
    )
    assert local_db._has_unique_constraint(
        conn, "desktop_releases", ("platform", "architecture", "desktop_version")
    )
    conn.close()
