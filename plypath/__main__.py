from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("端口必须是 1 到 65535 之间的整数") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口必须是 1 到 65535 之间的整数")
    return port


def _serve(arguments):
    from .launch import reserve_listener

    listener = reserve_listener(
        arguments.port, arguments.data_dir, native_runs_enabled=not arguments.no_agents
    )
    if listener is None:
        print(f"Plypath 已在运行：http://127.0.0.1:{arguments.port}")
        print("更新代码后，请先在原终端按 Ctrl+C 停止旧服务，再重新启动。")
        return
    try:
        import uvicorn

        from .api import create_app

        config = uvicorn.Config(
            create_app(arguments.data_dir, run_agents=not arguments.no_agents),
            host="127.0.0.1",
            port=arguments.port,
            log_level="info",
        )
        try:
            uvicorn.Server(config).run(sockets=[listener])
        except KeyboardInterrupt:
            pass
    finally:
        listener.close()


def _format_run_markdown(result: dict) -> str:
    skipped = result.get("skipped_channels") or []
    skipped_text = (
        "；".join(f"`{s['agent']}` ({s.get('category', s['reason'])} | 剩余: {s['remaining_human']})" for s in skipped)
        if skipped
        else "无"
    )
    lines = [
        f"> **模式**：`{result['mode']}`（{result['mode_label']}）| **执行通道**：`{result['agent']}` | **权限**：`{result['workspace_mode']}` | **耗时**：`{result['elapsed_s']}s`",
        f"> **自动跳过通道**：{skipped_text}" + (f" | **会话 ID**：`{result['session_ref']}`" if result.get("session_ref") else ""),
        "",
        result.get("text") or f"（无正文输出；状态={result['status']}，错误={result.get('error')}）",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(prog="plypath", description="Plypath 轻量多模型协作枢纽与本地工程工作台")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".plypath-vnext")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="启动本地 Web 工作台")
    serve.add_argument("--port", type=_port, default=8787)
    serve.add_argument("--data-dir", type=Path, default=argparse.SUPPRESS)
    serve.add_argument("--no-agents", action="store_true", help="仅查看工作台，不启动模型")

    doc = commands.add_parser("doctor", help="检查 CLI 与本地环境，不调用模型")
    doc.add_argument("--reset-health", action="store_true", help="清空被动熔断冷却状态（health.json）")

    commands.add_parser("modes", help="列出所有内置与自定义提示词模式（含急查版/常规排查版）")

    run_cmd = commands.add_parser("run", help="无头直跑：按模式调度任意 CLI 执行排查或落地任务")
    run_cmd.add_argument("task", nargs="?", help="任务描述（省略时从 stdin 读取）")
    run_cmd.add_argument("--agent", "--brain", dest="agent", default="auto", help="auto / codex / dsh / agy / claude / gemini")
    run_cmd.add_argument(
        "--mode",
        default="quick_triage",
        help="quick_triage(急查/quick) | investigate(常规排查) | balanced(原生) | exec_plan(执行/exec) | systemic(系统)",
    )
    run_cmd.add_argument("--cwd", type=Path, default=Path("."), help="目标仓库或工作目录")
    run_cmd.add_argument("--write", action="store_true", help="显式允许写入文件（默认只读零副作用）")
    run_cmd.add_argument("--resume", dest="session_ref", default=None, help="续聊上一轮返回的 session_ref")
    run_cmd.add_argument("--model", default=None, help="可选：覆盖模型 ID")
    run_cmd.add_argument("--effort", default=None, help="可选：覆盖推理强度")
    run_cmd.add_argument("--no-mcp", action="store_true", help="屏蔽外部无关 MCP 以加速冷启动")
    run_cmd.add_argument("--timeout", type=int, default=180, help="超时秒数（默认 180s）")
    run_cmd.add_argument("--format", choices=["md", "json"], default="md")

    commands.add_parser("mcp", help="启动标准 stdio MCP Server，供 Antigravity/Claude/Codex/DSH 调度")

    arguments = parser.parse_args()
    if arguments.command == "doctor":
        from .adapters import NativeAdapter
        from .health import HealthStore

        health = HealthStore(arguments.data_dir)
        if arguments.reset_health:
            health.reset()

        async def doctor():
            profiles = [
                ("codex_cli", "codex"),
                ("claude_code_cli", "claude"),
                ("deepseek_harness", "dsh"),
                ("antigravity_cli", "agy"),
                ("gemini_cli", "gemini"),
                ("opencode_cli", "opencode"),
            ]
            cooldowns = health.active_cooldowns()
            for adapter, executable in profiles:
                print(
                    json.dumps(
                        {
                            "adapter": adapter,
                            "cooldown": cooldowns.get(executable),
                            **await NativeAdapter(adapter).probe({"executable": executable}),
                        },
                        ensure_ascii=False,
                    )
                )

        asyncio.run(doctor())
    elif arguments.command == "modes":
        from .modes import list_modes

        print(json.dumps(list_modes(arguments.data_dir), ensure_ascii=False, indent=2))
    elif arguments.command == "mcp":
        from .mcp_server import serve_stdio

        raise SystemExit(serve_stdio(arguments.data_dir))
    elif arguments.command == "run":
        from .domain import DomainError
        from .headless import run_headless

        task_text = arguments.task if arguments.task is not None else sys.stdin.read()
        try:
            result = asyncio.run(
                run_headless(
                    task_text,
                    cwd=arguments.cwd,
                    agent=arguments.agent,
                    mode=arguments.mode,
                    write=arguments.write,
                    session_ref=arguments.session_ref,
                    model=arguments.model,
                    reasoning_effort=arguments.effort,
                    no_mcp=arguments.no_mcp,
                    timeout=arguments.timeout,
                    data_dir=arguments.data_dir,
                )
            )
            if arguments.format == "json":
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(_format_run_markdown(result), end="")
            if result["status"] != "ok":
                raise SystemExit(1)
        except DomainError as exc:
            print(exc.message, file=sys.stderr)
            raise SystemExit(1) from None
    else:
        from .domain import DomainError

        try:
            _serve(arguments)
        except DomainError as exc:
            print(exc.message, file=sys.stderr)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
