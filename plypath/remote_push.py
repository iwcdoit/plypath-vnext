"""Explicit, immutable confirmation for remote Git writes."""
from __future__ import annotations

import hashlib
import subprocess
from urllib.parse import urlsplit

from .domain import ACTIVE_RUNS, DomainError, new_id, now, redact
from .workspace import git


def choices(kernel, delivery_id):
    delivery = kernel.store.get("deliverables", delivery_id)
    task = kernel.store.get("tasks", delivery["task_id"])
    project = kernel.store.get("projects", task["project_id"])
    targets = {m["name"]: m for m in task.get("repositories", [])}
    members = delivery.get("repositories") or [{**delivery, "name": project["name"], "root_path": project["root_path"]}]
    return [{
        "name": m["name"], "root_path": m["root_path"],
        "target_branch": targets.get(m["name"], {}).get("target_branch") or task["target_branch"],
        "delivery_commit": m["commit"], "remotes": git(m["root_path"], "remote").stdout.splitlines(),
    } for m in members if m.get("changed_files")]


def destination(root, remote):
    value = git(root, "remote", "get-url", "--push", remote).stdout.strip()
    parsed = urlsplit(value)
    shown = parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl() if parsed.scheme else value
    if not parsed.scheme and not value.startswith(("/", ".", "~")):
        shown = value.rsplit("@", 1)[-1]
    return shown, hashlib.sha256(value.encode()).hexdigest()


def remote_head(root, remote, branch):
    try:
        response = subprocess.run(["git", "-C", root, "ls-remote", "--refs", "--", remote, "refs/heads/" + branch],
                                  capture_output=True, text=True, timeout=25, env=_environment())
    except subprocess.TimeoutExpired as exc:
        raise DomainError("remote_unavailable", "核对远端状态超时，请检查网络后重试") from exc
    if response.returncode:
        raise DomainError("remote_unavailable", "无法核对远端，请检查网络和 Git 登录后重试")
    return response.stdout.split()[0] if response.stdout.strip() else None


def _environment():
    import os
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def prepare(kernel, delivery_id: str, repository: str, remote: str):
    with kernel.action_lock:
        delivery = kernel.store.get("deliverables", delivery_id)
        task = kernel.store.get("tasks", delivery["task_id"])
        if task.get("current_deliverable_id") != delivery_id or delivery["partial"]:
            raise DomainError("stale_delivery", "请从当前完整交付准备远端推送")
        if any(r["state"] in {"queued", *ACTIVE_RUNS} for r in kernel.store.list("runs", task_id=task["id"])):
            raise DomainError("task_still_running", "请在当前运行保存交付后准备推送")
        member = next((m for m in choices(kernel, delivery_id) if m["name"] == repository), None)
        if not member or remote not in member["remotes"]:
            raise DomainError("invalid_push_target", "请选择改动仓库中已配置的远端", 422)
        root, branch = member["root_path"], member["target_branch"]
        head = git(root, "rev-parse", "--verify", "refs/heads/" + branch).stdout.strip()
        if git(root, "merge-base", "--is-ancestor", member["delivery_commit"], head, check=False).returncode:
            raise DomainError("local_merge_required", "交付尚未进入此本地目标分支，请先检查本地合并")
        shown, identity = destination(root, remote)
        expected = remote_head(root, remote, branch)
        with kernel.store.transaction():
            current = kernel.store.get("tasks", task["id"])
            if current["epoch"] != task["epoch"] or current.get("current_deliverable_id") != delivery_id:
                raise DomainError("stale_delivery", "任务已更新，请重新准备推送")
            action = kernel.store.insert("human_actions", {
                "id": new_id("H"), "task_id": task["id"], "deliverable_id": delivery_id, "epoch": task["epoch"],
                "kind": "remote_push", "action_type": "push_remote", "state": "pending", "root_path": root,
                "repository": repository, "remote": remote, "destination": redact(shown), "remote_identity": identity,
                "target_branch": branch, "commit": head, "expected_remote_head": expected,
                "remote_checked_at": now(), "created_at": now(), "idempotency_key": new_id("push"),
            })
            kernel.store.event(task["id"], "push.confirmation_requested", {"action_id": action["id"]})
            return action


def respond(kernel, action_id: str, approve: bool, expected_commit: str):
    with kernel.action_lock:
        action = kernel.store.get("human_actions", action_id)
        task = kernel.store.get("tasks", action["task_id"])
        if action.get("kind") != "remote_push" or action["commit"] != expected_commit:
            raise DomainError("version_mismatch", "推送确认版本不一致", 409)
        if action["state"] in {"executed", "rejected"}:
            return action
        if (action["epoch"] != task["epoch"] or task.get("current_deliverable_id") != action["deliverable_id"]
                or action["state"] != "pending"):
            raise DomainError("stale_action", "推送确认已过期或结果需要核对", 409)
        if not approve:
            with kernel.store.transaction():
                value = kernel.store.patch("human_actions", action_id, state="rejected", responded_at=now())
                kernel.store.event(task["id"], "push.declined", {"action_id": action_id})
                return value
        if any(run["state"] in {"queued", *ACTIVE_RUNS} for run in kernel.store.list("runs", task_id=task["id"])):
            raise DomainError("task_still_running", "请等当前运行结束后确认推送")
        root, remote, branch = action["root_path"], action["remote"], action["target_branch"]
        _, identity = destination(root, remote)
        head = git(root, "rev-parse", "--verify", "refs/heads/" + branch).stdout.strip()
        if identity != action["remote_identity"] or head != action["commit"]:
            raise DomainError("push_target_changed", "远端或本地目标提交已变化，请重新准备推送")
        current_remote = remote_head(root, remote, branch)
        if current_remote != action["expected_remote_head"]:
            raise DomainError("remote_moved", "远端分支已变化，请先核对并重新准备推送")
        with kernel.store.transaction():
            current = kernel.store.get("human_actions", action_id)
            if current["state"] != "pending" or kernel.store.get("tasks", task["id"])["epoch"] != action["epoch"]:
                raise DomainError("stale_action", "任务已更新，推送确认已失效")
            kernel.store.patch("human_actions", action_id, state="executing", responded_at=now())
            kernel.store.event(task["id"], "push.started", {"action_id": action_id})
        try:
            result = subprocess.run(["git", "-C", root, "push", "--porcelain", "--", remote,
                                     action["commit"] + ":refs/heads/" + branch],
                                    capture_output=True, text=True, timeout=30, env=_environment())
            ref = kernel.artifacts.write(task["id"], redact(result.stdout + result.stderr))
            state = "executed" if not result.returncode and remote_head(root, remote, branch) == action["commit"] else "needs_reconciliation"
        except (subprocess.TimeoutExpired, DomainError):
            state, ref = "needs_reconciliation", None
        with kernel.store.transaction():
            value = kernel.store.patch("human_actions", action_id, state=state, output_ref=ref, finished_at=now())
            kernel.store.event(task["id"], "push." + state, {"action_id": action_id, "commit": action["commit"]})
            return value


def reconcile(kernel, action_id: str):
    with kernel.action_lock:
        action = kernel.store.get("human_actions", action_id)
        if action.get("kind") != "remote_push" or action["state"] != "needs_reconciliation":
            raise DomainError("stale_action", "此操作当前无需核对远端结果", 409)
        _, identity = destination(action["root_path"], action["remote"])
        if identity != action["remote_identity"]:
            raise DomainError("push_target_changed", "远端地址已变化，无法认定此前推送结果")
        head = remote_head(action["root_path"], action["remote"], action["target_branch"])
        if head == action["commit"]:
            state = "executed"
        elif head == action["expected_remote_head"]:
            state = "rejected"
        else:
            raise DomainError("remote_moved", "远端已在其他提交，请在 Git 工具中核对本次推送结果")
        with kernel.store.transaction():
            current = kernel.store.get("human_actions", action_id)
            if current["state"] != "needs_reconciliation":
                raise DomainError("stale_action", "推送记录已更新，请刷新查看")
            value = kernel.store.patch("human_actions", action_id, state=state, checked_at=now())
            kernel.store.event(action["task_id"], "push.reconciled", {"action_id": action_id, "state": state, "remote_head": head})
            return value
