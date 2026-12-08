"""The one-line startup pipe must stay idle even after many access logs."""

import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def test_desktop_service_stays_responsive_when_startup_stdout_is_not_drained(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    with (tmp_path / "desktop.log").open("w+") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                str(root / "desktop/backend.py"),
                "--desktop-serve",
                "--data-dir",
                str(tmp_path / "state"),
            ],
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=log,
            stdin=subprocess.DEVNULL,
        )
        try:
            assert select.select([process.stdout], [], [], 15)[0], "No startup announcement"
            announcement = json.loads(process.stdout.readline())
            url = f"http://127.0.0.1:{announcement['port']}/api/health"
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                try:
                    with opener.open(url, timeout=1) as response:
                        assert json.load(response)["status"] == "ok"
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                raise AssertionError("Desktop service did not start")
            # Enough access-log output to fill the real 64 KiB macOS pipe.
            # Intentionally never consume another byte from stdout until exit.
            for _ in range(1100):
                with opener.open(url, timeout=2) as response:
                    assert json.load(response)["status"] == "ok"
            log.flush()
            assert (tmp_path / "desktop.log").stat().st_size > 65536
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        assert process.stdout.read() == b"", "Access logs leaked into the startup pipe"
        process.stdout.close()
