"""Chained queue orchestration for unattended batch video production.

Every expensive/business operation remains a normal registered task on its
existing queue.  This service only persists state, assembles frozen payloads,
submits the next task, and reconciles terminal/timeout conditions.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from app.api.task_manager import (
    WorkflowGpuTaskQuotaExceeded,
    get_workflow_gpu_pending_limit,
)
from app.api.task_registry import get_registered_task
from app.core.local_db import get_connection
from app.core.user_context import normalize_user_id
from app.core.workflow_write_context import workflow_write_context
from app.services.cover_text_layout import MAX_COVER_TEXT_LAYER_LENGTH
from app.services.sensitive_consent_guard import sensitive_consent_required_for_user
from app.services.workflow_repository import (
    PHASE_COPY_PERSIST,
    PHASE_COPY_UPDATE,
    PHASE_FORBIDDEN_CHECK,
    PHASE_STEP_TASK,
    PHASE_SUBTITLE_GENERATE,
    PHASE_SUBTITLE_KEYWORDS,
    PHASE_SUBTITLE_RENDER,
    PHASE_TITLE_GENERATE,
    MAX_ACTIVE_ITEMS_PER_USER,
    WorkflowQuotaExceededError,
    WorkflowConflictError,
    WorkflowRepository,
)
from app.services.workflow_snapshot_service import (
    build_snapshot,
    build_step1_payload,
    flatten_cover_style,
    get_step_config,
    should_skip_step,
)


MAX_FORBIDDEN_AUTO_REWRITES = 2
DEFAULT_HARD_TIMEOUT_SECONDS = 300
TTS_V2_HARD_TIMEOUT_SECONDS = 600
SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS = 1200
SUBTITLE_RENDER_HARD_TIMEOUT_ENV = "WORKFLOW_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS"
MIN_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS = 900
DISPATCH_RESERVATION_TIMEOUT_SECONDS = 30
MAX_DISPATCH_SUBMIT_ATTEMPTS = 3
_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX = "internal:forbidden-auto-rewrite:"
_GPU_SLOT_TRACKED_TASK_TYPES = frozenset(
    {
        "tts_v2_library_clone",
        "tts_v3_library_clone",
        "metahuman_generate",
        "subtitle_generate",
    }
)

logger = logging.getLogger(__name__)

_STEP_KEYS = {
    1: "step1_copywriting",
    2: "step2_tts",
    3: "step3_metahuman",
    4: "step4_smart_edit",
    5: "step5_subtitle",
    6: "step6_bgm",
    7: "step7_cover",
}
_INITIAL_PHASE = {
    1: PHASE_FORBIDDEN_CHECK,
    2: PHASE_STEP_TASK,
    3: PHASE_STEP_TASK,
    4: PHASE_STEP_TASK,
    5: PHASE_SUBTITLE_GENERATE,
    6: PHASE_STEP_TASK,
    7: PHASE_STEP_TASK,
}


class WorkflowOrchestratorError(RuntimeError):
    """User-facing orchestration error."""


class WorkflowQuotaError(WorkflowOrchestratorError):
    """Raised when a workflow quota is exceeded."""


class WorkflowForbiddenAutoRewriteError(WorkflowOrchestratorError):
    """The compliance checker reported a hit without a usable safe rewrite."""


class WorkflowPreflightError(WorkflowOrchestratorError):
    def __init__(self, result: dict[str, Any]):
        self.result = result
        super().__init__("批量制作预检未通过")


@dataclass(frozen=True)
class _TaskSpec:
    handler_name: str
    task_type: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    pass_task_id: bool
    step_key: str
    message: str
    hard_timeout_seconds: int | None = None


class WorkflowOrchestrator:
    def __init__(self, repository: WorkflowRepository, task_manager: Any, project_service: Any):
        self.repository = repository
        self.task_manager = task_manager
        self.project_service = project_service
        self._history_maintenance_lock = threading.Lock()
        self._history_maintenance_after = 0.0
        self._reconcile_after_user_rank, self._reconcile_after_user_id = (
            self.repository.get_reconcile_cursor()
        )

    # -- Public run lifecycle ------------------------------------------

    def preflight(
        self,
        user_id: str,
        source_project_name: str,
        client_request_id: str = "",
    ) -> dict[str, Any]:
        resolved_user_id = normalize_user_id(user_id)
        resolved_request_id = str(client_request_id or "").strip()
        if resolved_request_id and self.repository.get_run_by_client_request_id(
            resolved_user_id,
            resolved_request_id,
            include_items=False,
        ) is not None:
            return {
                "ok": True,
                "valid": True,
                "errors": [],
                "warnings": [],
                "idempotent_replay": True,
            }
        _source_state, _final_copy, snapshot = self._prepare_source_project(
            resolved_user_id,
            source_project_name,
        )
        return self._check_snapshot_preflight(resolved_user_id, snapshot)

    def create_run(
        self,
        user_id: str,
        *,
        source_project_name: str,
        client_request_id: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        resolved_user_id = normalize_user_id(user_id)
        resolved_request_id = str(client_request_id or "").strip()
        if resolved_request_id:
            existing = self.repository.get_run_by_client_request_id(
                resolved_user_id,
                resolved_request_id,
                include_items=True,
            )
            if existing is not None:
                return self._enrich_run(existing)
        source_state, final_copy, snapshot = self._prepare_source_project(
            resolved_user_id,
            source_project_name,
        )
        preflight = self._check_snapshot_preflight(resolved_user_id, snapshot)
        if not bool(preflight.get("ok")):
            raise WorkflowPreflightError(preflight)

        source_name = str(source_state.get("project_name") or source_project_name).strip()
        project_name = self._allocate_clone_project_name(source_name)
        try:
            run = self.repository.create_run(
                resolved_user_id,
                preset_snapshot=snapshot,
                name=str(name or source_name).strip(),
                preset_name=source_name,
                client_request_id=resolved_request_id,
                items=[{"project_name": project_name, "copy_text": final_copy}],
                max_active_items=MAX_ACTIVE_ITEMS_PER_USER,
            )
        except WorkflowQuotaExceededError as exc:
            raise WorkflowQuotaError(
                f"每个用户最多同时运行 {MAX_ACTIVE_ITEMS_PER_USER} 条后台任务"
            ) from exc
        except WorkflowConflictError as exc:
            raise WorkflowOrchestratorError("批量项目命名冲突，请重新提交") from exc

        initialized: list[dict[str, Any]] = []
        for item in run["items"]:
            try:
                initialized.append(self._initialize_item_project(run, item))
            except Exception as exc:
                latest = self.repository.get_item(resolved_user_id, item["item_id"])
                if (
                    latest is not None
                    and latest["status"] in {"pending", "running"}
                    and self._same_item_generation(item, latest)
                ):
                    latest = self._fail_item(latest, f"初始化项目失败: {exc}") or latest
                if latest is not None:
                    initialized.append(latest)

        for item in initialized:
            if item["status"] == "pending":
                try:
                    self._dispatch_pending_item(
                        resolved_user_id,
                        item["item_id"],
                        fail_on_submit_error=True,
                    )
                except Exception as exc:
                    # The run and all of its items are already durable. One
                    # item's project-state prewrite/queue submission must not
                    # turn successful run creation into an HTTP 500.
                    logger.exception(
                        "workflow initial dispatch failed: run=%s item=%s",
                        run["run_id"],
                        item["item_id"],
                    )
                    latest = self.repository.get_item(resolved_user_id, item["item_id"])
                    if latest is not None and latest["status"] in {"pending", "running"}:
                        self._fail_item(
                            latest,
                            f"Initial workflow dispatch failed: {exc}",
                            failure_code="INITIAL_DISPATCH_FAILED",
                        )
        self._sync_run_status(resolved_user_id, run["run_id"])
        return self.get_run(resolved_user_id, run["run_id"])

    def get_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(user_id, run_id, include_items=True)
        if run is None:
            raise LookupError("批量任务不存在")
        return self._enrich_run(run)

    def get_item_execution_log(
        self,
        user_id: str,
        run_id: str,
        item_id: str,
    ) -> dict[str, Any]:
        run = self.repository.get_run(user_id, run_id, include_items=False)
        if run is None:
            raise LookupError("批量任务不存在")
        item = self.repository.get_item(user_id, item_id)
        if item is None or str(item.get("run_id") or "") != str(run_id or ""):
            raise LookupError("批量条目不存在")
        recovery_status = self.repository.get_hard_timeout_recovery_task_status(
            user_id,
            item_id,
        )
        all_tasks = self.repository.list_item_execution_tasks(user_id, item_id)
        tasks = [task for task in all_tasks if not bool(task.get("internal"))]
        for task in tasks:
            task.pop("internal", None)
        latest_item = self.repository.get_item(user_id, item_id)
        if latest_item is None or str(latest_item.get("run_id") or "") != str(run_id or ""):
            raise LookupError("批量条目不存在")
        return {
            "item_id": latest_item["item_id"],
            "run_id": latest_item["run_id"],
            "project_name": latest_item["project_name"],
            "status": latest_item["status"],
            "current_step": latest_item["current_step"],
            "current_phase": latest_item["current_phase"],
            "error_summary": latest_item["error_summary"],
            "recovery_pending": recovery_status is not None,
            "excluded_internal_tasks": len(all_tasks) - len(tasks),
            "tasks": tasks,
        }

    def list_runs(self, user_id: str) -> list[dict[str, Any]]:
        return self._enrich_runs(self.repository.list_runs(user_id, include_items=True))

    def query_runs(
        self,
        user_id: str,
        *,
        group: str = "all",
        query: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Enrich the complete filtered set before stable task-center ordering."""

        self._maybe_maintain_history()
        group = str(group or "all").strip().lower()
        try:
            resolved_page = int(page)
            resolved_page_size = int(page_size)
        except (TypeError, ValueError) as exc:
            raise ValueError("page and page_size must be integers") from exc
        if resolved_page < 1:
            raise ValueError("page must be positive")
        if resolved_page_size < 1 or resolved_page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        first = self.repository.query_runs(
            user_id,
            group=group,
            query=query,
            page=1 if group == "active" else page,
            page_size=100 if group == "active" else page_size,
            include_items=True,
        )
        enriched = self._enrich_runs(first["runs"])
        total = int(first["total"])
        if group == "active":
            # Admission caps active items at 20, so this is the one bounded
            # group where true queue state can be enriched before pagination.
            enriched.sort(key=self._task_center_sort_key)
            offset = (resolved_page - 1) * resolved_page_size
            page_runs = enriched[offset : offset + resolved_page_size]
        else:
            # Terminal/history groups must stay SQL-paged.  Enriching every
            # retained record on each 2.5s poll would reintroduce the old leak.
            offset = (resolved_page - 1) * resolved_page_size
            page_runs = enriched
        return {
            "runs": page_runs,
            "total": total,
            "page": resolved_page,
            "page_size": resolved_page_size,
            "has_more": offset + len(page_runs) < total,
            "counts": first["counts"],
        }

    def pause_item(
        self,
        user_id: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        paused = self.repository.request_item_pause(
            user_id,
            item_id,
            expected_version=item["version"],
        )
        if paused is None:
            raise WorkflowOrchestratorError("任务状态已变化，只有待执行或执行中的任务可以暂停")
        self._sync_run_status(user_id, paused["run_id"])
        return self._enrich_item(paused)

    def resume_item(
        self,
        user_id: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        was_paused = item["status"] == "paused"
        resumed = self.repository.resume_paused_item(
            user_id,
            item_id,
            expected_version=item["version"],
        )
        if resumed is None:
            raise WorkflowOrchestratorError("任务状态已变化，当前没有可撤销的暂停请求")
        if was_paused:
            self._reactivate_run(user_id, resumed["run_id"])
            self._advance_skips_and_dispatch(user_id, item_id)
        self._sync_run_status(user_id, resumed["run_id"])
        return self._enrich_item(self._require_item(user_id, item_id))

    def archive_run(
        self,
        user_id: str,
        run_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        current = self.repository.get_run(user_id, run_id, include_items=False)
        if current is None:
            raise LookupError("任务记录不存在")
        if expected_version is not None and current["version"] != expected_version:
            raise WorkflowOrchestratorError("任务状态已变化，请刷新后重试")
        try:
            archived = self.repository.archive_run(
                user_id,
                run_id,
                expected_version=current["version"],
            )
        except WorkflowConflictError as exc:
            raise WorkflowOrchestratorError(str(exc)) from exc
        if archived is None:
            raise WorkflowOrchestratorError("任务状态已变化，请刷新后重试")
        run = self.repository.get_run(user_id, run_id, include_items=True)
        return self._enrich_run(run) if run is not None else archived

    def delete_run_record(
        self,
        user_id: str,
        run_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        current = self.repository.get_run(user_id, run_id, include_items=False)
        if current is None:
            raise LookupError("任务记录不存在")
        if expected_version is not None and current["version"] != expected_version:
            raise WorkflowOrchestratorError("任务状态已变化，请刷新后重试")
        try:
            deleted = self.repository.soft_delete_run(
                user_id,
                run_id,
                expected_version=current["version"],
            )
        except WorkflowConflictError as exc:
            raise WorkflowOrchestratorError(str(exc)) from exc
        if deleted is None:
            raise WorkflowOrchestratorError("任务状态已变化，请刷新后重试")
        return {"run_id": run_id, "deleted": True, "deleted_at": deleted["deleted_at"]}

    def cancel_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(user_id, run_id, include_items=False)
        if run is None:
            raise LookupError("批量任务不存在")
        for _ in range(12):
            if run["status"] in {"completed", "cancelled"}:
                break
            updated = self.repository.compare_and_set_run_status(
                user_id,
                run_id,
                expected_version=run["version"],
                expected_statuses=("active", "paused", "failed"),
                status="cancelled",
                cancel_requested=True,
                cancel_reason="user_cancelled_run",
            )
            if updated is not None:
                run = updated
                break
            run = self.repository.get_run(user_id, run_id, include_items=False)
            if run is None:
                raise LookupError("批量任务不存在")
        else:
            raise WorkflowOrchestratorError("批量任务状态持续变化，请稍后重试取消")

        run = self.repository.get_run(user_id, run_id, include_items=True)
        if run is None:
            raise LookupError("批量任务不存在")

        for item in run.get("items") or []:
            for _ in range(12):
                latest = self.repository.get_item(user_id, item["item_id"])
                if latest is None or latest["status"] in {"completed", "cancelled"}:
                    break
                latest = self._recover_dispatch_binding(latest) or latest
                stopped = self.repository.request_item_cancel(
                    user_id,
                    latest["item_id"],
                    expected_version=latest["version"],
                    reason="user_cancelled_run",
                    wait_for_bound_task=self._bound_task_is_active(latest),
                )
                if stopped is None:
                    # A task hook/watchdog may have won the item CAS. Read the
                    # new version and retry instead of silently leaving an item
                    # outside the already-durable cancelled run.
                    continue
                self._cancel_pending_task(stopped)
                if stopped["status"] == "cancelled":
                    self._finalize_terminal_item(stopped)
                break
            else:
                # The cancelled run is durable and the reconciler will finish
                # this item after contention settles. Keep the API idempotent
                # while making sustained contention visible to operators.
                logger.warning(
                    "workflow run cancellation item CAS kept changing: run=%s item=%s",
                    run_id,
                    item["item_id"],
                )
        return self.get_run(user_id, run_id)

    def cancel_item(
        self,
        user_id: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        item = self._recover_dispatch_binding(item) or item
        stopped = self.repository.request_item_cancel(
            user_id,
            item_id,
            expected_version=item["version"],
            reason="user_cancelled_item",
            wait_for_bound_task=self._bound_task_is_active(item),
        )
        if stopped is None:
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")
        self._cancel_pending_task(stopped)
        latest = self._require_item(user_id, item_id)
        if latest["status"] == "cancelled":
            self._finalize_terminal_item(latest)
        else:
            self._sync_run_status(user_id, latest["run_id"])
        return latest

    def takeover_item(
        self,
        user_id: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        item = self._recover_dispatch_binding(item) or item
        stopped = self.repository.request_item_takeover(
            user_id,
            item_id,
            expected_version=item["version"],
            wait_for_bound_task=self._bound_task_is_active(item),
        )
        if stopped is None:
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")
        self._cancel_pending_task(stopped)
        latest = self._require_item(user_id, item_id)
        if latest["status"] == "cancelled":
            self._finalize_terminal_item(latest)
        else:
            self._sync_run_status(user_id, latest["run_id"])
        return latest

    def retry_item(
        self,
        user_id: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        if item["status"] != "failed":
            raise WorkflowOrchestratorError("只有失败条目可以从断点重试")
        if item.get("retry_blocked"):
            raise WorkflowOrchestratorError("该条目因内容安全违规终止，不能自动重试")
        if item.get("cancel_requested") or item.get("takeover_requested"):
            raise WorkflowOrchestratorError(
                "该条目已取消或申请人工接管，不能自动重试"
            )
        recovery_status = self.repository.get_hard_timeout_recovery_task_status(
            user_id,
            item_id,
        )
        if recovery_status == "completed":
            source_task_id = str(item.get("current_task_id") or "")
            result = self.advance_from_task(
                workflow_item_id=item_id,
                source_task_id=source_task_id,
                source_task_status="completed",
            )
            latest = self._require_item(user_id, item_id)
            # A concurrent hook may have consumed the same success first. In
            # either case, never fall through and replace the completed task.
            if result.get("advanced") or latest["status"] != "failed":
                return latest
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")
        if recovery_status in {"pending", "queued", "running"}:
            raise WorkflowOrchestratorError(
                "原任务仍在运行，需要等待其结束后再重试"
            )
        if self._bound_task_is_active(item):
            raise WorkflowOrchestratorError("原任务仍在运行，需等待其结束后再重试")
        phase = str(item.get("failed_phase") or item.get("current_phase") or _INITIAL_PHASE[item["current_step"]])
        try:
            retried = self.repository.retry_failed_item_with_quota(
                user_id,
                item_id,
                expected_version=item["version"],
                current_phase=phase,
                max_active_items=MAX_ACTIVE_ITEMS_PER_USER,
            )
        except WorkflowQuotaExceededError as exc:
            raise WorkflowQuotaError(
                f"每个用户最多同时运行 {MAX_ACTIVE_ITEMS_PER_USER} 条后台任务"
            ) from exc
        if retried is None:
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")
        # A copy-persist failure can happen before the project row exists.
        # Let the durable initializer create and lock it; all later phases
        # must re-acquire the existing project's batch lock before dispatch.
        needs_existing_project_lock = not (
            retried["current_step"] == 1
            and retried["current_phase"] == PHASE_COPY_PERSIST
        )
        if needs_existing_project_lock and not self._set_project_status(retried, "batch_running"):
            self._fail_item(retried, "项目重新锁定失败", failure_code="PROJECT_LOCK_FAILED")
            raise WorkflowOrchestratorError("项目重新锁定失败")
        self._advance_skips_and_dispatch(user_id, item_id)
        return self._require_item(user_id, item_id)

    def retry_paused_copy(
        self,
        user_id: str,
        item_id: str,
        copy_text: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        item = self._require_item(user_id, item_id)
        self._assert_action_version(item, expected_version)
        if item["status"] != "paused" or item["current_step"] != 1:
            raise WorkflowOrchestratorError("只有违禁词暂停条目可以修改文案后重试")
        final_copy = str(copy_text or "").strip()
        if not final_copy:
            raise WorkflowOrchestratorError("文案不能为空")
        lease_id = f"internal:copy-update:{uuid.uuid4().hex}"
        staged = self.repository.compare_and_set_item(
            user_id,
            item_id,
            expected_version=item["version"],
            expected_statuses=("paused",),
            status="running",
            copy_text=final_copy,
            generated_title="",
            current_phase=PHASE_COPY_UPDATE,
            current_task_id=lease_id,
            task_bound_at=_now_iso(),
            attempt=0,
            forbidden_rewrite_count=0,
            error_summary="",
            failed_step=None,
            failed_phase="",
            retry_blocked=False,
            failure_code="",
            cancel_requested=False,
            cancel_reason="",
        )
        if staged is None:
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")
        completed = self._complete_copy_update(staged)
        if completed["status"] == "pending":
            self._reactivate_run(user_id, completed["run_id"])
            self._dispatch_pending_item(user_id, item_id)
        return self._require_item(user_id, item_id)

    # -- Terminal advance ----------------------------------------------

    def advance_from_task(
        self,
        *,
        workflow_item_id: str,
        source_task_id: str,
        source_task_status: str = "",
    ) -> dict[str, Any]:
        item = self._find_item_system(workflow_item_id)
        if item is None:
            return {"advanced": False, "reason": "item_missing"}
        user_id = item["user_id"]
        task = self.task_manager.get(source_task_id)
        terminal_status = self._task_status(task) or str(source_task_status or "").strip().lower()
        if item["status"] == "failed":
            recovered = self._recover_late_hard_timeout_completion(
                item,
                source_task_id=source_task_id,
                terminal_status=terminal_status,
            )
            if recovered is not None:
                item = recovered
        # This is the required zombie/cancel guard: only the currently bound,
        # still-running item may consume a terminal event.
        if item["status"] != "running":
            return {"advanced": False, "reason": f"item_{item['status']}"}
        if str(item.get("current_task_id") or "") != str(source_task_id or ""):
            return {"advanced": False, "reason": "stale_task"}

        if terminal_status not in {"completed", "failed", "cancelled"}:
            return {"advanced": False, "reason": "source_not_terminal"}

        if item.get("cancel_requested") or item.get("takeover_requested"):
            closed = self.repository.compare_and_set_item(
                user_id,
                item["item_id"],
                expected_version=item["version"],
                expected_statuses=("running",),
                status="cancelled",
                current_phase="takeover" if item.get("takeover_requested") else "cancelled",
                current_task_id="",
                task_bound_at="",
            )
            if closed is not None:
                self._finalize_terminal_item(closed)
            return {"advanced": bool(closed), "reason": "stop_requested"}

        if terminal_status != "completed":
            error = str(getattr(task, "error", "") or "任务执行失败")
            if item["current_step"] == 5 and item["current_phase"] == PHASE_SUBTITLE_KEYWORDS:
                try:
                    next_item = self._continue_after_keyword_failure(item, error)
                except Exception as exc:
                    failed = self._fail_item(item, f"Keyword degradation persistence failed: {exc}")
                    return {"advanced": False, "failed": bool(failed), "error": str(exc)}
                if next_item is None:
                    return {"advanced": False, "reason": "state_conflict"}
                next_item = self._honor_pause_requested(next_item)
                if next_item["status"] == "paused":
                    self._sync_run_status(user_id, next_item["run_id"])
                    return {
                        "advanced": True,
                        "degraded": True,
                        "paused": True,
                        "reason": "pause_requested",
                        "item": next_item,
                    }
                self._advance_skips_and_dispatch(user_id, next_item["item_id"])
                self._sync_run_status(user_id, next_item["run_id"])
                return {
                    "advanced": True,
                    "degraded": True,
                    "reason": "subtitle_keywords_failed",
                    "item": self._require_item(user_id, next_item["item_id"]),
                }
            failure_code = self._task_failure_code(task, error)
            retry_blocked = failure_code == "CONTENT_SAFETY_VIOLATION"
            summary = (
                f"内容安全违规（终态，不可重试）：{error}"
                if retry_blocked
                else error
            )
            failed = self._fail_item(
                item,
                summary,
                retry_blocked=retry_blocked,
                failure_code=failure_code,
            )
            return {"advanced": False, "failed": bool(failed), "error": error}

        result = getattr(task, "result", None)
        try:
            next_item = self._consume_completed_phase(item, result if isinstance(result, dict) else {})
        except WorkflowForbiddenAutoRewriteError as exc:
            failed, stopped = self._handle_phase_error(
                item,
                str(exc),
                failure_code="FORBIDDEN_AUTO_REWRITE_INVALID",
            )
            if stopped:
                return {"advanced": True, "reason": "stop_requested"}
            if failed is None:
                return {"advanced": False, "reason": "state_conflict"}
            return {"advanced": False, "failed": bool(failed), "error": str(exc)}
        except Exception as exc:
            failed, stopped = self._handle_phase_error(item, str(exc))
            if stopped:
                return {"advanced": True, "reason": "stop_requested"}
            if failed is None:
                return {"advanced": False, "reason": "state_conflict"}
            return {"advanced": False, "failed": bool(failed), "error": str(exc)}
        if next_item is None:
            return {"advanced": False, "reason": "state_conflict"}
        next_item = self._honor_pause_requested(next_item)
        if next_item["status"] == "completed":
            self._finalize_terminal_item(next_item)
            return {"advanced": True, "completed": True}
        if next_item["status"] == "cancelled":
            self._finalize_terminal_item(next_item)
            return {"advanced": True, "reason": "stop_requested"}
        if next_item["status"] == "paused":
            self._sync_run_status(user_id, next_item["run_id"])
            return {"advanced": True, "paused": True}

        self._advance_skips_and_dispatch(user_id, next_item["item_id"])
        self._sync_run_status(user_id, next_item["run_id"])
        return {"advanced": True, "item": self._require_item(user_id, next_item["item_id"])}

    def _consume_completed_phase(self, item: dict[str, Any], result: dict[str, Any]) -> dict[str, Any] | None:
        user_id = item["user_id"]
        phase = item["current_phase"]
        if phase == PHASE_FORBIDDEN_CHECK:
            if "is_clean" not in result:
                raise WorkflowOrchestratorError("违禁词任务返回结果不完整")
            revised_text = str(result.get("revised_text") or "").strip()
            response_requires_recheck = bool(
                revised_text and revised_text != str(item.get("copy_text") or "").strip()
            )
            if not bool(result.get("is_clean")) or response_requires_recheck:
                return self._stage_forbidden_auto_rewrite(
                    item,
                    result,
                )
            self._update_project_step(
                item,
                "step1_copywriting",
                {
                    "completed": False,
                    "status": "draft",
                    "last_checked_final_copy_text": item["copy_text"],
                    "workflow_forbidden_result": result,
                },
            )
            return self._transition_pending(item, step=1, phase=PHASE_TITLE_GENERATE)

        if phase == PHASE_TITLE_GENERATE:
            title = str(result.get("title") or "").strip()
            if not title:
                raise WorkflowOrchestratorError("标题生成任务未返回有效标题")
            if len(title) > MAX_COVER_TEXT_LAYER_LENGTH:
                raise WorkflowOrchestratorError(
                    f"生成标题不能超过 {MAX_COVER_TEXT_LAYER_LENGTH} 个字符"
                )
            topics = result.get("topics") if isinstance(result.get("topics"), list) else []
            self._update_project_step(
                item,
                "step1_copywriting",
                {
                    "completed": True,
                    "status": "completed",
                    "final_copy_source": "custom",
                    "final_copy_text": item["copy_text"],
                    "generated_title": title,
                    "generated_topics": [str(value) for value in topics],
                    "title_source_text": item["copy_text"],
                    "title_task_id": "",
                    "last_checked_final_copy_text": item["copy_text"],
                    "workflow_run_id": item["run_id"],
                    "workflow_item_id": item["item_id"],
                    "workflow_version": item["version"] + 1,
                },
            )
            return self.repository.compare_and_set_item(
                user_id,
                item["item_id"],
                expected_version=item["version"],
                expected_statuses=("running",),
                status="pending",
                generated_title=title,
                current_step=2,
                current_phase=PHASE_STEP_TASK,
                current_task_id="",
                task_bound_at="",
                error_summary="",
                attempt=0,
            )

        if item["current_step"] == 5 and phase == PHASE_SUBTITLE_GENERATE:
            style = get_step_config(self._run_snapshot(item), 5).get("style") or {}
            next_phase = PHASE_SUBTITLE_KEYWORDS if bool((style if isinstance(style, dict) else {}).get("keyword_enable")) else PHASE_SUBTITLE_RENDER
            return self._transition_pending(item, step=5, phase=next_phase)
        if item["current_step"] == 5 and phase == PHASE_SUBTITLE_KEYWORDS:
            return self._transition_pending(item, step=5, phase=PHASE_SUBTITLE_RENDER)
        if item["current_step"] == 5 and phase == PHASE_SUBTITLE_RENDER:
            return self._transition_pending(item, step=6, phase=PHASE_STEP_TASK)
        if item["current_step"] >= 7:
            return self.repository.compare_and_set_item(
                user_id,
                item["item_id"],
                expected_version=item["version"],
                expected_statuses=("running",),
                status="completed",
                current_phase="completed",
                current_task_id="",
                task_bound_at="",
                error_summary="",
            )
        return self._transition_pending(
            item,
            step=item["current_step"] + 1,
            phase=_INITIAL_PHASE[item["current_step"] + 1],
        )

    def _stage_forbidden_auto_rewrite(
        self,
        item: dict[str, Any],
        result: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Lease, persist and re-check one automatic compliance rewrite."""

        source_text = str(item.get("copy_text") or "").strip()
        revised_text = str(result.get("revised_text") or "").strip()
        if not revised_text:
            raise WorkflowForbiddenAutoRewriteError(
                "违禁词检测已命中，但未返回可自动采用的合规文案"
            )
        if revised_text == source_text:
            raise WorkflowForbiddenAutoRewriteError(
                "违禁词检测已命中，但自动修订后的文案没有变化"
            )

        rewrite_count = int(item.get("forbidden_rewrite_count") or 0)
        if rewrite_count >= MAX_FORBIDDEN_AUTO_REWRITES:
            raise WorkflowForbiddenAutoRewriteError(
                f"文案经过 {MAX_FORBIDDEN_AUTO_REWRITES} 轮自动合规修订后仍未通过检测"
            )

        source_task_id = str(item.get("current_task_id") or "").strip()
        if not source_task_id:
            raise WorkflowForbiddenAutoRewriteError("违禁词检测任务缺少可追溯的任务编号")
        lease_id = f"{_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}{source_task_id}"
        staged = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("running",),
            status="running",
            copy_text=revised_text,
            generated_title="",
            current_step=1,
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id=lease_id,
            task_bound_at=_now_iso(),
            error_summary="",
            attempt=0,
            forbidden_rewrite_count=rewrite_count + 1,
        )
        if staged is None:
            return None
        return self._complete_forbidden_auto_rewrite(staged, result)

    def _complete_forbidden_auto_rewrite(
        self,
        item: dict[str, Any],
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        lease_id = str(item.get("current_task_id") or "")
        if not (
            item["status"] == "running"
            and item["current_phase"] == PHASE_FORBIDDEN_CHECK
            and lease_id.startswith(_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX)
        ):
            return item
        if item.get("cancel_requested") or item.get("takeover_requested"):
            return self._close_stop_requested(item)

        source_task_id = lease_id.removeprefix(_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX)
        project = self.project_service.get_project(item["project_name"], item["user_id"])
        step1 = (project.get("steps") or {}).get(_STEP_KEYS[1]) or {}
        history = [
            dict(value)
            for value in (step1.get("workflow_forbidden_auto_history") or [])
            if isinstance(value, Mapping)
        ]
        existing_history = next(
            (
                value
                for value in history
                if str(value.get("task_id") or "") == source_task_id
            ),
            None,
        )
        source_text = str(
            (existing_history or {}).get("source_text")
            or step1.get("last_checked_final_copy_text")
            or step1.get("final_copy_text")
            or step1.get("custom_text")
            or step1.get("workflow_forbidden_auto_original_text")
            or ""
        ).strip()
        original_text = str(
            step1.get("workflow_forbidden_auto_original_text") or source_text
        ).strip()
        if existing_history is None:
            history.append(
                {
                    "task_id": source_task_id,
                    "source_text": source_text,
                    "revised_text": item["copy_text"],
                    "replacements": list(result.get("replacements") or [])
                    if isinstance(result.get("replacements"), list)
                    else [],
                }
            )

        owned = self._require_item(item["user_id"], item["item_id"])
        if owned.get("cancel_requested") or owned.get("takeover_requested"):
            return self._close_stop_requested(owned)
        if (
            owned["version"] != item["version"]
            or str(owned.get("current_task_id") or "") != lease_id
        ):
            return owned

        payload = build_step1_payload(
            item["copy_text"],
            workflow_run_id=item["run_id"],
            workflow_item_id=item["item_id"],
            workflow_version=item["version"] + 1,
        )
        payload.update(
            {
                "last_checked_final_copy_text": source_text,
                "workflow_forbidden_result": dict(result),
                "workflow_forbidden_auto_applied": True,
                "workflow_forbidden_auto_original_text": original_text,
                "workflow_forbidden_auto_rewrite_count": item["forbidden_rewrite_count"],
                "workflow_forbidden_auto_history": history,
                "workflow_run_id": item["run_id"],
                "workflow_item_id": item["item_id"],
            }
        )
        try:
            self._update_project_step(item, "step1_copywriting", payload)
        except Exception:
            latest = self._require_item(item["user_id"], item["item_id"])
            if latest.get("cancel_requested") or latest.get("takeover_requested"):
                return self._close_stop_requested(latest)
            if self._same_internal_lease_generation(
                item,
                latest,
                prefix=_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX,
            ):
                return self._complete_forbidden_auto_rewrite(latest, result)
            raise

        latest = self._require_item(item["user_id"], item["item_id"])
        if latest.get("cancel_requested") or latest.get("takeover_requested"):
            return self._close_stop_requested(latest)
        if str(latest.get("current_task_id") or "") != lease_id:
            return latest
        completed = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=latest["version"],
            expected_statuses=("running",),
            status="pending",
            current_step=1,
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="",
            task_bound_at="",
            error_summary="",
            attempt=0,
        )
        return completed or self._require_item(item["user_id"], item["item_id"])

    def _continue_after_keyword_failure(
        self,
        item: dict[str, Any],
        error: str,
    ) -> dict[str, Any] | None:
        """Degrade optional Step5 keyword highlighting without losing render."""

        project = self.project_service.get_project(item["project_name"], item["user_id"])
        step5 = (project.get("steps") or {}).get(_STEP_KEYS[5]) or {}
        style = dict(step5.get("style") or {}) if isinstance(step5.get("style"), dict) else {}
        style["keywords"] = []
        warning = f"Keyword extraction failed; continuing without highlights: {error}"
        self._update_project_step(
            item,
            _STEP_KEYS[5],
            {
                "completed": False,
                "style": style,
                "keywords": [],
                "keyword_task_id": str(item.get("current_task_id") or ""),
                "workflow_keyword_degraded": True,
                "workflow_keyword_error": str(error or "Task failed")[:4000],
                "warning_message": warning[:4000],
                "workflow_run_id": item["run_id"],
                "workflow_item_id": item["item_id"],
                "workflow_phase": item["current_phase"],
            },
        )
        return self._transition_pending(item, step=5, phase=PHASE_SUBTITLE_RENDER)

    # -- Dispatch -------------------------------------------------------

    def _initialize_item_project(self, run: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        user_id = item["user_id"]
        staged = item
        if item["status"] == "pending":
            lease_id = f"internal:copy-persist:{uuid.uuid4().hex}"
            staged = self.repository.compare_and_set_item(
                user_id,
                item["item_id"],
                expected_version=item["version"],
                expected_statuses=("pending",),
                status="running",
                current_step=1,
                current_phase=PHASE_COPY_PERSIST,
                current_task_id=lease_id,
                task_bound_at=_now_iso(),
                attempt=0,
            )
            if staged is None:
                return self._require_item(user_id, item["item_id"])
        if not (
            staged["status"] == "running"
            and staged["current_phase"] == PHASE_COPY_PERSIST
            and str(staged.get("current_task_id") or "").startswith("internal:copy-persist:")
        ):
            return staged

        try:
            self._create_project(staged)
            if not self._set_project_status(staged, "batch_running"):
                raise WorkflowOrchestratorError("项目锁定失败")
            snapshot_steps = run["preset_snapshot"].get("steps") or {}
            if not isinstance(snapshot_steps, Mapping):
                raise WorkflowOrchestratorError("任务快照步骤结构无效")
            for step_key, raw_config in snapshot_steps.items():
                if step_key == "step1_copywriting" or not isinstance(raw_config, Mapping):
                    continue
                self._update_project_step(
                    staged,
                    str(step_key),
                    {
                        **dict(raw_config),
                        "completed": False,
                        "status": "draft",
                        "workflow_run_id": run["run_id"],
                        "workflow_item_id": staged["item_id"],
                        "workflow_version": staged["version"] + 1,
                    },
                )
            payload = {
                **get_step_config(run["preset_snapshot"], 1),
                **build_step1_payload(
                    staged["copy_text"],
                    workflow_run_id=run["run_id"],
                    workflow_item_id=staged["item_id"],
                    workflow_version=staged["version"] + 1,
                ),
            }
            self._update_project_step(
                staged,
                "step1_copywriting",
                payload,
            )
        except Exception as exc:
            latest = self._require_item(user_id, staged["item_id"])
            staged_task_id = str(staged.get("current_task_id") or "")
            latest_owns_internal_lease = bool(
                staged_task_id.startswith("internal:copy-persist:")
                and latest["current_phase"] == PHASE_COPY_PERSIST
                and str(latest.get("current_task_id") or "") == staged_task_id
            )
            if not latest_owns_internal_lease:
                # Another initializer already completed this internal lease
                # and moved the item to a replacement generation.  A stale
                # project write must never fail or cancel that newer task.
                return latest
            if latest.get("cancel_requested") or latest.get("takeover_requested"):
                return self._close_stop_requested(latest)
            if self._same_internal_lease_generation(
                staged,
                latest,
                prefix="internal:copy-persist:",
            ):
                # Pause/resume only changes CAS metadata. Replay the
                # idempotent internal write using the current lease version.
                return self._initialize_item_project(run, latest)
            if self._same_item_generation(staged, latest):
                return self._fail_item(latest, f"初始化项目失败: {exc}") or self._require_item(
                    user_id,
                    staged["item_id"],
                )
            return latest

        latest = self._require_item(user_id, staged["item_id"])
        if latest.get("cancel_requested") or latest.get("takeover_requested"):
            return self._close_stop_requested(latest)
        if str(latest.get("current_task_id") or "") != str(staged.get("current_task_id") or ""):
            return latest
        initialized = self.repository.compare_and_set_item(
            user_id,
            staged["item_id"],
            expected_version=latest["version"],
            expected_statuses=("running",),
            current_step=1,
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="",
            task_bound_at="",
            status="pending",
            attempt=0,
        )
        return initialized or self._require_item(user_id, staged["item_id"])

    def _complete_copy_update(self, item: dict[str, Any]) -> dict[str, Any]:
        if not (
            item["status"] == "running"
            and item["current_phase"] == PHASE_COPY_UPDATE
            and str(item.get("current_task_id") or "").startswith("internal:copy-update:")
        ):
            return item
        try:
            payload = build_step1_payload(
                item["copy_text"],
                workflow_run_id=item["run_id"],
                workflow_item_id=item["item_id"],
                workflow_version=item["version"] + 1,
            )
            self._update_project_step(
                item,
                "step1_copywriting",
                payload,
            )
        except Exception as exc:
            latest = self._require_item(item["user_id"], item["item_id"])
            if latest.get("cancel_requested") or latest.get("takeover_requested"):
                return self._close_stop_requested(latest)
            if self._same_internal_lease_generation(
                item,
                latest,
                prefix="internal:copy-update:",
            ):
                return self._complete_copy_update(latest)
            self.repository.compare_and_set_item(
                item["user_id"],
                item["item_id"],
                expected_version=latest["version"],
                expected_statuses=("running",),
                status="paused",
                current_phase=PHASE_FORBIDDEN_CHECK,
                current_task_id="",
                task_bound_at="",
                error_summary=f"修改文案落库失败: {exc}",
            )
            raise WorkflowOrchestratorError(f"修改文案落库失败: {exc}") from exc

        latest = self._require_item(item["user_id"], item["item_id"])
        if latest.get("cancel_requested") or latest.get("takeover_requested"):
            return self._close_stop_requested(latest)
        if str(latest.get("current_task_id") or "") != str(item.get("current_task_id") or ""):
            return latest
        completed = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=latest["version"],
            expected_statuses=("running",),
            status="pending",
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="",
            task_bound_at="",
            attempt=0,
            error_summary="",
        )
        return completed or self._require_item(item["user_id"], item["item_id"])

    def _close_stop_requested(self, item: dict[str, Any]) -> dict[str, Any]:
        closed = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("running", "paused", "failed"),
            status="cancelled",
            current_phase="takeover" if item.get("takeover_requested") else "cancelled",
            current_task_id="",
            task_bound_at="",
        )
        if closed is None:
            return self._require_item(item["user_id"], item["item_id"])
        self._finalize_terminal_item(closed)
        return closed

    def _honor_pause_requested(self, item: dict[str, Any]) -> dict[str, Any]:
        """Stop only after the just-finished phase has durably moved forward."""

        if (
            item["status"] != "pending"
            or bool(str(item.get("current_task_id") or "").strip())
            or not item.get("pause_requested")
        ):
            return item
        if item.get("cancel_requested") or item.get("takeover_requested"):
            return self._close_stop_requested(item)
        paused = self.repository.pause_requested_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("pending",),
        )
        if paused is not None:
            return paused
        latest = self._require_item(item["user_id"], item["item_id"])
        if latest.get("cancel_requested") or latest.get("takeover_requested"):
            return self._close_stop_requested(latest)
        return latest

    def _advance_skips_and_dispatch(self, user_id: str, item_id: str) -> None:
        while True:
            item = self._require_item(user_id, item_id)
            if item["status"] != "pending":
                return
            if item.get("pause_requested"):
                paused = self._honor_pause_requested(item)
                self._sync_run_status(user_id, paused["run_id"])
                return
            run = self.repository.get_run(user_id, item["run_id"], include_items=False)
            if run is None or run["status"] != "active":
                return
            if item["current_step"] == 1 and item["current_phase"] == PHASE_COPY_PERSIST:
                initialized = self._initialize_item_project(run, item)
                if initialized["status"] != "pending":
                    return
                continue
            step = item["current_step"]
            if not should_skip_step(run["preset_snapshot"], step):
                self._dispatch_pending_item(user_id, item_id)
                return

            skip_updates: dict[str, Any] = {
                "completed": True,
                "status": "completed",
                "workflow_run_id": item["run_id"],
                "workflow_item_id": item["item_id"],
                "workflow_version": item["version"] + 1,
                "workflow_skipped": True,
            }
            if step == 4:
                skip_updates["skip_smart_edit"] = True
            elif step == 5:
                skip_updates["skip_subtitle"] = True
            elif step == 6:
                skip_updates["skip_bgm"] = True
            elif step == 7:
                skip_updates["cover_enabled"] = False
            self._update_project_step(item, _STEP_KEYS[step], skip_updates)

            if step == 7:
                completed = self.repository.compare_and_set_item(
                    user_id,
                    item_id,
                    expected_version=item["version"],
                    expected_statuses=("pending",),
                    status="completed",
                    current_phase="completed",
                    current_task_id="",
                    task_bound_at="",
                )
                if completed is not None:
                    self._finalize_terminal_item(completed)
                return
            next_step = step + 1
            moved = self.repository.compare_and_set_item(
                user_id,
                item_id,
                expected_version=item["version"],
                expected_statuses=("pending",),
                current_step=next_step,
                current_phase=_INITIAL_PHASE[next_step],
                attempt=0,
            )
            if moved is None:
                return

    def _dispatch_pending_item(
        self,
        user_id: str,
        item_id: str,
        *,
        fail_on_submit_error: bool = False,
    ) -> str:
        item = self._require_item(user_id, item_id)
        if item["status"] != "pending":
            return ""
        if item.get("pause_requested"):
            paused = self._honor_pause_requested(item)
            self._sync_run_status(user_id, paused["run_id"])
            return ""
        run = self.repository.get_run(user_id, item["run_id"], include_items=False)
        if run is None or run["status"] != "active":
            return ""
        if self._legal_acceptance_required(user_id):
            self.repository.compare_and_set_run_status(
                user_id,
                run["run_id"],
                expected_version=run["version"],
                expected_statuses=("active",),
                status="paused",
            )
            return ""
        if self._sensitive_consent_required_for_item(item):
            self.repository.compare_and_set_run_status(
                user_id,
                run["run_id"],
                expected_version=run["version"],
                expected_statuses=("active",),
                status="paused",
            )
            return ""

        spec = self._build_task_spec(item, run["preset_snapshot"])
        registered = get_registered_task(spec.handler_name)
        if registered is None:
            self._fail_item(item, f"未注册的流水线任务: {spec.handler_name}")
            return ""
        if (
            registered.queue_name == "gpu"
            and self._pending_workflow_gpu_count(user_id) >= get_workflow_gpu_pending_limit()
        ):
            return ""

        # Pre-allocate the real task id and persist it inside the reservation.
        # This closes the crash window between TaskManager.persist() and the
        # item CAS below: a reconciler can always recover the submitted task
        # from ``dispatch:<planned_task_id>`` without submitting a duplicate.
        planned_task_id = uuid.uuid4().hex[:12]
        reservation_id = f"dispatch:{planned_task_id}"
        reserved = self.repository.compare_and_set_item(
            user_id,
            item_id,
            expected_version=item["version"],
            expected_statuses=("pending",),
            status="running",
            current_task_id=reservation_id,
            task_bound_at=_now_iso(),
        )
        if reserved is None:
            return ""

        # Persist the processing marker before exposing the real queue task.
        # A fast IO worker can otherwise finish and persist the phase result
        # before this method writes "processing", which would overwrite the
        # completed project document with stale state.
        self._write_processing_state(reserved, spec, planned_task_id)

        first_task = (
            reserved["current_step"] == 1
            and reserved["current_phase"] == PHASE_FORBIDDEN_CHECK
            and reserved["attempt"] == 0
            and reserved["forbidden_rewrite_count"] == 0
        )
        context = {
            "user_id": user_id,
            "project_name": reserved["project_name"],
            "step_key": spec.step_key,
            "message": spec.message,
            "workflow_id": reserved["run_id"],
            "workflow_item_id": reserved["item_id"],
            "workflow_dispatch_id": reservation_id,
            "workflow_version": reserved["version"],
            "workflow_step_index": 0 if first_task else reserved["current_step"],
            "workflow_phase": reserved["current_phase"],
            "workflow_continuation": not first_task,
            "priority_class": "workflow_start" if first_task else "workflow_continue",
        }
        if spec.hard_timeout_seconds is not None:
            context["workflow_hard_timeout_seconds"] = int(spec.hard_timeout_seconds)
        try:
            task_id = self.task_manager.submit(
                spec.task_type,
                registered.fn,
                *spec.args,
                task_context=context,
                pass_task_id=spec.pass_task_id,
                task_id_override=planned_task_id,
                **spec.kwargs,
            )
        except WorkflowGpuTaskQuotaExceeded:
            # Capacity is backpressure, not a failed submission attempt.  The
            # atomic TaskManager gate rejected the task before persistence, so
            # release only this reservation and let the reconciler retry once
            # another workflow GPU slot becomes available.
            reset = self.repository.compare_and_set_item(
                user_id,
                item_id,
                expected_version=reserved["version"],
                expected_statuses=("running",),
                status="pending",
                current_task_id="",
                task_bound_at="",
                error_summary="",
            )
            if reset is not None:
                try:
                    self._update_project_step(
                        reset,
                        spec.step_key,
                        {
                            "completed": False,
                            "status": "draft",
                            "task_id": "",
                            "error_message": "",
                            "workflow_run_id": reset["run_id"],
                            "workflow_item_id": reset["item_id"],
                            "workflow_phase": reset["current_phase"],
                            "workflow_version": reset["version"],
                        },
                    )
                except Exception:
                    logger.exception(
                        "workflow GPU capacity rollback project mirror failed: item=%s",
                        reset.get("item_id"),
                    )
            return ""
        except Exception as exc:
            # submit() persists before returning.  If it raised after that
            # durable write (or this process is retried after a crash), bind
            # the already-created task instead of opening a duplicate slot.
            recovered = self._recover_dispatch_binding(reserved)
            if recovered is not None and not str(recovered.get("current_task_id") or "").startswith("dispatch:"):
                if recovered.get("cancel_requested") or recovered.get("takeover_requested"):
                    self._cancel_task_if_pending(str(recovered.get("current_task_id") or ""))
                return str(recovered.get("current_task_id") or "")
            if (
                fail_on_submit_error
                or int(reserved.get("attempt") or 0) + 1 >= MAX_DISPATCH_SUBMIT_ATTEMPTS
            ):
                self._fail_item(
                    reserved,
                    (
                        f"Initial workflow dispatch failed: {exc}"
                        if fail_on_submit_error
                        else f"Task submission failed {MAX_DISPATCH_SUBMIT_ATTEMPTS} times: {exc}"
                    ),
                    failure_code=(
                        "INITIAL_DISPATCH_FAILED"
                        if fail_on_submit_error
                        else "TASK_SUBMIT_FAILED"
                    ),
                )
                return ""
            reset = self.repository.compare_and_set_item(
                user_id,
                item_id,
                expected_version=reserved["version"],
                expected_statuses=("running",),
                status="pending",
                current_task_id="",
                task_bound_at="",
                error_summary=f"任务提交失败: {exc}",
                increment_attempt=True,
            )
            if reset is not None:
                self._update_project_step(
                    reset,
                    spec.step_key,
                    {
                        "completed": False,
                        "status": "draft",
                        "task_id": "",
                        "error_message": f"任务提交失败: {exc}",
                        "workflow_run_id": reset["run_id"],
                        "workflow_item_id": reset["item_id"],
                        "workflow_phase": reset["current_phase"],
                        "workflow_version": reset["version"],
                    },
                )
            return ""

        if task_id != planned_task_id:
            self._cancel_task_if_pending(task_id)
            self._fail_item(
                reserved,
                "任务管理器未采用预分配任务编号，已停止以避免重复执行",
                failure_code="TASK_BINDING_MISMATCH",
            )
            return ""
        bound = self._bind_submitted_task(reserved, reservation_id, task_id)
        if bound is None:
            self._cancel_task_if_pending(task_id)
            return ""
        if bound.get("cancel_requested") or bound.get("takeover_requested"):
            self._cancel_task_if_pending(task_id)
        return task_id

    def _bind_submitted_task(
        self,
        reserved: dict[str, Any],
        reservation_id: str,
        task_id: str,
    ) -> dict[str, Any] | None:
        """Bind the real task even if cancel/takeover raced with submit.

        A stop request is allowed to increment the item version while the
        queue submission is in flight.  Keeping the ``dispatch:`` placeholder
        in that case would orphan a real running task and unlock the project
        before the worker exits.  Retry the CAS only while ownership still
        points at this exact reservation.
        """

        candidate = reserved
        for _ in range(4):
            current_task_id = str(candidate.get("current_task_id") or "")
            if (
                candidate["status"] == "running"
                and current_task_id == task_id
                and reservation_id == f"dispatch:{task_id}"
            ):
                # The reconciler can observe the durable queue task between
                # submit() and this caller's CAS, then bind the exact same
                # task first.  Treat that state as an idempotent success;
                # returning None would make the submitter cancel a correctly
                # bound pending task as though binding had failed.
                return candidate
            if (
                candidate["status"] != "running"
                or current_task_id != reservation_id
            ):
                return None
            bound = self.repository.compare_and_set_item(
                candidate["user_id"],
                candidate["item_id"],
                expected_version=candidate["version"],
                expected_statuses=("running",),
                current_task_id=task_id,
                task_bound_at=_now_iso(),
                increment_attempt=True,
                error_summary="",
            )
            if bound is not None:
                return bound
            latest = self.repository.get_item(candidate["user_id"], candidate["item_id"])
            if latest is None:
                return None
            candidate = latest
        return None

    def _recover_dispatch_binding(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """Recover a task persisted after reservation but before item binding.

        The real id is embedded in the durable ``dispatch:`` marker.  We also
        verify the task context before binding so an accidental id collision
        can never attach another workflow's task to this item.
        """

        reservation_id = str(item.get("current_task_id") or "")
        if not reservation_id.startswith("dispatch:"):
            return item
        planned_task_id = reservation_id.partition(":")[2].strip()
        if not planned_task_id:
            return None
        task = self.task_manager.get(planned_task_id)
        if task is None:
            return None
        context = getattr(task, "context", None)
        if not isinstance(context, Mapping):
            return None
        if (
            str(context.get("workflow_item_id") or "") != str(item["item_id"])
            or str(context.get("workflow_dispatch_id") or "") != reservation_id
        ):
            logger.error(
                "workflow dispatch context mismatch: item=%s reservation=%s task=%s",
                item["item_id"],
                reservation_id,
                planned_task_id,
            )
            return None
        return self._bind_submitted_task(item, reservation_id, planned_task_id)

    def _build_task_spec(self, item: dict[str, Any], snapshot: Mapping[str, Any]) -> _TaskSpec:
        phase = item["current_phase"]
        user_id = item["user_id"]
        project_name = item["project_name"]
        if phase == PHASE_FORBIDDEN_CHECK:
            return _TaskSpec(
                "forbidden_word_check",
                "forbidden_word_check",
                (item["copy_text"],),
                {"user_id": user_id},
                False,
                "step1_copywriting",
                "正在检查违禁词",
            )
        if phase == PHASE_TITLE_GENERATE:
            return _TaskSpec(
                "title",
                "title",
                (item["copy_text"],),
                {"user_id": user_id},
                False,
                "step1_copywriting",
                "正在生成标题和话题",
            )

        step = item["current_step"]
        config = get_step_config(snapshot, step)
        if step == 2:
            engine = str(config.get("engine") or "cosyvoice3").strip().lower()
            payload = {**config, "project_name": project_name, "user_id": user_id, "text": item["copy_text"]}
            if engine in {"indextts2", "v2", "index-tts2"}:
                payload["emo_vector"] = config.get("emotion_vector")
                payload["emo_alpha"] = config.get("emotion_alpha", 1.0)
                return _TaskSpec("tts_v2_library_clone", "tts_v2_library_clone", (payload,), {}, True, _STEP_KEYS[2], "正在生成配音")
            payload["speed"] = config.get("speaking_speed", config.get("speed", 1.0))
            payload["mode"] = config.get("v3_mode", config.get("mode", "zero_shot"))
            payload["language"] = config.get("v3_language", config.get("language", ""))
            return _TaskSpec("tts_v3_library_clone", "tts_v3_library_clone", (payload,), {}, True, _STEP_KEYS[2], "正在生成配音")
        if step == 3:
            payload = {**config, "project_name": project_name, "user_id": user_id}
            return _TaskSpec("metahuman_generate", "metahuman_generate", (payload,), {}, True, _STEP_KEYS[3], "正在生成数字人口播")
        if step == 4:
            payload = {
                **config,
                "project_name": project_name,
                "user_id": user_id,
                "reference_text": item["copy_text"],
            }
            return _TaskSpec("smart_editing", "smart_editing", (payload,), {}, True, _STEP_KEYS[4], "正在执行智能剪辑")
        if step == 5 and phase == PHASE_SUBTITLE_GENERATE:
            payload = {
                "project_name": project_name,
                "user_id": user_id,
                "language": str(config.get("language") or "zh"),
                "initial_prompt": config.get("initial_prompt"),
                "step_key": _STEP_KEYS[5],
            }
            return _TaskSpec("subtitle_generate", "subtitle_generate", (payload,), {}, True, _STEP_KEYS[5], "正在生成字幕时间轴")
        if step == 5 and phase == PHASE_SUBTITLE_KEYWORDS:
            payload = {"project_name": project_name, "user_id": user_id}
            return _TaskSpec("subtitle_extract_keywords", "subtitle_extract_keywords", (payload,), {}, True, _STEP_KEYS[5], "正在提取字幕关键词")
        if step == 5 and phase == PHASE_SUBTITLE_RENDER:
            project = self.project_service.get_project(project_name, user_id)
            current_step = (project.get("steps") or {}).get(_STEP_KEYS[5]) or {}
            style = dict(config.get("style") or {}) if isinstance(config.get("style"), dict) else {}
            current_style = current_step.get("style") if isinstance(current_step.get("style"), dict) else {}
            if bool(style.get("keyword_enable")) and isinstance(current_style, dict):
                style["keywords"] = list(current_style.get("keywords") or [])
            resolved_srt_path = str(
                current_step.get("source_display_srt_path")
                or current_step.get("source_srt_path")
                or current_step.get("srt_path")
                or config.get("srt_path")
                or ""
            ).strip()
            payload = {
                **config,
                "style": style,
                "project_name": project_name,
                "user_id": user_id,
                "title_text": item["generated_title"],
                "step_key": _STEP_KEYS[5],
            }
            if resolved_srt_path:
                payload["srt_path"] = resolved_srt_path
            timeout_seconds = self._subtitle_render_timeout_seconds(current_step)
            return _TaskSpec(
                "subtitle_render",
                "subtitle_render",
                (payload,),
                {},
                True,
                _STEP_KEYS[5],
                "正在渲染字幕视频",
                timeout_seconds,
            )
        if step == 6:
            payload = {**config, "project_name": project_name, "user_id": user_id}
            payload["random_bgm"] = bool(config.get("use_random_bgm", config.get("random_bgm", True)))
            return _TaskSpec("bgm_generate", "bgm_generate", (payload,), {}, True, _STEP_KEYS[6], "正在合成背景音乐")
        if step == 7:
            flattened = flatten_cover_style(config)
            # Workflow items always bind the primary cover layer to this item's
            # generated title.  Old active v1 snapshots may still carry the
            # project editor's manual/runtime fields, so strip them here as a
            # final compatibility guard before dispatching the real handler.
            for runtime_key in (
                "binding_overrides",
                "manual_title_text",
                "render_settings",
                "render_text_layout",
                "render_title_text",
                "title_text",
            ):
                flattened.pop(runtime_key, None)
            payload = {
                **flattened,
                "project_name": project_name,
                "user_id": user_id,
                "title_text": item["generated_title"],
                "render_title_text": item["generated_title"],
                "manual_title_text": "",
                "binding_overrides": {},
            }
            return _TaskSpec("cover_apply", "cover_apply", (payload,), {}, True, _STEP_KEYS[7], "正在生成封面")
        raise WorkflowOrchestratorError(f"不支持的流水线阶段: step={step}, phase={phase}")

    def _write_processing_state(self, item: dict[str, Any], spec: _TaskSpec, task_id: str) -> None:
        updates: dict[str, Any] = {
            "completed": False,
            "status": "processing",
            "task_id": task_id,
            "task_type": spec.task_type,
            "workflow_run_id": item["run_id"],
            "workflow_item_id": item["item_id"],
            "workflow_phase": item["current_phase"],
            "workflow_version": item["version"],
            "error_message": "",
        }
        if item["current_step"] == 1:
            if item["current_phase"] == PHASE_TITLE_GENERATE:
                updates["title_task_id"] = task_id
            else:
                updates["forbidden_task_id"] = task_id
        self._update_project_step(item, spec.step_key, updates)

    # -- Reliability reconciler/watchdog -------------------------------

    def reconcile_once(self) -> dict[str, int]:
        self._maybe_maintain_history()
        stats = {
            "examined": 0,
            "dispatched": 0,
            "advanced": 0,
            "timed_out": 0,
            "recovered": 0,
            "finalized": 0,
        }
        reconcilable_items = self.repository.list_reconcilable_items(
            limit=1000,
            after_user_rank=self._reconcile_after_user_rank,
            after_user_id=self._reconcile_after_user_id,
        )
        for item in reconcilable_items:
            stats["examined"] += 1
            try:
                self._reconcile_item(item, stats)
            except Exception as exc:
                logger.exception("workflow item reconcile failed: %s", item.get("item_id"))
                try:
                    latest = self.repository.get_item(item["user_id"], item["item_id"])
                    if (
                        latest is not None
                        and latest["status"] in {"pending", "running"}
                        and not latest.get("pause_requested")
                        and not latest.get("cancel_requested")
                        and not latest.get("takeover_requested")
                        and self._same_item_generation(item, latest)
                    ):
                        self._fail_item(
                            latest,
                            f"流水线恢复失败: {exc}",
                            failure_code="RECONCILE_FAILED",
                        )
                except Exception:
                    logger.exception("workflow item failure persistence also failed: %s", item.get("item_id"))

        if reconcilable_items:
            last_item = reconcilable_items[-1]
            self._reconcile_after_user_rank = int(last_item.get("_reconcile_user_rank") or 0)
            self._reconcile_after_user_id = str(last_item.get("user_id") or "")
            self.repository.set_reconcile_cursor(
                self._reconcile_after_user_rank,
                self._reconcile_after_user_id,
            )

        for item in self.repository.list_unfinalized_terminal_items(limit=1000):
            try:
                if self._finalize_terminal_item(item):
                    stats["finalized"] += 1
            except Exception:
                logger.exception("workflow terminal consistency repair failed: %s", item.get("item_id"))
        return stats

    def _reconcile_item(self, item: dict[str, Any], stats: dict[str, int]) -> None:
        run = self.repository.get_run(item["user_id"], item["run_id"], include_items=False)
        if run is None:
            return

        if str(item.get("current_task_id") or "").startswith("dispatch:"):
            rebound = self._recover_dispatch_binding(item)
            if rebound is not None:
                item = rebound
                stats["recovered"] += 1
                if item.get("cancel_requested") or item.get("takeover_requested"):
                    self._cancel_pending_task(item)

        if item["status"] in {"failed", "paused"} and item.get("cancel_requested"):
            task = self.task_manager.get(str(item.get("current_task_id") or ""))
            if self._task_status(task) in {"pending", "running"}:
                self._cancel_pending_task(item)
                return
            closed = self._close_stop_requested(item)
            if closed["status"] == "cancelled":
                stats["recovered"] += 1
            return

        if run["status"] == "cancelled":
            if item["status"] in {"pending", "running", "paused", "failed"} and not item.get("cancel_requested"):
                active = self._bound_task_is_active(item)
                stopped = self.repository.request_item_cancel(
                    item["user_id"],
                    item["item_id"],
                    expected_version=item["version"],
                    reason=str(run.get("cancel_reason") or "user_cancelled_run"),
                    wait_for_bound_task=active,
                )
                if stopped is None:
                    return
                item = stopped
                self._cancel_pending_task(item)
                stats["recovered"] += 1
                if item["status"] == "cancelled":
                    self._finalize_terminal_item(item)
                    return

        if (
            item["status"] == "paused"
            and item["current_step"] == 1
            and item["current_phase"] == PHASE_FORBIDDEN_CHECK
            and not str(item.get("current_task_id") or "")
            and not item.get("pause_requested")
            and not item.get("cancel_requested")
            and not item.get("takeover_requested")
        ):
            if self._legal_acceptance_required(item["user_id"]):
                return
            self._recover_paused_forbidden_item(item, stats)
            return

        if item["status"] == "failed":
            late_task_id = str(item.get("current_task_id") or "")
            late_task = self.task_manager.get(late_task_id) if late_task_id else None
            if self._task_status(late_task) == "completed":
                result = self.advance_from_task(
                    workflow_item_id=item["item_id"],
                    source_task_id=late_task_id,
                    source_task_status="completed",
                )
                if result.get("advanced"):
                    stats["advanced"] += 1
                    stats["recovered"] += 1
            return

        if run["status"] == "paused":
            if item.get("pause_requested"):
                return
            if self._legal_acceptance_required(item["user_id"]):
                return
            if self._sensitive_consent_required_for_item(item):
                return
            resumed = self.repository.compare_and_set_run_status(
                item["user_id"],
                run["run_id"],
                expected_version=run["version"],
                expected_statuses=("paused",),
                status="active",
            )
            if resumed is None:
                return
            run = resumed

        if item["status"] == "pending" and run["status"] == "active":
            before = item.get("current_task_id")
            self._advance_skips_and_dispatch(item["user_id"], item["item_id"])
            latest = self.repository.get_item(item["user_id"], item["item_id"])
            if latest and latest.get("current_task_id") and latest.get("current_task_id") != before:
                stats["dispatched"] += 1
            return
        if item["status"] != "running":
            return

        task_id = str(item.get("current_task_id") or "")
        if task_id.startswith("internal:copy-persist:"):
            initialized = self._initialize_item_project(run, item)
            stats["recovered"] += 1
            if initialized["status"] == "pending":
                self._advance_skips_and_dispatch(initialized["user_id"], initialized["item_id"])
                stats["dispatched"] += 1
            return
        if task_id.startswith("internal:copy-update:"):
            completed = self._complete_copy_update(item)
            stats["recovered"] += 1
            if completed["status"] == "pending":
                self._reactivate_run(completed["user_id"], completed["run_id"])
                self._advance_skips_and_dispatch(completed["user_id"], completed["item_id"])
                stats["dispatched"] += 1
            return
        if task_id.startswith(_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX):
            if item.get("cancel_requested") or item.get("takeover_requested"):
                closed = self._close_stop_requested(item)
                if closed["status"] == "cancelled":
                    self._finalize_terminal_item(closed)
                    stats["recovered"] += 1
                return
            source_task_id = task_id.removeprefix(_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX)
            source_task = self.task_manager.get(source_task_id)
            result = getattr(source_task, "result", None)
            if self._task_status(source_task) != "completed" or not isinstance(result, dict):
                failed = self._fail_item(
                    item,
                    "自动合规修订恢复失败：原检测任务结果不可用",
                    failure_code="FORBIDDEN_AUTO_REWRITE_RECOVERY_FAILED",
                )
                if failed is not None:
                    stats["recovered"] += 1
                return
            try:
                completed = self._complete_forbidden_auto_rewrite(item, result)
            except Exception as exc:
                failed, stopped = self._handle_phase_error(
                    item,
                    f"自动合规修订恢复失败: {exc}",
                    failure_code="FORBIDDEN_AUTO_REWRITE_RECOVERY_FAILED",
                )
                if failed is not None or stopped:
                    stats["recovered"] += 1
                return
            stats["recovered"] += 1
            if completed["status"] == "pending":
                self._advance_skips_and_dispatch(completed["user_id"], completed["item_id"])
                stats["dispatched"] += 1
            elif completed["status"] == "cancelled":
                self._finalize_terminal_item(completed)
            return
        if task_id.startswith("dispatch:"):
            if self._age_seconds(item.get("task_bound_at")) > DISPATCH_RESERVATION_TIMEOUT_SECONDS:
                stopping = bool(item.get("cancel_requested") or item.get("takeover_requested"))
                recovered = self.repository.compare_and_set_item(
                    item["user_id"],
                    item["item_id"],
                    expected_version=item["version"],
                    expected_statuses=("running",),
                    status="cancelled" if stopping else "pending",
                    current_task_id="",
                    task_bound_at="",
                    current_phase=(
                        "takeover"
                        if item.get("takeover_requested")
                        else "cancelled"
                        if item.get("cancel_requested")
                        else item["current_phase"]
                    ),
                )
                if recovered is not None:
                    stats["recovered"] += 1
                    if recovered["status"] == "cancelled":
                        self._finalize_terminal_item(recovered)
            return

        task = self.task_manager.get(task_id) if task_id else None
        task_status = self._task_status(task)
        if task is None and self._age_seconds(item.get("task_bound_at")) > DISPATCH_RESERVATION_TIMEOUT_SECONDS:
            if item.get("cancel_requested") or item.get("takeover_requested"):
                self._close_stop_requested(item)
                stats["recovered"] += 1
            else:
                missing = self._fail_item(
                    item,
                    "任务记录不存在，流水线已停止以避免无限等待",
                    failure_code="TASK_RECORD_MISSING",
                )
                if missing is not None:
                    stats["recovered"] += 1
            return
        if task_status in {"completed", "failed", "cancelled"}:
            if self._enqueue_terminal_advance(item, task_status):
                stats["advanced"] += 1
            return
        if task_status == "running" and self._task_runtime_seconds(task) > self._hard_timeout_seconds(item, task):
            timed_out = self._fail_item(
                item,
                f"任务硬超时（{self._hard_timeout_seconds(item, task)} 秒），原任务仍可能在后台结束",
                failure_code="TASK_HARD_TIMEOUT",
            )
            if timed_out is not None:
                stats["timed_out"] += 1

    def _recover_paused_forbidden_item(
        self,
        item: dict[str, Any],
        stats: dict[str, int],
    ) -> None:
        """Re-check the current copy for legacy manual-review pauses.

        Old project documents may contain a result for an earlier copy.  The
        only safe migration is a CAS back into the real forbidden-word task;
        never consume the stored result during upgrade recovery.
        """

        # Reactivate first.  If the process crashes before the item CAS, the
        # still-paused item remains reconcilable.  Reversing this order can
        # strand a pending item inside a failed run forever.
        self._reactivate_run(item["user_id"], item["run_id"])
        recovered = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("paused",),
            status="pending",
            current_step=1,
            current_phase=PHASE_FORBIDDEN_CHECK,
            current_task_id="",
            task_bound_at="",
            error_summary="",
            failed_step=None,
            failed_phase="",
            retry_blocked=False,
            failure_code="",
            attempt=0,
            forbidden_rewrite_count=0,
        )
        if recovered is None:
            return
        before = str(recovered.get("current_task_id") or "")
        self._advance_skips_and_dispatch(recovered["user_id"], recovered["item_id"])
        latest = self.repository.get_item(recovered["user_id"], recovered["item_id"])
        stats["recovered"] += 1
        if latest and str(latest.get("current_task_id") or "") != before:
            stats["dispatched"] += 1

    def _enqueue_terminal_advance(self, item: dict[str, Any], terminal_status: str) -> str:
        del terminal_status  # The durable TaskInfo is the authoritative status.
        from app.services.workflow_task_hook import ensure_workflow_terminal_advance

        source_task = self.task_manager.get(str(item.get("current_task_id") or ""))
        return ensure_workflow_terminal_advance(self.task_manager, source_task)

    # -- Small helpers --------------------------------------------------

    @staticmethod
    def _project_write_scope(item: Mapping[str, Any], *, allow_status_change: bool = False):
        return workflow_write_context(
            item_id=str(item.get("item_id") or ""),
            expected_version=int(item.get("version") or 0),
            project_name=str(item.get("project_name") or ""),
            user_id=str(item.get("user_id") or ""),
            allow_status_change=allow_status_change,
        )

    @staticmethod
    def _same_item_generation(
        observed: Mapping[str, Any],
        latest: Mapping[str, Any],
    ) -> bool:
        return all(
            latest.get(field) == observed.get(field)
            for field in (
                "version",
                "status",
                "current_step",
                "current_phase",
                "current_task_id",
            )
        )

    @staticmethod
    def _same_internal_lease_generation(
        previous: Mapping[str, Any],
        latest: Mapping[str, Any],
        *,
        prefix: str,
    ) -> bool:
        task_id = str(previous.get("current_task_id") or "")
        return bool(
            int(latest.get("version") or 0) != int(previous.get("version") or 0)
            and task_id.startswith(prefix)
            and str(latest.get("current_task_id") or "") == task_id
            and latest.get("status") == "running"
            and not latest.get("cancel_requested")
            and not latest.get("takeover_requested")
            and all(
                latest.get(field) == previous.get(field)
                for field in (
                    "current_step",
                    "current_phase",
                    "copy_text",
                    "generated_title",
                    "attempt",
                    "forbidden_rewrite_count",
                )
            )
        )

    def _create_project(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._project_write_scope(item, allow_status_change=True):
            return self.project_service.create_project(item["project_name"], item["user_id"])

    def _set_project_status(self, item: dict[str, Any], status: str) -> bool:
        with self._project_write_scope(item, allow_status_change=True):
            return bool(self.project_service.set_project_status(item["project_name"], status, item["user_id"]))

    def _update_project_step(
        self,
        item: dict[str, Any],
        step_key: str,
        updates: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self._project_write_scope(item):
            return self.project_service.update_step(
                item["project_name"],
                step_key,
                dict(updates),
                item["user_id"],
            )

    def _transition_pending(self, item: dict[str, Any], *, step: int, phase: str) -> dict[str, Any] | None:
        return self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("running",),
            status="pending",
            current_step=step,
            current_phase=phase,
            current_task_id="",
            task_bound_at="",
            error_summary="",
            attempt=0,
        )

    def _handle_phase_error(
        self,
        item: dict[str, Any],
        error: str,
        *,
        failure_code: str = "",
    ) -> tuple[dict[str, Any] | None, bool]:
        """Fail the latest owned generation, respecting a concurrent stop."""

        latest = self.repository.get_item(item["user_id"], item["item_id"])
        if latest is not None and latest["status"] in {"running", "paused", "failed"} and (
            latest.get("cancel_requested") or latest.get("takeover_requested")
        ):
            return self._close_stop_requested(latest), True

        if latest is None or latest["status"] not in {"pending", "running"}:
            return None, False

        same_generation = (
            latest["version"] == item["version"]
            and latest["current_phase"] == item["current_phase"]
            and str(latest.get("current_task_id") or "")
            == str(item.get("current_task_id") or "")
        )
        derived_rewrite_lease = (
            item["current_phase"] == PHASE_FORBIDDEN_CHECK
            and latest["status"] == "running"
            and latest["current_phase"] == PHASE_FORBIDDEN_CHECK
            and str(latest.get("current_task_id") or "")
            == f"{_FORBIDDEN_AUTO_REWRITE_LEASE_PREFIX}{item.get('current_task_id') or ''}"
        )
        if not (same_generation or derived_rewrite_lease):
            # Another advance/reconciler already moved this item to a new
            # generation.  An exception from the stale owner must never fail
            # the replacement task.
            return None, False

        return (
            self._fail_item(latest, error, failure_code=failure_code),
            False,
        )

    def _recover_late_hard_timeout_completion(
        self,
        item: dict[str, Any],
        *,
        source_task_id: str,
        terminal_status: str,
    ) -> dict[str, Any] | None:
        """Reopen only a late successful completion of the still-bound task."""

        if terminal_status != "completed":
            return None
        if self._task_status(self.task_manager.get(source_task_id)) != "completed":
            return None
        if str(item.get("current_task_id") or "") != str(source_task_id or ""):
            return None
        if item.get("cancel_requested") or item.get("takeover_requested"):
            return None
        return self.repository.recover_completed_hard_timeout_item(
            item["user_id"],
            item["item_id"],
            task_id=source_task_id,
            expected_version=item["version"],
        )

    def _fail_item(
        self,
        item: dict[str, Any],
        error: str,
        *,
        retry_blocked: bool = False,
        failure_code: str = "",
    ) -> dict[str, Any] | None:
        failed = self.repository.compare_and_set_item(
            item["user_id"],
            item["item_id"],
            expected_version=item["version"],
            expected_statuses=("running", "pending"),
            status="failed",
            failed_step=item["current_step"],
            failed_phase=item["current_phase"],
            error_summary=str(error or "任务失败")[:4000],
            retry_blocked=retry_blocked,
            failure_code=str(failure_code or "")[:128],
        )
        if failed is not None:
            self._write_failed_project_state(failed, str(error or "Task failed"))
            self._sync_run_status(failed["user_id"], failed["run_id"])
        return failed

    def _write_failed_project_state(self, item: dict[str, Any], error: str) -> None:
        """Best-effort mirror of a durable item failure into its project step.

        The workflow item remains authoritative, so a project-document write
        failure must never roll back or hide the durable failure.  Internal
        copy persistence has no guaranteed project row yet and is therefore
        intentionally skipped.
        """

        if item["current_phase"] in {PHASE_COPY_PERSIST, PHASE_COPY_UPDATE}:
            return
        task_id = str(item.get("current_task_id") or "")
        if task_id.startswith("dispatch:"):
            task_id = task_id.partition(":")[2]
        updates: dict[str, Any] = {
            "completed": False,
            "status": "failed",
            "task_id": task_id,
            "error_message": str(error or "Task failed")[:4000],
            "workflow_run_id": item["run_id"],
            "workflow_item_id": item["item_id"],
            "workflow_phase": item["current_phase"],
            "workflow_version": item["version"],
        }
        if item["current_step"] == 1:
            if item["current_phase"] == PHASE_TITLE_GENERATE:
                updates["title_task_id"] = task_id
            else:
                updates["forbidden_task_id"] = task_id
        try:
            self._update_project_step(item, _STEP_KEYS[item["current_step"]], updates)
        except Exception:
            logger.exception(
                "workflow project failure mirror failed: run=%s item=%s",
                item.get("run_id"),
                item.get("item_id"),
            )

    def _run_snapshot(self, item: dict[str, Any]) -> dict[str, Any]:
        run = self.repository.get_run(item["user_id"], item["run_id"], include_items=False)
        if run is None:
            raise WorkflowOrchestratorError("批量任务不存在")
        return run["preset_snapshot"]

    def _finalize_terminal_item(self, item: dict[str, Any]) -> bool:
        if item["status"] not in {"completed", "cancelled"}:
            return False
        latest = self.repository.get_item(item["user_id"], item["item_id"])
        if latest is None or latest["status"] not in {"completed", "cancelled"}:
            return False
        if str(latest.get("finalized_at") or ""):
            return True
        try:
            self._unlock_project(latest)
        except Exception:
            # Another reconciler may have unlocked and finalized between the
            # reload above and this write.  Treat that winner as success while
            # preserving real unlock failures for recovery/logging.
            raced = self.repository.get_item(item["user_id"], item["item_id"])
            if raced is not None and str(raced.get("finalized_at") or ""):
                return True
            raise
        self._sync_run_status(latest["user_id"], latest["run_id"])
        latest = self.repository.get_item(latest["user_id"], latest["item_id"])
        if latest is None or latest["status"] not in {"completed", "cancelled"}:
            return False
        if str(latest.get("finalized_at") or ""):
            return True
        finalized = self.repository.compare_and_set_item(
            latest["user_id"],
            latest["item_id"],
            expected_version=latest["version"],
            expected_statuses=(latest["status"],),
            finalized_at=_now_iso(),
        )
        if finalized is not None:
            return True
        raced = self.repository.get_item(latest["user_id"], latest["item_id"])
        return bool(raced is not None and str(raced.get("finalized_at") or ""))

    def _sync_run_status(self, user_id: str, run_id: str) -> None:
        for _ in range(12):
            run = self.repository.refresh_run_counts(user_id, run_id)
            if run is None or run["status"] == "cancelled":
                return
            if run["item_pending"] or run["item_running"]:
                target = "active"
            elif run["item_paused"]:
                target = "paused"
            elif run["item_total"] and run["item_cancelled"] == run["item_total"]:
                target = "cancelled"
            elif run["item_failed"]:
                target = "failed"
            else:
                target = "completed"
            if target == run["status"]:
                return
            updated = self.repository.compare_and_set_run_status(
                user_id,
                run_id,
                expected_version=run["version"],
                expected_statuses=(run["status"],),
                status=target,
            )
            if updated is not None:
                return
        raise WorkflowOrchestratorError("批量任务汇总状态持续冲突")

    def _reactivate_run(self, user_id: str, run_id: str) -> None:
        for _ in range(12):
            run = self.repository.get_run(user_id, run_id, include_items=False)
            if run is None:
                raise LookupError("批量任务不存在")
            if run["status"] == "active":
                return
            if run["status"] == "failed":
                resumed = self.repository.compare_and_set_run_status(
                    user_id,
                    run_id,
                    expected_version=run["version"],
                    expected_statuses=("failed",),
                    status="active",
                    cancel_requested=False,
                    cancel_reason="",
                )
                if resumed is not None:
                    return
                continue
            if run["status"] != "paused":
                raise WorkflowOrchestratorError("批量任务已结束，不能继续")
            resumed = self.repository.compare_and_set_run_status(
                user_id,
                run_id,
                expected_version=run["version"],
                expected_statuses=("paused",),
                status="active",
                cancel_requested=False,
                cancel_reason="",
            )
            if resumed is not None:
                return
        raise WorkflowOrchestratorError("批量任务恢复状态持续冲突")

    def _queue_enrichment_context(
        self,
        runs: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
        tasks_by_item: dict[str, Any] = {}
        for run in runs:
            for item in run.get("items") or []:
                current_task_id = str(item.get("current_task_id") or "")
                if not current_task_id or current_task_id.startswith("dispatch:"):
                    continue
                task = self.task_manager.get(current_task_id)
                if task is not None:
                    tasks_by_item[str(item["item_id"])] = task

        tasks = list(tasks_by_item.values())
        bulk_queue_state = getattr(self.task_manager, "get_queue_states", None)
        if callable(bulk_queue_state):
            queue_states = bulk_queue_state(tasks)
        else:
            queue_states = {
                str(getattr(task, "task_id", "") or ""): self.task_manager.get_queue_state(task)
                for task in tasks
            }
        return tasks_by_item, queue_states

    def _enrich_runs(self, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        tasks_by_item, queue_states = self._queue_enrichment_context(runs)
        return [
            self._enrich_run(
                run,
                tasks_by_item=tasks_by_item,
                queue_states=queue_states,
            )
            for run in runs
        ]

    def _enrich_run(
        self,
        run: dict[str, Any],
        *,
        tasks_by_item: dict[str, Any] | None = None,
        queue_states: dict[str, dict[str, int]] | None = None,
    ) -> dict[str, Any]:
        if tasks_by_item is None or queue_states is None:
            tasks_by_item, queue_states = self._queue_enrichment_context([run])
        value = dict(run)
        value["items"] = [
            self._enrich_item(
                item,
                task=tasks_by_item.get(str(item["item_id"])),
                queue_states=queue_states,
            )
            for item in run.get("items") or []
        ]
        value["quota"] = self.repository.get_user_quota_state(run["user_id"])
        terminal = value["status"] in {"completed", "cancelled"}
        finalized = bool(value["items"]) and all(
            str(item.get("finalized_at") or "") for item in value["items"]
        )
        value["can_archive"] = terminal and finalized and not bool(value.get("archived_at"))
        value["can_delete_record"] = terminal and finalized
        return value

    def _enrich_item(
        self,
        item: dict[str, Any],
        *,
        task: Any = None,
        queue_states: dict[str, dict[str, int]] | None = None,
    ) -> dict[str, Any]:
        value = dict(item)
        if queue_states is None:
            current_task_id = str(item.get("current_task_id") or "")
            if task is None and current_task_id and not current_task_id.startswith("dispatch:"):
                task = self.task_manager.get(current_task_id)
            if task is not None:
                bulk_queue_state = getattr(self.task_manager, "get_queue_states", None)
                if callable(bulk_queue_state):
                    queue_states = bulk_queue_state([task])
                else:
                    task_id = str(getattr(task, "task_id", "") or "")
                    queue_states = {task_id: self.task_manager.get_queue_state(task)}
            else:
                queue_states = {}
        task_id = str(getattr(task, "task_id", "") or "") if task is not None else ""
        queue = queue_states.get(task_id, {"queue_position": 0, "queue_ahead": 0})
        value.update(
            {
                "task_status": self._task_status(task),
                "task_type": str(getattr(task, "task_type", "") or ""),
                "task_message": str(getattr(task, "message", "") or ""),
                "task_progress": float(getattr(task, "progress", 0) or 0),
                "task_started_at": str(getattr(task, "started_at", "") or ""),
                "queue_name": str(getattr(task, "queue_name", "") or ""),
                "queue_position": int(queue.get("queue_position") or 0),
                "queue_ahead": int(queue.get("queue_ahead") or 0),
                "can_retry": (
                    value["status"] == "failed"
                    and not value.get("retry_blocked")
                    and not self._bound_task_is_active(value)
                ),
                "can_edit_copy": (
                    value["status"] == "paused"
                    and value["current_step"] == 1
                    and not value.get("pause_requested")
                ),
                "can_pause": (
                    value["status"] in {"pending", "running"}
                    and not value.get("pause_requested")
                    and not value.get("cancel_requested")
                    and not value.get("takeover_requested")
                ),
                "can_resume": (
                    value["status"] in {"pending", "running", "paused"}
                    and bool(value.get("pause_requested"))
                    and not value.get("cancel_requested")
                    and not value.get("takeover_requested")
                ),
            }
        )
        return value

    @staticmethod
    def _task_center_sort_key(run: Mapping[str, Any]) -> tuple[Any, ...]:
        status_rank = {
            "active": 0,
            "paused": 1,
            "failed": 2,
            "completed": 3,
            "cancelled": 4,
        }.get(str(run.get("status") or ""), 5)
        items = [item for item in (run.get("items") or []) if isinstance(item, Mapping)]

        def active_item_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
            task_status = str(item.get("task_status") or "")
            item_status = str(item.get("status") or "")
            if task_status == "running":
                activity_rank = 0
            elif task_status == "pending":
                activity_rank = 1
            elif item_status == "pending":
                activity_rank = 2
            elif item_status == "paused":
                activity_rank = 3
            else:
                activity_rank = 4
            return (
                activity_rank,
                str(item.get("created_at") or ""),
                str(item.get("item_id") or ""),
            )

        active_key = min(
            (active_item_key(item) for item in items),
            default=(4, "", ""),
        )

        def iso_timestamp(value: object) -> float:
            try:
                return datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                return 0.0

        created_ts = iso_timestamp(run.get("created_at"))
        terminal_field = {
            "failed": "failed_at",
            "completed": "completed_at",
            "cancelled": "cancelled_at",
        }.get(str(run.get("status") or ""), "created_at")
        terminal_ts = iso_timestamp(run.get(terminal_field)) or created_ts
        chronology = created_ts if status_rank <= 1 else -terminal_ts
        first_item_id = min((str(item.get("item_id") or "") for item in items), default="")
        return (
            status_rank,
            *active_key,
            chronology,
            first_item_id,
            str(run.get("run_id") or ""),
        )

    @staticmethod
    def _history_setting(name: str, default: int, *, minimum: int = 0) -> int:
        try:
            return max(int(str(os.getenv(name, default)).strip()), minimum)
        except (TypeError, ValueError):
            logger.warning("invalid %s; using %s", name, default)
            return default

    def _maybe_maintain_history(self) -> None:
        now = time.monotonic()
        if now < self._history_maintenance_after:
            return
        if not self._history_maintenance_lock.acquire(blocking=False):
            return
        try:
            now = time.monotonic()
            if now < self._history_maintenance_after:
                return
            interval = self._history_setting(
                "WORKFLOW_HISTORY_MAINTENANCE_INTERVAL_SECONDS",
                300,
                minimum=10,
            )
            archive_days = self._history_setting("WORKFLOW_HISTORY_ARCHIVE_DAYS", 7)
            delete_days = self._history_setting("WORKFLOW_HISTORY_DELETE_DAYS", 90)
            if delete_days < archive_days:
                logger.warning(
                    "WORKFLOW_HISTORY_DELETE_DAYS is below archive days; using %s",
                    archive_days,
                )
                delete_days = archive_days
            try:
                self.repository.maintain_history(
                    archive_after_days=archive_days,
                    delete_after_days=delete_days,
                )
            except Exception:
                logger.exception("workflow history maintenance failed")
            finally:
                self._history_maintenance_after = now + interval
        finally:
            self._history_maintenance_lock.release()

    def _require_item(self, user_id: str, item_id: str) -> dict[str, Any]:
        item = self.repository.get_item(user_id, item_id)
        if item is None:
            raise LookupError("批量条目不存在")
        return item

    @staticmethod
    def _assert_action_version(item: Mapping[str, Any], expected_version: int | None) -> None:
        if expected_version is None:
            return
        if int(item.get("version") or 0) != int(expected_version):
            raise WorkflowOrchestratorError("条目状态已变化，请刷新后重试")

    def _find_item_system(self, item_id: str) -> dict[str, Any] | None:
        with get_connection() as conn:
            row = conn.execute("SELECT user_id FROM workflow_run_items WHERE item_id = ?", (str(item_id or ""),)).fetchone()
        return self.repository.get_item(str(row["user_id"]), item_id) if row is not None else None

    def _prepare_source_project(
        self,
        user_id: str,
        source_project_name: str,
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        """Read the source once, capture its copy, then clean/freeze settings."""

        source_name = str(source_project_name or "").strip()
        if not source_name:
            raise WorkflowOrchestratorError("源项目不能为空")
        source_state = self.project_service.get_project(source_name, user_id)
        if not isinstance(source_state, Mapping):
            raise LookupError("源项目不存在")
        steps = source_state.get("steps")
        if not isinstance(steps, Mapping):
            raise LookupError("源项目不存在")
        step1 = steps.get("step1_copywriting")
        if not isinstance(step1, Mapping):
            raise WorkflowOrchestratorError("请先在文案步骤完成最终口播文案")

        # This must happen before build_snapshot(), which intentionally strips
        # all source copy/title/runtime fields from the reusable configuration.
        final_copy = self._extract_final_copy(step1)
        if not final_copy:
            raise WorkflowOrchestratorError("请先在文案步骤完成最终口播文案")
        if len(final_copy) > 200_000:
            raise WorkflowOrchestratorError("最终口播文案过长")
        snapshot = build_snapshot(source_state)
        return dict(source_state), final_copy, snapshot

    @staticmethod
    def _check_snapshot_preflight(user_id: str, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        from app.services.workflow_preflight_service import get_workflow_preflight_service

        return get_workflow_preflight_service().check(user_id, snapshot)

    @staticmethod
    def _extract_final_copy(step1: Mapping[str, Any]) -> str:
        for field in (
            "final_copy_text",
            "rewrite_text",
            "original_text",
            "custom_rewrite_text",
            "custom_text",
            "topic_generated_copy",
        ):
            value = step1.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    @staticmethod
    def _allocate_clone_project_name(source_project_name: str) -> str:
        base = re.sub(
            r'[<>:"/\\|?*\x00-\x1f]+',
            "-",
            str(source_project_name or "口播任务"),
        ).strip(" .-")[:80] or "口播任务"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"{base}-后台任务-{stamp}-{uuid.uuid4().hex[:8]}"

    def _pending_workflow_gpu_count(self, user_id: str) -> int:
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM async_tasks
                WHERE user_id = ? AND queue_name = 'gpu' AND status = 'pending'
                  AND context_json LIKE '%"workflow_item_id"%'
                """,
                (normalize_user_id(user_id),),
            ).fetchone()
        return int(row["total"] or 0) if row is not None else 0

    def _cancel_pending_task(self, item: dict[str, Any]) -> None:
        task_id = str(item.get("current_task_id") or "")
        if task_id and not task_id.startswith("dispatch:"):
            self._cancel_task_if_pending(task_id)

    def _cancel_task_if_pending(self, task_id: str) -> None:
        task = self.task_manager.get(task_id)
        if self._task_status(task) != "pending":
            return
        try:
            try:
                self.task_manager.cancel_admin_task(task_id, allow_workflow=True)
            except TypeError:
                # Test doubles and older adapters may still expose the
                # pre-fencing one-argument method.
                self.task_manager.cancel_admin_task(task_id)
        except (RuntimeError, ValueError):
            return

    def _bound_task_is_active(self, item: dict[str, Any]) -> bool:
        task_id = str(item.get("current_task_id") or "")
        if not task_id:
            return False
        if task_id.startswith("dispatch:"):
            planned_task_id = task_id.partition(":")[2].strip()
            planned_task = self.task_manager.get(planned_task_id) if planned_task_id else None
            if planned_task is not None:
                return self._task_status(planned_task) in {"pending", "running"}
            if item.get("status") != "running":
                return False
            return self._age_seconds(item.get("task_bound_at")) <= DISPATCH_RESERVATION_TIMEOUT_SECONDS
        return self._task_status(self.task_manager.get(task_id)) in {"pending", "running"}

    def _unlock_project(self, item: dict[str, Any]) -> None:
        if self._set_project_status(item, "active"):
            return
        exists = any(
            str(project.get("project_name") or "") == item["project_name"]
            for project in self.project_service.list_projects(item["user_id"])
        )
        if exists:
            raise WorkflowOrchestratorError("项目解锁失败")

    @staticmethod
    def _task_status(task: Any) -> str:
        status = getattr(task, "status", "") if task is not None else ""
        return str(getattr(status, "value", status) or "").strip().lower()

    @staticmethod
    def _age_seconds(value: Any) -> float:
        text = str(value or "").strip()
        if not text:
            return 0.0
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return max((datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds(), 0.0)
        except ValueError:
            return 0.0

    def _task_runtime_seconds(self, task: Any) -> float:
        queue_name = str(getattr(task, "queue_name", "") or "").strip().lower()
        task_type = str(getattr(task, "task_type", "") or "").strip()
        if queue_name == "gpu" and task_type in _GPU_SLOT_TRACKED_TASK_TYPES:
            task_id = str(getattr(task, "task_id", "") or "").strip()
            if not task_id:
                return 0.0
            try:
                with get_connection() as conn:
                    rows = conn.execute(
                        """
                        SELECT acquired_at, lease_expires_at
                        FROM gpu_task_slots
                        WHERE task_id = ?
                        ORDER BY acquired_at ASC, id ASC
                        """,
                        (task_id,),
                    ).fetchall()
            except Exception:
                # Never fail a healthy workflow merely because watchdog
                # diagnostics could not verify resource ownership.
                logger.warning("failed to inspect GPU slot for workflow task %s", task_id, exc_info=True)
                return 0.0

            active_slot_ages = [
                self._gpu_slot_age_seconds(row["acquired_at"])
                for row in rows
                if self._gpu_slot_is_live(row["lease_expires_at"])
            ]
            # TaskManager marks a task running before the handler obtains the
            # process-wide GPU semaphore.  With no live slot it is waiting for
            # capacity, so its hard-timeout budget has not started yet.
            return max(active_slot_ages, default=0.0)
        return self._age_seconds(getattr(task, "started_at", "") or getattr(task, "updated_at", ""))

    @staticmethod
    def _gpu_slot_is_live(value: Any) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        try:
            expires_at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return False
        now = datetime.now(expires_at.tzinfo) if expires_at.tzinfo is not None else datetime.now()
        return expires_at > now

    @staticmethod
    def _gpu_slot_age_seconds(value: Any) -> float:
        text = str(value or "").strip()
        if not text:
            return 0.0
        try:
            acquired_at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        now = datetime.now(acquired_at.tzinfo) if acquired_at.tzinfo is not None else datetime.now()
        return max((now - acquired_at).total_seconds(), 0.0)

    @staticmethod
    def _configured_subtitle_render_timeout_seconds() -> int:
        raw = str(os.getenv(SUBTITLE_RENDER_HARD_TIMEOUT_ENV, "") or "").strip()
        if not raw:
            return SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS
        try:
            configured = int(raw)
        except (TypeError, ValueError):
            logger.warning(
                "invalid %s=%r; using %s",
                SUBTITLE_RENDER_HARD_TIMEOUT_ENV,
                raw,
                SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS,
            )
            return SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS
        if configured < MIN_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS:
            logger.warning(
                "%s=%s is below the safe floor; using %s",
                SUBTITLE_RENDER_HARD_TIMEOUT_ENV,
                configured,
                MIN_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS,
            )
            return MIN_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS
        return configured

    def _subtitle_render_timeout_seconds(self, current_step: Mapping[str, Any]) -> int:
        """Freeze one timeout budget at dispatch; never probe in the watchdog loop."""

        base_timeout = self._configured_subtitle_render_timeout_seconds()
        source_video_path = str(current_step.get("source_video_path") or "").strip()
        probe = getattr(self.project_service, "probe_media_duration", None)
        if not source_video_path or not callable(probe):
            return base_timeout
        try:
            duration_seconds = float(probe(source_video_path) or 0)
        except (TypeError, ValueError, OSError):
            duration_seconds = 0.0
        if duration_seconds <= 0:
            return base_timeout
        # HyperFrames itself may occupy up to 600 seconds; leave an additional
        # duration-scaled budget for software FFmpeg composition and persistence.
        return max(base_timeout, int(duration_seconds * 8 + 300))

    def _hard_timeout_seconds(self, item: dict[str, Any], task: Any) -> int:
        task_type = str(getattr(task, "task_type", "") or "")
        if task_type == "subtitle_render":
            context = getattr(task, "context", None)
            frozen_timeout = (context or {}).get("workflow_hard_timeout_seconds") if isinstance(context, dict) else None
            try:
                resolved_timeout = int(frozen_timeout)
            except (TypeError, ValueError):
                resolved_timeout = 0
            if resolved_timeout >= MIN_SUBTITLE_RENDER_HARD_TIMEOUT_SECONDS:
                return resolved_timeout
            return self._configured_subtitle_render_timeout_seconds()
        if task_type == "tts_v2_library_clone":
            return TTS_V2_HARD_TIMEOUT_SECONDS
        if task_type == "metahuman_generate":
            audio_seconds = 0.0
            step2: Mapping[str, Any] = {}
            try:
                project = self.project_service.get_project(item["project_name"], item["user_id"])
                step2 = (project.get("steps") or {}).get("step2_tts") or {}
                audio_seconds = float(step2.get("generated_duration") or 0)
            except (TypeError, ValueError):
                audio_seconds = 0.0
            if audio_seconds <= 0:
                audio_path = str(step2.get("project_audio_path") or "").strip() if isinstance(step2, dict) else ""
                probe = getattr(self.project_service, "probe_media_duration", None)
                if audio_path and callable(probe):
                    try:
                        audio_seconds = float(probe(audio_path) or 0)
                    except (TypeError, ValueError, OSError):
                        audio_seconds = 0.0
            return max(int(audio_seconds * 5), 600)
        return DEFAULT_HARD_TIMEOUT_SECONDS

    @staticmethod
    def _task_failure_code(task: Any, error: str) -> str:
        context = getattr(task, "context", None)
        raw_code = str((context or {}).get("error_code") or "") if isinstance(context, dict) else ""
        combined = f"{raw_code} {error} {getattr(task, 'error', '')}".lower()
        if (
            "contentsafetyviolation" in combined
            or "content_safety_violation" in combined
            or "内容安全检测未通过" in combined
            or "内容安全违规" in combined
        ):
            return "CONTENT_SAFETY_VIOLATION"
        return raw_code.strip().upper() or "TASK_FAILED"

    @staticmethod
    def _legal_acceptance_required(user_id: str) -> bool:
        from app.services.legal_consent_service import get_legal_consent_service

        return bool(get_legal_consent_service().get_status(user_id).get("acceptance_required"))

    @staticmethod
    def _sensitive_consent_required(user_id: str) -> bool:
        return sensitive_consent_required_for_user(user_id)

    def _sensitive_consent_required_for_item(self, item: Mapping[str, Any]) -> bool:
        return (
            int(item.get("current_step") or 0) in {2, 3}
            and self._sensitive_consent_required(str(item.get("user_id") or ""))
        )


_orchestrator: WorkflowOrchestrator | None = None
_scheduler_stop = threading.Event()
_scheduler_thread: threading.Thread | None = None


def get_workflow_orchestrator() -> WorkflowOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        from app.api.deps import get_project_service, get_task_manager

        _orchestrator = WorkflowOrchestrator(WorkflowRepository(), get_task_manager(), get_project_service())
    return _orchestrator


def start_workflow_scheduler(interval_seconds: float = 3.0) -> None:
    global _scheduler_thread
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return
    _scheduler_stop.clear()

    def loop() -> None:
        while not _scheduler_stop.is_set():
            try:
                get_workflow_orchestrator().reconcile_once()
            except Exception:
                # A later cycle retries; product task failures stay in their own
                # durable item/task records instead of killing the scheduler.
                logger.exception("workflow reconciler cycle failed")
            _scheduler_stop.wait(max(float(interval_seconds), 1.0))

    _scheduler_thread = threading.Thread(target=loop, name="workflow-reconciler", daemon=True)
    _scheduler_thread.start()


def stop_workflow_scheduler() -> None:
    global _scheduler_thread
    _scheduler_stop.set()
    if _scheduler_thread is not None:
        _scheduler_thread.join(timeout=5)
    _scheduler_thread = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def run_subtitle_keyword_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Extract Step5 keywords as a real IO task and persist them for render."""

    from app.api.deps import get_project_service, get_subtitle_service, try_resolve_user_file_path

    project_name = str(payload.get("project_name") or "").strip()
    user_id = normalize_user_id(payload.get("user_id"))
    project_service = get_project_service()
    project = project_service.get_project(project_name, user_id)
    step5 = (project.get("steps") or {}).get("step5_subtitle") or {}
    srt_path = try_resolve_user_file_path(
        str(step5.get("source_srt_path") or ""),
        user_id,
        label="Workflow subtitle SRT",
    )
    if srt_path is None or not Path(srt_path).exists():
        raise FileNotFoundError("字幕 SRT 不存在，无法提取关键词")
    subtitle_service = get_subtitle_service()
    text = subtitle_service._extract_full_text_from_srt(Path(srt_path))
    keywords = list(subtitle_service.extract_keywords_from_text(text) or []) if str(text or "").strip() else []
    style = dict(step5.get("style") or {}) if isinstance(step5.get("style"), dict) else {}
    style["keywords"] = keywords
    project_service.update_step(
        project_name,
        "step5_subtitle",
        {
            "completed": False,
            "status": "ready",
            "task_id": "",
            "keyword_task_id": task_id,
            "style": style,
            "keywords": keywords,
        },
        user_id,
    )
    return {"keywords": keywords, "srt_path": str(srt_path)}
