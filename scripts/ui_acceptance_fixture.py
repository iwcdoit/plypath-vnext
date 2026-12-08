"""Isolated UI scenarios. Never starts agents or connects to business systems."""

import asyncio
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import zlib
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn

from plypath.api import create_app
from plypath.workspace import git


def timestamp(seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def serve():
    with (nullcontext(os.environ["PLYPATH_UI_PERSIST_ROOT"]) if os.environ.get("PLYPATH_UI_PERSIST_ROOT") else tempfile.TemporaryDirectory(prefix="plypath-turns-ui-")) as directory:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        samples = root / "sample-files"
        samples.mkdir()
        width, height = 128, 96
        raw = b"".join(b"\0" + b"".join(bytes((230, 40, 40) if x < width//2 and y < height//2 else
            (30, 90, 230) if y < height//2 else (30, 170, 70) if x < width//2 else (240, 210, 40)) for x in range(width)) for y in range(height))
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        picture = samples / "四象限截图.png"
        picture.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        note = samples / "需求补充.md"
        note.write_text("# 附件链路验收\n\n图片、文档和媒体应保留原文件，并在每轮消息中可追溯。")
        video = os.environ.get("PLYPATH_UI_SAMPLE_VIDEO")
        if ffmpeg := shutil.which("ffmpeg"):
            candidate = samples / "操作录像.mp4"
            result = subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=128x96:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(candidate)], capture_output=True, timeout=20)
            if not result.returncode:
                video = str(candidate)
        project_path = root / "sample-services"
        project_path.mkdir()
        for name in ("account-service", "order-service"):
            repo = project_path / name
            repo.mkdir()
            (repo / "version.txt").write_text("1\n")
            for args in (("init", "-b", "main"), ("config", "user.name", "UI Fixture"),
                         ("config", "user.email", "ui@example.invalid"),
                         ("add", "."), ("commit", "-m", "fixture baseline")):
                git(repo, *args)
            remote = root / (name + ".git")
            git(root, "clone", "--bare", str(repo), str(remote))
            git(repo, "remote", "add", "origin", str(remote))
            git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        app = create_app(root / "state", run_agents=False)
        kernel = app.state.kernel
        catalog_path = os.environ.get("PLYPATH_PREVIEW_CATALOG")
        if catalog_path:
            cached = json.loads(Path(catalog_path).read_text())
            with kernel.store.transaction():
                for runtime, profile in (("codex", "codex-local"), ("claude", "claude-local")):
                    kernel.store.patch("agent_profiles", profile, model_catalog=cached[runtime + "_catalog"])
                models = cached["codex_catalog"]["models"]
                models.append({"id": "fixture-low", "name": "Fixture Low", "reasoning_efforts": ["low"],
                               "default_reasoning_effort": "low", "fast": False})
                kernel.store.patch("agent_profiles", "codex-local", reasoning_effort="high",
                                   model_catalog={**cached["codex_catalog"], "models": models})
                kernel.store.patch("account_connections", "codex-cli-native", status={
                    "authenticated": "yes", "email": "preview@example.invalid", "plan": "Plus · 界面样例",
                    "source": "ui_fixture", "limits": {"primary": {"usedPercent": 19, "windowDurationMins": 300}}})
        project = kernel.register_project(str(project_path), "multi-repo · 界面样例")
        tasks, run_ids = {}, {}

        def emit(task_id, run_id, kind, payload, age=0):
            with kernel.store.transaction():
                event = kernel.store.event(task_id, kind, payload, run_id)
                event["ts"] = timestamp(age)
                kernel.store.conn.execute(
                    "UPDATE task_events SET data=? WHERE task_id=? AND seq=?",
                    (json.dumps(event), task_id, event["seq"]),
                )

        def reply(task_id, run_id, text, key, age=0):
            emit(task_id, run_id, "agent.text_delta", {"text": text, "item_id": key}, age)

        def tool(task_id, run_id, index, age=0, failed=False):
            item = dict(id=f"tool-{index}", type="command_execution",
                        command="rg -n 'debit|transaction' account-service order-service",
                        status="completed", exit_code=1 if failed else 0,
                        aggregated_output="UI scenario output. No production tool was called.")
            emit(task_id, run_id, "agent.tool_finished", {"native_item": item}, age)

        def start(task_id):
            run = kernel.store.list("runs", task_id=task_id)[-1]
            kernel.set_run_state(run["id"], "starting")
            workspace = kernel.claim_workspace(run["id"])
            kernel.set_run_state(run["id"], "running", started_at=timestamp(92),
                                 requested_model="gpt-6.1-terra" if run["profile_id"] == "codex-local" else None,
                                 requested_reasoning_effort="high" if run["profile_id"] == "codex-local" else None)
            with kernel.store.transaction():
                kernel.store.patch("tasks", task_id, status="running")
            return run, workspace

        conclusion = """## 已记账的 4 笔费用匹配，全量账实一致仍需补证

已核对账户借记、订单主单和同步条件。选定样本的 **4 笔服务费合计 4.76 元**，主单与流水可以双向匹配；这只能支持样本范围内的判断。

### 尚未解决的问题

2,038 条待同步记录是进一步调查的线索，不能直接等同于漏扣。仍缺少上游交易清单、账户期初期末实际余额和生产部署版本。

> 证据边界：此处为已有取证结论的界面样例。本次界面验收没有查询生产系统，也没有重新运行模型。

下一步可以核对待同步记录与上游交易的关联，再判断是否存在应扣未扣。
"""
        scenarios = {
            "completed": "跨服务账务对账示例",
            "running": "核对主单与账户流水的关联",
            "followup": "跨服务账务对账示例 · 持续沟通",
            "parallel": "并行核对账户幂等与轮询边界",
            "waiting": "补全同步状态的边界测试",
            "partial": "检查超期记录的补拉与通知链路",
            "failed": "接续传输失败后的调查",
            "identity": "更换账号后接续同一工程任务",
            "question": "理解账户幂等机制",
            "long": "跨服务调查 · 长回复与大量工具调用",
            "permission": "继续修复前确认本次原生工具权限",
            "role_partial": "按指定分工核对账户证据",
        }
        for scene, goal in scenarios.items():
            task = kernel.create_task(project["id"], goal, "deepseek-local" if scene == "failed" else "codex-local", max_runs=12,
                                      workspace_mode="isolated_write", preferred_collaborator="deepseek-local",
                                      execution_options=({"assignments": [{"profile_id": "deepseek-local",
                                          "responsibility": "核对账户流水证据", "requirement": "required"}]}
                                          if scene == "role_partial" else None))
            task_id = task["id"]
            tasks[scene] = task_id
            run, workspace = start(task_id)
            run_id = run["id"]
            run_ids[scene] = run_id
            reply(task_id, run_id, "正在核对账户与订单服务中的借记入口，同时检查证据的关联范围。", "progress-1", 80)
            for index in range(180 if scene == "long" else 24):
                tool(task_id, run_id, index, 30)
            if scene in {"running", "parallel", "permission"}:
                reply(task_id, run_id, "已定位主单的扣款租约。正在核对账户幂等键与超时后的重试行为，暂不能据此确认生产故障。", "progress-2", 3)
                if scene == "permission":
                    kernel.request_runtime_permission(run_id, {"toolCall": {"title": "执行当前工作区的边界测试", "rawInput": {"command": "python -m unittest"}},
                        "options": [{"optionId": "allow-once", "name": "允许本次", "kind": "allow_once"},
                                    {"optionId": "reject-once", "name": "拒绝本次", "kind": "reject_once"}]})
            elif scene in {"failed", "identity"}:
                kernel.set_run_state(run_id, "failed", ended_at=timestamp(), error="account_changed" if scene=="identity" else "transport_error")
                reply(task_id, run_id, "本次连接中断。此前消息和工作区已保存，尚未形成完整调查结论。", "failure-notice")
                with kernel.store.transaction():
                    kernel.store.patch("tasks", task_id, status="interrupted")
                kernel.release_workspace(run_id)
            else:
                text = conclusion
                if scene == "question":
                    text = "## 两个边界共同保护一次扣款\n\n订单侧租约避免多个任务同时推进同一主单；账户侧按业务键查重，处理超时后的重复借记。\n\n还需要核对锁的有效期、事务可见性和数据库约束，才能判断极端并发场景是否安全。"
                if scene == "partial":
                    text = "## 已完成轮询逻辑核对，通知取证尚未完成\n\n源码中存在有限的自动同步窗口，但现有证据不足以证明实际漏扣。\n\n**尚未完成：** 通知方向因连接错误停止；缺少下游接收结果。已保存的发现可以继续核对，不能当作全链路结论。"
                if scene == "long":
                    text += "\n\n" + "\n\n".join(
                        f"### {index + 1}. 交叉核对与证据范围\n\n"
                        "主单到流水与流水到主单回答不同的关联问题，不能据数量相等推断覆盖全部交易。"
                        "这条结论需要保留查询条件、样本范围和部署版本限制。\n\n"
                        "```java\nif (existing != null) {\n    return validateAmount(existing, amount);\n}\n```"
                        for index in range(12)
                    )
                if scene == "waiting":
                    (Path(workspace["path"]) / "order-service/version.txt").write_text("2\n")
                    text = "## 边界测试改动已保存，等待确认合并\n\n本轮在独立工作区修改了版本样例文件。请先查看真实 Git Diff，再确认具体提交和目标分支。\n\n此为界面验收样例；没有修改真实业务项目。"
                reply(task_id, run_id, text, "last-reply", 1)
                kernel.set_run_state(run_id, "failed" if scene == "partial" else "succeeded",
                                     ended_at=timestamp(), error="network_error" if scene == "partial" else None)
                delivery = kernel.publish(run_id, text)
                kernel.release_workspace(run_id)
                if scene == "waiting":
                    kernel.create_integration_action(delivery["id"])
                if scene == "followup":
                    kernel.new_message(task_id, "继续核对这 2,038 条待同步记录。先说明哪些能从现有证据判断，哪些需要补证。", "followup-fixture")
                    run, _ = start(task_id)
                    run_ids[scene] = run["id"]
                    reply(task_id, run["id"], "已继承上一轮的结论与证据引用。正在区分报告分段与原运单的关联口径，避免把待同步条数直接当成漏扣笔数。", "followup-progress")
                    tool(task_id, run["id"], "followup")
            if scene == "parallel":
                for index, objective in enumerate(("核对账户幂等、超时竞争与失败补偿", "核对轮询截止条件及晚到发票")):
                    delegated = kernel.delegate(run_id, dict(request_id=f"worker-{index}", objective=objective,
                                                           target_profile="deepseek-local", workspace_mode="read_only"))
                    worker = kernel.store.get("runs", delegated["worker_run_id"])
                    kernel.set_run_state(worker["id"], "starting")
                    kernel.claim_workspace(worker["id"])
                    kernel.set_run_state(worker["id"], "running", started_at=timestamp(40))
                    with kernel.store.transaction():
                        kernel.store.patch("delegations", delegated["id"], state="running", started_at=timestamp(40))

        from plypath.continuity import checkpoint
        for scene, title in (("continuity_running", "幂等与崩溃恢复 · 持续任务"),
                             ("unfinished", "本轮完成，整体目标仍有未完事项"),
                             ("continuation_budget", "自动接续 · 任务预算耗尽"),
                             ("ready", "整体目标核对完成")):
            task = kernel.create_task(project["id"], title, "codex-local", max_runs=1 if scene == "continuation_budget" else 12)
            tasks[scene] = task["id"]
            run, workspace = start(task["id"])
            run_ids[scene] = run["id"]
            checkpoint(kernel, task["id"], {"expected_revision": 0,
                "progress": "已保存去重修复，正在补齐崩溃恢复的失败路径。",
                "decisions": ["幂等键由账号与业务事件共同组成", "提交成功后再确认消费"],
                "pending_work": [{"id": "recovery", "title": "验证提交后、确认前崩溃的接续行为",
                    "state": "resolved" if scene == "ready" else "open"}],
                "acceptance": [{"id": "replay", "title": "重放不会产生重复业务记录"}],
                "next_steps": ["检查恢复用例与实际提交的对应关系"]}, run["id"])
            reply(task["id"], run["id"], "本轮已完成幂等键修复。目标记录中保留了崩溃恢复的未完事项与验收依据。", "continuity-progress")
            if scene != "continuity_running":
                kernel.set_run_state(run["id"], "succeeded", ended_at=timestamp())
                kernel.publish(run["id"], "## 本轮完成，任务仍需继续\n\n幂等键修复已保存，关键决策已进入目标记录。目标是否达成需要对照完成条件与实际证据。")
                kernel.release_workspace(run["id"])
                # The fixture has no dispatcher: represent an existing paused
                # task rather than leaving its new continuation marker pending.
                if scene == "continuation_budget":
                    kernel.advance_continuation(task["id"])
                else:
                    with kernel.store.transaction():
                        kernel.store.patch("tasks", task["id"], continuation=None)
        for scene, goal in (("document", "审阅跨服务工程交付文档"), ("conflict", "解决测试分支的真实内容冲突")):
            item = kernel.create_task(project["id"], goal, "codex-local", max_runs=1)
            tasks[scene] = item["id"]
            run, workspace = start(item["id"])
            run_ids[scene] = run["id"]
            if scene == "document":
                docs = Path(workspace["path"]) / "order-service/docs"
                docs.mkdir()
                (docs / "交付说明.md").write_text("# 跨服务扣款调查\n\n## 本轮结论\n\n**金额核对一致**，异常重试仍需继续取证。\n\n| 服务 | 核对结果 |\n| --- | --- |\n| order | 主单一致 |\n| account | 幂等一致 |\n\n" + "\n".join(f"- 第 {i+1} 项证据，保留完整查询条件与版本。" for i in range(510)))
                (Path(workspace["path"]) / "order-service/version.txt").write_text("2\n")
            else:
                (Path(workspace["path"]) / "order-service/version.txt").write_text("delivery change\n")
            kernel.set_run_state(run["id"], "succeeded", ended_at=timestamp())
            delivery = kernel.publish(run["id"], "## 交付已保存\n\n请核对文件差异、目标分支及验证结果。此任务为真实本地 Git 验收样例。")
            kernel.release_workspace(run["id"])
            if scene == "conflict":
                repo = project_path / "order-service"
                branch_tree = root / "test-branch"
                git(repo, "worktree", "add", "-b", "test", str(branch_tree), "main")
                (branch_tree / "version.txt").write_text("test branch change\n")
                git(branch_tree, "add", ".")
                git(branch_tree, "commit", "-m", "independent test branch update")
                git(repo, "worktree", "remove", str(branch_tree))
                action = kernel.create_integration_action(delivery["id"])
                kernel.prepare_integration_action(action["id"], {"order-service": "test"})
        second_repo = root / "workspace-support"
        second_repo.mkdir()
        (second_repo / "README.md").write_text("Local UI fixture only\n")
        for args in (("init", "-b", "main"), ("config", "user.name", "UI Fixture"),
                     ("config", "user.email", "ui@example.invalid"), ("add", "."), ("commit", "-m", "fixture")):
            git(second_repo, *args)
        second = kernel.register_project(str(second_repo), "开发工具 · 界面样例")
        for index in range(12):
            kernel.create_task(second["id"], f"工作区支持任务 {index + 1}：核对工具事件与边界", "codex-local")

        history = kernel.create_task(project["id"], "三轮历史交付与用量回归", "deepseek-local", max_runs=12)
        tasks["history"] = history["id"]
        for epoch in range(1, 4):
            if epoch > 1:
                kernel.new_message(history["id"], f"继续第 {epoch} 轮核对", f"history-{epoch}")
            run, _ = start(history["id"])
            run_ids["history"] = run["id"]
            emit(history["id"], run["id"], "agent.text_delta", {"text": "I will begin investigating."})
            for index in range(205):
                tool(history["id"], run["id"], f"history-{epoch}-{index}")
            kernel.set_run_state(run["id"], "failed" if epoch == 1 else "succeeded", ended_at=timestamp(),
                                 error="network_error" if epoch == 1 else None,
                                 **({"usage": {"input_tokens": 100 * (epoch-1), "output_tokens": 40,
                                     "cache_read_tokens": 500, "usage_source": "ui_fixture"}} if epoch > 1 else {}))
            kernel.publish(run["id"], f"## 第 {epoch} 轮的实际结果\n\n这是独立 Git / SQLite 界面样例。完整结果应优先于仅有开场进展的流事件显示。")
            kernel.release_workspace(run["id"])

        @app.post("/fixture/burst/{scene}")
        async def burst(scene: str):
            task_id, run_id = tasks[scene], run_ids[scene]
            for index in range(35):
                tool(task_id, run_id, f"burst-{index}")
                await asyncio.sleep(.03)
            reply(task_id, run_id, "补充进展：新增工具结果已记录。正在交叉核对，尚未形成新的最终结论。", "burst-progress")
            return {"emitted": 35, "model_calls": 0}

        if os.environ.get("PLYPATH_UI_SEED_ONLY") == "1":
            with kernel.store.transaction():
                for profile in kernel.store.list("agent_profiles"):
                    kernel.store.patch("agent_profiles", profile["id"], executable="/usr/bin/false")
                for run in kernel.store.list("runs"):
                    if run["state"] in {"queued", "starting", "running"}:
                        kernel.store.patch("runs", run["id"], state="interrupted", error="ui_fixture_no_model")
            print(json.dumps({"tasks": tasks, "state_dir": str(root / "state"), "sample_files": [str(picture), str(note)] + ([video] if video else []), "model_calls": 0}), flush=True)
            kernel.store.close()
            return
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        print(json.dumps({"port": sock.getsockname()[1], "tasks": tasks, "state_dir": str(root / "state"), "sample_files": [str(picture), str(note)] + ([video] if video else []), "model_calls": 0}), flush=True)
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])


if __name__ == "__main__":
    serve()
