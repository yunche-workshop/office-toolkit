# -*- coding: utf-8 -*-
"""
错误分类的回归测试。

背景：v2.0.0 把 urllib 抛出的 HTTPError 一律当成"通道故障"，于是源文件
404 会被报成「所有下载通道都不可用」，用户白白去折腾代理和镜像。
v2.1 起把 404/410 识别为源端确定性结论，并单独给出核对链接的指引。
"""
from __future__ import annotations

import http.server
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
import core  # noqa: E402


class Handler(http.server.BaseHTTPRequestHandler):
    hits: dict[str, int] = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        Handler.hits[path] = Handler.hits.get(path, 0) + 1
        if path == "/ok":
            body = b"hello-diagnose"
            self.send_response(206)
            self.send_header("Content-Range", "bytes 0-%d/%d" % (len(body) - 1, len(body)))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/gone":
            self.send_error(404, "Not Found")
        elif path == "/denied":
            self.send_error(403, "Forbidden")
        else:
            self.send_error(500, "Internal Error")


def setUpModule():
    Handler.hits = {}
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    globals()["_srv"] = srv
    globals()["_base"] = "http://127.0.0.1:%d" % srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()


def tearDownModule():
    _srv.shutdown()
    _srv.server_close()


def ev(*args, **kwargs):
    pass


class TestCategories(unittest.TestCase):
    def test_code_category(self):
        self.assertEqual(core._code_category(404), "gone")
        self.assertEqual(core._code_category(410), "gone")
        self.assertEqual(core._code_category(451), "gone")
        self.assertEqual(core._code_category(403), "denied")
        self.assertEqual(core._code_category(429), "denied")
        self.assertEqual(core._code_category(502), "network")
        self.assertEqual(core._code_category(418), "other")

    def test_probe_captures_404_as_gone(self):
        ch = core.Channel("本地", "", False, False, 3.0)
        p = core._probe(ch, _base + "/gone")
        self.assertFalse(p.ok)
        self.assertEqual(p.status, 404)
        self.assertEqual(p.category, "gone")

    def test_probe_ok(self):
        ch = core.Channel("本地", "", False, False, 3.0)
        p = core._probe(ch, _base + "/ok")
        self.assertTrue(p.ok)
        self.assertTrue(p.supports_range)
        self.assertEqual(p.total, 14)


class TestDiagnose(unittest.TestCase):
    def _probe(self, path, name, proxy=False):
        ch = core.Channel(name, "", proxy, False, 3.0)
        return core._probe(ch, _base + path)

    def test_only_timeouts_gives_network_advice(self):
        p = core.Probe(core.Channel("直连", "", False, False, 3.0), False,
                       error="TimeoutError: timed out", category="network")
        msg = core._diagnose([p])
        self.assertIn("所有下载通道都不可用", msg)
        self.assertIn("跟随系统代理", msg)
        self.assertNotIn("源文件不可访问", msg)

    def test_404_gives_link_advice(self):
        gone = self._probe("/gone", "ghfast.top")
        net = core.Probe(core.Channel("直连", "", False, False, 3.0), False,
                         error="TimeoutError: timed out", category="network")
        msg = core._diagnose([gone, net])
        self.assertIn("源文件不可访问", msg)
        self.assertIn("HTTP 404", msg)
        self.assertIn("链接是否复制完整", msg)
        self.assertIn("通道诊断", msg)

    def test_403_is_not_treated_as_missing_file(self):
        denied = self._probe("/denied", "ghproxy.net")
        msg = core._diagnose([denied])
        self.assertIn("所有下载通道都不可用", msg)
        self.assertIn("镜像拒绝 / 限流", msg)
        self.assertNotIn("源文件不可访问", msg)


class TestRaceRounds(unittest.TestCase):
    def test_fallback_proxy_round_wins(self):
        """第一轮全挂时，应再试一轮系统代理通道并采纳成功结果。"""
        Handler.hits.clear()
        primary = [core.Channel("主轮", "", False, False, 3.0)]
        fallback = [core.Channel("代理轮", "", True, False, 3.0)]
        # 用一个假的 opener 让主轮必失败、代理轮必成功，不依赖真实代理
        def fake_probe(ch, origin):
            if ch.follow_proxy:
                return core.Probe(ch, True, 0.1, 14, True, category="ok")
            return core.Probe(ch, False, 0.1,
                              error="TimeoutError: timed out", category="network")
        orig = core._probe
        core._probe = fake_probe
        try:
            win = core.race(primary + fallback, "http://example.invalid/f",
                            ev, threading.Event())
        finally:
            core._probe = orig
        self.assertTrue(win.ok)
        self.assertTrue(win.channel.follow_proxy)

    def test_two_404_skip_proxy_round(self):
        """多个通道一致确认 404 时不再浪费一轮代理重试。"""
        seen = []

        def fake_probe(ch, origin):
            seen.append(ch.label())
            return core.Probe(ch, False, 0.05, error="HTTP 404",
                              status=404, category="gone")

        orig = core._probe
        core._probe = fake_probe
        try:
            chans = [core.Channel("A", "", False, False, 3.0),
                     core.Channel("B", "", False, False, 3.0),
                     core.Channel("A-proxy", "", True, False, 3.0)]
            with self.assertRaises(core.DownloadError) as ctx:
                core.race(chans, "http://example.invalid/f", ev, threading.Event())
        finally:
            core._probe = orig
        self.assertIn("源文件不可访问", str(ctx.exception))
        self.assertFalse(any("proxy" in s for s in seen), "不该再跑代理轮次")


if __name__ == "__main__":
    unittest.main(verbosity=2)
