"""
查看作品模块
在浏览器中打开账号的创作者中心，查看已发布作品
"""
import asyncio
from pathlib import Path
from typing import Any, Callable, Optional
from playwright.async_api import async_playwright

from social_upload.conf import BASE_DIR
from social_upload.account_manager import _load_accounts_config
from social_upload.su_utils.base_social_media import set_init_script
from social_upload.login_handlers import get_browser_launch_options

# 平台创作者中心 URL 映射
PLATFORM_CREATOR_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/manage",
    "kuaishou": "https://cp.kuaishou.com/article/manage/video",  # 作品管理页面，不是发布页面
    "xhs": "https://creator.xiaohongshu.com/new/note-manager",
    "tencent": "https://channels.weixin.qq.com/platform/post/list"
}

PLATFORM_SESSION_WARMUP_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "kuaishou": "https://cp.kuaishou.com/article/publish/video",
    "xhs": "https://creator.xiaohongshu.com/creator-micro/content/upload",
    "tencent": "https://channels.weixin.qq.com/platform/post/create",
}

PLATFORM_LABELS = {
    "douyin": "抖音",
    "kuaishou": "快手",
    "xhs": "小红书",
    "tencent": "视频号",
}


async def open_account_works(
    *,
    platform_key: str,
    account_name: str,
    storage_state: dict[str, Any],
    on_opened: Optional[Callable[[], None]] = None,
    should_close: Optional[Callable[[], bool]] = None,
) -> None:
    """Open exactly one account's works page in a local visible browser.

    The caller supplies an already authenticated Playwright storage state.
    Platform navigation is selected from the fixed mapping above; neither a
    renderer-provided URL nor an arbitrary cookie file path is accepted.
    """

    normalized_platform = str(platform_key or "").strip().lower()
    creator_url = PLATFORM_CREATOR_URLS.get(normalized_platform)
    if not creator_url:
        raise ValueError("This publishing platform is not supported.")
    normalized_name = str(account_name or "").strip()
    if not normalized_name or len(normalized_name) > 200:
        raise ValueError("The publishing account name is invalid.")
    if (
        not isinstance(storage_state, dict)
        or not isinstance(storage_state.get("cookies"), list)
        or not storage_state["cookies"]
        or not isinstance(storage_state.get("origins"), list)
    ):
        raise ValueError("The publishing account login state is invalid.")
    if should_close is not None and should_close():
        raise RuntimeError("The desktop parent process is no longer available.")

    async with async_playwright() as playwright:
        options = get_browser_launch_options(headless=False)
        browser = await playwright.chromium.launch(**options)
        try:
            context = await browser.new_context(storage_state=storage_state)
            context = await set_init_script(context)
            page = await context.new_page()

            warmup_url = PLATFORM_SESSION_WARMUP_URLS.get(normalized_platform)
            if warmup_url:
                try:
                    await page.goto(warmup_url, wait_until="domcontentloaded", timeout=30_000)
                    await page.wait_for_timeout(800)
                except Exception:
                    # A failed warm-up is not authoritative. The fixed works URL
                    # below determines whether the browser was actually opened.
                    pass

            await page.goto(creator_url, wait_until="domcontentloaded", timeout=45_000)
            await page.wait_for_timeout(800)
            try:
                await page.evaluate(
                    "(titleSuffix) => { document.title = `${document.title} - ${titleSuffix}` }",
                    f"[{PLATFORM_LABELS[normalized_platform]}]{normalized_name}",
                )
            except Exception:
                pass
            try:
                await page.bring_to_front()
            except Exception:
                pass

            if on_opened is not None:
                on_opened()

            # The Python helper owns this Playwright browser. Keep the process alive
            # until the user closes the local page/window. The parent-pipe check also
            # prevents Chromium from becoming orphaned if Electron crashes or is
            # force-killed before its normal before-quit cleanup can run.
            while not page.is_closed():
                if should_close is not None and should_close():
                    break
                try:
                    await page.wait_for_timeout(1000)
                except Exception:
                    break
        finally:
            try:
                if browser.is_connected():
                    await browser.close()
            except Exception:
                pass


async def open_account_tabs(account_ids: list = None):
    """
    在浏览器中打开账号的创作者中心
    
    Args:
        account_ids: 要打开的账号ID列表，None表示打开所有账号
    
    Returns:
        int: 成功打开的标签页数量
    """
    config = _load_accounts_config()
    accounts = config.get("accounts", [])
    
    # 过滤账号
    if account_ids:
        accounts = [acc for acc in accounts if acc.get("id") in account_ids]
    
    if not accounts:
        print("[查看作品] 没有找到要打开的账号")
        return 0
    
    print(f"[查看作品] 准备打开 {len(accounts)} 个账号...")
    
    async with async_playwright() as playwright:
        # 使用带 H.264 支持的浏览器
        options = get_browser_launch_options(headless=False)
        browser = await playwright.chromium.launch(**options)
        
        opened_count = 0
        
        for acc in accounts:
            platform = acc.get("platform")
            account_name = acc.get("account_name")
            cookie_file = acc.get("cookie_file")
            
            # 获取平台URL
            creator_url = PLATFORM_CREATOR_URLS.get(platform)
            if not creator_url:
                print(f"[查看作品] 跳过未知平台: {platform} - {account_name}")
                continue
            
            # 构建cookie文件路径
            cookie_path = Path(BASE_DIR) / "social_upload" / "cookies" / cookie_file
            if not cookie_path.exists():
                print(f"[查看作品] Cookie文件不存在: {account_name}")
                continue
            
            try:
                print(f"[查看作品] 正在打开: [{platform}] {account_name}")
                
                # 使用已保存的cookie创建上下文
                context = await browser.new_context(storage_state=str(cookie_path))
                context = await set_init_script(context)
                
                # 创建新标签页
                page = await context.new_page()
                
                # 访问创作者中心（使用 domcontentloaded 加快加载速度）
                await page.goto(creator_url, wait_until="domcontentloaded")
                
                # 等待页面稍微加载
                await page.wait_for_timeout(500)
                
                # 设置标签页标题，便于识别
                try:
                    platform_name = {
                        "douyin": "抖音",
                        "kuaishou": "快手",
                        "xhs": "小红书",
                        "tencent": "视频号"
                    }.get(platform, platform)
                    
                    await page.evaluate(
                        "document.title = document.title + ' - ' + arguments[0]",
                        f"[{platform_name}]{account_name}"
                    )
                except Exception:
                    pass
                
                opened_count += 1
                print(f"[查看作品] 已打开: [{platform}] {account_name}")
                
            except Exception as e:
                print(f"[查看作品] 打开失败 {account_name}: {e}")
                import traceback
                print(traceback.format_exc())
        
        if opened_count > 0:
            print(f"\n[查看作品] 成功打开 {opened_count} 个标签页，浏览器将保持打开状态")
            print("[查看作品] 请在浏览器中查看作品，完成后可以直接关闭浏览器窗口")
            
            # 保持浏览器打开，等待用户手动关闭
            try:
                while True:
                    await asyncio.sleep(3600)
            except (KeyboardInterrupt, asyncio.CancelledError):
                print("[查看作品] 浏览器会话结束")
        else:
            print("[查看作品] 没有成功打开任何标签页")
            await browser.close()
        
        return opened_count


def view_works_sync(account_ids: list = None):
    """
    同步版本：在浏览器中打开账号的创作者中心
    
    Args:
        account_ids: 要打开的账号ID列表，None表示打开所有账号
    
    Returns:
        int: 成功打开的标签页数量
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(open_account_tabs(account_ids))
    finally:
        loop.close()

