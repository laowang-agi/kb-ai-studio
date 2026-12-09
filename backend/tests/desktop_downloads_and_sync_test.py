from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

import app.core.local_db as local_db
import app.services.release_service as release_service
from app.api.deps import request_requires_auth
from app.api.routers import changelog, desktop_downloads, releases
from app.frontend_navigation import should_block_frontend_fallback


def _load_sync_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "sync_public_releases.py"
    spec = importlib.util.spec_from_file_location("sync_public_releases", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _raw_request(path: str, method: str = "GET") -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8777),
        }
    )


def test_public_desktop_download_routes_are_unauthenticated_and_block_spa_fallback(monkeypatch):
    monkeypatch.setenv("APP_AUTH_REQUIRED", "true")

    for path in (
        "/downloads/desktop/windows/latest",
        "/downloads/desktop/windows/latest.json",
        "/downloads/desktop/windows/update/latest.yml",
        "/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.13.exe",
        "/downloads/desktop/macos/arm64/KB-AI-Desktop-1.5.15-mac-arm64.dmg",
    ):
        assert request_requires_auth(_raw_request(path)) is False
        assert should_block_frontend_fallback(path.lstrip("/")) is True

    # Private /download/* routes must remain protected.
    assert request_requires_auth(_raw_request("/download/private")) is True


def test_desktop_downloads_router_serves_windows_and_macos_artifacts_with_range_and_blocks_traversal(
    monkeypatch,
    tmp_path: Path,
):
    public_root = tmp_path / "public-downloads" / "desktop"
    win_update = public_root / "update"
    mac_arm64 = public_root / "macos" / "arm64"
    win_update.mkdir(parents=True)
    mac_arm64.mkdir(parents=True)

    exe_bytes = b"MZ" + (b"W" * 1022)
    dmg_bytes = b"DMG!" + (b"M" * 508)
    (win_update / "KB-AI-Desktop-Setup-1.5.13.exe").write_bytes(exe_bytes)
    (win_update / "KB-AI-Desktop-Setup-1.5.13.exe.blockmap").write_bytes(b"BLOCKMAP")
    (win_update / "latest.yml").write_text("version: 1.5.13\n", encoding="utf-8")
    (public_root / "KB-AI-Desktop-Setup-latest.exe").write_bytes(exe_bytes)
    (public_root / "latest.json").write_text('{"version":"1.5.13"}', encoding="utf-8")
    (mac_arm64 / "KB-AI-Desktop-1.5.15-mac-arm64.dmg").write_bytes(dmg_bytes)
    (win_update / "secret.txt").write_text("do-not-serve", encoding="utf-8")

    monkeypatch.setenv("APP_DESKTOP_PUBLIC_ROOT", str(public_root))
    monkeypatch.setenv("APP_DESKTOP_RELEASE_DIR", str(win_update))
    monkeypatch.setenv("APP_DESKTOP_MACOS_ARM64_RELEASE_DIR", str(mac_arm64))

    app = FastAPI()
    app.include_router(desktop_downloads.router)

    with TestClient(app) as client:
        r_latest = client.get("/downloads/desktop/windows/latest")
        assert r_latest.status_code == 200
        assert r_latest.content == exe_bytes
        assert 'filename="KB-AI-Desktop-Setup.exe"' in r_latest.headers.get("content-disposition", "")
        assert r_latest.headers.get("cache-control") == "no-store"

        r_head = client.head("/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.13.exe")
        assert r_head.status_code == 200
        assert r_head.headers.get("content-length") == str(len(exe_bytes))

        r_range = client.get(
            "/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.13.exe",
            headers={"Range": "bytes=0-15"},
        )
        assert r_range.status_code == 206
        assert r_range.content == exe_bytes[:16]

        r_yml = client.get("/downloads/desktop/windows/update/latest.yml")
        assert r_yml.status_code == 200
        assert "version: 1.5.13" in r_yml.text
        assert r_yml.headers.get("cache-control") == "no-store"

        r_json = client.get("/downloads/desktop/windows/latest.json")
        assert r_json.status_code == 200
        assert r_json.json() == {"version": "1.5.13"}

        r_dmg = client.get("/downloads/desktop/macos/arm64/KB-AI-Desktop-1.5.15-mac-arm64.dmg")
        assert r_dmg.status_code == 200
        assert r_dmg.content == dmg_bytes
        assert r_dmg.headers.get("content-type", "").startswith("application/x-apple-diskimage")

        # Disallowed extensions and traversal attempts must 404.
        assert client.get("/downloads/desktop/windows/update/secret.txt").status_code == 404
        assert client.get("/downloads/desktop/windows/update/..%2Flatest.json").status_code == 404


def test_sync_public_releases_preserves_changelog_and_desktop_parity_without_leaking_users(
    monkeypatch,
    tmp_path: Path,
):
    sync_mod = _load_sync_module()

    src_dir = tmp_path / "src_data"
    dst_dir = tmp_path / "dst_data"
    src_dir.mkdir()
    dst_dir.mkdir()
    src_db = src_dir / "app.db"
    dst_db = dst_dir / "app.db"
    missing_md = tmp_path / "missing.md"

    # Initialize source DB with private user + published release + public override + win/mac desktop rows
    monkeypatch.setenv("APP_DATA_DIR", str(src_dir))
    monkeypatch.setenv("APP_DB_PATH", str(src_db))
    monkeypatch.setenv("APP_DESKTOP_RELEASE_TRUST_MODE", "detached_ed25519")
    monkeypatch.setattr(release_service, "LEGACY_CHANGELOG_PATH", missing_md)
    monkeypatch.setattr(release_service, "CHANGELOG_PATH", missing_md)
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()

    with sqlite3.connect(src_db) as conn:
        conn.execute(
            """
            INSERT INTO auth_users (
                id, username, password_hash, role, status, created_at, updated_at
            ) VALUES ('user_secret_private_01', 'alice', 'hash', 'user', 'active', '2026-10-01T00:00:00Z', '2026-10-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO app_meta (key, value, updated_at) VALUES
            ('subtitle_templates_seeded:user_secret_private_01', 'disabled', '2026-10-01'),
            ('product_release_legacy_changelog_import_v1', '{"count":1}', '2026-10-01')
            """
        )
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, summary, status, channel,
                update_policy, staging_percentage, contains_desktop_update,
                release_date, validation_json, created_by_actor_type, created_by_actor_id,
                created_by_actor_name, created_at, updated_at, validated_at, published_at
            ) VALUES (
                'release_prod_1', '1.5.17', 'kb-口播-1.5.17', '内部标题', '内部摘要', 'published', 'stable',
                'optional', 100, 1, '2026-10-13',
                '{"unsigned_desktop_approval":{"actor_id":"user_secret_private_01"}}',
                'admin', 'user_secret_private_01', 'admin',
                '2026-10-13T10:00:00+08:00', '2026-10-13T10:00:00+08:00',
                '2026-10-13T10:00:00+08:00', '2026-10-13T10:00:00+08:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_entries (
                id, release_id, section_title, section_type, scope, title, detail,
                section_order, entry_order, created_at
            ) VALUES (
                'entry_prod_1', 'release_prod_1', '功能优化', 'improvement', 'all',
                '内部原始条目', '内部细节', 0, 0, '2026-10-13T10:00:00+08:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_public_overrides (
                id, release_id, is_visible, public_title, public_summary, reason, actor_type, actor_name, created_at
            ) VALUES (
                'ovr_rel_1', 'release_prod_1', 1, '对外发布标题', '对外发布摘要', '润色', 'codex', 'Codex', '2026-10-13T10:05:00+08:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_entry_public_overrides (
                id, entry_id, is_visible, public_section_title, public_section_type,
                public_title, public_detail, reason, actor_type, actor_name, created_at
            ) VALUES (
                'ovr_ent_1', 'entry_prod_1', 1, '体验升级', 'improvement',
                '桌面双平台同步更新', '支持 Windows 与 macOS 直接下载', '润色', 'codex', 'Codex', '2026-10-13T10:05:00+08:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO desktop_releases (
                id, release_id, desktop_version, platform, architecture,
                installer_path, installer_filename, installer_size, installer_sha256, installer_sha512,
                installer_url, blockmap_path, blockmap_size, blockmap_sha512, blockmap_url,
                metadata_path, metadata_url, signature_status, signer_subject, validation_json,
                created_at, updated_at
            ) VALUES
            (
                'desk_win_1', 'release_prod_1', '1.5.13', 'windows', 'x64',
                '/app/backend/desktop-releases/KB-AI-Desktop-Setup-1.5.13.exe',
                'KB-AI-Desktop-Setup-1.5.13.exe', 402230980, '', '',
                '/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.13.exe',
                '/app/backend/desktop-releases/KB-AI-Desktop-Setup-1.5.13.exe.blockmap', 418446, '',
                '/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.5.13.exe.blockmap',
                '/app/backend/desktop-releases/latest-1.5.13.yml.candidate',
                '/downloads/desktop/windows/update/latest-1.5.13.yml.candidate',
                'unsigned', '', '{"actor_id":"user_secret_private_01"}',
                '2026-10-13T10:00:00+08:00', '2026-10-13T10:00:00+08:00'
            ),
            (
                'desk_mac_1', 'release_prod_1', '1.5.15', 'macos', 'arm64',
                '/app/backend/desktop-releases-macos-arm64/KB-AI-Desktop-1.5.15-mac-arm64.dmg',
                'KB-AI-Desktop-1.5.15-mac-arm64.dmg', 340216483, '', '',
                '/downloads/desktop/macos/arm64/KB-AI-Desktop-1.5.15-mac-arm64.dmg',
                '', 0, '', '', '', '', 'unsigned', '', '{}',
                '2026-10-13T10:00:00+08:00', '2026-10-13T10:00:00+08:00'
            )
            """
        )

    src_app = FastAPI()
    src_app.include_router(changelog.router)
    src_app.include_router(releases.router)
    with TestClient(src_app) as client:
        expected_changelog = client.get("/api/changelog").json()
        expected_win = client.get("/api/releases/current?channel=stable&platform=windows&architecture=x64").json()
        expected_mac = client.get("/api/releases/current?channel=stable&platform=macos&architecture=arm64").json()

    bundle = sync_mod.export_public_releases(src_db)
    serialized_bundle = json.dumps(bundle, ensure_ascii=False)
    assert "user_secret_private_01" not in serialized_bundle
    assert "alice" not in serialized_bundle
    assert "update/KB-AI-Desktop-Setup-1.5.13.exe" in bundle["active_desktop_files"]
    assert "macos/arm64/KB-AI-Desktop-1.5.15-mac-arm64.dmg" in bundle["active_desktop_files"]

    # Initialize target DB WITH pre-existing admin user + stale legacy changelog row (triggers active!)
    monkeypatch.setenv("APP_DATA_DIR", str(dst_dir))
    monkeypatch.setenv("APP_DB_PATH", str(dst_db))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()
    with sqlite3.connect(dst_db) as conn:
        conn.execute(
            """
            INSERT INTO auth_users (
                id, username, password_hash, role, status, created_at, updated_at
            ) VALUES ('user_target_admin', 'admin', 'hash', 'admin', 'active', '2026-12-07T00:00:00Z', '2026-12-07T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO product_releases (
                id, version, display_version, title, summary, status, channel,
                release_date, created_at, updated_at, published_at
            ) VALUES (
                'release_legacy_stale', '0.0.1+legacy.20260701', 'kb-口播-1.0', '旧本地导入', '',
                'published', 'stable', '2026-07-01', '2026-07-01T00:00:00+08:00',
                '2026-07-01T00:00:00+08:00', '2026-07-01T00:00:00+08:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO product_release_entries (
                id, release_id, section_title, section_type, scope, title, detail,
                section_order, entry_order, created_at
            ) VALUES (
                'entry_stale', 'release_legacy_stale', '更新', 'other', 'all', '旧条目', '', 0, 0, '2026-07-01T00:00:00+08:00'
            )
            """
        )

    counts = sync_mod.import_public_releases(dst_db, bundle, app_root="/custom/app")
    assert counts["product_releases"] == 1
    assert counts["desktop_releases"] == 2

    with TestClient(src_app) as dst_client:
        assert dst_client.get("/api/changelog").json() == expected_changelog
        assert dst_client.get("/api/releases/current?channel=stable&platform=windows&architecture=x64").json() == expected_win
        assert dst_client.get("/api/releases/current?channel=stable&platform=macos&architecture=arm64").json() == expected_mac

    with sqlite3.connect(dst_db) as conn:
        users = [r[0] for r in conn.execute("SELECT username FROM auth_users").fetchall()]
        assert users == ["admin"]
        remapped = conn.execute(
            "SELECT installer_path FROM desktop_releases WHERE id='desk_win_1'"
        ).fetchone()[0]
        assert remapped == "/custom/app/backend/desktop-releases/KB-AI-Desktop-Setup-1.5.13.exe"
        # Verify immutability triggers were restored!
        triggers = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='product_release_public_overrides'"
            ).fetchall()
        ]
        assert "trg_product_release_public_overrides_no_delete" in triggers


def test_default_public_changelog_seed_populates_57_polished_versions(
    monkeypatch,
    tmp_path: Path,
):
    seed_dir = tmp_path / "fresh_data"
    seed_dir.mkdir()
    seed_db = seed_dir / "app.db"
    monkeypatch.setenv("APP_DATA_DIR", str(seed_dir))
    monkeypatch.setenv("APP_DB_PATH", str(seed_db))
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()

    app = FastAPI()
    app.include_router(changelog.router)
    with TestClient(app) as client:
        payload = client.get("/api/changelog").json()

    assert payload["version"] == "kb-口播-1.5.52"
    assert len(payload["releases"]) == 57
    assert payload["releases"][0]["version"] == "kb-口播-6.6"
    assert payload["releases"][-1]["version"] == "kb-口播-1.0"
    assert payload["total_entries"] == 193
    dumped = json.dumps(payload, ensure_ascii=False)
    for forbidden in ("user_secret_", "password_hash", "kb_auth_token", "sk-"):
        assert forbidden not in dumped.lower()


def test_ensure_bundled_desktop_releases_registered_auto_wires_windows_and_macos(
    monkeypatch,
    tmp_path: Path,
):
    from app.services import release_service

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "app.db"
    public_root = tmp_path / "desktop-bundle"
    win_dir = public_root / "update"
    mac_dir = public_root / "macos" / "arm64"
    win_dir.mkdir(parents=True)
    mac_dir.mkdir(parents=True)

    exe_bytes = b"MZ-clean-open-source-installer-1.6.0"
    blockmap_bytes = b"blockmap-1.6.0"
    yml_bytes = b"version: 1.6.0\npath: KB-AI-Desktop-Setup-1.6.0.exe\n"
    dmg_bytes = b"DMG-clean-open-source-installer-1.6.0"

    (win_dir / "KB-AI-Desktop-Setup-1.6.0.exe").write_bytes(exe_bytes)
    (win_dir / "KB-AI-Desktop-Setup-1.6.0.exe.blockmap").write_bytes(blockmap_bytes)
    (win_dir / "latest.yml").write_bytes(yml_bytes)
    (mac_dir / "KB-AI-Desktop-1.6.0-mac-arm64.dmg").write_bytes(dmg_bytes)

    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    monkeypatch.setenv("APP_DESKTOP_PUBLIC_ROOT", str(public_root))
    monkeypatch.setenv("APP_DESKTOP_RELEASE_DIR", str(win_dir))
    monkeypatch.setenv("APP_DESKTOP_MACOS_ARM64_RELEASE_DIR", str(mac_dir))
    monkeypatch.setenv("APP_DESKTOP_RELEASE_URL_PREFIX", "/downloads/desktop/windows/update")
    monkeypatch.setenv("APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX", "/downloads/desktop/macos/arm64")
    monkeypatch.setenv("APP_DESKTOP_RELEASE_TRUST_MODE", "detached_ed25519")
    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False
    local_db.init_local_db()

    registered = release_service.ensure_bundled_desktop_releases_registered()
    assert registered == 2
    # Idempotent on repeated startup
    assert release_service.ensure_bundled_desktop_releases_registered() == 0

    app = FastAPI()
    app.include_router(releases.router)
    app.include_router(desktop_downloads.router)
    with TestClient(app) as client:
        win_cur = client.get("/api/releases/current?channel=stable&platform=windows&architecture=x64").json()
        mac_cur = client.get("/api/releases/current?channel=stable&platform=macos&architecture=arm64").json()
        assert win_cur["latest_desktop_release"]["desktop_version"] == "1.6.0"
        assert win_cur["latest_desktop_release"]["installer_url"] == "/downloads/desktop/windows/update/KB-AI-Desktop-Setup-1.6.0.exe"
        assert mac_cur["latest_desktop_release"]["desktop_version"] == "1.6.0"
        assert mac_cur["latest_desktop_release"]["installer_url"] == "/downloads/desktop/macos/arm64/KB-AI-Desktop-1.6.0-mac-arm64.dmg"

        dl_win = client.get("/downloads/desktop/windows/latest")
        assert dl_win.status_code == 200
        assert dl_win.content == exe_bytes

        dl_mac = client.get("/downloads/desktop/macos/arm64/KB-AI-Desktop-1.6.0-mac-arm64.dmg")
        assert dl_mac.status_code == 200
        assert dl_mac.content == dmg_bytes
