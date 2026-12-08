"""Prepare three-way merges away from the user's working directory."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import diffs
from .domain import DomainError
from .workspace import git


def commit_merge(path: str) -> str:
    git(
        path,
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "commit.gpgSign=false",
        "-c",
        "user.name=Plypath",
        "-c",
        "user.email=local@plypath.invalid",
        "commit",
        "--no-edit",
        "-m",
        "Merge Plypath delivery",
    )
    return git(path, "rev-parse", "HEAD").stdout.strip()


def conflicts(path: str) -> list[str]:
    return (
        git(path, "diff", "--name-only", "-z", "--diff-filter=U").stdout.rstrip("\0").split("\0")
        if git(path, "ls-files", "-u").stdout
        else []
    )


def prepare(workspaces, member: dict, action_id: str) -> dict:
    info = workspaces.integration_target({"root_path": member["root_path"]}, member)
    if info["dirty"]:
        raise DomainError("dirty_target", "目标工作区有未提交改动，请先提交或暂存后重新检查")
    if info["target_branch"] != member["target_branch"]:
        raise DomainError("wrong_target_branch", "请将目标仓库切回确认中的分支后重新检查")
    head = info["base_commit"]
    incoming = member["commit"]
    if (
        member.get("prepared_for_branch") == member["target_branch"]
        and member.get("prepared_commit")
        and member["prepared_commit"] != incoming
    ):
        if git(
            info["root_path"], "merge-base", "--is-ancestor", member["expected_head"], head, check=False
        ).returncode:
            raise DomainError("target_rewritten", "目标分支被重写，原合并结果已保留，请人工核对基线")
        incoming = member["prepared_commit"]
    value = {
        **member,
        "expected_head": head,
        "conflict_files": [],
        "message": None,
        "prepared_for_branch": member["target_branch"],
    }
    if not git(info["root_path"], "merge-base", "--is-ancestor", incoming, head, check=False).returncode:
        return {**value, "prepared_commit": head, "merge_state": "already_integrated", "state": "integrated"}
    if not git(info["root_path"], "merge-base", "--is-ancestor", head, incoming, check=False).returncode:
        return {**value, "prepared_commit": incoming, "merge_state": "fast_forward", "state": "pending"}
    key = hashlib.sha256((action_id + info["root_path"] + head + incoming).encode()).hexdigest()[:28]
    path = workspaces.root / ".integrations" / key
    path.parent.mkdir(exist_ok=True, mode=0o700)
    if not path.exists():
        git(info["root_path"], "worktree", "add", "--detach", str(path), head)
        result = git(
            path,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgSign=false",
            "merge",
            "--no-commit",
            "--no-ff",
            incoming,
            check=False,
        )
        if result.returncode and not conflicts(str(path)):
            raise DomainError("merge_prepare_failed", result.stderr.strip() or result.stdout.strip())
    current = git(path, "rev-parse", "HEAD").stdout.strip()
    files = conflicts(str(path))
    if files:
        return {
            **value,
            "prepared_commit": None,
            "preparation_path": str(path),
            "conflict_files": files,
            "merge_state": "conflict",
            "state": "conflict",
            "message": f"{len(files)} 个文件需要选择或编辑合并结果",
        }
    if current == head:
        if not git(path, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).stdout:
            raise DomainError("merge_prepare_interrupted", "合并准备曾中断，请查看独立合并工作区")
        current = commit_merge(str(path))
    for parent in (head, incoming):
        if git(path, "merge-base", "--is-ancestor", parent, current, check=False).returncode:
            raise DomainError("merge_prepare_changed", "合并工作区版本已改变，请检查后重试")
    return {
        **value,
        "prepared_commit": current,
        "preparation_path": str(path),
        "merge_state": "merged",
        "state": "pending",
    }


def conflict_file(member: dict, file_id: int) -> dict:
    files = member.get("conflict_files") or []
    if file_id < 0 or file_id >= len(files):
        raise DomainError("conflict_file_missing", "冲突文件已处理，请刷新列表", 409)
    file = files[file_id]
    path = member["preparation_path"]
    entries = git(path, "ls-files", "--unmerged", "-z", "--", file).stdout.rstrip("\0").split("\0")
    stages = {
        int(line.split("\t", 1)[0].split()[2]): line.split("\t", 1)[0].split()[0] for line in entries if line
    }
    sides = {
        key: diffs.blob(path, f":{stage}", file) if stage in stages else diffs.blob(path, "", None)
        for key, stage in (("base", 1), ("target", 2), ("delivery", 3))
    }
    binary = any(side["text"] is None for side in sides.values()) or any(
        mode != "100644" and mode != "100755" for mode in stages.values()
    )
    destination = Path(path) / file
    content = (
        None
        if binary
        or destination.is_symlink()
        or not destination.is_file()
        or destination.stat().st_size > diffs.MAX_TEXT_BYTES
        else destination.read_text()
    )
    return {"path": file, **sides, "result": content, "editable": not binary}


def resolve(member: dict, file_id: int, *, content: str | None, choice: str | None) -> dict:
    value = conflict_file(member, file_id)
    path = Path(member["preparation_path"])
    destination = path / value["path"]
    if not destination.resolve().is_relative_to(path.resolve()) or destination.is_symlink():
        raise DomainError("conflict_path_unsupported", "链接文件请在独立合并工作区中处理后重新检查")
    if choice in {"target", "delivery"}:
        stage = "--ours" if choice == "target" else "--theirs"
        if not value[choice]["exists"]:
            git(path, "rm", "--", value["path"])
        else:
            git(path, "checkout", stage, "--", value["path"])
            git(path, "add", "--", value["path"])
    elif content is not None and value["editable"]:
        if len(content.encode()) > diffs.MAX_TEXT_BYTES or re.search(
            r"^(<<<<<<< |>>>>>>> )", content, re.MULTILINE
        ):
            raise DomainError("unresolved_markers", "请处理全部冲突标记后保存，文件不能超过 1 MB", 422)
        destination.write_text(content)
        git(path, "add", "--", value["path"])
    else:
        raise DomainError("invalid_resolution", "请选择一个版本或编辑合并结果", 422)
    remaining = conflicts(str(path))
    return {
        **member,
        "conflict_files": remaining,
        "prepared_commit": None if remaining else commit_merge(str(path)),
        "merge_state": "conflict" if remaining else "merged",
        "state": "conflict" if remaining else "pending",
        "message": None,
    }
