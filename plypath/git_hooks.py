"""Run-local push confirmation guard, preserving existing repository hooks."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

HOOKS = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
    "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge",
    "pre-push", "pre-receive", "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite", "sendemail-validate",
    "fsmonitor-watchman", "post-index-change",
)


def install(directory: Path, repositories: list[str], environment: dict,
            protected_branches: dict[str, list[str]] | None = None) -> dict:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    mapping = {}
    for root in repositories:
        common = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, check=True).stdout.strip()
        source = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
                                capture_output=True, text=True, check=True).stdout.strip()
        key = str(Path(common).resolve())
        mapping[key] = {"hooks": source, "protected_refs": [
            "refs/heads/" + name for name in (protected_branches or {}).get(key, []) if name
        ]}
    (directory / "mapping.json").write_text(json.dumps(mapping))
    prefix = [sys.executable, "--plypath-git-hook"] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve())]
    script = "#!/bin/sh\nexec " + shlex.join(prefix) + ' "$0" "$@"\n'
    for name in HOOKS:
        hook = directory / name
        hook.write_text(script)
        hook.chmod(0o700)
    count = int(environment.get("GIT_CONFIG_COUNT", "0"))
    return {**environment, "GIT_CONFIG_COUNT": str(count + 1), f"GIT_CONFIG_KEY_{count}": "core.hooksPath",
            f"GIT_CONFIG_VALUE_{count}": str(directory)}


def main():
    hook_path = Path(sys.argv[1])
    name = hook_path.name
    if name == "pre-push":
        print("Plypath 已保留本地成果。请在交付页确认远端、目标分支及提交后推送。", file=sys.stderr)
        raise SystemExit(1)
    mapping = json.loads((hook_path.parent / "mapping.json").read_text())
    result = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, check=True)
    settings = mapping.get(str(Path(result.stdout.strip()).resolve())) or {}
    data = sys.stdin.buffer.read() if name == "reference-transaction" else None
    if name == "reference-transaction" and sys.argv[2:3] == ["prepared"]:
        changed = [line.split()[-1] for line in data.decode().splitlines() if line.split()]
        if any(ref in settings.get("protected_refs", []) for ref in changed):
            print("Plypath 已保护原始和交付目标分支。请在交付页核对目标后确认本地合并。", file=sys.stderr)
            raise SystemExit(1)
    source = settings.get("hooks")
    original = Path(source) / name if source else None
    if original and original.is_file() and os.access(original, os.X_OK):
        if data is not None:
            raise SystemExit(subprocess.run([str(original), *sys.argv[2:]], input=data).returncode)
        os.execv(str(original), [str(original), *sys.argv[2:]])


if __name__ == "__main__":
    main()
