from pathlib import Path

import pytest

from plypath.kernel import Kernel
from plypath.workspace import git


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "counter.py").write_text("def increment(value):\n    return value + 1\n")
    (root / "README.md").write_text("A real Git fixture, not live-agent acceptance.\n")
    git(root, "add", "--all")
    git(root, "commit", "-m", "baseline")
    return root


@pytest.fixture
def kernel(tmp_path):
    service = Kernel(tmp_path / "state")
    yield service
    service.store.close()


@pytest.fixture
def task(kernel, repo):
    project = kernel.register_project(str(repo), "Project")
    return kernel.create_task(project["id"], "修复并验证", "codex-local", max_runs=8)


def start_run(kernel, run):
    kernel.set_run_state(run["id"], "starting")
    workspace = kernel.claim_workspace(run["id"])
    kernel.set_run_state(run["id"], "running")
    with kernel.store.transaction():
        kernel.store.patch("tasks", run["task_id"], status="running")
    return workspace


def deliver(kernel, task, text="修改完成，但未执行测试", filename="counter.py", content=None):
    run = next(r for r in kernel.store.list("runs", task_id=task["id"]) if r["state"] == "queued")
    workspace = start_run(kernel, run)
    if content is not None:
        (Path(workspace["path"]) / filename).write_text(content)
    kernel.set_run_state(run["id"], "succeeded")
    delivery = kernel.publish(run["id"], text)
    kernel.release_workspace(run["id"])
    return delivery, run, workspace
