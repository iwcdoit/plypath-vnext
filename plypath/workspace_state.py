"""Local Git observations and explicitly confirmed cleanup of owned worktrees."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .domain import ACTIVE_RUNS, DomainError, now
from .workspace import git


def observation(path: str) -> dict:
    result = git(path, "rev-parse", "--verify", "HEAD", check=False)
    if result.returncode:
        return {"path": path, "available": False}
    branch = git(path, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    dirty = git(path, "status", "--porcelain", "--ignored", "--untracked-files=normal", check=False)
    return {
        "path": path, "available": True, "head": result.stdout.strip(),
        "branch": branch.stdout.strip() or None, "detached": branch.returncode != 0,
        "dirty": any(not line.startswith("!! ") for line in dirty.stdout.splitlines()) if not dirty.returncode else None,
        "ignored_files": any(line.startswith("!! ") for line in dirty.stdout.splitlines()) if not dirty.returncode else None,
    }


def members(workspace: dict, project: dict) -> list[dict]:
    return workspace.get("repositories") or [
        {**workspace, "name": project["name"], "root_path": project["root_path"]}
    ]


def task_facts(kernel, task_id: str) -> dict:
    task = kernel.store.get("tasks", task_id)
    project = kernel.store.get("projects", task["project_id"])
    records = task.get("repositories") or [{
        "name": project["name"], "root_path": project["root_path"], "target_branch": task["target_branch"],
        "base_commit": task["base_commit"],
    }]
    workspace = kernel.store.get("worktrees", task["owner_worktree_id"]) if task.get("owner_worktree_id") else {}
    allocated = {m["name"]: m for m in members(workspace, project)} if workspace else {}
    deliveries = kernel.store.list("deliverables", task_id=task_id)
    latest = next((item for item in reversed(deliveries) if kernel.store.get("runs", item["run_id"])["purpose"] == "owner"), {})
    delivered = {m["name"]: m["commit"] for m in latest.get("repositories", [])}
    if latest and not latest.get("repositories"):
        delivered[project["name"]] = latest["commit"]
    rows = []
    for member in records:
        root, target = member["root_path"], member["target_branch"]
        target_head = git(root, "rev-parse", "--verify", "refs/heads/" + target, check=False)
        upstream = git(root, "for-each-ref", "--format=%(upstream:short)", "refs/heads/" + target, check=False).stdout.strip()
        cached_ref = upstream or "origin/" + target
        cached = git(root, "rev-parse", "--verify", "refs/remotes/" + cached_ref, check=False)
        current = observation(root)
        worktree = observation(allocated[member["name"]]["path"]) if member["name"] in allocated else None
        delivered_commit = delivered.get(member["name"])
        rows.append({
            "name": member["name"], "root_path": root, "target_branch": target,
            "target_head": target_head.stdout.strip() if not target_head.returncode else None,
            "cached_remote_ref": cached_ref, "cached_remote_head": cached.stdout.strip() if not cached.returncode else None,
            "original": current, "workspace": worktree, "delivery_commit": delivered_commit,
            "workspace_matches_delivery": worktree["head"] == delivered_commit if worktree and worktree.get("head") and delivered_commit else None,
            "baseline": member["base_commit"],
        })
    goal = task.get("goal_state") or {}
    history = goal.get("code_state") or {}
    versions = {row["name"]: row.get("head") for row in history.get("repositories", [])}
    history_changed = any(versions.get(row["name"]) and row.get("workspace") and
                         versions[row["name"]] != row["workspace"].get("head") for row in rows)
    return {"sampled_at": now(), "source": "local_git", "remote_status": "cached_only",
            "history_version_changed": history_changed, "goal_recorded_at": goal.get("updated_at"),
            "target_changed_from_baseline": any(row["target_head"] and row["target_head"] != row["baseline"] for row in rows),
            "delivery_id": latest.get("id"), "repositories": rows}


def workspace_observation(workspace: dict, project: dict) -> dict:
    rows = []
    for member in members(workspace, project):
        rows.append({"name": member["name"], **observation(member["path"])})
    return {"sampled_at": now(), "repositories": rows}


def inventory(kernel, task_id: str, repository: str | None = None) -> dict:
    task = kernel.store.get("tasks", task_id)
    project = kernel.store.get("projects", task["project_id"])
    repositories = project.get("repositories") or [{"name": project["name"], "root_path": project["root_path"]}]
    chosen = next((m for m in repositories if m["name"] == (repository or repositories[0]["name"])), None)
    if not chosen:
        raise DomainError("invalid_repository", "此仓库不属于当前项目", 404)
    root = chosen["root_path"]
    task_records = {row["id"]: row for row in kernel.store.list("tasks")}
    owned = {}
    for workspace in kernel.store.list("worktrees"):
        owner = task_records.get(workspace["task_id"])
        if not owner or owner["project_id"] != project["id"]:
            continue
        for member in members(workspace, project):
            if member["root_path"] == root:
                owned[str(Path(member["path"]).resolve())] = workspace
    checkouts = []
    for block in git(root, "worktree", "list", "--porcelain", "-z").stdout.split("\0\0"):
        fields = dict(line.split(" ", 1) if " " in line else (line, True) for line in block.split("\0") if line)
        if fields.get("worktree"):
            checkouts.append(fields)
    locations = {item.get("branch", ""): item for item in checkouts}
    entries = []
    refs = git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/plypath/").stdout.splitlines()
    for ref in refs:
        name, head = ref.split(" ", 1)
        location = locations.get(name) or {}
        entries.append({"branch": name.removeprefix("refs/heads/"), "head": head,
                        "path": location.get("worktree"), "detached": False})
    seen_paths = {entry["path"] for entry in entries}
    for item in checkouts:
        path = item["worktree"]
        if path not in seen_paths and str(Path(path).resolve()) in owned:
            entries.append({"branch": str(item["branch"]).removeprefix("refs/heads/") if item.get("branch") else None,
                            "head": item["HEAD"], "path": path, "detached": bool(item.get("detached"))})
    counts = {"this_task": 0, "other_task": 0, "historical": 0}
    for entry in entries:
        workspace = owned.get(str(Path(entry["path"]).resolve())) if entry.get("path") else None
        inferred_id = (entry.get("branch") or "").split("/")[1:2]
        inferred = task_records.get(inferred_id[0]) if inferred_id else None
        owner_id = workspace["task_id"] if workspace else (inferred["id"] if inferred else None)
        category = "this_task" if owner_id == task_id else "other_task" if owner_id else "historical"
        counts[category] += 1
        entry.update(category=category, task_id=owner_id, worktree_id=workspace["id"] if workspace else None,
                     task_goal=task_records[owner_id]["goal"] if owner_id else None,
                     occupied=bool(workspace and workspace.get("writer_run_id")))
        entry["dirty"] = observation(entry["path"]).get("dirty") if entry.get("path") and Path(entry["path"]).is_dir() else None
        entry["task_closed"] = bool(owner_id and task_records[owner_id]["status"] in {"completed", "cancelled"})
    entries.sort(key=lambda row: ({"this_task":0, "other_task":1, "historical":2}[row["category"]],
                                  row.get("branch") or "", row.get("path") or ""))
    return {"sampled_at": now(), "repository": chosen["name"],
            "repositories": [m["name"] for m in repositories], "counts": counts, "entries": entries}


def cleanup_preview(kernel, task_id: str, workspace_id: str) -> dict:
    viewing = kernel.store.get("tasks", task_id)
    workspace = kernel.store.get("worktrees", workspace_id)
    task = kernel.store.get("tasks", workspace["task_id"])
    if task["project_id"] != viewing["project_id"]:
        raise DomainError("invalid_workspace", "此工作区不属于当前项目", 404)
    project = kernel.store.get("projects", task["project_id"])
    target_members = {m["name"]: m for m in task.get("repositories", [])}
    reasons = []
    if task["status"] not in {"completed", "cancelled"}:
        reasons.append("任务尚未结束，需保留接续工作区")
    if workspace.get("writer_run_id") or workspace.get("needs_process_reconciliation") or any(
        run["state"] in {"queued", *ACTIVE_RUNS} for run in kernel.store.list("runs", task_id=task["id"])
    ):
        reasons.append("工作区仍有运行或待核对的进程")
    if workspace.get("cleaned_at"):
        reasons.append("工作区已经整理")
    rows = []
    if workspace.get("repositories") and Path(workspace["path"]).is_dir():
        expected = {member["name"] for member in workspace["repositories"]}
        if any(path.name not in expected for path in Path(workspace["path"]).iterdir()):
            reasons.append("工作区集合目录中存在未归属仓库的文件")
    for member in members(workspace, project):
        prior = next((item for item in workspace.get("cleanup_plan", []) if item["name"] == member["name"]), None)
        missing = not Path(member["path"]).exists()
        row = {**prior, "removed": True} if prior and missing else {"name": member["name"], **observation(member["path"])}
        expected_parent = kernel.workspaces.root / workspace["id"]
        if not Path(member["path"]).resolve().is_relative_to(expected_parent.resolve()):
            reasons.append(member["name"] + " 的路径不属于登记的工作区")
        if not row.get("available") or row.get("dirty") is not False:
            reasons.append(member["name"] + " 尚有改动或无法确认状态")
        if row.get("ignored_files"):
            reasons.append(member["name"] + " 包含未纳入交付的忽略文件，请先核对")
        target = target_members.get(member["name"], {}).get("target_branch") or task["target_branch"]
        row["target_branch"] = target
        owned_branch = f"plypath/{task['id']}/{workspace_id}"
        row["remove_branch"] = row.get("branch") in {owned_branch, owned_branch + "/" + member["name"]}
        target_ref = "refs/heads/" + target
        target_head = git(member["root_path"], "rev-parse", "--verify", target_ref, check=False)
        row["target_head"] = target_head.stdout.strip() if not target_head.returncode else None
        if row.get("head") and (not row["target_head"] or git(
            member["root_path"], "merge-base", "--is-ancestor", row["head"], row["target_head"], check=False
        ).returncode):
            reasons.append(member["name"] + " 的成果尚未进入目标分支")
        if not row.get("removed"):
            common = git(member["path"], "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
            expected = git(member["root_path"], "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
            if common.returncode or common.stdout != expected.stdout:
                reasons.append(member["name"] + " 的 Git 仓库身份不匹配")
        rows.append(row)
    fingerprint = hashlib.sha256(json.dumps({
        "workspace": workspace, "rows": rows, "task_status": task["status"], "reasons": reasons,
    }, sort_keys=True).encode()).hexdigest()
    return {"worktree_id": workspace_id, "task_id": task["id"], "task_goal": task["goal"],
            "eligible": not reasons, "reasons": list(dict.fromkeys(reasons)),
            "repositories": rows, "fingerprint": fingerprint}


def cleanup(kernel, task_id: str, workspace_id: str, fingerprint: str) -> dict:
    with kernel.action_lock:
        preview = cleanup_preview(kernel, task_id, workspace_id)
        if preview["fingerprint"] != fingerprint or not preview["eligible"]:
            raise DomainError("cleanup_changed", "工作区状态已改变，请重新检查清理预览", 409)
        workspace = kernel.store.get("worktrees", workspace_id)
        task = kernel.store.get("tasks", workspace["task_id"])
        project = kernel.store.get("projects", task["project_id"])
        targets = members(workspace, project)
        # Keep every published historical commit reachable after removing the checkout.
        for delivery in kernel.store.list("deliverables", task_id=task["id"]):
            if delivery["worktree_id"] != workspace_id:
                continue
            for member in delivery.get("repositories") or [{**delivery, "root_path": project["root_path"]}]:
                git(member["root_path"], "update-ref", "refs/plypath/deliveries/" + delivery["id"], member["commit"])
        with kernel.store.transaction():
            kernel.store.patch("worktrees", workspace_id, cleanup_plan=preview["repositories"], cleanup_started_at=now())
            kernel.store.event(task["id"], "workspace.cleanup_started", {"worktree_id": workspace_id})
        removed = []
        try:
            for member, observed in zip(targets, preview["repositories"], strict=True):
                if not observed.get("removed"):
                    git(member["root_path"], "worktree", "remove", member["path"])
                branch = observed.get("branch")
                if branch and observed.get("remove_branch"):
                    ref = "refs/heads/" + branch
                    present = git(member["root_path"], "show-ref", "--verify", ref, check=False)
                    if not present.returncode:
                        git(member["root_path"], "update-ref", "-d", ref, observed["head"])
                removed.append(member["name"])
            if Path(workspace["path"]).is_dir():
                Path(workspace["path"]).rmdir()
        except (DomainError, OSError) as exc:
            with kernel.store.transaction():
                kernel.store.patch("worktrees", workspace_id, cleanup_error=getattr(exc, "code", "directory_changed"), removed_repositories=removed)
                kernel.store.event(task["id"], "workspace.cleanup_partial", {"worktree_id": workspace_id, "removed": removed})
            return {"state": "partial", "removed": removed, "message": "部分工作区已整理，其他项需重新核对"}
        with kernel.store.transaction():
            kernel.store.patch("worktrees", workspace_id, cleaned_at=now(), removed_repositories=removed)
            kernel.store.event(task["id"], "workspace.cleaned", {"worktree_id": workspace_id, "removed": removed})
        return {"state": "cleaned", "removed": removed}
