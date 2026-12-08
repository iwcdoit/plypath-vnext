"""Free MCP initialize/tools-list checks. Never calls a business tool."""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


async def probe(name):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(ROOT / "plypath/mcp_forward.py"),
        "--source",
        str(Path.home() / ".codex/config.toml"),
        "--server",
        name,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stderr = asyncio.create_task(process.stderr.read())

    async def exchange(message):
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()
        while line := await process.stdout.readline():
            response = json.loads(line)
            if response.get("id") == message.get("id"):
                return response
        raise RuntimeError("server_closed")

    try:
        initialized = await asyncio.wait_for(
            exchange(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "plypath-free-tools-probe", "version": "1"},
                    },
                }
            ),
            25,
        )
        if "error" in initialized:
            return {"name": name, "state": "initialize_failed"}
        process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        await process.stdin.drain()
        listed = await asyncio.wait_for(
            exchange({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}), 25
        )
        tools = listed.get("result", {}).get("tools", [])
        return {
            "name": name,
            "state": "listed" if "result" in listed else "list_failed",
            "tools": [t["name"] for t in tools],
            "count": len(tools),
            "business_calls": 0,
        }
    except (TimeoutError, OSError, ValueError, RuntimeError) as exc:
        return {"name": name, "state": "failed", "reason": type(exc).__name__, "business_calls": 0}
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()
        await stderr


async def main():
    manifest = json.loads((Path.home() / ".dsh/plypath-codex-sync/manifest.json").read_text())
    result = await asyncio.gather(*(probe(name) for name in manifest["enabled_servers"]))
    output = ROOT / "artifacts/real-e2e/2026-11-13-deepseek/tool-list-probes.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
