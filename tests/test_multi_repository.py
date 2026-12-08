"""Real Git/filesystem/subprocess checks. No provider inference is used."""

import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plypath.adapters import NativeAdapter
from plypath.api import create_app
from plypath.context import compile_context
from plypath.domain import DomainError
from plypath.runtime import Runner
from plypath.workspace import git, repository_version

from .conftest import start_run


@pytest.fixture
def services(tmp_path):
    root = tmp_path / "services"
    root.mkdir()
    for name in ("accounts", "orders"):
        repo = root / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.invalid")
        (repo / "version.txt").write_text("1\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "baseline")
    return root


@pytest.fixture
def group_task(kernel, services):
    project = kernel.register_project(str(services), "Microservices")
    return kernel.create_task(project["id"], "跨服务升级协议", "codex-local", max_runs=8)


def group_delivery(kernel, task, names=("accounts", "orders"), value="2\n"):
    run = next(run for run in kernel.store.list("runs", task_id=task["id"]) if run["state"] == "queued")
    workspace = start_run(kernel, run)
    for name in names:
        (Path(workspace["path"]) / name / "version.txt").write_text(value)
    kernel.set_run_state(run["id"], "succeeded")
    delivery = kernel.publish(run["id"], "同一任务更新两个服务。")
    kernel.release_workspace(run["id"])
    return delivery, run, workspace


def test_parent_registers_one_project_with_explicit_repository_scope(kernel, services):
    paths = [str(services / name) for name in ("orders", "accounts")]
    project = kernel.register_project(str(services), "Microservices", paths)
    assert project["kind"] == "multi_repository"
    assert project["root_path"] == str(services)
    assert len(project["repositories"]) == 2
    assert len(kernel.store.list("projects")) == 1
    assert not (services / ".git").exists()
    assert kernel.register_project(str(services), repository_paths=paths)["id"] == project["id"]
    with pytest.raises(DomainError, match="范围"):
        kernel.register_project(str(services), repository_paths=paths[:1])
    with pytest.raises(DomainError, match="有效仓库"):
        kernel.register_project(str(services), repository_paths=[str(services.parent)])


def test_registered_individual_service_can_also_belong_to_a_project(kernel, services):
    individual = kernel.register_project(str(services / "accounts"))
    group = kernel.register_project(str(services))
    assert len(kernel.store.list("projects")) == 2
    assert individual["id"] != group["id"]
    assert len(group["repositories"]) == 2


def test_collection_inside_another_git_repository_is_not_mistaken_for_its_parent(kernel, repo):
    collection = repo / "saved-worktrees"
    collection.mkdir()
    for name in ("accounts", "orders"):
        git(repo, "worktree", "add", "-b", f"nested-{name}", str(collection / name), "HEAD")
    result = kernel.discover_projects(str(collection))
    assert result["kind"] == "collection" and len(result["repositories"]) == 2
    project = kernel.register_project(str(collection))
    assert project["root_path"] == str(collection)
    assert len(project["repositories"]) == 2


def test_group_api_preserves_single_repository_api(tmp_path, services):
    app = create_app(tmp_path / "api", run_agents=False)
    with TestClient(app, headers={"X-Plypath-Request": "1"}) as client:
        result = client.post("/api/projects", json={"path": str(services)})
        assert result.status_code == 201, result.text
        project = result.json()
        assert len(client.get("/api/projects").json()) == 1
        task = client.post(
            "/api/tasks",
            json={
                "project_id": project["id"],
                "goal": "跨服务修改",
                "request_id": "one",
            },
        ).json()
        assert len(task["repositories"]) == 2
        assert client.get("/api/health").json()["interface_protocol"] == 7
        assert client.get("/").headers["Cache-Control"] == "no-store"


def test_group_delivery_contains_exact_commits_and_prefixed_diffs(kernel, group_task, services):
    delivery, _, workspace = group_delivery(kernel, group_task)
    assert len(workspace["repositories"]) == len(delivery["repositories"]) == 2
    assert delivery["commit"] == repository_version(delivery["repositories"])
    assert delivery["changed_files"] == ["accounts/version.txt", "orders/version.txt"]
    diff = kernel.artifacts.resolve(delivery["diff_ref"]).read_text()
    assert "diff --git a/accounts/version.txt b/accounts/version.txt" in diff
    assert "diff --git a/orders/version.txt b/orders/version.txt" in diff
    for member in delivery["repositories"]:
        assert git(member["path"], "rev-parse", "HEAD").stdout.strip() == member["commit"]
        assert (services / member["name"] / "version.txt").read_text() == "1\n"
    snapshot = kernel.snapshot(group_task["id"])
    assert snapshot["project"]["repositories"] == group_task["repositories"]
    assert snapshot["artifacts"][0]["repositories"] == delivery["repositories"]


def test_approval_integrates_all_members_and_can_continue_next_milestone(kernel, group_task, services):
    first, _, _ = group_delivery(kernel, group_task)
    action = kernel.create_integration_action(first["id"])
    assert len(action["repositories"]) == 2
    assert first["repositories"][0]["commit"] in action["manual_command"]
    with pytest.raises(DomainError, match="版本不一致"):
        kernel.respond(action["id"], True, "0" * 64)
    assert kernel.respond(action["id"], True, first["commit"])["state"] == "executed"
    assert kernel.respond(action["id"], True, first["commit"])["state"] == "executed"
    for name in ("accounts", "orders"):
        assert (services / name / "version.txt").read_text() == "2\n"
        assert git(services / name, "rev-list", "--count", "HEAD").stdout.strip() == "2"
    kernel.new_message(group_task["id"], "继续订单服务", "milestone-two")
    second, _, _ = group_delivery(kernel, group_task, names=("orders",), value="3\n")
    assert second["base_commit"] == first["commit"]
    assert second["changed_files"] == ["orders/version.txt"]
    action = kernel.create_integration_action(second["id"])
    assert kernel.respond(action["id"], True, second["commit"])["state"] == "executed"
    assert (services / "accounts/version.txt").read_text() == "2\n"
    assert (services / "orders/version.txt").read_text() == "3\n"


@pytest.mark.parametrize("change", ["dirty", "branch", "head"])
def test_all_targets_are_checked_before_any_merge(kernel, group_task, services, change):
    delivery, _, _ = group_delivery(kernel, group_task)
    action = kernel.create_integration_action(delivery["id"])
    target = services / "orders"
    if change == "dirty":
        (target / "user.txt").write_text("uncommitted")
    elif change == "branch":
        git(target, "checkout", "-b", "other")
    else:
        (target / "user.txt").write_text("new commit")
        git(target, "add", ".")
        git(target, "commit", "-m", "user commit")
    result = kernel.respond(action["id"], True, action["commit"])
    assert result["state"] == "needs_manual_resolution"
    assert "orders" in result["message"]
    assert (services / "accounts/version.txt").read_text() == "1\n"


def test_partial_merge_is_durable_and_explicit_retry_skips_applied_repo(
    kernel, group_task, services, monkeypatch
):
    delivery, _, _ = group_delivery(kernel, group_task)
    action = kernel.create_integration_action(delivery["id"])
    real_integrate = kernel.workspaces.integrate

    def interrupted(project, current_action, progress=None):
        if project["root_path"] == str(services / "orders"):
            raise DomainError("fixture_interrupt", "second merge interrupted")
        return real_integrate(project, current_action, progress=progress)

    monkeypatch.setattr(kernel.workspaces, "integrate", interrupted)
    result = kernel.respond(action["id"], True, action["commit"])
    assert result["state"] == "needs_reconciliation"
    assert [item["state"] for item in result["repositories"]] == ["integrated", "pending"]
    assert (services / "accounts/version.txt").read_text() == "2\n"
    assert (services / "orders/version.txt").read_text() == "1\n"
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["integration"] == "partial"
    kernel.recover()
    assert kernel.store.get("human_actions", action["id"])["state"] == "needs_reconciliation"
    # No implicit side-effect retries on recovery or repeated approval.
    assert kernel.respond(action["id"], True, action["commit"])["state"] == "needs_reconciliation"
    monkeypatch.setattr(kernel.workspaces, "integrate", real_integrate)
    result = kernel.respond(action["id"], True, action["commit"], retry=True)
    assert result["state"] == "executed"
    assert all(item["state"] == "integrated" for item in result["repositories"])
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["integration"] == "integrated"


def test_stale_group_confirmation_cannot_be_retried(kernel, group_task):
    delivery, _, _ = group_delivery(kernel, group_task)
    action = kernel.create_integration_action(delivery["id"])
    kernel.new_message(group_task["id"], "换个要求", "newer")
    with pytest.raises(DomainError, match="过期"):
        kernel.respond(action["id"], True, action["commit"], retry=True)


def test_recovery_recognizes_all_commits_without_replaying_merges(kernel, group_task, services):
    delivery, _, _ = group_delivery(kernel, group_task)
    action = kernel.create_integration_action(delivery["id"])
    project = kernel.store.get("projects", group_task["project_id"])
    with kernel.store.transaction():
        kernel.store.patch("human_actions", action["id"], state="executing")
    kernel.workspaces.integrate(project, action)
    kernel.recover()
    assert kernel.store.get("human_actions", action["id"])["state"] == "executed"
    assert kernel.store.get("deliverables", delivery["id"])["verification"]["integration"] == "integrated"
    assert all(
        git(services / name, "rev-list", "--count", "HEAD").stdout.strip() == "2"
        for name in ("accounts", "orders")
    )


def test_readonly_and_unversioned_group_changes_cannot_be_published(kernel, group_task):
    run = kernel.store.list("runs", task_id=group_task["id"])[0]
    workspace = start_run(kernel, run)
    root = Path(workspace["path"])
    (root / "unowned.py").write_text("print('must not be silently omitted')")
    with pytest.raises(DomainError, match="未归属仓库"):
        kernel.workspaces.checkpoint(workspace)
    (root / "unowned.py").unlink()
    readonly = {
        **workspace,
        "repositories": [{**member, "workspace_mode": "read_only"} for member in workspace["repositories"]],
    }
    (root / "orders/version.txt").write_text("unauthorized change")
    with pytest.raises(DomainError, match="只读"):
        kernel.workspaces.checkpoint(readonly)


def test_failed_workspace_allocation_cleans_only_new_group_worktrees(
    kernel, group_task, services, monkeypatch
):
    from plypath import workspace as module

    real_git = module.git

    def failing_git(root, *args, **kwargs):
        if str(root) == str(services / "orders") and args[:2] == ("worktree", "add"):
            raise DomainError("fixture_failure", "second worktree failed")
        return real_git(root, *args, **kwargs)

    monkeypatch.setattr(module, "git", failing_git)
    run = kernel.store.list("runs", task_id=group_task["id"])[0]
    with pytest.raises(DomainError, match="second worktree"):
        kernel.claim_workspace(run["id"])
    assert list(kernel.workspaces.root.iterdir()) == []
    assert len(kernel.store.list("worktrees")) == 0
    assert git(services / "accounts", "worktree", "list", "--porcelain").stdout.count("worktree ") == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS isolation required")
def test_cross_service_test_exports_exact_member_versions_and_baselines(kernel, group_task):
    delivery, _, workspace = group_delivery(kernel, group_task)
    evidence = kernel.check(
        delivery["id"],
        [
            "/bin/sh",
            "-c",
            'test "$(cat accounts/version.txt)" = 2 && test "$(cat orders/version.txt)" = 2',
        ],
        compare_baseline=True,
    )
    assert evidence["state"] == "passed"
    verification = kernel.store.get("deliverables", delivery["id"])["verification"]
    assert verification["baseline"] == "baseline_broken"
    assert verification["tests"] == "passed"
    (Path(workspace["path"]) / "orders/version.txt").write_text("new version")
    kernel.workspaces.checkpoint(workspace)
    historical = kernel.check(delivery["id"], ["/bin/sh", "-c", 'test "$(cat orders/version.txt)" = 2'])
    assert historical["state"] == "passed"
    assert historical["project_commit"] == delivery["commit"]


def test_collaborators_have_separate_complete_scopes_and_resume_context(kernel, group_task):
    owner = kernel.store.list("runs", task_id=group_task["id"])[0]
    owner_workspace = start_run(kernel, owner)
    delegation = kernel.delegate(
        owner["id"],
        {
            "request_id": "child",
            "objective": "跨服务检查",
            "target_profile": "codex-local",
            "workspace_mode": "isolated_write",
        },
    )
    worker = kernel.store.get("runs", delegation["worker_run_id"])
    worker_workspace = start_run(kernel, worker)
    assert len(worker_workspace["repositories"]) == 2
    for member in worker_workspace["repositories"]:
        (Path(member["path"]) / "version.txt").write_text("worker\n")
        assert (Path(owner_workspace["path"]) / member["name"] / "version.txt").read_text() == "1\n"
    prompt, _ = compile_context(kernel, {**kernel.store.get("runs", worker["id"]), "session_ref": "existing"})
    assert "多仓库任务" in prompt
    assert all(member["path"] in prompt for member in worker_workspace["repositories"])


def test_collaboration_result_adopts_real_member_commits_into_owner_workspace(kernel, group_task, services):
    owner = kernel.store.list("runs", task_id=group_task["id"])[0]
    owner_workspace = start_run(kernel, owner)
    delegation = kernel.delegate(
        owner["id"],
        {
            "request_id": "cross-service-work",
            "objective": "更新两个服务",
            "target_profile": "codex-local",
            "workspace_mode": "isolated_write",
        },
    )
    worker = kernel.store.get("runs", delegation["worker_run_id"])
    worker_workspace = start_run(kernel, worker)
    for member in worker_workspace["repositories"]:
        (Path(member["path"]) / "version.txt").write_text("3\n")
    kernel.set_run_state(worker["id"], "succeeded")
    candidate = kernel.publish(worker["id"], "两个服务的修改已提交")
    kernel.release_workspace(worker["id"])
    with kernel.store.transaction():
        kernel.store.patch("delegations", delegation["id"], state="returned", deliverable_id=candidate["id"])
    result = kernel.result(owner["id"], delegation["id"])
    commits = {member["name"]: member["commit"] for member in result["deliverable"]["repositories"]}
    for member in owner_workspace["repositories"]:
        applied = kernel.workspaces.apply_candidate(member, commits[member["name"]])
        assert applied["state"] == "integrated"
    kernel.result(owner["id"], delegation["id"], "adopted", "核对并逐仓库采纳真实提交")
    kernel.set_run_state(owner["id"], "succeeded")
    delivery = kernel.publish(owner["id"], "已整合两个服务的协作成果")
    kernel.release_workspace(owner["id"])
    assert delivery["changed_files"] == ["accounts/version.txt", "orders/version.txt"]
    assert kernel.task(group_task["id"])["current_deliverable_id"] == delivery["id"]
    assert all((services / name / "version.txt").read_text() == "1\n" for name in ("accounts", "orders"))


@pytest.mark.parametrize("adapter", ["codex_cli", "deepseek_harness"])
@pytest.mark.parametrize("mode", ["read_only", "isolated_write"])
def test_native_group_launch_preserves_sandbox_and_grants_only_member_git_metadata(
    kernel,
    group_task,
    services,
    tmp_path,
    monkeypatch,
    adapter,
    mode,
):
    run = kernel.store.list("runs", task_id=group_task["id"])[0]
    workspace = start_run(kernel, run)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setattr(
        "plypath.adapters.deepseek.native_model",
        lambda: {
            "provider": "deepseek-account",
            "model": "deepseek-flash",
        },
    )
    argv, _ = NativeAdapter(adapter).command(
        {"executable": "fixture"},
        {
            "cwd": workspace["path"],
            "repository_paths": [member["path"] for member in workspace["repositories"]],
            "workspace_mode": mode,
            "runtime_config_path": str(tmp_path / "runtime.yml"),
        },
    )
    assert "danger-full-access" not in argv
    if adapter == "codex_cli":
        assert "--skip-git-repo-check" in argv
    directories = {argv[index + 1] for index, value in enumerate(argv) if value == "--add-dir"}
    expected = {str(services / name / ".git") for name in ("accounts", "orders")}
    assert directories == (expected if mode == "isolated_write" else set())


def test_runner_executes_one_native_process_across_both_repositories(
    kernel, group_task, services, monkeypatch
):
    async def probe(self, profile):
        return dict(
            availability="available", version="fixture", account_mode="subscription", resume="advertised"
        )

    def command(self, profile, request):
        assert len(request["repository_paths"]) == 2
        script = """import json, sys
from pathlib import Path
prompt = sys.stdin.read()
assert '多仓库任务' in prompt
for name in ('accounts', 'orders'):
    (Path(name) / 'version.txt').write_text('2\\n')
print(json.dumps({'type': 'item.completed', 'item': {'id': 'i', 'type': 'agent_message', 'text': 'both services updated'}}))
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 1, 'output_tokens': 1}}))
"""
        return [sys.executable, "-c", script], {}

    monkeypatch.setattr(NativeAdapter, "probe", probe)
    monkeypatch.setattr(NativeAdapter, "command", command)

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(150):
                task = kernel.task(group_task["id"])
                if task["current_deliverable_id"]:
                    break
                await asyncio.sleep(0.05)
            assert task["status"] == "delivered", kernel.store.list("runs")
            delivery = kernel.store.get("deliverables", task["current_deliverable_id"])
            assert len(delivery["repositories"]) == 2
            assert len(delivery["changed_files"]) == 2
            assert len(kernel.store.list("runs", task_id=task["id"])) == 1
            assert all(
                (services / name / "version.txt").read_text() == "1\n" for name in ("accounts", "orders")
            )
        finally:
            await runner.stop()

    asyncio.run(scenario())
