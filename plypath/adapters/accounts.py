"""Read account/limits through native commands, never from credential stores."""

from __future__ import annotations

import asyncio
import hashlib
import json

from ..domain import now
from .environment import native_environment, native_prefix
from .rpc import ChildRPC


async def account_status(profile: dict, limits=True) -> dict:
    result = dict(
        authenticated="unknown",
        account_mode="unknown",
        identity=None,
        email=None,
        plan=None,
        limits=None,
        detected_at=now(),
        source="native_cli",
        reason=None,
    )
    rpc = None
    drain = None
    try:
        if profile["adapter"] == "codex_cli":
            rpc = await ChildRPC.start(
                [*native_prefix(profile), "app-server", "--listen", "stdio://"],
                native_environment(profile=profile),
            )
            drain = asyncio.create_task(rpc.discard_stderr())
            await rpc.request("initialize", {"clientInfo": {"name": "plypath", "version": "0.2.0"}})
            await rpc.send({"method": "initialized"})
            status = await rpc.request("account/read", {"refreshToken": False})
            account = status.get("account") or {}
            kind = account.get("type")
            result.update(
                authenticated="yes" if account else "no",
                email=account.get("email"),
                plan=account.get("planType"),
                account_mode="subscription"
                if kind == "chatgpt"
                else "api_key"
                if kind == "apiKey"
                else "unknown",
                source="native_account_read",
            )
            if account:
                result["identity"] = hashlib.sha256(
                    json.dumps(
                        {key: account.get(key) for key in ("type", "email", "planType")}, sort_keys=True
                    ).encode()
                ).hexdigest()
            if kind == "chatgpt" and limits:
                try:
                    raw = await rpc.request("account/rateLimits/read", {}, timeout=6)

                    def window(value):
                        return {
                            key: value.get(key) for key in ("usedPercent", "windowDurationMins", "resetsAt")
                        }

                    windows = raw.get("rateLimits") or {}
                    result["limits"] = {
                        key: window(windows[key])
                        for key in ("primary", "secondary")
                        if isinstance(windows.get(key), dict)
                    } or None
                except (ValueError, asyncio.TimeoutError):
                    pass
        elif profile["adapter"] == "claude_code_cli":
            process = await asyncio.create_subprocess_exec(
                *native_prefix(profile),
                "auth",
                "status",
                env=native_environment(profile=profile),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                out, _ = await asyncio.wait_for(process.communicate(), 10)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            status = json.loads(out)
            result.update(
                authenticated="yes" if status.get("loggedIn") else "no",
                email=status.get("email"),
                plan=status.get("subscriptionType"),
                account_mode="subscription" if status.get("authMethod") == "claude.ai" else "unknown",
            )
            if status.get("loggedIn"):
                result["identity"] = hashlib.sha256(str(status.get("email")).encode()).hexdigest()
        elif profile["adapter"] == "antigravity_cli":
            process = await asyncio.create_subprocess_exec(
                *native_prefix(profile),
                "usage",
                "--json",
                env=native_environment(profile=profile),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(process.communicate(), 15)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            raw_text = (out + err).decode(errors="replace")
            try:
                data = json.loads(out)
            except (ValueError, TypeError):
                data = {}
            if data.get("status") == "SUCCESS":
                result.update(
                    authenticated="yes",
                    account_mode="subscription",
                    plan="Antigravity",
                    source="native_cli_usage",
                )
                limits_map = {}
                groups = (((data.get("command") or {}).get("data") or {}).get("groups") or [])
                for group in groups:
                    for bucket in group.get("buckets") or []:
                        rem = bucket.get("remaining_fraction")
                        if not isinstance(rem, (int, float)):
                            continue
                        bucket_id = bucket.get("id") or f"{group.get('name', 'quota')}-{bucket.get('window', '')}"
                        window = bucket.get("window")
                        limits_map[bucket_id] = {
                            "usedPercent": max(0, min(100, round((1.0 - float(rem)) * 100))),
                            "windowDurationMins": 300 if window == "5h" else 10080 if window == "weekly" else None,
                            "resetsAt": bucket.get("reset_time"),
                        }
                if limits_map:
                    result["limits"] = limits_map
            elif "auth" in raw_text.lower() or "login" in raw_text.lower():
                result.update(authenticated="no", source="native_cli_usage")
        elif profile["adapter"] == "cursor_cli":
            process = await asyncio.create_subprocess_exec(
                *native_prefix(profile),
                "status",
                env=native_environment(profile=profile),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(process.communicate(), 10)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            text = (out + err).decode(errors="replace").lower()
            if "not logged in" in text or "not authenticated" in text:
                result["authenticated"] = "no"
            elif process.returncode == 0 and ("logged in" in text or "authenticated" in text):
                result["authenticated"] = "yes"
            result["source"] = "native_cli_status"
        else:
            result["reason"] = "原生客户端未提供已接入的账号与额度查询，请使用原生账号页面"
    except (OSError, ValueError, KeyError, asyncio.TimeoutError):
        result["reason"] = "账号状态暂不可读取；任务与历史成果保持可用"
    finally:
        if rpc:
            await rpc.close()
        if drain:
            await drain
    return result
