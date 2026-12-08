"""Launch an existing local Codex MCP definition without copying its secrets."""

from __future__ import annotations

import argparse
import os
import sys
import tomllib
from pathlib import Path


def resolve_definition(
    config_path: Path, server_name: str, ambient: dict[str, str]
) -> tuple[list[str], dict]:
    definitions = tomllib.loads(config_path.read_text()).get("mcp_servers", {})
    definition = definitions.get(server_name)
    if not isinstance(definition, dict) or definition.get("enabled", True) is False:
        raise ValueError("The source MCP server is missing or disabled")
    command, arguments = definition.get("command"), definition.get("args", [])
    if (
        not isinstance(command, str)
        or not command
        or not isinstance(arguments, list)
        or any(not isinstance(value, str) for value in arguments)
    ):
        raise ValueError("Only an existing stdio MCP command may be forwarded")
    configured = definition.get("env", {})
    if not isinstance(configured, dict) or any(not isinstance(value, str) for value in configured.values()):
        raise ValueError("The source MCP environment must contain strings")
    environment = dict(ambient)
    environment.update(configured)
    return [command, *arguments], environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--server", required=True)
    args = parser.parse_args()
    try:
        command, environment = resolve_definition(args.source, args.server, os.environ)
        os.execvpe(command[0], command, environment)
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        # Configuration and process errors can contain credential values; keep
        # this wrapper's diagnostics to the public server identity.
        print(f"Unable to start configured MCP server: {args.server}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
