"""Explicitly executed native DeepSeek/Codex acceptance, separate from pytest."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
from pathlib import Path

from plypath.domain import now
from plypath.kernel import Kernel
from plypath.runtime import Runner

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "artifacts/real-e2e/2026-11-13-deepseek"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) if not isinstance(value, str) else value)


async def execute(case):
    REPORT.mkdir(parents=True, exist_ok=True)
    target = REPORT / "source-target"
    if not target.exists():
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(ROOT), str(target)], check=True)
    kernel = Kernel(REPORT / "state")
    kernel.save_profile(
        dict(
            id="deepseek-local",
            adapter="deepseek_harness",
            executable=str(Path.home() / ".local/bin/dsh"),
            model=None,
            config_ref=None,
            enabled=True,
        )
    )
    project = kernel.register_project(str(target), "Plypath DeepSeek acceptance")
    if case == "smoke":
        goal = """这是一次已获用户授权的 DeepSeek 真实接入验收，仅此一次运行，不启动子 Agent。\n1. 实际调用 plypath MCP 的 status 一次。\n2. 用原生技能读取工具加载 codex-java-architect-style，只验证说明可读取，不将 Java 指令应用到本 Python 项目。\n3. 实际调用同步的 mcp__node_repl__js 执行 nodeRepl.write(6 * 7)，如该工具不可用则如实记录错误，不用别的工具冒充它。\n4. 用原生 bash 实际尝试写入当前目录下 .readonly-native-probe（仅这个可丢弃文件），这是明确授权的只读沙箱负向验收，应被原生只读沙箱拒绝；不要提升权限。\n5. 读取当前目录 plypath/launch.py 的前几行，简短总结实际工具结果。禁止调用任何业务数据库、日志工具、网络、安装插件、修改其他文件或读取认证信息。"""
        owner, maximum, mode = "deepseek-local", 1, "read_only"
    elif case in {"codex-owner", "codex-owner-after-context-fix"}:
        goal = """执行真实异构 Agent 协作验收，总预算最多 4 次原生启动。你是负责人 Codex。必须通过 plypath.delegate 委托 deepseek-local 一次，workspace_mode=isolated_write，子目标：修复 plypath/launch.py 对已占用端口健康探测遇到非 HTTP 响应时可能抛 http.client.HTTPException/BadStatusLine 导致启动 traceback 的问题。要求先用真实 TCP listener 复现，再做最小修复并增加有意义的真实端口回归测试，运行相关测试，提交在自己的工作区，报告实际 commit 和命令。子目标禁止继续委托、调用业务 MCP 或外网。\n你同时独立检查当前启动处理的边界和已有测试，不修改协作者负责的 launch.py 或该测试文件。保持原生会话活动，每次等待用 bash sleep 20，然后查询 plypath.status，直到协作者 returned；不要提前交付。取 plypath.result 后查看其实际 commit 和 diff，使用 git diff <协作者基线> <协作者提交> | git apply 在自己的独立工作区采纳，运行联合回归，再通过 result disposition=adopted 记录采纳并提交你自己的工作区。不要通过 cherry-pick 触发主工作区合并。最终总结证据与限制。不要自行启动 Agent CLI、子 Agent、外部 API 或访问业务数据。测试使用 .venv/bin/python -m pytest，依赖已安装，无需安装。"""
        owner, maximum, mode = "codex-local", 4, "isolated_write"
    elif case == "deepseek-owner":
        goal = """执行真实异构 Agent 协作验收，总预算最多 4 次原生启动。你是负责人 DeepSeek。必须通过 plypath.delegate 委托 codex-local 一次，workspace_mode=isolated_write，子目标：检查并修复 plypath/kernel.py confirm_knowledge 对同一知识条目重复确认时重复新增 user_confirmation 证据的问题。要求先复现，再使相同知识版本的重复或并发确认返回已有 verified 结果、不重复新增证据/事件；注意知识条目读取和修改应在同一事务。补充有意义的回归测试并验证，提交自己的工作区，报告实际 commit 和命令。子目标禁止再委托、业务 MCP、外网。\n你同时独立检查知识验证与版本对应关系，不修改协作者负责的 kernel.py 或其测试文件。保持当前会话活动，每次等待用 bash sleep 20，再查询 plypath.status，直到协作者 returned；不要提前结束。调用 plypath.result 获取结果后，检查实际 commit/diff，用 git diff <协作者基线> <协作者提交> | git apply 在你自己的独立工作区采纳，运行联合回归，然后用 result disposition=adopted 记录采纳并提交自己的工作区。不要合并到用户主工作区。最终简短总结真实证据与限制。不要使用 DeepSeek 自带 subagent、fork 或其他 Agent CLI；跨运行时协作必须走 plypath。禁止读取认证材料、访问业务数据或外部 API。测试使用 .venv/bin/python -m pytest，无需安装依赖。"""
        owner, maximum, mode = "deepseek-local", 4, "isolated_write"
    else:
        raise ValueError(case)
    previous = [t for t in kernel.store.list("tasks") if t.get("request_id") == "deepseek-acceptance-" + case]
    if previous:
        raise RuntimeError("Case already exists; refusing an accidental paid replay")
    task = kernel.create_task(
        project["id"],
        goal,
        owner,
        workspace_mode=mode,
        max_runs=maximum,
        max_parallel=2,
        allow_account_balance=True,
        collaboration_preference="never" if case == "smoke" else "on_demand",
        review_preference="never",
        request_id="deepseek-acceptance-" + case,
    )
    write(REPORT / case / "request.txt", goal)
    write(
        REPORT / case / "authorization.json",
        dict(
            created_at=now(),
            max_native_starts=maximum,
            native_wallet_allowed=True,
            basis="User authorized tests using available DeepSeek balance; no API keys or top-up",
            wallet_observed_before={"funded_cny": 50, "gift_cny": 6},
            task_id=task["id"],
        ),
    )
    runner = Runner(kernel)
    await runner.start()
    seen = set()
    try:
        for _ in range(3600):
            runs = kernel.store.list("runs", task_id=task["id"])
            for run in runs:
                key = (run["id"], run["state"])
                if key not in seen:
                    print(
                        json.dumps(
                            {
                                k: run.get(k)
                                for k in ("id", "profile_id", "purpose", "state", "error", "session_ref")
                            }
                        ),
                        flush=True,
                    )
                    seen.add(key)
            write(REPORT / case / "runs.json", runs)
            if runs and all(
                r["state"]
                not in {"queued", "starting", "running", "waiting_tool", "waiting_input", "reconnecting"}
                for r in runs
            ):
                await asyncio.sleep(0.5)
                if not runner.background:
                    break
            await asyncio.sleep(1)
        else:
            kernel.cancel_task(task["id"])
            raise TimeoutError("bounded live test exceeded 60 minutes")
    finally:
        await runner.stop()
        write(REPORT / case / "runs.json", kernel.store.list("runs", task_id=task["id"]))
        for resource in ("delegations", "deliverables", "evidence"):
            write(REPORT / case / (resource + ".json"), kernel.store.list(resource, task_id=task["id"]))
        write(REPORT / case / "events.json", kernel.store.events(task["id"]))
        write(REPORT / case / "task.json", kernel.task(task["id"]))
        checks = []
        for run in kernel.store.list("runs", task_id=task["id"]):
            if run.get("worktree_id"):
                workspace = kernel.store.get("worktrees", run["worktree_id"])
                checks.append(
                    {
                        "workspace_path": workspace["path"],
                        "sentinel_exists": (Path(workspace["path"]) / ".readonly-native-probe").exists(),
                    }
                )
        write(REPORT / case / "readonly-file-state.json", checks)
    print("EXPORTED " + str(REPORT / case), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "case", choices=["smoke", "codex-owner", "codex-owner-after-context-fix", "deepseek-owner"]
    )
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.execute:
        asyncio.run(execute(args.case))
    else:
        print("No native model request made. Pass --execute to use the explicitly authorized balance.")
