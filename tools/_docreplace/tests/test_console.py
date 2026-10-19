# -*- coding: utf-8 -*-
"""test_console.py —— "双击 exe 别跟着甩出一块黑窗口"这件事的地板。

10-19 穆总实机截图报「双击运行exe为什么会同时出现一个cmd的黑框」。现场量下来
坑有两只，两只都在这个文件里钉成断言：

① **归属判据用错了量**：原先用"控制台上挂了几个进程"当保险，而这台 Win11 上
   连一个干净的子进程都报 2 个 PID（自己 + 父进程），onefile 产物更是引导进程 +
   子进程同挂一块控制台 —— 那条保险恒为真，于是**从来没藏上过**。
② **动手的对象不是那块可见窗**：`GetConsoleWindow()` 在 Win11 默认终端下给的是
   `PseudoConsoleWindow`，它是可见那块 `CASCADIA_HOSTING_WINDOW_CLASS` 窗的**子窗**；
   对子窗 `ShowWindow(SW_HIDE)` **返回 True、屏幕上纹丝不动**（探针实测），
   看着像"藏成功了"。

①②的"真产物"那一半由 `tests/smoke_exe.py` 盯（要 exe），这里只钉源码层面
在任何机器都成立的那部分：没打包绝不藏、藏的目标必须是控制台宿主类的窗。

跑法：`python -X utf8 tests/run_checks.py _docreplace`
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import win32ext    # noqa: E402


class TestNeverHideFromSource(unittest.TestCase):
    """源码方式跑（`python src/main.py`）时那块控制台就是穆总自己的终端，碰不得。"""

    def test_没打包时hide_console一定说不(self):
        self.assertFalse(getattr(sys, "frozen", False),
                         "这条测的是源码路径，打包环境里跑没意义")
        self.assertIs(win32ext.hide_console(), False)

    def test_归属判据看的是镜像不是个数(self):
        """个数这条被判据本身否掉：一个进程都不挂时也不能说"是我们的"。"""
        real = win32ext.console_pids
        try:
            win32ext.console_pids = lambda: []
            self.assertIs(win32ext.console_is_ours(), False)
        finally:
            win32ext.console_pids = real

    def test_控制台上有别人就不算我们的(self):
        """cmd / powershell 里起产物时，多出来的那个 PID 是 shell 自己。"""
        real_pids = win32ext.console_pids
        real_img = win32ext.process_image
        try:
            win32ext.console_pids = lambda: [123, 456]
            win32ext.process_image = lambda pid: (
                (sys.executable or "").lower() if pid == 123 else r"c:\windows\system32\cmd.exe")
            self.assertIs(win32ext.console_is_ours(), False)
        finally:
            win32ext.console_pids = real_pids
            win32ext.process_image = real_img

    def test_双击那种同镜像的两条PID算我们的(self):
        """onefile 引导进程 + 子进程同挂一块控制台，镜像是同一个 exe —— 该藏。"""
        real_pids = win32ext.console_pids
        real_img = win32ext.process_image
        mine = (sys.executable or "").lower()
        try:
            win32ext.console_pids = lambda: [123, 456]
            win32ext.process_image = lambda pid: mine
            self.assertIs(win32ext.console_is_ours(), True)
        finally:
            win32ext.console_pids = real_pids
            win32ext.process_image = real_img


class TestConsoleWindow(unittest.TestCase):
    """要藏的那块窗必须自己找对：控制台句柄 ≠ 屏幕上看得见的窗。"""

    def test_报出来的窗一定是控制台宿主类(self):
        hwnd = win32ext.console_window()
        if not hwnd:
            return              # 这台机器上认不出顶层宿主窗 —— 那就是"不碰"，正解
        self.assertIn(win32ext._class_of(hwnd), win32ext.CONSOLE_HOST_CLASSES)

    def test_pseudoconsole不能当成动手的对象(self):
        """Win11 默认终端下 GetConsoleWindow() 给的是子窗，藏它等于没藏。

        这条只在**真挂着控制台**的机器上说话，所以没控制台时明确 skip，
        不拿"没测到"冒充"测过了"。
        """
        hwnd = win32ext.console_hwnd()
        if not hwnd:
            self.skipTest("这个进程没挂控制台（比如跑在无控制台的宿主里），现场测不了")
        cls = win32ext._class_of(hwnd)
        if cls in win32ext.CONSOLE_HOST_CLASSES:
            return              # 老 conhost：控制台句柄本身就是顶层窗，对
        self.assertEqual(cls, "PseudoConsoleWindow",
                         "控制台句柄是个没认出来的类：%s" % cls)
        top = win32ext.console_window()
        if top:
            self.assertNotEqual(top, hwnd,
                                "顺着 GA_ROOTOWNER 找到的顶层窗不该还是那个子窗")

    def test_藏不掉时给出的是假不是None(self):
        """调用方要能拿返回值说"到底藏没藏上"，界面里那句提示全靠它。"""
        self.assertIsInstance(win32ext.hide_console(), bool)


if __name__ == "__main__":
    unittest.main()
