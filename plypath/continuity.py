"""Durable task goals and progress, independent of private agent sessions."""
from __future__ import annotations

import json
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .domain import ACTIVE_RUNS, DomainError, now


class WorkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=2000)
    state: Literal["open", "blocked", "resolved"] = "open"
    required: bool = True
    evidence_refs: list[str] = Field(default_factory=list, max_length=30)


class AcceptanceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=30)


class CheckpointInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    objective: str | None = Field(default=None, min_length=1, max_length=10000)
    progress: str | None = Field(default=None, max_length=10000)
    user_notes: str | None = Field(default=None, max_length=10000)
    decisions: list[str] | None = Field(default=None, max_length=50)
    pending_work: list[WorkItem] | None = Field(default=None, max_length=100)
    acceptance: list[AcceptanceItem] | None = Field(default=None, max_length=100)
    next_steps: list[str] | None = Field(default=None, max_length=30)
    continuation: Literal["continue", "wait_user", "finished"] | None = None
    continuation_reason: str | None = Field(default=None, max_length=2000)


def memory(kernel, task_id):
    task = kernel.store.get("tasks", task_id)
    record = task.get("goal_state")
    return deepcopy(record) if record else dict(
        id=task_id, task_id=task_id, revision=0, objective=task["goal"], progress="",
        decisions=[], pending_work=[], acceptance=[], next_steps=[], user_notes="", last_outcome=None, history=[],
        updated_at=None, source="initial_goal", artifact_ref=None,
    )


def _save(kernel, task, state, source, run_id=None):
    previous_ref = state.pop("artifact_ref", None)
    state = {**state, "revision": state["revision"] + 1, "updated_at": now(), "source": source, "previous_artifact_ref": previous_ref}
    if run_id:
        run = kernel.store.get("runs", run_id)
        if run.get("worktree_id"):
            from .workspace_state import workspace_observation
            state["code_state"] = workspace_observation(
                kernel.store.get("worktrees", run["worktree_id"]),
                kernel.store.get("projects", task["project_id"]),
            )
    # The artifact is an immutable complete snapshot; SQLite owns the latest pointer.
    ref = kernel.artifacts.write(task["id"], json.dumps(state, ensure_ascii=False, indent=2), ".goal.json")
    state["artifact_ref"] = ref
    state["history"] = [*state.get("history", []), dict(
        epoch=task["epoch"], run_id=run_id, revision=state["revision"], artifact_ref=ref,
        source=source, created_at=state["updated_at"], code_state=state.get("code_state"),
    )][-30:]
    kernel.store.patch("tasks", task["id"], goal_state=state)
    kernel.store.event(task["id"], "task.goal_checkpoint_saved", {
        "revision": state["revision"], "artifact_ref": ref, "source": source,
    }, run_id)
    return state


def checkpoint(kernel, task_id, values, run_id=None):
    try:
        validated = CheckpointInput.model_validate(values)
        patch = validated.model_dump(exclude_unset=True)
        for field in ("pending_work", "acceptance"):
            if field in patch and getattr(validated, field) is not None:
                patch[field] = [item.model_dump() for item in getattr(validated, field)]
    except ValidationError as exc:
        raise DomainError("invalid_checkpoint", "目标记录的字段或长度无效", 422) from exc
    if len(json.dumps(patch, ensure_ascii=False)) > 60000:
        raise DomainError("checkpoint_too_large", "目标摘要过长，请将完整资料保存为产物并保留引用", 422)
    for key in ("decisions", "next_steps"):
        if any(not s.strip() or len(s) > 2000 for s in patch.get(key) or []):
            raise DomainError("invalid_checkpoint", "决策和下一步需为简洁的非空记录", 422)
    if any(v is None for v in patch.values()):
        raise DomainError("invalid_checkpoint", "清空列表请传空数组，不能传空值", 422)
    with kernel.store.transaction():
        task = kernel.store.get("tasks", task_id)
        if task["status"] == "completed":
            raise DomainError("task_memory_closed", "目标已结束，请发送新要求后继续记录", 409)
        if run_id:
            run = kernel.store.get("runs", run_id)
            if run["task_id"] != task_id or run["purpose"] != "owner" or run["epoch"] != task["epoch"]:
                raise DomainError("stale_checkpoint", "仅当前轮的负责人可以更新目标记录", 409)
            if "user_notes" in patch:
                raise DomainError("user_notes_readonly", "用户目标补充不能由 Agent 覆盖", 403)
            if run["state"] not in ACTIVE_RUNS or run.get("cancel_requested"):
                raise DomainError("stale_checkpoint", "此运行已停止，不能覆盖目标记录", 409)
        state = memory(kernel, task_id)
        if patch.pop("expected_revision") != state["revision"]:
            raise DomainError("checkpoint_conflict", "目标记忆已更新，请读取最新版本后再保存", 409)
        for field in ("pending_work", "acceptance"):
            items = patch.get(field, [])
            if len({i["id"] for i in items}) != len(items):
                raise DomainError("invalid_checkpoint", "同一列表中的记录标识不能重复", 422)
            for item in items:
                for ref in item["evidence_refs"]:
                    rows = kernel.store.list("evidence", id=ref) or kernel.store.list("deliverables", id=ref)
                    if not rows or rows[0]["task_id"] != task_id:
                        raise DomainError("invalid_evidence", "完成依据引用必须属于当前任务", 422)
        # This is a run-local signal, not a permanent property of the goal.
        # A later run must reassess whether the remaining work is actionable.
        signal = patch.pop("continuation", None)
        reason = patch.pop("continuation_reason", None)
        if (signal is not None or reason is not None) and not run_id:
            raise DomainError("invalid_checkpoint", "接续状态只能由当前负责人记录", 422)
        if run_id and (signal is not None or reason is not None):
            kernel.store.patch("runs", run_id, continuation_signal=signal, continuation_reason=reason)
        state.update(patch)
        return _save(kernel, task, state, "agent_checkpoint" if run_id else "user_checkpoint", run_id)


def record_outcome(kernel, task, run, delivery):
    if run["purpose"] != "owner" or run["epoch"] != task["epoch"]:
        return
    state = memory(kernel, task["id"])
    state["last_outcome"] = dict(deliverable_id=delivery["id"], epoch=delivery["epoch"],
                                 partial=delivery["partial"], goal_status=delivery.get("goal_status"), summary_ref=delivery["summary_ref"])
    # An ended round never clears unresolved work or marks the engineering goal complete.
    _save(kernel, task, state, "round_outcome", run["id"])


def initialize_goal(kernel, task, run):
    """Create the initial record while queuing the first systemic owner run."""
    if not task.get("goal_state"):
        _save(kernel, task, memory(kernel, task["id"]), "initial_goal", run["id"])


def unresolved_work(kernel, task_id):
    return [item for item in memory(kernel, task_id)["pending_work"]
            if item["required"] and item["state"] != "resolved"]
