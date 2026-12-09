from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.forced_alignment_service import (  # noqa: E402
    AlignmentLowConfidence,
    ForcedAlignmentUnavailable,
    get_forced_alignment_service,
)


def _read_text(args: argparse.Namespace) -> str:
    if args.text_file:
        return Path(args.text_file).read_text(encoding="utf-8")
    return args.text or ""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Probe experimental MMS_FA character-level forced alignment for subtitle timing.",
    )
    parser.add_argument("--audio", required=True, help="Path to a 16k/any-rate audio file.")
    parser.add_argument("--text", default="", help="Reference text to align.")
    parser.add_argument("--text-file", default="", help="UTF-8 file containing reference text.")
    parser.add_argument("--device", default="auto", help="auto, cpu, cuda, cuda:0 ...")
    parser.add_argument("--min-score", type=float, default=None, help="Mean/char low-score threshold.")
    parser.add_argument("--max-low-score-ratio", type=float, default=None, help="Allowed low-score char ratio.")
    parser.add_argument("--allow-low-score", action="store_true", help="Return JSON even when confidence gate fails.")
    parser.add_argument("--out", default="", help="Optional JSON output path.")
    parser.add_argument("--preview", type=int, default=20, help="Number of aligned chars to print in summary.")
    args = parser.parse_args()

    text = _read_text(args).strip()
    if not text:
        print("Reference text is empty. Pass --text or --text-file.", file=sys.stderr)
        return 2

    service = get_forced_alignment_service()
    try:
        result = service.align(
            args.audio,
            text,
            device=args.device,
            min_score=args.min_score,
            max_low_score_ratio=args.max_low_score_ratio,
            strict=not args.allow_low_score,
        )
        payload = result.to_dict()
        status = "ok"
    except AlignmentLowConfidence as exc:
        payload = exc.result.to_dict()
        payload["warning"] = str(exc)
        status = "low_confidence"
        if not args.allow_low_score:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 3
    except (ForcedAlignmentUnavailable, Exception) as exc:
        print(f"Forced alignment probe failed: {exc}", file=sys.stderr)
        return 1

    payload["status"] = status
    if args.out:
        output_path = Path(args.out)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    preview_items = payload.get("chars", [])[: max(args.preview, 0)]
    print(
        json.dumps(
            {
                "status": status,
                "device": payload.get("device"),
                "duration": payload.get("duration"),
                "elapsed": payload.get("elapsed"),
                "mean_score": payload.get("mean_score"),
                "low_score_ratio": payload.get("low_score_ratio"),
                "char_count": len(payload.get("chars", [])),
                "preview": preview_items,
                "out": args.out or None,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
