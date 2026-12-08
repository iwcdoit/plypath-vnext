"""Subprocess/transaction contract tests. These are NOT Live Agent E2E."""

import asyncio
import json
import sys

import pytest

from plypath.adapters.native import NativeAdapter
from plypath.domain import now
from plypath.runtime import Runner


@pytest.mark.parametrize("adapter_id", ["codex_cli", "deepseek_harness"])
def test_quoted_native_tool_output_is_preserved_and_cannot_break_json(kernel, repo, monkeypatch, adapter_id):
    text = 'Source example password="example" and authorization: "Bearer example". 用户的原始取证结果。'

    async def probe(self, profile):
        return {"availability": "available", "version": "fixture", "resume": "unknown",
                "read_only": "native_sandbox", "account_mode": "subscription"}

    def command(self, profile, request):
        usage = {"input_tokens": 12, "output_tokens": 3}
        if self.adapter == "deepseek_harness":
            rows = [
                {"type": "tool_result", "callId": "quoted", "status": "completed", "result": text},
                {"type": "status", "phase": "step_end", "usage": {"inputTokens": 12, "outputTokens": 3}},
                {"type": "final", "reason": {"kind": "completed"}, "text": text},
            ]
        else:
            rows = [
                {"type": "item.completed", "item": {"id": "quoted", "type": "command_execution",
                    "status": "completed", "exit_code": 0, "aggregated_output": text}},
                {"type": "item.completed", "item": {"id": "reply", "type": "agent_message", "text": text}},
                {"type": "turn.completed", "usage": usage},
            ]
        script = "import json; rows=json.loads(" + repr(json.dumps(rows)) + "); " \
                 "[print(json.dumps(row),flush=True) for row in rows]"
        return [sys.executable, "-c", script], {}

    monkeypatch.setattr(NativeAdapter, "probe", probe)
    monkeypatch.setattr(NativeAdapter, "command", command)
    project = kernel.register_project(str(repo))
    profile_id = "deepseek-local" if adapter_id == "deepseek_harness" else "codex-local"
    task = kernel.create_task(project["id"], "Preserve quoted source evidence", profile_id,
                              max_runs=1, allow_account_balance=True)

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(120):
                run = kernel.store.list("runs", task_id=task["id"])[0]
                if run["state"] in {"succeeded", "failed"}:
                    break
                await asyncio.sleep(.03)
            assert run["state"] == "succeeded", run
            assert kernel.store.list("deliverables", task_id=task["id"])[0]["summary"] == text
            assert run["usage"]["input_tokens"] == 12
            tool = next(event for event in kernel.store.events(task["id"])
                        if event["kind"] == "agent.tool_finished")
            item = tool["payload"]["native_item"]
            assert item.get("result", item.get("aggregated_output")) == text
            for line in kernel.artifacts.resolve(run["raw_events_ref"]).read_text().splitlines():
                json.loads(line)
            assert len(kernel.store.list("runs", task_id=task["id"])) == 1
        finally:
            await runner.stop()

    asyncio.run(scenario())


def test_actual_subprocess_stream_and_persistent_run_contract(kernel, task, monkeypatch):
    async def probe(self, profile):
        return {
            "availability": "available",
            "version": "contract-fixture",
            "resume": "advertised",
            "read_only": "native_sandbox",
            "account_mode": "subscription",
        }

    def command(self, profile, request):
        # Deterministic native-protocol fixture; never an inference request.
        script = (
            "import json,sys; prompt=sys.stdin.read(); "
            'print(json.dumps({"type":"thread.started","thread_id":"fixture-session"})); '
            'print(json.dumps({"type":"error","message":"Reconnecting... 2/5 (request timed out)"})); '
            'print(json.dumps({"type":"item.completed","item":{"id":"i","type":"agent_message",'
            '"text":"contract result"}})); '
            'print(json.dumps({"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":3}}))'
        )
        return [sys.executable, "-c", script], {}

    monkeypatch.setattr(NativeAdapter, "probe", probe)
    monkeypatch.setattr(NativeAdapter, "command", command)

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(100):
                runs = kernel.store.list("runs", task_id=task["id"])
                if runs[0]["state"] in {"succeeded", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert runs[0]["state"] == "succeeded", runs
            assert runs[0]["session_ref"] == "fixture-session"
            assert runs[0]["usage"]["input_tokens"] == 12
            assert kernel.task(task["id"])["status"] == "delivered"
            assert kernel.store.list("deliverables", task_id=task["id"])[0]["summary"] == "contract result"
            events = kernel.store.events(task["id"])
            assert any(e["kind"] == "agent.diagnostic" for e in events)
            assert not any(e["kind"] == "agent.run_failed" for e in events)
            assert len(kernel.store.list("runs", task_id=task["id"])) == 1
        finally:
            await runner.stop()

    asyncio.run(scenario())


def test_failed_native_process_does_not_retry_paid_work(kernel, task, monkeypatch):
    async def probe(self, profile):
        return {
            "availability": "available",
            "version": "fixture",
            "resume": "advertised",
            "account_mode": "subscription",
        }

    def command(self, profile, request):
        return [sys.executable, "-c", 'import sys; sys.stderr.write("insufficient_quota"); sys.exit(1)'], {}

    monkeypatch.setattr(NativeAdapter, "probe", probe)
    monkeypatch.setattr(NativeAdapter, "command", command)

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(100):
                run = kernel.store.list("runs", task_id=task["id"])[0]
                if run["state"] == "quota_blocked":
                    break
                await asyncio.sleep(0.05)
            assert run["state"] == "quota_blocked", run
            await runner.tick()
            assert len(kernel.store.list("runs", task_id=task["id"])) == 1
            assert kernel.task(task["id"])["status"] == "interrupted"
        finally:
            await runner.stop()

    asyncio.run(scenario())


def test_bridge_cannot_approve_or_cross_tasks(kernel, task):
    async def scenario():
        runner = Runner(kernel)
        # Start only the authenticated local transport, without dispatcher.
        server = await asyncio.start_unix_server(runner._rpc, path=str(runner.socket_path))
        try:
            run = kernel.store.list("runs", task_id=task["id"])[0]
            with kernel.store.transaction():
                kernel.store.patch("runs", run["id"], state="running", started_at=now())
            runner.tokens["fixture-token"] = run["id"]
            reader, writer = await asyncio.open_unix_connection(str(runner.socket_path))
            writer.write(
                json.dumps({"token": "fixture-token", "method": "approve", "arguments": {}}).encode() + b"\n"
            )
            await writer.drain()
            response = json.loads(await reader.readline())
            assert response["error"] == "unsupported_tool"
            writer.close()
            await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()
            runner.socket_path.unlink(missing_ok=True)

    asyncio.run(scenario())


def test_restart_releases_terminal_run_lease_after_actual_pid_reconciliation(kernel, task):
    from .conftest import start_run

    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    kernel.set_run_state(run["id"], "cancelled", pid=2147483647, pid_identity="a process that has exited")
    kernel.recover()
    assert kernel.store.get("worktrees", workspace["id"])["needs_process_reconciliation"]
    asyncio.run(Runner(kernel)._reconcile_processes())
    assert kernel.store.get("worktrees", workspace["id"])["writer_run_id"] is None


def test_stdio_mcp_success_with_nullable_error_is_not_a_tool_failure(kernel, task):
    import os
    from pathlib import Path

    from plypath import bridge

    async def scenario():
        runner = Runner(kernel)
        server = await asyncio.start_unix_server(runner._rpc, path=str(runner.socket_path))
        try:
            run = kernel.store.list("runs", task_id=task["id"])[0]
            with kernel.store.transaction():
                kernel.store.patch("runs", run["id"], state="running")
            runner.tokens["protocol-fixture"] = run["id"]
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(bridge.__file__)),
                env={
                    **os.environ,
                    "PLYPATH_RPC_SOCKET": str(runner.socket_path),
                    "PLYPATH_RPC_TOKEN": "protocol-fixture",
                },
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            request = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "delegate",
                    "arguments": {
                        "request_id": "nullable-error",
                        "objective": "inspect source",
                        "target_profile": "codex-local",
                    },
                },
            }
            out, err = await asyncio.wait_for(process.communicate(json.dumps(request).encode() + b"\n"), 5)
            assert process.returncode == 0, err
            response = json.loads(out)
            assert response["result"]["isError"] is False
            data = json.loads(response["result"]["content"][0]["text"])
            assert data["error"] is None and data["state"] == "queued"
            assert len(kernel.store.list("runs", task_id=task["id"])) == 2
        finally:
            server.close()
            await server.wait_closed()
            runner.socket_path.unlink(missing_ok=True)

    asyncio.run(scenario())
