"""Pluggable, lightweight execution modes that amplify rather than constrain native models."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModeSpec:
    id: str
    label: str
    short_label: str
    description: str
    readonly_preferred: bool
    use_continuity: bool
    lightweight: bool
    prompt: str


MODES: dict[str, ModeSpec] = {
    "quick_triage": ModeSpec(
        id="quick_triage",
        label="急查（着急版）",
        short_label="急查",
        description="急着查日志/代码定性：结论先行、只抓决定性证据、拿到结论立即早停，原地只读不建 Worktree。",
        readonly_preferred=True,
        use_continuity=False,
        lightweight=True,
        prompt=(
            "当前模式：急查定性（着急版）。用户急着确认关键结论，不要做面面俱到的系统性全量排查。\n"
            "1. 结论先行：回复首段（1–3 句）直接回答核心结论（是/否、直接根因或影响范围）。\n"
            "2. 关键实证：仅列出 1–3 条最直接的一手证据（关键日志行、统计数或代码 文件:行号）。\n"
            "3. 拿到决定性证据后立即早停汇报；不要为了完整性顺手扫完整个链路，未查项用一句话列在末尾“未验证项”，留待用户按需追问。"
        ),
    ),
    "investigate": ModeSpec(
        id="investigate",
        label="排查（常规版）",
        short_label="排查",
        description="常规系统排查：拆假设、交叉核对日志/数据与代码、收敛根因与影响面，原地只读不建 Worktree。",
        readonly_preferred=True,
        use_continuity=False,
        lightweight=False,
        prompt=(
            "当前模式：常规排查。请自主拆解假设，结合日志、数据与源码交叉取证，收敛完整根因与影响面。\n"
            "1. 先定范围/统计，再看具体样例；严格区分已证实事实与待验证推断。\n"
            "2. 输出清晰结论、证据链（附代码 文件:行号 与实际观察结果）、影响范围及最小修复建议。\n"
            "3. 多线索独立取证时，可按需并行委派其他可用协作者交叉核对。"
        ),
    ),
    "balanced": ModeSpec(
        id="balanced",
        label="原生（均衡）",
        short_label="原生",
        description="极简注入，100% 释放模型原生工程与协作能力，不附加冗余框架流程。",
        readonly_preferred=False,
        use_continuity=False,
        lightweight=False,
        prompt=(
            "以用户最新明确要求为准，自主推进调查、实现与验证。充分使用你原生的工程习惯、技能与工具；"
            "证据与推断分开，未运行的测试不得宣称通过。"
        ),
    ),
    "exec_plan": ModeSpec(
        id="exec_plan",
        label="执行（大脑派活）",
        short_label="执行",
        description="大脑已定方案，交给高行动力模型严格按范围改码与跑测试，不发散、不越界重构。",
        readonly_preferred=False,
        use_continuity=False,
        lightweight=False,
        prompt=(
            "当前模式：既定方案定向执行。请严格按用户或上游大脑给定的步骤与文件范围落地改动并执行相关测试验证。\n"
            "聚焦落地与实证结果，不要重新发散讨论整体架构，也不要顺手重构范围外的无关代码；遇到真实阻塞直接回报具体卡点。"
        ),
    ),
    "systemic": ModeSpec(
        id="systemic",
        label="系统（长程交付）",
        short_label="系统",
        description="跨模块深度长跑：关注整体架构约束、目标记忆 checkpoint、多阶段自动接续与集成交付。",
        readonly_preferred=False,
        use_continuity=True,
        lightweight=False,
        prompt=(
            "当前模式：系统性长程交付。围绕整体目标检查模块关系、关键约束与集成效果，"
            "按实际成果维护目标记录，将完成条件与真实实现和验证依据一一对应。"
        ),
    ),
}

ALIASES: dict[str, str] = {
    "quick": "quick_triage",
    "triage": "quick_triage",
    "fastest_reliable": "quick_triage",
    "fast": "quick_triage",
    "normal": "investigate",
    "debug": "investigate",
    "native": "balanced",
    "exec": "exec_plan",
    "thorough": "systemic",
    "deep": "systemic",
}


def canonical_mode(name: str | None) -> str:
    if not name:
        return "balanced"
    key = name.strip().lower()
    if key in MODES:
        return key
    return ALIASES.get(key, "balanced")


def get_mode(name: str | None) -> ModeSpec:
    return MODES[canonical_mode(name)]


def mode_prompt(name: str | None, data_dir: Path | None = None) -> str:
    """Load user override from <data_dir>/modes/<mode>.md if present, else builtin prompt."""
    spec = get_mode(name)
    if data_dir is not None:
        override = Path(data_dir).expanduser() / "modes" / f"{spec.id}.md"
        if override.is_file():
            text = override.read_text(encoding="utf-8").strip()
            if text:
                return text
    return spec.prompt


def list_modes(data_dir: Path | None = None) -> list[dict]:
    items = []
    for spec in MODES.values():
        override_path = (Path(data_dir).expanduser() / "modes" / f"{spec.id}.md") if data_dir else None
        has_override = bool(override_path and override_path.is_file() and override_path.read_text(encoding="utf-8").strip())
        items.append(
            {
                **asdict(spec),
                "prompt": mode_prompt(spec.id, data_dir),
                "custom_override": has_override,
                "override_path": str(override_path) if override_path else None,
            }
        )
    return items
