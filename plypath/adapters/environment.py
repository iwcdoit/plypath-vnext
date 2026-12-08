"""Honor the existing OS proxy without changing machine or account settings."""

from __future__ import annotations

import os
import sys
from urllib.request import getproxies


def native_environment(bridge_env: dict | None = None, profile: dict | None = None) -> dict:
    environment = os.environ.copy()
    if sys.platform == "darwin":
        proxies = getproxies()
        for scheme, variable in (
            ("http", "HTTP_PROXY"),
            ("https", "HTTPS_PROXY"),
            ("all", "ALL_PROXY"),
            ("no", "NO_PROXY"),
        ):
            if proxies.get(scheme) and variable not in environment and variable.lower() not in environment:
                environment[variable] = proxies[scheme]
        if proxies and "NO_PROXY" not in environment and "no_proxy" not in environment:
            environment["NO_PROXY"] = "localhost,127.0.0.1,::1"
    connection = (profile or {}).get("connection_snapshot") or {}
    if connection.get("config_dir"):
        from .registry import definition
        runtime = definition(profile["adapter"])
        directory = connection["config_dir"]
        environment[runtime.config_env] = directory
        # Isolated connections must not accidentally inherit another account's
        # credentials or shared service/socket routing from the host process.
        variables = {
            "codex_cli": ["OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_ACCESS_TOKEN",
                          "OPENAI_IDENTITY_TOKEN", "OPENAI_IDENTITY_TOKEN_FILE"],
            "claude_code_cli": ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"],
            "qoder_cli": ["QODER_PERSONAL_ACCESS_TOKEN"],
            "cursor_cli": ["CURSOR_API_KEY", "CURSOR_AUTH_TOKEN"],
            "opencode_cli": ["OPENCODE_SERVER_URL", "OPENCODE_SERVER_USERNAME", "OPENCODE_SERVER_PASSWORD"],
        }
        for variable in variables.get(runtime.id, []):
            environment.pop(variable, None)
        if runtime.id == "codex_cli":
            environment["CODEX_SQLITE_HOME"] = directory
        if runtime.id == "opencode_cli":
            from pathlib import Path
            for variable, suffix in (("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"),
                                     ("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state")):
                environment[variable] = str(Path(directory) / suffix)
            environment["OPENCODE_DB"] = str(Path(directory) / "data/opencode/opencode.db")
    environment.update(bridge_env or {})
    return environment


def native_prefix(profile: dict) -> list[str]:
    argv = [profile["executable"]]
    if profile.get("adapter") == "codex_cli" and (profile.get("connection_snapshot") or {}).get("mode") == "isolated":
        argv += ["-c", 'cli_auth_credentials_store="file"']
    return argv
