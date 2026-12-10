from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import signal
from dataclasses import dataclass

from .. import bridge as collaboration_bridge
from ..domain import DomainError, now
from ..workspace import git, readonly_sandbox_command
from . import deepseek
from .environment import native_environment, native_prefix
from .registry import definition

CLAUDE_READONLY_TOOLS = "Read,Grep,Glob,Bash"
CLAUDE_READONLY_ALLOWED = (
    "Read,Grep,Glob,"
    "Bash(git diff*),Bash(git log*),Bash(git show*),Bash(git status*),Bash(git grep*),Bash(git rev-parse*)"
)
CLAUDE_DISALLOWED_WRITE_TOOLS = "Edit,Write,NotebookEdit"


@dataclass(frozen=True)
class AgentEvent:
    kind: str
    payload: dict


@dataclass
class RunHandle:
    process: asyncio.subprocess.Process


class NativeAdapter:
    """Native CLIs own their tools, skills, account and agent loop."""

    def __init__(self, adapter: str):
        self.definition = definition(adapter)
        self.adapter = adapter
        self.deepseek_projection = deepseek.Projection()

    async def probe(self, profile: dict) -> dict:
        executable = shutil.which(profile["executable"])
        if not executable:
            return dict(
                availability="unavailable",
                reason="cli_not_found",
                authenticated="unknown",
                version=None,
                protocol="unavailable",
                resume="unknown",
                read_only="unknown",
            )
        process = None
        try:
            environment = native_environment(profile=profile)
            process = await asyncio.create_subprocess_exec(
                executable, "--version", env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            out, _ = await asyncio.wait_for(process.communicate(), 10)
            version = out.decode(errors="replace").strip()[:200]
            if self.definition.protocol == "acp":
                from . import acp
                info = await acp.inspect(profile)
                status = (profile.get("connection_snapshot") or {}).get("status") or {}
                if self.adapter == "cursor_cli":
                    from .accounts import account_status
                    status = await account_status(profile)
                declared = (profile.get("connection_snapshot") or {}).get("billing_mode", "unknown")
                return dict(availability="available", version=version, reason=None, protocol="acp_v1",
                    authenticated=status.get("authenticated", "unknown"),
                    account_mode=status.get("account_mode") if status.get("account_mode") not in {None,"unknown"} else declared, read_only="unsupported",
                    resume="advertised" if info.get("agentCapabilities", {}).get("loadSession") else "unknown",
                    native_capabilities=info.get("agentCapabilities"), source="native_acp_initialize",
                    live_verified=False)
            args = (
                ["exec", "--help"]
                if self.adapter == "codex_cli"
                else ["headless", "--help"]
                if self.adapter == "deepseek_harness"
                else ["--help"]
            )
            process = await asyncio.create_subprocess_exec(
                executable, *args, env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            out, err = await asyncio.wait_for(process.communicate(), 10)
            help_text = (out + err).decode(errors="replace")
            compatible = (
                "--json" in help_text and "--sandbox" in help_text
                if self.adapter == "codex_cli"
                else "--output-format" in help_text and "--mcp-config" in help_text
                if self.adapter in {"claude_code_cli", "qoder_cli"}
                else "--json" in help_text
                and "--session-id" in help_text
                and "--permission-mode" in help_text
                if self.adapter == "deepseek_harness"
                else ("--output-format" in help_text and "--input-format" in help_text)
                if self.adapter == "antigravity_cli"
                else ("--output-format" in help_text or "-p" in help_text)
                if self.adapter == "gemini_cli"
                else False
            )
            claude_readonly = (
                self.adapter == "claude_code_cli"
                and "--disallowedTools" in help_text
                and "--tools" in help_text
            )
            report = dict(
                availability="available" if compatible else "unavailable",
                version=version,
                reason=None if compatible else "protocol_not_verified",
                authenticated="unknown",
                protocol="help_checked" if compatible else "unsupported",
                resume="advertised" if ("resume" in help_text or "--conversation" in help_text) else "unknown",
                read_only=(
                    "native_sandbox"
                    if (self.adapter in {"codex_cli", "antigravity_cli", "gemini_cli"} or claude_readonly)
                    else "unsupported"
                ),
                tool_inventory="unknown",
                live_verified=False,
            )
            if self.adapter == "deepseek_harness":
                try:
                    report["native_model"] = deepseek.native_model()
                except ValueError:
                    report.update(availability="unavailable", reason="native_wallet_unverified")
                report.update(account_mode="native_wallet", resume="advertised", read_only="native_sandbox")
            if self.adapter == "codex_cli":
                process = await asyncio.create_subprocess_exec(
                    *native_prefix(profile),
                    "login",
                    "status",
                    env=environment,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(process.communicate(), 10)
                status = (out + err).decode(errors="replace").lower()
                report["authenticated"] = "yes" if process.returncode == 0 else "no"
                report["account_mode"] = (
                    "subscription" if "chatgpt" in status else "api_key" if "api key" in status else "unknown"
                )
            elif self.adapter == "claude_code_cli":
                process = await asyncio.create_subprocess_exec(
                    *native_prefix(profile),
                    "auth",
                    "status",
                    env=environment,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out, _ = await asyncio.wait_for(process.communicate(), 10)
                try:
                    status = json.loads(out)
                except (ValueError, TypeError):
                    status = {}
                # Intentionally discard email, organization and credential fields.
                report["authenticated"] = "yes" if status.get("loggedIn") else "unknown"
                report["account_mode"] = (
                    "subscription"
                    if status.get("authMethod") == "claude.ai"
                    else "api_key"
                    if status.get("authMethod") == "api_key"
                    else "unknown"
                )
            elif self.adapter == "antigravity_cli":
                process = await asyncio.create_subprocess_exec(
                    *native_prefix(profile),
                    "usage",
                    "--json",
                    env=environment,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(process.communicate(), 10)
                try:
                    status = json.loads(out)
                except (ValueError, TypeError):
                    status = {}
                if status.get("status") == "SUCCESS":
                    report["authenticated"] = "yes"
                    report["account_mode"] = "subscription"
                else:
                    raw_msg = (out + err).decode(errors="replace").lower()
                    if "auth" in raw_msg or "login" in raw_msg:
                        report["authenticated"] = "no"
            if self.adapter == "qoder_cli":
                report["account_mode"] = (profile.get("connection_snapshot") or {}).get("billing_mode", "unknown")
            report.update(detected_at=now(), source="native_cli_probe")
            return report
        except (OSError, ValueError, asyncio.TimeoutError):
            return dict(
                availability="unavailable",
                reason="probe_failed",
                authenticated="unknown",
                version=None,
                live_verified=False,
            )
        finally:
            if process and process.returncode is None:
                process.kill()
                await process.wait()

    def command(self, profile: dict, request: dict) -> tuple[list[str], dict]:
        profile = {"adapter": self.adapter, **profile}
        if profile.get("config_ref"):
            raise DomainError("config_isolation_unsupported", "此配置隔离方式尚未实证，不能冒充已隔离账号")
        model = profile.get("model")
        bridge = collaboration_bridge.command()
        session = request.get("session_ref")
        env = native_environment(request.get("bridge_env"), profile)
        if self.definition.protocol == "acp":
            if not shutil.which(profile["executable"]):
                raise DomainError("cli_not_found", "此 ACP CLI 尚未安装", 422)
            from .acp import arguments
            return arguments(profile), env
        if self.adapter == "deepseek_harness":
            return deepseek.command(profile, request)
        if self.adapter == "codex_cli":
            argv = [
                *native_prefix(profile),
                "--sandbox",
                "read-only" if request["workspace_mode"] == "read_only" else "workspace-write",
            ]
            if model:
                argv += ["--model", model]
            effort = profile.get("reasoning_effort") or request.get("reasoning_effort_override")
            if effort:
                argv += ["-c", "model_reasoning_effort=" + json.dumps(effort)]
            speed = request.get("speed_mode", "native")
            if speed not in {"native", "standard", "fast"}:
                raise DomainError("invalid_speed", "原生速度设置无效", 422)
            if speed != "native":
                argv += ["-c", "service_tier=" + json.dumps("fast" if speed == "fast" else "default")]
                if speed == "fast":
                    argv += ["-c", "features.fast_mode=true"]
                else:
                    argv += ["-c", "features.fast_mode=false"]
            if request.get("repository_paths") and request["workspace_mode"] != "read_only":
                directories = {
                    git(path, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
                    for path in request["repository_paths"]
                }
                for directory in sorted(directories):
                    argv += ["--add-dir", directory]
            if request.get("include_mcp_bridge", True):
                additions = {
                    "mcp_servers.plypath.command": bridge[0],
                    "mcp_servers.plypath.args": bridge[1:],
                    "mcp_servers.plypath.env_vars": ["PLYPATH_RPC_SOCKET", "PLYPATH_RPC_TOKEN"],
                }
                # Only the local, run-scoped capabilities are preauthorized by
                # the task's explicit collaboration setting and call budget. Native
                # shell approval and all other MCP permissions remain native-owned.
                for tool in ("delegate", "status", "result", "cancel", "checkpoint", "attachments", "read_attachment"):
                    additions[f"mcp_servers.plypath.tools.{tool}.approval_mode"] = "approve"
                for key, value in additions.items():
                    argv += ["-c", key + "=" + json.dumps(value)]
            argv += ["exec"]
            if session:
                argv += ["resume"]
            elif request.get("lightweight"):
                argv += ["--ephemeral", "--ignore-user-config", "--ignore-rules"]
            for attachment in request.get("attachments", []):
                if attachment.get("mime_type") in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                    argv += ["--image", attachment["path"]]
            if request.get("repository_paths") or request.get("skip_git_repo_check"):
                argv += ["--skip-git-repo-check"]
            argv += ["--json", *([session] if session else []), "-"]
            return argv, env
        if self.adapter == "antigravity_cli":
            argv = [
                profile["executable"],
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
            ]
            if model:
                argv += ["--model", model]
            effort = profile.get("reasoning_effort") or request.get("reasoning_effort_override")
            if effort:
                argv += ["--effort", effort]
            if request["workspace_mode"] == "read_only":
                argv += ["--sandbox", "--mode", "plan"]
            else:
                argv += ["--mode", "accept-edits"]
            if request.get("lightweight"):
                argv += ["--disable-slash-commands"]
            for repo_path in request.get("repository_paths") or []:
                argv += ["--add-dir", repo_path]
            if session:
                argv += ["--conversation", session]
            return argv, env
        if self.adapter == "gemini_cli":
            argv = [profile["executable"], "--output-format", "stream-json"]
            if model:
                argv += ["--model", model]
            if request["workspace_mode"] == "read_only":
                argv += ["--sandbox"]
            if session:
                argv += ["--resume", session]
            return argv, env
        if request["workspace_mode"] == "read_only" and self.adapter != "claude_code_cli":
            raise DomainError("readonly_unsupported", "该运行时尚无实证只读边界，请使用支持只读沙箱的配置")
        if self.adapter in {"claude_code_cli", "qoder_cli"}:
            argv = [
                profile["executable"],
                "--print",
                "--verbose",
                "--output-format",
                "stream-json",
                "--include-partial-messages",
                "--permission-prompts",
                "none",
            ]
            if request.get("include_mcp_bridge", True):
                argv += [
                    "--mcp-config",
                    json.dumps(
                        {
                            "mcpServers": {
                                "plypath": {
                                    "command": bridge[0],
                                    "args": bridge[1:],
                                    "env": {key: env[key] for key in ["PLYPATH_RPC_SOCKET", "PLYPATH_RPC_TOKEN"] if key in env},
                                }
                            }
                        }
                    ),
                ]
            elif self.adapter == "claude_code_cli":
                argv += ["--strict-mcp-config"]
            if self.adapter == "claude_code_cli" and request["workspace_mode"] == "read_only":
                argv += [
                    "--tools",
                    CLAUDE_READONLY_TOOLS,
                    "--allowedTools",
                    CLAUDE_READONLY_ALLOWED,
                    "--disallowedTools",
                    CLAUDE_DISALLOWED_WRITE_TOOLS,
                ]
            if self.adapter == "claude_code_cli" and request.get("lightweight"):
                argv += ["--disable-slash-commands"]
                if not session:
                    argv += ["--no-session-persistence"]
            if model:
                argv += ["--model", model]
            effort = profile.get("reasoning_effort") or request.get("reasoning_effort_override")
            if effort:
                argv += ["--effort" if self.adapter == "claude_code_cli" else "--reasoning-effort", effort]
            if self.adapter == "claude_code_cli" and request.get("speed_mode", "native") != "native":
                argv += ["--settings", json.dumps({"fastMode": request["speed_mode"] == "fast"})]
            if self.adapter == "qoder_cli":
                # Qoder takes an MCP config path, while Claude accepts inline JSON.
                from pathlib import Path
                config = Path(request["runtime_config_path"]).with_suffix(".mcp.json")
                config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if "--mcp-config" in argv:
                    index = argv.index("--mcp-config") + 1
                    config.write_text(argv[index])
                    config.chmod(0o600)
                    argv[index] = str(config)
                argv[argv.index("--permission-prompts"):argv.index("--permission-prompts") + 2] = []
                argv.remove("--include-partial-messages")
                argv.remove("--verbose")
            if session:
                argv += ["--resume", session]
            if self.adapter == "claude_code_cli" and any(a.get("mime_type", "").startswith("image/") for a in request.get("attachments", [])):
                argv += ["--input-format", "stream-json"]
            return argv, env
        # An uninstalled runtime's flags must not be guessed from a different
        # version. A new thin adapter can be added after a real protocol probe.
        raise DomainError("protocol_not_verified", "OpenCode 当前未安装或运行协议尚未实证")

    async def start(self, profile: dict, request: dict) -> RunHandle:
        if self.definition.protocol == "acp":
            from . import acp
            return await acp.start(profile, request, RunHandle)
        argv, env = self.command(profile, request)
        protected = request.get("sandbox_protected_paths") or []
        if request.get("workspace_mode") == "read_only" and protected and self.adapter != "codex_cli":
            argv = readonly_sandbox_command(argv, protected)
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=request["cwd"],
            env=env,
            start_new_session=True,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        content = request["prompt"]
        if self.adapter == "antigravity_cli":
            content = json.dumps({"event": "user", "message": {"content": content}}, ensure_ascii=False) + "\n"
        elif self.adapter == "claude_code_cli" and "--input-format" in argv:
            from pathlib import Path
            blocks = [{"type": "text", "text": content}]
            for attachment in request.get("attachments", []):
                if attachment.get("mime_type") in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                    blocks.append({"type": "image", "source": {"type": "base64", "media_type": attachment["mime_type"],
                        "data": base64.b64encode(Path(attachment["path"]).read_bytes()).decode()}})
            content = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"
        process.stdin.write(content.encode())
        await process.stdin.drain()
        process.stdin.close()
        return RunHandle(process)

    async def resume(self, profile: dict, session_ref: str, request: dict) -> RunHandle:
        return await self.start(profile, {**request, "session_ref": session_ref})

    async def events(self, handle: RunHandle):
        if self.definition.protocol == "acp":
            from . import acp
            async for event in acp.events(handle, AgentEvent):
                yield event
            return
        while line := await handle.process.stdout.readline():
            text = line.decode(errors="replace").rstrip()
            yield AgentEvent("raw", {"text": text})
            try:
                raw = json.loads(text)
            except json.JSONDecodeError:
                yield AgentEvent("diagnostic", {"text": text})
                continue
            for event in self.normalize(raw):
                yield event
        if self.adapter == "deepseek_harness" and not self.deepseek_projection.final_seen:
            yield AgentEvent("run_failed", {"message": "missing_native_final_event"})

    async def cancel(self, handle: RunHandle, reason: str = "user_cancelled") -> dict:
        if hasattr(handle, "rpc"):
            try:
                await handle.rpc.send({"jsonrpc": "2.0", "method": "session/cancel",
                                      "params": {"sessionId": handle.session_ref}})
            except (BrokenPipeError, ConnectionError):
                pass
            await handle.rpc.close()
            handle.prompt.cancel()
        process = handle.process
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            except ProcessLookupError:
                pass
        return {"state": "cancelled", "reason": reason, "exit_code": process.returncode}

    def normalize(self, raw: dict) -> list[AgentEvent]:
        events = []
        kind = raw.get("type")
        if self.adapter == "deepseek_harness":
            return [AgentEvent(kind, payload) for kind, payload in self.deepseek_projection.feed(raw)]
        if self.adapter == "codex_cli":
            if kind == "thread.started":
                events.append(AgentEvent("session_ref", {"session_ref": raw["thread_id"]}))
            if raw.get("model") or raw.get("service_tier"):
                events.append(AgentEvent("configuration_reported", {key: raw.get(key) for key in
                              ("model", "reasoning_effort", "service_tier")}))
            if kind in {"item.started", "item.completed", "item.updated"}:
                item = raw.get("item", {})
                if item.get("type") == "agent_message" and kind == "item.completed":
                    events.append(
                        AgentEvent("text_delta", {"text": item.get("text", ""), "item_id": item.get("id")})
                    )
                elif item.get("type") in {"command_execution", "mcp_tool_call", "file_change", "web_search"}:
                    events.append(
                        AgentEvent(
                            "tool_finished" if kind == "item.completed" else "tool_started",
                            {"native_item": item},
                        )
                    )
            if kind == "turn.completed":
                usage = raw.get("usage", {})
                events.append(
                    AgentEvent(
                        "usage_reported",
                        dict(
                            input_tokens=usage.get("input_tokens"),
                            output_tokens=usage.get("output_tokens"),
                            cache_read_tokens=usage.get("cached_input_tokens"),
                            cache_write_tokens=None,
                            reported_cost=None,
                            currency=None,
                            usage_source="native_cli",
                        ),
                    )
                )
            if kind == "turn.failed":
                events.append(AgentEvent("run_failed", {"message": raw.get("message") or raw.get("error")}))
            elif kind == "error":
                # Native exec may emit reconnect warnings and subsequently
                # complete successfully. Only a terminal failure or process
                # failure determines the final run state.
                events.append(
                    AgentEvent(
                        "diagnostic",
                        {"text": raw.get("message") or str(raw.get("error")), "source": "native_error_event"},
                    )
                )
        elif self.adapter in {"claude_code_cli", "qoder_cli"}:
            if kind == "system" and raw.get("model"):
                events.append(AgentEvent("configuration_reported", {"model": raw["model"], "source": "native_cli_init"}))
            if raw.get("session_id"):
                events.append(AgentEvent("session_ref", {"session_ref": raw["session_id"]}))
            if kind == "assistant":
                for block in raw.get("message", {}).get("content", []):
                    if block.get("type") == "text":
                        events.append(AgentEvent("text_delta", {"text": block["text"]}))
                    elif block.get("type") == "tool_use":
                        events.append(AgentEvent("tool_started", {"native_item": block}))
            if kind == "user":
                for block in raw.get("message", {}).get("content", []):
                    if block.get("type") == "tool_result":
                        events.append(AgentEvent("tool_finished", {"native_item": block}))
            if kind == "result":
                if raw.get("result") and not raw.get("is_error"):
                    events.append(AgentEvent("text_final", {"text": raw["result"], "phase": "final"}))
                usage = raw.get("usage", {})
                events.append(
                    AgentEvent(
                        "usage_reported",
                        dict(
                            input_tokens=usage.get("input_tokens"),
                            output_tokens=usage.get("output_tokens"),
                            cache_read_tokens=usage.get("cache_read_input_tokens"),
                            cache_write_tokens=usage.get("cache_creation_input_tokens"),
                            reported_cost=None,
                            currency=None,
                            provider_cost_estimate=raw.get("total_cost_usd"),
                            usage_source="native_cli",
                        ),
                    )
                )
                if raw.get("is_error"):
                    events.append(AgentEvent("run_failed", {"message": raw.get("result", "native_error")}))
        elif self.adapter == "antigravity_cli":
            event_type = raw.get("event")
            step = raw.get("step_update") or {}
            res = raw.get("result") or {}
            conv_id = raw.get("conversation_id") or step.get("conversation_id") or res.get("conversation_id")
            if conv_id:
                events.append(AgentEvent("session_ref", {"session_ref": conv_id}))
            if event_type == "init":
                init_payload = raw.get("init") or {}
                if init_payload.get("model"):
                    events.append(
                        AgentEvent(
                            "configuration_reported",
                            {"model": init_payload["model"], "source": "native_cli_init"},
                        )
                    )
            elif event_type == "step_update":
                step_type = step.get("step_type")
                if step_type == "agent_response" and step.get("text_delta"):
                    events.append(AgentEvent("text_delta", {"text": str(step["text_delta"])}))
                elif step_type == "tool":
                    tool_info = step.get("tool_info") or {}
                    native_item = {
                        "id": f"step-{step.get('step_index', 0)}",
                        "type": "mcp_tool_call",
                        "tool": step.get("tool_name") or tool_info.get("name") or "tool",
                        "arguments": tool_info.get("parameters"),
                        "result": tool_info.get("output"),
                        "error": tool_info.get("error"),
                        "status": "completed" if step.get("state") == "DONE" else "running",
                    }
                    events.append(
                        AgentEvent(
                            "tool_finished" if step.get("state") == "DONE" else "tool_started",
                            {"native_item": native_item},
                        )
                    )
            elif event_type == "result":
                if res.get("response") and res.get("status") == "SUCCESS":
                    events.append(AgentEvent("text_final", {"text": str(res["response"]), "phase": "final"}))
                usage = res.get("usage") or {}
                if usage:
                    events.append(
                        AgentEvent(
                            "usage_reported",
                            dict(
                                input_tokens=usage.get("input_tokens"),
                                output_tokens=usage.get("output_tokens"),
                                cache_read_tokens=usage.get("cache_read_tokens"),
                                cache_write_tokens=None,
                                reported_cost=None,
                                currency=None,
                                usage_source="native_cli",
                            ),
                        )
                    )
                if res.get("status") not in {None, "SUCCESS"} or res.get("error"):
                    events.append(
                        AgentEvent("run_failed", {"message": str(res.get("error") or res.get("status"))})
                    )
        elif self.adapter == "gemini_cli":
            if raw.get("session_id"):
                events.append(AgentEvent("session_ref", {"session_ref": raw["session_id"]}))
            if kind == "init" and raw.get("model"):
                events.append(AgentEvent("configuration_reported", {"model": raw["model"], "source": "native_cli_init"}))
            if kind == "message" and raw.get("role") == "assistant" and raw.get("content"):
                events.append(AgentEvent("text_delta", {"text": str(raw["content"])}))
            elif kind in {"tool_use", "tool_result"}:
                events.append(AgentEvent("tool_started" if kind == "tool_use" else "tool_finished", {"native_item": raw}))
            elif kind == "result":
                if raw.get("response"):
                    events.append(AgentEvent("text_final", {"text": str(raw["response"]), "phase": "final"}))
                stats = raw.get("stats") or {}
                if stats:
                    events.append(
                        AgentEvent(
                            "usage_reported",
                            dict(
                                input_tokens=stats.get("input_tokens"),
                                output_tokens=stats.get("output_tokens"),
                                cache_read_tokens=stats.get("cached"),
                                cache_write_tokens=None,
                                reported_cost=None,
                                currency=None,
                                usage_source="native_cli",
                            ),
                        )
                    )
                if raw.get("status") not in {None, "success"}:
                    events.append(AgentEvent("run_failed", {"message": str(raw.get("error") or raw.get("status"))}))
            elif kind == "error":
                events.append(AgentEvent("run_failed", {"message": str(raw.get("message") or raw.get("error") or "gemini_error")}))
        return events
