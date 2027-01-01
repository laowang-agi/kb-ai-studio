"""Auth and admin activation-code routes."""

from __future__ import annotations

import hashlib
import os

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.schemas.auth import (
    ActivationCodeCreateRequest,
    ActivationCodeCreateResponse,
    ActivationCodeRecord,
    ActivationCodeUpdateRequest,
    AuthChangePasswordRequest,
    AuthLoginRequest,
    AuthMeResponse,
    AuthRegisterRequest,
    AuthSessionItem,
    AuthSessionListResponse,
    AuthSessionResponse,
    AuthSessionRevokeResponse,
    AuthUser,
    LegalAcceptanceRequest,
    LegalDocumentResponse,
    LegalStatusResponse,
    SensitiveConsentRevocationResponse,
    UserUpdateRequest,
)
from app.api.deps import _auth_required_enabled
from app.services.auth_service import AuthServiceError, get_auth_service
from app.services.legal_consent_service import LegalConsentError, get_legal_consent_service, normalize_request_id
from app.services.sensitive_data_erasure_service import get_sensitive_data_erasure_service

router = APIRouter(prefix="/api/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])
AUTH_COOKIE_NAME = os.getenv("APP_AUTH_COOKIE_NAME", "kb_auth_token")


def _bearer_token(request: Request) -> str:
    value = str(request.headers.get("authorization") or "").strip()
    if not value:
        return ""
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return ""
    return token.strip()


def _request_token(request: Request) -> str:
    return _bearer_token(request) or str(request.cookies.get(AUTH_COOKIE_NAME) or "").strip()


def _set_auth_cookie(response: Response, token: str) -> None:
    try:
        days = max(int(os.getenv("APP_AUTH_SESSION_DAYS", "30") or "30"), 1)
    except ValueError:
        days = 30
    secure = os.getenv("APP_AUTH_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes", "on"}
    response.set_cookie(
        AUTH_COOKIE_NAME,
        str(token or ""),
        max_age=days * 24 * 60 * 60,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(AUTH_COOKIE_NAME, path="/", samesite="lax")


def _client_ip(request: Request) -> str:
    forwarded = str(request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded[:80]
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "")[:80]


def _request_id(request: Request) -> str:
    return str(request.headers.get("x-request-id") or request.headers.get("x-correlation-id") or "")[:200]


def _raise_auth_error(exc: AuthServiceError | LegalConsentError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _legal_gate_detail(user_id: str) -> dict:
    status = get_legal_consent_service().get_status(user_id)
    return {
        "code": "legal_acceptance_required",
        "message": "请阅读并重新确认当前协议后继续使用",
        "current_version": str(status.get("current_version") or ""),
        "pending_document_keys": list(status.get("pending_document_keys") or []),
        "status_url": "/api/auth/legal/status",
    }


def _require_user(request: Request, *, allow_pending_legal: bool = False) -> dict:
    token = _request_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="请先登录")
    user = get_auth_service().get_user_by_token(token, touch=True)
    if user is None:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    if not allow_pending_legal and bool(user.get("legal_acceptance_required")):
        raise HTTPException(status_code=428, detail=_legal_gate_detail(str(user.get("id") or "")))
    return user


def _require_admin(request: Request) -> dict:
    user = _require_user(request)
    if str(user.get("role") or "") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


@router.post("/register", response_model=AuthSessionResponse)
def register(payload: AuthRegisterRequest, request: Request, response: Response):
    try:
        result = get_auth_service().register(
            payload.username,
            payload.password,
            payload.activation_code,
            legal_agreement_accepted=payload.legal_agreement_accepted,
            legal_agreement_version=payload.legal_agreement_version,
            user_agent=str(request.headers.get("user-agent") or ""),
            ip_address=_client_ip(request),
            request_id=_request_id(request),
        )
        _set_auth_cookie(response, str(result.get("token") or ""))
        return AuthSessionResponse(user=AuthUser(**result["user"]))
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@router.post("/login", response_model=AuthSessionResponse)
def login(payload: AuthLoginRequest, request: Request, response: Response):
    try:
        result = get_auth_service().login(
            payload.username,
            payload.password,
            user_agent=str(request.headers.get("user-agent") or ""),
            ip_address=_client_ip(request),
        )
        _set_auth_cookie(response, str(result.get("token") or ""))
        return AuthSessionResponse(user=AuthUser(**result["user"]))
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@router.post("/logout")
def logout(request: Request, response: Response):
    token = _request_token(request)
    if token:
        get_auth_service().revoke_token(token)
    _clear_auth_cookie(response)
    return {"success": True}


@router.post("/change-password")
def change_password(payload: AuthChangePasswordRequest, request: Request):
    user = _require_user(request, allow_pending_legal=True)
    try:
        get_auth_service().change_password(
            str(user.get("id") or ""),
            payload.current_password,
            payload.new_password,
            keep_token=_request_token(request),
        )
        return {"success": True}
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@router.get("/me", response_model=AuthMeResponse)
def me(request: Request):
    auth_required = _auth_required_enabled()
    token = _request_token(request)
    if not token:
        return AuthMeResponse(authenticated=False, user=None, auth_required=auth_required)
    user = get_auth_service().get_user_by_token(token, touch=True)
    if user is None:
        return AuthMeResponse(authenticated=False, user=None, auth_required=auth_required)
    return AuthMeResponse(authenticated=True, user=AuthUser(**user), auth_required=auth_required)


@router.get("/sessions", response_model=AuthSessionListResponse)
def list_auth_sessions(request: Request):
    user = _require_user(request, allow_pending_legal=True)
    sessions = get_auth_service().list_active_sessions(
        str(user.get("id") or ""),
        _request_token(request),
    )
    return AuthSessionListResponse(
        sessions=[AuthSessionItem(**session) for session in sessions]
    )


@router.delete("/sessions/{session_id}", response_model=AuthSessionRevokeResponse)
def revoke_auth_session(session_id: str, request: Request):
    user = _require_user(request, allow_pending_legal=True)
    try:
        get_auth_service().revoke_session(
            str(user.get("id") or ""),
            session_id,
            current_token=_request_token(request),
        )
        return AuthSessionRevokeResponse(success=True, session_id=session_id)
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@router.get("/legal/status", response_model=LegalStatusResponse)
def legal_status(request: Request):
    token = _request_token(request)
    user = get_auth_service().get_user_by_token(token, touch=True) if token else None
    user_id = str(user.get("id") or "") if user else ""
    return LegalStatusResponse(**get_legal_consent_service().get_status(user_id))


@router.get("/legal/documents/{document_key}", response_model=LegalDocumentResponse)
def legal_document(document_key: str):
    document = get_legal_consent_service().get_document(document_key, category="legal")
    if document is None:
        raise HTTPException(status_code=404, detail="协议文档不存在")
    return LegalDocumentResponse(**document)


@router.post("/legal/accept", response_model=LegalStatusResponse)
def accept_legal_documents(payload: LegalAcceptanceRequest, request: Request):
    user = _require_user(request, allow_pending_legal=True)
    try:
        status = get_legal_consent_service().accept_current_legal_documents(
            str(user.get("id") or ""),
            payload.agreements,
            user_agent=str(request.headers.get("user-agent") or ""),
            ip_address=_client_ip(request),
            request_id=_request_id(request),
        )
        return LegalStatusResponse(**status)
    except LegalConsentError as exc:
        _raise_auth_error(exc)


@router.get("/sensitive-consents/status", response_model=LegalStatusResponse)
def sensitive_consent_status(request: Request):
    user = _require_user(request, allow_pending_legal=True)
    return LegalStatusResponse(
        **get_legal_consent_service().get_sensitive_status(str(user.get("id") or ""))
    )


@router.get("/sensitive-consents/documents/{document_key}", response_model=LegalDocumentResponse)
def sensitive_consent_document(document_key: str):
    document = get_legal_consent_service().get_document(document_key, category="sensitive")
    if document is None:
        raise HTTPException(status_code=404, detail="敏感信息同意文档不存在")
    return LegalDocumentResponse(**document)


@router.post("/sensitive-consents/accept", response_model=LegalStatusResponse)
def accept_sensitive_consents(payload: LegalAcceptanceRequest, request: Request):
    user = _require_user(request)
    try:
        status = get_legal_consent_service().accept_sensitive_documents(
            str(user.get("id") or ""),
            payload.agreements,
            user_agent=str(request.headers.get("user-agent") or ""),
            ip_address=_client_ip(request),
            request_id=_request_id(request),
        )
        return LegalStatusResponse(**status)
    except LegalConsentError as exc:
        _raise_auth_error(exc)


@router.post("/sensitive-consents/revoke", response_model=SensitiveConsentRevocationResponse)
def revoke_sensitive_consents(payload: LegalAcceptanceRequest, request: Request):
    user = _require_user(request, allow_pending_legal=True)
    user_id = str(user.get("id") or "")
    request_id = normalize_request_id(_request_id(request))
    audit_id = "erasure_" + hashlib.sha256(
        f"{user_id}\0{request_id}".encode("utf-8")
    ).hexdigest()[:32]
    try:
        status = get_legal_consent_service().revoke_sensitive_documents(
            user_id,
            payload.agreements,
            deletion_audit_id=audit_id,
            user_agent=str(request.headers.get("user-agent") or ""),
            ip_address=_client_ip(request),
            request_id=request_id,
        )
        deletion = get_sensitive_data_erasure_service().erase_biometric_data(
            user_id,
            document_key=str(payload.agreements[0].document_key or ""),
            request_id=request_id,
            audit_id=audit_id,
        )
        return SensitiveConsentRevocationResponse(**status, **deletion)
    except LegalConsentError as exc:
        _raise_auth_error(exc)


@admin_router.get("/users", response_model=list[AuthUser])
def list_users(request: Request):
    _require_admin(request)
    return [AuthUser(**item) for item in get_auth_service().list_users()]


@admin_router.patch("/users/{user_id}", response_model=AuthUser)
def update_user(user_id: str, payload: UserUpdateRequest, request: Request):
    _require_admin(request)
    try:
        return AuthUser(**get_auth_service().update_user(user_id, payload.role, payload.status, payload.expires_at))
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@admin_router.get("/activation-codes", response_model=list[ActivationCodeRecord])
def list_activation_codes(request: Request):
    _require_admin(request)
    return [ActivationCodeRecord(**item) for item in get_auth_service().list_activation_codes()]


@admin_router.get("/activation-codes/{code_id}", response_model=ActivationCodeRecord)
def get_activation_code(code_id: str, request: Request):
    _require_admin(request)
    item = get_auth_service().get_activation_code(code_id)
    if item is None:
        raise HTTPException(status_code=404, detail="卡密不存在")
    return ActivationCodeRecord(**item)


@admin_router.post("/activation-codes", response_model=ActivationCodeCreateResponse)
def create_activation_codes(payload: ActivationCodeCreateRequest, request: Request):
    admin = _require_admin(request)
    codes = get_auth_service().create_activation_codes(
        payload.count,
        created_by=str(admin.get("id") or ""),
        label=payload.label,
        valid_days=payload.valid_days,
        expires_at=payload.expires_at,
        notes=payload.notes,
    )
    return ActivationCodeCreateResponse(codes=codes)


@admin_router.patch("/activation-codes/{code_id}", response_model=ActivationCodeRecord)
def update_activation_code(code_id: str, payload: ActivationCodeUpdateRequest, request: Request):
    _require_admin(request)
    try:
        return ActivationCodeRecord(
            **get_auth_service().update_activation_code(
                code_id,
                label=payload.label,
                status=payload.status,
                expires_at=payload.expires_at,
                notes=payload.notes,
            )
        )
    except AuthServiceError as exc:
        _raise_auth_error(exc)


@admin_router.delete("/activation-codes/{code_id}")
def delete_activation_code(code_id: str, request: Request):
    _require_admin(request)
    try:
        get_auth_service().delete_activation_code(code_id)
    except AuthServiceError as exc:
        _raise_auth_error(exc)
    return {"success": True}
