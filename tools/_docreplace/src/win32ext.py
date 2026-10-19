# -*- coding: utf-8 -*-
"""
win32ext.py —— Windows 原生增强（从 water-reminder 精简而来）

只保留批量重命名用得到的部分：DPI 感知、窗口句柄、圆角、投影、多屏工作区。
托盘 / 开机自启 / 亚克力那些不要 —— 亚克力跟透明分层窗口不能一起用，
而且这工具是普通窗口，不需要。

本工具（Word 批量替换）在这一份上多加了一个 `hide_console()`：
它是 **`--console`** 打包的，而 img2pdf 是 `--windowed`。差别不是审美 ——
这工具的命令行输出和退出码是正经用法（计划任务、脚本里判断"有冲突要人看"），
`--windowed` 会把这些全丢掉。代价是无参数起界面时后面跟着一整块黑窗口，
所以由界面模式自己把它藏掉。
"""

import ctypes
import sys
import ctypes.wintypes as wt

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
shcore = ctypes.windll.shcore
kernel32 = ctypes.windll.kernel32

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

DPI_SCALE = 1.0


# ---------------------------------------------------------------- DPI


def enable_dpi_awareness():
    """
    声明 DPI 感知，必须在创建任何窗口之前调用。
    不声明的话 Windows 会对整个窗口做位图拉伸，200% 屏上文字是糊的。
    返回缩放因子（96dpi 基准，200% 缩放 = 2.0）。
    """
    global DPI_SCALE
    try:
        shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        user32.GetDpiForSystem.restype = ctypes.c_uint
        dpi = user32.GetDpiForSystem()
        if dpi and dpi >= 96:
            DPI_SCALE = dpi / 96.0
    except Exception:
        pass
    return DPI_SCALE


def px(value):
    """逻辑像素 -> 物理像素。窗口尺寸/坐标一律过一遍这个函数。"""
    return int(round(value * DPI_SCALE))


# ---------------------------------------------------------------- 窗口句柄


def get_hwnd(widget):
    """拿到 Tk 窗口真正的 HWND。"""
    try:
        widget.update_idletasks()
    except Exception:
        pass
    wid = widget.winfo_id()
    hwnd = user32.GetParent(wt.HWND(wid))
    if not hwnd:
        hwnd = wid
    return hwnd


def set_round_corner(hwnd, mode=DWMWCP_ROUND):
    """Win11 圆角窗口；老系统静默失败。"""
    if not hwnd:
        return False
    try:
        pref = ctypes.c_int(mode)
        dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd),
            ctypes.c_uint(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
        return True
    except Exception:
        return False


def set_window_shadow(hwnd):
    """给窗口加投影（CS_DROPSHADOW），让它"浮"起来。"""
    if not hwnd:
        return False
    GCL_STYLE = -26
    CS_DROPSHADOW = 0x00020000
    try:
        get_fn = getattr(user32, "GetClassLongPtrW", None) or user32.GetClassLongW
        set_fn = getattr(user32, "SetClassLongPtrW", None) or user32.SetClassLongW
        get_fn.restype = ctypes.c_ulonglong
        set_fn.restype = ctypes.c_ulonglong
        style = get_fn(wt.HWND(hwnd), GCL_STYLE)
        set_fn(wt.HWND(hwnd), GCL_STYLE, style | CS_DROPSHADOW)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 屏幕


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def monitor_work_area(x=None, y=None):
    """
    取「指定坐标所在显示器」的工作区（不含任务栏）。
    SPI_GETWORKAREA 只给主屏，双屏会算错，所以按坐标查监视器。
    """
    if x is None or y is None:
        x, y = 0, 0
    try:
        pt = wt.POINT(int(x), int(y))
        hmon = user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW.restype = ctypes.c_int
        user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    # 兜底：整个虚拟桌面
    return (user32.GetSystemMetrics(76),   # SM_XVIRTUALSCREEN
            user32.GetSystemMetrics(77),   # SM_YVIRTUALSCREEN
            user32.GetSystemMetrics(78),   # SM_CXVIRTUALSCREEN
            user32.GetSystemMetrics(79))   # SM_CYVIRTUALSCREEN


def clamp_into_view(x, y, w, h, margin=40):
    """把窗口位置夹进可见工作区，避免拖到屏幕外找不着。"""
    left, top, right, bottom = monitor_work_area(x, y)
    m = px(margin)
    x = max(left + m, min(x, right - w - m))
    y = max(top + m, min(y, bottom - h - m))
    return x, y


def windows_build():
    try:
        return sys.getwindowsversion().build
    except Exception:
        return 0


# ---------------------------------------------------------------- 控制台

SW_HIDE = 0


def console_hwnd():
    """当前进程 attached 的控制台窗口句柄；没有（源码方式跑在 cmd 里时父窗不是它的）就返回 0。"""
    try:
        kernel32.GetConsoleWindow.restype = wt.HWND
        return int(kernel32.GetConsoleWindow() or 0)
    except Exception:
        return 0


def console_pids():
    """挂在这块控制台上的进程 PID（含自己）。空列表 = 根本没有控制台。

    注意返回的是**挂载关系**，不是"几个进程在共用别人的终端"这个意思 ——
    见下面 `console_is_ours` 里那条被打脸的判据。
    """
    if not console_hwnd():
        return []
    try:
        buf = (ctypes.c_ulong * 64)()
        n = int(kernel32.GetConsoleProcessList(ctypes.byref(buf), 64))
        return [int(x) for x in buf[:max(n, 0)]]
    except Exception:
        return []


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_image(pid):
    """PID → 可执行文件全路径（小写）。拿不到就返回 None，让调用方按"不是我们的"办。"""
    try:
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD,
                                                        wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(4096)
            size = wt.DWORD(len(buf))
            if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return None
            return buf.value.lower() or None
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        return None


def console_is_ours():
    """这块控制台是不是本 exe 自己开的 —— 藏它之前唯一该问的问题。

    ⚠️ 判据必须是**归属**，不能是**个数**。原先这里写的是
    `console_process_count() > 1 就不藏`，10-19 被穆总一句"为什么双击会多一个黑框"
    打脸：这台 Win11 上连一个干净的 python 子进程都报 2 个 PID（自己 + 父进程），
    onefile 产物更是引导进程 + 子进程同挂一块控制台 —— 那条"保险"**恒为真**，
    黑窗口一次都没藏掉过。
    现在比的是镜像：控制台上每个 PID 的可执行文件路径都必须等于本 exe。
    10-19 用真冻结产物实测过两头：`os.startfile` 起 onefile  exe（=双击同构，父进程
    explorer），控制台就挂着引导进程 + 子进程两个 PID，镜像**都是同一个 exe** → 该藏；
    从 cmd / powershell 里起它，多出来的那个 PID 是 shell 自己 → 不该藏。
    路径查不到的 PID 也一律算外人（宁可留着黑窗口，不可关掉别人的终端）。
    """
    pids = console_pids()
    mine = (sys.executable or "").lower()
    if not pids or not mine:
        return False
    for pid in pids:
        if process_image(pid) != mine:
            return False
    return True


CONSOLE_HOST_CLASSES = ("ConsoleWindowClass",        # 老 conhost
                        "CASCADIA_HOSTING_WINDOW_CLASS")  # Win11 默认终端


def _class_of(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    try:
        user32.GetClassNameW(wt.HWND(hwnd), buf, 256)
    except Exception:
        return ""
    return buf.value


def console_window():
    """要藏/要还原的那块**顶层窗**句柄；认不出来就返回 0（调用方据此什么也不做）。

    ⚠️ 这里不能用 `GetConsoleWindow()` 的结果直接动手，10-19 探针实测：
    Win11 默认终端下它是 `PseudoConsoleWindow` —— 那块可见黑窗（`CASCADIA_HOSTING
    _WINDOW_CLASS`）的**子窗**。对子窗 `ShowWindow(SW_HIDE)` **返回 True、屏幕上
    一点变化都没有**，程序还活着的时候窗口照旧在。黑框就是这么"藏了个寂寞"留下来的。
    所以顺着 `GA_ROOTOWNER` 往上找到顶层窗再动手。
    只认控制台宿主的类名：万一顶层爬到了别的东西（桌面窗 `#32769` 之类），
    宁可返回 0 让他多看见一块黑，也不去关不是我们开的窗。
    """
    hwnd = console_hwnd()
    if not hwnd:
        return 0
    order = [hwnd]
    try:
        user32.GetAncestor.restype = wt.HWND
        user32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
        root = int(user32.GetAncestor(wt.HWND(hwnd), 3) or 0)   # GA_ROOTOWNER
        if root:
            order.insert(0, root)
    except Exception:
        pass
    for h in order:
        if _class_of(h) in CONSOLE_HOST_CLASSES:
            return h
    return 0


_hidden_console = 0


def hide_console():
    """把黑窗口藏起来 —— **只在"无参数起界面"且这块控制台确实只属于本 exe 时才叫**。

    为什么不能干脆用 --windowed 打包：那样 `DocReplace.exe 源 输出 --rules 规则.txt`
    的屏幕输出会整个丢掉（stdout 是 None），批处理就只剩退出码能看，而这一版的设计
    恰恰要让人在计划任务里读到"改了 37 份、有 2 处冲突"。
    所以做法反过来：产物照常是控制台程序，走到界面这条路时自己把控制台藏了。
    带参数时**不叫这个函数**，黑窗口留着 —— 那正是拖文件夹到图标上要看进度的人要的。

    三道闸缺一不可，而且都收在这里（不靠调用方记得判）：
      · `sys.frozen`：源码从终端跑 `python src/main.py` 时绝不藏，那块控制台就是 shell 自己；
      · `console_is_ours()`：从 cmd/powershell 里启动产物时控制台是共用的，藏了就把
        人家的窗口关了；
      · `console_window()` 认得出顶层宿主窗：认不出来就不碰。
    藏不成只是多一块黑窗口，属于难看；把人家终端关了属于事故。

    ⚠️ 一条剩下的风险，说清楚不藏着：Win11 默认终端有可能把新控制台并进**已有的
    那个窗口开成标签页**，而我们藏的是整块窗。真那样的话，同窗口里别人的标签页会
    跟着看不见 —— 进程一个没死、数据一个没动，`show_console()` 或重开终端就回来，
    属于难看级不属于事故级。而走到这一步的前提是"这块控制台上挂的 PID 全是本 exe
    自己的镜像"，那种局面只在从资源管理器双击 / 往图标上拖时出现（Explorer 不是
    控制台宿主，它只能给一块全新的）；从 cmd、powershell、WT 标签页里起来的，
    闸①就拦住了。
    """
    global _hidden_console
    if not getattr(sys, "frozen", False):
        return False
    if not console_is_ours():
        return False
    hwnd = console_window()
    if not hwnd:
        return False
    try:
        if not user32.ShowWindow(wt.HWND(hwnd), SW_HIDE):
            return False
    except Exception:
        return False
    _hidden_console = hwnd
    return True


def show_console():
    """藏都藏了，就得给还原的路（界面里的"看命令行输出"、以及自检脚本收尾用）。

    还原用**当初藏掉的那一块**（`_hidden_console`），不重新推导 —— 万一控制台
    在中间被系统回收过，现推的句柄可能已经不是那块窗了。
    """
    hwnd = _hidden_console or console_window()
    if not hwnd:
        return False
    try:
        return bool(user32.ShowWindow(wt.HWND(hwnd), 5))   # SW_SHOW
    except Exception:
        return False
