from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import (
    INTERFACE_PROTOCOL,
    __version__,
    attachments,
    continuity,
    diffs,
    modes,
    remote_push,
    workspace_state,
)
from .adapters import NativeAdapter
from .adapters.accounts import account_status
from .adapters.catalog import model_catalog
from .adapters.registry import definition, inventory
from .connections import bind_profile, create_connection, update_connection_status
from .domain import ACTIVE_RUNS, DomainError
from .execution_options import ExecutionOptions
from .kernel import Kernel
from .native_login import NativeLoginManager
from .runtime import Runner


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class ProjectInput(Input):
    path: str
    name: str | None = None
    repository_paths: list[str] | None = Field(default=None, min_length=1, max_length=200)


class ProfileInput(Input):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    adapter: str = Field(min_length=1, max_length=63)
    executable: str = Field(min_length=1, max_length=500)
    model: str | None = None
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=100)
    config_ref: str | None = None
    enabled: bool = True
    connection_id: str | None = Field(default=None, max_length=63)
    display_name: str | None = Field(default=None, max_length=100)
    runtime_args: list[str] | None = Field(default=None, max_length=20)


class ConnectionInput(Input):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    name: str = Field(min_length=1, max_length=100)
    runtime_id: str
    mode: Literal["native", "isolated", "external"] = "isolated"
    config_dir: str | None = None
    billing_mode: Literal["unknown", "subscription", "native_wallet"] = "unknown"


class ConnectionUpdate(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    enabled: bool | None = None
    billing_mode: Literal["unknown", "subscription", "native_wallet"] | None = None


class ModelCatalogInput(Input):
    model: str | None = Field(default=None, min_length=1, max_length=200)


class TaskPolicyInput(Input):
    require_integration: bool | None = None
    max_runs: int = Field(ge=1, le=100)
    allow_account_balance: bool
    expected_policy_revision: int = Field(default=0, ge=0)


class PermissionInput(Input):
    option_id: str = Field(min_length=1, max_length=200)


class TaskInput(Input):
    project_id: str
    goal: str = Field(min_length=1, max_length=30000)
    owner_profile_id: str = "auto"
    workspace_mode: Literal["read_only", "isolated_write"] = "isolated_write"
    collaboration_preference: Literal["never", "on_demand"] = "on_demand"
    review_preference: Literal["never", "on_request"] = "on_request"
    max_runs: int = Field(default=5, ge=1, le=100)
    max_parallel: int | None = Field(default=None, ge=1, le=8)
    preferred_collaborator: str | None = None
    max_parallel_delegations: int | None = Field(default=None, ge=1, le=7)
    owner_speed: Literal["native", "standard", "fast"] = "native"
    require_integration: bool = False
    allow_account_balance: bool = False
    request_id: str = Field(min_length=1, max_length=200)
    execution_options: ExecutionOptions | None = None
    attachment_ids: list[str] | None = Field(default=None, max_length=20)


class MessageInput(Input):
    text: str = Field(min_length=1, max_length=30000)
    request_id: str = Field(min_length=1, max_length=200)
    execution_options: ExecutionOptions | None = None
    attachment_ids: list[str] | None = Field(default=None, max_length=20)


class ImportAttachmentsInput(Input):
    paths: list[str] = Field(min_length=1, max_length=20)
    draft_key: str = Field(min_length=1, max_length=100)


class PresetInput(Input):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    name: str = Field(min_length=1, max_length=100)
    execution_options: ExecutionOptions
    expected_revision: int = Field(default=0, ge=0)


class NewTaskPreferences(Input):
    project_id: str | None = Field(default=None, max_length=63)
    execution_options: ExecutionOptions = Field(default_factory=ExecutionOptions)
    workspace_mode: Literal["read_only", "isolated_write"] = "isolated_write"
    max_runs: int = Field(default=3, ge=1, le=100)
    allow_account_balance: bool = False
    require_integration: bool = False


class WorkspacePreferencesInput(Input):
    last_task_id: str | None = Field(default=None, max_length=63)
    density: Literal["regular", "compact"] | None = None
    default_owner_profile_id: str | None = Field(default=None, max_length=63)
    new_task: NewTaskPreferences | None = None


class ResumeInput(Input):
    profile_id: str | None = None
    request_id: str = Field(min_length=1, max_length=200)
    max_runs: int | None = Field(default=None, ge=1, le=100)
    fresh_session: bool = False
    allow_account_balance: bool | None = None
    preferred_collaborator: str | None = None
    max_parallel_delegations: int | None = Field(default=None, ge=1, le=7)
    owner_speed: Literal["native", "standard", "fast"] | None = None
    execution_options: ExecutionOptions | None = None


class RespondInput(Input):
    approve: bool
    expected_commit: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    expected_preparation: str | None = Field(default=None, max_length=63)


class ConflictResolutionInput(Input):
    repository: str = Field(default="", max_length=200)
    file_id: int = Field(ge=0)
    preparation_id: str = Field(min_length=1, max_length=63)
    content: str | None = Field(default=None, max_length=1024 * 1024)
    choice: Literal["target", "delivery"] | None = None


class RetryIntegrationInput(Input):
    expected_commit: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    expected_preparation: str | None = Field(default=None, max_length=63)


class PrepareIntegrationInput(RetryIntegrationInput):
    targets: dict[str, str] | None = Field(default=None, max_length=200)


class CheckInput(Input):
    command: list[str] = Field(min_length=1, max_length=100)
    kind: Literal["tests", "build"] = "tests"
    compare_baseline: bool = False


class IntegrationCheckInput(CheckInput):
    timeout: int = Field(default=120, ge=1, le=600)


class PathInput(Input):
    path: str


class CleanupInput(Input):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class PushInput(Input):
    repository: str = Field(min_length=1, max_length=200)
    remote: str = Field(min_length=1, max_length=200)


class KnowledgeInput(Input):
    content: str = Field(min_length=1, max_length=10000)
    source_task_id: str
    evidence_ids: list[str] = []


def create_app(data_dir: Path | None = None, *, run_agents: bool = True) -> FastAPI:
    kernel = Kernel(data_dir or Path.home() / ".plypath-vnext")
    runner = Runner(kernel)
    logins = NativeLoginManager(kernel)

    @asynccontextmanager
    async def lifespan(app):
        if run_agents:
            await runner.start()
        try:
            yield
        finally:
            await logins.close()
            if run_agents:
                await runner.stop()
            kernel.store.close()

    app = FastAPI(title="Plypath", version=__version__, lifespan=lifespan)
    app.state.kernel, app.state.runner = kernel, runner

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        host = request.url.hostname
        if host not in {"127.0.0.1", "localhost", "testserver", "::1"}:
            return JSONResponse({"error": "invalid_host"}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"error": "cross_origin_denied"}, status_code=403)
            if request.headers.get("x-plypath-request") != "1":
                return JSONResponse({"error": "request_header_required"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/static/workbench/assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/api/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        nonce = getattr(request.state, "style_nonce", None)
        style_source = "'self'" + (f" 'nonce-{nonce}'" if nonce else "")
        frame_ancestors = "'self'" if response.headers.get("content-type", "").startswith("application/pdf") else "'none'"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self'; style-src {style_source}; img-src 'self' data:; "
            f"connect-src 'self'; media-src 'self' blob:; frame-ancestors {frame_ancestors}; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(DomainError)
    async def domain_error(_, exc: DomainError):
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(FileNotFoundError)
    async def missing_file(_, exc):
        return JSONResponse({"error": "path_not_found", "message": "本地路径不存在"}, status_code=404)

    @app.get("/api/health")
    def health():
        return {
            "service": "plypath",
            "version": __version__,
            "status": "ok",
            "native_runs_enabled": run_agents,
            "data_dir": str(kernel.data_dir),
            "desktop_protocol": 1,
            "interface_protocol": INTERFACE_PROTOCOL,
            "capabilities": ["multi_repository_projects", "integration_progress", "turn_execution_options",
                             "saved_presets", "native_model_catalog", "runtime_discovery", "acp_v1",
                             "account_connections", "native_login", "collaboration_assignments", "runtime_permissions",
                             "collaborator_models", "systemic_goal_review", "workbench_snapshot",
                             "pluggable_modes", "passive_health_cooldown", "headless_mcp_hub"],
            "cooldowns": kernel.health.active_cooldowns(),
        }

    @app.get("/api/modes")
    def get_modes():
        return modes.list_modes(kernel.data_dir)

    @app.post("/api/health/reset")
    def reset_health():
        kernel.health.reset()
        return {"status": "ok", "cooldowns": {}}

    @app.get("/api/projects")
    def projects():
        return kernel.store.list("projects")

    @app.get("/api/desktop/status")
    def desktop_status():
        runs = kernel.store.list("runs")
        return {"active_runs": sum(run["state"] in {"queued", *ACTIVE_RUNS} for run in runs)}

    @app.post("/api/projects", status_code=201)
    def add_project(body: ProjectInput):
        return kernel.register_project(**body.model_dump())

    @app.post("/api/projects/discover")
    def discover_projects(body: PathInput):
        return kernel.discover_projects(body.path)

    @app.get("/api/agents")
    def agents():
        connections = {x["id"]: x for x in kernel.store.list("account_connections")}
        return [{**p, "connection_name": (connections.get(p.get("connection_id")) or {}).get("name"),
                 "connection_generation": (connections.get(p.get("connection_id")) or {}).get("generation", 0),
                 "connection_enabled": (connections.get(p.get("connection_id")) or {}).get("enabled", True)}
                for p in kernel.store.list("agent_profiles")]

    @app.get("/api/runtimes")
    def runtimes():
        return inventory()

    @app.post("/api/runtimes/discover")
    async def discover_runtimes():
        results = []
        for item in inventory():
            profiles = [p for p in kernel.store.list("agent_profiles") if p["adapter"] == item["id"]]
            if item["installed"] and profiles:
                profile = profiles[0]
                if profile["executable"] in definition(item["id"]).executables:
                    with kernel.store.transaction():
                        profile = kernel.store.patch("agent_profiles", profile["id"], executable=item["executable"])
                try:
                    bound = bind_profile(kernel.store, profile)
                except DomainError as exc:
                    item["capability"] = {"availability": "unavailable", "reason": exc.code}
                    results.append(item)
                    continue
                report = await NativeAdapter(item["id"]).probe(bound)
                updates = {"capability": report}
                if report.get("availability") == "available" and not profile.get("enabled") and profile.get("capability") is None:
                    updates["enabled"] = True
                with kernel.store.transaction():
                    kernel.store.patch("agent_profiles", profile["id"], **updates)
                item["capability"] = report
            results.append(item)
        return results

    @app.get("/api/connections")
    def connections():
        return [{**connection, **({"native_login": {"state": "awaiting_native_login"}}
                                  if connection["id"] in logins.pending else {})}
                for connection in kernel.store.list("account_connections")]

    @app.post("/api/connections", status_code=201)
    def add_connection(body: ConnectionInput):
        if kernel.store.list("agent_profiles", id=body.id):
            raise DomainError("connection_id_taken", "此标识已被 Agent 配置使用，请选择新标识")
        if body.mode == "external" and not body.config_dir:
            raise DomainError("invalid_config_dir", "请选择已有原生配置目录", 422)
        connection = create_connection(kernel, body.model_dump())
        runtime = definition(body.runtime_id)
        executable = next((x["executable"] for x in inventory() if x["id"] == body.runtime_id), None)
        if runtime.executables:
            kernel.save_profile(dict(id=body.id, adapter=body.runtime_id, executable=executable or runtime.executables[0],
                model=None, reasoning_effort=None, config_ref=None, connection_id=body.id,
                display_name=runtime.name + " · " + body.name, enabled=True))
        return connection

    @app.patch("/api/connections/{connection_id}")
    def edit_connection(connection_id: str, body: ConnectionUpdate):
        values = body.model_dump(exclude_none=True)
        if not values:
            raise DomainError("empty_update", "请选择要修改的连接设置", 422)
        with kernel.store.transaction():
            return kernel.store.patch("account_connections", connection_id, **values)

    def connection_profile(connection_id):
        connection = kernel.store.get("account_connections", connection_id)
        profiles = [p for p in kernel.store.list("agent_profiles") if p.get("connection_id") == connection_id]
        if not profiles:
            raise DomainError("connection_profile_missing", "请先为此连接保存一个 Agent 配置", 422)
        return bind_profile(kernel.store, {**profiles[0], "connection_id": connection["id"]})

    @app.post("/api/connections/{connection_id}/refresh")
    async def refresh_connection(connection_id: str):
        profile = connection_profile(connection_id)
        status = await account_status(profile)
        return update_connection_status(kernel, connection_id, status)

    @app.post("/api/connections/{connection_id}/login")
    async def login_connection(connection_id: str):
        if any(r.get("connection_id") == connection_id and r["state"] in ACTIVE_RUNS for r in kernel.store.list("runs")):
            raise DomainError("connection_busy", "此账号正在运行任务，请在本轮结束后认证，或新增独立连接")
        return await logins.begin(connection_profile(connection_id))

    @app.post("/api/connections/{connection_id}/login/cancel")
    async def cancel_login(connection_id: str):
        await logins.cancel(connection_id)
        return {"state": "cancelled"}

    @app.post("/api/actions/{action_id}/permission")
    def permission_action(action_id: str, body: PermissionInput):
        return kernel.respond_runtime_permission(action_id, body.option_id)

    @app.get("/api/presets")
    def presets():
        return kernel.store.list("user_presets")

    @app.get("/api/workspace/preferences")
    def workspace_preferences():
        records = kernel.store.list("workspace_preferences", id="workspace")
        return records[0] if records else {"id": "workspace", "last_task_id": None, "density": "regular"}

    @app.put("/api/workspace/preferences")
    def save_workspace_preferences(body: WorkspacePreferencesInput):
        updates = body.model_dump(exclude_unset=True)
        if updates.get("last_task_id"):
            kernel.store.get("tasks", updates["last_task_id"])
        if "density" in updates and updates["density"] is None:
            raise DomainError("invalid_density", "请选择常规或紧凑阅读", 422)
        with kernel.store.transaction():
            current = workspace_preferences()
            value = {**current, **updates}
            return (kernel.store.patch("workspace_preferences", "workspace", **value)
                    if kernel.store.list("workspace_preferences", id="workspace")
                    else kernel.store.insert("workspace_preferences", value))

    @app.put("/api/presets/{preset_id}")
    def save_preset(preset_id: str, body: PresetInput):
        if preset_id != body.id or not body.name.strip():
            raise DomainError("invalid_preset", "预设标识或名称无效", 422)
        with kernel.store.transaction():
            existing = kernel.store.list("user_presets", id=preset_id)
            revision = existing[0]["revision"] if existing else 0
            if body.expected_revision != revision:
                raise DomainError("preset_conflict", "此预设已更新，请刷新后再保存")
            value = dict(id=preset_id, name=body.name.strip(), revision=revision + 1,
                         execution_options=body.execution_options.model_dump(exclude_unset=True))
            return (kernel.store.patch("user_presets", preset_id, **value)
                    if existing else kernel.store.insert("user_presets", value))

    @app.post("/api/agents/{profile_id}/models")
    async def discover_models(profile_id: str, body: ModelCatalogInput | None = None):
        # Metadata only. No thread/start, turn/start or inference request.
        profile = bind_profile(kernel.store, kernel.store.get("agent_profiles", profile_id))
        if body and body.model:
            profile = {**profile, "model": body.model}
        catalog = await model_catalog(profile)
        with kernel.store.transaction():
            kernel.store.patch("agent_profiles", profile_id, model_catalog=catalog)
        return catalog

    @app.put("/api/agents/{profile_id}")
    def update_agent(profile_id: str, body: ProfileInput):
        if profile_id != body.id:
            raise DomainError("profile_id_mismatch", "配置标识不一致", 422)
        return kernel.save_profile(body.model_dump())

    @app.post("/api/agents/{profile_id}/probe")
    async def probe(profile_id: str):
        profile = bind_profile(kernel.store, kernel.store.get("agent_profiles", profile_id))
        report = await NativeAdapter(profile["adapter"]).probe(profile)
        with kernel.store.transaction():
            kernel.store.patch("agent_profiles", profile_id, capability=report)
        return report

    @app.get("/api/tasks")
    def tasks():
        return [kernel.task(task["id"]) for task in reversed(kernel.store.list("tasks"))]

    @app.post("/api/tasks", status_code=201)
    def add_task(body: TaskInput):
        values = body.model_dump(exclude={"execution_options"})
        values["execution_options"] = (body.execution_options.model_dump(exclude_unset=True)
                                       if body.execution_options is not None else None)
        return kernel.create_task(**values)

    @app.get("/api/tasks/{task_id}")
    def task(task_id: str):
        return kernel.task(task_id)

    @app.patch("/api/tasks/{task_id}/policy")
    def update_task_policy(task_id: str, body: TaskPolicyInput):
        return kernel.update_task_policy(task_id, **body.model_dump())

    @app.get("/api/tasks/{task_id}/goal-state")
    def goal_state(task_id: str):
        return continuity.memory(kernel, task_id)

    @app.patch("/api/tasks/{task_id}/goal-state")
    def goal_checkpoint(task_id: str, body: continuity.CheckpointInput):
        return continuity.checkpoint(kernel, task_id, body.model_dump(exclude_unset=True))

    @app.get("/api/tasks/{task_id}/snapshot")
    def snapshot(task_id: str):
        return kernel.snapshot(task_id)

    @app.post("/api/tasks/{task_id}/messages")
    def message(task_id: str, body: MessageInput):
        return kernel.new_message(task_id, body.text, body.request_id,
            attachment_ids=body.attachment_ids,
            execution_options=(body.execution_options.model_dump(exclude_unset=True)
                               if body.execution_options is not None else None))

    @app.post("/api/tasks/{task_id}/resume")
    def resume(task_id: str, body: ResumeInput):
        values = body.model_dump(exclude={"execution_options"})
        options = body.execution_options.model_dump(exclude_unset=True) if body.execution_options is not None else None
        return kernel.resume(task_id, **values, execution_options=options)

    @app.get("/api/tasks/{task_id}/git-facts")
    def git_facts(task_id: str):
        return workspace_state.task_facts(kernel, task_id)

    @app.get("/api/tasks/{task_id}/workspaces")
    def workspace_inventory(task_id: str, repository: str | None = None):
        return workspace_state.inventory(kernel, task_id, repository)

    @app.post("/api/tasks/{task_id}/workspaces/{workspace_id}/cleanup-preview")
    def workspace_cleanup_preview(task_id: str, workspace_id: str):
        with kernel.action_lock, kernel.store.lock:
            return workspace_state.cleanup_preview(kernel, task_id, workspace_id)

    @app.post("/api/tasks/{task_id}/workspaces/{workspace_id}/cleanup")
    def workspace_cleanup(task_id: str, workspace_id: str, body: CleanupInput):
        return workspace_state.cleanup(kernel, task_id, workspace_id, body.fingerprint)

    @app.get("/api/tasks/{task_id}/workbench")
    def workbench(task_id: str, request: Request):
        with kernel.store.lock:
            task = kernel.task(task_id)
            tag = f'"workbench-{INTERFACE_PROTOCOL}-{task_id}-{task["revision"]}"'
            headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
            if request.headers.get("if-none-match") == tag:
                return Response(status_code=304, headers=headers)
            return JSONResponse({
                "task": task,
                "goal_state": continuity.memory(kernel, task_id),
                "metrics": kernel.metrics(task_id),
                "attachments": [attachments.public(kernel, row) for row in kernel.store.list("attachments", task_id=task_id)],
                **{table: [kernel.integration_action_view(row) for row in kernel.store.list(table, task_id=task_id)] if table == "human_actions" else kernel.store.list(table, task_id=task_id) for table in
                   ("messages", "runs", "delegations", "deliverables", "human_actions", "evidence")},
            }, headers=headers)

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel(task_id: str):
        return kernel.cancel_task(task_id)

    @app.post("/api/tasks/{task_id}/complete")
    def complete(task_id: str):
        return kernel.complete(task_id)

    @app.get("/api/tasks/{task_id}/events")
    async def events(task_id: str, request: Request, after: int = 0, stream: bool = False):
        kernel.store.get("tasks", task_id)
        if after < 0:
            raise DomainError("invalid_cursor", "事件游标不能为负数", 422)
        if not stream:
            return kernel.store.events(task_id, after)
        last_event_id = request.headers.get("last-event-id", "0")
        try:
            last_event_cursor = int(last_event_id)
        except ValueError:
            raise DomainError("invalid_cursor", "Last-Event-ID 必须为非负整数", 422) from None
        if last_event_cursor < 0:
            raise DomainError("invalid_cursor", "Last-Event-ID 必须为非负整数", 422)
        cursor = max(after, last_event_cursor)

        async def generate():
            nonlocal cursor
            while not await request.is_disconnected():
                batch = kernel.store.events(task_id, cursor)
                for event in batch:
                    cursor = event["seq"]
                    yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if not batch:
                    yield ": keepalive\n\n"
                    await asyncio.sleep(1)

        return StreamingResponse(
            generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    for table in (
        "runs",
        "delegations",
        "deliverables",
        "human_actions",
        "messages",
        "evidence",
        "attachments",
    ):

        def resource_endpoint(table_name):
            def endpoint(task_id: str):
                kernel.store.get("tasks", task_id)
                rows = kernel.store.list(table_name, task_id=task_id)
                return [kernel.integration_action_view(row) for row in rows] if table_name == "human_actions" else rows

            return endpoint

        app.add_api_route(f"/api/tasks/{{task_id}}/{table}", resource_endpoint(table), methods=["GET"])

    @app.post("/api/tasks/{task_id}/attachments")
    def attach(task_id: str, body: PathInput):
        return kernel.attach(task_id, body.path)

    @app.get("/api/attachments/draft")
    def draft_attachments(draft_key: str = "new"):
        return [attachments.public(kernel, row) for row in attachments.draft(kernel, draft_key)]

    @app.post("/api/attachments/upload")
    async def upload_attachment(request: Request, filename: str, draft_key: str = "new"):
        if not draft_key or len(draft_key) > 100:
            raise DomainError("invalid_draft", "附件草稿标识无效", 422)
        identity, path = attachments.allocate(kernel, filename)
        try:
            size = 0
            with path.open("xb") as destination:
                path.chmod(0o600)
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > attachments.MAX_BYTES:
                        raise DomainError("attachment_too_large", "单个附件不能超过 200 MB", 413)
                    destination.write(chunk)
            value = await run_in_threadpool(attachments.register, kernel, identity, path, draft_key)
            return attachments.public(kernel, value)
        except BaseException:
            path.unlink(missing_ok=True)
            if path.parent.exists():
                path.parent.rmdir()
            raise

    @app.post("/api/attachments/import")
    def import_attachments(body: ImportAttachmentsInput):
        values, failures = [], []
        for path in body.paths:
            try:
                values.append(attachments.public(kernel, attachments.import_file(kernel, path, body.draft_key)))
            except (DomainError, OSError) as exc:
                failures.append({"filename": Path(path).name, "message": exc.message if isinstance(exc, DomainError) else "无法读取此文件，请重新选择"})
        return {"attachments": values, "errors": failures}

    @app.post("/api/attachments/{attachment_id}/discard")
    def discard_attachment(attachment_id: str):
        with kernel.store.transaction():
            value = kernel.store.get("attachments", attachment_id)
            if value.get("task_id"):
                raise DomainError("attachment_in_history", "已发送附件保留在任务记录中", 409)
            kernel.store.patch("attachments", attachment_id, discarded=True, draft_key=None)
        return {"state": "discarded"}

    @app.get("/api/attachments/{attachment_id}/content")
    def attachment_content(attachment_id: str, download: bool = False):
        value = kernel.store.get("attachments", attachment_id)
        if value.get("discarded"):
            raise DomainError("attachment_discarded", "附件已移除", 404)
        public = attachments.public(kernel, value)
        media = public["mime_type"]
        inline = not download and (media in attachments.IMAGE_MIMES or media.startswith(("video/", "audio/")) or media == "application/pdf")
        return FileResponse(kernel.artifacts.resolve(value["path_ref"]), media_type=media if inline else "application/octet-stream",
                            filename=value["filename"], content_disposition_type="inline" if inline else "attachment",
                            headers={"Cache-Control": "private, max-age=86400, immutable"})

    @app.get("/api/attachments/{attachment_id}/text")
    def attachment_text(attachment_id: str):
        value = kernel.store.get("attachments", attachment_id)
        path = kernel.artifacts.resolve(value["path_ref"])
        if path.stat().st_size > 1024 * 1024:
            raise DomainError("preview_too_large", "文件超过 1 MB，请下载或在本机查看", 422)
        try:
            data = path.read_bytes()
            if b"\0" in data:
                raise UnicodeError
            return {"text": data.decode("utf-8")}
        except UnicodeError as exc:
            raise DomainError("binary_attachment", "此文件可下载或在本机查看", 422) from exc

    @app.get("/api/attachments/{attachment_id}/preview")
    def attachment_preview(attachment_id: str):
        from .media import preview
        value = kernel.store.get("attachments", attachment_id)
        kind = attachments.public(kernel, value)["mime_type"]
        if not kind.startswith(("image/", "video/")) and kind != "application/pdf":
            raise DomainError("preview_unavailable", "此文件不适用画面预览", 422)
        image, _ = preview(kernel, value, "video" if kind.startswith("video/") else "pdf" if kind == "application/pdf" else "image")
        return FileResponse(image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400, immutable"})

    @app.get("/api/artifacts/{ref:path}")
    def artifact(ref: str):
        return FileResponse(kernel.artifacts.resolve(ref), media_type="text/plain; charset=utf-8")

    def delivery_diff(deliverable_id: str, request: Request, file_id: int | None = None,
                      scope: Literal["delivery", "round", "cumulative"] = "delivery"):
        delivery = kernel.store.get("deliverables", deliverable_id)
        project = kernel.store.get("projects", kernel.store.get("tasks", delivery["task_id"])["project_id"])
        delivery = diffs.comparison(kernel, delivery, scope)
        tag = diffs.etag(delivery, f"v2:{scope}:{file_id}")
        headers = {"ETag": tag, "Cache-Control": "private, max-age=86400, immutable"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        payload = diffs.manifest(delivery, project) if file_id is None else diffs.content(delivery, project, file_id)
        return JSONResponse(payload, headers=headers)

    app.add_api_route("/api/deliverables/{deliverable_id}/diff", delivery_diff, methods=["GET"])

    @app.get("/api/deliverables/{deliverable_id}/documents/{file_id}")
    def delivery_document(deliverable_id: str, file_id: int, scope: Literal["round", "cumulative"] = "cumulative"):
        delivery = kernel.store.get("deliverables", deliverable_id)
        project = kernel.store.get("projects", kernel.store.get("tasks", delivery["task_id"])["project_id"])
        name, data = diffs.export_document(diffs.comparison(kernel, delivery, scope), project, file_id)
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="", errors="replace"),
            "Cache-Control": "private, no-store",
        })

    @app.post("/api/deliverables/{deliverable_id}/integration-action")
    def integration_action(deliverable_id: str):
        return kernel.create_integration_action(deliverable_id)

    @app.post("/api/deliverables/{deliverable_id}/checks")
    def check(deliverable_id: str, body: CheckInput):
        return kernel.check(deliverable_id, **body.model_dump())

    @app.get("/api/deliverables/{deliverable_id}/push-targets")
    def push_targets(deliverable_id: str):
        return [{key: value for key, value in member.items() if key != "root_path"}
                for member in remote_push.choices(kernel, deliverable_id)]

    @app.post("/api/deliverables/{deliverable_id}/push-action")
    def push_action(deliverable_id: str, body: PushInput):
        return remote_push.prepare(kernel, deliverable_id, body.repository, body.remote)

    @app.post("/api/actions/{action_id}/respond")
    def respond(action_id: str, body: RespondInput):
        action = kernel.store.get("human_actions", action_id)
        if action.get("kind") == "remote_push":
            return remote_push.respond(kernel, action_id, body.approve, body.expected_commit)
        if body.approve and action.get("preparation_id") and body.expected_preparation is None:
            raise DomainError("preparation_required", "请刷新合并准备后确认", 409)
        return kernel.respond(action_id, **body.model_dump())

    @app.post("/api/actions/{action_id}/check-remote")
    def reconcile_push(action_id: str):
        return remote_push.reconcile(kernel, action_id)

    @app.post("/api/actions/{action_id}/prepare")
    def prepare_integration(action_id: str, body: PrepareIntegrationInput):
        if kernel.store.get("human_actions", action_id)["commit"] != body.expected_commit:
            raise DomainError("version_mismatch", "交付版本已改变", 409)
        return kernel.prepare_integration_action(action_id, body.targets)

    @app.get("/api/actions/{action_id}/targets")
    def integration_targets(action_id: str):
        return kernel.integration_targets(action_id)

    @app.get("/api/actions/{action_id}/prepared/{preparation_id}/diff")
    def prepared_diff(action_id: str, preparation_id: str, file_id: int | None = None):
        delivery, project = kernel.integration_diff(action_id, preparation_id)
        return JSONResponse(diffs.manifest(delivery, project) if file_id is None else diffs.content(delivery, project, file_id), headers={"Cache-Control": "private, no-cache"})

    @app.post("/api/actions/{action_id}/checks")
    def check_integration(action_id: str, body: IntegrationCheckInput):
        return kernel.check_integration(action_id, **body.model_dump())

    @app.get("/api/actions/{action_id}/conflict")
    def integration_conflict(action_id: str, repository: str = "", file_id: int = 0):
        return kernel.integration_conflict(action_id, repository, file_id)

    @app.post("/api/actions/{action_id}/conflict")
    def resolve_integration_conflict(action_id: str, body: ConflictResolutionInput):
        return kernel.resolve_integration_conflict(action_id, **body.model_dump())

    @app.post("/api/actions/{action_id}/retry")
    def retry_integration(action_id: str, body: RetryIntegrationInput):
        action = kernel.store.get("human_actions", action_id)
        if action.get("preparation_id") and body.expected_preparation is None:
            raise DomainError("preparation_required", "请重新检查并确认当前合并准备", 409)
        return kernel.respond(action_id, True, body.expected_commit, retry=True, expected_preparation=body.expected_preparation)

    @app.get("/api/projects/{project_id}/knowledge")
    def knowledge(project_id: str):
        return kernel.knowledge(project_id)

    @app.post("/api/projects/{project_id}/knowledge")
    def add_knowledge(project_id: str, body: KnowledgeInput):
        return kernel.add_knowledge(project_id, **body.model_dump())

    @app.post("/api/knowledge/{knowledge_id}/confirm")
    def confirm_knowledge(knowledge_id: str):
        return kernel.confirm_knowledge(knowledge_id)

    @app.post("/api/knowledge/{knowledge_id}/retract")
    def retract_knowledge(knowledge_id: str):
        return kernel.retract_knowledge(knowledge_id)

    @app.get("/api/metrics/tasks/{task_id}")
    def metrics(task_id: str):
        return kernel.metrics(task_id)

    web = Path(__file__).parent / "web"
    app.mount("/static", StaticFiles(directory=web), name="static")

    @app.get("/")
    def index(request: Request):
        entry = web / "workbench" / "index.html"
        if not entry.is_file():
            return HTMLResponse("<title>Plypath</title><h1>Plypath</h1><p>请先运行 ./scripts/build-frontend.sh 构建工作台。</p>", status_code=503)
        # Radix inserts its scroll-lock and select rules at runtime.
        nonce = secrets.token_urlsafe(24)
        request.state.style_nonce = nonce
        document = entry.read_text(encoding="utf-8")
        return HTMLResponse(document.replace("</head>", f'<meta name="plypath-style-nonce" content="{nonce}"></head>', 1))

    return app
