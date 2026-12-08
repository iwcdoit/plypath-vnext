# Plypath 0.3.0 任务接续与桌面交付

Plypath 在现有任务里保存目标与进展。输入区保留三个配置入口。研发模式和任务深度入口已取消。

| 入口 | 可调整内容 |
| --- | --- |
| Agent 组合 | 负责人、已保存的组合、按需展开的协作者、并行上限和分工 |
| 模型配置 | 模型、推理强度和原生 Fast |
| 执行目标 | 速度优先、均衡、质量优先。可展开设置仅本轮或持续此任务 |

阅读密度、主题在左下角「界面设置」。任务列表按项目折叠，支持项目筛选、搜索和组内加载。使用「查看本轮回复」跳到结论，展开历史轮可查看以前的回复、Diff 和执行证据。「运行配置」展示启动时保存的账号、模型、Fast 和会话配置。

## 目标如何接续

- 负责人可按需保存目标、完成条件、决策、进展、未完事项和引用。下一轮注入这些内容和既有成果，支持切换账号或 Runtime 后开启新会话。用户可在「目标与进展」补充完成条件。
- 本轮交付保存后可继续沟通。存在已记录的必需未完事项时，任务提示继续推进。按钮聚焦输入区，空白时生成接续草稿。仍通过原有「确认任务完成」结束整个任务。
- 任务记录引用同一任务的交付物和证据。Agent 回复、Git 快照、工作台针对交付版本实际执行的测试分别展示。设计、实现、验证和委托时机由原生 Agent 决定。
- 新记录使用现有 SQLite Task 数据和不可变产物。每次保存同时记录修订号与事件。当前轮的负责人使用本地 MCP `status` 读取记录，使用 `checkpoint` 更新。过期运行和协作者不能修改负责人的记录。历史任务延用原来的任务、消息和交付记录。

## 验收

| 检查 | 结果 |
| --- | --- |
| Python、JavaScript、Ruff | [172 项 Python](../artifacts/task-continuity-2026-11-15/pytest.log)、[18 项 JavaScript](../artifacts/task-continuity-2026-11-15/frontend-tests.log)，Ruff 和差异检查通过 |
| Chrome 与 WebKit | [界面回归](../artifacts/task-continuity-2026-11-15/interaction-results-chrome-webkit.json)。深浅主题、多轮结果、失败与部分交付、并行、待确认和小窗口。推送 35 条工具活动时保留草稿、焦点、光标选区和阅读位置。交付状态图标未被替换 |
| Runtime 与账号交互 | [WebKit 回归](../artifacts/task-continuity-2026-11-15/runtime-ui-results.json)。模型、Fast、分工、冲突校验、权限请求与真实 Git Diff |
| 用户原有三轮任务 | [只读副本结果](../artifacts/task-continuity-2026-11-15/historical-result.json)。三轮结果可回看。两次有记录的运行合计 255,070 输入 Token、214,573 输出 Token。首次完整交付对应运行 11 分 32 秒 |
| macOS 打包 | [打包检查](../artifacts/task-continuity-2026-11-15/bundle-check.log)。签名、资源一致性、本地服务和目标检查点经过打包后验证 |

新建的 SQLite outbox 回归通过 macOS App 自带后端执行了两次原生运行。Codex Terra High 修复账号隔离，保存决策与崩溃恢复待办。第一轮修复通过 4 项验证，任务仍显示有未完事项。DeepSeek 依据同一任务记录在新会话接手，找到先前只保存在记录中的接续标记，补齐发送失败与重启恢复。Plypath 对最终交付提交重新运行全部 8 项测试并通过，任务在显式确认前保持已交付。原生服务没有返回账单金额。两个执行阶段目标不同，耗时仅用于记录。详见 [原生运行与验证证据](../artifacts/task-continuity-2026-11-15/native-continuity-result.json)。

## 实际界面

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| macOS 新建任务 | [新建任务](../artifacts/task-continuity-2026-11-15/native-new.jpg) | [新建任务](../artifacts/task-continuity-2026-11-15/webkit-new-dark.png) |
| 实际任务运行与接续 | [运行中](../artifacts/task-continuity-2026-11-15/native-running-light.jpg) | [本轮回复](../artifacts/task-continuity-2026-11-15/native-final-reply-dark.jpg) |
| 目标与进展 | [真实目标记录](../artifacts/task-continuity-2026-11-15/native-goal-record-light.jpg) | [未完事项](../artifacts/task-continuity-2026-11-15/webkit-unfinished-dark.png) |
| 多 Agent 并行 | [并行](../artifacts/task-continuity-2026-11-15/webkit-parallel-light.png) | [并行](../artifacts/task-continuity-2026-11-15/webkit-parallel-dark.png) |
| 等待人工、交付与 Diff | [待确认](../artifacts/task-continuity-2026-11-15/webkit-waiting-light.png)、[桌面交付](../artifacts/task-continuity-2026-11-15/native-final-deliverables-light.jpg)、[桌面 Diff](../artifacts/task-continuity-2026-11-15/native-final-diff-light.jpg) | [待确认](../artifacts/task-continuity-2026-11-15/webkit-waiting-dark.png)、[Diff](../artifacts/task-continuity-2026-11-15/diff-dark.png) |
| 窄窗口运行配置 | [紧凑任务页](../artifacts/task-continuity-2026-11-15/webkit-compact-followup-light.png) | [桌面配置](../artifacts/task-continuity-2026-11-15/native-run-configuration-dark.jpg)、[750 × 520](../artifacts/task-continuity-2026-11-15/webkit-configuration-750.png) |

正常启动使用 `~/Applications/Plypath.app` 或已配置的 IDE 启动按钮。开发构建使用 `./scripts/build-macos-app.sh`。本地 UI 回归使用 `scripts/check-workspace-ui.mjs`，通过 `PLYPATH_PLAYWRIGHT_MODULE` 配置 Playwright。

已安装 0.3.0 至 `~/Applications/Plypath.app`。安装文件与构建一致，旧版留有备份，原任务状态保留。见 [安装记录](../artifacts/task-continuity-2026-11-15/installation-result.json) 和 [安装后界面验证](../artifacts/task-continuity-2026-11-15/installed-native-result.json)。
