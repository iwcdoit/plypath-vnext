"""Runtime definitions, independent of tasks and provider model names."""

from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass

from ..domain import DomainError


@dataclass(frozen=True)
class RuntimeDefinition:
    id: str
    name: str
    executables: tuple[str, ...]
    protocol: str = "native_json"
    config_env: str | None = None
    acp_args: tuple[str, ...] = ()
    login_args: tuple[str, ...] = ()
    models_args: tuple[str, ...] = ()
    docs: str = ""


RUNTIMES = {
    item.id: item
    for item in (
        RuntimeDefinition(
            "codex_cli",
            "Codex",
            ("codex",),
            config_env="CODEX_HOME",
            login_args=("login",),
            docs="https://learn.chatgpt.com/docs/auth",
        ),
        RuntimeDefinition(
            "claude_code_cli",
            "Claude Code",
            ("claude",),
            config_env="CLAUDE_CONFIG_DIR",
            login_args=("auth", "login"),
            docs="https://code.claude.com/docs/en/settings",
        ),
        RuntimeDefinition(
            "deepseek_harness",
            "DeepSeek Harness",
            ("dsh",),
            docs="https://github.com/deepseek-ai/DeepSeek-Harness",
        ),
        RuntimeDefinition(
            "antigravity_cli",
            "Antigravity",
            ("agy",),
            login_args=("acp", "--login"),
            models_args=("models",),
            docs="https://antigravity.google/docs/cli/reference",
        ),
        RuntimeDefinition(
            "gemini_cli",
            "Gemini",
            ("gemini",),
            config_env="GEMINI_CLI_HOME",
            docs="https://github.com/google-gemini/gemini-cli",
        ),
        RuntimeDefinition(
            "opencode_cli",
            "OpenCode",
            ("opencode",),
            "acp",
            "XDG_DATA_HOME",
            ("acp",),
            ("auth", "login"),
            ("models",),
            "https://opencode.ai/docs/cli/",
        ),
        RuntimeDefinition(
            "qoder_cli",
            "Qoder",
            ("qoder", "qodercli"),
            config_env="QODER_CONFIG_DIR",
            acp_args=("--acp",),
            models_args=("--list-models",),
            docs="https://docs.qoder.com/cli/cli-reference",
        ),
        RuntimeDefinition(
            "cursor_cli",
            "Cursor",
            ("cursor-agent", "agent"),
            "acp",
            "CURSOR_CONFIG_DIR",
            ("acp",),
            ("login",),
            ("--list-models",),
            "https://cursor.com/docs/cli/acp",
        ),
        RuntimeDefinition("acp", "其他 ACP Runtime", (), "acp", docs="https://agentclientprotocol.com/"),
    )
}


def definition(runtime_id: str) -> RuntimeDefinition:
    if runtime_id not in RUNTIMES:
        raise DomainError("unsupported_adapter", "尚未登记此运行时，请使用标准 ACP 接入", 422)
    return RUNTIMES[runtime_id]


def inventory() -> list[dict]:
    return [
        {
            **asdict(item),
            "installed": bool(
                path := next((shutil.which(x) for x in item.executables if shutil.which(x)), None)
            ),
            "executable": path,
            "isolation": "native_directory" if item.config_env else "native_only",
            "fast": item.id == "codex_cli",
        }
        for item in RUNTIMES.values()
    ]


def validate_configuration(profile: dict, model=None, effort=None, speed="native"):
    runtime = definition(profile["adapter"])
    catalog = profile.get("model_catalog") or {}
    known = next((x for x in catalog.get("models", []) if x["id"] == model), None)
    if speed != "native" and runtime.id != "codex_cli":
        if runtime.id != "claude_code_cli" or (
            speed == "fast" and (not known or known.get("fast") is not True)
        ):
            raise DomainError(
                "speed_unsupported", "仅 Codex 或目录确认支持的 Claude 模型可用此 Fast 加速档", 422
            )
    if effort and runtime.id not in {
        "codex_cli",
        "claude_code_cli",
        "antigravity_cli",
        "qoder_cli",
        "opencode_cli",
        "cursor_cli",
        "acp",
    }:
        raise DomainError("reasoning_override_unsupported", "此 Runtime 的推理强度由原生配置管理", 422)
    if model and runtime.id == "deepseek_harness" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,199}", model):
        raise DomainError("invalid_model_id", "请输入 DeepSeek 原生账号可用的模型 ID", 422)
    if (
        known
        and effort
        and not known.get("reasoning_unknown")
        and effort not in known.get("reasoning_efforts", [])
    ):
        raise DomainError("reasoning_override_unsupported", "此模型不支持已选推理强度", 422)
    if known and speed == "fast" and known.get("fast") is False:
        raise DomainError("speed_unsupported", "此模型不支持原生 Fast", 422)
