"""Run one real HyperFrames subtitle render against a local caption sidecar.

This diagnostic intentionally writes only to an explicit output path.  It does
not submit an async task, mutate a project, or touch a deployed service.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.subtitle_service import SubtitleService  # noqa: E402


def probe_video(path: Path) -> dict:
    process = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=index,codec_name,width,height,avg_frame_rate,nb_frames",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(process.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-video", required=True, type=Path)
    parser.add_argument("--srt", required=True, type=Path)
    parser.add_argument("--renderer-url", required=True)
    parser.add_argument("--encoder", choices=("libx264", "auto", "h264_nvenc"), required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    source_video = args.source_video.resolve()
    srt_path = args.srt.resolve()
    output_path = args.output.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)

    os.environ["HF_CAPTION_RENDERER_URL"] = args.renderer_url.rstrip("/")
    os.environ["HF_CAPTION_VIDEO_ENCODER"] = args.encoder
    os.environ["HF_KEEP_CAPTION_WORKSPACE"] = "1"
    os.environ.setdefault("HF_CAPTION_FFMPEG_THREADS", "8")

    style = {
        "font_name": "Alibaba PuHuiTi 3.0",
        "font_size": 66,
        "font_color": "#ffffff",
        "stroke_color": "#111111",
        "stroke_width": 3,
        "bold": True,
        "letter_spacing": 2,
        "line_spacing": 1.25,
        "margin_lr": 120,
        "align": "bottom-center",
        "position_x": 0,
        "position_y": 360,
        "animation": "karaoke",
        "keyword_enable": True,
        "keywords": ["测试", "设备"],
        "keyword_font_size": 72,
        "keyword_font_color": "#facc15",
        "keyword_stroke_color": "#111111",
        "keyword_stroke_width": 3,
        "keyword_bold": True,
        "highlight_scale": 1.08,
        "shadow_color": "#000000",
        "shadow_alpha": 55,
        "shadow_depth": 4,
        "shadow_blur": 1,
        "title_enable": True,
        "title_font_size": 82,
        "title_font_color": "#22d3ee",
        "title_stroke_color": "#082f49",
        "title_stroke_width": 3,
        "title_bold": True,
        "title_align": "top-center",
        "title_position_x": 0,
        "title_position_y": -360,
        "title_start_time": 0.25,
        "title_duration": 1.4,
        "title_animation": "scale",
    }
    service = SubtitleService(data_dir=BACKEND_ROOT / "data")
    started_at = time.perf_counter()
    result = service.render_subtitle_hyperframes(
        video_path=source_video,
        srt_path=srt_path,
        style=style,
        output_path=output_path,
        title_text="GPU 字幕渲染测试",
    )
    wall_ms = int((time.perf_counter() - started_at) * 1000)
    report = {
        "ok": bool(result.get("success")),
        "renderer_url": args.renderer_url,
        "requested_encoder": args.encoder,
        "source_video": str(source_video),
        "srt": str(srt_path),
        "output": str(output_path),
        "wall_ms": wall_ms,
        "render_metrics": result.get("render_metrics") or {},
        "output_probe": probe_video(output_path),
    }
    report_path = args.report.resolve() if args.report else output_path.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**report, "report": str(report_path)}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
