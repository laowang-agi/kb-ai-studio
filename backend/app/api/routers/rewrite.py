"""Rewrite endpoints."""

import logging
import re
import uuid
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import (
    get_current_user_id,
    get_project_service,
    get_rewrite_service,
    get_task_manager,
)
from app.api.schemas.rewrite import RewriteRequest, SaveTemplateRequest
from app.api.schemas.task import TaskCreated
from app.api.task_manager import task_log
from app.api.task_registry import register_task_handler
from app.core.user_context import DEFAULT_USER_ID


router = APIRouter()
logger = logging.getLogger(__name__)

_TOPIC_STEP_KEY = "step1_copywriting"
_TOPIC_PURPOSES = {"topic_ideas", "topic_copy"}
_TOPIC_TASK_FIELDS = {
    "topic_ideas": (
        "topic_ideas_task_id",
        "topic_ideas_generation_token",
        "ideasTaskId",
        "ideasGenerationToken",
    ),
    "topic_copy": (
        "topic_copy_task_id",
        "topic_copy_generation_token",
        "copyTaskId",
        "copyGenerationToken",
    ),
}


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _load_project_step(
    project_name: str,
    step_key: str,
    user_id: str,
) -> dict[str, Any]:
    project = get_project_service().get_project(project_name, user_id)
    steps = _as_dict(project.get("steps"))
    return _as_dict(steps.get(step_key))


def _task_output_text(result: Any) -> str:
    if isinstance(result, dict):
        return str(result.get("text") or result.get("content") or "").strip()
    return str(result or "").strip()


def _parse_topic_ideas(value: Any) -> list[str]:
    """Parse the same numbered-line response accepted by the PC client."""

    text = _task_output_text(value)
    ideas: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        line = re.sub(r"^\s*[0-9]+[.、)：:）]\s*", "", line)
        line = re.sub(r"^[-*]\s*", "", line).strip()
        if line:
            ideas.append(line)
        if len(ideas) >= 5:
            break
    return ideas


def _release_mobile_active_task(
    step: dict[str, Any],
    *,
    purpose: str,
    task_id: str,
    generation_token: str,
) -> tuple[Any, bool]:
    active_value = step.get("mobile_active_task")
    active = _as_dict(active_value)
    if not active:
        return None, True
    token_matches = (
        not str(active.get("generation_token") or "").strip()
        or str(active.get("generation_token") or "").strip() == generation_token
    )
    if (
        str(active.get("task_id") or "").strip() == task_id
        and str(active.get("task_type") or "").strip() == purpose
        and token_matches
    ):
        return None, True
    return active_value, False


def _build_topic_processing_updates(
    step: dict[str, Any],
    *,
    purpose: str,
    task_id: str,
    generation_token: str,
    project_name: str,
    step_key: str,
) -> dict[str, Any]:
    topic = _as_dict(step.get("topic"))
    common: dict[str, Any] = {
        "method": "topic",
        "original_text": "",
        "rewrite_text": "",
        "platform": "",
        "extract_status": "skipped",
        "rewrite_status": "skipped",
        "status": "pending",
        "completed": False,
        "error_message": "",
        "mobile_task_error": "",
        "mobile_active_task": {
            "task_id": task_id,
            "task_type": purpose,
            "generation_token": generation_token,
            "draft_id": f"{project_name}:{step_key}",
            "step": step_key,
            "project_name": project_name,
        },
    }
    # PC keeps the currently selected final source until a topic copy succeeds.
    # If the current final source already is topic, clearing generatedCopy also
    # clears that selected result; other source drafts remain available.
    if str(step.get("final_copy_source") or "").strip() == "topic":
        common.update(
            {
                "final_copy_source": "topic",
                "final_copy_text": "",
            }
        )
    if purpose == "topic_ideas":
        return {
            **common,
            "topic": {
                **topic,
                "ideas": [],
                "selectedIdea": "",
                "generatedCopy": "",
                "ideasStatus": "processing",
                "copyStatus": "idle",
                "ideasError": "",
                "copyError": "",
                "ideasTaskId": task_id,
                "copyTaskId": None,
                "ideasGenerationToken": generation_token,
                "copyGenerationToken": None,
            },
            "topic_ideas": [],
            "selected_topic_idea": "",
            "topic_generated_copy": "",
            "topic_ideas_task_id": task_id,
            "topic_copy_task_id": None,
            "topic_ideas_generation_token": generation_token,
            "topic_copy_generation_token": None,
        }
    return {
        **common,
        "topic": {
            **topic,
            "generatedCopy": "",
            "copyStatus": "processing",
            "copyError": "",
            "copyTaskId": task_id,
            "copyGenerationToken": generation_token,
        },
        "topic_generated_copy": "",
        "topic_copy_task_id": task_id,
        "topic_copy_generation_token": generation_token,
    }


def _build_topic_success_updates(
    step: dict[str, Any],
    *,
    purpose: str,
    task_id: str,
    generation_token: str,
    result: Any,
) -> dict[str, Any]:
    topic = _as_dict(step.get("topic"))
    next_mobile_active, released_mobile_task = _release_mobile_active_task(
        step,
        purpose=purpose,
        task_id=task_id,
        generation_token=generation_token,
    )
    next_mobile_error = (
        "" if released_mobile_task else str(step.get("mobile_task_error") or "")
    )
    if purpose == "topic_ideas":
        ideas = _parse_topic_ideas(result)
        if not ideas:
            raise ValueError("No candidate topics were returned")
        return {
            "topic": {
                **topic,
                "ideas": ideas,
                "selectedIdea": ideas[0],
                "generatedCopy": "",
                "ideasStatus": "success",
                "copyStatus": "idle",
                "ideasError": "",
                "copyError": "",
                "ideasTaskId": None,
                "copyTaskId": None,
                "ideasGenerationToken": None,
                "copyGenerationToken": None,
            },
            "topic_ideas": ideas,
            "selected_topic_idea": ideas[0],
            "topic_generated_copy": "",
            "topic_ideas_task_id": None,
            "topic_copy_task_id": None,
            "topic_ideas_generation_token": None,
            "topic_copy_generation_token": None,
            "mobile_active_task": next_mobile_active,
            "mobile_task_error": next_mobile_error,
            "error_message": "",
            "status": "pending",
            "completed": False,
        }

    generated_copy = _task_output_text(result)
    if not generated_copy:
        raise ValueError("The generated copy is empty")
    return {
        "method": "topic",
        "topic": {
            **topic,
            "generatedCopy": generated_copy,
            "copyStatus": "success",
            "copyError": "",
            "copyTaskId": None,
            "copyGenerationToken": None,
        },
        "topic_generated_copy": generated_copy,
        "topic_copy_task_id": None,
        "topic_copy_generation_token": None,
        "final_copy_source": "topic",
        "final_copy_text": generated_copy,
        "original_text": generated_copy,
        "rewrite_text": "",
        "platform": "",
        "extract_status": "skipped",
        "rewrite_status": "skipped",
        "mobile_active_task": next_mobile_active,
        "mobile_task_error": next_mobile_error,
        "error_message": "",
        "status": "completed",
        "completed": True,
    }


def _build_topic_failure_updates(
    step: dict[str, Any],
    *,
    purpose: str,
    task_id: str,
    generation_token: str,
    error_message: str,
) -> dict[str, Any]:
    topic = _as_dict(step.get("topic"))
    next_mobile_active, released_mobile_task = _release_mobile_active_task(
        step,
        purpose=purpose,
        task_id=task_id,
        generation_token=generation_token,
    )
    (
        task_field,
        token_field,
        nested_task_field,
        nested_token_field,
    ) = _TOPIC_TASK_FIELDS[purpose]
    status_field = "ideasStatus" if purpose == "topic_ideas" else "copyStatus"
    error_field = "ideasError" if purpose == "topic_ideas" else "copyError"
    return {
        "topic": {
            **topic,
            status_field: "error",
            error_field: error_message,
            nested_task_field: None,
            nested_token_field: None,
        },
        task_field: None,
        token_field: None,
        "mobile_active_task": next_mobile_active,
        "mobile_task_error": (
            error_message
            if released_mobile_task
            else str(step.get("mobile_task_error") or "")
        ),
        "error_message": error_message,
        "status": "pending",
        "completed": False,
    }


def _compare_and_update_topic_task(
    *,
    project_name: str,
    step_key: str,
    purpose: str,
    task_id: str,
    generation_token: str,
    user_id: str,
    update_builder: Callable[[dict[str, Any]], dict[str, Any]],
) -> bool:
    """Merge a task result only while this exact generation still owns the step."""

    (
        task_field,
        token_field,
        nested_task_field,
        nested_token_field,
    ) = _TOPIC_TASK_FIELDS[purpose]
    project_service = get_project_service()
    # Including the current nested topic object in the CAS prevents a browser
    # save between our read and write from being replaced by a stale snapshot.
    # A few quick retries merge against that newer snapshot without relaxing
    # task/token ownership.
    for _attempt in range(4):
        step = _load_project_step(project_name, step_key, user_id)
        topic = _as_dict(step.get("topic"))
        nested_token = str(topic.get(nested_token_field) or "")
        if (
            str(step.get(task_field) or "") != task_id
            or str(step.get(token_field) or "") != generation_token
            or str(topic.get(nested_task_field) or "") != task_id
            # Older PC clients rewrote the nested topic object without the
            # mobile generation token while preserving the authoritative flat
            # task/token pair. Accept a missing nested token, but never a
            # conflicting one.
            or (nested_token and nested_token != generation_token)
        ):
            return False
        expected_fields = {
            task_field: task_id,
            token_field: generation_token,
            "topic": step.get("topic"),
        }
        updated, _project = project_service.compare_and_update_step(
            project_name,
            step_key,
            expected_fields=expected_fields,
            updates=update_builder(step),
            user_id=user_id,
        )
        if updated:
            return True
    return False


def _persist_topic_task_success(
    *,
    project_name: str,
    step_key: str,
    purpose: str,
    task_id: str,
    generation_token: str,
    user_id: str,
    result: Any,
) -> bool:
    return _compare_and_update_topic_task(
        project_name=project_name,
        step_key=step_key,
        purpose=purpose,
        task_id=task_id,
        generation_token=generation_token,
        user_id=user_id,
        update_builder=lambda step: _build_topic_success_updates(
            step,
            purpose=purpose,
            task_id=task_id,
            generation_token=generation_token,
            result=result,
        ),
    )


def _persist_topic_task_failure(
    *,
    project_name: str,
    step_key: str,
    purpose: str,
    task_id: str,
    generation_token: str,
    user_id: str,
    error_message: str,
) -> bool:
    return _compare_and_update_topic_task(
        project_name=project_name,
        step_key=step_key,
        purpose=purpose,
        task_id=task_id,
        generation_token=generation_token,
        user_id=user_id,
        update_builder=lambda step: _build_topic_failure_updates(
            step,
            purpose=purpose,
            task_id=task_id,
            generation_token=generation_token,
            error_message=error_message,
        ),
    )


@register_task_handler("rewrite", queue_name="io")
def _run_rewrite_text_task(
    text: str,
    *,
    template: str = "",
    model: str = "",
    user_id: str = DEFAULT_USER_ID,
    purpose: str = "",
    generation_token: str = "",
    project_name: str = "",
    step_key: str = _TOPIC_STEP_KEY,
    persisted_task_id: str = "",
) -> dict:
    resolved_purpose = str(purpose or "").strip()
    if resolved_purpose and resolved_purpose not in _TOPIC_PURPOSES:
        raise ValueError(f"Unsupported rewrite purpose: {resolved_purpose}")
    resolved_project_name = str(project_name or "").strip()
    resolved_step_key = str(step_key or _TOPIC_STEP_KEY).strip()
    resolved_task_id = str(persisted_task_id or "").strip()
    resolved_token = str(generation_token or "").strip()
    should_persist = bool(
        resolved_purpose
        and resolved_project_name
        and resolved_task_id
        and resolved_token
    )

    try:
        input_chars = len(str(text or ""))
        task_log(
            "开始",
            f"文案生成开始，输入字数={input_chars}",
            fields={"input_chars": input_chars, "model": str(model or "")},
            progress=0.05,
            progress_visible=True,
        )
        result = get_rewrite_service().rewrite_text(
            text,
            template=template,
            model=model,
            user_id=user_id,
        )
        # Validate stage-specific output before the task can be reported as
        # completed. Empty output is persisted as an error instead of leaving
        # the project stuck in a processing state.
        if resolved_purpose == "topic_ideas" and not _parse_topic_ideas(result):
            raise ValueError("No candidate topics were returned")
        if resolved_purpose == "topic_copy" and not _task_output_text(result):
            raise ValueError("The generated copy is empty")
        if should_persist:
            _persist_topic_task_success(
                project_name=resolved_project_name,
                step_key=resolved_step_key,
                purpose=resolved_purpose,
                task_id=resolved_task_id,
                generation_token=resolved_token,
                user_id=user_id,
                result=result,
            )
        output_text = _task_output_text(result)
        output_chars = len(output_text)
        task_log(
            "完成",
            f"文案生成完成，输出字数={output_chars}",
            fields={"input_chars": input_chars, "output_chars": output_chars},
            progress=0.95,
            progress_visible=True,
        )
        return result
    except Exception as exc:
        if should_persist:
            try:
                _persist_topic_task_failure(
                    project_name=resolved_project_name,
                    step_key=resolved_step_key,
                    purpose=resolved_purpose,
                    task_id=resolved_task_id,
                    generation_token=resolved_token,
                    user_id=user_id,
                    error_message=str(exc) or "Rewrite task failed",
                )
            except Exception:
                logger.exception(
                    "Failed to persist rewrite topic task error",
                    extra={
                        "project_name": resolved_project_name,
                        "step_key": resolved_step_key,
                        "purpose": resolved_purpose,
                        "task_id": resolved_task_id,
                    },
                )
        raise


@router.post("/rewrite", response_model=TaskCreated, status_code=202)
def rewrite_text(req: RewriteRequest, request: Request):
    tm = get_task_manager()
    user_id = get_current_user_id(request)
    project_name = str(req.project_name or "").strip()
    step_key = str(req.step_key or _TOPIC_STEP_KEY).strip()
    purpose = str(req.purpose or "").strip()
    if purpose and not project_name:
        raise HTTPException(
            status_code=400,
            detail="project_name is required for a persisted topic task",
        )
    if purpose and step_key != _TOPIC_STEP_KEY:
        raise HTTPException(
            status_code=400,
            detail=f"{purpose} can only update {_TOPIC_STEP_KEY}",
        )

    task_context = {
        "user_id": user_id,
        "project_name": project_name,
        "step_key": step_key,
        "message": "正在生成文案",
    }
    submit_kwargs: dict[str, Any] = {
        "template": req.template,
        "model": req.model,
        "user_id": user_id,
    }
    if purpose:
        task_id = uuid.uuid4().hex[:12]
        generation_token = str(req.generation_token or "").strip() or task_id
        task_context.update(
            {
                "purpose": purpose,
                "generation_token": generation_token,
                # The handler clears its task/token on failure by contract.
                # Retrying that same cleared generation could only produce an
                # unowned result, so persisted topic tasks are single-attempt.
                "max_attempts": 1,
            }
        )
        submit_kwargs.update(
            {
                "purpose": purpose,
                "generation_token": generation_token,
                "project_name": project_name,
                "step_key": step_key,
                "persisted_task_id": task_id,
            }
        )
        current_step = _load_project_step(project_name, step_key, user_id)
        get_project_service().update_step(
            project_name,
            step_key,
            _build_topic_processing_updates(
                current_step,
                purpose=purpose,
                task_id=task_id,
                generation_token=generation_token,
                project_name=project_name,
                step_key=step_key,
            ),
            user_id,
            protect_managed_topic_task=False,
        )
        try:
            submitted_task_id = tm.submit(
                "rewrite",
                _run_rewrite_text_task,
                req.text,
                task_context=task_context,
                task_id_override=task_id,
                **submit_kwargs,
            )
        except Exception as exc:
            _persist_topic_task_failure(
                project_name=project_name,
                step_key=step_key,
                purpose=purpose,
                task_id=task_id,
                generation_token=generation_token,
                user_id=user_id,
                error_message=str(exc) or "Rewrite task submission failed",
            )
            raise
        if submitted_task_id != task_id:
            _persist_topic_task_failure(
                project_name=project_name,
                step_key=step_key,
                purpose=purpose,
                task_id=task_id,
                generation_token=generation_token,
                user_id=user_id,
                error_message="Task manager returned an unexpected task id",
            )
            raise RuntimeError("rewrite task manager returned an unexpected task id")
    else:
        task_id = tm.submit(
            "rewrite",
            _run_rewrite_text_task,
            req.text,
            task_context=task_context,
            **submit_kwargs,
        )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="rewrite",
            project_name=project_name,
            step_key=step_key,
        ).model_dump(),
    )


@router.post("/rewrite/stream")
def rewrite_text_stream(req: RewriteRequest, request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)

    def event_generator():
        for chunk in svc.rewrite_text_stream(
            req.text,
            template=req.template,
            model=req.model,
            user_id=user_id,
        ):
            yield f"data: {chunk}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
    )


@router.get("/rewrite/templates")
def list_templates(request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)
    return {"templates": svc.list_templates(user_id)}


@router.get("/rewrite/templates/{name}")
def get_template(name: str, request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)
    content = svc.load_template(name, user_id)
    if not content:
        return JSONResponse(status_code=404, content={"detail": "模板不存在"})
    return {"name": name, "content": content}


@router.post("/rewrite/templates")
def save_template(req: SaveTemplateRequest, request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)
    success, message = svc.save_template(req.name, req.content, user_id)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {"message": message}


@router.post("/rewrite/templates/system-default/restore")
def restore_system_template(request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)
    content = svc.reset_system_template(user_id)
    return {"message": "ok", "name": "系统默认模板", "content": content}


@router.delete("/rewrite/templates/{name}")
def delete_template(name: str, request: Request):
    svc = get_rewrite_service()
    user_id = get_current_user_id(request)
    success, message = svc.delete_template(name, user_id)
    if not success:
        status_code = 400 if message == "不能删除系统默认模板" else 404
        raise HTTPException(status_code=status_code, detail=message)
    return {"message": message}
