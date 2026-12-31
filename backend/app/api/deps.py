"""
服务单例 + 依赖注入
"""
import os
import hashlib
import re
import uuid
from pathlib import Path
from typing import Iterable, Optional

from fastapi import HTTPException, Request, UploadFile

from app.api.task_manager import TaskManager
from app.core.llm_client import LLMClient, get_llm_client as get_core_llm_client, reset_llm_client as reset_core_llm_client
from app.services.bgm_service import BgmService
from app.services.extract_service import ExtractService
from app.services.forbidden_word_service import ForbiddenWordService
from app.services.material_service import MaterialService
from app.services.project_service import ProjectBatchLockedError, ProjectService
from app.services.project_write_lease_service import (
    ProjectWriteLeaseBlocked,
    ProjectWriteLeaseBusy,
    acquire_project_write_lease as _acquire_project_write_lease,
    release_project_write_lease as _release_project_write_lease,
)
from app.api.upload_limits import UPLOAD_CHUNK_SIZE, ensure_upload_file_size, upload_too_large
from app.core.local_db import get_data_dir
from app.core.user_context import DEFAULT_USER_ID, normalize_user_id
from app.services.rewrite_service import RewriteService
from app.services.subtitle_service import SubtitleService
from app.services.title_service import TitleService
from app.services.translation_service import TranslationService

_extract_service: Optional[ExtractService] = None
_task_manager: Optional[TaskManager] = None
_rewrite_service: Optional[RewriteService] = None
_title_service: Optional[TitleService] = None
_forbidden_word_service: Optional[ForbiddenWordService] = None
_translation_service: Optional[TranslationService] = None
_bgm_service: Optional[BgmService] = None
_material_service: Optional[MaterialService] = None
_subtitle_service: Optional[SubtitleService] = None
_project_service: Optional[ProjectService] = None

UPLOAD_DIR = Path("data/uploads")
AUTH_COOKIE_NAME = os.getenv("APP_AUTH_COOKIE_NAME", "kb_auth_token")


def _safe_upload_filename(filename: str) -> str:
    raw = Path(str(filename or "upload")).name
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")
    return safe or "upload"


def _safe_user_upload_segment(user_id: str | None) -> str:
    resolved = normalize_user_id(user_id)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    if resolved == DEFAULT_USER_ID:
        return safe
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


def _upload_dir_for_user(user_id: str | None) -> Path:
    resolved = normalize_user_id(user_id)
    root = get_data_dir() / "uploads"
    return root if resolved == DEFAULT_USER_ID else root / "_users" / _safe_user_upload_segment(resolved)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _known_user_path_segments(user_id: str | None) -> set[str]:
    resolved = normalize_user_id(user_id)
    safe_underscore = re.sub(r"[^A-Za-z0-9_.-]+", "_", resolved).strip("._-") or DEFAULT_USER_ID
    safe_dash = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in resolved).strip("-_")[:48].strip("-_") or "user"
    safe_path = "".join("-" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in resolved).strip(" .-")[:48].strip(" .-") or "user"
    sha1_10 = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
    sha256_10 = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:10]
    sha256_8 = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:8]
    segments = {
        resolved,
        safe_underscore,
        safe_dash,
        safe_path,
        f"{safe_underscore}-{sha1_10}",
        f"{safe_underscore}-{sha256_10}",
        f"{safe_dash}-{sha256_8}",
        f"{safe_path}-{sha256_8}",
    }
    return {item for item in segments if item}


def _allowed_user_file_roots(user_id: str | None) -> list[Path]:
    resolved = normalize_user_id(user_id)
    data_dir = get_data_dir()
    download_root = Path(os.getenv("APP_DOWNLOAD_DIR", "downloads")).resolve()
    try:
        from app.settings import settings

        digital_human_root = Path(settings.DIGITAL_HUMAN_BASE_PATH).resolve()
    except Exception:
        digital_human_root = data_dir / "digital_humans"
    roots: list[Path] = []
    for segment in _known_user_path_segments(resolved):
        roots.extend(
            [
                data_dir / "projects" / "_users" / segment,
                data_dir / "uploads" / "_users" / segment,
                data_dir / "tts_uploads" / "_users" / segment,
                data_dir / "tts_outputs" / "_users" / segment,
                data_dir / "digital_humans" / segment,
                data_dir / "digital_humans" / "_temp_uploads" / segment,
                digital_human_root / segment,
                digital_human_root / "_temp_uploads" / segment,
                data_dir / "video_groups" / segment,
                data_dir / "video_groups" / "_temp_uploads" / segment,
                data_dir / "video_groups" / "_temp_uploads" / "_upload_staging" / segment,
                data_dir / "materials" / segment,
                data_dir / "voice_library" / segment,
                data_dir / "emotion_reference" / segment,
                data_dir / "bgm_library" / segment,
                data_dir / "temp_uploads" / "materials" / segment,
                data_dir / "temp_uploads" / "metahuman_driver_audio" / segment,
                data_dir / "temp_uploads" / "metahuman_generation" / segment,
                data_dir / "output" / "bgm" / "_users" / segment,
                data_dir / "output" / "covers" / "_users" / segment,
                data_dir / "output" / "subtitles" / "_users" / segment,
                data_dir / "output" / "lip_sync" / "_users" / segment,
                data_dir / "output" / "merged_videos" / segment,
                data_dir / "output" / "metahuman_upload" / segment,
                data_dir / "output" / "multi_camera_lip_sync" / segment,
                download_root / "_users" / segment,
            ]
        )
    return roots


def _candidate_file_paths(path_value: str | Path) -> list[Path]:
    raw = str(path_value or "").strip()
    if not raw:
        return []
    candidate = Path(raw)
    candidates = [candidate]
    if not candidate.is_absolute():
        data_dir = get_data_dir()
        candidates.extend([data_dir / candidate, data_dir.parent / candidate])
    deduped: list[Path] = []
    seen: set[str] = set()
    for item in candidates:
        key = str(item)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _resolve_existing_file_path(path_value: str | Path) -> Path | None:
    for candidate in _candidate_file_paths(path_value):
        try:
            if candidate.exists() and candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def assert_user_file_path(path: Path, user_id: str | None, *, label: str = "File", extra_allowed_roots: Iterable[Path] = ()) -> Path:
    """Ensure a resolved file path belongs to the current user's data area."""
    resolved_path = path.resolve()
    resolved_user_id = normalize_user_id(user_id)
    if any(_is_relative_to(resolved_path, root) for root in extra_allowed_roots):
        return resolved_path

    data_dir = get_data_dir().resolve()
    if not _is_relative_to(resolved_path, data_dir):
        if resolved_user_id != DEFAULT_USER_ID and any(_is_relative_to(resolved_path, root) for root in _allowed_user_file_roots(resolved_user_id)):
            return resolved_path
        raise HTTPException(status_code=403, detail=f"{label} is outside the application data directory")

    if resolved_user_id == DEFAULT_USER_ID:
        return resolved_path

    if any(_is_relative_to(resolved_path, root) for root in _allowed_user_file_roots(resolved_user_id)):
        return resolved_path
    raise HTTPException(status_code=403, detail=f"{label} is not available for the current user")


def resolve_user_file_path(
    path_value: str | Path | None,
    user_id: str | None,
    *,
    label: str = "File",
    extra_allowed_roots: Iterable[Path] = (),
) -> Path:
    resolved_path = _resolve_existing_file_path(str(path_value or ""))
    if resolved_path is None:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    return assert_user_file_path(resolved_path, user_id, label=label, extra_allowed_roots=extra_allowed_roots)


def try_resolve_user_file_path(
    path_value: str | Path | None,
    user_id: str | None,
    *,
    label: str = "File",
    extra_allowed_roots: Iterable[Path] = (),
) -> Path | None:
    resolved_path = _resolve_existing_file_path(str(path_value or ""))
    if resolved_path is None:
        return None
    return assert_user_file_path(resolved_path, user_id, label=label, extra_allowed_roots=extra_allowed_roots)


def _get_header_from_scope(request: Request, header_name: str) -> str:
    target = header_name.lower().encode("latin-1")
    scope = getattr(request, "scope", {}) or {}
    raw_headers = scope.get("headers") or []
    for raw_name, raw_value in raw_headers:
        if raw_name.lower() == target:
            return raw_value.decode("latin-1").strip()
    return ""


def _get_bearer_token(request: Request) -> str:
    value = _get_header_from_scope(request, "authorization")
    if not value:
        return ""
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


def _get_request_token(request: Request) -> str:
    return _get_bearer_token(request) or str(request.cookies.get(AUTH_COOKIE_NAME) or "").strip()


def _normalize_user_id(value) -> str:
    return str(value or "").strip()


def _auth_required_enabled() -> bool:
    return os.getenv("APP_AUTH_REQUIRED", "").strip().lower() in {"1", "true", "yes", "on"}


def _is_public_auth_path(path: str) -> bool:
    normalized = str(path or "").rstrip("/") or "/"
    return (
        normalized in {"/health", "/docs", "/redoc", "/openapi.json"}
        or normalized
        in {
            "/download",
            "/api/auth/login",
            "/api/auth/register",
            "/api/auth/me",
            "/api/auth/logout",
            "/api/auth/legal/status",
            "/api/auth/legal/accept",
            "/api/general-settings/branding",
            "/api/changelog",
            "/api/releases/current",
            "/api/releases/policy",
            "/api/releases/events",
        }
        or normalized.startswith("/api/auth/legal/documents/")
        or normalized.startswith("/downloads/desktop/")
        or normalized == "/legal"
        or normalized.startswith("/legal/")
    )


def _request_requires_legal_acceptance(request: Request) -> bool:
    if request.method.upper() == "OPTIONS":
        return False
    path = str(request.url.path or "")
    return not _is_public_auth_path(path) and _is_protected_api_path(path)


def _legal_acceptance_detail(user: dict) -> dict:
    return {
        "code": "legal_acceptance_required",
        "message": "请阅读并重新确认当前协议后继续使用",
        "current_version": str(user.get("current_legal_agreement_version") or ""),
        "pending_document_keys": list(user.get("pending_legal_document_keys") or []),
        "status_url": "/api/auth/legal/status",
    }


def _is_protected_api_path(path: str) -> bool:
    normalized = str(path or "")
    protected_prefixes = (
        "/api",
        "/backend-output",
        "/project",
        "/projects",
        "/project-summary",
        "/tasks",
        "/extract",
        "/rewrite",
        "/title",
        "/forbidden",
        "/forbidden-word",
        "/translate",
        "/translation",
        "/topic",
        "/subtitle",
        "/bgm",
        "/materials",
        "/download",
    )
    return any(normalized == prefix or normalized.startswith(prefix + "/") for prefix in protected_prefixes)


def request_requires_auth(request: Request) -> bool:
    if not _auth_required_enabled():
        return False
    if request.method.upper() == "OPTIONS":
        return False
    path = str(request.url.path or "")
    if _is_public_auth_path(path):
        return False
    return _is_protected_api_path(path)


def get_extract_service() -> ExtractService:
    """ExtractService 懒加载单例"""
    global _extract_service
    if _extract_service is None:
        _extract_service = ExtractService()
    return _extract_service


def get_task_manager() -> TaskManager:
    """TaskManager 懒加载单例"""
    global _task_manager
    if _task_manager is None:
        _task_manager = TaskManager()
    return _task_manager


def get_llm_client(user_id: str | None = None) -> LLMClient:
    """LLMClient 懒加载单例"""
    return get_core_llm_client(user_id)


def reset_model_runtime_clients(user_id: str | None = None) -> None:
    """Clear cached model clients so saved model settings take effect."""
    global _rewrite_service, _title_service, _forbidden_word_service, _translation_service
    _rewrite_service = None
    _title_service = None
    _forbidden_word_service = None
    _translation_service = None
    reset_core_llm_client(user_id)


def get_rewrite_service() -> RewriteService:
    """RewriteService 懒加载单例"""
    global _rewrite_service
    if _rewrite_service is None:
        _rewrite_service = RewriteService()
    return _rewrite_service


def get_forbidden_word_service() -> ForbiddenWordService:
    """ForbiddenWordService 懒加载单例"""
    global _forbidden_word_service
    if _forbidden_word_service is None:
        _forbidden_word_service = ForbiddenWordService()
    return _forbidden_word_service


def get_translation_service() -> TranslationService:
    """TranslationService 懒加载单例"""
    global _translation_service
    if _translation_service is None:
        _translation_service = TranslationService()
    return _translation_service


def get_title_service() -> TitleService:
    """TitleService 懒加载单例"""
    global _title_service
    if _title_service is None:
        _title_service = TitleService()
    return _title_service


def get_bgm_service() -> BgmService:
    """BgmService 懒加载单例"""
    global _bgm_service
    if _bgm_service is None:
        _bgm_service = BgmService()
    return _bgm_service


def get_material_service() -> MaterialService:
    """MaterialService 懒加载单例"""
    global _material_service
    if _material_service is None:
        _material_service = MaterialService()
    return _material_service


def get_subtitle_service() -> SubtitleService:
    """SubtitleService 懒加载单例"""
    global _subtitle_service
    if _subtitle_service is None:
        _subtitle_service = SubtitleService()
    return _subtitle_service


def get_project_service() -> ProjectService:
    """ProjectService 懒加载单例"""
    global _project_service
    if _project_service is None:
        _project_service = ProjectService()
    return _project_service


def require_project_mutable(project_name: str, user_id: str) -> None:
    """Translate the durable batch ownership lock into a stable HTTP 409."""

    try:
        get_project_service().assert_project_mutable(project_name, user_id)
    except ProjectBatchLockedError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "batch_project_locked",
                "message": str(exc),
                "run_id": exc.run_id,
                "item_id": exc.item_id,
            },
        ) from exc


def require_project_path_mutable(path: str | Path, user_id: str) -> None:
    """HTTP adapter for arbitrary output paths that may target a project."""

    try:
        get_project_service().assert_project_path_mutable(path, user_id)
    except ProjectBatchLockedError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "batch_project_locked",
                "message": str(exc),
                "run_id": exc.run_id,
                "item_id": exc.item_id,
            },
        ) from exc


def acquire_project_write_lease(project_name: str, user_id: str, *, owner_id: str = "http") -> str:
    """Acquire the cross-process manual writer lease or return a stable 409."""

    try:
        return _acquire_project_write_lease(user_id, project_name, owner_id=owner_id)
    except ProjectWriteLeaseBlocked as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "batch_project_locked",
                "message": str(exc),
                "run_id": exc.run_id,
                "item_id": exc.item_id,
            },
        ) from exc
    except ProjectWriteLeaseBusy as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "project_write_busy", "message": str(exc)},
        ) from exc


def acquire_project_path_write_lease(path: str | Path, user_id: str, *, owner_id: str = "http") -> str:
    """Lease a prospective output when it belongs to a project directory."""

    project_name = get_project_service().resolve_project_name_for_path(path, user_id)
    if not project_name:
        return ""
    return acquire_project_write_lease(project_name, user_id, owner_id=owner_id)


def release_project_write_lease(lease_id: str) -> None:
    """Release a manual project writer lease; empty ids are harmless."""

    _release_project_write_lease(lease_id)


def get_current_user_id(request: Request) -> str:
    """
    Resolve the current user id with local-development fallback.

    Resolution order:
    1. request.state.current_user.user_id / id
    2. request.state.user.user_id / id
    3. request.state.user_id
    4. Authorization Bearer token
    5. X-User-Id request header for local/dev override
    6. default_user fallback
    """
    state = getattr(request, "state", None)
    if state is not None:
        current_user = getattr(state, "current_user", None)
        value = _normalize_user_id(getattr(current_user, "user_id", None))
        if value:
            return value
        value = _normalize_user_id(getattr(current_user, "id", None))
        if value:
            return value

        user = getattr(state, "user", None)
        value = _normalize_user_id(getattr(user, "user_id", None))
        if value:
            return value
        value = _normalize_user_id(getattr(user, "id", None))
        if value:
            return value
        value = _normalize_user_id(getattr(state, "user_id", None))
        if value:
            return value

    token = _get_request_token(request)
    if token:
        from app.services.auth_service import get_auth_service

        user = get_auth_service().get_user_by_token(token, touch=True)
        if user is None:
            if request_requires_auth(request):
                raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
        else:
            user_id = _normalize_user_id(user.get("id") or user.get("user_id"))
            if user_id:
                if bool(user.get("legal_acceptance_required")) and _request_requires_legal_acceptance(request):
                    raise HTTPException(status_code=428, detail=_legal_acceptance_detail(user))
                if state is not None:
                    setattr(state, "user_id", user_id)
                    setattr(state, "current_user", user)
                return user_id

    if request_requires_auth(request):
        raise HTTPException(status_code=401, detail="请先登录")

    value = _normalize_user_id(_get_header_from_scope(request, "x-user-id"))
    if value:
        return value

    return DEFAULT_USER_ID


def require_current_user(request: Request) -> dict:
    """Return the authenticated user record or raise when auth is unavailable."""
    state = getattr(request, "state", None)
    if state is not None:
        current_user = getattr(state, "current_user", None)
        if isinstance(current_user, dict) and current_user.get("id"):
            if bool(current_user.get("legal_acceptance_required")) and _request_requires_legal_acceptance(request):
                raise HTTPException(status_code=428, detail=_legal_acceptance_detail(current_user))
            return current_user

    token = _get_request_token(request)
    if token:
        from app.services.auth_service import get_auth_service

        user = get_auth_service().get_user_by_token(token, touch=True)
        if user is not None:
            if bool(user.get("legal_acceptance_required")) and _request_requires_legal_acceptance(request):
                raise HTTPException(status_code=428, detail=_legal_acceptance_detail(user))
            if state is not None:
                setattr(state, "user_id", str(user.get("id") or ""))
                setattr(state, "current_user", user)
            return user

    raise HTTPException(status_code=401, detail="璇峰厛鐧诲綍")


def require_sensitive_consent(
    request: Request,
    document_key: str = "biometric-consent",
) -> str:
    """Require an active sensitive consent without breaking dormant v1 deployments."""

    user_id = get_current_user_id(request)
    from app.services.sensitive_consent_guard import (
        SensitiveConsentRequiredError,
        require_sensitive_consent_for_user,
    )

    try:
        return require_sensitive_consent_for_user(user_id, document_key)
    except SensitiveConsentRequiredError as exc:
        raise HTTPException(status_code=428, detail=exc.detail) from exc


def require_admin_user(request: Request) -> dict:
    """Return the authenticated admin user record or raise."""
    user = require_current_user(request)
    if str(user.get("role") or "") != "admin":
        raise HTTPException(status_code=403, detail="闇€瑕佺鐞嗗憳鏉冮檺")
    return user


async def save_upload(file: UploadFile, max_bytes: int | None = None, label: str = "File", user_id: str | None = None) -> str:
    """
    保存上传文件到 data/uploads/，返回保存路径。
    文件名添加 UUID 前缀防冲突。
    """
    upload_dir = _upload_dir_for_user(user_id)
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_upload_filename(file.filename or "upload")
    dest = upload_dir / f"{uuid.uuid4().hex[:12]}_{safe_name}"
    if max_bytes is not None:
        ensure_upload_file_size(file, max_bytes, label=label)
    total = 0
    try:
        with dest.open("wb") as output:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise upload_too_large(label, max_bytes)
                output.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return str(dest)
