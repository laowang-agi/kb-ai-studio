"""Opt-in stress-test routes for server worker concurrency."""

from __future__ import annotations

import os
import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import get_current_user_id, get_task_manager, request_requires_auth, require_admin_user
from app.api.task_registry import register_task_handler
from app.services.gpu_resource_manager import gpu_task


router = APIRouter(prefix="/api/stress", tags=["stress"])


class StressTaskRequest(BaseModel):
    queue: Literal["gpu", "cpu", "io"] = Field("gpu", description="Worker queue to stress.")
    count: int = Field(1, ge=1, le=64, description="Number of tasks to submit.")
    duration_sec: float = Field(10.0, ge=0.1, le=3600.0, description="Simulated work duration.")
    label: str = Field("", max_length=80, description="Optional label for logs.")
    priority: int = Field(0, ge=-100, le=100, description="Task priority.")
    gpu_memory_mb: int = Field(0, ge=0, le=22000, description="Optional CUDA memory to hold during GPU stress.")
    cpu_burn: bool = Field(False, description="Burn CPU instead of sleeping for CPU stress.")
    max_attempts: int = Field(1, ge=1, le=5, description="Maximum attempts for failure-recovery stress checks.")


class StressTaskCreated(BaseModel):
    task_ids: list[str]
    queue: str
    count: int


def _stress_enabled() -> bool:
    return os.getenv("APP_ENABLE_STRESS_TASKS", "").strip().lower() in {"1", "true", "yes", "on"}


def _require_stress_enabled() -> None:
    if not _stress_enabled():
        raise HTTPException(status_code=404, detail="stress tasks are disabled")


def _sleep_with_progress(task_id: str, duration_sec: float, message: str, *, cpu_burn: bool = False) -> None:
    started = time.monotonic()
    deadline = started + max(float(duration_sec or 0.1), 0.1)
    task_manager = get_task_manager()
    last_update = 0.0
    spin_value = 0
    while True:
        now = time.monotonic()
        elapsed = max(now - started, 0.0)
        progress = min(elapsed / max(duration_sec, 0.1), 0.99)
        if now - last_update >= 1.0:
            task_manager._update_task(task_id, message=message, progress=progress, progress_visible=True)
            last_update = now
        if now >= deadline:
            break
        if cpu_burn:
            for index in range(200_000):
                spin_value = (spin_value + index * index) % 1_000_003
        else:
            time.sleep(min(0.2, deadline - now))
    task_manager._update_task(task_id, message=message, progress=0.99, progress_visible=True)


def _allocate_cuda_memory(memory_mb: int):
    if memory_mb <= 0:
        return None
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available for GPU stress task")
    elements = max(int(memory_mb) * 1024 * 1024 // 2, 1)
    tensor = torch.empty((elements,), dtype=torch.float16, device="cuda")
    tensor.fill_(0)
    torch.cuda.synchronize()
    return tensor


@register_task_handler("stress_gpu", queue_name="gpu")
def _run_stress_gpu_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    duration_sec = float(payload.get("duration_sec") or 10.0)
    memory_mb = int(payload.get("gpu_memory_mb") or 0)
    label = str(payload.get("label") or "").strip() or task_id
    with gpu_task("other"):
        tensor = _allocate_cuda_memory(memory_mb)
        try:
            _sleep_with_progress(task_id, duration_sec, f"GPU stress {label}", cpu_burn=False)
        finally:
            del tensor
    return {"queue": "gpu", "duration_sec": duration_sec, "gpu_memory_mb": memory_mb, "label": label}


@register_task_handler("stress_cpu", queue_name="cpu")
def _run_stress_cpu_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    duration_sec = float(payload.get("duration_sec") or 10.0)
    label = str(payload.get("label") or "").strip() or task_id
    cpu_burn = bool(payload.get("cpu_burn", False))
    _sleep_with_progress(task_id, duration_sec, f"CPU stress {label}", cpu_burn=cpu_burn)
    return {"queue": "cpu", "duration_sec": duration_sec, "cpu_burn": cpu_burn, "label": label}


@register_task_handler("stress_io", queue_name="io")
def _run_stress_io_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    duration_sec = float(payload.get("duration_sec") or 10.0)
    label = str(payload.get("label") or "").strip() or task_id
    _sleep_with_progress(task_id, duration_sec, f"IO stress {label}", cpu_burn=False)
    return {"queue": "io", "duration_sec": duration_sec, "label": label}


@router.post("/tasks", response_model=StressTaskCreated, status_code=202)
def create_stress_tasks(request: StressTaskRequest, raw_request: Request) -> StressTaskCreated:
    _require_stress_enabled()
    if request_requires_auth(raw_request):
        require_admin_user(raw_request)
    user_id = get_current_user_id(raw_request)
    handler_map = {
        "gpu": ("stress_gpu", _run_stress_gpu_task),
        "cpu": ("stress_cpu", _run_stress_cpu_task),
        "io": ("stress_io", _run_stress_io_task),
    }
    task_type, handler = handler_map[request.queue]
    payload = request.model_dump()
    task_ids: list[str] = []
    task_manager = get_task_manager()
    for index in range(request.count):
        next_payload = dict(payload)
        next_payload["label"] = request.label or f"{request.queue}-{index + 1}"
        task_ids.append(
            task_manager.submit(
                task_type,
                handler,
                next_payload,
                task_context={
                    "user_id": user_id,
                    "message": f"等待执行 {request.queue} 压测任务",
                    "priority": request.priority,
                    "max_attempts": request.max_attempts,
                },
                pass_task_id=True,
            )
        )
    return StressTaskCreated(task_ids=task_ids, queue=request.queue, count=len(task_ids))
