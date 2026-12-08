"""User-facing review regressions backed by real Git, SQLite and process checks."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plypath import diffs
from plypath.api import create_app
from plypath.domain import DomainError
from plypath.workspace import git

from . import test_multi_repository as groups
from .conftest import deliver, start_run

services = groups.services
group_task = groups.group_task
group_delivery = groups.group_delivery


def commit(repo, filename, content):
    (repo / filename).write_text(content)
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "independent user change")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def test_last_selection_survives_process_restart_without_spawning_runs(tmp_path, repo):
    directory = tmp_path / "preferences"
    app = create_app(directory, run_agents=False)
    with TestClient(app, headers={"X-Plypath-Request": "1"}) as client:
        project = client.post("/api/projects", json={"path": str(repo)}).json()
        saved = {
            "project_id": project["id"],
            "workspace_mode": "read_only",
            "max_runs": 9,
            "allow_account_balance": True,
            "require_integration": True,
            "execution_options": {
                "owner_profile_id": "codex-local",
                "model": "gpt-6.1-terra",
                "reasoning_effort": "high",
                "owner_speed": "fast",
                "priority": "systemic",
                "collaborator_profiles": ["deepseek-local"],
                "collaborator_models": {"deepseek-local": "deepseek-flash"},
                "max_parallel_delegations": 3,
            },
        }
        assert client.put("/api/workspace/preferences", json={"new_task": saved}).status_code == 200
        client.put("/api/workspace/preferences", json={"density": "compact"})
        assert client.get("/api/tasks").json() == []
        assert (
            client.put(
                "/api/workspace/preferences", json={"new_task": {**saved, "max_runs": 999}}
            ).status_code
            == 422
        )
    with TestClient(create_app(directory, run_agents=False)) as client:
        value = client.get("/api/workspace/preferences").json()
        assert value["new_task"] == saved and value["density"] == "compact"
        assert client.get("/api/tasks").json() == []


def test_only_changed_repo_is_confirmed_and_unmodified_repo_is_never_touched(kernel, group_task, services):
    delivery, _, _ = group_delivery(kernel, group_task, names=("orders",))
    original = kernel.store.get("tasks", group_task["id"])
    # An unrelated repo can have local changes and even a different branch.
    git(services / "accounts", "checkout", "-b", "unrelated")
    (services / "accounts/local.txt").write_text("uncommitted unrelated work")
    action = kernel.create_integration_action(delivery["id"])
    assert [m["name"] for m in action["repositories"]] == ["orders"]
    assert action["commit"] == delivery["commit"]
    result = kernel.respond(action["id"], True, action["commit"])
    assert result["state"] == "executed"
    assert (services / "orders/version.txt").read_text() == "2\n"
    assert (services / "accounts/local.txt").read_text() == "uncommitted unrelated work"
    assert git(services / "accounts", "branch", "--show-current").stdout.strip() == "unrelated"
    before = next(m for m in original["repositories"] if m["name"] == "accounts")
    after = next(m for m in kernel.task(group_task["id"])["repositories"] if m["name"] == "accounts")
    assert before == after


def test_legacy_pending_confirmation_is_filtered_and_upgrades_without_new_delivery(kernel, group_task):
    delivery, _, _ = group_delivery(kernel, group_task, names=("orders",))
    legacy = kernel._create_integration_action(delivery["id"])
    assert len(legacy["repositories"]) == 2
    with TestClient(create_app(kernel.data_dir, run_agents=False)) as client:
        detail = client.get(f"/api/tasks/{group_task['id']}/workbench").json()
        assert [m["name"] for m in detail["human_actions"][0]["repositories"]] == ["orders"]
    action = kernel.prepare_integration_action(legacy["id"])
    assert action["id"] == legacy["id"] and action["commit"] == legacy["commit"]
    assert kernel.respond(action["id"], True, action["commit"])["state"] == "executed"


def test_divergent_clean_merge_is_prepared_without_switching_or_writing_target(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="engineering change\n")
    head = commit(repo, "README.md", "independent documentation\n")
    action = kernel.create_integration_action(delivery["id"])
    assert action["merge_state"] == "merged" and action["prepared_commit"] != delivery["commit"]
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == head
    assert (repo / "counter.py").read_text().startswith("def increment")
    kernel.respond(action["id"], True, action["commit"])
    assert (repo / "README.md").read_text() == "independent documentation\n"
    assert (repo / "counter.py").read_text() == "engineering change\n"


def test_conflict_editor_preserves_both_versions_until_explicit_approval(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="agent implementation\n")
    head = commit(repo, "counter.py", "user implementation\n")
    action = kernel.create_integration_action(delivery["id"])
    assert action["state"] == "needs_manual_resolution" and action["conflict_files"] == ["counter.py"]
    file = kernel.integration_conflict(action["id"], "", 0)
    assert (
        file["target"]["text"] == "user implementation\n"
        and file["delivery"]["text"] == "agent implementation\n"
    )
    with pytest.raises(DomainError, match="标记"):
        kernel.resolve_integration_conflict(
            action["id"], "", 0, action["preparation_id"], content=file["result"]
        )
    resolved = kernel.resolve_integration_conflict(
        action["id"], "", 0, action["preparation_id"], content="combined implementation\n"
    )
    assert resolved["state"] == "pending" and not resolved["conflict_files"]
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == head
    assert (repo / "counter.py").read_text() == "user implementation\n"
    with pytest.raises(DomainError, match="更新"):
        kernel.respond(action["id"], True, action["commit"], expected_preparation=action["preparation_id"])
    result = kernel.respond(
        action["id"], True, action["commit"], expected_preparation=resolved["preparation_id"]
    )
    assert result["state"] == "executed" and result["integrated_commit"] == resolved["prepared_commit"]
    assert (repo / "counter.py").read_text() == "combined implementation\n"
    assert kernel.task(task["id"])["status"] == "delivered"


def test_selected_test_branch_keeps_main_worktree_and_task_continuity(kernel, task, repo):
    git(repo, "branch", "test")
    delivery, _, _ = deliver(kernel, task, content="tested candidate\n")
    original = git(repo, "rev-parse", "HEAD").stdout.strip()
    action = kernel.create_integration_action(delivery["id"])
    assert "test" in kernel.integration_targets(action["id"])[0]["branches"]
    action = kernel.prepare_integration_action(action["id"], {"": "test"})
    result = kernel.respond(action["id"], True, delivery["commit"])
    assert result["state"] == "executed"
    assert git(repo, "branch", "--show-current").stdout.strip() == "main"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == original
    assert git(repo, "rev-parse", "test").stdout.strip() == action["prepared_commit"]
    assert kernel.task(task["id"])["target_branch"] == "test"
    assert kernel.task(task["id"])["status"] != "completed"
    kernel.new_message(task["id"], "follow up", "next")
    second, _, _ = deliver(kernel, task, content="follow-up candidate\n")
    second_action = kernel.create_integration_action(second["id"])
    assert second_action["target_branch"] == "test" and second_action["state"] == "pending"
    assert second["base_commit"] == action["prepared_commit"]


def test_target_branch_checked_out_elsewhere_is_protected_when_dirty(kernel, task, repo, tmp_path):
    git(repo, "branch", "test")
    target = tmp_path / "test-checkout"
    git(repo, "worktree", "add", str(target), "test")
    (target / "README.md").write_text("local changes")
    delivery, _, _ = deliver(kernel, task, content="candidate\n")
    action = kernel.create_integration_action(delivery["id"])
    blocked = kernel.prepare_integration_action(action["id"], {"": "test"})
    assert blocked["state"] == "needs_manual_resolution" and blocked["error"] == "dirty_target"
    assert (target / "README.md").read_text() == "local changes"


def test_prepared_head_changes_require_new_confirmation(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="candidate\n")
    action = kernel.create_integration_action(delivery["id"])
    changed = commit(repo, "README.md", "later edit\n")
    blocked = kernel.respond(action["id"], True, action["commit"])
    assert blocked["state"] == "needs_manual_resolution" and blocked["error"] == "target_moved"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == changed
    refreshed = kernel.prepare_integration_action(action["id"])
    assert refreshed["expected_head"] == changed and refreshed["merge_state"] == "merged"
    assert (
        kernel.respond(
            action["id"], True, action["commit"], expected_preparation=refreshed["preparation_id"]
        )["state"]
        == "executed"
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="actual macOS sandbox")
def test_merge_result_check_binds_exact_candidate_and_does_not_mark_task_complete(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="verified merged candidate\n")
    commit(repo, "README.md", "another branch change\n")
    action = kernel.create_integration_action(delivery["id"])
    result = kernel.check_integration(action["id"], ["/usr/bin/grep", "-q", "verified", "counter.py"])
    assert result["status"] == "passed" and result["commits"][""] == action["prepared_commit"]
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["tests"] == "not_run"
    assert kernel.task(task["id"])["status"] == "waiting_human"
    assert kernel.prepare_integration_action(action["id"])["validation"] is None


def test_diff_reads_immutable_before_after_and_http_cache(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="new implementation\n")
    with TestClient(create_app(kernel.data_dir, run_agents=False)) as client:
        endpoint = f"/api/deliverables/{delivery['id']}/diff"
        first = client.get(endpoint)
        assert first.status_code == 200 and first.json()["files"][0]["path"] == "counter.py"
        assert client.get(endpoint, headers={"If-None-Match": first.headers["etag"]}).status_code == 304
        value = client.get(endpoint + "?file_id=0").json()
        assert value["before"]["text"] == "def increment(value):\n    return value + 1\n"
        assert value["after"]["text"] == "new implementation\n"
        commit(repo, "counter.py", "unrelated moving HEAD\n")
        assert client.get(endpoint + "?file_id=0").json() == value
        assert client.get(endpoint + "?file_id=500").status_code == 404


def test_diff_handles_unicode_spaces_rename_delete_binary_and_large_file(kernel, task, repo):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    path = Path(workspace["path"])
    (path / "README.md").rename(path / "设计 说明.md")
    (path / "counter.py").unlink()
    (path / "binary.bin").write_bytes(b"\0\xff\x80")
    (path / "huge.txt").write_text("x" * (diffs.MAX_TEXT_BYTES + 1))
    kernel.set_run_state(run["id"], "succeeded")
    delivery = kernel.publish(run["id"], "mixed files")
    project = kernel.store.get("projects", task["project_id"])
    files = diffs.manifest(delivery, project)["files"]
    values = {f["path"]: diffs.content(delivery, project, f["id"]) for f in files}
    assert values["设计 说明.md"]["status"] == "R"
    assert values["设计 说明.md"]["before"]["text"] == values["设计 说明.md"]["after"]["text"]
    assert values["counter.py"]["after"]["exists"] is False
    assert values["binary.bin"]["after"]["reason"] == "binary"
    assert values["huge.txt"]["after"]["reason"] == "large"


def test_new_merge_api_requires_the_displayed_preparation_token(kernel, task):
    delivery, _, _ = deliver(kernel, task, content="candidate\n")
    action = kernel.create_integration_action(delivery["id"])
    with TestClient(
        create_app(kernel.data_dir, run_agents=False), headers={"X-Plypath-Request": "1"}
    ) as client:
        endpoint = f"/api/actions/{action['id']}/respond"
        body = {"approve": True, "expected_commit": action["commit"]}
        assert client.post(endpoint, json=body).status_code == 409
        assert (
            client.post(endpoint, json={**body, "expected_preparation": action["preparation_id"]}).json()[
                "state"
            ]
            == "executed"
        )


def test_manual_resolution_is_retained_when_target_advances_again(kernel, task, repo):
    delivery, _, _ = deliver(kernel, task, content="delivery\n")
    commit(repo, "counter.py", "target\n")
    action = kernel.create_integration_action(delivery["id"])
    resolved = kernel.resolve_integration_conflict(
        action["id"], "", 0, action["preparation_id"], content="combined choice\n"
    )
    commit(repo, "README.md", "target moved after resolution\n")
    refreshed = kernel.prepare_integration_action(action["id"])
    assert refreshed["state"] == "pending" and refreshed["prepared_commit"] != resolved["prepared_commit"]
    result = kernel.respond(action["id"], True, action["commit"])
    assert result["state"] == "executed"
    assert (repo / "counter.py").read_text() == "combined choice\n"
    assert (repo / "README.md").read_text() == "target moved after resolution\n"
