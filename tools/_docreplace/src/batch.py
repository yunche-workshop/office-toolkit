# -*- coding: utf-8 -*-
"""目录级批处理：一个文件夹进、一批 .docx 出，**原件一个字节都不动**。

这一层不碰 XML（那是 core.py 的事），它只管四件会真出事的地方：

1. **原件只读**。本模块唯一的写入目标是 `out_root` 底下（产物 + manifest + 报告），
   并且拒绝 `out_root` 落在源目录里面/身上 —— 否则下一次扫描会把自己刚生成的文件再改一遍，
   命中数翻倍，用户看到的报告就是假的。
2. **看得见的跳过**。加密件、坏包、`.doc/.wps` 这些"本版不做"的格式，全部进报告并给原因。
   批量工具最坏的失败不是报错，是**默默少做 35% 的文档**而用户以为做完了。
3. **可撤销**。每次真做写一份 manifest（源/目标/两侧 sha256/命中数）。
   `undo()` 只删"当前字节仍等于 manifest 里那条记录"的目标文件 —— 万一用户自己改过或
   同名撞上了别的文件，宁可不删并报告，也不拿目录当靶子清。
4. **报告里没有正文**。只出相对路径、部件名、计数、原因。这条是给"把报告截图发群里"
   留的安全边界：命中报告本身不该成为第二份泄密源。

规则语义沿用 core.py：**所有规则同时匹配，抢同一段就整簇不落笔并报冲突**。
"""
import hashlib
import json
import os
import time

import core

SUPPORTED = (".docx",)
OFFICE_OTHER = (".doc", ".wps", ".dot", ".dotx", ".rtf")
MANIFEST = "docreplace_manifest_%s.json"
REPORT = "docreplace_report_%s.md"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files(root):
    """递归、排序、跳过 Word 自己的临时文件（`~$xxx.docx` 打不开也不该碰）。"""
    out = []
    for dirpath, dirnames, names in os.walk(root):
        dirnames.sort()
        for n in sorted(names):
            if n.startswith("~$"):
                continue
            out.append(os.path.join(dirpath, n))
    return out


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _inside(child, parent):
    try:
        return os.path.commonpath([os.path.abspath(child), os.path.abspath(parent)]) \
            == os.path.abspath(parent)
    except ValueError:
        return False


def check_roots(root, out_root):
    """返回错误串；空 = 可以开工。"""
    if not os.path.isdir(root):
        return "源目录不存在：%s" % root
    if _same(root, out_root):
        return "输出目录不能和源目录同一个 —— 那等于往原件上写"
    if _inside(out_root, root):
        return "输出目录不能放在源目录里面 —— 下一次扫描会把自己生成的文件再改一遍"
    if _inside(root, out_root):
        return "源目录在输出目录里面 —— 同一个理由，会自我叠加"
    return ""


def run(root, out_root, rules, dry_run=False, progress=None, write_report=False):
    """扫 `root`，按 `rules` 替换，产物镜像到 `out_root`（保持相对路径）。

    返回一个 summary dict：`report` 是给人看的 markdown（**永远在内存里，界面直接渲染**），
    `items` 是给机器看的逐文件记录。`dry_run=True` 时**任何文件都不写**。

    `write_report` 默认关：命令行只需要 stdout 那几行摘要，往用户刚选的目录里
    凭空扔一个 .md 是脏的。manifest 反过来 —— 真跑就**一定**写，它是"可撤销"这条
    承诺的凭据，不能由调用方随手关掉。两者都是路径+计数，不含正文。
    """
    err = check_roots(root, out_root)
    if err:
        return {"status": "rejected", "reason": err, "report": "不能开工：%s" % err}
    ts = time.strftime("%Y%m%d-%H%M%S")
    manifest_path = os.path.join(out_root, MANIFEST % ts)
    report_path = os.path.join(out_root, REPORT % ts)

    files = iter_files(root)
    items, skipped, unsupported, no_hit = [], [], [], 0
    ignored = 0
    conflicts = 0
    field_skipped = del_kept = 0
    for i, path in enumerate(files):
        rel = os.path.relpath(path, root)
        ext = os.path.splitext(path)[1].lower()
        if progress:
            progress(i + 1, len(files), rel)
        if ext not in SUPPORTED:
            if ext in OFFICE_OTHER:
                unsupported.append({"file": rel, "ext": ext,
                                    "reason": "这版只做 .docx；%s 是 OLE 二进制，"
                                              "纯标准库读不了（不是失败，是范围）" % ext})
            else:
                ignored += 1
            continue
        dst = os.path.join(out_root, rel)
        if not dry_run:
            # 先把镜像目录建出来：core 是"改完才写"，写入目标所在目录不存在会当场炸，
            # 而一批 6600 份文档里任何一次没兜住的异常都不该让整批停在第 37 份上。
            os.makedirs(os.path.dirname(dst) or out_root, exist_ok=True)
        try:
            rep = core.process(path, rules, out_path=None if dry_run else dst,
                               dry_run=dry_run)
        except Exception as e:
            skipped.append({"file": rel,
                            "reason": "处理时抛异常（%s），原件未动" % type(e).__name__})
            continue
        conflicts += rep["conflicts"]
        field_skipped += rep["field_skipped"]
        del_kept += rep["del_kept"]
        if rep["status"] != "ok":
            skipped.append({"file": rel, "reason": rep["reason"]})
            continue
        if rep["hits"] == 0:
            no_hit += 1
            continue
        if dry_run:
            items.append({"file": rel, "hits": rep["hits"], "parts": rep["parts"],
                          "conflicts": rep["conflicts"], "skeleton_ok": rep["skeleton_ok"]})
            continue
        if not os.path.exists(dst):          # 内核零命中才不落盘；落没落要问自己
            no_hit += 1
            continue
        items.append({"file": rel, "out": os.path.relpath(dst, out_root),
                      "hits": rep["hits"], "parts": rep["parts"],
                      "conflicts": rep["conflicts"], "skeleton_ok": rep["skeleton_ok"],
                      "src_sha256": sha256(path), "dst_sha256": sha256(dst)})
    summary = {
        "status": "ok", "root": os.path.abspath(root),
        "out_root": os.path.abspath(out_root), "dry_run": dry_run,
        "rules": [{"find": r.find, "replace": r.replace} for r in rules],
        "warnings": core.analyze_rules(rules),
        "scanned": len(files), "candidates": len(files) - ignored,
        "replaced": items, "no_hit": no_hit, "skipped": skipped,
        "unsupported": unsupported, "ignored": ignored,
        "conflicts": conflicts, "field_skipped": field_skipped, "del_kept": del_kept,
        "manifest_path": None if dry_run or not items else manifest_path,
        "report_path": None if (dry_run or not write_report) else report_path,
    }
    summary["report"] = render(summary)
    if not dry_run and (write_report or items):
        # manifest 是真跑的凭据（有产物就必须有它），报告是可选的。
        os.makedirs(out_root, exist_ok=True)
        if write_report:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(summary["report"])
        if items:
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump({"created": ts, "root": summary["root"],
                           "out_root": summary["out_root"], "rules": summary["rules"],
                           "items": items}, f, ensure_ascii=False, indent=1)
    return summary


def render(s):
    """报告：**只出路径、计数、原因**，一个字的文档正文都不出。"""
    L = []
    L.append("# Word 批量替换 · 命中报告")
    L.append("")
    L.append("- 时间：%s%s" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                               "（**空跑预览，一个文件都没写**）" if s["dry_run"] else ""))
    L.append("- 源目录：`%s`" % s["root"])
    L.append("- 输出目录：`%s`" % s["out_root"])
    L.append("- 扫描 %d 个文件，其中 Word 类 %d 个" % (s["scanned"], s["candidates"]))
    L.append("- **改了 %d 份**，无命中 %d 份，跳过 %d 份，本版不支持的 Office 文件 %d 份"
             % (len(s["replaced"]), s["no_hit"], len(s["skipped"]), len(s["unsupported"])))
    total_hits = sum(x["hits"] for x in s["replaced"])
    L.append("- 命中总数 %d；规则冲突 %d 处（冲突的地方**一个字都没改**，见下表）；"
             "域代码跳过 %d 处；修订删除保持原样 %d 处"
             % (total_hits, s["conflicts"], s["field_skipped"], s["del_kept"]))
    if s["warnings"]:
        L.append("")
        L.append("## ⚠️ 规则表体检（顺序会影响结果，动手前先看）")
        for w in s["warnings"]:
            L.append("- %s" % w)
    L.append("")
    L.append("## 规则")
    L.append("")
    L.append("| # | 查找 | 替换为 |")
    L.append("|---|---|---|")
    for i, r in enumerate(s["rules"], 1):
        L.append("| %d | %s | %s |" % (i, r["find"] or "（空）",
                                       r["replace"] or "（删除）"))
    L.append("")
    L.append("## 逐文件")
    L.append("")
    if s["replaced"]:
        L.append("| 文件 | 命中 | 改到的部件 | 冲突 | 骨架自证 |")
        L.append("|---|---|---|---|---|")
        for x in s["replaced"]:
            L.append("| %s | %d | %s | %d | %s |"
                     % (x["file"], x["hits"], "、".join(os.path.basename(p)
                                                        for p in x["parts"]),
                        x["conflicts"], "通过" if x["skeleton_ok"] else "**没通过**"))
    else:
        L.append("（没有任何文件被改动）")
    if s["skipped"]:
        L.append("")
        L.append("## 跳过的（打开失败/带密码，原件未动）")
        L.append("")
        for x in s["skipped"]:
            L.append("- %s —— %s" % (x["file"], x["reason"]))
    if s["unsupported"]:
        L.append("")
        L.append("## 这版不支持的 Office 文件（**明确列出，不算做完**）")
        L.append("")
        for x in s["unsupported"]:
            L.append("- %s —— %s" % (x["file"], x["reason"]))
    if not s["dry_run"]:
        L.append("")
        if s["manifest_path"]:
            L.append("原件一个都没动；要反悔就删掉输出目录，或撤销这一次："
                     "`python src/main.py --undo \"%s\"`。" % s["manifest_path"])
        else:
            L.append("原件一个都没动，这一份也没有任何东西被改动，所以没有 manifest 可撤销。")
    return "\n".join(L) + "\n"


def undo(manifest_path):
    """按 manifest 撤销：**只删当前字节仍等于记录的那些产物**。
    被用户改过、或已经不存在的，一律不动并如实报出来。"""
    with open(manifest_path, encoding="utf-8") as f:
        m = json.load(f)
    deleted, kept = [], []
    for it in m["items"]:
        dst = os.path.join(m["out_root"], it["out"])
        if not os.path.exists(dst):
            kept.append({"file": it["file"], "why": "产物已经不在了，不动"})
            continue
        if sha256(dst) != it["dst_sha256"]:
            kept.append({"file": it["file"], "why": "产物字节和当初记的不一样（有人改过？）—— 不敢删"})
            continue
        os.remove(dst)
        deleted.append(it["file"])
    _prune_empty(m["out_root"])
    return {"deleted": deleted, "kept": kept}


def _prune_empty(root):
    """撤销后把空掉的镜像目录收掉，但**绝不删输出目录本身**（里面还躺着报告和 manifest）。"""
    for dirpath, dirnames, names in sorted(os.walk(root), key=lambda x: -len(x[0])):
        if os.path.normcase(dirpath) == os.path.normcase(root):
            continue
        if not names and not dirnames:
            try:
                os.rmdir(dirpath)
            except OSError:
                pass
