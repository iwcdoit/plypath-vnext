# Plypath vNext

[English](README.md) | 简体中文

**轻量、模型中立的本地多 Agent 协作枢纽与工程工作台。**

Plypath 让任意本机原生 Coding CLI（**Codex**、**Claude Code**、**DeepSeek Harness**、**Antigravity CLI (`agy`)**、**Gemini CLI** 及标准 **ACP v1** 运行时）都可以随时充当“大脑”或“手脚”——框架不束缚模型，而是以极简提示词、被动熔断路由与双层只读隔离，将每个模型的原生能力发挥到极致。

---

## 核心特性

- **流动大脑 & 多 CLI 统一枢纽**：自由切换 Codex、Claude Code、DeepSeek Harness（`dsh`）、Antigravity CLI（`agy`）、Gemini CLI、OpenCode、Cursor、Qoder 与通用 ACP 运行时。完全复用各 CLI 原生登录与配置，绝不读取、复制或保存认证材料。
- **排查双版本 + 可插拔轻量模式**：
  - **`quick_triage`（急查 · 着急版）**：结论先行（首段 1–3 句直接定性）+ 1–3 条最直接的一手证据 + **拿到决定性证据立即早停**，禁止面面俱到全仓扫一遍；默认原地只读、零 Worktree、低延迟推理。
  - **`investigate`（排查 · 常规版）**：系统拆解假设、交叉核对日志/数据/源码、收敛完整根因与影响面，可按需并行委派协作者核对。
  - **`balanced`（原生 · 默认）**：极简提示词注入，不附加冗余框架流程，100% 释放模型原生能力。
  - **`exec_plan`（执行 · 大脑派活）**：上游大脑定好方案后，交给高行动力 CLI 严格按范围改码与跑测试，不发散讨论架构。
  - **`systemic`（系统 · 长程交付）**：保留目标记忆（`checkpoint`）、自动接续与多仓库集成交付。
  - 支持在 `~/.plypath-vnext/modes/<mode>.md` 放置自定义 Markdown 热覆盖任意模式提示词。
- **无头 CLI & 通用 MCP 枢纽**：
  - `plypath run`：终端一键无头直跑，只读模式直接在目标目录原地运行（**零 Worktree、零 `.git` 副作用**），支持 `--resume <session_ref>` 沿用原生会话无缝深挖。
  - `plypath mcp`：标准 stdio MCP Server，暴露 `plypath_agents`、`plypath_modes`、`plypath_run`、`plypath_resume` 4 个工具，可挂入 Antigravity、Claude Code、Codex、DeepSeek Harness 任意一端，实现“任意宿主做大脑、统一调度其他本地 CLI 做手脚”。
- **被动 TTL 熔断缓存（零启动探活）**：运行前无需反复探测；真实调用遇到 403/401/认证异常自动冷却 **7 天**，遇到 429/额度受限自动冷却 **60 分钟**（保存在 `~/.plypath-vnext/health.json`），后续自动毫秒级跳过故障通道并在输出头部明示原因与剩余冷却时间。
- **SQLite 单一状态源 & 多仓库隔离工作台**：
  - SQLite WAL 事务与单调事件流；并行写入严格隔离在独立 Git worktree，交付绑定不可变提交、可视化 Diff 与隔离沙箱验证。
  - 同时提供浏览器工作台（`./run.sh`）与原生 macOS 桌面应用（`./scripts/build-macos-app.sh`）。

---

## 快速上手

### 环境要求

- **Python 3.11+**、**Git**、推荐使用 **uv**
- **Node.js 20.19+ / 22.12+**（仅构建前端工作台时需要）
- 本机已安装并登录至少一个原生 CLI（`codex`、`claude`、`dsh`、`agy`、`gemini` 等）

### 1. 终端无头直跑（急查日志 / 定向执行最高效）

```bash
# 检查本机 CLI 与冷却状态（不调用模型）
uv run plypath doctor
uv run plypath modes

# 排查 · 着急版（结论先行、拿到决定性证据即早停、零 Worktree 只读）
uv run plypath run --mode quick --agent auto --cwd /path/to/repo "急查：订单结账接口为什么超时？"

# 排查 · 常规版（系统拆假设、收敛完整根因与影响面）
uv run plypath run --mode investigate --agent dsh --cwd /path/to/repo "完整排查支付回调重试链路与影响范围"

# 大脑定好方案 -> 派强行动力 CLI 显式授权改码并跑单测
uv run plypath run --mode exec --agent codex --write --cwd /path/to/repo "按方案修复 auth.py 并运行 pytest"

# 急查拿到初判后，沿用同一原生会话继续深挖
uv run plypath run --agent dsh --resume <session_ref> --cwd /path/to/repo "顺着刚才的日志继续查下游回调"

# 账号恢复后一键清空被动熔断缓存
uv run plypath doctor --reset-health
```

### 2. 作为通用 MCP 枢纽挂载到任意宿主（Antigravity / Claude / Codex / DSH）

在宿主 MCP 配置文件中加入：

```json
{
  "mcpServers": {
    "plypath": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/plypath-vnext", "plypath", "mcp"]
    }
  }
}
```

### 3. 启动 Web 工作台或打包 macOS 桌面版

```bash
# 启动本地 Web 工作台（默认 http://127.0.0.1:8787）
./run.sh

# 构建独立 macOS 桌面应用（产出 dist/Plypath.app）
./scripts/build-macos-app.sh
```

---

## 目录结构

```text
plypath/
  modes.py        可插拔轻量执行模式与自定义 Markdown 覆写
  health.py       被动 TTL 熔断缓存（health.json）
  headless.py     无头极速直跑引擎（零 Worktree 只读、自动降级与会话续聊）
  mcp_server.py   标准 stdio MCP 枢纽（供任意宿主调度本机多 CLI）
  adapters/       Codex / Claude Code / DeepSeek Harness / Antigravity (agy) / Gemini / ACP v1 适配层
  context.py      按模式最小化上下文组装
  kernel.py       Task / Run / Delegation / Deliverable / HumanAction 状态机
  runtime.py      异步子进程调度器与本地协作 RPC 桥
  workspace.py    Git worktree 隔离、提交检查点、集成预检与 macOS 只读沙箱
  store.py        SQLite WAL 事务存储与事件日志
  api.py          本地 FastAPI / SSE 接口
frontend/         React 19 + TypeScript + Vite + Radix 工作台界面
desktop/          macOS AppKit + WKWebView 原生外壳
```

---

## 本地回归测试

```bash
uv run --extra dev ruff check .
uv run --extra dev pytest
node --test tests/progress.test.mjs tests/turns.test.mjs
```

## 安全与边界

- **原生凭据零接触**：不读取、复制或保存任何 CLI 认证令牌或 API Key。
- **双层只读隔离**：只读执行结合各 CLI 原生只读参数/工具白名单与 macOS `sandbox-exec`（仅封禁目标仓库写权限，放行 CLI 缓存与 `/tmp`）。
- **人工确认护栏**：本地分支合并、远端推送及外部写操作均需明确人工确认，并绑定不可变 Git 提交。
- **不伪造验证证据**：模型文本自述不替代机器验证状态；未运行测试标 `not_run`，未知用量/费用保持 `null`。
