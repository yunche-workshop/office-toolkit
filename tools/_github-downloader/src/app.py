# -*- coding: utf-8 -*-
"""
app.py —— 唯一入口

  无参数          → 启动 GUI（--windowed 打包，双击零黑窗）
  带参数 / --help → 命令行模式

--windowed 的 exe 属于 GUI 子系统，默认没有控制台，sys.stdout 可能是 None。
CLI 模式先尝试 AttachConsole(-1) 挂到父进程控制台（从 cmd/PowerShell 运行时
输出照常可见）；挂不上（例如拖文件到 exe 上）就退化为 MessageBoxW 弹窗报告结果。
退出码在两种情况都有效，脚本里能判断。
"""

from __future__ import annotations

import argparse
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core  # noqa: E402
from version import VERSION, PRODUCT  # noqa: E402

HAS_CONSOLE = False
_LINES: list[str] = []
_IN_PROGRESS_LINE = False


def _attach_console() -> bool:
    """
    判断「输出是否可见」。
    源码运行（python.exe，控制台程序）本身就有控制台，fileno() 有效，直接用；
    只有 --windowed 打包的 exe 才会走到 AttachConsole(-1) 挂父控制台这一步。
    """
    if sys.stdout is not None:
        try:
            sys.stdout.fileno()
            return True
        except Exception:
            pass
    if os.name != "nt":
        return False
    try:
        import ctypes
        if not ctypes.windll.kernel32.AttachConsole(-1):   # ATTACH_PARENT_PROCESS
            return False
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        return True
    except Exception:
        return False


def _message_box(text: str, title: str, error: bool = False):
    if os.environ.get("GHDL_NO_MSGBOX"):    # 自动化 / CI 里别弹窗阻塞
        return
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[:2000], title,
                                         0x10 if error else 0x40)
    except Exception:
        pass


def _out(msg: str = "", end: str = "\n"):
    global _IN_PROGRESS_LINE
    if HAS_CONSOLE:
        try:
            # 进度行是 \r 刷新的，下一条正式日志前先补一个换行，避免叠在一行
            if end == "\n" and _IN_PROGRESS_LINE:
                sys.stdout.write("\n")
                _IN_PROGRESS_LINE = False
            sys.stdout.write(msg + end)
            sys.stdout.flush()
            return
        except Exception:
            pass
    if end == "\n":
        _LINES.append(msg)


def _progress(done: int, total: int, speed: float):
    global _IN_PROGRESS_LINE
    if not HAS_CONSOLE:
        return
    _IN_PROGRESS_LINE = True
    if total:
        pct = done * 100.0 / total
        _out("\r  进度 %5.1f%%  %s / %s  %s   " % (
            pct, _fmt(done), _fmt(total), _fmt(speed) + "/s"), end="")
    else:
        _out("\r  已下载 %s  %s/s   " % (_fmt(done), _fmt(speed)), end="")


def _fmt(n: float) -> str:
    if n >= 1024 ** 2:
        return "%.1f MB" % (n / 1024 ** 2)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % int(n)


def gui():
    from ui import run
    run()
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="GithubDownloader.exe",
        description="%s v%s —— 输入 GitHub 下载直链，自动选最快通道并发加速下载"
                    % (PRODUCT, VERSION),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  GithubDownloader.exe https://github.com/a/b/releases/download/v1/app.exe
  GithubDownloader.exe <链接> -o D:\\Downloads -j 8 --sha256 <摘要>
  GithubDownloader.exe <链接> -m ghfast.top --system-proxy
  GithubDownloader.exe --version

无参数直接运行则打开图形界面。""")
    p.add_argument("url", nargs="?", help="GitHub 下载直链")
    p.add_argument("-o", "--output", default=os.getcwd(), help="保存目录（默认当前目录）")
    p.add_argument("-j", "--threads", type=int, default=8,
                   help="并发段数 1-16（默认 8）")
    p.add_argument("-m", "--mirror", default="auto",
                   help="通道：auto / direct / %s（默认 auto 自动竞速）"
                        % " / ".join(m[0] for m in core.MIRRORS))
    p.add_argument("--sha256", default=None, help="期望的 SHA256，填了会强制校验")
    p.add_argument("--system-proxy", action="store_true",
                   help="跟随系统代理（默认绕开环境变量代理直连镜像）")
    p.add_argument("--no-resume", action="store_true", help="忽略已有分片，重新下载")
    p.add_argument("--insecure", action="store_true",
                   help="跳过 TLS 证书校验（仅内网排障用，不安全）")
    p.add_argument("--version", action="version", version="%s v%s" % (PRODUCT, VERSION))
    return p


def _setup_console_encoding():
    """
    frozen 后 sys.stdout 的编码不再跟随源码运行时，中文在 936 控制台上会乱码。
    统一成 UTF-8：控制台顺手把代码页切到 65001，重定向到文件时则直接写 UTF-8。
    """
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def cli(argv) -> int:
    global HAS_CONSOLE
    HAS_CONSOLE = _attach_console()
    _setup_console_encoding()
    args = build_parser().parse_args(argv)
    if not args.url:
        build_parser().print_help()
        return 2

    _out("%s v%s" % (PRODUCT, VERSION))
    _out("地址：%s" % args.url)

    def on_event(kind, **kw):
        if kind == "log":
            _out("  " + kw.get("text", ""))
        elif kind == "channel":
            _out("✓ 通道：%s（%.2fs）" % (kw.get("channel"), kw.get("elapsed", 0)))
        elif kind == "meta":
            _out("文件：%s · %s · %d 段" % (
                kw.get("filename"),
                _fmt(kw["total"]) if kw.get("total") else "大小未知",
                kw.get("threads", 1)))
        elif kind == "progress":
            _progress(kw.get("done", 0), kw.get("total", 0), kw.get("speed", 0.0))
        elif kind == "done":
            _out("")

    cancel = threading.Event()
    try:
        r = core.download(
            args.url, args.output,
            mirror_choice=args.mirror,
            proxy_mode="system" if args.system_proxy else "auto",
            threads=max(1, min(16, args.threads)),
            sha256=args.sha256,
            insecure=args.insecure,
            resume=not args.no_resume,
            cancel=cancel,
            on_event=on_event,
        )
    except KeyboardInterrupt:
        cancel.set()
        _out("\n已取消。")
        return 130
    except core.Cancelled:
        _out("\n已取消（分片保留，下次自动续传）。")
        if not HAS_CONSOLE:
            _message_box("下载已取消。\n已下载的分片会保留，下次自动续传。", "已取消")
        return 130
    except core.DownloadError as exc:
        _out("\n✗ %s" % exc)
        if not HAS_CONSOLE:
            _message_box(str(exc), "下载失败", error=True)
        return 1
    except Exception as exc:
        _out("\n✗ 未预期错误：%s" % exc)
        if not HAS_CONSOLE:
            _message_box("未预期错误：%s" % exc, "下载失败", error=True)
        return 3

    summary = ("✓ 完成：%s\n大小 %s · %d 段 · %.1fs · 通道 %s\nSHA256 %s\n%s"
               % (r.path, _fmt(r.size), r.threads, r.elapsed, r.channel,
                  r.sha256,
                  "校验通过" if r.verified else "无校验源，未做完整性校验"))
    _out(summary)
    if not HAS_CONSOLE:
        _message_box(summary, "下载完成")
    return 0


def main() -> int:
    if len(sys.argv) == 1:
        return gui()
    return cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
