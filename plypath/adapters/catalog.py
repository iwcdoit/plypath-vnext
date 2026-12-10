"""Read a native model catalog without starting a thread or inference turn."""

from __future__ import annotations

import asyncio
import json
import os
import signal

from ..domain import now
from .environment import native_environment, native_prefix


async def model_catalog(profile: dict) -> dict:
    report = dict(models=[], detected_at=now(), source="unknown", access_verified=False,
                  reason="此运行时尚未接入模型目录，请沿用原生设置")
    if profile["adapter"] == "deepseek_harness":
        from .deepseek import native_model
        try:
            current = native_model()
        except (OSError, ValueError):
            return {**report, "reason": "请先在 DeepSeek 桌面选择原生账号的模型"}
        item = dict(id=current["model"], name=current["model"], reasoning_efforts=[], fast=False)
        return {**report, "models": [item], "source": "native_desktop_selection", "reason": None}
    if profile["adapter"] == "antigravity_cli":
        import re

        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                *native_prefix(profile),
                "models",
                env=native_environment(profile=profile),
                start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await asyncio.wait_for(process.communicate(), 20)
            models = []
            for raw_line in out.decode(errors="replace").splitlines():
                clean_line = raw_line.rsplit("\r", 1)[-1].strip()
                match = re.match(r"^([a-zA-Z0-9][a-zA-Z0-9._-]+)(?:\t+|\s{2,})(.+)$", clean_line)
                if not match:
                    continue
                model_id, display = match.group(1), match.group(2).strip()
                models.append(
                    dict(
                        id=model_id,
                        name=display,
                        reasoning_efforts=["low", "medium", "high", "xhigh", "max"],
                        fast=None,
                        state="available",
                        access_verified=False,
                    )
                )
            if models:
                return {**report, "models": models, "source": "native_cli_models", "reason": None}
            return {**report, "reason": "未从 agy models 读取到可用模型，请确认已完成 Antigravity 登录"}
        except (OSError, ValueError, asyncio.TimeoutError):
            return {**report, "reason": "原生模型目录暂不可读取，可沿用原生配置或稍后刷新"}
        finally:
            if process and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    await asyncio.wait_for(process.wait(), 2)
                except (ProcessLookupError, asyncio.TimeoutError):
                    if process.returncode is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        await process.wait()
    if profile["adapter"] in {"opencode_cli", "cursor_cli", "acp"}:
        from .acp import inspect
        try:
            return await asyncio.wait_for(inspect(profile, models=True), 20)
        except (OSError, ValueError, KeyError, asyncio.TimeoutError):
            report["reason"] = "原生 ACP 目录暂不可读取，请先检查 CLI 与原生登录"
            return report
    if profile["adapter"] in {"claude_code_cli", "qoder_cli"}:
        from .native_catalog import read_catalog
        native = await read_catalog(profile)
        if not native["models"] and profile["adapter"] == "qoder_cli":
            from .acp import inspect
            try:
                return await asyncio.wait_for(inspect(profile, models=True), 15)
            except (OSError, ValueError, KeyError, asyncio.TimeoutError):
                pass
        return native
    if profile["adapter"] != "codex_cli":
        return report
    process = None
    stderr = None
    try:
        process = await asyncio.create_subprocess_exec(
            *native_prefix(profile), "app-server", "--listen", "stdio://",
            env=native_environment(profile=profile), start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=4 * 1024 * 1024,
        )
        async def discard_errors():
            # Do not expose native configuration diagnostics or account data.
            while await process.stderr.read(65536):
                pass
        stderr = asyncio.create_task(discard_errors())

        async def request(method, params, request_id):
            process.stdin.write((json.dumps(dict(id=request_id, method=method, params=params)) + "\n").encode())
            await process.stdin.drain()
            while line := await process.stdout.readline():
                data = json.loads(line)
                if data.get("id") == request_id:
                    if data.get("error"):
                        raise ValueError("native_catalog_error")
                    return data["result"]
            raise ValueError("native_catalog_closed")

        async def discover():
            await request("initialize", {"clientInfo": {"name": "plypath", "title": "Plypath", "version": "0.1.0"}}, 1)
            process.stdin.write(b'{"method":"initialized"}\n')
            await process.stdin.drain()
            result, models, cursor = {}, [], None
            for index in range(5):
                params = {"limit": 100, "includeHidden": False}
                if cursor:
                    params["cursor"] = cursor
                result = await request("model/list", params, index + 2)
                for model in result.get("data", []):
                    if not isinstance(model.get("model"), str) or model.get("hidden"):
                        continue
                    models.append(dict(
                        id=model["model"], name=model.get("displayName") or model["model"],
                        reasoning_efforts=[value["reasoningEffort"] for value in model.get("supportedReasoningEfforts", [])
                                           if isinstance(value.get("reasoningEffort"), str)],
                        default_reasoning_effort=model.get("defaultReasoningEffort"),
                        fast=("fast" in model["supportedServiceTiers"] if "supportedServiceTiers" in model else None),
                        state="catalog", access_verified=False,
                    ))
                cursor = result.get("nextCursor")
                if not cursor:
                    break
            return models

        models = await asyncio.wait_for(discover(), 12)
        report.update(models=models, source="native_app_server_model_list", reason=None)
    except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError):
        report["reason"] = "原生模型目录暂不可读取，可沿用原生配置或稍后刷新"
    finally:
        if process and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                await asyncio.wait_for(process.wait(), 2)
            except (ProcessLookupError, asyncio.TimeoutError):
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    await process.wait()
        if stderr:
            await stderr
    return report
