# -*- coding: utf-8 -*-
"""一条命令跑完整个仓库的测试门禁。

为什么要有这个文件：这个项目最值钱的不是三个 exe，是已经建好的测试矩阵
（核心单测 + 界面冒烟 + 独立读端验收 + 首页一致性）。但"写完跑过一次"和
"每次改动必跑"是两回事 —— 没有一条命令，就会有人（包括两周后的我）跳过。

用法（在仓库任意位置）：
    python tests/run_checks.py              # 用当前解释器跑全部
    python tests/run_checks.py --both      # 再额外用系统 3.12 跑一遍
    python tests/run_checks.py img2pdf     # 只跑某个工具 + 首页体检

两个刻意为之的设计：
1. 每个测试套件用**子进程**跑，并且把该工具的 src 目录塞进 PYTHONPATH。
   不在本进程里 import 是因为三个工具都有同名模块（core / ui / win32ext），
   同进程 import 会互相污染，先跑的那个把模块名占了，后跑的测的是别人的代码。
2. 界面冒烟（smoke_ui.py / ui_check.py）**不在这里跑**。它们要真开窗口、要抢前台，
   在 CI 或别人机器上未必可用；单测必须是"任何环境都能跑、跑完不弹窗"的。
   冒烟另有人工/脚本流程，见各工具 tests/ 目录。
"""
import os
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
SECOND_PY = r"C:/Users/Mu/AppData/Local/Programs/Python/Python312/python.exe"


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
    if p.returncode != 0:
        # 失败时把尾部贴出来，别让人再去翻
        print(text[-4000:])
    return int(ran) if ran.isdigit() else 0, status, p.returncode


def main():
    args = [a for a in sys.argv[1:]]
    both = "--both" in args
    only = next((a for a in args if not a.startswith("-")), None)
    interpreters = [sys.executable]
    if both:
        if os.path.isfile(SECOND_PY) and SECOND_PY != sys.executable:
            interpreters.append(SECOND_PY)
        else:
            print("提示：没找到第二个解释器，--both 退化成单解释器")

    bad = 0
    for py in interpreters:
        ver = subprocess.run([py, "-V"], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT).stdout.decode(
                             "utf-8", "replace").strip()
        print("\n===== %s =====" % ver)
        total = 0
        for name, src_rel, tests_rel in suites(only):
            n, status, rc = run_one(py, src_rel, tests_rel)
            total += n
            if rc:
                bad += 1
            print("  %-16s %4s 项  %s" % (name, n, status))
        print("  合计 %d 项" % total)

    if bad:
        print("\n门禁未通过：%d 个套件红。别提交，先修。" % bad)
        return 1
    print("\n门禁通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
