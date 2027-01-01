"""Authentication and activation-code schemas."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class AuthUser(BaseModel):
    id: str
    user_id: str
    username: str
    role: str = "user"
    status: str = "active"
    expires_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    last_login_at: str = ""
    legal_agreement_version: str = ""
    legal_agreement_accepted_at: str = ""
    legal_agreement_ip: str = ""
    legal_agreement_user_agent: str = ""
    current_legal_agreement_version: str = ""
    legal_acceptance_required: bool = False
    pending_legal_document_keys: list[str] = Field(default_factory=list)


class AuthRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=256)
    activation_code: str = Field(..., min_length=4, max_length=128)
    legal_agreement_accepted: bool = False
    legal_agreement_version: str = Field(..., min_length=1, max_length=64)

    @field_validator("password")
    @classmethod
    def validate_password_complexity(cls, value: str) -> str:
        if not any("A" <= char <= "Z" or "a" <= char <= "z" for char in value) or not any(
            "0" <= char <= "9" for char in value
        ):
            raise ValueError("密码需要同时包含字母和数字")
        return value


class AuthLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class AuthChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)

    @field_validator("new_password")
    @classmethod
    def validate_new_password_complexity(cls, value: str) -> str:
        if not any("A" <= char <= "Z" or "a" <= char <= "z" for char in value) or not any(
            "0" <= char <= "9" for char in value
        ):
            raise ValueError("新密码需要同时包含字母和数字")
        return value


class AuthSessionResponse(BaseModel):
    user: AuthUser


class AuthSessionItem(BaseModel):
    session_id: str
    is_current: bool = False
    device_label: str = ""
    platform: str = ""
    browser: str = ""
    masked_ip: str = ""
    created_at: str = ""
    last_seen_at: str = ""
    expires_at: str = ""


class AuthSessionListResponse(BaseModel):
    sessions: list[AuthSessionItem] = Field(default_factory=list)


class AuthSessionRevokeResponse(BaseModel):
    success: bool = True
    session_id: str


class AuthMeResponse(BaseModel):
    authenticated: bool = True
    user: Optional[AuthUser] = None
    auth_required: Optional[bool] = None


class LegalAgreementDescriptor(BaseModel):
    document_id: str = Field(..., min_length=1, max_length=96)
    document_key: str = Field(..., min_length=1, max_length=64)
    version: str = Field(..., min_length=1, max_length=64)
    content_sha256: str = Field(..., min_length=64, max_length=64)


class LegalAcceptanceRequest(BaseModel):
    agreements: list[LegalAgreementDescriptor] = Field(..., min_length=1, max_length=20)


class LegalDocumentStatus(BaseModel):
    document_id: str
    document_key: str
    title: str
    subtitle: str = ""
    version: str
    content_sha256: str
    category: str = "legal"
    status: str = "active"
    effective_at: str = ""
    published_at: str = ""
    content_url: str
    accepted: bool = False
    accepted_at: str = ""


class LegalStatusResponse(BaseModel):
    authenticated: bool = False
    current_version: str = ""
    acceptance_required: bool = False
    pending_document_keys: list[str] = Field(default_factory=list)
    accepted_at: str = ""
    documents: list[LegalDocumentStatus] = Field(default_factory=list)


class SensitiveConsentRevocationResponse(LegalStatusResponse):
    deletion_audit_id: str
    deletion_status: str
    deleted_record_count: int = 0
    deleted_file_count: int = 0
    deletion_errors: list[str] = Field(default_factory=list)


class LegalDocumentContent(BaseModel):
    sections: list[dict[str, Any]] = Field(default_factory=list)


class LegalDocumentResponse(BaseModel):
    document_id: str
    document_key: str
    title: str
    subtitle: str = ""
    version: str
    content_sha256: str
    category: str = "legal"
    status: str = "active"
    effective_at: str = ""
    published_at: str = ""
    content_url: str
    content: LegalDocumentContent


class ActivationCodeRecord(BaseModel):
    id: str
    code: str = ""
    label: str = ""
    status: str = "active"
    user_id: str = ""
    bound_username: str = ""
    created_by: str = ""
    created_by_username: str = ""
    expires_at: str = ""
    used_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    notes: str = ""


class CreatedActivationCode(ActivationCodeRecord):
    code: str


class ActivationCodeCreateRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=100)
    label: str = Field(default="", max_length=120)
    valid_days: Optional[int] = Field(default=None, ge=1, le=3650)
    expires_at: str = ""
    notes: str = Field(default="", max_length=500)


class ActivationCodeCreateResponse(BaseModel):
    codes: list[CreatedActivationCode]


class ActivationCodeUpdateRequest(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    status: Optional[str] = None
    expires_at: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class UserUpdateRequest(BaseModel):
    role: Optional[str] = None
    status: Optional[str] = None
    expires_at: Optional[str] = None
