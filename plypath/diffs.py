"""Read immutable delivery blobs, never the moving working directory."""

from __future__ import annotations

import hashlib
import subprocess
from functools import lru_cache
from pathlib import PurePosixPath

from .domain import DomainError

MAX_TEXT_BYTES = 1024 * 1024
MAX_EXPORT_BYTES = 64 * 1024 * 1024
DOCUMENT_EXTENSIONS = {".md", ".markdown", ".rst", ".adoc", ".txt", ".pdf", ".docx"}


def _git(root: str, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=30)
    if result.returncode:
        raise DomainError("diff_unavailable", "交付的 Git 快照暂时不可读，请检查仓库是否已移动", 409)
    return result.stdout


@lru_cache(maxsize=64)
def _index(root: str, base: str, commit: str, prefix: str) -> tuple[dict, ...]:
    tokens = _git(
        root, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", base, commit, "--"
    ).split(b"\0")
    files = []
    index = 0
    while index < len(tokens) and tokens[index]:
        status = tokens[index].decode("ascii")
        old = tokens[index + 1].decode("utf-8", "surrogateescape")
        index += 2
        new = old
        if status[0] in {"R", "C"}:
            new = tokens[index].decode("utf-8", "surrogateescape")
            index += 1
        files.append(
            dict(
                path=prefix + new,
                old_path=prefix + old,
                status=status[0],
                root=root,
                base=base,
                commit=commit,
                old=None if status[0] == "A" else old,
                new=None if status[0] == "D" else new,
            )
        )
    return tuple(files)


def comparison(kernel, delivery: dict, scope: str) -> dict:
    """Compare with the original task or the last saved version before this user turn."""
    if scope == "delivery":
        return delivery
    task = kernel.store.get("tasks", delivery["task_id"])
    run = kernel.store.get("runs", delivery["run_id"])
    previous = {}
    if scope == "round" and run["purpose"] == "owner":
        history = kernel.store.list("deliverables", task_id=task["id"])
        previous = next((old for old in reversed(history)
                         if old["epoch"] < delivery["epoch"]
                         and kernel.store.get("runs", old["run_id"])["purpose"] == "owner"), {})

    def base(member, initial, prior):
        return {**member, "base_commit": prior.get("commit") or initial.get("base_commit") or member["base_commit"]}

    if run["purpose"] != "owner":
        return delivery
    projected = {**delivery, "previous_epoch": previous.get("epoch")}
    if delivery.get("repositories"):
        initial = {row["name"]: row for row in task.get("repositories", [])}
        prior = {row["name"]: row for row in previous.get("repositories", [])}
        projected["repositories"] = [
            base(row, initial.get(row["name"], {}), prior.get(row["name"], {})) for row in delivery["repositories"]
        ]
        return projected
    return base(projected, task, previous)


def index(delivery: dict, project: dict) -> list[dict]:
    members = delivery.get("repositories") or [{**delivery, "root_path": project["root_path"]}]
    files = []
    for member in members:
        prefix = member["name"] + "/" if delivery.get("repositories") else ""
        name = member.get("name") or project["name"]
        for row in _index(member["root_path"], member["base_commit"], member["commit"], prefix):
            path = PurePosixPath(row["new"] or row["old"])
            files.append({**row, "repository": name, "document": path.suffix.lower() in DOCUMENT_EXTENSIONS
                          or "docs" in path.parts[:-1]})
    return files


def manifest(delivery: dict, project: dict) -> dict:
    return {
        "version": delivery["commit"],
        "previous_epoch": delivery.get("previous_epoch"),
        "files": [
            {"id": i, **{k: f[k] for k in ("path", "old_path", "status", "commit", "repository", "document")}}
            for i, f in enumerate(index(delivery, project))
        ],
    }


@lru_cache(maxsize=24)
def blob(root: str, commit: str, path: str | None) -> dict:
    if path is None:
        return {"text": "", "size": 0, "exists": False}
    spec = f"{commit}:{path}"
    size = int(_git(root, "cat-file", "-s", spec))
    if size > MAX_TEXT_BYTES:
        return {"text": None, "size": size, "exists": True, "reason": "large"}
    data = _git(root, "cat-file", "blob", spec)
    try:
        if b"\0" in data:
            raise UnicodeError
        text = data.decode("utf-8")
    except UnicodeError:
        return {"text": None, "size": size, "exists": True, "reason": "binary"}
    return {"text": text, "size": size, "exists": True}


def file_item(delivery: dict, project: dict, file_id: int) -> dict:
    files = index(delivery, project)
    if file_id < 0 or file_id >= len(files):
        raise DomainError("diff_file_not_found", "此文件不属于当前交付", 404)
    return files[file_id]


def content(delivery: dict, project: dict, file_id: int) -> dict:
    item = file_item(delivery, project, file_id)
    return {
        "path": item["path"],
        "status": item["status"],
        "base": item["base"],
        "commit": item["commit"],
        "before": blob(item["root"], item["base"], item["old"]),
        "after": blob(item["root"], item["commit"], item["new"]),
    }


def export_document(delivery: dict, project: dict, file_id: int) -> tuple[str, bytes]:
    item = file_item(delivery, project, file_id)
    if not item["document"] or not item["new"]:
        raise DomainError("document_unavailable", "此版本没有可下载的交付文档", 404)
    spec = f'{item["commit"]}:{item["new"]}'
    if int(_git(item["root"], "cat-file", "-s", spec)) > MAX_EXPORT_BYTES:
        raise DomainError("document_too_large", "文档超过 64 MB，请从该交付提交中导出", 413)
    return PurePosixPath(item["new"]).name, _git(item["root"], "cat-file", "blob", spec)


def etag(delivery: dict, suffix: str) -> str:
    return '"' + hashlib.sha256((delivery["id"] + delivery["commit"] + suffix).encode()).hexdigest() + '"'
