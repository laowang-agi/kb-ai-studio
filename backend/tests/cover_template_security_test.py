from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.api.schemas.cover_templates import (
    CoverTemplate,
    SaveCoverTemplateFromWorkflowRequest,
)
from app.core import local_db
from app.core.local_db import get_connection
from app.services import content_safety_service
from app.services import cover_template_service as cover_template_module
from app.services.cover_template_service import CoverTemplateService


@pytest.fixture()
def service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    local_db._storage_dirs_ready = False
    local_db._db_initialized_path = None
    instance = CoverTemplateService()
    try:
        yield instance
    finally:
        local_db._storage_dirs_ready = False
        local_db._db_initialized_path = None


def _template(template_id: str, name: str, asset: str = "") -> dict:
    result = {
        "id": template_id,
        "name": name,
        "description": "",
        "style": {"font_size": 50, "font_color": "#ffffff"},
        "sourceMode": "custom_image" if asset else "clean_first_frame",
        "customCoverMode": "overlay_text",
        "coverImagePath": "",
        "previewTitleText": "测试标题",
        "previewClassName": "test-preview",
        "compositionTemplate": "classic-title",
        "isDefault": False,
    }
    if asset:
        result["assets"] = {"coverImagePath": asset}
    return result


def _write_package(
    path: Path,
    templates: list[dict],
    *,
    assets: dict[str, bytes] | None = None,
    compression: int = zipfile.ZIP_STORED,
    extras: dict[str, bytes] | None = None,
) -> None:
    manifest = {
        "schema": "kb-ai-cover-template-pack",
        "version": 2,
        "templates": templates,
    }
    with zipfile.ZipFile(path, "w", compression=compression) as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False),
        )
        for name, content in (assets or {}).items():
            archive.writestr(name, content)
        for name, content in (extras or {}).items():
            archive.writestr(name, content)


def _template_count(user_id: str) -> int:
    with get_connection() as conn:
        return int(
            conn.execute(
                """
                SELECT COUNT(*) FROM cover_templates
                WHERE user_id = ? AND is_system = 0
                """,
                (user_id,),
            ).fetchone()[0]
        )


def _pending_cleanup_count() -> int:
    with get_connection() as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM app_meta WHERE key LIKE ?",
                (f"{cover_template_module._COVER_TEMPLATE_CLEANUP_META_PREFIX}%",),
            ).fetchone()[0]
        )


def _pending_import_count() -> int:
    with get_connection() as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM app_meta WHERE key LIKE ?",
                (f"{cover_template_module._COVER_TEMPLATE_IMPORT_META_PREFIX}%",),
            ).fetchone()[0]
        )


def test_import_rejects_member_count_manifest_size_and_template_count(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_id = "bounded-import-owner"
    service.clear_all_templates(user_id)

    archive_package = tmp_path / "large-archive.kbcovertpl"
    _write_package(archive_package, [])
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_ARCHIVE_BYTES",
        1,
    )
    ok, message, result = service.import_templates_package(
        archive_package,
        user_id,
    )
    assert ok is False
    assert "文件过大" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0

    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_ARCHIVE_BYTES",
        200 * 1024 * 1024,
    )
    member_package = tmp_path / "too-many-members.kbcovertpl"
    _write_package(
        member_package,
        [],
        extras={"extra-a": b"a", "extra-b": b"b"},
    )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_MEMBERS",
        2,
    )
    ok, message, result = service.import_templates_package(
        member_package,
        user_id,
    )
    assert ok is False
    assert "文件数量过多" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0

    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_MEMBERS",
        512,
    )
    manifest_package = tmp_path / "large-manifest.kbcovertpl"
    _write_package(
        manifest_package,
        [_template("manifest-template", "清单模板")],
    )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_MANIFEST_BYTES",
        32,
    )
    ok, message, result = service.import_templates_package(
        manifest_package,
        user_id,
    )
    assert ok is False
    assert "成员解压后过大" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0

    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_MANIFEST_BYTES",
        2 * 1024 * 1024,
    )
    template_package = tmp_path / "too-many-templates.kbcovertpl"
    _write_package(
        template_package,
        [
            _template("template-a", "模板 A"),
            _template("template-b", "模板 B"),
        ],
    )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_TEMPLATES",
        1,
    )
    ok, message, result = service.import_templates_package(
        template_package,
        user_id,
    )
    assert ok is False
    assert "模板数量过多" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0


def test_import_rejects_abnormal_compression_ratio_before_asset_write(
    service: CoverTemplateService,
    tmp_path: Path,
) -> None:
    user_id = "zip-ratio-owner"
    service.clear_all_templates(user_id)
    package_path = tmp_path / "ratio-bomb.kbcovertpl"
    asset_name = "assets/ratio/cover.png"
    _write_package(
        package_path,
        [_template("ratio-template", "压缩比模板", asset_name)],
        assets={asset_name: b"\0" * (1024 * 1024)},
        compression=zipfile.ZIP_DEFLATED,
    )

    ok, message, result = service.import_templates_package(
        package_path,
        user_id,
    )

    assert ok is False
    assert "压缩比异常" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0
    assert not service._template_asset_dir(
        user_id,
        "ratio-template",
    ).exists()


def test_import_enforces_single_image_and_total_uncompressed_limits(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_id = "zip-size-owner"
    service.clear_all_templates(user_id)
    asset_name = "assets/size/cover.png"
    package_path = tmp_path / "oversized-image.kbcovertpl"
    _write_package(
        package_path,
        [_template("size-template", "体积模板", asset_name)],
        assets={asset_name: b"12345"},
    )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_IMAGE_BYTES",
        4,
    )

    ok, message, result = service.import_templates_package(
        package_path,
        user_id,
    )

    assert ok is False
    assert "封面图片过大" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0

    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_IMAGE_BYTES",
        10 * 1024 * 1024,
    )
    total_package = tmp_path / "oversized-total.kbcovertpl"
    _write_package(
        total_package,
        [],
        extras={"extra-one.bin": b"a" * 80, "extra-two.bin": b"b" * 80},
    )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_PACKAGE_MAX_TOTAL_BYTES",
        200,
    )

    ok, message, result = service.import_templates_package(
        total_package,
        user_id,
    )

    assert ok is False
    assert "总体积过大" in message
    assert result["imported"] == 0
    assert _template_count(user_id) == 0


def test_import_scans_every_image_and_rolls_back_the_whole_batch_on_violation(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_id = "safety-import-owner"
    service.clear_all_templates(user_id)
    package_path = tmp_path / "unsafe-image.kbcovertpl"
    first_asset = "assets/first/cover.png"
    second_asset = "assets/second/cover.png"
    _write_package(
        package_path,
        [
            _template("safe-first", "第一张", first_asset),
            _template("blocked-second", "第二张", second_asset),
        ],
        assets={
            first_asset: b"first-image",
            second_asset: b"blocked-image",
        },
    )
    scanned: list[str] = []

    def assert_safe(
        _image_path: Path,
        *,
        user_id: str,
        template_id: str,
        display_name: str,
    ) -> None:
        assert user_id == "safety-import-owner"
        assert display_name == "cover.png"
        scanned.append(template_id)
        if template_id == "blocked-second":
            raise ValueError("内容安全检查未通过")

    monkeypatch.setattr(
        service,
        "_assert_imported_cover_image_safe",
        assert_safe,
    )

    ok, message, result = service.import_templates_package(
        package_path,
        user_id,
    )

    assert ok is False
    assert "内容安全检查未通过" in message
    assert scanned == ["safe-first", "blocked-second"]
    assert result["imported"] == 0
    assert _template_count(user_id) == 0
    assert not service._template_asset_dir(user_id, "safe-first").exists()
    assert not service._template_asset_dir(
        user_id,
        "blocked-second",
    ).exists()


def test_imported_image_is_scanned_then_materialized_in_its_owned_directory(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_id = "safe-image-import-owner"
    service.clear_all_templates(user_id)
    package_path = tmp_path / "safe-image.kbcovertpl"
    asset_name = "assets/safe/cover.webp"
    _write_package(
        package_path,
        [_template("safe-image", "安全图片", asset_name)],
        assets={asset_name: b"safe-image-content"},
    )
    scanned: list[tuple[str, str]] = []

    def assert_safe(
        image_path: Path,
        *,
        user_id: str,
        template_id: str,
        display_name: str,
    ) -> None:
        assert image_path.read_bytes() == b"safe-image-content"
        scanned.append((template_id, display_name))

    monkeypatch.setattr(
        service,
        "_assert_imported_cover_image_safe",
        assert_safe,
    )

    ok, _message, result = service.import_templates_package(
        package_path,
        user_id,
    )

    assert ok is True
    assert result["imported"] == 1
    assert scanned == [("safe-image", "cover.webp")]
    saved_path = service.resolve_template_cover_image_path(
        "safe-image",
        user_id,
    )
    assert saved_path.read_bytes() == b"safe-image-content"
    assert saved_path.is_relative_to(
        service._template_asset_dir(user_id, "safe-image")
    )


def test_import_uses_the_same_cover_image_content_safety_policy(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    image_path = tmp_path / "candidate.png"
    image_path.write_bytes(b"candidate")
    calls: list[dict] = []

    class SafetyProbe:
        def assert_image_allowed(self, path: Path, **kwargs) -> None:
            calls.append({"path": path, **kwargs})

    monkeypatch.setattr(
        content_safety_service,
        "get_content_safety_service",
        lambda: SafetyProbe(),
    )
    service._assert_imported_cover_image_safe(
        image_path,
        user_id="safety-policy-owner",
        template_id="safety-policy-template",
        display_name="candidate.png",
    )

    assert calls == [
        {
            "path": image_path,
            "user_id": "safety-policy-owner",
            "source_type": "cover_template_image_upload",
            "source_id": "safety-policy-template",
            "display_name": "candidate.png",
        }
    ]

    class BlockingSafetyProbe:
        def assert_image_allowed(self, _path: Path, **_kwargs) -> None:
            raise content_safety_service.ContentSafetyViolation("图片不合规")

    monkeypatch.setattr(
        content_safety_service,
        "get_content_safety_service",
        lambda: BlockingSafetyProbe(),
    )
    with pytest.raises(ValueError, match="图片不合规"):
        service._assert_imported_cover_image_safe(
            image_path,
            user_id="safety-policy-owner",
            template_id="safety-policy-template",
            display_name="candidate.png",
        )


def test_import_is_one_transaction_when_the_second_insert_fails(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_id = "atomic-import-owner"
    service.clear_all_templates(user_id)
    package_path = tmp_path / "create-failure.kbcovertpl"
    first_asset = "assets/atomic-first/cover.png"
    second_asset = "assets/atomic-second/cover.png"
    _write_package(
        package_path,
        [
            _template("created-first", "Atomic first", first_asset),
            _template("failed-second", "Atomic second", second_asset),
        ],
        assets={
            first_asset: b"atomic-first-image",
            second_asset: b"atomic-second-image",
        },
    )
    monkeypatch.setattr(
        service,
        "_assert_imported_cover_image_safe",
        lambda *_args, **_kwargs: None,
    )
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TRIGGER fail_second_cover_template_import
            BEFORE INSERT ON cover_templates
            WHEN NEW.user_id = 'atomic-import-owner'
             AND NEW.name = 'Atomic second'
            BEGIN
                SELECT RAISE(ABORT, 'simulated second insert failure');
            END;
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="simulated second insert failure"):
        service.import_templates_package(package_path, user_id)

    assert _template_count(user_id) == 0
    assert not list(service.asset_root.rglob("cover-import-*"))
    assert not list(service.asset_root.rglob(".cover-import-*.tmp"))
    assert not list(
        service.package_temp_dir.glob("cover-template-import-stage-*")
    )
    assert _pending_import_count() == 0


def test_expired_import_journal_cleans_only_its_exact_batch_files(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "abandoned-import-owner"
    service.clear_all_templates(owner_id)
    batch_token = "deadbeefcafebabe"
    asset_dir = service._template_asset_dir(owner_id, "abandoned-template")
    target_path = asset_dir / f"cover-import-{batch_token}-0.png"
    temporary_path = asset_dir / f".cover-import-{batch_token}-0.png.tmp"
    unrelated_path = asset_dir / "cover-upload-unrelated.png"
    asset_dir.mkdir(parents=True)
    target_path.write_bytes(b"abandoned-final")
    temporary_path.write_bytes(b"abandoned-temp")
    unrelated_path.write_bytes(b"keep")
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_IMPORT_LEASE_SECONDS",
        0,
    )
    service._record_import_batch(
        batch_token=batch_token,
        owner_id=owner_id,
        paths=[target_path, temporary_path],
    )

    assert service.recover_abandoned_import_batches() == 1
    assert not target_path.exists()
    assert not temporary_path.exists()
    assert unrelated_path.read_bytes() == b"keep"
    assert _pending_import_count() == 0


def test_raw_storage_id_uses_the_canonical_template_asset_directory(
    service: CoverTemplateService,
) -> None:
    user_id = "canonical-owner"
    service.clear_all_templates(user_id)
    created, _message, saved = service.create_template(
        _template("canonical-template", "Canonical"),
        user_id,
    )
    assert created is True
    assert saved is not None
    raw_storage_id = service._storage_template_id(
        user_id,
        "canonical-template",
    )

    service.save_uploaded_cover_image(
        template_id=raw_storage_id,
        user_id=user_id,
        filename="cover.png",
        content=b"canonical-image",
    )
    canonical_dir = service._template_asset_dir(
        user_id,
        "canonical-template",
    )
    wrong_raw_dir = service._template_asset_dir(user_id, raw_storage_id)
    assert service.resolve_template_cover_image_path(
        raw_storage_id,
        user_id,
    ).read_bytes() == b"canonical-image"
    assert canonical_dir.is_dir()
    assert not wrong_raw_dir.exists()

    deleted, _message = service.delete_template(raw_storage_id, user_id)
    assert deleted is True
    assert not canonical_dir.exists()
    assert not wrong_raw_dir.exists()


def test_collision_safe_user_asset_roots_are_stable_and_isolated(
    service: CoverTemplateService,
) -> None:
    owner_a = "tenant:a"
    owner_b = "tenant-a"
    template_id = "shared-template"
    assert service._legacy_user_asset_key(owner_a) == service._legacy_user_asset_key(
        owner_b
    )
    root_a = service._user_asset_dir(owner_a)
    root_b = service._user_asset_dir(owner_b)
    assert root_a != root_b
    assert CoverTemplateService()._user_asset_dir(owner_a) == root_a
    assert CoverTemplateService()._user_asset_dir(owner_b) == root_b

    for owner, content in ((owner_a, b"owner-a"), (owner_b, b"owner-b")):
        service.clear_all_templates(owner)
        created, _message, saved = service.create_template(
            _template(template_id, "Shared"),
            owner,
        )
        assert created is True
        assert saved is not None
        service.save_uploaded_cover_image(
            template_id=template_id,
            user_id=owner,
            filename="cover.png",
            content=content,
        )

    path_a = service.resolve_template_cover_image_path(template_id, owner_a)
    path_b = service.resolve_template_cover_image_path(template_id, owner_b)
    assert path_a.read_bytes() == b"owner-a"
    assert path_b.read_bytes() == b"owner-b"
    assert path_a.is_relative_to(root_a)
    assert path_b.is_relative_to(root_b)


def test_unambiguous_legacy_user_asset_is_migrated_to_hashed_root(
    service: CoverTemplateService,
) -> None:
    owner_id = "legacy:unique-owner"
    template_id = "legacy-template"
    service.clear_all_templates(owner_id)
    created, _message, saved = service.create_template(
        _template(template_id, "Legacy unique"),
        owner_id,
    )
    assert created is True
    assert saved is not None

    legacy_root = service._legacy_user_asset_dir(owner_id)
    assert legacy_root is not None
    legacy_path = (
        legacy_root
        / service._safe_template_id(template_id)
        / "cover.png"
    )
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"legacy-owned-image")
    legacy_relative = service._safe_relative_path(legacy_path)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cover_templates
            SET source_mode = 'custom_image', cover_image_path = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                legacy_relative,
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        )

    migrated_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    assert migrated_path.read_bytes() == b"legacy-owned-image"
    assert migrated_path.is_relative_to(service._user_asset_dir(owner_id))
    assert not migrated_path.is_relative_to(legacy_root)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT cover_image_path
            FROM cover_templates
            WHERE id = ? AND user_id = ?
            """,
            (
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        ).fetchone()
    assert row is not None
    assert str(row["cover_image_path"]) == service._safe_relative_path(
        migrated_path
    )
    assert not legacy_path.exists()


def test_ambiguous_legacy_user_asset_is_refused_without_migration(
    service: CoverTemplateService,
) -> None:
    owner_a = "legacy:collision"
    owner_b = "legacy-collision"
    template_id = "ambiguous-template"
    for owner in (owner_a, owner_b):
        service.clear_all_templates(owner)
        created, _message, saved = service.create_template(
            _template(template_id, "Ambiguous"),
            owner,
        )
        assert created is True
        assert saved is not None

    legacy_root = service._legacy_user_asset_dir(owner_a)
    assert legacy_root == service._legacy_user_asset_dir(owner_b)
    assert legacy_root is not None
    legacy_path = (
        legacy_root
        / service._safe_template_id(template_id)
        / "cover.png"
    )
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"ambiguous-image")
    legacy_relative = service._safe_relative_path(legacy_path)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cover_templates
            SET source_mode = 'custom_image', cover_image_path = ?
            WHERE user_id IN (?, ?)
            """,
            (legacy_relative, owner_a, owner_b),
        )

    for owner in (owner_a, owner_b):
        with pytest.raises(FileNotFoundError, match="ownership is ambiguous"):
            service.resolve_template_cover_image_path(template_id, owner)
        assert not service._user_asset_dir(owner).exists()
    assert legacy_path.read_bytes() == b"ambiguous-image"
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT cover_image_path
            FROM cover_templates
            WHERE user_id IN (?, ?)
            """,
            (owner_a, owner_b),
        ).fetchall()
    assert {str(row["cover_image_path"]) for row in rows} == {legacy_relative}


def test_uploaded_cover_db_failure_preserves_old_database_and_file(
    service: CoverTemplateService,
) -> None:
    owner_id = "atomic-upload-owner"
    template_id = "atomic-upload"
    service.clear_all_templates(owner_id)
    created, _message, saved = service.create_template(
        _template(template_id, "Atomic upload"),
        owner_id,
    )
    assert created is True
    assert saved is not None
    old_relative = service.save_uploaded_cover_image(
        template_id=template_id,
        user_id=owner_id,
        filename="old.png",
        content=b"old-image",
    )
    old_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    asset_dir = service._template_asset_dir(owner_id, template_id)
    files_before = {
        path.resolve()
        for path in asset_dir.iterdir()
        if path.is_file()
    }
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TRIGGER fail_atomic_cover_upload
            BEFORE UPDATE OF cover_image_path ON cover_templates
            WHEN OLD.user_id = 'atomic-upload-owner'
            BEGIN
                SELECT RAISE(ABORT, 'simulated upload db failure');
            END;
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="simulated upload db failure"):
        service.save_uploaded_cover_image(
            template_id=template_id,
            user_id=owner_id,
            filename="new.webp",
            content=b"new-image",
        )

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT source_mode, cover_image_path
            FROM cover_templates
            WHERE id = ? AND user_id = ?
            """,
            (
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        ).fetchone()
    assert row is not None
    assert str(row["source_mode"]) == "custom_image"
    assert str(row["cover_image_path"]) == old_relative
    assert old_path.read_bytes() == b"old-image"
    assert service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    ) == old_path
    assert {
        path.resolve()
        for path in asset_dir.iterdir()
        if path.is_file()
    } == files_before


def test_uploaded_cover_post_commit_exception_keeps_committed_uuid_file(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "upload-post-commit-owner"
    template_id = "upload-post-commit"
    service.clear_all_templates(owner_id)
    created, _message, _saved = service.create_template(
        _template(template_id, "Post commit upload"),
        owner_id,
    )
    assert created is True
    service.save_uploaded_cover_image(
        template_id=template_id,
        user_id=owner_id,
        filename="old.png",
        content=b"old",
    )
    real_switch = service._switch_uploaded_cover_image_record

    def committed_then_raise(**kwargs):
        real_switch(**kwargs)
        raise RuntimeError("simulated connection close failure")

    monkeypatch.setattr(
        service,
        "_switch_uploaded_cover_image_record",
        committed_then_raise,
    )
    relative_path = service.save_uploaded_cover_image(
        template_id=template_id,
        user_id=owner_id,
        filename="new.webp",
        content=b"committed-new",
    )

    committed_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    assert committed_path.read_bytes() == b"committed-new"
    assert service._safe_relative_path(committed_path) == relative_path
    assert committed_path.name.startswith("cover-upload-")


def test_import_post_commit_exception_is_recovered_as_success(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    owner_id = "import-post-commit-owner"
    service.clear_all_templates(owner_id)
    asset_name = "assets/post-commit/cover.png"
    package_path = tmp_path / "post-commit-import.kbcovertpl"
    _write_package(
        package_path,
        [_template("post-commit-import", "Post commit import", asset_name)],
        assets={asset_name: b"committed-import-image"},
    )
    monkeypatch.setattr(
        service,
        "_assert_imported_cover_image_safe",
        lambda *_args, **_kwargs: None,
    )
    real_commit = service._commit_import_batch

    def committed_then_raise(**kwargs):
        real_commit(**kwargs)
        raise RuntimeError("simulated import connection close failure")

    monkeypatch.setattr(service, "_commit_import_batch", committed_then_raise)
    ok, _message, result = service.import_templates_package(
        package_path,
        owner_id,
    )

    assert ok is True
    assert result["imported"] == 1
    committed_path = service.resolve_template_cover_image_path(
        "post-commit-import",
        owner_id,
    )
    assert committed_path.read_bytes() == b"committed-import-image"
    assert committed_path.name.startswith("cover-import-")
    assert _pending_import_count() == 0


def test_import_journal_recovery_never_deletes_a_database_owned_file(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "journal-owned-file-owner"
    template_id = "journal-owned-template"
    batch_token = "0123456789abcdef"
    service.clear_all_templates(owner_id)
    created, _message, _saved = service.create_template(
        _template(template_id, "Journal owned"),
        owner_id,
    )
    assert created is True
    owned_path = (
        service._template_asset_dir(owner_id, template_id)
        / f"cover-import-{batch_token}-0.png"
    )
    owned_path.parent.mkdir(parents=True)
    owned_path.write_bytes(b"database-owned")
    relative_path = service._safe_relative_path(owned_path)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cover_templates
            SET source_mode = 'custom_image', cover_image_path = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                relative_path,
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        )
    monkeypatch.setattr(
        cover_template_module,
        "_COVER_TEMPLATE_IMPORT_LEASE_SECONDS",
        0,
    )
    service._record_import_batch(
        batch_token=batch_token,
        owner_id=owner_id,
        paths=[owned_path],
    )

    assert service.recover_abandoned_import_batches() == 1
    assert owned_path.read_bytes() == b"database-owned"
    assert _pending_import_count() == 0


def test_legacy_migration_post_commit_exception_keeps_new_file_and_cleans_old(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "legacy:post-commit"
    template_id = "legacy-post-commit"
    service.clear_all_templates(owner_id)
    created, _message, _saved = service.create_template(
        _template(template_id, "Legacy post commit"),
        owner_id,
    )
    assert created is True
    legacy_root = service._legacy_user_asset_dir(owner_id)
    assert legacy_root is not None
    legacy_path = legacy_root / template_id / "cover.png"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"legacy-post-commit-image")
    legacy_relative = service._safe_relative_path(legacy_path)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cover_templates
            SET source_mode = 'custom_image', cover_image_path = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                legacy_relative,
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        )
    real_switch = service._switch_legacy_cover_image_record

    def committed_then_raise(**kwargs):
        real_switch(**kwargs)
        raise RuntimeError("simulated legacy connection close failure")

    monkeypatch.setattr(
        service,
        "_switch_legacy_cover_image_record",
        committed_then_raise,
    )
    migrated_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )

    assert migrated_path.read_bytes() == b"legacy-post-commit-image"
    assert migrated_path.is_relative_to(service._user_asset_dir(owner_id))
    assert not legacy_path.exists()


def test_legacy_source_cleanup_failure_is_persisted_and_retried(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "legacy:deferred-cleanup"
    template_id = "legacy-deferred"
    service.clear_all_templates(owner_id)
    created, _message, _saved = service.create_template(
        _template(template_id, "Legacy deferred"),
        owner_id,
    )
    assert created is True
    legacy_root = service._legacy_user_asset_dir(owner_id)
    assert legacy_root is not None
    legacy_path = legacy_root / template_id / "cover.png"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"legacy-deferred-image")
    legacy_relative = service._safe_relative_path(legacy_path)
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE cover_templates
            SET source_mode = 'custom_image', cover_image_path = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                legacy_relative,
                service._storage_template_id(owner_id, template_id),
                owner_id,
            ),
        )
    real_unlink = service._unlink_cover_asset_file

    def block_legacy_source(path: Path) -> None:
        if path.resolve() == legacy_path.resolve():
            raise PermissionError("simulated legacy file lock")
        real_unlink(path)

    monkeypatch.setattr(
        service,
        "_unlink_cover_asset_file",
        block_legacy_source,
    )
    migrated_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    assert migrated_path.read_bytes() == b"legacy-deferred-image"
    assert legacy_path.exists()
    assert _pending_cleanup_count() == 1

    monkeypatch.setattr(service, "_unlink_cover_asset_file", real_unlink)
    assert service.retry_pending_asset_cleanup() == 1
    assert not legacy_path.exists()
    assert _pending_cleanup_count() == 0


@pytest.mark.parametrize("operation", ["clear-image", "delete", "clear-all"])
def test_destructive_cleanup_cannot_delete_concurrently_recreated_uuid_asset(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    owner_id = f"cleanup-race-{operation}"
    template_id = "cleanup-race-template"
    payload = _template(template_id, f"Cleanup race {operation}")
    service.clear_all_templates(owner_id)
    created, _message, _saved = service.create_template(payload, owner_id)
    assert created is True
    service.save_uploaded_cover_image(
        template_id=template_id,
        user_id=owner_id,
        filename="old.png",
        content=b"old-image",
    )
    old_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    sentinel = old_path.parent / "unrelated.keep"
    sentinel.write_bytes(b"must-survive")
    real_cleanup = service._cleanup_cover_file_after_commit
    interleaved = False

    def interleave_recreate(raw_path, *, reason: str):
        nonlocal interleaved
        if not interleaved:
            interleaved = True
            if operation in {"delete", "clear-all"}:
                created_now, _message, _saved = service.create_template(
                    payload,
                    owner_id,
                )
                assert created_now is True
            service.save_uploaded_cover_image(
                template_id=template_id,
                user_id=owner_id,
                filename="new.png",
                content=b"new-image",
            )
        return real_cleanup(raw_path, reason=reason)

    monkeypatch.setattr(
        service,
        "_cleanup_cover_file_after_commit",
        interleave_recreate,
    )
    if operation == "clear-image":
        updated, _message, _saved = service.update_template(
            template_id,
            {
                **payload,
                "sourceMode": "clean_first_frame",
                "coverImagePath": "",
            },
            owner_id,
        )
        assert updated is True
    elif operation == "delete":
        deleted, _message = service.delete_template(template_id, owner_id)
        assert deleted is True
    else:
        cleared, _message, count = service.clear_all_templates(owner_id)
        assert cleared is True
        assert count == 1

    current_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    assert current_path.read_bytes() == b"new-image"
    assert current_path != old_path
    assert current_path.name.startswith("cover-upload-")
    assert not old_path.exists()
    assert sentinel.read_bytes() == b"must-survive"


def test_workflow_create_race_cleans_only_its_own_uuid_copy(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = "workflow-copy-race-owner"
    template_id = "workflow-copy-race"
    service.clear_all_templates(owner_id)
    source_path = (
        service.data_dir
        / "projects"
        / "_users"
        / owner_id
        / "project"
        / "07_cover"
        / "source.png"
    )
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(b"workflow-source")
    real_create = service.create_template

    def racing_create(template: dict, user_id: str, **_kwargs):
        created, _message, _saved = real_create(
            _template(template_id, "Concurrent winner"),
            user_id,
        )
        assert created is True
        service.save_uploaded_cover_image(
            template_id=template_id,
            user_id=user_id,
            filename="winner.png",
            content=b"concurrent-winner",
        )
        return False, "simulated create race", None

    monkeypatch.setattr(service, "create_template", racing_create)
    created, message, saved = service.create_template_from_workflow(
        template_id=template_id,
        name="Workflow loser",
        description="",
        style={},
        source_mode="clean_first_frame",
        custom_cover_path=str(source_path),
        custom_cover_mode="overlay_text",
        fallback_cover_path="",
        preview_class_name="",
        is_default=False,
        user_id=owner_id,
    )

    assert created is False
    assert message == "simulated create race"
    assert saved is None
    winner_path = service.resolve_template_cover_image_path(
        template_id,
        owner_id,
    )
    assert winner_path.read_bytes() == b"concurrent-winner"
    assert winner_path.name.startswith("cover-upload-")
    assert not list(winner_path.parent.glob("cover-workflow-*"))


def test_template_id_length_is_enforced_before_import_path_creation(
    service: CoverTemplateService,
    tmp_path: Path,
) -> None:
    owner_id = "long-id-owner"
    service.clear_all_templates(owner_id)
    oversized_id = "x" * 129
    created, message, saved = service.create_template(
        _template(oversized_id, "Too long"),
        owner_id,
    )
    assert created is False
    assert "cannot exceed 128" in message
    assert saved is None

    package_path = tmp_path / "long-id.kbcovertpl"
    _write_package(
        package_path,
        [_template(oversized_id, "Imported too long")],
    )
    ok, message, result = service.import_templates_package(
        package_path,
        owner_id,
    )
    assert ok is False
    assert "cannot exceed 128" in message
    assert result["imported"] == 0
    assert _template_count(owner_id) == 0
    assert not service._user_asset_dir(owner_id).exists()
    with pytest.raises(ValidationError):
        CoverTemplate(id=oversized_id, name="Too long")
    with pytest.raises(ValidationError):
        SaveCoverTemplateFromWorkflowRequest(
            template_id=oversized_id,
            project_name="project",
            template_name="Too long",
        )


@pytest.mark.parametrize("operation", ["clear-image", "delete", "clear-all"])
def test_committed_template_operations_survive_deferred_asset_cleanup(
    service: CoverTemplateService,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    user_id = f"deferred-{operation}"
    service.clear_all_templates(user_id)
    template_id = f"template-{operation}"
    payload = _template(template_id, f"模板 {operation}")
    created, _message, _saved = service.create_template(payload, user_id)
    assert created is True
    service.save_uploaded_cover_image(
        template_id=template_id,
        user_id=user_id,
        filename="cover.png",
        content=b"locked-image",
    )
    cleanup_target = service.resolve_template_cover_image_path(
        template_id,
        user_id,
    )
    real_unlink = service._unlink_cover_asset_file

    def blocked_unlink(_path: Path) -> None:
        raise PermissionError("simulated Windows file lock")

    monkeypatch.setattr(service, "_unlink_cover_asset_file", blocked_unlink)
    if operation == "clear-image":
        updated, _message, saved = service.update_template(
            template_id,
            {
                **payload,
                "sourceMode": "clean_first_frame",
                "coverImagePath": "",
            },
            user_id,
        )
        assert updated is True
        assert saved is not None
        assert saved["coverImagePath"] == ""
        assert service.get_template(template_id, user_id) is not None
    elif operation == "delete":
        deleted, _message = service.delete_template(template_id, user_id)
        assert deleted is True
        assert service.get_template(template_id, user_id) is None
    else:
        cleared, _message, count = service.clear_all_templates(user_id)
        assert cleared is True
        assert count == 1
        assert _template_count(user_id) == 0

    assert cleanup_target.exists()
    assert _pending_cleanup_count() == 1

    monkeypatch.setattr(service, "_unlink_cover_asset_file", real_unlink)
    assert service.retry_pending_asset_cleanup() == 1
    assert not cleanup_target.exists()
    assert _pending_cleanup_count() == 0
