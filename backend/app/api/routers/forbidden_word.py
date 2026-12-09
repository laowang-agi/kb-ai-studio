"""Forbidden-word detection prompt template routes."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import get_current_user_id, get_forbidden_word_service, get_task_manager
from app.api.schemas.rewrite import SaveTemplateRequest
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.core.user_context import DEFAULT_USER_ID

router = APIRouter()


class DictionaryUpdateRequest(BaseModel):
    words: list[str]


class ForbiddenWordCheckRequest(BaseModel):
    text: str
    project_name: str = ""
    step_key: str = "step1_copywriting"
    model: str | None = None


@register_task_handler("forbidden_word_check", queue_name="io")
def _run_forbidden_word_check_task(
    text: str,
    *,
    user_id: str = DEFAULT_USER_ID,
    model: str | None = None,
) -> dict:
    task_log("准备检查", "正在准备文案和检查规则", progress=0.10, progress_visible=True)
    task_log("检查文案", "正在检查文案中的风险词", progress=0.30, progress_visible=True)
    result = get_forbidden_word_service().check_text(text, user_id=user_id, model=model)
    task_log("整理结果", "检查完成，正在整理风险提示", progress=0.94, progress_visible=True)
    return result


@router.get("/forbidden-word/templates")
def list_templates(request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    return {"templates": svc.list_templates(user_id)}


@router.get("/forbidden-word/templates/{name}")
def get_template(name: str, request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    content = svc.load_template(name, user_id)
    if not content:
        return JSONResponse(status_code=404, content={"detail": "模板不存在"})
    return {"name": name, "content": content}


@router.post("/forbidden-word/templates")
def save_template(req: SaveTemplateRequest, request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    success, message = svc.save_template(req.name, req.content, user_id)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {"message": message}


@router.post("/forbidden-word/check", response_model=TaskCreated, status_code=202)
def check_forbidden_words(req: ForbiddenWordCheckRequest, request: Request):
    """对最终文案做违禁词检查，走 task_manager 异步执行。"""
    tm = get_task_manager()
    user_id = get_current_user_id(request)
    task_id = tm.submit(
        "forbidden_word_check",
        _run_forbidden_word_check_task,
        req.text,
        task_context={
            "user_id": user_id,
            "project_name": str(req.project_name or ""),
            "step_key": str(req.step_key or "step1_copywriting"),
            "message": "正在检查违禁词",
        },
        user_id=user_id,
        model=req.model,
    )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="forbidden_word_check",
            project_name=str(req.project_name or ""),
            step_key=str(req.step_key or "step1_copywriting"),
        ).model_dump(),
    )


@router.post("/forbidden-word/templates/system-default/restore")
def restore_system_template(request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    content = svc.reset_system_template(user_id)
    return {"message": "ok", "name": "系统默认模板", "content": content}


@router.delete("/forbidden-word/templates/{name}")
def delete_template(name: str, request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    success, message = svc.delete_template(name, user_id)
    if not success:
        status_code = 400 if message == "不能删除系统默认模板" else 404
        raise HTTPException(status_code=status_code, detail=message)
    return {"message": message}


@router.get("/forbidden-word/dictionary")
def list_dictionary(request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    return {"words": svc.list_words(user_id)}


@router.post("/forbidden-word/dictionary")
def update_dictionary(req: DictionaryUpdateRequest, request: Request):
    svc = get_forbidden_word_service()
    user_id = get_current_user_id(request)
    words = svc.replace_words(req.words, user_id)
    return {"words": words}
