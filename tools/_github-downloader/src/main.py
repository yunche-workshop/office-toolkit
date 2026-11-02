# -*- coding: utf-8 -*-
"""GitHub 下载器 · CLI + GUI 双入口"""

import sys
import argparse

if sys.platform == "win32":
    import win32ext

def gui():
    try:
        import tkinter as tk
        from src.ui import run
        if getattr(sys, "frozen", False):
            win32ext.hide_console()
        run()
    except KeyboardInterrupt:
        pass
    finally:
        if getattr(sys, "frozen", False) and sys.stderr is None:
            win32ext.show_console()


def cli(args=None):
    parser = argparse.ArgumentParser(description="快速批量下载 GitHub Release 附件")
    parser.add_argument("repo_url", help="GitHub 仓库 URL（如 github.com/user/repo）")
    parser.add_argument("--token", "-t", help="个人访问 Token（可选，用于突破 rate limit）")
    parser.add_argument("--output", "-o", default=".", help="输出目录（默认当前目录）")
    parser.add_argument("--dry-run", action="store_true", help="只列出附件，不下载")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    args = parser.parse_args(args)
    
    from src.core import fetch_releases
    
    try:
        releases = fetch_releases(args.repo_url, token=args.token)
        print(f"找到 {len(releases)} 个版本：")
        for r in releases:
            print(f"  [{r.tag_name}] {r.name} — {r.published_at[:10]} ({r.attachment_count} 个文件)")
            for a in r.attachments[:3]:
                print(f"      - {a.name} {a.label}")
            if len(r.attachments) > 3:
                print(f"      ... 共 {len(r.attachments)} 个")
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    return 0


def main():
    if len(sys.argv) == 1 or "--help" in sys.argv or "-h" in sys.argv:
        # 无参数时默认启动界面
        gui()
    else:
        # 有参数走 CLI
        sys.exit(cli())


if __name__ == "__main__":
    main()
