# -*- coding: utf-8 -*-
"""test_cli.py —— 命令行那条路（`src/main.py`）。

界面和 CLI 共用同一个 core/batch，所以这里只测 CLI 自己那部分职责：
参数怎么拆、退出码给得对不对、屏幕摘要说了些什么、默认往用户目录里写不写东西。

跑法：`python -X utf8 tests/run_checks.py _docreplace`
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import batch    # noqa: E402
import main     # noqa: E402
import test_batch as TB   # noqa: E402  复用同一套当场造的样例


def run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main.cli(argv)
    return code, out.getvalue() + err.getvalue()


class CliCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="docreplace_cli_")
        self.src = os.path.join(self.tmp, "docs")
        self.dst = os.path.join(self.tmp, "out")
        os.makedirs(os.path.join(self.src, "子目录"))
        TB.doc_with(os.path.join(self.src, "甲.docx"), TB.SENTINEL)
        TB.doc_with(os.path.join(self.src, "子目录", "乙.docx"), TB.SENTINEL)
        self.rule = "%s=>%s" % (TB.TERM, TB.NEW)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def manifests(self):
        return [n for n in os.listdir(self.dst) if n.startswith("docreplace_manifest_")]

    def reports(self):
        return [n for n in os.listdir(self.dst) if n.startswith("docreplace_report_")]


class TestBasics(CliCase):

    def test_version_和_空参数(self):
        code, text = run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn(main.__version__, text)
        self.assertEqual(run_cli([])[0], 1)
        self.assertEqual(run_cli(["--dry-run"])[0], 1)   # 只剩旗标也要拦住，不能 IndexError

    def test_规则写法不对就退1_不干半件事(self):
        code, text = run_cli([self.src, self.dst, "--rule", "没有分隔符"])
        self.assertEqual(code, 1)
        self.assertIn("规则读不了", text)
        self.assertEqual(run_cli([self.src, self.dst])[0], 1)
        self.assertFalse(os.path.exists(self.dst))

    def test_目录关系被拒_退出1(self):
        self.assertEqual(run_cli([self.src, self.src, "--rule", self.rule])[0], 1)


class TestRun(CliCase):

    def test_真跑_摘要说清几改几跳_且默认不落报告(self):
        code, text = run_cli([self.src, self.dst, "--rule", self.rule])
        self.assertEqual(code, 0, text)
        self.assertIn("改了 2 份", text)
        self.assertTrue(os.path.exists(os.path.join(self.dst, "甲.docx")))
        self.assertTrue(os.path.exists(os.path.join(self.dst, "子目录", "乙.docx")))
        self.assertEqual(len(self.manifests()), 1)
        self.assertEqual(self.reports(), [])

    def test_save_report_才写那份_md(self):
        code, text = run_cli([self.src, self.dst, "--rule", self.rule, "--save-report"])
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.reports()), 1)
        self.assertIn("docreplace_report_", text)

    def test_dry_run_一个字都不写(self):
        code, text = run_cli([self.src, self.dst, "--rule", self.rule, "--dry-run"])
        self.assertEqual(code, 0, text)
        self.assertIn("空跑预览", text)
        self.assertFalse(os.path.exists(self.dst))

    def test_quiet_只给必要行(self):
        code, text = run_cli([self.src, self.dst, "--rule", self.rule, "--quiet"])
        self.assertEqual(code, 0)
        self.assertEqual(text.strip(), "")

    def test_报告里不含正文_哨兵串查不到(self):
        _, text = run_cli([self.src, self.dst, "--rule", self.rule, "--save-report"])
        path = os.path.join(self.dst, self.reports()[0])
        with open(path, encoding="utf-8") as f:
            body = f.read()
        self.assertNotIn(TB.SENTINEL, body)
        self.assertNotIn(TB.SENTINEL, text)


class TestRulesFile(CliCase):

    def write(self, name, text, bom=False):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write((u"\ufeff" if bom else u"").encode("utf-8") + text.encode("utf-8"))
        return p

    def test_规则文件_注释空行_TAB_分隔都吃(self):
        p = self.write("rules.txt", "# 单位改名\n%s\t%s\n\n" % (TB.TERM, TB.NEW))
        code, text = run_cli([self.src, self.dst, "--rules", p])
        self.assertEqual(code, 0, text)
        self.assertTrue(os.path.exists(os.path.join(self.dst, "甲.docx")))

    def test_记事本带的BOM不能把规则变成静默不命中(self):
        p = self.write("rules.txt", "%s=>%s\n" % (TB.TERM, TB.NEW), bom=True)
        code, text = run_cli([self.src, self.dst, "--rules", p])
        self.assertEqual(code, 0, text)
        self.assertIn("改了 2 份", text)

    def test_规则文件和命令行可以叠(self):
        p = self.write("rules.txt", "机密哨兵串=>已脱敏\n")
        code, text = run_cli([self.src, self.dst, "--rules", p, "--rule", self.rule])
        self.assertEqual(code, 0, text)
        joined = TB.F.group_join(TB.F.part(os.path.join(self.dst, "甲.docx"),
                                           "word/document.xml"))
        self.assertIn(TB.NEW, joined)
        self.assertIn("已脱敏", joined)


class TestConflictExitCode(CliCase):

    def test_冲突退2_并且那几处一个字没改(self):
        # 「某某银行」和「银行」在同一段里抢同一块字 —— 内核整簇不落笔。
        code, text = run_cli([self.src, self.dst, "--rule", self.rule,
                              "--rule", "银行=>行方"])
        self.assertEqual(code, 2, text)
        self.assertIn("冲突", text)
        joined = TB.F.group_join(TB.F.part(os.path.join(self.src, "甲.docx"),
                                           "word/document.xml"))
        self.assertIn(TB.TERM, joined)
        self.assertEqual(self.reports(), [])   # 没落报告；产物要么整份改要么不改


class TestUndo(CliCase):

    def test_按stdout里的manifest路径撤销(self):
        code, text = run_cli([self.src, self.dst, "--rule", self.rule])
        self.assertEqual(code, 0, text)
        self.assertTrue(os.path.exists(os.path.join(self.dst, "甲.docx")))
        manifest = os.path.join(self.dst, self.manifests()[0])
        before = TB.snapshot(self.src)
        code, text = run_cli(["--undo", manifest])
        self.assertEqual(code, 0, text)
        self.assertIn("删掉 2 份", text)
        self.assertFalse(os.path.exists(os.path.join(self.dst, "甲.docx")))
        self.assertEqual(TB.snapshot(self.src), before)   # 撤销也不碰原件

    def test_undo_少给参数就退1(self):
        self.assertEqual(run_cli(["--undo"])[0], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
