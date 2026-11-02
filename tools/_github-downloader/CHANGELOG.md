# CHANGELOG — GitHub 下载器

All notable changes to this project will be documented in this file.

## [未发布] 0.1.0 (2026-10-20)

### Added
- **核心功能**：从 GitHub Release 列表批量下载附件（支持 `.exe`/`.zip`/`.md` 等任意格式）
- **断点续传**：利用 HTTP `Range` 头和 `.part` 临时文件实现大文件续传
- **进度显示**：实时百分比 + 已写字节数 / 总字节数
- **Rate limit 提示**：403 时友好提示用户添加个人 Token
- **CLI 模式**：参数化接口适合 CI/计划任务
- **界面形状**：参考 img2pdf/docreplace 的深色卡片风格（底部署名 + 关于窗）

### Security
- **Token 不存盘**：Token 只在内存里跑一次 API 请求
- **SSL 校验默认开启**：防止中间人攻击（内网自签名证书需代理配置）
- **`.part` 原子替换**：下载中途不会误打开目标文件

### Docs
- README 含"为什么还要做一个""不做什么"清单、截图、许可
- CHANGELOG 按 Keep a Changelog 规范记录

### Known Issues
- 未实现 MD5 校验对比（TODO: 解析 release notes 提取 checksum）
- 未实现后缀过滤 UI（命令行可用正则）
- 未实现并发数限制 > 3（固定为 3）
- 未在内网机器上真机验收（仅本地测试）


## [0.1.0] 待发布条目

- 第一次正式发版到 releases页面
- About 仓库 description/topics 字段补全（他的事）
- 首页 `02_工具/README.md` 加清单表（他点头才进）
