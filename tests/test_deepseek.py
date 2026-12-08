"""Native-protocol contract checks; these do not call a model."""

import asyncio
import runpy
import sys
from pathlib import Path

import pytest

from plypath.adapters import NativeAdapter
from plypath.deepseek_config import Expression, dump_patch, load_patch
from plypath.domain import DomainError
from plypath.mcp_forward import resolve_definition
from plypath.runtime import Runner


def test_native_patch_preserves_expressions_without_executing(tmp_path):
    path = tmp_path / "native.yml"
    path.write_text("- id: example\n  config:\n    token: !!js process.env.RUN_TOKEN\n")
    rows = load_patch(path)
    assert rows[0]["config"]["token"] == Expression("tag:yaml.org,2002:js", "process.env.RUN_TOKEN")
    path.write_text(dump_patch(rows))
    assert load_patch(path) == rows


def test_mcp_forward_reuses_source_env_and_never_enables_disabled_server(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[mcp_servers.example]\ncommand="local-server"\nargs=["arg"]\n[mcp_servers.example.env]\nTOKEN="secret-source"\n[mcp_servers.off]\ncommand="off"\nenabled=false\n'
    )
    argv, env = resolve_definition(path, "example", {"PATH": "/bin", "TOKEN": "old"})
    assert argv == ["local-server", "arg"] and env["TOKEN"] == "secret-source"
    assert "secret-source" not in " ".join(argv)
    with pytest.raises(ValueError):
        resolve_definition(path, "off", {})


@pytest.mark.parametrize("frozen", [False, True])
def test_deepseek_command_uses_native_account_and_scoped_git_root(tmp_path, repo, monkeypatch, frozen):
    if frozen:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
    home = tmp_path / "dsh"
    desktop = home / "profiles/desktop/cordis.patch.yml"
    desktop.parent.mkdir(parents=True)
    configuration = (
        "- id: agent-default-model\n  config:\n    provider: deepseek-account\n    model: deepseek-flash\n"
        "    reasoningEffort: max\n"
    )
    desktop.write_text(configuration)
    monkeypatch.setenv("DSH_HOME", str(home))
    patch = tmp_path / "run.yml"
    argv, env = NativeAdapter("deepseek_harness").command(
        {"executable": "dsh", "model": "deepseek-pro" if frozen else None},
        {
            "cwd": str(repo),
            "runtime_config_path": str(patch),
            "workspace_mode": "isolated_write",
            "session_ref": "native-session",
            "bridge_env": {"PLYPATH_RPC_TOKEN": "run-secret"},
        },
    )
    assert argv[:5] == ["dsh", "--profile", "headless", "--patch", str(patch)]
    assert argv[-3:] == ["--session-id", "native-session", "-"]
    assert "--add-dir" in argv and str(repo / ".git") in argv
    assert "run-secret" not in patch.read_text() and "run-secret" not in " ".join(argv)
    assert "process.env.PLYPATH_RPC_TOKEN" in patch.read_text()
    assert env["PLYPATH_RPC_TOKEN"] == "run-secret"
    rows = load_patch(patch)
    assert all(row["disabled"] is False for row in rows[:3])
    assert rows[3]["config"]["provider"] == "deepseek-account"
    assert rows[3]["config"]["model"] == ("deepseek-pro" if frozen else "deepseek-flash")
    assert rows[3]["config"]["reasoningEffort"] == "max"
    assert desktop.read_text() == configuration
    assert {"id": "session-title-llm", "disabled": True} in rows
    inserted = next(row["insert"] for row in rows if "insert" in row)
    bridge = next(row["config"] for row in inserted if row.get("id") == "plypath-collaboration")
    assert bridge["command"] == sys.executable
    assert bridge["args"] == (
        ["--plypath-bridge"] if frozen else [str(Path(__file__).resolve().parents[1] / "plypath/bridge.py")]
    )


def test_deepseek_projection_accumulates_usage_and_requires_terminal_reason():
    adapter = NativeAdapter("deepseek_harness")
    for usage in (
        {"inputTokens": 12, "outputTokens": 2, "cacheReadTokens": 10},
        {"inputTokens": 20, "outputTokens": 3},
    ):
        adapter.normalize({"type": "status", "phase": "step_end", "usage": usage})
    events = adapter.normalize({"type": "final", "text": "lossless answer", "reason": {"kind": "completed"}})
    usage = next(e.payload for e in events if e.kind == "usage_reported")
    assert usage["input_tokens"] == 32 and usage["output_tokens"] == 5
    assert usage["cache_read_tokens"] is None and usage["reported_cost"] is None
    assert events[0].kind == "text_final"
    failed = NativeAdapter("deepseek_harness").normalize({"type": "final", "reason": None})
    assert any(e.kind == "run_failed" for e in failed)


def test_deepseek_unknown_usage_remains_unknown():
    adapter = NativeAdapter("deepseek_harness")
    adapter.normalize({"type": "status", "phase": "step_end"})
    adapter.normalize({"type": "status", "phase": "step_end", "usage": {"inputTokens": 9, "outputTokens": 3}})
    events = adapter.normalize({"type": "final", "reason": {"kind": "completed"}, "text": "done"})
    assert not any(e.kind == "usage_reported" for e in events)


def test_wallet_authorization_is_persisted_and_idempotency_bound(kernel, repo):
    project = kernel.register_project(str(repo))
    args = dict(
        project_id=project["id"], goal="wallet gate", owner_profile_id="codex-local", request_id="wallet"
    )
    task = kernel.create_task(**args)
    assert task["allow_account_balance"] is False
    assert kernel.create_task(**args)["id"] == task["id"]
    with pytest.raises(DomainError, match="相同请求"):
        kernel.create_task(**args, allow_account_balance=True)


def test_resume_can_explicitly_authorize_balance_and_binds_replays(kernel, task):
    first = kernel.store.list("runs", task_id=task["id"])[0]
    kernel.set_run_state(first["id"], "failed")
    resumed = kernel.resume(task["id"], "deepseek-local", "allow-wallet", allow_account_balance=True)
    assert kernel.task(task["id"])["allow_account_balance"] is True
    assert (
        kernel.resume(task["id"], "deepseek-local", "allow-wallet", allow_account_balance=True)["id"]
        == resumed["id"]
    )
    with pytest.raises(DomainError, match="相同接续"):
        kernel.resume(task["id"], "deepseek-local", "allow-wallet", allow_account_balance=False)


def test_any_delegation_respects_task_balance_authorization(kernel, task):
    from .conftest import start_run

    owner = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, owner)
    with kernel.store.transaction():
        kernel.store.patch(
            "agent_profiles",
            "deepseek-local",
            capability={
                "availability": "available",
                "read_only": "native_sandbox",
                "account_mode": "native_wallet",
            },
        )
    request = {"request_id": "wallet-any", "objective": "read source", "target_profile": "any"}
    with pytest.raises(DomainError) as error:
        kernel.delegate(owner["id"], request)
    assert error.value.code == "no_available_collaborator"
    with kernel.store.transaction():
        kernel.store.patch("tasks", task["id"], allow_account_balance=True)
    assert kernel.delegate(owner["id"], request)["target_profile"] == "deepseek-local"


@pytest.mark.parametrize("allowed", [False, True])
def test_wallet_never_starts_without_task_authorization(kernel, repo, monkeypatch, allowed):
    async def probe(self, profile):
        return {
            "availability": "available",
            "account_mode": "native_wallet",
            "version": "fixture",
            "resume": "unknown",
        }

    def command(self, profile, request):
        return [
            sys.executable,
            "-c",
            'import json; print(json.dumps({"type":"final","reason":{"kind":"completed"},"text":"native"}))',
        ], {}

    monkeypatch.setattr(NativeAdapter, "probe", probe)
    monkeypatch.setattr(NativeAdapter, "command", command)
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "wallet gate", "deepseek-local",
                              allow_account_balance=allowed)

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(100):
                run = kernel.store.list("runs", task_id=task["id"])[0]
                if run["state"] in {"failed", "succeeded"}:
                    break
                await asyncio.sleep(0.03)
            assert run["state"] == ("succeeded" if allowed else "failed")
            assert bool(run.get("pid")) == allowed
            if not allowed:
                assert run["error"] == "native_wallet_not_authorized"
        finally:
            await runner.stop()

    asyncio.run(scenario())


def test_missing_deepseek_final_is_a_failure_even_with_zero_exit():
    async def scenario():
        from plypath.adapters.native import RunHandle

        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", 'print("{}")', stdout=asyncio.subprocess.PIPE
        )
        events = [e async for e in NativeAdapter("deepseek_harness").events(RunHandle(process))]
        assert await process.wait() == 0
        assert any(e.kind == "run_failed" for e in events)

    asyncio.run(scenario())


def test_tool_sync_is_repeatable_preserves_settings_and_does_not_copy_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    codex, dsh = tmp_path / "codex", tmp_path / "dsh"
    codex.mkdir()
    dsh.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("DSH_HOME", str(dsh))
    (codex / "config.toml").write_text(
        '[mcp_servers.local]\ncommand="server"\n[mcp_servers.local.env]\nTOKEN="must-not-be-copied"\n[mcp_servers.off]\ncommand="off"\nenabled=false\n'
    )
    (codex / "AGENTS.md").write_text("Use the repository's actual business route.")
    skill = codex / "skills/example"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: Mixed_Name\ndescription: Skill description\n---\n\nInstructions\n"
    )
    (skill / "reference.md").write_text("resource")
    (dsh / "AGENTS.md").write_text("Keep my existing preferences.\n")
    (dsh / "cordis.patch.yml").write_text(
        "- id: unrelated\n  config:\n    value: !!js process.env.EXISTING_SETTING\n- id: mcp-manager\n  config:\n    servers:\n      existing:\n        transport: stdio\n        command: existing-command\n"
    )
    script = Path(__file__).resolve().parents[1] / "scripts/sync_deepseek_tools.py"
    synchronize = runpy.run_path(str(script))["synchronize"]
    planned = synchronize(apply=False)
    assert not (dsh / "skills").exists() and planned["applied"] is False
    first = synchronize(apply=True)
    second = synchronize(apply=True)
    assert first["skill_names"] == second["skill_names"] == ["codex-mixed-name"]
    assert second["preserved_conflicts"] == []
    patch = (dsh / "cordis.patch.yml").read_text()
    assert "must-not-be-copied" not in patch and "existing-command" in patch
    assert "process.env.EXISTING_SETTING" in patch
    rows = load_patch(dsh / "cordis.patch.yml")
    servers = next(r for r in rows if r["id"] == "mcp-manager")["config"]["servers"]
    assert servers["off"]["enabled"] is False
    target = dsh / "skills/codex-mixed-name"
    mirrored = (target / "SKILL.md").read_text()
    assert "name: codex-mixed-name\ndescription:" in mirrored
    assert (target / "reference.md").is_symlink()
    instructions = (dsh / "AGENTS.md").read_text()
    assert instructions.startswith("Keep my existing preferences.")
    assert instructions.count("<!-- plypath-codex-instructions:start -->") == 1
    assert len(list((dsh / "backups").iterdir())) == 2
