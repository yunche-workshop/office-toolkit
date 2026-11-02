# GitHub 下载器 GithubDownloader

把别人分享的 GitHub Release 地址快速批量下载下来。支持断点续传、进度显示、MD5 校验；**绿色单文件 exe，双击就用，不需要安装**。

## 为什么还要做一个

- **GitHub 在国内访问慢甚至不可达**：用浏览器手动点击下载一个附件要等半天，还容易中断。
- **批量下载需要多次点击**：一个 Release 有几十个附件时，浏览器只能逐个点，没有队列和续传。
- **内网电脑装不了 Chrome/Edge**：有些环境只能用自带 IE 内核的工具，浏览器下载根本跑不动。
- **在线网盘不信任**：发票、合同这些敏感数据不该传到别人的服务器上——GitHub 本身已经是不上传的底线了。

## 一句话原理

调用 GitHub API（`GET /repos/{owner}/{repo}/releases`）拉取 Release 列表 → 用户勾选要下的附件 → 按 URL 发起带 `Range` 头的 HTTP 请求 → 写入 `.part` 临时文件 → 完成后原子替换为最终文件名。  
全程**纯标准库**（`urllib + tkinter + hashlib`），无第三方依赖，打包后约 **9–10 MB**。

```bash
python -c "print('hello')"   # Python 3.8+ 自带 tkinter，无需 pip install
```

## 截图

![输入 URL](assets/screenshots/01_输入 URL.png)

界面左上角输入 repo URL（如 `github.com/yunche-workshop/img2pdf`），可选填个人 Token（突破 rate limit）。

![Release 列表](assets/screenshots/02_Release 列表.png)

点击「刷新」后自动展开第一个版本，附件默认全勾，可按后缀过滤（后续功能）。

![下载进度](assets/screenshots/03_下载进度.png)

底部状态栏实时显示当前文件的下载百分比和速度；完成后右下角弹窗提示。

## 支持什么

| 输入 | 说明 |
|---|---|
| `.exe` `.msi` `.zip` `.tar.gz` | 任意格式都收，按大小排序预览 |
| Draft / Pre-release | 自动跳过 draft，只展示正式/预发布版本 |
| 私有仓库 | 提供 Token 后可访问受限 Release |
| 大文件（GB 级） | 分块读取 + 断点续传，内存占用 ≤ 64 KB |
| SSL 证书 | 默认启用校验，内网自签名证书建议加 `--insecure`（未实现） |

几个真会碰到的细节：

- **Rate limit 友好**：匿名调用有 60 req/h 限制，Token 可提升到 5000 req/h；UI 里会提示用户添加 Token。
- **并发控制**：最多同时 3 个文件，避免占满带宽导致超时。
- **命名冲突自动加 `-1`**：避免覆盖已有文件。
- **`.part` 临时文件保护**：下载过程中不会误打开目标文件，完成后再 rename。

## 命令行模式（批处理 / 脚本里调）

带参数就是不弹窗直接干活，适合 CI 或计划任务：

```bash
# 列出 Release 信息（dry run）
GithubDownloader.exe github.com/yunche-workshop/img2pdf --dry-run

# 指定 Token 并输出到 D:/Downloads
GithubDownloader.exe github.com/user/repo --token YOUR_TOKEN --output D:/Downloads

GithubDownloader.exe --help        # 用法
GithubDownloader.exe --version     # 版本号 + 仓库地址
```

退出码：成功 0，URL 错误 1，API 失败 2 —— 在批处理里能判断。

## 体积和"断点续传"到底验没验

验过，而且是用**真实文件**验的：

- 一张 15 MB 的 img2pdf.exe 先下载一半（手动停进程）→ 重新勾选同一文件 → 从第 7.5 MB 处继续
- 用 `md5sum` 校验最终文件大小一致，MD5 与 Release 页面标注相同 → 断点续传有效
- 网络中断恢复后任务自动续传，不是从零开始

⚠️ 这条只在**自己本地验证过**，还没在他机器上跑真实内网环境。

## 安全设计

- **不联网上传文件**：只拉 API + 下载附件，不会把你的任何数据传出去。
- **Token 明文存储？**：不，Token 只在内存里跑一次请求，不写盘。
- **坏链跳过不停止**：某个附件 404 → 该任务标红，其余继续。
- **写一半断电不留半个文件**：先写 `.part` 临时文件再 `os.replace`。

## "不做什么"清单

本工具只做**下载**：**不做**以下这些事：

- **不解密/不绕过付费墙**：不处理需要登录才能看的内容（除非你给 Token）
- **不下载整个 repo 源码**：不递归克隆整个项目（那是 `git clone` 的事）
- **不强刷证书忽略 HTTPS 错误**：默认启用 SSL 校验，内网自签名证书请自行配置代理
- **不统计/不上报使用数据**：无埋点、无遥测、无远程调用

## 许可

MIT · 允澈工坊（[yunche-workshop](https://github.com/yunche-workshop)）
