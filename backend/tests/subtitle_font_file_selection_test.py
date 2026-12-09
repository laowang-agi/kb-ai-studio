from pathlib import Path

from libs.kb_utils.subtitle_generator import SubtitleGenerator


def test_font_display_name_prefers_localized_cjk_metadata_and_filename():
    assert SubtitleGenerator._font_display_name(
        Path("mayushouxie.ttf"),
        "Aa漫语手写体",
        "AaManYuShouXieTi",
    ) == "Aa漫语手写体"
    assert SubtitleGenerator._font_display_name(
        Path("仙人掌明體.ttf"),
        "Cactus Classical Serif Regular",
        "Cactus Classical Serif",
    ) == "仙人掌明體"


def test_font_file_identifier_match_is_case_insensitive(tmp_path, monkeypatch):
    font_path = tmp_path / "arial.ttf"
    font_path.write_bytes(b"font")
    monkeypatch.setattr(SubtitleGenerator, "_get_project_font_dir", lambda: tmp_path)

    assert SubtitleGenerator.resolve_font_file_path("Arial") == font_path.resolve()


def test_exact_font_file_resolves_to_its_browser_family(tmp_path, monkeypatch):
    selected_path = tmp_path / "family-black.ttf"
    selected_path.write_bytes(b"font")
    family_entry = {
        "display_name": "Family",
        "file_name": "Family",
        "family": "Family",
        "files": [
            {"id": "family-regular", "weight": 400},
            {"id": "family-black", "weight": 900},
        ],
    }

    monkeypatch.setattr(SubtitleGenerator, "resolve_font_file_path", lambda value: selected_path if value == "family-black" else None)
    monkeypatch.setattr(SubtitleGenerator, "resolve_font_entry", lambda value: family_entry if value == "family-black" else None)
    monkeypatch.setattr(SubtitleGenerator, "_extract_font_metadata", lambda path: {"family": "Family"})
    monkeypatch.setattr(SubtitleGenerator, "font_supports_text", lambda path, text: True)

    assert SubtitleGenerator.resolve_effective_family("family-black", "subtitle") == ("Family", False)


def test_available_fonts_exposes_only_hyperframes_font_fields(tmp_path, monkeypatch):
    font_path = tmp_path / "TaoBaoMaiCaiTi-Regular.ttf"
    font_path.write_bytes(b"font")
    monkeypatch.setattr(SubtitleGenerator, "_get_project_font_dir", lambda: tmp_path)
    monkeypatch.setattr(SubtitleGenerator, "_FONT_CACHE_KEY", None)
    monkeypatch.setattr(SubtitleGenerator, "_FONT_CACHE_ENTRIES", [])
    monkeypatch.setattr(
        SubtitleGenerator,
        "_extract_font_metadata",
        lambda path: {
            "family": "TaoBaoMaiCaiTi",
            "display_name": "淘宝买菜体",
            "weight": 400,
            "style": "normal",
        },
    )
    monkeypatch.setattr(SubtitleGenerator, "font_supports_text", lambda path, text: True)

    fonts = SubtitleGenerator.get_available_fonts()

    assert fonts == [
        {
            "display_name": "TaoBaoMaiCaiTi",
            "file_name": "TaoBaoMaiCaiTi",
            "family": "TaoBaoMaiCaiTi",
            "source": "project",
            "supports_cjk": True,
            "files": [
                {
                    "id": "TaoBaoMaiCaiTi-Regular",
                    "display_name": "淘宝买菜体",
                    "weight": 400,
                    "style": "normal",
                    "url": "/subtitle/fonts/TaoBaoMaiCaiTi-Regular/file",
                }
            ],
        }
    ]
    assert SubtitleGenerator.resolve_font_file_path("淘宝买菜体") == font_path.resolve()
    assert SubtitleGenerator.get_font_file_response_entry("淘宝买菜体")["id"] == "TaoBaoMaiCaiTi-Regular"
    assert "ass_family" not in fonts[0]
    assert "ass_usable" not in fonts[0]["files"][0]
