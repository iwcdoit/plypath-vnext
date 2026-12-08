# Plypath 0.4 工作台改造与验收

本次交付使用 React、TypeScript、Vite、Tailwind 和 Radix 重构正式界面，保留 AppKit / WKWebView 桌面容器与 Python 任务内核。执行跨 2026-11-15 至 2026-11-16，时区 Asia/Shanghai。版本为 0.4.0，界面协议为 6。安装位置为 `~/Applications/Plypath.app`，PyCharm 原有启动按钮打开同一位置。

## 可以直接使用的行为

输入框保留三个入口。选择「Agent 组合」里的负责人后，可点击「设置负责人模型」进入模型面板。模型面板以负责人和协作者两个页签组织设置，协作者按具体 Agent 配置分别选择模型。Codex 显示原生目录里的 Terra、Sol 等模型，推理强度和原生 Fast 根据目录与 Runtime 能力展示。DeepSeek 默认沿用原生设置，也可指定原生账号可用的模型 ID，推理强度继续沿用原生。

已有任务可直接修改输入区配置，再发送下一轮要求。在「继续任务」中也能换负责人及模型，以当前轮任务快照继续。选择设置本身不会启动模型。新运行保存完整配置快照，历史运行的请求模型和账号可以分别查看。明确模型覆盖进入 DeepSeek 本次运行的临时配置，桌面全局模型设置由原生程序管理。

「执行目标」改为快速、均衡、系统性。用户可按需展开生效范围，选择仅下次运行或持续此任务。执行目标与原生 Fast 分别保存。组合预设同时保存负责人、协作者模型和执行偏好，不自动启动委托。

系统性运行在开始时持久化整体目标。原生负责人可通过现有 `status` / `checkpoint` 更新完成条件、关键决策、进展、未完事项与证据引用。交付绑定当轮的目标修订号和不可变目标快照，后续修改目标不会回写历史交付。任务界面显示未完事项及继续入口，用户仍通过明确的结束操作确认整个任务完成。实际工程方法和委托时机由原生负责人决定。

## 页面组织与视觉

侧栏按项目分组，支持项目筛选、任务搜索、折叠和组内加载，当前任务在组内持续可见。主区以对话与每轮结果为中心。每轮分别展示用户要求、负责人回复、交付及执行过程。有实际委托时才出现协作区域。等待人工、部分成果、失败与任务结束分别标明状态。

「运行配置」在统一的可滚动弹层中展示启动设置。「交付物」提供真实文件清单、Git Diff、测试/构建/独立复核/集成状态和原始输出。「目标与进展」展示可接续的工程记录。原生程序没有返回的实际模型和账单维持明确的未确认状态。

| 设计项目 | 0.4 规格 |
| --- | --- |
| 字体 | macOS 系统字体与 PingFang SC，代码使用 SF Mono / Menlo，资源在本机加载 |
| 正文 | 常规 15px / 1.8，紧凑 14px / 1.65 |
| 控件 | 常规 34px，紧凑 31px，统一 Hover、焦点、禁用和提交状态 |
| 圆角 | 控件 8px，输入区与弹层 13px |
| 浅色 | 主区 `#fafaf9`，侧栏 `#f0f1f1`，文字 `#22252c` |
| 深色 | 主区 `#1b1d21`，侧栏 `#15171a`，文字 `#eceef1` |
| 主动作 | 中性深浅反色，语义色用于运行、交付、等待与失败 |
| 导航 | 常规侧栏 252px，小桌面 208px，窄窗口可折叠 |
| 阅读与弹层 | Markdown、表格、代码、Diff 按内容滚动，弹层受窗口可用高度约束 |
| 键盘 | ⌘K 新建任务，⌘Enter 提交，Escape 关闭弹层，Radix 处理页签/选择器的键盘移动 |

组件采用本仓库维护的 shadcn/ui 组合方式，以 Radix 原语负责菜单、弹层、焦点、页签和选择器，Button 使用统一 variant。组件代码位于 `frontend/src/components/ui/primitives.tsx`。依据为 [shadcn/ui 的 Vite 安装说明](https://ui.shadcn.com/docs/installation/vite) 和 [Radix Popover 文档](https://www.radix-ui.com/primitives/docs/components/popover)。

## 前端与后端边界

| 位置 | 职责 |
| --- | --- |
| `frontend/src/features/workspace` | 项目导航、任务容器、输入草稿、目标记录、服务事件接收 |
| `frontend/src/features/agent` | 负责人、协作者、模型、执行偏好和组合预设 |
| `frontend/src/features/conversation` | 轮次、消息、Markdown 与本轮结果 |
| `frontend/src/features/execution` | 运行进展、工具记录、协作与人工操作 |
| `frontend/src/features/delivery` | 交付、Diff、验证依据与运行配置 |
| `frontend/src/features/settings` | Runtime、账号连接、原生权限和任务设置 |
| `frontend/src/styles/workbench.css` | 主题、字号、密度、间距和响应式 Design Tokens |
| `plypath/execution_options.py` | 配置校验、生效范围、协作者模型与运行快照 |
| `plypath/continuity.py` | 复用 Task 与不可变 Artifact 保存目标记录 |
| `plypath/api.py` | 原有任务接口与 `/workbench` 一致性读取 |

服务端 Task、Run、Delegation 和 Deliverable 保持原有职责。界面草稿、面板展开、日志分页等交互状态留在客户端。SSE 按游标增量追加并短时合并更新，结构性变化再读取一致的工作台快照。原有轮次与工具投影逻辑继续复用，测试仍覆盖它们。旧的正式 `app.js` / `index.html` 和表单控制器已被组件实现替换。

工具记录展开后保留当前阅读的一组条目，有新活动时显示更新入口。运行计时由进展组件独立刷新。已经交付的状态图标保持同一 DOM 节点。后台事件到达时，输入区、展开状态、光标选区与阅读位置均纳入回归。

模型请求目录与实际执行分开记录。Codex 使用原生 `model/list` 元数据。DeepSeek 的目录来源是桌面当前选择，其他模型可输入 ID，由原生账号解析。选择一个模型不代表已经验证其订阅访问权限，实际 Run 的终态和原生反馈保留在运行记录中。

## 本次已执行的功能与界面检查

| 检查 | 结果与证据 |
| --- | --- |
| Python 回归 | 181 项通过，退出码 0。包含配置范围、旧数据、并发幂等、系统性交付快照、真实 Git 冲突及集成、权限、账号和进程协议。[日志](../artifacts/frontend-acceptance-2026-11-15/pytest.log) |
| JavaScript 回归 | 18 项通过，覆盖工具事件投影、历史轮次与最终回复显示。构建通过 TypeScript 检查。 |
| Chrome / WebKit | 每引擎 11 组检查，22 张截图。包含新建任务、两类模型、Fast、保存组合、旧任务换模型、同轮接续、三轮历史、未完事项、待确认、失败、并行、真实 Git Diff 和账号连接。[结果](../artifacts/frontend-acceptance-2026-11-15/interaction-results.json) |
| 后台更新稳定性 | 连续推送 35 条工具结果，光标选区 `[3,7]`、焦点、草稿、轮次 DOM、打开的日志和正在查看的工具条目均保留，滚动偏差为 0。 |
| 状态闪烁 | 已交付状态节点经三次计时周期检查，节点替换及属性/文本变更均为 0。 |
| 窗口尺寸 | Diff 浮层检查 1320×820、1000×700、750×520、480×760，模型面板另检查 750×520，页面未横向溢出。实际截图检查过对话、输入区、协作和弹层比例。 |
| 无障碍自动检查 | Chrome 与 WebKit 的主要任务界面通过所选 WCAG A/AA 规则。完整 VoiceOver 操作尚未验收。 |
| 内容安全策略 | 应用操作未产生 CSP 违规。WebKit 的截图工具会插入无 nonce 的临时样式，该工具产生的事件按来源和截图时段单列记录，服务端策略保持启用。 |
| npm 依赖审计 | 远端审计接口连续返回请求错误，本次不计为审计通过，原始错误保留。[日志](../artifacts/frontend-acceptance-2026-11-15/npm-audit.log) |
| 用户原来三轮任务 | 在只读 SQLite 副本上验证。epoch 3 / revision 1192，三轮回复全部可见，已知用量 255,070 输入 / 214,573 输出，覆盖 2/3 次，首次完整交付 11 分 32 秒。[结果](../artifacts/frontend-acceptance-2026-11-15/historical-result.json) |
| 原生 DeepSeek 配置 | 真正调用 `dsh --profile headless --patch … --dump-config`，确认指定模型保留原生账号与 Max 推理设置，未发起推理。[结果](../artifacts/frontend-acceptance-2026-11-15/deepseek-native-config.json) |
| 桌面包 | 本地服务、打包后的全部静态文件、协作桥、模型/Fast 参数、跨仓库交付和合并、1100 次请求的日志管道压力检查通过。该检查使用本地进程协议样本。[结果](../artifacts/frontend-acceptance-2026-11-15/bundle-check.json) |
| macOS 窗口 | 实际操作浅深主题、三轮历史、继续沟通、两种模型设置、待确认、交付、Diff、⌘K 和系统文件夹选择器。选择父目录后确实发现两个仓库并登记。[结果](../artifacts/frontend-acceptance-2026-11-15/native-ui-results.json) |
| E27 崩溃对账 | 在真实 Git 集成后、数据库结果落盘前 SIGKILL 服务。新服务恢复为 executed，重复确认未增加提交，无模型调用。[结果](../artifacts/frontend-acceptance-2026-11-15/crash-recovery.json) |
| 安装 | 原子替换 App，校验签名及 100 项文件/链接一致，原有 1 项任务的 epoch、状态、revision 保留。最终复查为 98 个普通文件一致，验收 App 已退出。[安装](../artifacts/frontend-acceptance-2026-11-15/installation-result.json)、[最终复查](../artifacts/frontend-acceptance-2026-11-15/final-install-check.json) |

Python 回归保留一条 Starlette / httpx 弃用提示。当前测试退出成功。

## 新增真实模型测试与修复

本轮新建一项当前 Plypath 源码的只读调查，使用源码副本及独立桌面数据目录。任务为 `T-7be74505859b4475`，Git 基线为 `976796256a9f82cf727252066adf209b9de7ac54`。该测试不重跑先前的七组速度对照，也不访问 multi-repo-demo 的生产资源。总上限 4 次原生启动，实际 4 次，自动重试为 0。

| 运行 | 原生配置与工作 | 结果 | 实际运行耗时 |
| --- | --- | --- | --- |
| 第 1 轮负责人 | Codex Terra / High / 普通，核对配置快照，发起两个独立调查并交叉核对 | succeeded，部分采纳返回结果，保存未完事项 | 603.924 秒 |
| 前端协作者 | DeepSeek，显式模型 `deepseek-flash`，原生推理设置 | failed，本地事件 JSON 解析故障，原失败保留 | 291.542 秒 |
| 目标边界协作者 | DeepSeek，显式模型 `deepseek-flash`，原生推理设置 | succeeded，交付经负责人部分采纳 | 514.511 秒 |
| 第 2 轮负责人 | 换成 DeepSeek，显式模型 `deepseek-flash`，快照新会话 | succeeded，读回先前只保存在决策中的随机标记，实际运行带引号的工具输出并保存检查点 | 31.629 秒 |

两个真实协作者运行重叠 **291.537 秒**。首轮没有实现双结果的完整交付，其中一个失败；负责人自行有限补查，并明确保留缺口。第二轮保留原失败与采纳历史，接续事项被标为 resolved，其余未完事项继续保存。整个 Task 保持 delivered，没有被 Agent 自动结束。不同运行的目标和 Runtime 不同，上表用于追溯，不构成速度对照。

失败显示为 `Extra data: line 1 column 329 (char 328)`。检查发现运行层先将事件序列化为 JSON，再用字符串规则替换内容，最后重新解析。包含 `password="example"` 一类普通代码文本时，替换会损坏转义字符，已经在本地协议进程中复现。修复为直接保存结构化原生事件，并按原文保存工具内容、交付、成果和采纳依据。应用内部异常日志保留原来的凭据保护。

修复后，Codex 与 DeepSeek 格式的独立子进程回归均确认引号、中文、工具返回和最终交付原样保存。预留的第 4 次真实运行又验证了同一工具样例从 DeepSeek 到应用交付的完整传递，运行 succeeded。该次使用新 App 接续原 Task，没有重跑首轮。原来失败的协作者仍为 failed，未改写成通过。

真实调查还提供了可以在本地核对的反例，当前实现已据此修正并增加回归。

| 问题 | 修正后的行为 |
| --- | --- |
| 被负责人拒绝的必须分工仍被算作完成 | `rejected` 不再满足必须分工，交付继续呈现部分成果和未满足约束 |
| 确认整个任务结束，交付验收字段仍为 pending | 明确结束会记录 approved，并固定所确认的交付 ID、目标修订号和目标快照引用 |
| 暂不合并被等同拒绝交付 | 合并决定保留在 HumanAction 中，交付验收独立保存，后续可重新请求该提交的合并确认 |
| 完成后的本地合并使整个任务回退状态 | 合并、拒绝和再次确认均保留任务 completed 与原完成记录 |
| Profile 继承 High，新模型只支持 Low，选择模型后提交失败 | 界面切换模型时同时核对继承推理强度，并选择目录支持的默认强度，已有不兼容显式请求仍由后端校验 |

原生默认模型在启动时由 Runtime 解析。显式模型覆盖已进入本次实际运行；用户选择「沿用原生」时，界面保留原生尚未确认实际模型的说明。原生完整模型目录、动态服务档和所有厂商账号权限仍按实际反馈验收。

| 运行 | 原生输入 Token | 原生输出 Token | Cache-read Token |
| --- | ---: | ---: | ---: |
| Terra 负责人 | 5,269,556 | 8,892 | 5,159,552 |
| 失败的 DeepSeek 协作者 | 未返回完整值 | 未返回完整值 | 未返回完整值 |
| 成功的 DeepSeek 协作者 | 96,608 | 83,756 | 5,672,192 |
| 接续的 DeepSeek 负责人 | 11,045 | 5,640 | 50,944 |

这些数值来自各 CLI 的 usage，供应商字段定义及缓存口径各异。现金账单未由原生程序返回，实际费用为未知。完整调用记录、每次运行 manifest、原生流与统一事件均已保留。[真实结果](../artifacts/frontend-acceptance-2026-11-15/native-model-result.json)、[接续原始结果](../artifacts/frontend-acceptance-2026-11-15/native-followup-result.json)、[原生流所在数据](../artifacts/frontend-acceptance-2026-11-15/native-model-state/artifacts/T-7be74505859b4475)、[运行 manifests](../artifacts/frontend-acceptance-2026-11-15/real-runs)

原生桌面已实际观察到新任务并行调查、失败与部分采纳、接续后的 DeepSeek 负责人及标记。最后一次桌面补拍的辅助功能读取超时，接续结果另外通过 WebKit 在实际 App 后端核对并截图。此前主要状态的 macOS 截图均已保存。[真实并行窗口](../artifacts/frontend-acceptance-2026-11-15/native-real-parallel-light.jpg)、[首轮真实结果](../artifacts/frontend-acceptance-2026-11-15/native-real-first-outcome-light.jpg)、[接续浅色](../artifacts/frontend-acceptance-2026-11-15/real-followup-light.png)、[接续深色](../artifacts/frontend-acceptance-2026-11-15/real-followup-dark.png)、[实际目标记录](../artifacts/frontend-acceptance-2026-11-15/real-goals-light.png)、[冻结的交付核对](../artifacts/frontend-acceptance-2026-11-15/real-deliveries-dark.png)、[界面结果](../artifacts/frontend-acceptance-2026-11-15/native-followup-ui.json)

另外用关闭模型执行的后台回放同一真实任务，检查「查看本轮回复」确实将结论定位到阅读区顶部并聚焦。回复顶部距阅读区顶部 14px。最终阅读截图为 [浅色结论](../artifacts/frontend-acceptance-2026-11-15/real-reply-position-light.png) 与 [深色结论](../artifacts/frontend-acceptance-2026-11-15/real-reply-position-dark.png)。[定位结果](../artifacts/frontend-acceptance-2026-11-15/reply-scroll-result.json)

## 实际截图

下面的界面状态使用隔离 Git / SQLite 场景，涉及的 Git Diff 来自实际文件改动。真实模型运行单独记录在后面的测试结果中。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| macOS 新建任务 | [原生窗口](../artifacts/frontend-acceptance-2026-11-15/macos-new-light.jpg) | [原生窗口](../artifacts/frontend-acceptance-2026-11-15/macos-new-dark.jpg) |
| 对话与本轮结果 | [原生已交付](../artifacts/frontend-acceptance-2026-11-15/macos-completed-light.jpg) | [对话](../artifacts/frontend-acceptance-2026-11-15/webkit-completed-dark.png) |
| 继续沟通 | [浅色](../artifacts/frontend-acceptance-2026-11-15/webkit-followup-light.png) | [macOS 接续](../artifacts/frontend-acceptance-2026-11-15/macos-followup-dark.jpg) |
| 并行协作 | [浅色](../artifacts/frontend-acceptance-2026-11-15/webkit-parallel-light.png) | [macOS 协作](../artifacts/frontend-acceptance-2026-11-15/macos-parallel-dark.jpg) |
| 等待人工 | [浅色](../artifacts/frontend-acceptance-2026-11-15/webkit-waiting-light.png) | [macOS 待确认](../artifacts/frontend-acceptance-2026-11-15/macos-waiting-dark.jpg) |
| 交付与 Diff | [750px Diff](../artifacts/frontend-acceptance-2026-11-15/webkit-diff-750.png) | [macOS 交付](../artifacts/frontend-acceptance-2026-11-15/macos-delivery-dark.jpg)、[Diff](../artifacts/frontend-acceptance-2026-11-15/macos-diff-dark.jpg) |
| 分别配置模型 | [小窗口](../artifacts/frontend-acceptance-2026-11-15/webkit-model-750.png) | [负责人](../artifacts/frontend-acceptance-2026-11-15/macos-owner-model-dark.jpg)、[协作者](../artifacts/frontend-acceptance-2026-11-15/macos-worker-model-dark.jpg) |
| 系统性与未完事项 | [目标记录](../artifacts/frontend-acceptance-2026-11-15/webkit-unfinished-light.png) | [执行目标](../artifacts/frontend-acceptance-2026-11-15/webkit-systemic-dark.png) |
| 项目添加 | [原生文件夹回填与仓库发现](../artifacts/frontend-acceptance-2026-11-15/macos-project-discovery-light.jpg) | [账号与 Runtime](../artifacts/frontend-acceptance-2026-11-15/webkit-runtime-dark.png) |

## 验收标准与当前覆盖

按产品 PDF 第 26–30 页的 E01–E28 与发布条件核对。历史实测使用当时版本，保留其原始失败与边界。当前源码的本地回归、桌面协议样本、真实模型任务分别有对应记录。完整发布验收仍有未覆盖项。[产品验收规范](reference/architecture-and-acceptance.pdf)

| ID | 当前证据和仍需补足的条件 |
| --- | --- |
| E01 原生修复基线 | 历史真实 Codex 原生源码修复与定向测试已记录，本轮复用，当前版本未重跑基线。 |
| E02 Plypath Solo | 历史真实 Solo 修复及后续 outbox 原生双轮交付保留。本轮新界面参数、交付和真实接续另见新增实测。 |
| E03 只读分析 | 历史原生拒写与只读源码检查保留。本轮增加当前源码真实只读调查，依据项目状态与提交核对。 |
| E04 允许写入 | 历史真实改码与机器验证保留，本轮打包协议样本检查两个仓库实际产生交付文件。当前 UI 版本的真实写入工程闭环未重复执行。 |
| E05 自主协作选择 | 此前七组对照要求协作，本轮也明确要求双委托，用例不覆盖复杂任务的自主协作收益判断。 |
| E06 并行调查 | 本轮两个真实 DeepSeek 调查重叠 291.537 秒，一项成功并回传，一项因本地事件解析失败，双结果完整交付仍未覆盖。历史双写入及 multi-repo-demo 协作证据保留。 |
| E07 Codex 委托 | 历史 Codex → Codex / DeepSeek 真正运行、回传、采纳保留。本轮实际核对指定协作者模型进入运行。 |
| E08 反向委托 | 历史 DeepSeek → Codex 真实改码、回传与采纳有记录。本轮换 Runtime 的接续也单独记录。 |
| E09 隔离并行写入 | 历史双真实 Agent 独立 worktree 写入、负责人整合有记录。当前真实 Git / 多仓库回归通过，未新增付费写入对照。 |
| E10 Git 冲突 | 当前回归以两个真实 worktree 改同一文件，冲突文件保留且主仓库 HEAD 保持原值。 |
| E11 人工集成 | 历史真实 Agent 交付在源码副本实际集成。当前界面和打包协议样本均通过具体提交的确认与目标分支更新检查。 |
| E12 脏目录阻止集成 | 当前真实 Git 回归分别检查未提交改动、错误分支与 HEAD 移动，并核对未发生合并。 |
| E13 目标更新 | 历史真实运行中的旧委托过期有记录，当前内核回归继续核对旧结果与旧确认失效。 |
| E14 幂等重试 | 历史真实相同 request_id 返回同一委托有记录，当前并发/重放及模型选项幂等回归通过。 |
| E15 委托中杀服务 | 历史真实委托期间 SIGKILL 与接续证据保留。当前本地进程与写租约对账回归通过。 |
| E16 快照新会话 | 历史与 0.3 的跨 Runtime 新会话接续有真实证据。本轮追加目标记录跨负责人接续。 |
| E17 不可用 CLI 后切换 | 当前缺失 CLI 明确拒绝，既有任务换负责人有浏览器与后端回归。额度耗尽后两个已登录 Plus 账号间的真实接续尚未验收。 |
| E18 原生工具/附件 | 历史 Shell、Git、Python、同步 MCP 与技能的真实使用保留。全部原生附件/工具能力等价尚未完成对照。 |
| E19 基线损坏 | 历史真实行为断言与 outbox 测试基线失败、修复后通过有证据。更广泛构建环境损坏场景未完整覆盖。 |
| E20 独立复核 | 专门独立 Reviewer 的真实复核完整路径未验收。协作调查不计作本项通过。 |
| E21 不安排复核 | 历史 Solo 没有额外 Reviewer。本轮模型调用上限与明确分工限制可核对，没有独立复核运行。 |
| E22 部署后次日接续 | 跨会话记录机制经过验证，授权测试环境的真实部署反馈与次日接续未执行。 |
| E23 部分协作失败 | 本轮真实出现一个协作者失败、另一个成功，负责人保留部分成果、记录部分采纳与未完事项；换轮后旧委托归档，历史采纳保留。其他多失败顺序组合未重新执行 Live。 |
| E24 用量与费用 | 原生用量字段有记录，旧任务缺失部分按 2/3 覆盖显示。实际 API 账单未由原生接口返回，维持未知。 |
| E25 性能对照 | 复用已有七组一次样本。三种方式各至少三次同基线对照与 20% 中位数目标尚未达成，本轮无性能结论。 |
| E26 外部副作用 | 本地合并由内核绑定具体确认，业务/生产/远端写操作无新授权。原生所有工具的外部副作用边界尚未完整验收。 |
| E27 崩溃后对账 | 本轮实际 Git 集成后 SIGKILL、新服务恢复与重复确认通过，未重复合并。 |
| E28 Runtime 不兼容 | 当前缺失 CLI、不支持只读/加速和错误配置可明确拒绝，ACP 有真实本地子进程协议回归。未安装厂商 CLI 的真实账号执行与版本升级矩阵未验收。 |

历史来源为 [原 Codex 验收](acceptance.md)、[DeepSeek 双向实测](deepseek-acceptance-2026-11-13.md)、[七组调查对照](seven-agent-comparison-2026-11-15.md)、[0.3 目标接续](task-continuity-2026-11-15.md)。

## 构建与复查

```sh
./scripts/build-frontend.sh
uv run --extra dev pytest
uv run --extra dev ruff check .
node --test tests/*.test.mjs
./scripts/build-macos-app.sh
uv run python scripts/check-macos-bundle.py
```

浏览器验收使用 `scripts/check-workspace-ui.mjs`，通过 `PLYPATH_PLAYWRIGHT_MODULE` 指向本机已安装的 Playwright。`PLYPATH_PREVIEW_CATALOG` 可指定已读取的模型元数据样本，`PLYPATH_AXE_MODULE` 可指定 axe，测试后台关闭模型执行。新增真实模型实测在独立目录保存启动日志、调用上限与运行记录，脚本会拒绝重复执行同一批付费场景。

安装保留原数据目录 `~/.plypath-vnext/`，旧 App 位于安装记录中的备份路径。任务数据由原服务读取，验收使用独立目录。当前 Qoder / Cursor / OpenCode 未安装、第二个真实订阅账号尚未登录，这些厂商和多账号的 Live 能力仍按实际状态展示。
