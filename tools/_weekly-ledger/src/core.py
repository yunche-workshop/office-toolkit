# -*- coding: utf-8 -*-
"""周报簿 · 内核（第四个工具）

它是什么：**素材账本 + 拼装器**。平时随手记一条，周五按模板拼成能交出去的
Word / Excel / 纯文本。
它不是什么：**不是"帮你写周报"**。本文件里没有任何一个字是工具替你编的 ——
所有正文都来自你录进去的条目。周报在银行里是要签字的东西，工具替你补内容
就是造假，这条边界比功能清单重要。

设计上的三条硬约束（继承前三个工具）：
1. 只用标准库（sqlite3 / datetime / json / zipfile / xml / re）。
2. 不联网，代码里一行网络请求都没有；数据全在本地一个 sqlite 文件里。
3. 可复现：同样的条目 + 同样的模板，导出的字节必须一样（见 ooxml.write_package）。
"""
import datetime as _dt
import json
import os
import re
import sqlite3
import sys
import time

from ooxml import build_docx, build_xlsx, esc  # noqa: F401  (esc 给导出文件名/校验用)

VERSION = "0.1.0"
APP_NAME = "周报簿"
TOOL_ID = "weekly-ledger"

# 默认类别。运维条线的通用分法；界面和 config 都能改，改了不影响历史条目
# （历史条目里的 category 是文本，不做外键 —— 删类别不会把你的记录弄丢）。
DEFAULT_CATEGORIES = ["变更", "故障", "巡检", "会议", "学习", "其他"]

# 默认模板：三栏。source 是固定枚举，写错就报错，不静默丢内容 ——
# "我以为模板里有这一栏，结果导出时它悄悄没了"是这类工具最难发现的坑。
DEFAULT_TEMPLATE = [
    {"title": "一、本周主要工作", "source": "entries", "by_category": True},
    {"title": "二、存在的问题与需协调事项", "source": "issues"},
    {"title": "三、下周工作计划", "source": "plans"},
]
SOURCES = ("entries", "issues", "plans", "manual", "none")

DAY_RE = re.compile(r"^(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})$")


# ================================ 目录 ================================

def is_frozen():
    return getattr(sys, "frozen", False)


BASE_DIR_KIND = ""


def base_dir():
    """exe 同目录优先（便携）；不可写时回落 %APPDATA%。

    和喝水提醒同一个坑：以前回落是完全静默的，结果用户改的是 exe 旁边那份、
    程序读的是 APPDATA 那份。这里记下来源，界面要说清楚。
    """
    global BASE_DIR_KIND
    if is_frozen():
        candidate = os.path.dirname(os.path.abspath(sys.executable))
    else:
        candidate = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        probe = os.path.join(candidate, ".write_test")
        with open(probe, "w") as fh:
            fh.write("1")
        os.remove(probe)
        BASE_DIR_KIND = "portable"
        return candidate
    except Exception:
        root = os.environ.get("APPDATA") or os.path.expanduser("~")
        fallback = os.path.join(root, APP_NAME)
        os.makedirs(fallback, exist_ok=True)
        BASE_DIR_KIND = "appdata"
        return fallback


def db_path(root=None):
    return os.path.join(root or base_dir(), "data", "ledger.sqlite")


# ================================ 日期与周 ================================

def norm_day(value):
    """把 '2026-10-5' / '2026/10/05' / '20261005' 统一成 '2026-10-05'。

    故意严格：非法就抛中文错，不"顺手猜一个日期"。猜错日期 = 记到别人那一周。
    """
    s = str(value).strip()
    m = DAY_RE.match(s)
    if not m:
        raise ValueError("日期看不明白：%r（要 2026-10-05 这种写法）" % value)
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        _dt.date(y, mo, d)          # 光靠正则挡不住 2026-02-30 和 2026-13-01
    except ValueError as exc:
        raise ValueError("日期不合法：%s（%s）" % (s, exc))
    return "%04d-%02d-%02d" % (y, mo, d)


def to_date(day):
    return _dt.date(*(int(x) for x in norm_day(day).split("-")))


def monday_of(day=None):
    d = to_date(day) if day else _dt.date.today()
    return d - _dt.timedelta(days=d.weekday())


def week_of(day=None):
    """返回 (周一, 周日, '2026-W41')。用 ISO 周：跨年那周不会算错。"""
    mon = monday_of(day)
    iso = mon.isocalendar()
    return mon, mon + _dt.timedelta(days=6), "%04d-W%02d" % (iso[0], iso[1])


def week_label(day=None):
    mon, sun, tag = week_of(day)
    return "%s（%s 至 %s）" % (tag, mon.strftime("%m-%d"), sun.strftime("%m-%d"))


def days_between(a, b):
    return (to_date(b) - to_date(a)).days


def norm_hours(value):
    s = str(value).strip()
    if s in ("", "-", "—"):
        return 0.0
    try:
        f = float(s)
    except (TypeError, ValueError):
        raise ValueError("耗时得是数字：%r" % value)
    if f < 0 or f > 24:
        raise ValueError("耗时超出合理范围（0–24 小时）：%s" % value)
    return round(f, 2)


# ================================ 库 ================================

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL,
  category TEXT NOT NULL,
  text TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  system TEXT NOT NULL DEFAULT '',
  hours REAL NOT NULL DEFAULT 0,
  coord TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'done',
  exported TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_day ON entries(day);
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  due TEXT NOT NULL DEFAULT '',
  need TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trash(
  id INTEGER PRIMARY KEY,
  day TEXT, category TEXT, text TEXT, detail TEXT, system TEXT,
  hours REAL, coord TEXT, status TEXT, exported TEXT, created TEXT,
  deleted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path=None):
    con = sqlite3.connect(path or db_path())
    con.row_factory = sqlite3.Row
    # 银行机器会硬关机。默认 journal 模式下 synchronous=FULL 才保证
    # "已经报存成功的条目"不会因为掉电留在半截状态。
    con.execute("PRAGMA synchronous=FULL")
    con.executescript(SCHEMA)
    if get_config(con, "template") is None:
        set_config(con, "template", json.dumps(DEFAULT_TEMPLATE, ensure_ascii=False))
    if get_config(con, "categories") is None:
        set_config(con, "categories", json.dumps(DEFAULT_CATEGORIES, ensure_ascii=False))
    con.commit()
    return con


def get_config(con, key, default=None):
    row = con.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_config(con, key, value):
    con.execute("INSERT INTO config(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    con.commit()


def categories(con):
    return json.loads(get_config(con, "categories") or "[]") or list(DEFAULT_CATEGORIES)


def template(con):
    return json.loads(get_config(con, "template") or "null") or list(DEFAULT_TEMPLATE)


def now_stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ================================ 条目 ================================

def add_entry(con, day, category, text, detail="", system="", hours=0, coord=""):
    """coord = 「需协调事项」那一栏要单独说的话。

    刻意不复用 text：故障处置既要写进"本周工作"、又要在"需协调"里说一句诉求，
    同一句话在两栏出现两次，领导一眼就看出是复制的。所以第二栏用的是这句话，
    没填就不进第二栏（而不是把原文再打印一遍）。
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("正文是空的，没东西可记")
    if len(text) > 2000:
        raise ValueError("单条正文超过 2000 字（%d 字）；要写这么多就该拆成两条" % len(text))
    day = norm_day(day)
    if day > (_dt.date.today() + _dt.timedelta(days=1)).strftime("%Y-%m-%d"):
        raise ValueError("记到了未来：%s，今天才 %s" % (day, _dt.date.today()))
    if category not in categories(con):
        raise ValueError("类别「%s」不在清单里（现有：%s）" % (category, "、".join(categories(con))))
    cur = con.execute(
        "INSERT INTO entries(day,category,text,detail,system,hours,coord,status,exported,created)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (day, category, text, (detail or "").strip(), (system or "").strip(),
         norm_hours(hours), (coord or "").strip(), "done", "", now_stamp()))
    con.commit()
    return cur.lastrowid


def update_entry(con, eid, **fields):
    allowed = {"day", "category", "text", "detail", "system", "hours", "coord", "status"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError("不认识的字段：%s（能改的只有 %s）" % (sorted(unknown), sorted(allowed)))
    if not fields:
        return False
    if "day" in fields:
        fields["day"] = norm_day(fields["day"])
    if "hours" in fields:
        fields["hours"] = norm_hours(fields["hours"])
    if "coord" in fields:
        fields["coord"] = (str(fields["coord"]) if fields["coord"] is not None else "").strip()
    if "text" in fields and not str(fields["text"]).strip():
        raise ValueError("正文不能改成空")
    sets = ",".join("%s=?" % k for k in fields)
    con.execute("UPDATE entries SET %s WHERE id=?" % sets,
                tuple(fields.values()) + (eid,))
    con.commit()
    return con.execute("SELECT changes() AS n").fetchone()["n"] > 0


def entries_in_week(con, day=None):
    mon, sun, _tag = week_of(day)
    return con.execute(
        "SELECT * FROM entries WHERE day>=? AND day<=? "
        "ORDER BY day ASC, category ASC, id ASC",
        (mon.strftime("%Y-%m-%d"), sun.strftime("%Y-%m-%d"))).fetchall()


def entry_by_id(con, eid):
    return con.execute("SELECT * FROM entries WHERE id=?", (eid,)).fetchone()


def delete_entry(con, eid):
    """真删之前先整行进 trash，界面才能给"撤销"。"""
    row = entry_by_id(con, eid)
    if row is None:
        return False
    con.execute("INSERT INTO trash(id,day,category,text,detail,system,hours,coord,status,"
                "exported,created,deleted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (row["id"], row["day"], row["category"], row["text"], row["detail"],
                 row["system"], row["hours"], row["coord"], row["status"], row["exported"],
                 row["created"], now_stamp()))
    con.execute("DELETE FROM entries WHERE id=?", (eid,))
    con.commit()
    return True


def restore_entry(con, eid):
    row = con.execute("SELECT * FROM trash WHERE id=?", (eid,)).fetchone()
    if row is None:
        return False
    con.execute("INSERT INTO entries(id,day,category,text,detail,system,hours,coord,status,"
                "exported,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (row["id"], row["day"], row["category"], row["text"], row["detail"],
                 row["system"], row["hours"], row["coord"], row["status"], row["exported"],
                 row["created"]))
    con.execute("DELETE FROM trash WHERE id=?", (eid,))
    con.commit()
    return True


def mark_exported(con, eids, tag):
    """记上"这条进过哪一期周报"，界面才能提醒别重复交。"""
    con.executemany("UPDATE entries SET exported=? WHERE id=?",
                    [(tag, e) for e in eids])
    con.commit()
    return len(eids)


def unexported_entries(con, day=None):
    """上周及更早、还没进过任何一期的条目 —— 界面上叫"待结转"，不自动塞进本周。
    自动塞就是替你编内容了（那些事可能早就交过了）。"""
    mon = monday_of(day)
    return con.execute(
        "SELECT * FROM entries WHERE day<? AND exported='' ORDER BY day ASC, id ASC",
        (mon.strftime("%Y-%m-%d"),)).fetchall()


# ================================ 计划 ================================

def add_plan(con, text, due="", need=""):
    text = (text or "").strip()
    if not text:
        raise ValueError("计划内容不能为空")
    if due:
        due = norm_day(due)
    cur = con.execute("INSERT INTO plans(text,due,need,status,created) VALUES(?,?,?,?,?)",
                      (text, due, (need or "").strip(), "open", now_stamp()))
    con.commit()
    return cur.lastrowid


def plans_open(con):
    return con.execute("SELECT * FROM plans WHERE status='open' ORDER BY id ASC").fetchall()


def close_plan(con, pid):
    con.execute("UPDATE plans SET status='done' WHERE id=?", (pid,))
    con.commit()


# ================================ 相似度（防重复提交） ================================

def _bigrams(text):
    t = re.sub(r"\s+", "", str(text))
    return set(t[i:i + 2] for i in range(len(t) - 1))


def similarity(a, b):
    """字符二元组的 Jaccard。只用来给"这周和上周像不像"一个提示，不做判定。"""
    sa, sb = _bigrams(a), _bigrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def repeat_candidates(con, text, day=None):
    """和上一周重过的条目：[(id, 相似度, 原文)]。阈值 0.55，界面标个"像"。"""
    mon = monday_of(day)
    prev_mon = mon - _dt.timedelta(days=7)
    prev_sun = prev_mon + _dt.timedelta(days=6)
    rows = con.execute("SELECT id,text FROM entries WHERE day>=? AND day<=?",
                       (prev_mon.strftime("%Y-%m-%d"), prev_sun.strftime("%Y-%m-%d"))).fetchall()
    out = []
    for r in rows:
        s = similarity(text, r["text"])
        if s >= 0.55:
            out.append((r["id"], round(s, 3), r["text"]))
    return sorted(out, key=lambda x: -x[1])


# ================================ 拼装 ================================

def _section_items(source, week_entries, plans, manual):
    if source == "entries":
        return week_entries
    if source == "issues":
        # 这一栏取的是「需协调」那句单独的话，不是把原事项目再抄一遍。
        # 同一句话在"本周工作"和"存在问题"里各出现一次，领导一眼就看出是复制的。
        out = []
        for e in week_entries:
            coord = (e["coord"] or "").strip()
            if coord:
                out.append(dict(e, text=coord))
        return out
    if source == "plans":
        return plans
    if source == "manual":
        return [{"text": t} for t in (manual or [])]
    if source == "none":
        return []
    raise ValueError("模板里这一栏的 source 不认识：%r（只认 %s）" % (source, list(SOURCES)))


def assemble(con, day=None, manual=None, reporter="", dept="", title=""):
    mon, sun, tag = week_of(day)
    weeks_entries = entries_in_week(con, day)
    plans = plans_open(con)
    tpl = template(con)
    title = title or "周工作汇报"
    sections = []
    for sec in tpl:
        src = sec.get("source", "entries")
        items = _section_items(src, weeks_entries, plans, manual or [])
        shown = []
        if sec.get("by_category"):
            # 先统一成 dict：entries 是 sqlite3.Row（没有 .get），plans/manual 是 dict，
            # 混在一起按类别分组时最容易踩属性访问的坑。
            items = [e if isinstance(e, dict) else dict(e) for e in items]
            order, buckets = [], {}
            for e in items:
                cat = e.get("category") or "未分类"
                if cat not in order:
                    order.append(cat)
                buckets.setdefault(cat, []).append(e)
            for cat in order:
                for e in buckets[cat]:
                    shown.append(dict(e, prefix="【%s】" % cat))
        else:
            shown = [dict(e, prefix="") for e in items]
        sections.append({"title": sec.get("title", ""), "source": src, "items": shown})

    blocks = [("title", title)]
    meta = "汇报期间：%s    填报人：%s    部门：%s" % (
        week_label(day), reporter or "—", dept or "—")
    blocks.append(("kv", meta))
    for sec in sections:
        blocks.append(("h", sec["title"]))
        if not sec["items"]:
            blocks.append(("none", "（这一栏我这边确实没有内容，留空）"))
            continue
        for i, it in enumerate(sec["items"], 1):
            line = "%d. %s%s" % (i, it["prefix"], it["text"])
            extra = []
            if it.get("system"):
                extra.append("影响系统：" + it["system"])
            if it.get("due"):
                extra.append("计划完成：" + it["due"])
            if it.get("need"):
                extra.append("需协调：" + it["need"])
            if extra:
                line += "（" + "；".join(extra) + "）"
            blocks.append(("li", line))
    detail_rows = [[e["day"], e["category"], e["text"], e["system"],
                    ("%g" % e["hours"]) if e["hours"] else "",
                    (e["coord"] or "").strip()]
                   for e in weeks_entries]
    plan_rows = [[str(i), p["text"], p["due"], p["need"]]
                 for i, p in enumerate(plans, 1)]
    stat_map, stat_order = {}, []
    for e in weeks_entries:
        if e["category"] not in stat_map:
            stat_map[e["category"]] = [0, 0.0]
            stat_order.append(e["category"])
        stat_map[e["category"]][0] += 1
        stat_map[e["category"]][1] += e["hours"]
    stat_rows = [[c, str(stat_map[c][0]), "%g" % round(stat_map[c][1], 2)] for c in stat_order]
    return {"week_tag": tag, "monday": mon.strftime("%Y-%m-%d"),
            "sunday": sun.strftime("%Y-%m-%d"), "label": week_label(day),
            "title": title, "reporter": reporter, "dept": dept,
            "sections": sections, "blocks": blocks,
            "detail_header": ["日期", "类别", "事项描述", "影响系统", "耗时(h)", "需协调事项"],
            "detail_rows": detail_rows,
            "plan_header": ["序号", "计划事项", "计划完成时间", "需协调资源"],
            "plan_rows": plan_rows,
            "stat_header": ["类别", "条数", "合计耗时(h)"], "stat_rows": stat_rows,
            "entry_ids": [e["id"] for e in weeks_entries],
            "empty": not weeks_entries}


def to_text(data):
    """纯文本版：贴进 OA 表单或邮件正文用，也是界面预览的内容。"""
    lines = [data["title"],
             "汇报期间：%s    填报人：%s    部门：%s"
             % (data["label"], data["reporter"] or "—", data["dept"] or "—"), ""]
    for sec in data["sections"]:
        lines.append(sec["title"])
        if not sec["items"]:
            lines.append("（这一栏我这边确实没有内容，留空）")
        # 每栏各自从 1 编号，和 docx 版一致 —— 文本版和 Word 版编号不一样，
        # 照着核对的人会以为少写了一条。
        for i, it in enumerate(sec["items"], 1):
            lines.append("%d. %s%s" % (i, it["prefix"], it["text"]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ================================ 导出 ================================

def _free_path(out_dir, base, ext):
    """不覆盖已有文件：同名就加 (2)(3)。覆盖别人的周报文件是不可逆的损失。"""
    p = os.path.join(out_dir, base + ext)
    i = 2
    while os.path.exists(p):
        p = os.path.join(out_dir, "%s(%d)%s" % (base, i, ext))
        i += 1
    return p


def export_docx(con, out_dir, day=None, **kw):
    data = assemble(con, day=day, **kw)
    path = _free_path(out_dir, "周报_%s" % data["week_tag"], ".docx")
    build_docx(path, data["blocks"], title=data["title"], author=data["reporter"])
    mark_exported(con, data["entry_ids"], data["week_tag"])
    return path, data


def export_xlsx(con, out_dir, day=None, **kw):
    data = assemble(con, day=day, **kw)
    path = _free_path(out_dir, "周报_%s" % data["week_tag"], ".xlsx")
    build_xlsx(path, [
        ("本周工作明细",
         data["detail_header"], data["detail_rows"], [12, 8, 40, 14, 9, 26]),
        ("下周计划", data["plan_header"], data["plan_rows"], [6, 42, 16, 20]),
        ("本周统计", data["stat_header"], data["stat_rows"], [10, 8, 12]),
    ])
    mark_exported(con, data["entry_ids"], data["week_tag"])
    return path, data


def export_txt(con, out_dir, day=None, **kw):
    data = assemble(con, day=day, **kw)
    path = _free_path(out_dir, "周报_%s" % data["week_tag"], ".txt")
    with open(path, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(to_text(data))
    mark_exported(con, data["entry_ids"], data["week_tag"])
    return path, data
