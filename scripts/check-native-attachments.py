"""Two bounded native vision turns. Existing evidence is reused; never reruns implicitly."""

import asyncio
import json
import re
import struct
import zlib
from pathlib import Path

from plypath.attachments import import_file
from plypath.kernel import Kernel
from plypath.runtime import Runner
from plypath.workspace import git


async def main():
    root = Path("artifacts/review-attachments-2026-11-16/native-attachments").resolve()
    root.mkdir(parents=True, exist_ok=True)
    report = root / "results.json"
    if report.exists():
        print(report.read_text())
        return
    repo = root / "project"
    if not repo.exists():
        repo.mkdir()
        (repo / "README.md").write_text(
            "Isolated attachment acceptance. No business repositories or services.\n"
        )
        for args in (
            ("init", "-b", "main"),
            ("config", "user.name", "Attachment QA"),
            ("config", "user.email", "qa@plypath.invalid"),
            ("add", "."),
            ("commit", "-m", "fixture"),
        ):
            git(repo, *args)
    width, height = 128, 96
    raw = b"".join(
        b"\0"
        + b"".join(
            bytes(
                (230, 40, 40)
                if x < 64 and y < 48
                else (30, 90, 230)
                if y < 48
                else (30, 170, 70)
                if x < 64
                else (240, 210, 40)
            )
            for x in range(width)
        )
        for y in range(height)
    )

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    image = root / "attachment.png"
    image.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    kernel = Kernel(root / "state")
    project = kernel.register_project(str(repo))
    jobs = []
    for profile in ("codex-local", "deepseek-local"):
        existing = [t for t in kernel.store.list("tasks") if t.get("request_id") == "vision-v1-" + profile]
        if existing:
            jobs.append(existing[0])
            continue
        file = import_file(kernel, str(image), profile)
        options = (
            {"model": "gpt-6.1-terra", "reasoning_effort": "high", "owner_speed": "standard"}
            if profile == "codex-local"
            else {}
        )
        task = kernel.create_task(
            project["id"],
            '请直接观察附件图片，按左上、右上、左下、右下的顺序识别四个象限的颜色。仅返回 JSON，格式为 {"colors":["颜色1","颜色2","颜色3","颜色4"]}。请用中文基本颜色名。可以用 read_attachment 或原生图片工具看图；不要用程序读取像素，不要修改文件，不要查询业务数据。',
            profile,
            max_runs=1,
            workspace_mode="read_only",
            collaboration_preference="never",
            allow_account_balance=profile == "deepseek-local",
            attachment_ids=[file["id"]],
            request_id="vision-v1-" + profile,
            execution_options=options,
        )
        jobs.append(task)
    runner = Runner(kernel)
    await runner.start()
    try:
        deadline = asyncio.get_running_loop().time() + 210
        while asyncio.get_running_loop().time() < deadline:
            runs = kernel.store.list("runs")
            if all(r["state"] not in {"queued", "starting", "running"} for r in runs):
                break
            await asyncio.sleep(0.5)
        else:
            for task in jobs:
                kernel.cancel_task(task["id"])
        results = []
        for task in jobs:
            run = kernel.store.list("runs", task_id=task["id"])[0]
            deliveries = kernel.store.list("deliverables", task_id=task["id"])
            text = deliveries[-1]["summary"] if deliveries else ""
            match = re.search(r'\{\s*"colors"\s*:\s*\[.*?\]\s*\}', text, re.S)
            colors = json.loads(match.group())["colors"] if match else []
            normalized = [re.sub(r"色$", "", c.strip()) for c in colors]
            results.append(
                {
                    "profile_id": task["current_owner"],
                    "task_id": task["id"],
                    "run_id": run["id"],
                    "state": run["state"],
                    "requested_model": run.get("requested_model"),
                    "native_model_hint": run.get("native_model_hint"),
                    "usage": run.get("usage"),
                    "started_at": run.get("started_at"),
                    "ended_at": run.get("ended_at"),
                    "error": run.get("error"),
                    "message": run.get("message"),
                    "colors": colors,
                    "vision_passed": normalized == ["红", "蓝", "绿", "黄"],
                    "summary": text,
                    "attachment_reads": sum(
                        e["kind"] == "attachment.read" for e in kernel.store.events(task["id"])
                    ),
                }
            )
        value = {
            "scope": "new attachment acceptance only",
            "max_native_starts": 2,
            "automatic_retries": 0,
            "results": results,
        }
        report.write_text(json.dumps(value, ensure_ascii=False, indent=2))
        print(report.read_text())
    finally:
        await runner.stop()
        kernel.store.close()


if __name__ == "__main__":
    asyncio.run(main())
