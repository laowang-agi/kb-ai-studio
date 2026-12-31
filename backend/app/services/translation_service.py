"""Translation service backed by LLM.

Targets follow the OmniVoice-backed global language set used by scheme two.
"""

from __future__ import annotations

from typing import Optional

from app.core.llm_client import LLMClient, get_llm_client, get_selected_text_model
from app.settings import settings
from app.core.user_context import DEFAULT_USER_ID
from libs.voicevloning.omnivoice.language_utils import get_omnivoice_language_options

COMMON_LANGUAGE_ENGLISH_NAMES = {
    "zh": "chinese",
    "en": "english",
    "ja": "japanese",
    "ko": "korean",
    "de": "german",
    "es": "spanish",
    "fr": "french",
    "it": "italian",
    "ru": "russian",
}


class TranslationService:
    """Translate copy text for the OmniVoice-backed global language path."""

    def __init__(self, llm_client: Optional[LLMClient] = None) -> None:
        self._llm = llm_client

    def list_target_languages(self) -> list[dict]:
        return self._language_targets()

    def is_supported_language(self, code: str) -> bool:
        target_code = str(code or "").strip().lower()
        if not target_code:
            return False
        return self._find_target_entry(target_code) is not None

    def _language_targets(self) -> list[dict]:
        targets: list[dict] = []
        seen_aliases: set[str] = set()

        def remember_aliases(item: dict) -> None:
            for key in ("code", "id", "name", "english_name"):
                value = str(item.get(key) or "").strip().lower()
                if value:
                    seen_aliases.add(value)

        for item in settings.COSYVOICE3_TARGET_LANGUAGES:
            code = str(item.get("code") or "").strip().lower()
            target = {
                **dict(item),
                "english_name": COMMON_LANGUAGE_ENGLISH_NAMES.get(code, item.get("english_name")),
                "type": "language",
                "common": True,
            }
            targets.append(target)
            remember_aliases(target)

        try:
            official_options = get_omnivoice_language_options()
        except Exception:
            official_options = []

        for item in official_options:
            target = {**dict(item), "type": "language", "common": bool(item.get("common"))}
            aliases = {
                str(target.get("code") or "").strip().lower(),
                str(target.get("id") or "").strip().lower(),
                str(target.get("name") or "").strip().lower(),
                str(target.get("english_name") or "").strip().lower(),
            }
            if any(alias and alias in seen_aliases for alias in aliases):
                continue
            targets.append(target)
            remember_aliases(target)
        return targets

    def _find_target_entry(self, target_code: str) -> Optional[dict]:
        normalized = str(target_code or "").strip().lower()
        if not normalized:
            return None
        for item in self.list_target_languages():
            aliases = (
                str(item.get("code") or "").strip().lower(),
                str(item.get("id") or "").strip().lower(),
                str(item.get("name") or "").strip().lower(),
                str(item.get("english_name") or "").strip().lower(),
            )
            if normalized in aliases:
                return item
        return None

    def get_target_entry(self, target_code: str) -> Optional[dict]:
        return self._find_target_entry(target_code)

    def translate_text(
        self,
        text: str,
        target_language_code: str,
        model: Optional[str] = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> dict:
        """Translate text identified by target_language_code.

        Returns: { translated_text, target_code, target_name, target_type, dialect }
        """
        source_text = str(text or "").strip()
        target_code = str(target_language_code or "").strip().lower()
        if not source_text:
            return {
                "translated_text": "",
                "target_code": target_code,
                "target_name": "",
                "target_type": "",
                "dialect": "",
            }

        target_entry = self._find_target_entry(target_code)
        if target_entry is None:
            raise ValueError(f"Unsupported target language: {target_language_code}")

        target_name = str(target_entry.get("name") or target_code)
        target_type = str(target_entry.get("type") or "language")
        system_prompt = settings.TRANSLATION_PROMPT
        user_message = f"目标语言：{target_name}（语言代号：{target_code}）\n\n原文：\n{source_text}"

        response = self._llm_for_user(user_id).chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            model=model or get_selected_text_model(user_id),
            temperature=0.3,
            max_tokens=8192,
        )
        translated = str(response or "").strip()
        return {
            "translated_text": translated,
            "target_code": target_code,
            "target_name": target_name,
            "target_type": target_type,
            "dialect": "",
        }

    def _llm_for_user(self, user_id: str = DEFAULT_USER_ID) -> LLMClient:
        return self._llm or get_llm_client(user_id)


_translation_service: Optional[TranslationService] = None


def get_translation_service() -> TranslationService:
    global _translation_service
    if _translation_service is None:
        _translation_service = TranslationService()
    return _translation_service
