import json
import logging
import os
from pathlib import Path

from playwright.async_api import async_playwright, Page, BrowserContext

from publishers import register_publisher
from publishers.base import BasePublisher, PublishResult, PublishStatus

logger = logging.getLogger(__name__)

CREATOR_URL = "https://creator.douyin.com"
UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"


@register_publisher("douyin")
class DouyinPublisher(BasePublisher):
    """抖音发布器 - 通过 Playwright 浏览器自动化在抖音创作者平台发布图文内容"""

    name = "douyin"
    display_name = "抖音"

    def __init__(self, config: dict):
        super().__init__(config)
        self.cookie_file: str = config.get("cookie_file", "douyin_cookies.json")
        # 通用设置从 config 的 settings 读取，有默认值
        settings = config.get("settings", {})
        self.headless: bool = settings.get("headless", True)
        self.timeout: int = settings.get("timeout", 30) * 1000  # 转为毫秒

    # ── Cookie 持久化 ────────────────────────────────────────

    def _load_cookies(self) -> list[dict] | None:
        """从文件加载 cookies，文件不存在或格式错误返回 None"""
        if not os.path.exists(self.cookie_file):
            return None
        try:
            data = json.loads(Path(self.cookie_file).read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("加载抖音 cookies 失败: %s", e)
        return None

    def _save_cookies(self, cookies: list[dict]) -> None:
        """将 cookies 保存到文件"""
        try:
            Path(self.cookie_file).write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info("抖音 cookies 已保存到 %s", self.cookie_file)
        except OSError as e:
            logger.error("保存抖音 cookies 失败: %s", e)

    # ── 辅助方法 ─────────────────────────────────────────────

    async def _close_popups(self, page: Page) -> None:
        """尝试关闭页面上可能出现的各类弹窗"""
        popup_selectors = [
            # 常见的关闭按钮
            'div.semi-modal-close',
            'button.semi-modal-close',
            '[class*="close-btn"]',
            '[class*="closeBtn"]',
            '[class*="dialog-close"]',
            '[aria-label="关闭"]',
            '[aria-label="Close"]',
            # 抖音创作者平台常见弹窗
            '.douyin-creator-modal-close',
            '[class*="modal"] [class*="close"]',
            '[class*="popup"] [class*="close"]',
        ]
        for selector in popup_selectors:
            try:
                elements = await page.query_selector_all(selector)
                for el in elements:
                    if await el.is_visible():
                        await el.click()
                        await page.wait_for_timeout(500)
            except Exception:
                pass

    async def _is_logged_in(self, page: Page) -> bool:
        """检查当前页面是否已登录抖音创作者平台"""
        try:
            await page.goto(CREATOR_URL, wait_until="domcontentloaded", timeout=self.timeout)
            await page.wait_for_timeout(2000)
            await self._close_popups(page)

            # 检查是否被重定向到登录页
            if "login" in page.url:
                return False

            # 检查是否有创作者平台的特征元素（如头像、用户名等）
            logged_in = await page.query_selector(
                '[class*="avatar"], [class*="user-info"], [class*="creator-header"]'
            )
            if logged_in:
                return True

            # 进一步检查：如果页面没有登录相关按钮，大概率已登录
            login_btn = await page.query_selector(
                '[class*="login"], [class*="sign-in"], text=登录'
            )
            return login_btn is None

        except Exception as e:
            logger.warning("检查抖音登录状态时异常: %s", e)
            return False

    async def _create_context(self, playwright, headless: bool = True) -> BrowserContext:
        """创建浏览器上下文并加载 cookies"""
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        context.set_default_timeout(self.timeout)

        # 加载已保存的 cookies
        cookies = self._load_cookies()
        if cookies:
            await context.add_cookies(cookies)
            logger.info("已加载抖音 cookies")

        return context

    # ── 认证 ─────────────────────────────────────────────────

    async def authenticate(self) -> bool:
        """
        验证抖音登录状态。
        如果已有有效 cookies 则直接使用；否则打开可见浏览器引导用户扫码登录。
        """
        async with async_playwright() as p:
            # 先用无头模式检查现有 cookies 是否有效
            context = await self._create_context(p, headless=True)
            try:
                page = await context.new_page()
                if await self._is_logged_in(page):
                    logger.info("抖音已登录（使用已有 cookies）")
                    # 刷新保存 cookies
                    cookies = await context.cookies()
                    self._save_cookies(cookies)
                    return True
            finally:
                await context.close()

            # cookies 无效，打开可见浏览器让用户扫码登录
            logger.info("抖音需要扫码登录，正在打开浏览器...")
            context = await self._create_context(p, headless=False)
            try:
                page = await context.new_page()
                await page.goto(CREATOR_URL, wait_until="domcontentloaded", timeout=self.timeout)

                print("\n" + "=" * 50)
                print("请在浏览器中扫码登录抖音创作者平台")
                print("登录成功后程序将自动继续...")
                print("=" * 50 + "\n")

                # 等待用户登录成功：URL 不再包含 login 且页面有创作者平台特征
                try:
                    await page.wait_for_url(
                        lambda url: "login" not in url and "creator.douyin.com" in url,
                        timeout=120_000,  # 给用户 2 分钟扫码
                    )
                    await page.wait_for_timeout(3000)  # 等待页面完全加载
                    await self._close_popups(page)
                except Exception:
                    logger.error("抖音登录超时")
                    return False

                # 保存 cookies
                cookies = await context.cookies()
                self._save_cookies(cookies)
                logger.info("抖音扫码登录成功")
                return True

            except Exception as e:
                logger.error("抖音认证异常: %s", e)
                return False
            finally:
                await context.close()

    # ── 发布 ─────────────────────────────────────────────────

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """
        在抖音创作者平台发布图文内容。

        步骤:
        1. 启动浏览器并加载 cookies
        2. 导航到图文发布页
        3. 选择图文类型
        4. 上传图片（如有）
        5. 填写标题和内容描述
        6. 点击发布
        7. 等待发布成功
        """
        async with async_playwright() as p:
            context = await self._create_context(p, headless=self.headless)
            try:
                page = await context.new_page()

                # 检查登录状态
                if not await self._is_logged_in(page):
                    logger.warning("抖音未登录，尝试自动认证...")
                    await context.close()
                    if not await self.authenticate():
                        return self._make_result(
                            PublishStatus.FAILED, "抖音未登录，认证失败"
                        )
                    # 认证成功后重新创建上下文
                    context = await self._create_context(p, headless=self.headless)
                    page = await context.new_page()

                # 导航到发布页面
                logger.info("正在打开抖音图文发布页...")
                await page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=self.timeout)
                await page.wait_for_timeout(2000)
                await self._close_popups(page)

                # 选择图文发布类型
                try:
                    # 点击「图文」tab 或按钮
                    image_text_tab = page.locator('text=图文').first
                    if await image_text_tab.is_visible():
                        await image_text_tab.click()
                        await page.wait_for_timeout(1000)
                        logger.info("已选择图文发布类型")
                except Exception:
                    logger.debug("未找到图文类型选项卡，可能已默认选中或页面结构不同")

                # 上传图片
                if images:
                    logger.info("正在上传 %d 张图片...", len(images))
                    try:
                        # 查找文件上传输入框
                        file_input = page.locator('input[type="file"]').first
                        await file_input.set_input_files(images)
                        # 等待图片上传完成
                        await page.wait_for_timeout(3000 + len(images) * 2000)
                        logger.info("图片上传完成")
                    except Exception as e:
                        logger.error("图片上传失败: %s", e)
                        return self._make_result(
                            PublishStatus.FAILED, f"图片上传失败: {e}"
                        )

                # 填写标题
                if title:
                    try:
                        title_input = page.locator(
                            '[class*="title"] input, '
                            '[class*="title"] textarea, '
                            '[placeholder*="标题"], '
                            '[placeholder*="title"]'
                        ).first
                        await title_input.click()
                        await title_input.fill(title)
                        logger.info("已填写标题: %s", title)
                    except Exception as e:
                        logger.warning("填写标题失败（可能页面无标题字段）: %s", e)

                # 填写内容描述
                if content:
                    try:
                        # 抖音的描述输入框
                        desc_input = page.locator(
                            '[class*="desc"] [contenteditable="true"], '
                            '[class*="description"] textarea, '
                            '[class*="content"] [contenteditable="true"], '
                            '[placeholder*="描述"], '
                            '[placeholder*="作品描述"], '
                            '[data-placeholder*="描述"]'
                        ).first
                        await desc_input.click()
                        await desc_input.fill("")  # 先清空
                        await page.keyboard.type(content, delay=20)
                        logger.info("已填写内容描述")
                    except Exception as e:
                        logger.warning("填写描述失败: %s", e)

                await self._close_popups(page)

                # 点击发布按钮
                try:
                    publish_btn = page.locator(
                        'button:has-text("发布"), '
                        '[class*="publish"] button, '
                        '[class*="submit"] button'
                    ).first
                    await publish_btn.click()
                    logger.info("已点击发布按钮")
                except Exception as e:
                    logger.error("点击发布按钮失败: %s", e)
                    return self._make_result(
                        PublishStatus.FAILED, f"点击发布按钮失败: {e}"
                    )

                # 等待发布成功
                try:
                    # 等待出现成功提示或页面跳转
                    await page.wait_for_timeout(3000)
                    await self._close_popups(page)

                    # 检查是否有成功提示
                    success_indicator = await page.query_selector(
                        'text=发布成功, text=已发布, [class*="success"]'
                    )
                    # 或者页面已跳转到内容管理页
                    url_changed = "content/manage" in page.url or "content-manage" in page.url

                    if success_indicator or url_changed:
                        logger.info("抖音图文发布成功")
                        # 尝试获取发布后的链接
                        result_url = page.url if url_changed else ""
                        # 更新 cookies
                        cookies = await context.cookies()
                        self._save_cookies(cookies)
                        return self._make_result(
                            PublishStatus.SUCCESS, "发布成功", url=result_url
                        )

                    # 检查是否有错误提示
                    error_el = await page.query_selector(
                        '[class*="error"], [class*="fail"], text=失败'
                    )
                    if error_el:
                        error_text = await error_el.text_content() or "未知错误"
                        logger.error("抖音发布失败: %s", error_text)
                        return self._make_result(
                            PublishStatus.FAILED, f"发布失败: {error_text}"
                        )

                    # 无法确定结果，可能已成功
                    logger.warning("抖音发布结果不确定，可能已成功")
                    cookies = await context.cookies()
                    self._save_cookies(cookies)
                    return self._make_result(
                        PublishStatus.SUCCESS, "发布完成（请手动确认）"
                    )

                except Exception as e:
                    logger.error("等待抖音发布结果异常: %s", e)
                    return self._make_result(
                        PublishStatus.FAILED, f"等待发布结果异常: {e}"
                    )

            except Exception as e:
                logger.error("抖音发布过程异常: %s", e)
                return self._make_result(
                    PublishStatus.FAILED, f"发布过程异常: {e}"
                )
            finally:
                await context.close()
