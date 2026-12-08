"""Native authentication lifecycle without opening browsers or exchanging tokens."""

import asyncio
import shlex
import stat
from pathlib import Path

import pytest

from plypath import native_login
from plypath.connections import bind_profile, create_connection
from plypath.native_login import NativeLoginManager


@pytest.mark.parametrize("profile_id,variable", [
    ("claude-local", "CLAUDE_CONFIG_DIR"),
    ("opencode-local", "XDG_CONFIG_HOME"),
    ("qoder-local", "QODER_CONFIG_DIR"),
    ("cursor-local", "CURSOR_CONFIG_DIR"),
])
def test_native_terminal_login_uses_unmodified_default_directory(kernel, monkeypatch, profile_id, variable):
    monkeypatch.delenv(variable, raising=False)
    opened = []
    monkeypatch.setattr(native_login.subprocess, "run", lambda argv, **kwargs: opened.append(argv))
    profile = bind_profile(kernel.store, kernel.store.get("agent_profiles", profile_id))
    result = NativeLoginManager(kernel).terminal_login(profile)
    script = Path(result["script_path"])
    assert "export " + variable + "=" not in script.read_text()
    assert stat.S_IMODE(script.stat().st_mode) == 0o700
    assert "exec " in script.read_text()
    if native_login.sys.platform == "darwin":
        assert opened == [["/usr/bin/open", "-a", "Terminal", str(script)]]


def test_isolated_login_script_quotes_config_path_and_keeps_credentials_native(kernel, monkeypatch):
    connection = create_connection(kernel, {
        "id": "claude-work", "name": "Work", "runtime_id": "claude_code_cli", "mode": "isolated",
    })
    monkeypatch.setenv("ANTHROPIC_API_KEY", "host-key-must-not-enter-script")
    monkeypatch.setattr(native_login.subprocess, "run", lambda *args, **kwargs: None)
    profile = bind_profile(kernel.store, {
        **kernel.store.get("agent_profiles", "claude-local"), "connection_id": connection["id"],
    })
    result = NativeLoginManager(kernel).terminal_login(profile)
    script = Path(result["script_path"]).read_text()
    assert "CLAUDE_CONFIG_DIR=" + shlex.quote(connection["config_dir"]) in script
    assert "host-key-must-not-enter-script" not in script
    assert "unset " in script
    assert list(Path(connection["config_dir"]).iterdir()) == []


def test_codex_login_completion_and_cancellation_own_subprocess_lifecycle(kernel, monkeypatch):
    calls, children = [], []

    class LoginRPC:
        def __init__(self):
            self.notifications = asyncio.Queue()
            self.closed = False

        async def request(self, method, params):
            calls.append(method)
            if method == "account/login/start":
                assert params == {"type": "chatgpt"}
                return {"authUrl": "https://auth.openai.com/native-test"}
            assert method == "initialize"
            return {}

        async def send(self, message):
            assert message == {"method": "initialized"}

        async def discard_stderr(self):
            return None

        async def close(self):
            self.closed = True

    async def start(argv, env):
        child = LoginRPC()
        children.append(child)
        return child

    async def status(profile):
        return {"authenticated": "yes", "plan": "Plus", "identity": "native-public-identity"}

    monkeypatch.setattr(native_login.ChildRPC, "start", start)
    monkeypatch.setattr(native_login, "account_status", status)
    profile = bind_profile(kernel.store, kernel.store.get("agent_profiles", "codex-local"))

    async def scenario():
        manager = NativeLoginManager(kernel)
        first = await manager.begin(profile)
        assert first["method"] == "native_browser_oauth"
        assert set(first) == {"state", "auth_url", "connection_id", "method"}
        first_job = manager.pending[profile["connection_id"]][1]
        await children[0].notifications.put({
            "method": "account/login/completed", "params": {"success": True},
        })
        await first_job
        assert children[0].closed and manager.pending == {}
        assert kernel.store.get("account_connections", profile["connection_id"])["status"]["plan"] == "Plus"
        await manager.begin(profile)
        await manager.cancel(profile["connection_id"])
        assert children[1].closed and manager.pending == {}
        await manager.close()

    asyncio.run(scenario())
    assert calls == ["initialize", "account/login/start"] * 2
