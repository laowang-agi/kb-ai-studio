"""Shared keyboard shortcuts for social-upload browser automation."""

from __future__ import annotations

import sys
from typing import Optional


def get_select_all_shortcut(platform: Optional[str] = None) -> str:
    """Return Playwright's select-all shortcut for the target platform."""

    active_platform = sys.platform if platform is None else platform
    return "Meta+KeyA" if active_platform == "darwin" else "Control+KeyA"
