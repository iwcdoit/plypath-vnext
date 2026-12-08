"""Additional user-authorized Live tests: at most ten Codex CLI starts, API $0.

All writes/approvals target a local clone of the actual application source.
The main workspace is never merged, reset or pushed by this test driver.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from plypath.adapters import NativeAdapter
from plypath.domain import TERMINAL_RUNS, now, redact
from plypath.kernel import Kernel
from plypath.workspace import git

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "artifacts/real-e2e/2026-11-12/extension"
PYTHON = str(ROOT / ".venv/bin/python")
SYSTEM_PYTHON = str(Path(sys.executable).resolve())


def write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text(redact(text))


class Evaluation:
    def __init__(self):
        self.data = REPORT / "runtime-state"
        self.target = REPORT / "real-source-target"
        self.base_url = "http://127.0.0.1:8789/api"
        self.client = httpx.AsyncClient(
            base_url=self.base_url, timeout=30, headers={"X-Plypath-Request": "1"}
        )
        self.server = None
        self.log = None
        self.calls = []
        self.outcomes = {}
        self.seen = set()

    def charge(self, key, **metadata):
        if key in self.seen:
            return
        if len(self.calls) >= 10:
            raise RuntimeError("The additional ten-call budget is exhausted")
        self.seen.add(key)
        self.calls.append({"key": key, "started_at": now(), **metadata})
        write(
            REPORT / "authorization.json",
            {
                "additional_authorized_calls": 10,
                "external_api_usd_max": 0,
                "timezone": "Asia/Shanghai",
                "attempts": self.calls,
            },
        )
        print(f"Additional real call {len(self.calls)}/10: {key}", flush=True)

    async def request(self, method, path, data=None):
        response = await self.client.request(method, path, json=data)
        if response.status_code >= 400:
            raise RuntimeError(f"{path}: {response.status_code} {response.text[:500]}")
        return response.json()

    async def start_server(self):
        self.log = (REPORT / "server.log").open("ab")
        self.server = subprocess.Popen(
            [PYTHON, "-m", "plypath", "--data-dir", str(self.data), "serve", "--port", "8789"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        for _ in range(100):
            try:
                if (await self.client.get("/health")).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if self.server.poll() is not None:
                raise RuntimeError("Test service exited during startup")
            await asyncio.sleep(0.1)
        raise RuntimeError("Test service failed to start")

    async def stop_server(self, *, crash=False):
        if self.server and self.server.poll() is None:
            self.server.send_signal(signal.SIGKILL if crash else signal.SIGINT)
            await asyncio.to_thread(self.server.wait, 15)
        if self.log:
            self.log.close()

    async def sync_calls(self):
        for task in await self.request("GET", "/tasks"):
            for run in await self.request("GET", f"/tasks/{task['id']}/runs"):
                if run.get("pid"):
                    self.charge(
                        run["id"],
                        task_id=task["id"],
                        profile_id=run["profile_id"],
                        pid=run["pid"],
                        epoch=run["epoch"],
                        purpose=run["purpose"],
                    )

    async def wait(self, description, predicate, timeout=1000):
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            await self.sync_calls()
            result = await predicate()
            if result:
                print(f"Observed: {description}", flush=True)
                return result
            await asyncio.sleep(0.5)
        raise RuntimeError(f"Timed out: {description}; no automatic model retry")

    async def task_idle(self, task_id):
        runs = await self.request("GET", f"/tasks/{task_id}/runs")
        task = await self.request("GET", f"/tasks/{task_id}")
        # Deliverable persistence and worktree release follow the terminal Run.
        if all(r["state"] in TERMINAL_RUNS for r in runs) and task["status"] not in {"open", "running"}:
            await asyncio.sleep(0.4)
            return runs

    async def export_task(self, task_id, case):
        folder = REPORT / case
        snapshot = await self.request("GET", f"/tasks/{task_id}/snapshot")
        write(folder / "snapshot.json", snapshot)
        for resource in ("runs", "delegations", "deliverables", "human_actions", "evidence", "messages"):
            values = await self.request("GET", f"/tasks/{task_id}/{resource}")
            write(folder / (resource + ".json"), values)
        events, cursor = [], 0
        while True:
            batch = await self.request("GET", f"/tasks/{task_id}/events?after={cursor}")
            events += batch
            if len(batch) < 500:
                break
            cursor = batch[-1]["seq"]
        write(
            folder / "normalized-events.jsonl", "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        )
        for run in await self.request("GET", f"/tasks/{task_id}/runs"):
            run_folder = folder / run["id"]
            write(run_folder / "run-manifest.json", run)
            write(run_folder / "usage.json", run["usage"])
            for field, name in (("raw_events_ref", "raw-events.jsonl"), ("result_ref", "outcome.md")):
                if run.get(field):
                    response = await self.client.get("/artifacts/" + run[field])
                    write(run_folder / name, response.text)

    async def create(self, goal, *, max_runs, workspace="isolated_write", collaboration="never"):
        return await self.request(
            "POST",
            "/tasks",
            dict(
                project_id=self.project["id"],
                goal=goal,
                owner_profile_id="codex-local",
                workspace_mode=workspace,
                collaboration_preference=collaboration,
                review_preference="never",
                max_runs=max_runs,
                max_parallel=3,
                request_id=str(time.time_ns()),
            ),
        )

    async def check_and_integrate(self, task_id):
        task = await self.request("GET", f"/tasks/{task_id}")
        if not task.get("current_deliverable_id"):
            return {"state": "no_deliverable"}
        deliveries = await self.request("GET", f"/tasks/{task_id}/deliverables")
        delivery = next(d for d in deliveries if d["id"] == task["current_deliverable_id"])
        if delivery["partial"] or not delivery["changed_files"]:
            return {"state": "no_complete_patch"}
        # Exact behavioral assertions, in the product's real no-network sandbox.
        code = (
            "from plypath.domain import classify_failure; "
            'assert classify_failure("HTTP 401: request timed out") == "auth_failed"; '
            'assert classify_failure("HTTP 429: request timed out") == "rate_limited"; '
            'assert classify_failure("request timed out") == "network_error"; '
            'print("THREE_BEHAVIOR_CHECKS_PASSED")'
        )
        check = await self.request(
            "POST",
            f"/deliverables/{delivery['id']}/checks",
            {"command": [SYSTEM_PYTHON, "-B", "-c", code], "compare_baseline": True},
        )
        action = await self.request("POST", f"/deliverables/{delivery['id']}/integration-action", {})
        head_before = git(self.target, "rev-parse", "HEAD").stdout.strip()
        response = await self.request(
            "POST",
            f"/actions/{action['id']}/respond",
            {"approve": True, "expected_commit": delivery["commit"]},
        )
        duplicate = await self.request(
            "POST",
            f"/actions/{action['id']}/respond",
            {"approve": True, "expected_commit": delivery["commit"]},
        )
        return dict(
            check=check,
            action=response,
            duplicate_action_id=duplicate["id"],
            head_before=head_before,
            head_after=git(self.target, "rev-parse", "HEAD").stdout.strip(),
            commit=delivery["commit"],
            changed_files=delivery["changed_files"],
        )

    async def native_fix(self, baseline, goal):
        folder = REPORT / "native-fix"
        workspace = folder / "worktree"
        git(self.target, "worktree", "add", "-b", "plypath/eval/native-fix", str(workspace), baseline)
        write(folder / "request.txt", goal)
        self.charge("native-fix", baseline=baseline)
        started = time.monotonic()
        process = await asyncio.create_subprocess_exec(
            "codex",
            "--sandbox",
            "workspace-write",
            "exec",
            "--json",
            "-",
            cwd=workspace,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=4 * 1024 * 1024,
        )
        process.stdin.write(goal.encode())
        await process.stdin.drain()
        process.stdin.close()

        async def pump(stream, path):
            with path.open("w") as log:
                while line := await stream.readline():
                    log.write(redact(line.decode(errors="replace")))
                    log.flush()

        readers = [
            asyncio.create_task(pump(process.stdout, folder / "raw-events.jsonl")),
            asyncio.create_task(pump(process.stderr, folder / "stderr.txt")),
        ]
        try:
            await asyncio.wait_for(process.wait(), 900)
        except asyncio.TimeoutError:
            os.killpg(process.pid, signal.SIGTERM)
            raise RuntimeError("Native fix timed out, not retried") from None
        finally:
            await asyncio.gather(*readers)
        usage = None
        for line in (folder / "raw-events.jsonl").read_text().splitlines():
            try:
                events = NativeAdapter("codex_cli").normalize(json.loads(line))
            except ValueError:
                continue
            for event in events:
                if event.kind == "usage_reported":
                    usage = event.payload
        diff = git(workspace, "diff", "--stat").stdout
        check = subprocess.run(
            [
                PYTHON,
                "-B",
                "-c",
                'from plypath.domain import classify_failure; assert classify_failure("HTTP 401: request timed out") == "auth_failed"; assert classify_failure("HTTP 429: request timed out") == "rate_limited"; print("PASS")',
            ],
            cwd=workspace,
            capture_output=True,
            text=True,
        )
        write(folder / "checks.txt", f"exit={check.returncode}\n{check.stdout}{check.stderr}")
        write(folder / "worktree-status.txt", git(workspace, "status", "--porcelain").stdout + diff)
        result = dict(
            exit_code=process.returncode,
            pid=process.pid,
            elapsed_seconds=time.monotonic() - started,
            behavior_exit_code=check.returncode,
            usage=usage,
            diff_stat=diff,
            baseline=baseline,
        )
        write(folder / "run-manifest.json", result)
        return result

    async def coding(self):
        baseline = git(self.target, "rev-parse", "HEAD").stdout.strip()
        goal = f"""修复此真实 Plypath 项目的错误分类缺陷：classify_failure("HTTP 401: request timed out") 应返回 auth_failed，classify_failure("HTTP 429: request timed out") 应返回 rate_limited；当前却被网络超时信息抢先匹配。
只修改 plypath/domain.py 及 tests/test_kernel.py 中与此缺陷直接相关的代码/回归。保持真实配额错误与普通网络错误的区分，补充回归并用 {PYTHON} -m pytest tests/test_kernel.py -q 实际执行。
不要委托、不要独立复核、不要启动其他 Agent、不要访问网络或外部 API，不合并主分支、不推送。完成后说明真实命令与未验证项。"""
        self.outcomes["native_fix"] = await self.native_fix(baseline, goal)
        task = await self.create(goal, max_runs=1)
        write(REPORT / "plypath-fix/request.txt", goal)
        runs = await self.wait("Plypath solo real fix", lambda: self.task_idle(task["id"]))
        result = await self.check_and_integrate(task["id"])
        result["runs"] = [{"id": r["id"], "state": r["state"], "error": r.get("error")} for r in runs]
        self.outcomes["plypath_fix"] = result
        await self.export_task(task["id"], "plypath-fix")

    async def collaboration(self):
        goal = f"""这是明确要求并行协作的真实工程验收，仅负责人执行下面的委托步骤；协作者只做自己的 objective，不再委托。
通过 plypath MCP delegate 将两个独立写入子问题分别委托给 codex-assist，workspace_mode=isolated_write：
1. request_id=api-cursor-v1：修复 api.py 的 SSE Last-Event-ID 非法值导致 500 的问题，返回明确 422；在 tests/test_api_adapters.py 补真实回归并运行该文件测试。
2. request_id=capability-choice-v1：修复 kernel.py 的 target_profile=any 在只读委托中按 adapter==codex_cli 而非探测出的 read_only 能力筛选的问题；改为能力筛选，在 tests/test_kernel.py 补回归并运行该文件测试。不要假称 Claude 已具备只读能力，测试能力记录只是协议样本。
两名协作者同时工作，父侧继续检查相关集成点。可先交付阶段说明；如果原生会话由系统接续，处理已返回结果即可，不重复委托。两项结果都返回前不要结束最终汇总。
读取 result 返回的完整提交和证据，使用 git diff 子任务基线 子提交 | git apply 在自己的隔离工作区引入补丁（不要改主分支）；对两份结果分别用 result(disposition,reason) 记录采纳/部分采纳/拒绝。运行 {PYTHON} -m pytest tests/test_api_adapters.py tests/test_kernel.py -q，给最终成果与真实验证。
全部 Agent 都只用 Codex，不自行启动 CLI，不做独立复核、不访问网络或外部 API、不推送、不合并主分支。"""
        task = await self.create(goal, max_runs=4, collaboration="on_demand")
        write(REPORT / "collaboration/request.txt", goal)
        runs = await self.wait(
            "parallel write collaboration and owner consumption", lambda: self.task_idle(task["id"]), 1400
        )
        delegations = await self.request("GET", f"/tasks/{task['id']}/delegations")
        workers = [r for r in runs if r["purpose"] == "collaborator"]
        overlap = None
        if len(workers) == 2 and all(r.get("started_at") and r.get("ended_at") for r in workers):
            overlap = (
                min(datetime.fromisoformat(r["ended_at"]) for r in workers)
                - max(datetime.fromisoformat(r["started_at"]) for r in workers)
            ).total_seconds()
        self.outcomes["collaboration"] = dict(
            task_id=task["id"],
            runs=[{"id": r["id"], "state": r["state"]} for r in runs],
            worker_overlap_seconds=overlap,
            isolated_worktree_ids=[r.get("worktree_id") for r in workers],
            delegations=[
                {
                    "id": d["id"],
                    "state": d["state"],
                    "disposition": d.get("disposition"),
                    "reason": d.get("disposition_reason"),
                }
                for d in delegations
            ],
        )
        await self.export_task(task["id"], "collaboration")
        if len(delegations) != 2:
            raise RuntimeError("Two real delegations were not observed; stop further paid cases and inspect evidence")

    async def epochs_and_restart(self):
        goal = """仅负责人执行：通过 plypath MCP delegate 委托 codex-assist 做只读调查，request_id=epoch-idempotency-v1，objective="只读检查 plypath/domain.py，先输出正在调查，再用 shell sleep 180 等待用户更新。不要修改文件、不要委托、不要访问外部服务。"，workspace_mode=read_only。把完全相同的 delegate 请求重试一次，确认返回相同 delegation_id。父侧也保持任务活动等待用户新要求，不自行启动其他 Agent，不修改文件。"""
        task = await self.create(goal, max_runs=2, workspace="read_only", collaboration="on_demand")
        task_id = task["id"]

        async def worker_is_waiting():
            runs = await self.request("GET", f"/tasks/{task_id}/runs")
            events = await self.request("GET", f"/tasks/{task_id}/events")
            workers = {r["id"] for r in runs if r["purpose"] == "collaborator" and r["state"] == "running"}
            return next(
                (
                    e
                    for e in events
                    if e["run_id"] in workers
                    and e["kind"] == "agent.tool_started"
                    and "sleep" in str(e["payload"])
                ),
                None,
            )

        await self.wait("old worker really entered a native tool", worker_is_waiting)
        message = """最新目标覆盖旧委托：不再委托，不修改文件。只读检查 plypath/runtime.py 的重启接续逻辑。先输出开始检查，再用一次 shell sleep 160，让测试驱动模拟服务关闭。如果上下文中已记录当前指令版本的中断运行，不要再次等待，直接基于现有证据给出简短结论与尚未验证项。不要访问网络或外部 API。"""
        await self.request("POST", f"/tasks/{task_id}/messages", {"text": message, "request_id": "epoch-two"})

        async def old_stopped():
            runs = await self.request("GET", f"/tasks/{task_id}/runs")
            return runs if all(r["state"] in TERMINAL_RUNS for r in runs) else None

        await self.wait("old epoch processes stopped", old_stopped)
        await self.request(
            "POST", f"/tasks/{task_id}/resume", {"request_id": "epoch-two-start", "max_runs": 3}
        )

        async def owner_is_waiting():
            runs = await self.request("GET", f"/tasks/{task_id}/runs")
            events = await self.request("GET", f"/tasks/{task_id}/events")
            owners = {r["id"] for r in runs if r["epoch"] == 2 and r["state"] == "running"}
            return next(
                (
                    e
                    for e in events
                    if e["run_id"] in owners
                    and e["kind"] == "agent.tool_started"
                    and "sleep" in str(e["payload"])
                ),
                None,
            )

        interrupted_event = await self.wait(
            "new owner really entered a native tool before crash", owner_is_waiting
        )
        await self.stop_server(crash=True)
        await self.start_server()
        before = await self.request("GET", f"/tasks/{task_id}/runs")
        resumed = await self.request(
            "POST",
            f"/tasks/{task_id}/resume",
            {
                "request_id": "after-real-service-crash",
                "profile_id": "codex-assist",
                "fresh_session": True,
                "max_runs": 4,
            },
        )
        runs = await self.wait(
            "snapshot continuation after actual service kill", lambda: self.task_idle(task_id)
        )
        delegations = await self.request("GET", f"/tasks/{task_id}/delegations")
        self.outcomes["epochs_restart"] = dict(
            task_id=task_id,
            epoch_after=2,
            interrupted_run_id=interrupted_event["run_id"],
            restart_observed_states=[{"id": r["id"], "state": r["state"]} for r in before],
            fresh_resume_run_id=resumed["id"],
            resume_mode=resumed["resume_mode"],
            final_runs=[{"id": r["id"], "state": r["state"], "profile_id": r["profile_id"]} for r in runs],
            delegation_count=len(delegations),
            old_delegation_states=[d["state"] for d in delegations],
        )
        await self.export_task(task_id, "epochs-restart")

    async def execute(self):
        if (REPORT / "authorization.json").exists():
            raise RuntimeError(
                "This additional authorization already has a journal; do not rerun automatically"
            )
        REPORT.mkdir(parents=True, exist_ok=True)
        if git(ROOT, "status", "--porcelain").stdout:
            raise RuntimeError("Freeze a clean application commit before Live tests")
        subprocess.run(
            ["git", "clone", "--no-hardlinks", str(ROOT), str(self.target)], check=True, capture_output=True
        )
        write(
            REPORT / "environment.json",
            dict(
                runtime_commit=git(ROOT, "rev-parse", "HEAD").stdout.strip(),
                project_source=str(ROOT),
                test_target=str(self.target),
                max_additional_calls=10,
                api_usd_max=0,
                timezone="Asia/Shanghai",
                started_at=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            ),
        )
        await self.start_server()
        try:
            self.project = await self.request(
                "POST",
                "/projects",
                {"path": str(self.target), "name": "Plypath actual source acceptance clone"},
            )
            await self.request(
                "PUT",
                "/agents/codex-assist",
                {"id": "codex-assist", "adapter": "codex_cli", "executable": "codex", "enabled": True},
            )
            await self.request("POST", "/agents/codex-assist/probe", {})
            await self.coding()
            write(REPORT / "results.json", self.outcomes)
            await self.collaboration()
            write(REPORT / "results.json", self.outcomes)
            await self.epochs_and_restart()
        finally:
            await self.sync_calls()
            write(REPORT / "results.json", self.outcomes)
            await self.stop_server()
            await self.client.aclose()
            # Export crash/partial state even if a later case is blocked.
            service = Kernel(self.data)
            for task in service.store.list("tasks"):
                write(REPORT / "final-state" / (task["id"] + ".json"), service.snapshot(task["id"]))
            service.store.close()
        print(json.dumps(self.outcomes, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.execute:
        asyncio.run(Evaluation().execute())
    else:
        print(
            "Plan only: up to 10 additional Codex calls, zero API charges, writes only in the actual-source clone."
        )
