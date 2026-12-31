# -*- coding: utf-8 -*-
from datetime import datetime

from playwright.async_api import Page, Playwright, async_playwright
import os
import asyncio

from social_upload.su_utils.base_social_media import set_init_script, launch_chromium_with_codecs
from social_upload.keyboard_shortcuts import get_select_all_shortcut
from social_upload.su_utils.files_times import get_absolute_path
from social_upload.su_utils.log import kuaishou_logger, KUAISHOU_SCREENSHOT_DIR

KS_CONTENT_DECLARATION_LABELS = {
    "ai_generated": "内容为AI生成",
}

KS_CONTENT_DECLARATION_ALIASES = {
    "ai_generated": "ai_generated",
    "内容为AI生成": "ai_generated",
}

KS_MANUAL_VERIFY_TIMEOUT_SECONDS = 300
KS_SECURITY_CHALLENGE_KEYWORDS = (
    "扫码验证",
    "安全验证",
    "身份验证",
    "请使用快手",
    "快手APP扫码",
    "获取验证码",
    "请输入验证码",
    "短信验证",
    "拖动滑块",
    "滑块验证",
)
KS_SECURITY_CHALLENGE_SELECTORS = (
    "iframe[src*='captcha']",
    "iframe[src*='verify']",
    "[class*='captcha-modal']",
    "[class*='verify-modal']",
)


async def _ks_has_visible_text(page: Page, keyword: str) -> bool:
    if page.is_closed():
        return False
    loc = page.get_by_text(keyword)
    total = await loc.count()
    for idx in range(min(total, 8)):
        try:
            if await loc.nth(idx).is_visible():
                return True
        except Exception:
            continue
    return False


async def _detect_ks_security_challenge(page: Page) -> str:
    if page.is_closed():
        return ""
    for selector in KS_SECURITY_CHALLENGE_SELECTORS:
        try:
            loc = page.locator(selector)
            cnt = await loc.count()
            for idx in range(min(cnt, 4)):
                if await loc.nth(idx).is_visible():
                    return selector
        except Exception:
            continue
    for keyword in KS_SECURITY_CHALLENGE_KEYWORDS:
        if await _ks_has_visible_text(page, keyword):
            return keyword
    for frame in list(getattr(page, "frames", []) or [])[1:]:
        try:
            for keyword in KS_SECURITY_CHALLENGE_KEYWORDS:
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
        await page.goto("https://cp.kuaishou.com/article/publish/video")
        try:
            await page.wait_for_selector("div.names div.container div.name:text('机构服务')", timeout=5000)  # 等待5秒

            kuaishou_logger.info("[+] 等待5秒 cookie 失效")
            return False
        except:
            kuaishou_logger.success("[+] cookie 有效")
            return True


async def ks_setup(account_file, handle=False):
    account_file = get_absolute_path(account_file, "ks_uploader")
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            return False
        kuaishou_logger.info('[+] cookie文件不存在或已失效，即将自动打开浏览器，请扫码登录，登陆后会自动生成cookie文件')
        await get_ks_cookie(account_file)
    return True


async def get_ks_cookie(account_file):
    async with async_playwright() as playwright:
        browser = await launch_chromium_with_codecs(playwright, headless=False)
        # Setup context however you like.
        context = await browser.new_context(
            permissions=[],  # 禁用所有权限请求
            geolocation=None,  # 禁用地理位置
            locale='zh-CN',  # 设置语言为中文
            timezone_id='Asia/Shanghai'  # 设置时区
        )  # Pass any options
        context = await set_init_script(context)
        # Pause the page, and start recording manually.
        page = await context.new_page()
        await page.goto("https://cp.kuaishou.com")
        await page.pause()
        # 点击调试器的继续，保存cookie
        await context.storage_state(path=account_file)


class KSVideo(object):
    def __init__(
        self,
        title,
        file_path,
        tags,
        publish_date: datetime,
        account_file,
        thumbnail_path=None,
        declaration_type=None,
    ):
        self.title = title  # 视频标题
        self.file_path = file_path
        self.tags = tags
        self.publish_date = publish_date
        self.account_file = account_file
        self.thumbnail_path = thumbnail_path  # 封面图片路径（快手暂不支持自定义封面上传）
        self.date_format = '%Y-%m-%d %H:%M'
        self.declaration_type = self.normalize_declaration_type(declaration_type)

    @staticmethod
    def normalize_declaration_type(declaration_type):
        value = str(declaration_type or "").strip()
        if not value:
            return None
        normalized = KS_CONTENT_DECLARATION_ALIASES.get(value)
        if normalized:
            return normalized
        raise ValueError(f"Unsupported Kuaishou declaration type: {declaration_type}")

    def get_declaration_label(self):
        if not self.declaration_type:
            return ""
        return KS_CONTENT_DECLARATION_LABELS[self.declaration_type]

    async def handle_upload_error(self, page):
        kuaishou_logger.error("视频出错了，重新上传中")
        await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.file_path)

    async def apply_content_type_declaration(self, page: Page):
        if not self.declaration_type:
            return

        declaration_label = self.get_declaration_label()
        kuaishou_logger.info(f"[kuaishou] applying content declaration: {declaration_label}")

        field = page.locator("label:text('作者声明')").locator("xpath=following-sibling::div").first
        if await field.count() == 0:
            field = page.get_by_text("为作品添加补充说明", exact=False).first
        if await field.count() == 0:
            raise RuntimeError("未找到快手“作者声明”入口")

        await field.scroll_into_view_if_needed()
        await field.click(force=True)
        await asyncio.sleep(0.5)

        option = page.get_by_text(declaration_label, exact=True).first
        await option.wait_for(state="visible", timeout=10000)
        await option.click()
        await asyncio.sleep(0.5)

        kuaishou_logger.info(f"[kuaishou] content declaration applied: {declaration_label}")

    async def _wait_for_manual_security_verification(
        self,
        page: Page,
        context,
        *,
        stage_label: str,
    ) -> str:
        """Pause automation quietly while Kuaishou asks the user for QR/SMS verification."""

        marker = await _detect_ks_security_challenge(page)
        if not marker:
            return ""

        kuaishou_logger.warning(
            f"[{stage_label}] 检测到快手本人安全验证弹窗（{marker}），已暂停后台自动点击；"
            f"请在弹出的本机浏览器窗口中完成快手扫码或短信验证（最长等待 {KS_MANUAL_VERIFY_TIMEOUT_SECONDS // 60} 分钟）..."
        )
        try:
            await page.bring_to_front()
        except Exception:
            pass

        loop = asyncio.get_running_loop()
        deadline = loop.time() + KS_MANUAL_VERIFY_TIMEOUT_SECONDS
        while loop.time() < deadline:
            if page.is_closed():
                raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

            current_url = str(page.url or "")
            if "cp.kuaishou.com/article/manage/video" in current_url:
                await context.storage_state(path=self.account_file)
                kuaishou_logger.success("快手安全验证已完成并跳转至作品管理页，最新授信登录态已保存！")
                return "published"
            if await _ks_has_visible_text(page, "立即登录") and await _ks_has_visible_text(page, "机构服务"):
                raise RuntimeError("快手账号登录态已失效，请重新扫码授权")

            active_marker = await _detect_ks_security_challenge(page)
            if not active_marker:
                await asyncio.sleep(1.5)
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                await context.storage_state(path=self.account_file)
                kuaishou_logger.success("快手安全验证已完成，最新授信登录态已保存，继续自动发布...")
                if "cp.kuaishou.com/article/manage/video" in str(page.url or ""):
                    return "published"
                return "verified"

            await asyncio.sleep(1.5)

        raise RuntimeError("等待快手本人安全验证超时（已等待 5 分钟），请完成验证后重新尝试发布")

    async def upload(self, playwright: Playwright) -> None:
        # 使用 Chromium 浏览器启动一个浏览器实例
        browser = await launch_chromium_with_codecs(playwright, headless=False)
        context = None
        try:
            context = await browser.new_context(
                storage_state=f"{self.account_file}",
                permissions=[],  # 禁用所有权限请求
                geolocation=None,  # 禁用地理位置
                locale='zh-CN',  # 设置语言为中文
                timezone_id='Asia/Shanghai'  # 设置时区
            )
            context = await set_init_script(context)
            page = await context.new_page()
            await page.goto("https://cp.kuaishou.com/article/publish/video")
            kuaishou_logger.info('正在上传-------{}.mp4'.format(self.title))
            kuaishou_logger.info('正在打开主页...')
            await asyncio.sleep(2)
            if page.is_closed():
                raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

            if await _ks_has_visible_text(page, "立即登录") and await _ks_has_visible_text(page, "机构服务"):
                raise RuntimeError("快手 Cookie 已失效，请重新扫码授权")

            await self._wait_for_manual_security_verification(page, context, stage_label="进入快手发布页")

            # 等待上传视频按钮就绪（若中途弹出二次扫码验证则自动静候）
            upload_button = page.locator("button[class^='_upload-btn']")
            loop = asyncio.get_running_loop()
            btn_deadline = loop.time() + 30.0
            while True:
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                await self._wait_for_manual_security_verification(page, context, stage_label="等待快手上传入口")
                try:
                    if await upload_button.count() > 0 and await upload_button.first.is_visible():
                        break
                except Exception:
                    pass
                if loop.time() >= btn_deadline:
                    await upload_button.wait_for(state='visible', timeout=5000)
                    break
                await asyncio.sleep(1.0)

            async with page.expect_file_chooser() as fc_info:
                await upload_button.first.click()
            file_chooser = await fc_info.value
            await file_chooser.set_files(self.file_path)

            await asyncio.sleep(3)
            if page.is_closed():
                raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

            # 等待按钮可交互
            new_feature_button = page.locator('button[type="button"] span:text("我知道了")')
            if await new_feature_button.count() > 0:
                await new_feature_button.click()

            # 处理新手引导遮罩层（react-joyride）
            kuaishou_logger.info("检查并关闭新手引导...")
            try:
                await asyncio.sleep(2)
                close_button_selectors = [
                    'button:has-text("立刻体验")',
                    'button:has-text("下一步")',
                    'button:has-text("知道了")',
                    'button:has-text("跳过")',
                    'button:has-text("我知道了")',
                    'button:has-text("完成")',
                    '[class*="joyride"] button',
                    '.react-joyride__close'
                ]
                max_attempts = 10
                consecutive_not_found = 0
                for attempt in range(max_attempts):
                    if page.is_closed():
                        raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                    found_button = False
                    joyride_locator = page.locator('[class*="joyride"]:visible')
                    visible_joyride_count = await joyride_locator.count()
                    if visible_joyride_count == 0:
                        kuaishou_logger.info("未检测到可见的新手引导元素")
                        if consecutive_not_found >= 2:
                            kuaishou_logger.info("新手引导已全部关闭")
                            break
                        consecutive_not_found += 1
                        await asyncio.sleep(0.5)
                        continue
                    consecutive_not_found = 0
                    kuaishou_logger.info(f"第{attempt+1}次：检测到 {visible_joyride_count} 个可见引导元素")
                    for selector in close_button_selectors:
                        try:
                            button = page.locator(selector).first
                            if await button.count() > 0 and await button.is_visible():
                                kuaishou_logger.info(f"第{attempt+1}次：找到引导按钮 '{selector}'，正在点击...")
                                await button.click(timeout=3000, force=True)
                                await asyncio.sleep(1.5)
                                found_button = True
                                break
                        except Exception:
                            continue
                    if not found_button:
                        kuaishou_logger.info(f"第{attempt+1}次：未找到可点击按钮，尝试按 ESC 键...")
                        await page.keyboard.press("Escape")
                        await asyncio.sleep(1)
                final_visible_joyride = await page.locator('[class*="joyride"]:visible').count()
                if final_visible_joyride > 0:
                    kuaishou_logger.warning(f"新手引导可能仍然存在（{final_visible_joyride}个可见元素），将尝试强制操作...")
                else:
                    kuaishou_logger.info("新手引导处理完成")
            except RuntimeError:
                raise
            except Exception as e:
                kuaishou_logger.warning(f"处理新手引导时出错（可忽略）: {str(e)}")

            kuaishou_logger.info("正在填充标题和话题...")
            await page.get_by_text("描述").locator("xpath=following-sibling::div").click(force=True)
            kuaishou_logger.info("clear existing title")
            await page.keyboard.press("Backspace")
            await page.keyboard.press(get_select_all_shortcut())
            await page.keyboard.press("Delete")
            kuaishou_logger.info("filling new  title")
            await page.keyboard.type(self.title)
            await page.keyboard.press("Enter")

            for index, tag in enumerate(self.tags[:3], start=1):
                kuaishou_logger.info("正在添加第%s个话题" % index)
                await page.keyboard.type(f"#{tag} ")
                await asyncio.sleep(2)

            max_retries = 60
            retry_count = 0
            while retry_count < max_retries:
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                try:
                    number = await page.locator("text=上传中").count()
                    if number == 0:
                        kuaishou_logger.success("视频上传完毕")
                        break
                    if retry_count % 5 == 0:
                        kuaishou_logger.info("正在上传视频中...")
                    await asyncio.sleep(2)
                except Exception as e:
                    if page.is_closed():
                        raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                    kuaishou_logger.error(f"检查上传状态时发生错误: {e}")
                    await asyncio.sleep(2)
                retry_count += 1

            if retry_count == max_retries:
                kuaishou_logger.warning("超过最大重试次数，视频上传可能未完成。")

            await self.apply_content_type_declaration(page)

            if self.publish_date != 0:
                await self.set_schedule_time(page, self.publish_date)

            publish_attempt = 0
            while True:
                if page.is_closed():
                    raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")

                pre_verify = await self._wait_for_manual_security_verification(
                    page, context, stage_label="快手发布核身"
                )
                if pre_verify == "published":
                    kuaishou_logger.success("视频发布成功")
                    break
                if pre_verify == "verified":
                    publish_attempt = 0

                publish_attempt += 1
                try:
                    if "cp.kuaishou.com/article/manage/video" in str(page.url or ""):
                        kuaishou_logger.success("视频发布成功")
                        break
                    publish_button = page.get_by_text("发布", exact=True)
                    if await publish_button.count() > 0 and not await _detect_ks_security_challenge(page):
                        await publish_button.click()

                    await asyncio.sleep(1)
                    confirm_button = page.get_by_text("确认发布")
                    if await confirm_button.count() > 0 and not await _detect_ks_security_challenge(page):
                        await confirm_button.click()

                    await page.wait_for_url(
                        "https://cp.kuaishou.com/article/manage/video**",
                        timeout=4500,
                    )
                    kuaishou_logger.success("视频发布成功")
                    break
                except Exception as e:
                    if page.is_closed():
                        raise RuntimeError("本机发布浏览器窗口已关闭，已取消本次发布")
                    post_verify = await self._wait_for_manual_security_verification(
                        page, context, stage_label="快手发布核身"
                    )
                    if post_verify == "published":
                        kuaishou_logger.success("视频发布成功")
                        break
                    if post_verify == "verified":
                        publish_attempt = 0
                        continue
                    kuaishou_logger.info(f"视频正在发布中... ({publish_attempt})")
                    if publish_attempt >= 60:
                        screenshot_path = os.path.join(KUAISHOU_SCREENSHOT_DIR, f"ks_{int(asyncio.get_event_loop().time()*1000)}.png")
                        await page.screenshot(path=screenshot_path, full_page=True)
                        raise RuntimeError(f"快手发布等待超时: {e}")
                    await asyncio.sleep(1)

            await context.storage_state(path=self.account_file)
            kuaishou_logger.info('cookie更新完毕！')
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

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def set_schedule_time(self, page, publish_date):
        kuaishou_logger.info("click schedule")
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M:%S")
        await page.locator("label:text('发布时间')").locator('xpath=following-sibling::div').locator(
            '.ant-radio-input').nth(1).click()
        await asyncio.sleep(1)

        await page.locator('div.ant-picker-input input[placeholder="选择日期时间"]').click()
        await asyncio.sleep(1)

        await page.keyboard.press(get_select_all_shortcut())
        await page.keyboard.type(str(publish_date_hour))
        await page.keyboard.press("Enter")
        await asyncio.sleep(1)
