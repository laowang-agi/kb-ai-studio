"""Request/task scoped user context.

This keeps local single-user mode compatible while allowing services that are
called deep in a workflow to resolve the active cloud user without threading a
user_id argument through every helper.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator


DEFAULT_USER_ID = "default_user"

_current_user_id: ContextVar[str] = ContextVar("current_user_id", default=DEFAULT_USER_ID)


def normalize_user_id(value: object) -> str:
    resolved = str(value or "").strip()
    return resolved or DEFAULT_USER_ID


def get_current_user_id() -> str:
    return normalize_user_id(_current_user_id.get())


@contextmanager
def user_context(user_id: object) -> Iterator[None]:
    token = _current_user_id.set(normalize_user_id(user_id))
    try:
        yield
    finally:
        _current_user_id.reset(token)
