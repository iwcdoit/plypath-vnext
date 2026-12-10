"""Connections reference native auth stores; Plypath never opens token files."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .adapters.registry import definition
from .domain import DomainError, now


def connection_for_profile(store, profile: dict) -> dict:
    key = profile.get("connection_id") or (profile["adapter"].replace("_", "-") + "-native")
    records = store.list("account_connections", id=key)
    return (
        records[0]
        if records
        else dict(
            id=key,
            runtime_id=profile["adapter"],
            mode="native",
            enabled=True,
            name="本机原生账号",
            config_dir=None,
            generation=0,
        )
    )


def bind_profile(store, profile: dict, require_enabled=True) -> dict:
    connection = connection_for_profile(store, profile)
    if require_enabled and not connection.get("enabled", True):
        raise DomainError("connection_disabled", "账号连接已停用", 422)
    if connection["runtime_id"] != profile["adapter"]:
        raise DomainError("connection_runtime_mismatch", "账号连接与 Runtime 不匹配", 422)
    return {**profile, "connection_id": connection["id"], "connection_snapshot": connection}


def session_binding(profile: dict) -> str:
    import json

    connection = profile.get("connection_snapshot") or {}
    values = {
        key: profile.get(key)
        for key in ("adapter", "executable", "connection_id", "model", "reasoning_effort")
    }
    values.update(config_dir=connection.get("config_dir"), generation=connection.get("generation", 0),
                  identity=(connection.get("status") or {}).get("identity"))
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def select_owner(store, workspace_mode="isolated_write", allow_account_balance=False, health=None) -> str:
    import shutil

    preferences = store.list("workspace_preferences", id="workspace")
    preferred = preferences[0].get("default_owner_profile_id") if preferences else None
    profiles = [
        p
        for p in store.list("agent_profiles")
        if p["enabled"] and connection_for_profile(store, p).get("enabled", True)
    ]
    profiles = [
        p
        for p in profiles
        if shutil.which(p["executable"])
        and (p.get("capability") or {}).get("availability") != "unavailable"
        and (connection_for_profile(store, p).get("status") or {}).get("authenticated") != "no"
        and not (health and health.cooldown_for(p["id"]))
    ]
    profiles = [
        p
        for p in profiles
        if (
            workspace_mode != "read_only"
            or p["adapter"] in {"codex_cli", "deepseek_harness", "claude_code_cli", "antigravity_cli", "gemini_cli"}
        )
        and (
            allow_account_balance
            or (
                p["adapter"] != "deepseek_harness"
                and (p.get("capability") or {}).get("account_mode") != "native_wallet"
            )
        )
    ]
    profiles.sort(
        key=lambda p: (p["id"] != preferred, (p.get("capability") or {}).get("authenticated") != "yes")
    )
    if not profiles:
        raise DomainError("no_available_owner", "没有可启动的负责人，请在 Runtime 与账号中检查连接", 422)
    return profiles[0]["id"]


def create_connection(kernel, values: dict) -> dict:
    if not values.get("name", "").strip():
        raise DomainError("invalid_connection_name", "请填写连接名称", 422)
    values = {**values, "name": values["name"].strip()}
    runtime = definition(values["runtime_id"])
    mode = values.get("mode", "isolated")
    directory = None
    if mode != "native":
        if not runtime.config_env:
            raise DomainError("config_isolation_unsupported", "此 Runtime 尚未提供可用的账号目录隔离", 422)
        if mode == "external":
            directory = Path(values["config_dir"]).expanduser().resolve(strict=True)
            if not directory.is_dir():
                raise DomainError("invalid_config_dir", "请选择原生配置文件夹", 422)
        else:
            directory = kernel.data_dir / "connections" / values["id"]
    with kernel.store.transaction():
        if kernel.store.list("account_connections", id=values["id"]):
            raise DomainError("connection_exists", "连接标识已存在，请编辑已有连接")
        if mode == "native" and any(
            x["runtime_id"] == runtime.id and x["mode"] == "native"
            for x in kernel.store.list("account_connections")
        ):
            raise DomainError(
                "duplicate_native_connection", "本机原生连接已存在；其他账号请使用独立目录", 422
            )
        if directory:
            if any(x.get("config_dir") == str(directory) for x in kernel.store.list("account_connections")):
                raise DomainError("duplicate_config_dir", "此原生目录已连接，不能作为两个独立账号", 422)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        record = kernel.store.insert(
            "account_connections",
            {
                **values,
                "mode": mode,
                "config_dir": str(directory) if directory else None,
                "generation": 0,
                "created_at": now(),
                "status": None,
                "enabled": True,
            },
        )
        return record


def update_connection_status(kernel, connection_id: str, status: dict):
    with kernel.store.transaction():
        current = kernel.store.get("account_connections", connection_id)
        old = (current.get("status") or {}).get("identity")
        confirmed = status.get("authenticated") in {"yes", "no"}
        changed = old is not None and confirmed and old != status.get("identity")
        if not confirmed:
            status = {**status, "identity": old}
        if changed:
            for profile in kernel.store.list("agent_profiles"):
                if profile.get("connection_id") == connection_id:
                    kernel.store.patch("agent_profiles", profile["id"], model_catalog=None, capability=None)
        return kernel.store.patch(
            "account_connections",
            connection_id,
            status=status,
            generation=current.get("generation", 0) + int(changed),
            checked_at=now(),
        )
