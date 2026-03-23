import asyncio
from pathlib import Path

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import uvicorn

from publishers import load_all_publishers, get_all_publishers, get_publisher, PUBLISHER_REGISTRY
from publishers.base import PublishStatus
from utils.markdown_converter import md_to_html, md_to_plain_text

# 加载配置
CONFIG_PATH = Path(__file__).parent / "config.yaml"

def load_config() -> dict:
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}

# 初始化
load_all_publishers()
config = load_config()

app = FastAPI(title="多平台文章发布工具")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


class PublishRequest(BaseModel):
    title: str
    content: str
    platforms: list[str]


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """返回 Web UI 页面"""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/platforms")
async def get_platforms():
    """返回所有已注册平台列表及其启用状态"""
    platforms = []
    for name, cls in PUBLISHER_REGISTRY.items():
        platform_config = config.get(name, {})
        enabled = platform_config.get("enabled", False)
        platforms.append({
            "name": name,
            "display_name": cls.display_name,
            "enabled": enabled,
        })
    return {"platforms": platforms}


@app.post("/api/publish")
async def publish(req: PublishRequest):
    """并发发布到选中的平台"""
    if not req.platforms:
        return {"results": [], "error": "未选择任何平台"}

    html_content = md_to_html(req.content)
    plain_content = md_to_plain_text(req.content)
    browser_platforms = {"tieba", "douyin", "qq"}

    async def publish_to(platform_name: str):
        try:
            content = plain_content if platform_name in browser_platforms else html_content
            publisher = get_publisher(platform_name, config.get(platform_name, {}))
            result = await publisher.publish(title=req.title, content=content)
            return {
                "platform": result.platform,
                "status": result.status.value,
                "message": result.message,
                "url": result.url,
            }
        except Exception as e:
            display_name = PUBLISHER_REGISTRY.get(platform_name, type("", (), {"display_name": platform_name})).display_name
            return {
                "platform": display_name,
                "status": PublishStatus.FAILED.value,
                "message": str(e),
                "url": "",
            }

    tasks = [publish_to(p) for p in req.platforms]
    results = await asyncio.gather(*tasks)
    return {"results": list(results)}


@app.get("/api/status")
async def check_status():
    """检查各平台连接状态"""
    publishers = get_all_publishers(config)

    async def check_one(name: str, publisher):
        try:
            ok = await publisher.check_status()
            return {"name": name, "display_name": publisher.display_name, "ok": ok}
        except Exception as e:
            return {"name": name, "display_name": publisher.display_name, "ok": False, "error": str(e)}

    tasks = [check_one(name, pub) for name, pub in publishers.items()]
    results = await asyncio.gather(*tasks)
    return {"statuses": list(results)}


if __name__ == "__main__":
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
