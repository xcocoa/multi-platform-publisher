import markdown
import re

def md_to_html(md_text: str) -> str:
    """将 Markdown 转换为 HTML"""
    return markdown.markdown(
        md_text,
        extensions=["extra", "codehilite", "toc"]
    )

def md_to_plain_text(md_text: str) -> str:
    """将 Markdown 转换为纯文本（用于字数有限的平台如微博）"""
    # 移除图片
    text = re.sub(r'!\[.*?\]\(.*?\)', '', md_text)
    # 移除链接但保留文字
    text = re.sub(r'\[([^\]]+)\]\(.*?\)', r'\1', text)
    # 移除标题标记
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    # 移除粗体/斜体
    text = re.sub(r'\*{1,3}(.*?)\*{1,3}', r'\1', text)
    text = re.sub(r'_{1,3}(.*?)_{1,3}', r'\1', text)
    # 移除代码块
    text = re.sub(r'```[\s\S]*?```', '', text)
    text = re.sub(r'`([^`]+)`', r'\1', text)
    # 移除分隔线
    text = re.sub(r'^[-*_]{3,}\s*$', '', text, flags=re.MULTILINE)
    # 清理多余空行
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()

def extract_title(md_text: str) -> tuple[str, str]:
    """从 Markdown 提取标题和正文"""
    lines = md_text.strip().split('\n')
    title = ""
    content_start = 0
    
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('# ') and not stripped.startswith('## '):
            title = stripped[2:].strip()
            content_start = i + 1
            break
    
    content = '\n'.join(lines[content_start:]).strip()
    return title, content

def extract_images(md_text: str) -> list[str]:
    """从 Markdown 中提取图片路径"""
    return re.findall(r'!\[.*?\]\((.*?)\)', md_text)
