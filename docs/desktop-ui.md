# Plypath 桌面界面设计与验收

当前 0.5.0 的图片缩略图、真实剪贴板、文档与源码 Diff、目标分支及冲突编辑的实际桌面截图见 [审阅与附件](review-and-attachments-2026-11-16.md)。工作台使用 React / TypeScript / Vite 与 Radix，组件体系与 Design Tokens 见 [工作台改造](react-workbench-2026-11-15.md)。本页以下保留早期原生 JavaScript 界面的设计与验收记录。

2026-11-16 更新「Agent 组合」。首屏选择负责人和按需协作或独立执行，默认按需协作、所有可用协作者、并行上限 2、首选由负责人选择。职责和指定分工在有摘要的「协作者与分工」中展开，偏好组合独立展开保存和应用。独立执行时保留协作者设置，已有「必须」分工需先调整才能切换为独立执行。负责人和协作者的模型统一在输入区「模型配置」中设置，切换负责人时同步清除原负责人的模型覆盖，切换 Runtime 时恢复原生加速设置。

协作者范围提供「所有可用协作者」和「仅限所选协作者」。历史组合的优先名单继续保留，可在展开区查看和调整。限定范围时首选和新增分工仅使用该范围内的协作者，已有不匹配配置会明确提示。浮层标题和关闭按钮固定，内容单独滚动。已在真实 App 检查深浅主题、模型同步和 780×560 窗口，在 Chrome 与 WebKit 检查保存组合、新建、旧任务追问及中断接续，测试使用独立样例数据，真实模型调用为 0。见 [浅色截图](../artifacts/agent-combination-2026-11-16/macos-combination-light.png)、[深色截图](../artifacts/agent-combination-2026-11-16/macos-combination-dark.png)、[小窗口滚动](../artifacts/agent-combination-2026-11-16/macos-combination-780-scroll.png)和[交互验证记录](../artifacts/agent-combination-2026-11-16/interaction-results.json)。

用户已确认采用当前黑白方案。界面已接入正式开发分支，macOS 桌面应用已构建并安装至 `~/Applications/Plypath.app`。已有 PyCharm 启动按钮打开该路径。

2026-11-14 补充：任务页新增持续可见的当前操作、耗时、最近活动与交付提示；最近四次工具活动直接呈现，失败和未返回分别计数。后台失联显示状态待确认并保留最后记录，同时修复桌面访问日志写满启动管道导致的后台阻塞。最新验证为 126 项 Python、9 项进度逻辑测试，以及深浅主题交互和打包压力检查，详见 [任务进度修复](task-progress.md)。

## 产品结构

工作区保留常驻项目与任务导航，以对话为默认工作面。新建任务在主区直接输入目标，项目和负责人置于输入框工具栏，工作区权限、协作偏好、调用上限和余额授权在设置摘要中展开。既有任务通过现有接口创建和接续。

有委托时展示 Agent 协作。宽窗口放在右侧，紧凑窗口采用可展开摘要。协作者展示原始目标、状态、实际运行时间与结果采纳情况。

任务头部持续显示状态、负责人、工作范围和调用次数。等待人工时，将明确的提交、目标分支和确认按钮放到对话上方。交付页按版本展示文件、Diff、测试、构建和执行证据，标明修复前基线，方便追溯验证对象。底层工具事件默认折叠。

## 设计系统

| 项目 | 规格 |
| --- | --- |
| 字体 | macOS 系统字体优先，中文 PingFang SC，代码 SF Mono / Menlo |
| 字号 | 正文 13px，常规操作 12px，元信息 10–11px，任务标题 21px，新建标题 27px |
| 阅读 | 正文行高 1.85，消息内容最大宽度 810px，代码块保留横向滚动 |
| 布局 | 常规侧栏 244px，详情容器最大 1116px，大窗口最大 1150px |
| 间距 | 以 4px 为主要步长，常规内容区左右 42px，紧凑窗口逐步降到 28 / 22 / 20px |
| 圆角 | 控件 5–6px，输入区 10px，对话框 11px |
| 浅色背景 | 主区 `#fcfcfb`，侧栏 `#f1f1ef`，浮层 `#ffffff` |
| 浅色文字 | 主文字 `#25262b`，次文字 `#62646b`，辅助文字 `#64666e` |
| 深色背景 | 主区 `#1b1c1f`，侧栏 `#151618`，输入及浮层 `#222327` |
| 深色文字 | 主文字 `#e5e6e9`，次文字 `#adafb8`，辅助文字 `#9699a4` |
| 主色 | 浅色 `#5c5ac5`，深色 `#a39aec`，用于主要动作、焦点和选中指示 |
| 状态 | 紫色运行，琥珀色等待确认，绿色交付或通过，红色失败或中断，同时配合图形与文字 |
| 分隔 | 1px 低对比边框，阴影用于浮层 |
| 反馈 | Hover、键盘焦点、禁用、提交中、Toast、空内容、连接失败 |
| 动效 | 控件状态 140ms，支持减少动态效果偏好 |
| 主题 | 浅色、深色、跟随系统，持久化选择，在样式加载前应用主题，桌面版使用原生偏好跨端口与重启保存 |

页面沿用桌面应用已有的原生窗口。界面内保留项目和分支导航，适配桌面窗口的最小可用尺寸。

## 参考与实际依赖

交互参考 shadcn/ui 的侧栏、输入区与渐进式设置，参考 Primer 的语义色和状态表达，实际使用 Lucide 的功能图标。原生 HTML、CSS、JavaScript 与 `<dialog>` 承载界面，配合现有 WKWebView 与本地 FastAPI 服务。

- [shadcn/ui GitHub](https://github.com/shadcn-ui/ui)
- [shadcn/ui 输入区](https://ui.shadcn.com/docs/ai-elements/base/prompt-input)
- [Primer primitives GitHub](https://github.com/primer/primitives)
- [Primer 色彩使用规则](https://primer.style/product/getting-started/foundations/color-usage/)
- [Radix 对话框的交互与焦点设计参考](https://github.com/radix-ui/website/blob/main/data/primitives/docs/components/dialog.mdx)
- [Lucide GitHub](https://github.com/lucide-icons/lucide)

实际本地静态依赖为 Lucide Static 1.72.0、Marked 18.2.0、DOMPurify 3.4.17。库文件和许可证随源码保存，运行时从本地服务加载。Markdown 中的原始 HTML 作为文本处理，并经过 DOMPurify。Diff 和执行输出按文本展示。

## 交互边界

任务创建、补充指令、停止、接续、负责人切换、调用上限、余额授权、原生会话选择、交付确认、合并确认、Agent 环境检查、配置保存和 macOS 项目选择器都使用现有接口。合并请求继续携带 `expected_commit`。

SSE 更新保留展开状态、阅读位置与任务草稿。支持 ⌘K 新建任务、⌘Enter 提交，页签支持左右键与 Home / End，对话框支持 Escape 与原生焦点约束。

本轮验证环境使用临时 Git 仓库与独立 SQLite。模型执行关闭，Agent 文本与协作状态是可重复的场景样例。Diff 来自实际 Git 提交，本地测试及基线输出由既有验证接口真实执行。

## 截图索引

| 状态 | 浅色 | 深色 |
| --- | --- | --- |
| 主要任务对话 | [任务对话](../artifacts/ui-acceptance/2026-11-13/01-conversation-light.png) | [任务对话](../artifacts/ui-acceptance/2026-11-13/02-conversation-dark.png) |
| 新建任务 | [新建任务](../artifacts/ui-acceptance/2026-11-13/09-new-task-light.png) | [新建任务](../artifacts/ui-acceptance/2026-11-13/08-new-task-dark.png) |
| 并行协作 | [桌面协作](../artifacts/ui-acceptance/2026-11-13/15-collaboration-light.png) | [桌面协作](../artifacts/ui-acceptance/2026-11-13/03-collaboration-dark.png) |
| 等待人工 | [待确认](../artifacts/ui-acceptance/2026-11-13/04-waiting-light.png) | [待确认](../artifacts/ui-acceptance/2026-11-13/14-waiting-dark.png) |
| 交付物 | [交付物](../artifacts/ui-acceptance/2026-11-13/05-delivery-light.png) | [交付物](../artifacts/ui-acceptance/2026-11-13/06-delivery-dark.png) |
| Diff | [Diff](../artifacts/ui-acceptance/2026-11-13/16-diff-light.png) | [Diff](../artifacts/ui-acceptance/2026-11-13/07-diff-dark.png) |
| 失败 | [失败状态](../artifacts/ui-acceptance/2026-11-13/10-failure-light.png) | 使用主题变量适配 |

额外检查 [750×520 桌面最小窗口](../artifacts/ui-acceptance/2026-11-13/webkit-minimum-desktop.png)、[480×760 窄窗口](../artifacts/ui-acceptance/2026-11-13/webkit-narrow.png)、[1680×1050 大窗口](../artifacts/ui-acceptance/2026-11-13/webkit-large.png)。

原有后端回归为 97 passed，Ruff 与 JavaScript 语法检查通过。设计阶段 Chrome 与 WebKit 各通过 19 项交互检查，深浅主题共 12 个状态快照的 axe 扫描未报告所选规则违规。完整记录见 [验收结果](../artifacts/ui-acceptance/2026-11-13/verification.md)。原生桌面窗口已实际验证项目选择器回填、浅色与深色显示、标题栏同步，以及关闭重开后恢复深色选择。实际窗口截图见 [浅色](../artifacts/ui-acceptance/2026-11-13/desktop-light.png) 与 [深色](../artifacts/ui-acceptance/2026-11-13/desktop-dark.png)。
