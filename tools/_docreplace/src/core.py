# -*- coding: utf-8 -*-
"""批量替换 Word 里的文字 —— 快路内核（纯标准库，单文件工具的核心）。

形状：**A —— 只做 `.docx` 快路**（穆总 10-18 夜定）。`.doc`/`.wps` 这类 OLE 二进制**不在这一版**，
由 `batch.py` 明确列进"这版不支持"清单，**绝不静默跳过**；COM/WPS 那一路在
"驱动 WPS 会不会绕过会员检测"核清之前不写（10-12 立的红线）。

立论见 `01_调研/Word批量替换文字可行性.md` 第 1 节，三条决定架构：
  ① **不能用 DOM/ElementTree 回写** —— 重新序列化会规范化属性顺序与命名空间前缀，
     导致"我只改了文字，但整个部件字节全变了"，没法向用户自证格式没被动。
     所以把部件当**原始字节**，只在 `<w:t>` 的字符数据里动刀，其余字节原样拷贝。
  ② 替换后首尾带空格必须补 `xml:space="preserve"`，否则 Word 打开会吃掉空格。
  ③ **文本不止在正文里**：页眉页脚/脚注尾注/批注是独立部件，文本框在 `w:txbxContent` 里，
     文档属性里还藏着标题/作者/公司。只处理 document.xml 的实现**不报错，只静默漏改**。

明确不碰（红线）：`w:instrText`（域代码）、`w:delText`（修订删除）、带打开密码的文件、
不解除文档保护、默认不覆盖原文件。

规则是纯字面量、区分大小写。**所有规则同时在原文上匹配**，不按顺序逐条套用 ——
理由：Word/WPS 的"一条一条替换"会让"先替换银行、再替换某某银行"这种表**静默变成 0 命中**，
用户看不出发生过什么。我们改成：两条规则命中区间重叠时**一条都不落笔并如实报冲突**，
顺序敏感的表由 `analyze_rules()` 提前点名（不猜用户意图）。
"""
import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 版本号只有一个来源：它同时进 exe 的文件属性（build.py 读它）、--version、
# 以后的界面署名。写两处就会漂成"属性里 0.1、界面上 v0.2"，那是报障时的灾难。
VERSION = "0.1.0"
APP_NAME = "DocReplace"
# 界面上的中文工具名与"关于"里那句简介（和另外三个工具同一套字段名，
# brand.about_rows / ui 标题 / --version 三处都从这里取，写两处就会漂）
TOOL_CN = "Word 批量替换"
SUMMARY = "按规则表批量改一整个文件夹里的 .docx 文字，原件不动、可撤销"

# 部件名 → 是否承载正文类文本
BODY_PART = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes|"
                       r"comments|commentsExtended|people)(-\d+)?\.xml$")
# docProps 里这些元素承载标题/作者/公司，单位名常藏在这儿
PROPS_TEXT = re.compile(
    rb"<(dc:title|dc:subject|dc:creator|cp:keywords|cp:lastModifiedBy|Company|Manager)"
    rb"([^>]*)>(.*?)</\1>", re.S)

TOKEN_RE = re.compile(rb"<w:t\b([^>]*?)(/>|>(.*?)</w:t>)", re.S)
ATTR_SPACE = re.compile(rb'\s+xml:space\s*=\s*"[^"]*"')

# 读序里的硬中断：跨过它们不能算连续文本（Word 查找也一样，制表符是 ^t）
BREAK_TAGS = {W + "tab", W + "br", W + "cr", W + "sym", W + "object",
              W + "drawing", W + "pict"}


class Rule(object):
    __slots__ = ("find", "replace")

    def __init__(self, find, replace):
        self.find, self.replace = find, replace

    @staticmethod
    def parse_lines(text):
        """规则文件：每行「查找内容<TAB>替换为」或「查找=>替换」；替换为空 = 删除。

        ⚠️ 只要"看得懂的行"，读不懂的行直接丢 —— 需要知道丢了哪些的调用方
        （界面导入规则表、命令行）请走 `parse_rule_text()`，它把坏行一起返回。
        """
        return parse_rule_text(text)[0]


# ---------- 规则表体检 ----------

def parse_rule_text(text):
    """规则文件文本 → `(规则, 读不懂的行)`。

    为什么单独把坏行捞出来：旧写法把"这一行既没有 TAB 也没有 `=>`"当成
    「查找=整行、替换=空」，也就是**把用户正文里所有这个词删干净**。
    一行漏写 `=>` 的代价从"这条没生效"变成"静默删字"，而删掉的还在报告里显示成正常命中 ——
    这比静默不改更糟，正是这一版要消灭的那类失败。所以现在：**宁可不动、也要问一句**。
    注释行（`#` 开头）和空行照旧跳过，那是给人写规则表留的。
    """
    rules, bad = [], []
    for ln in text.splitlines():
        line = ln.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "\t" in line:
            a, b = line.split("\t", 1)
        elif "=>" in line:
            a, _sep, b = line.partition("=>")
        else:
            bad.append(line)
            continue
        rules.append(Rule(a, b))
    return rules, bad

def analyze_rules(rules):
    """把"顺序会影响结果"的规则组合在动手前点名，不让用户拿产物去猜。
    只做字符串体检，不碰文档，所以 dry-run 也能出这份警告。"""
    out = []
    for i, a in enumerate(rules):
        for j, b in enumerate(rules):
            if i >= j or not a.find or not b.find:
                continue
            if a.find in b.find or b.find in a.find:
                out.append("规则 %d「%s」与规则 %d「%s」的查找串互相包含："
                           "同时匹配会落在同一区间，内核判为冲突不落笔"
                           % (i + 1, a.find, j + 1, b.find))
            elif b.find in a.replace:
                out.append("规则 %d 替换出来的文字里含规则 %d 的查找串「%s」："
                           "若按 Word 那种逐条套用会被二次替换，本内核不会"
                           % (i + 1, j + 1, b.find))
    return out


# ---------- 字符数据编解码 ----------

def _esc(s):
    """字符数据只需要转义 & < >。引号在文本内容里不转义是合法的，
    多转一道等于把没改动的字节也改了 —— 和"只动字符数据"的立论冲突。"""
    out = []
    for ch in s:
        out.append({"&": "&amp;", "<": "&lt;", ">": "&gt;"}.get(ch, ch))
    return "".join(out).encode("utf-8")


def _unesc(b):
    s = b.decode("utf-8", "replace")
    s = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), s)
    # &amp; 必须最后换，否则 &amp;lt; 会被二次解码
    for a, r in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'),
                 ("&apos;", "'"), ("&amp;", "&")):
        s = s.replace(a, r)
    return s


# ---------- 词法：原始字节里的 <w:t> ----------

def tokenize(raw):
    """按文档序取每个 <w:t>。text 是**已解码**的 Python 文本。
    attrs 存**原始字节**（含紧跟标签名的那个空格）—— 一 strip，
    `<w:t xml:space>` 就会被拼成 `<w:txml:space>`，XML 当场作废。这是本轮第二个致命错。"""
    out = []
    for m in TOKEN_RE.finditer(raw):
        attrs = m.group(1)
        selfclose = m.group(2) == b"/>"
        out.append({"start": m.start(), "end": m.end(), "attrs": attrs,
                    "text": "" if selfclose else _unesc(m.group(3)),
                    "selfclose": selfclose})
    return out


def rebuild(tok, text):
    """按新文本重造这个 <w:t> 的字节。原则是**尽量少动**：
    原有属性一字不改；只在"新文本首尾带空格、且当前没声明 xml:space"时补一条。
    已有的 xml:space **不删** —— 它在没有首尾空格时同样合法，删它等于多改了字节。"""
    attrs = tok["attrs"]
    if text != text.strip() and ATTR_SPACE.search(attrs) is None:
        attrs = attrs + b' xml:space="preserve"'
    if not text:
        return b"<w:t" + attrs.rstrip() + b"/>"
    return b"<w:t" + attrs + b">" + _esc(text) + b"</w:t>"


def skeleton(raw):
    """把所有 <w:t> 掏空成自闭合、去掉 xml:space，剩下的字节就是"骨架"。
    骨架相同 = 标签序列/属性/顺序一个没动，只动了字符数据。
    （改前改后都走同一条规范化，所以"补了/没补 xml:space"在这里天然抵消。）"""
    return TOKEN_RE.sub(lambda m: b"<w:t"
                        + ATTR_SPACE.sub(b"", m.group(1)).rstrip() + b"/>", raw)


# ---------- 语法：谁和谁算"连续文本" ----------

def collect_groups(root):
    """返回 (groups, state)。groups 里每组是一段连续文本 [(occ_idx, text)]，
    遇 BREAK_TAGS 断开。occ_idx 必须和 tokenize() 的文档序一致。

    只走一遍全文档线性序：文本框里的嵌套 w:p 会作为普通子树继续走，
    所以同一个 run 不会被数两遍（区别于按 w:p 递归下降的写法）。
    """
    groups, buf = [], []
    state = {"idx": 0, "field": 0, "field_hits": 0, "del_hits": 0}

    def walk(el):
        for child in el:
            tag = child.tag
            if tag == W + "t":
                i = state["idx"]
                state["idx"] += 1
                if state["field"] > 0:
                    state["field_hits"] += 1      # 域结果，不动但如实报
                else:
                    buf.append((i, child.text or ""))
            elif tag in BREAK_TAGS:
                if buf:
                    # 必须拷一份：buf 是被反复清空的那一个对象，
                    # 直接 append 会让所有"断点前的组"都指向最终状态 —— 段边界全丢，
                    # 跨段落造出假命中、真命中反而被覆盖掉。这是本轮抓到的第一个致命错。
                    groups.append(buf[:])
                    del buf[:]
            elif tag == W + "fldChar":
                t = child.get(W + "fldCharType")
                if t == "begin":
                    state["field"] += 1
                elif t == "end":
                    state["field"] = max(0, state["field"] - 1)
            elif tag == W + "instrText":
                state["field_hits"] += 1
            elif tag == W + "delText":
                state["del_hits"] += 1
            walk(child)

    walk(root)
    if buf:
        groups.append(buf[:])
    return groups, state


def find_hits(text, rules):
    """一段连续文本里所有规则的命中 [(a, b, rule_idx)]。
    同一条规则内的命中天然不重叠（游标每次前进整个命中长度）。
    跨规则重叠 = 两条规则抢同一段文字：判成"冲突"，**整簇不落笔**。
    不选"哪条优先"，因为那等于替用户猜意图；猜错的代价是文档里静默多出奇怪的字。"""
    hits = []
    for ri, r in enumerate(rules):
        if not r.find:
            continue                      # 查找串为空 = 逐字插入，绝不执行
        pos = 0
        while True:
            i = text.find(r.find, pos)
            if i < 0:
                break
            hits.append((i, i + len(r.find), ri))
            pos = i + len(r.find)
    hits.sort(key=lambda h: (h[0], h[1], h[2]))
    clusters, cur, right = [], [], -1
    for h in hits:
        if cur and h[0] < right:          # 与当前簇相接（严格重叠，相邻不算）
            cur.append(h)
            right = max(right, h[1])
        else:
            if cur:
                clusters.append(cur)
            cur, right = [h], h[1]
    if cur:
        clusters.append(cur)
    clean, conflicts = [], 0
    for c in clusters:
        if len(set(x[2] for x in c)) > 1:
            conflicts += 1
        else:
            clean.extend(c)
    return clean, conflicts


def plan_replacement(raw, rules):
    """算出改写计划。返回 (insert, cut, stat)；insert/cut 以 <w:t> 序号为键。
    新文本整体落进命中起始的那个 run，后续 run 只截掉被吃掉的字符（run 本身和它的 rPr 保留）。
    ⚠️ insert 与 cut 的位置一律用**原文坐标**，合并回写时由 apply_edits 一次走到位移。"""
    toks = tokenize(raw)
    root = ET.fromstring(raw)
    groups, state = collect_groups(root)
    if state["idx"] != len(toks):
        raise ValueError("<w:t> 计数对不上（语法 %d / 词法 %d），拒绝改写"
                         % (state["idx"], len(toks)))
    insert, cut = {}, {}
    hits_n = conflicts = spanning = 0
    for grp in groups:
        joined = "".join(t for _, t in grp)
        found, cf = find_hits(joined, rules)
        conflicts += cf
        if not found:
            continue
        hits_n += len(found)
        offsets, pos = [], 0
        for (_idx, txt) in grp:
            offsets.append(pos)
            pos += len(txt)
        for (a, b, ri) in found:
            touched = [oi for oi in range(len(grp))
                       if max(a, offsets[oi]) < min(b, offsets[oi] + len(grp[oi][1]))]
            for oi in touched:
                idx, txt = grp[oi]
                sa, sb = max(a, offsets[oi]), min(b, offsets[oi] + len(txt))
                cut.setdefault(idx, []).append((sa - offsets[oi], sb - offsets[oi]))
            first = touched[0]
            insert.setdefault(grp[first][0], []).append(
                (max(a, offsets[first]) - offsets[first], rules[ri].replace))
            if len(touched) > 1:
                spanning += 1          # 命中跨 run：新文本整段落进首个 run，其余只截字
    return insert, cut, {"hits": hits_n, "conflicts": conflicts,
                         "spanning": spanning,
                         "field_skipped": state["field_hits"],
                         "del_kept": state["del_hits"]}


def apply_edits(text, dels, inss):
    """一次遍历把"删除区间 + 插入"落到原文上。
    这是这个内核最容易写错的地方：同一段里两次命中时，**先删会让后面的插入坐标整体前移**，
    所以必须按原文坐标同时走，不能分两趟。"""
    if not dels and not inss:
        return text
    keep = [True] * (len(text) + 1)
    for (a, b) in dels:
        for i in range(a, b):
            keep[i] = False
    at = {}
    for (p, new) in inss:
        at.setdefault(p, []).append(new)
    out = []
    for i in range(len(text) + 1):
        for new in at.get(i, ()):
            out.append(new)
        if i < len(text) and keep[i]:
            out.append(text[i])
    return "".join(out)


def splice(raw, insert, cut):
    """按计划重写，其余字节原样拷贝。"""
    toks = tokenize(raw)
    out, cursor = [], 0
    for i, tk in enumerate(toks):
        if i not in insert and i not in cut:
            continue
        text = apply_edits(tk["text"], cut.get(i, ()), insert.get(i, ()))
        out.append(raw[cursor:tk["start"]])
        out.append(rebuild(tk, text))
        cursor = tk["end"]
    out.append(raw[cursor:])
    return b"".join(out)


def replace_props(raw, rules):
    """docProps（标题/作者/公司）走**同一套手术**：同时匹配、冲突不落笔。
    早先这里是 `for r in rules: str.replace()`，等于偷偷用了"逐条套用"语义，
    和正文的行为不一致 —— 同一个词在正文里没改、在作者栏里改了，是最难查的那种分裂。
    返回 (new_bytes, 命中数, 冲突数)。"""
    n = [0, 0]

    def rep(m):
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        text = _unesc(inner)
        found, cf = find_hits(text, rules)
        n[1] += cf
        if not found:
            return m.group(0)
        n[0] += len(found)
        new = apply_edits(text, [(a, b) for a, b, _ in found],
                          [(a, rules[ri].replace) for a, _b, ri in found])
        head = b"<" + tag + attrs
        if new != new.strip() and ATTR_SPACE.search(attrs) is None:
            head += b' xml:space="preserve"'
        if not new:
            return head + b"/>"
        return head + b">" + _esc(new) + b"</" + tag + b">"

    return PROPS_TEXT.sub(rep, raw), n[0], n[1]


# ---------- 单个文档 ----------

def looks_encrypted(z):
    names = set(z.namelist())
    return "EncryptedPackage" in names or "enclosure.xml" in names


def process(path, rules, out_path=None, dry_run=False):
    """处理一个 .docx。默认**不覆盖原文件**：dry_run 只出报告，真做就写 out_path。
    未改动的部件连 zip 元数据一起原样搬。"""
    rep = {"file": path, "status": "ok", "reason": "", "hits": 0,
           "conflicts": 0, "spanning": 0, "field_skipped": 0, "del_kept": 0,
           "rule_warnings": analyze_rules(rules),
           "parts": [], "skeleton_ok": True}
    try:
        zin = zipfile.ZipFile(path)
    except Exception as e:
        rep.update(status="skipped", reason="不是可读的 docx：%s" % e)
        return rep
    with zin:
        if looks_encrypted(zin):
            rep.update(status="skipped", reason="带打开密码，不碰（红线）")
            return rep
        items = []
        for info in zin.infolist():
            name, raw = info.filename, zin.read(info.filename)
            new = raw
            if BODY_PART.match(name):
                try:
                    insert, cut, stat = plan_replacement(raw, rules)
                except Exception as e:
                    rep.update(status="skipped",
                               reason="%s 解析失败，整份跳过：%s" % (name, e))
                    return rep
                rep["conflicts"] += stat["conflicts"]
                rep["spanning"] += stat["spanning"]
                rep["field_skipped"] += stat["field_skipped"]
                rep["del_kept"] += stat["del_kept"]
                if stat["hits"]:
                    new = splice(raw, insert, cut)
                    rep["hits"] += stat["hits"]
                    rep["parts"].append(name)
                    if skeleton(new) != skeleton(raw):
                        rep["skeleton_ok"] = False
            elif name in ("docProps/core.xml", "docProps/app.xml"):
                new, h, c = replace_props(raw, rules)
                rep["conflicts"] += c
                if h:
                    rep["hits"] += h
                    rep["parts"].append(name)
            items.append((info, new))
        if rep["status"] != "ok" or dry_run or rep["hits"] == 0:
            return rep
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info, new in items:
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zi.internal_attr = info.internal_attr
                zi.create_system = info.create_system
                zout.writestr(zi, new)
    return rep


def verify(src, dst):
    """独立复核（不靠改写时那一刻的自我感觉）：
    未改动的部件字节必须完全一致；改过的部件骨架必须一致；部件清单必须一致。"""
    out = {"same_parts": 0, "diff_parts": [], "skeleton_ok": True, "name_mismatch": []}
    a, b = zipfile.ZipFile(src), zipfile.ZipFile(dst)
    with a, b:
        na, nb = set(a.namelist()), set(b.namelist())
        if na != nb:
            out["name_mismatch"] = sorted(na ^ nb)
        for n in sorted(na & nb):
            ra, rb = a.read(n), b.read(n)
            if ra == rb:
                out["same_parts"] += 1
                continue
            out["diff_parts"].append(n)
            if BODY_PART.match(n) and skeleton(rb) != skeleton(ra):
                out["skeleton_ok"] = False
    return out


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()
