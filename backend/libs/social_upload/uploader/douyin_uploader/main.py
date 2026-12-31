# -*- coding: utf-8 -*-
from datetime import datetime
from time import sleep

from playwright.async_api import Playwright, async_playwright, Page
import os
import asyncio

from social_upload.su_utils.base_social_media import set_init_script, launch_chromium_with_codecs
from social_upload.keyboard_shortcuts import get_select_all_shortcut
from social_upload.su_utils.log import douyin_logger, DOUYIN_SCREENSHOT_DIR

DECLARATION_TYPE_LABELS = {
    "self_made": "内容自行拍摄",
    "sourced_online": "内容取材网络",
    "ai_generated": "内容由AI生成",
    "might_cause_discomfort": "可能引人不适",
    "virtual_performance": "虚构演绎，仅供娱乐",
    "dangerous_behavior": "危险行为，请勿模仿",
}

DECLARATION_TYPE_ALIASES = {
    "self_made": "self_made",
    "sourced_online": "sourced_online",
    "ai_generated": "ai_generated",
    "might_cause_discomfort": "might_cause_discomfort",
    "virtual_performance": "virtual_performance",
    "dangerous_behavior": "dangerous_behavior",
    "内容自行拍摄": "self_made",
    "内容取材网络": "sourced_online",
    "内容由AI生成": "ai_generated",
    "可能引人不适": "might_cause_discomfort",
    "虚构演绎，仅供娱乐": "virtual_performance",
    "危险行为，请勿模仿": "dangerous_behavior",
}


DOUYIN_MANUAL_VERIFY_TIMEOUT_SECONDS = 300
DOUYIN_SECURITY_CHALLENGE_KEYWORDS = (
    "接收短信验证码",
    "获取验证码",
    "请输入验证码",
    "选择其他验证方式",
    "短信验证码",
    "滑动验证",
    "安全验证",
    "请完成验证",
    "身份验证",
    "扫码验证",
    "使用抖音扫码",
)
DOUYIN_SECURITY_CHALLENGE_SELECTORS = (
    ".secsdk-captcha-wrapper",
    "#captcha_container",
    "iframe[src*='verify']",
    "iframe[src*='captcha']",
)


async def _page_has_visible_keyword(page: Page, keyword: str) -> bool:
    locator = page.get_by_text(keyword)
    total = await locator.count()
    if total <= 0:
        return False
    for idx in range(min(total, 8)):
        try:
            if await locator.nth(idx).is_visible():
                return True
        except Exception:
            continue
    return False


async def _detect_douyin_security_challenge(page: Page) -> str:
    if page.is_closed():
        return ""
    for selector in DOUYIN_SECURITY_CHALLENGE_SELECTORS:
        try:
            loc = page.locator(selector)
            cnt = await loc.count()
            for idx in range(min(cnt, 4)):
                if await loc.nth(idx).is_visible():
                    return selector
        except Exception:
            continue
    for keyword in DOUYIN_SECURITY_CHALLENGE_KEYWORDS:
        if await _page_has_visible_keyword(page, keyword):
            return keyword
    for frame in list(getattr(page, "frames", []) or [])[1:]:
        try:
            for keyword in DOUYIN_SECURITY_CHALLENGE_KEYWORDS:
                loc = frame.get_by_text(keyword)
                if await loc.count() > 0 and await loc.first.is_visible():
                    return keyword
        except Exception:
            continue
    return ""


async def cookie_auth(account_file):
    async with async_playwright() as playwright:
        browser = await launch_chromium_with_codecs(playwright, headless=True)
        context = await browser.new_context(storage_state=account_file)
        context = await set_init_script(context)
        # 创建一个新的页面
        page = await context.new_page()
        # 访问指定的 URL
        await page.goto("https://creator.douyin.com/creator-micro/content/upload")
        try:
            await page.wait_for_url("https://creator.douyin.com/creator-micro/content/upload", timeout=5000)
        except:
            print("[+] 等待5秒 cookie 失效")
            await context.close()
            await browser.close()
            return False
        
        # 检查各种登录/验证页面
        # 2024.06.17 抖音创作者中心改版
        login_indicators = [
            '手机号登录',
            '扫码登录',
            '短信验证码',
            '验证码登录',
            '滑动验证',
            '安全验证',
            '请输入验证码',
            '发送验证码'
        ]
        
        for indicator in login_indicators:
            if await _page_has_visible_keyword(page, indicator):
                print(f"[+] 检测到 '{indicator}' - Cookie 失效或需要验证")
                await context.close()
                await browser.close()
                return False
        
        # 检查 URL 是否被重定向到登录页
        current_url = page.url
        if 'login' in current_url.lower() or 'passport' in current_url.lower():
            print(f"[+] 页面被重定向到登录页: {current_url}")
            await context.close()
            await browser.close()
            return False
        
        print("[+] cookie 有效")
        await context.close()
        await browser.close()
        return True


async def douyin_setup(account_file, handle=False):
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            # Todo alert message
            return False
        douyin_logger.info('[+] cookie文件不存在或已失效，即将自动打开浏览器，请扫码登录，登陆后会自动生成cookie文件')
        await douyin_cookie_gen(account_file)
    return True


async def douyin_cookie_gen(account_file):
    async with async_playwright() as playwright:
        browser = await launch_chromium_with_codecs(playwright, headless=False)
        # Setup context however you like.
        context = await browser.new_context(
            permissions=[],  # 禁用所有权限请求
            geolocation=None,  # 禁用地理位置
            locale='zh-CN',  # 设置语言为中文
            timezone_id='Asia/Shanghai'  # 设置时区
        )
        context = await set_init_script(context)
        # Pause the page, and start recording manually.
        page = await context.new_page()
        await page.goto("https://creator.douyin.com/")
        await page.pause()
        # 点击调试器的继续，保存cookie
        await context.storage_state(path=account_file)


class DouYinVideo(object):
    def __init__(self, title, file_path, tags, publish_date: datetime, account_file, category=None, thumbnail_path=None, declaration_type=None):
        self.title = title  # 视频标题
        self.file_path = file_path
        self.tags = tags
        self.publish_date = publish_date
        self.account_file = account_file
        self.category = category  # 新增category参数
        self.date_format = '%Y年%m月%d日 %H:%M'
        self.thumbnail_path = thumbnail_path
        self.declaration_type = self.normalize_declaration_type(declaration_type)

    @staticmethod
    def normalize_declaration_type(declaration_type):
        value = str(declaration_type or "").strip()
        if not value:
            return None
        normalized = DECLARATION_TYPE_ALIASES.get(value)
        if normalized:
            return normalized
        raise ValueError(f"Unsupported Douyin declaration type: {declaration_type}")

    def get_declaration_label(self):
        if not self.declaration_type:
            return ""
        return DECLARATION_TYPE_LABELS[self.declaration_type]

    async def _find_visible_locator(self, page: Page, selectors, prefer_last: bool = False):
        for selector in selectors:
            locator = page.locator(selector)
            count = await locator.count()
            indices = range(count - 1, -1, -1) if prefer_last else range(count)
            for index in indices:
                candidate = locator.nth(index)
                try:
                    if await candidate.is_visible():
                        return candidate
                except Exception:
                    continue
        return None

    async def _find_visible_text(self, page: Page, texts, exact: bool = False, prefer_last: bool = False):
        for text in texts:
            locator = page.get_by_text(text, exact=exact)
            count = await locator.count()
            indices = range(count - 1, -1, -1) if prefer_last else range(count)
            for index in indices:
                candidate = locator.nth(index)
                try:
                    if await candidate.is_visible():
                        return candidate
                except Exception:
                    continue
        return None

    async def _save_debug_screenshot(self, page: Page, prefix: str) -> str:
        screenshot_path = os.path.join(
            DOUYIN_SCREENSHOT_DIR,
            f"{prefix}_{int(asyncio.get_event_loop().time()*1000)}.png",
        )
        await page.screenshot(path=screenshot_path, full_page=True)
        return screenshot_path

    async def verify_author_declaration(self, page: Page) -> bool:
        if not self.declaration_type:
            return True

        declaration_label = self.get_declaration_label()
        try:
            visible_text = (await page.locator("body").inner_text(timeout=3000)).replace("\n", " ")
        except Exception:
            visible_text = ""

        declaration_field_visible = any(
            keyword in visible_text
            for keyword in ["自主声明", "作者声明", "内容声明", "内容类型声明"]
        )
        if declaration_field_visible and declaration_label in visible_text:
            douyin_logger.info(f"[+] Author declaration verified on page: {declaration_label}")
            return True

        visible_label = await self._find_visible_text(page, [declaration_label], exact=True)
        if visible_label is not None and declaration_field_visible:
            douyin_logger.info(f"[+] Author declaration verified by visible label: {declaration_label}")
            return True

        return False

    async def dismiss_interfering_popups(self, page: Page, allow_dialog_close: bool = True) -> None:
        for _ in range(4):
            dismissed = False

            ack_button = await self._find_visible_locator(
                page,
                [
                    "button:has-text('我知道了')",
                    "[role='button']:has-text('我知道了')",
                ],
            )
            if ack_button is not None:
                try:
                    await ack_button.click(timeout=3000)
                    dismissed = True
                    await asyncio.sleep(0.4)
                except Exception:
                    pass

            if dismissed:
                continue

            if not allow_dialog_close:
                break

            close_button = await self._find_visible_locator(
                page,
                [
                    "div[role='dialog'] [class*='close']",
                    "div[role='dialog'] button[aria-label='关闭']",
                    "div[role='dialog'] button:has-text('关闭')",
                ],
            )
            if close_button is not None:
                try:
                    await close_button.click(timeout=3000)
                    dismissed = True
                    await asyncio.sleep(0.4)
                except Exception:
                    pass

            if not dismissed:
                break

    async def _find_cover_trigger(self, page: Page):
        cover_trigger = await self._find_visible_locator(
            page,
            [
                "div[class*='coverControl']",
                "div[class*='cover'] div:has-text('选择封面')",
            ],
        )
        if cover_trigger is not None:
            return cover_trigger

        text_trigger = page.get_by_text("选择封面").first
        try:
            if await text_trigger.count() > 0 and await text_trigger.is_visible():
                return text_trigger
        except Exception:
            return None
        return None

    async def ensure_cover_confirmed(self, page: Page) -> bool:
        """
        抖音发布页有时会将「设置封面」标记为必填，即使默认就是视频第一帧。
        这里通过点击封面卡片进入「设置封面」弹窗，然后直接点「完成」确认默认封面，
        以满足必填校验（封面仍然是视频第一帧）。

        Returns:
            bool: 是否成功确认封面
        """
        try:
            await self.dismiss_interfering_popups(page)

            # 新版发布页的封面入口会被新手引导和推荐浮层覆盖，优先点结构化卡片。
            cover_trigger = await self._find_cover_trigger(page)
            if cover_trigger is None:
                douyin_logger.warning("未找到「选择封面」入口，跳过封面确认")
                return False

            await cover_trigger.scroll_into_view_if_needed()
            try:
                await cover_trigger.click(timeout=5000)
            except Exception:
                await cover_trigger.click(force=True, timeout=5000)

            await asyncio.sleep(1)
            await self.dismiss_interfering_popups(page, allow_dialog_close=False)

            # 新版双封面弹窗偶尔会改类名，做多选择器兜底。
            complete_btn = await self._find_visible_locator(
                page,
                [
                    "button.semi-button-primary:has-text('完成')",
                    "button:has-text('完成')",
                ],
                prefer_last=True,
            )
            if complete_btn is None:
                douyin_logger.info("No cover confirm button detected after opening cover panel")
                return False

            try:
                await complete_btn.click(timeout=5000)
            except Exception:
                await complete_btn.click(force=True, timeout=5000)

            # 双封面流程会继续弹出「暂不设置 / 设置竖封面(横封面)」确认框，选暂不设置即可继续发布。
            await asyncio.sleep(0.8)
            skip_dual_cover_btn = await self._find_visible_locator(
                page,
                [
                    "button:has-text('暂不设置')",
                    "[role='button']:has-text('暂不设置')",
                ],
                prefer_last=True,
            )
            if skip_dual_cover_btn is not None:
                try:
                    await skip_dual_cover_btn.click(timeout=5000)
                except Exception:
                    await skip_dual_cover_btn.click(force=True, timeout=5000)

            # 等待弹窗关闭
            try:
                await complete_btn.wait_for(state="hidden", timeout=5000)
            except Exception:
                # 兜底：有时按钮不会立即 hidden/detach，给一点缓冲
                await asyncio.sleep(1)

            douyin_logger.info("封面已确认（使用默认第一帧）")
            return True
        except Exception as e:
            try:
                screenshot_path = os.path.join(
                    DOUYIN_SCREENSHOT_DIR,
                    f"douyin_cover_confirm_error_{int(asyncio.get_event_loop().time()*1000)}.png",
                )
                await page.screenshot(path=screenshot_path, full_page=True)
                douyin_logger.error(f"  [-] 封面确认失败，已截图: {screenshot_path}")
            except Exception:
                pass

            douyin_logger.error(f"  [-] 封面确认失败: {str(e)}")
            return False

    async def apply_author_declaration(self, page: Page) -> bool:
        if not self.declaration_type:
            return True

        declaration_label = self.get_declaration_label()
        await self.dismiss_interfering_popups(page)
        douyin_logger.info(f"[+] Setting author declaration: {declaration_label}")

        try:
            trigger = await self._find_visible_text(
                page,
                [
                    "添加声明",
                    "修改声明",
                    "作者声明",
                    "内容声明",
                    "内容标记",
                    "声明",
                ],
                exact=False,
                prefer_last=True,
            )
            if trigger is None:
                screenshot_path = await self._save_debug_screenshot(page, "douyin_author_declaration_missing")
                visible_text = ""
                try:
                    visible_text = (await page.locator("body").inner_text(timeout=3000)).replace("\n", " ")[:500]
                except Exception:
                    pass
                douyin_logger.warning(
                    f"未找到“添加声明”入口，跳过作者声明设置并继续发布；截图: {screenshot_path}; 页面摘要: {visible_text}"
                )
                return False

            await trigger.scroll_into_view_if_needed()
            await trigger.click()

            dialog_title = await self._find_visible_text(
                page,
                [
                    "请选择声明类型（单选）",
                    "请选择声明类型",
                    "选择声明类型",
                    "作者声明",
                    "内容声明",
                ],
                exact=False,
                prefer_last=True,
            )
            if dialog_title is None:
                await page.get_by_text(declaration_label, exact=True).first.wait_for(state="visible", timeout=10000)
            else:
                await dialog_title.wait_for(state="visible", timeout=10000)

            declaration_option = await self._find_visible_locator(
                page,
                [
                    f"label.semi-radio:has-text('{declaration_label}')",
                    f"[role='radio']:has-text('{declaration_label}')",
                    f"label:has-text('{declaration_label}')",
                ],
            )
            if declaration_option is None:
                declaration_option = await self._find_visible_text(page, [declaration_label], exact=True)
            if declaration_option is None:
                raise RuntimeError(f"未找到作者声明选项: {declaration_label}")

            await declaration_option.click()

            confirm_button = await self._find_visible_locator(
                page,
                [
                    "button:has-text('确定')",
                    "[role='button']:has-text('确定')",
                    "button:has-text('确认')",
                    "[role='button']:has-text('确认')",
                ],
                prefer_last=True,
            )
            if confirm_button is None:
                raise RuntimeError("未找到作者声明确认按钮")

            await confirm_button.click()
            if dialog_title is not None:
                try:
                    await dialog_title.wait_for(state="hidden", timeout=10000)
                except Exception:
                    await asyncio.sleep(0.5)

            if not await self.verify_author_declaration(page):
                raise RuntimeError(f"作者声明选择后未在页面验证通过: {declaration_label}")

            screenshot_path = await self._save_debug_screenshot(page, "douyin_author_declaration_verified")
            douyin_logger.info(f"[+] Author declaration applied: {declaration_label}; verified screenshot: {screenshot_path}")
            return True
        except Exception as e:
            try:
                screenshot_path = await self._save_debug_screenshot(page, "douyin_author_declaration_error")
                douyin_logger.warning(f"作者声明设置失败，已跳过并继续发布；截图: {screenshot_path}; 原因: {str(e)}")
            except Exception:
                douyin_logger.warning(f"作者声明设置失败，已跳过并继续发布；原因: {str(e)}")
            try:
                await page.keyboard.press("Escape")
                await self.dismiss_interfering_popups(page)
            except Exception:
                pass
            return False

    async def set_schedule_time_douyin(self, page, publish_date):
        # The publish-time radio uses a page-specific class instead of Semi's radio class.
        label_element = page.locator("label[class*='radio-d4zkru']:has-text('定时发布')").first
        # 在选中的 label 元素下点击 checkbox
        await label_element.click()
        await asyncio.sleep(1)
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M")

        await asyncio.sleep(1)
        await page.locator('.semi-input[placeholder="日期和时间"]').click()
        await page.keyboard.press(get_select_all_shortcut())
        await page.keyboard.type(str(publish_date_hour))
        await page.keyboard.press("Enter")

        await asyncio.sleep(1)

    async def handle_upload_error(self, page):
        douyin_logger.info('视频出错了，重新上传中')
        await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.file_path)

    async def _wait_for_manual_security_verification(
        self,
        page: Page,
        context,
        *,
        stage_label: str,
    ) -> str:
        """Pause automation quietly while Douyin asks the user for SMS/QR verification."""

        marker = await _detect_douyin_security_challenge(page)
        if not marker:
            return ""

        douyin_logger.warning(
            f"[+] [{stage_label}] 检测到抖音本人安全验证弹窗（{marker}），已暂停后台自动点击；"
            f"请在弹出的本机浏览器窗口中完成短信或抖音扫码验证（最长等待 {DOUYIN_MANUAL_VERIFY_TIMEOUT_SECONDS // 60} 分钟）..."
        )
        try:
            await page.bring_to_front()
        except Exception:
            pass

        loop = asyncio.get_running_loop()
        deadline = loop.time() + DOUYIN_MANUAL_VERIFY_TIMEOUT_SECONDS
        while loop.time() < deadline:
            if page.is_closed():
                raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

            current_url = str(page.url or "")
            if "creator.douyin.com/creator-micro/content/manage" in current_url:
                await context.storage_state(path=self.account_file)
                douyin_logger.success("[+] 抖音安全验证已完成并自动跳转至作品管理页，最新授信登录态已保存！")
                return "published"
            if "login" in current_url.lower() or "passport" in current_url.lower():
                raise RuntimeError(f"账号登录态已失效，页面跳转至登录页: {current_url}")

            active_marker = await _detect_douyin_security_challenge(page)
            if not active_marker:
                await asyncio.sleep(1.5)
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                await context.storage_state(path=self.account_file)
                douyin_logger.success("[+] 抖音安全验证已完成，最新授信登录态已保存，继续自动发布...")
                if "creator.douyin.com/creator-micro/content/manage" in str(page.url or ""):
                    return "published"
                return "verified"

            await asyncio.sleep(1.5)

        raise RuntimeError("等待抖音本人安全验证超时（已等待 5 分钟），请完成验证后重新尝试发布")

    async def upload(self, playwright: Playwright) -> None:
        # 使用 Chromium 浏览器启动一个浏览器实例
        browser = await launch_chromium_with_codecs(playwright, headless=False)
        context = None
        try:
            # 创建一个浏览器上下文，使用指定的 cookie 文件
            context = await browser.new_context(
                storage_state=f"{self.account_file}",
                permissions=[],  # 禁用所有权限请求
                geolocation=None,  # 禁用地理位置
                locale='zh-CN',  # 设置语言为中文
                timezone_id='Asia/Shanghai'  # 设置时区
            )
            context = await set_init_script(context)

            # 创建一个新的页面
            page = await context.new_page()

            try:
                await page.goto("https://creator.douyin.com/creator-micro/content/post/video?enter_from=publish_page", timeout=15000)
                douyin_logger.info("[+] 成功进入version_2发布页面!")
            except Exception as e:
                douyin_logger.error(f"  [-] 超时未进入视频发布页面，cookies过期或者其他原因，重新尝试...{e}")

            # 等待页面完全加载
            await asyncio.sleep(3)
            if page.is_closed():
                raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

            # 检查 URL 是否被重定向到登录页
            current_url = page.url
            if (
                'login' in current_url.lower()
                or 'passport' in current_url.lower()
                or await _page_has_visible_keyword(page, '手机号登录')
                or await _page_has_visible_keyword(page, '登录后免费使用')
            ):
                screenshot_path = os.path.join(DOUYIN_SCREENSHOT_DIR, f"douyin_redirected_{int(asyncio.get_event_loop().time()*1000)}.png")
                await page.screenshot(path=screenshot_path, full_page=True)
                douyin_logger.error(f"  [-] 页面处于未登录状态: {current_url}")
                raise Exception(f"Cookie 失效，请重新扫码授权（当前页面: {current_url}）")

            # 若进入发布页时弹出本人安全验证（短信/扫码/滑块），暂停等待用户在本机窗口完成验证并立即保存授信
            await self._wait_for_manual_security_verification(page, context, stage_label="进入发布页")

            # 尝试多个可能的选择器来定位上传按钮
            upload_selectors = [
                "div[class^='upload-card'] input[type=file]",
                "input[type=file]",
                ".upload-card input[type=file]",
                "[class*='upload'] input[type=file]"
            ]

            upload_success = False
            for selector in upload_selectors:
                try:
                    douyin_logger.info(f"[+] 尝试使用选择器: {selector}")
                    upload_input = page.locator(selector).first
                    await upload_input.wait_for(state='attached', timeout=5000)
                    await upload_input.set_input_files(self.file_path)
                    douyin_logger.info(f'[+] 正在上传-------{self.title}.mp4')
                    upload_success = True
                    break
                except Exception as e:
                    douyin_logger.warning(f"  [-] 选择器 {selector} 失败: {str(e)}")
                    continue

            if not upload_success:
                screenshot_path = os.path.join(DOUYIN_SCREENSHOT_DIR, f"douyin_upload_error_{int(asyncio.get_event_loop().time()*1000)}.png")
                await page.screenshot(path=screenshot_path, full_page=True)
                douyin_logger.error(f"  [-] 所有上传选择器都失败了，页面截图已保存到: {screenshot_path}")
                raise Exception("无法找到视频上传输入框，请检查页面是否正常加载")

            await asyncio.sleep(1)

            # 填充标题 - 增加容错处理
            try:
                title_input = page.locator("div[class^='container-'] input[type=text]").first
                await title_input.wait_for(state='visible', timeout=10000)
                await title_input.fill(self.title[:30])
                douyin_logger.info('  [-] 正在填充标题...')
            except Exception as e:
                douyin_logger.error(f"  [-] 填充标题失败: {str(e)}")
                try:
                    await page.locator("input[type=text]").first.fill(self.title[:30])
                    douyin_logger.info('  [-] 使用备用选择器填充标题成功')
                except Exception as e2:
                    douyin_logger.error(f"  [-] 备用选择器也失败了: {str(e2)}")

            await asyncio.sleep(1)

            css_selector = ".zone-container"
            for _, tag in enumerate(self.tags, start=1):
                await page.type(css_selector, "#" + tag)
                await page.press(css_selector, "Space")
                await asyncio.sleep(0.5)
            douyin_logger.info(f'总共添加{len(self.tags)}个话题')

            while True:
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                try:
                    number = await page.locator('[class^="long-card"] div:has-text("重新上传")').count()
                    if number > 0:
                        douyin_logger.success("  [-]视频上传完毕")
                        break
                    douyin_logger.info("  [-] 正在上传视频中...")
                    await asyncio.sleep(2)

                    if await page.locator('div.progress-div > div:has-text("上传失败")').count():
                        douyin_logger.error("  [-] 发现上传出错了... 准备重试")
                        await self.handle_upload_error(page)
                except Exception:
                    if page.is_closed():
                        raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                    douyin_logger.info("  [-] 正在上传视频中...")
                    await asyncio.sleep(2)

            # 封面处理：有时抖音会要求「设置封面」必填（即便默认已是第一帧）
            await self.ensure_cover_confirmed(page)
            await asyncio.sleep(1)
            author_declaration_applied = await self.apply_author_declaration(page)
            if self.declaration_type and not author_declaration_applied:
                screenshot_path = await self._save_debug_screenshot(page, "douyin_author_declaration_required")
                raise RuntimeError(f"作者声明未设置成功，已停止发布；截图: {screenshot_path}")
            if self.declaration_type and not await self.verify_author_declaration(page):
                screenshot_path = await self._save_debug_screenshot(page, "douyin_author_declaration_verify_failed")
                raise RuntimeError(f"发布前作者声明校验失败，已停止发布；截图: {screenshot_path}")
            await asyncio.sleep(1)

            if self.publish_date != 0:
                await self.set_schedule_time_douyin(page, self.publish_date)
                await asyncio.sleep(1)

            # 判断视频是否发布成功（若触发首次发稿短信/扫码弹窗，立即暂停连点静候人工验证）
            publish_attempt = 0
            author_declaration_retry_done = author_declaration_applied
            while True:
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

                pre_verify = await self._wait_for_manual_security_verification(
                    page, context, stage_label="发布核身"
                )
                if pre_verify == "published":
                    douyin_logger.success("  [-]视频发布成功")
                    break
                if pre_verify == "verified":
                    publish_attempt = 0

                publish_attempt += 1
                try:
                    if "creator.douyin.com/creator-micro/content/manage" in str(page.url or ""):
                        douyin_logger.success("  [-]视频发布成功")
                        break
                    publish_button = page.get_by_role('button', name="发布", exact=True)
                    if await publish_button.count() and not await _detect_douyin_security_challenge(page):
                        await publish_button.click(timeout=3000)
                    await page.wait_for_url(
                        "https://creator.douyin.com/creator-micro/content/manage**",
                        timeout=3500,
                    )
                    douyin_logger.success("  [-]视频发布成功")
                    break
                except Exception:
                    if page.is_closed():
                        raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

                    post_click_verify = await self._wait_for_manual_security_verification(
                        page, context, stage_label="发布核身"
                    )
                    if post_click_verify == "published":
                        douyin_logger.success("  [-]视频发布成功")
                        break
                    if post_click_verify == "verified":
                        publish_attempt = 0
                        continue

                    try:
                        if await page.get_by_text("请设置封面再发布").count() > 0:
                            douyin_logger.warning("检测到「请设置封面再发布」，尝试自动确认封面后重试")
                            await self.ensure_cover_confirmed(page)
                    except Exception:
                        pass

                    if self.declaration_type and not author_declaration_retry_done:
                        try:
                            declaration_visible = any([
                                await page.get_by_text("添加声明", exact=False).count() > 0,
                                await page.get_by_text("修改声明", exact=False).count() > 0,
                                await page.get_by_text("作者声明", exact=False).count() > 0,
                                await page.get_by_text("请选择声明类型", exact=False).count() > 0,
                            ])
                            if declaration_visible:
                                douyin_logger.warning("发布阶段检测到作者声明入口/提示，尝试重新设置作者声明")
                                author_declaration_applied = await self.apply_author_declaration(page)
                        except Exception:
                            pass
                        finally:
                            author_declaration_retry_done = True

                    douyin_logger.info("  [-] 视频正在发布中...")
                    if publish_attempt >= 60:
                        screenshot_path = os.path.join(DOUYIN_SCREENSHOT_DIR, f"douyin_{int(asyncio.get_event_loop().time()*1000)}.png")
                        await page.screenshot(path=screenshot_path, full_page=True)
                        raise RuntimeError(f"抖音发布等待超时，最后截图: {screenshot_path}")
                    await asyncio.sleep(1.0)

            await context.storage_state(path=self.account_file)  # 保存cookie
            douyin_logger.success('  [-]cookie更新完毕！')
            await asyncio.sleep(2)
        finally:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            try:
                await browser.close()
            except Exception:
                pass
    
    async def set_thumbnail(self, page: Page, thumbnail_path: str):
        if thumbnail_path:
    # 1. 先锁定“横封面4:3”文字所在的卡片区域
            card = page.locator('div').filter(has_text='横封面4:3').locator("div[class^='cover']").first
            await card.wait_for(state='visible')
            await card.click() # 等待2秒
            douyin_logger.info("点击成功->横封面4:3选择封面")
            await asyncio.sleep(2)
            # 定位到上传区域并点击
            file_input = page.locator('input[type="file"].semi-upload-hidden-input')
            await file_input.nth(0).set_input_files(thumbnail_path)
            douyin_logger.info("上传封面成功")
            await asyncio.sleep(2)
            await page.click('button:has-text("完成")')
            douyin_logger.info("点击完成成功")
        else:
            douyin_logger.info("没上传封面，就不要封面了，让系统自动生成吧...")
        await asyncio.sleep(1)

    async def set_location(self, page: Page, location: str = "杭州市"):
        # todo supoort location later
        # await page.get_by_text('添加标签').locator("..").locator("..").locator("xpath=following-sibling::div").locator(
        #     "div.semi-select-single").nth(0).click()
        await page.locator('div.semi-select span:has-text("输入地理位置")').click()
        await page.keyboard.press("Backspace")
        await page.wait_for_timeout(2000)
        await page.keyboard.type(location)
        await page.wait_for_selector('div[role="listbox"] [role="option"]', timeout=5000)
        await page.locator('div[role="listbox"] [role="option"]').first.click()

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
