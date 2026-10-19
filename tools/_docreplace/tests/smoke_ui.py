# -*- coding: utf-8 -*-
"""smoke_ui.py —— Word 批量替换的界面冒烟（**故意不叫 test_ 开头**）

跑法（要 tkinter，所以用 tk38 那个解释器）：
    C:/Users/Mu/.workbuddy/binaries/python/envs/tk38/Scripts/python.exe \
        tools/_docreplace/tests/smoke_ui.py

为什么不叫 test_*.py：`run_checks.py` 按 `tests/test_*.py` 收用例，而 tkinter 记在
OPTIONAL_MODULES 里 —— 界面用例被门禁收走，就会变成"某台机器没 Tk → 整个门禁红"，
而缺 Tk 本该只是"环境不完整"。这一份要的是**装了 Tk 的机器上必须全绿**。

它验四件事：
  1. 控件接线：目录框、规则表、按钮灰态、摘要行说的是不是同一件事
  2. **那条顺序承诺**：没预览过不给真做；目录或规则一改，预览作废、按钮变灰
  3. 一次真替换从头走到尾：空跑 → 真做 → 产物/原件/manifest → 撤销
  4. 署名行和关于窗还在（四个工具长同一张脸，这里也是验收点）

不弹一个窗：messagebox 全程换成记录器，filedialog 换成假路径。
点的是真按钮（调的是 App 上真方法），不模拟鼠标 —— Tk 控件没有子窗口句柄，
event_generate 在那种"点了会毁掉自己"的按钮上会直接把解释器带走（水提醒踩过）。

不调 `ui.run()`：它会藏控制台、做圆角投影，那是给双击的人的；
自检脚本里控制台就是结果本身，藏掉等于把输出判了死刑。
"""

import hashlib
import os
import shutil
import sys
import tempfile
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import batch            # noqa: E402
import brand            # noqa: E402
import core             # noqa: E402
import fixtures_doc as F   # noqa: E402
import ui               # noqa: E402
import win32ext         # noqa: E402
from test_batch import SENTINEL, doc_with   # noqa: E402

TERM, NEW = F.TERM, F.NEW
ok, bad = [], []


def check(name, cond, extra=""):
    (ok if cond else bad).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ("  " + str(extra) if extra else ""))


class Recorder(object):
    """接住所有 messagebox：脚本里一弹窗就卡死，一弹窗不接就误报成"没弹警告"。"""

    def __init__(self):
        self.calls = []

    def _rec(self, kind, title, message):
        self.calls.append((kind, title, str(message)))
        return True

    def showinfo(self, title, message, *a):
        return self._rec("info", title, message)

    def showwarning(self, title, message, *a):
        return self._rec("warning", title, message)

    def showerror(self, title, message, *a):
        return self._rec("error", title, message)

    def askyesno(self, title, message, *a):
        self._rec("askyesno", title, message)
        return True

    def of(self, kind):
        return [c for c in self.calls if c[0] == kind]

    @property
    def titles(self):
        return [c[1] for c in self.calls]


class FakeDialogs(object):
    """假的选择框：让 pick_src / import_rules / save_report 走**真代码**，
    只把"用户选了啥"这一步替他说出来。"""

    def __init__(self):
        self.directory = ""
        self.open_path = ""
        self.save_path = ""

    def askdirectory(self, **kw):
        return self.directory

    def askopenfilename(self, **kw):
        return self.open_path

    def asksaveasfilename(self, **kw):
        return self.save_path


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 16), b""):
            h.update(c)
    return h.hexdigest()


def pump(root, seconds=40.0):
    """等后台线程 + _poll 把结果送回主线程。"""
    t0 = time.time()
    while time.time() - t0 < seconds:
        root.update()
        if app.worker is None and app.q.empty():
            root.update()
            return True
        time.sleep(0.02)
    return False


def rows():
    tv = app.tree
    return [tv.item(iid, "values") for iid in tv.get_children()]


def rule_rows():
    tv = app.rule_tree
    return [tv.item(iid, "values") for iid in tv.get_children()]


def state(widget):
    return str(widget.cget("state"))


def labels(widget):
    from tkinter import ttk
    out = []
    try:
        kids = widget.winfo_children()
    except Exception:
        return out
    for c in kids:
        if isinstance(c, (tk.Label, ttk.Label)):
            out.append(c)
        out.extend(labels(c))
    return out


def markdown_leaks(widget):
    """屏幕上原样印出来的 markdown 记号。

    截图里抓到过一次：文案是从 README 抄来的，`**同时**` 那颗星号 Tk 不认，
    就这么当字画在界面上。测试跑的是 cget("text")，不看像素 —— 这类毛病
    只有拿字符串本身去照一遍才会露头。
    """
    return [t for t in (str(c.cget("text")) for c in labels(widget)) if "**" in t]


def make_samples(tmp):
    src = os.path.join(tmp, "文档")
    os.makedirs(os.path.join(src, "科室二"))
    doc_with(os.path.join(src, "一季度报告.docx"), SENTINEL)
    doc_with(os.path.join(src, "科室二", "二季度报告.docx"), SENTINEL)
    with open(os.path.join(src, "扫描件.doc"), "wb") as f:   # OLE 头：必须列成不支持
        f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    with open(os.path.join(src, "~$一季度报告.docx"), "wb") as f:  # Word 锁文件：不该碰
        f.write(b"lock")
    return src


def main():
    global app
    win32ext.enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()                       # 自检不该在屏幕上闪一块窗（截图另有 shot_ui.py）

    rec = Recorder()
    fd = FakeDialogs()
    real_box, real_fd = ui.messagebox, ui.filedialog
    ui.messagebox, ui.filedialog = rec, fd
    tmp = tempfile.mkdtemp(prefix="docreplace_ui_")
    try:
        app = ui.App(root)

        print("1) 窗口建起来了吗")
        check("窗口建起来了", root.winfo_exists())
        check("标题是「%s」" % core.TOOL_CN, root.title() == core.TOOL_CN, root.title())
        check("窗口图标换成了自己的（不是 Tk 羽毛）", app._photo is not None)
        byline = app.credit.cget("text")
        check("底部有常驻署名", brand.WORKSHOP in byline, byline)
        check("署名带工具名和版本号",
              core.TOOL_CN in byline and core.VERSION in byline, byline)
        check("摘要行第一句教人怎么开始", "先选源文件夹" in app.summary.cget("text"),
              app.summary.cget("text"))
        check("没预览过 —— 「开始替换」是灰的", state(app.go) == "disabled",
              state(app.go))
        check("还没干活时三颗善后钮都灰着",
              state(app.open_btn) == state(app.report_btn) == state(app.undo_btn) == "disabled")
        check("规则表开局 0 行", rule_rows() == [], rule_rows())
        check("文件区说「还没有预览」", "还没有预览" in app.file_label.cget("text"),
              app.file_label.cget("text"))
        check("进度条平时收着（干活才亮）", app.prog.winfo_manager() == "",
              app.prog.winfo_manager())

        # 下面两条是 10-19 那轮截图翻出来的：测试全绿、图一看就穿。
        # 屏幕上的东西终究要有人替穆总拿眼睛照一遍，光数格子不算。
        check("逐文件那行说明和筛选下拉同一排，没跟表格抢卡片左边（抢了会把「命中」「说明」两列挤出窗口）",
              app.file_label.winfo_parent() != app.tree.winfo_parent()
              and root.nametowidget(app.file_label.winfo_parent()).winfo_parent()
              == app.tree.winfo_parent(),
              (app.file_label.winfo_parent(), app.tree.winfo_parent()))
        leak = [t for t in (str(c.cget("text")) for c in labels(app)) if "**" in t]
        check("界面上没有原样印出来的 markdown 星号（Tk 的 Label 不认，星号就当字画了）",
              leak == [], leak[:1])

        print("2) 目录框与那道「不许往原件上写」")
        src = make_samples(tmp)
        fd.directory = src
        app.pick_src()
        out = app.vars["out"].get()
        check("选完源目录，输出框自己填上了建议值", out.endswith("_已替换"), out)
        check("建议的输出目录不在源目录里面（否则下一轮自我叠加）",
              not batch._inside(out, os.path.abspath(src)), out)
        check("填完目录后按钮仍是灰的（必须先预览）", state(app.go) == "disabled")
        check("摘要跟着变成「改过了 —— 先点空跑预览」",
              "空跑预览" in app.summary.cget("text"), app.summary.cget("text"))
        app.vars["out"].set(src)
        try:
            app._paths()
            check("输出=源 要被拦下来", False, "没抛异常")
        except ValueError as exc:
            check("输出=源 要被拦下来", "同一个" in str(exc), str(exc))
        app.vars["out"].set(os.path.join(src, "里面"))
        try:
            app._paths()
            check("输出在源里面 也要被拦下来", False, "没抛异常")
        except ValueError as exc:
            check("输出在源里面 也要被拦下来", "源目录里面" in str(exc), str(exc))
        app.vars["out"].set(out)
        app.vars["src"].set(os.path.join(tmp, "根本没有这个目录"))
        try:
            app._paths()
            check("源目录不存在就说「不存在」", False, "没抛异常")
        except ValueError as exc:
            check("源目录不存在就说「不存在」", "不存在" in str(exc), str(exc))
        app.vars["src"].set(src)
        app._invalidate()

        print("3) 规则表")
        app.vars["find"].set(TERM)
        app.vars["repl"].set(NEW)
        app.add_rule()
        check("加了一条规则", len(rule_rows()) == 1, rule_rows())
        app.vars["find"].set(SENTINEL)
        app.vars["repl"].set("")
        app.add_rule()
        check("「替换为」留空 = 抹掉，表里就这么写",
              rule_rows()[1][2] == "（抹掉）", rule_rows()[1])
        check("加完规则输入框清空（连着录二十条不用先删）",
              app.vars["find"].get() == "" and app.vars["repl"].get() == "")
        app.vars["find"].set("   ")
        app.vars["repl"].set("别把这条加进去")
        app.add_rule()
        check("「查找」空白点加入 → 弹窗拦住", bool(rec.of("warning")), rec.titles)
        check("拦下来之后规则数没变", len(app.rules) == 2, len(app.rules))
        rec.calls = []
        app.rule_tree.selection_set("1")
        app.remove_rule()
        check("删掉选中的那条", len(app.rules) == 1, len(app.rules))
        # 上一条"查找为空"的测试把「替换为」留成了脏值，这里必须显式清空 ——
        # 不然补进去的是「机密词=>别把这条加进去」，验的就成了脚本自己漏清空。
        app.vars["find"].set(SENTINEL)
        app.vars["repl"].set("")
        app.add_rule()
        check("补回抹掉那条", len(app.rules) == 2 and app.rules[1].replace == "",
              [(r.find, r.replace) for r in app.rules])
        # 顺序坑：静态体检必须在界面上说得出话，而不是等跑完才在报告里躺着
        app.vars["find"].set("银行")
        app.vars["repl"].set("某银行")
        app.add_rule()
        check("互相包含的规则被当场体检出来（不等跑完）",
              "体检" in app.rule_hint.cget("text"), app.rule_hint.cget("text"))
        app.rule_tree.selection_set("2")
        app.remove_rule()
        check("撤掉那条冲突的，体检行回到普通说明",
              "体检" not in app.rule_hint.cget("text"), app.rule_hint.cget("text"))

        print("4) 规则表导出 / 导入")
        exp = os.path.join(tmp, "rules.txt")
        fd.save_path = exp
        app.export_rules()
        check("「存成 rules.txt」真写了文件", os.path.isfile(exp))
        with open(exp, encoding="utf-8") as f:
            text = f.read()
        check("导出的写法带 =>（和读回来同一套语义）",
              "%s=>%s" % (TERM, NEW) in text, text.replace("\n", "\\n"))
        check("抹掉那条导出成箭头后为空", SENTINEL + "=>" in text)
        app.rules = []
        app._refresh_rules()
        fd.open_path = exp
        app.import_rules()
        check("导入回来的规则和导出去的一模一样",
              [(r.find, r.replace) for r in app.rules] ==
              [(TERM, NEW), (SENTINEL, "")], [(r.find, r.replace) for r in app.rules])
        bad_rules = os.path.join(tmp, "坏规则.txt")
        with open(bad_rules, "w", encoding="utf-8-sig") as f:
            f.write("%s=>%s\n这行漏写了分隔符\n" % (TERM, NEW))
        keep = list(app.rules)
        fd.open_path = bad_rules
        app.import_rules()
        check("规则表里有坏行 → 整份不导入（不拿正文赌笔误）",
              bool(rec.of("warning")) and app.rules == keep, rec.titles)
        check("弹窗里点名了那行写错了什么",
              any("漏写了分隔符" in c[2] for c in rec.of("warning")),
              [c[2][:60] for c in rec.of("warning")])
        rec.calls = []

        print("5) 空跑预览：一个字都不许写")
        if os.path.exists(out):
            shutil.rmtree(out)
        app._invalidate()
        app.do_preview()
        check("点下预览后按钮立刻禁用（防连点）",
              state(app.preview_btn) == "disabled" and state(app.go) == "disabled")
        check("进度条亮起来了", app.prog.winfo_manager() != "")
        check("扫完了（后台线程把结果送回了主线程）", pump(root))
        check("空跑没写任何文件", not os.path.exists(out))
        check("预览完「开始替换」解锁", state(app.go) == "normal", state(app.go))
        check("预览按钮恢复了", state(app.preview_btn) == "normal")
        summary = app.summary.cget("text")
        check("摘要说的是「空跑预览」", "空跑预览" in summary, summary)
        check("摘要报了会改 2 份", "2 份会改" in summary, summary)
        check("摘要报了这版不支持 1 份", "不支持 1" in summary, summary)
        table = rows()
        check("表格有行：2 份会改 + 1 份不支持", len(table) == 3, len(table))
        check("表格里状态写的是「会改」而不是「改了」",
              any("会改" in str(r[1]) for r in table), [r[1] for r in table])
        check("那两份文档都在表里",
              sum(1 for r in table if "会改" in str(r[1])) == 2, table)
        check("锁文件没进表（~$ 开头根本不是文档）",
              not any("~$" in str(r[0]) for r in table), [r[0] for r in table])
        check("扫描件.doc 列成了「不支持」而不是「跳过」",
              any("不支持" in str(r[1]) for r in table), [r[1] for r in table])
        check("因为有不支持的件，弹了一次范围提醒",
              len(rec.of("warning")) == 1, rec.titles)
        # 说明那列是给办公的人扫一眼的：写成 document.xml、header1.xml 那种
        # 原名，一长串直接把列尾挤出窗口右边界（截图里翻的车）。
        notes = [str(r[3]) for r in table if "会改" in str(r[1])]
        check("「说明」列说的是正文/页眉，不是 xml 文件名",
              all(".xml" not in n for n in notes), notes)
        check("改到的部件合并成一读就懂的短词（正文、页眉、脚注、文档属性）",
              any("正文" in n and "页眉" in n for n in notes), notes)
        check("说明短到放得进那一列（不超过 24 字）",
              all(len(n) <= 24 for n in notes), [len(n) for n in notes])
        rec.calls = []

        print("6) 那条顺序承诺：改过就没预览过")
        app.vars["find"].set("抬头")
        app.vars["repl"].set("抬头抬头")
        app.add_rule()
        check("加了规则 → 预览作废、按钮变灰",
              app.preview_key is None and state(app.go) == "disabled")
        app.do_run()
        check("灰态被键盘绕过去也照样拦（弹窗而不是默默开工）",
              bool(rec.of("warning")) and not os.path.exists(out), rec.titles)
        rec.calls = []
        app.rule_tree.selection_set("2")
        app.remove_rule()
        check("撤掉多加的那条，预览仍作废（改了就得重跑）", app.preview_key is None)
        app.do_preview()
        check("重跑预览又恢复了", pump(root) and state(app.go) == "normal")
        out2 = out + "套"
        app.vars["out"].set(out2)
        app._invalidate()
        check("只换输出目录也算改动（预览作废）", app.preview_key is None)
        app.vars["out"].set(out)
        app._invalidate()
        app.do_preview()
        check("换回来重新预览才解锁", pump(root) and state(app.go) == "normal")

        print("7) 真做：产物、原件、manifest")
        rels = ("一季度报告.docx", os.path.join("科室二", "二季度报告.docx"))
        before = {p: sha(os.path.join(src, p)) for p in rels}
        app.do_run()
        check("点下真做后预览/开始两颗都禁用",
              state(app.preview_btn) == "disabled" and state(app.go) == "disabled")
        check("真做跑完了", pump(root))
        summary = app.summary.cget("text")
        check("摘要换成「做完了」", "做完了" in summary, summary)
        check("产物落在镜像目录里",
              all(os.path.isfile(os.path.join(out, p)) for p in rels),
              os.listdir(out) if os.path.isdir(out) else "目录不存在")
        check("原件字节级一个都没动",
              {p: sha(os.path.join(src, p)) for p in rels} == before)
        with open(os.path.join(out, rels[0]), "rb") as f:
            check("产物打得开（是 zip 不是半个文件）", f.read(2) == b"PK")
        joined = F.group_join(F.part(os.path.join(out, rels[0]), "word/document.xml"))
        check("产物里旧词没了", TERM not in joined)
        check("产物里新词进了", NEW in joined)
        check("抹掉那条真把哨兵串删了", SENTINEL not in joined)
        check("锁文件没被搬过去", not os.path.exists(os.path.join(out, "~$一季度报告.docx")))
        check("老 .doc 没被伪造一份产物", not os.path.exists(os.path.join(out, "扫描件.doc")))
        mani = [n for n in os.listdir(out) if n.startswith("docreplace_manifest")]
        check("真跑写了 manifest（撤销的凭据）", bool(mani), mani)
        check("表格里状态换成「改了」",
              any("改了" in str(r[1]) for r in rows()), [r[1] for r in rows()])
        check("善后三颗钮全解锁",
              state(app.open_btn) == state(app.report_btn) == state(app.undo_btn) == "normal")
        check("没弹错误窗", not rec.of("error"), rec.titles)

        print("8) 筛选与报告")
        app.vars["filter"].set("这版不支持")
        app._refresh_files()
        only = rows()
        check("筛「这版不支持」只剩那一行", len(only) == 1, only)
        app.vars["filter"].set("会改的")
        app._refresh_files()
        check("筛「会改的」只剩两份文档", len(rows()) == 2, rows())
        app.vars["filter"].set("全部")
        app._refresh_files()
        check("切回全部，行数和总记录一致",
              len(rows()) == len(app.rows), (len(rows()), len(app.rows)))
        rpt = os.path.join(tmp, "命中报告.md")
        fd.save_path = rpt
        app.save_report()
        check("「保存报告…」写出了 md", os.path.isfile(rpt))
        with open(rpt, encoding="utf-8") as f:
            body = f.read()
        check("报告里没有正文片段（只有路径、计数和规则表）", "抬头" not in body,
              [ln for ln in body.splitlines() if "抬头" in ln][:2])
        # 哨兵串这次**是**规则里的查找串，所以它出现在报告的规则表里是对的。
        # 真要验"报告不泄正文"，得用只出现在正文、没进规则表的片段（上面那句"抬头"）。
        check("规则表出现在报告里（可核对是哪几条规则动的手）",
              ("%s=>%s" % (TERM, NEW)) in body or TERM in body)
        check("报告里有逐文件表格（路径可核对）", "一季度报告.docx" in body)
        check("报告说了改了 2 份", "改了 2 份" in body, body.splitlines()[6] if len(
            body.splitlines()) > 6 else "")

        print("9) 撤销：只删产物、不碰原件")
        rec.calls = []
        app.do_undo()
        check("撤销前问过一次（askyesno）", len(rec.of("askyesno")) == 1, rec.titles)
        check("撤销完成弹了回执", bool(rec.of("info")), rec.titles)
        check("产物删干净了",
              all(not os.path.exists(os.path.join(out, p)) for p in rels),
              [n for n in os.listdir(out) if not n.startswith("docreplace")])
        check("源文档还在（撤销拿产物当靶子，不是目录）",
              all(os.path.isfile(os.path.join(src, p)) for p in rels))
        check("撤销后「撤销这次」回到灰态", state(app.undo_btn) == "disabled")
        check("原件仍然没被碰过",
              {p: sha(os.path.join(src, p)) for p in rels} == before)
        rec.calls = []

        print("10) 关于窗")
        old_clip = None
        try:
            old_clip = root.clipboard_get()
        except Exception:
            pass
        dlg = app.show_about()
        root.update()
        check("点署名能开关于窗", dlg is not None and dlg.winfo_exists())
        check("重复点不叠第二扇", app.show_about() is dlg)
        blob = " | ".join(str(c.cget("text")) for c in labels(dlg))
        check("关于窗里有品牌名", brand.WORKSHOP in blob)
        check("关于窗里有仓库地址", brand.repo_display() in blob)
        check("显示的那行不带协议头", "https://" not in blob)
        check("简介来自 core.SUMMARY（不在界面里另写一版）", core.SUMMARY in blob, core.SUMMARY)
        check("关于窗里有版本号与协议", core.VERSION in blob and "MIT" in blob)
        dlg.copy_repo()
        root.update()
        try:
            got = root.clipboard_get()
        except Exception:
            got = None
        check("「复制仓库地址」进的是完整地址", got == brand.REPO_URL, repr(got)[:60])
        check("复制后有回显", "已复制" in dlg.hint.cget("text"), dlg.hint.cget("text"))
        dlg.destroy()
        root.update()
        check("关于窗关得掉", not dlg.winfo_exists())
        if old_clip is not None:
            try:
                root.clipboard_clear()
                root.clipboard_append(old_clip)
            except Exception:
                pass

        print("11) 全程纪律")
        check("一次错误弹窗都没有（异常都走在正常分支里）", not rec.of("error"), rec.titles)
        check("退出时没有在后台干活（worker 已收）", app.worker is None)
        check("目录关系那道闸在内核里也在（界面只是转述）",
              bool(batch.check_roots(src, src)))
    finally:
        ui.messagebox, ui.filedialog = real_box, real_fd
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            if root.winfo_exists():
                root.destroy()
        except Exception:
            pass

    print("\n通过 %d 项" % len(ok))
    if bad:
        print("失败 %d 项：%s" % (len(bad), ", ".join(bad)))
        return 1
    print("界面冒烟全过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
