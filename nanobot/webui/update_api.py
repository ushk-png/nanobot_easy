"""What the settings screen calls to check for and start an update of a source checkout."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from nanobot.config.loader import get_config_path, load_config
from nanobot.providers.registry import PROVIDERS
from nanobot.webui import update_runner
from nanobot.webui.version_check import check_for_update

_START_TIMEOUT_S = 15


class UpdateApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def checkout_root() -> Path | None:
    """The git checkout nanobot runs from, or None for a package install."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / ".git").exists() else None


def version_payload() -> dict[str, Any]:
    """A source checkout follows its own GitHub main; a package install follows PyPI."""
    root = checkout_root()
    if root is None:
        return {"updateAvailable": check_for_update(), "checkout": None}
    try:
        info = update_runner.inspect(root)
    except update_runner.UpdateError as exc:
        raise UpdateApiError(502, str(exc)) from exc
    info["current"] = info["current"][:9]
    info["latest"] = info["latest"][:9]
    return {"updateAvailable": None, "checkout": info}


def update_status() -> dict[str, Any]:
    root = checkout_root()
    status = update_runner.read_status(root) if root else None
    if status and status.get("state") == "running":
        # The updater holds the lock for as long as it lives.
        lock = update_runner.acquire_lock(root)
        if lock is not None:
            lock.close()
            status = {
                **status,
                "state": "failed",
                "error": "interrupted",
                "message": "업데이트가 중간에 멈췄습니다. 서버의 업데이트 로그를 확인해 주세요.",
            }
    return {"status": status}


def _updater_env() -> dict[str, str]:
    """This environment without the API keys nanobot exported from its own config.

    The updater restarts other instances too, and they must not inherit this one's keys.
    """
    names = {spec.env_key for spec in PROVIDERS if spec.env_key}
    names.update(name for spec in PROVIDERS for name, _ in spec.env_extras)
    values = {spec.default_api_base for spec in PROVIDERS}
    for provider in load_config().providers.model_dump().values():
        if isinstance(provider, dict):
            values.update((provider.get("api_key"), provider.get("api_base")))
    values.discard(None)
    values.discard("")
    return {
        key: value for key, value in os.environ.items() if key not in names or value not in values
    }


def start_update() -> dict[str, Any]:
    """Start the updater as a separate process and return its first status."""
    root = checkout_root()
    if root is None:
        raise UpdateApiError(400, "this nanobot install cannot update itself")
    if sys.platform == "win32":
        raise UpdateApiError(400, "updating from the web screen is not supported on Windows")
    lock = update_runner.acquire_lock(root)
    if lock is None:
        return update_status()
    lock.close()

    requested_at = time.time()
    command = [
        sys.executable, "-I", str(Path(update_runner.__file__).resolve()),
        "--root", str(root), "--restart", "--detach",
        "--initiator-config", str(get_config_path().resolve()),
        "--initiator-pid", str(os.getpid()),
    ]  # fmt: skip
    subprocess.run(
        command, cwd=root, env=_updater_env(), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=_START_TIMEOUT_S,
    )  # fmt: skip
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        status = update_runner.read_status(root)
        if status and status.get("started_at", 0) >= requested_at:
            return {"status": status}
        time.sleep(0.2)
    raise UpdateApiError(500, "the updater did not start")
