# Plypath vNext

English | [简体中文](README.zh-CN.md)

**A lightweight, model-neutral local multi-agent hub and engineering workbench for native coding CLIs.**

Plypath lets you treat any native coding CLI (**Codex**, **Claude Code**, **DeepSeek Harness**, **Antigravity CLI (`agy`)**, **Gemini CLI**, or any **ACP v1** runtime) as a fluid "brain" or "hands"—amplifying each model's native strengths instead of wrapping it in a rigid framework.

---

## Key Capabilities

- **Fluid Brain & Native CLI Hub**: Seamlessly switch between Codex, Claude Code, DeepSeek Harness (`dsh`), Antigravity CLI (`agy`), Gemini CLI, OpenCode, Cursor, Qoder, and generic ACP runtimes. Plypath never copies or stores your credentials—it uses each CLI's native login directly.
- **Two Dedicated Investigation Modes + Pluggable Prompts**:
  - **`quick_triage` (Urgent Triage)**: Verdict-first (1–3 sentences upfront), 1–3 direct primary evidences, explicit early-stop once decisive evidence is found—no over-broad scanning. Runs in-place read-only with zero worktrees and low-latency reasoning.
  - **`investigate` (Standard Investigation)**: Structured hypothesis decomposition, cross-checking logs/data/code, full root-cause & blast-radius convergence, with optional parallel delegation.
  - **`balanced` (Native Default)**: Minimal prompt injection so native models operate at full strength without framework ceremony.
  - **`exec_plan` (Directed Execution)**: Designed for handing a finalized plan from your current brain to a high-execution CLI for scoped implementation and testing.
  - **`systemic` (Long-Horizon Delivery)**: Durable goal checkpoints, multi-round auto-continuation, and multi-repository integration.
  - Override any mode prompt by placing a Markdown file at `~/.plypath-vnext/modes/<mode>.md`.
- **Headless CLI & Universal MCP Hub**:
  - `plypath run`: One-shot headless execution with zero-worktree read-only isolation (macOS `sandbox-exec` + native CLI sandboxes) and `--resume <session_ref>` for seamless follow-up deep dives.
  - `plypath mcp`: Standard stdio MCP server exposing `plypath_agents`, `plypath_modes`, `plypath_run`, and `plypath_resume` so any host (Antigravity, Claude Code, Codex, DeepSeek Harness) can orchestrate your other local CLIs.
- **Passive TTL Circuit Breaker**: Zero startup probing overhead. Auth/403/billing errors cool down for 7 days and 429/quota errors cool down for 60 minutes in `~/.plypath-vnext/health.json`, automatically routing around unhealthy channels and clearly reporting skipped channels with remaining TTL.
- **SQLite-Backed Workbench & Multi-Repo Isolation**:
  - Single-source-of-truth SQLite WAL state with transactional events.
  - Parallel writers run in isolated Git worktrees; immutable Git commit deliverables, visual diffs, conflict preparation, and isolated macOS sandbox test verification.
  - Available as a browser workbench (`./run.sh`) or native macOS desktop app (`./scripts/build-macos-app.sh`).

---

## Quick Start

### Prerequisites

- **Python 3.11+**, **Git**, **uv** (recommended)
- **Node.js 20.19+ / 22.12+** (only needed when building the React web workbench)
- One or more native CLIs installed and signed in (`codex`, `claude`, `dsh`, `agy`, `gemini`, etc.)

### 1. Headless CLI (Fastest for Daily Debugging & Execution)

```bash
# Check installed CLIs and cooldown status (zero model calls)
uv run plypath doctor
uv run plypath modes

# Urgent investigation (verdict-first, early-stop, zero-worktree read-only)
uv run plypath run --mode quick --agent auto --cwd /path/to/repo "Why is order checkout timing out?"

# Standard investigation (full root cause & impact analysis)
uv run plypath run --mode investigate --agent dsh --cwd /path/to/repo "Trace the payment callback retry path"

# Hand a finalized plan to a strong executor with explicit write permission
uv run plypath run --mode exec --agent codex --write --cwd /path/to/repo "Implement the fix in auth.py and run pytest"

# Resume the exact native session for a deeper follow-up
uv run plypath run --agent dsh --resume <session_ref> --cwd /path/to/repo "Dig deeper into the downstream timeout"

# Reset passive cooldown cache after fixing an account/CLI issue
uv run plypath doctor --reset-health
```

### 2. Universal MCP Server (Let Any Host Orchestrate Other CLIs)

Register `plypath mcp` in your host's MCP configuration (e.g., Antigravity, Claude Code, Codex, or DeepSeek Harness):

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

### 3. Web Workbench & macOS Desktop App

```bash
# Start the local web workbench at http://127.0.0.1:8787
./run.sh

# Or build the standalone macOS desktop app (dist/Plypath.app)
./scripts/build-macos-app.sh
```

---

## Project Structure

```text
plypath/
  modes.py        Pluggable lightweight execution modes & Markdown overrides
  health.py       Passive TTL circuit breaker (health.json)
  headless.py     Zero-worktree headless runner with auto-fallback & session resume
  mcp_server.py   Stdio MCP hub exposing local CLIs to any host
  adapters/       Thin adapters for Codex, Claude Code, DeepSeek Harness, Antigravity (agy), Gemini, and ACP v1
  context.py      Minimal mode-driven context assembly
  kernel.py       Task, Run, Delegation, Deliverable, and HumanAction state machine
  runtime.py      Async subprocess dispatcher & local collaboration RPC bridge
  workspace.py    Git worktree isolation, checkpoints, integration preflight & macOS sandbox
  store.py        SQLite WAL transactional state & event log
  api.py          Local FastAPI / SSE server
frontend/         React 19 + TypeScript + Vite + Radix workbench UI
desktop/          Native macOS AppKit + WKWebView wrapper
```

---

## Local Verification

```bash
uv run --extra dev ruff check .
uv run --extra dev pytest
node --test tests/progress.test.mjs tests/turns.test.mjs
```

## Security & Boundaries

- **Credentials stay native**: Plypath never reads, copies, or persists CLI authentication tokens or API keys.
- **Defense-in-depth read-only**: Read-only runs combine each CLI's native read-only flags / tool allowlists with macOS `sandbox-exec` denying writes on target repository paths.
- **Explicit human gates**: Local branch merges, remote pushes, and external side effects require explicit user action and immutable commit bindings.
- **No forged evidence**: Agent prose never overrides machine verification state; unexecuted checks remain `not_run`, and unknown billing/usage stays `null`.
