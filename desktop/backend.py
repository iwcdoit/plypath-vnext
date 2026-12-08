"""Entry point for the bundled desktop service and its collaboration bridge."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from plypath import bridge, git_hooks
from plypath.api import create_app
from plypath.launch import reserve_listener


def desktop_server() -> None:
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    arguments = parser.parse_args(sys.argv[2:])
    listener = reserve_listener(0, arguments.data_dir, native_runs_enabled=True)
    if listener is None:
        raise RuntimeError("Failed to reserve a local desktop service socket")
    try:
        port = listener.getsockname()[1]
        print(json.dumps({"port": port}), flush=True)
        # stdout is a one-line startup protocol. The desktop stops reading it
        # after the port announcement; access logs must never fill that pipe.
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(arguments.data_dir),
                host="127.0.0.1",
                port=port,
                log_level="info",
            )
        )
        server.run(sockets=[listener])
    finally:
        listener.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--plypath-bridge":
        bridge.main()
    elif len(sys.argv) > 1 and sys.argv[1] == "--plypath-git-hook":
        sys.argv.pop(1)
        git_hooks.main()
    elif len(sys.argv) > 1 and sys.argv[1] == "--desktop-serve":
        desktop_server()
    else:
        raise SystemExit("This helper is launched by the Plypath desktop application.")
