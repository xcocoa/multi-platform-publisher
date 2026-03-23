import asyncio
import os
import logging
from pathlib import Path

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

from publishers.base import BasePublisher, PublishResult, PublishStatus
from publishers import register_publisher

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/blogger"]
TOKEN_FILE = "blogger_token.json"


@register_publisher("blogger")
class BloggerPublisher(BasePublisher):
    name = "blogger"
    display_name = "Google Blogger"

    def __init__(self, config: dict):
        super().__init__(config)
        self.credentials_file: str = config.get("credentials_file", "credentials.json")
        self.blog_id: str = str(config.get("blog_id", ""))
        self._credentials: Credentials | None = None
        self._service = None

    def _get_token_path(self) -> str:
        """Return token path relative to credentials file directory."""
        cred_dir = os.path.dirname(os.path.abspath(self.credentials_file))
        return os.path.join(cred_dir, TOKEN_FILE)

    def _load_or_refresh_credentials(self) -> Credentials:
        """Load cached token or run OAuth flow (synchronous)."""
        creds = None
        token_path = self._get_token_path()

        if os.path.exists(token_path):
            creds = Credentials.from_authorized_user_file(token_path, SCOPES)

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        elif not creds or not creds.valid:
            flow = InstalledAppFlow.from_client_secrets_file(
                self.credentials_file, SCOPES
            )
            creds = flow.run_local_server(port=0)

        # Save token for future runs
        Path(token_path).write_text(creds.to_json())
        return creds

    def _build_service(self):
        """Build the Blogger API v3 service (synchronous)."""
        return build("blogger", "v3", credentials=self._credentials)

    async def authenticate(self) -> bool:
        """Authenticate via OAuth 2.0, caching token to blogger_token.json."""
        try:
            self._credentials = await asyncio.to_thread(
                self._load_or_refresh_credentials
            )
            self._service = await asyncio.to_thread(self._build_service)
            logger.info("Blogger 认证成功")
            return True
        except Exception as e:
            logger.error("Blogger 认证失败: %s", e)
            return False

    async def publish(
        self, title: str, content: str, images: list[str] | None = None
    ) -> PublishResult:
        """Publish a post to Blogger via posts().insert."""
        if self._service is None:
            authenticated = await self.authenticate()
            if not authenticated:
                return self._make_result(
                    PublishStatus.FAILED, "认证失败，无法发布"
                )

        body = {"kind": "blogger#post", "title": title, "content": content}

        # Embed images as <img> tags appended to content
        if images:
            img_html = "".join(
                f'<img src="{img}" />' for img in images
            )
            body["content"] = content + img_html

        try:
            post = await asyncio.to_thread(
                lambda: self._service.posts()
                .insert(blogId=self.blog_id, body=body)
                .execute()
            )
            url = post.get("url", "")
            logger.info("Blogger 发布成功: %s", url)
            return self._make_result(
                PublishStatus.SUCCESS, "发布成功", url=url
            )
        except Exception as e:
            logger.error("Blogger 发布失败: %s", e)
            return self._make_result(PublishStatus.FAILED, f"发布失败: {e}")

    async def check_status(self) -> bool:
        """Verify connection by fetching blog info."""
        if self._service is None:
            authenticated = await self.authenticate()
            if not authenticated:
                return False

        try:
            blog = await asyncio.to_thread(
                lambda: self._service.blogs()
                .get(blogId=self.blog_id)
                .execute()
            )
            logger.info("Blogger 连接正常, blog: %s", blog.get("name"))
            return True
        except Exception as e:
            logger.error("Blogger 连接检查失败: %s", e)
            return False
