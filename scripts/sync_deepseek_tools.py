"""Mirror local Codex tools into DeepSeek using native config and source references."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
import uuid
from datetime import datetime
from pathlib import Path

from plypath.deepseek_config import dump_patch, load_patch

ROOT = Path(__file__).resolve().parents[1]
NATIVE_DSH = Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")


def synchronize(*, apply: bool) -> dict:
    codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    dsh_home = Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh")))
    config_path = codex_home / "config.toml"
    definitions = tomllib.loads(config_path.read_text()).get("mcp_servers", {})
    home_patch = dsh_home / "cordis.patch.yml"
    rows = load_patch(home_patch)
    managed = next((row for row in rows if row.get("id") == "mcp-manager"), None)
    if managed is None:
        managed = {"id": "mcp-manager", "config": {"servers": {}}}
        rows.append(managed)
    configured = managed.setdefault("config", {}).setdefault("servers", {})
    state_dir = dsh_home / "plypath-codex-sync"
    previous_path = state_dir / "manifest.json"
    previous = json.loads(previous_path.read_text()) if previous_path.exists() else {}
    owned = set(previous.get("mcp_servers", []))
    # Migrate this synchronizer's earlier documentation-example entry id to the
    # actual entry in the installed desktop bundle. Keep unrelated user rows.
    for row in list(rows):
        if row.get("id") == "mcp" and owned and set(row.get("config", {}).get("servers", {})) == owned:
            configured.update(row["config"]["servers"])
            rows.remove(row)
    synced, conflicts, unsupported = [], [], []
    for name, definition in definitions.items():
        if not definition.get("command"):
            unsupported.append({"name": name, "reason": "No local stdio source definition"})
            continue
        if name in configured and name not in owned:
            conflicts.append(name)
            continue
        configured[name] = {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(ROOT / "plypath/mcp_forward.py"), "--source", str(config_path), "--server", name],
            "enabled": definition.get("enabled", True),
            "startupTimeoutMs": 20000,
        }
        synced.append(name)
    sources = []
    for directory in (codex_home / "skills", codex_home / "skills/.system"):
        if directory.exists():
            sources += [path for path in directory.glob("*/SKILL.md") if path.is_file()]
    for cache in (
        codex_home / "plugins/cache/openai-curated-remote",
        codex_home / "plugins/cache/openai-primary-runtime",
    ):
        if cache.exists():
            sources += sorted(
                (p for p in cache.rglob("SKILL.md") if p.parent.parent.name == "skills"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
    extra_skills = os.environ.get("PLYPATH_EXTRA_SKILLS_DIR")
    if extra_skills:
        local_project_skills = Path(extra_skills).expanduser()
        if local_project_skills.exists():
            sources += list(local_project_skills.glob("*/SKILL.md"))
    skills, seen = [], set()
    for source in sources:
        text = source.read_text()
        match = re.search(r"(?m)^name:[ \t]*['\"]?([A-Za-z0-9_.:-]+)['\"]?[ \t]*$", text)
        if not match or match[1] in seen:
            continue
        name = match[1]
        seen.add(name)
        # Namespaced mirrors preserve DeepSeek's native Office and other skills.
        target_name = "codex-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        target = dsh_home / "skills" / target_name
        previous_skill_names = {n.casefold() for n in previous.get("skill_names", [])}
        mirrored = text[: match.start()] + f"name: {target_name}" + text[match.end() :]
        marker = mirrored.find("\n---", 3)
        if marker >= 0:
            insertion = marker + len("\n---")
            note = (
                f"\n\n同步来源：{source}。这份 Codex 技能镜像供参考；DeepSeek 原生同功能技能优先。"
                "使用前核实所引用工具在当前运行时实际可用；缺失能力应如实说明。相对资源使用下方同名链接。\n"
            )
            mirrored = mirrored[:insertion] + note + mirrored[insertion:]
        exact_mirror = (target / "SKILL.md").is_file() and (target / "SKILL.md").read_text() == mirrored
        if target.exists() and target_name.casefold() not in previous_skill_names and not exact_mirror:
            conflicts.append("skill:" + target_name)
            continue
        skills.append(
            {
                "name": target_name,
                "source": str(source),
                "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
        if apply:
            target.mkdir(parents=True, exist_ok=True)
            (target / "SKILL.md").write_text(mirrored)
            for child in source.parent.iterdir():
                if child.name == "SKILL.md" or child.name.startswith("."):
                    continue
                linked = target / child.name
                if linked.is_symlink():
                    linked.unlink()
                if not linked.exists():
                    linked.symlink_to(child, target_is_directory=child.is_dir())
    result = {
        "codex_source_config": str(config_path),
        "deepseek_home": str(dsh_home),
        "mcp_servers": synced,
        "enabled_servers": [n for n in synced if definitions[n].get("enabled", True)],
        "disabled_servers": [n for n in synced if not definitions[n].get("enabled", True)],
        "skill_names": [s["name"] for s in skills],
        "skills": skills,
        "preserved_conflicts": conflicts,
        "unsupported": unsupported,
        "applied": apply,
    }
    if apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        backup = dsh_home / "backups" / ("plypath-codex-sync-" + stamp)
        backup.mkdir(parents=True, mode=0o700)
        if home_patch.exists():
            shutil.copy2(home_patch, backup / "cordis.patch.yml")
            (backup / "cordis.patch.yml").chmod(0o600)
        source_instructions = codex_home / "AGENTS.md"
        target_instructions = dsh_home / "AGENTS.md"
        if source_instructions.is_file():
            if target_instructions.exists():
                shutil.copy2(target_instructions, backup / "AGENTS.md")
            existing = target_instructions.read_text() if target_instructions.exists() else ""
            start, end = (
                "<!-- plypath-codex-instructions:start -->",
                "<!-- plypath-codex-instructions:end -->",
            )
            block = (
                start
                + "\n\n以下为同步的本机项目路由，按实际仓库使用。技能使用 codex- 前缀镜像，缺失工具不能假装可用。\n\n"
                + source_instructions.read_text().strip()
                + "\n\n"
                + end
            )
            if start in existing and end in existing:
                before, tail = existing.split(start, 1)
                _, after = tail.split(end, 1)
                existing = before + block + after
            else:
                existing = existing.rstrip() + ("\n\n" if existing else "") + block + "\n"
            target_instructions.write_text(existing)
            result["user_instructions_synced"] = True
        home_patch.write_text(dump_patch(rows))
        home_patch.chmod(0o600)
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        previous_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        previous_path.chmod(0o600)
        user_command = Path.home() / ".local/bin/dsh"
        if NATIVE_DSH.is_file() and not user_command.exists() and not user_command.is_symlink():
            user_command.parent.mkdir(parents=True, exist_ok=True)
            user_command.symlink_to(NATIVE_DSH)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = synchronize(apply=args.apply)
    print(
        json.dumps(
            {key: value for key, value in result.items() if key != "skills"}, ensure_ascii=False, indent=2
        )
    )
