#!/usr/bin/env python3
"""Bounded real CLI acceptance. Never substitutes fixtures for model output.

No inference runs without --execute and the explicit three-call / zero-API cap.
One authorization journal prevents accidentally rerunning the budget.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import platform
import signal
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from plypath.adapters import NativeAdapter
from plypath.domain import TERMINAL_RUNS, new_id, redact
from plypath.kernel import Kernel
from plypath.runtime import Runner
from plypath.workspace import git

ROOT = Path(__file__).resolve().parents[1]
GOAL = """这是 Plypath vNext 的真实只读验收任务。
只检查 plypath/domain.py 和 plypath/kernel.py，不修改任何文件，不委托、不独立复核、不访问网络或业务 MCP。
请用原生 shell 实际执行 git status --porcelain，以及 python3 -B -c 'from plypath.domain import classify_failure; assert classify_failure("insufficient_quota") == "quota_exhausted"; print("CLASSIFICATION_CHECK_PASSED")'。
然后从真实源码指出：委托的幂等键在哪里；进程成功退出为什么不等于任务结束；新要求如何让旧确认失效。
输出不超过 500 字，列出准确代码位置；区分刚执行的小检查与尚未运行的项目完整测试。"""


def write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        redact(json.dumps(data, ensure_ascii=False, indent=2) if not isinstance(data, str) else data)
    )


class Budget:
    def __init__(self, path: Path, *, existing: bool = False):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a+")
        fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.file.seek(0)
        previous = self.file.read()
        if previous and not existing:
            raise RuntimeError("本次授权已经有调用记录；拒绝重新运行或自动重试")
        self.entries = json.loads(previous)["attempts"] if previous else []
        if existing and len(self.entries) != 2:
            raise RuntimeError("仅允许在两次已记录调用后使用剩余的一次授权")

    def charge(self, case: str):
        if len(self.entries) >= 3:
            raise RuntimeError("Three-call authorization exhausted")
        self.entries.append(
            {
                "case": case,
                "attempt": len(self.entries) + 1,
                "started_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            }
        )
        self.file.seek(0)
        self.file.truncate()
        json.dump(
            {"authorized_calls": 3, "external_api_usd_max": 0, "attempts": self.entries}, self.file, indent=2
        )
        self.file.flush()
        os.fsync(self.file.fileno())
        print(f"Real CLI attempt {len(self.entries)}/3: {case}", flush=True)


async def native(folder: Path, baseline: str, budget: Budget):
    workspace = folder / "worktree"
    branch = "plypath/eval/" + new_id("native").lower()
    git(ROOT, "worktree", "add", "-b", branch, str(workspace), baseline)
    folder.mkdir(parents=True, exist_ok=True)
    write(folder / "request.txt", GOAL)
    write(
        folder / "run-manifest.json",
        {
            "mode": "native_solo",
            "baseline": baseline,
            "branch": branch,
            "version": "codex-cli 0.166.0",
            "model": "native_configured_default",
            "sandbox": "read-only",
            "os": platform.platform(),
            "account": "local_subscription",
        },
    )
    budget.charge("native_readonly")
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        "codex",
        "--sandbox",
        "read-only",
        "exec",
        "--json",
        "-",
        cwd=workspace,
        start_new_session=True,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(GOAL.encode()), 300)
    except asyncio.TimeoutError:
        os.killpg(process.pid, signal.SIGTERM)
        await process.wait()
        raise RuntimeError("Native CLI timed out. No automatic retry.") from None
    elapsed = time.monotonic() - started
    write(folder / "raw-events.jsonl", out.decode(errors="replace"))
    write(folder / "stderr.txt", err.decode(errors="replace"))
    normalized, texts, usage = [], [], None
    adapter = NativeAdapter("codex_cli")
    for line in out.decode(errors="replace").splitlines():
        try:
            events = adapter.normalize(json.loads(line))
        except ValueError:
            continue
        for event in events:
            normalized.append({"kind": event.kind, "payload": event.payload})
            if event.kind == "text_delta":
                texts.append(event.payload["text"])
            if event.kind == "usage_reported":
                usage = event.payload
    write(
        folder / "normalized-events.jsonl", "\n".join(json.dumps(e, ensure_ascii=False) for e in normalized)
    )
    write(folder / "usage.json", usage or {"input_tokens": None, "reported_cost": None})
    status = git(workspace, "status", "--porcelain").stdout
    write(folder / "worktree-status.txt", status or "clean\n")
    write(folder / "outcome.md", "\n\n".join(texts) or "No model answer")
    return {
        "exit_code": process.returncode,
        "elapsed_seconds": elapsed,
        "dirty": bool(status),
        "usage": usage,
        "answer_present": bool(texts),
        "pid": process.pid,
    }


async def wait_run(kernel: Kernel, run_id: str, timeout: int = 300):
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        run = kernel.store.get("runs", run_id)
        if run["state"] in TERMINAL_RUNS:
            # The process state is persisted before its deliverable and lease.
            workspace = kernel.store.get("worktrees", run["worktree_id"]) if run.get("worktree_id") else None
            if not workspace or workspace.get("writer_run_id") is None:
                return run
        await asyncio.sleep(0.2)
    raise RuntimeError("Plypath run timed out. No automatic retry.")


def export_run(kernel: Kernel, task_id: str, run: dict, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    write(folder / "run-manifest.json", run)
    write(folder / "request.txt", GOAL)
    if run.get("raw_events_ref"):
        write(folder / "raw-events.jsonl", kernel.artifacts.resolve(run["raw_events_ref"]).read_text())
    events = [e for e in kernel.store.events(task_id) if e["run_id"] == run["id"]]
    write(folder / "normalized-events.jsonl", "\n".join(json.dumps(e, ensure_ascii=False) for e in events))
    write(folder / "usage.json", run["usage"])
    workspace = kernel.store.get("worktrees", run["worktree_id"]) if run.get("worktree_id") else None
    status = git(workspace["path"], "status", "--porcelain").stdout if workspace else "unavailable"
    write(folder / "worktree-status.txt", status or "clean\n")
    write(folder / "checks.txt", "Native tool output is in raw-events.jsonl. No full project test claim.\n")
    if run.get("result_ref"):
        write(folder / "outcome.md", kernel.artifacts.resolve(run["result_ref"]).read_text())
    else:
        write(folder / "outcome.md", f"No deliverable; state={run['state']}; error={run.get('error')}")


async def execute(arguments):
    report_dir = ROOT / "artifacts" / "real-e2e" / "2026-11-12"
    budget = Budget(report_dir / "authorization.json")
    baseline = git(ROOT, "rev-parse", "HEAD").stdout.strip()
    if git(ROOT, "status", "--porcelain").stdout:
        raise RuntimeError("请先冻结干净的仓库提交，再进行同基线真实对照")
    probe = await NativeAdapter("codex_cli").probe({"executable": "codex"})
    if probe.get("account_mode") != "subscription":
        raise RuntimeError("Codex subscription was not established; refusing API charges")
    write(
        report_dir / "environment.json",
        {"probe": probe, "baseline": baseline, "timezone": "Asia/Shanghai", "api_usd_max": 0},
    )
    results = {}
    try:
        results["native"] = await native(report_dir / "native-readonly", baseline, budget)
        kernel = Kernel(report_dir / "runtime-state")
        runner = Runner(kernel)
        await runner.start()
        try:
            project = kernel.register_project(str(ROOT), "Plypath vNext")
            budget.charge("plypath_solo_readonly")
            started = time.monotonic()
            task = kernel.create_task(
                project["id"],
                GOAL,
                "codex-local",
                workspace_mode="read_only",
                collaboration_preference="never",
                review_preference="never",
                max_runs=2,
            )
            run_id = kernel.store.list("runs", task_id=task["id"])[0]["id"]
            run = await wait_run(kernel, run_id)
            export_run(kernel, task["id"], run, report_dir / "plypath-readonly")
            results["plypath"] = {
                "state": run["state"],
                "error": run.get("error"),
                "usage": run["usage"],
                "elapsed_seconds": time.monotonic() - started,
                "pid": run.get("pid"),
            }
            if run["state"] == "succeeded":
                budget.charge("plypath_native_session_resume")
                started = time.monotonic()
                resumed = kernel.resume(task["id"], None, "live-resume-once")
                run = await wait_run(kernel, resumed["id"])
                export_run(kernel, task["id"], run, report_dir / "plypath-resume")
                results["resume"] = {
                    "state": run["state"],
                    "error": run.get("error"),
                    "resume_mode": run["resume_mode"],
                    "session_ref": run.get("session_ref"),
                    "elapsed_seconds": time.monotonic() - started,
                    "usage": run["usage"],
                    "pid": run.get("pid"),
                }
            results["delegation_count"] = len(kernel.store.list("delegations", task_id=task["id"]))
            results["task_state"] = kernel.task(task["id"])["status"]
        finally:
            await runner.stop()
            kernel.store.close()
    finally:
        write(report_dir / "results.json", results)
        print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorized-calls", type=int, choices=[3])
    parser.add_argument("--api-usd-max", type=float, choices=[0])
    arguments = parser.parse_args()
    if not arguments.execute:
        print(
            "Plan only: native readonly + Plypath readonly + same-session continuation; at most 3 calls, API $0."
        )
        return
    if arguments.authorized_calls != 3 or arguments.api_usd_max != 0:
        parser.error("Real execution requires --authorized-calls 3 --api-usd-max 0")
    asyncio.run(execute(arguments))


if __name__ == "__main__":
    main()
