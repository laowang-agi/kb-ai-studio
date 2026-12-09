"""
FastAPI entrypoint
Run: cd backend && python -m uvicorn app.main:app --port 8777 --reload
"""

import logging
import os
import asyncio
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from app.api.text_gzip_middleware import TextGZipMiddleware
from app.api.upload_limits import ensure_content_length_within, resolve_content_length_limit
from app.frontend_navigation import should_block_frontend_fallback, should_serve_spa_navigation
from app.core.user_context import user_context

def configure_windows_gpu_dll_paths() -> None:
    """Expose bundled CUDA/cuDNN DLLs so ONNX Runtime can load its CUDA EP."""
    if os.name != "nt":
        return

    candidates = []
    try:
        import torch

        candidates.append(Path(torch.__file__).resolve().parent / "lib")
    except Exception:
        pass

    for path in candidates:
        if not path.exists():
            continue
        path_text = str(path)
        os.environ["PATH"] = path_text + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(path_text)
            except OSError:
                pass


configure_windows_gpu_dll_paths()

from libs.kb_utils.ffmpeg_resolver import ensure_ffmpeg_on_path

ensure_ffmpeg_on_path()

from app.api.routers import (
    admin_user_works,
    auth,
    benchmark,
    bgm,
    changelog,
    content_safety,
    cover,
    cover_templates,
    desktop_downloads,
    digital_human,
    download,
    emotion_reference,
    extract,
    forbidden_word,
    general_settings,
    health,
    lip_sync,
    material,
    model_balances,
    project,
    publish,
    releases,
    rewrite,
    stress,
    subtitle,
    subtitle_templates,
    style_templates,
    tasks,
    title,
    topic_templates,
    translation,
    voice_library,
    video_editing,
    video_generation,
    video_group,
    workflow,
)
from app.core.local_db import init_local_db
from app.services.auth_service import get_auth_service
from app.services.project_cleanup_service import start_project_cleanup_scheduler, stop_project_cleanup_scheduler
from app.services.release_service import ensure_legacy_changelog_imported
from app.services.workflow_orchestrator import start_workflow_scheduler, stop_workflow_scheduler
from routes import tts




class HealthcheckAccessFilter(logging.Filter):
    """Hide noisy health-check access logs from uvicorn.access."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path = str(args[2] or "")
            if path.startswith("/health"):
                return False
        message = record.getMessage()
        return '"/health ' not in message


class WindowsConnectionResetFilter(logging.Filter):
    """Hide harmless Windows Proactor disconnect noise from aborted client connections."""

    def filter(self, record: logging.LogRecord) -> bool:
        if os.name != "nt":
            return True
        message = record.getMessage()
        if "_ProactorBasePipeTransport._call_connection_lost" not in message:
            return True
        exc_info = record.exc_info
        if not exc_info or len(exc_info) < 2:
            return True
        exc = exc_info[1]
        return not (
            isinstance(exc, ConnectionResetError)
            and getattr(exc, "winerror", None) == 10054
        )


def configure_access_log_filters() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if any(isinstance(existing, HealthcheckAccessFilter) for existing in access_logger.filters):
        pass
    else:
        access_logger.addFilter(HealthcheckAccessFilter())

    asyncio_logger = logging.getLogger("asyncio")
    if not any(isinstance(existing, WindowsConnectionResetFilter) for existing in asyncio_logger.filters):
        asyncio_logger.addFilter(WindowsConnectionResetFilter())

if os.name == "nt" and hasattr(asyncio, "WindowsProactorEventLoopPolicy"):
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

app = FastAPI(
    title="智能口播系统 API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)


@app.middleware("http")
async def upload_content_length_guard(request: Request, call_next):
    from app.api.deps import get_current_user_id

    # The task APIs predate the mobile SPA and still support unprefixed
    # /tasks routes. A browser refresh sends Accept: text/html, while the API
    # client asks for JSON. Serve the SPA document for the former so refreshing
    # /tasks or /tasks/:id cannot expose raw task JSON or bypass the app shell.
    if should_serve_frontend() and should_serve_spa_navigation(
        method=request.method,
        path=request.url.path,
        accept=request.headers.get("accept", ""),
    ):
        return serve_frontend_file(str(request.url.path or "").lstrip("/"))

    try:
        request_user_id = get_current_user_id(request)
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    with user_context(request_user_id):
        if request.method.upper() in {"POST", "PUT", "PATCH"}:
            resolved = resolve_content_length_limit(request.url.path)
            if resolved is not None:
                max_bytes, label = resolved
                try:
                    ensure_content_length_within(request, max_bytes, label=label)
                except HTTPException as exc:
                    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)

cors_origins_env = os.getenv("CORS_ALLOW_ORIGINS", "")
cors_origins = [v.strip() for v in cors_origins_env.split(",") if v.strip()]
if not cors_origins:
    cors_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2})(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(TextGZipMiddleware, minimum_size=1024, compresslevel=5)


def should_serve_frontend() -> bool:
    return os.getenv("APP_SERVE_FRONTEND", "").strip().lower() in {"1", "true", "yes", "on"}


def get_frontend_dist_dir() -> Path:
    configured_dist = os.getenv("APP_FRONTEND_DIST", "").strip()
    if configured_dist:
        return Path(configured_dist)
    return Path(__file__).resolve().parents[2] / "frontend-b" / "dist"


def frontend_cache_headers(file_path: Path, index_file: Path) -> dict[str, str]:
    if file_path.resolve() == index_file.resolve():
        return {
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        }
    return {"Cache-Control": "public, max-age=31536000, immutable"}


def serve_frontend_file(full_path: str = ""):
    if should_block_frontend_fallback(full_path):
        return JSONResponse(status_code=404, content={"detail": "Not found"})

    frontend_dist = get_frontend_dist_dir().resolve()
    index_file = frontend_dist / "index.html"
    if not index_file.exists():
        return JSONResponse(
            status_code=404,
            content={"detail": "Frontend dist not found. Build frontend-b first."},
        )

    requested_path = (frontend_dist / full_path).resolve()
    try:
        requested_path.relative_to(frontend_dist)
    except ValueError:
        return JSONResponse(status_code=404, content={"detail": "Not found"})

    if requested_path.is_file():
        return FileResponse(requested_path, headers=frontend_cache_headers(requested_path, index_file))
    if Path(full_path).suffix:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return FileResponse(index_file, headers=frontend_cache_headers(index_file, index_file))


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.getLogger("app.errors").exception(
        "Unhandled server error path=%s method=%s",
        request.url.path,
        request.method,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误，请稍后重试"},
    )


@app.on_event("startup")
async def init_local_storage() -> None:
    configure_access_log_filters()
    init_local_db()
    ensure_legacy_changelog_imported()
    get_auth_service().ensure_bootstrap_admin()
    start_project_cleanup_scheduler()
    start_workflow_scheduler()


@app.on_event("shutdown")
async def close_external_clients() -> None:
    await stop_project_cleanup_scheduler()
    stop_workflow_scheduler()
    await benchmark.shutdown_benchmark_service()


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(auth.admin_router)
app.include_router(admin_user_works.router)
app.include_router(tasks.router)
app.include_router(changelog.router)
app.include_router(releases.router)
app.include_router(releases.admin_router)
app.include_router(desktop_downloads.router)
app.include_router(content_safety.router)
app.include_router(content_safety.admin_router)
app.include_router(model_balances.router)
app.include_router(general_settings.router)
app.include_router(extract.router)
app.include_router(rewrite.router)
if os.getenv("APP_ENABLE_STRESS_TASKS", "").strip().lower() in {"1", "true", "yes", "on"}:
    app.include_router(stress.router)
app.include_router(title.router)
app.include_router(forbidden_word.router)
app.include_router(translation.router)
app.include_router(topic_templates.router)
app.include_router(style_templates.router)
app.include_router(bgm.router)
app.include_router(material.router)
app.include_router(subtitle.router)
app.include_router(subtitle_templates.router)
app.include_router(project.router)
app.include_router(video_generation.router)
app.include_router(digital_human.router)
app.include_router(lip_sync.router)
app.include_router(video_group.router)
app.include_router(video_editing.router)
app.include_router(tts.router)
app.include_router(voice_library.router)
app.include_router(emotion_reference.router)
app.include_router(publish.router)
app.include_router(cover.router)
app.include_router(cover_templates.router)
app.include_router(download.router)
app.include_router(benchmark.router)
app.include_router(workflow.router)


@app.get("/")
async def root():
    if should_serve_frontend():
        return serve_frontend_file()
    return {"message": "智能口播系统 API"}


if should_serve_frontend():
    @app.get("/{full_path:path}", include_in_schema=False)
    async def frontend_spa(full_path: str):
        return serve_frontend_file(full_path)
