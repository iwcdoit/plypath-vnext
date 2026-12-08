"""Per-submission preferences, mapped onto the existing execution parameters."""

from __future__ import annotations

from copy import deepcopy
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .adapters.registry import validate_configuration
from .connections import bind_profile, select_owner
from .domain import DomainError


class WorkAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str = Field(min_length=1, max_length=63)
    responsibility: str = Field(min_length=1, max_length=2000)
    requirement: Literal["preferred", "required"] = "preferred"


ModelId = Annotated[str, Field(min_length=1, max_length=200)]


class ExecutionOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_profile_id: str | None = Field(default=None, min_length=1, max_length=63)
    priority: Literal[
        "quick_triage", "investigate", "balanced", "exec_plan", "systemic", "fastest_reliable", "thorough"
    ] | None = None
    collaboration_preference: Literal["never", "on_demand"] | None = None
    preferred_collaborator: str | None = Field(default=None, max_length=63)
    collaborator_profiles: list[str] | None = Field(default=None, max_length=20)
    collaborator_models: dict[str, ModelId] | None = Field(default=None, max_length=20)
    collaborator_selection: Literal["auto", "preferred", "restricted"] | None = None
    owner_responsibility: str | None = Field(default=None, max_length=2000)
    assignments: list[WorkAssignment] | None = Field(default=None, max_length=20)
    max_parallel_delegations: int | None = Field(default=None, ge=1, le=7)
    owner_speed: Literal["native", "standard", "fast"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=100)
    scope: Literal["this_turn", "task"] = "this_turn"


def repair_implicit_owner(store, task: dict):
    if task.get("owner_inheritance_version") == 1:
        return
    previous = next((message for message in reversed(store.list("messages", task_id=task["id"]))
                     if "owner_profile_id" in ((message.get("execution_options") or {}).get("requested") or {})), None)
    changes = {"owner_inheritance_version": 1}
    if previous:
        selected = previous["execution_options"]
        requested = selected["requested"]
        values = selected.get("values") or {}
        owner = values.get("owner_profile_id")
        defaults = task.get("default_execution_options") or {}
        if owner and "scope" not in requested and owner == task["current_owner"] and owner != defaults.get("owner_profile_id", owner):
            repaired = {**defaults}
            for key in ("owner_profile_id", "model", "reasoning_effort", "owner_speed"):
                repaired[key] = values.get(key)
            repaired["owner_speed"] = repaired.get("owner_speed") or "native"
            changes["default_execution_options"] = repaired
            store.event(task["id"], "task.owner_inheritance_repaired", {"owner_profile_id": owner, "source_epoch": previous["epoch"]})
    store.patch("tasks", task["id"], **changes)


def resolved_options(store, task: dict, options: dict, *, inherit_current: bool = False) -> dict:
    try:
        patch = ExecutionOptions.model_validate(options).model_dump(exclude_unset=True)
    except ValidationError as exc:
        raise DomainError("invalid_execution_options", "执行标签包含无效配置", 422) from exc
    scope = patch.pop("scope", None)
    nonnull = {"owner_profile_id", "priority", "collaboration_preference", "owner_speed", "max_parallel_delegations"}
    if any(patch[key] is None for key in patch.keys() & nonnull):
        raise DomainError("invalid_execution_options", "此标签需要明确的设置", 422)
    fallback = dict(
        owner_profile_id=task["current_owner"], priority="balanced",
        collaboration_preference=task["collaboration_preference"],
        preferred_collaborator=task.get("preferred_collaborator"),
        max_parallel_delegations=task.get("max_parallel_delegations"),
        owner_speed=task.get("owner_speed", "native"),
    )
    defaults = {**fallback, **deepcopy(task.get("default_execution_options", {}))}
    current = task.get("current_execution_options") or {} if inherit_current else {}
    base = {**defaults, **current}
    values = {**base, **patch}
    if values["owner_profile_id"] == "auto":
        values["owner_profile_id"] = select_owner(store, task.get("workspace_mode", "isolated_write"),
                                                task.get("allow_account_balance", False))
    if scope is None:
        switches_default = "owner_profile_id" in patch and values["owner_profile_id"] != defaults["owner_profile_id"]
        scope = "task" if switches_default else "this_turn"
    if values["owner_profile_id"] != base["owner_profile_id"]:
        for key in ("model", "reasoning_effort"):
            if key not in patch:
                values.pop(key, None)
        if "owner_speed" not in patch:
            values["owner_speed"] = "native"
    profile = store.get("agent_profiles", values["owner_profile_id"])
    if not profile["enabled"]:
        raise DomainError("profile_disabled", "选定 Agent 尚未启用", 422)
    bind_profile(store, profile)
    model = values.get("model") or profile.get("model")
    effort = values.get("reasoning_effort") or profile.get("reasoning_effort")
    validate_configuration(profile, model, effort, values["owner_speed"])
    candidates = list(dict.fromkeys(values.get("collaborator_profiles") or []))
    assignments = values.get("assignments") or []
    if values["collaboration_preference"] == "never" and any(a["requirement"] == "required" for a in assignments):
        raise DomainError("intent_conflict", "不协作与必须由协作者完成的分工冲突，请调整标签", 422)
    overrides = values.get("collaborator_models") or {}
    for key in set(candidates + [a["profile_id"] for a in assignments] + list(overrides)):
        candidate = store.get("agent_profiles", key)
        if not candidate["enabled"]:
            raise DomainError("profile_disabled", "分工中的协作者未启用", 422)
        bind_profile(store, candidate)
        if key in overrides:
            validate_configuration(candidate, overrides[key], candidate.get("reasoning_effort"))
    if values.get("collaborator_selection") == "restricted" and not candidates:
        raise DomainError("intent_conflict", "指定协作者范围至少需要一个可用配置", 422)
    if values.get("preferred_collaborator"):
        collaborator = store.get("agent_profiles", values["preferred_collaborator"])
        if not collaborator["enabled"]:
            raise DomainError("profile_disabled", "选定协作者尚未启用", 422)
    updates = dict(
        current_owner=values["owner_profile_id"],
        collaboration_preference=values["collaboration_preference"],
        preferred_collaborator=values.get("preferred_collaborator") or None,
        owner_speed=values["owner_speed"],
        current_execution_options=values,
        current_execution_scope=scope,
        default_execution_options=deepcopy(values if scope == "task" else defaults),
    )
    if values.get("max_parallel_delegations") is not None:
        updates.update(max_parallel_delegations=values["max_parallel_delegations"],
                       max_parallel=values["max_parallel_delegations"] + 1)
    return {"updates": updates, "snapshot": {"values": values, "scope": scope,
            "requested": deepcopy(options), "source": "user_selected_options"}}


def is_systemic(options: dict | None) -> bool:
    return (options or {}).get("priority") in {"systemic", "thorough"}


def profile_snapshot(profile: dict, task: dict, purpose: str, collaborator_model: str | None = None) -> dict:
    snapshot = {key: deepcopy(profile.get(key)) for key in (
        "id", "adapter", "executable", "model", "reasoning_effort", "config_ref", "enabled",
        "connection_id", "connection_snapshot", "runtime_args", "display_name", "model_catalog")}
    if purpose == "owner":
        selected = task.get("current_execution_options", {})
        if selected.get("owner_profile_id", profile["id"]) == profile["id"]:
            for key in ("model", "reasoning_effort"):
                if selected.get(key) is not None:
                    snapshot[key] = selected[key]
    elif collaborator_model is not None:
        validate_configuration(profile, collaborator_model, snapshot.get("reasoning_effort"))
        snapshot["model"] = collaborator_model
    return snapshot
