# -*- coding: utf-8 -*-
"""GitHub 下载器 · 核心逻辑（纯标准库：urllib + json + hashlib）"""

VERSION = "0.1.0"
TOOL_CN = "GitHub 下载器"
SUMMARY = "按 URL 拉取 Release 列表，勾选附件后快速批量下载，支持断点续传 + 进度显示"

import json
import hashlib
import os
import re
import urllib.request
import urllib.error
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Callable, List


@dataclass
class Attachment:
    id: int
    name: str
    size: int
    download_url: str
    state: str
    label: str  # e.g. "(5.2 MB)"

    @classmethod
    def from_api(cls, raw: dict):
        size_mb = raw["size"] / (1024 * 1024)
        if size_mb >= 1:
            label = f"({size_mb:.1f} MB)"
        else:
            label = f"({raw['size'] // 1024} KB)"
        return cls(
            id=raw["id"],
            name=raw["name"],
            size=raw["size"],
            download_url=raw["browser_download_url"],
            state=raw.get("state", "uploaded"),
            label=label
        )


@dataclass
class Release:
    tag_name: str
    name: str
    published_at: str
    is_draft: bool
    is_prerelease: bool
    attachments: list[Attachment]
    html_url: str

    @property
    def attachment_count(self) -> int:
        return len(self.attachments)

    @classmethod
    def from_api(cls, raw: dict):
        return cls(
            tag_name=raw["tag_name"],
            name=raw["name"],
            published_at=raw["created_at"],
            is_draft=raw["draft"],
            is_prerelease=raw["prerelease"],
            attachments=[Attachment.from_api(a) for a in raw.get("assets", [])],
            html_url=raw["html_url"]
        )


def parse_repo_url(url: str):
    """从 https://github.com/owner/repo 或 owner/repo 提取 (owner, repo)。"""
    m = re.match(r"(?:https?://)?(?:www\.)?github\.com[/@]?([^/]+/)([^/#?]+)", url.strip())
    if not m:
        raise ValueError(f"无效 GitHub URL: {url}")
    owner = m.group(1).rstrip("/")
    repo = m.group(2).replace(".git", "")
    if "/" in owner or "/" in repo:
        raise ValueError(f"URL 格式错误：{url}")
    return owner, repo


def fetch_releases(repo_url: str, token: Optional[str] = None):
    """GET /repos/{owner}/{repo}/releases — 返回 Release 列表。"""
    owner, repo = parse_repo_url(repo_url)
    url = f"https://api.github.com/repos/{owner}/{repo}/releases"
    
    headers = {
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": f"{TOOL_CN}/{VERSION}"
    }
    if token:
        headers["Authorization"] = f"token {token}"
    
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [Release.from_api(r) for r in data]
    except urllib.error.HTTPError as e:
        if e.code == 403:
            msg = "请求受限（rate limit），建议添加个人访问 Token。"
            raise RuntimeError(msg) from e
        elif e.code == 404:
            msg = "仓库不存在或不可访问。"
            raise RuntimeError(msg) from e
        raise


def compute_md5(path: str) -> str:
    """流式计算文件的 MD5（适合大文件）。"""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_file(
    url: str,
    dst_path: str,
    on_progress: Optional[Callable[[float, int, int], None]] = None,
    resume: bool = True
) -> str:
    """
    带进度回调的下载函数。
    
    Args:
        url: 下载链接（GitHub browser_download_url）
        dst_path: 目标路径（不含后缀）
        on_progress: callback(pct: float, written: int, total: int)
        resume: 是否启用断点续传（检查 .part）
    
    Returns:
        最终文件路径（已移除 .part）
    """
    part_path = f"{dst_path}.part"
    
    start = 0
    if resume and os.path.exists(part_path):
        start = os.path.getsize(part_path)
    
    headers = {"Range": f"bytes={start}-"} if start > 0 else {}
    
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length", 0))
        if start and total <= start:
            # 服务器不支持 Range 或者已经下载完成
            os.replace(part_path, dst_path)
            return dst_path
        
        written = start
        with open(part_path, "ab" if start else "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                written += len(chunk)
                
                if on_progress and total:
                    pct = (written / total) * 100
                    on_progress(pct, written, total)
        
        os.replace(part_path, dst_path)
        return dst_path
