"""Registry for tasks that can run in an external worker process."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RegisteredTask:
    name: str
    fn: Callable
    queue_name: str = "default"


_tasks_by_name: dict[str, RegisteredTask] = {}
_names_by_callable: dict[Callable, str] = {}


def register_task_handler(name: str, *, queue_name: str = "default"):
    """Register a task function for persistent queue execution."""

    def decorator(fn: Callable):
        task_name = str(name or "").strip()
        if not task_name:
            raise ValueError("task handler name cannot be empty")
        existing = _tasks_by_name.get(task_name)
        if existing is not None and existing.fn is not fn:
            raise ValueError(f"duplicate task handler: {task_name}")
        _tasks_by_name[task_name] = RegisteredTask(name=task_name, fn=fn, queue_name=str(queue_name or "default"))
        _names_by_callable[fn] = task_name
        return fn

    return decorator


def get_registered_task(name: str) -> RegisteredTask | None:
    return _tasks_by_name.get(str(name or "").strip())


def get_registered_task_name(fn: Callable) -> str:
    return _names_by_callable.get(fn, "")


def list_registered_tasks() -> list[RegisteredTask]:
    return sorted(_tasks_by_name.values(), key=lambda item: item.name)
