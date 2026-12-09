from __future__ import annotations

import hashlib
import http.server
import json
import socketserver
import sys
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import download_models as dm  # noqa: E402


def test_parse_modelscope_and_huggingface_manifests_filter_docs_and_desktop() -> None:
    ms_payload = {
        "Code": 200,
        "Data": {
            "Files": [
                {"Type": "blob", "Path": ".gitattributes", "Size": 100, "Sha256": ""},
                {"Type": "blob", "Path": "README.md", "Size": 2000, "Sha256": ""},
                {"Type": "blob", "Path": "docs/assets/hero.png", "Size": 5000, "Sha256": ""},
                {"Type": "blob", "Path": "../escape.bin", "Size": 10, "Sha256": ""},
                {
                    "Type": "blob",
                    "Path": "core/dlp.onnx",
                    "Size": 1024,
                    "Sha256": "a" * 64,
                },
                {
                    "Type": "blob",
                    "Path": "desktop/update/KB-AI-Desktop-Setup-1.6.0.exe",
                    "Size": 2048,
                    "Sha256": "b" * 64,
                },
            ]
        },
    }
    with_desktop = dm.parse_modelscope_files(ms_payload, include_desktop=True)
    assert [e.path for e in with_desktop] == [
        "core/dlp.onnx",
        "desktop/update/KB-AI-Desktop-Setup-1.6.0.exe",
    ]
    without_desktop = dm.parse_modelscope_files(ms_payload, include_desktop=False)
    assert [e.path for e in without_desktop] == ["core/dlp.onnx"]

    hf_payload = [
        {"type": "file", "path": "README.md", "size": 500},
        {"type": "file", "path": "docs/01.md", "size": 500},
        {"type": "file", "path": "core/dlp.onnx", "size": 1024, "lfs": {"oid": "c" * 64, "size": 1024}},
        {"type": "file", "path": "desktop/macos/arm64/KB-AI-Desktop-1.6.0-mac-arm64.dmg", "size": 4096},
    ]
    assert [e.path for e in dm.parse_huggingface_files(hf_payload, include_desktop=False)] == ["core/dlp.onnx"]
    hf_full = dm.parse_huggingface_files(hf_payload, include_desktop=True)
    assert len(hf_full) == 2
    assert hf_full[0].sha256 == "c" * 64


def test_range_resume_sha256_verification_and_mirror_failover(tmp_path: Path) -> None:
    content_dlp = b"KBAI-DLP-WEIGHTS-" * 2048
    sha_dlp = hashlib.sha256(content_dlp).hexdigest()
    content_exe = b"MZ-DESKTOP-INSTALLER-" * 1024
    sha_exe = hashlib.sha256(content_exe).hexdigest()

    files_db = {
        "core/dlp.onnx": (content_dlp, sha_dlp),
        "desktop/update/KB-AI-Desktop-Setup-1.6.0.exe": (content_exe, sha_exe),
    }

    class MockHubHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/broken/"):
                self.send_response(503)
                self.end_headers()
                return

            if self.path.startswith("/ms/api/v1/models/laowangAGI/kb-ai-studio/repo/files"):
                body = json.dumps(
                    {
                        "Code": 200,
                        "Data": {
                            "Files": [
                                {"Type": "blob", "Path": "README.md", "Size": 12, "Sha256": ""},
                                *(
                                    {"Type": "blob", "Path": k, "Size": len(v[0]), "Sha256": v[1]}
                                    for k, v in files_db.items()
                                ),
                            ]
                        },
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/ms/api/v1/models/laowangAGI/kb-ai-studio/repo?"):
                from urllib.parse import parse_qs, urlsplit

                qs = parse_qs(urlsplit(self.path).query)
                file_path = qs.get("FilePath", [""])[0]
                blob, _sha = files_db[file_path]
                range_hdr = self.headers.get("Range")
                if range_hdr and range_hdr.startswith("bytes="):
                    offset = int(range_hdr.split("=")[1].split("-")[0])
                    sliced = blob[offset:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {offset}-{len(blob) - 1}/{len(blob)}")
                    self.send_header("Content-Length", str(len(sliced)))
                    self.end_headers()
                    self.wfile.write(sliced)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return

            self.send_response(404)
            self.end_headers()

    with socketserver.TCPServer(("127.0.0.1", 0), MockHubHandler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            target = tmp_path / "models"
            (target / "core").mkdir(parents=True)
            # Pre-seed partial .kbpart file to exercise HTTP 206 Range resume!
            (target / "core" / ".dlp.onnx.kbpart").write_bytes(content_dlp[:500])

            sources = [
                dm.MirrorSource(
                    name="Broken Primary",
                    kind="huggingface",
                    base_url=f"http://127.0.0.1:{port}/broken",
                    repo_id="laowang-agi/kb-ai-studio",
                ),
                dm.MirrorSource(
                    name="Local Mock ModelScope",
                    kind="modelscope",
                    base_url=f"http://127.0.0.1:{port}/ms",
                    repo_id="laowangAGI/kb-ai-studio",
                    revision="master",
                ),
            ]
            dm.sync_all_models(target, include_desktop=True, workers=2, sources=sources)

            assert (target / "core" / "dlp.onnx").read_bytes() == content_dlp
            assert (target / "desktop" / "update" / "KB-AI-Desktop-Setup-1.6.0.exe").read_bytes() == content_exe
            assert not (target / "README.md").exists()
            assert not (target / "core" / ".dlp.onnx.kbpart").exists()
        finally:
            httpd.shutdown()
