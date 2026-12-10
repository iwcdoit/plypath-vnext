"""Tests for lightweight pluggable modes, passive health TTL, headless runner, and MCP hub."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from plypath import headless, mcp_server, modes
from plypath.adapters.native import NativeAdapter
from plypath.api import create_app
from plypath.connections import select_owner
from plypath.context import compile_context
from plypath.health import TTL_AUTH_SECONDS, TTL_QUOTA_SECONDS, HealthStore
from plypath.workspace import git


def test_quick_triage_and_investigate_modes_keep_prompts_lean_and_allow_override(kernel, repo):
    project = kernel.register_project(str(repo))
    quick_task = kernel.create_task(
        project["id"],
        "急查订单为什么超时",
        "codex-local",
        workspace_mode="read_only",
        execution_options={"priority": "quick_triage", "scope": "task"},
    )
    quick_run = kernel.store.list("runs", task_id=quick_task["id"])[0]
    quick_prompt, _ = compile_context(kernel, quick_run)
    assert "急查定性" in quick_prompt
    assert "结论先行" in quick_prompt
    assert "早停" in quick_prompt
    assert "plypath.checkpoint" not in quick_prompt
    assert "远端推送" not in quick_prompt

    inv_task = kernel.create_task(
        project["id"],
        "系统排查订单重复扣款根因",
        "codex-local",
        workspace_mode="read_only",
        execution_options={"priority": "investigate", "scope": "task"},
    )
    inv_run = kernel.store.list("runs", task_id=inv_task["id"])[0]
    inv_prompt, _ = compile_context(kernel, inv_run)
    assert "常规排查" in inv_prompt
    assert "拆解假设" in inv_prompt
    assert "plypath.checkpoint" not in inv_prompt

    custom_dir = kernel.data_dir / "modes"
    custom_dir.mkdir(parents=True, exist_ok=True)
    (custom_dir / "quick_triage.md").write_text("自定义急查规范：先给一句结论，再贴一条日志。", encoding="utf-8")
    overridden_prompt, _ = compile_context(kernel, quick_run)
    assert "自定义急查规范：先给一句结论，再贴一条日志。" in overridden_prompt
    listed = {item["id"]: item for item in modes.list_modes(kernel.data_dir)}
    assert listed["quick_triage"]["custom_override"] is True
    assert listed["investigate"]["custom_override"] is False


def test_passive_health_ttl_and_owner_routing_skip(kernel, monkeypatch):
    health = HealthStore(kernel.data_dir)
    base_ts = 1_700_000_000.0
    auth_entry = health.record_failure("claude-local", "HTTP 403 verification_required", now_ts=base_ts)
    assert auth_entry is not None and auth_entry["ttl_seconds"] == TTL_AUTH_SECONDS
    quota_entry = health.record_failure("codex-local", "429 too many requests", now_ts=base_ts)
    assert quota_entry is not None and quota_entry["ttl_seconds"] == TTL_QUOTA_SECONDS
    assert health.record_failure("deepseek-local", "connection timed out", now_ts=base_ts) is None

    assert health.cooldown_for("claude-local", now_ts=base_ts + 3600) is not None
    assert health.cooldown_for("codex-local", now_ts=base_ts + 3601) is None

    monkeypatch.setattr("shutil.which", lambda exe: f"/usr/bin/{exe}")
    health.record_failure("codex-local", "401 unauthorized")
    health.record_failure("claude-local", "403 verification_required")
    selected = select_owner(kernel.store, workspace_mode="read_only", allow_account_balance=True, health=health)
    assert selected == "deepseek-local"

    health.reset()
    assert health.active_cooldowns() == {}


def test_claude_readonly_codex_lightweight_dsh_lightweight_and_gemini_adapter(tmp_path, monkeypatch):
    claude_argv, _ = NativeAdapter("claude_code_cli").command(
        {"executable": "claude", "model": None},
        {"workspace_mode": "read_only", "include_mcp_bridge": False, "lightweight": True},
    )
    assert "--strict-mcp-config" in claude_argv
    assert "--disallowedTools" in claude_argv
    assert "--disable-slash-commands" in claude_argv
    assert "--no-session-persistence" in claude_argv

    codex_argv, _ = NativeAdapter("codex_cli").command(
        {"executable": "codex", "model": None},
        {
            "workspace_mode": "read_only",
            "include_mcp_bridge": False,
            "lightweight": True,
            "reasoning_effort_override": "low",
        },
    )
    assert "--ephemeral" in codex_argv
    assert "--ignore-user-config" in codex_argv
    assert not any("mcp_servers.plypath" in arg for arg in codex_argv)
    assert 'model_reasoning_effort="low"' in codex_argv

    dsh_home = tmp_path / "dsh"
    desktop = dsh_home / "profiles/desktop/cordis.patch.yml"
    desktop.parent.mkdir(parents=True)
    desktop.write_text(
        "- id: agent-default-model\n  config:\n    provider: deepseek-account\n    model: deepseek-flash\n"
        "    reasoningEffort: max\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_HOME", str(dsh_home))
    patch_file = tmp_path / "fast.yml"
    dsh_argv, _ = NativeAdapter("deepseek_harness").command(
        {"executable": "dsh"},
        {
            "cwd": str(tmp_path),
            "workspace_mode": "read_only",
            "runtime_config_path": str(patch_file),
            "include_mcp_bridge": False,
            "lightweight": True,
            "reasoning_effort_override": "off",
        },
    )
    assert "--permission-mode" in dsh_argv and "read-only" in dsh_argv
    patch_text = patch_file.read_text(encoding="utf-8")
    assert "reasoningEffort: 'off'" in patch_text or "reasoningEffort: off" in patch_text
    assert "plypath-collaboration" not in patch_text
    assert "tool-subagent" in patch_text

    gemini = NativeAdapter("gemini_cli")
    gem_argv, _ = gemini.command({"executable": "gemini", "model": "gemini-2.5-pro"}, {"workspace_mode": "read_only"})
    assert gem_argv[:3] == ["gemini", "--output-format", "stream-json"]
    assert "--sandbox" in gem_argv
    events = gemini.normalize({"type": "init", "session_id": "gem-s1", "model": "gemini-2.5-pro"})
    events += gemini.normalize({"type": "message", "role": "assistant", "content": "结论：超时"})
    events += gemini.normalize({"type": "result", "status": "success", "response": "结论：超时", "stats": {"input_tokens": 10, "output_tokens": 5}})
    assert any(e.kind == "session_ref" and e.payload["session_ref"] == "gem-s1" for e in events)
    assert any(e.kind == "text_final" and e.payload["text"] == "结论：超时" for e in events)
    assert any(e.kind == "usage_reported" and e.payload["input_tokens"] == 10 for e in events)


def test_headless_auto_fallback_passive_cooldown_and_zero_git_side_effects(tmp_path, repo, monkeypatch):
    data_dir = tmp_path / "data"
    status_before = git(repo, "status", "--porcelain").stdout
    refs_before = git(repo, "show-ref").stdout

    monkeypatch.setattr("shutil.which", lambda exe: f"/usr/bin/{exe}" if exe in {"codex", "dsh"} else None)

    calls: list[str] = []

    def fake_command(self, profile, request):
        calls.append(self.adapter)
        if self.adapter == "codex_cli":
            return [sys.executable, "-c", 'import sys; sys.stderr.write("HTTP 403 verification_required"); sys.exit(1)'], {}
        rows = [
            {"type": "session", "sessionId": "dsh-sess-1"},
            {"type": "status", "phase": "step_end", "usage": {"inputTokens": 20, "outputTokens": 8}},
            {"type": "final", "reason": {"kind": "completed"}, "text": "结论：连接池耗尽。"},
        ]
        script = "import json; [print(json.dumps(r), flush=True) for r in " + repr(rows) + "]"
        return [sys.executable, "-c", script], {}

    monkeypatch.setattr(NativeAdapter, "command", fake_command)

    first = asyncio.run(
        headless.run_headless(
            "急查接口为什么超时",
            cwd=repo,
            agent="auto",
            mode="quick_triage",
            data_dir=data_dir,
        )
    )
    assert first["status"] == "ok"
    assert first["agent"] == "dsh"
    assert first["session_ref"] == "dsh-sess-1"
    assert first["text"] == "结论：连接池耗尽。"
    assert calls == ["codex_cli", "deepseek_harness"]
    assert HealthStore(data_dir).cooldown_for("codex") is not None

    calls.clear()
    second = asyncio.run(
        headless.run_headless(
            "再急查另一个报错",
            cwd=repo,
            agent="auto",
            mode="quick_triage",
            data_dir=data_dir,
        )
    )
    assert second["status"] == "ok"
    assert second["agent"] == "dsh"
    assert calls == ["deepseek_harness"]
    assert any(item["agent"] == "codex" and item["remaining_human"] for item in second["skipped_channels"])

    # Assert 100% zero side effects on target repository
    assert git(repo, "status", "--porcelain").stdout == status_before
    assert git(repo, "show-ref").stdout == refs_before
    assert not (Path(repo) / ".git" / "worktrees").exists()


def test_mcp_hub_and_http_modes_api(tmp_path):
    data_dir = tmp_path / "mcp-data"
    modes_payload, is_err = mcp_server.handle_tool_call("plypath_modes", {}, data_dir)
    assert not is_err
    mode_ids = [item["id"] for item in modes_payload["modes"]]
    assert mode_ids == ["quick_triage", "investigate", "balanced", "exec_plan", "systemic"]

    agents_payload, is_err = mcp_server.handle_tool_call("plypath_agents", {}, data_dir)
    assert not is_err
    assert {row["agent"] for row in agents_payload["agents"]} == {"codex", "dsh", "agy", "claude", "gemini"}

    with TestClient(create_app(data_dir, run_agents=False), headers={"X-Plypath-Request": "1"}) as client:
        resp = client.get("/api/modes")
        assert resp.status_code == 200
        assert any(item["id"] == "quick_triage" for item in resp.json())
        HealthStore(data_dir).record_failure("claude", "403 verification_required")
        assert "claude" in client.get("/api/health").json()["cooldowns"]
        reset = client.post("/api/health/reset")
        assert reset.status_code == 200 and reset.json()["cooldowns"] == {}


def test_antigravity_adapter_command_stream_and_catalog_parsing(tmp_path):
    from plypath.adapters.accounts import account_status
    from plypath.adapters.catalog import model_catalog

    adapter = NativeAdapter("antigravity_cli")
    argv, _ = adapter.command(
        {"executable": "agy", "model": "gemini-4-neon-high", "reasoning_effort": "high"},
        {
            "workspace_mode": "read_only",
            "lightweight": True,
            "session_ref": "conv-123",
            "repository_paths": ["/tmp/repo-a"],
        },
    )
    assert argv[:5] == ["agy", "--input-format", "stream-json", "--output-format", "stream-json"]
    assert "--sandbox" in argv and "--mode" in argv and "plan" in argv
    assert "--disable-slash-commands" in argv
    assert "--conversation" in argv and "conv-123" in argv
    assert "--add-dir" in argv and "/tmp/repo-a" in argv

    events = []
    for raw in (
        {"event": "init", "conversation_id": "conv-456", "init": {"model": "gemini-4-neon-high"}},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-456",
                "step_index": 1,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "git status"}, "output": "ok"},
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-456",
                "step_index": 2,
                "state": "DONE",
                "step_type": "agent_response",
                "text_delta": "结论：正常",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conv-456",
                "status": "SUCCESS",
                "response": "结论：正常",
                "usage": {"input_tokens": 120, "output_tokens": 30, "cache_read_tokens": 50},
            },
        },
    ):
        events.extend(adapter.normalize(raw))
    assert any(e.kind == "session_ref" and e.payload["session_ref"] == "conv-456" for e in events)
    assert any(e.kind == "tool_finished" and e.payload["native_item"]["tool"] == "run_command" for e in events)
    assert any(e.kind == "text_final" and e.payload["text"] == "结论：正常" for e in events)
    assert any(e.kind == "usage_reported" and e.payload["input_tokens"] == 120 for e in events)

    fake_agy = tmp_path / "agy"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "if sys.argv[1:] == ['models']:\n"
        "    print('gemini-4-neon-high\\tGemini 4 Neon (High)')\n"
        "    print('\\r⠋ Fetching...\\rclaude-sonnet-5-5-medium       Claude Sonnet 5.5 (Medium)')\n"
        "elif sys.argv[1:] == ['usage', '--json']:\n"
        "    print(json.dumps({'status':'SUCCESS','command':{'name':'usage','data':{'groups':[{'name':'Gemini Models','buckets':[{'id':'gemini-5h','window':'5h','remaining_fraction':0.8,'reset_time':'2026-12-10T12:00:00Z'}]}]}}}))\n"
    )
    fake_agy.chmod(0o700)
    profile = {"adapter": "antigravity_cli", "executable": str(fake_agy)}
    cat = asyncio.run(model_catalog(profile))
    assert [m["id"] for m in cat["models"]] == ["gemini-4-neon-high", "claude-sonnet-5-5-medium"]
    acc = asyncio.run(account_status(profile))
    assert acc["authenticated"] == "yes"
    assert acc["limits"]["gemini-5h"]["usedPercent"] == 20

