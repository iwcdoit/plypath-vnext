from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from enum import StrEnum


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        self.code, self.message, self.status = code, message, status
        super().__init__(message)


class RunState(StrEnum):
    QUEUED = "queued"
    STARTING = "starting"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"
    QUOTA_BLOCKED = "quota_blocked"


ACTIVE_RUNS = {"starting", "running"}
TERMINAL_RUNS = {"succeeded", "failed", "interrupted", "cancelled", "quota_blocked"}
RUN_TRANSITIONS = {
    "queued": {"starting", "cancelled", "failed"},
    "starting": {"running", "failed", "interrupted", "cancelled", "quota_blocked"},
    "running": TERMINAL_RUNS,
}
TASK_TRANSITIONS = {
    "open": {"running", "cancelled", "interrupted"},
    "running": {"delivered", "waiting_human", "interrupted", "cancelled"},
    "delivered": {"running", "waiting_human", "completed", "cancelled", "interrupted"},
    "waiting_human": {"running", "delivered", "completed", "cancelled", "interrupted"},
    "interrupted": {"running", "cancelled", "waiting_human", "delivered"},
    "completed": {"open"},
    "cancelled": {"open"},
}


def transition(kind: str, current: str, target: str) -> None:
    rules = RUN_TRANSITIONS if kind == "run" else TASK_TRANSITIONS
    if target != current and target not in rules.get(current, set()):
        raise DomainError("invalid_transition", f"{kind}: {current} -> {target}")


_SECRETS = [
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)(authorization[\"\s:]+(?:bearer\s+)?)[^\s\",}]+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|access_token|refresh_token|password|cookie)[\"\s]*[:=][\"\s]*)[^\s\",}]+"
        ),
        r"\1[REDACTED]",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def classify_failure(text: str) -> str:
    lowered = text.lower()
    quota_terms = ("insufficient_quota", "quota exceeded", "usage limit", "quota_exhausted")
    if any(term in lowered for term in quota_terms):
        return "quota_exhausted"

    # Status codes take precedence over incidental network-error wording such as
    # "request timed out", while explicit quota errors above retain their category.
    # Do not mistake PIDs, commit IDs or timestamps containing 429/401 for HTTP
    # errors. These numbers require a status/code context.
    for code, category in ((429, "rate_limited"), (401, "auth_failed")):
        if re.search(rf"\b(?:http(?:/\d(?:\.\d)?)?|status(?:_code)?|code)[\s:=\"\']+{code}\b", lowered):
            return category

    for category, terms in (
        ("rate_limited", ("rate_limit", "rate limit", "too many requests")),
        ("auth_failed", ("unauthorized", "authentication", "not logged in", "invalid api key")),
        ("transport_error", ("deepseek messages transport failed",)),
        ("region_blocked", ("unsupported country", "region blocked", "country not supported")),
        ("network_error", ("connection refused", "connection reset", "dns", "network", "timed out")),
    ):
        if any(term in lowered for term in terms):
            return category
    return "unknown_failure"
