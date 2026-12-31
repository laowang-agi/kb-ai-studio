from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "release_pipeline.py"
SPEC = importlib.util.spec_from_file_location("kb_release_pipeline", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
release_pipeline = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release_pipeline
SPEC.loader.exec_module(release_pipeline)


def _entry() -> dict[str, str]:
    return {
        "section_title": "功能更新",
        "section_type": "feature",
        "scope": "all",
        "title": "统一版本发布",
        "detail": "后台与自动化共用审计链。",
    }


def test_change_scope_only_rebuilds_desktop_for_bundled_native_files():
    result = release_pipeline.classify_changed_paths(
        [
            "backend/app/main.py",
            "frontend-b/src/App.tsx",
            "desktop/README.md",
            "desktop/test/updateService.test.js",
            "desktop/src/updateService.js",
            "backend/libs/social_upload/uploader/douyin.py",
        ]
    )

    assert result["contains_online_change"] is True
    assert result["contains_native_desktop_change"] is True
    assert result["native_desktop_files"] == [
        "backend/libs/social_upload/uploader/douyin.py",
        "desktop/src/updateService.js",
    ]
    assert "desktop/README.md" in result["online_files"]
    assert "desktop/test/updateService.test.js" in result["online_files"]


def test_online_only_manifest_uses_current_commit_without_desktop_artifact():
    commit = "a" * 40
    draft, artifact = release_pipeline.normalize_manifest(
        {
            "version": "2.0.0",
            "title": "线上功能更新",
            "entries": [_entry()],
            "contains_desktop_update": False,
        },
        impact=release_pipeline.classify_changed_paths(["backend/app/main.py"]),
        git_commit=commit,
    )

    assert artifact is None
    assert draft["online_commit"] == commit
    assert draft["desktop_commit"] == ""
    assert draft["contains_desktop_update"] is False
    assert draft["display_version"] == "kb-口播-2.0.0"


def test_manifest_bare_display_version_and_build_metadata_use_product_format():
    draft, _ = release_pipeline.normalize_manifest(
        {
            "version": "2.0.1+baseline.1",
            "display_version": "2.0.1+baseline.1",
            "title": "统一版本格式",
            "entries": [_entry()],
            "contains_desktop_update": False,
        },
        impact=release_pipeline.classify_changed_paths(["backend/app/main.py"]),
        git_commit="c" * 40,
    )

    assert draft["display_version"] == "kb-口播-2.0.1"


def test_native_change_cannot_be_published_as_online_only():
    with pytest.raises(release_pipeline.ReleasePipelineError, match="native desktop files changed"):
        release_pipeline.normalize_manifest(
            {
                "version": "2.0.0",
                "title": "错误发布",
                "entries": [_entry()],
                "contains_desktop_update": False,
            },
            impact=release_pipeline.classify_changed_paths(["desktop/src/main.js"]),
            git_commit="b" * 40,
        )


def _mac_manual_manifest() -> dict:
    return {
        "version": "2.0.2",
        "title": "macOS ARM64 update",
        "entries": [_entry()],
        "contains_desktop_update": True,
        "desktop_signature_mode": "manual_unsigned",
        "update_policy": "recommended",
        "staging_percentage": 0,
        "desktop_artifact": {
            "desktop_version": release_pipeline._desktop_package_version(),
            "platform": "macos",
            "architecture": "arm64",
            "installer_path": "KB-AI-Desktop-mac-arm64.dmg",
            "installer_url": "/downloads/desktop/macos/arm64/KB-AI-Desktop-mac-arm64.dmg",
        },
    }


def test_manual_unsigned_macos_manifest_uses_manual_download_without_update_metadata():
    _, artifact = release_pipeline.normalize_manifest(
        _mac_manual_manifest(),
        impact=release_pipeline.classify_changed_paths(["desktop/src/main.js"]),
        git_commit="d" * 40,
    )

    assert artifact is not None
    assert artifact["platform"] == "macos"
    assert artifact["architecture"] == "arm64"
    assert artifact["_desktop_signature_mode"] == "manual_unsigned"


def test_manual_unsigned_desktop_mode_rejects_windows_and_auto_update_metadata():
    windows = _mac_manual_manifest()
    windows["desktop_artifact"] = {
        **windows["desktop_artifact"],
        "platform": "windows",
        "architecture": "x64",
    }
    with pytest.raises(release_pipeline.ReleasePipelineError, match="only for macos/arm64"):
        release_pipeline.normalize_manifest(
            windows,
            impact=release_pipeline.classify_changed_paths(["desktop/src/main.js"]),
            git_commit="e" * 40,
        )

    metadata = _mac_manual_manifest()
    metadata["desktop_artifact"] = {
        **metadata["desktop_artifact"],
        "metadata_path": "latest-mac.yml",
    }
    with pytest.raises(release_pipeline.ReleasePipelineError, match="cannot register auto-update metadata"):
        release_pipeline.normalize_manifest(
            metadata,
            impact=release_pipeline.classify_changed_paths(["desktop/src/main.js"]),
            git_commit="f" * 40,
        )

    required = _mac_manual_manifest()
    required["update_policy"] = "required"
    with pytest.raises(release_pipeline.ReleasePipelineError, match="cannot be a required update"):
        release_pipeline.normalize_manifest(
            required,
            impact=release_pipeline.classify_changed_paths(["desktop/src/main.js"]),
            git_commit="0" * 40,
        )


def test_example_manifest_is_valid_and_contains_no_credentials():
    path = REPO_ROOT / "scripts" / "release-manifest.example.json"
    raw_text = path.read_text(encoding="utf-8")
    manifest = json.loads(raw_text)

    assert manifest["contains_desktop_update"] is True
    assert manifest["desktop_signature_mode"] == "detached_ed25519"
    assert manifest["staging_percentage"] == 0
    assert manifest["min_supported_desktop_version"] == ""
    assert manifest["display_version"] == "kb-口播-1.6.0"
    assert manifest["desktop_artifact"]["metadata_path"] == "latest-1.6.0.yml.candidate"
    assert "password" not in raw_text.lower()
    assert "automation_token" not in raw_text.lower()


def test_external_io_worker_registers_release_validation_handler(tmp_path: Path):
    env = {
        **os.environ,
        "APP_DATA_DIR": str(tmp_path / "data"),
        "APP_DB_PATH": str(tmp_path / "app.db"),
        "PYTHONPATH": str(REPO_ROOT / "backend"),
    }
    code = (
        "from app.api.task_handlers import import_task_handlers;"
        "from app.api.task_registry import get_registered_task;"
        "import_task_handlers();"
        "task=get_registered_task('release_validate');"
        "assert task and task.queue_name == 'io';"
        "print(task.name, task.queue_name)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().endswith("release_validate io")
