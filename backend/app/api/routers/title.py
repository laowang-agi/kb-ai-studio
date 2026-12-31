"""Title/topic generation routes."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import get_current_user_id, get_task_manager, get_title_service
from app.api.schemas.rewrite import SaveTemplateRequest
from app.api.schemas.task import TaskCreated
from app.api.schemas.title import TitleRequest
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.core.user_context import DEFAULT_USER_ID

router = APIRouter()


@register_task_handler("title", queue_name="io")
def _run_generate_title_task(
    text: str,
    *,
    template: str = "",
    model: str = "",
    user_id: str = DEFAULT_USER_ID,
) -> dict:
    task_log("准备生成", "正在准备文案和标题要求", progress=0.10, progress_visible=True)
    task_log("生成标题", "正在生成标题和选题", progress=0.30, progress_visible=True)
    result = get_title_service().generate_title_topic(
        text,
        template=template,
        model=model,
        user_id=user_id,
    )
    task_log("整理标题", "标题生成完成，正在整理结果", progress=0.94, progress_visible=True)
    return result


@router.post("/title", response_model=TaskCreated, status_code=202)
def generate_title(req: TitleRequest, request: Request):
    tm = get_task_manager()
    user_id = get_current_user_id(request)
    task_id = tm.submit(
        "title",
        _run_generate_title_task,
        req.text,
        task_context={
            "user_id": user_id,
            "project_name": str(req.project_name or ""),
            "step_key": str(req.step_key or "step1_copywriting"),
            "message": "正在生成标题和选题",
        },
        template=req.template,
        model=req.model,
        user_id=user_id,
    )
    return JSONResponse(
        status_code=202,
        content=TaskCreated(
            task_id=task_id,
            status="pending",
            task_type="title",
            project_name=str(req.project_name or ""),
            step_key=str(req.step_key or "step1_copywriting"),
        ).model_dump(),
    )


@router.post("/title/stream")
def generate_title_stream(req: TitleRequest, request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)

    def event_generator():
        for chunk in svc.generate_title_topic_stream(req.text, template=req.template, model=req.model, user_id=user_id):
            yield f"data: {chunk}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/title/templates")
def list_templates(request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)
    return {"templates": svc.list_templates(user_id)}


@router.get("/title/templates/{name}")
def get_template(name: str, request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)
    content = svc.load_template(name, user_id)
    if not content:
        return JSONResponse(status_code=404, content={"detail": "模板不存在"})
    return {"name": name, "content": content}


@router.post("/title/templates")
def save_template(req: SaveTemplateRequest, request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)
    success, message = svc.save_template(req.name, req.content, user_id)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {"message": message}


@router.post("/title/templates/system-default/restore")
def restore_system_template(request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)
    content = svc.reset_system_template(user_id)
    return {"message": "ok", "name": "系统默认模板", "content": content}


@router.delete("/title/templates/{name}")
def delete_template(name: str, request: Request):
    svc = get_title_service()
    user_id = get_current_user_id(request)
    success, message = svc.delete_template(name, user_id)
    if not success:
        status_code = 400 if message == "不能删除系统默认模板" else 404
        raise HTTPException(status_code=status_code, detail=message)
    return {"message": message}
