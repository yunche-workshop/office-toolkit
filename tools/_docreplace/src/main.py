# -*- coding: utf-8 -*-
"""main.py —— Word 批量替换的入口（命令行）。

形状 A：只做 `.docx`，`.doc/.wps` 在报告里明确列成"这版不支持"。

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

__version__ = "0.1.0"

USAGE = __doc__


def _say(text, err=False):
    """往控制台写一行。--windowed 打的 exe 里 sys.stdout 是 None，这时安静丢掉。"""
    stream = sys.stderr if err else sys.stdout
    if stream is None:
        return
    try:
        stream.write(text + "\n")
    except (UnicodeEncodeError, ValueError):
        stream.write(text.encode("utf-8", "replace").decode("utf-8", "replace") + "\n")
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
            out.extend(core.Rule.parse_lines(f.read()))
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
    for flag in ("--dry-run", "--quiet", "--save-report"):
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
    try:
        rules = parse_rules(rules_file, rule_args)
    except (OSError, ValueError) as e:
        _say("规则读不了：%s" % e, err=True)
        return 1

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
        _say("⚠️ %s" % w, err=True)
    if s["dry_run"]:
        _say("这是空跑预览：一个文件都没写。")
        return
    if s["manifest_path"]:
        _say("manifest：%s（反悔就 --undo 它）" % s["manifest_path"])
    if s["report_path"]:
        _say("报告：%s" % s["report_path"])


def main():
    try:
        return cli(sys.argv[1:])
    except (OSError, ValueError) as e:
        _say("出错了：%s" % e, err=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
