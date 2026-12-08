"""Acceptance regressions for handoff, immutable documents and owned Git cleanup."""
import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plypath import diffs, git_hooks, remote_push, workspace_state
from plypath.api import create_app
from plypath.connections import session_binding
from plypath.context import compile_context
from plypath.domain import DomainError
from plypath.execution_options import repair_implicit_owner
from plypath.workspace import git

from .conftest import deliver, start_run


def test_owner_switch_is_persistent_and_explicit_one_turn_restores_default(kernel, task):
    kernel.new_message(task["id"], "换 DeepSeek", "choose", execution_options={"owner_profile_id":"deepseek-local"})
    chosen = kernel.store.list("runs", task_id=task["id"])[-1]
    assert chosen["profile_id"] == "deepseek-local" and chosen["execution_scope"] == "task"
    kernel.new_message(task["id"], "接着做", "continue")
    assert kernel.store.list("runs", task_id=task["id"])[-1]["profile_id"] == "deepseek-local"
    kernel.new_message(task["id"], "本轮 Codex", "temporary", execution_options={"owner_profile_id":"codex-local", "scope":"this_turn"})
    assert kernel.store.list("runs", task_id=task["id"])[-1]["profile_id"] == "codex-local"
    kernel.new_message(task["id"], "回到任务默认", "default")
    assert kernel.store.list("runs", task_id=task["id"])[-1]["profile_id"] == "deepseek-local"


@pytest.mark.parametrize("explicit_scope", [False, True])
def test_legacy_implicit_owner_switch_is_repaired_without_reinterpreting_explicit_scope(kernel, task, explicit_scope):
    original = kernel.task(task["id"]).get("default_execution_options") or {"owner_profile_id":"codex-local"}
    options = {"owner_profile_id":"deepseek-local"}
    if explicit_scope:
        options["scope"] = "this_turn"
    kernel.new_message(task["id"], "交给 DeepSeek", "switch", execution_options=options)
    count = len(kernel.store.list("runs", task_id=task["id"]))
    with kernel.store.transaction():
        old = kernel.store.patch("tasks", task["id"], default_execution_options=original, owner_inheritance_version=0)
        message_before = kernel.store.list("messages", task_id=task["id"])[-1]
        repair_implicit_owner(kernel.store, old)
    result = kernel.task(task["id"])
    assert result["default_execution_options"]["owner_profile_id"] == ("codex-local" if explicit_scope else "deepseek-local")
    assert kernel.store.list("messages", task_id=task["id"])[-1] == message_before
    assert len(kernel.store.list("runs", task_id=task["id"])) == count


def test_returning_to_another_owner_uses_current_task_snapshot_not_old_private_session(kernel, task):
    delivery, first, workspace = deliver(kernel, task, content="owner A saved code\n")
    with kernel.store.transaction():
        kernel.store.patch("runs", first["id"], session_ref="private-A")
    kernel.new_message(task["id"], "换 DeepSeek", "B", execution_options={"owner_profile_id":"deepseek-local"})
    second = kernel.store.list("runs", task_id=task["id"])[-1]
    assert second["worktree_id"] == workspace["id"] and second["session_ref"] is None
    start_run(kernel, second)
    with kernel.store.transaction():
        kernel.store.patch("runs", second["id"], session_ref="private-B")
    kernel.set_run_state(second["id"], "succeeded")
    output = kernel.publish(second["id"], "B has additional findings")
    kernel.release_workspace(second["id"])
    kernel.new_message(task["id"], "再换 Codex", "A-again", execution_options={"owner_profile_id":"codex-local"})
    current = kernel.store.list("runs", task_id=task["id"])[-1]
    assert current["session_ref"] is None
    context, _ = compile_context(kernel, current)
    assert delivery["summary_ref"] in context and output["summary_ref"] in context
    assert "private-B" not in context


def test_document_versions_and_round_changes_remain_immutable_when_workspace_moves(tmp_path, repo):
    with TestClient(create_app(tmp_path/"api", run_agents=False), headers={"X-Plypath-Request":"1"}) as client:
        kernel = client.app.state.kernel
        project = kernel.register_project(str(repo))
        task = kernel.create_task(project["id"], "文档交付", "codex-local", max_runs=8)
        first, _, workspace = deliver(kernel, task, filename="说明 文档.md", content="# 第一版\n\n完整原文\n")
        kernel.new_message(task["id"], "更新文档", "second")
        second, _, _ = deliver(kernel, kernel.task(task["id"]), filename="说明 文档.md", content="# 第二版\n\n另一份原文\n")
        file = client.get(f"/api/deliverables/{first['id']}/diff?scope=cumulative").json()["files"][0]
        assert file["document"] and file["repository"] == project["name"]
        response = client.get(f"/api/deliverables/{first['id']}/documents/{file['id']}")
        assert response.content == "# 第一版\n\n完整原文\n".encode()
        assert "filename*=UTF-8''" in response.headers["content-disposition"]
        before = client.get(f"/api/deliverables/{second['id']}/diff?scope=round&file_id=0").json()
        assert before["before"]["text"].startswith("# 第一版")
        assert before["after"]["text"].startswith("# 第二版")
        Path(workspace["path"], "说明 文档.md").write_text("移动中的工作区，不是历史交付")
        assert client.get(f"/api/deliverables/{first['id']}/documents/{file['id']}").content == response.content
        assert client.get(f"/api/deliverables/{first['id']}/documents/-1").status_code == 404
        assert client.get(f"/api/deliverables/{first['id']}/diff?scope=invalid").status_code == 422


def test_round_diff_includes_multiple_native_runs_of_same_user_turn(kernel, task):
    first, _, workspace = deliver(kernel, task, content="first\n")
    kernel.new_message(task["id"], "第二轮包含两个阶段", "second")
    second, _, _ = deliver(kernel, kernel.task(task["id"]), filename="one.py", content="stage-one\n")
    run = kernel.resume(task["id"], None, "same-turn")
    start_run(kernel, run)
    Path(workspace["path"], "two.py").write_text("stage-two\n")
    kernel.set_run_state(run["id"], "succeeded")
    third = kernel.publish(run["id"], "本轮两阶段均保存")
    kernel.release_workspace(run["id"])
    project = kernel.store.get("projects", task["project_id"])
    delta = diffs.comparison(kernel, third, "round")
    assert delta["base_commit"] == first["commit"] and delta["previous_epoch"] == 1
    assert {row["path"] for row in diffs.index(delta, project)} == {"one.py", "two.py"}
    assert second["epoch"] == third["epoch"]
    cumulative = diffs.comparison(kernel, third, "cumulative")
    assert {row["path"] for row in diffs.index(cumulative, project)} == {"counter.py", "one.py", "two.py"}


def test_new_worktree_is_detached_and_observes_agent_branch_changes(kernel, task, repo):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    assert workspace["branch"] is None
    assert git(repo, "for-each-ref", "refs/heads/plypath/").stdout == ""
    git(workspace["path"], "switch", "-c", "task-feature")
    kernel.set_run_state(run["id"], "succeeded")
    delivery = kernel.publish(run["id"], "保存现有版本")
    kernel.release_workspace(run["id"])
    assert delivery["branch"] == "task-feature"
    assert kernel.store.get("worktrees", workspace["id"])["branch"] == "task-feature"
    facts = workspace_state.task_facts(kernel, task["id"])
    assert facts["remote_status"] == "cached_only"
    assert facts["repositories"][0]["workspace"]["branch"] == "task-feature"
    assert facts["repositories"][0]["workspace_matches_delivery"] is True


def test_cleanup_requires_closed_adopted_clean_work_and_retains_historical_blobs(kernel, task, repo):
    delivery, _, workspace = deliver(kernel, task, filename="handoff.md", content="# 可持续读取\n")
    preview = workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])
    assert not preview["eligible"]
    action = kernel.create_integration_action(delivery["id"])
    kernel.respond(action["id"], True, delivery["commit"])
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["user_acceptance"] == "pending"
    kernel.complete(task["id"])
    preview = workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])
    assert preview["eligible"]
    Path(workspace["path"], "uncommitted.txt").write_text("must remain")
    with pytest.raises(DomainError, match="状态已改变"):
        workspace_state.cleanup(kernel, task["id"], workspace["id"], preview["fingerprint"])
    assert Path(workspace["path"], "uncommitted.txt").read_text() == "must remain"
    Path(workspace["path"], "uncommitted.txt").unlink()
    exclude = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").stdout.strip())
    exclude.write_text(exclude.read_text() + "\nprivate.cache\n")
    ignored = Path(workspace["path"], "private.cache")
    ignored.write_text("also preserve unversioned ignored material")
    assert not workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])["eligible"]
    assert ignored.is_file()
    ignored.unlink()
    preview = workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])
    assert workspace_state.cleanup(kernel, task["id"], workspace["id"], preview["fingerprint"])["state"] == "cleaned"
    assert not Path(workspace["path"]).exists()
    project = kernel.store.get("projects", task["project_id"])
    assert diffs.export_document(delivery, project, 0)[1] == "# 可持续读取\n".encode()
    historical = kernel.check(delivery["id"], ["/bin/sh", "-c", "test -f handoff.md"])
    assert historical["state"] == "passed" and historical["project_commit"] == delivery["commit"]
    kernel.new_message(task["id"], "继续已验收任务", "reopen")
    run = kernel.store.list("runs", task_id=task["id"])[-1]
    recreated = start_run(kernel, run)
    assert recreated["id"] != workspace["id"]
    assert Path(recreated["path"], "handoff.md").read_text() == "# 可持续读取\n"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == delivery["commit"]


def test_partially_removed_multi_repository_workspace_can_be_rechecked_and_cleaned(kernel, repo, tmp_path, monkeypatch):
    root = tmp_path/"services"
    root.mkdir()
    for name in ("service-a","service-b"):
        git(tmp_path, "clone", str(repo), str(root/name))
    project = kernel.register_project(str(root))
    task = kernel.create_task(project["id"], "整理已完成工作区", "codex-local")
    delivery, _, workspace = deliver(kernel, task)
    kernel.complete(task["id"])
    preview = workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])
    assert preview["eligible"]
    real_git = workspace_state.git
    fail = True

    def fail_second_once(path, *args, **options):
        nonlocal fail
        if args[:2] == ("worktree","remove") and args[2].endswith("service-b") and fail:
            fail = False
            raise DomainError("fixture_interruption","第二个仓库清理被中断")
        return real_git(path,*args,**options)

    monkeypatch.setattr(workspace_state,"git",fail_second_once)
    first = workspace_state.cleanup(kernel,task["id"],workspace["id"],preview["fingerprint"])
    assert first["state"] == "partial" and first["removed"] == ["service-a"]
    preview = workspace_state.cleanup_preview(kernel,task["id"],workspace["id"])
    assert preview["eligible"]
    assert workspace_state.cleanup(kernel,task["id"],workspace["id"],preview["fingerprint"])["state"] == "cleaned"
    assert (root/"service-a").is_dir() and (root/"service-b").is_dir()
    assert kernel.store.get("deliverables", delivery["id"])["commit"] == delivery["commit"]


def test_workspace_inventory_keeps_unknown_historical_branches_and_originals(kernel, task, repo):
    git(repo, "branch", "plypath/T-old-comparison/W-unknown", "HEAD")
    start_run(kernel, kernel.store.list("runs", task_id=task["id"])[0])
    listing = workspace_state.inventory(kernel, task["id"])
    assert listing["counts"] == {"this_task":1, "other_task":0, "historical":1}
    unknown = next(row for row in listing["entries"] if row["category"] == "historical")
    assert unknown["worktree_id"] is None
    assert git(repo, "show-ref", "--verify", "refs/heads/plypath/T-old-comparison/W-unknown").returncode == 0


@pytest.mark.parametrize("owned_branch", [False, True])
def test_cleanup_deletes_only_the_selected_workspace_owned_branch(kernel, task, repo, owned_branch):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    workspace = start_run(kernel, run)
    branch = f"plypath/{task['id']}/{workspace['id']}" if owned_branch else "plypath/T-other-task/W-other"
    git(workspace["path"], "switch", "-c", branch)
    kernel.set_run_state(run["id"], "succeeded")
    kernel.publish(run["id"], "无需改动，保留已有代码")
    kernel.release_workspace(run["id"])
    kernel.complete(task["id"])
    preview = workspace_state.cleanup_preview(kernel, task["id"], workspace["id"])
    assert preview["eligible"] and preview["repositories"][0]["remove_branch"] == owned_branch
    assert workspace_state.cleanup(kernel, task["id"], workspace["id"], preview["fingerprint"])["state"] == "cleaned"
    assert (git(repo, "show-ref", "--verify", "refs/heads/" + branch, check=False).returncode != 0) == owned_branch


def test_native_push_guard_preserves_local_hooks_and_prevents_unconfirmed_push(kernel, task, repo, tmp_path):
    remote = tmp_path/"remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    _, _, workspace = deliver(kernel, task, content="saved\n")
    hooks = tmp_path/"original-hooks"
    hooks.mkdir()
    marker = tmp_path/"original-hook-ran"
    hook = hooks/"post-commit"
    hook.write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
    hook.chmod(0o700)
    git(repo, "config", "core.hooksPath", str(hooks))
    common = git(repo,"rev-parse","--path-format=absolute","--git-common-dir").stdout.strip()
    environment = git_hooks.install(tmp_path/"guard", [workspace["path"]], os.environ.copy(), {str(Path(common).resolve()):["main"]})
    Path(workspace["path"], "local.py").write_text("still editable\n")
    git(workspace["path"], "add", ".")
    result = subprocess.run(["git", "-C", workspace["path"], "commit", "-m", "local"], env=environment, capture_output=True)
    assert result.returncode == 0 and marker.exists()
    old_head = git(repo,"rev-parse","refs/heads/main").stdout.strip()
    proposed = git(workspace["path"],"rev-parse","HEAD").stdout.strip()
    blocked = subprocess.run(["git","-C",workspace["path"],"update-ref","refs/heads/main",proposed,old_head],env=environment,capture_output=True)
    assert blocked.returncode != 0
    assert git(repo,"rev-parse","refs/heads/main").stdout.strip() == old_head
    result = subprocess.run(["git", "-C", workspace["path"], "push", "origin", "HEAD:refs/heads/main"], env=environment, capture_output=True)
    assert result.returncode != 0 and "交付页确认".encode() in result.stderr
    assert git(remote, "for-each-ref", "refs/heads/").stdout == ""


def test_confirmed_remote_push_and_recovery_are_distinct_from_local_merge(kernel, task, repo, tmp_path):
    remote = tmp_path/"remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    delivery, _, _ = deliver(kernel, task, content="new code\n")
    with pytest.raises(DomainError, match="本地目标"):
        remote_push.prepare(kernel, delivery["id"], "Project", "origin")
    local = kernel.create_integration_action(delivery["id"])
    kernel.respond(local["id"], True, delivery["commit"])
    prepared = remote_push.prepare(kernel, delivery["id"], "Project", "origin")
    assert git(remote, "for-each-ref", "refs/heads/").stdout == ""
    output = remote_push.respond(kernel, prepared["id"], True, prepared["commit"])
    assert output["state"] == "executed"
    assert git(remote, "rev-parse", "refs/heads/main").stdout.strip() == prepared["commit"]
    with kernel.store.transaction():
        kernel.store.patch("human_actions", output["id"], state="executing")
    kernel.recover()
    assert kernel.store.get("human_actions", output["id"])["state"] == "needs_reconciliation"
    assert remote_push.reconcile(kernel, output["id"])["state"] == "executed"
    assert kernel.task(task["id"])["status"] != "completed"


def test_account_session_binding_does_not_depend_on_ui_names(kernel, task):
    run = kernel.store.list("runs", task_id=task["id"])[0]
    binding = run["session_binding"]
    profile = run["profile_snapshot"]
    assert session_binding({**profile,"display_name":"renamed"}) == binding
    assert session_binding({**profile,"connection_snapshot":{**profile["connection_snapshot"],"generation":99}}) != binding
