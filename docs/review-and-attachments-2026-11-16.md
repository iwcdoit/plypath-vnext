# 0.5：偏好记忆、交付合并、可视化 Diff 与附件

日期：2026-11-16。版本 **0.5.0 / 界面协议 7**。本次保留 Task、Turn、交付与原生 Agent 执行体系，补齐实际使用中的配置、审阅和材料传递。以下结果属于本次增量验收；整份架构规范的发布边界仍见 [既有逐项核对](react-workbench-2026-11-15.md)。

## 使用变化

- 新建任务会记住上次选择的项目、Agent 组合、负责人及协作者模型、推理强度、Fast、执行目标、工作区、调用上限和计费授权等选项。重开应用仍保留；已有任务的运行快照独立记录。
- 图片在输入框和消息中只显示缩略图，不显示文件名、大小、UUID 或路径。点击放大，悬停或键盘聚焦后移除。非图片保留简洁的文件条目。
- 支持粘贴剪贴板位图、粘贴本地文件路径、拖入文件及系统文件选择器。后台先保存原件，发送后与当前轮次绑定。未发送附件在刷新后恢复。
- 查看 Diff 默认按文件展示，提供左右对照、行号、单词差异、折叠未改内容和跳转差异；Markdown 默认使用可阅读的前后文档预览，可切换源码。
- 待合并只展示有实际改动的仓库。比如任务涉及 17 个服务、只改动 order，合并面板只显示 order。
- 每个改动仓库可以选择本地目标分支，例如 `test`。系统在隔离工作区准备三方合并；可自动合并的改动自动准备，真实冲突逐文件展示并保留人工编辑结果。确认前不会改变原项目。
- 可以在准备好的合并版本上运行测试或构建，并查看对应命令、提交与原始输出。测试、确认本地合并、确认整个任务完成是不同操作；本地合并不等于部署测试环境或推送远端。

## 偏好与缓存

SQLite 仍是唯一任务状态来源，没有增加 Redis 服务。单机桌面应用使用以下有界缓存，避免多一个需要用户维护的后台依赖。

| 内容 | 保存位置与有效性 |
| --- | --- |
| 新任务偏好 | SQLite 工作区设置；部分更新合并保存，前端串行写入避免旧选择覆盖新选择 |
| 未发送输入和附件 | 输入草稿与后端附件草稿关联；提交成功后绑定当前消息 |
| 任务更新 | revision 与 ETag；未变化时保留现有对象，减少重绘和阅读位置变化 |
| Diff | 不可变交付提交为键；后端有界索引和文本缓存、前端最多缓存 16 份 |
| 附件预览 | 原件 SHA、预览类型与页码或时间点为键，本地生成并复用 |
| 页面资源 | 哈希构建资源可长期缓存；入口页面和可变 API 不使用陈旧资源 |

## 合并的版本与边界

合并确认仍绑定不可变交付清单、当前指令版本、明确目标分支及目标 HEAD。准备版本另有 `preparation_id`；目标分支更新、旧确认或旧冲突编辑不能静默套用到新版本。目标正常向前更新时，可以重新准备并保留已解决的冲突；目标历史重写会被阻止。

切换目标到 `test` 不会切换用户原工作区的当前分支。被其他工作区占用且存在未提交改动的目标分支会明确阻止操作。未改动的其他仓库不会因为脏工作区或分支不同而被无故纳入合并。

多仓库 Git 操作不具备跨仓库原子事务；部分成功会记录实际结果，排除阻塞后重新检查。重启仅对账，不自动重试副作用。合并记录可以重新查看当时实际集成的版本与验证输出。

## 附件如何到达不同 Runtime

所有 Runtime 共用附件原件、轮次关联和任务作用域的读取协议。能使用原生多模态输入时使用原生输入；其余材料由原生 Agent 使用自身文件工具或共享附件工具读取。材料不会以正文中的一串本地路径取代可见附件。

| Runtime | 传递方式 | 本轮验证范围 |
| --- | --- | --- |
| Codex | 新会话与接续均使用 CLI 原生 `--image`，其他材料保留原件并提供附件读取工具 | 参数及协议回归；真实图片识别通过 |
| Claude Code | 原生 stream-json 图片内容和文本，原文件仍保留 | 隔离真实子进程验证输入字节；未做厂商账号真实调用 |
| DeepSeek | 保留原生工具与 MCP，增加统一附件读取；原生本地图片工具也可使用 | 真实图片识别通过，Agent 自主使用 `read_image` |
| OpenCode / Cursor / 通用 ACP | 协商 `promptCapabilities.image`，支持时发原生图片内容；附件读取工具始终可用 | 协议及能力协商回归；未安装的厂商 CLI 未做账号实测 |
| Qoder | 原生 MCP 增加统一附件读取，保留其自身工具 | 配置与协议回归；未做厂商账号真实调用 |

协作者可读取同一任务的附件，旧材料仍可跨轮次查询；不能通过另一个任务的附件 ID 越权读取。原生会话接续会注入本轮新增材料。

PDF 可按页、视频可按 Agent 请求的时间点使用本机 PDFKit / AVFoundation 生成图片内容；Office 文档提供有界文本读取并保留原件。媒体解码助手随桌面 App 打包，不调用模型或网络，也不代替 Agent 决定分析步骤。

限制：每个草稿最多 20 个附件、单文件最多 200 MB；单侧源码 Diff 超过 1 MB 时明确提示边界。文件可保存和传递，不代表每一种模型都原生理解全部音视频编码与二进制格式。图片转码、PDF 页面与视频帧是原件的派生预览，原文件不被覆盖。

## 实际验证结果

| 验证 | 结果与证据 |
| --- | --- |
| Python 完整本地回归 | **211 passed**，0 失败、0 跳过；[JUnit](../artifacts/review-attachments-2026-11-16/pytest-results.xml) |
| JavaScript 投影与交互逻辑 | **18 passed**，保留既有状态、轮次和进度验证 |
| Chrome 与 WebKit | 各 16 组交互、40 张截图，合计 80 张；[交互结果](../artifacts/review-attachments-2026-11-16/interaction-results.json) |
| 桌面 App | 实际 AppKit / WKWebView 检查深浅主题、两种真实系统粘贴、图片放大、文档和源码 Diff、目标分支与冲突编辑 |
| 打包后服务 | 资源匹配、项目发现、多仓库、集成、协作桥、日志压力通过；打包的媒体助手实际解码视频帧；[记录](../artifacts/review-attachments-2026-11-16/bundle-check.log) |
| 原生模型 | **仅新增 2 次启动、无自动重试**：Codex 与 DeepSeek 均正确识别四象限图片；[原始结果](../artifacts/review-attachments-2026-11-16/native-attachments/results.json) |

浏览器交互包含偏好重开保留、附件上传与草稿恢复、视频实际播放、两轮消息、长 Diff、不同窗口尺寸、目标 `test` 分支、真实 Git 冲突编辑、准备版本验证、确认合并和历史回执。所有写入均使用隔离仓库与测试数据库。用户的 multi-repo-demo 任务没有被重新运行或合并。

浏览器截图早于最后一次“图片只显示缩略图”的外观调整；最终图片样式以下面的真实桌面截图为准。Chrome 结果文件在随后 WebKit 运行时被覆盖，其独立结果由成功运行的控制台记录和现存截图索引恢复，文件内保留来源说明。WebKit 截图工具注入临时样式产生的 CSP 消息单独记录，应用自身 CSP 违规为 0。

真实模型用量仅按 CLI 实际返回记录：Codex 请求 `gpt-6.1-terra / high / standard`，耗时约 13.4 秒，输入 18,639、输出 34 token；DeepSeek 使用 `deepseek-flash / max`，耗时约 5.1 秒，输入 13,193、输出 282 token。两次都正确返回红、蓝、绿、黄。费用字段原生未返回，记为未知；这不是模型速度基准，也没有重跑之前的对比矩阵。

打包服务验证使用隔离的假 Agent，模型调用数为 0；其中 `native_model_fast_max_request` 只验证配置传递，不是新增 Sol / Max 模型测试。

## 最终桌面截图

- [浅色：仅图片缩略图](../artifacts/review-attachments-2026-11-16/native-thumbnail-only-light.jpg)
- [深色：仅图片缩略图](../artifacts/review-attachments-2026-11-16/native-thumbnail-only-dark.jpg)
- [真实位图粘贴](../artifacts/review-attachments-2026-11-16/native-bitmap-paste-light.jpg)
- [图片放大](../artifacts/review-attachments-2026-11-16/native-image-preview.jpg)
- [文档前后对照](../artifacts/review-attachments-2026-11-16/native-document-diff-dark.jpg)
- [源码行号与差异](../artifacts/review-attachments-2026-11-16/native-source-diff-dark.jpg)
- [仅改动仓库与 test 目标分支](../artifacts/review-attachments-2026-11-16/native-test-branch-dark.jpg)
- [隔离冲突编辑](../artifacts/review-attachments-2026-11-16/native-conflict-editor-dark.jpg)

## 安装与实现入口

已构建并安装到 `~/Applications/Plypath.app`，签名校验和 104 个文件匹配检查通过。安装前后原有任务状态一致。旧版备份在 `~/Applications/.Plypath-backups/20261116-113924/Plypath.app`，见 [安装记录](../artifacts/review-attachments-2026-11-16/installation-result.json)。后续可自行 Command+Q 完全退出，再打开同一路径；原有 IDE 启动按钮继续可用。

主要实现：`plypath/attachments.py`、`media.py`、`diffs.py`、`integration.py`；前端 `features/workspace/Attachments.tsx`、`AttachmentPreview.tsx`、`features/delivery/DiffViewer.tsx`、`features/execution/Integration.tsx`；原生 `desktop/Plypath.swift` 与 `MediaPreview.swift`。回归重点在 `tests/test_review_experience.py`、`tests/test_attachments.py`，真实运行脚本会复用已完成的记录，避免无意重跑付费调用。

设计使用了 [jsdiff](https://github.com/kpdecker/jsdiff) 的文本差异能力，并参考 [Codex 原生输入说明](https://learn.chatgpt.com/docs/app-server) 和 [ACP 内容协议](https://agentclientprotocol.com/protocol/v1/content)。仍未覆盖所有厂商真实账号、全部外部工具权限组合和远程部署，不能将本次增量测试视为完整发布规范全部通过。
