"""Lightweight headless runner: fluid brain routing, zero-worktree read-only, passive cooldown."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import time
import uuid
from pathlib import Path

from . import modes
from .adapters.native import NativeAdapter
from .domain import DomainError, classify_failure
from .health import HealthStore
from .workspace import git

AGENT_SPECS: dict[str, tuple[str, str]] = {
    "codex": ("codex_cli", "codex"),
    "claude": ("claude_code_cli", "claude"),
    "dsh": ("deepseek_harness", "dsh"),
    "deepseek": ("deepseek_harness", "dsh"),
    "agy": ("antigravity_cli", "agy"),
    "antigravity": ("antigravity_cli", "agy"),
    "gemini": ("gemini_cli", "gemini"),
}
AUTO_ORDER = ("codex", "dsh", "agy", "gemini", "claude")


def normalize_agent(name: str | None) -> str:
    if not name:
        return "auto"
    key = name.strip().lower()
    if key == "deepseek":
        return "dsh"
    if key == "antigravity":
        return "agy"
    if key in {"auto", "codex", "claude", "dsh", "agy", "gemini"}:
        return key
    raise DomainError("unsupported_agent", f"不支持的 Agent：{name}（可选：auto, codex, dsh, agy, claude, gemini）", 422)


def agent_inventory(data_dir: Path) -> list[dict]:
    health = HealthStore(data_dir)
    rows = []
    for name in ("codex", "dsh", "agy", "claude", "gemini"):
        adapter_id, exe = AGENT_SPECS[name]
        path = shutil.which(exe)
        cooldown = health.cooldown_for(name)
        rows.append(
            {
                "agent": name,
                "adapter": adapter_id,
                "executable": path,
                "installed": bool(path),
                "cooling": bool(cooldown),
                "cooldown": cooldown,
            }
        )
    return rows


def _protected_paths(cwd: Path) -> list[Path]:
    paths = [cwd.resolve()]
    with contextlib.suppress(Exception):
        top = git(cwd, "rev-parse", "--show-toplevel", check=False)
        if top.returncode == 0 and top.stdout.strip():
            paths.append(Path(top.stdout.strip()).resolve())
        common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
        if common.returncode == 0 and common.stdout.strip():
            paths.append(Path(common.stdout.strip()).resolve())
    return paths


def _compile_headless_prompt(
    task_text: str,
    mode_name: str,
    cwd: Path,
    workspace_mode: str,
    data_dir: Path,
    *,
    resuming: bool = False,
) -> str:
    if resuming:
        return task_text.strip()
    spec = modes.get_mode(mode_name)
    mode_instructions = modes.mode_prompt(spec.id, data_dir)
    boundary = (
        "权限边界：只读模式，严禁修改任何文件、创建文件或更改 Git 状态。"
        if workspace_mode == "read_only"
        else f"工作目录：{cwd}（允许按要求修改并验证，禁止越界操作无关文件）。"
    )
    return (
        f"{mode_instructions}\n\n"
        f"工作目录：{cwd}\n"
        f"{boundary}\n\n"
        f"任务要求：\n{task_text.strip()}"
    )


async def _execute_once(
    agent: str,
    prompt: str,
    cwd: Path,
    workspace_mode: str,
    mode_spec: modes.ModeSpec,
    data_dir: Path,
    *,
    session_ref: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    no_mcp: bool = False,
    timeout: int = 180,
) -> dict:
    adapter_id, exe = AGENT_SPECS[agent]
    executable = shutil.which(exe)
    if not executable:
        raise DomainError("cli_not_found", f"未找到本机 CLI：{exe}", 422)

    adapter = NativeAdapter(adapter_id)
    profile = {
        "id": f"{agent}-headless",
        "adapter": adapter_id,
        "executable": executable,
        "model": model,
        "reasoning_effort": reasoning_effort,
    }
    config_dir = data_dir / "runtime-config"
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_uid = uuid.uuid4().hex[:10]
    cfg_path = config_dir / f"headless-{run_uid}.yml"
    is_light = bool(no_mcp or mode_spec.lightweight)
    request = {
        "cwd": str(cwd),
        "workspace_mode": workspace_mode,
        "speed_mode": "native",
        "prompt": prompt,
        "session_ref": session_ref,
        "include_mcp_bridge": False,
        "lightweight": is_light,
        "skip_git_repo_check": True,
        "runtime_config_path": str(cfg_path),
        "sandbox_protected_paths": _protected_paths(cwd) if workspace_mode == "read_only" else [],
    }
    if mode_spec.lightweight and not reasoning_effort:
        if adapter_id == "deepseek_harness":
            request["reasoning_effort_override"] = "off"
        elif adapter_id in {"codex_cli", "claude_code_cli", "antigravity_cli"}:
            request["reasoning_effort_override"] = "low"

    started = time.monotonic()
    handle = await adapter.start(profile, request)
    texts: list[str] = []
    errors: list[str] = []
    diagnostics: list[str] = []
    usage: dict | None = None
    observed_session = session_ref
    effective_model = model

    async def _collect():
        nonlocal usage, observed_session, effective_model
        stderr_chunks: list[str] = []

        async def _read_stderr():
            while line := await handle.process.stderr.readline():
                stderr_chunks.append(line.decode(errors="replace"))

        stderr_task = asyncio.create_task(_read_stderr())
        async for event in adapter.events(handle):
            if event.kind == "text_delta":
                texts.append(event.payload.get("text", ""))
            elif event.kind == "text_final":
                texts[:] = [event.payload.get("text", "")]
            elif event.kind == "session_ref":
                observed_session = event.payload.get("session_ref") or observed_session
            elif event.kind == "configuration_reported" and event.payload.get("model"):
                effective_model = event.payload["model"]
            elif event.kind == "usage_reported":
                usage = event.payload
            elif event.kind == "run_failed":
                errors.append(str(event.payload.get("message") or "native_run_failed"))
            elif event.kind == "diagnostic":
                diagnostics.append(str(event.payload.get("text") or ""))
        exit_code = await handle.process.wait()
        await stderr_task
        return exit_code, "".join(stderr_chunks)

    try:
        exit_code, stderr_text = await asyncio.wait_for(_collect(), timeout=timeout)
    except asyncio.TimeoutError:
        await adapter.cancel(handle, "timeout")
        return {
            "agent": agent,
            "adapter": adapter_id,
            "status": "timeout",
            "elapsed_s": round(time.monotonic() - started, 2),
            "session_ref": observed_session,
            "model": effective_model,
            "text": "\n".join(texts).strip(),
            "error": f"timeout after {timeout}s",
            "usage": usage,
        }
    finally:
        cfg_path.unlink(missing_ok=True)
        cfg_path.with_suffix(".mcp.json").unlink(missing_ok=True)

    elapsed = round(time.monotonic() - started, 2)
    final_text = "\n\n".join(part for part in texts if part).strip()
    if exit_code != 0 or errors:
        raw_err = "\n".join(errors + diagnostics) + ("\n" + stderr_text if stderr_text else "")
        return {
            "agent": agent,
            "adapter": adapter_id,
            "status": "failed",
            "elapsed_s": elapsed,
            "session_ref": observed_session,
            "model": effective_model,
            "text": final_text,
            "error": classify_failure(raw_err),
            "error_detail": raw_err.strip()[:300],
            "usage": usage,
        }
    return {
        "agent": agent,
        "adapter": adapter_id,
        "status": "ok",
        "elapsed_s": elapsed,
        "session_ref": observed_session,
        "model": effective_model,
        "text": final_text,
        "error": None,
        "usage": usage,
    }


async def run_headless(
    task_text: str,
    *,
    cwd: Path | str = ".",
    agent: str = "auto",
    mode: str = "quick_triage",
    write: bool = False,
    session_ref: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    no_mcp: bool = False,
    timeout: int = 180,
    data_dir: Path | None = None,
) -> dict:
    if not task_text or not task_text.strip():
        raise DomainError("empty_goal", "任务描述不能为空", 422)
    resolved_data = (data_dir or Path.home() / ".plypath-vnext").expanduser().resolve()
    resolved_cwd = Path(cwd).expanduser().resolve()
    if not resolved_cwd.is_dir():
        raise DomainError("not_directory", f"工作目录不存在：{resolved_cwd}", 422)

    spec = modes.get_mode(mode)
    workspace_mode = "isolated_write" if (write and not spec.readonly_preferred) or write else "read_only"
    if not write and not spec.readonly_preferred:
        # Safe default in headless CLI unless user explicitly grants --write.
        workspace_mode = "read_only"
    chosen = normalize_agent(agent)
    health = HealthStore(resolved_data)
    skipped: list[dict] = []

    if chosen == "auto":
        candidates = []
        for name in AUTO_ORDER:
            _, exe = AGENT_SPECS[name]
            if not shutil.which(exe):
                skipped.append({"agent": name, "reason": "cli_not_installed", "remaining_human": "permanent"})
                continue
            cd = health.cooldown_for(name)
            if cd:
                skipped.append(
                    {
                        "agent": name,
                        "category": cd["category"],
                        "reason": cd["reason"],
                        "remaining_human": cd["remaining_human"],
                    }
                )
                continue
            candidates.append(name)
        if not candidates:
            raise DomainError("no_available_agent", f"无可用 CLI（已跳过：{skipped}）", 422)
    else:
        if session_ref:
            candidates = [chosen]
        else:
            candidates = [chosen]

    prompt = _compile_headless_prompt(
        task_text, spec.id, resolved_cwd, workspace_mode, resolved_data, resuming=bool(session_ref)
    )

    attempts: list[dict] = []
    final: dict | None = None
    for candidate in candidates:
        result = await _execute_once(
            candidate,
            prompt,
            resolved_cwd,
            workspace_mode,
            spec,
            resolved_data,
            session_ref=session_ref,
            model=model,
            reasoning_effort=reasoning_effort,
            no_mcp=no_mcp,
            timeout=timeout,
        )
        if result["status"] == "ok":
            health.clear(candidate)
            final = result
            attempts.append(result)
            break
        err_text = f"{result.get('error') or ''} {result.get('error_detail') or ''}".strip()
        cd = health.record_failure(candidate, err_text)
        if cd:
            result["cooldown_recorded"] = cd
        attempts.append(result)
        final = result
        if chosen != "auto":
            break

    assert final is not None
    return {
        "mode": spec.id,
        "mode_label": spec.label,
        "workspace_mode": workspace_mode,
        "cwd": str(resolved_cwd),
        "agent": final["agent"],
        "status": final["status"],
        "elapsed_s": final["elapsed_s"],
        "model": final.get("model"),
        "session_ref": final.get("session_ref"),
        "text": final.get("text", ""),
        "error": final.get("error"),
        "error_detail": final.get("error_detail"),
        "usage": final.get("usage"),
        "skipped_channels": skipped,
        "attempts": [
            {
                "agent": item["agent"],
                "status": item["status"],
                "elapsed_s": item["elapsed_s"],
                "error": item.get("error"),
                "cooldown_recorded": item.get("cooldown_recorded"),
            }
            for item in attempts
        ],
    }
