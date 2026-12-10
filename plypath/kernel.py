from __future__ import annotations

import shlex
import shutil
import threading
from copy import deepcopy
from pathlib import Path

from . import attachments, continuity, integration, workspace_state
from .adapters.registry import RUNTIMES, validate_configuration
from .artifacts import Artifacts
from .connections import bind_profile, select_owner, session_binding
from .domain import ACTIVE_RUNS, DomainError, new_id, now, transition
from .execution_options import is_systemic, profile_snapshot, repair_implicit_owner, resolved_options
from .health import HealthStore
from .store import Store
from .workspace import Workspaces, git, isolated_check, repository_version


class Kernel:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir.expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = Store(self.data_dir / "state.sqlite3")
        self.artifacts = Artifacts(self.data_dir / "artifacts")
        self.workspaces = Workspaces(self.data_dir / "worktrees")
        self.health = HealthStore(self.data_dir)
        self.action_lock = threading.RLock()
        with self.store.transaction():
            if not self.store.list("agent_profiles"):
                for profile_id, adapter, executable, enabled in (
                    ("codex-local", "codex_cli", "codex", True),
                    ("claude-local", "claude_code_cli", "claude", True),
                    ("deepseek-local", "deepseek_harness", "dsh", True),
                    ("opencode-local", "opencode_cli", "opencode", False),
                ):
                    self.store.insert(
                        "agent_profiles",
                        dict(
                            id=profile_id,
                            adapter=adapter,
                            executable=executable,
                            enabled=enabled,
                            model=None,
                            config_ref=None,
                            capability=None,
                        ),
                    )

            # Additive migration: keep all existing profiles, histories and enabled flags.
            for runtime in RUNTIMES.values():
                key = runtime.id.replace("_", "-") + "-native"
                if not self.store.list("account_connections", id=key):
                    self.store.insert("account_connections", dict(id=key, runtime_id=runtime.id,
                        name="本机原生账号", mode="native", config_dir=None, enabled=True, generation=0,
                        billing_mode="unknown", status=None, created_at=now()))
            for runtime_id, profile_id, executable in (
                ("antigravity_cli", "antigravity-local", "agy"),
                ("gemini_cli", "gemini-local", "gemini"),
                ("qoder_cli", "qoder-local", "qoder"),
                ("cursor_cli", "cursor-local", "cursor-agent"),
            ):
                if not self.store.list("agent_profiles", id=profile_id):
                    self.store.insert("agent_profiles", dict(id=profile_id, adapter=runtime_id,
                        executable=executable, model=None, reasoning_effort=None, config_ref=None,
                        enabled=bool(shutil.which(executable)) if runtime_id == "antigravity_cli" else False,
                        capability=None))
            for profile in self.store.list("agent_profiles"):
                if not profile.get("connection_id"):
                    self.store.patch("agent_profiles", profile["id"],
                        connection_id=profile["adapter"].replace("_", "-") + "-native")
            for task in self.store.list("tasks"):
                repair_implicit_owner(self.store, task)

    def register_project(
        self, path: str, name: str | None = None, repository_paths: list[str] | None = None
    ) -> dict:
        discovered = self.workspaces.discover(path)
        if discovered["kind"] == "repository":
            if repository_paths is not None:
                raise DomainError("invalid_project_scope", "单仓库项目无需选择子仓库", 422)
            info = self.workspaces.inspect(path)
        else:
            candidates = {item["path"]: item for item in discovered["repositories"]}
            selected = list(candidates) if repository_paths is None else list(dict.fromkeys(repository_paths))
            if not selected or any(value not in candidates for value in selected):
                raise DomainError("invalid_project_scope", "请选择此文件夹内至少一个有效仓库", 422)
            repositories = []
            for value in sorted(selected):
                candidate = candidates[value]
                if candidate["error"]:
                    raise DomainError(
                        "repository_unavailable", f"{candidate['name']}：{candidate['error']}", 422
                    )
                repositories.append({"name": candidate["name"], **self.workspaces.inspect(value)})
            info = self.workspaces.project_info(
                {
                    "root_path": discovered["root_path"],
                    "repositories": repositories,
                }
            )
        with self.store.transaction():
            for project in self.store.list("projects"):
                if project["root_path"] == info["root_path"]:
                    old = [item["root_path"] for item in project.get("repositories", [])]
                    new = [item["root_path"] for item in info.get("repositories", [])]
                    if old != new:
                        raise DomainError("project_scope_mismatch", "此项目已存在，且仓库范围与本次选择不同")
                    return project
            return self.store.insert(
                "projects",
                dict(id=new_id("P"), name=name or Path(info["root_path"]).name, created_at=now(), **info),
            )

    def discover_projects(self, path: str) -> dict:
        result = self.workspaces.discover(path)
        registered = {project["root_path"]: project["id"] for project in self.store.list("projects")}
        for repository in result["repositories"]:
            repository["project_id"] = registered.get(repository["path"])
        return result

    def save_profile(self, profile: dict) -> dict:
        from .adapters import NativeAdapter

        existing = self.store.list("agent_profiles", id=profile["id"])
        if not profile.get("connection_id") and existing and existing[0]["adapter"] == profile["adapter"]:
            profile = {**profile, "connection_id": existing[0].get("connection_id")}
        NativeAdapter(profile["adapter"])
        bind_profile(self.store, profile, require_enabled=profile.get("enabled", True))
        same_connection = bool(existing and all(existing[0].get(key) == profile.get(key)
                                    for key in ("adapter", "executable", "connection_id")))
        cached_catalog = existing[0].get("model_catalog") if same_connection else None
        validate_configuration({**profile, "model_catalog": cached_catalog}, profile.get("model"), profile.get("reasoning_effort"))
        if profile.get("config_ref"):
            raise DomainError(
                "config_isolation_unsupported", "请先实证运行时支持的认证隔离，再接入多账号配置"
            )
        with self.store.transaction():
            existing = self.store.list("agent_profiles", id=profile["id"])
            if existing:
                return self.store.patch(
                    "agent_profiles",
                    profile["id"],
                    **{**{k: v for k, v in profile.items() if k != "id"},
                       "capability": None, "model_catalog": cached_catalog},
                )
            return self.store.insert("agent_profiles", {**profile, "capability": None})

    def create_task(
        self,
        project_id: str,
        goal: str,
        owner_profile_id: str,
        workspace_mode: str = "isolated_write",
        collaboration_preference: str = "on_demand",
        review_preference: str = "on_request",
        max_runs: int = 5,
        max_parallel: int | None = None,
        require_integration: bool = False,
        allow_account_balance: bool = False,
        request_id: str | None = None,
        preferred_collaborator: str | None = None,
        max_parallel_delegations: int | None = None,
        owner_speed: str = "native",
        execution_options: dict | None = None,
        attachment_ids: list[str] | None = None,
    ) -> dict:
        create_request = deepcopy(dict(project_id=project_id, goal=goal, owner_profile_id=owner_profile_id,
            workspace_mode=workspace_mode, collaboration_preference=collaboration_preference,
            review_preference=review_preference, max_runs=max_runs, max_parallel=max_parallel,
            require_integration=require_integration, allow_account_balance=allow_account_balance,
            preferred_collaborator=preferred_collaborator, max_parallel_delegations=max_parallel_delegations,
            owner_speed=owner_speed, execution_options=execution_options,
            **({"attachment_ids": attachment_ids} if attachment_ids else {})))
        if request_id:
            for existing in self.store.list("tasks"):
                if existing.get("request_id") == request_id and existing.get("initial_create_request") is not None:
                    if existing["initial_create_request"] != create_request:
                        raise DomainError("idempotency_mismatch", "相同请求编号不能创建不同任务或改变执行标签")
                    return self.task(existing["id"])
        if owner_profile_id == "auto":
            owner_profile_id = select_owner(self.store, workspace_mode, allow_account_balance, health=self.health)
        if not goal.strip():
            raise DomainError("empty_goal", "请填写工程目标", 422)
        if workspace_mode not in {"read_only", "isolated_write"}:
            raise DomainError("invalid_workspace_mode", "工作区模式无效", 422)
        if collaboration_preference not in {"never", "on_demand"}:
            raise DomainError("invalid_collaboration_preference", "协作设置无效", 422)
        if review_preference not in {"never", "on_request"}:
            raise DomainError("invalid_review_preference", "复核设置无效", 422)
        if max_parallel_delegations is not None and not 1 <= max_parallel_delegations <= 7:
            raise DomainError("invalid_parallel_limit", "并行子任务数需为 1 至 7", 422)
        if max_parallel is None:
            max_parallel = max_parallel_delegations + 1 if max_parallel_delegations is not None else 3
        if not 1 <= max_runs <= 100 or not 1 <= max_parallel <= 8:
            raise DomainError("invalid_budget", "调用上限或并发上限无效", 422)
        if owner_speed not in {"native", "standard", "fast"}:
            raise DomainError("invalid_speed", "负责人速度设置无效", 422)
        if preferred_collaborator:
            candidate = self.store.get("agent_profiles", preferred_collaborator)
            if not candidate["enabled"]:
                raise DomainError("profile_disabled", "优先协作者尚未启用", 422)
        initial_profile = self.store.get("agent_profiles", owner_profile_id)
        validate_configuration(initial_profile, initial_profile.get("model"), initial_profile.get("reasoning_effort"), owner_speed)
        project = self.store.get("projects", project_id)
        info = self.workspaces.project_info(project)
        resolved = resolved_options(self.store, dict(
            current_owner=owner_profile_id, collaboration_preference=collaboration_preference,
            preferred_collaborator=preferred_collaborator,
            max_parallel_delegations=max_parallel_delegations, owner_speed=owner_speed,
            workspace_mode=workspace_mode, allow_account_balance=allow_account_balance,
        ), execution_options) if execution_options is not None else None
        if resolved:
            selected = resolved["updates"]
            owner_profile_id = selected["current_owner"]
            collaboration_preference = selected["collaboration_preference"]
            preferred_collaborator = selected["preferred_collaborator"]
            owner_speed = selected["owner_speed"]
            max_parallel = selected.get("max_parallel", max_parallel)
            max_parallel_delegations = selected.get("max_parallel_delegations", max_parallel_delegations)
        with self.store.transaction():
            if request_id:
                matches = [t for t in self.store.list("tasks") if t.get("request_id") == request_id]
                if matches:
                    existing = matches[0]
                    expected = dict(
                        project_id=project_id,
                        goal=goal,
                        current_owner=owner_profile_id,
                        workspace_mode=workspace_mode,
                        collaboration_preference=collaboration_preference,
                        review_preference=review_preference,
                        max_runs=max_runs,
                        max_parallel=max_parallel,
                        require_integration=require_integration,
                        allow_account_balance=allow_account_balance,
                        preferred_collaborator=preferred_collaborator,
                        max_parallel_delegations=max_parallel_delegations,
                        owner_speed=owner_speed,
                    )
                    if any(
                        existing.get(key, {"allow_account_balance": False, "owner_speed": "native"}.get(key))
                        != value
                        for key, value in expected.items()
                    ):
                        raise DomainError("idempotency_mismatch", "相同请求编号不能创建不同任务")
                    if existing.get("initial_execution_request") != execution_options:
                        raise DomainError("idempotency_mismatch", "相同请求编号不能改变执行标签")
                    return existing
            profile = self.store.get("agent_profiles", owner_profile_id)
            if not profile["enabled"]:
                raise DomainError("profile_disabled", "选定 Agent 尚未启用")
            task = self.store.insert(
                "tasks",
                dict(
                    id=new_id("T"),
                    project_id=project_id,
                    goal=goal,
                    current_owner=owner_profile_id,
                    epoch=1,
                    owner_inheritance_version=1,
                    revision=0,
                    status="open",
                    workspace_mode=workspace_mode,
                    collaboration_preference=collaboration_preference,
                    review_preference=review_preference,
                    max_runs=max_runs,
                    max_parallel=max_parallel,
                    require_integration=require_integration,
                    allow_account_balance=allow_account_balance,
                    preferred_collaborator=preferred_collaborator,
                    max_parallel_delegations=max_parallel_delegations,
                    owner_speed=owner_speed,
                    base_commit=info["base_commit"],
                    target_expected_head=info["base_commit"],
                    target_branch=info["target_branch"],
                    owner_worktree_id=None,
                    current_deliverable_id=None,
                    request_id=request_id,
                    created_at=now(),
                    updated_at=now(),
                    completed_at=None,
                    initial_execution_request=execution_options,
                    initial_create_request=create_request,
                    **({key: value for key, value in resolved["updates"].items()
                        if key in {"current_execution_options", "default_execution_options", "current_execution_scope"}}
                       if resolved else {}),
                    **({"repositories": info["repositories"]} if info.get("repositories") else {}),
                ),
            )
            self.store.insert(
                "messages",
                dict(id=new_id("M"), task_id=task["id"], epoch=1, role="user", text=goal, created_at=now(),
                     attachment_ids=attachments.bind(self, attachment_ids, task["id"]),
                     **({"execution_options": resolved["snapshot"]} if resolved else {})),
            )
            self.store.event(
                task["id"], "task.created", {"goal": goal, "primary_workspace_dirty": info["dirty"]}
            )
            self._queue_run(task, owner_profile_id, objective=goal, purpose="owner")
            return self.task(task["id"])

    def task(self, task_id: str) -> dict:
        task = self.store.get("tasks", task_id)
        task["active_run_ids"] = [
            r["id"] for r in self.store.list("runs", task_id=task_id) if r["state"] in ACTIVE_RUNS
        ]
        task["pending_action_ids"] = [
            a["id"] for a in self.store.list("human_actions", task_id=task_id) if a["state"] == "pending"
        ]
        current = self.store.list("deliverables", id=task.get("current_deliverable_id")) if task.get("current_deliverable_id") else []
        task["outcome_state"] = ("partial" if current and current[0]["partial"] and not task["active_run_ids"]
                                 and task["status"] == "interrupted" else None)
        return task

    def _queue_run(
        self,
        task: dict,
        profile_id: str,
        *,
        objective: str,
        purpose: str,
        delegation_id: str | None = None,
        session_ref: str | None = None,
        workspace_mode: str | None = None,
        collaborator_model: str | None = None,
    ) -> dict:
        if len(self.store.list("runs", task_id=task["id"])) >= task["max_runs"]:
            raise DomainError("run_budget_exhausted", "已达到本任务的调用次数上限，请明确增加预算后接续")
        profile = bind_profile(self.store, self.store.get("agent_profiles", profile_id))
        if not profile["enabled"]:
            raise DomainError("profile_disabled", "选定 Agent 未启用，未自动换用其他 Agent")
        snapshot = profile_snapshot(profile, task, purpose, collaborator_model)
        binding = session_binding(snapshot)
        runs = self.store.list("runs", task_id=task["id"])
        prior = [r for r in runs
                 if r["profile_id"] == profile_id and r.get("session_ref") and r["purpose"] == purpose
                 and r["state"] not in {"queued", *ACTIVE_RUNS}]
        matching = next((r for r in reversed(prior) if r.get("session_binding") == binding
                         and (not session_ref or r["session_ref"] == session_ref)), None)
        # Only an explicitly supplied native session may be resumed. The binding
        # check also covers automatic handoff and profile edits under the same ID.
        session_ref = session_ref if matching else None
        if purpose == "owner" and session_ref:
            last_owner = next((r for r in reversed(runs) if r["purpose"] == "owner"
                               and (r.get("session_ref") or r.get("started_at"))), None)
            if last_owner and last_owner.get("session_binding") != binding:
                session_ref = None
        run = self.store.insert(
            "runs",
            dict(
                id=new_id("R"),
                task_id=task["id"],
                epoch=task["epoch"],
                state="queued",
                profile_id=profile_id,
                profile_snapshot=snapshot,
                session_binding=binding,
                connection_id=profile["connection_id"],
                account_snapshot={key: profile["connection_snapshot"].get(key) for key in
                                  ("id", "name", "mode", "generation", "status")},
                effective_configuration=None,
                execution_options=(task.get("current_execution_options") if purpose == "owner" else None),
                execution_scope=(task.get("current_execution_scope") if purpose == "owner" else None),
                objective=objective,
                purpose=purpose,
                delegation_id=delegation_id,
                workspace_mode=workspace_mode or task["workspace_mode"],
                speed_mode=task.get("owner_speed", "native") if purpose == "owner" else "native",
                worktree_id=task["owner_worktree_id"] if purpose == "owner" else None,
                session_ref=session_ref,
                resume_mode="native_session" if session_ref else "snapshot_new_session",
                queued_at=now(),
                started_at=None,
                ended_at=None,
                first_output_at=None,
                pid=None,
                usage=dict(
                    input_tokens=None,
                    output_tokens=None,
                    cache_read_tokens=None,
                    cache_write_tokens=None,
                    reported_cost=None,
                    currency=None,
                    usage_source="unavailable",
                ),
                result_ref=None,
                error=None,
                cancel_requested=False,
                handed_off_delegations=[],
            ),
        )
        self.store.event(
            task["id"], "run.queued", {"purpose": purpose, "resume_mode": run["resume_mode"]}, run["id"]
        )
        if purpose == "owner" and is_systemic(run.get("execution_options")):
            continuity.initialize_goal(self, task, run)
        return run

    def update_task_policy(self, task_id: str, max_runs: int, allow_account_balance: bool,
                           expected_policy_revision: int = 0, require_integration: bool | None = None) -> dict:
        with self.store.transaction():
            task = self.store.get("tasks", task_id)
            if task.get("policy_revision", 0) != expected_policy_revision:
                raise DomainError("task_policy_conflict", "此任务设置已在其他窗口更新，请重新打开设置")
            used_runs = len(self.store.list("runs", task_id=task_id))
            if not max(1, used_runs) <= max_runs <= 100:
                raise DomainError("invalid_budget", "上限不能低于已有运行次数，且不能超过 100", 422)
            reset_budget_pause = (task.get("continuation") or {}).get("state") == "budget_exhausted" and max_runs > used_runs
            self.store.patch("tasks", task_id, max_runs=max_runs, allow_account_balance=allow_account_balance,
                             policy_revision=expected_policy_revision + 1,
                             **({"continuation": None} if reset_budget_pause else {}),
                             **({"require_integration": require_integration} if require_integration is not None else {}))
            self.store.event(task_id, "task.policy_updated", {"max_runs": max_runs,
                             "allow_account_balance": allow_account_balance})
            return self.task(task_id)

    def new_message(self, task_id: str, text: str, request_id: str,
                    execution_options: dict | None = None, attachment_ids: list[str] | None = None) -> dict:
        if not text.strip():
            raise DomainError("empty_instruction", "补充要求不能为空", 422)
        with self.action_lock, self.store.transaction():
            task = self.store.get("tasks", task_id)
            for message in self.store.list("messages", task_id=task_id):
                if message.get("request_id") == request_id:
                    if message["text"] != text:
                        raise DomainError("idempotency_mismatch", "相同请求编号不能提交不同指令")
                    previous = message.get("execution_options", {}).get("requested")
                    if previous != execution_options:
                        raise DomainError("idempotency_mismatch", "相同请求编号不能改变执行标签")
                    if message.get("requested_attachment_ids", []) != (attachment_ids or []):
                        raise DomainError("idempotency_mismatch", "相同请求编号不能改变附件")
                    return self.task(task_id)
            # Do not accept a user instruction that cannot be queued. The
            # transaction also preserves the draft and the currently active run
            # if configuration validation or queueing fails.
            if len(self.store.list("runs", task_id=task_id)) >= task["max_runs"]:
                raise DomainError("run_budget_exhausted", "已达到任务调用上限；要求尚未发送，请调整上限后重试")
            # Resolve before cancelling any work. Invalid labels must not stop
            # the current execution, mutate a profile, or queue a second run.
            resolved = (resolved_options(self.store, task, execution_options or {})
                        if execution_options is not None or task.get("default_execution_options") else None)
            if resolved:
                task = self.store.patch("tasks", task_id, **resolved["updates"])
            epoch = task["epoch"] + 1
            task = self.store.patch(
                "tasks", task_id, epoch=epoch, status="open", completed_at=None, current_deliverable_id=None,
                continuation=None,
            )
            self.store.insert(
                "messages",
                dict(
                    id=new_id("M"),
                    task_id=task_id,
                    epoch=epoch,
                    role="user",
                    text=text,
                    request_id=request_id,
                    attachment_ids=attachments.bind(self, attachment_ids, task_id),
                    requested_attachment_ids=attachment_ids or [],
                    **({"execution_options": {**resolved["snapshot"], "requested": execution_options}}
                       if resolved else {}),
                    created_at=now(),
                ),
            )
            for delegation in self.store.list("delegations", task_id=task_id):
                if delegation["epoch"] < epoch and delegation["state"] not in {
                    "cancelled",
                    "failed",
                    "superseded",
                }:
                    self.store.patch("delegations", delegation["id"], state="superseded")
            for action in self.store.list("human_actions", task_id=task_id):
                if action["state"] == "pending":
                    self.store.patch("human_actions", action["id"], state="superseded")
            for run in self.store.list("runs", task_id=task_id):
                if run["state"] == "queued":
                    self.store.patch(
                        "runs", run["id"], state="cancelled", ended_at=now(), error="instruction_superseded"
                    )
                elif run["state"] in ACTIVE_RUNS:
                    self.store.patch("runs", run["id"], cancel_requested=True)
            self.store.event(task_id, "instruction.updated", {"epoch": epoch, "text": text})
            prior_sessions = [r for r in self.store.list("runs", task_id=task_id)
                              if r["purpose"] == "owner" and r["profile_id"] == task["current_owner"]
                              and r.get("session_ref") and r["state"] not in {"queued", *ACTIVE_RUNS}]
            self._queue_run(task, task["current_owner"], objective=text, purpose="owner",
                            session_ref=prior_sessions[-1]["session_ref"] if prior_sessions else None)
            return self.task(task_id)

    def resume(
        self,
        task_id: str,
        profile_id: str | None,
        request_id: str,
        max_runs: int | None = None,
        fresh_session: bool = False,
        allow_account_balance: bool | None = None,
        preferred_collaborator: str | None = None,
        max_parallel_delegations: int | None = None,
        owner_speed: str | None = None,
        execution_options: dict | None = None,
    ) -> dict:
        resume_request = dict(
            profile_id=profile_id,
            max_runs=max_runs,
            fresh_session=fresh_session,
            allow_account_balance=allow_account_balance,
            preferred_collaborator=preferred_collaborator,
            max_parallel_delegations=max_parallel_delegations,
            owner_speed=owner_speed,
            execution_options=execution_options,
        )
        with self.store.transaction():
            task = self.store.get("tasks", task_id)
            existing = [
                r
                for r in self.store.list("runs", task_id=task_id)
                if r.get("resume_request_id") == request_id
            ]
            if existing:
                old_request = {
                    "allow_account_balance": None,
                    "preferred_collaborator": None,
                    "max_parallel_delegations": None,
                    "owner_speed": None,
                    "execution_options": None,
                    **existing[0].get("resume_request", {}),
                }
                if old_request != resume_request:
                    raise DomainError("idempotency_mismatch", "相同接续编号不能改变运行配置")
                return existing[0]
            if task["status"] in {"completed", "cancelled"}:
                raise DomainError("task_closed", "请先发送新指令以重新打开任务")
            if any(
                r["purpose"] == "owner" and r["state"] in {"queued", *ACTIVE_RUNS}
                for r in self.store.list("runs", task_id=task_id)
            ):
                raise DomainError("owner_active", "负责人已经排队或正在运行")
            if max_runs is not None:
                if max_runs < task["max_runs"] or max_runs > 100:
                    raise DomainError("invalid_budget", "新的调用上限必须介于当前上限与 100 之间", 422)
                task = self.store.patch("tasks", task_id, max_runs=max_runs)
            if allow_account_balance is not None:
                task = self.store.patch("tasks", task_id, allow_account_balance=allow_account_balance)
            chosen = profile_id or task["current_owner"]
            if owner_speed is not None:
                if owner_speed not in {"native", "standard", "fast"}:
                    raise DomainError("invalid_speed", "负责人速度设置无效", 422)
                chosen_profile = self.store.get("agent_profiles", chosen)
                validate_configuration(chosen_profile, chosen_profile.get("model"), chosen_profile.get("reasoning_effort"), owner_speed)
            effective_speed = owner_speed if owner_speed is not None else (
                task.get("owner_speed", "native") if chosen == task["current_owner"] else "native"
            )
            if self.store.get("agent_profiles", chosen)["adapter"] not in {"codex_cli", "claude_code_cli"}:
                effective_speed = "native"
            updates = {"owner_speed": effective_speed}
            if preferred_collaborator is not None:
                if (
                    preferred_collaborator
                    and not self.store.get("agent_profiles", preferred_collaborator)["enabled"]
                ):
                    raise DomainError("profile_disabled", "优先协作者未启用", 422)
                updates["preferred_collaborator"] = preferred_collaborator or None
            if max_parallel_delegations is not None:
                if not 1 <= max_parallel_delegations <= 7:
                    raise DomainError("invalid_parallel_limit", "并行子任务数需为 1 至 7", 422)
                updates.update(
                    max_parallel_delegations=max_parallel_delegations,
                    max_parallel=max_parallel_delegations + 1,
                )
            task = self.store.patch("tasks", task_id, **updates)
            continuation_updates = {"current_owner": chosen, "continuation": None}
            if profile_id is not None:
                continuation_updates["current_execution_scope"] = "task"
            if task.get("current_execution_options") is not None or profile_id is not None:
                prior_options = task.get("current_execution_options") or {"owner_profile_id": task["current_owner"]}
                current_options = {**prior_options, "owner_profile_id": chosen,
                                   "owner_speed": effective_speed,
                                   "preferred_collaborator": task.get("preferred_collaborator"),
                                   "max_parallel_delegations": task.get("max_parallel_delegations")}
                if prior_options.get("owner_profile_id") != chosen:
                    current_options.pop("model", None)
                    current_options.pop("reasoning_effort", None)
                defaults = {**task.get("default_execution_options", {})}
                for key, value in (("owner_profile_id", profile_id), ("owner_speed", owner_speed),
                                   ("preferred_collaborator", preferred_collaborator),
                                   ("max_parallel_delegations", max_parallel_delegations)):
                    if value is not None:
                        if key == "owner_profile_id" and defaults.get(key) != chosen:
                            defaults.pop("model", None)
                            defaults.pop("reasoning_effort", None)
                            defaults["owner_speed"] = effective_speed
                        defaults[key] = value
                continuation_updates.update(current_execution_options=current_options,
                                            default_execution_options=defaults)
            task = self.store.patch("tasks", task_id, **continuation_updates)
            if execution_options is not None:
                resolved = resolved_options(self.store, task, execution_options, inherit_current=True)
                task = self.store.patch("tasks", task_id, **resolved["updates"])
                chosen = task["current_owner"]
            sessions = [
                run for run in self.store.list("runs", task_id=task_id)
                if run["profile_id"] == chosen and run["purpose"] == "owner"
                and run.get("session_ref") and run["epoch"] == task["epoch"]
            ]
            session = sessions[-1]["session_ref"] if sessions and not fresh_session else None
            run = self._queue_run(
                task,
                chosen,
                objective="继续当前任务，处理新增结果和未完成事项。",
                purpose="owner",
                session_ref=session,
            )
            self.store.patch(
                "runs",
                run["id"],
                resume_request_id=request_id,
                resume_request=resume_request,
            )
            self.store.event(
                task_id,
                "task.resume_requested",
                {
                    "profile_id": chosen,
                    "mode": run["resume_mode"],
                    "allow_account_balance": task.get("allow_account_balance", False),
                },
            )
            return self.store.get("runs", run["id"])

    def delegate(self, owner_run_id: str, request: dict) -> dict:
        with self.store.transaction():
            owner = self.store.get("runs", owner_run_id)
            task = self.store.get("tasks", owner["task_id"])
            found = self.store.list(
                "delegations", task_id=task["id"], owner_run_id=owner_run_id, request_id=request["request_id"]
            )
            if found:
                if found[0]["request"] != request:
                    raise DomainError("idempotency_mismatch", "相同委托编号不能绑定不同子目标")
                return found[0]
            if owner["state"] != "running" or owner["epoch"] != task["epoch"]:
                raise DomainError("stale_owner", "只有当前指令下正在运行的 Agent 可以委托")
            if task["collaboration_preference"] == "never":
                raise DomainError("collaboration_disabled", "此任务明确禁止委托")
            if request.get("purpose") == "independent_review" and task["review_preference"] == "never":
                raise DomainError("review_disabled", "此任务明确禁止独立复核")
            if request.get("instruction_epoch", task["epoch"]) != task["epoch"]:
                raise DomainError("stale_epoch", "委托引用的是旧版指令")
            mode = request.get("workspace_mode", "read_only")
            if mode not in {"read_only", "isolated_write"}:
                raise DomainError("invalid_workspace_mode", "委托工作区模式无效", 422)
            if owner["workspace_mode"] == "read_only" and mode != "read_only":
                raise DomainError("permission_escalation", "只读任务不能委托写入")
            for ref in request.get("context_refs", []):
                allowed = {
                    x["id"]
                    for table in ("attachments", "evidence", "deliverables")
                    for x in self.store.list(table, task_id=task["id"])
                }
                if ref not in allowed:
                    raise DomainError("invalid_context_ref", "上下文引用不属于本任务", 422)
            for dependency in request.get("depends_on", []):
                dep = self.store.get("delegations", dependency)
                if dep["task_id"] != task["id"] or dep["epoch"] != task["epoch"]:
                    raise DomainError("invalid_dependency", "依赖不属于当前任务指令", 422)
            target = request.get("target_profile", "any")
            intent = owner.get("execution_options") or task.get("current_execution_options") or {}
            allowed = intent.get("collaborator_profiles") or []
            restricted = intent.get("collaborator_selection") == "restricted"
            if target != "any" and restricted and target not in allowed:
                raise DomainError("collaborator_not_allowed", "此协作者不在用户指定的范围内", 422)
            if target == "any":
                preferred = task.get("preferred_collaborator")
                candidates = [
                    p
                    for p in self.store.list("agent_profiles")
                    if p["enabled"]
                    and (p["id"] != owner["profile_id"] or p["id"] == preferred or p["id"] in allowed)
                    and (not restricted or p["id"] in allowed)
                    and (p.get("capability") or {}).get("availability") == "available"
                    and (
                        (p.get("capability") or {}).get("account_mode") != "native_wallet"
                        or task.get("allow_account_balance", False)
                    )
                    and (
                        mode != "read_only"
                        or (p.get("capability") or {}).get("read_only") == "native_sandbox"
                    )
                ]
                if not candidates:
                    raise DomainError(
                        "no_available_collaborator", "尚无探测可用的协作者，请先检查 Agent 配置"
                    )
                if preferred:
                    selected = next((item for item in candidates if item["id"] == preferred), None)
                    if not selected:
                        raise DomainError(
                            "preferred_collaborator_unavailable",
                            "优先协作者当前不可用、权限不符或余额计费未授权，请检查配置",
                        )
                    target = selected["id"]
                else:
                    candidates.sort(key=lambda p: p["id"] not in allowed)
                    target = candidates[0]["id"]
            roles = [a["responsibility"] for a in intent.get("assignments") or [] if a["profile_id"] == target]
            objective = request["objective"]
            if roles:
                objective += "\n用户指定的本轮分工：\n" + "\n".join(roles)
            delegation_id = new_id("G")
            run = self._queue_run(
                task,
                target,
                objective=objective,
                purpose="collaborator",
                delegation_id=delegation_id,
                workspace_mode=mode,
                collaborator_model=(intent.get("collaborator_models") or {}).get(target),
            )
            value = self.store.insert(
                "delegations",
                dict(
                    id=delegation_id,
                    task_id=task["id"],
                    owner_run_id=owner_run_id,
                    request_id=request["request_id"],
                    epoch=task["epoch"],
                    worker_run_id=run["id"],
                    state="queued",
                    target_profile=target,
                    request=request,
                    created_at=now(),
                    returned_at=None,
                    viewed_at=None,
                    handed_off_at=None,
                    disposition=None,
                    disposition_reason=None,
                    deliverable_id=None,
                    error=None,
                ),
            )
            self.store.event(
                task["id"],
                "delegation.queued",
                {"delegation_id": delegation_id, "started": False},
                owner_run_id,
            )
            return value

    def result(
        self, run_id: str, delegation_id: str, disposition: str | None = None, reason: str | None = None
    ) -> dict:
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            delegation = self.store.get("delegations", delegation_id)
            task = self.store.get("tasks", run["task_id"])
            if delegation["task_id"] != run["task_id"]:
                raise DomainError("wrong_task", "不能读取其他任务的委托", 403)
            if disposition:
                if run["epoch"] != task["epoch"] or delegation["epoch"] != task["epoch"]:
                    raise DomainError("stale_epoch", "旧指令结果仅能作为历史材料")
                if delegation["state"] not in {"returned", "consumed"}:
                    raise DomainError("result_not_ready", "尚无可采纳的完成结果")
                if disposition not in {"adopted", "partially_adopted", "rejected"} or not reason:
                    raise DomainError("invalid_disposition", "请明确采纳状态及依据", 422)
                if run["purpose"] != "owner" and run["id"] != delegation["owner_run_id"]:
                    raise DomainError("not_result_owner", "只能处理自己委托的结果", 403)
                delegation = self.store.patch(
                    "delegations",
                    delegation_id,
                    state="consumed",
                    disposition=disposition,
                    disposition_reason=reason,
                    consumed_by_run_id=run_id,
                )
                self.store.event(
                    run["task_id"],
                    "delegation.consumed",
                    {"delegation_id": delegation_id, "disposition": disposition},
                    run_id,
                )
            elif delegation["state"] in {"returned", "consumed"}:
                delegation = self.store.patch("delegations", delegation_id, viewed_at=now())
                self.store.event(
                    run["task_id"], "delegation.viewed", {"delegation_id": delegation_id}, run_id
                )
            delivery = (
                self.store.get("deliverables", delegation["deliverable_id"])
                if delegation.get("deliverable_id")
                else None
            )
            return {**delegation, "deliverable": delivery}

    def cancel_delegation(self, run_id: str, delegation_id: str) -> dict:
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            delegation = self.store.get("delegations", delegation_id)
            if run["id"] != delegation["owner_run_id"] and run["purpose"] != "owner":
                raise DomainError("not_delegation_owner", "只能取消自己委托的子任务", 403)
            if delegation["task_id"] != run["task_id"]:
                raise DomainError("wrong_task", "委托不属于本任务", 403)
            if delegation["state"] in {"returned", "consumed", "failed", "cancelled", "superseded"}:
                return delegation
            worker = self.store.get("runs", delegation["worker_run_id"])
            self.store.patch(
                "runs",
                worker["id"],
                cancel_requested=True,
                **({"state": "cancelled", "ended_at": now()} if worker["state"] == "queued" else {}),
            )
            delegation = self.store.patch("delegations", delegation_id, state="cancelled")
            self.store.event(run["task_id"], "delegation.cancelled", {"delegation_id": delegation_id}, run_id)
            return delegation

    def cancel_task(self, task_id: str) -> dict:
        with self.action_lock, self.store.transaction():
            task = self.store.get("tasks", task_id)
            if task["status"] == "cancelled":
                return self.task(task_id)
            if task["status"] == "completed":
                raise DomainError("task_closed", "任务已结束")
            for run in self.store.list("runs", task_id=task_id):
                if run["state"] in {"queued", *ACTIVE_RUNS}:
                    self.store.patch(
                        "runs",
                        run["id"],
                        cancel_requested=True,
                        **({"state": "cancelled", "ended_at": now()} if run["state"] == "queued" else {}),
                    )
            for delegation in self.store.list("delegations", task_id=task_id):
                if delegation["state"] in {"queued", "requested", "running"}:
                    self.store.patch("delegations", delegation["id"], state="cancelled")
            for action in self.store.list("human_actions", task_id=task_id):
                if action["state"] == "pending":
                    self.store.patch("human_actions", action["id"], state="superseded")
            self.store.patch("tasks", task_id, status="cancelled", continuation=None)
            self.store.event(task_id, "task.cancelled")
            return self.task(task_id)

    def claim_workspace(self, run_id: str) -> dict:
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            task = self.store.get("tasks", run["task_id"])
            workspace_id = run.get("worktree_id")
            if not workspace_id and run["purpose"] == "owner":
                workspace_id = task["owner_worktree_id"]
            if workspace_id:
                workspace = self.store.get("worktrees", workspace_id)
                if workspace.get("writer_run_id"):
                    raise DomainError("workspace_busy", "工作区已被另一个运行占用")
                if workspace.get("cleaned_at") or workspace.get("removed_repositories"):
                    workspace_id = None
            if not workspace_id:
                workspace_id = new_id("W")
                project = self.store.get("projects", task["project_id"])
                if task.get("repositories"):
                    project = {**project, "repositories": task["repositories"]}
                previous = next((d for d in reversed(self.store.list("deliverables", task_id=task["id"]))
                                 if self.store.get("runs", d["run_id"])["purpose"] == run["purpose"]
                                 and (run["purpose"] == "owner" or d["run_id"] == run_id)), None)
                if previous:
                    if project.get("repositories"):
                        seeds = {row["name"]: row["commit"] for row in previous["repositories"]}
                        project = {**project, "repositories": [{**row, "start_commit": seeds[row["name"]]} for row in project["repositories"]]}
                    else:
                        project = {**project, "start_commit": previous["commit"]}
                workspace = self.workspaces.create(
                    project,
                    task["id"],
                    workspace_id,
                    task.get("target_expected_head", task["base_commit"]),
                    run["workspace_mode"],
                )
                self.store.insert("worktrees", workspace)
                if run["purpose"] == "owner":
                    self.store.patch("tasks", task["id"], owner_worktree_id=workspace_id)
            project = self.store.get("projects", task["project_id"])
            observed = workspace_state.workspace_observation(workspace, project)
            roots = {m["name"]: m for m in workspace_state.members(workspace, project)}
            for member in observed["repositories"]:
                root = roots[member["name"]]["root_path"]
                if not Path(member["path"]).resolve().is_relative_to(self.workspaces.root) or not member["available"]:
                    raise DomainError("workspace_unavailable", "工作区已移动或无法读取，请在工作区详情中核对")
                expected = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
                actual = git(member["path"], "rev-parse", "--path-format=absolute", "--git-common-dir")
                if expected.stdout != actual.stdout:
                    raise DomainError("workspace_identity_changed", "工作区已指向另一仓库，已阻止接续")
            if workspace.get("repositories"):
                current = {m["name"]: m for m in observed["repositories"]}
                workspace = {**workspace, "repositories": [{**m, "branch": current[m["name"]]["branch"]} for m in workspace["repositories"]]}
            else:
                workspace = {**workspace, "branch": observed["repositories"][0]["branch"]}
            workspace = self.store.patch(
                "worktrees", workspace_id, writer_run_id=run_id, lease_version=workspace["lease_version"] + 1,
                branch=workspace["branch"], observed=observed,
                **({"repositories": workspace["repositories"]} if workspace.get("repositories") else {}),
            )
            self.store.patch("runs", run_id, worktree_id=workspace_id)
            self.store.event(
                task["id"],
                "workspace.claimed",
                {"worktree_id": workspace_id, "lease_version": workspace["lease_version"]},
                run_id,
            )
            return workspace

    def release_workspace(self, run_id: str):
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            if run.get("worktree_id"):
                workspace = self.store.get("worktrees", run["worktree_id"])
                if workspace.get("writer_run_id") == run_id:
                    task = self.store.get("tasks", run["task_id"])
                    project = self.store.get("projects", task["project_id"])
                    observed = workspace_state.workspace_observation(workspace, project)
                    updates = {"writer_run_id": None, "observed": observed}
                    if workspace.get("repositories"):
                        current = {m["name"]: m for m in observed["repositories"]}
                        updates["repositories"] = [{**m, "branch": current[m["name"]].get("branch")} for m in workspace["repositories"]]
                    else:
                        updates["branch"] = observed["repositories"][0].get("branch")
                    self.store.patch("worktrees", workspace["id"], **updates)
                    self.store.event(
                        run["task_id"], "workspace.released", {"worktree_id": workspace["id"]}, run_id
                    )

    def set_run_state(self, run_id: str, state: str, **updates) -> dict:
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            transition("run", run["state"], state)
            run = self.store.patch("runs", run_id, state=state, **updates)
            self.store.event(run["task_id"], "run." + state, updates, run_id)
            return run

    def publish(self, run_id: str, summary: str) -> dict:
        run = self.store.get("runs", run_id)
        task = self.store.get("tasks", run["task_id"])
        workspace = self.store.get("worktrees", run["worktree_id"])
        effective_base = task.get("target_expected_head", workspace["base_commit"])
        baseline = effective_base if run["purpose"] == "owner" else workspace["base_commit"]
        if workspace.get("repositories") and run["purpose"] == "owner":
            targets = {item["name"]: item for item in task["repositories"]}
            workspace = {
                **workspace,
                "repositories": [
                    {
                        **member,
                        "base_commit": targets[member["name"]].get(
                            "target_expected_head", targets[member["name"]]["base_commit"]
                        ),
                    }
                    for member in workspace["repositories"]
                ],
            }
        checkpoint = self.workspaces.checkpoint({**workspace, "base_commit": baseline})
        branch = checkpoint.pop("branch", workspace["branch"])
        diff_ref = self.artifacts.write(task["id"], checkpoint.pop("diff"), ".diff")
        summary_ref = self.artifacts.write(task["id"], summary, ".md")
        with self.store.transaction():
            existing = self.store.list("deliverables", run_id=run_id)
            if existing:
                return existing[0]
            task = self.store.get("tasks", task["id"])
            unfulfilled = self.unfulfilled_assignments(task, run)
            goal = continuity.memory(self, task["id"])
            goal_review = {}
            if run["purpose"] == "owner" and run["epoch"] == task["epoch"] and is_systemic(run.get("execution_options")):
                goal_review = {"goal_review": dict(
                    revision=goal["revision"], objective=goal["objective"],
                    criteria=goal["acceptance"], decisions=goal["decisions"],
                    checkpoint_ref=goal["artifact_ref"],
                )}
            delivery = self.store.insert(
                "deliverables",
                dict(
                    id=new_id("D"),
                    task_id=task["id"],
                    epoch=run["epoch"],
                    run_id=run_id,
                    base_commit=baseline,
                    branch=branch,
                    worktree_id=workspace["id"],
                    created_at=now(),
                    summary=summary,
                    summary_ref=summary_ref,
                    diff_ref=diff_ref,
                    partial=run["state"] != "succeeded" or bool(unfulfilled),
                    unresolved_constraints=unfulfilled,
                    goal_status="work_remaining" if continuity.unresolved_work(self, task["id"]) else "awaiting_confirmation",
                    outstanding_work=continuity.unresolved_work(self, task["id"]),
                    **goal_review,
                    **checkpoint,
                    verification=dict(
                        build="not_run",
                        tests="not_run",
                        independent_review="not_requested",
                        runtime_observation="unobserved",
                        user_acceptance="pending",
                        integration="pending",
                    ),
                ),
            )
            self.store.insert(
                "evidence",
                dict(
                    id=new_id("E"),
                    task_id=task["id"],
                    deliverable_id=delivery["id"],
                    kind="git_snapshot",
                    source="local_process",
                    project_commit=checkpoint["commit"],
                    state="observed",
                    raw_output_ref=diff_ref,
                    created_at=now(),
                ),
            )
            if run["purpose"] == "owner" and run["epoch"] == task["epoch"] and task["status"] != "cancelled":
                self.store.patch(
                    "tasks",
                    task["id"],
                    current_deliverable_id=delivery["id"],
                    status="delivered" if not delivery["partial"] else "interrupted",
                    continuation=None,
                )
                for action in self.store.list("human_actions", task_id=task["id"]):
                    if action["state"] == "pending" and action["deliverable_id"] != delivery["id"]:
                        self.store.patch("human_actions", action["id"], state="superseded")
            continuity.record_outcome(self, task, run, delivery)
            goal = continuity.memory(self, task["id"])
            owner_checkpoint = any(entry.get("run_id") == run_id and entry.get("source") == "agent_checkpoint"
                                   for entry in goal.get("history", []))
            if (run["purpose"] == "owner" and run["epoch"] == task["epoch"] and not delivery["partial"]
                    and task["status"] != "cancelled" and owner_checkpoint
                    and (continuity.unresolved_work(self, task["id"]) or run.get("continuation_signal") == "wait_user")):
                # This durable marker lets the dispatcher finish the decision
                # after a restart; old completed tasks have no such marker.
                self.store.patch("tasks", task["id"], continuation={
                    "state": "evaluating", "run_id": run_id, "epoch": run["epoch"]})
            self.store.event(
                task["id"],
                "deliverable.created",
                {
                    "deliverable_id": delivery["id"],
                    "commit": delivery["commit"],
                    "partial": delivery["partial"],
                },
                run_id,
            )
            return delivery

    @staticmethod
    def _continuation_progress(goal: dict, delivery: dict) -> dict:
        """Stable, observable markers; changing prose alone is not progress."""
        return {
            "commit": delivery.get("commit"),
            "work": sorted([item["id"], item["state"], sorted(item.get("evidence_refs", []))]
                           for item in goal.get("pending_work", [])),
            "acceptance": sorted([item["id"], sorted(item.get("evidence_refs", []))]
                                 for item in goal.get("acceptance", [])),
        }

    def advance_continuation(self, task_id: str) -> dict | None:
        """Queue one durable same-turn continuation, or record why it paused."""
        with self.action_lock, self.store.transaction():
            task = self.store.get("tasks", task_id)
            marker = task.get("continuation") or {}
            if marker.get("state") != "evaluating" or task["status"] != "delivered":
                return None
            run = self.store.get("runs", marker["run_id"])
            if run["epoch"] != task["epoch"] or run["state"] != "succeeded" or run.get("cancel_requested"):
                self.store.patch("tasks", task_id, continuation=None)
                return None
            runs = self.store.list("runs", task_id=task_id)
            if any(r["id"] != run["id"] and r["state"] in {"queued", *ACTIVE_RUNS} for r in runs):
                return None
            if any(d["epoch"] == task["epoch"] and d["state"] in {"queued", "requested", "running", "returned"}
                   and not d.get("handed_off_at") for d in self.store.list("delegations", task_id=task_id)):
                return None
            if any(a["state"] in {"pending", "executing", "needs_reconciliation", "needs_manual_resolution"}
                   for a in self.store.list("human_actions", task_id=task_id)):
                return None
            workspace = self.store.get("worktrees", run["worktree_id"])
            if workspace.get("writer_run_id") or workspace.get("needs_process_reconciliation"):
                return None
            delivery = self.store.get("deliverables", task["current_deliverable_id"])
            goal = continuity.memory(self, task_id)
            pending = continuity.unresolved_work(self, task_id)
            actionable = [item for item in pending if item["state"] == "open"]

            def pause(state: str, reason: str):
                info = {"state": state, "reason": reason, "run_id": run["id"], "epoch": run["epoch"]}
                self.store.patch("tasks", task_id, continuation=info)
                self.store.event(task_id, "continuation." + state, {"reason": reason}, run["id"])
                return None

            signal = run.get("continuation_signal")
            if signal == "wait_user" or (pending and not actionable):
                return pause("waiting_user", run.get("continuation_reason") or "未完事项需要用户处理后才能继续。")
            if signal == "finished":
                return pause("waiting_user", run.get("continuation_reason") or "运行已结束，仍有未完事项，请核对。")
            if not actionable:
                self.store.patch("tasks", task_id, continuation=None)
                return None
            if len(runs) >= task["max_runs"]:
                return pause("budget_exhausted", "已达到任务调用上限，未完事项已保存。")
            progress = self._continuation_progress(goal, delivery)
            if run.get("auto_continuation_of") and run.get("continuation_progress_baseline") == progress:
                return pause("stalled", "自动接续后没有检测到代码版本、事项状态或验收依据变化，已暂停避免重复调用。")
            try:
                profile = bind_profile(self.store, self.store.get("agent_profiles", run["profile_id"]))
                selected = profile_snapshot(profile, task, "owner")
                if (task["current_owner"] != run["profile_id"] or session_binding(selected) != run.get("session_binding")
                        or task.get("owner_speed", "native") != run.get("speed_mode", "native")
                        or task.get("current_execution_options") != run.get("execution_options")
                        or any(selected.get(key) != (run.get("profile_snapshot") or {}).get(key)
                               for key in ("config_ref", "runtime_args"))):
                    return pause("waiting_user", "负责人、账号或运行配置已变化，请确认后继续。")
                child = self._queue_run(task, run["profile_id"], purpose="owner", session_ref=run.get("session_ref"),
                                        objective="继续完成用户已授权的未完事项；局部受阻时先推进其他可执行工作。")
            except DomainError as exc:
                return pause("waiting_user", str(exc))
            child = self.store.patch("runs", child["id"], auto_continuation_of=run["id"],
                                     continuation_progress_baseline=progress)
            self.store.patch("tasks", task_id, status="open", continuation={
                "state": "scheduled", "run_id": child["id"], "previous_run_id": run["id"], "epoch": run["epoch"]})
            self.store.event(task_id, "continuation.scheduled", {"previous_run_id": run["id"],
                             "remaining_budget": task["max_runs"] - len(runs) - 1}, child["id"])
            return child

    def unfulfilled_assignments(self, task: dict, run: dict) -> list[dict]:
        if run["purpose"] != "owner":
            return []
        completed = {d["target_profile"] for d in self.store.list("delegations", task_id=task["id"])
                     if d["epoch"] == run["epoch"] and d["state"] in {"returned", "consumed"}
                     and d.get("disposition") != "rejected"}
        return [a for a in (run.get("execution_options") or {}).get("assignments") or []
                if a["requirement"] == "required" and a["profile_id"] not in completed]

    def request_runtime_permission(self, run_id: str, native: dict) -> dict:
        with self.store.transaction():
            run = self.store.get("runs", run_id)
            task = self.store.get("tasks", run["task_id"])
            if run["epoch"] != task["epoch"] or run["state"] not in ACTIVE_RUNS or run["cancel_requested"]:
                raise DomainError("stale_run", "此原生权限请求已经失效")
            options = [x for x in native.get("options", []) if x.get("kind") in {"allow_once", "reject_once"}]
            action = self.store.insert("human_actions", dict(id=new_id("H"), task_id=task["id"],
                deliverable_id=None, state="pending", kind="runtime_permission", run_id=run_id,
                epoch=run["epoch"], options=options, native_tool=native.get("toolCall", {}),
                created_at=now(), idempotency_key=new_id("permission")))
            self.store.patch("tasks", task["id"], status="waiting_human")
            self.store.event(task["id"], "permission.requested", {"action_id": action["id"]}, run_id)
            return action

    def respond_runtime_permission(self, action_id: str, option_id: str) -> dict:
        with self.store.transaction():
            action = self.store.get("human_actions", action_id)
            if action.get("kind") != "runtime_permission":
                raise DomainError("wrong_action_kind", "这不是原生工具权限请求", 422)
            run = self.store.get("runs", action["run_id"])
            task = self.store.get("tasks", action["task_id"])
            if action["state"] != "pending" or task["epoch"] != action["epoch"] or run["cancel_requested"] or run["state"] not in ACTIVE_RUNS:
                raise DomainError("stale_permission", "运行已变化，此权限请求已失效")
            if option_id not in [x["optionId"] for x in action["options"]]:
                raise DomainError("invalid_permission_option", "请选择原生提供的单次权限选项", 422)
            value = self.store.patch("human_actions", action_id, state="resolved", option_id=option_id, resolved_at=now())
            if not any(x["state"] == "pending" for x in self.store.list("human_actions", task_id=task["id"])):
                self.store.patch("tasks", task["id"], status="running")
            self.store.event(task["id"], "permission.resolved", {"action_id": action_id, "option_id": option_id}, run["id"])
            return value

    def create_integration_action(self, deliverable_id: str) -> dict:
        action = self._create_integration_action(deliverable_id)
        if action["state"] == "pending" and not action.get("preparation_id"):
            return self.prepare_integration_action(action["id"])
        return action

    def integration_action_view(self, action: dict) -> dict:
        """Legacy actions keep their immutable delivery identity, with only changed members visible/executable."""
        if not action.get("repositories"):
            return action
        delivery = self.store.get("deliverables", action["deliverable_id"])
        changed = {item["name"] for item in delivery["repositories"] if item.get("changed_files")
                   or ("changed_files" not in item and item["base_commit"] != item["commit"])}
        files = {m["name"]: m.get("changed_files", []) for m in delivery["repositories"]}
        return {**action, "source_manifest": action.get("source_manifest") or action["repositories"],
                "changed_repository_names": sorted(changed),
                "repositories": [{**item, "changed_files": files[item["name"]]} for item in action["repositories"] if item["name"] in changed]}

    def _editable_integration(self, action_id: str) -> tuple[dict, dict]:
        action = self.integration_action_view(self.store.get("human_actions", action_id))
        task = self.store.get("tasks", action["task_id"])
        if action["state"] not in {"pending", "needs_manual_resolution", "needs_reconciliation"} or action["epoch"] != task["epoch"] or task["current_deliverable_id"] != action["deliverable_id"]:
            raise DomainError("stale_action", "该合并确认已过期，请查看最新交付")
        if any(r["state"] in {"queued", *ACTIVE_RUNS} for r in self.store.list("runs", task_id=task["id"])):
            raise DomainError("task_still_running", "请等待当前运行结束后处理合并")
        return action, task

    def prepare_integration_action(self, action_id: str, targets: dict[str, str] | None = None) -> dict:
        with self.action_lock:
            action, task = self._editable_integration(action_id)
            project = self.store.get("projects", task["project_id"])
            members = action.get("repositories") or [{**action, "root_path": project["root_path"]}]
            if targets and not set(targets).issubset({m.get("name", "") for m in members}):
                raise DomainError("invalid_repository", "请选择改动仓库的目标分支", 422)
            prepared = []
            for member in members:
                if targets and member.get("name", "") in targets:
                    branch = targets[member.get("name", "")]
                    if branch != member["target_branch"] and self.workspaces.reconcile({"root_path": member["root_path"]}, member):
                        raise DomainError("already_integrated", "此仓库已合并，请保留原目标分支")
                    member = {**member, "target_branch": branch, "target_selected": True}
                try:
                    prepared.append(integration.prepare(self.workspaces, member, action_id))
                except DomainError as exc:
                    prepared.append({**member, "state": "blocked", "merge_state": "blocked", "error": exc.code, "message": exc.message})
            blocked = [m for m in prepared if m["merge_state"] in {"blocked", "conflict"}]
            values = {"state": "needs_manual_resolution" if blocked else "pending", "preparation_id": new_id("P"),
                      "message": "请处理下面的冲突或阻塞项，然后确认合并。" if blocked else "已准备好，仅合并以下有改动的仓库。",
                      "error": None, "validation": None}
            if action.get("repositories"):
                values.update(repositories=prepared, source_manifest=action["source_manifest"], changed_repository_names=action["changed_repository_names"])
            else:
                values.update({k: v for k, v in prepared[0].items() if k in {"expected_head", "prepared_commit", "prepared_for_branch", "preparation_path", "conflict_files", "merge_state", "error", "target_branch", "target_selected"}})
                if blocked:
                    values["message"] = prepared[0].get("message")
            with self.store.transaction():
                updated = self.store.patch("human_actions", action_id, **values)
                self.store.event(task["id"], "integration.prepared", {"action_id": action_id, "state": values["state"]})
            return updated

    def integration_targets(self, action_id: str) -> list[dict]:
        from .workspace import git
        action, task = self._editable_integration(action_id)
        project = self.store.get("projects", task["project_id"])
        members = action.get("repositories") or [{**action, "root_path": project["root_path"]}]
        return [{"name": m.get("name", ""), "target_branch": m["target_branch"], "branches": [b for b in git(
            m["root_path"], "for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines() if not b.startswith("plypath/")]}
            for m in members]

    def integration_diff(self, action_id: str, preparation_id: str) -> tuple[dict, dict]:
        action = self.integration_action_view(self.store.get("human_actions", action_id))
        task = self.store.get("tasks", action["task_id"])
        if action.get("preparation_id") != preparation_id:
            raise DomainError("stale_preparation", "合并准备已更新，请重新打开", 409)
        members = action.get("repositories") or [action]
        if any(not m.get("prepared_commit") or m.get("conflict_files") for m in members):
            raise DomainError("unresolved_conflict", "请先处理冲突文件", 409)
        project = self.store.get("projects", task["project_id"])
        versions = [{**m, "commit": m["prepared_commit"], "base_commit": m["expected_head"]} for m in members]
        delivery = {"id": preparation_id, "commit": repository_version(versions) if action.get("repositories") else versions[0]["commit"]}
        delivery.update({"repositories": versions} if action.get("repositories") else {"base_commit": versions[0]["base_commit"]})
        return delivery, project

    def check_integration(self, action_id: str, command: list[str], kind: str = "tests", timeout: int = 120, compare_baseline: bool = False) -> dict:
        with self.action_lock:
            action, task = self._editable_integration(action_id)
            project = self.store.get("projects", task["project_id"])
            self.workspaces.preflight(project, action, allow_applied=True)
            selected = {m["name"]: m for m in action.get("repositories", [])}
            commits = {m["name"]: m.get("prepared_commit") or m["commit"] for m in action.get("repositories", [])}
            members = None
            if project.get("repositories"):
                members = []
                for member in project["repositories"]:
                    target = selected.get(member["name"])
                    head = commits[member["name"]] if target else self.workspaces.inspect(member["root_path"])["base_commit"]
                    members.append({"name": member["name"], "path": member["root_path"], "commit": head})
            commit = action.get("prepared_commit") or action["commit"]
            result = isolated_check({"path": project["root_path"]}, command, timeout, commit=commit, repositories=members)
            ref = self.artifacts.write(task["id"], result.pop("output"))
            validation = {**result, "kind": kind, "command": command, "raw_output_ref": ref,
                          "preparation_id": action.get("preparation_id"), "commits": {m["name"]: m["commit"] for m in members} if members else {"": commit}}
            with self.store.transaction():
                self.store.patch("human_actions", action_id, validation=validation)
                self.store.event(task["id"], "integration.checked", {"action_id": action_id, "status": result["status"], "raw_output_ref": ref})
            return validation

    def integration_conflict(self, action_id: str, repository: str, file_id: int) -> dict:
        with self.action_lock:
            action, _ = self._editable_integration(action_id)
            member = next((m for m in action.get("repositories", []) if m["name"] == repository), None) if action.get("repositories") else action
            if member is None:
                raise DomainError("invalid_repository", "此仓库不属于合并范围", 404)
            return {**integration.conflict_file(member, file_id), "preparation_id": action.get("preparation_id")}

    def resolve_integration_conflict(self, action_id: str, repository: str, file_id: int, preparation_id: str, content: str | None = None, choice: str | None = None) -> dict:
        with self.action_lock:
            action, task = self._editable_integration(action_id)
            if preparation_id != action.get("preparation_id"):
                raise DomainError("stale_preparation", "合并准备已更新，请刷新后继续", 409)
            members = action.get("repositories") or [action]
            index = next((i for i, m in enumerate(members) if m.get("name", "") == repository), -1)
            if index < 0:
                raise DomainError("invalid_repository", "此仓库不属于合并范围", 404)
            members[index] = integration.resolve(members[index], file_id, content=content, choice=choice)
            blocked = any(m.get("merge_state") in {"conflict", "blocked"} for m in members)
            updates = {"state": "needs_manual_resolution" if blocked else "pending", "preparation_id": new_id("P"),
                       "message": "还有冲突或阻塞项需要处理。" if blocked else "冲突已处理，请核对结果后确认本地合并。"}
            updates.update({"repositories": members} if action.get("repositories") else {k: members[0][k] for k in ("prepared_commit", "conflict_files", "merge_state")})
            with self.store.transaction():
                value = self.store.patch("human_actions", action_id, **updates)
                self.store.event(task["id"], "integration.conflict_resolved", {"action_id": action_id, "repository": repository})
            return value

    def _create_integration_action(self, deliverable_id: str) -> dict:
        with self.action_lock, self.store.transaction():
            delivery = self.store.get("deliverables", deliverable_id)
            task = self.store.get("tasks", delivery["task_id"])
            if task["current_deliverable_id"] != delivery["id"] or delivery["epoch"] != task["epoch"]:
                raise DomainError("stale_delivery", "请查看并确认最新交付版本")
            if delivery["partial"] or not delivery["changed_files"]:
                raise DomainError("no_integrable_changes", "此版本没有可确认集成的完整代码变更")
            key = f"integrate:{delivery['id']}:{task['target_branch']}"
            found = self.store.list("human_actions", idempotency_key=key)
            if found:
                if found[0]["state"] == "rejected":
                    action = self.store.patch("human_actions", found[0]["id"], state="pending", responded_at=None)
                    if task["status"] != "completed":
                        self.store.patch("tasks", task["id"], status="waiting_human")
                    self.store.event(task["id"], "action.requested", {"action_id": action["id"],
                        "deliverable_id": delivery["id"], "target_branch": action["target_branch"]})
                    return action
                return found[0]
            project = self.store.get("projects", task["project_id"])
            members = []
            if delivery.get("repositories"):
                targets = {item["name"]: item for item in task["repositories"]}
                members = [
                    dict(
                        name=item["name"],
                        root_path=item["root_path"],
                        commit=item["commit"],
                        expected_head=targets[item["name"]].get(
                            "target_expected_head", targets[item["name"]]["base_commit"]
                        ),
                        target_branch=targets[item["name"]]["target_branch"],
                        target_selected=targets[item["name"]].get("target_selected", False),
                        task_branch=item["branch"],
                        state="pending",
                    )
                    for item in delivery["repositories"]
                ]
            commands = members or [{"root_path": project["root_path"], "commit": delivery["commit"]}]
            action = self.store.insert(
                "human_actions",
                dict(
                    id=new_id("H"),
                    task_id=task["id"],
                    deliverable_id=deliverable_id,
                    action_type="integrate_local",
                    epoch=task["epoch"],
                    state="pending",
                    idempotency_key=key,
                    commit=delivery["commit"],
                    expected_head=task.get("target_expected_head", task["base_commit"]),
                    target_branch=task["target_branch"],
                    target_selected=task.get("target_selected", False),
                    task_branch=delivery["branch"],
                    created_at=now(),
                    integrated_commit=None,
                    manual_command="\n".join(
                        shlex.join(
                            [
                                "git",
                                "-C",
                                item["root_path"],
                                "merge",
                                "--ff-only",
                                item["commit"],
                            ]
                        )
                        for item in commands
                    ),
                    **({"repositories": members} if members else {}),
                ),
            )
            if task["status"] != "completed":
                self.store.patch("tasks", task["id"], status="waiting_human")
            self.store.event(
                task["id"],
                "action.requested",
                {
                    "action_id": action["id"],
                    "deliverable_id": deliverable_id,
                    "target_branch": action["target_branch"],
                },
            )
            return action

    def respond(self, action_id: str, approve: bool, expected_commit: str, *, retry: bool = False, expected_preparation: str | None = None) -> dict:
        with self.action_lock:
            with self.store.transaction():
                action = self.integration_action_view(self.store.get("human_actions", action_id))
                if expected_preparation is not None and expected_preparation != action.get("preparation_id"):
                    raise DomainError("stale_preparation", "合并准备已更新，请刷新后确认", 409)
                if expected_commit != action["commit"]:
                    raise DomainError("version_mismatch", "确认的提交与所展示版本不一致")
                retrying = (
                    retry
                    and action["state"]
                    in {
                        "needs_reconciliation",
                        "needs_manual_resolution",
                    }
                )
                if (
                    action["state"]
                    in {
                        "executed",
                        "rejected",
                        "needs_reconciliation",
                        "needs_manual_resolution",
                    }
                    and not retrying
                ):
                    return action
                task = self.store.get("tasks", action["task_id"])
                if (
                    (action["state"] != "pending" and not retrying)
                    or action["epoch"] != task["epoch"]
                    or task["current_deliverable_id"] != action["deliverable_id"]
                ):
                    raise DomainError("stale_action", "该确认已过期，请查看最新交付")
                if any(
                    r["state"] in {"queued", *ACTIVE_RUNS}
                    for r in self.store.list("runs", task_id=task["id"])
                ):
                    raise DomainError("task_still_running", "任务仍在运行，请等待当前工作结束后确认集成")
                if retrying and not approve:
                    raise DomainError("invalid_retry", "部分合并需要核对后继续，不能撤销已经执行的提交")
                if not approve:
                    action = self.store.patch(
                        "human_actions", action_id, state="rejected", responded_at=now()
                    )
                    if task["status"] != "completed":
                        self.store.patch("tasks", task["id"], status="delivered")
                    self.store.event(task["id"], "action.rejected", {"action_id": action_id})
                    return action
                project = self.store.get("projects", task["project_id"])
                action = {**action, "retry": retrying}
                try:
                    self.workspaces.preflight(project, action, allow_applied=retrying)
                except DomainError as exc:
                    action = self.store.patch(
                        "human_actions",
                        action_id,
                        state="needs_manual_resolution",
                        error=exc.code,
                        message=exc.message,
                    )
                    self.store.event(
                        task["id"], "integration.blocked", {"action_id": action_id, "reason": exc.code}
                    )
                    return action
                self.store.patch("human_actions", action_id, **{**action, "state": "executing", "responded_at": now()})
                self.store.event(task["id"], "integration.started", {"action_id": action_id})
            # The durable executing marker precedes the actual side effect.
            try:
                if action.get("repositories"):
                    commit = self.workspaces.integrate(
                        project, action, progress=lambda members: self._integration_progress(action, members)
                    )
                else:
                    commit = self.workspaces.integrate(project, action)
            except BaseException as exc:
                with self.store.transaction():
                    self.store.patch(
                        "human_actions",
                        action_id,
                        state="needs_reconciliation",
                        message=str(exc) or "合并中断，请核对各仓库结果后继续",
                    )
                    self.store.event(task["id"], "integration.needs_reconciliation", {"action_id": action_id})
                if action.get("repositories"):
                    self._integration_progress(action, self.workspaces.integration_progress(project, action))
                    if isinstance(exc, DomainError):
                        return self.store.get("human_actions", action_id)
                raise
            with self.store.transaction():
                return self._record_integration(action, commit)

    def _integration_progress(self, action: dict, members: list[dict]):
        with self.store.transaction():
            self.store.patch("human_actions", action["id"], repositories=members)
            delivery = self.store.get("deliverables", action["deliverable_id"])
            changed = members
            partial = any(item["state"] == "integrated" for item in changed)
            verification = {**delivery["verification"], "integration": "partial" if partial else "pending"}
            self.store.patch("deliverables", delivery["id"], verification=verification)
            self.store.event(
                action["task_id"],
                "integration.progress",
                {
                    "action_id": action["id"],
                    "repositories": members,
                },
            )

    def _record_integration(self, action: dict, commit: str) -> dict:
        delivery = self.store.get("deliverables", action["deliverable_id"])
        verification = {
            **delivery["verification"],
            "integration": "integrated",
        }
        self.store.patch("deliverables", delivery["id"], verification=verification)
        action = self.store.patch(
            "human_actions", action["id"], state="executed", integrated_commit=commit, executed_at=now()
        )
        task = self.store.get("tasks", action["task_id"])
        if action["epoch"] == task["epoch"] and task["current_deliverable_id"] == action["deliverable_id"]:
            targets = {m["name"]: m for m in action.get("repositories", [])}
            repositories = [{**item, **({"target_expected_head": targets[item["name"]].get("prepared_commit") or targets[item["name"]]["commit"],
                "target_branch": targets[item["name"]]["target_branch"], "target_selected": targets[item["name"]].get("target_selected", False)} if item["name"] in targets else {})}
                for item in task.get("repositories", [])]
            self.store.patch(
                "tasks",
                action["task_id"],
                status="completed" if task["status"] == "completed" else "delivered",
                integrated_at=now(),
                target_expected_head=repository_version([{**m, "expected": m.get("target_expected_head", m["base_commit"])} for m in repositories], "expected") if repositories else commit,
                **({"repositories": repositories} if repositories else {"target_branch": action["target_branch"], "target_selected": action.get("target_selected", False)}),
            )
        self.store.event(
            action["task_id"], "integration.completed", {"action_id": action["id"], "commit": commit}
        )
        return action

    def complete(self, task_id: str) -> dict:
        with self.store.transaction():
            task = self.store.get("tasks", task_id)
            if task["status"] == "completed":
                return self.task(task_id)
            if task["status"] != "delivered" or not task["current_deliverable_id"]:
                raise DomainError("no_complete_delivery", "需要先有当前指令下的完整交付")
            if any(r["state"] in {"queued", *ACTIVE_RUNS} for r in self.store.list("runs", task_id=task_id)):
                raise DomainError("task_still_running", "仍有未结束的运行")
            delivery = self.store.get("deliverables", task["current_deliverable_id"])
            if task["require_integration"] and delivery["verification"]["integration"] != "integrated":
                raise DomainError("integration_required", "任务要求本地集成，但当前版本尚未集成")
            if continuity.unresolved_work(self, task_id):
                raise DomainError("goal_work_remaining", "目标记录中仍有未完成事项，请继续推进或明确调整目标后再确认结束")
            transition("task", task["status"], "completed")
            goal = continuity.memory(self, task_id)
            confirmation = {"deliverable_id": delivery["id"], "goal_revision": goal["revision"],
                            "goal_ref": goal["artifact_ref"]}
            self.store.patch("deliverables", delivery["id"], user_accepted_at=now(), verification={
                **delivery["verification"], "user_acceptance": "approved"})
            self.store.patch("tasks", task_id, status="completed", completed_at=now(), completion=confirmation)
            self.store.event(task_id, "task.completed", confirmation)
            return self.task(task_id)

    def check(
        self, deliverable_id: str, command: list[str], kind: str = "tests", compare_baseline: bool = False
    ) -> dict:
        if kind not in {"tests", "build"} or not command or any(not isinstance(x, str) for x in command):
            raise DomainError("invalid_check", "请指定构建或测试的命令参数列表", 422)
        delivery = self.store.get("deliverables", deliverable_id)
        task = self.store.get("tasks", delivery["task_id"])
        project = self.store.get("projects", task["project_id"])
        source = {"path": project["root_path"]}
        repositories = [{**repo, "path": repo["root_path"]} for repo in delivery.get("repositories", [])]
        started_at = now()
        try:
            baseline_result = (
                isolated_check(
                    source,
                    command,
                    commit=delivery["base_commit"],
                    repositories=repositories,
                    baseline=bool(repositories),
                )
                if compare_baseline
                else None
            )
            result = isolated_check(
                source, command, commit=delivery["commit"], repositories=repositories
            )
        except DomainError as exc:
            result = dict(status="blocked", exit_code=None, output=exc.message, reason=exc.code)
            baseline_result = None
        output_ref = self.artifacts.write(delivery["task_id"], result.pop("output"))
        with self.store.transaction():
            evidence = self.store.insert(
                "evidence",
                dict(
                    id=new_id("E"),
                    task_id=delivery["task_id"],
                    deliverable_id=deliverable_id,
                    source="local_process" if result["exit_code"] is not None else "runtime",
                    kind=kind,
                    command=command,
                    project_commit=delivery["commit"],
                    state=result["status"],
                    started_at=started_at,
                    finished_at=now(),
                    raw_output_ref=output_ref,
                    **result,
                ),
            )
            current = self.store.get("deliverables", deliverable_id)
            baseline_fields = {}
            if baseline_result is not None:
                baseline_ref = self.artifacts.write(delivery["task_id"], baseline_result.pop("output"))
                baseline_evidence = self.store.insert(
                    "evidence",
                    dict(
                        id=new_id("E"),
                        task_id=delivery["task_id"],
                        deliverable_id=deliverable_id,
                        source="local_process" if baseline_result["exit_code"] is not None else "runtime",
                        kind="baseline_" + kind,
                        command=command,
                        project_commit=delivery["base_commit"],
                        state=baseline_result["status"],
                        raw_output_ref=baseline_ref,
                        created_at=now(),
                        **baseline_result,
                    ),
                )
                baseline_fields = {
                    "baseline": "baseline_broken"
                    if baseline_result["status"] == "failed"
                    else baseline_result["status"],
                    "baseline_evidence_id": baseline_evidence["id"],
                }
            self.store.patch(
                "deliverables",
                deliverable_id,
                verification={**current["verification"], kind: result["status"], **baseline_fields},
            )
            self.store.event(
                delivery["task_id"],
                "evidence.recorded",
                {"evidence_id": evidence["id"], "deliverable_id": deliverable_id, "state": evidence["state"]},
            )
            return evidence

    def attach(self, task_id: str, path: str) -> dict:
        self.store.get("tasks", task_id)
        source = Path(path).expanduser().resolve(strict=True)
        if not source.is_file() or source.stat().st_size > 20 * 1024 * 1024:
            raise DomainError("invalid_attachment", "附件必须是 20 MB 以内的普通文件", 422)
        data = source.read_bytes()
        checksum = self.artifacts.checksum(data)
        with self.store.transaction():
            existing = self.store.list("attachments", task_id=task_id, checksum=checksum)
            if existing:
                return existing[0]
            # Binary content stays local; it is referenced, never duplicated into
            # the prompt or treated as instructions.
            folder = self.artifacts.root / task_id
            folder.mkdir(exist_ok=True, mode=0o700)
            target = folder / new_id("attachment")
            target.write_bytes(data)
            target.chmod(0o600)
            value = self.store.insert(
                "attachments",
                dict(
                    id=new_id("A"),
                    task_id=task_id,
                    checksum=checksum,
                    filename=source.name,
                    path_ref=str(target.relative_to(self.artifacts.root)),
                    created_at=now(),
                ),
            )
            self.store.event(task_id, "attachment.added", {"attachment_id": value["id"]})
            return value

    def snapshot(self, task_id: str) -> dict:
        task = self.task(task_id)
        deliveries = self.store.list("deliverables", task_id=task_id)
        return dict(
            task_id=task_id,
            instruction_epoch=task["epoch"],
            goal_state=continuity.memory(self, task_id),
            goal=task["goal"],
            project={
                "id": task["project_id"],
                "base_commit": task["base_commit"],
                **({"repositories": task["repositories"]} if task.get("repositories") else {}),
            },
            owner_profile=task["current_owner"],
            prior_runs=[
                {
                    "id": run["id"],
                    "epoch": run["epoch"],
                    "state": run["state"],
                    "raw_events_ref": run.get("raw_events_ref"),
                }
                for run in self.store.list("runs", task_id=task_id)
            ],
            instructions=[
                m["text"] for m in self.store.list("messages", task_id=task_id) if m["role"] == "user"
            ],
            artifacts=[
                {
                    "id": d["id"],
                    "commit": d["commit"],
                    "summary_ref": d["summary_ref"],
                    **({"repositories": d["repositories"]} if d.get("repositories") else {}),
                }
                for d in deliveries
            ],
            delegations=self.store.list("delegations", task_id=task_id),
            pending_actions=self.store.list("human_actions", task_id=task_id),
            known_facts=[],
            hypotheses=[],
            pending=["任务尚未结束"] if task["status"] != "completed" else [],
            completed=["用户确认任务结束"] if task["status"] == "completed" else [],
        )

    def recover(self) -> dict:
        interrupted = []
        with self.store.transaction():
            for action in self.store.list("human_actions"):
                if action.get("kind") == "runtime_permission" and action["state"] == "pending":
                    self.store.patch("human_actions", action["id"], state="superseded")
            for run in self.store.list("runs"):
                if run["state"] in ACTIVE_RUNS:
                    self.store.patch(
                        "runs",
                        run["id"],
                        state="interrupted",
                        ended_at=now(),
                        error="service_restarted_process_not_reattachable",
                    )
                    task = self.store.get("tasks", run["task_id"])
                    pending_actions = [a for a in self.store.list("human_actions", task_id=task["id"])
                                       if a["state"] in {"pending", "executing", "needs_reconciliation", "needs_manual_resolution"}]
                    if task["status"] not in {"completed", "cancelled"} and not (task["status"] == "waiting_human" and pending_actions):
                        self.store.patch("tasks", task["id"], status="interrupted")
                    if run.get("delegation_id"):
                        delegation = self.store.get("delegations", run["delegation_id"])
                        if delegation["state"] != "superseded":
                            self.store.patch(
                                "delegations", delegation["id"], state="failed", error="interrupted"
                            )
                    self.store.event(task["id"], "run.interrupted", {"reason": "service_restart"}, run["id"])
                    interrupted.append(run["id"])
            for workspace in self.store.list("worktrees"):
                writer = workspace.get("writer_run_id")
                if writer and self.store.get("runs", writer)["state"] not in {
                    "queued",
                    "starting",
                    "running",
                }:
                    # A crashed server may leave the child alive. Preserve the
                    # lease until the runner verifies or terminates that PID.
                    self.store.patch("worktrees", workspace["id"], needs_process_reconciliation=True)
        for action in self.store.list("human_actions"):
            if action["state"] in {"executing", "needs_reconciliation"}:
                if action.get("kind") == "remote_push":
                    with self.store.transaction():
                        self.store.patch("human_actions", action["id"], state="needs_reconciliation")
                        self.store.event(action["task_id"], "push.needs_reconciliation", {"action_id": action["id"]})
                    continue
                task = self.store.get("tasks", action["task_id"])
                project = self.store.get("projects", task["project_id"])
                if action.get("repositories"):
                    self._integration_progress(action, self.workspaces.integration_progress(project, action))
                commit = self.workspaces.reconcile(project, action)
                with self.store.transaction():
                    if commit:
                        self._record_integration(action, commit)
                    else:
                        self.store.patch("human_actions", action["id"], state="needs_reconciliation")
                        self.store.event(
                            task["id"], "action.needs_reconciliation", {"action_id": action["id"]}
                        )
        return {"interrupted_run_ids": interrupted}

    def metrics(self, task_id: str) -> dict:
        from datetime import datetime

        task = self.store.get("tasks", task_id)
        runs = self.store.list("runs", task_id=task_id)

        def elapsed(a, b):
            return (
                (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() if a and b else None
            )

        deliveries = self.store.list("deliverables", task_id=task_id)
        owner_deliveries = [
            d
            for d in deliveries
            if not d["partial"] and self.store.get("runs", d["run_id"])["purpose"] == "owner"
        ]
        return dict(
            task_id=task_id,
            run_count=len(runs),
            delegation_count=len(self.store.list("delegations", task_id=task_id)),
            ttfd_seconds=elapsed(task["created_at"], owner_deliveries[0]["created_at"])
            if owner_deliveries
            else None,
            ttc_seconds=elapsed(task["created_at"], task.get("completed_at")),
            first_delivery_run_seconds=(elapsed(
                self.store.get("runs", owner_deliveries[0]["run_id"]).get("started_at"),
                self.store.get("runs", owner_deliveries[0]["run_id"]).get("ended_at")) if owner_deliveries else None),
            includes_human_wait=True,
            actual_api_billed_usage=None,
            runs=[
                dict(
                    id=r["id"],
                    state=r["state"],
                    profile_id=r["profile_id"],
                    ttfo_seconds=elapsed(r["started_at"], r["first_output_at"]),
                    elapsed_seconds=elapsed(r["started_at"], r["ended_at"]),
                    bootstrap_tokens_estimated=r.get("bootstrap_tokens_estimated"),
                    usage=r["usage"],
                    speed_mode=r.get("speed_mode", "native"),
                    requested_model=r.get("requested_model"),
                    requested_reasoning_effort=r.get("requested_reasoning_effort"),
                )
                for r in runs
            ],
        )

    def add_knowledge(
        self, project_id: str, content: str, source_task_id: str, evidence_ids: list[str]
    ) -> dict:
        task = self.store.get("tasks", source_task_id)
        if task["project_id"] != project_id:
            raise DomainError("wrong_project", "知识来源不属于这个项目", 422)
        for evidence_id in evidence_ids:
            if self.store.get("evidence", evidence_id)["task_id"] != source_task_id:
                raise DomainError("invalid_evidence", "证据与来源任务不匹配", 422)
        with self.store.transaction():
            return self.store.insert(
                "project_knowledge",
                dict(
                    id=new_id("K"),
                    project_id=project_id,
                    content=content,
                    source_task_id=source_task_id,
                    evidence_ids=evidence_ids,
                    version=task["base_commit"],
                    trust_state="observed",
                    created_at=now(),
                ),
            )

    def retract_knowledge(self, knowledge_id: str) -> dict:
        with self.store.transaction():
            return self.store.patch(
                "project_knowledge", knowledge_id, trust_state="retracted", retracted_at=now()
            )

    def knowledge(self, project_id: str) -> list[dict]:
        project = self.store.get("projects", project_id)
        head = self.workspaces.project_info(project)["base_commit"]
        with self.store.transaction():
            for item in self.store.list("project_knowledge", project_id=project_id):
                if item["version"] != head and item["trust_state"] not in {"stale", "retracted"}:
                    self.store.patch("project_knowledge", item["id"], trust_state="stale")
            return self.store.list("project_knowledge", project_id=project_id)

    def confirm_knowledge(self, knowledge_id: str) -> dict:
        with self.store.transaction():
            item = self.store.get("project_knowledge", knowledge_id)
            project = self.store.get("projects", item["project_id"])
            if self.workspaces.project_info(project)["base_commit"] != item["version"]:
                raise DomainError("stale_knowledge", "源码版本已改变，请先核对当前事实")
            if item["trust_state"] == "retracted":
                raise DomainError("knowledge_retracted", "已撤销知识不能直接升级")
            if item["trust_state"] == "verified":
                return item
            evidence = self.store.insert(
                "evidence",
                dict(
                    id=new_id("E"),
                    task_id=item["source_task_id"],
                    deliverable_id=None,
                    kind="fact_confirmation",
                    source="user_confirmation",
                    state="confirmed",
                    project_commit=item["version"],
                    content=item["content"],
                    created_at=now(),
                ),
            )
            return self.store.patch(
                "project_knowledge",
                knowledge_id,
                trust_state="verified",
                evidence_ids=[*item["evidence_ids"], evidence["id"]],
                verification_source="explicit_user_confirmation",
            )
