"""
平台登录处理器
集成 social-auto-upload 的登录逻辑，去除FastAPI依赖
"""
import asyncio
from urllib.parse import urlparse
from playwright.async_api import async_playwright

from social_upload.su_utils.base_social_media import set_init_script
from social_upload.browser_runtime import (
    configure_playwright_browser_path,
    get_browser_launch_options,
    get_playwright_browser_dir,
)
# 浏览器配置
PLAYWRIGHT_BROWSER_DIR = get_playwright_browser_dir()

# PLAYWRIGHT_BROWSERS_PATH must be available before the Playwright driver
# starts. Chromium's TMP/TEMP/TMP environment is added per launch by the
# shared get_browser_launch_options helper, without mutating this process.
configure_playwright_browser_path(browser_dir=PLAYWRIGHT_BROWSER_DIR)


# A navigation on the public login page is only a *candidate* signal.  Login
# pages routinely change routes while loading, switching QR modes, or waiting
# for a mobile confirmation.  A session is accepted only when the same browser
# context can open a protected publishing page and expose a control that is
# used by the corresponding uploader.
LOGIN_STATE_PROBES = {
    "douyin": {
        "url": "https://creator.douyin.com/creator-micro/content/post/video?enter_from=publish_page",
        "hosts": {"creator.douyin.com"},
        "path_prefixes": (
            "/creator-micro/content/post/video",
            "/creator-micro/content/upload",
            "/creator-micro/content/publish",
        ),
        "positive_selectors": (
            "div[class^='upload-card'] input[type='file']",
            ".upload-card input[type='file']",
            "input[type='file']",
        ),
        "positive_state": "attached",
        "negative_texts": (
            "手机号登录", "扫码登录", "登录后免费使用", "验证码登录",
            "短信验证码", "滑动验证", "安全验证", "请输入验证码", "发送验证码",
        ),
        "invalid_url_fragments": ("/login", "passport"),
    },
    "kuaishou": {
        "url": "https://cp.kuaishou.com/article/publish/video",
        "hosts": {"cp.kuaishou.com"},
        "path_prefixes": ("/article/publish/video",),
        "positive_selectors": ("button[class^='_upload-btn']",),
        "positive_state": "visible",
        "negative_texts": ("立即登录", "扫码登录", "机构服务"),
        "invalid_url_fragments": ("/login", "passport"),
    },
    "xhs": {
        "url": "https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video",
        "hosts": {"creator.xiaohongshu.com"},
        "path_prefixes": ("/publish/publish", "/creator-micro/content/upload", "/new/"),
        "positive_selectors": (
            "div[class^='upload-content'] input.upload-input",
            "input.upload-input",
            "input[type='file']",
        ),
        "positive_state": "attached",
        "negative_texts": ("手机号登录", "扫码登录", "APP扫一扫登录", "短信登录", "安全限制"),
        "invalid_url_fragments": ("/login", "passport"),
    },
    "tencent": {
        "url": "https://channels.weixin.qq.com/platform/post/create",
        "hosts": {"channels.weixin.qq.com"},
        "path_prefixes": ("/platform/post/create", "/platform"),
        "positive_selectors": (
            ".post-upload-wrap .ant-upload-btn",
            ".finder-nickname",
            ".account-info",
            ".finder-info",
        ),
        "positive_state": "visible",
        "negative_texts": ("登录视频号助手", "扫码登录"),
        "invalid_url_fragments": ("/login",),
    },
}


async def _locator_has_visible_match(locator) -> bool:
    """Return True when at least one matched element is visible (or on minimal test doubles)."""

    total = await locator.count()
    if total <= 0:
        return False
    nth = getattr(locator, "nth", None)
    if not callable(nth):
        return True
    checked_any = False
    for index in range(min(int(total), 8)):
        candidate = nth(index)
        is_visible = getattr(candidate, "is_visible", None)
        if not callable(is_visible):
            return True
        checked_any = True
        try:
            if await is_visible():
                return True
        except Exception:
            continue
    return not checked_any


async def validate_login_candidate(context, platform_key: str) -> bool:
    """Fail-closed proof that ``context`` can access a protected publish UI.

    The function deliberately returns only ``True`` or ``False``.  Navigation
    failures, timeouts and platform DOM changes are not proof of authentication
    and therefore all resolve to ``False``.
    """

    probe = LOGIN_STATE_PROBES.get(str(platform_key or "").strip().lower())
    if not probe:
        return False

    page = None
    try:
        page = await context.new_page()
        await page.goto(
            probe["url"],
            wait_until="domcontentloaded",
            timeout=15000,
        )
        await page.wait_for_timeout(1200)

        current_url = str(page.url or "")
        parsed = urlparse(current_url)
        if parsed.hostname not in probe["hosts"]:
            return False
        if not any(parsed.path.startswith(prefix) for prefix in probe["path_prefixes"]):
            return False
        lowered_url = current_url.lower()
        if any(fragment in lowered_url for fragment in probe["invalid_url_fragments"]):
            return False

        for text in probe["negative_texts"]:
            if await _locator_has_visible_match(page.get_by_text(text, exact=False)):
                return False

        selector = ", ".join(probe["positive_selectors"])
        positive_control = page.locator(selector).first
        await positive_control.wait_for(
            state=probe["positive_state"],
            timeout=8000,
        )
        return True
    except Exception:
        return False
    finally:
        if page is not None:
            try:
                await page.close()
            except Exception:
                pass


async def _consume_login_candidate(candidate_event: asyncio.Event, context, platform_key: str) -> bool:
    """Consume one navigation candidate and validate it exactly once."""

    if not candidate_event.is_set():
        return False
    candidate_event.clear()
    return await validate_login_candidate(context, platform_key)


async def douyin_login(cookie_file_path: str) -> bool:
    """
    抖音登录
    
    Args:
        cookie_file_path: Cookie保存路径
        
    Returns:
        bool: 登录是否成功
    """
    url_changed_event = asyncio.Event()
    page_closed = False
    
    async def on_url_change(frame):
        # 检查是否是主框架的变化
        if frame == page.main_frame and page.url != original_url:
            url_changed_event.set()
    
    def on_page_close():
        nonlocal page_closed
        page_closed = True
        print("[抖音登录] 检测到页面已关闭")
    
    try:
        async with async_playwright() as playwright:
            options = get_browser_launch_options(headless=False)
            browser = await playwright.chromium.launch(**options)
            
            context = await browser.new_context()
            context = await set_init_script(context)
            page = await context.new_page()
            
            # 监听页面关闭事件
            page.on('close', on_page_close)
            
            await page.goto("https://creator.douyin.com/")
            original_url = page.url
            
            print("[抖音登录] 浏览器已打开，请使用抖音APP扫描二维码登录...")
            print("[抖音登录] 如需取消登录，请直接关闭浏览器窗口")
            
            # 监听页面跳转
            page.on('framenavigated', on_url_change)
            
            # 轮询检查页面状态和URL变化
            start_time = asyncio.get_event_loop().time()
            timeout = 200
            
            while True:
                # 检查页面是否被关闭
                if page_closed or page.is_closed():
                    print("[抖音登录] 用户已取消登录（浏览器已关闭）")
                    return False
                
                # URL 变化只表示可能完成登录；必须验证受保护发布页。
                if url_changed_event.is_set():
                    if await _consume_login_candidate(url_changed_event, context, "douyin"):
                        print("[抖音登录] 登录成功，正在保存Cookie...")
                        break
                    print("[抖音登录] 页面发生跳转，但登录校验未通过，继续等待...")
                
                # 检查是否超时
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    print(f"[抖音登录] 登录超时（已等待{int(elapsed)}秒），请在200秒内完成扫码")
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    return False
                
                # 短暂等待后继续检查
                await asyncio.sleep(0.5)
            
            # 保存 Cookie
            await context.storage_state(path=cookie_file_path)
            await browser.close()
            
            print(f"[抖音登录] Cookie已保存到: {cookie_file_path}")
            return True
    
    except Exception as e:
        import traceback
        print(f"[抖音登录] 登录失败: {e}")
        print(traceback.format_exc())
        return False


async def kuaishou_login(cookie_file_path: str) -> bool:
    """
    快手登录
    
    Args:
        cookie_file_path: Cookie保存路径
        
    Returns:
        bool: 登录是否成功
    """
    url_changed_event = asyncio.Event()
    page_closed = False
    
    async def on_url_change(frame):
        if frame == page.main_frame and page.url != original_url:
            url_changed_event.set()
    
    def on_page_close():
        nonlocal page_closed
        page_closed = True
        print("[快手登录] 检测到页面已关闭")
    
    try:
        async with async_playwright() as playwright:
            options = get_browser_launch_options(headless=False)
            browser = await playwright.chromium.launch(**options)
            
            context = await browser.new_context()
            context = await set_init_script(context)
            page = await context.new_page()
            
            # 监听页面关闭事件
            page.on('close', on_page_close)
            
            # 访问快手创作者平台（参考social-auto-upload）
            await page.goto("https://cp.kuaishou.com")
            
            # 定位并点击"立即登录"按钮（类型为 link）
            print("[快手登录] 正在点击立即登录...")
            await page.get_by_role("link", name="立即登录").click()
            
            # 点击"扫码登录"
            print("[快手登录] 正在切换到扫码登录...")
            await page.get_by_text("扫码登录").click()
            
            original_url = page.url
            print(f"[快手登录] 当前页面: {original_url}")
            print("[快手登录] 浏览器已打开，请使用快手APP扫描二维码登录...")
            print("[快手登录] 如需取消登录，请直接关闭浏览器窗口")
            
            page.on('framenavigated', on_url_change)
            
            # 轮询检查页面状态和URL变化
            start_time = asyncio.get_event_loop().time()
            timeout = 200
            
            while True:
                # 检查页面是否被关闭
                if page_closed or page.is_closed():
                    print("[快手登录] 用户已取消登录（浏览器已关闭）")
                    return False
                
                # URL 变化只表示可能完成登录；必须验证受保护发布页。
                if url_changed_event.is_set():
                    if await _consume_login_candidate(url_changed_event, context, "kuaishou"):
                        print("[快手登录] 登录成功，正在保存Cookie...")
                        break
                    print("[快手登录] 页面发生跳转，但登录校验未通过，继续等待...")
                
                # 检查是否超时
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    print(f"[快手登录] 登录超时（已等待{int(elapsed)}秒），请在200秒内完成扫码")
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    return False
                
                # 短暂等待后继续检查
                await asyncio.sleep(0.5)
            
            await context.storage_state(path=cookie_file_path)
            await browser.close()
            
            print(f"[快手登录] Cookie已保存到: {cookie_file_path}")
            return True
    
    except Exception as e:
        import traceback
        print(f"[快手登录] 登录失败: {e}")
        print(traceback.format_exc())
        return False


async def xhs_login(cookie_file_path: str) -> bool:
    """
    小红书登录
    
    Args:
        cookie_file_path: Cookie保存路径
        
    Returns:
        bool: 登录是否成功
    """
    url_changed_event = asyncio.Event()
    page_closed = False
    
    async def on_url_change(frame):
        if frame == page.main_frame and page.url != original_url:
            url_changed_event.set()
    
    def on_page_close():
        nonlocal page_closed
        page_closed = True
        print("[小红书登录] 检测到页面已关闭")
    
    try:
        async with async_playwright() as playwright:
            options = get_browser_launch_options(headless=False)
            browser = await playwright.chromium.launch(**options)
            
            context = await browser.new_context()
            context = await set_init_script(context)
            page = await context.new_page()
            
            # 监听页面关闭事件
            page.on('close', on_page_close)
            
            await page.goto("https://creator.xiaohongshu.com/")
            
            # 点击二维码图标切换到扫码模式（参考social-auto-upload的实现）
            # Playwright的click()会自动等待元素可见
            try:
                print("[小红书登录] 正在切换到扫码登录模式...")
                await page.locator('img.css-wemwzq').click()
                print("[小红书登录] 已切换到扫码登录模式")
            except Exception as e:
                print(f"[小红书登录] 切换扫码模式失败: {e}")
                print("[小红书登录] 尝试其他方式...")
                try:
                    # 备用方案：通过文本查找
                    await page.get_by_text("扫码登录").click()
                    print("[小红书登录] 已通过文本切换到扫码登录模式")
                except Exception as e2:
                    print(f"[小红书登录] 备用切换方式也失败: {e2}")
            
            original_url = page.url
            
            print("[小红书登录] 浏览器已打开，请使用小红书APP扫描二维码登录...")
            print("[小红书登录] 如需取消登录，请直接关闭浏览器窗口")
            
            page.on('framenavigated', on_url_change)
            
            # 轮询检查页面状态和URL变化
            start_time = asyncio.get_event_loop().time()
            timeout = 200
            
            while True:
                # 检查页面是否被关闭
                if page_closed or page.is_closed():
                    print("[小红书登录] 用户已取消登录（浏览器已关闭）")
                    return False
                
                # URL 变化只表示可能完成登录；必须验证受保护发布页。
                if url_changed_event.is_set():
                    if await _consume_login_candidate(url_changed_event, context, "xhs"):
                        print("[小红书登录] 登录成功，正在保存Cookie...")
                        break
                    print("[小红书登录] 页面发生跳转，但登录校验未通过，继续等待...")
                
                # 检查是否超时
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    print(f"[小红书登录] 登录超时（已等待{int(elapsed)}秒），请在200秒内完成扫码")
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    return False
                
                # 短暂等待后继续检查
                await asyncio.sleep(0.5)
            
            await context.storage_state(path=cookie_file_path)
            await browser.close()
            
            print(f"[小红书登录] Cookie已保存到: {cookie_file_path}")
            return True
    
    except Exception as e:
        import traceback
        print(f"[小红书登录] 登录失败: {e}")
        print(traceback.format_exc())
        return False


async def tencent_login(cookie_file_path: str) -> bool:
    """
    视频号登录（使用H.264 codecs浏览器）
    
    Args:
        cookie_file_path: Cookie保存路径
        
    Returns:
        bool: 登录是否成功
    """
    url_changed_event = asyncio.Event()
    page_closed = False
    
    async def on_url_change(frame):
        if frame == page.main_frame and page.url != original_url:
            url_changed_event.set()
    
    def on_page_close():
        nonlocal page_closed
        page_closed = True
        print("[视频号登录] 检测到页面已关闭")
    
    try:
        async with async_playwright() as playwright:
            # 视频号需要使用带H.264编码的浏览器
            options = get_browser_launch_options(
                headless=False,
                prefer_playwright=False,
                args=['--lang=en-GB'],
            )
            
            browser = await playwright.chromium.launch(**options)
            
            context = await browser.new_context()
            context = await set_init_script(context)
            page = await context.new_page()
            
            # 监听页面关闭事件
            page.on('close', on_page_close)
            
            await page.goto("https://channels.weixin.qq.com")
            original_url = page.url
            
            print("[视频号登录] 浏览器已打开，请使用微信扫描二维码登录...")
            print("[视频号登录] 如需取消登录，请直接关闭浏览器窗口")
            
            page.on('framenavigated', on_url_change)
            
            # 轮询检查页面状态和URL变化
            start_time = asyncio.get_event_loop().time()
            timeout = 200
            
            while True:
                # 检查页面是否被关闭
                if page_closed or page.is_closed():
                    print("[视频号登录] 用户已取消登录（浏览器已关闭）")
                    return False
                
                # URL 变化只表示可能完成登录；必须验证受保护发布页。
                if url_changed_event.is_set():
                    if await _consume_login_candidate(url_changed_event, context, "tencent"):
                        print("[视频号登录] 登录成功，正在保存Cookie...")
                        break
                    print("[视频号登录] 页面发生跳转，但登录校验未通过，继续等待...")
                
                # 检查是否超时
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > timeout:
                    print(f"[视频号登录] 登录超时（已等待{int(elapsed)}秒），请在200秒内完成扫码")
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    return False
                
                # 短暂等待后继续检查
                await asyncio.sleep(0.5)
            
            await context.storage_state(path=cookie_file_path)
            await browser.close()
            
            print(f"[视频号登录] Cookie已保存到: {cookie_file_path}")
            return True
    
    except Exception as e:
        import traceback
        print(f"[视频号登录] 登录失败: {e}")
        print(traceback.format_exc())
        return False
