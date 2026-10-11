# -*- coding: utf-8 -*-
"""一条命令跑完整个仓库的测试门禁。

为什么要有这个文件：这个项目最值钱的不是三个 exe，是已经建好的测试矩阵
（核心单测 + 界面冒烟 + 独立读端验收 + 首页一致性）。但"写完跑过一次"和
"每次改动必跑"是两回事 —— 没有一条命令，就会有人（包括两周后的我）跳过。

用法（在仓库根目录）：
    python tests/run_checks.py                 # 用当前解释器跑全部
    python tests/run_checks.py --both          # 再把机器上其它 Python 各跑一遍
    python tests/run_checks.py --py=<解释器>    # 指定解释器，可重复；重复即多版本矩阵
    python tests/run_checks.py img2pdf         # 只跑某个工具 + 首页体检
    set RUN_CHECKS_PYTHONS=a;b                 # 用环境变量固定解释器列表（优先级最高）

三个刻意为之的设计：

1. 每个测试套件用**子进程**跑，并且把该工具的 src 目录塞进 PYTHONPATH。
   不在本进程里 import 是因为三个工具都有同名模块（core / ui / win32ext），
   同进程 import 会互相污染，先跑的那个把模块名占了，后跑的测的是别人的代码。

2. 界面冒烟（smoke_ui.py / ui_check.py）**不在这里跑**。它们要真开窗口、要抢前台，
   在 CI 或别人机器上未必可用；单测必须是"任何环境都能跑、跑完不弹窗"的。
   冒烟另有人工/脚本流程，见各工具 tests/ 目录。

3. **"跑不动"和"跑挂了"是两件事，必须分开报**。
   Windows 上有些 Python 是精简安装（没有 tcl 目录），`import tkinter` 直接失败，
   于是依赖 tkinter 的那些测试文件在**导入阶段**就挂掉，剩下的照常跑。
   这是环境问题不是代码坏了，算"红"会让人误以为改坏了代码；
   但算"绿"就是假通过 —— 没执行的那些用例不能替我们背书。
   所以这里给第三种状态：缺依赖 → 报明"这套里有几个测试文件没跑成"，
   并用**退出码 2**（区别于 0 通过 / 1 红）让上层脚本能拦住它。
   只有这个已知清单里的模块（见 OPTIONAL_MODULES）才允许降级成"缺依赖"，
   其它 import 失败一律算红 —— 否则真实缺陷会被环境借口吞掉。
"""
import os
import re
import subprocess
import sys

# cmd.exe 的默认代码页不是 UTF-8，门禁输出中文会变成一堆方块 —— 而门禁
# 最重要的用途恰恰是失败时把尾部贴出来给人看。这里强制本进程按 UTF-8 输出，
# 被子进程接管或旧版本没有 reconfigure 时静默跳过。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPTIONAL_MODULES = {"tkinter"}


def version_of(py):
    p = subprocess.run([py, "-c", "import sys;print(sys.version.split()[0])"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       timeout=60)
    if p.returncode:
        return "未知版本"
    return p.stdout.decode("utf-8", "replace").strip() or "未知版本"


def from_py_launcher(exclude):
    """Windows 的 py 启动器能列出机器上装过的 Python；没有就返回空。

    不在代码里写死某个人的安装路径：这仓库是公开的，别人机器上的路径不一样。
    """
    found = []
    try:
        p = subprocess.run(["py", "-0p"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return found
    if p.returncode:
        return found
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if not parts or not parts[-1].lower().endswith((".exe", ".wexe")):
            continue
        cand = parts[-1]
        if os.path.normcase(os.path.abspath(cand)) in exclude:
            continue
        if os.path.isfile(cand):
            found.append(cand)
    return found


def interpreters(argv):
    """--py= 显式指定 > 环境变量 > 当前解释器（--both 时再补上机器上其它版本）"""
    picked = [a.split("=", 1)[1] for a in argv if a.startswith("--py=")]
    env_list = os.environ.get("RUN_CHECKS_PYTHONS", "").strip()
    if picked:
        return picked
    if env_list:
        return [p for p in re.split(r"[;:]", env_list) if p.strip()]
    cur = os.path.normcase(os.path.abspath(sys.executable))
    out = [sys.executable]
    if "--both" in argv:
        extra = from_py_launcher({cur})
        if not extra:
            print("提示：没在机器上找到其它 Python（py -0p 不可用），"
                  "--both 退化成单解释器；要跑多版本矩阵用 --py=<路径>")
        out.extend(extra)
    return out


def suites(only=None):
    """返回 (套件名, 工作目录的相对 src, 测试目录) 列表。首页体检永远在。"""
    out = []
    tools_dir = os.path.join(ROOT, "tools")
    for name in sorted(os.listdir(tools_dir)):
        tdir = os.path.join(tools_dir, name)
        if only and name != only:
            continue
        if os.path.isdir(os.path.join(tdir, "tests")) and \
           os.path.isfile(os.path.join(tdir, "src", "core.py")):
            out.append((name, os.path.join("tools", name, "src"),
                        os.path.join("tools", name, "tests")))
    out.append(("首页体检", "", "tests"))
    return out


def available_tools():
    """和 suites() **同一套判据**：有 tests/ 且有 src/core.py。

    两处判据必须一致，否则会出现"名字算合法、但 suites() 里没有这个套件"，
    最后还是拿到一个只有首页体检的假绿。
    """
    d = os.path.join(ROOT, "tools")
    return [n for n in sorted(os.listdir(d))
            if os.path.isdir(os.path.join(d, n, "tests"))
            and os.path.isfile(os.path.join(d, n, "src", "core.py"))]


def run_one(py, src_rel, tests_rel):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if src_rel:
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = os.path.join(ROOT, src_rel) + \
            ((os.pathsep + prev) if prev else "")
    p = subprocess.run(
        [py, "-m", "unittest", "discover", "-s", tests_rel, "-p", "test_*.py",
         "-t", tests_rel],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=900)
    text = p.stdout.decode("utf-8", "replace")
    ran, status = "?", ("绿" if p.returncode == 0 else "红")
    for line in text.splitlines():
        if line.startswith("Ran "):
            ran = line.split()[1]
    missing = None
    lost = 0
    if p.returncode != 0:
        m = re.search(r"No module named '([^']+)'", text)
        if m and m.group(1) in OPTIONAL_MODULES:
            status = "缺依赖"
            missing = m.group(1)
            # 导入阶段就挂掉的测试文件数 = 这次没执行的用例文件
            lost = len(re.findall(r"unittest\.loader\._FailedTest\.", text))
        else:
            # 失败时把尾部贴出来，别让人再去翻
            print(text[-4000:])
    return (int(ran) if ran.isdigit() else 0, status, p.returncode, missing, lost)


def main():
    argv = sys.argv[1:]
    only = next((a for a in argv
                 if not a.startswith("-") and not a.startswith("--py=")), None)
    if only and only not in available_tools():
        # 工具名写错时 suites() 只剩首页体检，于是输出"8 项全绿、门禁通过"，
        # 而我们本来要守的是另外那 231 项 —— 这种"空选择算通过"是最危险的一类：
        # 它不会报错，只会给一个没有内容的绿。宁可退出码 1 也不放行。
        print("没匹配到工具：%r（可选：%s）—— 按未通过处理。"
              % (only, " / ".join(available_tools())))
        return 1
    pys = interpreters(argv)

    bad = 0
    skipped = []      # (套件名, 解释器版本, 缺的模块, 没跑成的文件数)
    for py in pys:
        ver = version_of(py)
        print("\n===== Python %s  (%s) =====" % (ver, py))
        total = 0
        for name, src_rel, tests_rel in suites(only):
            n, status, rc, missing, lost = run_one(py, src_rel, tests_rel)
            total += n
            if rc and status == "红":
                bad += 1
            if status == "缺依赖":
                skipped.append((name, ver, missing, lost))
            print("  %-16s %4s 项  %s%s"
                  % (name, n, status,
                     "（缺 %s，%d 个测试文件在导入阶段就挂了，"
                     "这些用例本次没执行）" % (missing, lost) if missing else ""))
        print("  合计 %d 项" % total)

    if skipped:
        print("\n【覆盖面告警】有 %d 个套件**部分用例一条没跑**（不是代码问题，"
              "但也不能算通过）：" % len(skipped))
        for name, ver, missing, lost in skipped:
            print("  - %s：Python %s 没有 %s，%d 个测试文件没跑成"
                  % (name, ver, missing, lost))
        print("  换装了 %s 的 Python 重跑才算数："
              "\n    python tests/run_checks.py --py=<那个 python.exe>"
              % (skipped[0][2],))

    if bad:
        print("\n门禁未通过：%d 个套件红。别提交，先修。" % bad)
        return 1
    if skipped:
        print("\n门禁**不完整**：跑到的部分全过，但有套件因环境缺模块没跑全，"
              "\n按上面的【覆盖面告警】补齐再提交。（退出码 2 = 环境问题，不是代码红）")
        return 2
    print("\n门禁通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
