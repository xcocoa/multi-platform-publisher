from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

class PublishStatus(Enum):
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"

@dataclass
class PublishResult:
    platform: str
    status: PublishStatus
    message: str = ""
    url: str = ""  # 发布成功后的文章链接

class BasePublisher(ABC):
    """所有平台发布器的抽象基类"""
    
    name: str = "base"
    display_name: str = "Base"
    
    def __init__(self, config: dict):
        self.config = config
    
    @abstractmethod
    async def authenticate(self) -> bool:
        """验证认证信息是否有效"""
        ...
    
    @abstractmethod
    async def publish(self, title: str, content: str, images: list[str] | None = None) -> PublishResult:
        """
        发布文章到平台
        
        Args:
            title: 文章标题
            content: 文章内容 (HTML 格式)
            images: 图片文件路径列表 (可选)
        
        Returns:
            PublishResult 发布结果
        """
        ...
    
    async def check_status(self) -> bool:
        """检查平台连接状态，默认调用 authenticate"""
        return await self.authenticate()
    
    def _make_result(self, status: PublishStatus, message: str = "", url: str = "") -> PublishResult:
        return PublishResult(
            platform=self.display_name,
            status=status,
            message=message,
            url=url
        )
