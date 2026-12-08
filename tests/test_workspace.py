import sys
import tempfile
from pathlib import Path

import pytest

from plypath.domain import DomainError
from plypath.workspace import git, isolated_check

from .conftest import deliver, start_run


def test_exact_version_acceptance_really_updates_git_once(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="def increment(x):\n    return x + 2\n")
    before = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert before != delivery["commit"]
    action = kernel.create_integration_action(delivery["id"])
    assert kernel.create_integration_action(delivery["id"])["id"] == action["id"]
    result = kernel.respond(action["id"], True, delivery["commit"])
    assert result["state"] == "executed"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == delivery["commit"]
    assert (repo / "counter.py").read_text() == "def increment(x):\n    return x + 2\n"
    assert kernel.respond(action["id"], True, delivery["commit"])["integrated_commit"] == delivery["commit"]
    assert kernel.task(task["id"])["status"] == "delivered"


@pytest.mark.parametrize(
    "change,reason", [("dirty", "dirty_target"), ("branch", "wrong_target_branch"), ("head", "target_moved")]
)
def test_unsafe_target_cannot_be_merged(kernel, task, repo, change, reason):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    if change == "dirty":
        (repo / "README.md").write_text("user changes")
    elif change == "branch":
        git(repo, "checkout", "-b", "another")
    else:
        (repo / "other.txt").write_text("new")
        git(repo, "add", "--all")
        git(repo, "commit", "-m", "target moved")
    before = git(repo, "rev-parse", "HEAD").stdout.strip()
    result = kernel.respond(action["id"], True, action["commit"])
    assert result["state"] == "needs_manual_resolution"
    assert result["error"] == reason
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == before
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["integration"] == "pending"


def test_reject_retains_worktree_and_wrong_version_is_rejected(kernel, task):
    delivery, _, workspace = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    with pytest.raises(DomainError, match="版本不一致"):
        kernel.respond(action["id"], True, "0" * 40)
    assert kernel.respond(action["id"], False, delivery["commit"])["state"] == "rejected"
    assert Path(workspace["path"]).is_dir()
    assert kernel.task(task["id"])["status"] == "delivered"


def test_crash_after_git_side_effect_reconciles_without_remerge(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    with kernel.store.transaction():
        kernel.store.patch("human_actions", action["id"], state="executing")
    project = kernel.store.get("projects", task["project_id"])
    kernel.workspaces.integrate(project, action)
    kernel.recover()
    result = kernel.store.get("human_actions", action["id"])
    assert result["state"] == "executed"
    assert result["integrated_commit"] == delivery["commit"]
    assert git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "2"


def test_completed_task_can_merge_later_without_reopening_or_losing_acceptance(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    completed = kernel.complete(task["id"])
    confirmation = completed["completion"]
    goal = kernel.task(task["id"])["goal_state"]
    assert confirmation["goal_revision"] == goal["revision"]
    assert confirmation["goal_ref"] == goal["artifact_ref"]
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["user_acceptance"] == "approved"
    action = kernel.create_integration_action(delivery["id"])
    assert kernel.task(task["id"])["status"] == "completed"
    assert kernel.respond(action["id"], False, delivery["commit"])["state"] == "rejected"
    assert kernel.task(task["id"])["completed_at"] == completed["completed_at"]
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["user_acceptance"] == "approved"
    pending = kernel.create_integration_action(delivery["id"])
    assert pending["id"] == action["id"] and pending["state"] == "pending"
    assert kernel.respond(action["id"], True, delivery["commit"])["state"] == "executed"
    assert kernel.task(task["id"])["status"] == "completed"
    assert kernel.task(task["id"])["completion"] == confirmation
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == delivery["commit"]


def test_declining_integration_does_not_reject_the_task_delivery(kernel, task):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    kernel.respond(action["id"], False, delivery["commit"])
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["user_acceptance"] == "pending"
    assert kernel.complete(task["id"])["status"] == "completed"
    event = next(row for row in kernel.store.events(task["id"]) if row["kind"] == "task.completed")
    assert event["payload"]["deliverable_id"] == delivery["id"]
    assert event["payload"]["goal_ref"]


def test_uncertain_action_is_not_blindly_retried(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    with kernel.store.transaction():
        kernel.store.patch("human_actions", action["id"], state="executing")
    kernel.recover()
    assert kernel.respond(action["id"], True, action["commit"])["state"] == "needs_reconciliation"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == task["base_commit"]


def test_reconciliation_of_old_action_does_not_replace_latest_instruction(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="changed\n")
    action = kernel.create_integration_action(delivery["id"])
    with kernel.store.transaction():
        kernel.store.patch("human_actions", action["id"], state="needs_reconciliation")
    project = kernel.store.get("projects", task["project_id"])
    kernel.workspaces.integrate(project, action)
    current = kernel.new_message(task["id"], "现在的要求", "newer")
    kernel.recover()
    after = kernel.task(task["id"])
    assert after["epoch"] == current["epoch"] == 2
    assert after["status"] == current["status"]
    assert after["current_deliverable_id"] is None
    assert kernel.store.get("human_actions", action["id"])["state"] == "executed"


def test_two_real_worktrees_conflict_preserves_primary(kernel, task, repo):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    owner_workspace = start_run(kernel, owner)
    delegation = kernel.delegate(
        owner["id"],
        {
            "request_id": "write",
            "objective": "second change",
            "target_profile": "codex-local",
            "workspace_mode": "isolated_write",
        },
    )
    worker = kernel.store.get("runs", delegation["worker_run_id"])
    worker_workspace = start_run(kernel, worker)
    assert owner_workspace["path"] != worker_workspace["path"]
    (Path(owner_workspace["path"]) / "counter.py").write_text("owner change\n")
    kernel.workspaces.checkpoint(owner_workspace)
    (Path(worker_workspace["path"]) / "counter.py").write_text("worker change\n")
    candidate = kernel.workspaces.checkpoint(worker_workspace)
    result = kernel.workspaces.apply_candidate(owner_workspace, candidate["commit"])
    assert result["state"] == "conflict"
    assert result["files"] == ["counter.py"]
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == task["base_commit"]
    assert "<<<<<<<" in (Path(owner_workspace["path"]) / "counter.py").read_text()


def test_readonly_checkpoint_detects_any_write(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "read", "codex-local", workspace_mode="read_only")
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    (Path(workspace["path"]) / "counter.py").write_text("modified")
    with pytest.raises(DomainError, match="只读"):
        kernel.workspaces.checkpoint(workspace)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox is required")
def test_actual_test_sandbox_denies_home_reads_and_project_baseline_is_immutable(kernel, task):
    delivery, _, workspace = deliver(kernel, task)
    with tempfile.NamedTemporaryFile(prefix="plypath-harmless-probe-", dir=Path.home(), mode="w") as probe:
        probe.write("a harmless boundary marker")
        probe.flush()
        command = [
            "/bin/sh",
            "-c",
            'if cat "$1" >/dev/null 2>&1; then exit 9; fi; printf checked',
            "sh",
            probe.name,
        ]
        result = isolated_check(workspace, command)
    assert result["status"] == "passed", result
    assert "checked" in result["output"]
    assert git(workspace["path"], "rev-parse", "HEAD").stdout.strip() == delivery["commit"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox is required")
def test_real_command_evidence_is_bound_to_exact_delivery(kernel, task):
    delivery, _, _ = deliver(kernel, task)
    evidence = kernel.check(delivery["id"], ["/bin/sh", "-c", "test -f counter.py"])
    assert evidence["source"] == "local_process"
    assert evidence["exit_code"] == 0
    assert evidence["project_commit"] == delivery["commit"]
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["tests"] == "passed"


def test_artifact_traversal_is_rejected(kernel):
    with pytest.raises(DomainError):
        kernel.artifacts.resolve("../../etc/passwd")


def test_required_integration_cannot_be_replaced_by_complete(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "change", "codex-local", require_integration=True)
    deliver(kernel, task, content="changed\n")
    with pytest.raises(DomainError, match="尚未集成"):
        kernel.complete(task["id"])


def test_task_can_continue_after_an_accepted_milestone(kernel, task, repo):
    first, _, _ = deliver(kernel, task, content="first milestone\n")
    action = kernel.create_integration_action(first["id"])
    kernel.respond(action["id"], True, first["commit"])
    kernel.new_message(task["id"], "继续下一项", "milestone-two")
    second, _, _ = deliver(kernel, task, filename="README.md", content="second milestone\n")
    assert second["base_commit"] == first["commit"]
    assert second["changed_files"] == ["README.md"]
    second_action = kernel.create_integration_action(second["id"])
    assert second_action["expected_head"] == first["commit"]
    assert kernel.respond(second_action["id"], True, second["commit"])["state"] == "executed"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == second["commit"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox is required")
def test_broken_baseline_is_distinct_from_a_passing_targeted_check(kernel, task):
    delivery, _, _ = deliver(kernel, task, content="def increment(value):\n    return value + 2\n")
    evidence = kernel.check(
        delivery["id"], ["/usr/bin/grep", "-q", "+ 2", "counter.py"], compare_baseline=True
    )
    assert evidence["state"] == "passed"
    verification = kernel.store.get("deliverables", delivery["id"])["verification"]
    assert verification["tests"] == "passed"
    assert verification["baseline"] == "baseline_broken"
    original = kernel.store.get("evidence", verification["baseline_evidence_id"])
    assert original["exit_code"] == 1
    assert original["project_commit"] == task["base_commit"]
