import asyncio
import hashlib
import hmac
import logging
import time
import base64
import urllib.parse
import uuid

import httpx

from publishers import register_publisher
from publishers.base import BasePublisher, PublishResult, PublishStatus
from utils.markdown_converter import md_to_plain_text

logger = logging.getLogger(__name__)

TWEET_MAX_LENGTH = 280
TWITTER_API_BASE = "https://api.twitter.com"


def _split_text_into_tweets(text: str, max_length: int = TWEET_MAX_LENGTH) -> list[str]:
    """将长文本拆分为多条推文，每条不超过 max_length 字符。"""
    if len(text) <= max_length:
        return [text]

    paragraphs = text.split("\n\n")
    tweets: list[str] = []
    current = ""

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= max_length:
            current = candidate
            continue

        if current:
            tweets.append(current)
            current = ""

        if len(para) > max_length:
            sentences = para.replace("。", "。\n").replace(". ", ".\n").split("\n")
            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue
                if not current:
                    current = sentence
                elif len(current) + 1 + len(sentence) <= max_length:
                    current = f"{current} {sentence}"
                else:
                    tweets.append(current)
                    current = sentence

            while current and len(current) > max_length:
                tweets.append(current[:max_length])
                current = current[max_length:]
        else:
            current = para

    if current:
        tweets.append(current)

    return tweets


def _generate_oauth1_header(
    method: str,
    url: str,
    api_key: str,
    api_secret: str,
    access_token: str,
    access_token_secret: str,
    extra_params: dict | None = None,
) -> str:
    """生成 OAuth 1.0a Authorization header。"""
    oauth_params = {
        "oauth_consumer_key": api_key,
        "oauth_nonce": uuid.uuid4().hex,
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": access_token,
        "oauth_version": "1.0",
    }

    all_params = {**oauth_params}
    if extra_params:
        all_params.update(extra_params)

    sorted_params = sorted(all_params.items())
    param_string = "&".join(f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(str(v), safe='')}" for k, v in sorted_params)

    base_string = f"{method.upper()}&{urllib.parse.quote(url, safe='')}&{urllib.parse.quote(param_string, safe='')}"
    signing_key = f"{urllib.parse.quote(api_secret, safe='')}&{urllib.parse.quote(access_token_secret, safe='')}"

    signature = base64.b64encode(
        hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    ).decode()

    oauth_params["oauth_signature"] = signature

    header_parts = ", ".join(
        f'{urllib.parse.quote(k, safe="")}="{urllib.parse.quote(v, safe="")}"'
        for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_parts}"


@register_publisher("twitter")
class TwitterPublisher(BasePublisher):
    """Twitter/X 发布器，使用 httpx 直接调用 API v2，支持 Thread 长文发布"""

    name = "twitter"
    display_name = "Twitter/X"

    def __init__(self, config: dict):
        super().__init__(config)
        self.api_key = config.get("api_key", "")
        self.api_secret = config.get("api_secret", "")
        self.access_token = config.get("access_token", "")
        self.access_token_secret = config.get("access_token_secret", "")
        self.bearer_token = config.get("bearer_token", "")
        self._username: str | None = None

    def _oauth1_header(self, method: str, url: str, extra_params: dict | None = None) -> str:
        return _generate_oauth1_header(
            method, url,
            self.api_key, self.api_secret,
            self.access_token, self.access_token_secret,
            extra_params,
        )

    async def authenticate(self) -> bool:
        """通过 GET /2/users/me 验证认证凭据"""
        try:
            url = f"{TWITTER_API_BASE}/2/users/me"
            auth_header = self._oauth1_header("GET", url)

            async with httpx.AsyncClient() as client:
                resp = await client.get(url, headers={"Authorization": auth_header})

            if resp.status_code == 200:
                data = resp.json().get("data", {})
                self._username = data.get("username", "")
                logger.info("Twitter 认证成功，用户: @%s", self._username)
                return True

            logger.warning("Twitter 认证失败: %s %s", resp.status_code, resp.text)
            return False
        except Exception as e:
            logger.error("Twitter 认证异常: %s", e)
            return False

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """发布推文或推文串（Thread）。"""
        try:
            plain = md_to_plain_text(content)
            first_prefix = f"{title}\n\n" if title else ""
            full_text = f"{first_prefix}{plain}"
            tweets = _split_text_into_tweets(full_text)

            # 上传图片（附加到第一条推文）
            media_ids = None
            if images:
                media_ids = await self._upload_media(images)

            first_tweet_id = None
            last_tweet_id = None
            url = f"{TWITTER_API_BASE}/2/tweets"

            async with httpx.AsyncClient() as client:
                for i, tweet_text in enumerate(tweets):
                    payload: dict = {"text": tweet_text}

                    if i == 0 and media_ids:
                        payload["media"] = {"media_ids": media_ids}

                    if last_tweet_id is not None:
                        payload["reply"] = {"in_reply_to_tweet_id": last_tweet_id}

                    auth_header = self._oauth1_header("POST", url)
                    resp = await client.post(
                        url,
                        json=payload,
                        headers={
                            "Authorization": auth_header,
                            "Content-Type": "application/json",
                        },
                    )

                    if resp.status_code in (200, 201):
                        tweet_data = resp.json().get("data", {})
                        tweet_id = tweet_data.get("id", "")
                        if i == 0:
                            first_tweet_id = tweet_id
                        last_tweet_id = tweet_id
                        logger.info("推文 %d/%d 发布成功，id=%s", i + 1, len(tweets), tweet_id)
                    else:
                        return self._make_result(
                            PublishStatus.FAILED,
                            message=f"推文 {i + 1}/{len(tweets)} 发布失败: {resp.status_code} {resp.text}",
                        )

            tweet_url = ""
            if first_tweet_id:
                if not self._username:
                    await self.authenticate()
                if self._username:
                    tweet_url = f"https://twitter.com/{self._username}/status/{first_tweet_id}"

            thread_info = f"（共 {len(tweets)} 条推文）" if len(tweets) > 1 else ""
            return self._make_result(
                PublishStatus.SUCCESS,
                message=f"发布成功{thread_info}",
                url=tweet_url,
            )

        except FileNotFoundError as e:
            return self._make_result(PublishStatus.FAILED, message=f"图片文件不存在: {e}")
        except Exception as e:
            logger.error("Twitter 发布异常: %s", e)
            return self._make_result(PublishStatus.FAILED, message=f"发布失败: {e}")

    async def _upload_media(self, image_paths: list[str]) -> list[str]:
        """通过 v1.1 media/upload 上传图片，返回 media_id 列表。"""
        upload_url = "https://upload.twitter.com/1.1/media/upload.json"
        media_ids: list[str] = []

        async with httpx.AsyncClient() as client:
            for path in image_paths[:4]:
                with open(path, "rb") as f:
                    file_data = f.read()

                auth_header = self._oauth1_header("POST", upload_url)
                resp = await client.post(
                    upload_url,
                    headers={"Authorization": auth_header},
                    files={"media_data": ("image", file_data)},
                )

                if resp.status_code in (200, 201, 202):
                    media_id = str(resp.json().get("media_id_string", ""))
                    media_ids.append(media_id)
                    logger.info("图片上传成功: %s -> media_id=%s", path, media_id)
                else:
                    logger.warning("图片上传失败: %s -> %s", path, resp.text)

        return media_ids

    async def check_status(self) -> bool:
        return await self.authenticate()
