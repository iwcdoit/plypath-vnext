"""Reserve the HTTP listener before opening state or starting any agent work."""

from __future__ import annotations

import errno
import json
import socket
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from . import INTERFACE_PROTOCOL
from .domain import DomainError


def _existing_service(port: int) -> dict | None:
    try:
        # A machine's HTTP proxy must not intercept this local identity check.
        opener = build_opener(ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=0.8) as response:
            value = json.loads(response.read(16 * 1024))
        if isinstance(value, dict) and value.get("service") == "plypath" and value.get("status") == "ok":
            return value
    except (OSError, URLError, ValueError, HTTPException):
        pass
    return None


def reserve_listener(port: int, data_dir: Path, *, native_runs_enabled: bool) -> socket.socket | None:
    """Return the reserved socket, or None when the requested instance exists."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", port))
        listener.listen(128)
    except OSError as exc:
        listener.close()
        if exc.errno != errno.EADDRINUSE:
            raise DomainError("listener_unavailable", f"无法监听本机端口 {port}：{exc.strerror}") from None
        existing = _existing_service(port)
        if existing:
            existing_dir = existing.get("data_dir")
            same_data = (
                isinstance(existing_dir, str)
                and Path(existing_dir).resolve() == data_dir.expanduser().resolve()
            )
            same_mode = existing.get("native_runs_enabled") is native_runs_enabled
            if same_data and same_mode:
                if existing.get("interface_protocol") != INTERFACE_PROTOCOL:
                    raise DomainError(
                        "service_upgrade_required",
                        "工作台后台仍为旧版本。请在原终端按 Ctrl+C 停止旧服务，或按 ⌘Q 退出旧桌面应用，再重新启动。",
                    )
                return None
            reason = "另一数据目录" if not same_data else "不同运行模式"
            message = f"端口 {port} 上已有使用{reason}的 Plypath 服务。"
        else:
            message = f"本机端口 {port} 已被占用。若工作台已启动，可直接打开 http://127.0.0.1:{port}。"
        alternative = 8788 if port != 8788 else 8789
        raise DomainError("port_in_use", message + f"请换用端口，例如 ./run.sh --port {alternative}。")
    return listener
