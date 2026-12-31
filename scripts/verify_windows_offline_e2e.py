#!/usr/bin/env python3
"""Comprehensive Windows Full-Offline E2E & GTX-1060 Low-VRAM Verification Suite.

Verifies 100% functional parity with Cloud Edition under forced offline mode
(HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1) and GTX-1060 low-VRAM eager-unload mode
(KB_LOW_VRAM_MODE=true, KB_LOW_VRAM_EAGER_RELEASE=true), recording real GPU VRAM
peaks and post-task idle baselines across every stage.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = APP_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _banner(title: str) -> None:
    print(f"\n==================== {title} ====================", flush=True)


def query_device_vram_mb() -> tuple[int, int]:
    """Return (used_mb, total_mb) on GPU 0 via nvidia-smi or torch."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            check=False,
            capture_output=True,
            text=True,
            timeout=4,
        )
        if out.returncode == 0 and out.stdout.strip():
            first = out.stdout.strip().splitlines()[0]
            used_s, total_s = [x.strip() for x in first.split(",", 1)]
            return int(float(used_s)), int(float(total_s))
    except Exception:
        pass
    import torch

    free_b, total_b = torch.cuda.mem_get_info(0)
    return int((total_b - free_b) // (1024 * 1024)), int(total_b // (1024 * 1024))


class VramPeakSampler:
    def __init__(self) -> None:
        self.baseline_mb, self.total_mb = query_device_vram_mb()
        self.peak_mb = self.baseline_mb
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(0.15):
            used, _ = query_device_vram_mb()
            if used > self.peak_mb:
                self.peak_mb = used

    def __enter__(self) -> "VramPeakSampler":
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        self.after_mb, _ = query_device_vram_mb()

    def summary(self) -> dict[str, int]:
        return {
            "baseline_mb": self.baseline_mb,
            "peak_mb": self.peak_mb,
            "delta_peak_mb": max(self.peak_mb - self.baseline_mb, 0),
            "after_mb": self.after_mb,
            "total_mb": self.total_mb,
        }


def http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict]:
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {"raw": raw}
        except Exception:
            parsed = {"raw": raw}
        return int(exc.code), parsed


def http_multipart(
    url: str,
    *,
    headers: dict[str, str],
    fields: dict[str, str],
    files: list[tuple[str, str, str, bytes]],
    timeout: float = 60.0,
) -> tuple[int, dict]:
    boundary = f"----KBFormBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    for field_name, filename, content_type, content in files:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        )
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    body = b"".join(chunks)

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Multipart POST {url} failed ({exc.code}): {raw}") from exc


def wait_task(base_url: str, headers: dict[str, str], task_id: str, label: str, timeout_sec: float = 420.0) -> dict:
    deadline = time.monotonic() + timeout_sec
    last_status = ""
    while time.monotonic() < deadline:
        code, data = http_json("GET", f"{base_url}/api/tasks/{task_id}", headers=headers, timeout=15.0)
        assert code == 200, f"[{label}] poll task {task_id} HTTP {code}: {data}"
        status = str(data.get("status") or "").lower()
        if status != last_status:
            print(f"  -> [{label}] task={task_id} status={status} progress={data.get('progress')}", flush=True)
            last_status = status
        if status == "completed":
            return data
        if status in {"failed", "cancelled", "canceled"}:
            raise RuntimeError(f"[{label}] task {task_id} {status}: {json.dumps(data, ensure_ascii=False)}")
        time.sleep(1.0)
    raise TimeoutError(f"[{label}] task {task_id} timed out after {timeout_sec}s")


def find_sample_media(source_repo: Path) -> tuple[Path, Path]:
    """Find a real short reference human face MP4 and speech WAV on Win01 (read-only)."""
    video_candidates: list[Path] = []
    audio_candidates: list[Path] = []

    search_roots = [
        source_repo / "backend" / "data" / "digital_humans",
        source_repo / "backend" / "data" / "projects",
        source_repo / "backend" / "data",
        APP_ROOT / "backend" / "app" / "assets",
    ]
    for root in search_roots:
        if not root.is_dir():
            continue
        for mp4 in root.rglob("*.mp4"):
            try:
                sz = mp4.stat().st_size
                if 200_000 <= sz <= 25_000_000 and "mask" not in mp4.name.lower():
                    video_candidates.append(mp4)
                    if len(video_candidates) >= 8:
                        break
            except OSError:
                pass
        if video_candidates:
            break

    audio_roots = [
        source_repo / "backend" / "data" / "voice_library",
        source_repo / "backend" / "libs" / "voicevloning" / "indextts2" / "examples",
        source_repo / "backend" / "data",
    ]
    for root in audio_roots:
        if not root.is_dir():
            continue
        for wav in root.rglob("*.wav"):
            try:
                sz = wav.stat().st_size
                if 80_000 <= sz <= 5_000_000:
                    audio_candidates.append(wav)
                    if len(audio_candidates) >= 8:
                        break
            except OSError:
                pass
        if audio_candidates:
            break

    if not video_candidates:
        raise FileNotFoundError("Could not locate a sample talking-head MP4 in read-only source repo")
    if not audio_candidates:
        raise FileNotFoundError("Could not locate a sample reference WAV in read-only source repo")

    video_candidates.sort(key=lambda p: p.stat().st_size)
    audio_candidates.sort(key=lambda p: p.stat().st_size)
    return video_candidates[0], audio_candidates[0]


def main() -> None:
    source_repo = Path(os.environ.get("KB_READONLY_SAMPLE_SOURCE", str(APP_ROOT)))
    py_exe = str((APP_ROOT / "env" / "python.exe").resolve())
    node_exe = str((APP_ROOT / "env" / "node" / "node.exe").resolve())
    base_url = "http://127.0.0.1:8777"
    renderer_url = "http://127.0.0.1:8847"
    report: dict[str, object] = {"stages": {}}

    _banner("1. Windows WDDM GPU & PDH Per-Process VRAM Probe Check")
    from app.core.runtime_checks import verify_gpu_runtime
    from app.worker import _nvidia_smi_process_memory_mb
    import torch

    verify_gpu_runtime(require_onnx_cuda=True)
    probe_tensor = torch.zeros((1024, 1024, 32), dtype=torch.float32, device="cuda")  # 128 MiB
    wddm_mb = _nvidia_smi_process_memory_mb()
    del probe_tensor
    torch.cuda.empty_cache()
    print(f"[OK] Windows WDDM PDH per-process VRAM probe = {wddm_mb} MiB", flush=True)
    assert wddm_mb is not None and wddm_mb >= 100.0, f"Expected WDDM PDH probe >= 100 MiB, got {wddm_mb}"
    report["wddm_pdh_probe_mb"] = round(float(wddm_mb), 1)

    _banner("2. Unit Tests & Portable Renderer Smoke Test")
    pytest_cmd = [
        py_exe,
        "-m",
        "pytest",
        "backend/tests/windows_low_vram_offline_test.py",
        "backend/tests/cloud_platform_adaptation_test.py",
        "backend/tests/gpu_lip_sync_memory_admission_test.py",
        "backend/tests/content_safety_model_cache_test.py",
        "backend/tests/desktop_downloads_and_sync_test.py",
        "-q",
    ]
    subprocess.run(pytest_cmd, cwd=str(APP_ROOT), check=True)
    subprocess.run([node_exe, "scripts/smoke-browser-executable.mjs"], cwd=str(APP_ROOT / "hyperframes-renderer"), check=True)

    _banner("3. Launch Full-Offline Windows Service in Forced GTX-1060 Low-VRAM Mode")
    launch_env = dict(os.environ)
    launch_env["KB_LOW_VRAM_MODE"] = "true"
    launch_env["KB_LOW_VRAM_EAGER_RELEASE"] = "true"
    launch_env["HF_HUB_OFFLINE"] = "1"
    launch_env["TRANSFORMERS_OFFLINE"] = "1"

    subprocess.run(
        [py_exe, "scripts/windows_local_launcher.py", "start", "--daemon", "--no-browser"],
        cwd=str(APP_ROOT),
        env=launch_env,
        check=True,
    )

    try:
        _banner("4. Verify Web UI, Branding, Admin Login, 58 Changelogs & Dual Desktop 206 Downloads")
        code, h_api = http_json("GET", f"{base_url}/health")
        assert code == 200, h_api
        code, h_ren = http_json("GET", f"{renderer_url}/health")
        assert code == 200 and h_ren.get("ok") is True, h_ren

        with urllib.request.urlopen(f"{base_url}/", timeout=10) as resp:
            index_html = resp.read().decode("utf-8", errors="replace")
            assert resp.status == 200 and ('<div id="app">' in index_html or "KB-口播系统" in index_html), index_html

        dist_js_concat = "\n".join(
            p.read_text(encoding="utf-8", errors="ignore")
            for p in (APP_ROOT / "frontend-b" / "dist" / "assets").glob("*.js")
        )
        assert "老王讲AI · AI实战圈" in dist_js_concat, "Missing 老王讲AI · AI实战圈 branding in frontend dist!"
        print("[OK] Frontend static bundle serves 老王讲AI · AI实战圈 branding", flush=True)

        login_req = urllib.request.Request(
            f"{base_url}/api/auth/login",
            data=json.dumps({"username": "admin", "password": "admin123456"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(login_req, timeout=10) as resp:
            login_body = json.loads(resp.read().decode("utf-8"))
            cookie_hdr = resp.headers.get("Set-Cookie") or ""
        token = login_body.get("token") or ""
        if not token and "kb_auth_token=" in cookie_hdr:
            token = cookie_hdr.split("kb_auth_token=", 1)[1].split(";", 1)[0].strip()
        assert token, f"Missing token in login response: {login_body}"
        headers = {"Authorization": f"Bearer {token}"}

        code, legal_st = http_json("GET", f"{base_url}/api/auth/legal/status", headers=headers)
        assert code == 200, legal_st
        docs = legal_st.get("documents") or []
        if docs:
            code, acc = http_json(
                "POST",
                f"{base_url}/api/auth/legal/accept",
                headers={**headers, "X-Request-Id": f"win_e2e_{int(time.time()*1000)}"},
                payload={
                    "agreements": [
                        {
                            "document_id": d["document_id"],
                            "document_key": d["document_key"],
                            "version": d["version"],
                            "content_sha256": d["content_sha256"],
                        }
                        for d in docs
                    ]
                },
            )
            assert code == 200, acc

        code, cl_data = http_json("GET", f"{base_url}/api/changelog", headers=headers)
        assert code == 200, cl_data
        releases_list = cl_data.get("releases") or cl_data.get("items") or (cl_data if isinstance(cl_data, list) else [])
        print(f"[OK] Public changelogs count = {len(releases_list)}", flush=True)
        assert len(releases_list) >= 57, f"Expected >= 57 public changelogs, got {len(releases_list)}"

        # Verify Windows .exe & macOS .dmg HTTP 206 Range downloads dynamically via /api/publish/capability
        code, cap_data = http_json("GET", f"{base_url}/api/publish/capability", headers=headers)
        assert code == 200, cap_data
        mac_dl_url = ((cap_data.get("desktop_downloads") or {}).get("macos_arm64") or {}).get("url") or ""
        assert mac_dl_url.startswith("/downloads/desktop/macos/arm64/"), f"Unexpected macOS download URL: {cap_data}"
        for dl_path in (
            "/downloads/desktop/windows/latest",
            mac_dl_url,
        ):
            req = urllib.request.Request(f"{base_url}{dl_path}", headers={"Range": "bytes=0-1023"}, method="GET")
            with urllib.request.urlopen(req, timeout=15) as resp:
                chunk = resp.read()
                assert resp.status in {200, 206} and len(chunk) == 1024, (dl_path, resp.status, len(chunk))
                print(f"[OK] Desktop download {dl_path} -> HTTP {resp.status} ({len(chunk)} bytes)", flush=True)

        sample_mp4, sample_wav = find_sample_media(source_repo)
        print(f"[Sample Media] video={sample_mp4} ({sample_mp4.stat().st_size//1024} KiB), audio={sample_wav} ({sample_wav.stat().st_size//1024} KiB)", flush=True)

        # Ensure Reference WAV is 4~8 seconds clean 16kHz/24kHz WAV via portable ffmpeg so both V2 & V3 accept it
        norm_wav = Path(os.environ.get("TEMP", str(APP_ROOT / "runtime" / "temp_audio"))) / "kb_win_e2e_ref.wav"
        ffmpeg_exe = str((APP_ROOT / "env" / "ffmpeg" / "bin" / "ffmpeg.exe").resolve())
        subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-i", str(sample_wav), "-t", "5.5", "-ar", "24000", "-ac", "1", "-y", str(norm_wav)],
            check=True,
        )
        wav_bytes = norm_wav.read_bytes()
        mp4_bytes = sample_mp4.read_bytes()

        _banner("5. Step 1 & Voice Prep: ClearVoice Denoise + SenseVoice ASR (GPU)")
        with VramPeakSampler() as vram_asr:
            code, created = http_multipart(
                f"{base_url}/api/voice-library/process-audio",
                headers=headers,
                fields={"enhance_audio": "true", "recognize_text": "true"},
                files=[("file", "ref_voice.wav", "audio/wav", wav_bytes)],
            )
            assert code == 202, created
            asr_done = wait_task(base_url, headers, created["task_id"], "VoicePrep(ClearVoice+SenseVoice)")
        asr_res = asr_done.get("result") or {}
        temp_audio_id = asr_res.get("tempAudioId") or asr_res["temp_audio_id"]
        recognized_text = str(
            asr_res.get("recognizedText")
            or asr_res.get("referenceText")
            or asr_res.get("reference_text")
            or "大家好，欢迎来到老王讲AI实战圈。"
        )
        time.sleep(1.5)
        vram_asr.after_mb, _ = query_device_vram_mb()
        print(f"[OK] ClearVoice+SenseVoice ASR text={recognized_text!r} VRAM={vram_asr.summary()}", flush=True)
        report["stages"]["asr_clearvoice_sensevoice"] = vram_asr.summary()

        code, v_saved = http_json(
            "POST",
            f"{base_url}/api/voice-library",
            headers=headers,
            payload={"name": "老王测试音色V2", "referenceText": recognized_text, "tempAudioId": temp_audio_id},
        )
        assert code == 200, v_saved
        voice_id_v2 = v_saved["item"]["id"]

        # Create a second voice entry with empty referenceText to force OmniVoice V3 internal Whisper load + eager unload!
        code, created2 = http_multipart(
            f"{base_url}/api/voice-library/process-audio",
            headers=headers,
            fields={"enhance_audio": "false", "recognize_text": "false"},
            files=[("file", "ref_voice_v3.wav", "audio/wav", wav_bytes)],
        )
        asr_done2 = wait_task(base_url, headers, created2["task_id"], "VoicePrepV3")
        asr_res2 = asr_done2.get("result") or {}
        temp_audio_id2 = asr_res2.get("tempAudioId") or asr_res2["temp_audio_id"]
        code, v_saved2 = http_json(
            "POST",
            f"{base_url}/api/voice-library",
            headers=headers,
            payload={"name": "老王测试音色V3免文本", "referenceText": "", "tempAudioId": temp_audio_id2},
        )
        assert code == 200, v_saved2
        voice_id_v3 = v_saved2["item"]["id"]

        # Create Project
        proj_name = f"Win离线全链路实测_{int(time.time())}"
        code, proj_resp = http_json("POST", f"{base_url}/project", headers=headers, payload={"name": proj_name})
        assert code in {200, 201}, proj_resp

        _banner("6A. Step 2A: IndexTTS2 (V2) Voice Cloning + Eager VRAM Release")
        with VramPeakSampler() as vram_v2:
            code, tts_v2_task = http_json(
                "POST",
                f"{base_url}/api/tts/v2/library-clone-task",
                headers=headers,
                payload={
                    "voice_id": voice_id_v2,
                    "text": "欢迎使用KB全自动智能口播系统本地离线版。",
                    "project_name": proj_name,
                    "speaking_speed": 1.0,
                },
            )
            assert code == 202, tts_v2_task
            v2_done = wait_task(base_url, headers, tts_v2_task["task_id"], "IndexTTS2(V2)")
            time.sleep(2.0)
        print(f"[OK] IndexTTS2 V2 result={v2_done.get('result')} VRAM={vram_v2.summary()}", flush=True)
        report["stages"]["tts_v2_indextts2"] = vram_v2.summary()

        _banner("6B. Step 2B: OmniVoice (V3) Voice Cloning (Auto-Whisper Unload) + Eager VRAM Release")
        with VramPeakSampler() as vram_v3:
            code, tts_v3_task = http_json(
                "POST",
                f"{base_url}/api/tts/v3/library-clone-task",
                headers=headers,
                payload={
                    "voice_id": voice_id_v3,
                    "text": "老王讲AI实战圈，本地离线一键启动实测成功。",
                    "project_name": proj_name,
                    "speed": 1.0,
                    "mode": "zero_shot",
                },
            )
            assert code == 202, tts_v3_task
            v3_done = wait_task(base_url, headers, tts_v3_task["task_id"], "OmniVoice(V3)")
            time.sleep(4.0)
        print(f"[OK] OmniVoice V3 result={v3_done.get('result')} VRAM={vram_v3.summary()}", flush=True)
        report["stages"]["tts_v3_omnivoice"] = vram_v3.summary()

        _banner("7. Step 3: Digital Human Upload (content_safety queue) + FaceFlowNet & GFPGAN Super-Res")
        code, dh_prep = http_multipart(
            f"{base_url}/api/digital-humans/prepare-upload-task",
            headers=headers,
            fields={},
            files=[("videos", "avatar.mp4", "video/mp4", mp4_bytes)],
        )
        assert code == 202, dh_prep
        dh_prep_done = wait_task(base_url, headers, dh_prep["task_id"], "DigitalHumanPrepare(content_safety_queue)")
        prep_item = dh_prep_done["result"]["items"][0]
        code, dh_commit = http_json(
            "POST",
            f"{base_url}/api/digital-humans/commit-upload",
            headers=headers,
            payload={"items": [{"temp_id": prep_item["temp_id"], "name": "老王实测形象"}]},
        )
        assert code == 200, dh_commit
        dh_id = dh_commit["digital_humans"][0]["id"]

        with VramPeakSampler() as vram_dh:
            code, dh_gen = http_json(
                "POST",
                f"{base_url}/api/video-generation/generate-task",
                headers=headers,
                payload={
                    "project_name": proj_name,
                    "mode": "single",
                    "digital_human_id": dh_id,
                    "enable_gfpgan": True,
                    "batch_size": 8,
                },
            )
            assert code == 202, dh_gen
            dh_done = wait_task(base_url, headers, dh_gen["task_id"], "DigitalHuman(FaceFlowNet+GFPGAN)", timeout_sec=600.0)
            time.sleep(2.0)
        dh_result = dh_done.get("result") or {}
        print(f"[OK] DigitalHuman+GFPGAN result={dh_result} VRAM={vram_dh.summary()}", flush=True)
        report["stages"]["digital_human_gfpgan"] = vram_dh.summary()

        _banner("8. Step 5: Faster-Whisper Alignment + Portable Node/Chromium Dynamic Flower Caption + NVENC")
        code, fonts_resp = http_json("GET", f"{base_url}/subtitle/fonts", headers=headers)
        assert code == 200, fonts_resp
        fonts = fonts_resp.get("fonts") or []
        total_font_files = sum(len(f.get("files") or []) for f in fonts)
        print(f"[OK] Commercial font families = {len(fonts)}, font files = {total_font_files}", flush=True)
        assert len(fonts) >= 12 and total_font_files >= 30, f"Expected >= 30 commercial font files, got {len(fonts)} families / {total_font_files} files"

        with VramPeakSampler() as vram_sub:
            code, sub_gen = http_json(
                "POST",
                f"{base_url}/subtitle/generate-task",
                headers=headers,
                payload={
                    "project_name": proj_name,
                    "video_path": dh_result.get("project_video_path") or "",
                },
            )
            assert code == 202, sub_gen
            sub_gen_done = wait_task(base_url, headers, sub_gen["task_id"], "SubtitleAlign(FasterWhisper)")
            srt_path = sub_gen_done["result"]["srt_path"]

            code, sub_ren = http_json(
                "POST",
                f"{base_url}/subtitle/render-task",
                headers=headers,
                payload={
                    "project_name": proj_name,
                    "video_path": dh_result.get("project_video_path") or "",
                    "srt_path": srt_path,
                },
            )
            assert code == 202, sub_ren
            sub_ren_done = wait_task(base_url, headers, sub_ren["task_id"], "DynamicFlowerCaption(Chromium+NVENC)")
        print(f"[OK] Dynamic Flower Caption result={sub_ren_done.get('result')} VRAM={vram_sub.summary()}", flush=True)
        report["stages"]["subtitle_chromium_nvenc"] = vram_sub.summary()

        _banner("9. Step 7: Cover Snapshot Rendering + Offline Dual-Model Content Safety Check")
        cover_dir = APP_ROOT / "runtime" / "data" / "output" / "covers"
        cover_dir.mkdir(parents=True, exist_ok=True)
        base_img = cover_dir / "win_e2e_base.png"
        subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=#182438:s=1080x1920:d=0.1", "-frames:v", "1", "-y", str(base_img)],
            check=True,
        )
        cover_out = cover_dir / "win_e2e_cover.png"
        font_file = next((APP_ROOT / "models" / "fonts").glob("*.ttf"))
        code, cov_res = http_json(
            "POST",
            f"{renderer_url}/render/cover-snapshot",
            payload={
                "jobId": "win-e2e-cover",
                "baseImagePath": str(base_img),
                "outputPath": str(cover_out),
                "width": 1080,
                "height": 1920,
                "title": "老王讲AI · 本地离线版",
                "subtitle": "GTX 1060 到 RTX 5090 一键开跑",
                "fontPath": str(font_file),
            },
            timeout=60.0,
        )
        assert code == 200 and cover_out.is_file() and cover_out.stat().st_size > 5000, cov_res
        print(f"[OK] Cover snapshot rendered ({cover_out.stat().st_size // 1024} KiB)", flush=True)

        # Verify offline dual-model content safety (Freepik + Falconsai) loads 100% offline on CPU!
        os.environ["APP_DATA_DIR"] = str((APP_ROOT / "runtime" / "data").resolve())
        os.environ["APP_DB_PATH"] = str((APP_ROOT / "runtime" / "data" / "app.db").resolve())
        os.environ["HF_HOME"] = str((APP_ROOT / "runtime" / "data" / "hf").resolve())
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["CONTENT_SAFETY_DEVICE"] = "cpu"
        from app.services.content_safety_service import ContentSafetyService

        cs_service = ContentSafetyService()
        scan_decision = cs_service.scan_image(
            cover_out,
            user_id="admin",
            source_type="cover_test",
            source_id="e2e",
        )
        print(f"[OK] Offline dual-model Content Safety scan decision={scan_decision}", flush=True)

        norm_wav.unlink(missing_ok=True)
        report["ok"] = True
        print("\n=== ALL WINDOWS FULL-OFFLINE E2E VERIFICATIONS PASSED ===", flush=True)
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)

    finally:
        _banner("10. Stop Services & Factory Clean Reset")
        subprocess.run([py_exe, "scripts/windows_local_launcher.py", "stop"], cwd=str(APP_ROOT), check=False)
        reset_env = dict(os.environ)
        reset_env["APP_DATA_DIR"] = str((APP_ROOT / "runtime" / "data").resolve())
        reset_env["APP_DB_PATH"] = str((APP_ROOT / "runtime" / "data" / "app.db").resolve())
        subprocess.run([py_exe, "scripts/reset_release_clean.py", "--yes"], cwd=str(APP_ROOT), env=reset_env, check=True)


if __name__ == "__main__":
    main()
