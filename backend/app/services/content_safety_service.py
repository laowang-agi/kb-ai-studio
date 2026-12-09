from __future__ import annotations

import gc
import json
import math
import os
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
from PIL import Image

from app.content_safety_models import (
    CONFIRMATION_CONTENT_SAFETY_MODEL,
    PRIMARY_CONTENT_SAFETY_MODEL,
    hub_model_dir,
    resolve_hf_home,
)
from app.api.task_manager import task_log
from app.core.local_db import get_connection, init_local_db
from app.core.user_context import normalize_user_id
from app.services.gpu_resource_manager import gpu_task
from app.settings import settings


CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY = "content_safety_enabled_override"
CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY = "content_safety_device_override"
CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY = (
    "content_safety_gpu_idle_release_seconds_override"
)
CONTENT_SAFETY_DEVICE_POLICIES = {"cpu", "cuda", "auto"}
CONTENT_SAFETY_RUNTIME_POLICY_POLL_SECONDS = 5.0


def _parse_enabled_override(value: Any) -> bool | None:
    normalized = str(value or "").strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return None


def _normalize_device_policy(value: Any, *, fallback: str = "cpu") -> str:
    normalized = str(value or "").strip().lower()
    if normalized == "gpu":
        normalized = "cuda"
    return normalized if normalized in CONTENT_SAFETY_DEVICE_POLICIES else fallback


def _parse_device_override(value: Any) -> str | None:
    normalized = str(value or "").strip().lower()
    if normalized == "gpu":
        normalized = "cuda"
    return normalized if normalized in CONTENT_SAFETY_DEVICE_POLICIES else None


def _parse_idle_release_seconds(value: Any) -> int | None:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if 0 <= parsed <= 86400 else None


def get_content_safety_runtime_policy() -> dict[str, Any]:
    """Read the process-independent model residency policy from SQLite.

    Every API and worker process resolves this on use.  That deliberately
    avoids a process-local policy cache: one admin write must affect the next
    scan in every long-lived worker without restarting containers.
    """

    deployment_device_default = _normalize_device_policy(
        settings.CONTENT_SAFETY_DEVICE,
        fallback="cpu",
    )
    deployment_idle_seconds = max(
        0,
        min(int(settings.CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS), 86400),
    )
    device_override: str | None = None
    idle_override: int | None = None
    override_updated_at = ""
    try:
        init_local_db()
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT key, value, updated_at
                FROM app_meta
                WHERE key IN (?, ?)
                """,
                (
                    CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY,
                    CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,
                ),
            ).fetchall()
        for row in rows:
            if row["key"] == CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY:
                device_override = _parse_device_override(row["value"])
            elif row["key"] == CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY:
                idle_override = _parse_idle_release_seconds(row["value"])
            override_updated_at = max(override_updated_at, str(row["updated_at"] or ""))
    except Exception:
        # Deployment defaults are the compatibility fallback if the shared DB
        # is temporarily unavailable or contains an invalid legacy value.
        device_override = None
        idle_override = None
        override_updated_at = ""

    effective_device = device_override or deployment_device_default
    effective_idle_seconds = (
        deployment_idle_seconds if idle_override is None else idle_override
    )
    if device_override is None and idle_override is None:
        source = "deployment_default"
    elif device_override is not None and idle_override is not None:
        source = "database_override"
    else:
        source = "mixed"
    return {
        "deployment_device_default": deployment_device_default,
        "device_override": device_override,
        "effective_device": effective_device,
        "deployment_gpu_idle_release_seconds": deployment_idle_seconds,
        "gpu_idle_release_seconds_override": idle_override,
        "gpu_idle_release_seconds": effective_idle_seconds,
        "runtime_policy_source": source,
        "runtime_policy_updated_at": override_updated_at,
    }


def set_content_safety_runtime_policy(
    device: str | None,
    gpu_idle_release_seconds: int | None,
    *,
    admin_user_id: str,
    admin_username: str = "",
    reason: str = "",
    ip_address: str = "",
    user_agent: str = "",
) -> dict[str, Any]:
    """Atomically save/restore runtime overrides and append an audit event."""

    normalized_device = None if device is None else _parse_device_override(device)
    if device is not None and normalized_device is None:
        raise ValueError("device must be cpu, cuda, auto, or null")
    normalized_idle = (
        None
        if gpu_idle_release_seconds is None
        else _parse_idle_release_seconds(gpu_idle_release_seconds)
    )
    if gpu_idle_release_seconds is not None and normalized_idle is None:
        raise ValueError("gpu_idle_release_seconds must be between 0 and 86400")

    init_local_db()
    now = datetime.now().isoformat()
    audit_id = str(uuid.uuid4())
    deployment_device = _normalize_device_policy(settings.CONTENT_SAFETY_DEVICE, fallback="cpu")
    deployment_idle = max(
        0,
        min(int(settings.CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS), 86400),
    )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT key, value FROM app_meta WHERE key IN (?, ?)",
            (
                CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY,
                CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,
            ),
        ).fetchall()
        previous_values = {str(row["key"]): str(row["value"]) for row in rows}
        previous_device = _parse_device_override(
            previous_values.get(CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY)
        )
        previous_idle = _parse_idle_release_seconds(
            previous_values.get(CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY)
        )

        updates = (
            (CONTENT_SAFETY_DEVICE_OVERRIDE_META_KEY, normalized_device),
            (
                CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS_OVERRIDE_META_KEY,
                normalized_idle,
            ),
        )
        for key, value in updates:
            if value is None:
                conn.execute("DELETE FROM app_meta WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO app_meta (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, str(value), now),
                )

        previous_effective_device = previous_device or deployment_device
        previous_effective_idle = deployment_idle if previous_idle is None else previous_idle
        new_effective_device = normalized_device or deployment_device
        new_effective_idle = deployment_idle if normalized_idle is None else normalized_idle
        action = (
            "restore_runtime_policy"
            if normalized_device is None and normalized_idle is None
            else "set_runtime_policy"
        )
        conn.execute(
            """
            INSERT INTO content_safety_runtime_policy_audit (
                id, admin_user_id, admin_username, action,
                previous_device_override, new_device_override,
                previous_gpu_idle_release_seconds_override,
                new_gpu_idle_release_seconds_override,
                previous_effective_device, new_effective_device,
                previous_effective_gpu_idle_release_seconds,
                new_effective_gpu_idle_release_seconds,
                reason, ip_address, user_agent, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                str(admin_user_id or ""),
                str(admin_username or "")[:128],
                action,
                previous_device or "",
                normalized_device or "",
                "" if previous_idle is None else str(previous_idle),
                "" if normalized_idle is None else str(normalized_idle),
                previous_effective_device,
                new_effective_device,
                previous_effective_idle,
                new_effective_idle,
                str(reason or "")[:500],
                str(ip_address or "")[:80],
                str(user_agent or "")[:500],
                now,
            ),
        )

    result = get_content_safety_runtime_policy()
    service = globals().get("_content_safety_service")
    if service is not None:
        service.notify_runtime_policy_changed()
    return {
        **result,
        "audit": {
            "id": audit_id,
            "action": action,
            "reason": str(reason or "")[:500],
            "created_at": now,
        },
    }


def get_content_safety_runtime_state() -> dict[str, Any]:
    """Resolve the effective switch from SQLite on every call.

    Reading the override for every decision is intentional: API and worker
    processes do not share memory, so an in-process cache would make an admin
    switch appear stale until each process restarted.
    """

    init_local_db()
    deployment_default = bool(settings.CONTENT_SAFETY_ENABLED)
    override_enabled: bool | None = None
    override_updated_at = ""
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM app_meta WHERE key = ?",
                (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
            ).fetchone()
        if row is not None:
            override_enabled = _parse_enabled_override(row["value"])
            override_updated_at = str(row["updated_at"] or "")
    except Exception:
        # The deployment setting remains the safe compatibility fallback if
        # SQLite is temporarily unavailable or contains an invalid old value.
        override_enabled = None
        override_updated_at = ""

    enabled = deployment_default if override_enabled is None else override_enabled
    return {
        "enabled": enabled,
        "deployment_default": deployment_default,
        "override_enabled": override_enabled,
        "effective_source": "deployment_default" if override_enabled is None else "database_override",
        "override_updated_at": override_updated_at,
    }


def set_content_safety_enabled_override(
    enabled: bool | None,
    *,
    admin_user_id: str,
    admin_username: str = "",
    reason: str = "",
    ip_address: str = "",
    user_agent: str = "",
) -> dict[str, Any]:
    """Persist one admin switch action and its immutable audit record atomically."""

    init_local_db()
    now = datetime.now().isoformat()
    audit_id = str(uuid.uuid4())
    deployment_default = bool(settings.CONTENT_SAFETY_ENABLED)
    with get_connection() as conn:
        # Serialize competing admin writes so the audit before/after values are
        # the values that actually surrounded this mutation.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?",
            (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
        ).fetchone()
        previous_override = _parse_enabled_override(row["value"]) if row is not None else None
        previous_enabled = deployment_default if previous_override is None else previous_override
        new_enabled = deployment_default if enabled is None else bool(enabled)

        if enabled is None:
            conn.execute(
                "DELETE FROM app_meta WHERE key = ?",
                (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY,),
            )
            action = "restore_deployment_default"
            new_override_value = ""
        else:
            new_override_value = "true" if enabled else "false"
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (CONTENT_SAFETY_ENABLED_OVERRIDE_META_KEY, new_override_value, now),
            )
            action = "set_enabled" if enabled else "set_disabled"

        conn.execute(
            """
            INSERT INTO content_safety_config_audit (
                id, admin_user_id, admin_username, action,
                previous_override_value, new_override_value,
                previous_enabled, new_enabled, reason,
                ip_address, user_agent, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                str(admin_user_id or ""),
                str(admin_username or "")[:128],
                action,
                "" if previous_override is None else ("true" if previous_override else "false"),
                new_override_value,
                1 if previous_enabled else 0,
                1 if new_enabled else 0,
                str(reason or "")[:500],
                str(ip_address or "")[:80],
                str(user_agent or "")[:500],
                now,
            ),
        )

    result = {
        **get_content_safety_runtime_state(),
        "audit": {
            "id": audit_id,
            "action": action,
            "previous_override_enabled": previous_override,
            "new_override_enabled": enabled,
            "previous_enabled": previous_enabled,
            "new_enabled": new_enabled,
            "reason": str(reason or "")[:500],
            "created_at": now,
        },
    }
    service = globals().get("_content_safety_service")
    if service is not None and not bool(result["enabled"]):
        service.request_gpu_release(delay_seconds=0.0)
    return result


def get_latest_content_safety_config_change() -> dict[str, Any] | None:
    init_local_db()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM (
                SELECT 'enabled' AS change_kind, rowid AS audit_rowid,
                       id, admin_user_id, admin_username, action,
                       previous_override_value, new_override_value,
                       previous_enabled, new_enabled,
                       '' AS previous_device_override,
                       '' AS new_device_override,
                       '' AS previous_gpu_idle_release_seconds_override,
                       '' AS new_gpu_idle_release_seconds_override,
                       reason, ip_address, user_agent, created_at
                FROM content_safety_config_audit
                UNION ALL
                SELECT 'runtime_policy' AS change_kind, rowid AS audit_rowid,
                       id, admin_user_id, admin_username, action,
                       '' AS previous_override_value,
                       '' AS new_override_value,
                       NULL AS previous_enabled,
                       NULL AS new_enabled,
                       previous_device_override,
                       new_device_override,
                       previous_gpu_idle_release_seconds_override,
                       new_gpu_idle_release_seconds_override,
                       reason, ip_address, user_agent, created_at
                FROM content_safety_runtime_policy_audit
            )
            ORDER BY created_at DESC, audit_rowid DESC
            LIMIT 1
            """
        ).fetchone()
    if row is None:
        return None
    result = {
        "id": str(row["id"]),
        "change_kind": str(row["change_kind"]),
        "admin_user_id": str(row["admin_user_id"]),
        "admin_username": str(row["admin_username"] or ""),
        "action": str(row["action"]),
        "reason": str(row["reason"] or ""),
        "ip_address": str(row["ip_address"] or ""),
        "user_agent": str(row["user_agent"] or ""),
        "created_at": str(row["created_at"]),
    }
    if row["change_kind"] == "enabled":
        result.update(
            {
                "previous_override_enabled": _parse_enabled_override(
                    row["previous_override_value"]
                ),
                "new_override_enabled": _parse_enabled_override(
                    row["new_override_value"]
                ),
                "previous_enabled": bool(row["previous_enabled"]),
                "new_enabled": bool(row["new_enabled"]),
            }
        )
    else:
        result.update(
            {
                "previous_device_override": _parse_device_override(
                    row["previous_device_override"]
                ),
                "new_device_override": _parse_device_override(
                    row["new_device_override"]
                ),
                "previous_gpu_idle_release_seconds_override": (
                    _parse_idle_release_seconds(
                        row["previous_gpu_idle_release_seconds_override"]
                    )
                ),
                "new_gpu_idle_release_seconds_override": (
                    _parse_idle_release_seconds(
                        row["new_gpu_idle_release_seconds_override"]
                    )
                ),
            }
        )
    return result


class ContentSafetyViolation(RuntimeError):
    def __init__(self, message: str, *, score: float = 0.0, threshold: float = 0.0, label: str = ""):
        super().__init__(message)
        self.score = float(score or 0.0)
        self.threshold = float(threshold or 0.0)
        self.label = str(label or "")


class ContentSafetyInferenceError(RuntimeError):
    """Inference failure carrying safe partial evidence for the audit trail."""

    def __init__(self, message: str, *, details: dict[str, Any]):
        super().__init__(message)
        self.details = details


@dataclass(slots=True)
class ContentSafetyResult:
    enabled: bool
    status: str
    score: float = 0.0
    threshold: float = 0.0
    label: str = ""
    sampled_frames: int = 0
    duration_sec: float = 0.0
    model_name: str = ""
    device: str = ""
    details: dict[str, Any] | None = None
    error: str = ""


class ContentSafetyService:
    """Video/image NSFW guard using same-frame independent confirmation."""

    IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

    def __init__(self) -> None:
        init_local_db()
        self._lock = threading.RLock()
        self._inference_lock = threading.RLock()
        self._model = None
        self._transform = None
        self._torch = None
        self._device = ""
        self._id2label: dict[int, str] = {}
        self._confirmation_model = None
        self._confirmation_processor = None
        self._confirmation_torch = None
        self._confirmation_device = ""
        self._confirmation_id2label: dict[int, str] = {}
        self._runtime_generation = 0
        self._last_inference_finished_monotonic = 0.0
        self._release_timer: threading.Timer | None = None
        self._active_runtime_device_policy = ""

    @property
    def enabled(self) -> bool:
        return bool(get_content_safety_runtime_state()["enabled"])

    @property
    def threshold(self) -> float:
        """Threshold of the final confirmation stage exposed to callers."""

        return self.confirmation_threshold

    @property
    def screening_threshold(self) -> float:
        """High-recall Freepik threshold used only to select review frames."""

        return self._validated_probability_threshold(
            settings.CONTENT_SAFETY_THRESHOLD,
            name="CONTENT_SAFETY_THRESHOLD",
        )

    @property
    def model_name(self) -> str:
        return str(settings.CONTENT_SAFETY_MODEL or PRIMARY_CONTENT_SAFETY_MODEL.model_id)

    @property
    def model_revision(self) -> str:
        return str(settings.CONTENT_SAFETY_MODEL_REVISION or PRIMARY_CONTENT_SAFETY_MODEL.revision).strip()

    @property
    def confirmation_model_name(self) -> str:
        return str(
            settings.CONTENT_SAFETY_CONFIRMATION_MODEL
            or CONFIRMATION_CONTENT_SAFETY_MODEL.model_id
        )

    @property
    def confirmation_revision(self) -> str:
        return str(
            settings.CONTENT_SAFETY_CONFIRMATION_REVISION
            or CONFIRMATION_CONTENT_SAFETY_MODEL.revision
        ).strip()

    @property
    def confirmation_threshold(self) -> float:
        return self._validated_probability_threshold(
            settings.CONTENT_SAFETY_CONFIRMATION_THRESHOLD,
            name="CONTENT_SAFETY_CONFIRMATION_THRESHOLD",
        )

    @staticmethod
    def _validated_probability_threshold(value: Any, *, name: str) -> float:
        try:
            threshold = float(value)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"{name} must be a finite probability") from exc
        if not math.isfinite(threshold) or threshold < 0.0 or threshold > 1.0:
            raise RuntimeError(f"{name} must be a finite probability between 0 and 1")
        return threshold

    def config(self) -> dict[str, Any]:
        runtime_policy = get_content_safety_runtime_policy()
        effective_device = str(runtime_policy["effective_device"])
        return {
            "enabled": self.enabled,
            "model": self.model_name,
            "revision": self.model_revision,
            "device": effective_device,
            # Keep the legacy field on its original screening semantics.
            "threshold": self.screening_threshold,
            "screening_threshold": self.screening_threshold,
            "final_threshold": self.confirmation_threshold,
            "decision_policy": "dual_confirm_v1",
            "confirmation": {
                "model": self.confirmation_model_name,
                "revision": self.confirmation_revision,
                "device": effective_device,
                "threshold": self.confirmation_threshold,
            },
            "frames": {
                "short": int(settings.CONTENT_SAFETY_SHORT_FRAMES),
                "medium": int(settings.CONTENT_SAFETY_MEDIUM_FRAMES),
                "long": int(settings.CONTENT_SAFETY_LONG_FRAMES),
            },
        }

    def resident_devices(self) -> list[str]:
        """Return this process's distinct current model residency devices."""

        with self._lock:
            return sorted(
                {
                    device
                    for device in (
                        self._device if self._model is not None else "",
                        (
                            self._confirmation_device
                            if self._confirmation_model is not None
                            else ""
                        ),
                    )
                    if device
                }
            )

    def _begin_inference(self) -> None:
        """Invalidate an old idle callback before touching either model."""

        with self._lock:
            self._runtime_generation = int(getattr(self, "_runtime_generation", 0)) + 1
            timer = getattr(self, "_release_timer", None)
            self._release_timer = None
            if timer is not None:
                timer.cancel()

    def _finish_inference(self) -> None:
        with self._lock:
            self._last_inference_finished_monotonic = time.monotonic()
            self._runtime_generation = int(getattr(self, "_runtime_generation", 0)) + 1
            generation = self._runtime_generation
            timer = getattr(self, "_release_timer", None)
            self._release_timer = None
            if timer is not None:
                timer.cancel()
            self._arm_runtime_timer_locked(generation=generation)

    def _has_cuda_resident_model_locked(self) -> bool:
        return (
            self._model is not None and str(self._device).startswith("cuda")
        ) or (
            self._confirmation_model is not None
            and str(self._confirmation_device).startswith("cuda")
        )

    def _arm_runtime_timer_locked(
        self,
        *,
        generation: int,
        delay_seconds: float | None = None,
    ) -> None:
        if not self._has_cuda_resident_model_locked():
            return
        policy = get_content_safety_runtime_policy()
        ttl = float(policy["gpu_idle_release_seconds"])
        if delay_seconds is None:
            # TTL=0 means "keep GPU residency".  We still poll so a switch to
            # CPU or disabling detection propagates to every worker process.
            delay_seconds = (
                CONTENT_SAFETY_RUNTIME_POLICY_POLL_SECONDS
                if ttl <= 0
                else min(CONTENT_SAFETY_RUNTIME_POLICY_POLL_SECONDS, ttl)
            )
        timer = threading.Timer(
            max(float(delay_seconds), 0.0),
            self._runtime_timer_fired,
            args=(generation,),
        )
        timer.daemon = True
        self._release_timer = timer
        timer.start()

    def _runtime_timer_fired(self, generation: int) -> None:
        """Poll shared policy and release only if this is the newest timer.

        Lock ordering is deliberately inference_lock -> lock everywhere that
        can move a model.  A callback can therefore never migrate weights
        while a forward pass is running.  The generation check prevents a
        cancelled old timer from acting after a newer scan has started.
        """

        with self._inference_lock:
            with self._lock:
                if generation != int(getattr(self, "_runtime_generation", 0)):
                    return
                self._release_timer = None
                if not self._has_cuda_resident_model_locked():
                    return
                policy = get_content_safety_runtime_policy()
                enabled = bool(get_content_safety_runtime_state()["enabled"])
                now = time.monotonic()
                idle_for = max(
                    0.0,
                    now - float(getattr(self, "_last_inference_finished_monotonic", now)),
                )
                ttl = float(policy["gpu_idle_release_seconds"])
                must_release = (
                    not enabled
                    or policy["effective_device"] == "cpu"
                    or (ttl > 0 and idle_for >= ttl)
                )
                if must_release:
                    self._move_models_to_cpu_locked()
                    self._runtime_generation = int(
                        getattr(self, "_runtime_generation", 0)
                    ) + 1
                    return
                remaining = (
                    CONTENT_SAFETY_RUNTIME_POLICY_POLL_SECONDS
                    if ttl <= 0
                    else max(0.0, ttl - idle_for)
                )
                self._arm_runtime_timer_locked(
                    generation=generation,
                    delay_seconds=min(
                        CONTENT_SAFETY_RUNTIME_POLICY_POLL_SECONDS,
                        remaining,
                    ),
                )

    def _empty_cuda_cache_locked(self, torch_modules: list[Any]) -> None:
        gc.collect()
        seen: set[int] = set()
        for torch_module in torch_modules:
            if torch_module is None or id(torch_module) in seen:
                continue
            seen.add(id(torch_module))
            try:
                cuda = getattr(torch_module, "cuda", None)
                if cuda is not None and cuda.is_available():
                    cuda.empty_cache()
                    ipc_collect = getattr(cuda, "ipc_collect", None)
                    if callable(ipc_collect):
                        ipc_collect()
            except Exception:
                # Releasing model ownership is the important operation. Cache
                # housekeeping must not crash a worker during a timer callback.
                continue

    def _move_models_to_cpu_locked(self) -> bool:
        moved = False
        torch_modules: list[Any] = []
        if self._model is not None and str(self._device).startswith("cuda"):
            self._model.to("cpu")
            self._device = "cpu"
            torch_modules.append(self._torch)
            moved = True
        if (
            self._confirmation_model is not None
            and str(self._confirmation_device).startswith("cuda")
        ):
            self._confirmation_model.to("cpu")
            self._confirmation_device = "cpu"
            torch_modules.append(self._confirmation_torch)
            moved = True
        if moved:
            self._empty_cuda_cache_locked(torch_modules)
        return moved

    def request_gpu_release(self, *, delay_seconds: float = 0.0) -> None:
        """Safely request that this process relinquish content-safety VRAM."""

        with self._inference_lock:
            with self._lock:
                self._runtime_generation = int(getattr(self, "_runtime_generation", 0)) + 1
                generation = self._runtime_generation
                timer = getattr(self, "_release_timer", None)
                self._release_timer = None
                if timer is not None:
                    timer.cancel()
                if not self._has_cuda_resident_model_locked():
                    return
                if delay_seconds <= 0:
                    self._move_models_to_cpu_locked()
                    self._runtime_generation = int(
                        getattr(self, "_runtime_generation", 0)
                    ) + 1
                    return
                self._arm_runtime_timer_locked(
                    generation=generation,
                    delay_seconds=delay_seconds,
                )

    def notify_runtime_policy_changed(self) -> None:
        """Apply a local policy write now; other processes see it via polling."""

        policy = get_content_safety_runtime_policy()
        enabled = bool(get_content_safety_runtime_state()["enabled"])
        if not enabled or policy["effective_device"] == "cpu":
            self.request_gpu_release(delay_seconds=0.0)
            return
        with self._inference_lock:
            with self._lock:
                if not self._has_cuda_resident_model_locked():
                    return
                self._runtime_generation = int(getattr(self, "_runtime_generation", 0)) + 1
                generation = self._runtime_generation
                timer = getattr(self, "_release_timer", None)
                self._release_timer = None
                if timer is not None:
                    timer.cancel()
                if float(getattr(self, "_last_inference_finished_monotonic", 0.0)) <= 0:
                    self._last_inference_finished_monotonic = time.monotonic()
                self._arm_runtime_timer_locked(generation=generation)

    def assert_video_allowed(
        self,
        video_path: str | Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str = "",
        display_name: str = "",
    ) -> ContentSafetyResult:
        if not self.enabled:
            return ContentSafetyResult(enabled=False, status="skipped", threshold=self.threshold)

        label = display_name or Path(video_path).name
        task_log("内容安全检测", f"正在检测素材安全：{label}", level="user")
        result = self.scan_video(
            video_path,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
        )
        if result.status == "blocked":
            task_log(
                "内容安全检测",
                "内容安全检测未通过，请更换素材后重试。",
                level="user",
                fields={
                    "score": result.score,
                    "threshold": result.threshold,
                    "label": result.label,
                },
            )
            raise ContentSafetyViolation(
                "内容安全检测未通过，请更换素材后重试。",
                score=result.score,
                threshold=result.threshold,
                label=result.label,
            )
        if result.status == "error":
            raise RuntimeError(result.error or "内容安全检测失败，请稍后重试。")
        task_log(
            "内容安全检测",
            "内容安全检测通过",
            level="user",
            fields={
                "score": result.score,
                "threshold": result.threshold,
                "label": result.label,
                "sampled_frames": result.sampled_frames,
            },
        )
        return result

    def assert_image_allowed(
        self,
        image_path: str | Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str = "",
        display_name: str = "",
    ) -> ContentSafetyResult:
        if not self.enabled:
            return ContentSafetyResult(enabled=False, status="skipped", threshold=self.threshold)

        label = display_name or Path(image_path).name
        task_log("内容安全检测", f"正在检测图片安全：{label}", level="user")
        result = self.scan_image(
            image_path,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
        )
        if result.status == "blocked":
            task_log(
                "内容安全检测",
                "内容安全检测未通过，请更换素材后重试。",
                level="user",
                fields={
                    "score": result.score,
                    "threshold": result.threshold,
                    "label": result.label,
                },
            )
            raise ContentSafetyViolation(
                "内容安全检测未通过，请更换素材后重试。",
                score=result.score,
                threshold=result.threshold,
                label=result.label,
            )
        if result.status == "error":
            raise RuntimeError(result.error or "内容安全检测失败，请稍后重试。")
        task_log(
            "内容安全检测",
            "内容安全检测通过",
            level="user",
            fields={
                "score": result.score,
                "threshold": result.threshold,
                "label": result.label,
                "sampled_frames": result.sampled_frames,
            },
        )
        return result

    def assert_media_allowed(
        self,
        media_path: str | Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str = "",
        display_name: str = "",
    ) -> ContentSafetyResult:
        path = Path(media_path)
        if path.suffix.lower() in self.IMAGE_SUFFIXES:
            return self.assert_image_allowed(
                path,
                user_id=user_id,
                source_type=source_type,
                source_id=source_id,
                display_name=display_name,
            )
        return self.assert_video_allowed(
            path,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            display_name=display_name,
        )

    def scan_video(
        self,
        video_path: str | Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str = "",
    ) -> ContentSafetyResult:
        path = Path(video_path)
        start = time.perf_counter()
        metadata: dict[str, Any] = {}
        try:
            frames, metadata = self._sample_video_frames(path)
            if not frames:
                raise RuntimeError("无法读取视频帧，内容安全检测无法完成。")
            result = self._predict_images(frames)
            duration_sec = time.perf_counter() - start
            status = str(result["status"])
            scan_result = ContentSafetyResult(
                enabled=True,
                status=status,
                score=float(result["score"]),
                threshold=float(result["threshold"]),
                label=str(result["label"]),
                sampled_frames=len(frames),
                duration_sec=duration_sec,
                model_name=str(result["model_name"]),
                device=str(result["device"]),
                details={**metadata, **result},
            )
            self._record_scan(path, user_id=user_id, source_type=source_type, source_id=source_id, result=scan_result)
            return scan_result
        except Exception as exc:
            duration_sec = time.perf_counter() - start
            scan_result = self._error_scan_result(exc, duration_sec=duration_sec)
            if scan_result.details is not None:
                scan_result.details = {**metadata, **scan_result.details}
            self._record_scan(path, user_id=user_id, source_type=source_type, source_id=source_id, result=scan_result)
            return scan_result

    def scan_image(
        self,
        image_path: str | Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str = "",
    ) -> ContentSafetyResult:
        path = Path(image_path)
        start = time.perf_counter()
        image_metadata: dict[str, Any] = {}
        try:
            with Image.open(path) as image:
                rgb_image = image.convert("RGB")
                width, height = rgb_image.size
                image_metadata = {"width": width, "height": height}
                result = self._predict_images([rgb_image])
            duration_sec = time.perf_counter() - start
            status = str(result["status"])
            scan_result = ContentSafetyResult(
                enabled=True,
                status=status,
                score=float(result["score"]),
                threshold=float(result["threshold"]),
                label=str(result["label"]),
                sampled_frames=1,
                duration_sec=duration_sec,
                model_name=str(result["model_name"]),
                device=str(result["device"]),
                details={**image_metadata, **result},
            )
            self._record_scan(
                path,
                user_id=user_id,
                source_type=source_type,
                source_id=source_id,
                result=scan_result,
                media_type="image",
            )
            return scan_result
        except Exception as exc:
            duration_sec = time.perf_counter() - start
            scan_result = self._error_scan_result(exc, duration_sec=duration_sec)
            if scan_result.details is not None:
                scan_result.details = {**image_metadata, **scan_result.details}
            self._record_scan(
                path,
                user_id=user_id,
                source_type=source_type,
                source_id=source_id,
                result=scan_result,
                media_type="image",
            )
            return scan_result

    def _error_scan_result(self, exc: Exception, *, duration_sec: float) -> ContentSafetyResult:
        details = exc.details if isinstance(exc, ContentSafetyInferenceError) else None
        safe_details = details if isinstance(details, dict) else None
        if safe_details is not None and "threshold" in safe_details:
            error_threshold = float(safe_details["threshold"])
        else:
            try:
                error_threshold = self.threshold
            except RuntimeError:
                error_threshold = 1.0
        return ContentSafetyResult(
            enabled=True,
            status="error",
            score=float((safe_details or {}).get("score") or 0.0),
            threshold=error_threshold,
            label=str((safe_details or {}).get("label") or ""),
            sampled_frames=len((safe_details or {}).get("frames") or []),
            duration_sec=duration_sec,
            model_name=str((safe_details or {}).get("model_name") or self.model_name),
            device=str((safe_details or {}).get("device") or getattr(self, "_device", "")),
            details=safe_details,
            error=str(exc),
        )

    def _ensure_model(self) -> None:
        with self._inference_lock:
            with self._lock:
                requested_device = self._requested_runtime_device_policy()
                loaded = (
                    self._model is not None
                    and self._transform is not None
                    and self._torch is not None
                )
                if loaded:
                    device = self._resolve_torch_device(
                        self._torch,
                        requested_device,
                        stage_name="内容安全检测",
                    )
                    current_kind = (
                        "cuda" if str(self._device).startswith("cuda") else "cpu"
                    )
                    if current_kind != device:
                        self._model.to(device)
                        self._device = device
                        if current_kind == "cuda" and device == "cpu":
                            self._empty_cuda_cache_locked([self._torch])
                    return

                try:
                    import timm
                    import torch
                    from safetensors.torch import load_file
                except Exception as exc:  # pragma: no cover - depends on runtime image
                    raise RuntimeError(f"内容安全检测依赖不可用: {exc}") from exc

                device = self._resolve_torch_device(
                    torch,
                    requested_device,
                    stage_name="内容安全检测",
                )
                try:
                    snapshot_dir = self._hf_model_snapshot_dir()
                    model_config = json.loads(
                        (snapshot_dir / "config.json").read_text(encoding="utf-8")
                    )
                    architecture = str(
                        model_config.get("architecture") or "eva02_base_patch14_448"
                    )
                    num_classes = int(
                        model_config.get("num_classes")
                        or len(model_config.get("label_names") or [])
                        or 4
                    )
                    model = timm.create_model(
                        architecture,
                        pretrained=False,
                        num_classes=num_classes,
                    )
                    state = load_file(str(snapshot_dir / "model.safetensors"))
                    missing, unexpected = model.load_state_dict(state, strict=False)
                    if missing or unexpected:
                        raise RuntimeError(
                            "模型权重不匹配 "
                            f"missing={missing[:5]} unexpected={unexpected[:5]}"
                        )
                    model.to(device)
                    model.eval()
                    transform = self._build_timm_transform(timm, model_config)
                except Exception as exc:  # pragma: no cover - depends on model cache/network
                    raise RuntimeError(f"内容安全检测模型加载失败: {exc}") from exc

                self._torch = torch
                self._transform = transform
                self._model = model
                self._device = device
                label_names = model_config.get("label_names") or []
                self._id2label = {
                    index: str(label) for index, label in enumerate(label_names)
                }

    def _ensure_confirmation_model(self) -> None:
        with self._inference_lock:
            with self._lock:
                requested_device = self._requested_runtime_device_policy()
                loaded = (
                    self._confirmation_model is not None
                    and self._confirmation_processor is not None
                    and self._confirmation_torch is not None
                )
                if loaded:
                    device = self._resolve_torch_device(
                        self._confirmation_torch,
                        requested_device,
                        stage_name="内容安全复核",
                    )
                    current_kind = (
                        "cuda"
                        if str(self._confirmation_device).startswith("cuda")
                        else "cpu"
                    )
                    if current_kind != device:
                        self._confirmation_model.to(device)
                        self._confirmation_device = device
                        if current_kind == "cuda" and device == "cpu":
                            self._empty_cuda_cache_locked([self._confirmation_torch])
                    return

                try:
                    snapshot_dir = self._hf_model_snapshot_dir_for(
                        self.confirmation_model_name,
                        revision=self.confirmation_revision,
                    )
                    for filename in CONFIRMATION_CONTENT_SAFETY_MODEL.required_files:
                        if not (snapshot_dir / filename).is_file():
                            raise RuntimeError(f"模型缓存不完整: {snapshot_dir / filename}")
                except (OSError, RuntimeError) as exc:
                    raise RuntimeError(f"内容安全复核模型加载失败: {exc}") from exc

                try:
                    import torch
                    from transformers import (
                        AutoImageProcessor,
                        AutoModelForImageClassification,
                    )
                except Exception as exc:  # pragma: no cover - depends on runtime image
                    raise RuntimeError(f"内容安全复核依赖不可用: {exc}") from exc

                device = self._resolve_torch_device(
                    torch,
                    requested_device,
                    stage_name="内容安全复核",
                )
                try:
                    processor = AutoImageProcessor.from_pretrained(
                        str(snapshot_dir),
                        local_files_only=True,
                        use_fast=False,
                    )
                    model = AutoModelForImageClassification.from_pretrained(
                        str(snapshot_dir),
                        local_files_only=True,
                        use_safetensors=True,
                    )
                    model.to(device)
                    model.eval()
                    raw_id2label = getattr(model.config, "id2label", {}) or {}
                    id2label = {
                        int(index): str(label)
                        for index, label in raw_id2label.items()
                    }
                    normalized_labels = {
                        label.strip().lower() for label in id2label.values()
                    }
                    if not normalized_labels.intersection(
                        {"nsfw", "unsafe", "explicit", "porn", "pornography"}
                    ):
                        raise RuntimeError(
                            f"复核模型缺少 NSFW 标签: {sorted(normalized_labels)}"
                        )
                except Exception as exc:  # pragma: no cover - depends on model cache/runtime
                    raise RuntimeError(f"内容安全复核模型加载失败: {exc}") from exc

                self._confirmation_torch = torch
                self._confirmation_processor = processor
                self._confirmation_model = model
                self._confirmation_device = device
                self._confirmation_id2label = id2label

    @staticmethod
    def _resolve_torch_device(torch_module: Any, requested_device: str, *, stage_name: str) -> str:
        if requested_device in {"cuda", "gpu"}:
            # The runtime policy is shared by API/CPU/IO/GPU containers.  A
            # GPU policy therefore means "use CUDA in CUDA-capable workers",
            # while non-GPU processes must keep serving scans on CPU instead
            # of failing simply because they read the same database override.
            return "cuda" if torch_module.cuda.is_available() else "cpu"
        if requested_device == "cpu":
            return "cpu"
        return "cuda" if torch_module.cuda.is_available() else "cpu"

    def _requested_runtime_device_policy(self) -> str:
        active_policy = str(
            getattr(self, "_active_runtime_device_policy", "") or ""
        ).strip()
        if active_policy:
            return active_policy
        return str(get_content_safety_runtime_policy()["effective_device"])

    def _runtime_policy_uses_cuda_in_this_process(self, requested_device: str) -> bool:
        if requested_device == "cpu":
            return False
        torch_module = self._torch or self._confirmation_torch
        if torch_module is None:
            try:
                import torch as torch_module
            except Exception:
                return False
        try:
            return bool(torch_module.cuda.is_available())
        except Exception:
            return False

    @staticmethod
    def _build_timm_transform(timm_module: Any, model_config: dict[str, Any]) -> Any:
        config = model_config.get("pretrained_cfg") or {}
        input_size = tuple(config.get("input_size") or (3, 448, 448))
        mean = tuple(config.get("mean") or (0.48145466, 0.4578275, 0.40821073))
        std = tuple(config.get("std") or (0.26862954, 0.26130258, 0.27577711))
        kwargs: dict[str, Any] = {
            "input_size": input_size,
            "mean": mean,
            "std": std,
            "interpolation": config.get("interpolation") or "bicubic",
            "crop_pct": float(config.get("crop_pct") or 1.0),
            "is_training": False,
        }
        crop_mode = config.get("crop_mode")
        if crop_mode:
            kwargs["crop_mode"] = crop_mode
        return timm_module.data.create_transform(**kwargs)

    def _hf_model_snapshot_dir(self) -> Path:
        return self._hf_model_snapshot_dir_for(self.model_name, revision=self.model_revision)

    def _hf_model_snapshot_dir_for(self, model_name: str, *, revision: str = "") -> Path:
        cache_dir = self._hf_cache_model_dir_for(model_name)
        if not cache_dir or not cache_dir.exists():
            raise RuntimeError(f"模型缓存不存在: {model_name}")
        pinned_revision = str(revision or "").strip()
        refs_main = cache_dir / "refs" / "main"
        if pinned_revision:
            snapshot_dir = cache_dir / "snapshots" / pinned_revision
        elif refs_main.exists():
            resolved_revision = refs_main.read_text(encoding="utf-8").strip()
            snapshot_dir = cache_dir / "snapshots" / resolved_revision
        else:
            snapshots = sorted((cache_dir / "snapshots").glob("*"))
            snapshot_dir = snapshots[-1] if snapshots else cache_dir
        if not snapshot_dir.exists():
            raise RuntimeError(f"固定模型版本缓存不存在: {model_name}@{pinned_revision or 'main'}")
        return snapshot_dir

    def _hf_cache_model_dir(self) -> Path | None:
        return self._hf_cache_model_dir_for(self.model_name)

    @staticmethod
    def _hf_cache_model_dir_for(model_name: str) -> Path | None:
        if "/" not in model_name:
            return None
        return hub_model_dir(resolve_hf_home() / "hub", model_name)

    def _sample_video_frames(self, video_path: Path) -> tuple[list[Any], dict[str, Any]]:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError("无法打开视频文件进行内容安全检测。")
        try:
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            duration = frame_count / fps if fps > 0 and frame_count > 0 else 0.0
            sample_count = self._sample_count_for_duration(duration)
            if frame_count > 1:
                positions = [
                    min(frame_count - 1, max(0, int(round((frame_count - 1) * (i + 0.5) / sample_count))))
                    for i in range(sample_count)
                ]
            else:
                positions = [0]

            frames: list[Any] = []
            used_positions: list[int] = []
            for position in positions:
                cap.set(cv2.CAP_PROP_POS_FRAMES, position)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                frames.append(rgb)
                used_positions.append(position)
            return frames, {
                "frame_count": frame_count,
                "fps": fps,
                "duration": duration,
                "sample_positions": used_positions,
            }
        finally:
            cap.release()

    def _sample_count_for_duration(self, duration: float) -> int:
        if duration <= float(settings.CONTENT_SAFETY_SHORT_MAX_SECONDS):
            return int(settings.CONTENT_SAFETY_SHORT_FRAMES)
        if duration <= float(settings.CONTENT_SAFETY_MEDIUM_MAX_SECONDS):
            return int(settings.CONTENT_SAFETY_MEDIUM_FRAMES)
        return int(settings.CONTENT_SAFETY_LONG_FRAMES)

    def _predict_images(self, frames: list[Any]) -> dict[str, Any]:
        if not frames:
            raise RuntimeError("content safety received no frames")
        requested_device = str(get_content_safety_runtime_policy()["effective_device"])
        slot_context = (
            gpu_task("other")
            if self._runtime_policy_uses_cuda_in_this_process(requested_device)
            else nullcontext()
        )
        # Pin one policy value for the complete dual-stage scan.  This prevents
        # an admin change between the slot decision and model loading from
        # moving weights onto CUDA outside the shared GPU slot.
        with slot_context:
            inference_lock = getattr(self, "_inference_lock", None)
            if inference_lock is None:
                self._active_runtime_device_policy = requested_device
                try:
                    return self._predict_images_unlocked(frames)
                finally:
                    self._active_runtime_device_policy = ""
            with inference_lock:
                self._active_runtime_device_policy = requested_device
                self._begin_inference()
                try:
                    return self._predict_images_unlocked(frames)
                finally:
                    self._active_runtime_device_policy = ""
                    self._finish_inference()

    def _predict_images_unlocked(self, frames: list[Any]) -> dict[str, Any]:
        primary = self._predict_primary_images(frames)
        primary_frames = self._validated_frame_results(
            primary.get("frames"),
            expected_indexes=set(range(len(frames))),
            stage_name="primary",
        )
        primary_winner = max(primary_frames, key=lambda item: float(item["score"]))
        primary_score = float(primary_winner["score"])
        primary_label = str(primary_winner.get("label") or "")
        candidate_indexes = [
            int(item["frame_index"])
            for item in primary_frames
            if float(item["score"]) >= self.screening_threshold
        ]
        merged_frames = [
            {
                **item,
                "primary_candidate": int(item["frame_index"]) in candidate_indexes,
                "confirmation_score": None,
                "confirmation_label": "",
                "confirmation_scores": {},
                "confirmed": False,
            }
            for item in primary_frames
        ]
        primary_summary = {
            "model_name": self.model_name,
            "revision": self.model_revision,
            "device": str(getattr(self, "_device", "") or settings.CONTENT_SAFETY_DEVICE or "auto"),
            "threshold": self.screening_threshold,
            "score": primary_score,
            "label": primary_label,
            "score_formula": str(primary.get("score_formula") or "medium + high"),
            "candidate_frames": candidate_indexes,
        }

        if not candidate_indexes:
            return {
                "status": "passed",
                "blocked": False,
                "score": primary_score,
                "threshold": self.screening_threshold,
                "score_stage": "screening",
                "screening_threshold": self.screening_threshold,
                "final_threshold": self.confirmation_threshold,
                "label": primary_label,
                "model_name": self.model_name,
                "device": primary_summary["device"],
                "frames": merged_frames,
                "score_formula": primary_summary["score_formula"],
                "decision_policy": "dual_confirm_v1",
                "decision_reason": "screening_below_threshold",
                "primary": primary_summary,
                "confirmation": None,
            }

        try:
            confirmation = self._predict_confirmation_candidates(frames, candidate_indexes)
            confirmation_frames = self._validated_frame_results(
                confirmation.get("frames"),
                expected_indexes=set(candidate_indexes),
                stage_name="confirmation candidate",
                require_nsfw_label=True,
            )
        except Exception as exc:
            error_details = {
                "status": "error",
                "blocked": False,
                "score": primary_score,
                "threshold": self.screening_threshold,
                "score_stage": "screening",
                "screening_threshold": self.screening_threshold,
                "final_threshold": self.confirmation_threshold,
                "label": primary_label,
                "model_name": self.model_name,
                "device": primary_summary["device"],
                "frames": merged_frames,
                "score_formula": primary_summary["score_formula"],
                "decision_policy": "dual_confirm_v1",
                "decision_reason": "confirmation_error",
                "failed_stage": "confirmation",
                "primary": primary_summary,
                "confirmation": None,
            }
            raise ContentSafetyInferenceError(
                f"内容安全复核失败: {exc}",
                details=error_details,
            ) from exc
        confirmation_by_index = {int(item["frame_index"]): item for item in confirmation_frames}
        confirmed_indexes: list[int] = []
        for item in merged_frames:
            frame_index = int(item["frame_index"])
            if frame_index not in confirmation_by_index:
                continue
            reviewed = confirmation_by_index[frame_index]
            confirmation_score = float(reviewed["score"])
            item["confirmation_score"] = confirmation_score
            item["confirmation_label"] = str(reviewed.get("label") or "")
            item["confirmation_scores"] = dict(reviewed.get("scores") or {})
            item["confirmed"] = confirmation_score >= self.confirmation_threshold
            if item["confirmed"]:
                confirmed_indexes.append(frame_index)

        confirmation_winner = max(confirmation_frames, key=lambda item: float(item["score"]))
        confirmation_score = float(confirmation_winner["score"])
        confirmation_label = str(confirmation_winner.get("label") or "")
        confirmation_model_name = str(confirmation.get("model_name") or self.confirmation_model_name)
        confirmation_revision = str(confirmation.get("revision") or self.confirmation_revision)
        confirmation_device = str(
            confirmation.get("device")
            or getattr(self, "_confirmation_device", "")
            or get_content_safety_runtime_policy()["effective_device"]
            or "cpu"
        )
        confirmation_summary = {
            "model_name": confirmation_model_name,
            "revision": confirmation_revision,
            "device": confirmation_device,
            "threshold": self.confirmation_threshold,
            "score": confirmation_score,
            "label": confirmation_label,
            "candidate_frames": candidate_indexes,
            "confirmed_frames": confirmed_indexes,
            "reviewed_frames": len(confirmation_frames),
            "duration_sec": float(confirmation.get("duration_sec") or 0.0),
            "frames": confirmation_frames,
        }
        blocked = bool(confirmed_indexes)
        return {
            "status": "blocked" if blocked else "passed",
            "blocked": blocked,
            "score": confirmation_score,
            "threshold": self.confirmation_threshold,
            "score_stage": "confirmation",
            "screening_threshold": self.screening_threshold,
            "final_threshold": self.confirmation_threshold,
            "label": confirmation_label,
            "model_name": confirmation_model_name,
            "device": confirmation_device,
            "frames": merged_frames,
            "score_formula": "confirmation nsfw probability",
            "decision_policy": "dual_confirm_v1",
            "decision_reason": "confirmed_unsafe" if blocked else "confirmation_passed",
            "primary": primary_summary,
            "confirmation": confirmation_summary,
        }

    @staticmethod
    def _validated_frame_results(
        raw_frames: Any,
        *,
        expected_indexes: set[int],
        stage_name: str,
        require_nsfw_label: bool = False,
    ) -> list[dict[str, Any]]:
        if not isinstance(raw_frames, list) or not raw_frames:
            raise RuntimeError(f"{stage_name} frame results are missing")
        validated: list[dict[str, Any]] = []
        seen_indexes: set[int] = set()
        for raw in raw_frames:
            if not isinstance(raw, dict):
                raise RuntimeError(f"{stage_name} frame result is invalid")
            try:
                frame_index = int(raw["frame_index"])
                score = float(raw["score"])
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError(f"{stage_name} frame index or score is invalid") from exc
            if frame_index in seen_indexes:
                raise RuntimeError(f"{stage_name} contains duplicate frame index {frame_index}")
            if not math.isfinite(score):
                raise RuntimeError(f"{stage_name} score must be finite")
            scores = raw.get("scores")
            if not isinstance(scores, dict) or not scores:
                raise RuntimeError(f"{stage_name} label scores are missing")
            normalized_scores: dict[str, float] = {}
            for label, value in scores.items():
                normalized_value = float(value)
                if not math.isfinite(normalized_value):
                    raise RuntimeError(f"{stage_name} label score must be finite")
                normalized_scores[str(label).strip().lower()] = normalized_value
            if require_nsfw_label and "nsfw" not in normalized_scores:
                raise RuntimeError(f"{stage_name} result is missing the nsfw label")
            if require_nsfw_label:
                # The class probability is the canonical decision source. The
                # redundant adapter-level score must never override it.
                score = normalized_scores["nsfw"]
                normalized_label = max(
                    normalized_scores.items(),
                    key=lambda item: (item[1], item[0] == "nsfw"),
                )[0]
            else:
                normalized_label = str(raw.get("label") or "")
            seen_indexes.add(frame_index)
            validated.append(
                {
                    **raw,
                    "frame_index": frame_index,
                    "score": score,
                    "label": normalized_label,
                    "scores": normalized_scores,
                }
            )
        if seen_indexes != expected_indexes:
            raise RuntimeError(
                f"{stage_name} frame mapping mismatch: expected={sorted(expected_indexes)} actual={sorted(seen_indexes)}"
            )
        return validated

    def _predict_primary_images(self, frames: list[Any]) -> dict[str, Any]:
        self._ensure_model()
        assert self._torch is not None
        assert self._transform is not None
        assert self._model is not None

        batch_size = int(settings.CONTENT_SAFETY_BATCH_SIZE)
        frame_results: list[dict[str, Any]] = []
        max_score = 0.0
        max_label = ""
        with self._torch.inference_mode():
            for start in range(0, len(frames), batch_size):
                batch = frames[start : start + batch_size]
                tensors = []
                for frame in batch:
                    if isinstance(frame, Image.Image):
                        image = frame.convert("RGB")
                    else:
                        image = Image.fromarray(frame).convert("RGB")
                    tensors.append(self._transform(image))
                pixel_values = self._torch.stack(tensors, dim=0).to(self._device)
                outputs = self._model(pixel_values)
                logits = outputs.logits if hasattr(outputs, "logits") else outputs
                probs = self._torch.softmax(logits, dim=-1).detach().cpu().tolist()
                for offset, row in enumerate(probs):
                    score, label, scores = self._extract_score(row)
                    frame_result = {
                        "frame_index": start + offset,
                        "score": score,
                        "label": label,
                        "scores": scores,
                    }
                    frame_results.append(frame_result)
                    if score > max_score:
                        max_score = score
                        max_label = label
        return {
            "score": max_score,
            "label": max_label,
            "frames": frame_results,
            "score_formula": "medium + high",
        }

    def _predict_confirmation_candidates(
        self,
        frames: list[Any],
        candidate_indexes: list[int],
    ) -> dict[str, Any]:
        if not candidate_indexes or len(candidate_indexes) != len(set(candidate_indexes)):
            raise RuntimeError("confirmation candidate indexes are empty or duplicated")
        if any(index < 0 or index >= len(frames) for index in candidate_indexes):
            raise RuntimeError("confirmation candidate frame index is out of range")
        self._ensure_confirmation_model()
        assert self._confirmation_torch is not None
        assert self._confirmation_processor is not None
        assert self._confirmation_model is not None

        started = time.perf_counter()
        batch_size = int(settings.CONTENT_SAFETY_CONFIRMATION_BATCH_SIZE)
        frame_results: list[dict[str, Any]] = []
        candidate_frames = [frames[index] for index in candidate_indexes]
        with self._confirmation_torch.inference_mode():
            for start in range(0, len(candidate_frames), batch_size):
                batch = candidate_frames[start : start + batch_size]
                images = [
                    frame.convert("RGB") if isinstance(frame, Image.Image) else Image.fromarray(frame).convert("RGB")
                    for frame in batch
                ]
                inputs = self._confirmation_processor(images=images, return_tensors="pt")
                pixel_values = inputs["pixel_values"].to(self._confirmation_device)
                outputs = self._confirmation_model(pixel_values=pixel_values)
                logits = outputs.logits if hasattr(outputs, "logits") else outputs
                probabilities = self._confirmation_torch.softmax(logits, dim=-1).detach().cpu().tolist()
                if len(probabilities) != len(batch):
                    raise RuntimeError("confirmation output count does not match candidate frames")
                for offset, row in enumerate(probabilities):
                    score, label, scores = self._extract_confirmation_score(row)
                    frame_results.append(
                        {
                            "frame_index": candidate_indexes[start + offset],
                            "score": score,
                            "label": label,
                            "scores": scores,
                        }
                    )
        if not frame_results:
            raise RuntimeError("confirmation returned no frame results")
        winner = max(frame_results, key=lambda item: float(item["score"]))
        return {
            "score": float(winner["score"]),
            "label": str(winner["label"]),
            "frames": frame_results,
            "model_name": self.confirmation_model_name,
            "revision": self.confirmation_revision,
            "device": self._confirmation_device,
            "threshold": self.confirmation_threshold,
            "duration_sec": time.perf_counter() - started,
        }

    def _extract_score(self, probabilities: list[float]) -> tuple[float, str, dict[str, float]]:
        if not probabilities or any(not math.isfinite(float(probability)) for probability in probabilities):
            raise RuntimeError("primary model returned a non-finite probability")
        scores: dict[str, float] = {}
        for index, prob in enumerate(probabilities):
            label = self._id2label.get(index, str(index)).strip()
            normalized = label.lower().strip()
            scores[normalized] = float(prob)

        medium = self._score_by_label(scores, {"medium", "m"})
        high = self._score_by_label(scores, {"high", "h"})
        score = medium + high

        if score <= 0.0:
            unsafe_labels = {"nsfw", "unsafe", "explicit", "porn", "pornography", "hentai", "sexy"}
            score = sum(value for label, value in scores.items() if label in unsafe_labels)
        label = max(scores.items(), key=lambda item: item[1])[0] if scores else ""
        return float(score), label, scores

    def _extract_confirmation_score(
        self,
        probabilities: list[float],
    ) -> tuple[float, str, dict[str, float]]:
        if not probabilities or any(not math.isfinite(float(probability)) for probability in probabilities):
            raise RuntimeError("confirmation model returned a non-finite probability")
        scores: dict[str, float] = {}
        for index, probability in enumerate(probabilities):
            label = self._confirmation_id2label.get(index, str(index)).strip().lower()
            scores[label] = float(probability)
        if "nsfw" not in scores:
            raise RuntimeError(f"confirmation model output is missing the nsfw label: {sorted(scores)}")
        label = max(scores.items(), key=lambda item: (item[1], item[0] == "nsfw"))[0]
        return float(scores["nsfw"]), label, scores

    @staticmethod
    def _score_by_label(scores: dict[str, float], labels: set[str]) -> float:
        value = 0.0
        for label, score in scores.items():
            tokens = label.replace("_", " ").replace("-", " ").split()
            if label in labels or any(token in labels for token in tokens):
                value += score
        return value

    def _record_scan(
        self,
        file_path: Path,
        *,
        user_id: str,
        source_type: str,
        source_id: str,
        result: ContentSafetyResult,
        media_type: str = "video",
    ) -> None:
        try:
            details_json = json.dumps(result.details or {}, ensure_ascii=False)
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO content_safety_scans (
                        id, user_id, source_type, source_id, media_type, file_path,
                        status, model_name, device, threshold, score, label,
                        sampled_frames, duration_sec, details_json, error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        normalize_user_id(user_id),
                        str(source_type or ""),
                        str(source_id or ""),
                        str(media_type or "video"),
                        str(file_path),
                        result.status,
                        result.model_name or self.model_name,
                        result.device or self._device,
                        float(result.threshold or self.threshold),
                        float(result.score or 0.0),
                        result.label or "",
                        int(result.sampled_frames or 0),
                        float(result.duration_sec or 0.0),
                        details_json,
                        result.error or "",
                        datetime.now().isoformat(),
                    ),
                )
        except Exception:
            # Content safety decisions should not fail while merely writing audit metadata.
            pass


_content_safety_service: ContentSafetyService | None = None
_content_safety_service_lock = threading.Lock()


def get_content_safety_service() -> ContentSafetyService:
    global _content_safety_service
    if _content_safety_service is None:
        with _content_safety_service_lock:
            if _content_safety_service is None:
                _content_safety_service = ContentSafetyService()
    return _content_safety_service
