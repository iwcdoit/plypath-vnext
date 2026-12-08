from __future__ import annotations

import hashlib
from pathlib import Path

from .domain import DomainError, new_id


class Artifacts:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def write(self, task_id: str, text: str, suffix: str = ".txt") -> str:
        folder = self.root / task_id
        folder.mkdir(exist_ok=True, mode=0o700)
        path = folder / (new_id("A") + suffix)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
        return str(path.relative_to(self.root))

    def resolve(self, ref: str) -> Path:
        path = (self.root / ref).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise DomainError("invalid_artifact", "产物不存在或路径超出范围", 404)
        return path

    @staticmethod
    def checksum(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()
