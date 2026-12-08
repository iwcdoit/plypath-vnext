"""Thin adapter for the installed DeepSeek Harness headless protocol."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .. import bridge as collaboration_bridge
from ..deepseek_config import Expression, desktop_model, dump_patch, load_patch
from ..domain import DomainError
from .environment import native_environment
from .registry import validate_configuration


def native_model() -> dict:
    return desktop_model(Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh"))))


LIGHTWEIGHT_DISABLED_PLUGINS = (
    "tool-web",
    "tool-jobs",
    "tool-todo",
    "tool-goal",
    "tool-workflow",
    "tool-agent-team",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "tool-skill",
    "skill-filesystem",
)


def command(profile: dict, request: dict) -> tuple[list[str], dict]:
    home = Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh")))
    try:
        model = native_model()
    except ValueError as exc:
        raise DomainError("native_wallet_unverified", "请先在 DeepSeek 桌面选择已登录的原生账号模型") from exc
    if profile.get("model"):
        validate_configuration({**profile, "adapter": "deepseek_harness"}, profile["model"])
        model = {**model, "model": profile["model"]}
    if request.get("reasoning_effort_override") is not None:
        model = {**model, "reasoningEffort": request["reasoning_effort_override"]}
    rows = [{"id": key, "disabled": False} for key in ("credentials", "authorization", "deepseek-account")]
    rows.append({"id": "agent-default-model", "config": model})
    # The headless task already has a title in Plypath. Keep the native fallback
    # title and omit the separate inference request used to generate a title.
    rows.append({"id": "session-title-llm", "disabled": True})
    lightweight = bool(request.get("lightweight"))
    include_bridge = request.get("include_mcp_bridge", True)
    if lightweight:
        for plugin_id in LIGHTWEIGHT_DISABLED_PLUGINS:
            rows.append({"id": plugin_id, "disabled": True})
    additions = []
    if not lightweight:
        # Headless does not mount the desktop's MCP manager. Mount the same public
        # server definitions in this process; source credentials stay in their CLI.
        managed = next((r for r in load_patch(home / "cordis.patch.yml") if r.get("id") == "mcp-manager"), None)
        if managed:
            additions.append(
                {
                    "id": "mcp-manager",
                    "name": "@deepseek-ai/dsh-mcp-manager",
                    "inject": ["credentials"],
                    "config": managed.get("config", {}),
                }
            )
    if include_bridge:
        bridge = collaboration_bridge.command()
        additions.append(
            {
                "id": "plypath-collaboration",
                "name": "@deepseek-ai/dsh-mcp-client",
                "config": {
                    "serverName": "plypath",
                    "transport": "stdio",
                    "command": bridge[0],
                    "args": bridge[1:],
                    "env": {
                        key: Expression("tag:yaml.org,2002:js", "process.env." + key)
                        for key in ("PLYPATH_RPC_SOCKET", "PLYPATH_RPC_TOKEN")
                    },
                    "failOnStartupError": True,
                },
            }
        )
    if additions:
        rows.append({"insert": additions})
    patch = Path(request["runtime_config_path"])
    patch.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    patch.write_text(dump_patch(rows))
    patch.chmod(0o600)
    argv = [
        profile["executable"],
        "--profile",
        "headless",
        "--patch",
        str(patch),
        "--json",
        "--permission-mode",
        "read-only" if request["workspace_mode"] == "read_only" else "workspace-write",
        "--approval-policy",
        "never",
    ]
    if request["workspace_mode"] != "read_only":
        # Git worktrees share metadata outside cwd. Grant only that exact Git
        # directory, using the native CLI's documented additional-root flag.
        directories = set()
        for path in request.get("repository_paths") or [request["cwd"]]:
            result = subprocess.run(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
            directories.add(result.stdout.strip())
        for directory in sorted(directories):
            argv += ["--add-dir", directory]
    if request.get("session_ref"):
        argv += ["--session-id", request["session_ref"]]
    argv.append("-")
    return argv, native_environment(request.get("bridge_env"))


class Projection:
    def __init__(self):
        self.final_seen = False
        self.usage_complete = True
        self.steps = 0
        self.usage = {}

    def feed(self, raw: dict) -> list[tuple[str, dict]]:
        kind = raw.get("type")
        if kind == "session":
            return [("session_ref", {"session_ref": raw["sessionId"]})]
        if kind == "text":
            return [("text_delta", {"text": raw.get("text", "")})]
        if kind in {"tool_call", "tool_result"}:
            return [("tool_started" if kind == "tool_call" else "tool_finished", {"native_item": raw})]
        if kind == "status" and raw.get("phase") == "step_end":
            self.steps += 1
            usage = raw.get("usage")
            if not isinstance(usage, dict) or not all(
                isinstance(usage.get(k), (int, float)) for k in ("inputTokens", "outputTokens")
            ):
                self.usage_complete = False
            else:
                for key in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens"):
                    value = usage.get(key)
                    old = self.usage.get(key, 0)
                    self.usage[key] = old + value if value is not None and old is not None else None
        if kind == "final":
            self.final_seen = True
            events = [("text_final", {"text": raw.get("text", "")})]
            if self.steps and self.usage_complete:
                events.append(
                    (
                        "usage_reported",
                        dict(
                            input_tokens=self.usage.get("inputTokens"),
                            output_tokens=self.usage.get("outputTokens"),
                            cache_read_tokens=self.usage.get("cacheReadTokens"),
                            cache_write_tokens=self.usage.get("cacheWriteTokens"),
                            reported_cost=None,
                            currency=None,
                            usage_source="native_cli",
                        ),
                    )
                )
            reason = raw.get("reason")
            if not isinstance(reason, dict) or reason.get("kind") != "completed":
                events.append(("run_failed", {"message": str(reason or "missing_native_turn_reason")}))
            return events
        return []
