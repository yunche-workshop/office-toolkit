# -*- coding: utf-8 -*-
"""
core.py —— GitHub 下载加速器核心引擎（纯标准库，无第三方依赖）

设计前提：使用者是「访问不了 github.com」的国内用户。因此本引擎
  1. 绝不依赖 api.github.com —— 官方 API 在这类网络里同样不可达，
     任何「先拉 Release 列表再勾选」的架构都是伪需求。工具只做一件事：
     把用户粘贴的下载直链，经可用通道快速拉下来。
  2. 直连优先、镜像兜底：所有候选通道并发探测，取最快可用者，
     不引入不必要的第三方中转。
  3. 镜像中转会把字节流交给第三方，因此校验是硬要求：
     支持用户指定 SHA256、Release 的 SHA256SUMS 自动匹配；
     无校验源时必须明确回报「未校验」并给出实际摘要，绝不假装安全。
  4. 分段下载用「每段一个独立分片文件」，天然支持断点续传，
     不需要复杂元数据锁；全部完成后再合并并原子替换。

对外只暴露 download() 和几个纯函数，通过 on_event 回调把状态交给 UI/CLI，
core 本身不 import tkinter，也不写任何控件。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from version import VERSION

# HTTP 头只能 latin-1 编码，UA 里绝不能出现中文（否则每次请求都 UnicodeEncodeError）。
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36 GithubDownloader/%s" % VERSION)

# 镜像前缀风格统一为：prefix + 完整原始 URL
# 顺序 = 优先级（2026-11-09 本机实测排序），胜负仍由每次运行时竞速决定。
# 末尾几条历史上不稳定但成本很低（并发探测，失败即刻返回），留作兜底。
MIRRORS = [
    ("ghfast.top", "https://ghfast.top/"),
    ("gh-proxy.com", "https://gh-proxy.com/"),
    ("ghproxy.net", "https://ghproxy.net/"),
    ("slink.ltd", "https://slink.ltd/"),
    ("ghproxy.cc", "https://ghproxy.cc/"),
    ("github.moeyy.xyz", "https://github.moeyy.xyz/"),
    ("ghps.cc", "https://ghps.cc/"),
]
DIRECT = ("直连", "")

# 探测阶段能一锤定音的状态码：这些不是"通道坏了"，而是"源文件本身拿不到"。
GONE_CODES = (404, 410, 451)        # 不存在 / 已删除 / 法律原因下架
DENIED_CODES = (401, 403, 429)      # 鉴权 / 镜像拒绝 / 限流

KNOWN_HOSTS = (
    "github.com", "raw.githubusercontent.com", "gist.githubusercontent.com",
    "codeload.github.com", "objects.githubusercontent.com",
    "user-images.githubusercontent.com", "gist.github.com",
    "avatars.githubusercontent.com", "private-user-images.githubusercontent.com",
    "release-assets.githubusercontent.com", "github-releases.githubusercontent.com",
)

MIN_SPLIT_SIZE = 512 * 1024      # 小于此值不分段，单连接更省事
MIN_SEGMENT_SIZE = 256 * 1024    # 每段至少这么大，避免碎段
MAX_THREADS = 16
BLOCK = 256 * 1024              # 单次 read 大小
PROBE_BYTES = 1024              # 竞速只读 1KB，防止镜像忽略 Range 时拉整个大文件


class DownloadError(RuntimeError):
    """可预期、需要展示给用户的失败（链接非法 / 所有通道不可用 / 校验失败）。"""


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- URL


def _strip_mirror_prefix(u: str) -> str:
    """用户可能直接粘贴别人分享的镜像链接，剥掉前缀还原成原始 URL。"""
    for marker in ("https://github.com/", "http://github.com/",
                   "https://raw.githubusercontent.com/",
                   "https://gist.githubusercontent.com/",
                   "https://codeload.github.com/"):
        idx = u.find(marker)
        if idx > 0:
            return u[idx:]
    return u


def normalize_url(raw: str) -> str:
    """把用户输入归一化为 https:// 开头的 GitHub 原始下载地址。"""
    u = (raw or "").strip().strip('"\'<> \t\r\n')
    if not u:
        raise DownloadError("下载地址为空，请粘贴 GitHub 文件链接。")

    u = _strip_mirror_prefix(u)
    if u.startswith("//"):
        u = "https:" + u
    if not re.match(r"(?i)^https?://", u):
        if re.match(r"(?i)^(?:www\.)?(?:github\.com|raw\.githubusercontent\.com|"
                    r"gist\.githubusercontent\.com|codeload\.github\.com)/", u):
            u = "https://" + u
        elif re.match(r"(?i)^[\w.\-]+/[\w.\-]+/.+", u):
            raise DownloadError(
                "看起来只贴了仓库路径，不是文件下载直链。\n"
                "请粘贴完整地址，例如：\n"
                "https://github.com/作者/仓库/releases/download/v1.0/文件.exe")
        else:
            raise DownloadError("无法识别的下载地址：%s" % u[:80])

    u = re.sub(r"(?i)^http://", "https://", u)
    host = (urllib.parse.urlparse(u).hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in KNOWN_HOSTS):
        raise DownloadError("不是 GitHub 下载地址（域名：%s）。" % (host or "空"))
    return u


def _safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "download.bin"


def guess_filename(url: str) -> str:
    """从 URL 推断落盘文件名；codeload 的 zip/tar.gz 单独处理。"""
    p = urllib.parse.urlparse(url)
    path = p.path
    name = urllib.parse.unquote(path.rstrip("/").split("/")[-1] if path.rstrip("/") else "")
    if name and ("." in name or name.lower() in ("download", "latest")):
        return _safe_filename(name)

    parts = [x for x in path.split("/") if x]
    repo = parts[1] if len(parts) > 2 else "repo"
    ref = parts[-1] if parts else "main"
    if "/zip/" in path or "/tar.gz/" in path:
        ext = "zip" if "/zip/" in path else "tar.gz"
        return _safe_filename("%s-%s.%s" % (repo, ref, ext))
    return _safe_filename(name or "download.bin")


def mirror_url(prefix: str, origin: str) -> str:
    return (prefix.rstrip("/") + "/" + origin) if prefix else origin


def unique_path(folder: str, filename: str) -> str:
    """不覆盖已有文件：file.exe → file-1.exe → file-2.exe ..."""
    path = os.path.join(folder, filename)
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(filename)
    i = 1
    while True:
        cand = os.path.join(folder, "%s-%d%s" % (stem, i, ext))
        if not os.path.exists(cand):
            return cand
        i += 1


# ---------------------------------------------------------------- HTTP


def _opener(follow_proxy: bool, insecure: bool):
    handlers = [urllib.request.ProxyHandler() if follow_proxy
                else urllib.request.ProxyHandler({})]
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers)


def _headers(rng: str | None = None) -> dict:
    h = {"User-Agent": UA, "Accept-Encoding": "identity", "Connection": "close"}
    if rng:
        h["Range"] = rng
    return h


def _total_from_headers(resp, code: int) -> int:
    cr = resp.headers.get("Content-Range") or ""
    m = re.search(r"/(\d+)\s*$", cr)
    if m:
        return int(m.group(1))
    cl = resp.headers.get("Content-Length")
    if code == 200 and cl and cl.isdigit():
        return int(cl)
    return 0


# 这两类后缀本身就可能是 HTML / gzip，命中下面的检测时不能误杀
_HTML_LIKE = (".html", ".htm", ".xhtml")
_GZ_LIKE = (".gz", ".gzip", ".tgz", ".tar.gz", ".zip.gz")


def _content_suspicious(head: bytes, content_type: str, filename: str) -> str | None:
    """
    镜像返回的东西到底是不是那个文件。

    中转站出故障时最常见的两种坏法，都是 **HTTP 200**，所以光看状态码拦不住：
      1. 域名已挂 / 触发人机验证，返回一个 HTML 广告页或停放页；
      2. 无视 `Accept-Encoding: identity` 强行 gzip，而 urllib 不会自动解压，
         压缩流被原样当文件存下来。
    返回原因字符串表示可疑（该通道应被竞速跳过），正常返回 None。
    """
    name = (filename or "").rsplit("/", 1)[-1].lower()
    ctype = (content_type or "").lower()
    if "text/html" in ctype and not name.endswith(_HTML_LIKE):
        return "镜像返回了 HTML 错误页"
    if head[:2] == b"\x1f\x8b" and not name.endswith(_GZ_LIKE):
        return "镜像返回了未解压的 gzip 流"
    return None


class Channel:
    def __init__(self, name: str, prefix: str, follow_proxy: bool, insecure: bool,
                 timeout: float):
        self.name = name
        self.prefix = prefix
        self.follow_proxy = follow_proxy
        self.insecure = insecure
        self.timeout = timeout
        self.opener = _opener(follow_proxy, insecure)

    def url(self, origin: str) -> str:
        return mirror_url(self.prefix, origin)

    def label(self) -> str:
        return self.name + ("（经系统代理）" if self.follow_proxy else "")


def build_channels(mirror_choice: str = "auto", proxy_mode: str = "auto",
                   insecure: bool = False, probe_timeout: float = 15.0) -> list[Channel]:
    """
    mirror_choice: 'auto' | 'direct' | 镜像 name
    proxy_mode:    'off' 绕开代理 | 'system' 跟随 | 'auto' 先绕开，全失败再跟随

    auto 模式把「经系统代理」的通道放在同一列表的后半段，由 race() 分两轮跑：
    第一轮全挂才启第二轮，避免正常情况下白白多发一倍请求。
    """
    pairs = []
    if mirror_choice == "direct":
        pairs = [DIRECT]
    elif mirror_choice != "auto":
        hit = [m for m in MIRRORS if m[0] == mirror_choice]
        if not hit:
            raise DownloadError("未知镜像：%s" % mirror_choice)
        pairs = hit
    else:
        pairs = [DIRECT] + MIRRORS

    follow = proxy_mode == "system"
    chans = [Channel(n, p, follow, insecure, probe_timeout) for n, p in pairs]
    if proxy_mode == "auto" and _env_proxy_exists():
        # 第二轮用略短超时，别让"全失败"的等待翻倍
        retry_timeout = min(probe_timeout, 12.0)
        chans += [Channel(n, p, True, insecure, retry_timeout) for n, p in pairs]
    return chans


def _env_proxy_exists() -> bool:
    """getproxies() 在 Windows 上还会读注册表的系统代理，比只看环境变量准。"""
    try:
        proxies = urllib.request.getproxies()
        return any(k.lower() in ("http", "https", "all") and v
                   for k, v in proxies.items())
    except Exception:
        return False


class Probe:
    def __init__(self, channel: Channel, ok: bool, elapsed: float = 0.0,
                 total: int = 0, supports_range: bool = False, error: str = "",
                 status: int = 0, category: str = "network"):
        self.channel = channel
        self.ok = ok
        self.elapsed = elapsed
        self.total = total
        self.supports_range = supports_range
        self.error = error
        self.status = status
        # ok / gone(源不存在) / denied(镜像拒绝) / network(超时·DNS·证书) / other
        self.category = category


def _code_category(code: int) -> str:
    if code in GONE_CODES:
        return "gone"
    if code in DENIED_CODES:
        return "denied"
    if 400 <= code < 500:
        return "other"
    return "network"          # 5xx 多半是中转服务端故障，换镜像有机会


def _probe(ch: Channel, origin: str) -> Probe:
    req = urllib.request.Request(ch.url(origin), headers=_headers("bytes=0-%d" % (PROBE_BYTES - 1)))
    t0 = time.time()
    try:
        with ch.opener.open(req, timeout=ch.timeout) as resp:
            code = getattr(resp, "status", resp.getcode())
            head = resp.read(PROBE_BYTES)   # 只读 1KB：镜像忽略 Range 时也不会拉走整个文件
            elapsed = time.time() - t0
            if code not in (200, 206):
                return Probe(ch, False, elapsed, error="HTTP %d" % code,
                             status=code, category=_code_category(code))
            filename = origin.rsplit("/", 1)[-1].split("?")[0]
            suspicious = _content_suspicious(head,
                                             resp.headers.get("Content-Type", ""),
                                             filename)
            if suspicious:
                return Probe(ch, False, elapsed, error=suspicious, category="other")
            total = _total_from_headers(resp, code)
            return Probe(ch, True, elapsed, total, supports_range=(code == 206),
                         category="ok")
    except urllib.error.HTTPError as exc:
        # urllib 把 4xx/5xx 直接抛成异常，这里必须接住，否则会把确定性的
        # 404 误报成"通道故障"，用户白白去折腾网络和代理。
        code = exc.code
        return Probe(ch, False, time.time() - t0, error="HTTP %d" % code,
                     status=code, category=_code_category(code))
    except Exception as exc:
        return Probe(ch, False, time.time() - t0,
                     error=_short_err(exc), category="network")


def _short_err(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %s" % exc.code
    if isinstance(exc, urllib.error.URLError):
        return str(getattr(exc, "reason", exc))[:60]
    return ("%s: %s" % (type(exc).__name__, exc))[:80]


def _diagnose(probes: list[Probe]) -> str:
    """把一堆失败按「能不能靠换通道解决」分类，给出 actionable 的结论。"""
    groups = {
        "gone": [p for p in probes if p.category == "gone"],
        "denied": [p for p in probes if p.category == "denied"],
        "network": [p for p in probes if p.category == "network"],
        "other": [p for p in probes if p.category == "other"],
    }
    lines: list[str] = []
    if groups["gone"]:
        codes = "/".join(str(c) for c in sorted({p.status for p in groups["gone"]}))
        lines += [
            "源文件不可访问：有通道明确返回 HTTP %s。" % codes,
            "这通常表示文件不存在、已被删除、仓库改名，或 Release 设为私有。",
            "请先核对：",
            "  1. 链接是否复制完整（尤其版本 tag 和文件名）；",
            "  2. 仓库/作者是否改名、附件是否已被作者撤下；",
            "  3. 换镜像或改代理都解决不了 404，需要拿到正确的下载直链。",
        ]
    else:
        lines += [
            "所有下载通道都不可用。",
            "可尝试：换一个镜像、勾选「跟随系统代理」、或稍后重试",
            "（国内线路常间歇抖动，首次回源也可能偏慢）。",
        ]

    labels = (("gone", "源文件状态"), ("denied", "镜像拒绝 / 限流"),
              ("network", "网络 / 证书 / 超时"), ("other", "其他"))
    lines.append("")
    lines.append("通道诊断：")
    for key, label in labels:
        items = groups[key]
        if not items:
            continue
        lines.append("  %s：" % label)
        for p in items[:4]:
            lines.append("    %s → %s" % (p.channel.label(), p.error))
        if len(items) > 4:
            lines.append("    …另有 %d 条，详见日志" % (len(items) - 4))
    return "\n".join(lines)


def _race_once(channels: list[Channel], origin: str, on_event,
               cancel: threading.Event) -> tuple[Probe | None, list[Probe]]:
    """一轮并发探测：任一成功立刻返回；否则收齐全部失败结果用于诊断。"""
    results: queue.Queue = queue.Queue()

    def worker(ch):
        if not cancel.is_set():
            results.put(_probe(ch, origin))

    threads = [threading.Thread(target=worker, args=(c,), daemon=True) for c in channels]
    for t in threads:
        t.start()

    deadline = time.time() + max(c.timeout for c in channels) + 2
    probes: list[Probe] = []
    seen = 0
    while seen < len(channels) and time.time() < deadline:
        if cancel.is_set():
            raise Cancelled()
        try:
            r = results.get(timeout=0.3)
        except queue.Empty:
            continue
        seen += 1
        probes.append(r)
        if r.ok:
            on_event("channel", channel=r.channel.label(), elapsed=r.elapsed,
                     total=r.total, supports_range=r.supports_range)
            return r, probes
        on_event("log", text="  · %-24s %s" % (r.channel.label(), r.error))
    return None, probes


def race(channels: list[Channel], origin: str, on_event, cancel: threading.Event) -> Probe:
    """分两轮：先绕代理并发竞速；全挂且系统有代理时，再走代理重试一轮。"""
    primary = [c for c in channels if not c.follow_proxy]
    fallback = [c for c in channels if c.follow_proxy]
    groups = [g for g in (primary, fallback) if g]
    all_probes: list[Probe] = []

    for gi, group in enumerate(groups):
        if gi:
            on_event("log", text="第一轮全部失败，改走系统代理再试一轮…")
        win, probes = _race_once(group, origin, on_event, cancel)
        all_probes.extend(probes)
        if win:
            return win
        # 多个通道一致报 404 已是源端结论，没必要再耗一轮代理
        if gi == 0 and sum(1 for p in probes if p.category == "gone") >= 2 and fallback:
            on_event("log", text="多个通道确认源文件不存在，跳过系统代理重试。")
            break
    if cancel.is_set():
        raise Cancelled()
    raise DownloadError(_diagnose(all_probes))


# ---------------------------------------------------------------- 进度


class SpeedMeter:
    """滑动窗口测速，避免瞬时抖动让数字乱跳。"""

    def __init__(self, window: float = 2.0):
        self.window = window
        self.samples: list[tuple[float, int]] = []
        self.lock = threading.Lock()

    def add(self, n: int, downloaded: int):
        now = time.time()
        with self.lock:
            self.samples.append((now, downloaded))
            cutoff = now - self.window
            while self.samples and self.samples[0][0] < cutoff:
                self.samples.pop(0)

    def speed(self) -> float:
        with self.lock:
            if len(self.samples) < 2:
                return 0.0
            t0, d0 = self.samples[0]
            t1, d1 = self.samples[-1]
            dt = t1 - t0
            return (d1 - d0) / dt if dt > 0.05 else 0.0


# ---------------------------------------------------------------- 校验源


def _release_sums_url(origin: str) -> str | None:
    """Release 附件 → 同目录下的 SHA256SUMS.txt（尽力而为，失败静默）。"""
    m = re.search(r"(?i)^(https://github\.com/[^/]+/[^/]+/releases/download/[^/]+)/[^/]+$", origin)
    if not m:
        return None
    return m.group(1) + "/SHA256SUMS.txt"


def _fetch_sums(ch: Channel, url: str, filename: str) -> str | None:
    try:
        req = urllib.request.Request(ch.url(url), headers=_headers())
        with ch.opener.open(req, timeout=6) as resp:
            data = resp.read(512 * 1024).decode("utf-8", "replace")
        for line in data.splitlines():
            parts = line.split()
            if len(parts) >= 2 and len(parts[0]) == 64:
                f = parts[1].lstrip("*").strip()
                if f == filename or f.endswith("/" + filename):
                    return parts[0].lower()
    except Exception:
        pass
    return None


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 主流程


class Result:
    def __init__(self, path, size, sha256, channel, elapsed, verified, threads):
        self.path = path
        self.size = size
        self.sha256 = sha256
        self.channel = channel
        self.elapsed = elapsed
        self.verified = verified        # True / False / None(无校验源)
        self.threads = threads


def download(
    raw_url: str,
    dest_dir: str,
    *,
    filename: str | None = None,
    mirror_choice: str = "auto",
    proxy_mode: str = "auto",
    threads: int = 8,
    sha256: str | None = None,
    insecure: bool = False,
    resume: bool = True,
    probe_timeout: float = 15.0,
    cancel: threading.Event | None = None,
    on_event=None,
) -> Result:
    """
    下载入口。on_event(kind, **kw)：
      log(text) / channel(channel, elapsed, total, supports_range)
      meta(filename, total, threads, channel) / progress(done, total, speed)
      done(result) / error(message)
    """
    cancel = cancel or threading.Event()
    on_event = on_event or (lambda *a, **k: None)
    t_start = time.time()

    origin = normalize_url(raw_url)
    filename = _safe_filename(filename) if filename else guess_filename(origin)
    os.makedirs(dest_dir, exist_ok=True)
    on_event("log", text="原始地址：%s" % origin)

    channels = build_channels(mirror_choice, proxy_mode, insecure, probe_timeout)
    first_round = sum(1 for c in channels if not c.follow_proxy)
    spare = len(channels) - first_round
    on_event("log", text="正在并发探测 %d 条通道%s，取最快可用者（最长约 %ds）…" % (
        first_round,
        ("，另有 %d 条系统代理备用" % spare) if spare else "",
        int(max(c.timeout for c in channels))))
    probe = race(channels, origin, on_event, cancel)

    total = probe.total
    ch = probe.channel
    on_event("log", text="选中通道：%s（%.2fs）%s" % (
        ch.label(), probe.elapsed,
        ("· 支持分段" if probe.supports_range else "· 单连接")))

    # 自动寻找校验值
    verified_expect = (sha256 or "").strip().lower() or None
    if not verified_expect:
        sums = _release_sums_url(origin)
        if sums:
            on_event("log", text="尝试读取 Release 的 SHA256SUMS.txt …")
            got = _fetch_sums(ch, sums, filename)
            if got:
                verified_expect = got
                on_event("log", text="已从 SHA256SUMS 取得期望摘要：%s…" % got[:16])
            else:
                on_event("log", text="该 Release 未提供可用的 SHA256SUMS，将只回报实际摘要。")

    # 决定分段数
    use_split = (probe.supports_range and total >= MIN_SPLIT_SIZE and threads > 1)
    nseg = 1
    if use_split:
        nseg = max(1, min(int(threads), MAX_THREADS, total // MIN_SEGMENT_SIZE or 1))
    on_event("meta", filename=filename, total=total, threads=nseg, channel=ch.label())

    # 分片工作目录（文件名加前缀，避免和正常文件混淆）
    work = os.path.join(dest_dir, ".%s.ghdl" % filename)
    os.makedirs(work, exist_ok=True)
    meta_path = os.path.join(work, "meta.json")
    meta = {"origin": origin, "total": total, "segments": nseg,
            "channel": ch.label(), "sha256": verified_expect}

    reusable = False
    if resume and os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                old = json.load(fh)
            reusable = (old.get("origin") == origin and old.get("total") == total
                        and old.get("segments") == nseg)
        except Exception:
            reusable = False
    if not reusable:
        for f in os.listdir(work):
            if f.startswith("seg_") and f.endswith(".part"):
                try:
                    os.remove(os.path.join(work, f))
                except OSError:
                    pass
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
    else:
        on_event("log", text="检测到未完成任务，从断点继续。")

    bounds = []
    if nseg > 1:
        step = total // nseg
        for i in range(nseg):
            s = i * step
            e = (total - 1) if i == nseg - 1 else (s + step - 1)
            bounds.append((s, e))
    else:
        bounds.append((0, (total - 1) if total else 0))

    seg_paths = [os.path.join(work, "seg_%d.part" % i) for i in range(nseg)]
    expected = [e - s + 1 for s, e in bounds] if total else [0] * nseg

    done_bytes = 0
    for p in seg_paths:
        if os.path.exists(p):
            done_bytes += os.path.getsize(p)
    lock = threading.Lock()
    meter = SpeedMeter()
    meter.add(0, done_bytes)
    errors: list[str] = []
    last_report = [0.0]

    def report(force=False):
        now = time.time()
        if not force and now - last_report[0] < 0.25:
            return
        last_report[0] = now
        on_event("progress", done=done_bytes, total=total, speed=meter.speed())

    def seg_worker(i: int):
        nonlocal done_bytes
        path = seg_paths[i]
        s, e = bounds[i]
        existing = os.path.getsize(path) if os.path.exists(path) else 0
        if total and existing > expected[i]:      # 异常残留，重下
            existing = 0
            try:
                os.remove(path)
            except OSError:
                pass
        if total and expected[i] and existing == expected[i]:
            return
        offset = s + existing

        # 每个段可依次尝试：当前通道 → 其余通道（最多 3 次）
        candidates = [ch] + [c for c in channels if c is not ch][:2]
        last = ""
        for attempt, c in enumerate(candidates):
            try:
                rng = None if (total == 0 and offset == 0) else "bytes=%d-%s" % (
                    offset, (e if total else ""))
                req = urllib.request.Request(c.url(origin), headers=_headers(rng))
                mode = "ab" if existing else "wb"
                with c.opener.open(req, timeout=30) as resp, open(path, mode) as fh:
                    ctype = resp.headers.get("Content-Type", "")
                    first_chunk = True
                    while True:
                        if cancel.is_set():
                            raise Cancelled()
                        chunk = resp.read(BLOCK)
                        if not chunk:
                            break
                        if first_chunk:
                            first_chunk = False
                            # 段 0 从资源开头读：镜像若在正式下载时也返回
                            # 错误页 / 未解压 gzip，在这里就拦下换通道，
                            # 避免把广告页存成目标文件。
                            if i == 0 and offset == 0:
                                susp = _content_suspicious(chunk, ctype, filename)
                                if susp:
                                    raise DownloadError(susp)
                        fh.write(chunk)
                        with lock:
                            done_bytes += len(chunk)
                            meter.add(len(chunk), done_bytes)
                        report()
                if cancel.is_set():
                    raise Cancelled()
                if not total or os.path.getsize(path) == expected[i]:
                    return
                last = "分片不完整（%d/%d）" % (os.path.getsize(path), expected[i])
            except Cancelled:
                return                      # 主线程统一判定，避免线程里抛栈
            except Exception as exc:
                last = _short_err(exc)
                existing = os.path.getsize(path) if os.path.exists(path) else 0
                offset = s + existing
                if attempt < len(candidates) - 1:
                    on_event("log", text="  段 %d 经 %s 失败（%s），换通道重试…"
                             % (i + 1, c.label(), last))
            # 续传模式：下次从已有字节继续
            existing = os.path.getsize(path) if os.path.exists(path) else 0
            offset = s + existing
        with lock:
            errors.append("段 %d：%s" % (i + 1, last or "未知错误"))

    pool = [threading.Thread(target=seg_worker, args=(i,), daemon=True)
            for i in range(nseg)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    report(force=True)

    if cancel.is_set():
        raise Cancelled()
    if errors:
        raise DownloadError("以下分段下载失败（已保留分片，重跑会自动续传）：\n  "
                            + "\n  ".join(errors[:6]))

    # 合并
    final = unique_path(dest_dir, filename)
    tmp = final + ".part"
    on_event("log", text="合并 %d 个分片 → %s" % (nseg, os.path.basename(final)))
    with open(tmp, "wb") as out:
        for i, p in enumerate(seg_paths):
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    out.write(chunk)
    os.replace(tmp, final)

    actual = sha256_file(final)
    if verified_expect:
        if actual != verified_expect:
            try:
                os.remove(final)
            except OSError:
                pass
            raise DownloadError(
                "SHA256 校验失败！文件已删除，请勿使用。\n"
                "  期望：%s\n  实际：%s\n"
                "镜像中转可能返回了错误内容，建议换镜像重试。" % (verified_expect, actual))
        verified = True
        on_event("log", text="SHA256 校验通过 ✓  %s" % actual)
    else:
        verified = None
        on_event("log", text="⚠ 无校验源，未做完整性校验。实际 SHA256：%s" % actual)
        on_event("log", text="  建议与发布页给出的摘要人工核对后再使用。")

    # 成功才清理分片
    for p in seg_paths:
        try:
            os.remove(p)
        except OSError:
            pass
    try:
        os.remove(meta_path)
        os.rmdir(work)
    except OSError:
        pass

    elapsed = time.time() - t_start
    result = Result(final, os.path.getsize(final), actual, ch.label(),
                    elapsed, verified, nseg)
    on_event("done", result=result)
    return result
