# -*- coding: utf-8 -*-
"""
test_core.py —— 周报簿内核自测（不碰界面：python tests/test_core.py）

覆盖四块，每块都是"错了会坑到交上去的周报"的地方：
  1. 日期与周：写错的日期 = 记到别人那一周；跨年周 = 周一到周日被劈开
  2. 数据层：类别校验、改动往返、删除可撤销、"待结转"语义
  3. 拼装：模板不静默丢栏、**工具一个字都不替用户编**
  4. 输出：docx/xlsx 用标准库自己读回逐字比对，特殊字符与中文文件名不烂
"""

import os
import sys
import shutil
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "src"))

import core   # noqa: E402
import ooxml  # noqa: E402


class TempCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wl-test-")
        self.db = os.path.join(self.dir, "ledger.sqlite")
        self.con = core.connect(self.db)
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.out)

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.dir, ignore_errors=True)


# ================================ 1 日期与周 ================================

class TestDateWeek(unittest.TestCase):

    def test_norm_day_accepts_common_spellings(self):
        for raw in ("2026-10-05", "2026/10/5", "2026.10.05", "20261005", " 2026-10-05 "):
            self.assertEqual(core.norm_day(raw), "2026-10-05", raw)

    def test_norm_day_rejects_garbage_in_chinese(self):
        for bad in ("今天", "2026-13-01", "2026-02-30", "", "26-10-05"):
            with self.assertRaises(ValueError) as cm:
                core.norm_day(bad)
            self.assertIn("日期", str(cm.exception))

    def test_leap_day_ok_but_wrong_century_not(self):
        self.assertEqual(core.norm_day("2028-02-29"), "2028-02-29")
        with self.assertRaises(ValueError):
            core.norm_day("2026-02-29")

    def test_week_bounds_are_monday_to_sunday(self):
        mon, sun, tag = core.week_of("2026-10-11")   # 周日
        self.assertEqual(mon.weekday(), 0)
        self.assertEqual(sun.weekday(), 6)
        self.assertEqual((mon.strftime("%Y-%m-%d"), sun.strftime("%Y-%m-%d")),
                         ("2026-10-05", "2026-10-11"))
        self.assertTrue(tag.startswith("2026-W"))

    def test_year_boundary_week_does_not_split(self):
        """跨年那一周最容易被写成 12-31|01-01 两个桶 —— 一旦劈开，周报就少半周。"""
        a = core.week_of("2026-12-31")[2]
        b = core.week_of("2027-01-01")[2]
        self.assertEqual(a, b)
        self.assertEqual(core.week_of("2026-12-31")[0], core.week_of("2027-01-01")[0])

    def test_week_label_readable(self):
        self.assertEqual(core.week_label("2026-10-08"),
                         core.week_of("2026-10-08")[2] + "（10-05 至 10-11）")

    def test_hours_bounds(self):
        self.assertEqual(core.norm_hours(""), 0.0)
        self.assertEqual(core.norm_hours("4"), 4.0)
        self.assertEqual(core.norm_hours("1.25"), 1.25)
        for bad in ("-1", "24.5", "半天"):
            with self.assertRaises(ValueError):
                core.norm_hours(bad)


# ================================ 2 数据层 ================================

class TestDataLayer(TempCase):

    def test_second_open_keeps_rows_and_config(self):
        core.add_entry(self.con, "2026-10-06", "变更", "升级核心系统")
        self.con.close()
        con2 = core.connect(self.db)
        self.assertEqual(len(core.entries_in_week(con2, "2026-10-08")), 1)
        self.assertEqual(core.template(con2), core.DEFAULT_TEMPLATE)
        con2.close()
        self.con = con2

    def test_empty_text_and_unknown_category_are_refused(self):
        with self.assertRaises(ValueError):
            core.add_entry(self.con, "2026-10-06", "变更", "   ")
        with self.assertRaises(ValueError) as cm:
            core.add_entry(self.con, "2026-10-06", "摸鱼", "写点东西")
        self.assertIn("摸鱼", str(cm.exception))

    def test_future_day_is_refused(self):
        import datetime as dt
        far = (dt.date.today() + dt.timedelta(days=30)).strftime("%Y-%m-%d")
        with self.assertRaises(ValueError):
            core.add_entry(self.con, far, "其他", "还没发生的事")

    def test_changing_category_list_does_not_eat_history(self):
        """类别不做外键：删掉一个类别不能把已经记过的条目一起删了。"""
        core.add_entry(self.con, "2026-10-06", "学习", "读了灾备手册")
        core.set_config(self.con, "categories",
                       __import__("json").dumps(["变更", "故障"], ensure_ascii=False))
        self.assertEqual(len(core.entries_in_week(self.con, "2026-10-08")), 1)
        self.assertEqual(core.entries_in_week(self.con, "2026-10-08")[0]["category"], "学习")

    def test_update_rejects_unknown_field_and_empty_text(self):
        eid = core.add_entry(self.con, "2026-10-06", "变更", "升级")
        with self.assertRaises(ValueError):
            core.update_entry(self.con, eid, password="x")
        with self.assertRaises(ValueError):
            core.update_entry(self.con, eid, text="  ")
        self.assertTrue(core.update_entry(self.con, eid, hours="2.5", coord="要业务方配合"))
        row = core.entry_by_id(self.con, eid)
        self.assertEqual((row["hours"], row["coord"]), (2.5, "要业务方配合"))

    def test_delete_then_restore_is_lossless(self):
        eid = core.add_entry(self.con, "2026-10-07", "故障", "内存告警",
                             detail="重启恢复", system="影像平台", hours="0.5",
                             coord="需要厂商给补丁包")
        before = dict(core.entry_by_id(self.con, eid))
        self.assertTrue(core.delete_entry(self.con, eid))
        self.assertIsNone(core.entry_by_id(self.con, eid))
        self.assertTrue(core.restore_entry(self.con, eid))
        after = dict(core.entry_by_id(self.con, eid))
        self.assertEqual(before, after)
        self.assertFalse(core.delete_entry(self.con, 99999))

    def test_exported_marks_drive_carry_over(self):
        a = core.add_entry(self.con, "2026-10-06", "变更", "上周的活")
        self.con.close()
        self.con = core.connect(self.db)
        core.mark_exported(self.con, [a], "2026-W40")
        self.assertEqual(core.unexported_entries(self.con, "2026-10-12"), [])
        b = core.add_entry(self.con, "2026-10-06", "巡检", "忘了交的")
        left = core.unexported_entries(self.con, "2026-10-12")
        self.assertEqual([r["id"] for r in left], [b])


# ================================ 3 拼装 ================================

class TestAssemble(TempCase):

    def test_unknown_source_raises_instead_of_dropping_the_section(self):
        """模板写错就报错。静默丢一栏 = 交上去才发现少了一块。"""
        core.set_config(self.con, "template",
                        __import__("json").dumps(
                            [{"title": "一、乱写的", "source": "entrys"}], ensure_ascii=False))
        with self.assertRaises(ValueError) as cm:
            core.assemble(self.con, "2026-10-08")
        self.assertIn("entrys", str(cm.exception))

    def test_group_by_category_keeps_first_seen_order_and_restarts_numbering(self):
        core.add_entry(self.con, "2026-10-08", "故障", "甲")
        core.add_entry(self.con, "2026-10-06", "变更", "乙")
        core.add_entry(self.con, "2026-10-09", "故障", "丙")
        data = core.assemble(self.con, "2026-10-08")
        items = data["sections"][0]["items"]
        self.assertEqual([i["text"] for i in items], ["乙", "甲", "丙"])
        self.assertEqual([i["prefix"] for i in items], ["【变更】", "【故障】", "【故障】"])

    def test_issues_section_uses_the_separate_coord_sentence(self):
        """「二、存在问题」用的是另写的一句协调事项，不是把原事项再抄一遍。"""
        core.add_entry(self.con, "2026-10-06", "变更", "正常的活")
        core.add_entry(self.con, "2026-10-07", "故障", "内存告警",
                       coord="内存条备件要到货才换得了")
        core.add_entry(self.con, "2026-10-08", "巡检", "没协调事项的活", coord="   ")
        data = core.assemble(self.con, "2026-10-08")
        texts = [i["text"] for i in data["sections"][1]["items"]]
        self.assertEqual(texts, ["内存条备件要到货才换得了"])
        body = core.to_text(data)
        self.assertEqual(body.count("内存告警"), 1)   # 只在"本周工作"里出现一次
        self.assertEqual(body.count("内存条备件要到货才换得了"), 1)

    def test_plans_section_lists_only_open(self):
        p1 = core.add_plan(self.con, "跟进内存变更", due="2026-10-14", need="厂商")
        core.add_plan(self.con, "已经做完的旧计划")
        core.close_plan(self.con, 2)
        data = core.assemble(self.con, "2026-10-08")
        items = data["sections"][2]["items"]
        self.assertEqual([i["text"] for i in items], ["跟进内存变更"])
        self.assertEqual(items[0]["due"], "2026-10-14")

    def test_tool_never_invents_content(self):
        """最重要的一条：导出文本里除了我录的字、栏目名和编号，不能多出任何句子。"""
        core.add_entry(self.con, "2026-10-06", "变更", "只写了这一句")
        txt = core.to_text(core.assemble(self.con, "2026-10-08", reporter="穆"))
        self.assertEqual(txt.count("只写了这一句"), 1)
        for invented in ("顺利完成", "无", "良好", "按计划", "基本"):
            self.assertNotIn(invented, txt)
        self.assertEqual([ln for ln in txt.splitlines() if ln.strip().endswith("。")], [])

    def test_empty_section_says_so_instead_of_hiding(self):
        txt = core.to_text(core.assemble(self.con, "2026-10-08"))
        self.assertIn("确实没有内容", txt)
        self.assertTrue(core.assemble(self.con, "2026-10-08")["empty"])

    def test_manual_section_and_none_source(self):
        core.set_config(self.con, "template", __import__("json").dumps(
            [{"title": "一、本周", "source": "manual"}, {"title": "二、空", "source": "none"}],
            ensure_ascii=False))
        data = core.assemble(self.con, "2026-10-08", manual=["手敲的一条"])
        self.assertEqual([i["text"] for i in data["sections"][0]["items"]], ["手敲的一条"])
        self.assertEqual(data["sections"][1]["items"], [])

    def test_by_category_on_a_source_without_category_does_not_crash(self):
        """计划条目没有"类别"字段，模板勾了按类别分组也不能炸 —— 归到未分类。"""
        core.add_plan(self.con, "跟进内存变更")
        core.set_config(self.con, "template", __import__("json").dumps(
            [{"title": "三、下周计划", "source": "plans", "by_category": True}],
            ensure_ascii=False))
        data = core.assemble(self.con, "2026-10-08")
        self.assertEqual([i["prefix"] for i in data["sections"][0]["items"]], ["【未分类】"])

    def test_repeat_candidate_flags_copy_paste(self):
        core.add_entry(self.con, "2026-09-30", "巡检", "完成工作日例行巡检 5 次")
        hits = core.repeat_candidates(self.con, "完成工作日例行巡检 5 次", "2026-10-08")
        self.assertTrue(hits and hits[0][1] >= 0.9)
        self.assertEqual(core.repeat_candidates(self.con, "完全无关的另外的事情", "2026-10-08"), [])

    def test_entries_outside_the_week_are_not_pulled_in(self):
        core.add_entry(self.con, "2026-10-04", "变更", "上周日的")   # 上周日
        core.add_entry(self.con, "2026-10-05", "变更", "本周一的")
        core.add_entry(self.con, "2026-10-12", "变更", "下周的")
        data = core.assemble(self.con, "2026-10-08")
        self.assertEqual([i["text"] for i in data["sections"][0]["items"]], ["本周一的"])


# ================================ 4 输出 ================================

class TestOutput(TempCase):

    def _seed(self):
        core.add_entry(self.con, "2026-10-06", "变更", "A&B <核心> 升级 \"引用\" 单引号'")
        core.add_entry(self.con, "2026-10-07", "故障", "内存告警", system="影像平台",
                       hours="0.5", coord="要厂商配合停机")
        core.add_plan(self.con, "跟进变更", due="2026-10-14")

    def test_docx_roundtrip_paragraph_by_paragraph(self):
        self._seed()
        path, data = core.export_docx(self.con, self.out, "2026-10-08", reporter="穆")
        got = ooxml.docx_paragraphs(path)
        want = [(ooxml.DOCX_STYLE_OF[k], t) for k, t in data["blocks"]]
        self.assertEqual(got, want)
        texts = "\n".join(t for _, t in got)
        self.assertIn('A&B <核心> 升级 "引用" 单引号\'', texts)
        self.assertIn("汇报期间：", texts)

    def test_xlsx_roundtrip_three_sheets(self):
        self._seed()
        path, data = core.export_xlsx(self.con, self.out, "2026-10-08")
        self.assertEqual(list(ooxml.read_package(path).keys())[:1], ["[Content_Types].xml"])
        head1 = ooxml.sheet_cells(path, 1)
        self.assertEqual(head1[0], data["detail_header"])
        self.assertEqual(head1[1][2], 'A&B <核心> 升级 "引用" 单引号\'')
        head2 = ooxml.sheet_cells(path, 2)
        self.assertEqual(head2[0], data["plan_header"])
        self.assertEqual(head2[1][1], "跟进变更")
        stat = ooxml.sheet_cells(path, 3)
        self.assertEqual(sorted(r[0] for r in stat[1:]), ["变更", "故障"])

    def test_no_overwrite_of_existing_report(self):
        self._seed()
        p1, _ = core.export_docx(self.con, self.out, "2026-10-08")
        p2, _ = core.export_docx(self.con, self.out, "2026-10-08")
        self.assertNotEqual(p1, p2)
        self.assertTrue(os.path.exists(p1) and os.path.exists(p2))
        self.assertEqual(len(ooxml.docx_paragraphs(p1)), len(ooxml.docx_paragraphs(p2)))

    def test_export_is_reproducible_bytes(self):
        """同样的条目 + 同样的模板 = 同样的字节，别人自己打包也能核对。"""
        self._seed()
        d1 = os.path.join(self.dir, "d1"); os.makedirs(d1)
        d2 = os.path.join(self.dir, "d2"); os.makedirs(d2)
        p1, _ = core.export_docx(self.con, d1, "2026-10-08")
        core.mark_exported(self.con, [], "重置用")
        p2, _ = core.export_docx(self.con, d2, "2026-10-08")
        with open(p1, "rb") as fh1, open(p2, "rb") as fh2:
            self.assertEqual(fh1.read(), fh2.read())

    def test_chinese_output_dir_and_filename(self):
        self._seed()
        d = os.path.join(self.dir, "导出 目录（测试）")
        os.makedirs(d)
        p, _ = core.export_docx(self.con, d, "2026-10-08")
        self.assertTrue(os.path.exists(p))
        with zipfile.ZipFile(p) as z:
            self.assertIsNone(z.testzip())

    def test_txt_export_is_utf8_crlf_and_content_free_of_invention(self):
        self._seed()
        p, _ = core.export_txt(self.con, self.out, "2026-10-08", reporter="穆")
        with open(p, "rb") as fh:
            raw = fh.read()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\xef\xbb\xbf", raw)      # 不带 BOM：贴进 OA 时 BOM 会变成乱码首字符
        body = raw.decode("utf-8")
        self.assertIn("跟进变更", body)
        self.assertEqual(body.count("内存告警"), 1)

    def test_bad_block_kind_is_refused_not_silently_written(self):
        with self.assertRaises(ValueError):
            ooxml.docx_document_xml([("xxx", "内容")])
        with self.assertRaises(ValueError):
            ooxml.build_docx(os.path.join(self.out, "空.docx"), [])

    def test_col_name_covers_the_Z_AA_boundary(self):
        self.assertEqual(ooxml.col_name(1), "A")
        self.assertEqual(ooxml.col_name(26), "Z")
        self.assertEqual(ooxml.col_name(27), "AA")
        self.assertEqual(ooxml.col_name(52), "AZ")
        self.assertEqual(ooxml.col_name(53), "BA")

    def test_sheet_validation_catches_mismatched_widths_and_dup_names(self):
        with self.assertRaises(ValueError):
            ooxml.build_xlsx(os.path.join(self.out, "x.xlsx"),
                             [("表", ["A", "B"], [["1"]], [10])])
        with self.assertRaises(ValueError):
            ooxml.build_xlsx(os.path.join(self.out, "x.xlsx"),
                             [("同名", ["A"], [["1"]], [10]), ("同名", ["A"], [], [10])])
        with self.assertRaises(ValueError):
            ooxml.sheet_xml(["A"], [["1", "2"]], [10])   # 数据行超出表头列数


if __name__ == "__main__":
    unittest.main(verbosity=2)
