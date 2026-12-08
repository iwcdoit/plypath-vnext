import asyncio

import pytest
from fastapi.testclient import TestClient

from plypath.adapters import NativeAdapter
from plypath.api import create_app
from plypath.domain import DomainError, redact
from plypath.workspace import git


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "api-state", run_agents=False)
    with TestClient(app, headers={"X-Plypath-Request": "1"}) as client:
        yield client


def test_http_task_lifecycle_and_get_does_not_launch(client, repo):
    response = client.post("/api/projects", json={"path": str(repo)})
    assert response.status_code == 201
    project = response.json()
    response = client.post(
        "/api/tasks", json={"project_id": project["id"], "goal": "分析", "request_id": "task"}
    )
    assert response.status_code == 201
    task = response.json()
    for resource in ("events", "runs", "delegations", "deliverables", "evidence", "snapshot", "messages"):
        assert client.get(f"/api/tasks/{task['id']}/{resource}").status_code == 200
    assert len(client.get(f"/api/tasks/{task['id']}/runs").json()) == 1
    assert client.get("/api/health").json()["native_runs_enabled"] is False
    assert client.get("/").status_code == 200


def test_project_discovery_handles_parent_directory_worktrees_and_existing_projects(client, repo):
    second = repo.parent / "second"
    git(repo.parent, "clone", str(repo), str(second))
    linked = repo.parent / "linked"
    git(repo, "worktree", "add", "-b", "linked", str(linked))
    (repo.parent / "notes").mkdir()
    (repo.parent / "notes" / "README.md").write_text("ordinary folder")
    empty = repo.parent / "uncommitted"
    empty.mkdir()
    git(empty, "init", "-b", "main")

    response = client.post("/api/projects/discover", json={"path": str(repo.parent)})
    assert response.status_code == 200
    result = response.json()
    assert result["kind"] == "collection"
    candidates = {item["name"]: item for item in result["repositories"]}
    assert set(candidates) == {"project", "second", "linked", "uncommitted"}
    assert candidates["linked"]["branch"] == "linked"
    assert candidates["uncommitted"]["error"] == "仓库还没有提交，请完成首次提交后再添加"
    assert client.get("/api/projects").json() == []

    first = client.post("/api/projects", json={"path": str(second)}).json()
    repeated = client.post("/api/projects", json={"path": str(second)}).json()
    assert first["id"] == repeated["id"]
    assert len(client.get("/api/projects").json()) == 1
    discovered = client.post("/api/projects/discover", json={"path": str(repo.parent)}).json()
    assert (
        next(item for item in discovered["repositories"] if item["name"] == "second")["project_id"]
        == first["id"]
    )
    assert client.get("/api/tasks").json() == []


def test_project_discovery_normalizes_a_directory_inside_a_repository(client, repo):
    nested = repo / "nested"
    nested.mkdir()
    result = client.post("/api/projects/discover", json={"path": str(nested)}).json()
    assert result["kind"] == "repository"
    assert result["repositories"][0]["path"] == str(repo.resolve())


@pytest.mark.parametrize("endpoint", ["/api/projects", "/api/projects/discover"])
def test_project_non_repository_error_is_actionable(client, tmp_path, endpoint):
    folder = tmp_path / "ordinary"
    folder.mkdir()
    result = client.post(endpoint, json={"path": str(folder)})
    assert result.status_code == 422
    assert result.json()["error"] == "not_git_repository"
    assert "Git 仓库" in result.json()["message"]
    assert "fatal:" not in result.json()["message"]


@pytest.mark.parametrize("endpoint", ["/api/projects", "/api/projects/discover"])
def test_project_file_path_and_empty_repository_errors(client, tmp_path, endpoint):
    file = tmp_path / "file.txt"
    file.write_text("not a directory")
    result = client.post(endpoint, json={"path": str(file)})
    assert result.status_code == 422
    assert result.json()["error"] == "not_directory"
    folder = tmp_path / "empty-repo"
    folder.mkdir()
    git(folder, "init", "-b", "main")
    result = client.post(endpoint, json={"path": str(folder)})
    assert result.status_code == 422
    assert result.json()["error"] == "empty_repository"


def test_desktop_status_includes_queued_runs_and_clears_after_cancellation(client, repo):
    project = client.post("/api/projects", json={"path": str(repo)}).json()
    task = client.post(
        "/api/tasks", json={"project_id": project["id"], "goal": "分析", "request_id": "desktop-status"}
    ).json()
    assert client.get("/api/desktop/status").json() == {"active_runs": 1}
    assert client.post(f"/api/tasks/{task['id']}/cancel", json={}).status_code == 200
    assert client.get("/api/desktop/status").json() == {"active_runs": 0}


def test_http_csrf_and_host_boundaries(client):
    assert (
        client.post(
            "/api/projects", json={"path": "/tmp"}, headers={"Origin": "https://attacker.invalid"}
        ).status_code
        == 403
    )
    assert client.get("/api/health", headers={"Host": "attacker.invalid"}).status_code == 403
    client.headers.pop("X-Plypath-Request")
    assert client.post("/api/projects", json={"path": "/tmp"}).status_code == 403


def test_no_endpoint_can_forge_local_process_evidence(client):
    response = client.post("/api/evidence", json={"source": "local_process", "state": "passed"})
    assert response.status_code == 404


@pytest.mark.parametrize("cursor", ["not-a-cursor", "-1"])
def test_sse_rejects_invalid_last_event_id_with_422(client, repo, cursor):
    project = client.post("/api/projects", json={"path": str(repo)}).json()
    task = client.post(
        "/api/tasks", json={"project_id": project["id"], "goal": "分析", "request_id": "task"}
    ).json()

    response = client.get(f"/api/tasks/{task['id']}/events?stream=true", headers={"Last-Event-ID": cursor})

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_cursor"


def test_codex_command_preserves_native_config_and_uses_no_bypass():
    adapter = NativeAdapter("codex_cli")
    argv, env = adapter.command(
        {"executable": "codex", "model": None},
        {
            "workspace_mode": "read_only",
            "bridge_env": {"PLYPATH_RPC_TOKEN": "secret-token"},
            "session_ref": "session",
        },
    )
    assert argv[:3] == ["codex", "--sandbox", "read-only"]
    assert argv[-5:] == ["exec", "resume", "--json", "session", "-"]
    assert "--ignore-user-config" not in argv
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    assert any("mcp_servers.plypath" in arg for arg in argv)
    for tool in ("delegate", "status", "result", "cancel"):
        assert f'mcp_servers.plypath.tools.{tool}.approval_mode="approve"' in argv
    assert not any("approval_policy=" in arg for arg in argv)
    assert "secret-token" not in " ".join(argv)


def test_codex_usage_is_actual_not_estimated():
    events = NativeAdapter("codex_cli").normalize(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 71, "output_tokens": 9, "cached_input_tokens": 40},
        }
    )
    usage = events[0].payload
    assert usage["input_tokens"] == 71
    assert usage["cache_read_tokens"] == 40
    assert usage["reported_cost"] is None
    assert usage["cache_write_tokens"] is None


def test_claude_cost_estimate_is_not_an_actual_bill():
    event = NativeAdapter("claude_code_cli").normalize(
        {"type": "result", "total_cost_usd": 0.23, "usage": {}}
    )[0]
    assert event.payload["reported_cost"] is None
    assert event.payload["provider_cost_estimate"] == 0.23


def test_unverified_runtime_does_not_claim_readonly_or_start():
    with pytest.raises(DomainError):
        NativeAdapter("opencode_cli").command(
            {"executable": "opencode"}, {"workspace_mode": "isolated_write"}
        )
    with pytest.raises(DomainError, match="只读"):
        NativeAdapter("qoder_cli").command({"executable": "qoder"}, {"workspace_mode": "read_only"})


def test_missing_cli_probe_reports_unknown_instead_of_fake_capabilities():
    report = asyncio.run(NativeAdapter("codex_cli").probe({"executable": "plypath-no-such-cli"}))
    assert report["availability"] == "unavailable"
    assert report["authenticated"] == "unknown"
    assert report["resume"] == "unknown"


def test_redaction_does_not_reveal_credentials():
    text = redact("Authorization: Bearer very-secret-token api_key=some-private-value sk-proj-" + "a" * 30)
    assert "very-secret-token" not in text
    assert "some-private-value" not in text
    assert "a" * 30 not in text
