"""Session-owned paths for WebUI transcripts and legacy snapshots."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from filelock import FileLock

from nanobot.session.manager import SessionManager


def _owned_by(path: Path, key: str) -> bool:
    """Never assign an ambiguous legacy artifact to either colliding key."""
    try:
        if path.suffix == ".json":
            data = json.loads(path.read_bytes())
            return isinstance(data, dict) and data.get("sessionKey") == key
        channel, _, chat_id = key.partition(":")
        if channel != "websocket" or not chat_id:
            return False
        files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
        seen = False
        for file in files:
            with file.open(encoding="utf-8") as rows:
                for line in rows:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if not isinstance(row, dict) or row.get("chat_id") != chat_id:
                        return False
                    seen = True
        return seen
    except (OSError, ValueError):
        return False


def thread_path(root: Path, key: str, suffix: str) -> Path:
    stem = hashlib.sha256(key.encode()).hexdigest()
    target = root / "threads" / f"{stem}{suffix}"
    old_name = f"{SessionManager.safe_key(key)}{suffix}"
    if len(old_name.encode()) > 255:
        return target
    legacy = root / old_name
    if not target.exists() and legacy.exists():
        with FileLock(root / ".thread-migration.lock"):
            if not target.exists() and legacy.exists() and _owned_by(legacy, key):
                target.parent.mkdir(parents=True, exist_ok=True)
                legacy.rename(target)
    return target
