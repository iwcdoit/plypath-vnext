"""Bounded local previews exposed to every Runtime through the same attachment tool."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path

from .domain import DomainError

_compile_lock = threading.Lock()


def helper(kernel) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent.parent / "plypath-media"
    if sys.platform != "darwin":
        raise DomainError("media_decoder_unavailable", "此媒体需使用 Runtime 自带的本机媒体工具", 422)
    source = Path(__file__).parents[1] / "desktop/MediaPreview.swift"
    compiled = kernel.data_dir / ("media-preview-" + hashlib.sha256(source.read_bytes()).hexdigest()[:12])
    with _compile_lock:
        if not compiled.exists():
            result = subprocess.run(
                ["/usr/bin/swiftc", "-O", "-parse-as-library", str(source), "-o", str(compiled)],
                capture_output=True,
                timeout=60,
            )
            if result.returncode:
                raise DomainError("media_decoder_unavailable", "本机媒体解码器不可用，原文件已保留", 422)
    return compiled


def preview(kernel, value: dict, mode: str, position: float = 0) -> tuple[Path, dict]:
    if not 0 <= position <= 1000000:
        raise DomainError("invalid_media_position", "页码或视频时间无效", 422)
    root = kernel.artifacts.root / ".attachment-previews"
    root.mkdir(exist_ok=True, mode=0o700)
    key = hashlib.sha256(f"v1:{value['checksum']}:{mode}:{position}".encode()).hexdigest()
    image, metadata = root / (key + ".jpg"), root / (key + ".json")
    if not image.exists() or not metadata.exists():
        result = subprocess.run(
            [
                str(helper(kernel)),
                mode,
                str(kernel.artifacts.resolve(value["path_ref"])),
                str(image),
                str(position),
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            raise DomainError(
                "media_decode_failed", "无法解码此格式、页码或时间点，原文件已保留供原生工具读取", 422
            )
        metadata.write_bytes(result.stdout)
        metadata.chmod(0o600)
    return image, json.loads(metadata.read_text())
