# -*- coding: utf-8 -*-
"""ui.py —— Word 批量替换的 Tk 界面（形状照 img2pdf 那套：深色实底 + 卡片 + 亮边）

为什么照 img2pdf 而不是自己另起一套：那套的样式常量、clam 主题配置、
Combobox 的 map 坑、DPI 缩放、署名行与关于窗都在真机上返工过（`_setup_style` 里
readonly Combobox 必须用 map 单独配那条就是被截图抓到的）。同一套形状还省掉一件事——
四个工具放在一起时，用户不需要重新学一遍界面。
标准窗口，不做无边框自定义标题栏：那套拖动在 Tk 里踩过崩溃的坑。

界面只干三件事：收目录、收规则、把 `batch.run` 叫起来。
**替换逻辑一律不在这一层**，所以内核能脱开 Tk 单独测（门禁里那 73 项一个 Tk 都不碰）。

一条刻意的顺序约束：**没预览过不给按「开始替换」**。
源目录、输出目录、规则表任何一处变了，预览就作废，按钮跟着变灰。
理由不是仪式感：这一版卖的就是"外发前抹干净"，静默漏改一次这工具就废了，
所以宁可多点一次按钮，也不让人拿 6600 份文档去赌规则写对没写对。
"""

import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk, filedialog, messagebox

import batch
import brand
import core
import icon
import win32ext

BG = "#16161a"
CARD = "#1e1e24"
CARD2 = "#25252d"
LINE = "#2e2e38"
FG = "#e8e8ee"
FG2 = "#9a9aa8"
ACCENT = "#5b8cff"
OK = "#3ecf8e"
WARN = "#f5a623"
BAD = "#ff5f56"

# 文件表格里 kind 的取值。筛选项直接由它来，少一处映射就少一处会写错的地方。
K_HIT, K_CONFLICT, K_SKIP, K_UNSUPPORTED = "hit", "conflict", "skip", "unsup"
FILTERS = [("全部", None), ("会改的", (K_HIT, K_CONFLICT)),
           ("有冲突或没自证", (K_CONFLICT,)),
           ("跳过的", (K_SKIP,)), ("这版不支持", (K_UNSUPPORTED,))]

# 规则表的默认说明。建界面时和体检回到正常时都要用它，所以只写一处：
# 两份文案手抄迟早漂成两个样。Tk 的 Label 不认 markdown，`**` 会原样印在
# 屏幕上（截图里就这么露过馅），这里一律写成大白话。
RULE_HINT = ("替换为留空 = 把这个词从正文里抹掉（外发前脱敏就这么用）；"
             "所有规则同时匹配，抢同一段的两条会一起报冲突、一个字都不落笔")

# 部件文件名 → 界面上说人话的那一列。报告里保留 word/header1.xml 那种原名
# （有人要拿它对账），但这一列是给办公的人扫一眼用的：`document.xml、
# header1.xml、footnotes.xml 等 5 个部件` 又长又读不动，还正好把「说明」
# 这列挤出窗口右边界 —— 截图里看到的就是它。
PART_CN = [("document", "正文"), ("header", "页眉"), ("footer", "页脚"),
           ("footnotes", "脚注"), ("endnotes", "尾注"),
           ("comments", "批注"), ("people", "批注作者"),
           ("core", "文档属性"), ("app", "文档属性")]


def part_label(path):
    """`word/header1.xml` → `页眉`；认不出的仍给原名，不猜。"""
    name = os.path.basename(path).lower()
    for key, cn in PART_CN:
        if name.startswith(key):
            return cn
    return name


def _font(size, weight="normal"):
    """Tk 负数字号 = 像素高。DPI aware 后必须乘缩放因子，否则字小得离谱。"""
    return ("Microsoft YaHei UI", -int(round(size * win32ext.DPI_SCALE)), weight)


def _px(v):
    return win32ext.px(v)


def rule_lines(rules):
    """规则表 → 规则文件的行（`=>` 那种写法，记事本里看得懂）。

    替换为空写成 `机密=>` —— 等号后面什么都不写就是"抹掉"，
    和 `core.parse_rule_text` 读回来的语义严格对齐，导出去再导回来不能变味。
    """
    return ["%s=>%s" % (r.find, r.replace) for r in rules]


def suggested_out(src):
    """输出目录的默认值：源目录旁边一个新目录，**绝不落在源目录里面**。

    名字固定带「_已替换」：一眼能看出哪份是产物，也顺手挡掉"输出=源"这种往原件上写的手滑
    （batch.check_roots 是最后一道，别指望用户先撞上它）。
    """
    src = os.path.abspath(src.rstrip("\\/")) if src else ""
    if not src or not os.path.isdir(src):
        return ""
    return src + "_已替换"


class App(object):
    def __init__(self, root):
        self.root = root
        self.rules = []              # [core.Rule]，顺序就是表里的顺序
        self.vars = {}
        self.q = queue.Queue()
        self.worker = None
        self.rows = []               # 预览/执行后的逐文件记录，见 _collect_rows
        self.last_manifest = None
        self.last_report = None
        self.last_out = None
        self.preview_key = None      # 作废判定用，见 _key()
        self.previewed_once = False  # 摘要行的三档措辞用，见 _invalidate()
        self._about = None

        self._setup_style()
        self._build()
        self._refresh_rules()
        self._invalidate()

    # ------------------------------------------------------------ 样式

    def _setup_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=BG, foreground=FG, font=_font(13))
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=CARD, relief="flat")
        st.configure("TLabel", background=BG, foreground=FG, font=_font(13))
        st.configure("Card.TLabel", background=CARD, foreground=FG)
        st.configure("Dim.TLabel", background=BG, foreground=FG2, font=_font(12))
        st.configure("Card.Dim.TLabel", background=CARD, foreground=FG2,
                     font=_font(12))
        st.configure("Head.TLabel", background=BG, foreground=FG,
                     font=_font(19, "bold"))
        st.configure("TEntry", fieldbackground=CARD2, foreground=FG,
                     insertcolor=FG, bordercolor=LINE, lightcolor=LINE,
                     darkcolor=LINE, padding=(6, 4))
        # 坑（从 img2pdf 抄来的原话）：readonly 的 Combobox 不吃上面的 configure，
        # 必须用 map 单独配，不然就是系统默认白底 + 白字。
        st.configure("TCombobox", fieldbackground=CARD2, foreground=FG,
                     background=CARD2, bordercolor=LINE, arrowcolor=FG)
        st.map("TCombobox",
               fieldbackground=[("readonly", CARD2), ("disabled", CARD)],
               foreground=[("readonly", FG), ("disabled", FG2)],
               selectbackground=[("readonly", CARD2)],
               selectforeground=[("readonly", FG)])
        st.configure("TButton", background=CARD2, foreground=FG,
                     bordercolor=LINE, font=_font(12), padding=(10, 6),
                     relief="flat")
        st.map("TButton", background=[("active", LINE), ("pressed", LINE)],
               foreground=[("disabled", FG2)])
        st.configure("Go.TButton", background=ACCENT, foreground="#ffffff",
                     bordercolor=ACCENT, font=_font(13, "bold"),
                     padding=(18, 8))
        st.map("Go.TButton", background=[("active", "#4a7bec"),
                                        ("disabled", LINE)])
        st.configure("Treeview", background=CARD, fieldbackground=CARD,
                     foreground=FG, bordercolor=LINE, font=_font(12),
                     rowheight=_px(26))
        st.configure("Treeview.Heading", background=CARD2, foreground=FG2,
                     font=_font(12), bordercolor=LINE, relief="flat")
        st.map("Treeview", background=[("selected", "#2c3a5e")],
               foreground=[("selected", FG)])
        st.configure("TProgressbar", background=ACCENT, troughcolor=CARD,
                     bordercolor=LINE, lightcolor=ACCENT, darkcolor=ACCENT)
        # 状态用颜色分档：一屏 6600 行时读字太慢，先扫颜色。
        st.configure("Treeview", rowheight=_px(26))
        self.tree_tags = {
            K_HIT: ("#7fd6a4", CARD), K_CONFLICT: (WARN, CARD),
            K_SKIP: (FG2, CARD), K_UNSUPPORTED: ("#c9a0ff", CARD)}

    # ------------------------------------------------------------ 布局

    def _build(self):
        r = self.root
        r.title(core.TOOL_CN)
        r.configure(bg=BG)
        r.geometry("%dx%d" % (_px(900), _px(660)))
        r.minsize(_px(720), _px(540))
        try:
            self._photo = tk.PhotoImage(data=icon.window_photo(32))
            r.iconphoto(True, self._photo)     # True = 往后的窗口（含关于窗）都用它
        except Exception:
            self._photo = None

        pad = _px(16)
        top = ttk.Frame(r, padding=(pad, _px(14), pad, 0))
        top.pack(fill="x")
        ttk.Label(top, text=core.TOOL_CN, style="Head.TLabel").pack(anchor="w")
        ttk.Label(top, text="本地改字，不联网 · 原件一个都不动，产物写到新目录，可撤销",
                  style="Dim.TLabel").pack(anchor="w", pady=(_px(2), 0))

        # 顺序要紧：底部先 side="bottom" 占位，再让文件表吃剩下的空间。
        # 反过来的话 expand=True 的表会把按钮挤出可视区，只能全屏才看得见。
        self._build_bottom(r, pad)
        self._build_rules(r, pad)
        self._build_files(r, pad)

        r.bind("<Control-o>", lambda _e: self.pick_src())
        r.bind("<Control-r>", lambda _e: self.do_preview())
        r.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_bottom(self, parent, pad):
        bar = ttk.Frame(parent, padding=(pad, _px(10), pad, _px(12)))
        bar.pack(side="bottom", fill="x")

        row = ttk.Frame(bar)
        row.pack(fill="x")
        ttk.Label(row, text="源文件夹", style="Dim.TLabel").pack(side="left")
        self.vars["src"] = tk.StringVar(value="")
        e = ttk.Entry(row, textvariable=self.vars["src"])
        e.pack(side="left", fill="x", expand=True, padx=(_px(8), _px(8)))
        e.bind("<KeyRelease>", lambda _e: self._invalidate())
        ttk.Button(row, text="选文件夹…", command=self.pick_src).pack(side="right")

        row2 = ttk.Frame(bar)
        row2.pack(fill="x", pady=(_px(6), 0))
        ttk.Label(row2, text="输出到", style="Dim.TLabel").pack(side="left")
        self.vars["out"] = tk.StringVar(value="")
        e2 = ttk.Entry(row2, textvariable=self.vars["out"])
        e2.pack(side="left", fill="x", expand=True, padx=(_px(8), _px(8)))
        e2.bind("<KeyRelease>", lambda _e: self._invalidate())
        ttk.Button(row2, text="选…", command=self.pick_out).pack(side="right")
        ttk.Label(row2, text="留空 = 源目录旁边建「<源目录名>_已替换」",
                  style="Dim.TLabel").pack(side="right", padx=(0, _px(10)))

        self.summary = ttk.Label(bar, text="先选源文件夹，再点「空跑预览」",
                                 style="Dim.TLabel")
        self.summary.pack(anchor="w", pady=(_px(8), 0))

        self.prog = ttk.Progressbar(bar, mode="determinate", length=_px(300))
        self.prog.pack(fill="x", pady=(_px(6), 0))
        self.prog.pack_forget()          # 只在干活时亮出来

        btns = ttk.Frame(bar)
        btns.pack(fill="x", pady=(_px(8), 0))
        self.open_btn = ttk.Button(btns, text="打开输出目录",
                                   command=self.open_folder, state="disabled")
        self.open_btn.pack(side="left")
        self.report_btn = ttk.Button(btns, text="保存报告…",
                                     command=self.save_report, state="disabled")
        self.report_btn.pack(side="left", padx=(_px(8), 0))
        self.undo_btn = ttk.Button(btns, text="撤销这次",
                                   command=self.do_undo, state="disabled")
        self.undo_btn.pack(side="left", padx=(_px(8), 0))
        self.go = ttk.Button(btns, text="开始替换", style="Go.TButton",
                             command=self.do_run)
        self.go.pack(side="right")
        self.preview_btn = ttk.Button(btns, text="空跑预览", command=self.do_preview)
        self.preview_btn.pack(side="right", padx=(0, _px(10)))

        # 常驻署名：右下角一小行，点一下开关于窗（品牌/版本/仓库/协议）。
        # 用 tk.Label 不用 ttk.Label —— ttk 那种在深色底上点起来不像能按的东西。
        self.credit = tk.Label(btns, text=brand.credit_line(core.TOOL_CN, core.VERSION),
                               bg=BG, fg=FG2, font=_font(11), cursor="hand2")
        self.credit.pack(side="right", padx=(0, _px(18)))
        self.credit.bind("<Button-1>", lambda _e: self.show_about())
        self.credit.bind("<Enter>", lambda _e: self.credit.configure(fg=ACCENT))
        self.credit.bind("<Leave>", lambda _e: self.credit.configure(fg=FG2))

    def _build_rules(self, parent, pad):
        box = ttk.Frame(parent, style="Card.TFrame",
                        padding=(_px(12), _px(10)))
        box.pack(side="bottom", fill="x", padx=pad, pady=(_px(12), 0))

        bar = ttk.Frame(box, style="Card.TFrame")
        bar.pack(fill="x")
        ttk.Label(bar, text="规则表", style="Card.TLabel").pack(side="left")
        ttk.Label(bar, text="查找", style="Card.Dim.TLabel").pack(
            side="left", padx=(_px(14), _px(4)))
        self.vars["find"] = tk.StringVar(value="")
        ef = ttk.Entry(bar, textvariable=self.vars["find"], width=22)
        ef.pack(side="left")
        ttk.Label(bar, text="替换为", style="Card.Dim.TLabel").pack(
            side="left", padx=(_px(8), _px(4)))
        self.vars["repl"] = tk.StringVar(value="")
        er = ttk.Entry(bar, textvariable=self.vars["repl"], width=22)
        er.pack(side="left")
        # 回车就加入：改一条规则要动三次鼠标，没人愿意连着改二十条
        ef.bind("<Return>", lambda _e: self.add_rule())
        er.bind("<Return>", lambda _e: self.add_rule())
        ttk.Button(bar, text="加入", command=self.add_rule).pack(
            side="left", padx=(_px(8), 0))
        ttk.Button(bar, text="导入 rules.txt", command=self.import_rules).pack(
            side="right")
        ttk.Button(bar, text="存成 rules.txt", command=self.export_rules).pack(
            side="right", padx=(0, _px(8)))
        ttk.Button(bar, text="删掉选中", command=self.remove_rule).pack(
            side="right", padx=(0, _px(8)))

        self.rule_hint = ttk.Label(box, text=RULE_HINT, style="Card.Dim.TLabel")
        self.rule_hint.pack(anchor="w", pady=(_px(6), _px(4)))

        tv = ttk.Treeview(box, columns=("n", "find", "repl"), show="headings",
                          height=5)
        tv.heading("n", text="#")
        tv.heading("find", text="查找")
        tv.heading("repl", text="替换为")
        tv.column("n", width=_px(40), anchor="center", stretch=False)
        tv.column("find", width=_px(300), anchor="w")
        tv.column("repl", width=_px(300), anchor="w")
        tv.pack(fill="x")
        tv.bind("<Delete>", lambda _e: self.remove_rule())
        self.rule_tree = tv

    def _build_files(self, parent, pad):
        box = ttk.Frame(parent, style="Card.TFrame",
                        padding=(_px(12), _px(10)))
        box.pack(fill="both", expand=True, padx=pad, pady=(_px(14), 0))

        bar = ttk.Frame(box, style="Card.TFrame")
        bar.pack(fill="x")
        # 挂在 bar 上，不是挂在 box 上：挂错了会按 side="left" 在卡片左边切出一条，
        # 下面的表格只能挤在剩下的宽度里，「命中」「说明」两列直接被推出窗口。
        self.file_label = ttk.Label(bar, text="还没有预览", style="Card.Dim.TLabel")
        self.file_label.pack(side="left")
        self.vars["filter"] = tk.StringVar(value=FILTERS[0][0])
        cb = ttk.Combobox(bar, textvariable=self.vars["filter"], state="readonly",
                          width=16, values=[name for name, _ in FILTERS])
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_files())

        tv = ttk.Treeview(box, columns=("file", "state", "hits", "note"),
                          show="headings", selectmode="extended")
        tv.heading("file", text="文件")
        tv.heading("state", text="状态")
        tv.heading("hits", text="命中")
        tv.heading("note", text="说明")
        # 四列的伸缩分配是这里唯一值得计较的地方：状态和命中是定宽的短语，
        # 让它们参与伸缩会把窗口多出来的宽度喂给"会改"两个字，把最后一列
        # 「说明」挤到窗口外头（截图里那份 .doc 的原因就是这么被切掉的）。
        # Tk 把多出来的宽度按各列请求宽度的比例分给参与伸缩的列，所以
        # 文件名请求宽度写小、说明写大：真实文件名短，长的是那句原因。
        tv.column("file", width=_px(180), anchor="w")
        tv.column("state", width=_px(84), anchor="center", stretch=False)
        tv.column("hits", width=_px(56), anchor="center", stretch=False)
        tv.column("note", width=_px(380), anchor="w")
        for kind, (fg, bg) in self.tree_tags.items():
            tv.tag_configure(kind, foreground=fg, background=bg)
        tv.pack(fill="both", expand=True, pady=(_px(8), 0))
        self.tree = tv

    # ------------------------------------------------------------ 规则表

    def add_rule(self):
        find = self.vars["find"].get()
        repl = self.vars["repl"].get()
        if not find.strip():
            messagebox.showwarning("查找内容是空的",
                                   "「查找」里得写上要替换的文字。\n"
                                   "想抹掉一个词，是把「替换为」留空，不是把「查找」留空。")
            return
        self.rules.append(core.Rule(find, repl))
        self.vars["find"].set("")
        self.vars["repl"].set("")
        self._refresh_rules()
        self._invalidate()
        self.rule_tree.focus_set()

    def remove_rule(self):
        idx = set()
        for iid in self.rule_tree.selection():
            try:
                idx.add(int(iid))
            except (TypeError, ValueError):
                pass
        if not idx:
            return
        self.rules = [r for i, r in enumerate(self.rules) if i not in idx]
        self._refresh_rules()
        self._invalidate()

    def import_rules(self):
        p = filedialog.askopenfilename(title="选规则文件",
                                       filetypes=[("规则表", "*.txt"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            # utf-8-sig：记事本另存带 BOM，按 utf-8 读会让第一条规则静默永不命中
            with open(p, encoding="utf-8-sig") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            messagebox.showerror("这份规则文件读不了", "%s\n\n%s" % (p, exc))
            return
        rules, bad = core.parse_rule_text(text)
        if bad:
            # 不"能读几条算几条"：漏写一个 => 的那行按老写法等于"把这个词全删了"，
            # 那正是最不该静默发生的事。整份不导入，把坏行原样指出来。
            messagebox.showwarning(
                "这份规则表没有导入",
                "有 %d 行既没有 TAB 也没有 =>，不敢猜你是想删词还是漏写了符号：\n\n%s"
                % (len(bad), "\n".join("· %s" % x for x in bad[:8])))
            return
        if not rules:
            messagebox.showinfo("这份规则表是空的", "一行规则都没有：%s" % p)
            return
        self.rules = rules
        self._refresh_rules()
        self._invalidate()
        self._set_summary("导入了 %d 条规则（%s）—— 先空跑预览"
                          % (len(rules), os.path.basename(p)), ACCENT)

    def export_rules(self):
        if not self.rules:
            messagebox.showinfo("规则表是空的", "先加几条规则，再存成文件。")
            return
        p = filedialog.asksaveasfilename(title="规则表存到哪",
                                         defaultextension=".txt",
                                         initialfile="rules.txt",
                                         filetypes=[("规则表", "*.txt")])
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("# 每行「查找=>替换」；替换为空 = 抹掉这个词；# 开头是注释\n")
                f.write("\n".join(rule_lines(self.rules)) + "\n")
        except OSError as exc:
            messagebox.showerror("存不下去", str(exc))
            return
        self._set_summary("规则已存成 %s" % os.path.basename(p), OK)

    def collect_rules(self):
        """当前规则表 → [core.Rule]；不合法就抛 ValueError（人话）。"""
        if not self.rules:
            raise ValueError("规则表是空的 —— 加一条，或点「导入 rules.txt」")
        for i, r in enumerate(self.rules, 1):
            if not r.find:
                raise ValueError("第 %d 条规则的「查找」是空的" % i)
        return list(self.rules)

    def _refresh_rules(self):
        tv = self.rule_tree
        tv.delete(*tv.get_children())
        for i, r in enumerate(self.rules):
            tv.insert("", "end", iid=str(i),
                      values=(i + 1, r.find, r.replace if r.replace else "（抹掉）"))
        warn = core.analyze_rules(self.rules)
        if warn:
            self.rule_hint.configure(
                text="规则体检：%s%s" % (warn[0],
                                        "" if len(warn) == 1 else "（另有 %d 条同类）"
                                        % (len(warn) - 1)),
                foreground=WARN)
        else:
            self.rule_hint.configure(text=RULE_HINT, foreground=FG2)

    # ------------------------------------------------------------ 目录

    def pick_src(self):
        d = filedialog.askdirectory(title="选要改的那批 Word 文档在哪")
        if not d:
            return
        self.vars["src"].set(os.path.abspath(d))
        if not self.vars["out"].get().strip():
            self.vars["out"].set(suggested_out(d))
        self._invalidate()

    def pick_out(self):
        d = filedialog.askdirectory(title="选产物存到哪（不能是源目录里面）")
        if d:
            self.vars["out"].set(os.path.abspath(d))
            self._invalidate()

    def out_dir(self):
        return (self.vars["out"].get().strip() or suggested_out(self.vars["src"].get()))

    def _paths(self):
        """把两个框读成 (源, 输出)；不对就抛 ValueError。"""
        src = self.vars["src"].get().strip()
        if not src:
            raise ValueError("还没选源文件夹")
        if not os.path.isdir(src):
            raise ValueError("源文件夹不存在：%s" % src)
        out = self.out_dir()
        if not out:
            raise ValueError("输出目录是空的，点「选…」定一个")
        err = batch.check_roots(src, out)
        if err:
            raise ValueError(err)
        return src, out

    # ------------------------------------------------------------ 预览作废

    def _key(self):
        return (self.vars["src"].get().strip(), self.out_dir(),
                tuple((r.find, r.replace) for r in self.rules))

    def _invalidate(self):
        """目录或规则一动，之前那份预览就不算数了。

        为什么值得为这个多写几行：预览过的规则和现在这份规则不是同一份，
        是这一类工具最典型的翻车方式（"我明明预览过啊"）。按钮变灰比事后解释强。

        摘要行分三档说话，因为 `__init__` 也会叫到这里：刚打开就写"改过了"是瞎说
        （用户一个手指头都没碰），那种文案会让人怀疑程序是不是理解错了自己。
        """
        if self._key() != self.preview_key:
            self.preview_key = None
        ready = self.preview_key is not None
        try:
            self.go.configure(state="normal" if ready else "disabled")
        except Exception:
            pass
        if ready or self.worker is not None:
            return
        if self._key() == ("", "", ()):
            hint = "先选源文件夹，再点「空跑预览」"
        elif not self.previewed_once:
            hint = "填好了就点「空跑预览」，看清楚要改哪些地方再动手"
        else:
            hint = "改过了 —— 先点「空跑预览」，看清楚了再动手"
        self._set_summary(hint, FG2)

    # ------------------------------------------------------------ 干活

    def do_preview(self):
        self._start(True)

    def do_run(self):
        self._start(False)

    def _start(self, dry):
        if self.worker is not None:
            return
        try:
            src, out = self._paths()
            rules = self.collect_rules()
        except ValueError as exc:
            messagebox.showwarning("还不能开工", str(exc))
            return
        if not dry and self.preview_key != self._key():
            # 按钮本来是灰的；键盘/脚本绕过来也必须拦（这条承诺不能只长在灰态上）
            messagebox.showwarning("还没预览这一份",
                                   "目录或规则改过了。先点「空跑预览」，"
                                   "看清楚要改哪些地方再动手。")
            return
        self.rows = []
        self.vars["out"].set(out)
        self.last_out = None if dry else out
        self.preview_btn.configure(state="disabled")
        self.go.configure(state="disabled")
        self.open_btn.configure(state="disabled")
        self.report_btn.configure(state="disabled")
        self.undo_btn.configure(state="disabled")
        self.prog.pack(after=self.summary)
        self.prog.configure(maximum=1, value=0)
        self._set_summary("正在空跑扫描…" if dry else "正在替换…", ACCENT)
        self.root.update_idletasks()
        self.worker = threading.Thread(target=self._work,
                                       args=(src, out, rules, dry), daemon=True)
        self.worker.start()
        self.root.after(80, self._poll)

    def _work(self, src, out, rules, dry):
        """工作线程里只做非 UI 的事，结果一律丢回队列（Tk 不许跨线程摸控件）。

        **队列协议：往里丢的永远是 `(kind, payload)` 两元组**，多值塞进 payload 那个元组里。
        这条看起来是洁癖，其实不是：`_poll` 是按两元组解包的，一旦某个地方丢了三元组，
        `_poll` 当场 ValueError —— 而它是在 `after` 回调里炸的，异常只会打到（已藏掉的）控制台，
        回调链跟着断，界面从此停在"正在扫描…"上**什么都不写、也不报错**。
        界面冒烟第一次跑就撞上了这个，所以把规矩写在投递那一方。

        进度按 25 份一跳：6600 份文档逐份回投会把队列和界面一起淹了，
        而人眼看得清的就是一跳一跳的数。
        """
        state = {"n": 0}

        def progress(done, total, rel):
            state["n"] += 1
            if done == total or state["n"] % 25 == 0:
                self.q.put(("tick", (done, total)))

        try:
            s = batch.run(src, out, rules, dry_run=dry, progress=progress)
        except Exception as exc:               # 兜底：任何异常都不能把线程悄悄弄死
            self.q.put(("error", "%s：%s" % (type(exc).__name__, exc)))
        else:
            self.q.put(("done", s))

    def _poll(self):
        try:
            kind, payload = self.q.get_nowait()
        except queue.Empty:
            self.root.after(80, self._poll)
            return
        if kind == "tick":
            done, total = payload
            self.prog.configure(maximum=max(total, 1), value=done)
            self._set_summary("已扫 %d / %d ……" % (done, total), ACCENT)
            self.root.after(80, self._poll)
            return
        self.worker = None
        self.prog.pack_forget()
        self.preview_btn.configure(state="normal")
        if kind == "error":
            self._set_summary("没做成：%s" % payload, BAD)
            messagebox.showerror("出错了", str(payload))
            self.go.configure(state="disabled")
            return
        s = payload
        if s["status"] == "rejected":
            self._set_summary("不能开工：%s" % s["reason"], BAD)
            messagebox.showwarning("不能开工", s["reason"])
            self.go.configure(state="disabled")
            return
        self.rows = _collect_rows(s)
        self._refresh_files()
        dry = s["dry_run"]
        hits = sum(x["hits"] for x in s["replaced"])
        text = ("空跑预览：%d 个文件里 %d 份会改，共 %d 处；无命中 %d，跳过 %d，"
                "这版不支持 %d" % (s["scanned"], len(s["replaced"]), hits,
                                  s["no_hit"], len(s["skipped"]),
                                  len(s["unsupported"]))) if dry else \
               ("做完了：%d 个文件里 %d 份已改，共 %d 处；无命中 %d，跳过 %d，"
                "这版不支持 %d" % (s["scanned"], len(s["replaced"]), hits,
                                  s["no_hit"], len(s["skipped"]),
                                  len(s["unsupported"])))
        bad = s["conflicts"] or any(not x["skeleton_ok"] for x in s["replaced"])
        if s["conflicts"]:
            text += "；规则冲突 %d 处（那些地方一个字都没改）" % s["conflicts"]
        self._set_summary(text, WARN if (bad or s["unsupported"]) else (OK if not dry else ACCENT))
        if not dry:
            self.last_manifest = s["manifest_path"]
            self.last_report = s["report"]
            self.open_btn.configure(state="normal")
            self.report_btn.configure(state="normal" if s["report"] else "disabled")
            self.undo_btn.configure(state="normal" if s["manifest_path"] else "disabled")
            if not s["replaced"]:
                messagebox.showinfo("一份都没改",
                                    "扫了 %d 个文件，没有一处命中 —— 原件一个都没动，"
                                    "产物目录里也不会有东西。\n\n"
                                    "多半是规则里的词和文档里的写法不一致（全角半角、"
                                    "中间有没有空格），改一下规则再空跑一次。" % s["scanned"])
        else:
            self.preview_key = self._key()
            self.previewed_once = True
            self.go.configure(state="normal")
            self.last_report = s["report"]
            self.report_btn.configure(state="normal")
            if s["unsupported"]:
                messagebox.showwarning(
                    "这批里有 %d 份这版不做" % len(s["unsupported"]),
                    "本版只做 `.docx`（形状 A 的边界，不是失败）。\n"
                    "下面这些是 `.doc/.wps/.rtf` 那类 OLE 二进制，纯标准库读不了，"
                    "报告里逐份列出了：\n\n%s"
                    % "\n".join("· %s" % x["file"] for x in s["unsupported"][:8]))
        if bad:
            self._warn_rules(s)

    def _warn_rules(self, s):
        warn = s["warnings"]
        if warn:
            messagebox.showwarning(
                "规则表体检有话说",
                "\n\n".join(warn[:5]) + ("" if len(warn) <= 5 else "\n…共 %d 条" % len(warn)))

    def _set_summary(self, text, color):
        self.summary.configure(text=text, foreground=color)

    # ------------------------------------------------------------ 文件表

    def _refresh_files(self):
        tv = self.tree
        tv.delete(*tv.get_children())
        want = dict(FILTERS).get(self.vars["filter"].get())
        shown = 0
        for row in self.rows:
            if want and row["kind"] not in want:
                continue
            shown += 1
            tv.insert("", "end", values=(row["file"], row["state"],
                                         row["hits"], row["note"]),
                      tags=(row["kind"],))
        self.file_label.configure(
            text="逐文件：%d 行（当前筛选显示 %d 行）· 报告里只有路径和计数，"
                 "没有正文" % (len(self.rows), shown))

    # ------------------------------------------------------------ 善后

    def save_report(self):
        if not self.last_report:
            return
        p = filedialog.asksaveasfilename(title="报告存到哪", defaultextension=".md",
                                        initialfile="docreplace_报告.md",
                                        filetypes=[("Markdown", "*.md")])
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.last_report)
        except OSError as exc:
            messagebox.showerror("存不下去", str(exc))
            return
        self._set_summary("报告已存：%s" % p, OK)

    def open_folder(self):
        if not self.last_out or not os.path.isdir(self.last_out):
            return
        try:
            os.startfile(self.last_out)     # noqa: 只在 Windows 上跑
        except Exception as exc:
            messagebox.showwarning("打不开文件夹", str(exc))

    def do_undo(self):
        if not self.last_manifest or not os.path.isfile(self.last_manifest):
            messagebox.showinfo("没有可撤销的记录",
                                "这份 manifest 不在了：%s" % (self.last_manifest or "（空）"))
            return
        if not messagebox.askyesno(
                "撤销这次",
                "会按 manifest 删掉这次生成的产物（只删字节仍和当初一致的那些）。\n\n"
                "你的源文档一个都不会被动。\n\n确定撤销？"):
            return
        try:
            u = batch.undo(self.last_manifest)
        except (OSError, ValueError) as exc:
            messagebox.showerror("撤销没做成", str(exc))
            return
        self.undo_btn.configure(state="disabled")
        self.rows = []
        self._refresh_files()
        text = "撤销完成：删掉 %d 份产物" % len(u["deleted"])
        if u["kept"]:
            text += "，%d 份没敢删" % len(u["kept"])
            messagebox.showwarning(
                "撤销：有东西没删",
                "这 %d 份产物现在的字节和当初记的不一样（也许你自己改过），"
                "所以没删：\n\n%s" % (len(u["kept"]),
                                     "\n".join("· %s —— %s" % (x["file"], x["why"])
                                               for x in u["kept"][:8])))
        else:
            messagebox.showinfo("撤销完成", text)
        self._set_summary(text, OK)
        self.file_label.configure(text="撤销过了，列表已清空")

    def show_about(self):
        """关于窗只开一扇：反复点署名不该在屏幕上叠出一排一模一样的窗。"""
        win = getattr(self, "_about", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.lift()
                    return win
            except Exception:
                pass
            self._about = None
        self._about = AboutDialog(self.root, core.TOOL_CN, core.VERSION, core.SUMMARY)
        return self._about

    def on_close(self):
        if self.worker is not None:
            if not messagebox.askyesno(
                    "正在干活", "现在退出，替换可能只做到一半（已做的部分照常可撤销）。确定？"):
                return
        self.root.destroy()


def _collect_rows(s):
    """summary → 界面表格的行。

    无命中的文件不进表：那类文件动辄几千份，列出来只会把"哪些要改"挤到看不见，
    计数在摘要行里已经给了。
    """
    rows = []
    dry = s["dry_run"]
    verb = "会改" if dry else "改了"
    for x in s["replaced"]:
        kind = K_HIT
        where = []
        for p in x["parts"]:
            name = part_label(p)
            if name not in where:
                where.append(name)
        note = "、".join(where[:3])
        if len(where) > 3:
            note += " 等 %d 处" % len(where)
        if x["conflicts"] or not x["skeleton_ok"]:
            kind = K_CONFLICT
            bits = []
            if x["conflicts"]:
                bits.append("%d 处冲突没落笔" % x["conflicts"])
            if not x["skeleton_ok"]:
                bits.append("骨架自证没过")
            note += "；" + "、".join(bits)
        rows.append({"kind": kind, "file": x["file"], "state": verb,
                     "hits": x["hits"], "note": note})
    for x in s["skipped"]:
        rows.append({"kind": K_SKIP, "file": x["file"], "state": "跳过",
                     "hits": 0, "note": x["reason"]})
    for x in s["unsupported"]:
        rows.append({"kind": K_UNSUPPORTED, "file": x["file"], "state": "不支持",
                     "hits": 0, "note": x["reason"]})
    rows.sort(key=lambda r: (r["kind"] != K_CONFLICT, r["kind"] != K_HIT, r["file"]))
    return rows


class AboutDialog(tk.Toplevel):
    """
    关于小窗：品牌署名 + 版本 + 仓库 + 协议。

    信息行和另外三个工具完全一样（brand.about_rows 是唯一来源），
    外壳也照 img2pdf：标准窗口 + ttk，深色卡片。
    """

    WIDTH = 520

    def __init__(self, parent, tool_name, version, summary):
        tk.Toplevel.__init__(self, parent)
        self.title("关于 · %s" % brand.WORKSHOP)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        try:
            win32ext.set_round_corner(win32ext.get_hwnd(self))
        except Exception:
            pass

        head = ttk.Frame(self, padding=(_px(20), _px(16), _px(20), 0))
        head.pack(fill="x")
        ttk.Label(head, text=brand.WORKSHOP, style="Head.TLabel").pack(anchor="w")
        ttk.Label(head, text="office-toolkit · 内网办公小工具集",
                  style="Dim.TLabel").pack(anchor="w", pady=(_px(3), 0))

        card = ttk.Frame(self, style="Card.TFrame", padding=(_px(14), _px(12)))
        card.pack(fill="both", expand=True, padx=_px(20), pady=(_px(14), 0))
        wrap = _px(self.WIDTH - 210)      # 值那一列的排版宽度（超了就换行）
        self.url = brand.REPO_URL
        for i, (label, value, target) in enumerate(
                brand.about_rows(tool_name, version, summary)):
            tk.Label(card, text=label, bg=CARD, fg=FG2, font=_font(11),
                     anchor="w").grid(row=i, column=0, sticky="nw",
                                      pady=_px(4))
            widget = tk.Label(card, text=value, bg=CARD,
                              fg=ACCENT if target else FG, font=_font(12),
                              anchor="w", justify="left", wraplength=wrap)
            if target:
                # 显示的那行不带协议头，点它/复制它拿到的都是完整地址
                self.url = target
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e: self.open_repo())
            widget.grid(row=i, column=1, sticky="w", padx=(_px(14), 0),
                        pady=_px(4))
        card.columnconfigure(1, weight=1)

        bar = ttk.Frame(self, padding=(_px(20), _px(10), _px(20), _px(18)))
        bar.pack(fill="x")
        self.hint = tk.Label(bar, text="", bg=BG, fg=FG2, font=_font(11))
        self.hint.pack(side="left")
        ttk.Button(bar, text="打开仓库", style="Go.TButton",
                   command=self.open_repo).pack(side="right")
        ttk.Button(bar, text="复制仓库地址", command=self.copy_repo).pack(
            side="right", padx=(0, _px(10)))

        self.bind("<Escape>", lambda _e: self.destroy())
        # grab 要等窗口真的映射上来才设：自检脚本里父窗口是 withdraw 的，
        # 那时候直接 grab_set 会咬一口 TclError。
        self.after(80, self._apply_grab)
        self.after(60, self._center_over, parent)

    def _apply_grab(self):
        try:
            if self.winfo_viewable():
                self.grab_set()
        except Exception:
            pass

    def _center_over(self, parent):
        """压在父窗口正中，再钳一次防止落到屏幕外（窗口找不回来很难受）。"""
        try:
            self.update_idletasks()
            w, h = self.winfo_width(), self.winfo_height()
            x = parent.winfo_x() + (parent.winfo_width() - w) // 2
            y = parent.winfo_y() + (parent.winfo_height() - h) // 2
            x, y = win32ext.clamp_into_view(x, y, w, h)
            self.geometry("+%d+%d" % (x, y))
        except Exception:
            pass

    def copy_repo(self):
        """复制的是完整地址（带 https://），界面上那行只是省了协议头。"""
        try:
            self.clipboard_clear()
            self.clipboard_append(self.url)
            self.hint.configure(text="地址已复制")
        except Exception:
            self.hint.configure(text="复制失败，请手动选中")

    def open_repo(self):
        """只有用户明确点这颗按钮/这行地址才叫浏览器，程序自身不联网。"""
        try:
            webbrowser.open(self.url)
        except Exception:
            self.copy_repo()


def run(root):
    """由 main.py 调用：装界面 + 做窗口美化。

    黑窗口**只在打包后的 exe 里**才藏：产物是 `--console` 打的（命令行输出和退出码是正经用法），
    双击图标的人不该对着一整块黑色。带参数走 CLI 时根本不会叫到这个函数。

    ⚠️ 那个 `sys.frozen` 判断不是小事：从终端里跑 `python src/main.py` 时
    `GetConsoleWindow()` 返回的是**用户自己那个终端窗口**（Python 和 shell 共用一块控制台），
    无条件 SW_HIDE 就等于替人家把终端关了 —— 界面冒烟和截图脚本都从终端跑，
    一跑就把跑它的那个窗口藏了，症状是"程序还在、屏幕没了"。
    """
    app = App(root)

    def decorate():
        try:
            if getattr(sys, "frozen", False):
                win32ext.hide_console()
            hwnd = win32ext.get_hwnd(root)
            win32ext.set_round_corner(hwnd)
            win32ext.set_window_shadow(hwnd)
        except Exception:
            pass

    root.after(120, decorate)
    return app
