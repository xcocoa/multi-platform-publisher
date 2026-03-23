import logging
import time

import httpx

from publishers.base import BasePublisher, PublishResult, PublishStatus
from publishers import register_publisher

logger = logging.getLogger(__name__)

WECHAT_API_BASE = "https://api.weixin.qq.com/cgi-bin"

# access_token 提前 5 分钟视为过期，避免边界时刻失效
TOKEN_EXPIRY_BUFFER = 300


@register_publisher("wechat")
class WeChatPublisher(BasePublisher):
    name = "wechat"
    display_name = "微信公众号"

    def __init__(self, config: dict):
        super().__init__(config)
        self.app_id: str = config.get("app_id", "")
        self.app_secret: str = config.get("app_secret", "")
        self._access_token: str = ""
        self._token_expires_at: float = 0.0

    async def _get_access_token(self) -> str:
        """获取 access_token，带缓存（有效期内直接返回）。"""
        if self._access_token and time.time() < self._token_expires_at:
            return self._access_token

        url = (
            f"{WECHAT_API_BASE}/token"
            f"?grant_type=client_credential"
            f"&appid={self.app_id}"
            f"&secret={self.app_secret}"
        )
        async with httpx.AsyncClient() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()

        if "access_token" not in data:
            errcode = data.get("errcode", "unknown")
            errmsg = data.get("errmsg", "unknown")
            raise RuntimeError(
                f"获取 access_token 失败: errcode={errcode}, errmsg={errmsg}"
            )

        self._access_token = data["access_token"]
        expires_in = data.get("expires_in", 7200)
        self._token_expires_at = time.time() + expires_in - TOKEN_EXPIRY_BUFFER
        logger.info("微信 access_token 获取成功，有效期 %ds", expires_in)
        return self._access_token

    async def authenticate(self) -> bool:
        """验证 app_id / app_secret 是否有效。"""
        try:
            await self._get_access_token()
            logger.info("微信公众号认证成功")
            return True
        except Exception as e:
            logger.error("微信公众号认证失败: %s", e)
            return False

    async def _upload_image(self, client: httpx.AsyncClient, token: str, image_path: str) -> str:
        """上传永久图片素材，返回 url。"""
        url = f"{WECHAT_API_BASE}/media/uploadimg?access_token={token}"
        with open(image_path, "rb") as f:
            files = {"media": (image_path.split("/")[-1], f, "image/png")}
            resp = await client.post(url, files=files)
            resp.raise_for_status()
            data = resp.json()

        if "url" not in data:
            errcode = data.get("errcode", "unknown")
            errmsg = data.get("errmsg", "unknown")
            raise RuntimeError(
                f"上传图片失败: errcode={errcode}, errmsg={errmsg}"
            )

        logger.info("图片上传成功: %s", data["url"])
        return data["url"]

    async def _upload_thumb(self, client: httpx.AsyncClient, token: str, image_path: str) -> str:
        """上传临时素材作为封面图，返回 media_id。"""
        url = f"{WECHAT_API_BASE}/media/upload?access_token={token}&type=thumb"
        with open(image_path, "rb") as f:
            files = {"media": (image_path.split("/")[-1], f, "image/jpeg")}
            resp = await client.post(url, files=files)
            resp.raise_for_status()
            data = resp.json()

        if "media_id" not in data:
            errcode = data.get("errcode", "unknown")
            errmsg = data.get("errmsg", "unknown")
            raise RuntimeError(
                f"上传封面图失败: errcode={errcode}, errmsg={errmsg}"
            )

        logger.info("封面图上传成功: media_id=%s", data["media_id"])
        return data["media_id"]

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """
        发布文章到微信公众号。

        流程: 获取 token -> 上传图片 -> 创建草稿 -> 发布草稿
        """
        try:
            token = await self._get_access_token()
        except Exception as e:
            logger.error("获取 access_token 失败: %s", e)
            return self._make_result(PublishStatus.FAILED, f"认证失败: {e}")

        async with httpx.AsyncClient() as client:
            # 1. 上传图片素材并替换 content 中的本地路径
            thumb_media_id = ""
            if images:
                for img_path in images:
                    try:
                        img_url = await self._upload_image(client, token, img_path)
                        content = content.replace(img_path, img_url)
                    except Exception as e:
                        logger.warning("图片 %s 上传失败，跳过: %s", img_path, e)

                # 用第一张图片作为封面
                try:
                    thumb_media_id = await self._upload_thumb(client, token, images[0])
                except Exception as e:
                    logger.warning("封面图上传失败: %s", e)

            # 2. 添加草稿
            draft_url = f"{WECHAT_API_BASE}/draft/add?access_token={token}"
            article = {
                "title": title,
                "content": content,
                "thumb_media_id": thumb_media_id,
                "author": self.config.get("author", ""),
                "content_source_url": self.config.get("content_source_url", ""),
            }
            draft_body = {"articles": [article]}

            try:
                resp = await client.post(draft_url, json=draft_body)
                resp.raise_for_status()
                draft_data = resp.json()
            except Exception as e:
                logger.error("创建草稿失败: %s", e)
                return self._make_result(PublishStatus.FAILED, f"创建草稿失败: {e}")

            media_id = draft_data.get("media_id")
            if not media_id:
                errcode = draft_data.get("errcode", "unknown")
                errmsg = draft_data.get("errmsg", "unknown")
                return self._make_result(
                    PublishStatus.FAILED,
                    f"创建草稿失败: errcode={errcode}, errmsg={errmsg}",
                )

            logger.info("草稿创建成功: media_id=%s", media_id)

            # 3. 发布草稿
            publish_url = f"{WECHAT_API_BASE}/freepublish/submit?access_token={token}"
            try:
                resp = await client.post(publish_url, json={"media_id": media_id})
                resp.raise_for_status()
                pub_data = resp.json()
            except Exception as e:
                logger.error("发布草稿失败: %s", e)
                return self._make_result(PublishStatus.FAILED, f"发布失败: {e}")

            if pub_data.get("errcode", 0) != 0:
                errmsg = pub_data.get("errmsg", "unknown")
                return self._make_result(
                    PublishStatus.FAILED, f"发布失败: {errmsg}"
                )

            publish_id = pub_data.get("publish_id", "")
            logger.info("微信公众号发布成功: publish_id=%s", publish_id)
            return self._make_result(
                PublishStatus.SUCCESS,
                f"发布成功, publish_id={publish_id}",
            )
