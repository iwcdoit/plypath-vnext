"""Attachment persistence and native wire contracts, without provider inference."""

import asyncio
import base64
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plypath import attachments
from plypath.adapters.native import NativeAdapter
from plypath.api import create_app
from plypath.context import compile_context
from plypath.domain import DomainError

from .conftest import start_run

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg=="
)


def test_stream_upload_and_draft_restore_bind_atomically_before_any_run(kernel, repo):
    with TestClient(
        create_app(kernel.data_dir, run_agents=False), headers={"X-Plypath-Request": "1"}
    ) as client:
        response = client.post("/api/attachments/upload?filename=截图.png&draft_key=new", content=PNG)
        assert response.status_code == 200, response.text
        image = response.json()
        assert image["mime_type"] == "image/png" and image["filename"] == "截图.png"
        assert client.get("/api/attachments/draft").json() == [image]
        assert client.get("/api/tasks").json() == []
        duplicate = client.post(
            "/api/attachments/upload?filename=again.png&draft_key=new", content=PNG
        ).json()
        assert duplicate["id"] == image["id"]
        project = client.post("/api/projects", json={"path": str(repo)}).json()
        body = {
            "project_id": project["id"],
            "goal": "检查图片",
            "owner_profile_id": "codex-local",
            "attachment_ids": [image["id"]],
            "request_id": "image-task",
        }
        task = client.post("/api/tasks", json=body).json()
        assert "id" in task, task
        assert client.post("/api/tasks", json=body).json()["id"] == task["id"]
        assert len(client.get(f"/api/tasks/{task['id']}/runs").json()) == 1
        detail = client.get(f"/api/tasks/{task['id']}/workbench").json()
        assert detail["messages"][0]["attachment_ids"] == [image["id"]]
        assert detail["attachments"][0]["id"] == image["id"]
        assert client.get("/api/attachments/draft").json() == []
        assert client.get(f"/api/attachments/{image['id']}/content").content == PNG
        assert client.post(f"/api/attachments/{image['id']}/discard", json={}).status_code == 409


def test_import_survives_original_temp_file_removal_and_new_sessions(kernel, repo, tmp_path):
    source = tmp_path / "来自微信的图片.png"
    source.write_bytes(PNG)
    staged = attachments.import_file(kernel, str(source), "new")
    source.unlink()
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "image", "codex-local", attachment_ids=[staged["id"]])
    run = kernel.store.list("runs", task_id=task["id"])[0]
    start_run(kernel, run)
    prompt, _ = compile_context(kernel, run)
    assert staged["filename"] in prompt and "read_attachment" in prompt
    inputs = attachments.run_inputs(kernel, run)
    assert len(inputs) == 1 and Path(inputs[0]["path"]).read_bytes() == PNG
    # Resumed sessions also receive the durable file references.
    prompt, _ = compile_context(kernel, {**run, "session_ref": "native-existing"})
    assert staged["filename"] in prompt


def test_followup_attachments_keep_history_deduplicate_and_are_available_to_workers(kernel, task, tmp_path):
    text = tmp_path / "说明.md"
    text.write_text("# 用户材料\n\n保留历史和证据。\n")
    staged = attachments.import_file(kernel, str(text), "task:" + task["id"])
    request = dict(attachment_ids=[staged["id"]])
    kernel.new_message(task["id"], "补充文档", "followup-file", **request)
    assert kernel.new_message(task["id"], "补充文档", "followup-file", **request)["epoch"] == 2
    latest = kernel.store.list("runs", task_id=task["id"])[-1]
    start_run(kernel, latest)
    value = attachments.read_for_agent(kernel, latest, {"attachment_id": staged["id"]})
    assert "用户材料" in value["_mcp_content"][1]["text"]
    worker = {**latest, "purpose": "collaborator", "profile_id": "deepseek-local"}
    assert attachments.read_for_agent(kernel, worker, {"attachment_id": staged["id"]})["_mcp_content"]
    # Another upload of the same file in a later turn links the same durable material.
    again = attachments.import_file(kernel, str(text), "task:" + task["id"])
    kernel.new_message(task["id"], "再次引用", "same-file-next-turn", attachment_ids=[again["id"]])
    assert len(kernel.store.list("attachments", task_id=task["id"])) == 1
    assert kernel.store.list("messages", task_id=task["id"])[-1]["attachment_ids"] == [staged["id"]]


def test_image_tool_returns_native_mcp_image_block_and_rejects_other_task(kernel, task, tmp_path):
    source = tmp_path / "image.png"
    source.write_bytes(PNG)
    value = attachments.import_file(kernel, str(source), "new")
    with kernel.store.transaction():
        attachments.bind(kernel, [value["id"]], task["id"])
    run = kernel.store.list("runs", task_id=task["id"])[0]
    result = attachments.read_for_agent(kernel, run, {"attachment_id": value["id"]})
    image = result["_mcp_content"][1]
    assert image["type"] == "image" and image["mimeType"] == "image/png"
    assert base64.b64decode(image["data"]) == PNG
    with pytest.raises(DomainError, match="不属于"):
        attachments.read_for_agent(kernel, {**run, "task_id": "another-task"}, {"attachment_id": value["id"]})


@pytest.mark.parametrize("profile_id", ["codex-local", "claude-local", "deepseek-local", "opencode-local"])
def test_material_contract_is_runtime_independent(kernel, repo, tmp_path, profile_id):
    source = tmp_path / "report.csv"
    source.write_text("id,result\n1,passed\n")
    staged = attachments.import_file(kernel, str(source), "new")
    with kernel.store.transaction():
        kernel.store.patch("agent_profiles", profile_id, enabled=True)
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project["id"], "read file", profile_id, attachment_ids=[staged["id"]])
    run = kernel.store.list("runs", task_id=task["id"])[0]
    assert attachments.run_inputs(kernel, run)[0]["filename"] == "report.csv"
    assert (
        "1,passed"
        in attachments.read_for_agent(kernel, run, {"attachment_id": staged["id"]})["_mcp_content"][1]["text"]
    )


def test_codex_image_flags_are_forwarded_for_new_and_resumed_turns(kernel, tmp_path):
    source = tmp_path / "image.png"
    source.write_bytes(PNG)
    adapter = NativeAdapter("codex_cli")
    profile = kernel.store.get("agent_profiles", "codex-local")
    request = {
        "workspace_mode": "read_only",
        "prompt": "read",
        "attachments": [{"path": str(source), "mime_type": "image/png"}],
    }
    for session in (None, "session-fixture"):
        argv, _ = adapter.command(profile, {**request, "session_ref": session})
        assert argv[argv.index("--image") + 1] == str(source)
        assert argv.index("--image") > argv.index("exec")
        assert ("resume" in argv) == bool(session)


def test_claude_stream_json_contains_real_image_bytes(kernel, tmp_path, monkeypatch):
    source = tmp_path / "image.png"
    source.write_bytes(PNG)
    capture = tmp_path / "wire.json"
    executable = tmp_path / "fake-claude"
    executable.write_text(
        "#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\nPath("
        + repr(str(capture))
        + ").write_text(sys.stdin.read())\n"
    )
    executable.chmod(0o755)
    profile = {**kernel.store.get("agent_profiles", "claude-local"), "executable": str(executable)}
    request = {
        "cwd": str(tmp_path),
        "workspace_mode": "isolated_write",
        "prompt": "真实图片输入",
        "bridge_env": {"PLYPATH_RPC_SOCKET": "fixture", "PLYPATH_RPC_TOKEN": "fixture"},
        "attachments": [{"path": str(source), "mime_type": "image/png"}],
    }
    adapter = NativeAdapter("claude_code_cli")
    assert "--input-format" in adapter.command(profile, request)[0]

    async def scenario():
        handle = await adapter.start(profile, request)
        await handle.process.wait()

    asyncio.run(scenario())
    wire = json.loads(capture.read_text())
    assert wire["message"]["content"][0]["text"] == request["prompt"]
    assert base64.b64decode(wire["message"]["content"][1]["source"]["data"]) == PNG


def test_video_range_preview_and_original_documents_are_preserved(tmp_path):
    with TestClient(
        create_app(tmp_path / "state", run_agents=False), headers={"X-Plypath-Request": "1"}
    ) as client:
        for name, data in (
            ("recording.mp4", b"fake codec fixture"),
            ("document.docx", b"PK\x03\x04\0doc"),
            ("unsafe.svg", b"<svg onload='alert(1)'/>"),
        ):
            item = client.post("/api/attachments/upload", params={"filename": name}, content=data).json()
            response = client.get(f"/api/attachments/{item['id']}/content", headers={"Range": "bytes=0-3"})
            assert response.status_code == 206 and response.content == data[:4]
            if name.endswith("svg"):
                assert response.headers["content-type"] == "application/octet-stream"
            assert client.get(f"/api/attachments/{item['id']}/content").content == data
        assert client.post(
            "/api/attachments/import", json={"paths": [str(tmp_path / "missing")], "draft_key": "new"}
        ).json()["errors"]


def test_bad_attachment_rolls_back_new_turn_and_cannot_launch_another_run(kernel, task):
    before = kernel.task(task["id"])
    with pytest.raises(DomainError):
        kernel.new_message(task["id"], "bad file", "bad", attachment_ids=["missing"])
    assert kernel.task(task["id"])["epoch"] == before["epoch"]
    assert len(kernel.store.list("runs", task_id=task["id"])) == 1


@pytest.mark.parametrize(
    "extension,entry,xml",
    [
        (
            "docx",
            "word/document.xml",
            '<w:document xmlns:w="word"><w:t>跨服务目标与验收依据</w:t></w:document>',
        ),
        (
            "xlsx",
            "xl/worksheets/sheet1.xml",
            "<worksheet><row><c><v>42</v><f>SUM(A1:A3)</f></c></row></worksheet>",
        ),
        ("pptx", "ppt/slides/slide1.xml", "<slide><t>关键决策和交付边界</t></slide>"),
    ],
)
def test_office_materials_return_text_without_losing_original_bytes(
    kernel, task, tmp_path, extension, entry, xml
):
    source = tmp_path / ("material." + extension)
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(entry, xml)
    staged = attachments.import_file(kernel, str(source), "new")
    with kernel.store.transaction():
        attachments.bind(kernel, [staged["id"]], task["id"])
    run = kernel.store.list("runs", task_id=task["id"])[0]
    result = attachments.read_for_agent(kernel, run, {"attachment_id": staged["id"]})
    assert entry in result["_mcp_content"][1]["text"]
    assert kernel.artifacts.resolve(staged["path_ref"]).read_bytes() == source.read_bytes()


def pdf_fixture(path):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R >>",
        b"<< /Length 23 >>\nstream\n1 0 0 rg 20 20 80 80 re f\nendstream",
    ]
    data = b"%PDF-1.4\n"
    offsets = [0]
    for i, content in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{i} 0 obj\n".encode() + content + b"\nendobj\n"
    start = len(data)
    data += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode() + b"".join(
        f"{i:010d} 00000 n \n".encode() for i in offsets[1:]
    )
    data += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    path.write_bytes(data)


@pytest.mark.skipif(sys.platform != "darwin", reason="actual PDFKit and AVFoundation decoders")
def test_pdf_page_and_video_frame_are_real_native_images_for_any_mcp_runtime(kernel, task, tmp_path):
    source = tmp_path / "page.pdf"
    pdf_fixture(source)
    staged = attachments.import_file(kernel, str(source), "new")
    with kernel.store.transaction():
        attachments.bind(kernel, [staged["id"]], task["id"])
    run = kernel.store.list("runs", task_id=task["id"])[0]
    result = attachments.read_for_agent(kernel, run, {"attachment_id": staged["id"], "page_index": 0})
    assert result["_mcp_content"][-1]["type"] == "image"
    assert base64.b64decode(result["_mcp_content"][-1]["data"]).startswith(b"\xff\xd8")
    assert json.loads(result["_mcp_content"][1]["text"])["page_count"] == 1
    with pytest.raises(DomainError):
        attachments.read_for_agent(kernel, run, {"attachment_id": staged["id"], "page_index": 7})
    video = Path(__file__).parents[1] / "artifacts/review-attachments-2026-11-16/sample-recording.mp4"
    if video.exists():
        item = attachments.import_file(kernel, str(video), "new")
        with kernel.store.transaction():
            attachments.bind(kernel, [item["id"]], task["id"])
        frame = attachments.read_for_agent(kernel, run, {"attachment_id": item["id"], "frame_seconds": 0.3})
        metadata = json.loads(frame["_mcp_content"][1]["text"])
        assert abs(metadata["actual_seconds"] - 0.3) < 0.05 and metadata["duration_seconds"] >= 0.9
        assert base64.b64decode(frame["_mcp_content"][-1]["data"]).startswith(b"\xff\xd8")
        assert kernel.artifacts.resolve(item["path_ref"]).read_bytes() == video.read_bytes()


def test_stdio_bridge_preserves_image_blocks_instead_of_serializing_them_as_text(tmp_path):
    from plypath.bridge import command

    async def scenario():
        response = {
            "_mcp_content": [
                {"type": "image", "mimeType": "image/png", "data": base64.b64encode(PNG).decode()}
            ]
        }
        socket = Path("/tmp") / f"plypath-image-{os.getpid()}-{tmp_path.name[-8:]}.sock"

        async def handle(reader, writer):
            request = json.loads(await reader.readline())
            assert request["method"] == "read_attachment" and request["token"] == "qa"
            writer.write(json.dumps(response).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_unix_server(handle, path=socket)
        async with server:
            process = await asyncio.create_subprocess_exec(
                *command(),
                env={**os.environ, "PLYPATH_RPC_SOCKET": str(socket), "PLYPATH_RPC_TOKEN": "qa"},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            message = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "read_attachment", "arguments": {"attachment_id": "fixture"}},
            }
            stdout, _ = await process.communicate(json.dumps(message).encode() + b"\n")
            block = json.loads(stdout)["result"]["content"][0]
            assert block["type"] == "image" and base64.b64decode(block["data"]) == PNG

    asyncio.run(scenario())
