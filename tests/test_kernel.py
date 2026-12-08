import concurrent.futures
from pathlib import Path

import pytest

from plypath.context import compile_context
from plypath.domain import DomainError, classify_failure, transition
from plypath.kernel import Kernel

from .conftest import deliver, start_run


def test_atomic_rollback_includes_events_and_revision(kernel, task):
    before = kernel.task(task["id"])
    events = kernel.store.events(task["id"])
    with pytest.raises(RuntimeError), kernel.store.transaction():
        kernel.store.patch("tasks", task["id"], goal="changed")
        kernel.store.event(task["id"], "should.rollback")
        raise RuntimeError("rollback")
    assert kernel.task(task["id"]) == before
    assert kernel.store.events(task["id"]) == events


def test_event_cursor_is_read_only_and_monotonic(kernel, task):
    all_events = kernel.store.events(task["id"])
    assert [e["seq"] for e in all_events] == list(range(1, len(all_events) + 1))
    revision = kernel.task(task["id"])["revision"]
    assert kernel.store.events(task["id"], all_events[-1]["seq"]) == []
    assert kernel.store.events(task["id"], 1) == all_events[1:]
    assert kernel.task(task["id"])["revision"] == revision


def test_create_task_idempotency(kernel, repo):
    project = kernel.register_project(str(repo))
    a = kernel.create_task(project["id"], "目标", "codex-local", request_id="same")
    b = kernel.create_task(project["id"], "目标", "codex-local", request_id="same")
    assert a["id"] == b["id"]
    assert len(kernel.store.list("runs", task_id=a["id"])) == 1
    with pytest.raises(DomainError, match="相同请求"):
        kernel.create_task(project["id"], "不同目标", "codex-local", request_id="same")


def test_delegation_concurrent_retries_launch_once(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, run)
    request = {"request_id": "one", "objective": "调查日志", "target_profile": "codex-local"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        result = list(pool.map(lambda _: kernel.delegate(run["id"], request), range(10)))
    assert len({r["id"] for r in result}) == 1
    assert len(kernel.store.list("runs", task_id=task["id"])) == 2
    assert result[0]["state"] == "queued"
    assert kernel.store.get("runs", run["id"])["state"] == "running"
    with pytest.raises(DomainError, match="相同委托"):
        kernel.delegate(run["id"], {**request, "objective": "other"})


def test_any_read_only_delegation_uses_probed_capability(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with kernel.store.transaction():
        kernel.store.patch(
            "agent_profiles",
            "claude-local",
            # Protocol sample only; it does not assert the real Claude runtime supports this boundary.
            capability={"availability": "available", "read_only": "native_sandbox"},
        )

    delegation = kernel.delegate(
        owner["id"],
        {
            "request_id": "readonly-any",
            "objective": "只读调查",
            "target_profile": "any",
            "workspace_mode": "read_only",
        },
    )

    assert delegation["target_profile"] == "claude-local"


def test_epoch_expires_queued_work_and_confirmations(kernel, task):
    delivery, run, _ = deliver(kernel, task, content="def increment(x):\n    return x + 2\n")
    action = kernel.create_integration_action(delivery["id"])
    updated = kernel.new_message(task["id"], "现在只读分析", "new-instruction")
    assert updated["epoch"] == 2
    assert updated["current_deliverable_id"] is None
    assert kernel.store.get("human_actions", action["id"])["state"] == "superseded"
    with pytest.raises(DomainError, match="过期"):
        kernel.respond(action["id"], True, action["commit"])
    assert kernel.new_message(task["id"], "现在只读分析", "new-instruction")["epoch"] == 2
    assert kernel.store.get("deliverables", delivery["id"])["epoch"] == 1
    assert kernel.store.get("runs", run["id"])["state"] == "succeeded"


def test_stale_delegation_cannot_be_adopted(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    delegation = kernel.delegate(
        owner["id"], {"request_id": "a", "objective": "analysis", "target_profile": "codex-local"}
    )
    kernel.new_message(task["id"], "新目标", "epoch2")
    assert kernel.store.get("delegations", delegation["id"])["state"] == "superseded"
    with pytest.raises(DomainError, match="旧指令"):
        kernel.result(owner["id"], delegation["id"], "adopted", "reason")


def test_old_run_events_keep_original_epoch(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    kernel.new_message(task["id"], "新要求", "epoch")
    with kernel.store.transaction():
        event = kernel.store.event(task["id"], "late.output", {}, run["id"])
    assert event["instruction_epoch"] == 1
    assert kernel.task(task["id"])["epoch"] == 2


def test_reading_is_not_adoption(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    delegation = kernel.delegate(
        owner["id"], {"request_id": "a", "objective": "analysis", "target_profile": "codex-local"}
    )
    with kernel.store.transaction():
        kernel.store.patch("delegations", delegation["id"], state="returned")
    result = kernel.result(owner["id"], delegation["id"])
    assert result["state"] == "returned" and result["viewed_at"]
    assert result["disposition"] is None
    with pytest.raises(DomainError, match="依据"):
        kernel.result(owner["id"], delegation["id"], "adopted")
    result = kernel.result(owner["id"], delegation["id"], "partially_adopted", "证据一可靠，证据二待验证")
    assert result["state"] == "consumed"
    assert result["disposition"] == "partially_adopted"


@pytest.mark.parametrize(
    "settings,delegation_request,error",
    [
        ({"collaboration_preference": "never"}, {}, "collaboration_disabled"),
        ({"review_preference": "never"}, {"purpose": "independent_review"}, "review_disabled"),
        ({"workspace_mode": "read_only"}, {"workspace_mode": "isolated_write"}, "permission_escalation"),
        ({}, {"instruction_epoch": 0}, "stale_epoch"),
        ({}, {"context_refs": ["not-real"]}, "invalid_context_ref"),
        ({}, {"target_profile": "any"}, "no_available_collaborator"),
    ],
)
def test_explicit_constraints_are_enforced(kernel, repo, settings, delegation_request, error):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "不要用关键词路由", "codex-local", **settings)
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with pytest.raises(DomainError) as caught:
        kernel.delegate(
            owner["id"],
            {
                "request_id": "a",
                "objective": "analysis",
                "target_profile": "codex-local",
                **delegation_request,
            },
        )
    assert caught.value.code == error


def test_budget_exhaustion_rejects_new_instruction_without_cancelling_work(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "goal", "codex-local", max_runs=1)
    with pytest.raises(DomainError, match="尚未发送"):
        kernel.new_message(task["id"], "next", "new")
    assert kernel.task(task["id"])["epoch"] == 1
    assert len(kernel.store.list("messages", task_id=task["id"])) == 1
    assert kernel.store.list("runs", task_id=task["id"])[0]["state"] == "queued"
    assert len(kernel.store.list("runs", task_id=task["id"])) == 1


def test_native_exit_is_not_task_completion_or_verification(kernel, task):
    delivery, _, _ = deliver(kernel, task, text="所有测试通过，我已经完成了")
    assert kernel.task(task["id"])["status"] == "delivered"
    assert delivery["verification"]["tests"] == "not_run"
    assert delivery["verification"]["integration"] == "pending"
    assert kernel.metrics(task["id"])["runs"][0]["usage"]["input_tokens"] is None
    assert kernel.metrics(task["id"])["actual_api_billed_usage"] is None


def test_read_only_tasks_can_complete_without_diff(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "分析", "codex-local", workspace_mode="read_only")
    delivery, _, _ = deliver(kernel, task)
    assert not delivery["changed_files"]
    assert kernel.complete(task["id"])["status"] == "completed"


def test_attachments_content_deduplicated_and_resume_is_incremental(kernel, task, tmp_path):
    first = tmp_path / "first.txt"
    first.write_text("attachment")
    second = tmp_path / "second.txt"
    second.write_text("attachment")
    assert kernel.attach(task["id"], str(first))["id"] == kernel.attach(task["id"], str(second))["id"]
    run = kernel.store.list("runs", task_id=task["id"])[0]
    initial, _ = compile_context(kernel, run)
    resumed, _ = compile_context(kernel, {**run, "session_ref": "native-session", "objective": "增量要求"})
    assert initial.count('"sha256"') == 1
    assert "sha256" not in resumed
    assert "增量要求" in resumed


def test_writer_lease_prevents_two_owners(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    with pytest.raises(DomainError, match="占用"):
        kernel.claim_workspace(run["id"])
    assert kernel.store.get("worktrees", workspace["id"])["writer_run_id"] == run["id"]


def test_collaborator_receives_its_objective_without_owner_workflow_or_handoffs(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with kernel.store.transaction():
        kernel.store.patch("tasks", task["id"], goal="OWNER_ONLY_WAIT_AND_INTEGRATE")
    first = kernel.delegate(
        owner["id"], {"request_id": "first", "objective": "first child", "target_profile": "codex-local"}
    )
    second = kernel.delegate(
        owner["id"],
        {"request_id": "second", "objective": "SECOND_CHILD_FIX", "target_profile": "codex-local"},
    )
    with kernel.store.transaction():
        kernel.store.patch("delegations", first["id"], state="returned", deliverable_id="D-first")
    child = kernel.store.get("runs", second["worker_run_id"])
    child_context, child_handoffs = compile_context(kernel, child)
    owner_context, owner_handoffs = compile_context(kernel, owner)
    assert "SECOND_CHILD_FIX" in child_context
    assert "OWNER_ONLY_WAIT_AND_INTEGRATE" not in child_context
    assert "D-first" not in child_context and child_handoffs == []
    assert "OWNER_ONLY_WAIT_AND_INTEGRATE" in owner_context
    assert owner_handoffs == [first["id"]]


def test_recovery_marks_actual_uncertainty_without_retry(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    kernel.recover()
    assert kernel.store.get("runs", run["id"])["state"] == "interrupted"
    assert kernel.task(task["id"])["status"] == "interrupted"
    assert kernel.store.get("worktrees", workspace["id"])["needs_process_reconciliation"]
    assert len(kernel.store.list("runs", task_id=task["id"])) == 1
    resumed = kernel.resume(task["id"], None, "recovery-context", fresh_session=True)
    context, _ = compile_context(kernel, resumed)
    assert run["id"] in context and "interrupted" in context
    assert kernel.snapshot(task["id"])["prior_runs"][0]["state"] == "interrupted"


def test_reopen_database_preserves_waiting_action(kernel, task):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    other = Kernel(kernel.data_dir)
    try:
        other.recover()
        assert other.task(task["id"])["status"] == "waiting_human"
        assert other.store.get("human_actions", action["id"])["commit"] == delivery["commit"]
    finally:
        other.store.close()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("insufficient_quota", "quota_exhausted"),
        ("HTTP 429: insufficient_quota", "quota_exhausted"),
        ("HTTP 429", "rate_limited"),
        ("HTTP 429: request timed out", "rate_limited"),
        ("DeepSeek Messages transport failed", "transport_error"),
        ("HTTP 401: request timed out", "auth_failed"),
        ("not logged in", "auth_failed"),
        ("unsupported country", "region_blocked"),
        ("connection reset", "network_error"),
        ("something else", "unknown_failure"),
        ("process 142935 ended at 1401", "unknown_failure"),
    ],
)
def test_error_categories(text, expected):
    assert classify_failure(text) == expected


def test_explicit_run_transition_table():
    transition("run", "running", "quota_blocked")
    with pytest.raises(DomainError):
        transition("run", "succeeded", "running")


def test_knowledge_cannot_self_certify(kernel, task, repo):
    item = kernel.add_knowledge(task["project_id"], "一个事实", task["id"], [])
    assert item["trust_state"] == "observed"
    item = kernel.confirm_knowledge(item["id"])
    assert item["trust_state"] == "verified"
    evidence = kernel.store.get("evidence", item["evidence_ids"][-1])
    assert evidence["source"] == "user_confirmation"
    assert evidence["content"] == item["content"]
    from plypath.workspace import git

    (Path(repo) / "new.txt").write_text("new revision")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "change version")
    assert kernel.knowledge(task["project_id"])[0]["trust_state"] == "stale"
    assert kernel.retract_knowledge(item["id"])["trust_state"] == "retracted"


def test_confirm_knowledge_is_idempotent_for_an_unchanged_version(kernel, task):
    item = kernel.add_knowledge(task["project_id"], "一个事实", task["id"], [])

    first = kernel.confirm_knowledge(item["id"])
    second = kernel.confirm_knowledge(item["id"])

    confirmations = [
        evidence
        for evidence in kernel.store.list("evidence", task_id=task["id"])
        if evidence["kind"] == "fact_confirmation" and evidence["source"] == "user_confirmation"
    ]
    assert second == first
    assert len(confirmations) == 1
    assert second["evidence_ids"] == [confirmations[0]["id"]]
    assert second["version"] == item["version"]


def test_concurrent_confirmation_through_separate_kernels_creates_one_evidence(kernel, task):
    item = kernel.add_knowledge(task["project_id"], "一个事实", task["id"], [])
    peers = [Kernel(kernel.data_dir), Kernel(kernel.data_dir)]

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda peer: peer.confirm_knowledge(item["id"]), peers))
    finally:
        for peer in peers:
            peer.store.close()

    confirmations = [
        evidence
        for evidence in kernel.store.list("evidence", task_id=task["id"])
        if evidence["kind"] == "fact_confirmation" and evidence["source"] == "user_confirmation"
    ]
    assert len(confirmations) == 1
    assert {result["id"] for result in results} == {item["id"]}
    assert {tuple(result["evidence_ids"]) for result in results} == {(confirmations[0]["id"],)}
    assert {result["version"] for result in results} == {item["version"]}


def test_confirm_knowledge_preserves_retracted_and_stale_rejections(kernel, task, repo):
    retracted = kernel.add_knowledge(task["project_id"], "已撤销事实", task["id"], [])
    kernel.retract_knowledge(retracted["id"])
    with pytest.raises(DomainError) as retracted_error:
        kernel.confirm_knowledge(retracted["id"])
    assert retracted_error.value.code == "knowledge_retracted"

    stale = kernel.add_knowledge(task["project_id"], "旧版本事实", task["id"], [])
    from plypath.workspace import git

    (Path(repo) / "new.txt").write_text("new revision")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "change version")
    with pytest.raises(DomainError) as stale_error:
        kernel.confirm_knowledge(stale["id"])
    assert stale_error.value.code == "stale_knowledge"
