"""Real local ports and CLI processes; these checks never start an agent."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

import pytest

from plypath.__main__ import _serve
from plypath.domain import DomainError
from plypath.launch import reserve_listener

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def health_server(payload):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            content = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def identity(data_dir, *, enabled=True, service="plypath"):
    return dict(
        service=service,
        status="ok",
        data_dir=str(data_dir.resolve()),
        native_runs_enabled=enabled,
        interface_protocol=7,
    )


def test_old_service_is_not_reused_with_new_interface(tmp_path):
    payload = identity(tmp_path)
    payload.pop("interface_protocol")
    with health_server(payload) as port:
        with pytest.raises(DomainError) as error:
            reserve_listener(port, tmp_path, native_runs_enabled=True)
        assert error.value.code == "service_upgrade_required"
        assert "旧版本" in error.value.message


@contextmanager
def non_http_server(banner=b"SSH-2.0-OpenSSH_9.8\r\n"):
    """A real TCP listener that answers HTTP probes with a non-HTTP protocol banner."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    listener.settimeout(0.1)
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(2)
                try:
                    connection.recv(1024)
                    connection.sendall(banner)
                except OSError:
                    pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stopped.set()
        listener.close()
        thread.join(timeout=2)


def test_listener_is_reserved_before_application_start(tmp_path):
    listener = reserve_listener(0, tmp_path, native_runs_enabled=True)
    try:
        port = listener.getsockname()[1]
        with socket.socket() as competing:
            with pytest.raises(OSError):
                competing.bind(("127.0.0.1", port))
        assert not (tmp_path / "state.sqlite3").exists()
    finally:
        listener.close()


def test_duplicate_start_reuses_matching_service_without_creating_app(tmp_path, monkeypatch, capsys):
    def unexpected_factory(*_, **__):
        raise AssertionError("Reusing the service must not open state or start another runner")

    monkeypatch.setattr("plypath.api.create_app", unexpected_factory)
    with health_server(identity(tmp_path)) as port:
        _serve(argparse.Namespace(port=port, data_dir=tmp_path, no_agents=False))
    output = capsys.readouterr().out
    assert "已在运行" in output
    assert f"http://127.0.0.1:{port}" in output


@pytest.mark.parametrize("conflict", ["foreign_service", "different_data", "different_mode"])
def test_conflicts_do_not_reuse_the_wrong_instance(tmp_path, conflict):
    requested = tmp_path / "requested"
    payload = identity(requested)
    if conflict == "foreign_service":
        payload["service"] = "another-application"
    elif conflict == "different_data":
        payload["data_dir"] = str(tmp_path / "other")
    else:
        payload["native_runs_enabled"] = False
    with health_server(payload) as port:
        with pytest.raises(DomainError) as error:
            reserve_listener(port, requested, native_runs_enabled=True)
        assert error.value.code == "port_in_use"
        assert "--port" in error.value.message
    assert not requested.exists()


def test_non_http_service_on_busy_port_is_reported_as_port_in_use(tmp_path):
    requested = tmp_path / "requested"
    with non_http_server() as port:
        with pytest.raises(DomainError) as error:
            reserve_listener(port, requested, native_runs_enabled=True)
    assert error.value.code == "port_in_use"
    assert "--port" in error.value.message
    assert not requested.exists()


@pytest.mark.parametrize("no_agents", [True, False])
def test_run_script_starts_and_repeated_start_exits_successfully(tmp_path, no_agents):
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    data = tmp_path / "state"
    command = [str(ROOT / "run.sh"), "--port", str(port), "--data-dir", str(data)]
    if no_agents:
        command.append("--no-agents")
    env = {**os.environ, "UV_OFFLINE": "1"}
    opener = build_opener(ProxyHandler({}))
    with (tmp_path / "server.log").open("w+") as log:
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 12
            while True:
                assert process.poll() is None, "The real run.sh server exited during startup"
                try:
                    with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=0.3) as response:
                        health = json.load(response)
                    break
                except (OSError, URLError):
                    if time.monotonic() > deadline:
                        raise AssertionError("The real run.sh server did not become ready") from None
                    time.sleep(0.05)
            assert health["service"] == "plypath"
            assert health["native_runs_enabled"] is (not no_agents)
            assert health["data_dir"] == str(data.resolve())
            repeated = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=12)
            assert repeated.returncode == 0, repeated.stderr
            assert "已在运行" in repeated.stdout
            assert "address already in use" not in repeated.stderr
            assert process.poll() is None
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGINT)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


def test_busy_port_cli_reports_actionable_error_without_opening_state(tmp_path):
    data = tmp_path / "must-not-be-created"
    with health_server({"service": "another-application", "status": "ok"}) as port:
        command = [str(ROOT / "run.sh"), "--port", str(port), "--data-dir", str(data)]
        result = subprocess.run(
            command,
            cwd=ROOT,
            env={**os.environ, "UV_OFFLINE": "1"},
            capture_output=True,
            text=True,
            timeout=12,
        )
    assert result.returncode == 1
    assert "--port" in result.stderr
    assert "Traceback" not in result.stderr
    assert "Started server process" not in result.stderr
    assert not data.exists()


def test_busy_port_cli_with_non_http_service_does_not_traceback(tmp_path):
    data = tmp_path / "must-not-be-created"
    with non_http_server() as port:
        result = subprocess.run(
            [sys.executable, "-m", "plypath", "serve", "--port", str(port), "--data-dir", str(data)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=12,
        )
    assert result.returncode == 1
    assert "已被占用" in result.stderr
    assert "--port" in result.stderr
    assert "Traceback" not in result.stderr
    assert "Started server process" not in result.stderr
    assert not data.exists()
