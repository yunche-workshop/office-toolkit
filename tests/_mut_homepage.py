# -*- coding: utf-8 -*-
"""故意把首页改坏，看 tests/test_homepage.py 抓不抓得住（跑完必还原）。"""
import io, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(ROOT, "README.md")
PY = sys.executable

MUTS = [
    ("版本号写错", "v0.9.1 可下载", "v0.9.9 可下载"),
    ("下载 tag 对不上", "releases/tag/img2pdf-v0.1.0", "releases/tag/img2pdf-v0.2.0"),
    ("图片路径不存在", "tools/img2pdf/assets/screenshots/02_载入图片.png",
     "tools/img2pdf/assets/screenshots/99_不存在.png"),
    ("清单行没链接", "| [图片转 PDF](tools/img2pdf/) |", "| 图片转 PDF |"),
]

with open(P, "rb") as fh:
    orig = fh.read()          # 按字节存原样，还原时一个字节都不差

caught = 0
try:
    for name, a, b in MUTS:
        a_b, b_b = a.encode("utf-8"), b.encode("utf-8")
        if a_b not in orig:
            print("!! 变异没处下手（原文里找不到锚点）：%s" % name)
            continue
        with open(P, "wb") as fh:
            fh.write(orig.replace(a_b, b_b, 1))
        r = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests",
                            "-p", "test_homepage.py"],
                           cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        red = r.returncode != 0
        caught += bool(red)
        tail = [l for l in r.stdout.decode("utf-8", "replace").splitlines()
                if l.startswith(("AssertionError", "FAIL:"))]
        print("%-14s %s  %s" % (name, "抓到" if red else "漏了 ←← 有问题",
                                (tail[-1] if tail else "")[:78]))
finally:
    with open(P, "wb") as fh:
        fh.write(orig)
    print("\n%d/%d 抓住；README 已还原" % (caught, len(MUTS)))
    sys.exit(0 if caught == len(MUTS) else 1)
