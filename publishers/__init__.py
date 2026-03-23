from publishers.base import BasePublisher

# 发布器注册表 - 各平台发布器导入后自动注册
PUBLISHER_REGISTRY: dict[str, type[BasePublisher]] = {}

def register_publisher(name: str):
    """装饰器：注册发布器到全局注册表"""
    def decorator(cls):
        PUBLISHER_REGISTRY[name] = cls
        return cls
    return decorator

def get_publisher(name: str, config: dict) -> BasePublisher:
    """根据名称获取发布器实例"""
    if name not in PUBLISHER_REGISTRY:
        raise ValueError(f"未知的发布平台: {name}")
    return PUBLISHER_REGISTRY[name](config)

def get_all_publishers(config: dict) -> dict[str, BasePublisher]:
    """获取所有已启用平台的发布器实例"""
    publishers = {}
    for name, cls in PUBLISHER_REGISTRY.items():
        platform_config = config.get(name, {})
        if platform_config.get("enabled", False):
            publishers[name] = cls(platform_config)
    return publishers

# 延迟导入各发布器模块以触发注册
def load_all_publishers():
    import publishers.blogger
    import publishers.weibo
    import publishers.wechat
    import publishers.twitter
    import publishers.tieba
    import publishers.douyin
    import publishers.qq
