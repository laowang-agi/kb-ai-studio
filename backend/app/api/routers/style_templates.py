from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_current_user_id, get_task_manager
from app.api.schemas.style_templates import (
    AnalyzeStyleTemplateRequest,
    AnalyzeStyleTemplateResponse,
    DeleteStyleTemplateResponse,
    SaveStyleTemplateRequest,
    SaveStyleTemplateResponse,
    StyleTemplate,
    StyleTemplateListResponse,
)
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.services.style_analysis_service import StyleAnalysisService
from app.services.style_template_service import StyleTemplateService

router = APIRouter(prefix="/api/style-templates", tags=["style-templates"])

style_template_service = StyleTemplateService()
style_analysis_service = StyleAnalysisService()


@register_task_handler("style_template_analyze", queue_name="gpu")
def _run_style_template_analyze_task(source_link: str, user_id: str) -> dict:
    return style_analysis_service.analyze_link(
        source_link,
        user_id,
        progress_callback=lambda progress, message: task_log(
            "风格分析",
            message,
            progress=progress,
            progress_visible=True,
        ),
    )


@router.get("", response_model=StyleTemplateListResponse)
async def list_style_templates(request: Request):
    try:
        user_id = get_current_user_id(request)
        templates = style_template_service.list_templates(user_id)
        return StyleTemplateListResponse(templates=templates)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list style templates: {str(e)}") from e


@router.post("/analyze", response_model=AnalyzeStyleTemplateResponse)
async def analyze_style_template(payload: AnalyzeStyleTemplateRequest, request: Request):
    try:
        user_id = get_current_user_id(request)
        result = await run_in_threadpool(style_analysis_service.analyze_link, payload.sourceLink, user_id)
        return AnalyzeStyleTemplateResponse(
            success=True,
            prompt=result["prompt"],
            sourceText=result["sourceText"],
            platform=result["platform"],
            model=result["model"],
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to analyze style template: {str(e)}") from e


@router.post("/analyze-task", response_model=TaskCreated, status_code=202)
async def analyze_style_template_task(payload: AnalyzeStyleTemplateRequest, request: Request):
    try:
        user_id = get_current_user_id(request)
        task_id = get_task_manager().submit(
            "style_template_analyze",
            _run_style_template_analyze_task,
            payload.sourceLink,
            user_id,
            task_context={
                "user_id": user_id,
                "message": "正在提取并解析风格",
            },
        )
        return TaskCreated(task_id=task_id, status="pending", task_type="style_template_analyze")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to submit style analyze task: {str(e)}") from e


@router.get("/{template_id}", response_model=StyleTemplate)
async def get_style_template(template_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        template = style_template_service.get_template(template_id, user_id)
        if not template:
            raise HTTPException(status_code=404, detail="Style template not found")
        return StyleTemplate(**template)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get style template: {str(e)}") from e


@router.post("", response_model=SaveStyleTemplateResponse)
async def save_style_template(payload: SaveStyleTemplateRequest, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message, template = style_template_service.save_template(payload.template.model_dump(), user_id)
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return SaveStyleTemplateResponse(success=True, message=message, template=template)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save style template: {str(e)}") from e


@router.delete("/{template_id}", response_model=DeleteStyleTemplateResponse)
async def delete_style_template(template_id: str, request: Request):
    try:
        user_id = get_current_user_id(request)
        success, message = style_template_service.delete_template(template_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteStyleTemplateResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete style template: {str(e)}") from e
