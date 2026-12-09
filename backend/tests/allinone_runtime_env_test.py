from __future__ import annotations

import json
import os
import runpy
from pathlib import Path

import pytest


RUN_ROLE = Path(__file__).resolve().parents[2] / "deploy" / "allinone" / "run_role.py"
runtime_env = runpy.run_path(str(RUN_ROLE))
load_runtime_env_file = runtime_env["load_runtime_env_file"]
write_runtime_env_file = runtime_env["write_runtime_env_file"]


@pytest.mark.parametrize(
    "key",
    (
        "APP_ENCRYPTION_KEY",
        "APP_DESKTOP_EVENT_HMAC_KEY",
        "APP_ADMIN_PASSWORD",
        "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON",
        "APP_DESKTOP_RELEASE_TRUST_MODE",
    ),
)
def test_blank_parent_values_use_automatic_runtime_settings(tmp_path, monkeypatch, key):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(key, "")
    write_runtime_env_file(tmp_path, {key: "persisted"}, [key])

    env = dict(os.environ)
    load_runtime_env_file(env)
    assert env[key] == "persisted"

    env[key] = "explicit"
    load_runtime_env_file(env)
    assert env[key] == "explicit"


def test_desktop_public_keys_json_round_trips_exactly(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    key = "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON"
    keys = {"测试键": {'line\"break': '带引号"\\和换行\n\t\u2028'}}
    original = json.dumps(keys, ensure_ascii=False, indent=2)
    write_runtime_env_file(tmp_path, {key: original}, [key])

    env = {"APP_DATA_DIR": str(tmp_path), key: ""}
    load_runtime_env_file(env)
    assert env[key] == original
    assert json.loads(env[key]) == keys
    if os.name == "posix":
        assert (tmp_path / ".runtime.env").stat().st_mode & 0o777 == 0o600
