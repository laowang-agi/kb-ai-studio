"""
Prompt loader utility.

Load system prompts from ``data/prompts/*.txt`` with a built-in default
fallback.  Admin can override any prompt by placing a file with the
matching name under the prompts directory – the system reads it on every
call so a restart is *not* required.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from app.core.local_db import get_data_dir

logger = logging.getLogger("uvicorn.error")

_PROMPTS_DIR_NAME = "prompts"


def _get_prompts_dir() -> Path:
    return get_data_dir() / _PROMPTS_DIR_NAME


def load_prompt(name: str, default: str) -> str:
    """Return prompt text for *name*.

    Resolution order:
    1. ``data/prompts/{name}.txt`` – admin override (read every call)
    2. *default* – built-in fallback baked into source code

    Parameters
    ----------
    name:
        Logical prompt name, e.g. ``"style_analysis"``.  The ``.txt``
        extension is appended automatically.
    default:
        Built-in fallback content used when no override file exists.
    """
    prompts_dir = _get_prompts_dir()
    prompts_dir.mkdir(parents=True, exist_ok=True)

    override_path = prompts_dir / f"{name}.txt"
    if override_path.is_file():
        try:
            content = override_path.read_text(encoding="utf-8").strip()
            if content:
                return content
        except Exception:
            logger.warning("[prompt_loader] 读取 %s 失败，使用内置默认值", override_path)

    return default.strip()
