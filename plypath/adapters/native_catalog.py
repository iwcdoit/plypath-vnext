"""Metadata commands for runtimes without a separate model-list RPC."""

from __future__ import annotations

import asyncio
import json
import os
import signal

from ..domain import now
from .environment import native_environment


async def read_catalog(profile):
    report = dict(
        models=[],
        source="unknown",
        detected_at=now(),
        access_verified=False,
        reason="此版本未返回原生模型目录，可沿用原生设置",
    )
    claude = profile["adapter"] == "claude_code_cli"
    argv = [
        profile["executable"],
        *(
            ["--print", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json"]
            if claude
            else ["--list-models"]
        ),
    ]
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=native_environment(profile=profile),
            start_new_session=True,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        payload = (
            (
                json.dumps(
                    {
                        "type": "control_request",
                        "request_id": "plypath-catalog",
                        "request": {"subtype": "initialize"},
                    }
                )
                + "\n"
            ).encode()
            if claude
            else b""
        )
        out, _ = await asyncio.wait_for(process.communicate(payload), 15)
        raw_models = []
        if claude:
            for line in out.decode(errors="replace").splitlines():
                try:
                    raw = json.loads(line)
                except ValueError:
                    continue
                response = raw.get("response") or {}
                if raw.get("type") == "control_response" and response.get("request_id") == "plypath-catalog":
                    raw_models = (response.get("response") or {}).get("models", [])
        else:
            raw = json.loads(out)
            raw_models = raw if isinstance(raw, list) else raw.get("models", raw.get("data", []))
        for model in raw_models:
            identifier = model.get("value") or model.get("id") or model.get("modelId") or model.get("model")
            if not isinstance(identifier, str):
                continue
            report["models"].append(
                dict(
                    id=identifier,
                    name=model.get("displayName") or model.get("name") or identifier,
                    reasoning_efforts=model.get("supportedEffortLevels", model.get("reasoning_efforts", [])),
                    fast=model.get("supportsFastMode"),
                    state="available",
                    access_verified=False,
                )
            )
        if report["models"]:
            report.update(source="native_cli_metadata", reason=None)
    except (OSError, ValueError, TypeError, asyncio.TimeoutError):
        pass
    finally:
        if process and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                await asyncio.wait_for(process.wait(), 2)
            except asyncio.TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            except ProcessLookupError:
                pass
    return report
