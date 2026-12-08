# Plypath 对话与轮次体验改造

> 历史阶段记录：本页记述同日较早的 UI 交付。后续已完成 Runtime / 多账号等五大方向实现，当前版本、安装与验证结论以 [五大方向交付说明](five-directions-vnext.md) 为准。

2026-11-15。本轮落实用户最新强调的桌面体验：以对话和每轮结果为主线，完善字号、层次、轻量标签、连续追问与后台更新稳定性。界面已接入源码和本地桌面构建。通用 Runtime 接入和多账号隔离仍属于后续工作，不将这次交付表述为五大方向全部完成。

## 可运行结果与预览

运行 `./run.sh` 可启动源码版本；桌面构建命令为 `./scripts/build-macos-app.sh`。界面协议升级到 3，旧后台需要退出后重新启动。任务和交付继续保存在现有 SQLite 中，增加的是偏好组合与界面偏好表，以及消息、运行记录中的可选配置快照。

本机已将通过检查的构建安装至 `~/Applications/Plypath.app`。签名验证通过，安装后的 116 个文件与构建一致；上一版保存在 `~/Applications/.Plypath-backups/20261115-154249/Plypath.app`。未退出或重启用户当前运行的应用。按 ⌘Q 完全退出后，原有启动按钮会打开新版。

完整界面截图可以通过 [预览页](../design/v0.2/index.html) 切换场景和深浅主题。截图来自实际启动的页面，使用独立数据库和临时 Git 项目；不是新一轮模型或生产调查结果。

| 状态 | 浅色 | 深色 |
| --- | --- | --- |
| 本轮完成 | [截图](../artifacts/product-v02/webkit-completed-light.png) | [截图](../artifacts/product-v02/webkit-completed-dark.png) |
| 执行中 | [截图](../artifacts/product-v02/webkit-running-light.png) | [截图](../artifacts/product-v02/webkit-running-dark.png) |
| 继续沟通 | [截图](../artifacts/product-v02/webkit-followup-light.png) | [截图](../artifacts/product-v02/webkit-followup-dark.png) |
| 并行协作 | [截图](../artifacts/product-v02/webkit-parallel-light.png) | [截图](../artifacts/product-v02/webkit-parallel-dark.png) |
| 等待确认 | [截图](../artifacts/product-v02/webkit-waiting-light.png) | [截图](../artifacts/product-v02/webkit-waiting-dark.png) |
| 部分完成 | [截图](../artifacts/product-v02/webkit-partial-light.png) | [截图](../artifacts/product-v02/webkit-partial-dark.png) |
| 失败接续 | [截图](../artifacts/product-v02/webkit-failed-light.png) | [截图](../artifacts/product-v02/webkit-failed-dark.png) |
| 纯问答 | [截图](../artifacts/product-v02/webkit-question-light.png) | [截图](../artifacts/product-v02/webkit-question-dark.png) |
| 长回复与大量工具调用 | [截图](../artifacts/product-v02/webkit-long-light.png) | [截图](../artifacts/product-v02/webkit-long-dark.png) |
| 新建任务 | [截图](../artifacts/product-v02/webkit-new-light.png) | [截图](../artifacts/product-v02/webkit-new-dark.png) |
| 交付物 | [截图](../artifacts/product-v02/webkit-delivery-light.png) | [截图](../artifacts/product-v02/webkit-delivery-dark.png) |
| 真实 Git Diff | [截图](../artifacts/product-v02/webkit-diff-light.png) | [截图](../artifacts/product-v02/webkit-diff-dark.png) |

原生桌面应用也已实际启动，并检查了[本轮结果窗口](../artifacts/product-v02/native-desktop.png)。此次桌面检查使用独立数据目录，所有 Agent 配置停用，只有预置的结束记录；窗口已经关闭。其他状态分别在 Chrome 和 WebKit 中验收，不声称每一类状态都在原生窗口中单独操作过。

## 信息与交互设计

主区按用户指令版本呈现轮次。当前轮展开，历史轮默认收起，并以已有结果的首行帮助定位。自动接续仍属于同一用户轮次；发送新要求仍调用原来的消息接口，在同一 Task 下形成新指令版本，没有创建另一个任务。

已保存交付优先呈现本轮回复、实际改动、测试状态、完整交付与 Diff 入口。此前进展和工具活动默认折叠。Codex 未提供回复阶段时，仅从已保存交付包含的完整消息中选择最后回复，不把迟到消息当作新结论；完整原始交付没有被改写。对没有消息边界的运行时保留完整文本，不猜测最后一个增量就是结论。

执行中展示原生 Agent 已公开的进展，详细命令、响应、日志和错误可展开。工具失败数量保持可见，协作者失败及未采纳结果单独提示。部分完成、等待用户、已交付、任务结束和停止过程分别表达；“本轮已交付”不代表业务问题彻底解决。

有委托才出现协作区域，默认显示谁在调查什么、真实运行状态及采纳情况。紧凑窗口收纳到可展开区域，不挤掉主要对话。原有交付、Diff、证据、人工合并确认及绑定具体提交的操作继续使用既有业务接口。

底部默认提供负责人、模型、协作、执行目标及更多设置。紧凑窗口将模型入口收进更多菜单；Fast 启用时才补充相应标签。标签变更本身不启动模型，下次提交才生效；本轮和持续任务的范围可选择。保存组合会写入本地工作区，组合可应用后微调，不包含任务正文或额外费用授权。

“尽快”只作为用户执行偏好传给负责人，不改变模型、推理强度、权限或强制委托。Fast 则映射到已有原生参数。DeepSeek 沿用原生模型与推理设置，不展示未经接入的 Fast 档。

模型菜单使用原生模型目录及其推理强度枚举。本机已成功读取 8 个 Codex 目录条目，但目录不等于账号访问权限，也不证明供应端实际采用了某个服务档。其他运行时目录无法确认时说明原因并保留原生设置。目录读取仅发送初始化和 `model/list`，不发送 `thread/start` 或 `turn/start`；协议依据为 [Codex App Server 官方文档](https://learn.chatgpt.com/docs/app-server)。

最后查看的任务与阅读密度保存在工作区中，使桌面端端口变化后仍可恢复视图。恢复界面只读取记录，不接续或重跑模型。未发送的正文草稿继续在当前浏览会话保存，本轮验证覆盖后台事件刷新时的草稿保留；不承诺草稿跨所有崩溃和浏览器存储清理恢复。

## 视觉系统

| 层级 | 常规规格 | 紧凑规格 |
| --- | --- | --- |
| 任务标题 | 22px，行高 1.5 | 小窗口 18–20px |
| 回复正文 | 15px，行高 1.9 | 14px，行高 1.8–1.85 |
| 回复中的主要标题 | 19px，行高 1.65 | 18px |
| 输入区 | 14–15px，行高 1.8 | 14px |
| 操作与说明 | 12–13px | 11–12px |
| 阅读宽度 | 正文最大 850px | 随窗口收缩 |
| 字体 | macOS 系统字体、PingFang SC；代码使用 SF Mono / Menlo | 同左 |

保留黑白与石墨灰方向。浅色主区使用接近白色的背景，深色使用石墨灰；主按钮、焦点与选中使用中性色。绿色、琥珀与红色仅表达状态，伴随文字与图形。留白按阅读层级分配，减少大块状态卡片和重复配置摘要。

## 组件与数据边界

| 模块 | 职责 |
| --- | --- |
| `ui/turns.js` | 从既有 epoch、消息、运行和交付形成轮次读模型，区分结果与执行状态 |
| `ui/conversation.js` | 轮次、回复、结果、进展与工具记录的展示 |
| `ui/composer.js` | 轻量标签、原生模型目录、偏好组合、范围与阅读密度 |
| `ui/panels.js` | 交付、运行记录、协作和人工确认 |
| `ui/dom.js` | 按键值更新 DOM，保留元素身份、折叠状态和阅读锚点 |
| `ui/format.js` | 文字、图标、状态及 Markdown 安全渲染 |
| `controllers/` | 新建与接续表单、项目添加和 Agent 设置的交互控制 |
| `templates/` | 新任务与对话框的本地模板，入口 HTML 保留页面骨架 |
| `execution_options.py` | 将本轮结构化选择映射到已有启动参数，保存实际配置快照 |
| `adapters/catalog.py` | 原生模型目录元数据读取，不执行任务 |

Task、Run、Delegation、交付、工作区租约、epoch 和人工确认的核心机制继续沿用。新消息与配置在同一事务内保存，只增加一个排队运行，不先启动旧负责人再发起第二次接续。无效配置在取消当前工作前拒绝。运行时读取排队时保存的 Profile 快照，停用配置仍会在启动前检查；不同运行时之间不继承不兼容的模型覆盖值。

接口新增可选 `execution_options`，老客户端仍可按原参数创建任务。偏好组合使用版本号防止覆盖其他窗口的新版本；界面偏好独立于任务状态。未添加中央模型规划器、固定工程流程或隐形 Reviewer。

## 验证与实际边界

- Python 全量回归 147 项通过；后续补充的模型兼容性约束由 7 项配置检查覆盖通过。输出记录在 `artifacts/product-v02/` 的测试日志。
- JavaScript 的进度与轮次读模型检查共 16 项通过，包括迟到消息、完整文本保留、部分完成和停止过程。
- Chrome、WebKit 分别检查主要场景的浅色、深色与 780×640 窗口。补充 750×520、480×760、1680×1050 的布局检查，确认没有横向溢出、固定输入区覆盖对话等问题。
- 连续追加 35 次工具活动后，输入框是同一节点，仍有焦点，草稿与光标选区保留；轮次节点、展开状态与阅读锚点保留。工具默认懒加载，首次展开 30 条，可继续加载；原始事件按需分批显示。
- 真实操作验证了交付、Git Diff、原始事件、Agent 设置、项目对话框、接续设置、保存组合及一次追问只增加一次运行。当前端口的任务选择被清除后，仍能从工作区恢复历史任务。
- 主要任务界面所执行的 WCAG A/AA 自动检查未发现违规；这不等于完成全部辅助技术的人工验收。
- 本轮真实模型推理调用为 0。只进行了本地回归、隔离场景操作和一次原生模型目录元数据读取；没有重跑七组调查，没有查询生产数据。

完整检查记录与日志入口见 [本轮验证索引](../artifacts/product-v02/verification.md)。桌面包检查覆盖所有前端资源与源码一致、隔离的多仓库任务与协作桥接、启动日志压力等；其中 Agent 使用本地替身，不是新一轮真实模型性能测试。

可复现检查：`node --test tests/progress.test.mjs tests/turns.test.mjs`、`uv run --extra dev pytest`、`uv run --extra dev ruff check .`。浏览器检查入口是 `scripts/check-workspace-ui.mjs`；通过 `PLYPATH_PLAYWRIGHT_MODULE` 指向可用的 Playwright 包，必要时通过 `PLYPATH_AXE_MODULE` 提供 axe。界面样例由 `scripts/ui_acceptance_fixture.py` 启动，源码明确关闭模型运行。

本轮尚未完成通用 ACP、Qoder/Cursor 新运行时接入、多账号登录隔离、跨账号原生会话恢复、必须分工契约及任意自然语言与标签冲突的统一解析。当前保留原生权限与明确的结构化约束，不假装这些能力已验证。原生 Agent 在这些新配置下的实际任务质量和供应端实际 Fast 档也没有进行新的付费验证。
