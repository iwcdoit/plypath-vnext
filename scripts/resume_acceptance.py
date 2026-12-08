"""Use the final explicitly authorized call after the observed parser fix.

This is a continuation, not an unbounded retry. The initial failure is retained
as an implementation defect; offline replay is labelled separately from Live.
"""

import argparse
import asyncio
import json
import time

from live_acceptance import ROOT, Budget, export_run, wait_run, write

from plypath.adapters import NativeAdapter
from plypath.kernel import Kernel
from plypath.runtime import Runner
from plypath.workspace import git


async def execute():
    report = ROOT / "artifacts/real-e2e/2026-11-12"
    budget = Budget(report / "authorization.json", existing=True)
    kernel = Kernel(report / "runtime-state")
    tasks = kernel.store.list("tasks")
    if len(tasks) != 1:
        raise RuntimeError("Expected the single original acceptance task")
    task = tasks[0]
    initial = kernel.store.list("runs", task_id=task["id"])
    if len(initial) != 1 or initial[0].get("exit_code") != 0 or not initial[0].get("session_ref"):
        raise RuntimeError("Cannot establish a completed original native session")
    raw = kernel.artifacts.resolve(initial[0]["raw_events_ref"]).read_text().splitlines()
    events = []
    for line in raw:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if item.get("type"):
            events += NativeAdapter("codex_cli").normalize(item)
    if any(e.kind == "run_failed" for e in events) or not any(e.kind == "usage_reported" for e in events):
        raise RuntimeError("Original session lacks the expected successful terminal evidence")
    write(
        report / "protocol-replay-after-fix.json",
        {
            "type": "offline_protocol_replay_not_live",
            "original_run_id": initial[0]["id"],
            "original_state": initial[0]["state"],
            "actual_exit_code": initial[0]["exit_code"],
            "normalized_terminal_failures": 0,
            "normalized_diagnostic_count": sum(e.kind == "diagnostic" for e in events),
            "reason": "Transient native reconnect events must not override the successful terminal result",
        },
    )
    runner = Runner(kernel)
    await runner.start()
    try:
        budget.charge("native_session_continuation_after_parser_fix")
        started = time.monotonic()
        run = kernel.resume(task["id"], None, "final-authorized-session-continuation")
        run = await wait_run(kernel, run["id"])
        export_run(kernel, task["id"], run, report / "plypath-resume")
        results = json.loads((report / "results.json").read_text())
        results["resume"] = {
            "state": run["state"],
            "error": run.get("error"),
            "elapsed_seconds": time.monotonic() - started,
            "resume_mode": run["resume_mode"],
            "session_ref": run.get("session_ref"),
            "same_native_session": run.get("session_ref") == initial[0]["session_ref"],
            "runtime_commit": git(ROOT, "rev-parse", "HEAD").stdout.strip(),
            "usage": run["usage"],
            "pid": run.get("pid"),
        }
        results["task_state_after_fix"] = kernel.task(task["id"])["status"]
        results["initial_app_outcome"] = "implementation_defect_transient_error_misclassified"
        write(report / "results.json", results)
        print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)
    finally:
        await runner.stop()
        kernel.store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    arguments = parser.parse_args()
    if arguments.execute:
        asyncio.run(execute())
    else:
        print("No inference requested. --execute uses only the last call in the original three-call journal.")
