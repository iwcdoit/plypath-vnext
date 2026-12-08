"""Local attachment storage shared by drafts, messages and native runtimes."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .domain import DomainError, new_id, now

MAX_BYTES = 200 * 1024 * 1024
MAX_FILES = 20
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def mime(path: Path, name: str) -> str:
    with path.open("rb") as stream:
        header = stream.read(16)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header[:6] in {b"GIF87a", b"GIF89a"}:
        return "image/gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"
    guessed = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return "application/octet-stream" if guessed in IMAGE_MIMES | {"text/html", "image/svg+xml"} else guessed


def draft(kernel, key: str) -> list[dict]:
    return [
        a
        for a in kernel.store.list("attachments", task_id=None)
        if a.get("draft_key") == key and not a.get("discarded")
    ]


def allocate(kernel, filename: str) -> tuple[str, Path]:
    name = Path(filename.replace("\\", "/")).name.strip()
    if not name or name in {".", ".."} or len(name.encode()) > 240 or any(ord(ch) < 32 for ch in name):
        raise DomainError("invalid_filename", "文件名无效或过长", 422)
    identity = new_id("A")
    folder = kernel.artifacts.root / ".attachments" / identity
    folder.mkdir(parents=True, mode=0o700)
    return identity, folder / name


def register(kernel, identity: str, path: Path, key: str) -> dict:
    if path.stat().st_size > MAX_BYTES:
        raise DomainError("attachment_too_large", "单个附件不能超过 200 MB", 413)
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    value = dict(
        id=identity,
        task_id=None,
        draft_key=key,
        filename=path.name,
        checksum=checksum,
        path_ref=str(path.relative_to(kernel.artifacts.root)),
        size=path.stat().st_size,
        mime_type=mime(path, path.name),
        created_at=now(),
    )
    with kernel.store.transaction():
        existing = draft(kernel, key)
        duplicate = next((a for a in existing if a["checksum"] == checksum), None)
        if duplicate:
            path.unlink()
            path.parent.rmdir()
            return duplicate
        if len(existing) >= MAX_FILES:
            raise DomainError("too_many_attachments", "每次最多添加 20 个附件", 422)
        return kernel.store.insert("attachments", value)


def import_file(kernel, path: str, key: str) -> dict:
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file() or source.stat().st_size > MAX_BYTES:
        raise DomainError("invalid_attachment", "请选择 200 MB 以内的普通文件", 422)
    identity, destination = allocate(kernel, source.name)
    try:
        shutil.copyfile(source, destination)
        destination.chmod(0o600)
        return register(kernel, identity, destination, key)
    except BaseException:
        destination.unlink(missing_ok=True)
        if destination.parent.exists():
            destination.parent.rmdir()
        raise


def bind(kernel, ids: list[str] | None, task_id: str) -> list[str]:
    """Called inside the same transaction that queues the user turn."""
    if len(ids or []) > MAX_FILES:
        raise DomainError("too_many_attachments", "每次最多添加 20 个附件", 422)
    result = []
    for identity in dict.fromkeys(ids or []):
        value = kernel.store.get("attachments", identity)
        if value.get("discarded") or value.get("task_id") not in {None, task_id}:
            raise DomainError("attachment_unavailable", "附件已移除或属于其他任务，请重新添加", 409)
        duplicate = next(
            (
                a
                for a in kernel.store.list("attachments", task_id=task_id)
                if a["checksum"] == value["checksum"]
            ),
            None,
        )
        if duplicate:
            result.append(duplicate["id"])
            if duplicate["id"] != identity:
                kernel.store.patch("attachments", identity, draft_key=None, discarded=True)
        else:
            kernel.store.patch("attachments", identity, task_id=task_id, draft_key=None)
            result.append(identity)
    return list(dict.fromkeys(result))


def public(kernel, value: dict) -> dict:
    try:
        path = kernel.artifacts.resolve(value["path_ref"])
    except DomainError:
        path = None
    return {
        **{key: value.get(key) for key in ("id", "task_id", "filename", "checksum", "created_at")},
        "available": path is not None,
        "size": value.get("size", path.stat().st_size if path else 0),
        "mime_type": value.get("mime_type")
        or (mime(path, value["filename"]) if path else "application/octet-stream"),
    }


def run_inputs(kernel, run: dict) -> list[dict]:
    messages = kernel.store.list("messages", task_id=run["task_id"])
    selected = {
        identity for m in messages if m["epoch"] == run["epoch"] for identity in m.get("attachment_ids", [])
    }
    values = []
    for value in kernel.store.list("attachments", task_id=run["task_id"]):
        if value["id"] in selected:
            metadata = public(kernel, value)
            if metadata["available"]:
                original = kernel.artifacts.resolve(value["path_ref"])
                if metadata["mime_type"].startswith("image/") and (
                    metadata["mime_type"] not in IMAGE_MIMES or metadata["size"] > 2_500_000
                ):
                    from .media import preview

                    image, _ = preview(kernel, value, "image")
                    values.append(
                        {
                            **metadata,
                            "mime_type": "image/jpeg",
                            "path": str(image),
                            "original_path": str(original),
                        }
                    )
                else:
                    values.append({**metadata, "path": str(original)})
    return values


def read_for_agent(kernel, run: dict, arguments: dict) -> dict:
    if set(arguments) - {"attachment_id", "offset", "frame_seconds", "page_index"}:
        raise DomainError("invalid_attachment_request", "附件读取参数无效", 422)
    value = kernel.store.get("attachments", arguments.get("attachment_id", ""))
    if value.get("task_id") != run["task_id"]:
        raise DomainError("attachment_scope", "此附件不属于当前任务", 403)
    metadata = public(kernel, value)
    path = kernel.artifacts.resolve(value["path_ref"])
    metadata["path"] = str(path)
    content = [{"type": "text", "text": json.dumps(metadata, ensure_ascii=False)}]
    kind = metadata["mime_type"]
    if (
        kind.startswith("video/")
        or kind == "application/pdf"
        or kind.startswith("image/")
        and (kind not in IMAGE_MIMES or path.stat().st_size > 2_500_000)
    ):
        from .media import preview

        mode = "video" if kind.startswith("video/") else "pdf" if kind == "application/pdf" else "image"
        position = arguments.get("frame_seconds", 0) if mode == "video" else arguments.get("page_index", 0)
        if not isinstance(position, (int, float)):
            raise DomainError("invalid_media_position", "请指定有效的页码或视频秒数", 422)
        image, info = preview(kernel, value, mode, position)
        content.append(
            {
                "type": "text",
                "text": json.dumps(
                    {**info, "evidence_scope": "仅此次所选画面/页面，可自主选择其他时间点或页码继续取证。"},
                    ensure_ascii=False,
                ),
            }
        )
        content.append(
            {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(image.read_bytes()).decode()}
        )
    elif kind in IMAGE_MIMES and path.stat().st_size <= 2_500_000:
        content.append(
            {
                "type": "image",
                "mimeType": metadata["mime_type"],
                "data": base64.b64encode(path.read_bytes()).decode(),
            }
        )
    elif path.suffix.lower() in {".docx", ".xlsx", ".pptx"}:
        text = office_text(path)
        offset = arguments.get("offset", 0)
        if not isinstance(offset, int) or offset < 0:
            raise DomainError("invalid_offset", "读取位置无效", 422)
        content.append(
            {
                "type": "text",
                "text": f"文档文本摘取，字符位置 {offset}–{offset + len(text[offset : offset + 48000])}，完整格式与媒体保留在原文件中：\n"
                + text[offset : offset + 48000],
            }
        )
    else:
        offset = arguments.get("offset", 0)
        if not isinstance(offset, int) or not 0 <= offset <= MAX_BYTES:
            raise DomainError("invalid_offset", "读取位置无效", 422)
        with path.open("rb") as stream:
            stream.seek(offset)
            data = stream.read(48000)
        try:
            if b"\0" in data:
                raise UnicodeError
            text = data.decode("utf-8")
            content.append(
                {
                    "type": "text",
                    "text": f"文件内容，字节位置 {offset}–{offset + len(data)}（按需用 offset 继续读取）\n"
                    + text,
                }
            )
        except UnicodeError:
            content.append(
                {
                    "type": "text",
                    "text": "原文件已在上方 path 保留。请使用 Runtime 原有的 read_image、文档技能或媒体工具读取；当前文件没有转换为文本。",
                }
            )
    with kernel.store.transaction():
        kernel.store.event(
            run["task_id"],
            "attachment.read",
            {"attachment_id": value["id"], "profile_id": run["profile_id"]},
            run["id"],
        )
    return {"_mcp_content": content}


def office_text(path: Path) -> str:
    texts = []
    try:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                if not (
                    member.filename == "word/document.xml"
                    or member.filename.startswith(("xl/sharedStrings", "xl/worksheets/", "ppt/slides/slide"))
                    and member.filename.endswith(".xml")
                ):
                    continue
                if member.file_size > 10 * 1024 * 1024 or sum(len(t) for t in texts) > 200000:
                    texts.append("文本摘取达到上限；请用原生文档技能读取原文件。")
                    break
                root = ElementTree.fromstring(archive.read(member))
                texts.append(
                    member.filename
                    + "\n"
                    + " ".join(
                        part.text
                        for part in root.iter()
                        if part.text and part.tag.rsplit("}", 1)[-1] in {"t", "v", "f"}
                    )
                )
    except (zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise DomainError(
            "document_decode_failed", "此文档无法摘取文本，请使用原生文档技能读取原文件", 422
        ) from exc
    return "\n\n".join(texts)
