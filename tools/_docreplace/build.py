# -*- coding: utf-8 -*-
"""build.py —— 把 DocReplace 打包成单个 exe（本地打，**绝不用 GitHub Actions**）

用法（必须用装了 PyInstaller 的那个环境）：
    C:/Users/Mu/.workbuddy/binaries/python/envs/tk38/Scripts/python.exe build.py

产物：dist/DocReplace.exe —— 单文件绿色版：
  · 双击 = 起界面（黑窗口由界面自己藏掉）
  · 把源文件夹和输出文件夹先后拖到 exe 上 = 按 exe 旁边的 rules.txt 批量替换
  · 带参数 = 批处理，能进脚本和计划任务

**为什么是 `--console` 而不是 img2pdf 的 `--windowed`**：这一版命令行输出和退出码是正经用法
（计划任务要读"改了 37 份、有 2 处冲突"，脚本要靠 rc=2 判断"有人得看一眼"），
`--windowed` 会把 stdout 变成 None、把这些全丢掉。代价只是双击时起界面那条路后面跟一块黑窗口，
而那块由 `main.gui()` 进界面的第一条语句调 `win32ext.hide_console()` 藏掉
（**不是** `--windowed`，也**不是**在 `ui.run()` 里补一刀 —— 理由都写在 `win32ext.hide_console`）。

三条从另外三个工具继承来的规矩：
  1. **不开 UPX** —— 压过的 exe 杀软误报率明显高，宁可大两兆。内网机器上被拦一次，
     这工具就废了，省那 1 MB 毫无意义。
  2. `--exclude-module` 只排"确实没用到但 hook 可能顺手拉进来"的大包，
     **不排标准库**（json / xml / zipfile 我们真在用，排掉直接崩）。
  3. 版本号只有一个来源：`src/core.py` 的 VERSION。它同时进 exe 文件属性、
     `--version` 和以后的界面署名，不会出现"属性里 0.1、界面上 v0.2"。

⚠️ 这个工具**运行时零第三方依赖**（纯标准库），所以产物很小、也没有把 AGPL/LGPL
依赖带进 MIT 发行物的风险 —— 但开发期验收用的 python-docx 照样排掉，
万一哪天被哪个 hook 顺进去就是白胖几十兆。

⚠️ 图标由 `src/icon.py` 现生成（纯标准库手写 PNG 包成 ICO，七帧 16–256px）。
16px 那一帧单独画过：横线、折角在这个尺寸上会糊成一团脏像素（水提醒那边返工过一次）。
`ensure_icon()` 是"缺了才生成"，所以手放了更好的素材进去不会被覆盖。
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

sys.path.insert(0, SRC)
import core  # noqa: E402
import icon  # noqa: E402

EXE = os.path.join(DIST, core.APP_NAME + ".exe")

COMPANY = "yunche-workshop"
PRODUCT = "%s Word 批量替换（制作 by 允澈工坊）" % core.APP_NAME
COPYRIGHT = "Copyright (c) 2026 %s · MIT License" % COMPANY

# 只排「确实没用到、但可能被 hook 顺手拉进来」的包。标准库一个都不排。
# ⚠️ tkinter **不能排**：界面进了 main.py 之后它就是运行时依赖，
# 排掉的产物能双击打开命令行、但起界面时会 ImportError —— 那种坑只在用户机器上爆，
# 打包机上一切正常。img2pdf 那边只排它的两个子模块，这里照抄。
EXCLUDES = [
    "numpy", "PIL", "Pillow", "fitz", "pymupdf", "matplotlib", "pandas", "scipy",
    "PyQt5", "PySide2", "PySide6", "tkinter.test", "tkinter.tix", "IPython", "pytest",
    "lxml", "docx", "openpyxl", "setuptools", "pip",
]


def version_tuple(text):
    """'0.1.0' -> (0, 1, 0, 0)；FixedFileInfo 要四段。"""
    parts = []
    for chunk in str(text).split(".")[:3]:
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3]) + (0,)


def write_version_file(path, version):
    """生成 PyInstaller 的 --version-file（另三个工具同一套做法）。

    文本交给 PyInstaller 自己的 __str__ 生成、不手写：那段格式是要 eval() 回来的，
    类名写错一个字母（VarInfo / VarFileInfo）整次打包就失败。
    """
    from PyInstaller.utils.win32.versioninfo import (  # noqa: WPS433
        FixedFileInfo, StringFileInfo, StringStruct, StringTable,
        VarFileInfo, VarStruct, VSVersionInfo,
    )
    nums = version_tuple(version)
    strings = [
        ("CompanyName", COMPANY),
        ("FileDescription", PRODUCT),
        ("FileVersion", version),
        ("InternalName", core.APP_NAME),
        ("LegalCopyright", COPYRIGHT),
        ("OriginalFilename", core.APP_NAME + ".exe"),
        ("ProductName", PRODUCT),
        ("ProductVersion", version),
    ]
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=nums, prodvers=nums, mask=0x3F, flags=0x0,
                          OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[StringFileInfo([StringTable("080404b0", [StringStruct(k, v)
                                                       for k, v in strings])]),
              VarFileInfo([VarStruct("Translation", [2052, 1200])])])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# UTF-8\n"
                 "# 本文件由 build.py 依据 src/core.py 的 VERSION 自动生成，别手改。\n"
                 + str(info) + "\n")
    return path


def kill_running_exe():
    """旧产物还在跑就先收掉：Windows 下被占用的文件写不进去（水提醒踩过）。"""
    try:
        subprocess.call(["taskkill", "/IM", core.APP_NAME + ".exe", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        print("（跳过收尾旧进程：%s）" % exc)


def main():
    kill_running_exe()
    for d in (ASSETS, BUILD, DIST):
        os.makedirs(d, exist_ok=True)
    ico = icon.ensure_icon(os.path.join(ASSETS, "app.ico"))
    version_file = write_version_file(os.path.join(BUILD, "version.txt"), core.VERSION)
    print("版本元数据：v%s → %s" % (core.VERSION, version_file))
    print("图标：%s（%.1f KB，%d 帧）" % (ico, os.path.getsize(ico) / 1024.0,
                                        len(icon.SIZES)))

    args = ["--name=%s" % core.APP_NAME, "--onefile", "--console", "--clean",
            "--noupx", "--noconfirm", "--version-file=%s" % version_file,
            "--distpath=%s" % DIST, "--workpath=%s" % BUILD, "--specpath=%s" % HERE,
            "--paths=%s" % SRC]
    if os.path.isfile(ico):
        args.append("--icon=%s" % ico)
    for mod in EXCLUDES:
        args.append("--exclude-module=%s" % mod)
    args.append(os.path.join(SRC, "main.py"))

    print("打包参数：\n  " + "\n  ".join(args))
    PyInstaller.__main__.run(args)
    if os.path.exists(EXE):
        print("\n完成：%s（%.1f MB）" % (EXE, os.path.getsize(EXE) / 1024.0 / 1024.0))
        print("验收：右键 → 属性 → 详细信息，应看到 v%s / %s" % (core.VERSION, COMPANY))
    else:
        print("\n未找到产物，请检查上方输出")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
