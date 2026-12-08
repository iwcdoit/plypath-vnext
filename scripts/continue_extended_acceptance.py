"""Continue the existing ten-call authorization after the scoped MCP repair."""

import argparse
import asyncio
import json
import re

from extended_acceptance import REPORT, ROOT, Evaluation, write

from plypath.workspace import git


class Continuation(Evaluation):
    def __init__(self):
        super().__init__()
        journal = json.loads((REPORT / "authorization.json").read_text())
        if len(journal["attempts"]) != 4:
            raise RuntimeError("Expected exactly four already-recorded starts; refusing another plan")
        self.calls = journal["attempts"]
        self.seen = {entry["key"] for entry in self.calls}
        self.outcomes = json.loads((REPORT / "results.json").read_text())
        self.outcomes["collaboration_initial_blocked"] = self.outcomes.pop("collaboration", {})

    async def create(self, goal, **kwargs):
        if goal.startswith("这是明确要求并行协作"):
            goal = goal.replace(
                "可先交付阶段说明；如果原生会话由系统接续，处理已返回结果即可，不重复委托。",
                "保持当前原生会话活动，用 status 查询并在查询间用 shell sleep 30 等待；不要先结束会话。",
            )
            goal += "\n本轮总调用预算为负责人一次加两个协作者，共三次。请在当前会话内完成整合、采纳记录和最终交付。"
            kwargs["max_runs"] = 3
            write(REPORT / "collaboration-after-fix/request.txt", goal)
        return await super().create(goal, **kwargs)

    async def export_task(self, task_id, case):
        if case == "collaboration":
            case = "collaboration-after-fix"
        return await super().export_task(task_id, case)

    async def sleep_event(self, task_id, seconds, *, collaborator):
        runs = await self.request("GET", f"/tasks/{task_id}/runs")
        active = {
            r["id"]
            for r in runs
            if r["state"] == "running" and (r["purpose"] == "collaborator") == collaborator
        }
        events = await self.request("GET", f"/tasks/{task_id}/events")
        return next(
            (
                e
                for e in events
                if e["run_id"] in active
                and e["kind"] == "agent.tool_started"
                and re.search(
                    rf"\bsleep\s+{seconds}\b", str(e["payload"].get("native_item", {}).get("command", ""))
                )
            ),
            None,
        )

    async def recovery(self, with_worker):
        if with_worker:
            goal = """仅负责人执行：用 plypath MCP delegate 委托 codex-assist，只读 objective 为“只读查看 plypath/domain.py，先输出正在调查，再执行 shell sleep 180 等待用户新要求；不修改、不委托、不访问网络”。request_id=epoch-idempotency-v2，workspace_mode=read_only。立即把完全相同的 delegate 请求重试一次，确认 delegation_id 一致。父侧保持活动等待新要求，不再创建其他委托，不自行启动 Agent。"""
            maximum = 2
        else:
            goal = """只读检查 plypath/runtime.py 的接续逻辑，先说明开始工作，再执行 shell sleep 180 等待测试驱动。不要委托、修改文件或访问网络。"""
            maximum = 1
        task = await self.create(
            goal,
            max_runs=maximum,
            workspace="read_only",
            collaboration="on_demand" if with_worker else "never",
        )
        task_id = task["id"]
        event = await self.wait(
            "actual native sleep before epoch update and service crash",
            lambda: self.sleep_event(task_id, 180, collaborator=with_worker),
        )
        before = await self.request("GET", f"/tasks/{task_id}/runs")
        updated = await self.request(
            "POST",
            f"/tasks/{task_id}/messages",
            {
                "request_id": "new-goal-before-real-crash",
                "text": "最新目标覆盖此前的等待和委托：不再等待、不再委托、不修改文件。只读检查 runtime.py 如何区分会话接续与服务重启，依据已有日志和当前源码给出简短结论及未验证项，不访问外部服务。",
            },
        )
        await self.stop_server(crash=True)
        await self.start_server()
        recovered = await self.request("GET", f"/tasks/{task_id}/runs")
        resumed = await self.request(
            "POST",
            f"/tasks/{task_id}/resume",
            {
                "request_id": "snapshot-after-real-crash",
                "profile_id": "codex-assist",
                "fresh_session": True,
                "max_runs": maximum + 1,
            },
        )
        runs = await self.wait(
            "fresh snapshot run completed after real service kill", lambda: self.task_idle(task_id)
        )
        delegations = await self.request("GET", f"/tasks/{task_id}/delegations")
        self.outcomes["epochs_restart_after_fix"] = {
            "task_id": task_id,
            "with_worker": with_worker,
            "old_tool_event_seq": event["seq"],
            "updated_epoch": updated["epoch"],
            "before_crash": [{"id": r["id"], "state": r["state"], "pid": r.get("pid")} for r in before],
            "recovered": [{"id": r["id"], "state": r["state"], "error": r.get("error")} for r in recovered],
            "resume_mode": resumed["resume_mode"],
            "resumed_profile": resumed["profile_id"],
            "final_runs": [
                {"id": r["id"], "state": r["state"], "epoch": r["epoch"], "session_ref": r.get("session_ref")}
                for r in runs
            ],
            "delegations": [
                {
                    "id": d["id"],
                    "state": d["state"],
                    "request_id": d["request_id"],
                    "disposition": d.get("disposition"),
                }
                for d in delegations
            ],
        }
        await self.export_task(task_id, "epochs-restart-after-fix")

    async def execute(self):
        await self.start_server()
        try:
            self.project = (await self.request("GET", "/projects"))[0]
            for task in await self.request("GET", "/tasks"):
                if task["id"] == self.outcomes["collaboration_initial_blocked"].get("task_id"):
                    await self.export_task(task["id"], "collaboration-initial-blocked")
                if task["status"] in {"open", "running", "interrupted", "waiting_human"}:
                    await self.request("POST", f"/tasks/{task['id']}/cancel", {})
            write(
                REPORT / "repair-environment.json",
                {
                    "runtime_commit": git(ROOT, "rev-parse", "HEAD").stdout.strip(),
                    "remaining_starts": 10 - len(self.calls),
                    "repair": "Scoped approval for four local collaboration tools",
                },
            )
            await self.collaboration()
            result = self.outcomes["collaboration"]
            # If the owner ended early, spend at most one explicit continuation,
            # retaining two calls for the independent crash/recovery case.
            if any(d["state"] == "returned" for d in result.get("delegations", [])) and len(self.calls) <= 7:
                task_id = result["task_id"]
                await self.request(
                    "POST",
                    f"/tasks/{task_id}/resume",
                    {"request_id": "consume-returned-results", "max_runs": 4},
                )
                await self.wait("owner explicitly consumed returned results", lambda: self.task_idle(task_id))
                await self.export_task(task_id, "collaboration-after-owner-continuation")
                result["after_continuation"] = await self.request("GET", f"/tasks/{task_id}/delegations")
            write(REPORT / "results.json", self.outcomes)
            remaining = 10 - len(self.calls)
            if remaining >= 2:
                await self.recovery(with_worker=remaining >= 3)
        finally:
            await self.sync_calls()
            write(REPORT / "results.json", self.outcomes)
            await self.stop_server()
            await self.client.aclose()
        print(json.dumps(self.outcomes, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.execute:
        asyncio.run(Continuation().execute())
    else:
        print("No model requested. Continuation is bounded by the existing ten-call journal.")
