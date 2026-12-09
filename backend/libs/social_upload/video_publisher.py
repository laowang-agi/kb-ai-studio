# -*- coding: utf-8 -*-
"""Helpers for publishing videos to connected social platforms."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from social_upload.account_manager import get_account_by_id
from social_upload.su_utils.cover_utils import prepare_video_with_cover


async def publish_to_all_platforms(
    video_path: str,
    title: str,
    tags: List[str],
    account_ids: List[str],
    cover_path: str | None = None,
    enable_cover: bool = False,
    publish_at: datetime | int = 0,
    declaration_type: str | None = None,
) -> Dict[str, Dict[str, str]]:
    """Publish a video to all selected accounts."""

    results: Dict[str, Dict[str, str]] = {}
    final_video = video_path
    final_cover = cover_path

    if enable_cover and cover_path:
        print("[publish] preparing cover-enabled video...")
        final_video, final_cover = prepare_video_with_cover(video_path, cover_path)
    elif not cover_path:
        from social_upload.su_utils.cover_utils import extract_first_frame

        final_cover = extract_first_frame(video_path)

    platform_accounts = {
        "douyin": [],
        "kuaishou": [],
        "xhs": [],
        "tencent": [],
    }

    for account_id in account_ids:
        account = get_account_by_id(account_id)
        if not account:
            print(f"[publish] warning: account not found: {account_id}")
            continue
        platform = account["platform"]
        if platform in platform_accounts:
            platform_accounts[platform].append(account)
        else:
            print(f"[publish] warning: unsupported platform bucket: {platform}")

    account_count = sum(len(accounts) for accounts in platform_accounts.values())
    print(f"[publish] starting publish for {account_count} account(s)")

    current_index = 0
    for platform, accounts in platform_accounts.items():
        if not accounts:
            continue

        for account in accounts:
            current_index += 1
            account_name = account["account_name"]
            cookie_file = account["cookie_file"]
            print(f"[publish] [{current_index}/{account_count}] platform={platform} account={account_name}")
            try:
                status, message = await publish_to_platform(
                    platform=platform,
                    account_name=account_name,
                    cookie_file=cookie_file,
                    video_path=final_video,
                    title=title,
                    tags=tags,
                    thumbnail_path=final_cover,
                    publish_date=publish_at,
                    declaration_type=declaration_type,
                )
                results[account_name] = {
                    "platform": platform,
                    "status": status,
                    "message": message,
                }
            except Exception as exc:  # pragma: no cover - defensive logging path
                import traceback

                print(f"[publish] failed for {platform}/{account_name}: {exc}")
                print(traceback.format_exc())
                results[account_name] = {
                    "platform": platform,
                    "status": "失败",
                    "message": str(exc),
                }

    return results


async def publish_to_platform(
    platform: str,
    account_name: str,
    cookie_file: str,
    video_path: str,
    title: str,
    tags: List[str],
    thumbnail_path: str | None = None,
    publish_date: datetime | int = 0,
    declaration_type: str | None = None,
) -> tuple[str, str]:
    """Publish a video to a specific platform."""

    try:
        if not os.path.exists(video_path):
            return "失败", f"视频文件不存在: {video_path}"

        if not os.path.isabs(cookie_file):
            social_upload_dir = Path(__file__).parent
            cookie_file = str(social_upload_dir / "cookies" / cookie_file)
            print(f"[publish] resolved cookie file: {cookie_file}")

        if not os.path.exists(cookie_file):
            return "失败", f"Cookie文件不存在: {cookie_file}"

        if publish_date not in (None, 0) and platform not in {"douyin", "xhs", "kuaishou", "tencent"}:
            return "失败", f"当前平台暂不支持定时发布: {platform}"

        if platform == "douyin":
            return await publish_douyin(
                account_name,
                cookie_file,
                video_path,
                title,
                tags,
                thumbnail_path,
                publish_date,
                declaration_type,
            )
        if platform == "kuaishou":
            return await publish_kuaishou(
                account_name,
                cookie_file,
                video_path,
                title,
                tags,
                thumbnail_path,
                publish_date,
                declaration_type,
            )
        if platform == "xhs":
            return await publish_xhs(
                account_name,
                cookie_file,
                video_path,
                title,
                tags,
                thumbnail_path,
                publish_date,
                declaration_type,
            )
        if platform == "tencent":
            return await publish_tencent(
                account_name,
                cookie_file,
                video_path,
                title,
                tags,
                thumbnail_path,
                publish_date,
            )
        return "失败", f"不支持的平台: {platform}"
    except Exception as exc:  # pragma: no cover - defensive logging path
        import traceback

        error_msg = f"发布失败: {exc}\n{traceback.format_exc()}"
        print(f"[publish] [{platform}] {account_name} - {error_msg}")
        return "失败", str(exc)


async def publish_douyin(
    account_name,
    cookie_file,
    video_path,
    title,
    tags,
    thumbnail_path,
    publish_date=0,
    declaration_type=None,
):
    """Publish to Douyin."""

    try:
        from social_upload.uploader.douyin_uploader.main import DouYinVideo

        print(f"[douyin] account: {account_name}")
        print(f"[douyin] video: {video_path}")
        print(f"[douyin] title: {title}")
        print(f"[douyin] tags: {tags}")

        douyin_video = DouYinVideo(
            title=title,
            file_path=video_path,
            tags=tags,
            publish_date=publish_date,
            account_file=cookie_file,
            thumbnail_path=thumbnail_path,
            declaration_type=declaration_type,
        )
        await douyin_video.main()
        return "成功", "视频发布成功"
    except Exception as exc:
        import traceback

        print(f"[douyin] failed: {exc}")
        print(traceback.format_exc())
        return "失败", str(exc)


async def publish_kuaishou(
    account_name,
    cookie_file,
    video_path,
    title,
    tags,
    thumbnail_path,
    publish_date=0,
    declaration_type=None,
):
    """Publish to Kuaishou."""

    try:
        from social_upload.uploader.ks_uploader.main import KSVideo

        ks_video = KSVideo(
            title=title,
            file_path=video_path,
            tags=tags,
            publish_date=publish_date,
            account_file=cookie_file,
            thumbnail_path=thumbnail_path,
            declaration_type=declaration_type,
        )
        await ks_video.main()
        return "成功", "视频发布成功"
    except Exception as exc:
        import traceback

        print(f"[kuaishou] failed: {exc}")
        print(traceback.format_exc())
        return "失败", str(exc)


async def publish_xhs(account_name, cookie_file, video_path, title, tags, thumbnail_path, publish_date=0, declaration_type=None):
    """Publish to Xiaohongshu."""

    try:
        from social_upload.uploader.xiaohongshu_uploader.main import XiaoHongShuVideo

        xhs_video = XiaoHongShuVideo(
            title=title,
            file_path=video_path,
            tags=tags,
            publish_date=publish_date,
            account_file=cookie_file,
            thumbnail_path=thumbnail_path,
            declaration_type=declaration_type,
        )
        await xhs_video.main()
        return "成功", "视频发布成功"
    except Exception as exc:
        import traceback

        print(f"[xhs] failed: {exc}")
        print(traceback.format_exc())
        return "失败", str(exc)


async def publish_tencent(
    account_name,
    cookie_file,
    video_path,
    title,
    tags,
    thumbnail_path,
    publish_date=0,
):
    """Publish to Tencent Channels."""

    try:
        from social_upload.uploader.tencent_uploader.main import TencentVideo

        tencent_video = TencentVideo(
            title=title,
            file_path=video_path,
            tags=tags,
            publish_date=publish_date,
            account_file=cookie_file,
            thumbnail_path=thumbnail_path,
        )
        await tencent_video.main()
        return "成功", "视频发布成功"
    except Exception as exc:
        import traceback

        print(f"[tencent] failed: {exc}")
        print(traceback.format_exc())
        return "失败", str(exc)


def run_publish(
    video_path,
    title,
    tags,
    account_ids,
    cover_path=None,
    enable_cover=False,
    publish_at=0,
    declaration_type=None,
):
    """Run the publish flow from synchronous callers."""

    if isinstance(tags, str):
        tags = [tag.strip() for tag in (tags.split(",") if "," in tags else tags.split()) if tag.strip()]
        print(f"[publish] normalized tags: {tags}")

    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        results = loop.run_until_complete(
            publish_to_all_platforms(
                video_path,
                title,
                tags,
                account_ids,
                cover_path,
                enable_cover,
                publish_at,
                declaration_type,
            )
        )
        loop.close()
        return results
    except Exception as exc:  # pragma: no cover - defensive logging path
        import traceback

        print(f"[publish] task failed: {exc}")
        print(traceback.format_exc())
        return {"错误": {"platform": "系统", "status": "失败", "message": str(exc)}}
