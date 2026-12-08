from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import secrets
import signal
import subprocess
from pathlib import Path

from . import continuity
from .adapters import NativeAdapter
from .attachments import public as attachment_metadata
from .attachments import read_for_agent, run_inputs
from .context import compile_context
from .domain import ACTIVE_RUNS, DomainError, classify_failure, now, redact
from .kernel import Kernel


def process_identity(pid: int) -> str | None:
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart=", "-o", "command="], capture_output=True, text=True, timeout=5
    )
    return result.stdout.strip() if result.returncode == 0 else None


class Runner:
    def __init__(self, kernel: Kernel):
        self.kernel = kernel
        self.store = kernel.store
        self.active = {}
        self.tokens = {}
        self.background = {}
        self.stopping = False
        # Short socket path avoids macOS's 104-byte Unix socket limit.
        import hashlib

        digest = hashlib.sha256(str(kernel.data_dir).encode()).hexdigest()[:12]
        self.socket_path = Path(f"/tmp/plypath-{os.getuid()}-{digest}.sock")
        self.server = None
        self.dispatcher = None
        self.lockfile = None

    async def start(self):
        self.lockfile = (self.kernel.data_dir / "service.lock").open("a+")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.lockfile.close()
            raise DomainError("service_already_running", "此数据目录已有服务在运行") from exc
        self.kernel.recover()
        await self._reconcile_processes()
        self.socket_path.unlink(missing_ok=True)
        self.server = await asyncio.start_unix_server(
            self._rpc, path=str(self.socket_path), limit=1024 * 1024
        )
        self.socket_path.chmod(0o600)
        self.dispatcher = asyncio.create_task(self._loop())

    async def stop(self):
        self.stopping = True
        if self.dispatcher:
            self.dispatcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.dispatcher
        await asyncio.gather(
            *(self._stop_handle(run_id, "service_shutdown") for run_id in list(self.active)),
            return_exceptions=True,
        )
        if self.background:
            await asyncio.gather(*list(self.background.values()), return_exceptions=True)
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        self.socket_path.unlink(missing_ok=True)
        if self.lockfile:
            self.lockfile.close()

    async def _reconcile_processes(self):
        for workspace in self.store.list("worktrees"):
            if not workspace.get("needs_process_reconciliation"):
                continue
            run = self.store.get("runs", workspace["writer_run_id"])
            pid = run.get("pid")
            identity = process_identity(pid) if pid else None
            if identity and identity == run.get("pid_identity"):
                try:
                    os.killpg(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                for _ in range(20):
                    if process_identity(pid) is None:
                        break
                    await asyncio.sleep(0.1)
                if process_identity(pid) == identity:
                    # Do not release a writer lease while a process could still write.
                    continue
            if pid is None:
                # A crash in the narrow spawn/record window cannot prove that
                # no writer exists. Fail closed instead of launching a new one.
                continue
            with self.store.transaction():
                self.store.patch(
                    "worktrees", workspace["id"], writer_run_id=None, needs_process_reconciliation=False
                )
                self.store.event(run["task_id"], "workspace.reconciled", {"worktree_id": workspace["id"]})

    async def _loop(self):
        while not self.stopping:
            try:
                await self.tick()
            except Exception as exc:
                # An individual dispatch error is visible; it must not silently
                # kill every task's dispatcher or trigger a paid retry.
                import logging

                logging.getLogger("plypath").error("Dispatch failed: %s", redact(str(exc)))
            await asyncio.sleep(0.2)

    async def tick(self):
        for run in self.store.list("runs"):
            if run["state"] in ACTIVE_RUNS and run.get("cancel_requested") and run["id"] in self.active:
                await self._stop_handle(run["id"], "user_or_instruction_cancelled")
            if run["state"] != "queued" or run["id"] in self.background:
                continue
            task = self.store.get("tasks", run["task_id"])
            if run["epoch"] != task["epoch"] or task["status"] in {"cancelled", "completed"}:
                self.kernel.set_run_state(run["id"], "cancelled", ended_at=now())
                continue
            active = [r for r in self.store.list("runs", task_id=task["id"]) if r["state"] in ACTIVE_RUNS]
            if len(active) >= task["max_parallel"]:
                continue
            if run["purpose"] == "collaborator" and task.get("max_parallel_delegations") is not None:
                if (
                    sum(item["purpose"] == "collaborator" for item in active)
                    >= task["max_parallel_delegations"]
                ):
                    continue
            if run["purpose"] == "owner":
                if any(r["purpose"] == "owner" for r in active):
                    continue
                if task.get("owner_worktree_id"):
                    workspace = self.store.get("worktrees", task["owner_worktree_id"])
                    if workspace.get("writer_run_id"):
                        continue
            if run.get("delegation_id"):
                delegation = self.store.get("delegations", run["delegation_id"])
                dependencies = [
                    self.store.get("delegations", d) for d in delegation["request"].get("depends_on", [])
                ]
                if any(d["state"] in {"failed", "cancelled", "superseded"} for d in dependencies):
                    self.kernel.set_run_state(run["id"], "failed", error="dependency_failed", ended_at=now())
                    with self.store.transaction():
                        self.store.patch(
                            "delegations", delegation["id"], state="failed", error="dependency_failed"
                        )
                        self.store.event(task["id"], "delegation.failed", {"delegation_id": delegation["id"]})
                    continue
                if any(d["state"] not in {"returned", "consumed"} for d in dependencies):
                    continue
            self.kernel.set_run_state(run["id"], "starting")
            job = asyncio.create_task(self._execute(run["id"]))
            self.background[run["id"]] = job
            job.add_done_callback(lambda _, run_id=run["id"]: self.background.pop(run_id, None))
        # Only markers produced by this version are considered, so upgrading
        # never launches historical tasks unexpectedly.
        for task in self.store.list("tasks"):
            if (task.get("continuation") or {}).get("state") == "evaluating":
                self.kernel.advance_continuation(task["id"])

    async def _execute(self, run_id: str):
        handle = None
        adapter = None
        token = None
        stdout_ref = None
        raw = None
        texts = []
        errors = []
        diagnostics = []
        cancelled = False
        try:
            run = self.store.get("runs", run_id)
            profile = self.store.get("agent_profiles", run["profile_id"])
            if not profile["enabled"]:
                raise DomainError("profile_disabled", "选定 Agent 已停用，未自动换用其他 Agent")
            profile = run.get("profile_snapshot") or profile
            connection = profile.get("connection_snapshot") or {}
            if run.get("connection_id"):
                current_connection = self.store.get("account_connections", run["connection_id"])
                if not current_connection.get("enabled", True):
                    raise DomainError("connection_disabled", "此运行绑定的账号连接已停用")
                if current_connection.get("generation", 0) != connection.get("generation", 0):
                    raise DomainError("account_changed", "账号身份已变化，请在下一轮选择连接后继续")
                expected_identity = (connection.get("status") or {}).get("identity")
                if profile["adapter"] in {"codex_cli", "claude_code_cli"}:
                    from .adapters.accounts import account_status
                    from .connections import session_binding, update_connection_status
                    identity = await account_status(profile, limits=False)
                    updated_connection = update_connection_status(self.kernel, run["connection_id"], identity)
                    if expected_identity and identity.get("authenticated") == "unknown":
                        raise DomainError("account_unverified", "暂时无法核对账号身份，请检查原生连接后接续")
                    if expected_identity and identity.get("identity") != expected_identity:
                        raise DomainError("account_changed", "原生账号身份与排队时不同，请重新选择连接后继续")
                    prior = [r for r in self.store.list("runs", task_id=run["task_id"])
                             if r["id"] != run_id and r.get("session_ref") == run.get("session_ref")
                             and r.get("session_binding") == run.get("session_binding")]
                    previous_identity = ((prior[-1].get("account_snapshot") or {}).get("status") or {}).get("identity") if prior else None
                    if run.get("session_ref") and (not identity.get("identity") or previous_identity != identity.get("identity")):
                        with self.store.transaction():
                            run = self.store.patch("runs", run_id, session_ref=None, resume_mode="snapshot_new_session")
                    with self.store.transaction():
                        run = self.store.patch("runs", run_id, account_snapshot={**run["account_snapshot"], "status": identity},
                                               session_binding=session_binding({**profile, "connection_snapshot": updated_connection}))
            adapter = NativeAdapter(profile["adapter"])
            probe = await adapter.probe(profile)
            with self.store.transaction():
                current_profile = self.store.get("agent_profiles", profile["id"])
                if current_profile.get("connection_id") == profile.get("connection_id"):
                    self.store.patch("agent_profiles", profile["id"], capability=probe)
            if probe["availability"] != "available":
                raise DomainError(probe.get("reason", "cli_unavailable"), "原生 CLI 不可用或当前协议未实证")
            if probe.get("authenticated") == "no":
                raise DomainError("native_auth_required", "此账号尚未登录，请在 Runtime 与账号中完成原生登录后继续")
            if probe.get("account_mode") == "api_key":
                raise DomainError("api_billing_not_authorized", "此配置使用 API 计费；当前任务仅允许原生订阅")
            task = self.store.get("tasks", run["task_id"])
            if profile["adapter"] == "claude_code_cli" and run.get("speed_mode") == "fast" and not task.get("allow_account_balance"):
                raise DomainError("native_wallet_not_authorized", "Claude 原生 Fast 使用额外用量余额，请先在任务设置中允许余额计费")
            if probe.get("account_mode") == "native_wallet" and not task.get("allow_account_balance", False):
                raise DomainError(
                    "native_wallet_not_authorized", "此 Agent 使用原生账户余额，请在任务设置中允许余额计费"
                )
            if probe.get("account_mode") not in {"subscription", "native_wallet"}:
                raise DomainError(
                    "billing_mode_unverified", "尚未确认此 CLI 使用订阅账号，已阻止可能产生 API 费用的启动"
                )
            if run["workspace_mode"] == "read_only" and probe.get("read_only") != "native_sandbox":
                raise DomainError("readonly_unsupported", "该运行时没有已实证的只读沙箱边界")
            workspace = self.kernel.claim_workspace(run_id)
            run = self.store.get("runs", run_id)
            from .workspace_state import task_facts
            facts = task_facts(self.kernel, run["task_id"])
            with self.store.transaction():
                run = self.store.patch("runs", run_id, git_observation=facts)
            if run.get("session_ref") and probe.get("resume") != "advertised":
                with self.store.transaction():
                    run = self.store.patch("runs", run_id, session_ref=None, resume_mode="snapshot_new_session")
            prompt, handed_off = compile_context(self.kernel, run)
            latest = self.store.get("tasks", run["task_id"])
            if latest["epoch"] != run["epoch"] or self.store.get("runs", run_id)["cancel_requested"]:
                self.kernel.set_run_state(run_id, "cancelled", ended_at=now(), error="instruction_superseded")
                return
            token = secrets.token_urlsafe(32)
            self.tokens[token] = run_id
            stdout_ref = self.kernel.artifacts.write(run["task_id"], "", ".jsonl")
            raw = self.kernel.artifacts.resolve(stdout_ref).open("a", encoding="utf-8")
            from . import git_hooks, modes
            from .adapters.environment import native_environment
            from .workspace import git
            mode_spec = modes.get_mode((run.get("execution_options") or {}).get("priority"))
            request = dict(
                cwd=workspace["path"],
                repository_paths=[member["path"] for member in workspace.get("repositories", [])],
                workspace_mode=run["workspace_mode"],
                speed_mode=run.get("speed_mode", "native"),
                prompt=prompt,
                attachments=run_inputs(self.kernel, run),
                runtime_config_path=str(self.kernel.data_dir / "runtime-config" / (run_id + ".yml")),
                bridge_env={"PLYPATH_RPC_SOCKET": str(self.socket_path), "PLYPATH_RPC_TOKEN": token},
                sandbox_protected_paths=(
                    [member["path"] for member in workspace.get("repositories", [])] or [workspace["path"]]
                    if run["workspace_mode"] == "read_only"
                    else []
                ),
            )
            if mode_spec.lightweight and profile["adapter"] == "deepseek_harness":
                request["reasoning_effort_override"] = "off"
            if run["workspace_mode"] != "read_only":
                protected = {}
                for member in facts["repositories"]:
                    common = git(member["root_path"], "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
                    protected[str(Path(common).resolve())] = list(filter(None, [
                        member["target_branch"], member["original"].get("branch"),
                    ]))
                guarded_env = git_hooks.install(
                    self.kernel.data_dir / "runtime-config" / (run_id + ".hooks"),
                    request["repository_paths"] or [workspace["path"]],
                    native_environment(profile=profile),
                    protected,
                )
                request["bridge_env"].update({key: value for key, value in guarded_env.items()
                                             if key == "GIT_CONFIG_COUNT" or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))})
            async def permission(native):
                action = self.kernel.request_runtime_permission(run_id, native)
                while not self.stopping:
                    current_run = self.store.get("runs", run_id)
                    current_action = self.store.get("human_actions", action["id"])
                    if current_run["cancel_requested"] or current_run["state"] not in ACTIVE_RUNS:
                        break
                    if current_action["state"] == "resolved":
                        return {"outcome": {"outcome": "selected", "optionId": current_action["option_id"]}}
                    if current_action["state"] != "pending":
                        break
                    await asyncio.sleep(0.2)
                return {"outcome": {"outcome": "cancelled"}}
            request["permission_callback"] = permission
            if run.get("session_ref") and probe.get("resume") == "advertised":
                handle = await adapter.resume(profile, run["session_ref"], request)
            else:
                handle = await adapter.start(profile, request)
            self.active[run_id] = (adapter, handle)
            self.kernel.set_run_state(
                run_id,
                "running",
                pid=handle.process.pid,
                pid_identity=process_identity(handle.process.pid),
                started_at=now(),
                raw_events_ref=stdout_ref,
                bootstrap_tokens_estimated=(len(prompt.encode()) + 3) // 4,
                native_version=probe.get("version"),
                capability_snapshot=probe,
                requested_model=profile.get("model"),
                requested_reasoning_effort=profile.get("reasoning_effort"),
                native_model_hint=probe.get("native_model"),
            )
            with self.store.transaction():
                task = self.store.get("tasks", run["task_id"])
                if task["epoch"] == run["epoch"] and task["status"] not in {"cancelled", "completed"}:
                    self.store.patch("tasks", task["id"], status="running")
                for delegation_id in handed_off:
                    self.store.patch("delegations", delegation_id, handed_off_at=now())
                if run.get("delegation_id"):
                    delegation = self.store.get("delegations", run["delegation_id"])
                    if delegation["state"] == "queued":
                        self.store.patch("delegations", delegation["id"], state="running", started_at=now())
                        self.store.event(
                            task["id"], "delegation.started", {"delegation_id": delegation["id"]}, run_id
                        )

            async def read_errors():
                data = []
                while line := await handle.process.stderr.readline():
                    safe = redact(line.decode(errors="replace"))
                    raw.write(json.dumps({"stream": "stderr", "text": safe}, ensure_ascii=False) + "\n")
                    raw.flush()
                    data.append(safe)
                return "".join(data)

            stderr_task = asyncio.create_task(read_errors())
            async for event in adapter.events(handle):
                # Native content is already structured. Rewriting serialized JSON
                # can remove escape characters in ordinary code/tool output.
                payload = event.payload
                if event.kind == "raw":
                    raw.write(payload["text"] + "\n")
                    raw.flush()
                    continue
                with self.store.transaction():
                    current = self.store.get("runs", run_id)
                    if event.kind == "text_delta":
                        texts.append(payload["text"])
                        if not current.get("first_output_at"):
                            self.store.patch("runs", run_id, first_output_at=now())
                    elif event.kind == "text_final":
                        texts[:] = [payload["text"]]
                        if not current.get("first_output_at"):
                            self.store.patch("runs", run_id, first_output_at=now())
                    elif event.kind == "session_ref":
                        self.store.patch("runs", run_id, session_ref=payload["session_ref"])
                        import hashlib
                        session_id = hashlib.sha256((str(run.get("session_binding")) + payload["session_ref"]).encode()).hexdigest()
                        session_record = dict(id=session_id, connection_id=run.get("connection_id"),
                            runtime_id=profile["adapter"], native_ref=payload["session_ref"], task_id=run["task_id"],
                            binding=run.get("session_binding"), updated_at=now())
                        if self.store.list("native_sessions", id=session_id):
                            self.store.patch("native_sessions", session_id, **session_record)
                        else:
                            self.store.insert("native_sessions", session_record)
                    elif event.kind == "configuration_reported":
                        self.store.patch("runs", run_id, effective_configuration={
                            **(current.get("effective_configuration") or {}), **{k:v for k,v in payload.items() if v is not None}})
                    elif event.kind == "usage_reported":
                        self.store.patch("runs", run_id, usage=payload)
                    elif event.kind == "run_failed":
                        errors.append(str(payload.get("message")))
                    elif event.kind == "diagnostic":
                        diagnostics.append(str(payload.get("text", "")))
                    self.store.event(run["task_id"], "agent." + event.kind, payload, run_id)
            actual_exit_code = await handle.process.wait()
            exit_code = getattr(handle, "exit_code_override", actual_exit_code)
            stderr = await stderr_task
            current = self.store.get("runs", run_id)
            cancelled = current["cancel_requested"] or self.stopping
            if cancelled:
                state, error = (
                    "interrupted" if self.stopping else "cancelled",
                    "service_shutdown" if self.stopping else "cancelled",
                )
            elif exit_code != 0 or errors:
                combined_err = "\n".join(errors + diagnostics) + stderr
                error = classify_failure(combined_err)
                state = "quota_blocked" if error in {"quota_exhausted", "rate_limited"} else "failed"
                self.kernel.health.record_failure(profile["id"], combined_err or error)
            else:
                state, error = "succeeded", None
                self.kernel.health.clear(profile["id"])
            self.kernel.set_run_state(run_id, state, exit_code=exit_code, error=error, ended_at=now())
            if texts or workspace["workspace_mode"] != "read_only":
                delivery = self.kernel.publish(
                    run_id, "\n\n".join(texts) or "运行未提供可用结论；仅保存工作区成果。"
                )
                with self.store.transaction():
                    self.store.patch("runs", run_id, result_ref=delivery["summary_ref"])
            else:
                delivery = None
            self._finish_delegation(run_id, delivery)
            self._finish_task_if_needed(run_id)
        except Exception as exc:
            error = exc.code if isinstance(exc, DomainError) else "runtime_error"
            current = self.store.get("runs", run_id)
            if handle and handle.process.returncode is None:
                await adapter.cancel(handle, error)
            if current["state"] in ACTIVE_RUNS:
                self.kernel.set_run_state(
                    run_id, "failed", error=error, message=redact(str(exc)), ended_at=now()
                )
            else:
                with self.store.transaction():
                    self.store.event(
                        current["task_id"],
                        "delivery.blocked",
                        {"reason": error, "message": redact(str(exc))},
                        run_id,
                    )
            self._finish_delegation(run_id, None, error)
            self._finish_task_if_needed(run_id)
        finally:
            if raw:
                raw.close()
            self.active.pop(run_id, None)
            if token:
                self.tokens.pop(token, None)
            for suffix in (".yml", ".mcp.json"):
                (self.kernel.data_dir / "runtime-config" / (run_id + suffix)).unlink(missing_ok=True)
            import shutil
            shutil.rmtree(self.kernel.data_dir / "runtime-config" / (run_id + ".hooks"), ignore_errors=True)
            with self.store.transaction():
                for action in self.store.list("human_actions", task_id=self.store.get("runs", run_id)["task_id"]):
                    if action.get("kind") == "runtime_permission" and action.get("run_id") == run_id and action["state"] == "pending":
                        self.store.patch("human_actions", action["id"], state="superseded")
                current = self.store.get("runs", run_id)
                task = self.store.get("tasks", current["task_id"])
                if task["status"] == "waiting_human" and not any(a["state"] == "pending" for a in
                        self.store.list("human_actions", task_id=task["id"])):
                    self.store.patch("tasks", task["id"], status="interrupted")
            self.kernel.release_workspace(run_id)
            self._maybe_handoff(run_id)
            if not self.stopping:
                self.kernel.advance_continuation(self.store.get("runs", run_id)["task_id"])

    def _finish_delegation(self, run_id: str, delivery: dict | None, error: str | None = None):
        run = self.store.get("runs", run_id)
        if not run.get("delegation_id"):
            return
        with self.store.transaction():
            delegation = self.store.get("delegations", run["delegation_id"])
            state = (
                "returned"
                if run["state"] == "succeeded" and delivery
                else "cancelled"
                if run["state"] == "cancelled"
                else "failed"
            )
            if delegation["state"] in {"superseded", "cancelled"}:
                state = delegation["state"]
            self.store.patch(
                "delegations",
                delegation["id"],
                state=state,
                returned_at=now(),
                deliverable_id=delivery["id"] if delivery else None,
                error=error or run.get("error"),
            )
            self.store.event(
                run["task_id"],
                "delegation." + state,
                {"delegation_id": delegation["id"], "deliverable_id": delivery["id"] if delivery else None},
                run_id,
            )

    def _finish_task_if_needed(self, run_id: str):
        run = self.store.get("runs", run_id)
        if run["purpose"] != "owner":
            return
        with self.store.transaction():
            task = self.store.get("tasks", run["task_id"])
            if run["epoch"] == task["epoch"] and task["status"] in {"open", "running"}:
                self.store.patch("tasks", task["id"], status="interrupted", continuation=None)
                self.store.event(
                    task["id"], "task.interrupted", {"reason": run.get("error") or "no_deliverable"}, run_id
                )

    def _maybe_handoff(self, run_id: str):
        if self.stopping:
            return
        run = self.store.get("runs", run_id)
        with self.store.transaction():
            task = self.store.get("tasks", run["task_id"])
            if task["status"] in {"cancelled", "completed", "waiting_human", "interrupted"}:
                return
            pending = [
                d
                for d in self.store.list("delegations", task_id=task["id"])
                if d["state"] == "returned" and d["epoch"] == task["epoch"] and not d.get("handed_off_at")
            ]
            owners = [r for r in self.store.list("runs", task_id=task["id"]) if r["purpose"] == "owner"]
            if not pending or any(r["state"] in {"queued", *ACTIVE_RUNS} for r in owners):
                return
            previous = next((r for r in reversed(owners) if r["profile_id"] == task["current_owner"]), None)
            try:
                self.kernel._queue_run(
                    task,
                    task["current_owner"],
                    objective="处理协作者返回的结果并继续任务。",
                    purpose="owner",
                    session_ref=previous.get("session_ref") if previous else None,
                )
            except DomainError as exc:
                self.store.event(task["id"], "handoff.blocked", {"reason": exc.code})

    async def _stop_handle(self, run_id: str, reason: str):
        entry = self.active.get(run_id)
        if entry:
            await entry[0].cancel(entry[1], reason)

    async def _rpc(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 10))
            run_id = self.tokens.get(request.get("token"))
            if not run_id:
                raise DomainError("invalid_run_token", "此协作通道没有有效运行授权", 403)
            run = self.store.get("runs", run_id)
            task = self.store.get("tasks", run["task_id"])
            if run["state"] != "running" or run["epoch"] != task["epoch"] or run["cancel_requested"]:
                raise DomainError("stale_run", "运行已停止或指令已变化")
            method, args = request["method"], request.get("arguments", {})
            if method == "delegate":
                if set(args) - {
                    "request_id",
                    "objective",
                    "target_profile",
                    "instruction_epoch",
                    "workspace_mode",
                    "purpose",
                    "context_refs",
                    "depends_on",
                }:
                    raise DomainError("invalid_request", "委托包含未支持的字段", 422)
                if not args.get("request_id") or not args.get("objective"):
                    raise DomainError("invalid_request", "委托缺少请求编号或子目标", 422)
                result = self.kernel.delegate(run_id, args)
            elif method == "checkpoint":
                result = continuity.checkpoint(self.kernel, task["id"], args, run_id)
            elif method == "attachments":
                result = {"attachments": [attachment_metadata(self.kernel, a) for a in self.store.list("attachments", task_id=task["id"])]}
            elif method == "read_attachment":
                result = read_for_agent(self.kernel, run, args)
            elif method == "status":
                result = {
                    "goal_state": continuity.memory(self.kernel, task["id"]),
                    "delegations": self.store.list("delegations", task_id=task["id"]),
                    "run_count": len(self.store.list("runs", task_id=task["id"])),
                    "max_runs": task["max_runs"],
                    "max_parallel": task["max_parallel"],
                    "max_parallel_delegations": task.get("max_parallel_delegations"),
                    "preferred_collaborator": task.get("preferred_collaborator"),
                    "remaining_runs": max(
                        0, task["max_runs"] - len(self.store.list("runs", task_id=task["id"]))
                    ),
                }
            elif method == "result":
                result = self.kernel.result(
                    run_id, args["delegation_id"], args.get("disposition"), args.get("reason")
                )
            elif method == "cancel":
                result = self.kernel.cancel_delegation(run_id, args["delegation_id"])
            else:
                raise DomainError("unsupported_tool", "这个通道只允许委托、查询、保存目标记录、取结果和取消", 403)
        except DomainError as exc:
            result = {"error": exc.code, "message": exc.message}
        except Exception:
            result = {"error": "invalid_request", "message": "协作请求无法解析"}
        writer.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
