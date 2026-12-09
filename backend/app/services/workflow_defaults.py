"""Canonical workflow-step defaults shared by snapshot creation and the UI.

The JSON document is deliberately stored under ``backend/app/config`` because
the backend resolves missing project fields before a workflow is admitted.
The frontend may statically import that exact JSON file; it must not maintain a
second TypeScript copy of these values.
"""

from __future__ import annotations

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any


WORKFLOW_DEFAULTS_VERSION = 2
WORKFLOW_DEFAULTS_FILENAME = "workflow_step_defaults.v2.json"
WORKFLOW_DEFAULTS_PATH = Path(__file__).resolve().parent.parent / "config" / WORKFLOW_DEFAULTS_FILENAME


class WorkflowDefaultsError(RuntimeError):
    """Raised when the checked-in canonical defaults document is invalid."""


@lru_cache(maxsize=1)
def _load_defaults_document() -> dict[str, Any]:
    try:
        value = json.loads(WORKFLOW_DEFAULTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkflowDefaultsError(f"cannot load workflow defaults: {exc}") from exc
    if not isinstance(value, dict):
        raise WorkflowDefaultsError("workflow defaults document must be an object")
    if value.get("defaults_version") != WORKFLOW_DEFAULTS_VERSION:
        raise WorkflowDefaultsError(
            f"workflow defaults version must be {WORKFLOW_DEFAULTS_VERSION}"
        )
    steps = value.get("steps")
    if not isinstance(steps, dict):
        raise WorkflowDefaultsError("workflow defaults steps must be an object")
    return value


def get_workflow_defaults_document() -> dict[str, Any]:
    """Return a caller-owned copy of the versioned defaults document."""

    return deepcopy(_load_defaults_document())


def get_workflow_step_defaults() -> dict[str, dict[str, Any]]:
    """Return caller-owned default configuration for every workflow step."""

    document = _load_defaults_document()
    return deepcopy(document["steps"])
