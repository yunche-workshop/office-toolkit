# -*- coding: utf-8 -*-
"""
仓库首页（README.md）和仓库实际内容的一致性检查。

为什么要有这个文件：2026-10-10 我把首页的「图片转 PDF」改成"源码和下载还没进仓库"，
依据是上一轮会话留下的旧记忆——实际上那个 agent 已经把源码提交了（8b4e33a）、
Release 也发了。首页写错不是排版问题，是**当着访客撒谎**：点不到的链接、
不存在的下载按钮、以及"这个工具还没做完"这种劝退的话。

人不盯第二遍，所以让脚本每次跑测试时把首页当代码读一遍。

跑法（不需要装任何东西，仓库根目录下）：
    PYTHONPATH= python -m unittest discover -s tests -p "test_*.py"
"""

import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")
TOOLS = os.path.join(ROOT, "tools")


def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _tool_dirs():
    out = []
    for name in sorted(os.listdir(TOOLS)):
        p = os.path.join(TOOLS, name)
        if os.path.isdir(p) and not name.startswith(("_", ".")) \
                and os.path.exists(os.path.join(p, "src", "core.py")):
            out.append(name)
    return out


def _version_of(tool):
    m = re.search(r'^VERSION\s*=\s*["\']([^"\']+)',
                  _text(os.path.join(TOOLS, tool, "src", "core.py")), re.M)
    return m.group(1) if m else None


def _table_rows(header_kw):
    """按表头关键字找出某张表，返回它数据行的单元格列表。"""
    lines = _text(README).splitlines()
    rows, inside = [], False
    for i, ln in enumerate(lines):
        if ln.startswith("|") and header_kw in ln:
            inside = True
            continue
        if inside:
            if not ln.startswith("|"):
                inside = False
                continue
            if set(ln.replace("|", "").strip()) <= set("-: "):
                continue          # 分隔行
            rows.append([c.strip() for c in ln.strip().strip("|").split("|")])
    return rows


def _tracked(rel):
    """git 里有没有这个路径。没 git 就当"查不了"，不当"没入库"。"""
    try:
        r = subprocess.run(["git", "-C", ROOT, "ls-files", "--", rel],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError):
        return None
    if r.returncode != 0:
        return None
    return bool(r.stdout.decode("utf-8", "replace").strip())


class TestHomepage(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not os.path.isdir(TOOLS):
            raise unittest.SkipTest("不在 monorepo 根目录，首页检查跳过")
        cls.text = _text(README)

    # ---- 清单表 ----

    def test_every_tool_in_the_repo_has_a_row(self):
        listed = set()
        for cells in _table_rows("状态"):
            m = re.search(r"\]\((?:\./)?tools/([\w-]+)/?\)", cells[0])
            if m:
                listed.add(m.group(1))
        for tool in _tool_dirs():
            self.assertIn(tool, listed,
                          "%s 在仓库里但没有首页行 = 访客根本不知道它存在" % tool)

    def test_no_tool_row_is_unlinked(self):
        """
        清单行没链接通常是因为"以为还没入库"。真没入库就别写进行，
        写了又不敢点，比空着更可疑。
        """
        for cells in _table_rows("状态"):
            self.assertIn("](", cells[0],
                          "首页清单里有工具没挂上它自己那篇 README：%s" % cells[0])

    def test_status_version_matches_the_kernel(self):
        for cells in _table_rows("状态"):
            m = re.search(r"\]\((?:\./)?tools/([\w-]+)/?\)", cells[0])
            if not m:
                continue
            v = _version_of(m.group(1))
            self.assertIsNotNone(v, "%s 的 core.py 里找不到 VERSION" % m.group(1))
            self.assertIn("v" + v, cells[-1],
                          "%s：首页写的是「%s」，内核 VERSION 是 %s"
                          % (m.group(1), cells[-1], v))

    def test_status_claims_are_true(self):
        """写着"可下载"就得真的入库了；写着"没入库"就得真的没入库。"""
        for cells in _table_rows("状态"):
            m = re.search(r"\]\((?:\./)?tools/([\w-]+)/?\)", cells[0])
            if not m:
                continue
            tool, status = m.group(1), cells[-1]
            tracked = _tracked("tools/%s/src/core.py" % tool)
            if tracked is None:
                continue                      # 没 git，查不了就不冤枉人
            if "可下载" in status:
                self.assertTrue(tracked, "%s 首页说可下载，但源码压根没提交" % tool)
            if "还没进仓库" in status or "待入库" in status:
                self.assertFalse(tracked,
                                 "%s 其实早入库了，首页还写着没入库" % tool)

    # ---- 下载表 ----

    def test_download_table_covers_every_tool(self):
        rows = _table_rows("下载")
        self.assertGreaterEqual(len(rows), len(_tool_dirs()),
                                "下载表比工具数少 = 有工具没给下载入口")
        for cells in rows:
            m = re.search(r"\]\((?:\./)?tools/([\w-]+)/?\)", cells[0])
            self.assertIsNotNone(m, "下载表某行没工具链接：%s" % cells)
            tool, ver = m.group(1), _version_of(m.group(1))
            self.assertIn("releases/tag/%s-v%s" % (tool, ver), cells[-1],
                          "%s 的下载链接 tag 对不上（应为 %s-v%s）"
                          % (tool, tool, ver))

    # ---- 链接和图片 ----

    def test_every_relative_link_resolves(self):
        seen = 0
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", self.text):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            seen += 1
            p = os.path.join(ROOT, target.replace("\\", "/"))
            self.assertTrue(os.path.exists(p), "首页有死链：%s" % target)
        self.assertGreater(seen, 4, "一条相对链接都没扫到 = 正则在空跑")

    def test_every_embedded_image_exists_and_is_in_git(self):
        refs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", self.text)
        refs += re.findall(r'<img[^>]+src="([^"]+)"', self.text)
        refs = [r for r in refs if not r.startswith(("http://", "https://"))]
        self.assertGreaterEqual(len(refs), 3, "首页一张截图都没嵌，访客只能靠想象")
        for r in refs:
            p = os.path.join(ROOT, r)
            self.assertTrue(os.path.exists(p), "首页引了张不存在/没拷进来的图：%s" % r)
            self.assertGreater(os.path.getsize(p), 1024, "图小得不像真截图：%s" % r)
            if _tracked(r) is False:
                self.fail("%s 本地有、git 里没有 —— 推上去就是裂图，先 git add" % r)

    # ---- 卖点的话不能说满 ----

    def test_offline_claim_survives(self):
        """首页最主要的差异化就是"不联网"，别让一次编辑把它丢了。"""
        for kw in ("零依赖", "不联网", "MIT"):
            self.assertIn(kw, self.text, "首页把「%s」弄丢了" % kw)
        self.assertGreaterEqual(len(_table_rows("结论")), 6,
                                "内网可用性评分卡缩水了")


if __name__ == "__main__":
    unittest.main(verbosity=2)
