# -*- coding: utf-8 -*-
from datetime import datetime

from playwright.async_api import Playwright, async_playwright, Page
import os
import asyncio

from social_upload.su_utils.base_social_media import set_init_script, launch_chromium_with_codecs
from social_upload.keyboard_shortcuts import get_select_all_shortcut
from social_upload.su_utils.log import xiaohongshu_logger, XIAOHONGSHU_SCREENSHOT_DIR

XHS_CONTENT_TYPE_DECLARATION_LABELS = {
    "ai_generated": "笔记含AI合成内容",
}

XHS_CONTENT_TYPE_DECLARATION_ALIASES = {
    "ai_generated": "ai_generated",
    "笔记含AI合成内容": "ai_generated",
}


async def cookie_auth(account_file):
    async with async_playwright() as playwright:
        browser = await launch_chromium_with_codecs(playwright, headless=True)
        context = await browser.new_context(storage_state=account_file)
        context = await set_init_script(context)
        # 创建一个新的页面
        page = await context.new_page()
        # 访问指定的 URL
        await page.goto("https://creator.xiaohongshu.com/creator-micro/content/upload")
        try:
            await page.wait_for_url("https://creator.xiaohongshu.com/creator-micro/content/upload", timeout=5000)
        except:
            print("[+] 等待5秒 cookie 失效")
            await context.close()
            await browser.close()
            return False
        # 2024.06.17 抖音创作者中心改版
        if await page.get_by_text('手机号登录').count() or await page.get_by_text('扫码登录').count():
            print("[+] 等待5秒 cookie 失效")
            return False
        else:
            print("[+] cookie 有效")
            return True


async def xiaohongshu_setup(account_file, handle=False):
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            # Todo alert message
            return False
        xiaohongshu_logger.info('[+] cookie文件不存在或已失效，即将自动打开浏览器，请扫码登录，登陆后会自动生成cookie文件')
        await xiaohongshu_cookie_gen(account_file)
    return True


async def xiaohongshu_cookie_gen(account_file):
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
        await page.goto("https://creator.xiaohongshu.com/")
        await page.pause()
        # 点击调试器的继续，保存cookie
        await context.storage_state(path=account_file)


class XiaoHongShuVideo(object):
    def __init__(self, title, file_path, tags, publish_date: datetime, account_file, thumbnail_path=None, declaration_type=None):
        self.title = title  # 视频标题
        self.file_path = file_path
        self.tags = tags
        self.publish_date = publish_date
        self.account_file = account_file
        self.date_format = '%Y年%m月%d日 %H:%M'
        # 小红书会自动读取视频第一帧作为封面，此参数保留但不使用
        self.thumbnail_path = thumbnail_path
        self.declaration_type = self.normalize_declaration_type(declaration_type)

    @staticmethod
    def normalize_declaration_type(declaration_type):
        value = str(declaration_type or "").strip()
        if not value:
            return None
        normalized = XHS_CONTENT_TYPE_DECLARATION_ALIASES.get(value)
        if normalized:
            return normalized
        raise ValueError(f"Unsupported XHS declaration type: {declaration_type}")

    def get_declaration_label(self):
        if not self.declaration_type:
            return ""
        return XHS_CONTENT_TYPE_DECLARATION_LABELS[self.declaration_type]

    async def set_schedule_time_xiaohongshu(self, page, publish_date):
        print("  [-] 正在设置定时发布时间...")
        print(f"publish_date: {publish_date}")

        # 使用文本内容定位元素
        # element = await page.wait_for_selector(
        #     'label:has-text("定时发布")',
        #     timeout=5000  # 5秒超时时间
        # )
        # await element.click()

        # # 选择包含特定文本内容的 label 元素
        publish_container = page.locator("div.publish-page").first
        if await publish_container.count() > 0:
            await publish_container.evaluate("(el) => { el.scrollTop = el.scrollHeight; }")
            await asyncio.sleep(0.5)

        schedule_checkbox = page.locator('input[type="checkbox"]').nth(1)
        # # 在选中的 label 元素下点击 checkbox
        await schedule_checkbox.wait_for(state="attached", timeout=10000)
        await schedule_checkbox.evaluate(
            "(el) => { const target = el.parentElement || el; target.click(); }"
        )
        await asyncio.sleep(1)
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M")
        print(f"publish_date_hour: {publish_date_hour}")

        await asyncio.sleep(1)
        date_input = page.locator("div.publish-page input.d-text").last
        await date_input.wait_for(state="visible", timeout=10000)
        await date_input.click()
        await page.keyboard.press(get_select_all_shortcut())
        await page.keyboard.type(str(publish_date_hour))
        await page.keyboard.press("Enter")

        await asyncio.sleep(1)

    async def apply_content_type_declaration(self, page: Page):
        if not self.declaration_type:
            return

        declaration_label = self.get_declaration_label()
        xiaohongshu_logger.info(f"[xhs] applying content declaration: {declaration_label}")

        trigger = page.get_by_text("添加内容类型声明", exact=False).first
        if await trigger.count() == 0:
            trigger = page.get_by_text("内容类型声明", exact=False).first
        if await trigger.count() == 0:
            raise RuntimeError("未找到“添加内容类型声明”入口")

        await trigger.scroll_into_view_if_needed()
        await trigger.click()
        await asyncio.sleep(0.5)

        option = page.get_by_text(declaration_label, exact=True).first
        await option.wait_for(state="visible", timeout=10000)
        await option.click()
        await asyncio.sleep(0.5)

        xiaohongshu_logger.info(f"[xhs] content declaration applied: {declaration_label}")

    async def handle_upload_error(self, page):
        xiaohongshu_logger.info('视频出错了，重新上传中')
        await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.file_path)

    async def _detect_upload_success(self, page, timeout=300):
        """检测视频上传是否成功，支持多种页面结构，带超时"""
        start_time = asyncio.get_event_loop().time()
        attempt = 0
        while True:
            attempt += 1
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                xiaohongshu_logger.error(f"  [-] 上传检测超时({timeout}秒)，将尝试继续执行...")
                # 超时后截图保存用于调试
                screenshot_path = os.path.join(XIAOHONGSHU_SCREENSHOT_DIR, f"xhs_upload_timeout_{int(asyncio.get_event_loop().time()*1000)}.png")
                await page.screenshot(path=screenshot_path, full_page=True)
                xiaohongshu_logger.info(f"  [-] 超时截图已保存: {screenshot_path}")
                break

            try:
                # 方法1: 检查页面中是否包含"上传成功"文本（最通用）
                page_text = await page.evaluate('() => document.body.innerText')
                if '上传成功' in page_text:
                    xiaohongshu_logger.info("[+] 方法1: 检测到页面包含'上传成功'文本!")
                    break

                # 方法2: 原始方式 - 检查upload-input的兄弟元素preview-new中的stage
                try:
                    upload_input = await page.wait_for_selector('input.upload-input', timeout=2000)
                    if upload_input:
                        preview_new = await upload_input.query_selector(
                            'xpath=following-sibling::div[contains(@class, "preview-new")]')
                        if preview_new:
                            stage_elements = await preview_new.query_selector_all('div.stage')
                            for stage in stage_elements:
                                text_content = await page.evaluate('(element) => element.textContent', stage)
                                if '上传成功' in text_content:
                                    xiaohongshu_logger.info("[+] 方法2: 检测到preview-new中的上传成功标识!")
                                    return
                except Exception:
                    pass

                # 方法3: 检查视频预览元素是否出现（上传成功后通常会显示预览）
                try:
                    video_preview = page.locator('video')
                    if await video_preview.count() > 0:
                        # 视频预览元素出现，可能上传已完成
                        xiaohongshu_logger.info("[+] 方法3: 检测到视频预览元素，上传可能已完成")
                        # 再等几秒确认
                        await asyncio.sleep(3)
                        page_text2 = await page.evaluate('() => document.body.innerText')
                        if '上传成功' in page_text2 or '重新上传' in page_text2:
                            xiaohongshu_logger.info("[+] 方法3: 确认上传成功!")
                            break
                except Exception:
                    pass

                # 方法4: 检查是否有"重新上传"按钮（上传完成后才会出现）
                try:
                    reupload = page.locator('text=重新上传')
                    if await reupload.count() > 0:
                        xiaohongshu_logger.info("[+] 方法4: 检测到'重新上传'按钮，上传已完成!")
                        break
                except Exception:
                    pass

                if attempt % 10 == 0:
                    xiaohongshu_logger.info(f"  [-] 已等待{int(elapsed)}秒，继续检测上传状态...")

            except Exception as e:
                xiaohongshu_logger.warning(f"  [-] 检测过程出错: {str(e)}，重新尝试...")

            await asyncio.sleep(2)

    async def _fill_title(self, page):
        """填充标题，支持多种页面结构"""
        xiaohongshu_logger.info(f'  [-] 正在填充标题...')
        title_text = self.title[:30]

        # 方法1: 新版标题输入框
        title_container = page.locator('div.plugin.title-container').locator('input.d-text')
        if await title_container.count():
            await title_container.fill(title_text)
            xiaohongshu_logger.info(f'  [-] 方法1填充标题成功: {title_text}')
            return

        # 方法2: 通过input[name]或placeholder定位
        try:
            title_input = page.locator('input[placeholder*="标题"], input[placeholder*="title"]')
            if await title_input.count():
                await title_input.fill(title_text)
                xiaohongshu_logger.info(f'  [-] 方法2填充标题成功: {title_text}')
                return
        except Exception:
            pass

        # 方法3: contenteditable的标题区域
        try:
            titlecontainer = page.locator(".notranslate").first
            if await titlecontainer.count():
                await titlecontainer.click()
                await page.keyboard.press(get_select_all_shortcut())
                await page.keyboard.press("Delete")
                await page.keyboard.type(title_text)
                await page.keyboard.press("Enter")
                xiaohongshu_logger.info(f'  [-] 方法3填充标题成功: {title_text}')
                return
        except Exception:
            pass

        xiaohongshu_logger.warning(f'  [-] 标题填充可能失败，所有方法都未成功')

    async def _fill_tags(self, page):
        """填充话题标签"""
        if not self.tags:
            return
        xiaohongshu_logger.info(f'  [-] 正在填充话题标签...')
        # 尝试多种标签输入选择器
        tag_selectors = [
            ".tiptap.ProseMirror",
            "div[contenteditable='true'].ProseMirror",
            "div[contenteditable='true']",
        ]
        css_selector = None
        for sel in tag_selectors:
            try:
                el = page.locator(sel)
                if await el.count() > 0:
                    css_selector = sel
                    xiaohongshu_logger.info(f'  [-] 使用标签选择器: {sel}')
                    break
            except Exception:
                continue

        if not css_selector:
            xiaohongshu_logger.warning('  [-] 未找到标签输入框，跳过标签填充')
            return

        for i, tag in enumerate(self.tags, start=1):
            try:
                await page.type(css_selector, "#" + tag)
                await asyncio.sleep(2)
                await page.keyboard.press("Enter")
                xiaohongshu_logger.info(f'  [-] 已添加标签 {i}/{len(self.tags)}: #{tag}')
            except Exception as e:
                xiaohongshu_logger.warning(f'  [-] 添加标签 #{tag} 失败: {e}')
        xiaohongshu_logger.info(f'总共添加{len(self.tags)}个话题')

    async def _click_publish(self, page, max_retries=60):
        """点击发布按钮并等待成功，带最大重试次数"""
        xiaohongshu_logger.info('  [-] 准备点击发布按钮...')

        # 先等待发布按钮可见
        publish_button = None
        button_selectors = []
        if self.publish_date != 0:
            button_selectors = [
                'button:has-text("定时发布")',
                'button:has-text("定时")',
                'button.custom-button.bg-red',
            ]
        else:
            button_selectors = [
                'button:has-text("发布")',
                'button.css-k4xwlu',  # 备用class选择器
                'button.publishBtn',
                'button.custom-button.bg-red',
            ]

        # 检查按钮是否存在
        for sel in button_selectors:
            try:
                btn = page.locator(sel).first
                if await btn.count() > 0:
                    is_visible = await btn.is_visible()
                    xiaohongshu_logger.info(f'  [-] 找到发布按钮: {sel}, 可见: {is_visible}')
                    publish_button = btn
                    break
            except Exception:
                continue

        if not publish_button:
            xiaohongshu_logger.error('  [-] 未找到发布按钮!')
            screenshot_path = os.path.join(XIAOHONGSHU_SCREENSHOT_DIR, f"xhs_no_publish_btn_{int(asyncio.get_event_loop().time()*1000)}.png")
            await page.screenshot(path=screenshot_path, full_page=True)
            xiaohongshu_logger.error(f'  [-] 截图已保存: {screenshot_path}')
            raise Exception("未找到发布按钮")

        # 成功URL模式
        success_patterns = [
            "https://creator.xiaohongshu.com/publish/success**",
            "https://creator.xiaohongshu.com/publish/success?**",
            "**/publish/success**",
        ]

        for retry in range(max_retries):
            try:
                # 检查按钮是否被禁用
                is_disabled = await publish_button.is_disabled()
                if is_disabled:
                    if retry % 10 == 0:
                        xiaohongshu_logger.info(f'  [-] 发布按钮暂时不可点击，等待中... (第{retry+1}次)')
                    await asyncio.sleep(1)
                    continue

                await publish_button.click()
                xiaohongshu_logger.info(f'  [-] 已点击发布按钮 (第{retry+1}次)')

                # 尝试多种成功URL模式
                for pattern in success_patterns:
                    try:
                        await page.wait_for_url(pattern, timeout=5000)
                        xiaohongshu_logger.success("  [-] 视频发布成功!")
                        return True
                    except Exception:
                        pass

                # 检查当前URL是否已经跳转到成功页面
                current_url = page.url
                if 'publish/success' in current_url:
                    xiaohongshu_logger.success(f"  [-] 视频发布成功! URL: {current_url}")
                    return True

                # 检查页面是否有发布成功的提示文本
                try:
                    page_text = await page.evaluate('() => document.body.innerText')
                    if '发布成功' in page_text or '笔记发布成功' in page_text:
                        xiaohongshu_logger.success("  [-] 检测到页面发布成功提示!")
                        return True
                except Exception:
                    pass

            except Exception as e:
                if retry % 10 == 0:
                    xiaohongshu_logger.info(f"  [-] 发布重试中... 第{retry+1}次, 错误: {str(e)[:100]}")

            # 每10次重试截图一次
            if retry > 0 and retry % 20 == 0:
                screenshot_path = os.path.join(XIAOHONGSHU_SCREENSHOT_DIR, f"xhs_publish_retry_{retry}_{int(asyncio.get_event_loop().time()*1000)}.png")
                await page.screenshot(path=screenshot_path, full_page=True)
                xiaohongshu_logger.info(f"  [-] 重试截图已保存: {screenshot_path}")

            await asyncio.sleep(1)

        # 超过最大重试次数
        xiaohongshu_logger.error(f"  [-] 发布超过最大重试次数({max_retries})!")
        screenshot_path = os.path.join(XIAOHONGSHU_SCREENSHOT_DIR, f"xhs_publish_failed_{int(asyncio.get_event_loop().time()*1000)}.png")
        await page.screenshot(path=screenshot_path, full_page=True)
        xiaohongshu_logger.error(f"  [-] 失败截图已保存: {screenshot_path}")
        raise Exception(f"发布失败: 超过最大重试次数({max_retries})")

    async def upload(self, playwright: Playwright) -> None:
        # 使用 Chromium 浏览器启动一个浏览器实例
        browser = await launch_chromium_with_codecs(playwright, headless=False)
        # 创建一个浏览器上下文，使用指定的 cookie 文件
        context = await browser.new_context(
            viewport={"width": 1600, "height": 900},
            storage_state=f"{self.account_file}",
            permissions=[],  # 禁用所有权限请求
            geolocation=None,  # 禁用地理位置
            locale='zh-CN',  # 设置语言为中文
            timezone_id='Asia/Shanghai'  # 设置时区
        )
        context = await set_init_script(context)

        # 创建一个新的页面
        page = await context.new_page()
        # 访问指定的 URL
        await page.goto("https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video")
        xiaohongshu_logger.info(f'[+]正在上传-------{self.title}.mp4')
        # 等待页面跳转到指定的 URL，没进入，则自动等待到超时
        xiaohongshu_logger.info(f'[-] 正在打开主页...')

        # 等待页面加载完成（兼容URL可能变化的情况）
        try:
            await page.wait_for_url("https://creator.xiaohongshu.com/publish/publish**", timeout=15000)
        except Exception:
            xiaohongshu_logger.warning(f'  [-] 页面URL未完全匹配，当前URL: {page.url}')
            # 只要在creator.xiaohongshu.com域名下就继续
            if 'creator.xiaohongshu.com' not in page.url:
                raise Exception(f"页面跳转异常: {page.url}")

        await asyncio.sleep(2)  # 等待页面元素加载
        xiaohongshu_logger.info(f'  [-] 页面已加载，当前URL: {page.url}')

        # 查找上传输入框（兼容多种选择器）
        upload_selectors = [
            "div[class^='upload-content'] input[class='upload-input']",
            "input.upload-input",
            "input[type='file']",
        ]
        upload_input_found = False
        for sel in upload_selectors:
            try:
                upload_el = page.locator(sel).first
                if await upload_el.count() > 0:
                    await upload_el.set_input_files(self.file_path)
                    xiaohongshu_logger.info(f'  [-] 使用选择器 {sel} 上传文件成功')
                    upload_input_found = True
                    break
            except Exception as e:
                xiaohongshu_logger.warning(f'  [-] 选择器 {sel} 失败: {e}')
                continue

        if not upload_input_found:
            screenshot_path = os.path.join(XIAOHONGSHU_SCREENSHOT_DIR, f"xhs_no_upload_input_{int(asyncio.get_event_loop().time()*1000)}.png")
            await page.screenshot(path=screenshot_path, full_page=True)
            xiaohongshu_logger.error(f'  [-] 未找到上传输入框! 截图: {screenshot_path}')
            raise Exception("未找到上传输入框")

        # 等待上传完成（带超时，支持多种检测方式）
        await self._detect_upload_success(page, timeout=300)

        # 小红书会自动读取视频第一帧作为封面，不需要单独上传
        # await self.set_thumbnail(page, self.thumbnail_path)

        await asyncio.sleep(2)

        # 填充标题
        await self._fill_title(page)

        # 填充标签
        await self._fill_tags(page)
        await self.apply_content_type_declaration(page)

        if self.publish_date != 0:
            await self.set_schedule_time_xiaohongshu(page, self.publish_date)

        # 点击发布按钮并等待成功
        await self._click_publish(page)

        await context.storage_state(path=self.account_file)  # 保存cookie
        xiaohongshu_logger.success('  [-]cookie更新完毕！')
        await asyncio.sleep(2)  # 这里延迟是为了方便眼睛直观的观看
        # 关闭浏览器上下文和浏览器实例
        await context.close()
        await browser.close()

    async def set_thumbnail(self, page: Page, thumbnail_path: str):
        if thumbnail_path:
            # 打开封面编辑弹窗（兼容多版本：文本按钮或卡片“设置封面”）
            try:
                container = page.locator('div.default.column.center.pointer.row')
                await container.get_by_text("设置封面").click()
                xiaohongshu_logger.info("设置封面成功")
            except Exception:
                xiaohongshu_logger.error("设置封面失败，尝试使用旧选择器")
                try:
                    await page.locator('div.text:has-text("设置封面")').first.click()
                except Exception:
                    pass

            # 等弹窗出现
            try:
                # 新版弹窗容器
                await page.wait_for_selector("div.upload-btn, div.semi-modal-content:visible", timeout=5000)
                xiaohongshu_logger.info("等待上传封面的弹窗出现了")
            except Exception:
                xiaohongshu_logger.warning("未识别到等待的弹窗出现")
                await page.wait_for_timeout(500)

            # 新版：点击“上传图片”并通过文件选择器上传
            if await page.locator('div.upload-btn:has-text("上传图片")').first.count():
                async with page.expect_file_chooser() as fc_info:
                    await page.locator('div.upload-btn:has-text("上传图片")').first.click()
                file_chooser = await fc_info.value
                await file_chooser.set_files(thumbnail_path)
            else:
                # 若存在隐藏 input[type=file]
                xiaohongshu_logger.info("未识别到上传图片按钮，尝试使用旧选择器")
                possible_input = page.locator('div.upload-btn input[type="file"]')
                await possible_input.set_input_files(thumbnail_path)


            # 等待上传稳定
            await page.wait_for_timeout(2000)

            # 优先点击“确定”，若无则点击“完成”
            try:
                confirm_btn = page.locator("button:visible:has-text('确定')").first
                await confirm_btn.click()
                xiaohongshu_logger.info("点击确定按钮成功")
            except Exception:
                pass

    async def set_location(self, page: Page, location: str = "青岛市"):
        print(f"开始设置位置: {location}")
        
        # 点击地点输入框
        print("等待地点输入框加载...")
        loc_ele = await page.wait_for_selector('div.d-text.d-select-placeholder.d-text-ellipsis.d-text-nowrap')
        print(f"已定位到地点输入框: {loc_ele}")
        await loc_ele.click()
        print("点击地点输入框完成")
        
        # 输入位置名称
        print(f"等待1秒后输入位置名称: {location}")
        await page.wait_for_timeout(1000)
        await page.keyboard.type(location)
        print(f"位置名称输入完成: {location}")
        
        # 等待下拉列表加载
        print("等待下拉列表加载...")
        dropdown_selector = 'div.d-popover.d-popover-default.d-dropdown.--size-min-width-large'
        await page.wait_for_timeout(3000)
        try:
            await page.wait_for_selector(dropdown_selector, timeout=3000)
            print("下拉列表已加载")
        except:
            print("下拉列表未按预期显示，可能结构已变化")
        
        # 增加等待时间以确保内容加载完成
        print("额外等待1秒确保内容渲染完成...")
        await page.wait_for_timeout(1000)
        
        # 尝试更灵活的XPath选择器
        print("尝试使用更灵活的XPath选择器...")
        flexible_xpath = (
            f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
            f'//div[contains(@class, "d-options-wrapper")]'
            f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
            f'//div[contains(@class, "name") and text()="{location}"]'
        )
        await page.wait_for_timeout(3000)
        
        # 尝试定位元素
        print(f"尝试定位包含'{location}'的选项...")
        try:
            # 先尝试使用更灵活的选择器
            location_option = await page.wait_for_selector(
                flexible_xpath,
                timeout=3000
            )
            
            if location_option:
                print(f"使用灵活选择器定位成功: {location_option}")
            else:
                # 如果灵活选择器失败，再尝试原选择器
                print("灵活选择器未找到元素，尝试原始选择器...")
                location_option = await page.wait_for_selector(
                    f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    f'//div[contains(@class, "d-options-wrapper")]'
                    f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    f'/div[1]//div[contains(@class, "name") and text()="{location}"]',
                    timeout=2000
                )
            
            # 滚动到元素并点击
            print("滚动到目标选项...")
            await location_option.scroll_into_view_if_needed()
            print("元素已滚动到视图内")
            
            # 增加元素可见性检查
            is_visible = await location_option.is_visible()
            print(f"目标选项是否可见: {is_visible}")
            
            # 点击元素
            print("准备点击目标选项...")
            await location_option.click()
            print(f"成功选择位置: {location}")
            return True
            
        except Exception as e:
            print(f"定位位置失败: {e}")
            
            # 打印更多调试信息
            print("尝试获取下拉列表中的所有选项...")
            try:
                all_options = await page.query_selector_all(
                    '//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    '//div[contains(@class, "d-options-wrapper")]'
                    '//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    '/div'
                )
                print(f"找到 {len(all_options)} 个选项")
                
                # 打印前3个选项的文本内容
                for i, option in enumerate(all_options[:3]):
                    option_text = await option.inner_text()
                    print(f"选项 {i+1}: {option_text.strip()[:50]}...")
                    
            except Exception as e:
                print(f"获取选项列表失败: {e}")
                
            # 截图保存（取消注释使用）
            # await page.screenshot(path=f"location_error_{location}.png")
            return False

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
