"""Dialect helpers for the OmniVoice-backed V3 TTS path."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DialectControls:
    language: str | None
    instruct: str | None


_SUPPORTED_DIALECTS = [
    "粤语",
    "东北话",
    "甘肃话",
    "贵州话",
    "河南话",
    "陕西话",
    "四川话",
    "云南话",
    "桂林话",
    "济南话",
    "石家庄话",
    "宁夏话",
    "青岛话",
]

_DIALECT_ALIASES = {
    "广东话": "粤语",
    "广东话表达": "粤语",
    "粤语": "粤语",
    "Cantonese": "粤语",
    "cantonese": "粤语",
}

_OMNIVOICE_INSTRUCT_DIALECTS = {
    "东北话",
    "甘肃话",
    "贵州话",
    "河南话",
    "陕西话",
    "四川话",
    "云南话",
    "桂林话",
    "济南话",
    "石家庄话",
    "宁夏话",
    "青岛话",
}

_UNSUPPORTED_LEGACY_DIALECTS = {
    "湖北话",
    "湖南话",
    "江西话",
    "闽南话",
    "山西话",
    "山东话",
    "上海话",
    "天津话",
}


def get_dialect_names() -> list[str]:
    """Return dialect names exposed by the OmniVoice V3 replacement."""
    return list(_SUPPORTED_DIALECTS)


def canonical_dialect_name(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text in _DIALECT_ALIASES:
        return _DIALECT_ALIASES[text]
    if text in _SUPPORTED_DIALECTS:
        return text
    for alias, canonical in _DIALECT_ALIASES.items():
        if alias and alias in text:
            return canonical
    for dialect in _SUPPORTED_DIALECTS:
        if dialect in text:
            return dialect
    return text


def is_dialect_preset(value: str | None) -> bool:
    return canonical_dialect_name(value) in _SUPPORTED_DIALECTS


def resolve_dialect_controls(value: str | None) -> DialectControls:
    """Convert a UI dialect choice into OmniVoice language/instruct controls."""
    dialect = canonical_dialect_name(value)
    if not dialect:
        return DialectControls(language=None, instruct=None)
    if dialect == "粤语":
        return DialectControls(language="yue", instruct=None)
    if dialect in _OMNIVOICE_INSTRUCT_DIALECTS:
        return DialectControls(language="zh", instruct=dialect)
    if dialect in _UNSUPPORTED_LEGACY_DIALECTS:
        supported = "、".join(_SUPPORTED_DIALECTS)
        raise ValueError(f"OmniVoice 方案二暂不支持“{dialect}”。当前可选：{supported}")
    supported = "、".join(_SUPPORTED_DIALECTS)
    raise ValueError(f"未知方言“{dialect}”。当前可选：{supported}")
