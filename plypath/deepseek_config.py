from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Expression:
    tag: str
    value: str


class ConfigLoader(yaml.SafeLoader):
    pass


class ConfigDumper(yaml.SafeDumper):
    pass


def preserve_expression(loader, node):
    if not isinstance(node, yaml.ScalarNode):
        raise ValueError("Unsupported non-scalar configuration expression")
    return Expression(node.tag, loader.construct_scalar(node))


ConfigLoader.add_constructor(None, preserve_expression)
ConfigDumper.add_representer(
    Expression, lambda dumper, value: dumper.represent_scalar(value.tag, value.value)
)


def load_patch(path: Path) -> list[dict]:
    if not path.exists():
        return []
    value = yaml.load(path.read_text(), Loader=ConfigLoader)
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError("The native DeepSeek patch must be a list")
    return value


def dump_patch(rows: list[dict]) -> str:
    return yaml.dump(rows, Dumper=ConfigDumper, allow_unicode=True, sort_keys=False)


def desktop_model(dsh_home: Path) -> dict:
    rows = load_patch(dsh_home / "profiles/desktop/cordis.patch.yml")
    selected = next((row.get("config", {}) for row in rows if row.get("id") == "agent-default-model"), {})
    public = {key: selected[key] for key in ("provider", "model", "reasoningEffort") if key in selected}
    if public.get("provider") != "deepseek-account":
        raise ValueError("The desktop default is not the authorized native DeepSeek account")
    if not isinstance(public.get("model"), str):
        raise ValueError("No native desktop model selection was found")
    return public
