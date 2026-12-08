"""Native-owned login flows. No OAuth tokens are accepted by Plypath APIs."""

from __future__ import annotations

import asyncio
import shlex
import subprocess
import sys

from .adapters.accounts import account_status
from .adapters.environment import native_environment, native_prefix
from .adapters.registry import definition
from .adapters.rpc import ChildRPC
from .connections import update_connection_status
from .domain import DomainError


class NativeLoginManager:
    def __init__(self, kernel):
        self.kernel, self.pending = kernel, {}

    async def begin(self, profile):
        connection = profile["connection_snapshot"]
        key = connection["id"]
        await self.cancel(key)
        if profile["adapter"] != "codex_cli":
            return self.terminal_login(profile)
        rpc = await ChildRPC.start(
            [*native_prefix(profile), "app-server", "--listen", "stdio://"],
            native_environment(profile=profile),
        )
        drain = asyncio.create_task(rpc.discard_stderr())
        try:
            await rpc.request("initialize", {"clientInfo": {"name": "plypath", "version": "0.2.0"}})
            await rpc.send({"method": "initialized"})
            reply = await rpc.request("account/login/start", {"type": "chatgpt"})
            if not str(reply.get("authUrl", "")).startswith("https://"):
                raise DomainError("native_login_url_missing", "原生登录未返回浏览器地址，请重试", 422)
            job = asyncio.create_task(self._watch(key, profile, rpc, drain))
            self.pending[key] = (rpc, job)
            return {
                "state": "awaiting_native_login",
                "auth_url": reply["authUrl"],
                "connection_id": key,
                "method": "native_browser_oauth",
            }
        except BaseException:
            await rpc.close()
            await drain
            raise

    async def _watch(self, key, profile, rpc, drain):
        try:

            async def completed():
                while item := await rpc.notifications.get():
                    if item.get("method") == "account/login/completed":
                        return item.get("params", {})

            result = await asyncio.wait_for(completed(), 600)
            if result and result.get("success"):
                status = await account_status(profile)
                update_connection_status(self.kernel, key, status)
        except (OSError, ValueError, asyncio.TimeoutError):
            pass
        finally:
            await rpc.close()
            await drain
            self.pending.pop(key, None)

    def terminal_login(self, profile):
        runtime = definition(profile["adapter"])
        if not runtime.config_env:
            raise DomainError("native_login_unsupported", "请在此 Runtime 的原生客户端完成登录", 422)
        folder = self.kernel.data_dir / "native-login"
        folder.mkdir(mode=0o700, exist_ok=True)
        script = folder / (profile["connection_id"] + ".command")
        environment = native_environment(profile=profile)
        variables = [runtime.config_env]
        if runtime.id == "opencode_cli":
            variables += [
                "XDG_DATA_HOME",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
                "OPENCODE_DB",
            ]
        lines = [
            "#!/bin/zsh",
            "set -e",
            "unset OPENAI_API_KEY CODEX_ACCESS_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN CURSOR_API_KEY CURSOR_AUTH_TOKEN QODER_PERSONAL_ACCESS_TOKEN",
        ]
        # Native connections may rely entirely on the runtime's default paths.
        # Do not invent overrides when the corresponding variable is unset.
        lines += [
            "export " + name + "=" + shlex.quote(environment[name])
            for name in variables
            if name in environment
        ]
        lines += ["exec " + shlex.join([*native_prefix(profile), *runtime.login_args])]
        script.write_text("\n".join(lines) + "\n")
        script.chmod(0o700)
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", "-a", "Terminal", str(script)], check=True)
        return {
            "state": "native_terminal_opened" if sys.platform == "darwin" else "native_terminal_required",
            "script_path": str(script),
            "method": "native_cli_login",
        }

    async def cancel(self, key):
        entry = self.pending.pop(key, None)
        if entry:
            rpc, job = entry
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            await rpc.close()

    async def close(self):
        for key in list(self.pending):
            await self.cancel(key)
