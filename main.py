#!/usr/bin/env python3
"""多平台文章发布工具 - CLI 入口"""

import argparse
import asyncio
import os
import sys

import yaml

from publishers import load_all_publishers, get_all_publishers, get_publisher, PUBLISHER_REGISTRY
from publishers.base import PublishStatus
from utils.markdown_converter import extract_title, md_to_html, md_to_plain_text

# ANSI 颜色
GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
CYAN = "\033[36m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


def load_config() -> dict:
    """加载 config.yaml 配置文件"""
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")
    if not os.path.exists(config_path):
        print(f"{RED}错误: 未找到配置文件 config.yaml{RESET}")
        print(f"{DIM}请复制 config.example.yaml 为 config.yaml 并填入配置{RESET}")
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def status_color(status: PublishStatus) -> str:
    """根据发布状态返回对应颜色"""
    if status == PublishStatus.SUCCESS:
        return GREEN
    elif status == PublishStatus.FAILED:
        return RED
    return YELLOW


def print_table(headers: list[str], rows: list[list[str]]):
    """打印格式化表格"""
    col_widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            # 去掉 ANSI 转义码计算实际宽度
            plain = cell
            for code in [GREEN, RED, YELLOW, CYAN, BOLD, DIM, RESET]:
                plain = plain.replace(code, "")
            col_widths[i] = max(col_widths[i], len(plain))

    def fmt_row(cells: list[str], widths: list[int]) -> str:
        parts = []
        for cell, w in zip(cells, widths):
            plain = cell
            for code in [GREEN, RED, YELLOW, CYAN, BOLD, DIM, RESET]:
                plain = plain.replace(code, "")
            padding = w - len(plain)
            parts.append(cell + " " * padding)
        return "  ".join(parts)

    sep = "  ".join("─" * w for w in col_widths)
    print(f"{DIM}{sep}{RESET}")
    print(f"{BOLD}{fmt_row(headers, col_widths)}{RESET}")
    print(f"{DIM}{sep}{RESET}")
    for row in rows:
        print(fmt_row(row, col_widths))
    print(f"{DIM}{sep}{RESET}")


async def cmd_publish(args, config: dict):
    """执行 publish 子命令"""
    # 读取 Markdown 文件
    if not os.path.exists(args.file):
        print(f"{RED}错误: 文件不存在: {args.file}{RESET}")
        sys.exit(1)

    with open(args.file, "r", encoding="utf-8") as f:
        md_text = f.read()

    title, body = extract_title(md_text)
    if not title:
        print(f"{YELLOW}警告: 未在文件中找到一级标题，将使用文件名作为标题{RESET}")
        title = os.path.splitext(os.path.basename(args.file))[0]

    html_content = md_to_html(body)
    plain_content = md_to_plain_text(body)

    print(f"{BOLD}标题:{RESET} {title}")
    print()

    # 确定目标平台
    if args.all:
        publishers = get_all_publishers(config)
    elif args.platforms:
        platform_names = [p.strip() for p in args.platforms.split(",")]
        publishers = {}
        for name in platform_names:
            if name not in PUBLISHER_REGISTRY:
                print(f"{RED}错误: 未知平台 '{name}'{RESET}")
                print(f"{DIM}可用平台: {', '.join(PUBLISHER_REGISTRY.keys())}{RESET}")
                sys.exit(1)
            platform_config = config.get(name, {})
            if not platform_config.get("enabled", False):
                print(f"{YELLOW}警告: 平台 '{name}' 未启用，跳过{RESET}")
                continue
            publishers[name] = PUBLISHER_REGISTRY[name](platform_config)
    else:
        publishers = get_all_publishers(config)

    if not publishers:
        print(f"{YELLOW}没有可用的发布平台。请检查 config.yaml 中的 enabled 设置。{RESET}")
        return

    print(f"{CYAN}正在发布到 {len(publishers)} 个平台...{RESET}")
    print()

    # 浏览器自动化平台使用纯文本，API 平台使用 HTML
    browser_platforms = {"tieba", "douyin", "qq"}

    # 并发发布
    tasks = {
        name: pub.publish(title, plain_content if name in browser_platforms else html_content)
        for name, pub in publishers.items()
    }
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)

    # 汇总结果
    rows = []
    for name, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            rows.append([
                name,
                f"{RED}FAILED{RESET}",
                f"{RED}{type(result).__name__}: {result}{RESET}",
                "",
            ])
        else:
            color = status_color(result.status)
            rows.append([
                result.platform,
                f"{color}{result.status.value.upper()}{RESET}",
                result.message,
                f"{CYAN}{result.url}{RESET}" if result.url else "",
            ])

    print_table(["平台", "状态", "消息", "链接"], rows)

    # 统计
    success = sum(1 for r in results if not isinstance(r, Exception) and r.status == PublishStatus.SUCCESS)
    failed = len(results) - success
    print()
    print(f"{GREEN}成功: {success}{RESET}  {RED}失败: {failed}{RESET}")


async def cmd_status(config: dict):
    """执行 status 子命令"""
    publishers = get_all_publishers(config)

    if not publishers:
        print(f"{YELLOW}没有已启用的平台。请检查 config.yaml 中的 enabled 设置。{RESET}")
        return

    print(f"{CYAN}正在检查 {len(publishers)} 个平台的连接状态...{RESET}")
    print()

    tasks = {name: pub.check_status() for name, pub in publishers.items()}
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)

    rows = []
    for name, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            rows.append([
                name,
                f"{RED}异常{RESET}",
                f"{RED}{type(result).__name__}: {result}{RESET}",
            ])
        elif result:
            rows.append([name, f"{GREEN}已连接{RESET}", ""])
        else:
            rows.append([name, f"{RED}未连接{RESET}", "认证失败或凭据无效"])

    print_table(["平台", "状态", "详情"], rows)


async def cmd_login(args, config: dict):
    """执行 login 子命令"""
    platform = args.platform

    if platform not in PUBLISHER_REGISTRY:
        print(f"{RED}错误: 未知平台 '{platform}'{RESET}")
        print(f"{DIM}可用平台: {', '.join(PUBLISHER_REGISTRY.keys())}{RESET}")
        sys.exit(1)

    platform_config = config.get(platform, {})
    publisher = PUBLISHER_REGISTRY[platform](platform_config)

    print(f"{CYAN}正在对 {platform} 执行登录认证...{RESET}")
    print()

    try:
        success = await publisher.authenticate()
        if success:
            print(f"{GREEN}✓ {platform} 登录成功{RESET}")
        else:
            print(f"{RED}✗ {platform} 登录失败{RESET}")
    except Exception as e:
        print(f"{RED}✗ {platform} 登录出错: {e}{RESET}")


async def main():
    parser = argparse.ArgumentParser(
        description="多平台文章发布工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", help="可用子命令")

    # publish 子命令
    pub_parser = subparsers.add_parser("publish", help="发布文章到指定平台")
    pub_parser.add_argument("--file", "-f", required=True, help="Markdown 文件路径")
    pub_parser.add_argument("--platforms", "-p", help="目标平台（逗号分隔），如: weibo,blogger")
    pub_parser.add_argument("--all", "-a", action="store_true", help="发布到所有已启用平台")

    # status 子命令
    subparsers.add_parser("status", help="检查各平台连接状态")

    # login 子命令
    login_parser = subparsers.add_parser("login", help="对指定平台执行登录认证")
    login_parser.add_argument("--platform", "-p", required=True, help="平台名称")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    config = load_config()
    load_all_publishers()

    if args.command == "publish":
        await cmd_publish(args, config)
    elif args.command == "status":
        await cmd_status(config)
    elif args.command == "login":
        await cmd_login(args, config)


if __name__ == "__main__":
    asyncio.run(main())
