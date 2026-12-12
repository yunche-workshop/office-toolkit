# -*- coding: utf-8 -*-
"""
集成测试：本地起一个支持 Range 的 HTTP 服务，把下载通道「劫持」到本机，
从而在完全离线、可重复的条件下验证：分段并发 / 断点续传 / SHA256 校验 / 取消。

运行：python tests/test_integration.py
联网 smoke：python tests/test_integration.py --online
"""

import hashlib
import http.server
import os
import random
import re
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import core  # noqa: E402

DATA = random.Random(20261109).randbytes(2 * 1024 * 1024 + 12345)
DATA_SHA = hashlib.sha256(DATA).hexdigest()
ORIGIN = "https://raw.githubusercontent.com/yunche-workshop/test/main/blob.bin"


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


class RangeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if not m:
                self.send_error(400)
                return
            s = int(m.group(1))
            e = int(m.group(2)) if m.group(2) else len(DATA) - 1
            e = min(e, len(DATA) - 1)
            if s > e:
                self.send_response(416)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            chunk = DATA[s:e + 1]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (s, e, len(DATA)))
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(chunk)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(DATA)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(DATA)


class LocalServer:
    def __init__(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class IntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer()
        cls.original_build = core.build_channels

        def fake_build(mirror_choice="auto", proxy_mode="auto",
                       insecure=False, probe_timeout=8.0):
            prefix = "http://127.0.0.1:%d/" % cls.server.port
            return [core.Channel("本地测试通道", prefix, False, False, 5.0)]

        core.build_channels = fake_build

    @classmethod
    def tearDownClass(cls):
        core.build_channels = cls.original_build
        cls.server.close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.events = []

    def tearDown(self):
        self.tmp.cleanup()

    def on_event(self, kind, **kw):
        self.events.append((kind, kw))

    def test_split_download_and_sha256(self):
        r = core.download(ORIGIN, self.dir, threads=4, sha256=DATA_SHA,
                          on_event=self.on_event)
        self.assertEqual(read_bytes(r.path), DATA)
        self.assertEqual(r.size, len(DATA))
        self.assertEqual(r.sha256, DATA_SHA)
        self.assertTrue(r.verified)
        self.assertEqual(r.threads, 4)
        self.assertTrue(any(k == "done" for k, _ in self.events))
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".blob.bin.ghdl")))

    def test_single_connection(self):
        r = core.download(ORIGIN, self.dir, threads=1, on_event=self.on_event)
        self.assertEqual(read_bytes(r.path), DATA)
        self.assertEqual(r.threads, 1)

    def test_resume_from_partial_segments(self):
        work = os.path.join(self.dir, ".blob.bin.ghdl")
        os.makedirs(work, exist_ok=True)
        total = len(DATA)
        nseg = 4
        step = total // nseg
        import json
        with open(os.path.join(work, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"origin": ORIGIN, "total": total, "segments": nseg,
                       "channel": "本地测试通道", "sha256": DATA_SHA}, f)
        # 只写每段前 1/3，制造「上次下到一半」的现场
        for i in range(nseg):
            s = i * step
            e = (total - 1) if i == nseg - 1 else (s + step - 1)
            part = DATA[s:s + (e - s + 1) // 3]
            with open(os.path.join(work, "seg_%d.part" % i), "wb") as f:
                f.write(part)
        r = core.download(ORIGIN, self.dir, threads=4, sha256=DATA_SHA,
                          resume=True, on_event=self.on_event)
        self.assertEqual(read_bytes(r.path), DATA)
        self.assertTrue(any("断点继续" in kw.get("text", "") for k, kw in self.events))

    def test_sha256_mismatch_deletes_file(self):
        with self.assertRaises(core.DownloadError) as ctx:
            core.download(ORIGIN, self.dir, threads=2, sha256="0" * 64,
                          on_event=self.on_event)
        self.assertIn("SHA256 校验失败", str(ctx.exception))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "blob.bin")))

    def test_no_verify_source_reports_unverified(self):
        r = core.download(ORIGIN, self.dir, threads=2, on_event=self.on_event)
        self.assertIsNone(r.verified)
        self.assertTrue(any("未做完整性校验" in kw.get("text", "")
                            for k, kw in self.events))

    def test_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(core.Cancelled):
            core.download(ORIGIN, self.dir, threads=2, cancel=ev,
                          on_event=self.on_event)

    def test_bad_url_rejected_before_network(self):
        with self.assertRaises(core.DownloadError):
            core.download("https://example.com/a.zip", self.dir,
                          on_event=self.on_event)


class OnlineSmoke(unittest.TestCase):
    """--online 时跑：真实镜像 + 真实小文件（约 2.5KB）。"""

    def test_real_mirror(self):
        with tempfile.TemporaryDirectory() as d:
            logs = []
            r = core.download(
                "https://raw.githubusercontent.com/521xueweihan/GitHub520/main/hosts",
                d, mirror_choice="auto", proxy_mode="off", threads=2,
                on_event=lambda k, **kw: logs.append((k, kw)))
            self.assertGreater(r.size, 0)
            self.assertTrue(os.path.exists(r.path))
            self.assertIsNotNone(r.sha256)
            print("\n  通道：%s  大小：%d B  耗时：%.2fs"
                  % (r.channel, r.size, r.elapsed))


if __name__ == "__main__":
    online = "--online" in sys.argv
    if online:
        sys.argv.remove("--online")
        suite = unittest.TestSuite()
        suite.addTest(OnlineSmoke("test_real_mirror"))
        unittest.TextTestRunner(verbosity=2).run(suite)
    else:
        unittest.main(verbosity=2)
