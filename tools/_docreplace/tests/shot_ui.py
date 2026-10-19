# -*- coding: utf-8 -*-
"""shot_ui.py —— Word 批量替换：端到端跑一遍 + 出界面配图（给穆总看形状用）

跑法（**必须用有 tkinter 的那个解释器**）：
    C:/Users/Mu/.workbuddy/binaries/python/envs/tk38/Scripts/python.exe \
        tools/_docreplace/tests/shot_ui.py

产物： 04_素材/配图-docreplace/01..05.png

三条从另外三个工具继承来的规矩：

1. **只截应用自己的窗口**（PrintWindow），绝不截屏幕区域。
   先 PrintWindow、画不出东西才退回 BitBlt，并且每张存完**数颜色**（少于 8 种判失败）——
   img2pdf 那边第一次跑就是靠这句才发现六张图全截成了 IDE 的界面：尺寸对、颜色几千种，
   每一步都报"成功"，是典型的假通过。
2. 样本目录用一个"像真实用户会有的"短路径。界面里那两行路径是要进配图的，
   出现 D:\\AI\\wkbuddy\\... 这种开发目录就穿帮了。**全是当场自造的假文档**，
   任何真实工作文档都不进这条路径。
3. 退出前收干净：窗口关掉、临时目录删掉，不在屏幕上留东西。
"""

import ctypes
import ctypes.wintypes as wt
import os
import shutil
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)                                     # .../tools/_docreplace
FUYE = os.path.abspath(os.path.join(HERE, *([os.pardir] * 4)))   # tests 往上 4 层

sys.path.insert(0, os.path.join(TOOL, "src"))
sys.path.insert(0, HERE)

import tkinter as tk           # noqa: E402

import core                    # noqa: E402
import fixtures_doc as F       # noqa: E402
import ui                      # noqa: E402
import win32ext                # noqa: E402
from test_batch import doc_with  # noqa: E402

# 样本放这儿：源/输出两行路径都会显示在界面里，所以要像真人会有的目录。
# 名字全是当场编的（某某银行是 fixtures 里的假单位名），不碰任何真实文档。
TESTDIR = r"D:\办公文件\2026年项目文档"
OUTDIR = os.path.join(FUYE, "04_素材", "配图-docreplace")
BORDER = 10           # GetWindowRect 含一圈看不见的 resize 边框，会透进背后的窗口

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE = 0x0001, 0x0002
SRCCOPY = 0x00CC0020


class BMI(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32),
    ]


class SilentBoxes(object):
    """配图期间不许弹任何模态窗：弹窗会把截图钉在一半的状态上。"""

    def __init__(self):
        self.calls = []

    def _rec(self, kind, title, message):
        self.calls.append((kind, title, str(message)))
        return True

    def showinfo(self, t, m, *a):
        return self._rec("info", t, m)

    def showwarning(self, t, m, *a):
        return self._rec("warning", t, m)

    def showerror(self, t, m, *a):
        return self._rec("error", t, m)

    def askyesno(self, t, m, *a):
        return self._rec("askyesno", t, m)


def _topmost(hwnd, on):
    user32.SetWindowPos(wt.HWND(hwnd), HWND_TOPMOST if on else HWND_NOTOPMOST,
                        0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)


def _chunk(tag, payload):
    return (struct.pack(">I", len(payload)) + tag + payload +
            struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))


def _grab(hwnd, via_print):
    r = wt.RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    w, h = r.right - r.left - BORDER * 2, r.bottom - r.top - BORDER * 2
    if w <= 0 or h <= 0:
        return 0, 0, b""
    full_w, full_h = r.right - r.left, r.bottom - r.top
    hdc = user32.GetDC(wt.HWND(hwnd)) if via_print else user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, full_w, full_h)
    old = gdi32.SelectObject(mem, bmp)
    if via_print:
        drew = user32.PrintWindow(wt.HWND(hwnd), mem, 2)    # 2 = RENDERFULLCONTENT
        x_off = y_off = BORDER
    else:
        gdi32.BitBlt(mem, 0, 0, full_w, full_h, hdc,
                     r.left + BORDER, r.top + BORDER, SRCCOPY)
        drew, x_off, y_off = 1, 0, 0
    bi = BMI()
    bi.biSize = ctypes.sizeof(BMI)
    bi.biWidth, bi.biHeight = full_w, -full_h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(full_w * full_h * 4)
    gdi32.GetDIBits(mem, bmp, 0, full_h, buf, ctypes.byref(bi), 0)
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(wt.HWND(hwnd) if via_print else None, hdc)
    if not drew:
        return 0, 0, b""
    data, stride = buf.raw, full_w * 4
    base = y_off * stride + x_off * 4
    raw = bytearray()
    for y in range(h):
        seg = data[base + y * stride: base + y * stride + w * 4]
        row = bytearray(w * 3)
        row[0::3] = seg[2::4]
        row[1::3] = seg[1::4]
        row[2::3] = seg[0::4]
        raw += b"\x00" + bytes(row)
    return w, h, bytes(raw)


def _color_kinds(raw, row_bytes):
    colors = set()
    step = max(1, row_bytes // 7) * 3
    for off in range(0, len(raw), step):
        colors.add(raw[off:off + 3])
        if len(colors) > 400:
            break
    return len(colors)


def _png(path, w, h, raw):
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        fh.write(_chunk(b"IDAT", zlib.compress(raw, 6)))
        fh.write(_chunk(b"IEND", b""))


def capture(hwnd, path):
    for via_print in (True, False):
        w, h, raw = _grab(hwnd, via_print)
        if not raw:
            continue
        n = _color_kinds(raw, w * 3)
        if n >= 8:
            _png(path, w, h, raw)
            print("  -> %s（%dx%d，取样 %d 种颜色，%s）" % (
                os.path.basename(path), w, h, n,
                "PrintWindow" if via_print else "BitBlt 兜底"))
            return True
        print("     %s 这条路没画出东西（只 %d 种颜色），换下一种" % (
            "PrintWindow" if via_print else "BitBlt", n))
    print("  截图失败：%s" % os.path.basename(path))
    return False


def make_samples():
    """四份假周报 + 一份 .doc（让"这版不支持"那一档在配图里有东西可看）。"""
    if os.path.isdir(TESTDIR):
        for f in os.listdir(TESTDIR):
            try:
                os.remove(os.path.join(TESTDIR, f))
            except OSError:
                pass
    else:
        os.makedirs(TESTDIR)
    names = ("项目周报_第7周.docx", "项目周报_第8周.docx",
             "验收说明_v1.docx", "外发材料清单.docx")
    for n in names:
        doc_with(os.path.join(TESTDIR, n), "内部编号 2026-临-0417")
    with open(os.path.join(TESTDIR, "扫描件（旧格式）.doc"), "wb") as f:
        f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    return names


def pump(app, root, seconds=40.0):
    t0 = time.time()
    while time.time() - t0 < seconds:
        idle(root)
        if app.worker is None and app.q.empty():
            return True
        time.sleep(0.02)
    return False


def idle(root, n=6):
    for _ in range(n):
        root.update_idletasks()
        root.update()
        time.sleep(0.02)


def main():
    win32ext.enable_dpi_awareness()          # 必须在创建任何窗口之前
    make_samples()
    os.makedirs(OUTDIR, exist_ok=True)
    print("%s v%s 界面截图" % (core.TOOL_CN, core.VERSION))
    print("样本目录 = %s" % TESTDIR)
    print("截图输出 = %s" % OUTDIR)

    real_box = ui.messagebox
    ui.messagebox = SilentBoxes()
    root = tk.Tk()
    root.configure(bg="#16161a")
    left, top, right, bottom = win32ext.monitor_work_area()
    w, h = win32ext.px(900), win32ext.px(660)
    root.geometry("%dx%d+%d+%d" % (w, h, left + (right - left - w) // 2, top + 40))

    shots = []
    app = ui.run(root)                 # 走真那条路：圆角、投影（藏控制台有 frozen 闸，不会关人终端）
    idle(root, 12)

    def shot(name, win=None):
        win = win or root
        hwnd = win32ext.get_hwnd(win)
        _topmost(hwnd, True)
        time.sleep(0.4)
        idle(root)
        shots.append((name, capture(hwnd, os.path.join(OUTDIR, name))))
        _topmost(win32ext.get_hwnd(win), False)
        idle(root)

    try:
        print("[1] 初始界面（什么都没填）")
        shot("01_初始界面.png")

        print("[2] 选源目录 + 三条规则（含一条抹掉）")
        app.vars["src"].set(TESTDIR)
        app.vars["out"].set(ui.suggested_out(TESTDIR))
        app._invalidate()
        for find, repl in ((F.TERM, "恒山银行股份有限公司"),
                           ("2026-临-0417", "2026-外-0001"),
                           ("内部编号", "")):
            app.vars["find"].set(find)
            app.vars["repl"].set(repl)
            app.add_rule()
        idle(root, 10)
        shot("02_选好目录与规则.png")

        print("[3] 空跑预览（表格出结果、开始替换才解锁）")
        app.do_preview()
        pump(app, root)
        idle(root, 10)
        shot("03_空跑预览结果.png")

        print("[4] 真做完成（善后三颗按钮解锁）")
        app.do_run()
        pump(app, root)
        idle(root, 10)
        shot("04_替换完成.png")

        print("[5] 关于窗")
        dlg = app.show_about()
        idle(root, 10)
        time.sleep(0.5)
        shot("05_关于窗.png", win=dlg)
        dlg.destroy()

        print("[6] 筛选：只看这版不支持的")
        app.vars["filter"].set("这版不支持")
        app._refresh_files()
        idle(root, 8)
        shot("06_筛出不支持的.png")

        print("[7] 撤销这次（产物删掉、原件不动）")
        app.vars["filter"].set("全部")
        app.do_undo()
        idle(root, 10)
        shot("07_撤销之后.png")
    finally:
        ui.messagebox = real_box
        try:
            root.destroy()
        except Exception:
            pass
        out = ui.suggested_out(TESTDIR)
        for d in (out, TESTDIR):
            shutil.rmtree(d, ignore_errors=True)

    good = [n for n, o in shots if o]
    print("\n截图成功 %d / %d：%s" % (len(good), len(shots), ", ".join(good)))
    if len(good) != len(shots):
        print("失败的：%s" % ", ".join(n for n, o in shots if not o))
        return 1
    print("输出目录：%s" % OUTDIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
