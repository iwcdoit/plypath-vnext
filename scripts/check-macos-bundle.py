"""Exercise the packaged service and collaboration bridge without model calls."""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "dist/Plypath.app/Contents/Resources/backend/plypath-backend"

FAKE_CODEX = r"""#!/usr/bin/python3
import json
import subprocess
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli desktop-fixture")
elif args == ["exec", "--help"]:
    print("--json --sandbox resume")
elif args == ["login", "status"]:
    print("Logged in using ChatGPT")
else:
    settings = {}
    for index, arg in enumerate(args[:-1]):
        if arg == "-c":
            key, value = args[index + 1].split("=", 1)
            settings[key] = json.loads(value)
    assert settings["service_tier"] == "fast", settings
    assert settings["features.fast_mode"] is True, settings
    assert settings["model_reasoning_effort"] == "max", settings
    assert args[args.index("--model") + 1] == "desktop-fixture-model", args
    command = settings["mcp_servers.plypath.command"]
    bridge_args = settings["mcp_servers.plypath.args"]
    if bridge_args != ["--plypath-bridge"]:
        raise SystemExit("The desktop did not use the packaged bridge")
    sys.stdin.read()
    for name in ("service-a", "service-b"):
        if (Path.cwd() / name / "README.md").is_file():
            repo = Path.cwd() / name
            (repo / "result.txt").write_text("packaged cross-service fixture\n")
            def git(*values, check=True):
                return subprocess.run(["git", "-C", str(repo), *values], text=True,
                                      capture_output=True, timeout=30, check=check)
            original = git("rev-parse", "refs/heads/main").stdout.strip()
            git("add", "result.txt")
            git("-c", "user.name=Desktop Test", "-c", "user.email=desktop-test@example.invalid",
                "commit", "-m", "Packaged native hook fixture")
            protected = git("update-ref", "refs/heads/main", "HEAD", check=False)
            assert protected.returncode != 0 and "Plypath" in protected.stderr, protected
            assert git("rev-parse", "refs/heads/main").stdout.strip() == original
            push = git("push", "origin", "HEAD:refs/heads/blocked-fixture", check=False)
            assert push.returncode != 0 and "Plypath" in push.stderr, push
    request = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{"name":"status", "arguments":{}}}
    for attempt in range(15):
        result = subprocess.run(
            [command, *bridge_args], input=json.dumps(request) + "\n", text=True,
            capture_output=True, timeout=20, check=True
        )
        response = json.loads(result.stdout)
        if response.get("result", {}).get("isError") is False:
            break
        time.sleep(.2)
    else:
        raise SystemExit("The packaged collaboration bridge did not return a successful result")
    state = json.loads(response["result"]["content"][0]["text"])["goal_state"]
    checkpoint = {"jsonrpc":"2.0", "id":2, "method":"tools/call", "params":{
        "name":"checkpoint", "arguments":{"expected_revision":state["revision"],
        "progress":"packaged checkpoint exercised", "decisions":["keep native loop autonomous"]}}}
    saved = subprocess.run([command, *bridge_args], input=json.dumps(checkpoint) + "\n", text=True,
                           capture_output=True, timeout=20, check=True)
    assert json.loads(saved.stdout)["result"]["isError"] is False
    print(json.dumps({"type":"thread.started", "thread_id":"desktop-fixture"}), flush=True)
    print(json.dumps({"type":"item.completed", "item":{"id":"status", "type":"mcp_tool_call", "status":"completed", "result":response["result"]}}), flush=True)
    print(json.dumps({"type":"item.completed", "item":{"id":"result", "type":"agent_message", "text":"packaged bridge succeeded"}}), flush=True)
    print(json.dumps({"type":"turn.completed", "usage":{"input_tokens":1, "output_tokens":1}}), flush=True)
"""


def request(opener, base: str, path: str, body=None, method="POST"):
    if body is None:
        with opener.open(base + path, timeout=10) as response:
            return json.load(response)
    message = Request(
        base + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Plypath-Request": "1"},
        method=method,
    )
    with opener.open(message, timeout=10) as response:
        return json.load(response)


def main():
    if not BACKEND.is_file():
        raise SystemExit("Build the macOS application before running this check.")
    with tempfile.TemporaryDirectory(prefix="plypath-bundled-check-") as temporary:
        root = Path(temporary).resolve()
        project = root / "project"
        project.mkdir()
        for args in (
            ["init", "-b", "main"],
            ["config", "user.name", "Desktop Test"],
            ["config", "user.email", "desktop-test@example.invalid"],
        ):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        (project / "README.md").write_text("Disposable desktop test project\n")
        for args in (["add", "README.md"], ["commit", "-m", "Fixture"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        fake = root / "codex-fixture"
        fake.write_text(FAKE_CODEX)
        fake.chmod(0o755)
        log = (root / "backend.log").open("w+")
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PATH"] = ":".join(
            [
                str(Path.home() / ".local/bin"),
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                "/bin",
                "/usr/sbin",
                "/sbin",
            ]
        )
        process = subprocess.Popen(
            [str(BACKEND), "--desktop-serve", "--data-dir", str(root / "state")],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            env=env,
            cwd=root,
        )
        try:
            if not select.select([process.stdout], [], [], 20)[0]:
                raise TimeoutError("The packaged service did not announce its port")
            port = json.loads(process.stdout.readline())["port"]
            base = f"http://127.0.0.1:{port}"
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("The packaged service exited during startup")
                try:
                    health = request(opener, base, "/api/health")
                    break
                except (OSError, URLError):
                    time.sleep(0.1)
            else:
                raise TimeoutError("The packaged service did not become ready")
            assert health["desktop_protocol"] == 1 and health["native_runs_enabled"] is True
            assert health["interface_protocol"] == 7
            media_helper = BACKEND.parent.parent / "plypath-media"
            assert media_helper.is_file(), "Packaged media decoder missing"
            sample_video = ROOT / "artifacts/review-attachments-2026-11-16/sample-recording.mp4"
            if sample_video.exists():
                preview = subprocess.run([str(media_helper), "video", str(sample_video), str(root / "frame.jpg"), "0.3"], capture_output=True, text=True, check=True, timeout=15)
                assert abs(json.loads(preview.stdout)["actual_seconds"] - .3) < .05
                assert (root / "frame.jpg").read_bytes().startswith(b"\xff\xd8")
            with opener.open(base + "/", timeout=5) as response:
                assert b"Plypath" in response.read()
            for asset in sorted(str(path.relative_to(ROOT / "plypath/web"))
                                for path in (ROOT / "plypath/web").rglob("*") if path.is_file()):
                with opener.open(base + "/static/" + asset, timeout=5) as response:
                    assert response.read() == (ROOT / "plypath/web" / asset).read_bytes(), asset
            discovered = request(opener, base, "/api/projects/discover", {"path": str(root)})
            assert discovered["kind"] == "collection"
            assert [item["path"] for item in discovered["repositories"]] == [str(project)]
            assert request(opener, base, "/api/projects") == []
            deepseek = "not installed"
            if shutil.which("dsh", path=env["PATH"]):
                probe = request(opener, base, "/api/agents/deepseek-local/probe", {})
                assert probe["availability"] == "available", probe
                assert probe["account_mode"] == "native_wallet", probe
                deepseek = "available"
            profile = dict(
                id="desktop-fixture",
                adapter="codex_cli",
                executable=str(fake),
                model="desktop-fixture-model",
                reasoning_effort="max",
                config_ref=None,
                enabled=True,
            )
            request(opener, base, "/api/agents/desktop-fixture", profile, method="PUT")
            project_id = request(opener, base, "/api/projects", {"path": str(project)})["id"]
            task = request(
                opener,
                base,
                "/api/tasks",
                {
                    "project_id": project_id,
                    "goal": "check the packaged bridge",
                    "owner_profile_id": "desktop-fixture",
                    "workspace_mode": "read_only",
                    "collaboration_preference": "never",
                    "max_runs": 1,
                    "owner_speed": "fast",
                    "request_id": "desktop-fixture",
                },
            )
            for _ in range(300):
                (run,) = request(opener, base, f"/api/tasks/{task['id']}/runs")
                if run["state"] in {"succeeded", "failed", "quota_blocked"}:
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("The packaged fake-agent run did not finish")
            assert run["state"] == "succeeded", run
            assert run["requested_model"] == "desktop-fixture-model", run
            saved_goal = request(opener, base, f"/api/tasks/{task['id']}/goal-state")
            assert saved_goal["progress"] == "packaged checkpoint exercised"
            assert saved_goal["decisions"] == ["keep native loop autonomous"]
            events = request(opener, base, f"/api/tasks/{task['id']}/events")
            assert any(event["kind"] == "agent.tool_finished" for event in events)
            collection = root / "services"
            collection.mkdir()
            for name in ("service-a", "service-b"):
                subprocess.run(
                    ["git", "clone", "--no-local", str(project), str(collection / name)],
                    check=True,
                    capture_output=True,
                )
            group = request(opener, base, "/api/projects", {"path": str(collection)})
            assert len(group["repositories"]) == 2
            group_task = request(
                opener,
                base,
                "/api/tasks",
                {
                    "project_id": group["id"],
                    "goal": "Packaged cross-service fixture",
                    "owner_profile_id": "desktop-fixture",
                    "workspace_mode": "isolated_write",
                    "collaboration_preference": "never",
                    "max_runs": 1,
                    "owner_speed": "fast",
                    "max_parallel_delegations": 2,
                    "max_parallel": 3,
                    "request_id": "multi-fixture",
                },
            )
            for _ in range(300):
                deliveries = request(opener, base, f"/api/tasks/{group_task['id']}/deliverables")
                if deliveries:
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("Packaged multi-repository delivery did not finish")
            (delivery,) = deliveries
            assert group_task["owner_speed"] == "fast"
            assert group_task["max_parallel_delegations"] == 2
            assert delivery["changed_files"] == ["service-a/result.txt", "service-b/result.txt"]
            action = request(opener, base, f"/api/deliverables/{delivery['id']}/integration-action", {})
            result = request(
                opener,
                base,
                f"/api/actions/{action['id']}/respond",
                {
                    "approve": True,
                    "expected_commit": delivery["commit"],
                    "expected_preparation": action["preparation_id"],
                },
            )
            assert result["state"] == "executed", result
            assert all((collection / name / "result.txt").is_file() for name in ("service-a", "service-b"))
            assert request(opener, base, "/api/desktop/status")["active_runs"] == 0
            # The native launcher reads exactly one startup line. Leave its
            # stdout pipe unread while access logs exceed the pipe capacity.
            for _ in range(1100):
                assert request(opener, base, "/api/health")["status"] == "ok"
            assert (root / "backend.log").stat().st_size > 65536
            print(
                json.dumps(
                    {
                        "service": "ready",
                        "web": "loaded",
                        "web_assets": "match_source",
                        "project_discovery": "passed",
                        "multi_repository_task": "passed",
                        "multi_repository_integration": "passed",
                        "fake_agent": run["state"],
                        "packaged_collaboration_bridge": "passed",
                        "packaged_git_hooks_and_branch_protection": "passed",
                        "native_model_fast_max_request": "passed",
                        "deepseek_cli": deepseek,
                        "startup_pipe_log_pressure": "passed",
                        "model_calls": 0,
                    },
                    ensure_ascii=False,
                )
            )
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            log.close()


if __name__ == "__main__":
    main()
