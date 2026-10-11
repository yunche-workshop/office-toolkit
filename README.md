# office-toolkit · 允澈工坊

给 Windows 办公场景做的**零依赖小工具合集**。每个工具都是单个 exe，双击就能用，不联网、不上传、不留后台全家桶。

全部开源免费（MIT）。

| 喝水提醒 · 到点弹一杯 | 批量重命名 · 改前先预览 | 图片转 PDF · 一堆图拼成一份 |
|---|---|---|
| <img src="tools/water-reminder/assets/screenshots/01_提醒弹窗.png" alt="喝水提醒弹窗" width="320"> | <img src="tools/batch-renamer/assets/screenshots/03_规则与预览.png" alt="批量重命名的规则与预览界面" width="320"> | <img src="tools/img2pdf/assets/screenshots/02_载入图片.png" alt="图片转 PDF 载入图片界面" width="320"> |

---

## 工具清单

| 工具 | 干什么 | 体积 | 状态 |
|---|---|---|---|
| [喝水提醒](tools/water-reminder/) | 只在工作时段提醒你喝水，进时段先弹一杯、午休自动跳过，玻璃质感弹窗，缩在托盘里 | 8.0 MB | ✅ v0.9.1 可下载 |
| [批量重命名](tools/batch-renamer/) | 八条规则链批量改名，执行前预览、撞名标红，**改错了一键撤销** | 7.6 MB | ✅ v0.1.0 可下载 |
| [图片转 PDF](tools/img2pdf/) | 一堆 JPG/PNG 拼成一个 PDF，**JPEG 原样封装不重编码**，页序、纸张、边距可调 | 7.6 MB | ✅ v0.1.0 可下载 |

后面还会加图片压缩、Excel 批量合并之类——都是自己每周真在用的活儿。

---

## 这些工具的共同脾气

三个工具用同一张卡衡量，**每一项都是硬的**，不是宣传语：

| 项目 | 结论 |
|---|---|
| 断网能跑吗 | 能。代码里没有一行网络请求，全部处理都在本机完成 |
| 要不要安装 | 绿色单文件，解压双击即用；不用管理员权限，不写系统目录，不装运行库 |
| 有没有会员限制 | 无。全部功能免费且完整 |
| 许可协议 | MIT，随便改，可商用 |
| 有没有捆绑 | 无。不装全家桶、不弹广告、不留后台服务 |
| 第三方依赖 | 零。只用 Python 标准库 + Windows 自带能力，exe 里不打包任何第三方库 |
| 内存占用 | 托盘常驻 20 MB 上下，空闲时 CPU 接近 0 |
| 能改吗 | 能。源码都在仓库里，配置是明文 JSON，界面文案随便换 |

---

## 下载

每个工具单独发版、单独一条 Release，各下各的，互不影响：

| 工具 | 版本 | 下载 |
|---|---|---|
| [喝水提醒](tools/water-reminder/) | v0.9.1 | [WaterReminder.exe](https://github.com/yunche-workshop/office-toolkit/releases/tag/water-reminder-v0.9.1) |
| [批量重命名](tools/batch-renamer/) | v0.1.0 | [BatchRenamer.exe](https://github.com/yunche-workshop/office-toolkit/releases/tag/batch-renamer-v0.1.0) |
| [图片转 PDF](tools/img2pdf/) | v0.1.0 | [Img2Pdf.exe](https://github.com/yunche-workshop/office-toolkit/releases/tag/img2pdf-v0.1.0) |

都是绿色单文件，双击就用，不用装 Python，也不用装任何运行库。
全部 exe 也可以在 [Releases](https://github.com/yunche-workshop/office-toolkit/releases) 页面一起翻。

验签提示：杀毒软件对 PyInstaller 打的单文件 exe 有误报概率，源码全开放，
不放心就自己 `python build.py` 打一份。

---

## 目录结构

```
office-toolkit/
├─ README.md              这个首页
├─ LICENSE                MIT
├─ tests/
│  ├─ run_checks.py       一条命令跑完全部测试：python tests/run_checks.py
│  ├─ test_homepage.py    首页体检：清单、版本号、下载链接、截图一一对得上仓库
│  └─ _mut_homepage.py    故意把首页改坏四处，验证上面的体检真抓得到（4/4 抓到）
├─ docs/
│  ├─ REPO-PLAN.md        仓库规划、发布流程、注意事项
│  └─ covers/             公众号文章封面图
└─ tools/
   ├─ water-reminder/     喝水提醒
   │  ├─ README.md        工具说明
   │  ├─ CHANGELOG.md     改动记录（版本号来源是 src/core.py 的 VERSION）
   │  ├─ src/             源码（纯标准库；brand.py 是署名和关于窗的文案来源）
   │  ├─ tests/           单测 + 真机自检
   │  ├─ assets/          图标 + 界面截图（README 里那些图就在这儿）
   │  └─ build.py         打包脚本
   ├─ batch-renamer/      批量重命名
   └─ img2pdf/            图片转 PDF
```

每个工具自成一个目录，互不依赖，单独下载也能跑。目录内部结构都一样：
`README.md`（工具说明）+ `CHANGELOG.md`（改动记录）+ `src/`（纯标准库源码）+
`tests/`（单测和自检）+ `assets/`（图标和界面截图）+ `build.py`（打包脚本）。

不信我们打包的那个 exe？自己复现一遍：装 Python 3.8+，`pip install pyinstaller`，
进工具目录跑 `python build.py`，产物在你眼前生成。说清楚边界 ——
**PyInstaller 是构建期工具，只有它一个**；工具**运行时**是零第三方依赖，
`src/` 里 import 的全是 Python 自带的标准库，装完的 exe 也不再需要 Python 或任何联网。
跑测试是一条命令：`python tests/run_checks.py`（239 项，跑完不弹窗）。
加 `--both` 会让机器上装过的每个 Python 各跑一遍 —— 这套矩阵我们在 3.8.10 和
3.12 上都验过。有一个坑提前说：Windows 上有些精简安装的 Python **没有 tkinter**，
`import tkinter` 直接失败，那两套依赖它的测试会在导入阶段就挂掉；
这种情况门禁不会报"绿"，会单独列出"哪几个文件没跑成"并用退出码 2 提醒你别当通过。
界面冒烟那些要真开窗口、要抢前台的自检**故意没放进这条命令** —— 门禁必须是谁都能跑、
跑完不弹窗的。

---

## 关于

一个人做着玩，顺手解决自己遇到的问题。有 bug 或想要的功能，直接开 issue。

每个工具界面底部都有一行「制作 by 允澈工坊」，点它是关于窗：版本号、协议、仓库地址、
以及"这个程序到底联不联网"都写在那里，不用回来翻 README。

MIT 协议，随便改，改残了不负责。
