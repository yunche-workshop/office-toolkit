# GitHub 下载加速器 · GithubDownloader

**绿色单文件 exe，双击就用，不用安装、不用装 Python、不用装浏览器。**

粘贴一个 GitHub 下载直链，工具自己挑最快的通道，多线程分段把文件拉下来。给打不开 GitHub、或者 Release 下载只有几十 KB/s 的人用。

---

## 为什么是这个设计

给「访问不了 GitHub」的用户做下载器，最容易踩的坑是**工具自己也依赖 GitHub**：调 `api.github.com` 拉 Release 列表、让用户勾选附件——但官方 API 在这类网络里同样不可达，界面一打开就报错。

所以这一版删掉了整套「仓库 → Release 列表 → 勾选」的旧架构，只保留一个动作：

```
粘贴下载直链  →  并发探测通道  →  选最快可用者  →  Range 分段并发  →  合并 + 校验  →  落盘
```

全程**不访问任何 GitHub 官方域名**（回源由镜像服务器完成），纯 Python 标准库实现，不依赖 curl、aria2 或任何第三方库。

## 三条核心机制

| 机制 | 说明 |
|---|---|
| **通道竞速** | 同时对「直连」和 7 个公共镜像发起 1 KB 探测请求，谁先可用就用谁。直连能通就不引入第三方中转；直连不通自动切镜像。第一轮全挂且系统配了代理时，自动再跑一轮「经系统代理」的探测（代理同时读取环境变量和 Windows 注册表）。探测超时 15 秒，冷门资源首次回源也来得及。 |
| **分段并发** | 服务器支持 `Range` 且文件 ≥ 512 KB 时自动分段（默认 8 段，上限 16），每段独立请求、独立重试、独立换镜像。单段失败不影响其他段。实测 957 KB 文件的 3 段并发结果与单连接**逐字节一致**。 |
| **断点续传** | 每段写一个独立分片，中断后重跑自动从已有字节继续，不从零开始。全部完成才合并并原子替换，中途断电不会留下半个成品文件。 |

### 关于校验（重要）

镜像中转意味着字节流经过第三方服务器，因此**校验是硬要求，不是可选项**：

- Release 附件会尝试自动读取同目录下的 `SHA256SUMS.txt` 并匹配文件名；
- 也可以手动填入发布者给出的 SHA256，填了就**强制校验**，不一致直接删除文件并报错；
- 两者都没有时，工具明确标注「⚠ 未校验」并给出实际 SHA256，**不会假装文件是安全的**，请自行与发布页核对。

### 失败时怎么判断（v2.1 起）

竞速失败不再笼统报「所有通道都不可用」，而是把每条通道的响应按**能不能靠换通道解决**分类：

| 分类 | 含义 | 该怎么办 |
|---|---|---|
| **源文件状态**（HTTP 404 / 410 / 451） | 文件不存在、已删除、仓库改名或 Release 私有 | 核对链接、版本 tag、文件名。**换镜像和改代理都没用**，需要正确的直链 |
| **镜像拒绝 / 限流**（401 / 403 / 429） | 该镜像拒绝服务或触发限流 | 换一个镜像，或稍后重试 |
| **网络 / 证书 / 超时** | DNS 失败、TLS 握手失败、读超时 | 勾选「跟随系统代理」、换镜像、稍后重试 |

只要有两个以上通道明确返回 404，工具会跳过无意义的代理重试，直接给出核对清单。

## 用法

### 图形界面（推荐）

双击 `GithubDownloader.exe`：

1. 填下载地址，三种方式任选：点「粘贴」/ **复制 GitHub 链接后自动填入** / **把网页上的链接直接拖进窗口**；
2. 选保存目录（默认系统「下载」文件夹，**记住上次的选择**，下次启动直接用）；
3. 点「开始下载」。日志区会实时显示竞速结果、选中通道、分段数、进度、速度和最终摘要；
4. 「高级选项」可指定镜像、并发段数、SHA256、跟随系统代理、跳过证书校验、关闭续传；
5. 下载完成会弹一个摘要面板：大小、段数、耗时、实际走的通道、SHA256、落盘路径，
   以及校验结论。面板上可以直接 **打开文件**（默认程序）或 **打开所在文件夹**（自动选中该文件）；
   关掉面板后，工具栏的「打开文件」按钮也一直可用。

支持粘贴别人分享的**镜像链接**（如 `https://ghfast.top/https://github.com/...`），工具会自动剥掉前缀还原成原始地址。

### 命令行

带参数运行即进入 CLI，适合脚本和计划任务：

```bat
GithubDownloader.exe https://github.com/a/b/releases/download/v1/app.exe

GithubDownloader.exe <链接> -o D:\Downloads -j 8 --sha256 <摘要>

GithubDownloader.exe <链接> -m ghfast.top --system-proxy

GithubDownloader.exe --version
```

| 参数 | 说明 |
|---|---|
| `-o, --output` | 保存目录，默认当前目录 |
| `-j, --threads` | 并发段数 1–16，默认 8 |
| `-m, --mirror` | `auto`（默认竞速）/ `direct` / 具体镜像名 |
| `--sha256` | 期望摘要，填了强制校验 |
| `--system-proxy` | 跟随系统代理（默认绕开环境变量代理直连镜像） |
| `--no-resume` | 忽略已有分片重新下载 |
| `--insecure` | 跳过 TLS 校验，仅内网排障用 |

退出码：`0` 成功，`1` 参数/链接/下载/校验失败，`2` 缺少地址，`3` 未预期错误，`130` 用户取消。

## 支持哪些链接

| 类型 | 示例 |
|---|---|
| Release 附件 | `https://github.com/owner/repo/releases/download/v1.0/app.exe` |
| 源码归档 | `https://github.com/owner/repo/archive/refs/heads/main.zip` |
| codeload | `https://codeload.github.com/owner/repo/zip/refs/heads/main` |
| raw 文件 | `https://raw.githubusercontent.com/owner/repo/main/file.bin` |
| gist / 图片 | `gist.githubusercontent.com` / `user-images.githubusercontent.com` |
| 官方直链域名 | `objects.githubusercontent.com` / `release-assets.githubusercontent.com` |
| 镜像链接 | 自动剥离前缀还原 |

也可以省略协议头直接写 `github.com/owner/repo/releases/download/v1.0/app.exe`。

## 隐私与安全

- **不上传任何数据**：工具只发起 GET，没有遥测、埋点、账号、云端接口；文件从镜像下到本机，不经过我们。
- **Token 不需要**：不调 GitHub API，因此无需个人访问令牌，也不读写任何凭证。
- **第三方中转须知**：使用镜像时，下载请求与文件内容会经过该镜像服务。请只下载公开文件，敏感内容建议自行核对 SHA256 或使用可信网络。
- **不覆盖已有文件**：同名文件自动存为 `file-1.exe`。
- **失败不留垃圾**：校验失败删除成品、保留分片；成功后清理分片目录。

## 不做什么

- 不浏览仓库、不列 Release、不 `git clone`；
- 不绕过登录/付费墙，不处理私有仓库；
- 不修改 hosts、不改系统代理、不改 git 配置（需要修复整体 GitHub 访问请用 `github-accelerator` 技能）；
- 不默认忽略 TLS 证书错误。

## 开发

```
src/
  app.py        入口：GUI / CLI 分发
  core.py       下载引擎（URL 归一化、竞速、分段、续传、校验）
  ui.py         tkinter 深色界面（worker 只 put 队列，控件只在主线程更新）
  dnd.py        拖放支持（ctypes 子类化窗口过程处理 WM_DROPFILES）
  settings.py   配置记忆（保存目录、开关状态，落在 %APPDATA%）
  icon.py       纯标准库生成 PNG/ICO，无美术素材依赖
  brand.py      署名
  version.py    版本号唯一来源
build.py        PyInstaller 打包（--onefile --windowed --noupx）
tests/          离线单测 + 本地 Range 服务集成测试
```

```bash
# 测试（68 项，含真实联网 smoke，约 20 秒）
python tests/test_core.py
python tests/test_integration.py
python tests/test_diagnose.py
python tests/test_input.py

# 打包（Windows + Python 3.12 + PyInstaller 6.x）
python build.py
```

集成测试会起一个本地支持 `Range` 的 HTTP 服务，把下载通道劫持到 `127.0.0.1`，在**完全离线、可重复**的条件下验证分段拼接、断点续传、校验失败删除文件、取消等行为。

镜像清单和「绕开沙箱代理实测」的做法参考自 `github-accelerator` 技能（MIT）。镜像可用性是动态的，以工具运行时本机竞速结果为准，不做任何预设。

## 许可

MIT · 允澈工坊（[yunche-workshop](https://github.com/yunche-workshop)）
