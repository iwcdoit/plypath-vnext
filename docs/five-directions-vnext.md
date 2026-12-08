# Plypath vNext 0.2：五大方向改造

2026-11-15，界面协议 4。以现有 v0.2 产品方向与本次用户指令为依据，完成执行偏好、Runtime 接入、持续对话、多连接和模型控制的整合。保留原生 Agent 的执行循环、Skills、MCP、工作区租约、epoch、交付快照及提交确认机制。

## 本次可用的产品行为

| 方向 | 实现 |
| --- | --- |
| 执行偏好 | 自主或指定负责人；极速优先、均衡、深入；首选协作者、多协作者范围、优先或必须分工；本轮/任务范围及本地预设 |
| Runtime | Codex、Claude Code、DeepSeek 的原生 CLI；Qoder 原生流式 CLI；Cursor、OpenCode 与通用 ACP v1；发现本机 CLI、检查协议、原生模型目录 |
| 持续交互 | 同一 Task 多轮；本轮结果与历史轮次；渐进工具详情；交付、Diff、机器证据、权限请求；深浅主题、紧凑窗口与局部更新 |
| 多账号 | Account Connection 与 Agent Profile 分开；独立原生配置目录、已有目录连接、原生登录、订阅状态、可用时的额度与重置时间；停用和主动切换 |
| 模型与 Fast | 原生模型目录及模型专属推理选项；Codex Fast 开/关；Claude 仅对目录确认支持的模型提供 Fast 请求，并要求原生余额授权；每次运行保存请求与确认信息 |

设置入口为左下角“Runtime 与账号”。新建任务可以自主选择负责人；选择依据是默认偏好、已安装状态、连接与权限兼容性，不运行额外模型路由。

任务输入区的标签决定下一次提交的选择；运行中的进程保留自己的配置。保存预设只保存执行偏好，费用授权独立处理。“更多 → 任务调用与费用设置”可调整后续启动上限和原生余额授权，保存本身不排队或接续模型。

任务目标使用简洁标题便于导航，点击标题可查看完整原文；原始指令仍完整保留在对话中。历史轮次摘要取本轮最终可用回复，而不是把“我将开始调查”当成已完成结论。交付中的文件清单是相对任务基线的累计成果；工作台独立验证与 Agent 的工具执行记录分别标明来源。

## 稳定实体与边界

```mermaid
flowchart LR
    U[正文、标签、预设] --> I[结构化执行意图]
    I --> T[Task / 指令轮次]
    T --> R[Run 配置快照]
    R --> P[Agent Profile]
    P --> C[Account Connection]
    P --> A[Native / ACP Adapter]
    A --> N[原生 Coding Agent]
    N --> D[自主委托 0 / 1 / N]
    D --> R
    N --> O[交付 / Diff / Evidence]
    O --> T
```

- **RuntimeDefinition** 声明连接协议、命令、目录隔离与元数据入口，不包含工程步骤或特定模型组合。
- **AccountConnection** 只保存连接目录、用户标签、状态元数据与身份代次。认证文件由原生客户端管理，Plypath 不打开、搬运或接受原生令牌。
- **AgentProfile** 绑定 Runtime、连接及默认模型；一个连接可以有多个 Profile。
- **Run** 冻结 Profile、账号代次、用户偏好和请求配置；原生确认的配置另存。未知档位或费用保持未知。
- **NativeSession** 保存来源连接、绑定签名与原生引用。同一 Task 可以新建原生会话继续，不要求原生私有会话能跨账号迁移。
- **Task / Turn / Outcome** 继续使用已有 SQLite 实体和指令 epoch。前端轮次是读模型，没有第二套调度状态。

账号、目录、Runtime 或模型配置不兼容时不复用之前的原生会话；从已有任务目标、要求、交付和证据引用装载新会话。账号身份变化会使模型目录缓存失效。旧运行的配置快照不会随 Profile 编辑而变化。

明确的协作者范围在委托入口检查；分工内容附加到对应子目标。必须分工未返回成果时，交付标为部分成果，不能直接进入完整交付的合并确认。该结构检查证明有相应委托和返回，不替代负责人对证据质量与分工完成度的判断。没有分工时不强制委托，也不增加隐形 Reviewer。

## Runtime 接入与能力依据

| Runtime | 执行协议 | 独立连接方式 | 模型元数据 |
| --- | --- | --- | --- |
| Codex | native exec JSON | CODEX_HOME；新建隔离连接使用原生文件凭据存储 | app-server model/list |
| Claude Code | native stream-json | CLAUDE_CONFIG_DIR，登录由原生 CLI 完成 | 原生 SDK initialize 控制消息 |
| DeepSeek Harness | native headless JSON | 本机原生连接；未伪装其他账号隔离 | 沿用原生模型设置 |
| Qoder | native stream-json | QODER_CONFIG_DIR | 原生列表；必要时 ACP 会话元数据 |
| Cursor | ACP v1 | CURSOR_CONFIG_DIR | ACP 会话配置选项 |
| OpenCode | ACP v1 | 独立 XDG 数据、配置、缓存和状态目录 | ACP 会话配置选项 |
| 其他 ACP | 通用 ACP v1 | 由该 Runtime 原生配置管理 | 会话返回的模型和配置选项 |

ACP 客户端处理会话、新消息、取消、工具事件、模型配置和单次权限请求，附加 Plypath 的四个协作 MCP 工具。文件与终端客户端能力未宣告支持；需要宿主提供这类能力的 ACP 实现会明确收到不支持响应，不冒充所有 ACP 实现完全等价。厂商原生工具仍由厂商执行。

只读边界沿用已接入的 Codex/DeepSeek 原生沙箱；其他适配器不会把提示词或普通问答模式冒充强制只读。安装了某个 CLI 不等于已登录、拥有其全部模型或可以使用另一产品的订阅。

原生实现依据：[Codex App Server](https://learn.chatgpt.com/docs/app-server)、[Codex 环境目录](https://learn.chatgpt.com/docs/config-file/environment-variables)、[Claude 设置](https://code.claude.com/docs/en/settings)、[Claude Fast](https://code.claude.com/docs/en/fast-mode)、[Qoder CLI](https://docs.qoder.com/cli/cli-reference)、[Qoder 认证](https://docs.qoder.com/cli/authentication)、[Cursor ACP](https://cursor.com/docs/cli/acp)、[Cursor 配置](https://cursor.com/docs/cli/reference/configuration)、[OpenCode](https://opencode.ai/docs/cli/)、[ACP 配置选项](https://agentclientprotocol.com/protocol/v1/session-config-options)。

## 主要代码

| 模块 | 职责 |
| --- | --- |
| adapters/registry.py | Runtime 目录、发现与配置能力校验 |
| adapters/native.py / acp.py / rpc.py | 原生 CLI 与 ACP 传输，不实现模型循环 |
| adapters/catalog.py / native_catalog.py / accounts.py | 原生目录、账号和订阅元数据 |
| connections.py / native_login.py | 目录隔离、绑定、账号代次与原生认证生命周期 |
| execution_options.py | 执行意图、分工、范围和实际配置映射 |
| kernel.py / runtime.py | 沿用调度与租约；添加绑定检查、原生权限交接、配置及会话快照 |
| web/ui/ | 轮次、对话、标签、面板、DOM 局部更新及视觉系统 |
| web/controllers/ | 项目、Runtime/账号、任务表单与调用设置 |

新增标准 ACP Agent 可通过通用 ACP Profile 配置命令和参数；新增特殊厂商协议扩展接入层。Task、交付和并发内核不需要围绕某种模型组合改写。

## 界面设计与交互取舍

保留已认可的黑白、石墨灰方向。浅色主画布 `#fcfcfb`、侧栏 `#f1f1ef`；深色主画布 `#1b1c1f`、侧栏 `#151618`。主操作与选中项使用中性色，绿、琥珀、红只表达状态，同时保留文字。系统字体 / PingFang SC 用于正文，SF Mono / Menlo 用于命令和 Diff。

常规正文 15px / 1.9，紧凑正文 14px / 1.8；任务标题 22px / 1.5，辅助信息 11–12px。正文目标宽度 850px；主区、协作栏与输入区分别约束尺寸。输入框 11px 圆角，轻量标签和普通控件 5–6px；边界主要通过细线、留白与字重区分。

当前轮保持展开，历史轮可收起；结论、成果与未解决问题优先于完整执行记录。无委托时隐藏协作区域，窄窗口将协作改为纵向展开。输入区的负责人、模型、协作与执行目标为快捷入口，其他配置收进“更多”；小窗口收纳模型入口，减少标签拥挤。

Runtime 设置使用导航与列表，新增连接使用单层弹窗，取消后回到原 Runtime。先加载内容再打开面板，修正 Runtime 主面板在原生 WebKit 中的辅助功能读取问题；模态窗口直接挂到文档根部，切换时先关闭前一个窗口。

后台事件只更新相关节点；轮次展开、工具分页、草稿、选区与阅读位置独立保存。真实原生窗口连续注入 35 次隔离样例事件后，草稿和输入焦点保持；Chrome / WebKit 的自动验收另覆盖阅读位置与选区。

## 本轮验证

- Python **164 项通过**，JavaScript **16 项通过**。新增检查覆盖账号目录、环境隔离、跨账号会话保护、模型专属能力、指定分工、失效权限、任务费用设置及真实 ACP 子进程往返。
- 本机 Codex、Claude Code、DeepSeek 已安装；读取到 **8 个 Codex 模型、14 个 Claude 模型**。本机原生 Codex 已登录，独立空目录未登录，隔离检查通过。元数据检查没有发送推理请求。
- 在真实 macOS 打包后台通过两次 **GPT-6.1 Terra / High** 原生订阅启动：第一轮修复账号维度去重错误，工作台在隔离环境中验证 **4 项单测通过**；第二轮在同一 Task、同一原生会话请求 Fast 接续并保存第二版结果。没有重跑旧的性能矩阵；这两轮不用于判断速度倍率。
- 两次原生启动均成功，只有本地命令与文件事件，没有生产 MCP 查询。原生 CLI 未返回实际服务档，因此 Fast 保留“已请求、未独立确认”。原生用量与未知费用原样记录。
- Chrome、WebKit 检查轮次、长回复、工具懒加载、深浅主题、多个窗口尺寸、草稿和滚动稳定性；补充检查独立连接、Profile 配置、多协作者/分工、冲突拒绝、原生权限及 Diff。
- macOS 原生窗口实际检查新任务、真实双轮结果、执行中、继续沟通、并行协作、等待确认、部分完成、交付与 Git Diff、账号、模型设置。窗口实际缩到 780×640，另外浏览器检查到 750×520 和 480px 宽度。隔离样例场景与真实原生运行记录分开保存。

### 可复核的交付材料

| 材料 | 位置 |
| --- | --- |
| 主要界面截图与深浅色切换 | [桌面验收预览](../design/vnext/index.html) |
| 最终 Python 回归 | [164 项结果](../artifacts/five-directions-2026-11-15/python-tests-final.log) |
| 最终 JavaScript 回归 | [16 项结果](../artifacts/five-directions-2026-11-15/javascript-tests-final.log) |
| 真实原生双轮运行、用量与机器证据 | [原始结果](../artifacts/five-directions-2026-11-15/native-smoke-result.json) |
| 原生安装、认证隔离与模型目录 | [元数据检查](../artifacts/five-directions-2026-11-15/native-discovery.json) |
| Runtime / 账号 / 分工 / 权限界面交互 | [WebKit 验收](../artifacts/five-directions-2026-11-15/runtime-ui-results.json) |
| 最终单层账号弹窗与键盘交互 | [补充界面检查](../artifacts/five-directions-2026-11-15/focused-settings-results.json) |
| 原生窗口操作及截图记录 | [macOS 检查](../artifacts/five-directions-2026-11-15/native-ui-results.json) |
| 最终打包资源、协作通道与签名安装 | [Bundle 检查](../artifacts/five-directions-2026-11-15/bundle-check-final.json)、[安装记录](../artifacts/five-directions-2026-11-15/install-result.json) |

并行、等待确认等截图使用独立 Git/SQLite 样例，没有重新调用真实模型或生产工具；“原生双轮结果”来自本轮两次实际 Terra / High 运行。测试用后台和样例数据与用户原有任务数据分开。

### 明确的验证边界

Qoder、Cursor、OpenCode 当前本机未安装，接入代码与协议回归已完成，但没有把它们表述为本机已完成厂商账号的真实付费执行。界面会显示未发现 CLI；安装并完成原生登录后才能使用。

第二个独立连接已验证不会继承当前 Codex 登录，但没有代替用户登录第二个真实 Plus 账号。跨连接 Task 连续性和会话隔离通过本地回归验证；两个真实已登录 Plus 账号之间的付费接续未做虚假成功记录。Claude Fast 的请求映射和授权约束已验证，未新增 Claude 余额消费测试。

原生新增连接子表单可显示、点击输入并用 Esc 返回，WebKit 自动验收覆盖创建、编辑和取消；但当前 CUA 工具没有稳定返回该子表单的 macOS 辅助功能树。未宣称整款应用已通过完整 VoiceOver / macOS 无障碍验收。

任意自然语言与标签冲突不由关键词路由解析；结构化冲突在提交前拒绝，自然语言中的不一致由原生负责人澄清。额度只有提供可信原生接口时才显示，其余为未知。

## 使用与启动

已安装 **0.2.0 / build 2** 至 `~/Applications/Plypath.app`；签名校验通过，安装后的 **118 个文件**与最终构建一致。上一版保留在 `~/Applications/.Plypath-backups/20261115-181645/Plypath.app`。安装后没有自动启动用户默认数据的任务。

双击 `~/Applications/Plypath.app`，或使用原来的 PyCharm 启动按钮。升级后需按 ⌘Q 完全退出再打开；任务数据继续保存在原来的 `~/.plypath-vnext/`。

1. 打开“Runtime 与账号”，发现本机 Runtime。新账号选择“连接另一个账号”，创建独立目录或连接已有目录。
2. Codex 通过原生浏览器登录；其他已接入 CLI 使用原生登录终端。完成后刷新账号状态。
3. 新建任务直接输入目标。默认自主选择，也可指定负责人、协作者、分工及执行目标。
4. 对话中切换模型、推理和 Fast，下一次发送生效；任务与历史成果保持连续。
5. 原生余额和调用上限在任务设置中授权，不会因应用快捷预设自动扩大。

源码启动 `./run.sh`；仅浏览模式 `uv run plypath serve --no-agents`。构建 `./scripts/build-macos-app.sh`，检查 `uv run --extra dev pytest`、`uv run --extra dev ruff check .`、`node --test tests/progress.test.mjs tests/turns.test.mjs`。

安装前核对并正常停止了一个无 App 父进程的空闲后台服务：原有 1 个任务已交付，所有 Run 均为终态，没有排队或执行中的工作；释放遗留的数据锁，未删除任务数据。隔离界面验收实例也已退出。
