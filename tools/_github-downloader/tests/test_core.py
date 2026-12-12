# -*- coding: utf-8 -*-
"""core 纯函数单测（不联网）。运行：python tests/test_core.py"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import core  # noqa: E402


class TestNormalize(unittest.TestCase):

    def test_release_asset(self):
        self.assertEqual(
            core.normalize_url("github.com/owner/repo/releases/download/v1.2.3/app.exe"),
            "https://github.com/owner/repo/releases/download/v1.2.3/app.exe")

    def test_full_https(self):
        u = "https://github.com/a/b/releases/download/v1/x.zip"
        self.assertEqual(core.normalize_url(u), u)

    def test_http_upgraded(self):
        self.assertTrue(core.normalize_url("http://github.com/a/b/raw/main/x.zip").startswith("https://"))

    def test_raw_host(self):
        u = "https://raw.githubusercontent.com/521xueweihan/GitHub520/main/hosts"
        self.assertEqual(core.normalize_url(u), u)

    def test_strip_mirror_prefix(self):
        self.assertEqual(
            core.normalize_url("https://ghfast.top/https://github.com/a/b/releases/download/v1/x.exe"),
            "https://github.com/a/b/releases/download/v1/x.exe")

    def test_leading_slashes(self):
        self.assertTrue(core.normalize_url("//github.com/a/b/releases/download/v1/x.exe").startswith("https://github.com/"))

    def test_quoted(self):
        self.assertTrue(core.normalize_url('  "https://github.com/a/b/x.zip"  ').endswith("/x.zip"))

    def test_reject_non_github(self):
        with self.assertRaises(core.DownloadError):
            core.normalize_url("https://example.com/a.zip")

    def test_reject_repo_path_only(self):
        with self.assertRaises(core.DownloadError):
            core.normalize_url("owner/repo")

    def test_reject_empty(self):
        with self.assertRaises(core.DownloadError):
            core.normalize_url("   ")

    def test_release_assets_host_allowed(self):
        u = "https://release-assets.githubusercontent.com/abc?sig=1"
        self.assertEqual(core.normalize_url(u), u)


class TestFilename(unittest.TestCase):

    def test_simple(self):
        self.assertEqual(core.guess_filename("https://github.com/a/b/releases/download/v1/app.exe"), "app.exe")

    def test_url_encoded(self):
        self.assertEqual(core.guess_filename("https://github.com/a/b/releases/download/v1/My%20App.zip"), "My App.zip")

    def test_query_stripped(self):
        self.assertEqual(core.guess_filename("https://github.com/a/b/releases/download/v1/x.zip?download=1"), "x.zip")

    def test_codeload_zip(self):
        n = core.guess_filename("https://codeload.github.com/ripienaar/free-for.dev/zip/refs/heads/main")
        self.assertTrue(n.endswith(".zip"), n)

    def test_archive(self):
        n = core.guess_filename("https://github.com/a/b/archive/refs/heads/main.zip")
        self.assertEqual(n, "main.zip")

    def test_unsafe_chars(self):
        self.assertEqual(core.guess_filename("https://github.com/a/b/releases/download/v1/a:b*c.zip"), "a_b_c.zip")


class TestMirror(unittest.TestCase):

    def test_prefix(self):
        self.assertEqual(core.mirror_url("https://ghfast.top/", "https://github.com/a/b/x.zip"),
                         "https://ghfast.top/https://github.com/a/b/x.zip")

    def test_direct(self):
        u = "https://github.com/a/b/x.zip"
        self.assertEqual(core.mirror_url("", u), u)

    def test_unique_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.zip")
            open(p, "wb").close()
            self.assertTrue(core.unique_path(d, "x.zip").endswith("x-1.zip"))


class TestChannels(unittest.TestCase):

    def test_auto_contains_direct(self):
        chans = core.build_channels("auto", "off")
        self.assertEqual(chans[0].name, "直连")
        self.assertGreaterEqual(len(chans), 5)

    def test_direct_only(self):
        chans = core.build_channels("direct", "off")
        self.assertEqual(len(chans), 1)

    def test_named_mirror(self):
        chans = core.build_channels("ghfast.top", "off")
        self.assertEqual(len(chans), 1)
        self.assertEqual(chans[0].prefix, "https://ghfast.top/")

    def test_bad_mirror(self):
        with self.assertRaises(core.DownloadError):
            core.build_channels("not-a-mirror", "off")

    def test_system_proxy_flag(self):
        chans = core.build_channels("direct", "system")
        self.assertTrue(chans[0].follow_proxy)


class TestHelpers(unittest.TestCase):

    def test_sha256(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"abc")
            p = f.name
        try:
            self.assertEqual(core.sha256_file(p),
                             "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        finally:
            os.remove(p)

    def test_release_sums_url(self):
        u = "https://github.com/a/b/releases/download/v1.0/app.exe"
        self.assertEqual(core._release_sums_url(u),
                         "https://github.com/a/b/releases/download/v1.0/SHA256SUMS.txt")

    def test_no_sums_for_raw(self):
        self.assertIsNone(core._release_sums_url("https://raw.githubusercontent.com/a/b/main/hosts"))

    def test_total_from_content_range(self):
        class R:
            headers = {"Content-Range": "bytes 0-1023/123456"}
        self.assertEqual(core._total_from_headers(R(), 206), 123456)

    def test_total_from_content_length(self):
        class R:
            headers = {"Content-Length": "2048"}
        self.assertEqual(core._total_from_headers(R(), 200), 2048)


class TestContentSuspicious(unittest.TestCase):
    """镜像返回 HTML 错误页 / 未解压 gzip 流时，绝不能当文件存下来。"""

    def test_normal_payload(self):
        self.assertIsNone(
            core._content_suspicious(b"# free-for", "text/plain; charset=utf-8", "README.md"))

    def test_binary_payload(self):
        self.assertIsNone(
            core._content_suspicious(b"PK\x03\x04", "application/zip", "app.zip"))

    def test_html_error_page(self):
        err = core._content_suspicious(
            b"<html>\n<head><script async=\"\" src=",
            "text/html; charset=UTF-8", "README.md")
        self.assertIn("HTML", err)

    def test_uncompressed_gzip_stream(self):
        err = core._content_suspicious(
            b"\x1f\x8b\x08\x00\x00\x00", "application/octet-stream", "app.exe")
        self.assertIn("gzip", err)

    def test_gzip_file_is_legit(self):
        self.assertIsNone(
            core._content_suspicious(b"\x1f\x8b\x08\x00", "application/gzip",
                                      "lib.tar.gz"))

    def test_html_file_is_legit(self):
        self.assertIsNone(
            core._content_suspicious(b"<!DOCTYPE html", "text/html", "index.HTML"))

    def test_empty_body(self):
        self.assertIsNone(core._content_suspicious(b"", "", "app.exe"))

    def test_filename_case_and_path(self):
        self.assertIsNone(
            core._content_suspicious(b"\x1f\x8b", "application/x-gzip",
                                      "https://x/y/Lib.TAR.GZ"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
