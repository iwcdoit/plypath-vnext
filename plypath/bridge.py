"""Additive MCP stdio server; no model calls, credentials or approval authority."""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path

TOOLS = [
    {"name": "attachments", "description": "列出当前任务中用户提供的附件，所有 Runtime 共享相同原文件。", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "read_attachment", "description": "读取用户附件。图片/PDF页面/视频选定帧以 MCP image 返回，Office 与文本文件返回可分页文本；原文件保留。自主选择 page_index（从0起）或 frame_seconds 继续取证，不把单帧当作完整视频结论。", "inputSchema": {"type": "object", "required": ["attachment_id"], "additionalProperties": False,
        "properties": {"attachment_id": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
            "page_index": {"type": "integer", "minimum": 0}, "frame_seconds": {"type": "number", "minimum": 0}}}},
    {
        "name": "delegate",
        "description": "委托完整且可独立推进的子问题，立即返回，父任务可以继续。无需为小任务委托。",
        "inputSchema": {
            "type": "object",
            "required": ["request_id", "objective", "target_profile"],
            "additionalProperties": False,
            "properties": {
                "request_id": {"type": "string", "minLength": 1, "maxLength": 200},
                "objective": {"type": "string", "minLength": 1},
                "target_profile": {"type": "string"},
                "instruction_epoch": {"type": "integer"},
                "workspace_mode": {"enum": ["read_only", "isolated_write"], "default": "read_only"},
                "purpose": {"enum": ["engineering", "independent_review"]},
                "context_refs": {"type": "array", "items": {"type": "string"}},
                "depends_on": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "status",
        "description": "读取当前任务 goal_state、真实委托状态与调用上限，不触发运行。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "result",
        "description": "读取结果及完整产物引用。处理后明确 disposition 和 reason，记录采纳情况。",
        "inputSchema": {
            "type": "object",
            "required": ["delegation_id"],
            "additionalProperties": False,
            "properties": {
                "delegation_id": {"type": "string"},
                "disposition": {"enum": ["adopted", "partially_adopted", "rejected"]},
                "reason": {"type": "string"},
            },
        },
    },
    {
        "name": "cancel",
        "description": "取消某个委托，保留已经产生的成果。",
        "inputSchema": {
            "type": "object",
            "required": ["delegation_id"],
            "additionalProperties": False,
            "properties": {"delegation_id": {"type": "string"}},
        },
    },
]
# Keep the stdio process stdlib-only. The server validates the same bounded fields.
REFERENCE_LIST = {"type": "array", "items": {"type": "string"}, "maxItems": 30}
ITEM_PROPERTIES = {
    "id": {"type": "string", "minLength": 1, "maxLength": 100},
    "title": {"type": "string", "minLength": 1, "maxLength": 2000},
    "evidence_refs": REFERENCE_LIST,
}
TOOLS.append({
    "name": "checkpoint",
    "description": "当前负责人按需保存整体目标、完成条件、决策、进展与未完事项。先用 status 读取 goal_state.revision；不安排步骤，不结束任务，不增加审核。",
    "inputSchema": {
        "type": "object", "required": ["expected_revision"], "additionalProperties": False,
        "properties": {
            "expected_revision": {"type": "integer", "minimum": 0},
            "objective": {"type": "string", "minLength": 1, "maxLength": 10000},
            "progress": {"type": "string", "maxLength": 10000},
            "decisions": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 2000}, "maxItems": 50},
            "pending_work": {"type": "array", "maxItems": 100, "items": {
                "type": "object", "required": ["id", "title"], "additionalProperties": False,
                "properties": {**ITEM_PROPERTIES, "state": {"enum": ["open", "blocked", "resolved"]},
                               "required": {"type": "boolean"}},
            }},
            "acceptance": {"type": "array", "maxItems": 100, "items": {
                "type": "object", "required": ["id", "title"], "additionalProperties": False,
                "properties": ITEM_PROPERTIES,
            }},
            "next_steps": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 2000}, "maxItems": 30},
            "continuation": {"enum": ["continue", "wait_user", "finished"], "description": "本次结束时：仍有可自主执行工作、必须等待用户、或当前要求已完成。"},
            "continuation_reason": {"type": "string", "maxLength": 2000},
        },
    },
})


def command() -> list[str]:
    """Build the stdio command for both Python and the bundled desktop runtime."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--plypath-bridge"]
    return [sys.executable, str(Path(__file__).resolve())]


def rpc(name: str, arguments: dict) -> dict:
    payload = {"token": os.environ["PLYPATH_RPC_TOKEN"], "method": name, "arguments": arguments}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(30)
        client.connect(os.environ["PLYPATH_RPC_SOCKET"])
        client.sendall(json.dumps(payload).encode() + b"\n")
        with client.makefile("rb") as stream:
            return json.loads(stream.readline(4 * 1024 * 1024))


def main():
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
                    "serverInfo": {"name": "plypath", "version": "0.5.1"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request["params"]
                response = rpc(params["name"], params.get("arguments", {}))
                result = {
                    "content": response.get("_mcp_content") or [{"type": "text", "text": json.dumps(response, ensure_ascii=False)}],
                    "isError": response.get("error") is not None,
                }
            else:
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "error": {"code": -32601, "message": "Method not found"},
                        }
                    ),
                    flush=True,
                )
                continue
            print(
                json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}, ensure_ascii=False),
                flush=True,
            )
        except Exception:
            print(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32603, "message": "Local collaboration bridge failed"},
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
