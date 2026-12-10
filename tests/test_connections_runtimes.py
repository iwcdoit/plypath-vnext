"""Account isolation and cross-runtime continuity. No real models are called."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plypath.adapters import NativeAdapter
from plypath.adapters.environment import native_environment
from plypath.api import create_app
from plypath.connections import bind_profile, create_connection, update_connection_status
from plypath.context import compile_context
from plypath.domain import DomainError
from plypath.runtime import Runner

from .conftest import deliver, start_run


def test_independent_auth_environment_does_not_copy_credentials_or_change_host(kernel, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "host-secret-must-not-leak")
    monkeypatch.setenv("CODEX_HOME", "/host/codex")
    connection = create_connection(
        kernel, dict(id="plus-b", name="Plus B", runtime_id="codex_cli", mode="isolated")
    )
    directory = Path(connection["config_dir"])
    assert list(directory.iterdir()) == []
    profile = bind_profile(
        kernel.store, {**kernel.store.get("agent_profiles", "codex-local"), "connection_id": "plus-b"}
    )
    env = native_environment(profile=profile)
    assert env["CODEX_HOME"] == str(directory) and env["CODEX_SQLITE_HOME"] == str(directory)
    assert "OPENAI_API_KEY" not in env
    import os

    assert (
        os.environ["CODEX_HOME"] == "/host/codex"
        and os.environ["OPENAI_API_KEY"] == "host-secret-must-not-leak"
    )
    argv, _ = NativeAdapter("codex_cli").command(profile, {"workspace_mode": "read_only"})
    assert 'cli_auth_credentials_store="file"' in argv


def test_account_switch_under_same_profile_never_reuses_foreign_session(kernel, task):
    delivery, run, workspace = deliver(kernel, task, text="已确认 A，B 尚待核对。")
    with kernel.store.transaction():
        kernel.store.patch("runs", run["id"], session_ref="private-session-A")
    same = kernel.resume(task["id"], None, "same")
    assert same["session_ref"] == "private-session-A"
    start_run(kernel, same)
    kernel.set_run_state(same["id"], "succeeded")
    kernel.release_workspace(same["id"])
    create_connection(kernel, dict(id="plus-b", name="Plus B", runtime_id="codex_cli", mode="isolated"))
    profile = kernel.store.get("agent_profiles", "codex-local")
    kernel.save_profile({**profile, "connection_id": "plus-b"})
    changed = kernel.resume(task["id"], None, "changed")
    assert changed["connection_id"] == "plus-b" and changed["session_ref"] is None
    assert changed["resume_mode"] == "snapshot_new_session"
    assert changed["worktree_id"] == workspace["id"]
    assert kernel.store.get("runs", run["id"])["connection_id"] != changed["connection_id"]
    context, _ = compile_context(kernel, changed)
    assert delivery["summary_ref"] in context and task["goal"] in context
    assert kernel.task(task["id"])["id"] == task["id"]


def test_identity_change_invalidates_catalog_without_guessing_on_network_failure(kernel):
    key = kernel.store.get("agent_profiles", "codex-local")["connection_id"]
    update_connection_status(kernel, key, {"authenticated": "yes", "identity": "account-A"})
    unknown = update_connection_status(kernel, key, {"authenticated": "unknown", "identity": None})
    assert unknown["generation"] == 0 and unknown["status"]["identity"] == "account-A"
    with kernel.store.transaction():
        kernel.store.patch("agent_profiles", "codex-local", model_catalog={"models": [{"id": "old"}]})
    changed = update_connection_status(kernel, key, {"authenticated": "yes", "identity": "account-B"})
    assert changed["generation"] == 1
    assert kernel.store.get("agent_profiles", "codex-local")["model_catalog"] is None


def test_explicit_collaborator_constraints_are_enforced_and_missing_required_work_is_partial(kernel, repo):
    project = kernel.register_project(str(repo))
    options = {
        "collaborator_selection": "restricted",
        "collaborator_profiles": ["deepseek-local"],
        "assignments": [
            {"profile_id": "deepseek-local", "responsibility": "核对账号流水证据", "requirement": "required"}
        ],
    }
    task = kernel.create_task(project["id"], "核对", "codex-local", execution_options=options)
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with pytest.raises(DomainError, match="范围"):
        kernel.delegate(
            owner["id"], {"request_id": "wrong", "target_profile": "claude-local", "objective": "核对"}
        )
    child = kernel.delegate(
        owner["id"], {"request_id": "right", "target_profile": "deepseek-local", "objective": "只读取证"}
    )
    assert "核对账号流水证据" in kernel.store.get("runs", child["worker_run_id"])["objective"]
    kernel.set_run_state(owner["id"], "succeeded")
    output = kernel.publish(owner["id"], "目前只完成部分核对")
    assert output["partial"] is True and output["unresolved_constraints"] == options["assignments"]
    assert kernel.task(task["id"])["status"] == "interrupted"
    with pytest.raises(DomainError):
        kernel.create_integration_action(output["id"])


def test_conflicting_intent_and_stale_permission_cannot_change_a_running_task(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with pytest.raises(DomainError, match="冲突"):
        kernel.new_message(
            task["id"],
            "继续",
            "conflict",
            execution_options={
                "collaboration_preference": "never",
                "assignments": [
                    {"profile_id": "deepseek-local", "responsibility": "取证", "requirement": "required"}
                ],
            },
        )
    assert kernel.task(task["id"])["epoch"] == 1
    request = {
        "toolCall": {"title": "Read file"},
        "options": [
            {"optionId": "allow", "name": "允许本次", "kind": "allow_once"},
            {"optionId": "always", "name": "永久允许", "kind": "allow_always"},
        ],
    }
    action = kernel.request_runtime_permission(owner["id"], request)
    assert len(action["options"]) == 1
    with pytest.raises(DomainError):
        kernel.respond_runtime_permission(action["id"], "always")
    kernel.new_message(task["id"], "新的要求", "next")
    with pytest.raises(DomainError, match="失效"):
        kernel.respond_runtime_permission(action["id"], "allow")


def test_connection_management_api(tmp_path):
    with TestClient(
        create_app(tmp_path / "api", run_agents=False), headers={"X-Plypath-Request": "1"}
    ) as client:
        assert len(client.get("/api/runtimes").json()) == 9
        response = client.post(
            "/api/connections", json={"id": "work-b", "name": "工作 Plus", "runtime_id": "codex_cli"}
        )
        assert response.status_code == 201, response.text
        account = response.json()
        assert account["mode"] == "isolated" and Path(account["config_dir"]).is_dir()
        profile = next(x for x in client.get("/api/agents").json() if x["id"] == "work-b")
        assert profile["connection_id"] == "work-b" and profile["enabled"]
        assert client.patch("/api/connections/work-b", json={"name": "个人 Plus B"}).status_code == 200
        assert client.patch("/api/connections/work-b", json={"enabled": False}).json()["enabled"] is False
        assert (
            client.post(
                "/api/connections", json={"id": "work-b", "name": "重复", "runtime_id": "codex_cli"}
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/connections", json={"id": "bad", "name": "bad", "runtime_id": "deepseek_harness"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/connections",
                json={
                    "id": "secret",
                    "name": "secret",
                    "runtime_id": "codex_cli",
                    "access_token": "not-accepted",
                },
            ).status_code
            == 422
        )
        assert client.get("/api/tasks").json() == []


@pytest.fixture
def acp_executable(tmp_path):
    script = tmp_path / "native-acp-fixture"
    script.write_text("""#!/usr/bin/env python3
import sys,json
if '--version' in sys.argv: print('fixture-acp 1');sys.exit(0)
def send(v): print(json.dumps(v),flush=True)
options=[{'id':'model','name':'Model','category':'model','type':'select','currentValue':'model-a','options':[{'value':'model-a','name':'A'},{'value':'model-b','name':'B'}]}, {'id':'effort','category':'thought_level','type':'select','currentValue':'medium','options':[{'value':'medium','name':'Medium'},{'value':'high','name':'High'}]}]
prompt=None
for line in sys.stdin:
 req=json.loads(line);method=req.get('method');result={}
 if method=='initialize':result={'protocolVersion':1,'agentCapabilities':{'loadSession':True,'mcpCapabilities':{}},'agentInfo':{'name':'fixture','version':'1'}}
 elif method in ('session/new','session/load'):result={'sessionId':'session-fixture','configOptions':options}
 elif method=='session/set_config_option':
  for o in options:
   if o['id']==req['params']['configId']:o['currentValue']=req['params']['value']
  result={'configOptions':options}
 elif method=='session/prompt':
  prompt=req['id'];send({'jsonrpc':'2.0','id':'permission-1','method':'session/request_permission','params':{'sessionId':'session-fixture','toolCall':{'toolCallId':'tool-1','title':'Read evidence'},'options':[{'optionId':'allow','name':'允许本次','kind':'allow_once'},{'optionId':'deny','name':'拒绝本次','kind':'reject_once'}]}});continue
 elif req.get('id')=='permission-1':
  allowed=req.get('result',{}).get('outcome',{}).get('optionId')=='allow'
  for text in ['证据','已核对。']:
   send({'method':'session/update','params':{'sessionId':'session-fixture','update':{'sessionUpdate':'agent_message_chunk','content':{'type':'text','text':text}}}})
  send({'id':prompt,'result':{'stopReason':'end_turn' if allowed else 'cancelled'}});continue
 elif method=='session/cancel':sys.exit(0)
 if 'id' in req:send({'jsonrpc':'2.0','id':req['id'],'result':result})
""")
    script.chmod(0o700)
    return str(script)


def test_acp_native_process_stream_model_effort_permission_and_completion(acp_executable, repo):
    async def scenario():
        permissions = []

        async def permission(request):
            permissions.append(request)
            return {"outcome": {"outcome": "selected", "optionId": "allow"}}

        adapter = NativeAdapter("cursor_cli")
        profile = {
            "adapter": "cursor_cli",
            "executable": acp_executable,
            "model": "model-b",
            "reasoning_effort": "high",
        }
        handle = await adapter.start(
            profile,
            {
                "cwd": str(repo),
                "workspace_mode": "isolated_write",
                "prompt": "取证",
                "bridge_env": {"PLYPATH_RPC_SOCKET": "fixture", "PLYPATH_RPC_TOKEN": "fixture"},
                "permission_callback": permission,
            },
        )
        events = [event async for event in adapter.events(handle)]
        assert len(permissions) == 1
        assert next(e.payload for e in events if e.kind == "text_final")["text"] == "证据已核对。"
        assert handle.effective["model"] == "model-b" and handle.effective["reasoning_effort"] == "high"
        assert handle.exit_code_override == 0 and not any(e.kind == "run_failed" for e in events)
        assert handle.process.returncode is not None

    asyncio.run(scenario())


def test_acp_runner_human_permission_round_trip_and_delivery(kernel, repo, acp_executable):
    async def scenario():
        with kernel.store.transaction():
            kernel.store.patch("account_connections", "cursor-cli-native", billing_mode="subscription")
        kernel.save_profile(
            dict(
                id="cursor-fixture",
                adapter="cursor_cli",
                executable=acp_executable,
                model="model-b",
                reasoning_effort="high",
                enabled=True,
                config_ref=None,
            )
        )
        project = kernel.register_project(str(repo))
        task = kernel.create_task(project["id"], "核对", "cursor-fixture")
        run = kernel.store.list("runs", task_id=task["id"])[0]
        kernel.set_run_state(run["id"], "starting")
        runner = Runner(kernel)
        job = asyncio.create_task(runner._execute(run["id"]))
        for _ in range(150):
            actions = kernel.store.list("human_actions", task_id=task["id"])
            if actions:
                break
            if job.done():
                await job
                pytest.fail(str(kernel.store.get("runs", run["id"])))
            await asyncio.sleep(0.05)
        assert actions and kernel.task(task["id"])["status"] == "waiting_human"
        kernel.respond_runtime_permission(actions[0]["id"], "allow")
        await asyncio.wait_for(job, 10)
        final = kernel.store.get("runs", run["id"])
        assert final["state"] == "succeeded", final
        assert final["effective_configuration"]["model"] == "model-b"
        assert kernel.store.list("native_sessions")[0]["connection_id"] == "cursor-cli-native"
        assert kernel.store.list("deliverables", task_id=task["id"])[0]["summary"] == "证据已核对。"

    asyncio.run(scenario())


def test_task_policy_changes_do_not_start_or_replace_execution(kernel, task):
    before = kernel.store.list("runs", task_id=task["id"])
    updated = kernel.update_task_policy(task["id"], 9, True)
    assert updated["policy_revision"] == 1 and updated["allow_account_balance"] is True
    assert updated["epoch"] == task["epoch"]
    assert kernel.store.list("runs", task_id=task["id"]) == before
    with pytest.raises(DomainError, match="其他窗口"):
        kernel.update_task_policy(task["id"], 10, False, expected_policy_revision=0)


def test_model_specific_acp_catalog_does_not_borrow_another_models_effort(acp_executable):
    from plypath.adapters.acp import inspect

    first = asyncio.run(inspect({"adapter": "cursor_cli", "executable": acp_executable}, models=True))
    a = next(x for x in first["models"] if x["id"] == "model-a")
    b = next(x for x in first["models"] if x["id"] == "model-b")
    assert a["reasoning_efforts"] == ["medium", "high"]
    assert b["reasoning_unknown"] is True and b["reasoning_efforts"] == []
    second = asyncio.run(
        inspect({"adapter": "cursor_cli", "executable": acp_executable, "model": "model-b"}, models=True)
    )
    b = next(x for x in second["models"] if x["id"] == "model-b")
    assert b["reasoning_unknown"] is False and b["reasoning_efforts"] == ["medium", "high"]


def test_claude_fast_requires_known_model_support_and_does_not_change_effort():
    from plypath.adapters.registry import validate_configuration

    profile = {
        "adapter": "claude_code_cli",
        "executable": "claude",
        "model": "supported-native-model",
        "reasoning_effort": "high",
        "model_catalog": {
            "models": [
                {"id": "supported-native-model", "reasoning_efforts": ["high"], "fast": True},
                {"id": "other-native-model", "reasoning_efforts": ["high"], "fast": False},
            ]
        },
    }
    validate_configuration(profile, "supported-native-model", "high", "fast")
    with pytest.raises(DomainError):
        validate_configuration(profile, "other-native-model", "high", "fast")
    argv, _ = NativeAdapter("claude_code_cli").command(
        profile,
        {
            "workspace_mode": "isolated_write",
            "speed_mode": "fast",
            "bridge_env": {"PLYPATH_RPC_SOCKET": "fixture", "PLYPATH_RPC_TOKEN": "fixture"},
        },
    )
    assert json.loads(argv[argv.index("--settings") + 1]) == {"fastMode": True}
    assert argv[argv.index("--effort") + 1] == "high"
    assert "--dangerously-skip-permissions" not in argv
