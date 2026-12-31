from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _load_windows_launcher():
    spec = importlib.util.spec_from_file_location(
        "windows_local_launcher",
        REPO_ROOT / "scripts" / "windows_local_launcher.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["windows_local_launcher"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_gpu_resource_manager_preserves_24gb_server_defaults_when_unset(monkeypatch):
    from app.services import gpu_resource_manager as grm

    monkeypatch.delenv("KB_LOW_VRAM_MODE", raising=False)
    monkeypatch.delenv("KB_LOW_VRAM_EAGER_RELEASE", raising=False)
    monkeypatch.delenv("APP_GPU_TTS_RESERVE_MB", raising=False)
    monkeypatch.delenv("APP_LIP_SYNC_RESERVE_MB", raising=False)
    monkeypatch.delenv("APP_GPU_MIN_FREE_MB", raising=False)
    monkeypatch.delenv("APP_GPU_TTS_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(grm, "_tts_models_loaded", lambda: False)
    monkeypatch.setattr(grm, "_lip_sync_models_loaded", lambda: False)

    assert grm.is_low_vram_mode() is False
    assert grm.is_eager_vram_release_enabled() is False
    assert grm._tts_reservation_mb() == 12288
    assert grm._lip_sync_reservation_mb() == 4096
    assert grm._gpu_min_free_mb() == 3072
    assert grm._tts_min_free_mb() == 4096


@pytest.mark.parametrize(
    ("vram_mb", "expected_low", "expected_eager", "tts_res", "lip_res", "min_free"),
    [
        (6144, True, True, 1536, 1536, 512),   # GTX 1060 6GB
        (8192, True, True, 1536, 1536, 512),   # GTX 1060 8GB / RTX 4060 8GB
        (12288, True, True, 3072, 2048, 768),  # RTX 3060 12GB
        (16384, True, True, 3072, 2048, 768),  # RTX 4060 Ti / 4080 16GB
        (24576, False, False, 12288, 4096, 3072), # RTX 3090 / 4090 24GB
    ],
)
def test_gpu_resource_manager_auto_scales_thresholds_by_vram(
    monkeypatch,
    vram_mb,
    expected_low,
    expected_eager,
    tts_res,
    lip_res,
    min_free,
):
    from app.services import gpu_resource_manager as grm

    monkeypatch.setenv("KB_LOW_VRAM_MODE", "auto")
    monkeypatch.delenv("KB_LOW_VRAM_EAGER_RELEASE", raising=False)
    monkeypatch.delenv("APP_GPU_TTS_RESERVE_MB", raising=False)
    monkeypatch.delenv("APP_LIP_SYNC_RESERVE_MB", raising=False)
    monkeypatch.delenv("APP_GPU_MIN_FREE_MB", raising=False)
    monkeypatch.delenv("APP_GPU_TTS_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(grm, "_query_gpu_total_memory_mb", lambda: vram_mb)
    monkeypatch.setattr(grm, "_tts_models_loaded", lambda: False)
    monkeypatch.setattr(grm, "_lip_sync_models_loaded", lambda: False)

    assert grm.is_low_vram_mode() is expected_low
    assert grm.is_eager_vram_release_enabled() is expected_eager
    assert grm._tts_reservation_mb() == tts_res
    assert grm._lip_sync_reservation_mb() == lip_res
    assert grm._gpu_min_free_mb() == min_free


def test_omnivoice_low_vram_unloads_internal_whisper_submodel(monkeypatch):
    from libs.voicevloning.omnivoice import inference as ov

    monkeypatch.setenv("KB_LOW_VRAM_MODE", "true")
    assert ov._should_unload_asr_before_generate() is True

    class DummyModel:
        def __init__(self):
            self._asr_pipe = object()

    dummy = DummyModel()
    ov._unload_omnivoice_asr_submodel(dummy)
    assert dummy._asr_pipe is None


def test_faster_whisper_pascal_sm61_selects_int8_and_drops_unsupported_float16(monkeypatch):
    from libs.kb_utils.faster_whisper_transcriber import FasterWhisperTranscriber

    transcriber = FasterWhisperTranscriber(model_size="large-v3-turbo", device="cuda", compute_type="float16")
    monkeypatch.setattr(transcriber, "_cuda_compute_preferences", lambda: ["int8", "float32"])
    device, prefs = transcriber._infer_runtime()
    assert device == "cuda"
    assert prefs == ["int8", "float32"]


def test_windows_launcher_profiles_and_offline_wiring(tmp_path):
    launcher = _load_windows_launcher()

    p_1060_6g = launcher.build_GpuProfile_from_values(
        available=True,
        name="NVIDIA GeForce GTX 1060 6GB",
        count=1,
        major=6,
        minor=1,
        total_mb=6144,
        free_mb=5100,
        env={},
    )
    assert p_1060_6g.tier == "ultra_low"
    assert p_1060_6g.low_vram_mode is True
    assert p_1060_6g.eager_release is True
    assert p_1060_6g.gpu_slots == 1

    p_3060_12g = launcher.build_GpuProfile_from_values(
        available=True,
        name="NVIDIA GeForce RTX 3060 Laptop GPU",
        count=1,
        major=8,
        minor=6,
        total_mb=12288,
        free_mb=10500,
        env={},
    )
    assert p_3060_12g.tier == "low"
    assert p_3060_12g.low_vram_mode is True
    assert p_3060_12g.eager_release is True
    assert p_3060_12g.gpu_slots == 1

    p_4090_24g = launcher.build_GpuProfile_from_values(
        available=True,
        name="NVIDIA GeForce RTX 4090",
        count=1,
        major=8,
        minor=9,
        total_mb=24564,
        free_mb=23000,
        env={},
    )
    assert p_4090_24g.tier == "high"
    assert p_4090_24g.low_vram_mode is False
    assert p_4090_24g.gpu_slots == 2

    # Verify offline directory wiring and cloud-parity env construction
    app_root = tmp_path / "KB-AI-Offline"
    (app_root / "backend" / "libs" / "voicevloning" / "indextts2").mkdir(parents=True)
    (app_root / "backend" / "libs" / "voicevloning" / "cvStudio").mkdir(parents=True)
    (app_root / "backend" / "libs" / "models").mkdir(parents=True)
    (app_root / "backend" / "libs" / "assets").mkdir(parents=True)
    (app_root / "frontend-b" / "dist").mkdir(parents=True)
    (app_root / "hyperframes-renderer").mkdir(parents=True)
    for m in ("core", "indextts2", "clearvoice", "sensevoice", "fonts"):
        (app_root / "models" / m).mkdir(parents=True)
    (app_root / "models" / "content_safety" / "hf" / "hub" / "models--Freepik--nsfw_image_detector").mkdir(parents=True)
    (app_root / "downloads" / "desktop" / "update").mkdir(parents=True)
    (app_root / "downloads" / "desktop" / "update" / "KB-AI-Desktop-Setup-1.6.0.exe").write_bytes(b"exe")

    paths = launcher.wire_offline_directories(app_root, {})
    assert (app_root / "backend" / "models").exists()
    assert (app_root / "backend" / "desktop-releases").exists()
    assert (paths["data_dir"] / "hf" / "hub" / "models--Freepik--nsfw_image_detector").exists()

    binaries = {"python": sys.executable, "ffmpeg": "/usr/bin/ffmpeg", "node": "/usr/bin/node", "chromium": "/opt/chrome"}
    env = launcher.build_runtime_environment(app_root, {}, paths, binaries, p_1060_6g)
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["APP_AUTH_REQUIRED"] == "true"
    assert env["APP_ADMIN_USERNAME"] == "admin"
    assert env["KB_LOW_VRAM_MODE"] == "true"
    assert env["KB_LOW_VRAM_EAGER_RELEASE"] == "true"
    assert env["APP_GPU_SLOTS_PER_DEVICE"] == "1"

    roles = launcher.build_managed_roles(app_root, env, paths, binaries, p_1060_6g)
    assert [r.name for r in roles] == ["hf-renderer", "kb-ai", "worker-gpu-0-1", "worker-local-aux"]
    assert Path(env["TEMP"]).parts[-2:] == ("runtime", "temp")
    assert env["KB_ASCII_APP_ROOT"] == str(launcher._abspath(app_root))


def test_ascii_alias_path_deterministic_for_chinese_folders(monkeypatch):
    import os

    if os.name != "nt":
        monkeypatch.setenv("PUBLIC", "/tmp/kb_public")
    launcher_path = REPO_ROOT / "scripts" / "windows_local_launcher.py"
    spec = importlib.util.spec_from_file_location("windows_local_launcher_alias", launcher_path)
    assert spec and spec.loader
    launcher = importlib.util.module_from_spec(spec)
    sys.modules["windows_local_launcher_alias"] = launcher
    spec.loader.exec_module(launcher)

    cn_path = Path(r"F:\百度网盘下载\老王讲AI 1060真机实测\KB-AI-Studio-Windows-v1.0")
    alias = launcher._ascii_alias_path_for(cn_path)
    assert str(alias).isascii()
    assert ".kb-ai-runtime" in str(alias)
    assert alias == launcher._ascii_alias_path_for(cn_path)
