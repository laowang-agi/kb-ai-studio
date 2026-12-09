"""Utility package exports.

Heavy third-party integrations are imported lazily so unrelated helpers can be
used in lean local environments.
"""

__all__ = [
    "ABogus",
    "DouyinClient",
    "extract_sec_user_id",
    "normalize_url",
]


def __getattr__(name: str):
    if name == "ABogus":
        from .douyin_encrypt import ABogus

        return ABogus
    if name == "DouyinClient":
        from .douyin_client import DouyinClient

        return DouyinClient
    if name in {"extract_sec_user_id", "normalize_url"}:
        from . import douyin_link

        return getattr(douyin_link, name)
    raise AttributeError(name)
