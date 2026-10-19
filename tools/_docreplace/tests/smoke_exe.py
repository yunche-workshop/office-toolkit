# -*- coding: utf-8 -*-
"""smoke_exe.py —— 打包**之后**的实测（不进门禁：它要真 exe，而门禁任何机器都得能跑）。

为什么单开这一个文件：单测测的是源码，源码绿了不等于 exe 绿。onefile 解压到临时目录、
控制台默认编码是 GBK 不是 UTF-8、双击时 cwd 是 System32 —— 这三件事只在产物身上才发生，
`--help` 里写的路径规则、"按回车关闭窗口"这些承诺，都得拿 exe 本身兑一次。

跑法（先打包）：
    C:/Users/Mu/.workbuddy/binaries/python/envs/tk38/Scripts/python.exe build.py
    python -X utf8 tests/smoke_exe.py

三条刻意的写法：
  · **全程只用当场自造的样例文档**，绝不碰任何真实工作文档；产物只落临时目录。
  · 子进程 `stdin=DEVNULL`：打包后会等回车，给它 EOF 就不会挂住脚本（那条路本身也要跑一遍）。
  · 不覆写任何环境变量，解码时按 utf-8 / gb18030 依次试 —— 我们要看的是 exe **自己**
    往控制台里写了什么编码，不是我们替它调好了什么。
"""
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TOOLS, "src"))
sys.path.insert(0, HERE)

import core             # noqa: E402
import fixtures_doc as F  # noqa: E402

EXE_BUILT = os.path.join(TOOLS, "dist", core.APP_NAME + ".exe")
BASE = os.path.join(os.environ.get("TEMP") or os.environ["LOCALAPPDATA"],
                    "dr_exe_smoke", "批量测试")        # 目录名带中文，顺带验非 ASCII 路径
SRC = os.path.join(BASE, "文档")
OUT = os.path.join(BASE, "改好")
EXE = os.path.join(BASE, core.APP_NAME + ".exe")
RULES = os.path.join(BASE, "rules.txt")
BODY_PHRASE = "本项目由"     # 只在样例正文里，规则表里没有 —— 拿它验"报告不泄正文"

ok, bad, enc_seen = [], [], set()


def check(name, cond, detail=""):
    (ok if cond else bad).append("FAIL %s %s" % (name, detail))
    print(("  OK   " if cond else "  FAIL ") + name + ("  " + detail if detail else ""))


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 16), b""):
            h.update(c)
    return h.hexdigest()


def decode_out(b):
    for enc in ("utf-8", "gb18030"):
        try:
            t = b.decode(enc)
            enc_seen.add(enc)
            return t
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def run(args, label):
    p = subprocess.run([EXE] + args, cwd=BASE, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    text = decode_out(p.stdout)
    print("\n--- %s  (rc=%s) ---\n%s" % (label, p.returncode, text.rstrip()))
    return p.returncode, text


def find_window(title_sub):
    """按标题子串找一个可见顶层窗，返回 (hwnd, title, pid)；找不到返回 None。

    只认"标题里带工具名"这一件事：不比 PID —— onefile 的引导进程和真正跑 Tk 的子进程
    不是一个 PID，比 PID 会把窗口判成"不是它开的"。
    """
    user32 = ctypes.windll.user32
    import ctypes.wintypes as wt
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if title_sub in buf.value:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            hits.append((int(hwnd), buf.value, int(pid.value)))
            return False
        return True

    user32.EnumWindows(cb, 0)
    return hits[0] if hits else None


def visible_consoles():
    """屏幕上可见的"控制台窗"，按句柄索引。

    这是 10-19 傍晚补的一条：**双击 exe 多出一块黑窗口**穆总看得见，
    而当时的 40 项里没有任何一项看得见这件事 —— 只测了"界面窗在不在"。
    两种宿主都认：老 conhost 是 `ConsoleWindowClass`，Win11 默认终端是
    `CASCADIA_HOSTING_WINDOW_CLASS`。返回句柄集合，调用方比"启动前后差了多少"，
    这样自检自己所在的那个终端不会被算成新增。
    """
    user32 = ctypes.windll.user32
    import ctypes.wintypes as wt
    out = {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            if buf.value in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
                out[int(hwnd)] = buf.value
        return True

    user32.EnumWindows(cb, 0)
    return out


def pid_alive(pid):
    """进程还在不在（用窗口所属 PID 反查，ShellExecute 起的东西拿不到 Popen 句柄）。"""
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
            return False
        return code.value == 259                      # STILL_ACTIVE
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def gui_launch_check():
    """无参数起界面：这一条**只有真产物能回答**。

    单测绿、命令行绿都不等于 tkinter 被打进去了 —— `build.py` 的 EXCLUDES 里原本就排着
    tkinter（那还是命令行版的写法），排着照样能过全部 36 项命令行检查，
    坏在双击那一刻：ImportError 从（已藏掉的）控制台里冒一下就没影了。

    ⚠️ 起法用的是 `os.startfile`（ShellExecute），**不是 Popen**：只有这条路和真双击
    同构 —— 父进程是 explorer，新控制台从头到尾只属于这个 exe。拿 Popen 起的话
    自检自己那个 python 会跟着挂到同一块控制台上（10-19 实测：`GetConsoleProcessList`
    报两个 PID，一个是子进程一个是父进程），那时"控制台是共用的、不该藏"判得对，
    但测的就不是双击了。收尾按镜像名 taskkill。
    """
    def kill_all():
        subprocess.call(["taskkill", "/IM", core.APP_NAME + ".exe", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    kill_all()
    time.sleep(0.3)
    before = visible_consoles()
    got = None
    try:
        os.startfile(EXE)
        for _ in range(60):                     # onefile 解压 + Tk 建窗，给到 12 秒
            got = find_window(core.TOOL_CN)
            if got:
                break
            time.sleep(0.2)
        check("无参数双击能起窗口（标题含「%s」）" % core.TOOL_CN, bool(got),
              got[1] if got else "没等到窗口")
        check("进程还活着（不是建窗时当场炸）", bool(got) and pid_alive(got[2]),
              "pid=%s" % (got[2] if got else "-"))
        # 界面起来了，那块配套的控制台窗必须已经不在：还看得见就是穆总报的那个黑框
        new = {h: c for h, c in visible_consoles().items() if h not in before}
        check("起界面时没有留下可见的黑窗口（控制台该被自己藏掉）", not new,
              "%d 个：%s" % (len(new), sorted(new.values())))
        if got:
            check("窗口标题就是工具名本身", got[1].strip() == core.TOOL_CN, got[1])
            user32 = ctypes.windll.user32
            user32.PostMessageW(got[0], 0x0010, 0, 0)   # WM_CLOSE：让程序自己收尾
            time.sleep(0.6)
    finally:
        kill_all()
    # 收干净：自检脚本不该在穆总屏幕上留窗口（这条本身就是规矩）
    check("收尾后没有残留窗口", find_window(core.TOOL_CN) is None)


def group_text(path):
    """产物正文，按内核的"连续段"拼（段间插 |）。

    必须用它、不能用朴素拼接：朴素拼接会跨过 <w:tab/> 造出"某某银行"这种假残留，
    那恰恰是内核刻意不干的事 —— 拿它当断言，测的是脚手架自己的错。
    """
    with zipfile.ZipFile(path) as z:
        return F.group_join(z.read("word/document.xml").decode("utf-8"))


def make_samples():
    shutil.rmtree(BASE, ignore_errors=True)
    os.makedirs(os.path.join(SRC, "科室二"))
    shutil.copy2(EXE_BUILT, EXE)
    check("exe 复制进带中文的临时目录", os.path.isfile(EXE),
          "%.1f MB" % (os.path.getsize(EXE) / 1048576.0))
    F.make_docx(os.path.join(SRC, "一季度报告.docx"))
    F.make_docx(os.path.join(SRC, "科室二", "二季度报告.docx"))
    with open(os.path.join(SRC, "老文件.doc"), "wb") as f:      # OLE 头，必须列成不支持
        f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    with open(os.path.join(SRC, "~$一季度报告.docx"), "wb") as f:  # Word 锁文件，必须跳过
        f.write(b"lock")
    # 首行带 BOM：记事本"另存为 UTF-8"就是这样。按 utf-8 读会变成 "\ufeff某某银行"，
    # 首条规则永远匹配不上且一声不吭 —— 所以命中数就是这条的验尸报告。
    with open(RULES, "w", encoding="utf-8-sig") as f:
        f.write("%s=>%s\n" % (F.TERM, F.NEW))


def main():
    if not os.path.isfile(EXE_BUILT):
        print("SKIP：还没有产物（%s）。先跑 build.py 再来。" % EXE_BUILT)
        return 0
    make_samples()

    print("\n=== 1) 命令行通路：--help 打用法、--version 报版本 ===")
    # 无参数不再是"打用法"了 —— 现在是起界面（smoke_ui.py 那条路）。
    # 这里改成问 --help：CLI 的用法说明必须还能单独拿到，脚本里 --help 给人抄命令是正经用法。
    rc, t = run(["--help"], "--help")
    check("--help 打用法（rc=1）", "main.py" in t and rc == 1)
    rc, t = run(["--version"], "--version")
    check("--version 报 %s" % core.VERSION, core.VERSION in t and rc == 0)

    print("\n=== 2) 空跑（规则自动取 exe 旁边那份 rules.txt）===")
    rc, t = run([SRC, OUT, "--dry-run"], "dry-run")
    check("空跑退出码 0", rc == 0)
    check("空跑说了规则出处", "rules.txt" in t and "没给 --rules" in t)
    check("空跑把 .doc 列成不支持", "不支持 1" in t)
    check("空跑没写任何东西", not os.path.exists(OUT))
    check("空跑明说一个字都没写", "一个文件都没写" in t)
    check("BOM 规则真生效（命中 26 处）", "命中 26 处" in t)

    print("\n=== 3) 真做 + --save-report ===")
    rels = ("一季度报告.docx", os.path.join("科室二", "二季度报告.docx"))
    before = {p: sha(os.path.join(SRC, p)) for p in rels}
    rc, t = run([SRC, OUT, "--save-report"], "real run")
    check("真做退出码 0", rc == 0)
    check("产物落在镜像目录里", all(os.path.isfile(os.path.join(OUT, p)) for p in rels))
    check("原件字节级没动", {p: sha(os.path.join(SRC, p)) for p in rels} == before)
    check("锁文件没被搬过去", not os.path.exists(os.path.join(OUT, "~$一季度报告.docx")))
    check("老 .doc 没被伪造产物", not os.path.exists(os.path.join(OUT, "老文件.doc")))
    mani = [x for x in os.listdir(OUT) if x.startswith("docreplace_manifest")]
    reps = [x for x in os.listdir(OUT) if x.endswith(".md")]
    check("manifest 落盘了", bool(mani), str(mani))
    check("--save-report 落了报告", bool(reps), str(reps))
    with open(os.path.join(OUT, reps[0]), encoding="utf-8") as f:
        check("报告不泄露文档正文", BODY_PHRASE not in f.read())

    print("\n=== 4) 产物是真 Word 文件，且只改了该改的 ===")
    dst = os.path.join(OUT, rels[0])
    with zipfile.ZipFile(dst) as z:
        check("产物能被 zip 读、word/document.xml 在", "word/document.xml" in z.namelist())
    v = core.verify(os.path.join(SRC, rels[0]), dst)
    check("独立复核：部件清单没变", not v["name_mismatch"], str(v["name_mismatch"]))
    check("独立复核：骨架全过", v["skeleton_ok"])
    check("独立复核：确有部件被改动", bool(v["diff_parts"]))
    b_g, a_g = group_text(os.path.join(SRC, rels[0])), group_text(dst)
    check("改前正文里确实有旧词（对照组）", F.TERM in b_g)
    check("改后连续段里 0 处旧词", F.TERM not in a_g)
    check("改后新词次数 = document.xml 命中数 %d" % F.DOC_HITS,
          a_g.count(F.NEW) == F.DOC_HITS, "实际 %d" % a_g.count(F.NEW))
    check("正文其它句子一个字没吞",
          all(s in a_g for s in (BODY_PHRASE, "编号", "表内：", "A&B <核心>")))
    check("正文长度只按替换差值变化",
          len(a_g) - len(b_g) == F.DOC_HITS * (len(F.NEW) - len(F.TERM)),
          "%d→%d" % (len(b_g), len(a_g)))

    print("\n=== 5) 撤销这一次 ===")
    rc, t = run(["--undo", os.path.join(OUT, mani[0])], "undo")
    check("撤销退出码 0", rc == 0)
    check("产物删掉了", not os.path.exists(dst))
    check("撤销后原件仍然完好", {p: sha(os.path.join(SRC, p)) for p in rels} == before)
    check("源目录一个字没删", os.path.isfile(os.path.join(SRC, rels[0])))

    print("\n=== 6) 目录关系防线 ===")
    rc, t = run([SRC, SRC, "--rule", "a=>b"], "same dir")
    check("源=输出被拒（rc=1）", rc == 1 and "不能" in t)
    rc, t = run([SRC, os.path.join(SRC, "子目录"), "--rule", "a=>b"], "inside")
    check("输出在源里面被拒（rc=1）", rc == 1)

    print("\n=== 7) 规则冲突走退出码 2，且一行 GBK 能打出来 ===")
    rc, t = run([SRC, os.path.join(BASE, "改好2"),
                 "--rule", "%s=>%s" % (F.TERM, F.NEW), "--rule", "银行=>行方"], "conflict")
    check("冲突退出码 2", rc == 2, "rc=%d" % rc)
    check("冲突处一个字没落笔", "一个字都没改" in t)
    check("警示行用的是「注意：」", "注意：" in t)
    # 这条是抓 GBK 控制台的：写不进去的符号在 stderr 上会被转成**字面量** \u26a0\ufe0f，
    # 在黑窗口里就是一串反斜杠。屏幕输出里出现 "\u" 就说明符号选错了。
    check("屏幕输出里没有反斜杠转义字面量", "\\u" not in t)

    print("\n=== 8) 双击起界面（tkinter 到底在不在产物里） ===")
    gui_launch_check()

    print("\n结论：%d 项通过，%d 项失败" % (len(ok), len(bad)))
    print("exe 自己往管道里写的编码（不加任何 env 覆写）：%s"
          % " / ".join(sorted(enc_seen)))
    for b in bad:
        print("  " + b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
