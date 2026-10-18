# -*- coding: utf-8 -*-
"""目录级批处理层（`src/batch.py`）的验收。

这一层的风险不在字节手术（那是 test_core.py 的事），在四件会真出事的地方：
原件被动、该说的跳过没说出来、撤销删错东西、命中报告变成第二份泄密源。
用例就按这四条摆，外加目录关系护栏。

样例一律当场造在临时目录，不用真实工作文档。
"""
import json
import os
import shutil
import tempfile
import unittest
import zipfile

import batch
import core
import fixtures_doc as F

TERM, NEW = F.TERM, F.NEW
SENTINEL = "机密哨兵串ZZZ77"


def doc_with(path, extra):
    """带一个"只有正文里才有"的哨兵串的 docx —— 用它来证明报告里不含正文。"""
    doc = (F.NS + "<w:body>"
           + F.para(F.run(F.t("抬头" + TERM)))
           + F.para(F.run(F.t(extra)))
           + "</w:body></w:document>")
    F.make_docx(path, document=doc)


def snapshot(root):
    """目录下每个文件的 sha256 —— 用来证明原件一个字节都没动。"""
    out = {}
    for dirpath, _d, names in os.walk(root):
        for n in names:
            p = os.path.join(dirpath, n)
            out[os.path.relpath(p, root)] = batch.sha256(p)
    return out


class BatchCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="docreplace_batch_")
        self.src_root = os.path.join(self.tmp, "docs")
        self.out_root = os.path.join(self.tmp, "out")
        os.makedirs(os.path.join(self.src_root, "子目录"))
        doc_with(os.path.join(self.src_root, "甲.docx"), SENTINEL)
        doc_with(os.path.join(self.src_root, "子目录", "乙.docx"), SENTINEL)
        self.rules = [core.Rule(TERM, NEW)]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_改出来的产物镜像目录结构_且原件一个字节没动(self):
        before = snapshot(self.src_root)
        s = batch.run(self.src_root, self.out_root, self.rules)
        self.assertEqual(s["status"], "ok", s.get("reason"))
        self.assertEqual(len(s["replaced"]), 2)
        for rel in ("甲.docx", os.path.join("子目录", "乙.docx")):
            self.assertTrue(os.path.exists(os.path.join(self.out_root, rel)), rel)
        self.assertEqual(snapshot(self.src_root), before)

    def test_产物读得开_旧词没了新词在(self):
        batch.run(self.src_root, self.out_root, self.rules)
        dst = os.path.join(self.out_root, "甲.docx")
        v = core.verify(os.path.join(self.src_root, "甲.docx"), dst)
        self.assertTrue(v["skeleton_ok"])
        self.assertFalse(v["name_mismatch"])
        joined = F.group_join(F.part(dst, "word/document.xml"))
        self.assertIn(NEW, joined)
        self.assertNotIn(TERM, joined)
        self.assertIn(SENTINEL, joined)   # 与规则无关的句子必须原样留着

    def test_空跑什么文件都不写(self):
        s = batch.run(self.src_root, self.out_root, self.rules, dry_run=True)
        self.assertTrue(s["dry_run"])
        self.assertEqual(len(s["replaced"]), 2)
        self.assertGreaterEqual(s["replaced"][0]["hits"], 1)
        self.assertFalse(os.path.exists(self.out_root))

    def test_零命中的文档不制造无意义产物(self):
        s = batch.run(self.src_root, self.out_root, [core.Rule("这个词不存在", "X")])
        self.assertEqual(s["replaced"], [])
        self.assertEqual(s["no_hit"], 2)
        # 只有报告和 manifest 的位置：产物目录里不该有 docx
        produced = [n for n in os.listdir(self.out_root) if n.endswith(".docx")]
        self.assertEqual(produced, [])

    def test_doc这类二进制明确列进不支持_绝不静默跳过(self):
        with open(os.path.join(self.src_root, "旧件.doc"), "wb") as f:
            f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 200)  # OLE 魔数
        s = batch.run(self.src_root, self.out_root, self.rules)
        self.assertEqual(len(s["unsupported"]), 1)
        self.assertIn("旧件.doc", s["report"])
        self.assertIn("这版不支持", s["report"])
        # 说了不算，报告里那条得能在报告文本里查到原因
        self.assertIn(".doc", s["unsupported"][0]["reason"])

    def test_加密件和坏包进跳过清单_且没有半成品(self):
        enc = os.path.join(self.src_root, "加密码.docx")
        with zipfile.ZipFile(enc, "w") as z:
            z.writestr("EncryptedPackage", b"\x00" * 64)
            z.writestr("word/document.xml", "<w:t>%s</w:t>" % TERM)
        broken = os.path.join(self.src_root, "假docx.docx")
        with open(broken, "wb") as f:
            f.write(b"this is not a zip")
        s = batch.run(self.src_root, self.out_root, self.rules)
        names = {x["file"] for x in s["skipped"]}
        self.assertEqual(names, {"加密码.docx", "假docx.docx"})
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "加密码.docx")))
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "假docx.docx")))
        for x in s["skipped"]:
            self.assertIn(x["file"], s["report"])

    def test_Word临时文件和无关文件不碰(self):
        with open(os.path.join(self.src_root, "~$甲.docx"), "wb") as f:
            f.write(b"owner")
        with open(os.path.join(self.src_root, "说明.txt"), "w", encoding="utf-8") as f:
            f.write(TERM)
        s = batch.run(self.src_root, self.out_root, self.rules)
        self.assertNotIn("~$甲.docx", [x["file"] for x in s["replaced"]])
        self.assertEqual(s["ignored"], 1)
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "说明.txt")))
        # txt 里那个词没被改（它压根不在处理范围）
        with open(os.path.join(self.src_root, "说明.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), TERM)

    def test_报告默认只在内存_要落盘得明说(self):
        """往用户刚选的目录里凭空多一个 .md 是脏的；界面直接渲染 s["report"]，不需要文件。"""
        s = batch.run(self.src_root, self.out_root, self.rules)
        self.assertTrue(s["report"])
        self.assertIsNone(s["report_path"])
        self.assertEqual([n for n in os.listdir(self.out_root) if n.endswith(".md")], [])

    def test_报告里不含文档正文(self):
        """报告是要拿去截图发群的，它不该变成第二份泄密源。

        规则表那一栏是用户自己输入的查找/替换串，不算正文；所以查一个只存在于
        文档正文里、规则里没有的哨兵串。
        """
        s = batch.run(self.src_root, self.out_root, self.rules, write_report=True)
        self.assertNotIn(SENTINEL, s["report"])
        self.assertNotIn("抬头", s["report"])
        with open(s["report_path"], encoding="utf-8") as f:
            report_on_disk = f.read()
        self.assertNotIn(SENTINEL, report_on_disk)


class TestRootGuards(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="docreplace_roots_")
        self.root = os.path.join(self.tmp, "a")
        os.makedirs(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_输出目录和源目录同一个_拒绝(self):
        self.assertIn("同一个", batch.check_roots(self.root, self.root))

    def test_输出目录在源目录里面_拒绝(self):
        self.assertIn("不能放在源目录里面", batch.check_roots(
            self.root, os.path.join(self.root, "b")))

    def test_源目录在输出目录里面_拒绝(self):
        inner = os.path.join(self.tmp, "outer", "a")
        os.makedirs(inner)
        self.assertIn("自我叠加", batch.check_roots(inner, os.path.join(self.tmp, "outer")))

    def test_并列目录_放行(self):
        self.assertEqual(batch.check_roots(
            self.root, os.path.join(self.tmp, "b")), "")

    def test_源目录不存在_拒绝(self):
        self.assertIn("不存在", batch.check_roots(os.path.join(self.tmp, "ghost"),
                                                os.path.join(self.tmp, "b")))

    def test_run_被拒时不落一个字(self):
        s = batch.run(self.root, self.root, [core.Rule(TERM, NEW)])
        self.assertEqual(s["status"], "rejected")
        self.assertEqual(os.listdir(self.root), [])


class TestUndo(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="docreplace_undo_")
        self.src_root = os.path.join(self.tmp, "docs")
        self.out_root = os.path.join(self.tmp, "out")
        os.makedirs(os.path.join(self.src_root, "子目录"))
        doc_with(os.path.join(self.src_root, "甲.docx"), SENTINEL)
        doc_with(os.path.join(self.src_root, "子目录", "乙.docx"), SENTINEL)
        self.s = batch.run(self.src_root, self.out_root, [core.Rule(TERM, NEW)],
                           write_report=True)
        self.manifest = self.s["manifest_path"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_manifest记着两侧字节指纹(self):
        self.assertTrue(os.path.exists(self.manifest))
        with open(self.manifest, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(len(data["items"]), 2)
        for it in data["items"]:
            self.assertEqual(len(it["src_sha256"]), 64)
            self.assertEqual(len(it["dst_sha256"]), 64)
            self.assertNotEqual(it["src_sha256"], it["dst_sha256"])
        self.assertTrue(self.s["report_path"].endswith(".md"))

    def test_撤销删掉本次产物_原件与报告和manifest都留着(self):
        u = batch.undo(self.manifest)
        self.assertEqual(len(u["deleted"]), 2)
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "甲.docx")))
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "子目录", "乙.docx")))
        self.assertEqual(snapshot(self.src_root).keys(), {"甲.docx",
                                                          os.path.join("子目录", "乙.docx")})
        remaining = os.listdir(self.out_root)
        self.assertTrue(any(n.startswith("docreplace_report_") for n in remaining))
        self.assertTrue(any(n.startswith("docreplace_manifest_") for n in remaining))

    def test_撤销只删字节相符的_被人改过的不敢删(self):
        dst = os.path.join(self.out_root, "甲.docx")
        with open(dst, "ab") as f:
            f.write(b"tampered")
        u = batch.undo(self.manifest)
        self.assertEqual([x["file"] for x in u["kept"]], ["甲.docx"])
        self.assertTrue(os.path.exists(dst))
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "子目录", "乙.docx")))

    def test_产物已经不在了就报不动_不报错(self):
        os.remove(os.path.join(self.out_root, "甲.docx"))
        u = batch.undo(self.manifest)
        self.assertEqual(len(u["kept"]), 1)
        self.assertIn("不在了", u["kept"][0]["why"])

    def test_撤销后空掉的镜像目录收掉_但输出目录本身不动(self):
        batch.undo(self.manifest)
        self.assertTrue(os.path.isdir(self.out_root))
        self.assertFalse(os.path.exists(os.path.join(self.out_root, "子目录")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
