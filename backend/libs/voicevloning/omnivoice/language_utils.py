"""Language options exposed by OmniVoice's official language map."""

from __future__ import annotations

from functools import lru_cache
from typing import Callable, Optional

_COMMON_LANGUAGE_NAMES = {
    "english",
    "japanese",
    "korean",
    "german",
    "spanish",
    "french",
    "italian",
    "russian",
}

_COMMON_CODE_ALIASES = {
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "ru": "Russian",
    "zh": "Chinese",
}

_FALLBACK_LANGUAGE_NAMES = {
    "chinese": "zh",
    "english": "en",
    "japanese": "ja",
    "korean": "ko",
    "german": "de",
    "spanish": "es",
    "french": "fr",
    "italian": "it",
    "russian": "ru",
}


@lru_cache(maxsize=1)
def _load_official_language_map() -> tuple[dict[str, str], set[str], Callable[[str], str]]:
    try:
        from omnivoice.utils.lang_map import LANG_IDS, LANG_NAME_TO_ID, LANG_NAMES, lang_display_name

        return dict(LANG_NAME_TO_ID), set(LANG_IDS), lang_display_name
    except Exception:
        return dict(_FALLBACK_LANGUAGE_NAMES), set(_FALLBACK_LANGUAGE_NAMES.values()), lambda name: name.title()


@lru_cache(maxsize=1)
def _language_options() -> tuple[list[dict], dict[str, str], set[str]]:
    name_to_id, language_ids, display_name = _load_official_language_map()
    options: list[dict] = []
    aliases: dict[str, str] = {}

    for raw_name, language_id in sorted(name_to_id.items(), key=lambda item: display_name(item[0]).casefold()):
        display = display_name(raw_name)
        option = {
            "code": display,
            "id": language_id,
            "name": display,
            "english_name": raw_name,
            "common": raw_name in _COMMON_LANGUAGE_NAMES,
        }
        options.append(option)
        aliases[display.casefold()] = display
        aliases[raw_name.casefold()] = display
        aliases[language_id.casefold()] = display

    for alias, display in _COMMON_CODE_ALIASES.items():
        if display.casefold() in aliases:
            aliases[alias] = aliases[display.casefold()]

    return options, aliases, language_ids


def normalize_omnivoice_language(value: Optional[str]) -> str | None:
    requested = str(value or "").strip()
    if not requested or requested.casefold() == "auto":
        return None

    _, aliases, _ = _language_options()
    normalized = aliases.get(requested.casefold())
    if normalized:
        return normalized

    supported = ", ".join(item["name"] for item in get_omnivoice_language_options()[:20])
    raise ValueError(f"OmniVoice 不支持该朗读语种：{value}。可选语种示例：{supported} ...")


def get_omnivoice_language_options() -> list[dict]:
    options, _, _ = _language_options()
    return options
