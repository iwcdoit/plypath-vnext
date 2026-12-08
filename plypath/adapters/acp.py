"""ACP v1 client: sessions, configuration, MCP, events and human permissions."""

from __future__ import annotations

import asyncio
import base64
import tempfile
from pathlib import Path

from .. import bridge
from ..domain import DomainError, now
from .environment import native_environment
from .registry import definition
from .rpc import ChildRPC


def arguments(profile):
    runtime = definition(profile["adapter"])
    return [
        profile["executable"],
        *(profile.get("runtime_args") if profile.get("runtime_args") is not None else runtime.acp_args),
    ]


async def initialize(rpc):
    return await rpc.request(
        "initialize",
        {
            "protocolVersion": 1,
            "clientInfo": {"name": "plypath", "version": "0.2.0"},
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        },
    )


def flatten_options(option):
    result = []
    for entry in option.get("options", []):
        result.extend(entry.get("options", [entry]))
    return result


def session_catalog(session):
    configs = session.get("configOptions", [])
    model_option = next((x for x in configs if x.get("category") == "model"), None)
    thought = next((x for x in configs if x.get("category") == "thought_level"), None)
    efforts = [x["value"] for x in flatten_options(thought or {})]
    raw_models = (session.get("models") or {}).get("availableModels", [])
    models = [
        dict(
            id=x["modelId"],
            name=x.get("name", x["modelId"]),
            reasoning_efforts=efforts,
            fast=None,
            state="available",
            access_verified=False,
        )
        for x in raw_models
    ]
    if model_option:
        models = [
            dict(
                id=x["value"],
                name=x.get("name", x["value"]),
                reasoning_efforts=efforts,
                fast=None,
                state="available",
                access_verified=False,
            )
            for x in flatten_options(model_option)
        ]
    current = (
        model_option.get("currentValue")
        if model_option
        else (session.get("models") or {}).get("currentModelId")
    )
    for model in models:
        model["reasoning_unknown"] = model["id"] != current
        if model["reasoning_unknown"]:
            model["reasoning_efforts"] = []
    return dict(
        models=models,
        config_options=configs,
        detected_at=now(),
        source="native_acp_session_metadata",
        access_verified=False,
        reason=None if models else "原生 ACP 未返回模型目录，可沿用原生模型",
    )


async def inspect(profile, models=False):
    rpc = await ChildRPC.start(arguments(profile), native_environment(profile=profile))
    drain = asyncio.create_task(rpc.discard_stderr())
    try:
        info = await initialize(rpc)
        if not models:
            return info
        if profile["adapter"] == "cursor_cli" and any(
            m.get("id") == "cursor_login" for m in info.get("authMethods", [])
        ):
            from .accounts import account_status

            status = await account_status(profile)
            if status["authenticated"] != "yes":
                raise ValueError("native_auth_required")
            await rpc.request("authenticate", {"methodId": "cursor_login"})
        with tempfile.TemporaryDirectory(prefix="plypath-model-catalog-") as cwd:
            session = await rpc.request("session/new", {"cwd": cwd, "mcpServers": []})
            if profile.get("model"):
                option = next(
                    (x for x in session.get("configOptions", []) if x.get("category") == "model"), None
                )
                if option:
                    response = await rpc.request(
                        "session/set_config_option",
                        {
                            "sessionId": session["sessionId"],
                            "configId": option["id"],
                            "value": profile["model"],
                        },
                    )
                    session["configOptions"] = response.get("configOptions", session["configOptions"])
                elif session.get("models"):
                    await rpc.request(
                        "session/set_model", {"sessionId": session["sessionId"], "modelId": profile["model"]}
                    )
                    session["models"]["currentModelId"] = profile["model"]
            return session_catalog(session)
    finally:
        await rpc.close()
        await drain


async def start(profile, request, handle_class):
    if request["workspace_mode"] == "read_only":
        raise DomainError("readonly_unsupported", "此 ACP Runtime 尚未验证强制只读边界", 422)
    rpc = await ChildRPC.start(
        arguments(profile),
        native_environment(request.get("bridge_env"), profile),
        cwd=request["cwd"],
        permission=request.get("permission_callback"),
    )
    try:
        info = await initialize(rpc)
        if profile["adapter"] == "cursor_cli" and any(
            m.get("id") == "cursor_login" for m in info.get("authMethods", [])
        ):
            await rpc.request("authenticate", {"methodId": "cursor_login"})
        command = bridge.command()
        params = {
            "cwd": request["cwd"],
            "mcpServers": [
                {
                    "name": "plypath",
                    "command": command[0],
                    "args": command[1:],
                    "env": [
                        {"name": key, "value": value} for key, value in request.get("bridge_env", {}).items()
                    ],
                }
            ],
        }
        session_ref = request.get("session_ref")
        if session_ref and info.get("agentCapabilities", {}).get("loadSession"):
            session = await rpc.request("session/load", {**params, "sessionId": session_ref})
        else:
            session = await rpc.request("session/new", params)
            session_ref = session["sessionId"]
        effective = {
            "model": (session.get("models") or {}).get("currentModelId"),
            "source": "native_acp",
            "service_tier": None,
            "reasoning_effort": None,
        }
        for category, field in (("model", "model"), ("thought_level", "reasoning_effort")):
            value = profile.get(field)
            if not value:
                continue
            option = next(
                (x for x in session.get("configOptions", []) if x.get("category") == category), None
            )
            if option:
                if value not in [x["value"] for x in flatten_options(option)]:
                    raise DomainError(
                        "native_option_unavailable", "原生会话不支持所选模型或推理档，请刷新目录", 422
                    )
                reply = await rpc.request(
                    "session/set_config_option",
                    {"sessionId": session_ref, "configId": option["id"], "value": value},
                )
                session["configOptions"] = reply.get("configOptions", session["configOptions"])
                selected = next((x for x in session["configOptions"] if x["id"] == option["id"]), {})
                effective[field] = selected.get("currentValue")
            elif category == "model" and value in [
                x["modelId"] for x in (session.get("models") or {}).get("availableModels", [])
            ]:
                await rpc.request("session/set_model", {"sessionId": session_ref, "modelId": value})
                effective["model"] = value
            else:
                raise DomainError("native_option_unavailable", "此原生会话没有提供所选配置能力", 422)
        handle = handle_class(rpc.process)
        handle.rpc, handle.session_ref, handle.effective = rpc, session_ref, effective
        blocks = [{"type": "text", "text": request["prompt"]}]
        if info.get("agentCapabilities", {}).get("promptCapabilities", {}).get("image"):
            for attachment in request.get("attachments", []):
                if attachment.get("mime_type") in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                    blocks.append({"type": "image", "mimeType": attachment["mime_type"],
                        "data": base64.b64encode(Path(attachment["path"]).read_bytes()).decode()})
        handle.prompt = asyncio.create_task(
            rpc.request(
                "session/prompt",
                {"sessionId": session_ref, "prompt": blocks},
                timeout=None,
            )
        )

        def done(task):
            # Wake the event consumer even when the native server stays alive.
            rpc.notifications.put_nowait({"prompt_completed": True})

        handle.prompt.add_done_callback(done)
        return handle
    except BaseException:
        await rpc.close()
        raise


async def events(handle, event_class):
    yield event_class("session_ref", {"session_ref": handle.session_ref})
    yield event_class("configuration_reported", handle.effective)
    text = []
    try:
        while True:
            raw = await handle.rpc.notifications.get()
            if raw is None or raw.get("prompt_completed"):
                break
            yield event_class("raw", {"text": __import__("json").dumps(raw, ensure_ascii=False)})
            if raw.get("method") != "session/update":
                continue
            update = raw["params"].get("update", {})
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk" and update.get("content", {}).get("type") == "text":
                chunk = update["content"]["text"]
                text.append(chunk)
                yield event_class("text_delta", {"text": chunk})
            elif kind in {"tool_call", "tool_call_update"}:
                native = {
                    **update,
                    "id": update.get("toolCallId"),
                    "type": "mcp_tool_call",
                    "tool": update.get("title", "原生工具"),
                    "arguments": update.get("rawInput"),
                    "result": update.get("content"),
                    "status": update.get("status", "running"),
                }
                yield event_class(
                    "tool_finished" if update.get("status") in {"completed", "failed"} else "tool_started",
                    {"native_item": native},
                )
        result = await handle.prompt
        if text:
            yield event_class("text_final", {"text": "".join(text), "phase": "final"})
        stop = result.get("stopReason")
        handle.exit_code_override = 0 if stop == "end_turn" else 1
        if stop != "end_turn":
            yield event_class("run_failed", {"message": "native_stop_" + str(stop)})
    except (OSError, ValueError) as exc:
        handle.exit_code_override = 1
        yield event_class("run_failed", {"message": str(exc)})
    finally:
        await handle.rpc.close()
