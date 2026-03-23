import json
import logging
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright, Browser, BrowserContext, Page, Frame

from publishers import register_publisher
from publishers.base import BasePublisher, PublishResult, PublishStatus

logger = logging.getLogger(__name__)

QZONE_HOME_URL = "https://user.qzone.qq.com"
QZONE_LOGIN_URL = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"


def _extract_qq_number(url: str) -> str:
    """从 QQ 空间 URL 中提取 QQ 号码。"""
    match = re.search(r"user\.qzone\.qq\.com/(\d+)", url)
    return match.group(1) if match else ""


@register_publisher("qq")
class QQZonePublisher(BasePublisher):
    """QQ空间发布器（基于 Playwright 浏览器自动化）"""

    name = "qq"
    display_name = "QQ空间"

    def __init__(self, config: dict):
        super().__init__(config)
        self.cookie_file: str = config.get("cookie_file", "qq_cookies.json")
        self.headless: bool = config.get("headless", True)
        self.timeout: int = config.get("timeout", 30) * 1000  # 转为毫秒
        self.qq_number: str = config.get("qq_number", "")

    # ── Cookie 持久化 ───────────────────────────────────────────

    def _load_cookies(self) -> list[dict] | None:
        """从 JSON 文件加载 cookies，文件不存在或解析失败返回 None。"""
        path = Path(self.cookie_file)
        if not path.exists():
            logger.debug("Cookie 文件不存在: %s", self.cookie_file)
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                cookies = json.load(f)
            if isinstance(cookies, list) and cookies:
                logger.info("已加载 %d 条 cookies", len(cookies))
                return cookies
            return None
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("加载 cookies 失败: %s", e)
            return None

    def _save_cookies(self, cookies: list[dict]) -> None:
        """将 cookies 持久化到 JSON 文件。"""
        try:
            with open(self.cookie_file, "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            logger.info("已保存 %d 条 cookies 到 %s", len(cookies), self.cookie_file)
        except OSError as e:
            logger.error("保存 cookies 失败: %s", e)

    # ── 浏览器上下文 ─────────────────────────────────────────────

    async def _create_context(
        self, playwright, headless: bool | None = None
    ) -> tuple[Browser, BrowserContext]:
        """创建浏览器和上下文，自动加载已有 cookies。"""
        if headless is None:
            headless = self.headless

        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        context.set_default_timeout(self.timeout)

        cookies = self._load_cookies()
        if cookies:
            await context.add_cookies(cookies)

        return browser, context

    # ── 登录状态检测 ─────────────────────────────────────────────

    async def _is_logged_in(self, page: Page) -> bool:
        """检测 QQ 空间是否已登录。
        
        QQ 空间使用 iframe 嵌套，登录后页面 URL 会包含 QQ 号码，
        且页面中不会出现登录提示框。
        """
        try:
            await page.goto(QZONE_HOME_URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

            current_url = page.url
            # 登录成功后 URL 会变为 https://user.qzone.qq.com/{qq号}
            qq_number = _extract_qq_number(current_url)
            if qq_number:
                self.qq_number = qq_number
                logger.info("已登录 QQ 空间，QQ号: %s", self.qq_number)
                return True

            # 检查页面是否有登录框（未登录时会跳转到登录页或显示登录框）
            login_frame = page.frame(url=re.compile(r"xui\.ptlogin2\.qq\.com"))
            if login_frame:
                logger.info("检测到登录框，未登录")
                return False

            # 检查是否有登录按钮
            login_btn = await page.query_selector("#login_div, .login_btn, #login-button")
            if login_btn:
                return False

            # 如果 URL 没变还是首页，大概率未登录
            if current_url.rstrip("/") == QZONE_HOME_URL.rstrip("/"):
                return False

            return False
        except Exception as e:
            logger.warning("检测登录状态失败: %s", e)
            return False

    # ── 认证 ─────────────────────────────────────────────────────

    async def authenticate(self) -> bool:
        """验证 QQ 空间登录状态。
        
        如果 cookies 有效直接通过；否则打开可见浏览器让用户手动登录（扫码或账密），
        登录成功后保存 cookies。
        """
        async with async_playwright() as pw:
            # 先用 headless 检查 cookies 是否有效
            browser, context = await self._create_context(pw, headless=True)
            try:
                page = await context.new_page()
                if await self._is_logged_in(page):
                    cookies = await context.cookies()
                    self._save_cookies(cookies)
                    return True
            finally:
                await browser.close()

            # Cookies 无效，打开可见浏览器让用户手动登录
            logger.info("QQ 空间需要登录，正在打开浏览器...")
            browser, context = await self._create_context(pw, headless=False)
            try:
                page = await context.new_page()
                await page.goto(QZONE_HOME_URL, wait_until="domcontentloaded")
                await page.wait_for_timeout(2000)

                logger.info("请在浏览器中完成 QQ 登录（扫码或账号密码）...")
                print("\n" + "=" * 50)
                print("请在打开的浏览器中登录 QQ 空间")
                print("支持扫码登录或账号密码登录")
                print("登录成功后程序将自动继续...")
                print("=" * 50 + "\n")

                # 等待用户登录完成：URL 中出现 QQ 号码
                try:
                    await page.wait_for_url(
                        re.compile(r"user\.qzone\.qq\.com/\d+"),
                        timeout=120_000,  # 2 分钟超时
                    )
                except Exception:
                    # URL 可能不变，尝试等待页面中登录态的标志出现
                    try:
                        await page.wait_for_selector(
                            "#QM_OwnerInfo_Icon, .user-name, #container",
                            timeout=120_000,
                        )
                    except Exception:
                        logger.error("等待登录超时")
                        return False

                await page.wait_for_timeout(2000)

                # 提取 QQ 号码
                qq_number = _extract_qq_number(page.url)
                if qq_number:
                    self.qq_number = qq_number

                # 保存 cookies
                cookies = await context.cookies()
                self._save_cookies(cookies)
                logger.info("QQ 空间登录成功，QQ号: %s", self.qq_number)
                return True
            except Exception as e:
                logger.error("QQ 空间登录过程异常: %s", e)
                return False
            finally:
                await browser.close()

    # ── QQ 空间 iframe 处理 ──────────────────────────────────────

    async def _get_app_frame(self, page: Page) -> Frame | None:
        """获取 QQ 空间主内容 iframe。
        
        QQ 空间页面结构大量使用 iframe，主要内容在 app frame 中。
        """
        # 等待主 iframe 加载
        try:
            await page.wait_for_selector(
                "iframe#app_canvas_frame, iframe.app_canvas_frame",
                timeout=self.timeout,
            )
        except Exception:
            pass

        # 尝试获取 app_canvas_frame
        frame = page.frame(name="app_canvas_frame")
        if frame:
            return frame

        # 备选：通过 URL 模式查找内容 frame
        for f in page.frames:
            if "qzone.qq.com" in (f.url or "") and f != page.main_frame:
                return f

        return page.main_frame

    # ── 发布 ─────────────────────────────────────────────────────

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """发布内容到 QQ 空间。
        
        长文章（有标题）使用日志功能，短内容使用说说功能。
        """
        if not self.qq_number:
            # 尝试认证以获取 QQ 号码
            authed = await self.authenticate()
            if not authed:
                return self._make_result(PublishStatus.FAILED, "未登录，无法发布")

        # 根据内容长度和标题决定使用说说还是日志
        use_blog = bool(title and len(content) > 500)

        async with async_playwright() as pw:
            browser, context = await self._create_context(pw)
            try:
                page = await context.new_page()

                if use_blog:
                    result = await self._publish_blog(page, title, content, images)
                else:
                    result = await self._publish_shuoshuo(page, title, content, images)

                # 发布完成后更新 cookies
                cookies = await context.cookies()
                self._save_cookies(cookies)

                return result
            except Exception as e:
                logger.error("QQ 空间发布异常: %s", e)
                return self._make_result(PublishStatus.FAILED, f"发布异常: {e}")
            finally:
                await browser.close()

    async def _publish_shuoshuo(
        self, page: Page, title: str, content: str, images: list[str] | None
    ) -> PublishResult:
        """发布说说（短内容）。"""
        try:
            url = f"{QZONE_HOME_URL}/{self.qq_number}"
            await page.goto(url, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

            # 拼接标题到内容
            text = f"【{title}】\n{content}" if title else content

            # QQ 空间说说编辑区在 iframe 内
            app_frame = await self._get_app_frame(page)
            if not app_frame:
                return self._make_result(PublishStatus.FAILED, "无法获取 QQ 空间内容框架")

            # 点击说说输入区域激活编辑器
            textarea = await app_frame.wait_for_selector(
                "textarea.txt-box, #post_text, .content-box textarea, "
                "[name='content'], .talk_input_editor",
                timeout=self.timeout,
            )
            if not textarea:
                # 尝试点击"说说"入口
                talk_entry = await app_frame.query_selector(
                    ".icon-talk, .talk-icon, a[href*='mood']"
                )
                if talk_entry:
                    await talk_entry.click()
                    await page.wait_for_timeout(2000)
                    textarea = await app_frame.wait_for_selector(
                        "textarea.txt-box, #post_text, .content-box textarea",
                        timeout=self.timeout,
                    )

            if not textarea:
                return self._make_result(PublishStatus.FAILED, "找不到说说输入框")

            await textarea.click()
            await page.wait_for_timeout(500)
            await textarea.fill(text)

            # 上传图片
            if images:
                await self._upload_images(app_frame, page, images)

            # 点击发布按钮
            publish_btn = await app_frame.wait_for_selector(
                "button.post-btn, a.btn-post, #QM_OwnerInfo_PostBtn, "
                ".submit-btn, button[type='submit'], .btn_publish",
                timeout=self.timeout,
            )
            if not publish_btn:
                return self._make_result(PublishStatus.FAILED, "找不到发布按钮")

            await publish_btn.click()
            await page.wait_for_timeout(3000)

            logger.info("QQ 空间说说发布成功")
            return self._make_result(
                PublishStatus.SUCCESS,
                "说说发布成功",
                url=f"https://user.qzone.qq.com/{self.qq_number}",
            )

        except Exception as e:
            logger.error("发布说说失败: %s", e)
            return self._make_result(PublishStatus.FAILED, f"发布说说失败: {e}")

    async def _publish_blog(
        self, page: Page, title: str, content: str, images: list[str] | None
    ) -> PublishResult:
        """发布日志（长文章）。"""
        try:
            blog_url = f"{QZONE_HOME_URL}/{self.qq_number}/blog"
            await page.goto(blog_url, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

            app_frame = await self._get_app_frame(page)
            if not app_frame:
                return self._make_result(PublishStatus.FAILED, "无法获取 QQ 空间内容框架")

            # 点击写日志按钮
            write_btn = await app_frame.query_selector(
                "a.write-blog, .btn-write, [href*='writeblog'], "
                ".blog-write-btn, a[title='写日志']"
            )
            if write_btn:
                await write_btn.click()
                await page.wait_for_timeout(3000)
                # 写日志页面可能在新 frame 中
                app_frame = await self._get_app_frame(page)

            # 填写标题
            title_input = await app_frame.wait_for_selector(
                "input.blog-title, input[name='title'], #blogTitle, "
                ".title-input input, input[placeholder*='标题']",
                timeout=self.timeout,
            )
            if not title_input:
                return self._make_result(PublishStatus.FAILED, "找不到日志标题输入框")

            await title_input.click()
            await title_input.fill(title)

            # 填写内容 - 日志编辑器可能是富文本编辑器（iframe 内嵌）
            content_filled = False

            # 尝试方式 1：直接找到文本区域
            content_area = await app_frame.query_selector(
                "textarea.blog-content, #blogContent, "
                ".content-editor textarea, [name='content']"
            )
            if content_area:
                await content_area.click()
                await content_area.fill(content)
                content_filled = True

            # 尝试方式 2：富文本编辑器 iframe
            if not content_filled:
                editor_frame = None
                for f in page.frames:
                    frame_url = f.url or ""
                    if "editor" in frame_url or f.name in ("editorFrame", "ueditor_0"):
                        editor_frame = f
                        break

                if editor_frame:
                    body = await editor_frame.wait_for_selector(
                        "body", timeout=self.timeout
                    )
                    if body:
                        await body.click()
                        # 对于富文本编辑器，使用 innerHTML 设置内容
                        await editor_frame.evaluate(
                            f"document.body.innerHTML = {json.dumps(content)}"
                        )
                        content_filled = True

            # 尝试方式 3：contenteditable 区域
            if not content_filled:
                editable = await app_frame.query_selector(
                    "[contenteditable='true'], .ql-editor, .editor-content"
                )
                if editable:
                    await editable.click()
                    await editable.evaluate(
                        f"this.innerHTML = {json.dumps(content)}"
                    )
                    content_filled = True

            if not content_filled:
                return self._make_result(PublishStatus.FAILED, "找不到日志内容编辑区域")

            # 上传图片
            if images:
                await self._upload_images(app_frame, page, images)

            # 点击发布按钮
            publish_btn = await app_frame.wait_for_selector(
                "button.blog-publish, a.btn-publish, #submitBlog, "
                ".publish-btn, button[type='submit']",
                timeout=self.timeout,
            )
            if not publish_btn:
                return self._make_result(PublishStatus.FAILED, "找不到日志发布按钮")

            await publish_btn.click()
            await page.wait_for_timeout(5000)

            logger.info("QQ 空间日志发布成功")
            return self._make_result(
                PublishStatus.SUCCESS,
                "日志发布成功",
                url=f"https://user.qzone.qq.com/{self.qq_number}/blog",
            )

        except Exception as e:
            logger.error("发布日志失败: %s", e)
            return self._make_result(PublishStatus.FAILED, f"发布日志失败: {e}")

    async def _upload_images(
        self, frame: Frame, page: Page, images: list[str]
    ) -> None:
        """上传图片到 QQ 空间编辑器。"""
        for image_path in images:
            if not os.path.exists(image_path):
                logger.warning("图片文件不存在，跳过: %s", image_path)
                continue
            try:
                # 查找图片上传按钮或文件输入框
                file_input = await frame.query_selector(
                    "input[type='file'], input[accept*='image']"
                )
                if file_input:
                    await file_input.set_input_files(image_path)
                    await page.wait_for_timeout(2000)
                    logger.info("已上传图片: %s", image_path)
                    continue

                # 尝试点击上传图片按钮触发文件选择器
                upload_btn = await frame.query_selector(
                    ".img-upload, .upload-pic, [title*='图片'], "
                    "[title*='照片'], .icon-photo, a.photo-btn"
                )
                if upload_btn:
                    async with page.expect_file_chooser(timeout=5000) as fc_info:
                        await upload_btn.click()
                    file_chooser = await fc_info.value
                    await file_chooser.set_files(image_path)
                    await page.wait_for_timeout(2000)
                    logger.info("已上传图片: %s", image_path)
                else:
                    logger.warning("找不到图片上传入口，跳过: %s", image_path)

            except Exception as e:
                logger.warning("上传图片失败 %s: %s", image_path, e)
