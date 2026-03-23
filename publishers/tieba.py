import asyncio
import json
import logging
from pathlib import Path

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from publishers.base import BasePublisher, PublishResult, PublishStatus
from publishers import register_publisher

logger = logging.getLogger(__name__)

TIEBA_HOME = "https://tieba.baidu.com"
TIEBA_FORUM_URL = "https://tieba.baidu.com/f?kw={forum_name}"


@register_publisher("tieba")
class TiebaPublisher(BasePublisher):
    """百度贴吧发布器（基于 Playwright 浏览器自动化）"""

    name = "tieba"
    display_name = "百度贴吧"

    def __init__(self, config: dict):
        super().__init__(config)
        self.forum_name: str = config.get("forum_name", "")
        self.cookie_file: str = config.get("cookie_file", "tieba_cookies.json")
        settings = config.get("settings", {})
        self.headless: bool = settings.get("headless", True)
        self.timeout: int = settings.get("timeout", 30000)

    # ---- cookie 管理 ----

    def _load_cookies(self) -> list[dict] | None:
        """从 JSON 文件加载 cookies，文件不存在或格式错误时返回 None。"""
        path = Path(self.cookie_file)
        if not path.exists():
            return None
        try:
            cookies = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cookies, list):
                return cookies
            logger.warning("Cookie 文件格式不正确，忽略: %s", self.cookie_file)
            return None
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("读取 cookie 文件失败: %s", e)
            return None

    def _save_cookies(self, cookies: list[dict]) -> None:
        """将 cookies 保存到 JSON 文件。"""
        try:
            Path(self.cookie_file).write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info("Cookies 已保存到 %s", self.cookie_file)
        except OSError as e:
            logger.error("保存 cookie 文件失败: %s", e)

    # ---- 浏览器工具方法 ----

    async def _create_context(
        self, browser: Browser, cookies: list[dict] | None = None
    ) -> BrowserContext:
        """创建浏览器上下文并加载 cookies。"""
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        context.set_default_timeout(self.timeout)
        if cookies:
            await context.add_cookies(cookies)
        return context

    async def _is_logged_in(self, page: Page) -> bool:
        """通过检查 BDUSS cookie 判断是否已登录百度。"""
        try:
            context = page.context
            cookies = await context.cookies("https://tieba.baidu.com")
            return any(c["name"] == "BDUSS" for c in cookies)
        except Exception:
            return False

    # ---- 公开接口 ----

    async def authenticate(self) -> bool:
        """
        验证贴吧登录状态。

        流程：
        1. 加载 cookies，无头模式访问贴吧首页检测登录状态。
        2. 若已登录则返回 True。
        3. 若未登录，以有头模式重新打开浏览器，引导用户扫码登录。
        4. 登录成功后保存 cookies。
        """
        cookies = self._load_cookies()

        async with async_playwright() as pw:
            # 先用无头模式快速检测已有 cookies
            if cookies:
                print("[贴吧] 检测已有 cookies 是否有效...")
                browser = await pw.chromium.launch(headless=True)
                try:
                    context = await self._create_context(browser, cookies)
                    page = await context.new_page()
                    if await self._is_logged_in(page):
                        print("[贴吧] cookies 有效，已登录")
                        return True
                    print("[贴吧] cookies 已失效")
                finally:
                    await browser.close()

            # 打开有头浏览器让用户扫码登录
            print("[贴吧] 正在打开浏览器窗口，请用百度APP扫码登录...")
            print("[贴吧] 你有最多 2 分钟完成登录")
            browser = await pw.chromium.launch(headless=False)
            try:
                context = await self._create_context(browser)
                page = await context.new_page()

                # 直接打开贴吧首页，未登录会显示登录入口
                await page.goto(TIEBA_HOME, wait_until="domcontentloaded")
                await asyncio.sleep(2)

                # 尝试点击登录按钮触发登录弹窗
                try:
                    login_btn = page.locator(
                        ".u_login a, .u_login_btn, a.login-btn, "
                        ".head_login_btn, [class*='login']"
                    )
                    if await login_btn.first.is_visible():
                        await login_btn.first.click()
                        print("[贴吧] 已点击登录按钮，请扫码...")
                        await asyncio.sleep(2)
                except Exception:
                    pass

                # 轮询检测登录状态，最多等 120 秒
                for i in range(24):
                    await asyncio.sleep(5)
                    try:
                        # 检查页面上是否出现了用户信息元素
                        logged_in = await page.evaluate("""
                            () => {
                                // 检查页面上是否有用户名相关元素
                                const selectors = [
                                    '.u_username_title', '.user_name',
                                    '.u_name_title_zk', '.username',
                                    '[class*="user_name"]', '[class*="username"]'
                                ];
                                for (const sel of selectors) {
                                    const el = document.querySelector(sel);
                                    if (el && el.textContent.trim()) return true;
                                }
                                // 检查 cookie 中是否有 BDUSS
                                return document.cookie.includes('BDUSS');
                            }
                        """)
                        if logged_in:
                            print("[贴吧] 检测到登录成功！")
                            new_cookies = await context.cookies()
                            self._save_cookies(new_cookies)
                            print(f"[贴吧] cookies 已保存到 {self.cookie_file}")
                            return True
                    except Exception:
                        pass

                    # 每 30 秒刷新一下页面重新检测
                    if (i + 1) % 6 == 0:
                        try:
                            await page.goto(TIEBA_HOME, wait_until="domcontentloaded")
                            if await self._is_logged_in(page):
                                new_cookies = await context.cookies()
                                self._save_cookies(new_cookies)
                                print("[贴吧] 登录成功！cookies 已保存")
                                return True
                        except Exception:
                            pass

                print("[贴吧] 登录超时（2分钟），请重试")
                return False
            finally:
                await browser.close()

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """
        在指定贴吧发布帖子。

        Args:
            title: 帖子标题
            content: 帖子正文
            images: 图片文件路径列表（可选）

        Returns:
            PublishResult
        """
        if not self.forum_name:
            return self._make_result(
                PublishStatus.FAILED, message="未配置 forum_name（目标贴吧名称）"
            )

        cookies = self._load_cookies()
        if not cookies:
            return self._make_result(
                PublishStatus.FAILED,
                message="未找到 cookies，请先运行 authenticate() 登录",
            )

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=self.headless)
            try:
                context = await self._create_context(browser, cookies)
                page = await context.new_page()

                # 1. 检查登录状态
                if not await self._is_logged_in(page):
                    return self._make_result(
                        PublishStatus.FAILED,
                        message="Cookies 已失效，请重新运行 authenticate() 登录",
                    )

                # 2. 导航到目标贴吧
                forum_url = TIEBA_FORUM_URL.format(forum_name=self.forum_name)
                await page.goto(forum_url, wait_until="domcontentloaded")
                logger.info("已导航到贴吧: %s", self.forum_name)

                # 3. 点击发帖按钮
                post_btn = page.locator(
                    "div.add-post, div.add-btn, "
                    "a.btn_post, .new_post_btn, #new_post, .j_post, "
                    "button:has-text('发贴'), button:has-text('发帖'), "
                    "a:has-text('发贴'), a:has-text('发帖')"
                )
                await post_btn.first.click()
                print("[贴吧] 已点击发帖按钮")

                # 等待编辑器加载
                await asyncio.sleep(3)
                print(f"[贴吧] 编辑器页面: {page.url}")

                # 4. 填入标题（Quill 编辑器，第一个 ql-editor）
                ql_editors = page.locator("div.ql-editor[contenteditable='true']")
                await ql_editors.first.wait_for(state="visible", timeout=10000)
                title_editor = ql_editors.nth(0)
                await title_editor.click()
                await page.keyboard.type(title, delay=30)
                print(f"[贴吧] 已填入标题: {title}")

                # 5. 填入正文内容（Quill 编辑器，第二个 ql-editor）
                content_editor = ql_editors.nth(1)
                await content_editor.click()
                await page.keyboard.type(content, delay=10)
                print("[贴吧] 已填入正文内容")

                # 6. 上传图片（如果有）
                if images:
                    try:
                        file_input = page.locator("input[type='file']")
                        await file_input.first.set_input_files(images)
                        await asyncio.sleep(3)
                        print(f"[贴吧] 已上传 {len(images)} 张图片")
                    except Exception as e:
                        print(f"[贴吧] 图片上传失败，继续发布文字: {e}")

                # 7. 点击发布/提交按钮
                submit_btn = page.locator(
                    "div.issue-btn, "
                    "button:has-text('发布'), button:has-text('提交'), "
                    "button.tb_submit, button.poster_submit, "
                    "a.tb_submit, .poster_submit_btn, "
                    "#tb_poster .j_submit, button[type='submit']"
                )
                await submit_btn.first.click()
                print("[贴吧] 已点击发布按钮")

                # 8. 等待发布成功
                await asyncio.sleep(5)

                # 检测方式1: 页面跳转到帖子详情页
                if "/p/" in page.url:
                    post_url = page.url
                    print(f"[贴吧] 发布成功: {post_url}")
                    new_cookies = await context.cookies()
                    self._save_cookies(new_cookies)
                    return self._make_result(
                        PublishStatus.SUCCESS, message="发布成功", url=post_url,
                    )

                # 检测方式2: 弹窗消失（说明发布成功并关闭了编辑器）
                try:
                    editor_visible = await ql_editors.first.is_visible()
                    if not editor_visible:
                        print("[贴吧] 编辑器已关闭，发布可能成功")
                        new_cookies = await context.cookies()
                        self._save_cookies(new_cookies)
                        return self._make_result(
                            PublishStatus.SUCCESS, message="发布成功（编辑器已关闭）",
                        )
                except Exception:
                    pass

                # 检测方式3: 页面上出现成功提示
                try:
                    success_el = page.locator(
                        "[class*='success'], [class*='toast']"
                    )
                    if await success_el.first.is_visible():
                        print("[贴吧] 检测到成功提示")
                        new_cookies = await context.cookies()
                        self._save_cookies(new_cookies)
                        return self._make_result(
                            PublishStatus.SUCCESS, message="发布成功",
                        )
                except Exception:
                    pass

                # 再等一会儿检查跳转
                await asyncio.sleep(5)
                if "/p/" in page.url:
                    post_url = page.url
                    print(f"[贴吧] 发布成功: {post_url}")
                    new_cookies = await context.cookies()
                    self._save_cookies(new_cookies)
                    return self._make_result(
                        PublishStatus.SUCCESS, message="发布成功", url=post_url,
                    )

                # 截图保存用于调试
                await page.screenshot(path="tieba_debug_result.png")
                print(f"[贴吧] 发布结果不确定，截图已保存 tieba_debug_result.png")
                print(f"[贴吧] 当前URL: {page.url}")
                return self._make_result(
                    PublishStatus.FAILED, message="发布超时，未检测到成功确认"
                )

            except Exception as e:
                logger.error("贴吧发布过程异常: %s", e)
                return self._make_result(
                    PublishStatus.FAILED, message=f"发布异常: {e}"
                )
            finally:
                await browser.close()

    async def check_status(self) -> bool:
        """检查贴吧连接和登录状态。"""
        return await self.authenticate()
