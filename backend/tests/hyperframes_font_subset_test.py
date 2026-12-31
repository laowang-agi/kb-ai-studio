import hashlib
from pathlib import Path

from fontTools import subset

from app.services.hyperframes_font_subset import build_hyperframes_font_subsets


FONT_PATH = Path(__file__).resolve().parents[1] / "libs" / "assets" / "font" / "arial.ttf"


def test_shared_font_subset_keeps_v1_cache_key_and_hits_warm_cache(tmp_path, monkeypatch):
    role_fonts = {
        "main": {"path": str(FONT_PATH)},
        "title": {"path": str(FONT_PATH)},
    }
    role_texts = {"main": "Hello", "title": "World!"}
    original_load_font = subset.load_font
    lazy_values = []

    def record_lazy_load(*args, **kwargs):
        lazy_values.append(kwargs.get("lazy"))
        return original_load_font(*args, **kwargs)

    monkeypatch.setattr(subset, "load_font", record_lazy_load)

    cold_paths, cold_metrics = build_hyperframes_font_subsets(
        data_dir=tmp_path,
        role_fonts=role_fonts,
        role_texts=role_texts,
    )

    source_path = FONT_PATH.resolve()
    glyph_text = "".join(sorted(set("HelloWorld!") | set(" \u00a0")))
    source_stat = source_path.stat()
    cache_key = hashlib.sha256(
        f"v1\0{source_path}\0{source_stat.st_size}\0{source_stat.st_mtime_ns}\0{glyph_text}".encode("utf-8")
    ).hexdigest()[:24]
    expected_path = (
        tmp_path / "cache" / "hyperframes_font_subsets" / f"{source_path.stem}-{cache_key}.woff2"
    ).resolve()

    assert cold_paths == {"main": str(expected_path), "title": str(expected_path)}
    assert lazy_values == [True]
    assert expected_path.is_file()
    assert expected_path.stat().st_size > 0
    assert cold_metrics == [{
        "roles": ["main", "title"],
        "source_bytes": source_path.stat().st_size,
        "subset_bytes": expected_path.stat().st_size,
        "cache_hit": False,
        "elapsed_ms": cold_metrics[0]["elapsed_ms"],
        "error": "",
    }]

    warm_paths, warm_metrics = build_hyperframes_font_subsets(
        data_dir=tmp_path,
        role_fonts=role_fonts,
        role_texts=role_texts,
    )

    assert warm_paths == cold_paths
    assert warm_metrics[0]["cache_hit"] is True
    assert warm_metrics[0]["elapsed_ms"] < 1000
    assert warm_metrics[0]["error"] == ""


def test_shared_font_subset_failure_logs_and_returns_full_font(tmp_path, monkeypatch, caplog):
    def fail_load_font(*args, **kwargs):
        raise RuntimeError("bad font table")

    monkeypatch.setattr(subset, "load_font", fail_load_font)

    paths, metrics = build_hyperframes_font_subsets(
        data_dir=tmp_path,
        role_fonts={"cover": {"path": str(FONT_PATH)}},
        role_texts={"cover": "Fallback"},
    )

    assert paths == {"cover": str(FONT_PATH.resolve())}
    assert metrics[0]["cache_hit"] is False
    assert metrics[0]["source_bytes"] == FONT_PATH.stat().st_size
    assert metrics[0]["subset_bytes"] == FONT_PATH.stat().st_size
    assert metrics[0]["error"] == "bad font table"
    assert "Render font subsetting failed" in caplog.text
    assert "bad font table" in caplog.text
