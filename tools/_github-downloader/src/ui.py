# -*- coding: utf-8 -*-
"""
ui.py —— 深色 GUI（tkinter，纯标准库）

两处容易被忽略、但用户一眼就会挑出来的细节：

1. DPI。我们主动声明了 system-DPI-aware，Windows 就不会再把窗口位图拉伸，
   代价是 Tk 里所有「像素单位」都得自己按缩放比放大，否则在 150%/200%
   缩放的屏上字会小一圈。这里用 SCALE 统一驱动字号、padding 和窗口尺寸。
2. 复选框。clam 主题的 ttk.Checkbutton 选中符号是 ✗ 而不是 ✓，看着像"出错"。
   这里用自绘的 PhotoImage 元素覆盖 indicator，画成深色方框 + 白勾。

线程模型同样要紧：下载在 worker 线程里，Tk 控件只能在主线程碰。旧版本
在 worker 里直接 configure(进度条) / messagebox.showinfo() 会卡死或随机崩。
worker 只往 queue.Queue 里 put 事件，由 root.after() 轮询统一消费。
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import core
import dnd
import icon
import settings
from brand import BYLINE
from version import VERSION, PRODUCT

BG = "#16161a"
CARD = "#1e1e25"
FIELD = "#25252d"
BORDER = "#32323d"
FG = "#e8e8ee"
DIM = "#9a9aa8"
ACCENT = "#5b8cff"
OK = "#4ade80"
WARN = "#fbbf24"
ERR = "#f87171"
MONO = "Consolas"
UI = "Microsoft YaHei UI"

CHANNEL_CHOICES = ["自动竞速（推荐）", "仅直连"] + [m[0] for m in core.MIRRORS]
THREAD_CHOICES = ["1", "2", "4", "8", "12", "16"]

# 由 _init_dpi() 在 Tk() 之前赋值；普通 100% 缩放时保持 1.0
SCALE = 1.0


# 剪贴板/拖拽文本里挑 URL：把常见的中英文引号、括号、顿号都当边界，
# 直接正则在整段文字里扫，比先切词再判断更稳（中文标点种类太多，切不干净）
_URL_RE = re.compile(
    r"https?://[^\s<>\"'“”‘’（）()【】\[\]「」『』《》，,；;、]+",
    re.I)


def _pick_github_url(text: str) -> str | None:
    """
    从一段文本里挑出第一个 GitHub 下载链接。

    剪贴板/拖拽进来的东西往往不是干净的 URL——可能带着说明文字、引号、书名号，
    也可能一行里拼了好几个地址。正则扫出所有 URL 后逐个判断域名。
    镜像前缀（ghfast.top/https://github.com/...）经 normalize_url 归一化后同样能认出来。
    """
    if not text:
        return None
    for match in _URL_RE.finditer(text):
        token = match.group(0).rstrip("。.")
        try:
            norm = core.normalize_url(token).lower()
        except Exception:
            norm = token.lower()
        if "github.com" in norm or "githubusercontent.com" in norm:
            return token
    return None


def _init_dpi():
    """声明 DPI 感知并量出系统缩放比。必须在创建任何窗口之前调用。"""
    global SCALE
    if os.name != "nt":
        SCALE = 1.0
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi and dpi > 0:
            SCALE = max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        SCALE = 1.0


def _dark_titlebar(win):
    """
    把窗口标题栏也刷成深色。

    Tk 只画客户区，标题栏归 DWM 管；不设这个属性，深色界面上顶着一条
    白色标题栏，割裂感很强。Win10 1809+ 和 Win11 支持 DWMWA_USE_IMMERSIVE
    _DARK_MODE(20)，1803 是 19，老系统或非 Windows 直接跳过——白一点不影响用。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:
        pass                    # 老系统/非 Windows：保持系统默认标题栏


def F(size, *rest):
    """UI 字体：负号 = 像素，乘上 DPI 缩放比。"""
    return (UI, -max(9, int(round(size * SCALE)))) + rest


def M(size, *rest):
    """等宽字体。"""
    return (MONO, -max(9, int(round(size * SCALE)))) + rest


def P(*values):
    """padding / padx / pady 等像素参数统一缩放。"""
    return tuple(max(0, int(round(v * SCALE))) for v in values)


def I(value):
    """ipady / width 之类的标量像素。"""
    return max(1, int(round(value * SCALE)))


def fmt_size(n: float) -> str:
    if n >= 1024 ** 3:
        return "%.2f GB" % (n / 1024 ** 3)
    if n >= 1024 ** 2:
        return "%.1f MB" % (n / 1024 ** 2)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % int(n)


def fmt_speed(bps: float) -> str:
    if bps >= 1024 ** 2:
        return "%.2f MB/s" % (bps / 1024 ** 2)
    if bps >= 1024:
        return "%.0f KB/s" % (bps / 1024)
    return "%.0f B/s" % bps


# ---------------------------------------------------------------- 复选框图标


def _draw_line(img, p0, p1, color, thick, size):
    """在 PhotoImage 上画一条粗折线（Bresenham 太麻烦，插值够用）。"""
    x0, y0 = p0
    x1, y1 = p1
    steps = max(abs(x1 - x0), abs(y1 - y0), 1) * 2
    r = max(0, thick // 2)
    for i in range(steps + 1):
        t = i / steps
        x = int(round(x0 + (x1 - x0) * t))
        y = int(round(y0 + (y1 - y0) * t))
        img.put(color, to=(max(0, x - r), max(0, y - r),
                           min(size - 1, x + r), min(size - 1, y + r)))


def _check_image(root, size, checked=False, active=False, disabled=False):
    """画一枚深色方框；选中时填蓝底 + 白勾（✓），不是系统主题的 ✗。"""
    img = tk.PhotoImage(width=size, height=size, master=root)
    s = size
    if checked:
        fill = "#4a6fd0" if disabled else ("#6f9bff" if active else ACCENT)
        border = fill
    else:
        fill = "#22222a" if disabled else ("#30303c" if active else FIELD)
        border = "#3a3a44" if disabled else (ACCENT if active else "#5a5a6a")
    # 四角各留 1px，近似圆角
    img.put(border, to=(1, 0, s - 2, 1))
    img.put(border, to=(1, s - 2, s - 2, s - 1))
    img.put(border, to=(0, 1, 1, s - 2))
    img.put(border, to=(s - 2, 1, s - 1, s - 2))
    img.put(fill, to=(2, 2, s - 3, s - 3))
    if checked:
        a = (int(s * 0.23), int(s * 0.51))
        b = (int(s * 0.43), int(s * 0.70))
        c = (int(s * 0.78), int(s * 0.27))
        thick = max(2, int(round(s * 0.12)))
        _draw_line(img, a, b, "#ffffff", thick, s)
        _draw_line(img, b, c, "#ffffff", thick, s)
    return img


# ---------------------------------------------------------------- 完成弹窗


def show_done_dialog(parent, result, on_open, on_folder):
    """
    下载完成的弹窗。

    比 messagebox 多两个按钮：直接打开文件、打开所在文件夹——
    用户下完一个 exe/zip，下一步十有八九就是「打开它」或「找到它」。
    """
    win = tk.Toplevel(parent)
    win.title("下载完成")
    win.configure(bg=BG)
    win.transient(parent)
    win.resizable(False, False)

    pad = P(24)
    body = ttk.Frame(win, padding=pad)
    body.pack(fill="both", expand=True)

    head = ttk.Frame(body)
    head.pack(fill="x")
    ttk.Label(head, text="✓", style="Done.TLabel",
              font=F(26, "bold")).pack(side="left", padx=P(0, 12))
    txt = ttk.Frame(head)
    txt.pack(side="left", fill="x", expand=True)
    ttk.Label(txt, text="下载完成", style="CardHead.TLabel",
              font=F(17, "bold")).pack(anchor="w")
    ttk.Label(txt, text=os.path.basename(result.path), style="Card.Dim.TLabel",
              font=M(12)).pack(anchor="w")

    info = ttk.Frame(body)
    info.pack(fill="x", pady=P(16, 6))
    rows = [
        ("大小", "%s · %d 段 · %.1fs · 通道 %s" % (
            fmt_size(result.size), result.threads, result.elapsed, result.channel), M(11)),
        ("SHA256", result.sha256, M(10)),        # 64 位定长，字号小一号才不顶到右边缘
        ("位置", result.path, M(11)),
    ]
    for i, (k, v, ft) in enumerate(rows):
        ttk.Label(info, text=k, style="Dim.TLabel").grid(
            row=i, column=0, sticky="nw", padx=P(0, 12), pady=P(2))
        ttk.Label(info, text=v, style="TLabel", font=ft,
                  wraplength=P(420)).grid(row=i, column=1, sticky="w", pady=P(2))

    ttk.Label(body,
              text=("SHA256 校验通过。" if result.verified else
                    "未找到校验源，未做完整性校验，请与发布页摘要核对。"),
              style="Dim.TLabel",
              foreground=OK if result.verified else WARN).pack(anchor="w", pady=P(6, 0))

    bar = ttk.Frame(body)
    bar.pack(fill="x", pady=P(20, 0))
    go = ttk.Button(bar, text="打开文件", style="Go.TButton",
                    command=lambda: (win.destroy(), on_open()))
    go.pack(side="left")
    ttk.Button(bar, text="打开所在文件夹", command=lambda: (win.destroy(), on_folder())
               ).pack(side="left", padx=P(10, 0))
    ttk.Button(bar, text="关闭", command=win.destroy).pack(side="right")

    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - h) // 3
    win.geometry("+%d+%d" % (max(0, x), max(0, y)))
    win.grab_set()
    go.focus_set()
    win.bind("<Return>", lambda _: go.invoke())
    win.bind("<Escape>", lambda _: win.destroy())
    _dark_titlebar(win)
    return win


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.running = False
        self.t_start = 0.0
        self.total = 0
        self.done_bytes = 0
        self.speed = 0.0
        self.last_path: str | None = None
        self.channel = ""
        self._check_imgs: list = []          # PhotoImage 必须留引用，否则被 GC 掉变空白

        self.cfg = settings.load()
        self._clip_last = ""                 # 上一次剪贴板内容，只在变化时处理
        self._drop = None                    # dnd.DropTarget 引用

        self._setup_style()
        self._build()
        self.root.after(80, self._poll)
        self.root.after(300, self._install_drop)
        self.root.after(900, self._watch_clipboard)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ 外观

    def _setup_style(self):
        r = self.root
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=FG, font=F(13),
                     bordercolor=BORDER)
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=CARD, relief="flat")
        st.configure("TLabel", background=BG, foreground=FG, font=F(13))
        st.configure("Card.TLabel", background=CARD, foreground=FG, font=F(13))
        st.configure("CardHead.TLabel", background=BG, foreground=FG, font=F(13))
        st.configure("Done.TLabel", background=BG, foreground=OK, font=F(13))
        st.configure("Dim.TLabel", background=BG, foreground=DIM, font=F(13))
        st.configure("Card.Dim.TLabel", background=CARD, foreground=DIM, font=F(13))
        st.configure("Title.TLabel", background=BG, foreground=FG,
                     font=F(20, "bold"))
        st.configure("TEntry", fieldbackground=FIELD, foreground=FG,
                     insertcolor=FG, bordercolor=BORDER, lightcolor=BORDER,
                     darkcolor=BORDER, padding=P(9, 8), relief="flat", font=F(13))
        st.configure("TButton", background=FIELD, foreground=FG, font=F(13),
                     bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                     padding=P(14, 8), relief="flat")
        st.map("TButton", background=[("active", "#34343f"), ("disabled", "#202027")],
               foreground=[("disabled", "#5c5c68")])
        st.configure("Go.TButton", background=ACCENT, foreground="#ffffff",
                     font=F(15, "bold"), padding=P(28, 11), bordercolor=ACCENT)
        st.map("Go.TButton", background=[("active", "#6f9bff"), ("disabled", "#3b4a6b")],
               foreground=[("disabled", "#b9c8ee")])
        st.configure("TCombobox", fieldbackground=FIELD, background=FIELD,
                     foreground=FG, arrowcolor=FG, bordercolor=BORDER,
                     padding=P(7, 6), relief="flat", font=F(13))
        # readonly 状态默认会套系统浅色高亮，深色主题下必须显式压回去
        st.map("TCombobox",
               fieldbackground=[("readonly", FIELD), ("disabled", FIELD)],
               background=[("readonly", FIELD)],
               foreground=[("readonly", FG), ("disabled", DIM)],
               selectbackground=[("readonly", FIELD)],
               selectforeground=[("readonly", FG)])

        # ── 自绘复选框：把 clam 的 ✗ 换成 ✓ ──────────────────────
        csize = max(14, int(round(15 * SCALE)))
        imgs = {
            "off": _check_image(r, csize),
            "on": _check_image(r, csize, checked=True),
            "off_act": _check_image(r, csize, active=True),
            "on_act": _check_image(r, csize, checked=True, active=True),
            "off_dis": _check_image(r, csize, disabled=True),
            "on_dis": _check_image(r, csize, checked=True, disabled=True),
        }
        self._check_imgs = list(imgs.values())
        try:
            st.element_create("Yun.Check", "image", imgs["off"],
                              ("selected", imgs["on"]),
                              ("disabled", imgs["off_dis"]),
                              ("active", imgs["off_act"]),
                              sticky="w", padding=P(0, 0, 7, 0))
            st.layout("TCheckbutton", [
                ("Checkbutton.padding", {"sticky": "nswe", "children": [
                    ("Yun.Check", {"side": "left", "sticky": ""}),
                    ("Checkbutton.focus", {"side": "left", "sticky": "", "children": [
                        ("Checkbutton.label", {"sticky": "nswe"})]})]})])
        except tk.TclError:
            pass                     # 极端环境下降级回系统主题，功能不受影响
        st.configure("TCheckbutton", background=CARD, foreground=FG,
                     focuscolor=CARD, font=F(13), padding=P(2, 2))
        st.map("TCheckbutton", background=[("active", CARD)])
        st.configure("Head.TCheckbutton", background=BG, foreground=DIM,
                     focuscolor=BG, font=F(13, "bold"), padding=P(2, 2))
        st.map("Head.TCheckbutton", background=[("active", BG)])
        st.configure("Hint.TCheckbutton", background=BG, foreground=DIM,
                     focuscolor=BG, font=F(12), padding=P(2, 0))
        st.map("Hint.TCheckbutton", background=[("active", BG)],
               foreground=[("active", FG)])

        st.configure("TProgressbar", background=ACCENT, troughcolor="#2f2f3a",
                     bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT,
                     thickness=I(16))
        st.configure("TLabelframe", background=CARD, bordercolor=BORDER, relief="flat")
        st.configure("TLabelframe.Label", background=CARD, foreground=DIM)

        r.option_add("*TCombobox*Listbox.background", FIELD)
        r.option_add("*TCombobox*Listbox.foreground", FG)
        r.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        r.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        r.option_add("*TCombobox*Listbox.font", F(13))

    def _build(self):
        r = self.root
        r.title("%s  v%s" % (PRODUCT, VERSION))
        r.configure(bg=BG)
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        w = min(int(round(960 * SCALE)), int(sw * 0.94))
        h = min(int(round(760 * SCALE)), int(sh * 0.92))
        r.geometry("%dx%d" % (w, h))
        r.minsize(min(int(round(840 * SCALE)), w), min(int(round(600 * SCALE)), h))
        try:
            self._photo = tk.PhotoImage(data=icon.window_photo(32))
            r.iconphoto(True, self._photo)
        except Exception:
            pass
        r.after(60, lambda: _dark_titlebar(r))

        # ── 头部 ─────────────────────────────────────────────
        head = ttk.Frame(r, padding=P(24, 20, 24, 10))
        head.pack(fill="x")
        ttk.Label(head, text=PRODUCT, style="Title.TLabel").pack(anchor="w")
        ttk.Label(head, text="粘贴 GitHub 下载直链 → 自动选最快通道 → 并发分段加速下载",
                  style="Dim.TLabel").pack(anchor="w", pady=P(3, 0))

        # ── 地址与目录 ───────────────────────────────────────
        form = ttk.Frame(r, padding=P(24, 12, 24, 4))
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="下载地址", font=F(13, "bold")).grid(
            row=0, column=0, sticky="w", pady=P(0, 7))
        self.var_url = tk.StringVar()
        e = ttk.Entry(form, textvariable=self.var_url, font=M(12))
        e.grid(row=1, column=0, columnspan=3, sticky="ew", ipady=I(4))
        e.bind("<Return>", lambda _: self.on_start())
        e.focus_set()
        ttk.Button(form, text="粘贴", command=self.on_paste, width=9).grid(
            row=1, column=3, padx=P(9, 0))

        # 输入方式：剪贴板监听（拖拽不用开关，拖进来就生效）
        self.var_clip = tk.BooleanVar(value=bool(self.cfg.get("clipboard_watch", True)))
        ttk.Checkbutton(form, text="复制 GitHub 链接后自动填入（也可以直接把链接拖进窗口）",
                        variable=self.var_clip, command=self._toggle_clip,
                        style="Hint.TCheckbutton").grid(
                            row=2, column=0, columnspan=4, sticky="w", pady=P(8, 0))

        ttk.Label(form, text="保存到", font=F(13, "bold")).grid(
            row=3, column=0, sticky="w", pady=P(13, 7))
        self.var_dir = tk.StringVar(value=self._initial_dir())
        ttk.Entry(form, textvariable=self.var_dir, font=M(12)).grid(
            row=4, column=0, columnspan=3, sticky="ew", ipady=I(4))
        ttk.Button(form, text="浏览…", command=self.on_browse, width=9).grid(
            row=4, column=3, padx=P(9, 0))

        # ── 高级选项（默认收起，保持小白友好）─────────────────
        self.var_adv = tk.BooleanVar(value=False)
        ttk.Checkbutton(r, text="高级选项（镜像 / 并发 / 校验）",
                        variable=self.var_adv,
                        command=self._toggle_adv,
                        style="Head.TCheckbutton").pack(
                            anchor="w", padx=P(24)[0], pady=P(14, 3))

        self.adv = ttk.LabelFrame(r, padding=P(16, 12), text="")
        self._build_adv(self.adv)      # 默认不 pack

        # ── 操作按钮 ─────────────────────────────────────────
        bar = ttk.Frame(r, padding=P(24, 16, 24, 10))
        bar.pack(fill="x")
        self.btn_go = ttk.Button(bar, text="开始下载", command=self.on_start,
                                 style="Go.TButton")
        self.btn_go.pack(side="left")
        self.btn_cancel = ttk.Button(bar, text="取消", command=self.on_cancel,
                                     state="disabled", width=11)
        self.btn_cancel.pack(side="left", padx=P(11, 0))
        self.btn_open = ttk.Button(bar, text="打开目录", command=self.on_open_dir,
                                   width=11)
        self.btn_open.pack(side="right")
        self.btn_file = ttk.Button(bar, text="打开文件", command=self.on_open_file,
                                   width=11, state="disabled")
        self.btn_file.pack(side="right", padx=P(0, 11))

        # ── 进度 ─────────────────────────────────────────────
        prog = ttk.Frame(r, padding=P(24, 5, 24, 8))
        prog.pack(fill="x")
        row = ttk.Frame(prog)
        row.pack(fill="x")
        self.lbl_state = ttk.Label(row, text="等待开始", style="Dim.TLabel",
                                   font=F(13, "bold"))
        self.lbl_state.pack(side="left")
        self.lbl_pct = ttk.Label(row, text="", style="Card.TLabel",
                                 font=M(13, "bold"))
        self.lbl_pct.pack(side="right")
        self.pb = ttk.Progressbar(prog, mode="determinate", maximum=100, value=0)
        self.pb.pack(fill="x", pady=P(7, 5))
        self.lbl_detail = ttk.Label(prog, text="", style="Dim.TLabel")
        self.lbl_detail.pack(anchor="w")

        # ── 日志 ─────────────────────────────────────────────
        logf = ttk.Frame(r, padding=P(24, 8, 24, 5))
        logf.pack(fill="both", expand=True)
        self.txt = tk.Text(logf, height=9, bg="#111115", fg="#c9c9d4",
                           insertbackground=FG, relief="flat", wrap="word",
                           font=M(11), padx=I(11), pady=I(9),
                           selectbackground=ACCENT)
        sb = ttk.Scrollbar(logf, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set, state="disabled")
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for tag, color in (("ok", OK), ("warn", WARN), ("err", ERR),
                           ("dim", DIM), ("accent", ACCENT)):
            self.txt.tag_configure(tag, foreground=color)
        self._log("就绪。粘贴 GitHub 文件直链后点「开始下载」。", "dim")
        self._log("支持：Release 附件 / 源码 zip / raw 文件 / 别人分享的镜像链接。", "dim")

        # ── 页脚 ─────────────────────────────────────────────
        foot = ttk.Frame(r, padding=P(24, 8, 24, 14))
        foot.pack(fill="x")
        ttk.Label(foot, text="%s · v%s" % (BYLINE, VERSION),
                  style="Dim.TLabel", font=F(12)).pack(side="left")
        ttk.Label(foot, text="纯标准库 · 绿色单文件 · 不上传任何数据",
                  style="Dim.TLabel", font=F(12)).pack(side="right")

    def _build_adv(self, f):
        f.columnconfigure(1, weight=1)
        f.columnconfigure(3, weight=1)

        ttk.Label(f, text="下载通道", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=P(0, 10))
        self.var_mirror = tk.StringVar(value=CHANNEL_CHOICES[0])
        cb = ttk.Combobox(f, textvariable=self.var_mirror, values=CHANNEL_CHOICES,
                          state="readonly", width=23)
        cb.grid(row=0, column=1, sticky="w")

        ttk.Label(f, text="并发段数", style="Card.TLabel").grid(
            row=0, column=2, sticky="w", padx=P(28, 10))
        self.var_threads = tk.StringVar(value="8")
        ttk.Combobox(f, textvariable=self.var_threads, values=THREAD_CHOICES,
                     state="readonly", width=6).grid(row=0, column=3, sticky="w")

        ttk.Label(f, text="SHA256", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", pady=P(12, 0), padx=P(0, 10))
        self.var_sha = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_sha, font=M(11)).grid(
            row=1, column=1, columnspan=3, sticky="ew", pady=P(12, 0),
            ipady=I(3))

        opts = ttk.Frame(f, style="Card.TFrame")
        opts.grid(row=2, column=0, columnspan=4, sticky="w", pady=P(14, 3))
        self.var_proxy = tk.BooleanVar(value=False)
        self.var_insecure = tk.BooleanVar(value=False)
        self.var_resume = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="跟随系统代理", variable=self.var_proxy).pack(side="left")
        ttk.Checkbutton(opts, text="跳过证书校验（不推荐）",
                        variable=self.var_insecure).pack(side="left", padx=P(22, 0))
        ttk.Checkbutton(opts, text="断点续传",
                        variable=self.var_resume).pack(side="left", padx=P(22, 0))

    def _toggle_adv(self):
        if self.var_adv.get():
            self.adv.pack(fill="x", padx=P(24)[0], pady=P(0, 5),
                          before=self.btn_go.master)
            self._ensure_height()
        else:
            self.adv.pack_forget()

    def _ensure_height(self):
        """展开高级选项后内容会变高，必要时把窗口撑开，别把页脚挤出去。"""
        r = self.root
        r.update_idletasks()
        need = r.winfo_reqheight() + I(12)
        if need <= r.winfo_height():
            return
        ceiling = int(r.winfo_screenheight() * 0.94)
        r.geometry("%dx%d" % (r.winfo_width(), min(need, ceiling)))

    # ------------------------------------------------------------ 主线程动作

    # ------------------------------------------------------------ 输入来源

    def _initial_dir(self) -> str:
        """启动时的保存目录：上次用过的优先，目录不在了才回落到系统下载夹。"""
        last = (self.cfg.get("last_dir") or "").strip()
        if last and os.path.isdir(last):
            return last
        return settings.default_dir()

    def _toggle_clip(self):
        on = bool(self.var_clip.get())
        settings.save(clipboard_watch=on)
        if on:
            self._log("已开启剪贴板监听：复制 GitHub 链接后会自动填入。", "dim")
            self._clip_last = ""          # 重新开时把当前剪贴板也认一遍
        else:
            self._log("已关闭剪贴板监听。", "dim")

    def _watch_clipboard(self):
        """每 0.9 秒看一次剪贴板，只在内容变化且确实像 GitHub 链接时才动手。

        比 AddClipboardFormatListener 那套简单得多，也不需要子类化；
        代价是空转一次 clipboard_get，实测开销可忽略。
        """
        try:
            if self.var_clip.get():
                text = ""
                try:
                    text = self.root.clipboard_get()
                except tk.TclError:
                    pass                  # 剪贴板被别的程序占着，下一轮再看
                if text and text != self._clip_last:
                    self._clip_last = text
                    url = _pick_github_url(text)
                    if url:
                        self._accept_external(url, "剪贴板")
        except Exception:
            pass
        finally:
            self.root.after(900, self._watch_clipboard)

    def _install_drop(self):
        try:
            self._drop = dnd.DropTarget(self.root, self._on_drop)
            if not self._drop.install():
                self._drop = None
        except Exception:
            self._drop = None

    def _on_drop(self, items):
        url = _pick_github_url(items[0]) if items else None
        if not url:
            self._log("拖进来的内容里没找到 GitHub 链接。", "warn")
            return
        self._accept_external(url, "拖拽")

    def _accept_external(self, url, source):
        """剪贴板/拖拽来的链接：只填进输入框，绝不自动开始下载。"""
        if self.running:
            self._log("%s收到链接，但正在下载，先忽略：%s" % (source, url[:80]), "warn")
            return
        if self.var_url.get().strip() == url:
            return
        self.var_url.set(url)
        self._log("✓ %s填入：%s" % (source, url[:100]), "accent")
        self.lbl_state.configure(text="%s已填入，按「开始下载」或回车" % source,
                                 foreground=ACCENT)

    def on_paste(self):
        try:
            text = self.root.clipboard_get().strip()
            if text:
                self.var_url.set(text)
        except tk.TclError:
            pass

    def on_browse(self):
        d = filedialog.askdirectory(initialdir=self.var_dir.get() or None,
                                    title="选择保存目录")
        if d:
            folder = os.path.normpath(d)
            self.var_dir.set(folder)
            self.cfg["last_dir"] = folder
            settings.save(last_dir=folder)

    def _resolve_target(self) -> str | None:
        """当前可操作的文件：优先上次下载的，其次目录里刚改动的那个。"""
        return self.last_path if self.last_path and os.path.exists(self.last_path) else None

    def on_open_file(self):
        """用系统默认程序打开刚下好的文件。"""
        path = self._resolve_target()
        if not path:
            messagebox.showwarning("还没有可打开的文件", "先下载一个文件吧。")
            return
        try:
            os.startfile(path)
        except OSError as exc:
            if messagebox.askyesno(
                    "打不开这个文件",
                    "这个类型可能没有关联的程序。\n\n%s\n\n要打开它所在的文件夹吗？"
                    % exc):
                self._reveal(path)
            return
        self._log("已用默认程序打开：%s" % path, "dim")

    def _reveal(self, path):
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except Exception as exc:
            messagebox.showerror("打不开", str(exc))

    def on_open_dir(self):
        folder = self.var_dir.get().strip() or os.getcwd()
        if not os.path.isdir(folder):
            messagebox.showwarning("提示", "目录还不存在：\n%s" % folder)
            return
        path = self._resolve_target()
        if path:
            self._reveal(path)
            return
        try:
            os.startfile(folder)
        except Exception as exc:
            messagebox.showerror("打不开", str(exc))

    def on_cancel(self):
        if self.running:
            self.cancel.set()
            self._log("正在取消…（已下载的分片会保留，下次自动续传）", "warn")
            self.btn_cancel.configure(state="disabled")

    def _on_close(self):
        if self.running and not messagebox.askyesno(
                "仍在下载", "下载还没结束，确定要退出吗？\n已下载的分片会保留，下次可续传。"):
            return
        # 关窗口时把当前目录与开关状态落盘，下次启动原样恢复
        settings.save(last_dir=self.var_dir.get().strip(),
                      clipboard_watch=bool(self.var_clip.get()))
        if self._drop:
            self._drop.uninstall()
        self.cancel.set()
        self.root.destroy()

    def _set_running(self, on: bool):
        self.running = on
        self.btn_go.configure(state="disabled" if on else "normal",
                              text="下载中…" if on else "开始下载")
        self.btn_cancel.configure(state="normal" if on else "disabled")
        self.btn_open.configure(state="normal")
        self.btn_file.configure(
            state="normal" if self.last_path and os.path.exists(self.last_path)
            else "disabled")

    def on_start(self):
        if self.running:
            return
        url = self.var_url.get().strip()
        if not url:
            messagebox.showwarning("提示", "请先粘贴 GitHub 下载地址。")
            return
        folder = self.var_dir.get().strip() or os.getcwd()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("目录不可用", str(exc))
            return
        # 手动敲进输入框的目录也要记住，不然下次又得重敲一遍
        folder = os.path.normpath(folder)
        if folder != self.var_dir.get().strip():
            self.var_dir.set(folder)
        self.cfg["last_dir"] = folder
        settings.save(last_dir=folder)

        # 映射高级选项
        choice = self.var_mirror.get()
        if choice == CHANNEL_CHOICES[0]:
            mirror_choice = "auto"
        elif choice == CHANNEL_CHOICES[1]:
            mirror_choice = "direct"
        else:
            mirror_choice = choice
        try:
            threads = int(self.var_threads.get())
        except ValueError:
            threads = 8

        opts = dict(
            mirror_choice=mirror_choice,
            proxy_mode="system" if self.var_proxy.get() else "auto",
            threads=threads,
            sha256=self.var_sha.get().strip() or None,
            insecure=self.var_insecure.get(),
            resume=self.var_resume.get(),
        )

        self.cancel = threading.Event()
        self.total = 0
        self.done_bytes = 0
        self.speed = 0.0
        self.channel = ""
        self.t_start = time.time()
        self.pb.configure(mode="determinate", value=0)
        self.lbl_pct.configure(text="")
        self.lbl_detail.configure(text="")
        self.lbl_state.configure(text="正在探测通道…", foreground=DIM)
        self._set_running(True)
        self._log("─" * 62, "dim")
        self._log("▶ 开始：%s" % url[:100], "accent")

        self.worker = threading.Thread(target=self._run_download,
                                       args=(url, folder, opts), daemon=True)
        self.worker.start()

    # ------------------------------------------------------------ worker

    def _run_download(self, url, folder, opts):
        try:
            core.download(url, folder, cancel=self.cancel,
                          on_event=self._emit, **opts)
        except core.Cancelled:
            self.q.put(("cancelled", {}))
        except Exception as exc:
            self.q.put(("error", {"message": str(exc)}))
        finally:
            self.q.put(("finish", {}))

    def _emit(self, kind, **kw):
        """只在 worker 线程里调用：绝不碰任何 Tk 控件。"""
        self.q.put(("event", {"kind": kind, **kw}))

    # ------------------------------------------------------------ 主线程轮询

    def _poll(self):
        try:
            while True:
                typ, data = self.q.get_nowait()
                if typ == "event":
                    self._handle_event(data)
                elif typ == "error":
                    self._on_error(data["message"])
                elif typ == "cancelled":
                    self.lbl_state.configure(text="已取消", foreground=WARN)
                    self._log("■ 已取消，分片保留。", "warn")
                elif typ == "finish":
                    self._set_running(False)
        except queue.Empty:
            pass

        if self.running:
            elapsed = time.time() - self.t_start
            tail = " · 用时 %.0fs" % elapsed
            if self.total and self.speed > 0:
                left = (self.total - self.done_bytes) / self.speed
                tail += " · 剩余约 %.0fs" % left
            self.lbl_detail.configure(
                text="%s / %s · %s%s" % (
                    fmt_size(self.done_bytes),
                    fmt_size(self.total) if self.total else "?",
                    fmt_speed(self.speed), tail))
        self.root.after(80, self._poll)

    def _handle_event(self, d):
        kind = d.get("kind")
        if kind == "log":
            self._log(d.get("text", ""))
        elif kind == "channel":
            self.channel = d.get("channel", "")
            self._log("✓ 选中通道：%s（%.2fs，%s）" % (
                self.channel, d.get("elapsed", 0),
                "支持分段" if d.get("supports_range") else "单连接"), "ok")
            self.lbl_state.configure(text="正在下载", foreground=ACCENT)
        elif kind == "meta":
            self.total = d.get("total", 0)
            self._log("文件：%s · %s · %d 段并发" % (
                d.get("filename"), fmt_size(self.total) if self.total else "大小未知",
                d.get("threads", 1)), "dim")
            if not self.total:
                self.pb.configure(mode="indeterminate")
                self.pb.start(60)
        elif kind == "progress":
            self.done_bytes = d.get("done", 0)
            self.speed = d.get("speed", 0.0)
            if self.total:
                pct = min(100.0, self.done_bytes * 100.0 / self.total)
                self.pb.configure(value=pct)
                self.lbl_pct.configure(text="%.1f%%" % pct)
        elif kind == "done":
            r = d.get("result")
            if self.total:
                self.pb.configure(value=100)
                self.lbl_pct.configure(text="100%")
            else:
                self.pb.stop()
                self.pb.configure(mode="determinate", value=100)
            self.last_path = r.path
            state = ("完成 · 已校验" if r.verified else
                     ("完成" if r.verified is False else "完成 · 未校验"))
            self.lbl_state.configure(text=state, foreground=OK)
            self._log("✓ 下载完成：%s" % r.path, "ok")
            self._log("  大小 %s · %d 段 · %.1fs · 通道 %s" % (
                fmt_size(r.size), r.threads, r.elapsed, r.channel), "ok")
            self.btn_file.configure(state="normal")
            show_done_dialog(self.root, r, self.on_open_file, self.on_open_dir)

    def _on_error(self, msg):
        if str(self.pb.cget("mode")) == "indeterminate":
            self.pb.stop()
            self.pb.configure(mode="determinate")
        self.lbl_state.configure(text="失败", foreground=ERR)
        self._log("✗ %s" % msg.replace("\n", "\n  "), "err")
        messagebox.showerror("下载失败", msg)

    def _log(self, text, tag=None):
        if tag is None:
            if "✓" in text or "校验通过" in text:
                tag = "ok"
            elif "⚠" in text or "未校验" in text:
                tag = "warn"
            elif "✗" in text or "失败" in text:
                tag = "err"
            elif text.startswith("  ·") or text.startswith("─") or "原始地址" in text:
                tag = "dim"
        self.txt.configure(state="normal")
        self.txt.insert("end", text + "\n", tag or ())
        self.txt.see("end")
        self.txt.configure(state="disabled")


def run():
    _init_dpi()
    root = tk.Tk()
    App(root)
    root.mainloop()