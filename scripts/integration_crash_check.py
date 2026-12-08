"""Actual Git integration + process kill + reconciliation; launches no agents."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys

import httpx
from extended_acceptance import REPORT, ROOT, write

from plypath.api import create_app
from plypath.kernel import Kernel
from plypath.workspace import git

DATA = REPORT / "runtime-state"
MARKER = REPORT / "integration-crash-marker.json"


def fault_server():
    import uvicorn

    app = create_app(DATA, run_agents=False)
    kernel = app.state.kernel
    original = kernel.workspaces.integrate

    def integrate_then_crash(project, action):
        if project["root_path"] != str(REPORT / "real-source-target"):
            raise RuntimeError("Fault injection is confined to the acceptance clone")
        commit = original(project, action)
        write(
            MARKER, {"action_id": action["id"], "commit": commit, "point": "after_git_before_database_result"}
        )
        with MARKER.open("rb") as marker:
            os.fsync(marker.fileno())
        os.kill(os.getpid(), signal.SIGKILL)

    kernel.workspaces.integrate = integrate_then_crash
    uvicorn.run(app, host="127.0.0.1", port=8790, log_level="warning")


async def check():
    if MARKER.exists():
        raise RuntimeError("This crash check has already run; inspect its recorded outcome")
    kernel = Kernel(DATA)
    try:
        if any(r["state"] in {"queued", "starting", "running"} for r in kernel.store.list("runs")):
            raise RuntimeError("All paid test runs must finish first")
        task = kernel.store.get("tasks", "T-eea481f656d94e26")
        project = kernel.store.get("projects", task["project_id"])
        if project["root_path"] != str(REPORT / "real-source-target"):
            raise RuntimeError("Unexpected project target")
        action = kernel.create_integration_action(task["current_deliverable_id"])
        before = git(project["root_path"], "rev-parse", "HEAD").stdout.strip()
    finally:
        kernel.store.close()
    with (REPORT / "integration-crash-server.log").open("ab") as log:
        server = subprocess.Popen(
            [sys.executable, __file__, "--fault-server"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:8790/api", timeout=15, headers={"X-Plypath-Request": "1"}
        ) as client:
            try:
                for _ in range(100):
                    try:
                        if (await client.get("/health")).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    await asyncio.sleep(0.1)
                try:
                    await client.post(
                        f"/actions/{action['id']}/respond",
                        json={"approve": True, "expected_commit": action["commit"]},
                    )
                except httpx.TransportError:
                    pass
                await asyncio.to_thread(server.wait, 15)
            finally:
                if server.poll() is None:
                    server.terminate()
                    await asyncio.to_thread(server.wait, 15)
    if server.returncode != -signal.SIGKILL or not MARKER.exists():
        raise RuntimeError("The real integration/crash fault point was not reached")
    kernel = Kernel(DATA)
    try:
        uncertain = kernel.store.get("human_actions", action["id"])
        assert uncertain["state"] == "executing"
        head_after_git = git(project["root_path"], "rev-parse", "HEAD").stdout.strip()
        assert head_after_git == action["commit"] and head_after_git != before
        kernel.recover()
        recovered = kernel.store.get("human_actions", action["id"])
        count = git(project["root_path"], "rev-list", "--count", "HEAD").stdout.strip()
        duplicate = kernel.respond(action["id"], True, action["commit"])
        assert recovered["state"] == duplicate["state"] == "executed"
        assert count == git(project["root_path"], "rev-list", "--count", "HEAD").stdout.strip()
        result = dict(
            action_id=action["id"],
            state_before_recovery=uncertain["state"],
            state_after_recovery=recovered["state"],
            process_exit=server.returncode,
            head_before=before,
            head_after=head_after_git,
            duplicate_created_no_commit=True,
            agent_calls=0,
            approval_source="authorized_test_driver_in_clone",
        )
        write(REPORT / "integration-crash-result.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        kernel.store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--fault-server", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fault_server:
        fault_server()
    elif args.execute:
        asyncio.run(check())
    else:
        print(
            "No agents are launched. --execute verifies integration crash recovery in the acceptance clone."
        )
