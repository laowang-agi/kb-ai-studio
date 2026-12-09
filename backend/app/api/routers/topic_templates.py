"""Topic template CRUD routes."""

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.api.deps import get_current_user_id
from app.api.schemas.rewrite import SaveTemplateRequest
from app.services.topic_service import get_topic_service

router = APIRouter()


@router.get("/topic/templates")
def list_templates(
    request: Request,
    template_type: str = Query("ideas", alias="type"),
):
    svc = get_topic_service()
    user_id = get_current_user_id(request)
    return {"templates": svc.list_templates(user_id, template_type)}


@router.get("/topic/templates/{name}")
def get_template(
    name: str,
    request: Request,
    template_type: str = Query("ideas", alias="type"),
):
    svc = get_topic_service()
    user_id = get_current_user_id(request)
    content = svc.load_template(name, user_id, template_type)
    if not content:
        return JSONResponse(status_code=404, content={"detail": "模板不存在"})
    return {"name": name, "content": content}


@router.post("/topic/templates")
def save_template(
    req: SaveTemplateRequest,
    request: Request,
    template_type: str = Query("ideas", alias="type"),
):
    svc = get_topic_service()
    user_id = get_current_user_id(request)
    success, message = svc.save_template(req.name, req.content, user_id, template_type)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {"message": message}


@router.delete("/topic/templates/{name}")
def delete_template(
    name: str,
    request: Request,
    template_type: str = Query("ideas", alias="type"),
):
    svc = get_topic_service()
    user_id = get_current_user_id(request)
    success, message = svc.delete_template(name, user_id, template_type)
    if not success:
        status_code = 400 if message == "不能删除系统默认模板" else 404
        raise HTTPException(status_code=status_code, detail=message)
    return {"message": message}
