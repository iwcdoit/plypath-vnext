from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .domain import DomainError


def repository_version(repositories: list[dict], field: str = "commit") -> str:
    """A manifest identity, never a Git object in an artificial parent repository."""
    manifest = sorted((item["name"], item[field]) for item in repositories)
    return hashlib.sha256(json.dumps(manifest, ensure_ascii=False).encode()).hexdigest()


def git(root: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
    if check and result.returncode:
        raise DomainError("git_error", result.stderr.strip() or result.stdout.strip())
    return result


class Workspaces:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def inspect(self, path: str) -> dict:
        root = Path(path).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise DomainError("not_directory", "请选择项目文件夹", 422)
        result = git(root, "rev-parse", "--show-toplevel", check=False)
        if result.returncode:
            if "not a git repository" in result.stderr.lower():
                raise DomainError(
                    "not_git_repository", "此文件夹不是 Git 仓库，请选择具体仓库或包含仓库的父目录", 422
                )
            raise DomainError(
                "repository_unavailable", "无法读取此 Git 仓库，请检查文件夹的访问权限及 Git 信任设置", 422
            )
        top = Path(result.stdout.strip()).resolve()
        branch = git(top, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        if branch.returncode:
            raise DomainError("detached_head", "请先将项目切到一个本地分支")
        commit = git(top, "rev-parse", "--verify", "HEAD", check=False)
        if commit.returncode:
            raise DomainError("empty_repository", "仓库还没有提交，请完成首次提交后再添加", 422)
        return dict(
            root_path=str(top),
            base_commit=commit.stdout.strip(),
            target_branch=branch.stdout.strip(),
            dirty=bool(git(top, "status", "--porcelain").stdout),
        )

    def discover(self, path: str) -> dict:
        root = Path(path).expanduser().resolve(strict=True)
        # A collection may live inside another repository (for example saved
        # worktrees under an ignored artifacts directory). Do not accidentally
        # register the unrelated enclosing Git root instead of its members.
        collection = (
            root.is_dir()
            and not (root / ".git").exists()
            and any(child.is_dir() and (child / ".git").exists() for child in root.iterdir())
        )
        try:
            info = None if collection else self.inspect(str(root))
        except DomainError as exc:
            if exc.code != "not_git_repository":
                raise
        else:
            if info is not None:
                return {
                    "kind": "repository",
                    "root_path": str(root),
                    "repositories": [
                        {
                            "path": info["root_path"],
                            "name": Path(info["root_path"]).name,
                            "branch": info["target_branch"],
                            "error": None,
                        }
                    ],
                }

        repositories = []
        seen = set()
        for child in sorted(root.iterdir(), key=lambda value: value.name.casefold()):
            if not child.is_dir() or not (child / ".git").exists():
                continue
            candidate = {"path": str(child.resolve()), "name": child.name, "branch": None, "error": None}
            try:
                info = self.inspect(str(child))
                candidate.update(path=info["root_path"], branch=info["target_branch"])
            except DomainError as exc:
                candidate["error"] = exc.message
            except FileNotFoundError:
                candidate["error"] = "文件夹已移动，请重新选择"
            if candidate["path"] not in seen:
                seen.add(candidate["path"])
                repositories.append(candidate)
        if not repositories:
            raise DomainError(
                "not_git_repository", "此文件夹及其直接子目录中没有找到 Git 仓库，请重新选择项目文件夹", 422
            )
        return {"kind": "collection", "root_path": str(root), "repositories": repositories}

    def project_info(self, project: dict) -> dict:
        if not project.get("repositories"):
            return self.inspect(project["root_path"])
        repositories = []
        for member in project["repositories"]:
            info = self.inspect(member["root_path"])
            if info["root_path"] != member["root_path"]:
                raise DomainError("repository_moved", f"{member['name']} 的仓库位置已改变")
            repositories.append({"name": member["name"], **info})
        return dict(
            root_path=project["root_path"],
            kind="multi_repository",
            repositories=repositories,
            base_commit=repository_version(repositories, "base_commit"),
            target_branch=None,
            dirty=any(item["dirty"] for item in repositories),
        )

    def create(self, project: dict, task_id: str, worktree_id: str, base_commit: str, mode: str) -> dict:
        path = self.root / worktree_id
        if project.get("repositories"):
            path.mkdir(mode=0o700)
            members = []
            try:
                for member in project["repositories"]:
                    child = self.create(
                        {"root_path": member["root_path"], "start_commit": member.get("start_commit")},
                        task_id,
                        f"{worktree_id}/{member['name']}",
                        member.get("target_expected_head", member["base_commit"]),
                        mode,
                    )
                    members.append({**member, **child, "name": member["name"]})
            except BaseException:
                # Only remove worktrees created by this failed allocation.
                for member in reversed(members):
                    git(member["root_path"], "worktree", "remove", "--force", member["path"], check=False)
                shutil.rmtree(path)
                raise
            return dict(
                id=worktree_id,
                task_id=task_id,
                path=str(path),
                branch=None,
                base_commit=base_commit,
                repositories=members,
                workspace_mode=mode,
                writer_run_id=None,
                lease_version=0,
            )
        git(project["root_path"], "worktree", "add", "--detach", str(path), project.get("start_commit") or base_commit)
        return dict(
            id=worktree_id,
            task_id=task_id,
            path=str(path),
            branch=None,
            base_commit=base_commit,
            workspace_mode=mode,
            writer_run_id=None,
            lease_version=0,
        )

    def checkpoint(self, workspace: dict) -> dict:
        if workspace.get("repositories"):
            names = {member["name"] for member in workspace["repositories"]}
            extras = [
                child.name
                for child in Path(workspace["path"]).iterdir()
                if child.name not in names and child.name != ".DS_Store"
            ]
            if extras:
                raise DomainError(
                    "unversioned_workspace_files",
                    "集合目录存在未归属仓库的文件，请放入对应子仓库后再交付："
                    + "、".join(sorted(extras)[:10]),
                )
            members, diffs, stats, files = [], [], [], []
            for member in workspace["repositories"]:
                snapshot = self.checkpoint(member)
                # Prefix paths in the real Git diff, so identically named files
                # in different services still open the right hunk in the UI.
                diff = git(
                    member["path"],
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    f"--src-prefix=a/{member['name']}/",
                    f"--dst-prefix=b/{member['name']}/",
                    member["base_commit"],
                    snapshot["commit"],
                    "--",
                ).stdout
                diffs.append(diff)
                stats.append(f"{member['name']}:\n{snapshot['diff_stat']}")
                files.extend(f"{member['name']}/{file}" for file in snapshot["changed_files"])
                members.append(
                    {
                        "name": member["name"],
                        "root_path": member["root_path"],
                        "path": member["path"],
                        "branch": snapshot["branch"],
                        "target_branch": member["target_branch"],
                        "base_commit": member["base_commit"],
                        **{key: value for key, value in snapshot.items() if key != "diff"},
                    }
                )
            return dict(
                commit=repository_version(members),
                repositories=members,
                diff="".join(diffs),
                diff_stat="\n".join(stats),
                changed_files=files,
            )
        root = workspace["path"]
        if workspace["workspace_mode"] == "read_only":
            if git(root, "status", "--porcelain").stdout:
                raise DomainError("readonly_violation", "只读工作区发生变化，不能宣称只读验收通过")
        elif git(root, "status", "--porcelain").stdout:
            git(root, "add", "--all")
            git(
                root,
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "commit.gpgSign=false",
                "-c",
                "user.name=Plypath",
                "-c",
                "user.email=local@plypath.invalid",
                "commit",
                "-m",
                f"Plypath task checkpoint {workspace['task_id']}",
            )
        commit = git(root, "rev-parse", "HEAD").stdout.strip()
        if git(root, "merge-base", "--is-ancestor", workspace["base_commit"], commit, check=False).returncode:
            raise DomainError("baseline_rewritten", "任务分支不再包含原始基线，须人工处理")
        changed = git(root, "diff", "--name-only", "-z", workspace["base_commit"], commit, "--").stdout
        git(root, "update-ref", "refs/plypath/checkpoints/" + commit, commit)
        return dict(
            commit=commit,
            branch=git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip() or None,
            diff=git(
                root, "diff", "--no-ext-diff", "--no-textconv", workspace["base_commit"], commit, "--"
            ).stdout,
            diff_stat=git(root, "diff", "--stat", workspace["base_commit"], commit, "--").stdout,
            changed_files=changed.rstrip("\0").split("\0") if changed else [],
        )

    def integrate(self, project: dict, action: dict, progress=None) -> str:
        self.preflight(project, action, allow_applied=bool(action.get("retry")))
        if action.get("repositories"):
            states = self.integration_progress(project, action)
            for member in states:
                if member["state"] != "integrated":
                    self.integrate({"root_path": member["root_path"]}, member)
                if progress:
                    progress(self.integration_progress(project, action))
            return action["commit"]
        info = self.integration_target(project, action)
        commit = action.get("prepared_commit") or action["commit"]
        if info.get("target_path"):
            git(info["target_path"], "-c", "core.hooksPath=/dev/null", "merge", "--ff-only", commit)
        else:
            # CAS updates an unchecked-out local branch without switching the user's worktree.
            git(project["root_path"], "update-ref", "-m", "Plypath local integration", f"refs/heads/{action['target_branch']}", commit, action["expected_head"])
        return commit

    def integration_target(self, project: dict, action: dict) -> dict:
        if not action.get("target_selected"):
            info = self.inspect(project["root_path"])
            if info["target_branch"] != action["target_branch"]:
                raise DomainError("wrong_target_branch", "目标工作区当前分支已改变，请重新选择目标分支")
            return {**info, "target_path": info["root_path"]}
        branch = action["target_branch"]
        if git(project["root_path"], "check-ref-format", f"refs/heads/{branch}", check=False).returncode:
            raise DomainError("invalid_branch", "请选择有效的本地分支", 422)
        head = git(project["root_path"], "rev-parse", "--verify", f"refs/heads/{branch}", check=False)
        if head.returncode:
            raise DomainError("branch_missing", "该本地分支已删除，请重新选择", 409)
        location = None
        for block in git(project["root_path"], "worktree", "list", "--porcelain", "-z").stdout.split("\0\0"):
            rows = block.split("\0")
            if f"branch refs/heads/{branch}" in rows:
                location = next(row[len("worktree "):] for row in rows if row.startswith("worktree "))
        return {"root_path": project["root_path"], "base_commit": head.stdout.strip(), "target_branch": branch,
                "target_path": location, "dirty": bool(location and git(location, "status", "--porcelain").stdout)}

    def preflight(self, project: dict, action: dict, *, allow_applied: bool = False):
        if action.get("repositories"):
            expected = {member["name"]: member["root_path"] for member in project["repositories"]}
            selected = {member["name"]: member["root_path"] for member in action["repositories"]}
            if any(expected.get(name) != root for name, root in selected.items()) or set(selected) != set(action.get("changed_repository_names", expected)):
                raise DomainError("project_scope_changed", "确认所绑定的仓库范围已改变")
            manifest = action.get("source_manifest") or action["repositories"]
            if repository_version(manifest) != action["commit"] or any(
                not any(row["name"] == member["name"] and row["commit"] == member["commit"] for row in manifest)
                for member in action["repositories"]
            ):
                raise DomainError("version_mismatch", "仓库提交清单与交付版本不一致")
            states = self.integration_progress(project, action) if allow_applied else action["repositories"]
            for member in states:
                if allow_applied and member["state"] == "integrated":
                    continue
                try:
                    self.preflight({"root_path": member["root_path"]}, member)
                except DomainError as exc:
                    raise DomainError(exc.code, f"{member['name']}：{exc.message}", exc.status) from exc
            return
        info = self.integration_target(project, action)
        if info["dirty"]:
            raise DomainError("dirty_target", "主工作区有未提交改动，已保留任务分支，请先人工处理")
        if info["target_branch"] != action["target_branch"]:
            raise DomainError("wrong_target_branch", "主工作区当前分支已改变，不能执行这次合并")
        if info["base_commit"] != action["expected_head"]:
            raise DomainError("target_moved", "目标分支已更新，请基于新版本重新检查并确认")
        if action.get("conflict_files"):
            raise DomainError("integration_conflict", "请先处理冲突文件，再确认本地合并")
        if git(
            info["root_path"],
            "merge-base",
            "--is-ancestor",
            info["base_commit"],
            action.get("prepared_commit") or action["commit"],
            check=False,
        ).returncode:
            raise DomainError("integration_conflict", "任务提交无法快进集成，保留分支供人工解决冲突")

    def reconcile(self, project: dict, action: dict) -> str | None:
        if action.get("repositories"):
            states = self.integration_progress(project, action)
            return action["commit"] if all(member["state"] == "integrated" for member in states) else None
        try:
            info = self.integration_target(project, action)
        except DomainError:
            return None
        if info["target_branch"] != action["target_branch"]:
            return None
        if not git(
            project["root_path"],
            "merge-base",
            "--is-ancestor",
            action.get("prepared_commit") or action["commit"],
            info["base_commit"],
            check=False,
        ).returncode:
            return action.get("prepared_commit") or action["commit"]
        return None

    def integration_progress(self, project: dict, action: dict) -> list[dict]:
        states = []
        for member in action["repositories"]:
            try:
                info = self.integration_target({"root_path": member["root_path"]}, member)
                integrated = self.reconcile({"root_path": member["root_path"]}, member)
                states.append(
                    {
                        **member,
                        "state": "integrated" if integrated else "pending",
                        "observed_head": info["base_commit"],
                        "message": None,
                    }
                )
            except (DomainError, FileNotFoundError) as exc:
                states.append({**member, "state": "blocked", "observed_head": None, "message": str(exc)})
        return states

    def matches_delivery(self, workspace: dict, delivery: dict) -> bool:
        if workspace.get("repositories"):
            heads = {
                member["name"]: git(member["path"], "rev-parse", "HEAD").stdout.strip()
                for member in workspace["repositories"]
            }
            return all(heads.get(item["name"]) == item["commit"] for item in delivery["repositories"])
        return git(workspace["path"], "rev-parse", "HEAD").stdout.strip() == delivery["commit"]

    def apply_candidate(self, owner: dict, commit: str) -> dict:
        if git(owner["path"], "status", "--porcelain").stdout:
            raise DomainError("dirty_owner", "负责人工作区尚有未提交改动，请先保存交付版本")
        result = git(
            owner["path"],
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "user.name=Plypath",
            "-c",
            "user.email=local@plypath.invalid",
            "cherry-pick",
            commit,
            check=False,
        )
        files = git(owner["path"], "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
        if result.returncode:
            return dict(
                state="conflict" if files else "blocked", files=files, message=result.stderr or result.stdout
            )
        return dict(state="integrated", commit=git(owner["path"], "rev-parse", "HEAD").stdout.strip())


def readonly_sandbox_command(command: list[str], protected_paths: list[Path | str]) -> list[str]:
    """macOS sandbox-exec denying file writes strictly on target repository paths."""
    if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
        return command
    subpaths: set[str] = set()
    for raw in protected_paths:
        path = Path(raw).expanduser()
        subpaths.add(str(path.absolute()))
        subpaths.add(str(path.resolve()))
    if not subpaths:
        return command
    deny = " ".join(f"(subpath {json.dumps(item)})" for item in sorted(subpaths))
    profile = f"(version 1)\n(allow default)\n(deny file-write* {deny})\n"
    return ["sandbox-exec", "-p", profile, *command]


def sandbox_command(command: list[str], cwd: Path, scratch: Path, network: bool = False) -> list[str]:
    """Fail closed: a minimal environment alone is not a filesystem sandbox."""
    if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
        raise DomainError("test_isolation_unavailable", "本机没有已验证的测试隔离器，未执行无人值守测试")
    quote = lambda value: json.dumps(str(value))  # noqa: E731
    profile = "\n".join(
        [
            "(version 1)",
            "(allow default)",
            f"(deny file-read* (subpath {quote(Path.home())}))",
            f"(allow file-read* (subpath {quote(cwd)}))",
            f"(allow file-read* (subpath {quote(scratch)}))",
            "(deny file-write*)",
            f'(allow file-write* (subpath {quote(cwd)}) (subpath {quote(scratch)}) (literal "/dev/null"))',
            "(deny mach-lookup)",
            "(deny mach-register)",
            "(deny appleevent-send)",
            "(deny network*)" if not network else "(allow network*)",
        ]
    )
    return ["sandbox-exec", "-p", profile, *command]


def isolated_check(
    workspace: dict,
    command: list[str],
    timeout: int = 120,
    commit: str | None = None,
    repositories: list[dict] | None = None,
    baseline: bool = False,
) -> dict:
    with tempfile.TemporaryDirectory(prefix="plypath-check-") as temporary:
        scratch = Path(temporary).resolve()
        copy = scratch / "project"
        # Verification executes exactly the immutable version being delivered.
        import io
        import tarfile

        members = repositories or [{"path": workspace["path"], "commit": commit or "HEAD"}]
        copy.mkdir()
        for member in members:
            archive = subprocess.run(
                [
                    "git",
                    "-C",
                    member["path"],
                    "archive",
                    member["base_commit"] if baseline else member["commit"],
                ],
                capture_output=True,
                timeout=30,
            )
            if archive.returncode:
                raise DomainError("verification_version_unavailable", "本机 Git 无法读取需要验证的交付提交")
            with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
                tar.extractall(copy / member["name"] if repositories else copy, filter="data")
        home = scratch / "home"
        home.mkdir()
        argv = sandbox_command(command, copy, scratch)
        env = {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(home),
            "TMPDIR": str(scratch),
            "LANG": "en_US.UTF-8",
            "CI": "1",
        }
        try:
            result = subprocess.run(argv, cwd=copy, env=env, capture_output=True, text=True, timeout=timeout)
            return dict(
                exit_code=result.returncode,
                output=result.stdout + result.stderr,
                status="passed" if result.returncode == 0 else "failed",
                isolation="macos_sandbox_no_network_clean_home",
            )
        except subprocess.TimeoutExpired as exc:

            def decode(value):
                return value.decode(errors="replace") if isinstance(value, bytes) else value or ""

            return dict(
                exit_code=None,
                output=decode(exc.stdout) + decode(exc.stderr),
                status="blocked",
                reason="timeout",
                isolation="macos_sandbox_no_network_clean_home",
            )
