"""Benchmark API router."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request

from app.api.deps import get_current_user_id, get_task_manager
from app.api.schemas.benchmark_schemas import (
    AccountInfo,
    AccountVideosRequest,
    AccountVideosResponse,
    AuthorInfo,
    BenchmarkLibraryListResponse,
    DeleteBenchmarkLibraryResponse,
    MusicInfo,
    SaveBenchmarkLibraryRequest,
    SaveBenchmarkLibraryResponse,
    VideoInfo,
    VideoMediaInfo,
    VideoStatistics,
)
from app.api.schemas.task import TaskCreated
from app.api.task_registry import register_task_handler
from app.api.task_manager import task_log
from app.core.business_logging import get_business_logger, log_error, log_step
from app.core.local_db import get_connection
from app.core.sensitive_crypto import decrypt_sensitive_text
from app.services.benchmark_library_service import BenchmarkLibraryService
from app.services.benchmark_service import BenchmarkService


router = APIRouter(prefix="/api/benchmark", tags=["账号对标"])

benchmark_service = BenchmarkService()
benchmark_library_service = BenchmarkLibraryService()
logger = get_business_logger(__name__)

DOUYIN_ACCOUNT_AUTH_REQUIRED_MESSAGE = (
    "获取目标主页数据，必须先在「发布账号管理」中新增并扫码授权一个抖音账号。"
)


async def shutdown_benchmark_service() -> None:
    await benchmark_service.close()


def _storage_state_to_cookie_header(storage_state_json: str) -> str:
    try:
        storage_state = json.loads(storage_state_json or "{}")
    except json.JSONDecodeError:
        return ""

    parts: list[str] = []
    seen: set[str] = set()
    for cookie in storage_state.get("cookies") or []:
        if not isinstance(cookie, dict):
            continue
        domain = str(cookie.get("domain") or "")
        name = str(cookie.get("name") or "").strip()
        value = str(cookie.get("value") or "")
        if not name or "douyin.com" not in domain:
            continue
        key = f"{name}="
        if key in seen:
            continue
        seen.add(key)
        parts.append(f"{name}={value}")
    return "; ".join(parts)


def _resolve_douyin_account_cookie(user_id: str) -> str:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT storage_state_json
            FROM publish_accounts
            WHERE user_id = ? AND platform = 'douyin' AND storage_state_json <> ''
            ORDER BY datetime(updated_at) DESC, datetime(created_at) DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
    if not row:
        return ""
    return _storage_state_to_cookie_header(decrypt_sensitive_text(row["storage_state_json"]))


def _inject_default_douyin_cookie(payload: dict, user_id: str) -> dict:
    next_payload = dict(payload)
    if str(next_payload.get("cookie") or "").strip():
        return next_payload
    cookie = _resolve_douyin_account_cookie(user_id)
    if cookie:
        next_payload["cookie"] = cookie
    return next_payload


def _resolve_request_or_account_cookie(request_cookie: str, user_id: str) -> str:
    cookie = str(request_cookie or "").strip()
    if cookie:
        return cookie
    return _resolve_douyin_account_cookie(user_id)


@register_task_handler("benchmark_account_videos", queue_name="io")
def _run_benchmark_account_videos_task(payload: dict):
    async def _runner():
        service = BenchmarkService()
        try:
            result = await asyncio.wait_for(
                service.get_account_videos(
                    url=payload["url"],
                    cookie=payload.get("cookie") or "",
                    max_pages=payload.get("max_pages") or 5,
                    earliest_date=payload.get("earliest_date"),
                    latest_date=payload.get("latest_date"),
                    tab=payload.get("tab") or "post",
                    progress_callback=lambda progress, message: task_log(
                        "主页获取",
                        message,
                        progress=progress,
                        progress_visible=True,
                    ),
                ),
                timeout=90,
            )
            account_data = result.get("account", {})
            account = AccountInfo(
                nickname=account_data.get("nickname", ""),
                unique_id=account_data.get("unique_id", ""),
                avatar=account_data.get("avatar", ""),
                follower_count=account_data.get("follower_count", 0),
                following_count=account_data.get("following_count", 0),
                total_favorited=account_data.get("total_favorited", 0),
                aweme_count=account_data.get("aweme_count", 0),
            )

            videos = []
            for v in result.get("videos", []):
                stat_data = v.get("statistics", {})
                author_data = v.get("author", {})
                video_data = v.get("video", {})
                music_data = v.get("music", {})

                videos.append(
                    VideoInfo(
                        aweme_id=v.get("aweme_id", ""),
                        desc=v.get("desc", ""),
                        create_time=v.get("create_time", 0),
                        create_date=v.get("create_date", ""),
                        statistics=VideoStatistics(
                            digg_count=stat_data.get("digg_count", 0),
                            comment_count=stat_data.get("comment_count", 0),
                            share_count=stat_data.get("share_count", 0),
                            play_count=stat_data.get("play_count", 0),
                            collect_count=stat_data.get("collect_count", 0),
                        ),
                        author=AuthorInfo(
                            sec_uid=author_data.get("sec_uid", ""),
                            nickname=author_data.get("nickname", ""),
                            unique_id=author_data.get("unique_id", ""),
                            avatar=author_data.get("avatar", ""),
                            follower_count=author_data.get("follower_count", 0),
                        ),
                        video=VideoMediaInfo(
                            duration=video_data.get("duration", 0),
                            width=video_data.get("width", 0),
                            height=video_data.get("height", 0),
                            video_url=video_data.get("video_url", ""),
                            cover_url=video_data.get("cover_url", ""),
                            dynamic_cover_url=video_data.get("dynamic_cover_url", ""),
                        ),
                        music=MusicInfo(
                            id=str(music_data.get("id", "")),
                            title=music_data.get("title", ""),
                            author=music_data.get("author", ""),
                            duration=music_data.get("duration", 0),
                            play_url=music_data.get("play_url", ""),
                        ),
                        is_ads=v.get("is_ads", False),
                        is_cloud_brand=v.get("is_cloud_brand", False),
                    ).model_dump()
                )

            task_log("主页就绪", "主页数据已整理完成", progress=0.97, progress_visible=True)
            return AccountVideosResponse(
                success=True,
                account=account,
                sec_user_id=result.get("sec_user_id", ""),
                total_videos=result.get("total_videos", 0),
                videos=videos,
            ).model_dump()
        finally:
            await service.close()

    return asyncio.run(_runner())


@router.get("/libraries", response_model=BenchmarkLibraryListResponse)
async def list_benchmark_libraries(request: Request):
    try:
        log_step(logger, "选题库接口", "收到选题库列表请求")
        user_id = get_current_user_id(request)
        libraries = benchmark_library_service.list_libraries(user_id)
        return BenchmarkLibraryListResponse(libraries=libraries)
    except Exception as e:
        log_error(logger, "选题库接口", "读取选题库列表失败")
        raise HTTPException(status_code=500, detail=f"获取选题库失败: {str(e)}") from e


@router.post("/libraries", response_model=SaveBenchmarkLibraryResponse)
async def save_benchmark_library(payload: SaveBenchmarkLibraryRequest, request: Request):
    try:
        log_step(logger, "选题库接口", "收到保存选题库请求")
        user_id = get_current_user_id(request)
        success, message, library = benchmark_library_service.save_library(payload.library.model_dump(), user_id)
        if not success:
            raise HTTPException(status_code=400, detail=message)
        return SaveBenchmarkLibraryResponse(success=True, message=message, library=library)
    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, "选题库接口", "保存选题库失败")
        raise HTTPException(status_code=500, detail=f"保存选题库失败: {str(e)}") from e


@router.delete("/libraries/{library_id}", response_model=DeleteBenchmarkLibraryResponse)
async def delete_benchmark_library(library_id: str, request: Request):
    try:
        log_step(logger, "选题库接口", "收到删除选题库请求，ID=%s", library_id)
        user_id = get_current_user_id(request)
        success, message = benchmark_library_service.delete_library(library_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail=message)
        return DeleteBenchmarkLibraryResponse(success=True, message=message)
    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, "选题库接口", "删除选题库失败，ID=%s", library_id)
        raise HTTPException(status_code=500, detail=f"删除选题库失败: {str(e)}") from e


@router.post("/account/videos", response_model=AccountVideosResponse)
async def get_account_videos(request: AccountVideosRequest, raw_request: Request):
    try:
        user_id = get_current_user_id(raw_request)
        log_step(
            logger,
            "选题获取接口",
            "收到目标主页数据获取请求，页数=%s，模式=%s",
            request.max_pages,
            request.tab,
        )
        cookie = _resolve_request_or_account_cookie(request.cookie or "", user_id)
        if not cookie:
            raise HTTPException(status_code=400, detail=DOUYIN_ACCOUNT_AUTH_REQUIRED_MESSAGE)

        result = await asyncio.wait_for(
            benchmark_service.get_account_videos(
                url=request.url,
                cookie=cookie,
                max_pages=request.max_pages,
                earliest_date=request.earliest_date,
                latest_date=request.latest_date,
                tab=request.tab,
            ),
            timeout=90,
        )

        account_data = result.get("account", {})
        account = AccountInfo(
            nickname=account_data.get("nickname", ""),
            unique_id=account_data.get("unique_id", ""),
            avatar=account_data.get("avatar", ""),
            follower_count=account_data.get("follower_count", 0),
            following_count=account_data.get("following_count", 0),
            total_favorited=account_data.get("total_favorited", 0),
            aweme_count=account_data.get("aweme_count", 0),
        )

        videos = []
        for v in result.get("videos", []):
            stat_data = v.get("statistics", {})
            author_data = v.get("author", {})
            video_data = v.get("video", {})
            music_data = v.get("music", {})

            videos.append(
                VideoInfo(
                    aweme_id=v.get("aweme_id", ""),
                    desc=v.get("desc", ""),
                    create_time=v.get("create_time", 0),
                    create_date=v.get("create_date", ""),
                    statistics=VideoStatistics(
                        digg_count=stat_data.get("digg_count", 0),
                        comment_count=stat_data.get("comment_count", 0),
                        share_count=stat_data.get("share_count", 0),
                        play_count=stat_data.get("play_count", 0),
                        collect_count=stat_data.get("collect_count", 0),
                    ),
                    author=AuthorInfo(
                        sec_uid=author_data.get("sec_uid", ""),
                        nickname=author_data.get("nickname", ""),
                        unique_id=author_data.get("unique_id", ""),
                        avatar=author_data.get("avatar", ""),
                        follower_count=author_data.get("follower_count", 0),
                    ),
                    video=VideoMediaInfo(
                        duration=video_data.get("duration", 0),
                        width=video_data.get("width", 0),
                        height=video_data.get("height", 0),
                        video_url=video_data.get("video_url", ""),
                        cover_url=video_data.get("cover_url", ""),
                        dynamic_cover_url=video_data.get("dynamic_cover_url", ""),
                    ),
                    music=MusicInfo(
                        id=str(music_data.get("id", "")),
                        title=music_data.get("title", ""),
                        author=music_data.get("author", ""),
                        duration=music_data.get("duration", 0),
                        play_url=music_data.get("play_url", ""),
                    ),
                    is_ads=v.get("is_ads", False),
                    is_cloud_brand=v.get("is_cloud_brand", False),
                )
            )

        log_step(logger, "选题获取接口", "目标主页数据获取完成，共返回 %s 条", len(videos))
        return AccountVideosResponse(
            success=True,
            account=account,
            sec_user_id=result.get("sec_user_id", ""),
            total_videos=result.get("total_videos", 0),
            videos=videos,
        )
    except asyncio.TimeoutError as e:
        log_error(logger, "选题获取接口", "目标主页数据获取超时")
        raise HTTPException(status_code=504, detail="获取超时，请减少页数或稍后重试") from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, "选题获取接口", "目标主页数据获取失败")
        raise HTTPException(status_code=502, detail=f"获取失败: {str(e)}") from e


@router.post("/account/videos-task", response_model=TaskCreated, status_code=202)
async def get_account_videos_task(payload: AccountVideosRequest, request: Request):
    try:
        user_id = get_current_user_id(request)
        task_payload = _inject_default_douyin_cookie(payload.model_dump(), user_id)
        if not str(task_payload.get("cookie") or "").strip():
            raise HTTPException(status_code=400, detail=DOUYIN_ACCOUNT_AUTH_REQUIRED_MESSAGE)
        task_id = get_task_manager().submit(
            "benchmark_account_videos",
            _run_benchmark_account_videos_task,
            task_payload,
            task_context={
                "user_id": user_id,
                "message": "正在获取主页数据",
            },
        )
        return TaskCreated(task_id=task_id, status="pending", task_type="benchmark_account_videos")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提交获取任务失败: {str(e)}") from e
