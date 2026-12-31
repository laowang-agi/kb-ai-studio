"""Shared lossless font subsetting for HyperFrames render payloads."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List


logger = logging.getLogger(__name__)

# Cover titles only supply their current text to the renderer. Keep common
# punctuation ready as well so small title edits do not unexpectedly miss the
# punctuation glyphs used by the product UI.
COVER_FONT_PUNCTUATION_SAFETY_TEXT = (
    " \u00a0，。！？、；：‘’“”（）【】《》〈〉—…·"
    ",.!?;:'\"()[]{}<>-_/\\+&%#@*"
)


def build_hyperframes_font_subsets(
    *,
    data_dir: str | Path,
    role_fonts: Dict[str, Dict[str, str]],
    role_texts: Dict[str, str],
    event_logger: logging.Logger | None = None,
) -> tuple[Dict[str, str], List[Dict[str, Any]]]:
    """Create cached, lossless WOFF2 subsets and fall back to source fonts.

    This is the single implementation shared by captions and covers. The
    source-font metadata plus requested character set forms the existing v1
    SHA256 cache key. A subsetting error is deliberately non-fatal: callers
    receive the original font path so HyperFrames can keep its slower full-font
    copy/render behavior.
    """

    log = event_logger or logger
    requested_by_source: Dict[Path, set[str]] = {}
    roles_by_source: Dict[Path, List[str]] = {}
    for role, font in role_fonts.items():
        raw_path = str(font.get("path") or "").strip()
        if not raw_path:
            continue
        source_path = Path(raw_path).resolve()
        requested_by_source.setdefault(source_path, set()).update(role_texts.get(role) or "")
        roles_by_source.setdefault(source_path, []).append(role)

    resolved_paths: Dict[str, str] = {}
    metrics: List[Dict[str, Any]] = []
    # The renderer runs in a separate container with a different working
    # directory, so every filesystem path crossing that boundary must be
    # absolute even when the configured data directory is relative.
    cache_dir = (Path(data_dir) / "cache" / "hyperframes_font_subsets").resolve()
    protected_cache_paths: set[Path] = set()
    for source_path, requested_chars in requested_by_source.items():
        started_at = time.perf_counter()
        output_path = source_path
        cache_hit = False
        error = ""
        try:
            source_stat = source_path.stat()
            glyph_text = "".join(sorted(requested_chars | set(" \u00a0")))
            cache_key = hashlib.sha256(
                f"v1\0{source_path}\0{source_stat.st_size}\0{source_stat.st_mtime_ns}\0{glyph_text}".encode("utf-8")
            ).hexdigest()[:24]
            cache_dir.mkdir(parents=True, exist_ok=True)
            candidate = cache_dir / f"{source_path.stem}-{cache_key}.woff2"
            if candidate.exists() and candidate.stat().st_size > 0:
                output_path = candidate
                cache_hit = True
                candidate.touch()
            else:
                from fontTools import subset

                options = subset.Options()
                options.layout_features = ["*"]
                options.recalc_timestamp = False
                options.flavor = "woff2"
                # Keep source tables lazy. Eager loading expands every glyf in
                # large CJK fonts before subsetting; lazy loading expands only
                # retained glyphs and produces the same deterministic WOFF2.
                font = subset.load_font(str(source_path), options, lazy=True)
                try:
                    subsetter = subset.Subsetter(options=options)
                    subsetter.populate(text=glyph_text)
                    subsetter.subset(font)
                    temp_path = candidate.with_name(
                        f".{candidate.stem}-{os.getpid()}-{time.time_ns()}.woff2"
                    )
                    try:
                        subset.save_font(font, str(temp_path), options)
                        os.replace(temp_path, candidate)
                    finally:
                        temp_path.unlink(missing_ok=True)
                finally:
                    font.close()
                output_path = candidate
            protected_cache_paths.add(candidate)
        except Exception as exc:
            error = str(exc)
            log.warning("Render font subsetting failed for %s: %s", source_path, exc)

        for role in roles_by_source[source_path]:
            resolved_paths[role] = str(output_path)
        metrics.append({
            "roles": roles_by_source[source_path],
            "source_bytes": source_path.stat().st_size if source_path.exists() else 0,
            "subset_bytes": output_path.stat().st_size if output_path.exists() else 0,
            "cache_hit": cache_hit,
            "elapsed_ms": int((time.perf_counter() - started_at) * 1000),
            "error": error,
        })
    try:
        max_entries = max(32, int(os.getenv("HF_CAPTION_FONT_SUBSET_CACHE_MAX") or "512"))
        cached_files = sorted(
            cache_dir.glob("*.woff2"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )
        for stale_path in cached_files[max_entries:]:
            if stale_path not in protected_cache_paths:
                stale_path.unlink(missing_ok=True)
    except Exception as exc:
        log.warning("Failed to prune render font subset cache: %s", exc)
    return resolved_paths, metrics
