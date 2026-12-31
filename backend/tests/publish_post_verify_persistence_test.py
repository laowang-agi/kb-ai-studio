from __future__ import annotations

import asyncio
import importlib
import json
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
LIBS_ROOT = BACKEND_ROOT / "libs"
for p in (BACKEND_ROOT, LIBS_ROOT):
    s = str(p)
    if s not in sys.path:
        sys.path.insert(0, s)

from social_upload.browser_runtime import get_browser_launch_options


def test_windows_launch_options_unify_on_codec_chrome_and_use_new_headless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codec_dir = tmp_path / "chromium-with-codecs"
    codec_dir.mkdir(parents=True)
    codec_exe = codec_dir / "chrome.exe"
    codec_exe.write_bytes(b"MZ")

    pw_dir = tmp_path / "playwright" / "chromium-1091" / "chrome-win"
    pw_dir.mkdir(parents=True)
    (pw_dir / "chrome.exe").write_bytes(b"MZ")

    import social_upload.browser_runtime as br

    monkeypatch.setattr(br, "DEFAULT_CODEC_BROWSER_DIR", codec_dir)
    monkeypatch.setattr(br, "DEFAULT_PLAYWRIGHT_BROWSER_DIR", tmp_path / "playwright")

    headed_opts = get_browser_launch_options(headless=False, platform="win32", process_environ={})
    assert headed_opts["executable_path"] == str(codec_exe)
    assert headed_opts["headless"] is False

    headless_opts = get_browser_launch_options(
        headless=True,
        platform="win32",
        process_environ={},
        args=["--lang=zh-CN"],
    )
    assert headless_opts["executable_path"] == str(codec_exe)
    assert headless_opts["headless"] is False
    assert headless_opts["args"][0] == "--headless=new"
    assert "--lang=zh-CN" in headless_opts["args"]


def test_publish_video_persists_refreshed_verified_storage_state_back_to_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))

    import app.core.local_db as local_db

    local_db._db_initialized_path = None
    local_db._storage_dirs_ready = False

    from app.core.local_db import get_connection
    from app.services.publish_account_service import PublishAccountService
    import social_upload.video_publisher as vp

    svc = PublishAccountService()
    initial_state = {
        "cookies": [
            {
                "name": "sessionid",
                "value": "init_sess",
                "domain": ".douyin.com",
                "path": "/",
            }
        ],
        "origins": [
            {
                "origin": "https://creator.douyin.com",
                "localStorage": [{"name": "base_key", "value": "1"}],
            }
        ],
    }
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO publish_accounts (
                id, user_id, platform, account_name, status, storage_state_json,
                created_at, updated_at, last_validated_at, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '')
            """,
            (
                "dy01",
                "u1",
                "douyin",
                "抖音01",
                "正常",
                svc._store_storage_state_json(json.dumps(initial_state)),
                "2026-12-13 10:00",
                "2026-12-13 10:00",
            ),
        )

    video_file = tmp_path / "demo.mp4"
    video_file.write_bytes(b"fake-mp4")
    cover_file = tmp_path / "cover.jpg"
    cover_file.write_bytes(b"fake-jpg")

    async def fake_publish_to_platform(**kwargs):
        cf = Path(kwargs["cookie_file"])
        # Simulate uploader completing SMS verification & writing refreshed device trust token
        verified_state = {
            "cookies": [
                {
                    "name": "s_v_web_id",
                    "value": "verify_device_trusted_token",
                    "domain": ".creator.douyin.com",
                    "path": "/",
                }
            ],
            "origins": [
                {
                    "origin": "https://creator.douyin.com",
                    "localStorage": [{"name": "s_sdk_cert_key", "value": "trusted_cert"}],
                }
            ],
        }
        cf.write_text(json.dumps(verified_state), encoding="utf-8")
        return "成功", "视频发布成功"

    monkeypatch.setattr(vp, "publish_to_platform", fake_publish_to_platform)

    results = asyncio.run(
        svc.publish_video(
            video_path=str(video_file),
            title="测试标题",
            tags=["AI"],
            account_ids=["dy01"],
            cover_path=str(cover_file),
            user_id="u1",
        )
    )
    assert results["抖音01"]["status"] == "成功"

    refreshed_acc = svc.get_account("dy01", "u1")
    saved_state = json.loads(refreshed_acc["storage_state_json"])
    cookie_names = {c["name"]: c["value"] for c in saved_state["cookies"]}
    # Both original sessionid AND newly verified s_v_web_id must be preserved!
    assert cookie_names["sessionid"] == "init_sess"
    assert cookie_names["s_v_web_id"] == "verify_device_trusted_token"

    ls_items = {
        item["name"]: item["value"]
        for orig in saved_state["origins"]
        for item in orig["localStorage"]
    }
    assert ls_items["base_key"] == "1"
    assert ls_items["s_sdk_cert_key"] == "trusted_cert"


def test_douyin_manual_verification_waits_quietly_and_persists_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import social_upload.uploader.douyin_uploader.main as dy_mod

    cookie_file = tmp_path / "dy_cookie.json"
    cookie_file.write_text('{"cookies":[],"origins":[]}', encoding="utf-8")

    states = iter(["接收短信验证码", "接收短信验证码", ""])

    async def fake_detect(_page):
        return next(states, "")

    monkeypatch.setattr(dy_mod, "_detect_douyin_security_challenge", fake_detect)

    saved_paths: list[str] = []

    class FakeContext:
        async def storage_state(self, path: str):
            saved_paths.append(path)
            Path(path).write_text('{"cookies":[{"name":"verified","value":"1"}],"origins":[]}', encoding="utf-8")

    class FakePage:
        url = "https://creator.douyin.com/creator-micro/content/manage"

        def is_closed(self) -> bool:
            return False

        async def bring_to_front(self):
            return None

    uploader = dy_mod.DouYinVideo(
        title="t",
        file_path=str(tmp_path / "v.mp4"),
        tags=[],
        publish_date=0,
        account_file=str(cookie_file),
    )

    orig_sleep = asyncio.sleep

    async def fast_sleep(_sec):
        await orig_sleep(0.01)

    monkeypatch.setattr(dy_mod.asyncio, "sleep", fast_sleep)

    outcome = asyncio.run(
        uploader._wait_for_manual_security_verification(
            FakePage(), FakeContext(), stage_label="发布核身"
        )
    )
    assert outcome == "published"
    assert saved_paths == [str(cookie_file)]
