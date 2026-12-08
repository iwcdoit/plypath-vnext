"""Configuration boundaries and continuity. These tests never call a model."""

import pytest
from fastapi.testclient import TestClient

from plypath.api import create_app
from plypath.domain import DomainError

from .conftest import start_run


def test_one_message_queues_once_and_records_the_resolved_configuration(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "调查", "codex-local", max_runs=8)
    options = {"priority": "fastest_reliable", "model": "a-user-selected-model", "reasoning_effort": "high",
               "owner_speed": "fast", "collaboration_preference": "never", "scope": "this_turn"}
    current = kernel.new_message(task["id"], "继续调查", "turn-2", execution_options=options)
    assert current["epoch"] == 2
    runs = kernel.store.list("runs", task_id=task["id"])
    assert len(runs) == 2 and runs[0]["state"] == "cancelled"
    assert runs[1]["speed_mode"] == "fast"
    assert runs[1]["profile_snapshot"]["model"] == "a-user-selected-model"
    assert runs[1]["execution_options"]["priority"] == "fastest_reliable"
    assert kernel.store.get("agent_profiles", "codex-local")["model"] is None
    message = kernel.store.list("messages", task_id=task["id"])[-1]
    assert message["execution_options"]["requested"] == options
    assert message["execution_options"]["values"]["collaboration_preference"] == "never"
    kernel.new_message(task["id"], "继续调查", "turn-2", execution_options=options)
    assert len(kernel.store.list("runs", task_id=task["id"])) == 2
    with pytest.raises(DomainError, match="标签"):
        kernel.new_message(task["id"], "继续调查", "turn-2", execution_options={**options, "owner_speed": "native"})


def test_this_turn_resets_and_task_scope_is_inherited_without_mutating_history(kernel, task):
    kernel.new_message(task["id"], "深入", "two", execution_options={"priority": "thorough"})
    previous = kernel.store.list("messages", task_id=task["id"])[-1]
    kernel.new_message(task["id"], "下一轮", "three")
    latest = kernel.store.list("runs", task_id=task["id"])[-1]
    assert latest["execution_options"]["priority"] == "balanced"
    assert previous["execution_options"]["values"]["priority"] == "thorough"
    kernel.new_message(task["id"], "默认尽快", "four", execution_options={"priority": "fastest_reliable", "scope": "task"})
    kernel.new_message(task["id"], "继续", "five")
    assert kernel.store.list("runs", task_id=task["id"])[-1]["execution_options"]["priority"] == "fastest_reliable"


def test_invalid_configuration_does_not_cancel_an_active_run(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with pytest.raises(DomainError, match="Fast"):
        kernel.new_message(task["id"], "继续", "invalid", execution_options={
            "owner_profile_id": "deepseek-local", "owner_speed": "fast",
        })
    current = kernel.store.get("runs", owner["id"])
    assert current["state"] == "running" and not current["cancel_requested"]
    assert kernel.task(task["id"])["epoch"] == 1
    assert len(kernel.store.list("messages", task_id=task["id"])) == 1
    with kernel.store.transaction():
        kernel.store.patch("agent_profiles", "codex-local", model_catalog={"models": [{
            "id": "known-model", "reasoning_efforts": ["medium", "high"],
        }]})
    with pytest.raises(DomainError, match="不支持"):
        kernel.new_message(task["id"], "继续", "invalid-effort", execution_options={
            "model": "known-model", "reasoning_effort": "ultra",
        })
    assert not kernel.store.get("runs", owner["id"])["cancel_requested"]


def test_queued_profile_is_an_immutable_snapshot(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    kernel.save_profile(dict(id="codex-local", adapter="codex_cli", executable="codex", model="new-model",
                             reasoning_effort="high", config_ref=None, enabled=True))
    assert kernel.store.get("runs", run["id"])["profile_snapshot"]["model"] is None
    assert kernel.store.get("agent_profiles", "codex-local")["model"] == "new-model"


def test_explicit_resume_owner_is_inherited_without_leaking_another_runtime_model(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "调查", "codex-local", max_runs=8,
                              execution_options={"model": "owner-model", "owner_speed": "fast", "scope": "task"})
    first = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, first)
    kernel.set_run_state(first["id"], "succeeded")
    kernel.release_workspace(first["id"])
    resumed = kernel.resume(task["id"], "deepseek-local", "resume-other-runtime")
    assert resumed["profile_snapshot"]["model"] is None
    kernel.new_message(task["id"], "继续核对", "next-turn")
    latest = kernel.store.list("runs", task_id=task["id"])[-1]
    assert latest["profile_id"] == "deepseek-local"
    assert latest["profile_snapshot"]["model"] is None
    assert kernel.store.get("runs", first["id"])["profile_snapshot"]["model"] == "owner-model"


def test_creation_options_are_part_of_idempotency_and_do_not_raise_the_budget(kernel, repo):
    project = kernel.register_project(str(repo))
    options = {"priority": "thorough", "scope": "task"}
    task = kernel.create_task(project["id"], "调查", "codex-local", max_runs=1,
                              execution_options=options, request_id="same")
    assert task["max_runs"] == 1
    with pytest.raises(DomainError, match="标签"):
        kernel.create_task(project["id"], "调查", "codex-local", max_runs=1,
                           execution_options={"priority": "balanced"}, request_id="same")


def test_public_api_preserves_turn_options_and_versioned_presets(tmp_path, repo):
    with TestClient(create_app(tmp_path / "api", run_agents=False)) as client:
        headers = {"X-Plypath-Request": "1"}
        project = client.post("/api/projects", json={"path": str(repo)}, headers=headers).json()
        created = client.post("/api/tasks", headers=headers, json={
            "project_id": project["id"], "goal": "核对", "request_id": "one", "max_runs": 3,
            "execution_options": {"priority": "fastest_reliable", "scope": "task"},
        })
        assert created.status_code == 201, created.text
        task = created.json()
        followup = client.post(f"/api/tasks/{task['id']}/messages", headers=headers, json={
            "text": "继续", "request_id": "two", "execution_options": {"owner_speed": "fast"},
        })
        assert followup.status_code == 200, followup.text
        assert followup.json()["epoch"] == 2
        records = client.get(f"/api/tasks/{task['id']}/messages").json()
        assert records[-1]["execution_options"]["values"]["priority"] == "fastest_reliable"
        assert client.post(f"/api/tasks/{task['id']}/messages", headers=headers, json={
            "text": "改变费用授权", "request_id": "no", "execution_options": {"allow_account_balance": True},
        }).status_code == 422
        body = dict(id="quick", name="尽快调查", expected_revision=0,
                    execution_options={"priority": "fastest_reliable"})
        saved = client.put("/api/presets/quick", headers=headers, json=body)
        assert saved.status_code == 200 and saved.json()["revision"] == 1
        assert client.put("/api/presets/quick", headers=headers, json=body).status_code == 409
        assert client.get("/api/presets").json()[0]["execution_options"]["priority"] == "fastest_reliable"
        assert client.put("/api/workspace/preferences", headers=headers,
                          json={"last_task_id": task["id"], "density": "compact"}).status_code == 200
        assert client.get("/api/workspace/preferences").json()["last_task_id"] == task["id"]
        assert client.put("/api/workspace/preferences", headers=headers,
                          json={"density": "regular"}).json()["last_task_id"] == task["id"]
        assert len(client.get(f"/api/tasks/{task['id']}/runs").json()) == 2


def test_owner_and_collaborator_models_follow_each_run_snapshot(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "检查两个模块", "codex-local", max_runs=8, execution_options={
        "model": "gpt-6.1-terra", "collaborator_models": {"deepseek-local": "deepseek-flash"}, "scope": "task",
    })
    owner = kernel.store.list("runs", task_id=task["id"])[0]

    def delegate(run, request_id):
        start_run(kernel, run)
        result = kernel.delegate(run["id"], {"request_id": request_id, "objective": "检查恢复",
                                            "target_profile": "deepseek-local", "workspace_mode": "read_only"})
        return kernel.store.get("runs", result["worker_run_id"])

    first = delegate(owner, "first")
    assert owner["profile_snapshot"]["model"] == "gpt-6.1-terra"
    assert first["profile_snapshot"]["model"] == "deepseek-flash"
    kernel.set_run_state(owner["id"], "succeeded")
    kernel.release_workspace(owner["id"])
    kernel.new_message(task["id"], "分别切换负责人和协作者模型", "next-models", execution_options={
        "model": "gpt-6.1-sol", "collaborator_models": {"deepseek-local": "deepseek-pro"},
    })
    next_owner = kernel.store.list("runs", task_id=task["id"])[-1]
    next_worker = delegate(next_owner, "second")
    assert next_owner["profile_snapshot"]["model"] == "gpt-6.1-sol"
    assert next_worker["profile_snapshot"]["model"] == "deepseek-pro"
    assert kernel.store.get("runs", first["id"])["profile_snapshot"]["model"] == "deepseek-flash"
    assert kernel.store.get("agent_profiles", "deepseek-local")["model"] is None
    assert kernel.task(task["id"])["default_execution_options"]["model"] == "gpt-6.1-terra"


def test_resume_applies_model_options_without_replacing_task_or_previous_run(kernel, task):
    first = kernel.store.list("runs", task_id=task["id"])[0]
    kernel.set_run_state(first["id"], "failed")
    options = {"model": "gpt-6.1-sol", "collaborator_models": {"deepseek-local": "deepseek-flash"}, "scope": "task"}
    resumed = kernel.resume(task["id"], None, "resume-with-models", execution_options=options)
    assert resumed["task_id"] == first["task_id"]
    assert resumed["epoch"] == first["epoch"]
    assert resumed["profile_snapshot"]["model"] == "gpt-6.1-sol"
    assert resumed["execution_options"]["collaborator_models"]["deepseek-local"] == "deepseek-flash"
    assert kernel.resume(task["id"], None, "resume-with-models", execution_options=options)["id"] == resumed["id"]
    with pytest.raises(DomainError, match="相同接续"):
        kernel.resume(task["id"], None, "resume-with-models", execution_options={**options, "model": "gpt-6.1-terra"})


def test_systemic_delivery_keeps_the_criteria_used_in_that_round(kernel, repo):
    from plypath.continuity import checkpoint, memory

    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "实现并验证跨仓库交付", "codex-local", max_runs=5,
                              execution_options={"priority":"systemic","scope":"task"})
    goal = memory(kernel, task["id"])
    assert goal["source"] == "initial_goal" and goal["artifact_ref"]
    run = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, run)
    checkpoint(kernel, task["id"], {"expected_revision":goal["revision"], "decisions":["保持调用接口兼容"],
        "acceptance":[{"id":"verify","title":"核对两个服务的端到端行为"}]}, run["id"])
    kernel.set_run_state(run["id"], "succeeded")
    output = kernel.publish(run["id"], "完成实现，工作台测试未运行。")
    kernel.release_workspace(run["id"])
    assert output["goal_review"]["criteria"][0]["title"] == "核对两个服务的端到端行为"
    assert output["goal_review"]["decisions"] == ["保持调用接口兼容"]
    assert output["verification"]["tests"] == "not_run"
    state = memory(kernel, task["id"])
    checkpoint(kernel, task["id"], {"expected_revision":state["revision"],"acceptance":[]})
    assert kernel.store.get("deliverables", output["id"])["goal_review"] == output["goal_review"]
    assert kernel.store.list("human_actions", task_id=task["id"]) == []


def test_rejected_collaborator_result_does_not_fulfil_a_required_assignment(kernel, repo):
    project = kernel.register_project(str(repo))
    assignment = {"profile_id": "codex-local", "requirement": "required", "responsibility": "Check recovery"}
    task = kernel.create_task(project["id"], "核对", "codex-local", execution_options={"assignments": [assignment]})
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    delegation = kernel.delegate(owner["id"], {"request_id": "required-result", "target_profile": "codex-local",
        "objective": "Check recovery"})
    worker = kernel.store.get("runs", delegation["worker_run_id"])
    start_run(kernel, worker)
    kernel.set_run_state(worker["id"], "succeeded")
    delivery = kernel.publish(worker["id"], "Unverified assumption")
    kernel.release_workspace(worker["id"])
    with kernel.store.transaction():
        kernel.store.patch("delegations", delegation["id"], state="returned", deliverable_id=delivery["id"])
    kernel.result(owner["id"], delegation["id"], "rejected", "The evidence does not cover the required scope")
    assert kernel.unfulfilled_assignments(task, owner) == [assignment]
    kernel.set_run_state(owner["id"], "succeeded")
    output = kernel.publish(owner["id"], "Still needs recovery evidence")
    assert output["partial"] and output["unresolved_constraints"] == [assignment]
    with pytest.raises(DomainError):
        kernel.complete(task["id"])
