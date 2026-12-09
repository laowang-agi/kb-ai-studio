"""Import task handler modules so decorators populate the worker registry."""

from __future__ import annotations


def import_task_handlers() -> None:
    # Imports are intentionally local: workers need handler registration without
    # constructing the FastAPI app from app.main.
    from app.api.routers import benchmark  # noqa: F401
    from app.api.routers import bgm  # noqa: F401
    from app.api.routers import cover  # noqa: F401
    from app.api.routers import digital_human  # noqa: F401
    from app.api.routers import emotion_reference  # noqa: F401
    from app.api.routers import extract  # noqa: F401
    from app.api.routers import forbidden_word  # noqa: F401
    from app.api.routers import material  # noqa: F401
    from app.api.routers import publish  # noqa: F401
    from app.api.routers import releases  # noqa: F401
    from app.api.routers import rewrite  # noqa: F401
    from app.api.routers import stress  # noqa: F401
    from app.api.routers import style_templates  # noqa: F401
    from app.api.routers import subtitle  # noqa: F401
    from app.api.routers import subtitle_templates  # noqa: F401
    from app.api.routers import title  # noqa: F401
    from app.api.routers import translation  # noqa: F401
    from app.api.routers import video_editing  # noqa: F401
    from app.api.routers import video_generation  # noqa: F401
    from app.api.routers import video_group  # noqa: F401
    from app.api.routers import voice_library  # noqa: F401
    from app.api.routers import workflow  # noqa: F401
    from routes import tts  # noqa: F401
