# -*- coding: utf-8 -*-
"""
dnd.py —— 让主窗口接住「从浏览器拖进来的链接」

tkinter 在 Windows 上不支持拖放。系统层面唯一的入口是 Shell 的 WM_DROPFILES，
所以要自己 DragAcceptFiles + 子类化窗口过程。

三个必须踩对的点，错一个就是白窗或者直接崩：

1. **挂在外层窗口上**。tkinter 的 `winfo_id()` 拿到的是内部子窗体，拖放消息发到
   鼠标下最顶层的窗口，挂错层就永远收不到。用 `GetParent(winfo_id())` 取外层。
2. **回调引用必须留住**。WINFUNCTYPE 包出来的函数指针一旦被 GC，系统回调到野指针，
   表现为 0xC0000005 无声退出。这里存成实例属性。
3. **64 位指针别截断**。SetWindowLongPtrW 的 argtypes/restype 必须显式声明，
   否则默认 c_int 会把高位指针砍掉。

浏览器拖链接进来时，Chromium 给的是 CF_HDROP，内容就是 URL 本身（不是 .url 文件），
DragQueryFileW 能直接取到 `https://...`；万一拿到的是本地 .url 文件，顺手读里面的 URL=。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
LRESULT = ctypes.c_ssize_t

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class _DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


def _api():
    """按 32/64 位挑正确的入口，并把签名声明清楚（这是不崩的前提）。"""
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        setter = user32.SetWindowLongPtrW
    else:
        setter = user32.SetWindowLongW
    setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    setter.restype = ctypes.c_void_p

    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM]
    user32.CallWindowProcW.restype = LRESULT

    # DragAcceptFiles 是 Shell 的接口，不在 user32 里
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    shell32.DragAcceptFiles.restype = None
    return user32, shell32, setter


def _read_drop_handle(hdrop: int) -> list:
    """从 HDROP 里把路径/URL 全取出来。"""
    shell32 = ctypes.windll.shell32
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT,
                                       ctypes.c_wchar_p, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragFinish.argtypes = [wintypes.HANDLE]
    shell32.DragFinish.restype = None

    items = []
    try:
        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        for i in range(min(int(count), 32)):     # 上限 32 条，防止异常数据把界面拖死
            length = shell32.DragQueryFileW(hdrop, i, None, 0)
            if not length:
                continue
            buf = ctypes.create_unicode_buffer(length + 1)
            shell32.DragQueryFileW(hdrop, i, buf, length + 1)
            if buf.value:
                items.append(buf.value)
    finally:
        shell32.DragFinish(hdrop)
    return items


def _url_from_local_file(path: str) -> str | None:
    """拖进来的是 .url 快捷方式时，把里面的 URL= 读出来。"""
    if not path.lower().endswith(".url") or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip().lower().startswith("url="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


class DropTarget:
    """
    给一个 Toplevel 挂上文件/链接拖放。

    on_drop(items) 收到的是一组字符串：可能是 http(s) 链接，也可能是本地 .url 的路径。
    调用方自己决定取哪条。
    """

    def __init__(self, root, on_drop):
        self.root = root
        self.on_drop = on_drop
        self.hwnd = None
        self._old_proc = None
        self._proc = None                # 一定要留引用，否则被 GC 就是野指针回调
        self._user32 = None
        self._shell32 = None
        self._setter = None

    def install(self) -> bool:
        if os.name != "nt" or self.hwnd:
            return bool(self.hwnd)
        try:
            self._user32, self._shell32, self._setter = _api()
            inner = self.root.winfo_id()
            # 外层才是鼠标拖放的目标窗口
            hwnd = self._user32.GetParent(inner) or inner
            if not hwnd:
                return False
            self._shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)

            self._proc = WNDPROC(self._wndproc)
            old = self._setter(wintypes.HWND(hwnd), GWLP_WNDPROC,
                               ctypes.cast(self._proc, ctypes.c_void_p))
            if not old:
                return False
            self._old_proc = old
            self.hwnd = hwnd
            return True
        except Exception:
            self.hwnd = None
            return False

    def uninstall(self):
        if not self.hwnd:
            return
        try:
            self._setter(wintypes.HWND(self.hwnd), GWLP_WNDPROC,
                         ctypes.cast(self._old_proc, ctypes.c_void_p))
        except Exception:
            pass
        self.hwnd = None

    # ---------------------------------------------------------------- 回调

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            try:
                items = _read_drop_handle(wparam)
                urls = []
                for item in items:
                    if item.lower().startswith(("http://", "https://")):
                        urls.append(item)
                        continue
                    inner = _url_from_local_file(item)
                    if inner:
                        urls.append(inner)
                if urls:
                    # 回调在主线程消息循环里，但还是走 after 排队，
                    # 避免在窗口过程里改控件触发重入绘制
                    self.root.after(0, lambda u=list(urls): self.on_drop(u))
            except Exception:
                pass
            return 0                      # 已处理，不回给默认过程
        return self._user32.CallWindowProcW(self._old_proc, hwnd, msg, wparam, lparam)
