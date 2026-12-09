"""Translation routes."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import get_current_user_id, get_task_manager, get_translation_service
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.core.user_context import DEFAULT_USER_ID

router = APIRouter()


class TranslateRequest(BaseModel):
    text: str
    target_language_code: str
    project_name: str = ""
    step_key: str = "step1_copywriting"
    model: str | None = None


@register_task_handler("translate", queue_name="io")
def _run_translate_task(
    text: str,
    target_language_code: str,
    *,
    model: str | None = None,
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    task_log("准备翻译", "正在检查原文和目标语言", progress=0.10, progress_visible=True)
    task_log("翻译文案", "正在翻译文案内容", progress=0.30, progress_visible=True)
    result = get_translation_service().translate_text(text, target_language_code, model=model, user_id=user_id)
    task_log("整理译文", "翻译完成，正在整理译文", progress=0.94, progress_visible=True)
    return result


@router.get("/translate/target-languages")
def list_target_languages():
    svc = get_translation_service()
    return {"languages": svc.list_target_languages()}


@router.post("/translate", response_model=TaskCreated, status_code=202)
def translate(req: TranslateRequest, request: Request):
    svc = get_translation_service()
    target_entry = svc.get_target_entry(req.target_language_code)
    if not target_entry:
        raise HTTPException(status_code=400, detail=f"不支持的目标语言: {req.target_language_code}")
    target_name = str(target_entry.get("name") or req.target_language_code)
    task_message = f"正在翻译为{target_name}"
    tm = get_task_manager()
    user_id = get_current_user_id(request)
    task_id = tm.submit(
        "translate",
        _run_translate_task,
        req.text,
        req.target_language_code,
        task_context={
            "user_id": user_id,
            "project_name": str(req.project_name or ""),
            "step_key": str(req.step_key or "step1_copywriting"),
            "message": task_message,
        },
        model=req.model,
        user_id=user_id,
    )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="translate",
            project_name=str(req.project_name or ""),
            step_key=str(req.step_key or "step1_copywriting"),
        ).model_dump(),
    )
