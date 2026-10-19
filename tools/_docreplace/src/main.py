# -*- coding: utf-8 -*-
"""main.py —— Word 批量替换的入口（界面 + 命令行，两条路共用同一个内核）。

形状 A：只做 `.docx`，`.doc/.wps` 在报告里明确列成"这版不支持"。

**一个参数都不给 = 起界面**（双击 exe 的人要的是窗口，不是一块黑底白字）。
带参数就走命令行，和界面走的是同一份 `batch.run`：

    DocReplace.exe                                   # 界面
    python src/main.py 我的文档 改好的文档 --rules 规则.txt          # 真做
    python src/main.py 我的文档 改好的文档 --rule "某某银行=>某银行股份"
    python src/main.py 我的文档 改好的文档 --rules 规则.txt --dry-run   # 只预览，一个字都不写
    python src/main.py 我的文档 改好的文档 --rules 规则.txt --save-report
    python src/main.py --undo 改好的文档/docreplace_manifest_xxx.json   # 撤销这次
    python src/main.py --version

命中摘要默认只打到屏幕上；要一份能存档/发人的 markdown，加 `--save-report`。
往用户刚选的目录里凭空扔一个 .md 是脏的，所以它不默认写。

退出码三种状态分开，好让脚本/计划任务能分辨"做完了"和"做完了但有人得看一眼"：
    0 = 正常完成（含零命中）
    1 = 没做成（参数错、目录关系被拒、规则文件读不到）
    2 = 做完了，但有规则冲突或骨架自证没过 —— 那几处一个字都没改，需要人去决定规则怎么写
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core    # noqa: E402
import batch   # noqa: E402

__version__ = core.VERSION

USAGE = __doc__


def _home_dir():
    """打包成 exe 之后 = exe 所在目录；源码运行 = src 目录。

    为什么要有这个：他的用法是"把 exe 和 rules.txt 扔在桌面上"。
    `sys.argv[0]` 在 onefile 下会指向临时解包目录，`os.getcwd()` 在双击时是 System32，
    两个都不能用来找那个规则文件 —— 这是 water-reminder 那轮踩过的同一类坑。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def default_rules_file(bases=None):
    """没给 --rules 时，按顺序找 exe 旁边 / 当前目录下的 rules.txt。

    找到就**打印出处**再用 —— 静默用了一份"也许是它"的规则表，正是这一版要消灭的东西。
    """
    for base in (bases or (_home_dir(), os.getcwd())):
        for name in ("rules.txt", "docreplace_rules.txt"):
            p = os.path.join(base, name)
            if os.path.isfile(p):
                return p
    return None


def _say(text, err=False):
    """往控制台写一行。打包后的 exe 里 sys.stdout 可能是 None，这时安静丢掉。

    ⚠️ 中文 Windows 的控制台默认是 GBK，不是 UTF-8。写不进去的字符（比如 "⚠️"）
    在 stdout 上会变成方块、在 stderr 上会被 backslashreplace 转成
    字面量 `\u26a0\ufe0f` —— 后一种实测抓到过，人在黑窗口里看到的就是这串反斜杠。
    所以兜底要按**这条流自己的编码**做 replace（中文照样过，只把画不出来的符号变成 ?），
    而不是硬编码 utf-8（那样转一圈回来还是同一个字符，第二次写照样炸）。
    """
    stream = sys.stderr if err else sys.stdout
    if stream is None:
        return
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        try:
            stream.write(text.encode(enc, "replace").decode(enc, "replace") + "\n")
        except Exception:
            pass
    except ValueError:
        pass       # 流已关闭（管道被下游掐断），不是逻辑错
    try:
        stream.flush()
    except Exception:
        pass


def parse_rules(rules_files, rule_args):
    """规则文件（每行「查找<TAB>替换」或「查找=>替换」）+ 命令行里的 --rule。

    两种给法都是"查找=>替换"，所以规则文件可以直接从命令行里长出来，
    反过来也一样：先跑一次 --rule，觉得好就抄进文件里批量用。
    """
    out = []
    if isinstance(rules_files, str):
        rules_files = [rules_files]
    for path in rules_files:
        # utf-8-sig：记事本另存的 UTF-8 常带 BOM。按 utf-8 读，第一行会变成
        # "\ufeff某某银行"，规则**永远匹配不上且不报错** —— 正是这一版要消灭的那类静默失败。
        with open(path, encoding="utf-8-sig") as f:
            rules, bad = core.parse_rule_text(f.read())
        if bad:
            # 不当成"替换为空"往下跑：那等于拿用户正文去赌他漏没漏一个 =>。
            raise ValueError("%s 里有 %d 行既没有 TAB 也没有 =>，不敢猜：%s"
                             % (path, len(bad),
                                "、".join("「%s」" % x for x in bad[:3])
                                + ("…" if len(bad) > 3 else "")))
        out.extend(rules)
    for item in rule_args:
        if "\t" in item:
            a, b = item.split("\t", 1)
        else:
            a, sep, b = item.partition("=>")
            if not sep:
                raise ValueError("--rule 里得有 => 或 TAB：「%s」" % item)
        out.append(core.Rule(a, b))
    if not out:
        raise ValueError("一条规则都没有 —— 用 --rules 规则.txt 或 --rule \"查找=>替换\"")
    return out


def _tick(quiet):
    """batch.run 的进度回调：只在整 500 份和收尾时报一行，免得 6600 份文档刷屏。"""
    if quiet:
        return None

    def progress(done, total, rel):
        if done == total or done % 500 == 0:
            _say("  已扫 %d / %d ……%s" % (done, total, os.path.basename(rel)))
    return progress


def cli(argv):
    argv = list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        _say(USAGE)
        return 1
    if argv[0] == "--version":
        _say("docreplace %s（纯标准库，只做 .docx）" % __version__)
        return 0

    dry = "--dry-run" in argv
    quiet = "--quiet" in argv
    save_report = "--save-report" in argv
    # --no-pause 只被 main() 里的 _hold_if_desktop 看，这里要把它从位置参数里摘掉，
    # 否则"脚本里加个 --no-pause"会变成"第三个目录"而报参数错。
    for flag in ("--dry-run", "--quiet", "--save-report", "--no-pause"):
        argv = [a for a in argv if a != flag]

    if not argv:
        _say("要么给两个目录 + 规则，要么用 --undo / --version / --help", err=True)
        return 1
    if argv[0] == "--undo":
        if len(argv) != 2:
            _say("--undo 后面跟一份 manifest：docreplace_manifest_xxx.json", err=True)
            return 1
        u = batch.undo(argv[1])
        _say("撤销完成：删掉 %d 份产物，%d 份没动。" % (len(u["deleted"]), len(u["kept"])))
        for x in u["kept"]:
            _say("  没删 %s —— %s" % (x["file"], x["why"]))
        return 0

    if len(argv) < 2:
        _say("用法：docreplace <源目录> <输出目录> --rules 规则.txt [--dry-run]\n"
             "（把两个文件夹拖到 exe 上、或 exe 旁边放一份 rules.txt 也行）\n"
             "（--undo / --version / --help 是另外的路）", err=True)
        return 1

    rules_file = []
    rule_args = []
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--rules", "--rule"):
            if i + 1 >= len(argv):
                _say("%s 后面要跟一个值" % a, err=True)
                return 1
            i += 1
            (rules_file if a == "--rules" else rule_args).append(argv[i])
        else:
            rest.append(a)
        i += 1

    if len(rest) != 2:
        _say("只给两个目录：源目录 和 输出目录。多出来的是 %s" % " ".join(rest), err=True)
        return 1
    if not rules_file and not rule_args:
        auto = default_rules_file()
        if auto:
            # 说了才用：告诉他规则是从哪张表来的，别让他以为"刚才用的就是我今天改的那份"。
            _say("没给 --rules，用旁边这份：%s" % auto)
            rules_file.append(auto)
    try:
        rules = parse_rules(rules_file, rule_args)
    except (OSError, ValueError) as e:
        _say("规则读不了：%s" % e, err=True)
        return 1
    if not quiet:
        _say("规则 %d 条：%s" % (len(rules),
                                 "、".join((r.find or "（空）") + "→" + (r.replace or "（删）")
                                           for r in rules[:6])
                                 + ("…" if len(rules) > 6 else "")))

    summary = batch.run(rest[0], rest[1], rules, dry_run=dry, progress=_tick(quiet),
                        write_report=save_report)
    if summary["status"] == "rejected":
        _say("不能开工：%s" % summary["reason"], err=True)
        return 1
    if not quiet:
        _echo(summary)
    if summary["conflicts"] or any(not x["skeleton_ok"] for x in summary["replaced"]):
        _say("有 %d 处规则冲突或骨架没过关 —— 那些地方一个字都没改，见报告。"
             % summary["conflicts"], err=True)
        return 2
    return 0


def _echo(s):
    _say("扫描 %d 个文件：改了 %d 份，无命中 %d 份，跳过 %d 份，这版不支持 %d 份。"
         % (s["scanned"], len(s["replaced"]), s["no_hit"], len(s["skipped"]),
            len(s["unsupported"])))
    _say("命中 %d 处；规则冲突 %d 处；域代码跳过 %d 处；修订删除保持原样 %d 处。"
         % (sum(x["hits"] for x in s["replaced"]), s["conflicts"],
            s["field_skipped"], s["del_kept"]))
    for w in s["warnings"]:
        # 这里不能用 "⚠️"：GBK 控制台上它要么变方块、要么被转成字面量 \u26a0\ufe0f。
        # 报告（UTF-8 文件）里照旧用 ⚠️，屏幕上看的是这一行 —— 两边各按各的编码选符号。
        _say("注意：%s" % w, err=True)
    if s["dry_run"]:
        _say("这是空跑预览：一个文件都没写。")
        return
    if s["manifest_path"]:
        _say("manifest：%s（反悔就 --undo 它）" % s["manifest_path"])
    if s["report_path"]:
        _say("报告：%s" % s["report_path"])


def center(root, w, h):
    """把窗口摆在当前屏幕工作区正中（双屏时按主屏坐标算会摆到隔壁屏去）。

    和 img2pdf 同一套：先查工作区再 clamp 一次，宁可偏一点也不能跑出可视区 ——
    窗口找不回来比图标歪了难受得多。
    """
    import win32ext

    left, top, right, bottom = win32ext.monitor_work_area()
    x = left + (right - left - w) // 2
    y = top + (bottom - top - h) // 2
    x, y = win32ext.clamp_into_view(x, y, w, h)
    root.geometry("%dx%d+%d+%d" % (w, h, x, y))


def gui():
    """无参数（双击 exe）走这里：建根窗口 → 交给 ui.run → 进主循环。

    tkinter / win32ext / ui 全都**延迟到这条路里才 import**，三条理由：
      · 门禁里那几十项和计划任务里的真跑都不该需要一个 GUI 库才起得来
        （`run_checks.py` 把 tkinter 记在 OPTIONAL_MODULES，缺了算"环境不完整"而不是红，
        入口要是顶层 import 了 Tk，CLI 会被环境拖着一起变灰）；
      · win32ext 顶层就是 `ctypes.windll`，非 Windows 上 import 即炸；
      · 报错要说人话 —— 没 Tk 就告诉他用命令行，别甩一句 ModuleNotFoundError。
    """
    try:
        import tkinter as tk
    except ImportError:
        _say("这台机器上的 Python 没带 Tk，起不了界面。\n"
             "命令行版照样能用：docreplace <源目录> <输出目录> --rules 规则.txt\n"
             "（完整用法：docreplace --help）", err=True)
        return 1

    import win32ext
    import ui

    # 藏控制台要赶在造窗口之前。挂在界面里（原来是 `after(120)`）等于先让 Tk 把窗
    # 建完再关那块黑 —— 双击的人实实在在看得见它跳出来又消失。放在 tkinter
    # import 之后是因为：万一这台机器没 Tk，那句"用命令行版"得有个看得见的地方说。
    win32ext.hide_console()
    win32ext.enable_dpi_awareness()      # 必须在造窗口之前，否则 200% 屏上字是糊的
    root = tk.Tk()
    root.withdraw()                      # 先藏起来：摆位置和贴图标都做完再露，省一跳白屏
    try:
        root.iconbitmap(default="")      # 清掉默认羽毛图标，下面用 window_photo 换上
    except Exception:
        pass
    center(root, win32ext.px(900), win32ext.px(660))
    root.deiconify()

    def callback_error(widget, exc, val, tb):
        """Tk 回调里抛的东西默认只往控制台打字 —— 而这条路已经把黑窗口藏了。

        点一下按钮然后窗口纹丝不动、什么话都不说，是这一类工具最难复现的 bug。
        所以把异常兜出来弹窗：宁可他看见"出错了"，也不能让他以为程序卡死了。
        """
        import traceback

        text = "".join(traceback.format_exception_only(type(val), val)).strip()
        _say("界面一处回调出错：%s" % text, err=True)
        traceback.print_exception(type(val), val, tb)
        try:
            from tkinter import messagebox
            messagebox.showerror("界面出错了",
                                 "这一步没做成，程序还在，可以先空跑预览重试。\n\n%s" % text)
        except Exception:
            pass

    root.report_callback_exception = callback_error
    try:
        ui.run(root)
        root.mainloop()
    except Exception as exc:
        # 主循环外面炸 = 窗口已经没了，此时控制台是黑窗藏起来的唯一出口
        try:
            win32ext.show_console()
        except Exception:
            pass
        _say("界面没起来：%s：%s" % (type(exc).__name__, exc), err=True)
        return 1
    return 0


def main():
    argv = sys.argv[1:]
    if not argv:
        # 双击就是界面；带参数一律按命令行办 —— 脚本、计划任务、拖文件夹到图标上
        # 都靠这一句才没被"无参数打用法"拦住。
        return gui()
    try:
        return cli(argv)
    except (OSError, ValueError) as e:
        _say("出错了：%s" % e, err=True)
        return 1
    finally:
        _hold_if_desktop(argv)


def _hold_if_desktop(argv):
    """双击/拖放打开的黑窗口，跑完不能立刻消失 —— 摘要就那一行，闪了他什么都看不见。

    只在打包后的 exe 里等回车；`--quiet` 或 `--no-pause` 视为"我在脚本/计划任务里调你"，
    立刻退出。这个判断故意保守：宁可让他在 cmd 里多敲一次回车，也不能让双击的人看不到结果。
    """
    if not getattr(sys, "frozen", False):
        return
    if any(a in ("--quiet", "--no-pause") for a in argv):
        return
    try:
        input("\n按回车关闭窗口")
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
