"""Passive TTL circuit breaker for CLI runtimes (zero active probing overhead)."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import time
from pathlib import Path

AUTH_ERR_RE = re.compile(
    r"(?:403|401|verification_required|unauthorized|not logged in|authentication|auth_failed|"
    r"billing|invalid api key|account can't receive replies|payment_required|native_auth_required)",
    re.IGNORECASE,
)
QUOTA_ERR_RE = re.compile(
    r"(?:429|rate_limit|rate limit|too many requests|quota|insufficient_quota|usage limit|overloaded|quota_blocked)",
    re.IGNORECASE,
)

TTL_AUTH_SECONDS = 7 * 86400
TTL_QUOTA_SECONDS = 3600


def format_ttl(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h {mins}m"
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{mins}m {secs}s" if mins > 0 else f"{secs}s"


class HealthStore:
    """Stores passive runtime failure cooldowns in <data_dir>/health.json."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.path = self.data_dir / "health.json"

    def load(self) -> dict:
        if not self.path.is_file():
            return {}
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        return {}

    def _save(self, data: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        with contextlib.suppress(OSError):
            self.path.chmod(0o600)

    def record_failure(self, runtime_key: str, error_text: str, now_ts: float | None = None) -> dict | None:
        if not error_text:
            return None
        if AUTH_ERR_RE.search(error_text):
            category, ttl = "auth_or_verification (7d cooldown)", TTL_AUTH_SECONDS
        elif QUOTA_ERR_RE.search(error_text):
            category, ttl = "rate_limit_or_quota (60m cooldown)", TTL_QUOTA_SECONDS
        else:
            return None
        ts = time.time() if now_ts is None else now_ts
        until = ts + ttl
        data = self.load()
        entry = {
            "key": runtime_key,
            "category": category,
            "reason": error_text.strip()[:220],
            "failed_at": dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="seconds"),
            "cooldown_until": until,
            "cooldown_until_iso": dt.datetime.fromtimestamp(until, dt.timezone.utc).isoformat(timespec="seconds"),
            "ttl_seconds": ttl,
        }
        data[runtime_key] = entry
        self._save(data)
        return entry

    def clear(self, runtime_key: str) -> None:
        data = self.load()
        if runtime_key in data:
            data.pop(runtime_key, None)
            self._save(data)

    def reset(self) -> None:
        self._save({})

    def cooldown_for(self, runtime_key: str, now_ts: float | None = None) -> dict | None:
        entry = self.load().get(runtime_key)
        if not isinstance(entry, dict):
            return None
        ts = time.time() if now_ts is None else now_ts
        until = float(entry.get("cooldown_until") or 0)
        if until <= ts:
            return None
        remaining = int(until - ts)
        return {**entry, "remaining_seconds": remaining, "remaining_human": format_ttl(remaining)}

    def active_cooldowns(self, now_ts: float | None = None) -> dict[str, dict]:
        ts = time.time() if now_ts is None else now_ts
        result = {}
        for key in list(self.load()):
            info = self.cooldown_for(key, now_ts=ts)
            if info:
                result[key] = info
        return result
