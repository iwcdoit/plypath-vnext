"""Small stdio JSON-RPC transport. The native process owns the Agent loop."""

from __future__ import annotations

import asyncio
import json
import os
import signal


class ChildRPC:
    def __init__(self, process, permission=None):
        self.process, self.permission = process, permission
        self.pending, self.counter = {}, 0
        self.notifications = asyncio.Queue()
        self.handlers = set()
        self.reader = asyncio.create_task(self._read())

    @classmethod
    async def start(cls, argv, env, cwd=None, permission=None):
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=env,
            cwd=cwd,
            start_new_session=True,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        return cls(process, permission)

    async def send(self, data):
        self.process.stdin.write((json.dumps(data, ensure_ascii=False) + "\n").encode())
        await self.process.stdin.drain()

    async def request(self, method, params=None, timeout=15):
        self.counter += 1
        key = self.counter
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        try:
            await self.send({"jsonrpc": "2.0", "id": key, "method": method, "params": params or {}})
            return await asyncio.wait_for(future, timeout) if timeout else await future
        finally:
            self.pending.pop(key, None)

    async def _server_request(self, message):
        if message["method"] == "session/request_permission":
            try:
                result = (
                    await self.permission(message["params"])
                    if self.permission
                    else {"outcome": {"outcome": "cancelled"}}
                )
            except Exception:
                result = {"outcome": {"outcome": "cancelled"}}
            await self.send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        else:
            await self.send(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "Client capability not advertised"},
                }
            )

    async def _read(self):
        try:
            while line := await self.process.stdout.readline():
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if "method" in message:
                    if "id" in message:
                        task = asyncio.create_task(self._server_request(message))
                        self.handlers.add(task)
                        task.add_done_callback(self.handlers.discard)
                    else:
                        await self.notifications.put(message)
                elif message.get("id") in self.pending:
                    future = self.pending[message["id"]]
                    if not future.done():
                        if message.get("error"):
                            future.set_exception(
                                ValueError(str(message["error"].get("message", "native_rpc_error")))
                            )
                        else:
                            future.set_result(message.get("result", {}))
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ValueError("native_rpc_closed"))
            await self.notifications.put(None)

    async def close(self):
        if self.process.returncode is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
                await asyncio.wait_for(self.process.wait(), 2)
            except ProcessLookupError:
                pass
            except asyncio.TimeoutError:
                os.killpg(self.process.pid, signal.SIGKILL)
                await self.process.wait()
        for handler in self.handlers:
            handler.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)
        await asyncio.gather(self.reader, return_exceptions=True)

    async def discard_stderr(self):
        while await self.process.stderr.read(65536):
            pass
