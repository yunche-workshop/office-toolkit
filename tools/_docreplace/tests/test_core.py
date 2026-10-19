# -*- coding: utf-8 -*-
"""字节手术内核的验收（`src/core.py`）。跑法：`python -X utf8 tests/run_checks.py _docreplace`

两层，各管一件事：
  [A] 自造的"故意踩坑"docx（样例在 `fixtures_doc.py`）—— 证明**边界情况**不会静默漏改、不会写坏；
  [B] python-docx 生成的**真包** —— 证明改完之后**第三方读者仍然读得出内容与格式**
      （python-docx 只在开发期装，运行时零依赖；没装就明着 skip，不算过）。

这里没有一行依赖真实工作文档：所有样例都是当场造在临时目录里的。
"""
import os
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import core
import fixtures_doc as F

TERM, NEW = F.TERM, F.NEW
DOC_HITS, ALL_HITS = F.DOC_HITS, F.ALL_HITS


class CoreCase(unittest.TestCase):
    """共享一份"故意踩坑"样例：造一次，各用例只读自己的那份产物。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="docreplace_core_")
        cls.src = os.path.join(cls.tmp, "in.docx")
        cls.dst = os.path.join(cls.tmp, "out.docx")
        F.make_docx(cls.src)
        cls.rules = [core.Rule(TERM, NEW)]
        cls.report = core.process(cls.src, cls.rules, out_path=cls.dst)
        cls.doc_xml = F.part(cls.src, "word/document.xml")
        cls.raw = cls.doc_xml.encode("utf-8")
        cls.doc_new = F.part(cls.dst, "word/document.xml")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def out(self, name):
        return os.path.join(self.tmp, name)


class TestCoverage(CoreCase):

    def test_dry_run_覆盖所有藏文本的地方(self):
        dry = core.process(self.src, self.rules, dry_run=True)
        self.assertEqual(dry["status"], "ok", dry["reason"])
        self.assertEqual(dry["hits"], ALL_HITS)
        self.assertTrue(dry["skeleton_ok"])
        self.assertGreaterEqual(dry["field_skipped"], 1)
        self.assertGreaterEqual(dry["del_kept"], 1)
        self.assertEqual(dry["conflicts"], 0)
        for need in ("word/document.xml", "word/header1.xml", "word/footnotes.xml",
                     "docProps/core.xml", "docProps/app.xml"):
            self.assertIn(need, dry["parts"])
        self.assertFalse([p for p in dry["parts"] if p.endswith("styles.xml")])

    def test_dry_run_一个文件都不写(self):
        target = self.out("never.docx")
        core.process(self.src, self.rules, out_path=target, dry_run=True)
        self.assertFalse(os.path.exists(target))

    def test_写盘后独立复核_未命中部件逐字节原样(self):
        self.assertEqual(self.report["status"], "ok", self.report["reason"])
        self.assertTrue(os.path.exists(self.dst))
        v = core.verify(self.src, self.dst)
        self.assertFalse(v["name_mismatch"])
        self.assertEqual(sorted(v["diff_parts"]),
                         ["docProps/app.xml", "docProps/core.xml", "word/document.xml",
                          "word/footnotes.xml", "word/header1.xml"])
        self.assertEqual(v["same_parts"], 3)
        self.assertTrue(v["skeleton_ok"])


class TestHardBreak(CoreCase):
    """制表符是硬中断：某某<TAB>银行 不能被拼成一个词替换掉。"""

    def test_按连续段拼接的命中数(self):
        ins, cut, stat = core.plan_replacement(self.raw, self.rules)
        after = F.group_join(core.splice(self.raw, ins, cut).decode("utf-8"))
        self.assertEqual(F.group_join(self.doc_xml).count(TERM), DOC_HITS)
        self.assertEqual(stat["hits"], DOC_HITS)
        self.assertEqual(after.count(NEW), DOC_HITS)
        self.assertEqual(after.count(TERM), 0)
        self.assertIn("某某", after)
        self.assertIn("银行", after)
        self.assertEqual(stat["conflicts"], 0)

    def test_对照组_朴素拼接会多造一个假命中(self):
        # 这条不是在测内核，是在钉住"为什么必须按段拼"这个结论。
        self.assertEqual(F.naive_join(self.doc_xml).count(TERM), DOC_HITS + 1)


class TestEscaping(CoreCase):

    def test_转义与空格没写坏(self):
        self.assertIn("A&amp;B &lt;核心&gt;", self.doc_new)
        self.assertIn('<w:t xml:space="preserve">', self.doc_new)
        self.assertIn(NEW + " ", self.doc_new)
        self.assertIn("<w:t/>", self.doc_new)
        self.assertEqual(core.tokenize(self.doc_new.encode("utf-8"))[0]["text"],
                         "本项目由" + NEW + "牵头")

    def test_改写后的部件仍然是合法_XML(self):
        # 上一版在这里写出过 <w:txml:space>：属性被 strip 后和新属性粘在一起。
        ET.fromstring(self.doc_new.encode("utf-8"))

    def test_rebuild_该补空格声明时才补(self):
        t1 = core.tokenize(b"<w:r><w:t>AB</w:t></w:r>")[0]
        self.assertEqual(core.rebuild(t1, "A "), b'<w:t xml:space="preserve">A </w:t>')
        t2 = core.tokenize(b'<w:t xml:space="preserve">AB</w:t>')[0]
        self.assertEqual(core.rebuild(t2, "AB"), b'<w:t xml:space="preserve">AB</w:t>')
        self.assertEqual(core.rebuild(t2, ""), b'<w:t xml:space="preserve"/>')

    def test_rebuild_只转三个字符(self):
        t1 = core.tokenize(b"<w:r><w:t>AB</w:t></w:r>")[0]
        self.assertEqual(core.rebuild(t1, "A&B <c>"), b"<w:t>A&amp;B &lt;c&gt;</w:t>")

    def test_骨架比较把空格声明的差异抵消(self):
        self.assertEqual(core.skeleton(b'<w:t xml:space="preserve">x</w:t>'),
                         core.skeleton(b"<w:t>y</w:t>"))


class TestRedLines(CoreCase):
    """红线：域代码、修订删除一字不动；修订插入（w:ins）属于正文，该动。"""

    def test_域代码与修订删除没被改(self):
        self.assertIn("DOCVARIABLE " + TERM, self.doc_new)
        self.assertIn("<w:delText>" + TERM + "</w:delText>", self.doc_new)

    def test_修订插入改了(self):
        self.assertIn("插入的" + NEW, self.doc_new)


class TestRuns(CoreCase):
    """跨 run 命中：新文本整体落进首个 run，后续 run 只截字符 —— run 总数一字不变 = rPr 不漂。"""

    def test_run_总数不变(self):
        self.assertEqual(F.runs_of(self.doc_new), F.runs_of(F.DOCUMENT))

    def test_跨三个_run_的命中拼回首个_run(self):
        self.assertEqual(F.group_join(self.doc_new).count("编号" + NEW), 1)
        self.assertIn("<w:t>编号</w:t>", self.doc_new)

    def test_文本框嵌套段落只算一次(self):
        self.assertEqual(self.doc_new.count("文本框里的" + NEW), 1)

    def test_段边界保住了(self):
        # buf 被直接 append（而非拷贝）时，所有断点前的组会指向同一个最终对象。
        groups, _ = core.collect_groups(ET.fromstring(self.raw))
        self.assertGreater(len(groups), 1)
        self.assertTrue(all(len(g) > 0 for g in groups))

    def test_词法与语法计数不符时拒绝改写(self):
        bad = F.NS + F.para(F.run("<w:p>不闭合")) + "</w:document>"
        with self.assertRaises(Exception):
            core.plan_replacement(bad.encode("utf-8"), self.rules)


class TestConflicts(CoreCase):
    """两条规则抢同一段文字时**整簇不落笔**，并如实报冲突 —— 不替用户猜意图。"""

    def setUp(self):
        self.two = [core.Rule(TERM + " 与" + TERM, "X"), core.Rule("银行 与" + TERM, "Y")]

    def test_冲突处一个字都不改(self):
        ins, cut, stat = core.plan_replacement(self.raw, self.two)
        after = F.group_join(core.splice(self.raw, ins, cut).decode("utf-8"))
        self.assertEqual(stat["conflicts"], 1)
        self.assertEqual(stat["hits"], 0)
        self.assertEqual(after.count(TERM + " 与" + TERM), 1)
        for gone in (NEW, "X", "Y"):
            self.assertEqual(after.count(gone), 0)

    def test_真跑和空跑都把冲突数带进报告(self):
        self.assertEqual(core.process(self.src, self.two,
                                      out_path=self.out("cf.docx"))["conflicts"], 1)
        self.assertEqual(core.process(self.src, self.two, dry_run=True)["conflicts"], 1)

    def test_冲突不连坐_不相干那条照常替换(self):
        three = self.two + [core.Rule("牵头", "负责")]
        ins, cut, stat = core.plan_replacement(self.raw, three)
        after = F.group_join(core.splice(self.raw, ins, cut).decode("utf-8"))
        self.assertEqual(stat["conflicts"], 1)
        self.assertEqual(stat["hits"], 1)
        self.assertIn("负责", after)

    def test_相邻但不重叠的规则不算冲突(self):
        rep = core.process(self.src, [core.Rule("某某", "某"), core.Rule("银行", "行")],
                           out_path=self.out("multi.docx"))
        self.assertEqual(rep["status"], "ok")
        self.assertGreater(rep["hits"], 0)
        self.assertEqual(rep["conflicts"], 0)
        self.assertEqual(rep["rule_warnings"], [])

    def test_规则体检点名顺序坑(self):
        warn = core.analyze_rules([core.Rule("银行", "金融"), core.Rule(TERM, NEW)])
        self.assertEqual(len(warn), 1)
        self.assertIn("互相包含", warn[0])
        warn2 = core.analyze_rules([core.Rule(TERM, "某某银行分理处"),
                                    core.Rule("分理处", "支行")])
        self.assertEqual(len(warn2), 1)
        self.assertIn("二次替换", warn2[0])
        self.assertEqual(core.analyze_rules([core.Rule("某某", "某"),
                                             core.Rule("银行", "行")]), [])

    def test_查找串为空的规则不执行(self):
        # 空 find 若照跑，等于"每字前插入"，会把整份文档改成乱码。
        self.assertEqual(core.process(self.src, [core.Rule("", "X")],
                                      dry_run=True)["hits"], 0)


class TestBadInput(CoreCase):
    """坏输入一律跳过，绝不写半份。"""

    def test_带打开密码_跳过且不写产物(self):
        enc = self.out("enc.docx")
        with zipfile.ZipFile(enc, "w") as z:
            z.writestr("EncryptedPackage", b"\x00" * 64)
            z.writestr("word/document.xml", "<w:t>%s</w:t>" % TERM)
        target = self.out("enc_out.docx")
        rep = core.process(enc, self.rules, out_path=target)
        self.assertEqual(rep["status"], "skipped")
        self.assertIn("密码", rep["reason"])
        self.assertFalse(os.path.exists(target))

    def test_非_zip_文件_跳过(self):
        bad = self.out("bad.docx")
        with open(bad, "wb") as f:
            f.write(b"this is not a zip")
        self.assertEqual(core.process(bad, self.rules)["status"], "skipped")

    def test_XML_解析失败_整份跳过(self):
        broken = self.out("broken.docx")
        F.make_docx(broken, document="<<<not xml")
        self.assertEqual(core.process(broken, self.rules)["status"], "skipped")

    def test_非标准命名空间前缀不崩(self):
        ns = self.out("ns.docx")
        F.make_docx(ns, document=('<w:document xmlns:w="http://other-namespace"> <w:t>%s</w:t>'
                                  "</w:document>" % TERM))
        self.assertIn(core.process(ns, self.rules)["status"], ("skipped", "ok"))

    def test_零命中不落盘(self):
        target = self.out("nh.docx")
        rep = core.process(self.src, [core.Rule("这个词不存在", "X")], out_path=target)
        self.assertEqual(rep["hits"], 0)
        self.assertFalse(os.path.exists(target))

    def test_可复现_同输入同规则产物逐字节相同(self):
        dst2 = self.out("out2.docx")
        core.process(self.src, self.rules, out_path=dst2)
        self.assertEqual(core.sha(self.dst), core.sha(dst2))


class TestDeleteAndRulesFile(CoreCase):

    def test_替换为空就是抹掉_但_run_不塌(self):
        delp = self.out("del.docx")
        d = core.process(self.src, [core.Rule(TERM, "")], out_path=delp)
        self.assertEqual(d["hits"], ALL_HITS)
        self.assertNotIn(TERM, F.group_join(F.part(delp, "word/document.xml")))
        self.assertEqual(F.runs_of(F.part(delp, "word/document.xml")),
                         F.runs_of(F.DOCUMENT))

    def test_规则文件吃_TAB_与_箭头_两种分隔(self):
        rs = core.Rule.parse_lines("# 注释\n某某银行\t某银行股份\n甲=>乙\n\n")
        self.assertEqual(len(rs), 2)
        self.assertEqual(rs[0].find, TERM)
        self.assertEqual(rs[0].replace, NEW)
        self.assertEqual(rs[1].replace, "乙")

    def test_坏行交回调用方而不是当成删除(self):
        """没有 TAB 也没有 => 的那行必须**原样退回**，不能悄悄变成"把这个词全抹掉"。

        这是界面上"导入规则表"和命令行 --rules 共同依赖的契约：
        用户漏写一个 => 时，按老写法等于拿正文去赌他的笔误 —— 脱敏场景里
        最坏的一种静默失败。这里只验解析层，拦不拦由调用方决定。
        """
        rs, bad = core.parse_rule_text("某某银行=>某银行股份\n机密\n\n# 注释\n甲\t乙\n")
        self.assertEqual(len(rs), 2)
        self.assertEqual(bad, ["机密"])
        self.assertEqual([r.find for r in rs], [TERM, "甲"])

    def test_替换为空只认显式的箭头后空白(self):
        """`机密=>` 是"抹掉"，`机密` 是"没写全" —— 两者不能混成一件事。"""
        rs, bad = core.parse_rule_text("机密=>")
        self.assertEqual(bad, [])
        self.assertEqual((rs[0].find, rs[0].replace), ("机密", ""))


class TestThirdPartyReader(CoreCase):
    """[B] 独立读者验收：python-docx 生成的真包，改完第三方还读得出内容与格式。

    内核自证（骨架比较）只说明"我没动别的字节"，不说明"Word 眼里还是一回事"。
    这一组借一个不带我们任何代码的读端来回答后者。没装 python-docx 就明着 skip。
    """

    @classmethod
    def setUpClass(cls):
        try:
            import docx
            from docx.shared import Pt
        except Exception as e:
            cls.docx = None
            cls.skip_reason = "没装 python-docx（开发期依赖）：%s" % e
        else:
            cls.docx, cls.Pt = docx, Pt
            super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        if cls.docx:
            super().tearDownClass()

    def setUp(self):
        if not self.docx:
            self.skipTest(self.skip_reason)

    def make_real(self):
        d0 = self.docx.Document()
        d0.core_properties.author = TERM + " 运维处"
        p = d0.add_paragraph("项目名称：")
        r = p.add_run(TERM)
        r.bold = True
        r.font.size = self.Pt(12)
        p.add_run(" 验收说明")
        p2 = d0.add_paragraph()
        p2.add_run("  首尾带空格的段  ")
        tb = d0.add_table(rows=1, cols=2)
        tb.cell(0, 0).text = "单位"
        tb.cell(0, 1).text = TERM
        sec = d0.sections[0]
        sec.header.paragraphs[0].text = "%s 信息中心 · 第 1 页" % TERM
        sec.footer.paragraphs[0].text = TERM
        real = os.path.join(self.tmp, "real.docx")
        d0.save(real)
        return real

    def test_真包_改完第三方读得出内容和格式(self):
        real = self.make_real()
        out_real = os.path.join(self.tmp, "real_out.docx")
        rr = core.process(real, self.rules, out_path=out_real)
        self.assertEqual(rr["status"], "ok", rr["reason"])
        self.assertGreaterEqual(rr["hits"], 5)
        self.assertTrue(any("header" in x for x in rr["parts"]))
        self.assertTrue(any("footer" in x for x in rr["parts"]))

        d1 = self.docx.Document(out_real)
        txt = "\n".join(x.text for x in d1.paragraphs)
        self.assertIn(NEW, txt)
        self.assertNotIn(TERM, txt)
        self.assertIs(d1.paragraphs[0].runs[1].bold, True)
        self.assertEqual(str(d1.paragraphs[0].runs[1].font.size), "152400")
        self.assertEqual(d1.paragraphs[1].text, "  首尾带空格的段  ")
        self.assertEqual(d1.tables[0].cell(0, 1).text, NEW)
        self.assertIn(NEW, d1.sections[0].header.paragraphs[0].text)
        self.assertIn(NEW, d1.sections[0].footer.paragraphs[0].text)
        self.assertIn(NEW, d1.core_properties.author)

    def test_真包_未命中部件逐字节相同(self):
        real = self.make_real()
        out_real = os.path.join(self.tmp, "real_out2.docx")
        core.process(real, self.rules, out_path=out_real)
        v = core.verify(real, out_real)
        self.assertTrue(v["skeleton_ok"])
        self.assertFalse(v["name_mismatch"])
        with zipfile.ZipFile(real) as za, zipfile.ZipFile(out_real) as zb:
            for n in za.namelist():
                if n not in v["diff_parts"]:
                    self.assertEqual(za.read(n), zb.read(n), n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
