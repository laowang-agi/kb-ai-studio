"""Application-layer encryption helpers for sensitive persisted values."""

from __future__ import annotations

import base64
import hashlib
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken


ENCRYPTED_VALUE_PREFIX = "enc:v1:"


def encryption_configured() -> bool:
    return bool(_configured_secret())


def is_encrypted_sensitive_text(value: object) -> bool:
    return str(value or "").startswith(ENCRYPTED_VALUE_PREFIX)


def encrypt_sensitive_text(value: object) -> str:
    text = str(value or "")
    if not text or is_encrypted_sensitive_text(text):
        return text
    fernet = _get_fernet()
    if fernet is None:
        return text
    token = fernet.encrypt(text.encode("utf-8")).decode("ascii")
    return ENCRYPTED_VALUE_PREFIX + token


def decrypt_sensitive_text(value: object) -> str:
    text = str(value or "")
    if not is_encrypted_sensitive_text(text):
        return text
    fernet = _get_fernet()
    if fernet is None:
        raise RuntimeError("Sensitive data is encrypted but APP_ENCRYPTION_KEY is not configured")
    token = text[len(ENCRYPTED_VALUE_PREFIX) :].encode("ascii")
    try:
        return fernet.decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError("Sensitive data decryption failed; check APP_ENCRYPTION_KEY") from exc


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet | None:
    secret = _configured_secret()
    if not secret:
        return None
    return Fernet(_derive_fernet_key(secret))


def _configured_secret() -> str:
    return (
        os.getenv("APP_ENCRYPTION_KEY", "").strip()
        or os.getenv("APP_SECRET_KEY", "").strip()
    )


def _derive_fernet_key(secret: str) -> bytes:
    raw = secret.strip()
    if _is_fernet_key(raw):
        return raw.encode("ascii")
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _is_fernet_key(value: str) -> bool:
    try:
        decoded = base64.urlsafe_b64decode(value.encode("ascii"))
    except Exception:
        return False
    return len(decoded) == 32
