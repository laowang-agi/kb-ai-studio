"""Benchmark service."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Callable

from app.core.business_logging import get_business_logger, log_error, log_step
from app.utils.douyin_client import DouyinClient
from app.utils.douyin_link import extract_sec_user_id, normalize_url


logger = get_business_logger(__name__)
LOG_SCOPE = "选题获取"
BENCHMARK_PAGE_SIZE = 30
DOUYIN_AUTH_EXPIRED_MESSAGE = (
    "当前抖音账号授权可能已失效。请到「账号管理」重新扫码授权抖音账号，然后回到这里重新点击「一键获取」。"
)
DOUYIN_ANONYMOUS_BLOCKED_MESSAGE = (
    "获取目标主页数据，必须先在「发布账号管理」中新增并扫码授权一个抖音账号。"
)


class BenchmarkService:
    """Service for account benchmarking."""

    def __init__(self):
        self.client: DouyinClient | None = None

    def _get_client(self) -> DouyinClient:
        if self.client is None:
            self.client = DouyinClient()
        return self.client

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()
            self.client = None

    @staticmethod
    def _first_url(value: dict | list | None) -> str:
        if isinstance(value, dict):
            url_list = value.get("url_list", [])
        elif isinstance(value, list):
            url_list = value
        else:
            url_list = []

        if isinstance(url_list, list) and url_list:
            return str(url_list[0] or "")
        return ""

    async def get_account_videos(
        self,
        url: str,
        cookie: str = "",
        max_pages: int = 5,
        earliest_date: str = None,
        latest_date: str = None,
        tab: str = "post",
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> dict:
        """Fetch account videos and normalize response."""
        log_step(logger, LOG_SCOPE, "开始获取目标主页数据")
        url = normalize_url(url)
        if progress_callback:
            progress_callback(0.08, "正在解析目标主页链接")
        log_step(logger, LOG_SCOPE, "主页链接规范化完成")
        sec_user_id = await extract_sec_user_id(url)

        if not sec_user_id:
            raise ValueError(
                "未识别到抖音账号。请粘贴完整的抖音主页链接，"
                "或带 https:// 链接的作品分享内容。"
            )
        log_step(logger, LOG_SCOPE, "已解析 sec_user_id")
        if progress_callback:
            progress_callback(0.18, "主页链接解析完成，正在获取账号信息")

        if cookie:
            log_step(logger, LOG_SCOPE, "使用已授权抖音账号 Cookie")
        else:
            log_step(logger, LOG_SCOPE, "未传入 Cookie，将使用匿名请求")

        earliest = self._parse_date(earliest_date, "earliest_date") if earliest_date else None
        latest = self._parse_date(latest_date, "latest_date") if latest_date else date.today()
        if earliest and latest and earliest > latest:
            raise ValueError("earliest_date 不能晚于 latest_date")

        if tab not in {"post", "favorite"}:
            raise ValueError("tab 仅支持 post 或 favorite")

        account_info = None
        client = self._get_client()
        try:
            log_step(logger, LOG_SCOPE, "开始获取账号主页信息")
            profile_data = await client.get_user_profile(sec_user_id, cookie)
            user = profile_data.get("user", {})
            account_info = {
                "nickname": user.get("nickname", ""),
                "unique_id": user.get("unique_id", ""),
                "avatar": self._first_url(user.get("avatar_thumb")),
                "follower_count": user.get("follower_count", 0),
                "following_count": user.get("following_count", 0),
                "total_favorited": user.get("total_favorited", 0),
                "aweme_count": user.get("aweme_count", 0),
            }
            log_step(
                logger,
                LOG_SCOPE,
                "账号主页信息获取完成，昵称=%s，作品数=%s",
                account_info["nickname"] or "未知",
                account_info["aweme_count"],
            )
            if progress_callback:
                progress_callback(0.30, "账号信息获取完成，正在获取作品列表")
        except Exception:
            log_step(logger, LOG_SCOPE, "账号主页信息获取失败，将使用兜底信息继续获取")
            account_info = {
                "nickname": "未知用户",
                "unique_id": "",
                "avatar": "",
                "follower_count": 0,
                "following_count": 0,
                "total_favorited": 0,
                "aweme_count": 0,
            }

        videos = []
        cursor = 0
        has_more = True
        pages_fetched = 0

        while has_more and pages_fetched < max_pages:
            try:
                if progress_callback:
                    page_number = pages_fetched + 1
                    progress_callback(
                        0.30 + 0.50 * pages_fetched / max(max_pages, 1),
                        f"正在获取第 {page_number}/{max_pages} 页作品",
                    )
                log_step(
                    logger,
                    LOG_SCOPE,
                    "开始获取第 %s 页，cursor=%s，模式=%s",
                    pages_fetched + 1,
                    cursor,
                    tab,
                )
                if tab == "favorite":
                    data = await client.get_favorite_videos(sec_user_id, cookie, cursor, count=BENCHMARK_PAGE_SIZE)
                else:
                    data = await client.get_account_videos(sec_user_id, cookie, cursor, count=BENCHMARK_PAGE_SIZE)

                aweme_list = data.get("aweme_list", [])
                if not aweme_list:
                    log_step(logger, LOG_SCOPE, "第 %s 页没有更多视频数据，提前结束", pages_fetched + 1)
                    break

                collected_before = len(videos)
                for video in aweme_list:
                    video_date = self._timestamp_to_date(video.get("create_time", 0))

                    if earliest and video_date < earliest:
                        has_more = False
                        log_step(logger, LOG_SCOPE, "视频日期早于起始日期，停止继续翻页")
                        break

                    if latest and video_date > latest:
                        continue

                    videos.append(self._normalize_video(video))

                cursor = data.get("max_cursor", 0)
                has_more = bool(data.get("has_more", 0))
                pages_fetched += 1
                if progress_callback:
                    progress_callback(
                        0.30 + 0.50 * pages_fetched / max(max_pages, 1),
                        f"已获取 {pages_fetched}/{max_pages} 页作品",
                    )
                log_step(
                    logger,
                    LOG_SCOPE,
                    "第 %s 页获取完成，本页新增 %s 条，累计 %s 条",
                    pages_fetched,
                    len(videos) - collected_before,
                    len(videos),
                )

                if has_more and pages_fetched < max_pages:
                    await asyncio.sleep(0.5)

            except Exception as e:
                log_error(logger, LOG_SCOPE, "获取第 %s 页失败", pages_fetched + 1)
                message = str(e)
                if not cookie and ("返回空内容" in message or "返回了网页内容" in message):
                    raise ValueError(DOUYIN_ANONYMOUS_BLOCKED_MESSAGE) from e
                if cookie and ("返回空内容" in message or "返回了网页内容" in message):
                    raise ValueError(DOUYIN_AUTH_EXPIRED_MESSAGE) from e
                raise ValueError(f"获取目标主页数据失败: {str(e)}") from e

        log_step(logger, LOG_SCOPE, "获取结束，共获取 %s 条视频", len(videos))
        if progress_callback:
            progress_callback(0.92, "作品获取完成，正在整理主页数据")
        return {
            "account": account_info,
            "sec_user_id": sec_user_id,
            "total_videos": len(videos),
            "videos": videos,
        }

    @staticmethod
    def _parse_date(date_str: str, field_name: str) -> date:
        if not date_str:
            return None

        for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
            try:
                return datetime.strptime(date_str, fmt).date()
            except ValueError:
                continue

        raise ValueError(f"{field_name} 日期格式无效，请使用 YYYY/MM/DD 或 YYYY-MM-DD")

    @staticmethod
    def _timestamp_to_date(timestamp: int) -> date:
        if not timestamp:
            return date.today()
        return datetime.fromtimestamp(timestamp).date()

    def _normalize_video(self, video: dict) -> dict:
        video_info = video.get("video", {})
        author = video.get("author", {})
        statistics = video.get("statistics", {})
        music = video.get("music", {})

        play_addr = video_info.get("play_addr", {})
        urls = play_addr.get("url_list", [])
        video_url = urls[0] if urls else ""

        covers = video_info.get("cover", {})
        cover_url = self._first_url(covers)

        dynamic_cover = video_info.get("dynamic_cover", {})
        dynamic_cover_url = self._first_url(dynamic_cover)

        return {
            "aweme_id": video.get("aweme_id", ""),
            "desc": video.get("desc", ""),
            "create_time": video.get("create_time", 0),
            "create_date": self._timestamp_to_date(video.get("create_time", 0)).isoformat(),
            "statistics": {
                "digg_count": statistics.get("digg_count", 0),
                "comment_count": statistics.get("comment_count", 0),
                "share_count": statistics.get("share_count", 0),
                "play_count": statistics.get("play_count", 0),
                "collect_count": statistics.get("collect_count", 0),
            },
            "author": {
                "sec_uid": author.get("sec_uid", ""),
                "nickname": author.get("nickname", ""),
                "unique_id": author.get("unique_id", ""),
                "avatar": self._first_url(author.get("avatar_thumb")),
                "follower_count": author.get("follower_count", 0),
            },
            "video": {
                "duration": video_info.get("duration", 0),
                "width": video_info.get("width", 0),
                "height": video_info.get("height", 0),
                "video_url": video_url,
                "cover_url": cover_url,
                "dynamic_cover_url": dynamic_cover_url,
            },
            "music": {
                "id": music.get("id", ""),
                "title": music.get("title", ""),
                "author": music.get("author", ""),
                "duration": music.get("duration", 0),
                "play_url": self._first_url(music.get("play_url")),
            },
            "is_ads": video.get("is_ads", False),
            "is_cloud_brand": video.get("is_cloud_brand", False),
        }
