# -*- coding: utf-8 -*-
"""配置记忆与「从文本里抠链接」的回归测试。运行：python tests/test_input.py

这部分逻辑很小，但错一次就是「记不住目录」或「把无关文本当链接」，
用户每次启动都要重选一遍，属于体感最明显的一类 bug，所以单独钉住。
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

import settings  # noqa: E402


class SettingsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ghdl_cfg_")
        self.old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.tmp

    def tearDown(self):
        if self.old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self.old
        for root, dirs, files in os.walk(self.tmp, topdown=False):
            for f in files:
                os.remove(os.path.join(root, f))
            for d in dirs:
                os.rmdir(os.path.join(root, d))
        os.rmdir(self.tmp)

    def test_defaults_when_missing(self):
        cfg = settings.load()
        self.assertEqual(cfg["last_dir"], "")
        self.assertIs(cfg["clipboard_watch"], True)

    def test_roundtrip(self):
        self.assertTrue(settings.save(last_dir=r"D:\Users\Mu\Downloads"))
        cfg = settings.load()
        self.assertEqual(cfg["last_dir"], r"D:\Users\Mu\Downloads")

    def test_merge_keeps_other_keys(self):
        settings.save(last_dir=r"D:\A")
        settings.save(clipboard_watch=False)
        cfg = settings.load()
        self.assertEqual(cfg["last_dir"], r"D:\A")
        self.assertIs(cfg["clipboard_watch"], False)

    def test_unknown_keys_ignored(self):
        settings.save(last_dir=r"D:\B")
        path = settings.config_path()
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        data["evil"] = 1
        data["clipboard_watch"] = "false"        # 类型被改坏
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        cfg = settings.load()
        self.assertNotIn("evil", cfg)
        self.assertIs(cfg["clipboard_watch"], True)   # 回落默认值，不是字符串

    def test_corrupt_file_falls_back(self):
        path = settings.config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{ 这不是 json")
        cfg = settings.load()
        self.assertEqual(cfg["last_dir"], "")

    def test_config_path_under_appdata(self):
        self.assertTrue(settings.config_path().startswith(self.tmp))

    def test_bom_tolerated(self):
        """记事本/PowerShell 存的 UTF-8 常带 BOM，不能被当成坏文件。"""
        settings.save(last_dir=r"D:\WithBom")
        path = settings.config_path()
        with open(path, "rb") as fh:
            raw = fh.read()
        with open(path, "wb") as fh:
            fh.write(b"\xef\xbb\xbf" + raw)
        self.assertEqual(settings.load()["last_dir"], r"D:\WithBom")


class PickUrlTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            import ui
        except Exception as exc:                  # 无 tkinter 的环境直接跳过
            raise unittest.SkipTest("ui 不可导入：%s" % exc)
        cls.pick = staticmethod(ui._pick_github_url)

    def test_plain_release_url(self):
        u = "https://github.com/a/b/releases/download/v1/app.exe"
        self.assertEqual(self.pick(u), u)

    def test_url_with_surrounding_text(self):
        text = "下载地址：https://github.com/a/b/releases/download/v1/app.exe 拿去用"
        self.assertEqual(self.pick(text),
                         "https://github.com/a/b/releases/download/v1/app.exe")

    def test_wrapped_in_quotes_and_brackets(self):
        text = "「https://github.com/x/y/releases/download/v2/z.zip」"
        self.assertEqual(self.pick(text),
                         "https://github.com/x/y/releases/download/v2/z.zip")

    def test_mirror_prefix_recognized(self):
        u = "https://ghfast.top/https://github.com/a/b/releases/download/v1/app.exe"
        self.assertEqual(self.pick(u), u)

    def test_raw_file(self):
        u = "https://raw.githubusercontent.com/a/b/main/README.md"
        self.assertEqual(self.pick(u), u)

    def test_non_github_rejected(self):
        self.assertIsNone(self.pick("https://www.example.com/file.zip"))

    def test_empty_and_garbage(self):
        self.assertIsNone(self.pick(""))
        self.assertIsNone(self.pick("随便一段没有链接的文字"))

    def test_picks_first_of_several(self):
        text = ("https://gitlab.com/a/b https://github.com/one/two/releases/download/v1/x.exe "
                "https://github.com/three/four/releases/download/v1/y.exe")
        self.assertEqual(self.pick(text),
                         "https://github.com/one/two/releases/download/v1/x.exe")


if __name__ == "__main__":
    unittest.main(verbosity=2)
