import httpx
import logging

from publishers import register_publisher
from publishers.base import BasePublisher, PublishResult, PublishStatus
from utils.markdown_converter import md_to_plain_text

logger = logging.getLogger(__name__)

WEIBO_MAX_LENGTH = 140


@register_publisher("weibo")
class WeiboPublisher(BasePublisher):
    """微博发布器"""

    name = "weibo"
    display_name = "微博"

    def __init__(self, config: dict):
        super().__init__(config)
        self.access_token = config.get("access_token", "")
        self.app_key = config.get("app_key", "")

    async def authenticate(self) -> bool:
        """验证 access_token 是否有效"""
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.get(
                    "https://api.weibo.com/2/account/get_uid.json",
                    params={"access_token": self.access_token},
                )
                data = resp.json()
                if resp.status_code == 200 and "uid" in data:
                    logger.info("微博认证成功，uid=%s", data["uid"])
                    return True
                logger.warning("微博认证失败: %s", data)
                return False
            except httpx.HTTPError as e:
                logger.error("微博认证请求异常: %s", e)
                return False

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """
        发布微博。

        - 有图片时使用 upload.json（带 pic 参数）
        - 无图片时使用 update.json
        - 内容自动转纯文本并截断至 140 字
        """
        plain = md_to_plain_text(content)
        # 拼接标题
        if title:
            plain = f"【{title}】{plain}"
        # 截断到微博字数限制
        if len(plain) > WEIBO_MAX_LENGTH:
            plain = plain[: WEIBO_MAX_LENGTH - 1] + "…"

        params = {
            "access_token": self.access_token,
            "status": plain,
        }

        async with httpx.AsyncClient() as client:
            try:
                if images:
                    # 带图片发布：使用 upload 接口，发送第一张图片
                    image_path = images[0]
                    with open(image_path, "rb") as f:
                        resp = await client.post(
                            "https://api.weibo.com/2/statuses/upload.json",
                            data=params,
                            files={"pic": f},
                        )
                else:
                    # 纯文本发布
                    resp = await client.post(
                        "https://api.weibo.com/2/statuses/update.json",
                        data=params,
                    )

                data = resp.json()

                if resp.status_code == 200 and "id" in data:
                    weibo_id = data["id"]
                    uid = data.get("user", {}).get("id", "")
                    url = f"https://weibo.com/{uid}/{weibo_id}" if uid else ""
                    logger.info("微博发布成功，id=%s", weibo_id)
                    return self._make_result(
                        PublishStatus.SUCCESS, message="发布成功", url=url
                    )

                error_msg = data.get("error", str(data))
                logger.error("微博发布失败: %s", error_msg)
                return self._make_result(
                    PublishStatus.FAILED, message=f"发布失败: {error_msg}"
                )
            except FileNotFoundError:
                return self._make_result(
                    PublishStatus.FAILED, message=f"图片文件不存在: {images[0]}"
                )
            except httpx.HTTPError as e:
                logger.error("微博发布请求异常: %s", e)
                return self._make_result(
                    PublishStatus.FAILED, message=f"请求异常: {e}"
                )

    async def check_status(self) -> bool:
        return await self.authenticate()
