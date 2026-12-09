from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path


def _load_auto_trt_module():
    script_path = Path(__file__).resolve().parents[2] / "deploy" / "allinone" / "auto_trt_builder.py"
    spec = importlib.util.spec_from_file_location("auto_trt_builder", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_has_active_gpu_tasks_detects_running_gpu_jobs(tmp_path):
    mod = _load_auto_trt_module()
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE async_tasks (task_id TEXT, status TEXT, queue_name TEXT)")
    conn.execute("INSERT INTO async_tasks VALUES ('t1', 'completed', 'gpu')")
    conn.commit()
    conn.close()

    assert mod.has_active_gpu_tasks(db_path) is False

    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO async_tasks VALUES ('t2', 'running', 'gpu')")
    conn.commit()
    conn.close()

    assert mod.has_active_gpu_tasks(db_path) is True


def test_build_and_activate_engines_atomically_promotes_verified_engines(tmp_path, monkeypatch):
    mod = _load_auto_trt_module()
    backend_dir = tmp_path / "backend"
    models_dir = backend_dir / "models"
    cache_dir = tmp_path / "engines" / "sm89-trt10_9"
    (backend_dir / "libs" / "tysync" / "tools").mkdir(parents=True)
    models_dir.mkdir(parents=True)
    db_path = tmp_path / "app.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE async_tasks (status TEXT, queue_name TEXT)")

    (models_dir / "dlp.onnx").write_bytes(b"protected-dlp")
    (models_dir / "dinet_v1_from_dlp.onnx").write_bytes(b"dinet-onnx")
    (models_dir / "dinet_v1_from_dlp.metadata.npz").write_bytes(b"meta-npz")
    (models_dir / "GNv1.4.onnx").write_bytes(b"gfpgan-onnx")

    def fake_run(cmd, cwd=None, env=None, check=False):
        if "--engine" in cmd:
            idx = cmd.index("--engine")
            Path(cmd[idx + 1]).write_bytes(b"X" * 2048)
        if "--metadata" in cmd:
            idx = cmd.index("--metadata")
            Path(cmd[idx + 1]).write_bytes(b"meta-built")

        class _Res:
            returncode = 0

        return _Res()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod, "can_deserialize_engine", lambda p: p.is_file() and p.stat().st_size >= 1024)

    lip_engine = cache_dir / "dinet_v1_from_dlp_fp16.engine"
    lip_meta = cache_dir / "dinet_v1_from_dlp.metadata.npz"
    gfp_engine = cache_dir / "GNv1.4_fp32.engine"

    ok = mod.build_and_activate_engines(
        backend_dir=backend_dir,
        models_dir=models_dir,
        lip_engine_path=lip_engine,
        lip_meta_path=lip_meta,
        gfp_engine_path=gfp_engine,
        db_path=db_path,
    )
    assert ok is True
    assert lip_engine.is_file()
    assert lip_meta.is_file()
    assert gfp_engine.is_file()
    assert not list(cache_dir.glob("*.building.*"))


def test_idle_wait_times_out_when_api_is_ready_but_a_gpu_job_is_running(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    mod = _load_auto_trt_module()
    db_path = tmp_path / "app.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE async_tasks (status TEXT, queue_name TEXT)")
        conn.execute("INSERT INTO async_tasks VALUES ('running', 'gpu')")
    response = MagicMock()
    response.__enter__.return_value.status = 200
    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda *args, **kwargs: response)
    clock = iter((0, 0, 2))
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(clock, 2))
    monkeypatch.setattr(mod.time, "sleep", lambda _seconds: None)

    assert mod.wait_for_api_and_idle_gpu("http://localhost/health", db_path, 1) is False


def test_gpu_claims_and_trt_compilation_share_one_lock(tmp_path, monkeypatch):
    import os
    from unittest.mock import Mock

    if os.name != "posix":
        return
    mod = _load_auto_trt_module()
    monkeypatch.setenv("KB_RUN_DIR", str(tmp_path))
    db_path = tmp_path / "app.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE async_tasks (status TEXT, queue_name TEXT)")

    def run(*_args, **_kwargs):
        with mod.gpu_queue_lock(exclusive=False) as can_claim:
            assert not can_claim
        return Mock(returncode=0)

    monkeypatch.setattr(mod.subprocess, "run", run)
    monkeypatch.setattr(mod, "can_deserialize_engine", lambda _path: True)
    assert mod.compile_engine(["build"], tmp_path, {}, db_path, tmp_path / "test.engine")
    with mod.gpu_queue_lock(exclusive=False) as can_claim:
        assert can_claim
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO async_tasks VALUES ('running', 'subtitle')")
    monkeypatch.setattr(mod.subprocess, "run", Mock(side_effect=AssertionError("queue is busy")))
    assert not mod.compile_engine(["build"], tmp_path, {}, db_path, tmp_path / "test.engine")
