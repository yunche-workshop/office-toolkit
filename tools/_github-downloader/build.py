# -*- coding: utf-8 -*-
"""
build.py —— 打包成「绿色单文件 exe」

用法：
    C:/Users/Mu/AppData/Local/Programs/Python/Python312/python.exe build.py

产物：dist/GithubDownloader.exe
  双击        → 图形界面（--windowed，无黑窗）
  带参数运行  → 命令行模式（app.py 里 AttachConsole 挂到父控制台）

三条沿用下来的规矩：
  1. 不开 UPX —— 压过的 exe 杀软误报率明显高，宁可大两兆。
  2. --exclude-module 只排「确实没用到、但 hook 可能顺手拉进来」的大包，
     不要排标准库（urllib / json / hashlib / ssl 被间接依赖，排掉直接崩）。
  3. 版本号只有一个来源：src/version.py 的 VERSION，同时写进 exe 文件属性、
     界面署名、--version，不会出现「属性里 2.0、界面上 0.1」。

打包前先收掉正在跑的旧 exe，否则 dist 里文件被占用会 PermissionError。
"""

import os
import subprocess
import sys

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
ASSETS = os.path.join(HERE, "assets")
BUILD = os.path.join(HERE, "build")
DIST = os.path.join(HERE, "dist")
EXE = os.path.join(DIST, "GithubDownloader.exe")

sys.path.insert(0, SRC)
import icon    # noqa: E402
import version  # noqa: E402

EXCLUDES = [
    "numpy", "PIL", "Pillow", "fitz", "pymupdf", "matplotlib",
    "pandas", "scipy", "PyQt5", "PyQt6", "PySide2", "PySide6",
    "IPython", "pytest", "lxml", "tkinter.test", "tkinter.tix",
    "pydoc_data",
]

HIDDEN = ["ui", "icon", "brand", "core", "version", "settings", "dnd"]


def version_tuple(text):
    parts = []
    for chunk in str(text).split(".")[:3]:
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3]) + (0,)


def write_version_file(path, ver):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable,
        VarFileInfo, VarStruct, VSVersionInfo,
    )
    nums = version_tuple(ver)
    strings = [
        ("CompanyName", version.COMPANY),
        ("FileDescription", version.PRODUCT),
        ("FileVersion", ver),
        ("InternalName", "GithubDownloader"),
        ("LegalCopyright", version.COPYRIGHT),
        ("OriginalFilename", "GithubDownloader.exe"),
        ("ProductName", version.PRODUCT),
        ("ProductVersion", ver),
    ]
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=nums, prodvers=nums, mask=0x3F, flags=0x0,
                          OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable("080404b0",
                                        [StringStruct(k, v) for k, v in strings])]),
            VarFileInfo([VarStruct("Translation", [2052, 1200])]),
        ])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# UTF-8\n"
                 "# 由 build.py 依据 src/version.py 自动生成，别手改。\n"
                 + str(info) + "\n")
    return path


def kill_running_exe():
    try:
        subprocess.call(["taskkill", "/IM", "GithubDownloader.exe", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        print("(跳过收尾旧进程：%s)" % exc)


def main():
    kill_running_exe()
    for d in (ASSETS, BUILD, DIST):
        os.makedirs(d, exist_ok=True)

    ico = icon.ensure_icon(os.path.join(ASSETS, "app.ico"))
    version_file = write_version_file(os.path.join(BUILD, "version.txt"),
                                      version.VERSION)

    print("=" * 62)
    print("%s v%s —— 打包绿色单文件 exe" % (version.PRODUCT, version.VERSION))
    print("=" * 62)

    args = [
        "--name=GithubDownloader",
        "--onefile",
        "--windowed",
        "--clean",
        "--noupx",
        "--noconfirm",
        "--icon=%s" % ico,
        "--version-file=%s" % version_file,
        "--distpath=%s" % DIST,
        "--workpath=%s" % BUILD,
        "--specpath=%s" % HERE,
        "--paths=%s" % SRC,
    ]
    args += ["--exclude-module=%s" % m for m in EXCLUDES]
    args += ["--hidden-import=%s" % m for m in HIDDEN]
    args.append(os.path.join(SRC, "app.py"))

    PyInstaller.__main__.run(args)

    if os.path.exists(EXE):
        print("\n完成：%s (%.1f MB)" % (EXE, os.path.getsize(EXE) / 1024.0 / 1024.0))
        print("右键 → 属性 → 详细信息，应显示 v%s / %s"
              % (version.VERSION, version.COMPANY))
    else:
        print("\n未找到 exe，请检查上面的打包日志。")


if __name__ == "__main__":
    main()
