"""Models recently used as an instance's default, for the WebUI model switcher.

Only changes saved through WebUI settings are recorded, so background jobs and the
chat ``/model`` command never show up. Each config file keeps its own list.
"""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

from nanobot.config.paths import get_webui_dir, instance_scoped_path
from nanobot.utils.helpers import _write_text_atomic

# The switcher shows 3 besides the current one; keep spares for ones that become current.
_MAX_ENTRIES = 8
_SHOWN = 3

ModelRef = tuple[str, str]  # (provider, model)


def _path() -> Path:
    return instance_scoped_path(get_webui_dir() / "recent-models.json")


def _read() -> list[ModelRef]:
    try:
        rows = json.loads(_path().read_text(encoding="utf-8"))
        return [
            (row["provider"], row["model"])
            for row in rows
            if isinstance(row["provider"], str) and isinstance(row["model"], str)
        ]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Ignoring unreadable recent model list")
        return []


def record_model_change(previous: ModelRef, current: ModelRef) -> None:
    """Remember a default model switch, newest first. Never fails the settings save."""
    if previous == current:
        return
    entries = list(dict.fromkeys([current, previous, *_read()]))[:_MAX_ENTRIES]
    rows = [{"provider": provider, "model": model} for provider, model in entries]
    try:
        _write_text_atomic(_path(), json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        logger.warning("Could not save recent model list")


def recent_models(current: ModelRef, saved: list[ModelRef]) -> list[dict[str, str]]:
    """Up to three models other than the current one.

    ``saved`` (models of saved configurations) fills the gaps while history is short.
    """
    entries = dict.fromkeys([*_read(), *saved])
    entries.pop(current, None)
    return [
        {"provider": provider, "model": model}
        for provider, model in list(entries)[:_SHOWN]
        if model
    ]
