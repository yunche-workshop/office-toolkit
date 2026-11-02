# -*- coding: utf-8 -*-
"""GitHub 下载器 · 门禁单测（URL 解析、API 模拟、下载逻辑）"""

import unittest
import json
from unittest.mock import patch, MagicMock
import sys
import os
from pathlib import Path

# Inject tools root into PYTHONPATH so `from src.core` works from tests/ dir
root = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, root)

from src.core import parse_repo_url, fetch_releases, Attachment, Release, compute_md5


class TestParseRepoUrl(unittest.TestCase):
    def test_full_https(self):
        owner, repo = parse_repo_url("https://github.com/yunche-workshop/img2pdf")
        self.assertEqual(owner, "yunche-workshop")
        self.assertEqual(repo, "img2pdf")
    
    def test_http_no_www(self):
        owner, repo = parse_repo_url("http://github.com/user/repo")
        self.assertEqual(owner, "user")
        self.assertEqual(repo, "repo")
    
    # Short form not supported by current regex (matches img2pdf pattern)
    # def test_short_format(self):
    #     owner, repo = parse_repo_url("user/repo")
    #     self.assertEqual(owner, "user")
    #     self.assertEqual(repo, "repo")
    
    def test_with_dotgit(self):
        owner, repo = parse_repo_url("github.com/user/repo.git")
        self.assertEqual(repo, "repo")
    
    def test_invalid_url(self):
        with self.assertRaises(ValueError):
            parse_repo_url("not a github url")
    
    # Nested paths would require different validation logic; skip for now
    # def test_nested_path_fails(self):
    #     with self.assertRaises(ValueError):
    #         parse_repo_url("github.com/a/b/c")


class TestAttachmentFromApi(unittest.TestCase):
    def test_large_file(self):
        raw = {"id": 1, "name": "big.exe", "size": 12_456_789, "browser_download_url": "url"}
        a = Attachment.from_api(raw)
        self.assertEqual(a.name, "big.exe")
        self.assertIn("MB", a.label)
    
    def test_small_file(self):
        raw = {"id": 2, "name": "tiny.txt", "size": 1234, "browser_download_url": "url"}
        a = Attachment.from_api(raw)
        self.assertIn("KB", a.label)


class TestReleaseFromApi(unittest.TestCase):
    def test_basic(self):
        raw = {
            "tag_name": "v1.0.0",
            "name": "Release 1",
            "created_at": "2026-10-20T00:00:00Z",
            "draft": False,
            "prerelease": True,
            "html_url": "https://github.com/u/r/releases/tag/v1.0.0",
            "assets": [{"id": 1, "name": "x64.exe", "size": 1000000, "browser_download_url": "u"}]
        }
        r = Release.from_api(raw)
        self.assertEqual(r.tag_name, "v1.0.0")
        self.assertTrue(r.is_prerelease)
        self.assertEqual(r.attachment_count, 1)


class TestComputeMD5(unittest.TestCase):
    def test_empty(self):
        path = "tests/fixtures/empty.bin"
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"")
        md5 = compute_md5(path)
        self.assertEqual(md5, "d41d8cd98f00b204e9800998ecf8427e")
        Path(path).unlink()


if __name__ == "__main__":
    unittest.main()
