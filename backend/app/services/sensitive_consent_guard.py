"""Shared sensitive-consent checks for HTTP and background task callers."""

from __future__ import annotations

from typing import Any

from app.core.user_context import normalize_user_id


SENSITIVE_CONSENT_DOCUMENT_KEY = "biometric-consent"
SENSITIVE_CONSENT_STATUS_URL = "/api/auth/sensitive-consents/status"
SENSITIVE_CONSENT_MESSAGE = "请先阅读并单独同意声音与肖像信息处理规则"

SENSITIVE_TASK_TYPES = frozenset(
    {
        "voice_library_process_audio",
        "emotion_reference_process_audio",
        "digital_human_prepare",
        "video_group_prepare",
        "tts_v2_library_clone",
        "tts_v3_library_clone",
        "metahuman_generate",
        "metahuman_upload_generate",
    }
)


class SensitiveConsentRequiredError(PermissionError):
    """Raised when a user has not accepted the active sensitive document."""

    def __init__(
        self,
        user_id: str,
        document_key: str = SENSITIVE_CONSENT_DOCUMENT_KEY,
    ) -> None:
        self.user_id = normalize_user_id(user_id)
        self.document_key = str(document_key or SENSITIVE_CONSENT_DOCUMENT_KEY)
        self.detail: dict[str, Any] = {
            "code": "sensitive_consent_required",
            "message": SENSITIVE_CONSENT_MESSAGE,
            "document_key": self.document_key,
            "status_url": SENSITIVE_CONSENT_STATUS_URL,
        }
        super().__init__(SENSITIVE_CONSENT_MESSAGE)


def require_sensitive_consent_for_user(
    user_id: str,
    document_key: str = SENSITIVE_CONSENT_DOCUMENT_KEY,
) -> str:
    """Validate consent by user id, without depending on an HTTP request.

    Deployments that do not have the sensitive document activated keep the
    legacy behavior and are allowed through. Once the document exists, its
    current active version must have a qualified acceptance.
    """

    resolved_user_id = normalize_user_id(user_id)
    resolved_document_key = str(document_key or SENSITIVE_CONSENT_DOCUMENT_KEY)
    from app.services.legal_consent_service import get_legal_consent_service

    status = get_legal_consent_service().get_sensitive_status(resolved_user_id)
    document = next(
        (
            item
            for item in status.get("documents", [])
            if str(item.get("document_key") or "") == resolved_document_key
        ),
        None,
    )
    if document is None or bool(document.get("accepted")):
        return resolved_user_id
    raise SensitiveConsentRequiredError(resolved_user_id, resolved_document_key)


def sensitive_consent_required_for_user(
    user_id: str,
    document_key: str = SENSITIVE_CONSENT_DOCUMENT_KEY,
) -> bool:
    try:
        require_sensitive_consent_for_user(user_id, document_key)
    except SensitiveConsentRequiredError:
        return True
    return False


def is_sensitive_task(
    task_type: str = "",
    handler_name: str = "",
) -> bool:
    return bool(
        str(task_type or "").strip() in SENSITIVE_TASK_TYPES
        or str(handler_name or "").strip() in SENSITIVE_TASK_TYPES
    )
