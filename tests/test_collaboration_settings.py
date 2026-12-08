"""Task-scoped preferences and native speed routing; no inference calls."""

import asyncio

import pytest

from plypath.adapters import NativeAdapter
from plypath.context import compile_context
from plypath.domain import DomainError
from plypath.runtime import Runner

from .conftest import start_run


def test_collaboration_settings_are_idempotent_and_owner_only_speed_is_snapshotted(kernel, repo):
    project = kernel.register_project(str(repo))
    options = dict(
        preferred_collaborator="deepseek-local",
        max_parallel_delegations=4,
        owner_speed="fast",
        allow_account_balance=True,
        max_runs=8,
        request_id="settings",
    )
    task = kernel.create_task(project["id"], "调查", "codex-local", **options)
    assert task["max_parallel"] == 5
    assert kernel.create_task(project["id"], "调查", "codex-local", **options)["id"] == task["id"]
    with pytest.raises(DomainError, match="不同任务"):
        kernel.create_task(project["id"], "调查", "codex-local", **{**options, "owner_speed": "standard"})
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    assert owner["speed_mode"] == "fast"
    start_run(kernel, owner)
    child = kernel.delegate(
        owner["id"], {"request_id": "worker", "objective": "取证", "target_profile": "deepseek-local"}
    )
    assert kernel.store.get("runs", child["worker_run_id"])["speed_mode"] == "native"
    prompt, _ = compile_context(kernel, kernel.store.get("runs", owner["id"]))
    assert "本任务优先协作者：deepseek-local" in prompt
    assert "为结果汇总留出预算" in prompt


def test_any_uses_preferred_collaborator_and_does_not_silently_substitute(kernel, repo):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(
        project["id"],
        "调查",
        "codex-local",
        preferred_collaborator="deepseek-local",
        allow_account_balance=True,
    )
    for profile_id in ("claude-local", "deepseek-local"):
        with kernel.store.transaction():
            kernel.store.patch(
                "agent_profiles",
                profile_id,
                capability={
                    "availability": "available",
                    "read_only": "native_sandbox",
                    "account_mode": "native_wallet" if profile_id == "deepseek-local" else "subscription",
                },
            )
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    child = kernel.delegate(
        owner["id"], {"request_id": "any-1", "objective": "取证", "target_profile": "any"}
    )
    assert child["target_profile"] == "deepseek-local"
    with kernel.store.transaction():
        kernel.store.patch("agent_profiles", "deepseek-local", enabled=False)
    with pytest.raises(DomainError, match="优先协作者"):
        kernel.delegate(owner["id"], {"request_id": "any-2", "objective": "取证", "target_profile": "any"})


@pytest.mark.parametrize(
    "speed,tier", [("native", None), ("standard", 'service_tier="default"'), ("fast", 'service_tier="fast"')]
)
def test_native_codex_speed_never_changes_model_effort_or_sandbox(speed, tier):
    argv, _ = NativeAdapter("codex_cli").command(
        {"executable": "codex", "model": "gpt-6.1-sol"}, {"workspace_mode": "read_only", "speed_mode": speed}
    )
    assert argv[:3] == ["codex", "--sandbox", "read-only"]
    assert argv[argv.index("--model") + 1] == "gpt-6.1-sol"
    assert (tier in argv) if tier else not any(arg.startswith("service_tier=") for arg in argv)
    assert ("features.fast_mode=true" in argv) == (speed == "fast")
    assert not any("reasoning_effort=" in arg or "dangerously-bypass" in arg for arg in argv)


def test_unverified_speed_for_other_providers_fails_before_queueing(kernel, repo):
    project = kernel.register_project(str(repo))
    with pytest.raises(DomainError, match="Codex"):
        kernel.create_task(project["id"], "调查", "deepseek-local", owner_speed="fast")
    assert kernel.store.list("tasks") == []


def test_explicit_model_reasoning_is_preserved_when_fast_is_selected():
    argv, _ = NativeAdapter("codex_cli").command(
        {"executable": "codex", "model": "gpt-6.1-sol", "reasoning_effort": "max"},
        {"workspace_mode": "read_only", "speed_mode": "fast"},
    )
    assert 'model_reasoning_effort="max"' in argv and 'service_tier="fast"' in argv


def test_native_proxy_inherits_os_settings_without_overriding_explicit_env(monkeypatch):
    from plypath.adapters.environment import native_environment

    monkeypatch.setattr("plypath.adapters.environment.sys.platform", "darwin")
    monkeypatch.setattr(
        "plypath.adapters.environment.getproxies",
        lambda: {
            "http": "http://127.0.0.1:7900",
            "https": "http://127.0.0.1:7900",
            "no": "localhost,127.0.0.1",
        },
    )
    monkeypatch.setenv("HTTP_PROXY", "http://explicit.invalid")
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    result = native_environment({"PLYPATH_RPC_TOKEN": "run-scoped"})
    assert result["HTTP_PROXY"] == "http://explicit.invalid"
    assert result["HTTPS_PROXY"] == "http://127.0.0.1:7900"
    assert result["PLYPATH_RPC_TOKEN"] == "run-scoped"


def test_resume_settings_update_future_runs_without_losing_scope(kernel, task):
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    kernel.set_run_state(owner["id"], "succeeded")
    kernel.release_workspace(owner["id"])
    options = dict(
        profile_id="codex-local",
        request_id="new-settings",
        max_runs=10,
        preferred_collaborator="deepseek-local",
        max_parallel_delegations=4,
        owner_speed="fast",
    )
    resumed = kernel.resume(task["id"], **options)
    assert kernel.resume(task["id"], **options)["id"] == resumed["id"]
    current = kernel.task(task["id"])
    assert current["max_parallel"] == 5 and current["max_parallel_delegations"] == 4
    assert current["project_id"] == task["project_id"]
    assert resumed["speed_mode"] == "fast"


def test_child_concurrency_limit_holds_even_when_owner_has_exited(kernel, repo, monkeypatch):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(
        project["id"], "parallel", "codex-local", max_runs=8, max_parallel=4, max_parallel_delegations=2
    )
    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    children = [
        kernel.delegate(
            owner["id"],
            {"request_id": f"child-{index}", "objective": "inspect", "target_profile": "codex-local"},
        )
        for index in range(3)
    ]
    kernel.set_run_state(owner["id"], "succeeded")
    kernel.release_workspace(owner["id"])

    async def scenario():
        runner = Runner(kernel)
        gate = asyncio.Event()

        async def execute(run_id):
            await gate.wait()

        monkeypatch.setattr(runner, "_execute", execute)
        try:
            await runner.tick()
            states = [kernel.store.get("runs", child["worker_run_id"])["state"] for child in children]
            assert states == ["starting", "starting", "queued"]
        finally:
            gate.set()
            await asyncio.gather(*runner.background.values())

    asyncio.run(scenario())
