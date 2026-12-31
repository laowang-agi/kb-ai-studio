"""Small SQLite-backed auth service for server multi-user mode."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.legal_documents import (
    REQUIRED_LEGAL_DOCUMENT_KEYS,
    get_current_legal_version,
)
from app.core.local_db import get_connection, init_local_db
from app.services.legal_consent_service import LegalConsentError, get_legal_consent_service


PASSWORD_ITERATIONS = 260_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,64}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class AuthServiceError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _now_text() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _parse_datetime(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_expired(value: str) -> bool:
    parsed = _parse_datetime(value)
    return parsed is not None and parsed <= _utc_now()


def _session_days() -> int:
    try:
        return max(int(os.getenv("APP_AUTH_SESSION_DAYS", "30") or "30"), 1)
    except ValueError:
        return 30


def _single_active_session_enabled() -> bool:
    return os.getenv("APP_SINGLE_ACTIVE_SESSION", "0").strip().lower() in {"1", "true", "yes", "on"}


def _describe_session_client(user_agent: str) -> tuple[str, str, str]:
    normalized = str(user_agent or "").strip()
    lowered = normalized.lower()

    if "iphone" in lowered:
        platform = "iOS"
        device = "iPhone"
    elif "ipad" in lowered:
        platform = "iOS"
        device = "iPad"
    elif "android" in lowered:
        platform = "Android"
        device = "Android 设备"
    elif "windows" in lowered:
        platform = "Windows"
        device = "Windows 设备"
    elif "macintosh" in lowered or "mac os x" in lowered:
        platform = "macOS"
        device = "Mac"
    elif "linux" in lowered:
        platform = "Linux"
        device = "Linux 设备"
    else:
        platform = "未知"
        device = "未知设备"

    if "edg/" in lowered or "edga/" in lowered or "edgios/" in lowered:
        browser = "Edge"
    elif "crios/" in lowered or "chrome/" in lowered:
        browser = "Chrome"
    elif "fxios/" in lowered or "firefox/" in lowered:
        browser = "Firefox"
    elif "electron/" in lowered:
        browser = "桌面客户端"
    elif "safari/" in lowered:
        browser = "Safari"
    else:
        browser = "未知"

    device_label = device if browser == "未知" else f"{device} · {browser}"
    return device_label, platform, browser


def _mask_session_ip(ip_address: str) -> str:
    normalized = str(ip_address or "").strip()
    if not normalized:
        return ""
    try:
        parsed = ipaddress.ip_address(normalized)
    except ValueError:
        return ""
    if isinstance(parsed, ipaddress.IPv4Address):
        octets = parsed.exploded.split(".")
        return ".".join((*octets[:3], "*"))
    hextets = parsed.exploded.split(":")
    return ":".join((*hextets[:4], "*"))


def _b64_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii")


def _b64_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii"))


def _normalize_username(username: str) -> str:
    value = str(username or "").strip().lower()
    if not USERNAME_RE.match(value):
        raise AuthServiceError(400, "用户名只能包含字母、数字、下划线、点、@ 和横线，长度 3-64 位")
    return value


def _normalize_code(code: str) -> str:
    value = re.sub(r"\s+", "", str(code or "").strip().upper())
    if len(value) < 4:
        raise AuthServiceError(400, "卡密不能为空")
    return value


def _hash_code(code: str) -> str:
    return hashlib.sha256(_normalize_code(code).encode("utf-8")).hexdigest()


def _hash_token(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def _hash_password(password: str) -> str:
    raw = str(password or "")
    if len(raw) < 6:
        raise AuthServiceError(400, "密码长度不能少于 6 位")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${_b64_encode(salt)}${_b64_encode(digest)}"


def _validate_registration_password(password: str) -> str:
    raw = str(password or "")
    if len(raw) < 8:
        raise AuthServiceError(400, "密码长度不能少于 8 位")
    if not re.search(r"[A-Za-z]", raw) or not re.search(r"[0-9]", raw):
        raise AuthServiceError(400, "密码需要同时包含字母和数字")
    return raw


def _verify_password(password: str, password_hash: str) -> bool:
    parts = str(password_hash or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = _b64_decode(parts[2])
        expected = _b64_decode(parts[3])
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def _serialize_user(row: Any) -> dict[str, Any]:
    user_id = str(row["id"])
    current_legal_version = get_current_legal_version()
    accepted_legal_version = str(_row_value(row, "legal_agreement_version") or "")
    legal_acceptance_required = accepted_legal_version != current_legal_version
    return {
        "id": user_id,
        "user_id": user_id,
        "username": str(row["username"] or ""),
        "role": str(row["role"] or "user"),
        "status": str(row["status"] or "active"),
        "expires_at": str(row["expires_at"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "last_login_at": str(row["last_login_at"] or ""),
        "legal_agreement_version": accepted_legal_version,
        "legal_agreement_accepted_at": str(_row_value(row, "legal_agreement_accepted_at") or ""),
        "legal_agreement_ip": str(_row_value(row, "legal_agreement_ip") or ""),
        "legal_agreement_user_agent": str(_row_value(row, "legal_agreement_user_agent") or ""),
        "current_legal_agreement_version": current_legal_version,
        "legal_acceptance_required": legal_acceptance_required,
        "pending_legal_document_keys": list(REQUIRED_LEGAL_DOCUMENT_KEYS) if legal_acceptance_required else [],
    }


def _row_value(row: Any, key: str, default: str = "") -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def _serialize_code(row: Any) -> dict[str, str]:
    return {
        "id": str(row["id"] or ""),
        "code": str(_row_value(row, "code_display") or ""),
        "label": str(row["label"] or ""),
        "status": str(row["status"] or "active"),
        "user_id": str(row["user_id"] or ""),
        "bound_username": str(_row_value(row, "bound_username") or ""),
        "created_by": str(row["created_by"] or ""),
        "created_by_username": str(_row_value(row, "created_by_username") or ""),
        "expires_at": str(row["expires_at"] or ""),
        "used_at": str(row["used_at"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "notes": str(row["notes"] or ""),
    }


class AuthService:
    @staticmethod
    def _attach_legal_status(user: dict[str, Any]) -> dict[str, Any]:
        status = get_legal_consent_service().get_status(str(user.get("id") or ""))
        user["current_legal_agreement_version"] = str(status.get("current_version") or "")
        user["legal_acceptance_required"] = bool(status.get("acceptance_required"))
        user["pending_legal_document_keys"] = list(status.get("pending_document_keys") or [])
        return user

    def ensure_bootstrap_admin(self) -> None:
        username = os.getenv("APP_ADMIN_USERNAME", "").strip()
        password = os.getenv("APP_ADMIN_PASSWORD", "")
        if not username or not password:
            return
        init_local_db()
        normalized = _normalize_username(username)
        now = _now_text()
        with get_connection() as conn:
            row = conn.execute("SELECT id FROM auth_users WHERE username = ?", (normalized,)).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO auth_users (
                        id, username, password_hash, role, status,
                        activated_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, 'admin', 'active', ?, ?, ?)
                    """,
                    (f"user_{uuid.uuid4().hex}", normalized, _hash_password(password), now, now, now),
                )
                print(f"[auth] bootstrap admin created username={normalized}", flush=True)
                return
            if os.getenv("APP_ADMIN_RESET_PASSWORD", "").strip().lower() in {"1", "true", "yes", "on"}:
                conn.execute(
                    """
                    UPDATE auth_users
                    SET password_hash = ?, role = 'admin', status = 'active', updated_at = ?
                    WHERE id = ?
                    """,
                    (_hash_password(password), now, str(row["id"])),
                )
                print(f"[auth] bootstrap admin password reset username={normalized}", flush=True)
            else:
                conn.execute(
                    """
                    UPDATE auth_users
                    SET role = 'admin', status = 'active', updated_at = ?
                    WHERE id = ?
                    """,
                    (now, str(row["id"])),
                )

    def register(
        self,
        username: str,
        password: str,
        activation_code: str,
        *,
        legal_agreement_accepted: bool = False,
        legal_agreement_version: str = "",
        user_agent: str = "",
        ip_address: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        init_local_db()
        normalized = _normalize_username(username)
        validated_password = _validate_registration_password(password)
        code_hash = _hash_code(activation_code)
        now = _now_text()
        agreement_version = str(legal_agreement_version or "").strip()
        if not legal_agreement_accepted:
            raise AuthServiceError(400, "请先阅读并同意用户服务协议、隐私政策和AI内容与数字人合规承诺")
        current_legal_version = get_current_legal_version()
        if not agreement_version or agreement_version != current_legal_version:
            raise AuthServiceError(400, "协议版本已更新，请刷新页面后重新同意")
        agreement_version = current_legal_version
        with get_connection() as preview_conn:
            code_preview = preview_conn.execute(
                """
                SELECT 1 FROM activation_codes
                WHERE code_hash = ?
                  AND status = 'active'
                  AND user_id = ''
                  AND (expires_at = '' OR datetime(expires_at) > datetime(?))
                """,
                (code_hash, now),
            ).fetchone()
        if code_preview is None:
            raise AuthServiceError(400, "卡密不存在、已被使用或已失效")
        password_hash = _hash_password(validated_password)
        user_id = f"user_{uuid.uuid4().hex}"
        try:
            with get_connection() as conn:
                claimed = conn.execute(
                    """
                    UPDATE activation_codes
                    SET status = 'used', user_id = ?, used_at = ?, updated_at = ?
                    WHERE code_hash = ?
                      AND status = 'active'
                      AND user_id = ''
                      AND (expires_at = '' OR datetime(expires_at) > datetime(?))
                    """,
                    (user_id, now, now, code_hash, now),
                )
                if claimed.rowcount != 1:
                    raise AuthServiceError(400, "卡密不存在、已被使用或已失效")
                code = conn.execute(
                    """
                    SELECT * FROM activation_codes
                    WHERE code_hash = ? AND user_id = ? AND status = 'used'
                    """,
                    (code_hash, user_id),
                ).fetchone()
                if code is None:
                    raise AuthServiceError(400, "卡密占用失败，请重试")
                expires_at = str(code["expires_at"] or "")
                conn.execute(
                    """
                    INSERT INTO auth_users (
                        id, username, password_hash, role, status, expires_at,
                        activated_at, created_at, updated_at,
                        legal_agreement_version, legal_agreement_accepted_at,
                        legal_agreement_ip, legal_agreement_user_agent
                    )
                    VALUES (?, ?, ?, 'user', 'active', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        normalized,
                        password_hash,
                        expires_at,
                        now,
                        now,
                        now,
                        agreement_version,
                        now,
                        str(ip_address or "")[:80],
                        str(user_agent or "")[:300],
                    ),
                )
                get_legal_consent_service().record_registration_acceptance(
                    conn,
                    user_id=user_id,
                    accepted_at=now,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    request_id=request_id,
                    expected_version=agreement_version,
                )
                row = conn.execute("SELECT * FROM auth_users WHERE id = ?", (user_id,)).fetchone()
                user = _serialize_user(row)
        except LegalConsentError as exc:
            raise AuthServiceError(exc.status_code, exc.detail) from exc
        except sqlite3.IntegrityError as exc:
            if "auth_users.username" in str(exc):
                raise AuthServiceError(409, "用户名已存在") from exc
            raise
        return self.create_session(
            self._attach_legal_status(user),
            user_agent=user_agent,
            ip_address=ip_address,
        )

    def login(self, username: str, password: str, user_agent: str = "", ip_address: str = "") -> dict[str, Any]:
        init_local_db()
        normalized = _normalize_username(username)
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM auth_users WHERE username = ?", (normalized,)).fetchone()
            if row is None or not _verify_password(password, str(row["password_hash"] or "")):
                raise AuthServiceError(401, "用户名或密码错误")
            if str(row["status"] or "") != "active":
                raise AuthServiceError(403, "账号已被停用")
            if _is_expired(str(row["expires_at"] or "")):
                raise AuthServiceError(403, "账号已过期")
            now = _now_text()
            conn.execute("UPDATE auth_users SET last_login_at = ?, updated_at = ? WHERE id = ?", (now, now, str(row["id"])))
            row = conn.execute("SELECT * FROM auth_users WHERE id = ?", (str(row["id"]),)).fetchone()
            user = _serialize_user(row)
        return self.create_session(
            self._attach_legal_status(user),
            user_agent=user_agent,
            ip_address=ip_address,
        )

    def change_password(
        self,
        user_id: str,
        current_password: str,
        new_password: str,
        *,
        keep_token: str = "",
    ) -> None:
        init_local_db()
        validated_new = _validate_registration_password(new_password)
        if current_password == validated_new:
            raise AuthServiceError(400, "新密码不能与当前密码相同")
        now = _now_text()
        keep_hash = _hash_token(keep_token) if keep_token else ""
        with get_connection() as conn:
            row = conn.execute("SELECT id, password_hash, status FROM auth_users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise AuthServiceError(404, "用户不存在")
            if str(row["status"] or "") != "active":
                raise AuthServiceError(403, "账号已被停用")
            if not _verify_password(current_password, str(row["password_hash"] or "")):
                raise AuthServiceError(400, "当前密码不正确")
            conn.execute(
                "UPDATE auth_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (_hash_password(validated_new), now, user_id),
            )
            if keep_hash:
                conn.execute(
                    "UPDATE auth_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at = '' AND token_hash != ?",
                    (now, user_id, keep_hash),
                )
            else:
                conn.execute(
                    "UPDATE auth_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at = ''",
                    (now, user_id),
                )

    def create_session(self, user: dict[str, Any], user_agent: str = "", ip_address: str = "") -> dict[str, Any]:
        token = "kb_" + secrets.token_urlsafe(32)
        token_hash = _hash_token(token)
        session_id = "sess_" + secrets.token_urlsafe(24)
        days = _session_days()
        now = _now_text()
        expires_at = (_utc_now() + timedelta(days=days)).isoformat().replace("+00:00", "Z")
        user_id = str(user["id"])
        with get_connection() as conn:
            if _single_active_session_enabled():
                conn.execute(
                    """
                    UPDATE auth_sessions
                    SET revoked_at = ?
                    WHERE user_id = ?
                      AND revoked_at = ''
                    """,
                    (now, user_id),
                )
            conn.execute(
                """
                INSERT INTO auth_sessions (
                    token_hash, session_id, user_id, created_at, expires_at, last_seen_at,
                    user_agent, ip_address
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    session_id,
                    user_id,
                    now,
                    expires_at,
                    now,
                    str(user_agent or "")[:300],
                    str(ip_address or "")[:80],
                ),
            )
        return {"token": token, "user": user}

    def get_user_by_token(self, token: str, touch: bool = False) -> dict[str, Any] | None:
        raw_token = str(token or "").strip()
        if not raw_token:
            return None
        init_local_db()
        token_hash = _hash_token(raw_token)
        now = _now_text()
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT u.*
                FROM auth_sessions s
                JOIN auth_users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                  AND s.revoked_at = ''
                  AND datetime(s.expires_at) > datetime(?)
                """,
                (token_hash, now),
            ).fetchone()
            if row is None:
                return None
            if str(row["status"] or "") != "active" or _is_expired(str(row["expires_at"] or "")):
                return None
            if touch:
                conn.execute("UPDATE auth_sessions SET last_seen_at = ? WHERE token_hash = ?", (now, token_hash))
            user = _serialize_user(row)
        return self._attach_legal_status(user)

    def revoke_token(self, token: str) -> None:
        token_hash = _hash_token(token)
        now = _now_text()
        with get_connection() as conn:
            conn.execute("UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ?", (now, token_hash))

    def list_active_sessions(self, user_id: str, current_token: str) -> list[dict[str, Any]]:
        init_local_db()
        resolved_user_id = str(user_id or "").strip()
        current_token_hash = _hash_token(current_token) if str(current_token or "").strip() else ""
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    token_hash,
                    session_id,
                    created_at,
                    expires_at,
                    last_seen_at,
                    user_agent,
                    ip_address
                FROM auth_sessions
                WHERE user_id = ?
                  AND revoked_at = ''
                ORDER BY datetime(last_seen_at) DESC, datetime(created_at) DESC, session_id DESC
                """,
                (resolved_user_id,),
            ).fetchall()

        now = _utc_now()
        sessions: list[dict[str, Any]] = []
        for row in rows:
            expires_at = _parse_datetime(str(row["expires_at"] or ""))
            if expires_at is None or expires_at <= now:
                continue
            device_label, platform, browser = _describe_session_client(str(row["user_agent"] or ""))
            token_hash = str(row["token_hash"] or "")
            sessions.append(
                {
                    "session_id": str(row["session_id"] or ""),
                    "is_current": bool(
                        current_token_hash
                        and token_hash
                        and hmac.compare_digest(token_hash, current_token_hash)
                    ),
                    "device_label": device_label,
                    "platform": platform,
                    "browser": browser,
                    "masked_ip": _mask_session_ip(str(row["ip_address"] or "")),
                    "created_at": str(row["created_at"] or ""),
                    "last_seen_at": str(row["last_seen_at"] or ""),
                    "expires_at": str(row["expires_at"] or ""),
                }
            )
        return sessions

    def revoke_session(self, user_id: str, session_id: str, *, current_token: str) -> None:
        init_local_db()
        resolved_user_id = str(user_id or "").strip()
        resolved_session_id = str(session_id or "").strip()
        raw_current_token = str(current_token or "").strip()
        if not resolved_user_id or not raw_current_token:
            raise AuthServiceError(401, "登录已失效，请重新登录")
        if not resolved_session_id:
            raise AuthServiceError(404, "登录会话不存在")

        current_token_hash = _hash_token(raw_current_token)
        now = _utc_now()
        revoked_at = _now_text()
        with get_connection() as conn:
            current_row = conn.execute(
                """
                SELECT token_hash, session_id, expires_at
                FROM auth_sessions
                WHERE user_id = ?
                  AND token_hash = ?
                  AND revoked_at = ''
                """,
                (resolved_user_id, current_token_hash),
            ).fetchone()
            current_expires_at = (
                _parse_datetime(str(current_row["expires_at"] or ""))
                if current_row is not None
                else None
            )
            if current_row is None or current_expires_at is None or current_expires_at <= now:
                raise AuthServiceError(401, "登录已失效，请重新登录")

            target_row = conn.execute(
                """
                SELECT token_hash, session_id, expires_at
                FROM auth_sessions
                WHERE user_id = ?
                  AND session_id = ?
                  AND revoked_at = ''
                """,
                (resolved_user_id, resolved_session_id),
            ).fetchone()
            target_expires_at = (
                _parse_datetime(str(target_row["expires_at"] or ""))
                if target_row is not None
                else None
            )
            if target_row is None or target_expires_at is None or target_expires_at <= now:
                raise AuthServiceError(404, "登录会话不存在")
            if hmac.compare_digest(
                str(target_row["token_hash"] or ""),
                current_token_hash,
            ):
                raise AuthServiceError(409, "当前设备请使用退出登录")

            cursor = conn.execute(
                """
                UPDATE auth_sessions
                SET revoked_at = ?
                WHERE user_id = ?
                  AND session_id = ?
                  AND revoked_at = ''
                """,
                (revoked_at, resolved_user_id, resolved_session_id),
            )
            if int(cursor.rowcount or 0) != 1:
                raise AuthServiceError(404, "登录会话不存在")

    def create_activation_codes(
        self,
        count: int,
        created_by: str,
        label: str = "",
        valid_days: int | None = None,
        expires_at: str = "",
        notes: str = "",
    ) -> list[dict[str, str]]:
        init_local_db()
        safe_count = max(1, min(int(count or 1), 100))
        expiry = str(expires_at or "").strip()
        if valid_days is not None and not expiry:
            expiry = (_utc_now() + timedelta(days=max(int(valid_days), 1))).isoformat().replace("+00:00", "Z")
        now = _now_text()
        rows: list[dict[str, str]] = []
        with get_connection() as conn:
            for _ in range(safe_count):
                code = self._new_activation_code()
                code_id = f"code_{uuid.uuid4().hex}"
                conn.execute(
                    """
                    INSERT INTO activation_codes (
                        id, code_hash, code_display, label, status, created_by,
                        expires_at, created_at, updated_at, notes
                    )
                    VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
                    """,
                    (
                        code_id,
                        _hash_code(code),
                        code,
                        str(label or "")[:120],
                        str(created_by or ""),
                        expiry,
                        now,
                        now,
                        str(notes or "")[:500],
                    ),
                )
                db_row = conn.execute("SELECT * FROM activation_codes WHERE id = ?", (code_id,)).fetchone()
                item = _serialize_code(db_row)
                rows.append(item)
        return rows

    def list_activation_codes(self, limit: int = 200) -> list[dict[str, str]]:
        init_local_db()
        safe_limit = max(1, min(int(limit or 200), 1000))
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.*,
                    bound_user.username AS bound_username,
                    creator.username AS created_by_username
                FROM activation_codes c
                LEFT JOIN auth_users bound_user ON bound_user.id = c.user_id
                LEFT JOIN auth_users creator ON creator.id = c.created_by
                ORDER BY datetime(c.created_at) DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [_serialize_code(row) for row in rows]

    def get_activation_code(self, code_id: str) -> dict[str, str] | None:
        init_local_db()
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT
                    c.*,
                    bound_user.username AS bound_username,
                    creator.username AS created_by_username
                FROM activation_codes c
                LEFT JOIN auth_users bound_user ON bound_user.id = c.user_id
                LEFT JOIN auth_users creator ON creator.id = c.created_by
                WHERE c.id = ?
                """,
                (str(code_id or ""),),
            ).fetchone()
        return _serialize_code(row) if row is not None else None

    def update_activation_code(
        self,
        code_id: str,
        *,
        label: str | None = None,
        status: str | None = None,
        expires_at: str | None = None,
        notes: str | None = None,
    ) -> dict[str, str]:
        init_local_db()
        assignments: list[str] = []
        values: list[str] = []
        normalized_status: str | None = None
        if label is not None:
            assignments.append("label = ?")
            values.append(str(label or "")[:120])
        if expires_at is not None:
            assignments.append("expires_at = ?")
            values.append(str(expires_at or "").strip())
        if notes is not None:
            assignments.append("notes = ?")
            values.append(str(notes or "")[:500])
        if status is not None:
            normalized_status = str(status or "").strip().lower()
            if normalized_status not in {"active", "disabled"}:
                raise AuthServiceError(400, "卡密状态只能是 active 或 disabled")

        with get_connection() as conn:
            row = conn.execute("SELECT * FROM activation_codes WHERE id = ?", (str(code_id or ""),)).fetchone()
            if row is None:
                raise AuthServiceError(404, "卡密不存在")
            if normalized_status is not None:
                if str(row["user_id"] or "") or str(row["status"] or "") == "used":
                    raise AuthServiceError(400, "已使用的卡密不能修改状态")
                assignments.append("status = ?")
                values.append(normalized_status)
            if not assignments:
                return _serialize_code(row)
            assignments.append("updated_at = ?")
            values.append(_now_text())
            values.append(str(code_id or ""))
            conn.execute(f"UPDATE activation_codes SET {', '.join(assignments)} WHERE id = ?", tuple(values))
            updated = conn.execute(
                """
                SELECT
                    c.*,
                    bound_user.username AS bound_username,
                    creator.username AS created_by_username
                FROM activation_codes c
                LEFT JOIN auth_users bound_user ON bound_user.id = c.user_id
                LEFT JOIN auth_users creator ON creator.id = c.created_by
                WHERE c.id = ?
                """,
                (str(code_id or ""),),
            ).fetchone()
        return _serialize_code(updated)

    def delete_activation_code(self, code_id: str) -> None:
        init_local_db()
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM activation_codes WHERE id = ?", (str(code_id or ""),)).fetchone()
            if row is None:
                raise AuthServiceError(404, "卡密不存在")
            if str(row["user_id"] or "") or str(row["status"] or "") == "used":
                raise AuthServiceError(400, "已使用的卡密不能删除，请保留记录用于审计")
            conn.execute("DELETE FROM activation_codes WHERE id = ?", (str(code_id or ""),))

    def list_users(self, limit: int = 200) -> list[dict[str, str]]:
        init_local_db()
        safe_limit = max(1, min(int(limit or 200), 1000))
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM auth_users
                ORDER BY datetime(created_at) DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [self._attach_legal_status(_serialize_user(row)) for row in rows]

    def update_user(self, user_id: str, role: str | None = None, status: str | None = None, expires_at: str | None = None) -> dict[str, str]:
        init_local_db()
        allowed_roles = {"user", "admin"}
        allowed_statuses = {"active", "disabled"}
        assignments: list[str] = []
        values: list[str] = []
        normalized_status: str | None = None
        normalized_expires_at: str | None = None
        if role is not None:
            normalized_role = str(role or "").strip().lower()
            if normalized_role not in allowed_roles:
                raise AuthServiceError(400, "角色只能是 user 或 admin")
            assignments.append("role = ?")
            values.append(normalized_role)
        if status is not None:
            normalized_status = str(status or "").strip().lower()
            if normalized_status not in allowed_statuses:
                raise AuthServiceError(400, "状态只能是 active 或 disabled")
            assignments.append("status = ?")
            values.append(normalized_status)
        if expires_at is not None:
            normalized_expires_at = str(expires_at or "").strip()
            assignments.append("expires_at = ?")
            values.append(normalized_expires_at)
        if not assignments:
            user = self.get_user(user_id)
            if user is None:
                raise AuthServiceError(404, "用户不存在")
            return user
        assignments.append("updated_at = ?")
        values.append(_now_text())
        values.append(str(user_id or ""))
        with get_connection() as conn:
            conn.execute(f"UPDATE auth_users SET {', '.join(assignments)} WHERE id = ?", tuple(values))
            row = conn.execute("SELECT * FROM auth_users WHERE id = ?", (str(user_id or ""),)).fetchone()
            should_revoke_sessions = normalized_status == "disabled" or (
                normalized_expires_at is not None and _is_expired(normalized_expires_at)
            )
            if row is not None and should_revoke_sessions:
                conn.execute(
                    "UPDATE auth_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at = ''",
                    (_now_text(), str(user_id or "")),
                )
        if row is None:
            raise AuthServiceError(404, "用户不存在")
        return self._attach_legal_status(_serialize_user(row))

    def get_user(self, user_id: str) -> dict[str, str] | None:
        init_local_db()
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM auth_users WHERE id = ?", (str(user_id or ""),)).fetchone()
        return self._attach_legal_status(_serialize_user(row)) if row is not None else None

    @staticmethod
    def _new_activation_code() -> str:
        groups = []
        for _ in range(4):
            groups.append("".join(secrets.choice(CODE_ALPHABET) for _ in range(5)))
        return "KB-" + "-".join(groups)


_auth_service: AuthService | None = None


def get_auth_service() -> AuthService:
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service
