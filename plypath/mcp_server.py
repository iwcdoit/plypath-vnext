"""Stdio MCP server exposing Plypath's fluid-brain multi-CLI hub to any host (Antigravity, Claude, Codex, DSH)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from . import __version__, headless, modes
from .domain import DomainError

TOOLS = [
    {
        "name": "plypath_agents",
        "description": "查看本机已安装的原生 CLI（codex / dsh / agy / claude / gemini）及被动健康熔断状态，零探活开销。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "plypath_modes",
        "description": "列出 Plypath 支持的所有轻量执行模式（含急查版 quick_triage、常规排查版 investigate、定向执行 exec_plan 等）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "plypath_run",
        "description": (
            "调度任意本机原生 CLI（codex / dsh / agy / claude / gemini / auto）执行任务。"
            "排查任务区分 quick_triage（着急版：结论先行、拿到决定性证据即早停、零Worktree只读）"
            "和 investigate（常规版：拆假设、完整证据链收敛、零Worktree只读）；"
            "大脑已定方案需强行动力落地时使用 exec_plan + write=true。"
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task"],
            "additionalProperties": False,
            "properties": {
                "task": {"type": "string", "minLength": 1, "description": "清晰的任务要求或排查问题"},
                "cwd": {"type": "string", "default": ".", "description": "目标仓库或工作目录路径"},
                "agent": {
                    "type": "string",
                    "enum": ["auto", "codex", "dsh", "agy", "claude", "gemini"],
                    "default": "auto",
                    "description": "指定执行 CLI，默认 auto 按健康熔断状态自动路由",
                },
                "mode": {
                    "type": "string",
                    "enum": ["quick_triage", "investigate", "balanced", "exec_plan", "systemic"],
                    "default": "quick_triage",
                    "description": "执行模式：急查(quick_triage) / 常规排查(investigate) / 原生(balanced) / 方案执行(exec_plan)",
                },
                "write": {"type": "boolean", "default": False, "description": "是否允许修改文件（默认只读）"},
                "model": {"type": "string", "description": "可选：覆盖模型 ID"},
                "reasoning_effort": {"type": "string", "description": "可选：覆盖推理强度（如 low / medium / high）"},
                "no_mcp": {"type": "boolean", "default": False, "description": "是否禁用子进程外部无关 MCP 以加速冷启动"},
                "timeout": {"type": "integer", "minimum": 10, "maximum": 600, "default": 180},
            },
        },
    },
    {
        "name": "plypath_resume",
        "description": "沿用上一次 plypath_run 返回的 session_ref 继续在同一原生会话追问或深挖（适合急查后继续深挖）。",
        "inputSchema": {
            "type": "object",
            "required": ["agent", "session_ref", "task"],
            "additionalProperties": False,
            "properties": {
                "agent": {"type": "string", "enum": ["codex", "dsh", "agy", "claude", "gemini"]},
                "session_ref": {"type": "string", "minLength": 1},
                "task": {"type": "string", "minLength": 1},
                "cwd": {"type": "string", "default": "."},
                "write": {"type": "boolean", "default": False},
                "timeout": {"type": "integer", "minimum": 10, "maximum": 600, "default": 180},
            },
        },
    },
]


def handle_tool_call(name: str, arguments: dict, data_dir: Path) -> tuple[dict, bool]:
    try:
        if name == "plypath_agents":
            return {"agents": headless.agent_inventory(data_dir)}, False
        if name == "plypath_modes":
            return {"modes": modes.list_modes(data_dir)}, False
        if name == "plypath_run":
            result = asyncio.run(
                headless.run_headless(
                    arguments["task"],
                    cwd=arguments.get("cwd", "."),
                    agent=arguments.get("agent", "auto"),
                    mode=arguments.get("mode", "quick_triage"),
                    write=bool(arguments.get("write", False)),
                    model=arguments.get("model"),
                    reasoning_effort=arguments.get("reasoning_effort"),
                    no_mcp=bool(arguments.get("no_mcp", False)),
                    timeout=int(arguments.get("timeout", 180)),
                    data_dir=data_dir,
                )
            )
            return result, result["status"] != "ok"
        if name == "plypath_resume":
            result = asyncio.run(
                headless.run_headless(
                    arguments["task"],
                    cwd=arguments.get("cwd", "."),
                    agent=arguments["agent"],
                    mode="balanced",
                    write=bool(arguments.get("write", False)),
                    session_ref=arguments["session_ref"],
                    timeout=int(arguments.get("timeout", 180)),
                    data_dir=data_dir,
                )
            )
            return result, result["status"] != "ok"
        return {"error": "unknown_tool", "message": f"未知工具：{name}"}, True
    except DomainError as exc:
        return {"error": exc.code, "message": exc.message}, True
    except Exception as exc:
        return {"error": "runtime_error", "message": str(exc)}, True


def serve_stdio(data_dir: Path | None = None) -> int:
    resolved_dir = (data_dir or Path.home() / ".plypath-vnext").expanduser().resolve()
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            method = request.get("method")
            if request_id is None:
                continue
            if method == "initialize":
                result = {
                    "protocolVersion": request.get("params", {}).get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "plypath-hub", "version": __version__},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request["params"]
                payload, is_err = handle_tool_call(params["name"], params.get("arguments") or {}, resolved_dir)
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": is_err,
                }
            else:
                print(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}}
                    ),
                    flush=True,
                )
                continue
            print(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}, ensure_ascii=False), flush=True)
        except Exception:
            print(
                json.dumps(
                    {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": "Plypath MCP error"}}
                ),
                flush=True,
            )
    return 0
