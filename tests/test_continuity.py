"""Engineering memory and acceptance boundaries; no paid models or business MCP."""
import json

import pytest
from fastapi.testclient import TestClient

from plypath.api import create_app
from plypath.context import compile_context
from plypath.continuity import checkpoint, memory
from plypath.domain import DomainError
from plypath.kernel import Kernel

from .conftest import start_run


def continued_task(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "持续改造去重与恢复能力", "codex-local", max_runs=8,
                              execution_options={"priority": "fastest_reliable"})
    run = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, run)
    return task, run


def end_round(kernel, run):
    kernel.set_run_state(run["id"], "succeeded")
    delivery = kernel.publish(run["id"], "本轮已保存去重修复；恢复方面仍需后续核对。")
    kernel.release_workspace(run["id"])
    return delivery


def test_continuity_is_shared_by_ordinary_tasks_without_adding_modes(kernel, repo):
    task, run = continued_task(kernel, repo)
    assert "engineering_depth" not in task and "engineering_depth" not in run
    end_round(kernel, run)
    kernel.new_message(task["id"], "继续", "followup")
    next_run = kernel.store.list("runs", task_id=task["id"])[-1]
    assert next_run["execution_options"]["priority"] == "balanced"
    assert kernel.task(task["id"])["status"] != "completed"


def test_checkpoint_survives_restart_new_session_and_preserves_unfinished_work(kernel, repo):
    task, run = continued_task(kernel, repo)
    saved = checkpoint(kernel, task["id"], {"expected_revision": 0, "decisions": ["去重键包含账号"],
        "progress": "去重方向已确认", "pending_work": [{"id": "recovery", "title": "核对崩溃恢复"}],
        "acceptance": [{"id": "a", "title": "两个账号同 ID 均保留"}], "next_steps": ["补恢复边界测试"]}, run["id"])
    artifact = json.loads(kernel.artifacts.resolve(saved["artifact_ref"]).read_text())
    assert artifact["decisions"] == ["去重键包含账号"]
    end_round(kernel, run)
    assert memory(kernel, task["id"])["pending_work"][0]["state"] == "open"
    directory = kernel.data_dir
    kernel.store.close()
    restored = Kernel(directory)
    try:
        current = restored.new_message(task["id"], "换会话继续，不重做已完成的去重", "next")
        owner = restored.store.list("runs", task_id=task["id"])[-1]
        assert owner["session_ref"] is None and current["epoch"] == 2
        context, _ = compile_context(restored, owner)
        for expected in ["去重键包含账号", "核对崩溃恢复", "补恢复边界测试", "整体目标"]:
            assert expected in context
        assert restored.snapshot(task["id"])["goal_state"]["last_outcome"]["epoch"] == 1
    finally:
        restored.store.close()


def test_stale_revision_and_old_owner_cannot_overwrite_current_memory(kernel, repo):
    task, run = continued_task(kernel, repo)
    checkpoint(kernel, task["id"], {"expected_revision": 0, "progress": "new"}, run["id"])
    with pytest.raises(DomainError, match="已更新"):
        checkpoint(kernel, task["id"], {"expected_revision": 0, "progress": "old"}, run["id"])
    kernel.new_message(task["id"], "新要求", "next")
    with pytest.raises(DomainError, match="当前轮"):
        checkpoint(kernel, task["id"], {"expected_revision": 1, "progress": "old epoch"}, run["id"])
    assert memory(kernel, task["id"])["progress"] == "new"


def test_collaborator_cannot_replace_owner_engineering_record(kernel, repo):
    task, run = continued_task(kernel, repo)
    child = kernel.delegate(run["id"], {"request_id": "worker", "objective": "independent evidence",
        "target_profile": "deepseek-local", "workspace_mode": "read_only"})
    worker = kernel.store.get("runs", child["worker_run_id"])
    start_run(kernel, worker)
    with pytest.raises(DomainError, match="负责人"):
        checkpoint(kernel, task["id"], {"expected_revision": 0, "progress": "worker scope"}, worker["id"])


def test_native_owner_preserves_user_goal_notes(kernel, repo):
    task, run = continued_task(kernel, repo)
    checkpoint(kernel, task["id"], {"expected_revision": 0, "user_notes": "需要验证恢复路径"})
    with pytest.raises(DomainError, match="不能由 Agent 覆盖"):
        checkpoint(kernel, task["id"], {"expected_revision": 1, "user_notes": ""}, run["id"])
    saved = checkpoint(kernel, task["id"], {"expected_revision": 1, "progress": "正在恢复测试"}, run["id"])
    assert saved["user_notes"] == "需要验证恢复路径"


def test_round_end_preserves_unfinished_goals_without_a_separate_review_workflow(kernel, repo):
    task, run = continued_task(kernel, repo)
    checkpoint(kernel, task["id"], {"expected_revision": 0, "pending_work": [{"id": "r", "title": "恢复"}]}, run["id"])
    delivery = end_round(kernel, run)
    assert delivery["goal_status"] == "work_remaining"
    assert kernel.task(task["id"])["status"] == "delivered"
    with pytest.raises(DomainError, match="未完成"):
        kernel.complete(task["id"])
    current = memory(kernel, task["id"])
    checkpoint(kernel, task["id"], {"expected_revision": current["revision"], "pending_work": []})
    result = kernel.complete(task["id"])
    assert result["status"] == "completed"
    assert kernel.store.list("human_actions", task_id=task["id"]) == []
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["tests"] == "not_run"


def test_foreign_or_fake_evidence_cannot_be_presented_as_acceptance(kernel, repo):
    task, run = continued_task(kernel, repo)
    with pytest.raises(DomainError, match="依据引用"):
        checkpoint(kernel, task["id"], {"expected_revision": 0,
            "acceptance": [{"id": "fake", "title": "tests passed", "evidence_refs": ["not-a-real-evidence"]}]}, run["id"])
    assert memory(kernel, task["id"])["revision"] == 0


def test_user_checkpoint_api_does_not_start_runs_and_policy_changes_are_explicit(tmp_path, repo):
    with TestClient(create_app(tmp_path / "api", run_agents=False), headers={"X-Plypath-Request": "1"}) as client:
        project = client.post('/api/projects', json={"path": str(repo)}).json()
        task = client.post('/api/tasks', json={"project_id": project["id"], "goal": "long", "owner_profile_id": "codex-local",
            "request_id": "engineering-api-create", "require_integration": True}).json()
        assert "engineering_depth" not in task
        response = client.patch(f'/api/tasks/{task["id"]}/goal-state', json={"expected_revision": 0, "progress": "saved"})
        assert response.status_code == 200, response.text
        assert len(client.get(f'/api/tasks/{task["id"]}/runs').json()) == 1
        assert client.patch(f'/api/tasks/{task["id"]}/policy', json={"max_runs": 5,
            "allow_account_balance": False, "require_integration": False}).json()["require_integration"] is False
        assert client.get(f'/api/tasks/{task["id"]}/goal-state').json()["progress"] == "saved"


def test_resume_includes_latest_user_message_after_failure_before_delivery(kernel, repo):
    task, run = continued_task(kernel, repo)
    with kernel.store.transaction():
        kernel.store.patch("runs", run["id"], session_ref="prior-session")
    end_round(kernel, run)
    instruction = "继续核对账户恢复边界"
    kernel.new_message(task["id"], instruction, "new-requirement")
    failed = kernel.store.list("runs", task_id=task["id"])[-1]
    kernel.set_run_state(failed["id"], "failed", error="network_error")
    resumed = kernel.resume(task["id"], None, "resume-failed")
    prompt, _ = compile_context(kernel, resumed)
    assert resumed["session_ref"] == "prior-session"
    assert instruction in prompt


def test_restart_removes_expired_permission_wait(kernel, repo):
    task, run = continued_task(kernel, repo)
    action = kernel.request_runtime_permission(run["id"], {
        "options": [{"kind": "allow_once", "optionId": "allow"}]
    })
    kernel.recover()
    assert kernel.store.get("human_actions", action["id"])["state"] == "superseded"
    assert kernel.store.get("runs", run["id"])["state"] == "interrupted"
    assert kernel.task(task["id"])["status"] == "interrupted"
