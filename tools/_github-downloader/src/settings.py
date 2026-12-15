# -*- coding: utf-8 -*-
"""
settings.py —— 记住上次的选择

绿色单文件 exe 不该往注册表里写东西；而 PyInstaller 的 onefile 在运行时把程序解到
临时目录，`__file__` 指向那里，下次启动就换了一个路径，所以配置不能跟 exe 放一起。
唯一稳妥的落点是 `%APPDATA%\\yunche-workshop\\settings.json`。

写失败（只读环境、被安全软件拦）只返回 False，不影响任何主流程——
大不了退化成"不记忆"，绝不能让保存配置的失败把下载也搞崩。
"""

from __future__ import annotations

import json
import os

APP_DIR = "yunche-workshop"
FILE_NAME = "settings.json"

# 只记录这几个键；多出来的键不认，防止手改配置把程序带崩
DEFAULTS = {
    "last_dir": "",            # 上次用的保存目录
    "clipboard_watch": True,   # 剪贴板监听开关
    "advanced_open": False,    # 高级选项是否展开
}


def config_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_DIR, FILE_NAME)


def load() -> dict:
    """读配置。文件不存在、损坏、类型不对，一律回落到默认值。"""
    data = dict(DEFAULTS)
    try:
        # 用 utf-8-sig 读：记事本/PowerShell 保存的 UTF-8 常带 BOM，
        # 普通 utf-8 解码会在第一个字符就抛错，表现就是「记不住目录」。
        with open(config_path(), "r", encoding="utf-8-sig") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            for key, default in DEFAULTS.items():
                value = saved.get(key)
                # 类型必须和默认值一致，避免手改成 "true" 字符串这类脏数据
                if value is not None and type(value) is type(default):
                    data[key] = value
    except (OSError, ValueError):
        pass
    return data


def save(**changes) -> bool:
    """合并写入。返回是否成功，调用方可以完全忽略返回值。"""
    data = load()
    data.update({k: v for k, v in changes.items() if k in DEFAULTS})
    path = config_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)          # 先写临时文件再替换，避免写一半断电留个空文件
        return True
    except OSError:
        return False


def default_dir() -> str:
    """没记过目录时的默认值：优先系统下载夹，退而求其次用家目录。"""
    import ctypes

    if os.name == "nt":
        try:
            # FOLDERID_Downloads，能正确处理被用户重定向过的下载目录
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                            ("Data3", wintypes.WORD), ("Data4", ctypes.c_byte * 8)]

            folder = GUID()
            ctypes.windll.ole32.CLSIDFromString(
                ctypes.c_wchar_p("{374DE290-123F-4565-9164-39C4925E467B}"),
                ctypes.byref(folder))
            buf = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(
                    ctypes.byref(folder), 0, None, ctypes.byref(buf)) == 0:
                value = buf.value
                ctypes.windll.ole32.CoTaskMemFree(buf)
                if value and os.path.isdir(value):
                    return value
        except Exception:
            pass
    path = os.path.join(os.path.expanduser("~"), "Downloads")
    return path if os.path.isdir(path) else os.path.expanduser("~")
