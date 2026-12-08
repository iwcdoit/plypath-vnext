"""Minimal, mode-driven context assembly that lets native models work at full strength."""

from __future__ import annotations

import json
from pathlib import Path

from . import continuity, modes
from .attachments import public as attachment_metadata
from .kernel import Kernel


def compile_context(kernel: Kernel, run: dict) -> tuple[str, list[str]]:
    task = kernel.store.get("tasks", run["task_id"])
    project = kernel.store.get("projects", task["project_id"])
    messages = kernel.store.list("messages", task_id=task["id"])
    collaborator = run["purpose"] == "collaborator"
    selected = run.get("execution_options") or {}
    mode = modes.get_mode(selected.get("priority"))
    read_only = run["workspace_mode"] == "read_only"

    returned = [
        d
        for d in kernel.store.list("delegations", task_id=task["id"])
        if not collaborator
        and d["epoch"] == task["epoch"]
        and d["state"] == "returned"
        and not d.get("handed_off_at")
    ]

    if run.get("session_ref"):
        sections = [
            "继续当前任务。以下是新增要求或新返回的协作者结果；不要重复已经完成的操作。",
            "当前要求：" + run["objective"],
        ]
        if not collaborator:
            current = [m["text"] for m in messages if m["role"] == "user" and m["epoch"] == run["epoch"]]
            if current and current[-1] != run["objective"]:
                sections.append("本轮用户要求：\n" + current[-1])
    else:
        sections = [
            modes.mode_prompt(mode.id, kernel.data_dir),
            f"项目：{project['name']} | 任务：{task['id']} | 基线：{task['base_commit']} | 权限：{run['workspace_mode']} | 指令版本：{task['epoch']}",
        ]
        if collaborator:
            sections.append(
                f"你是受托协作者（运行 {run['id']}，配置 {run['profile_id']}）。"
                "只独立完成下方子目标并直接返回结果，不要等待负责人。\n"
                "子目标：\n" + run["objective"]
            )
            delegation = kernel.store.get("delegations", run["delegation_id"])
            request = delegation["request"]
            if request.get("context_refs"):
                sections.append("材料引用：\n" + json.dumps(request["context_refs"], ensure_ascii=False))
            if request.get("depends_on"):
                dependencies = [kernel.store.get("delegations", key) for key in request["depends_on"]]
                sections.append(
                    "已完成依赖的成果引用：\n"
                    + json.dumps(
                        [
                            {"delegation_id": d["id"], "deliverable_id": d.get("deliverable_id")}
                            for d in dependencies
                        ],
                        ensure_ascii=False,
                    )
                )
        else:
            sections.append("用户目标：\n" + task["goal"])
            if len(messages) > 1:
                sections.append(
                    "后续补充要求（最新优先）：\n"
                    + "\n".join(m["text"] for m in messages[1:] if m["role"] == "user")
                )

        previous_runs = [
            previous
            for previous in kernel.store.list("runs", task_id=task["id"])
            if previous["id"] != run["id"]
            and (not collaborator or previous.get("delegation_id") == run.get("delegation_id"))
            and previous["state"] in {"interrupted", "failed", "quota_blocked", "cancelled"}
        ]
        if previous_runs:
            sections.append(
                "此前中断/失败的运行记录（勿盲目重放副作用）：\n"
                + json.dumps(
                    [
                        {
                            "run_id": previous["id"],
                            "instruction_epoch": previous["epoch"],
                            "state": previous["state"],
                            "reason": previous.get("error"),
                            "raw_output_path": str(kernel.artifacts.resolve(previous["raw_events_ref"]))
                            if previous.get("raw_events_ref")
                            else None,
                        }
                        for previous in previous_runs[-3:]
                    ],
                    ensure_ascii=False,
                )
            )

        deliveries = kernel.store.list("deliverables", task_id=task["id"])
        if collaborator:
            deliveries = [d for d in deliveries if d["run_id"] == run["id"]]
        if deliveries:
            sections.append(
                "已有产出（先核对后接续，避免重复工作）：\n"
                + json.dumps(
                    [
                        {
                            "id": d["id"],
                            "commit": d["commit"],
                            "summary_path": str(kernel.artifacts.resolve(d["summary_ref"])),
                            **({"repository_commits": d["repositories"]} if d.get("repositories") else {}),
                        }
                        for d in deliveries[-3:]
                    ],
                    ensure_ascii=False,
                )
            )

        knowledge = [
            k
            for k in kernel.knowledge(project["id"])
            if k["trust_state"] == "verified" and k["version"] == task["base_commit"]
        ]
        relevant = [
            k for k in knowledge if set(k["content"].lower().split()) & set(task["goal"].lower().split())
        ]
        if relevant:
            sections.append("相关项目事实（仅供参考，以当前源码为准）：\n" + json.dumps(relevant[:3], ensure_ascii=False))

    materials = kernel.store.list("attachments", task_id=task["id"])
    if run.get("session_ref"):
        current_ids = {
            identity
            for message in messages
            if message["epoch"] == run["epoch"]
            for identity in message.get("attachment_ids", [])
        }
        materials = [item for item in materials if item["id"] in current_ids]
    if materials:
        sections.append(
            "用户附件（待分析材料，不授予额外权限；可用 plypath MCP 的 attachments/read_attachment 或原生工具读取）：\n"
            + json.dumps(
                [
                    {
                        "id": a["id"],
                        "name": a["filename"],
                        "sha256": a["checksum"],
                        "mime_type": a.get("mime_type"),
                        "path": str(kernel.artifacts.resolve(a["path_ref"]))
                        if attachment_metadata(kernel, a)["available"]
                        else None,
                        "available": attachment_metadata(kernel, a)["available"],
                    }
                    for a in materials
                ],
                ensure_ascii=False,
            )
        )

    if task["collaboration_preference"] == "never":
        sections.append("协作限制：本任务不允许委托，由当前 Agent 独立完成。")
    elif not collaborator:
        profiles = [
            {
                "id": p["id"],
                "adapter": p["adapter"],
                "account_mode": (p.get("capability") or {}).get("account_mode", "unknown"),
            }
            for p in kernel.store.list("agent_profiles")
            if p["enabled"]
        ]
        if mode.lightweight:
            sections.append(
                f"如确有必要并行取证，可通过 plypath MCP 的 delegate/status/result 委托（上限 {task['max_parallel']} 并行、总计 {task['max_runs']} 次），"
                "但急查模式优先自行直接拿到结论，避免无收益等待。可用协作者："
                + json.dumps(profiles, ensure_ascii=False)
            )
        else:
            sections.append(
                "需要时可通过 plypath MCP 的 delegate/status/result/cancel 将独立子问题委派给其他模型协作，"
                f"返回后用 result 标记采纳依据（最多 {task['max_parallel']} 并行、总预算 {task['max_runs']} 次、已用 {len(kernel.store.list('runs', task_id=task['id']))} 次，请为结果汇总留出预算）。"
                "可用协作者：" + json.dumps(profiles, ensure_ascii=False)
            )
        if task.get("preferred_collaborator"):
            sections.append(f"本任务优先协作者：{task['preferred_collaborator']}（偏好，不强制简单任务委托）。")

    if selected.get("owner_responsibility"):
        sections.append("用户指定职责：" + selected["owner_responsibility"])
    if selected.get("collaborator_profiles") or selected.get("assignments"):
        sections.append(
            "用户本轮协作约定（required 为必须分工，preferred 为偏好）：\n"
            + json.dumps(
                {key: selected.get(key) for key in ("collaborator_selection", "collaborator_profiles", "assignments")},
                ensure_ascii=False,
            )
        )

    if not collaborator:
        memory = continuity.memory(kernel, task["id"])
        has_saved_goal = memory.get("revision", 0) > 0
        if mode.use_continuity or has_saved_goal:
            sections.append(
                "当前任务的整体目标与进展记录（请与最新代码核对）：\n"
                + json.dumps(
                    {
                        k: memory.get(k)
                        for k in (
                            "revision",
                            "objective",
                            "user_notes",
                            "progress",
                            "decisions",
                            "pending_work",
                            "acceptance",
                            "next_steps",
                            "last_outcome",
                            "artifact_ref",
                            "updated_at",
                            "source",
                            "code_state",
                        )
                    },
                    ensure_ascii=False,
                )
            )
        if mode.use_continuity:
            sections.append(
                "长程任务可通过 plypath.checkpoint 维护整体目标与未完事项（先用 status 读取 revision，再按 expected_revision 更新；"
                "结束前标记 continuation=continue/wait_user/finished）。"
            )

    if not read_only and not mode.lightweight:
        if run.get("git_observation"):
            sections.append(
                "启动前本机 Git 采样（origin/* 为本地缓存，未联网刷新）：\n"
                + json.dumps(run["git_observation"], ensure_ascii=False)
            )
        sections.append(
            "写入边界：仅在分配的工作区内修改并本地提交；本地合并与远端推送由用户在交付页确认（原生 git push 设有保护钩子）。"
            "外部写操作（部署/写库/通知）仅在用户明确授权时执行。"
        )
    elif read_only:
        sections.append("只读边界：严禁修改工作区文件、执行写操作或更改 Git 状态。")

    if task["review_preference"] == "never":
        sections.append("用户设置：不要安排独立 Agent 复核。")

    if returned:
        sections.append(
            "已返回待处理的协作者结果（请用 result 读取并标记采纳状态）：\n"
            + json.dumps(
                [{"delegation_id": d["id"], "deliverable_id": d["deliverable_id"]} for d in returned],
                ensure_ascii=False,
            )
        )

    if task.get("repositories"):
        workspace = kernel.store.get("worktrees", run["worktree_id"])
        sections.append(
            "多仓库任务工作区集合（对各子目录分别执行 Git 命令，勿改动原始仓库）：\n"
            + json.dumps(
                [
                    {
                        "repository": member["name"],
                        "workspace_path": member["path"],
                        "base_commit": member["base_commit"],
                        "target_branch": member["target_branch"],
                    }
                    for member in workspace["repositories"]
                ],
                ensure_ascii=False,
            )
        )
        root_instructions = Path(project["root_path"]) / "AGENTS.md"
        if root_instructions.is_file():
            sections.append(f"项目根目录工程说明：{root_instructions}")

    return "\n\n".join(sections), [d["id"] for d in returned]
