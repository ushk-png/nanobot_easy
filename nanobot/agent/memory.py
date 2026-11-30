"""Memory system: pure file I/O store and lightweight Consolidator."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import weakref
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from loguru import logger

from nanobot.providers import usage_ledger
from nanobot.session.history_visibility import is_turn_start_message
from nanobot.session.manager import Session
from nanobot.utils.gitstore import GitStore
from nanobot.utils.helpers import (
    _write_text_atomic,
    ensure_dir,
    estimate_message_tokens,
    estimate_prompt_tokens,
    estimate_prompt_tokens_chain,
    find_legal_message_start,
    input_token_safety_buffer,
    strip_think,
    truncate_text,
    truncate_text_to_tokens,
)
from nanobot.utils.prompt_templates import render_template

if TYPE_CHECKING:
    from nanobot.providers.base import LLMProvider
    from nanobot.session.manager import SessionManager

# ---------------------------------------------------------------------------
# MemoryStore — pure file I/O layer
# ---------------------------------------------------------------------------

class MemoryStore:
    """Pure file I/O for memory files: MEMORY.md, history.jsonl, SOUL.md, USER.md."""

    _DEFAULT_MAX_HISTORY = 1000
    # Durable files whose real working-tree delta grounds Dream commit messages
    # and the cursor-advance gate. Deliberately excludes memory/.dream_cursor so
    # that advancing the cursor itself is never mistaken for a productive edit.
    _DREAM_CONTENT_PATHS = ("SOUL.md", "USER.md", "memory/MEMORY.md")
    # Per-file cap when embedding current contents into the Dream prompt. The
    # durable files are tiny in practice (~5 KB total), but a runaway file must
    # not unbounded the prompt.
    _DREAM_FILE_EMBED_CAP = 8000
    # In a git workspace a completed Dream run that edits nothing does not advance the
    # cursor (the audit trail is the real diff). After this many such runs in a row on the
    # same batch, the cursor advances anyway so newer history is not starved forever.
    _DREAM_NO_CHANGE_ADVANCE_AFTER = 2
    _INTERNAL_HISTORY_SESSION_PREFIXES = ("cron:", "dream:")
    _INTERNAL_HISTORY_SESSION_KEYS = {"heartbeat"}
    _LEGACY_ENTRY_START_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}[^\]]*)\]\s*")
    _LEGACY_TIMESTAMP_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\]\s*")
    _LEGACY_RAW_MESSAGE_RE = re.compile(
        r"^\[\d{4}-\d{2}-\d{2}[^\]]*\]\s+[A-Z][A-Z0-9_]*(?:\s+\[tools:\s*[^\]]+\])?:"
    )

    def __init__(self, workspace: Path, max_history_entries: int = _DEFAULT_MAX_HISTORY):
        self.workspace = workspace
        self.max_history_entries = max_history_entries
        self.memory_dir = ensure_dir(workspace / "memory")
        self.memory_file = self.memory_dir / "MEMORY.md"
        self.history_file = self.memory_dir / "history.jsonl"
        self.legacy_history_file = self.memory_dir / "HISTORY.md"
        self.soul_file = workspace / "SOUL.md"
        self.user_file = workspace / "USER.md"
        self._cursor_file = self.memory_dir / ".cursor"
        self._dream_cursor_file = self.memory_dir / ".dream_cursor"
        # Small sidecar for the "completed but nothing changed" streak (see
        # dream_cursor_should_advance). Not git-tracked: it is bookkeeping, not memory.
        self._dream_state_file = self.memory_dir / ".dream_state.json"
        self._corruption_logged = False  # rate-limit invalid cursor warning
        self._malformed_entry_logged = False  # rate-limit bad history shape warning
        self._oversize_logged = False  # rate-limit oversized-entry warning
        self._dream_prompt_oversize_logged = False
        self._append_lock = threading.Lock()  # serialize cursor allocation + append
        self._git = GitStore(
            workspace,
            tracked_files=[
                "SOUL.md", "USER.md", "memory/MEMORY.md", "memory/.dream_cursor",
            ],
            # Topic snapshots (memory/topics/<slug>.md) are durable memory and
            # must ride the same Dream commits.
            tracked_dirs=["memory/topics"],
        )
        self._maybe_migrate_legacy_history()

    @property
    def git(self) -> GitStore:
        return self._git

    # -- generic helpers -----------------------------------------------------

    @staticmethod
    def read_file(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def _maybe_migrate_legacy_history(self) -> None:
        """One-time upgrade from legacy HISTORY.md to history.jsonl.

        The migration is best-effort and prioritizes preserving as much content
        as possible over perfect parsing.
        """
        if not self.legacy_history_file.exists():
            return
        if self.history_file.exists() and self.history_file.stat().st_size > 0:
            return

        try:
            legacy_text = self.legacy_history_file.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            logger.exception("Failed to read legacy HISTORY.md for migration")
            return

        entries = self._parse_legacy_history(legacy_text)
        try:
            if entries:
                self._write_entries(entries)
                last_cursor = entries[-1]["cursor"]
                _write_text_atomic(self._cursor_file, str(last_cursor))
                # Default to "already processed" so upgrades do not replay the
                # user's entire historical archive into Dream on first start.
                _write_text_atomic(self._dream_cursor_file, str(last_cursor))

            backup_path = self._next_legacy_backup_path()
            self.legacy_history_file.replace(backup_path)
            logger.info(
                "Migrated legacy HISTORY.md to history.jsonl ({} entries)",
                len(entries),
            )
        except Exception:
            logger.exception("Failed to migrate legacy HISTORY.md")

    def _parse_legacy_history(self, text: str) -> list[dict[str, Any]]:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            return []

        fallback_timestamp = self._legacy_fallback_timestamp()
        entries: list[dict[str, Any]] = []
        chunks = self._split_legacy_history_chunks(normalized)

        for cursor, chunk in enumerate(chunks, start=1):
            timestamp = fallback_timestamp
            content = chunk
            match = self._LEGACY_TIMESTAMP_RE.match(chunk)
            if match:
                timestamp = match.group(1)
                remainder = chunk[match.end():].lstrip()
                if remainder:
                    content = remainder

            entries.append({
                "cursor": cursor,
                "timestamp": timestamp,
                "content": content,
            })
        return entries

    def _split_legacy_history_chunks(self, text: str) -> list[str]:
        lines = text.split("\n")
        chunks: list[str] = []
        current: list[str] = []
        saw_blank_separator = False

        for line in lines:
            if saw_blank_separator and line.strip() and current:
                chunks.append("\n".join(current).strip())
                current = [line]
                saw_blank_separator = False
                continue
            if self._should_start_new_legacy_chunk(line, current):
                chunks.append("\n".join(current).strip())
                current = [line]
                saw_blank_separator = False
                continue
            current.append(line)
            saw_blank_separator = not line.strip()

        if current:
            chunks.append("\n".join(current).strip())
        return [chunk for chunk in chunks if chunk]

    def _should_start_new_legacy_chunk(self, line: str, current: list[str]) -> bool:
        if not current:
            return False
        if not self._LEGACY_ENTRY_START_RE.match(line):
            return False
        if self._is_raw_legacy_chunk(current) and self._LEGACY_RAW_MESSAGE_RE.match(line):
            return False
        return True

    def _is_raw_legacy_chunk(self, lines: list[str]) -> bool:
        first_nonempty = next((line for line in lines if line.strip()), "")
        match = self._LEGACY_TIMESTAMP_RE.match(first_nonempty)
        if not match:
            return False
        return first_nonempty[match.end():].lstrip().startswith("[RAW]")

    def _legacy_fallback_timestamp(self) -> str:
        try:
            return datetime.fromtimestamp(
                self.legacy_history_file.stat().st_mtime,
            ).strftime("%Y-%m-%d %H:%M")
        except OSError:
            return datetime.now().strftime("%Y-%m-%d %H:%M")

    def _next_legacy_backup_path(self) -> Path:
        candidate = self.memory_dir / "HISTORY.md.bak"
        suffix = 2
        while candidate.exists():
            candidate = self.memory_dir / f"HISTORY.md.bak.{suffix}"
            suffix += 1
        return candidate

    # -- MEMORY.md (long-term facts) -----------------------------------------

    def read_memory(self) -> str:
        return self.read_file(self.memory_file)

    def write_memory(self, content: str) -> None:
        _write_text_atomic(self.memory_file, content)

    # -- SOUL.md -------------------------------------------------------------

    def read_soul(self) -> str:
        return self.read_file(self.soul_file)

    def write_soul(self, content: str) -> None:
        _write_text_atomic(self.soul_file, content)

    # -- USER.md -------------------------------------------------------------

    def read_user(self) -> str:
        return self.read_file(self.user_file)

    def write_user(self, content: str) -> None:
        _write_text_atomic(self.user_file, content)

    # -- context injection (used by context.py) ------------------------------

    def get_memory_context(self) -> str:
        long_term = self.read_memory()
        return f"## Long-term Memory\n{long_term}" if long_term else ""

    # -- history.jsonl — append-only, JSONL format ---------------------------

    def append_history(
        self,
        entry: str,
        *,
        max_chars: int | None = None,
        session_key: str | None = None,
    ) -> int:
        """Append *entry* to history.jsonl and return its auto-incrementing cursor.

        Entries are passed through `strip_think` to drop template-level leaks
        (e.g. unclosed `<think` prefixes, `<channel|>` markers) before being
        persisted. If the cleaned content is empty but the raw entry wasn't,
        the record is persisted with an empty string rather than falling back
        to the raw leak — otherwise `strip_think`'s guarantees would be
        undone by history replay / consolidation downstream.

        A defensive cap (*max_chars*, default ``_HISTORY_ENTRY_HARD_CAP``) is
        applied as a final safety net: individual callers should cap their own
        content more tightly; this default only exists to catch unintentional
        large writes (e.g. an LLM echoing its input back as a "summary").
        """
        limit = max_chars if max_chars is not None else _HISTORY_ENTRY_HARD_CAP
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        raw = entry.rstrip()
        if len(raw) > limit:
            if not self._oversize_logged:
                self._oversize_logged = True
                logger.warning(
                    "history entry exceeds {} chars ({}); truncating. "
                    "Usually means a caller forgot its own cap; "
                    "further occurrences suppressed.",
                    limit, len(raw),
                )
            raw = truncate_text(raw, limit)
        content = strip_think(raw)
        # Cursor allocation and the append must be atomic: concurrent writers
        # could otherwise read the same current cursor and emit duplicates.
        with self._append_lock:
            cursor = self._next_cursor()
            if raw and not content:
                logger.debug(
                    "history entry {} stripped to empty (likely template leak); "
                    "persisting empty content to avoid re-polluting context",
                    cursor,
                )
            record = {"cursor": cursor, "timestamp": ts, "content": content}
            if session_key:
                record["session_key"] = session_key
            with open(self.history_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            _write_text_atomic(self._cursor_file, str(cursor))
        return cursor

    @staticmethod
    def _valid_cursor(value: Any) -> int | None:
        """Non-negative int cursors only; reject bool (``isinstance(True, int)`` is True)."""
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    def _iter_valid_entries(self) -> Iterator[tuple[dict[str, Any], int]]:
        """Yield ``(entry, cursor)`` for well-formed entries; warn once on corruption."""
        poisoned: Any = None
        malformed_cursor: int | None = None
        for entry in self._read_entries():
            raw = entry.get("cursor")
            if raw is None:
                continue
            cursor = self._valid_cursor(raw)
            if cursor is None:
                poisoned = raw
                continue
            if not self._valid_history_payload(entry):
                malformed_cursor = cursor
                continue
            yield entry, cursor
        if poisoned is not None and not self._corruption_logged:
            self._corruption_logged = True
            logger.warning(
                "history.jsonl contains an invalid cursor ({!r}); dropping it. "
                "Usually caused by an external writer; further occurrences suppressed.",
                poisoned,
            )
        if malformed_cursor is not None and not self._malformed_entry_logged:
            self._malformed_entry_logged = True
            logger.warning(
                "history.jsonl contains a malformed entry at cursor {}; dropping it. "
                "Usually caused by an external writer; further occurrences suppressed.",
                malformed_cursor,
            )

    @staticmethod
    def _valid_history_payload(entry: dict[str, Any]) -> bool:
        if not isinstance(entry.get("timestamp"), str):
            return False
        if not isinstance(entry.get("content"), str):
            return False
        session_key = entry.get("session_key")
        return session_key is None or isinstance(session_key, str)

    def _read_cursor_counter(self) -> int | None:
        """Return the persisted cursor counter when it is usable."""
        if not self._cursor_file.exists():
            return None
        with suppress(ValueError, OSError):
            cursor = int(self._cursor_file.read_text(encoding="utf-8").strip())
            if cursor >= 0:
                return cursor
        return None

    def _next_cursor(self) -> int:
        """Read the current cursor counter and return the next value."""
        cursor_counter = self._read_cursor_counter()
        last = self._read_last_entry() or {}
        last_cursor = self._valid_cursor(last.get("cursor"))
        if cursor_counter is not None:
            if last_cursor is not None:
                return max(cursor_counter, last_cursor) + 1
            max_history_cursor = max((c for _, c in self._iter_valid_entries()), default=0)
            return max(cursor_counter, max_history_cursor) + 1

        # Fast path: trust the tail when intact.  Otherwise scan the whole
        # file and take ``max`` — that stays correct even if the monotonic
        # invariant was broken by external writes.
        if last_cursor is not None:
            return last_cursor + 1
        return max((c for _, c in self._iter_valid_entries()), default=0) + 1

    def read_unprocessed_history(self, since_cursor: int) -> list[dict[str, Any]]:
        """Return history entries with a valid cursor > *since_cursor*."""
        return [e for e, c in self._iter_valid_entries() if c > since_cursor]

    @classmethod
    def _is_internal_history_session(cls, session_key: str | None) -> bool:
        if not session_key:
            return False
        return (
            session_key in cls._INTERNAL_HISTORY_SESSION_KEYS
            or session_key.startswith(cls._INTERNAL_HISTORY_SESSION_PREFIXES)
        )

    def read_recent_history_for_prompt(
        self,
        since_cursor: int,
        *,
        session_key: str | None,
        unified_session: bool = False,
    ) -> list[dict[str, Any]]:
        """Return unprocessed history entries safe to inject into a turn prompt."""
        entries = self.read_unprocessed_history(since_cursor=since_cursor)
        if session_key is None:
            return entries
        if not unified_session:
            return [e for e in entries if e.get("session_key") == session_key]

        return [
            entry
            for entry in entries
            if (entry_session := entry.get("session_key")) == session_key
            or not self._is_internal_history_session(entry_session)
        ]

    def compact_history(self) -> None:
        """Drop oldest entries if the file exceeds *max_history_entries*."""
        if self.max_history_entries <= 0:
            return
        entries = self._read_entries()
        if len(entries) <= self.max_history_entries:
            return
        # The recent window stays. Older entries are dropped only once Dream has processed them: an entry the
        # Dream cursor has not passed is backlog, and deleting it would hide it instead of processing it. The
        # file may therefore exceed *max_history_entries* while a backlog exists (that is not an error).
        # "Valid" is judged exactly as the Dream reader does (read_unprocessed_history); an entry that reader
        # would skip is not backlog and ages out as before. No cursor file reads as 0, i.e. everything is backlog.
        cursor = self.get_last_dream_cursor()
        recent = entries[-self.max_history_entries:]
        backlog = [e for e in entries[:-self.max_history_entries] if self._is_unprocessed(e, cursor)]
        kept = backlog + recent
        if len(kept) == len(entries):
            return                       # nothing to drop: do not rewrite the file
        self._write_entries(kept)

    def _is_unprocessed(self, entry: dict[str, Any], dream_cursor: int) -> bool:
        cursor = self._valid_cursor(entry.get("cursor"))
        return cursor is not None and cursor > dream_cursor and self._valid_history_payload(entry)

    # -- JSONL helpers -------------------------------------------------------

    def _read_entries(self) -> list[dict[str, Any]]:
        """Read all entries from history.jsonl."""
        entries: list[dict[str, Any]] = []
        with suppress(FileNotFoundError):
            with open(self.history_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue

        return entries

    def _read_last_entry(self) -> dict[str, Any] | None:
        """Read the last entry from the JSONL file efficiently."""
        try:
            with open(self.history_file, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                if size == 0:
                    return None
                read_size = min(size, 4096)
                f.seek(size - read_size)
                data = f.read().decode("utf-8")
                lines = [line for line in data.split("\n") if line.strip()]
                if not lines:
                    return None
                return json.loads(lines[-1])
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            return None

    def _write_entries(self, entries: list[dict[str, Any]]) -> None:
        """Overwrite history.jsonl with the given entries (atomic write)."""
        tmp_path = self.history_file.with_suffix(self.history_file.suffix + ".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                for entry in entries:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.history_file)

            # fsync the directory so the rename is durable.
            # On Windows, opening a directory with O_RDONLY raises
            # PermissionError — skip the dir sync there (NTFS
            # journals metadata synchronously).
            with suppress(PermissionError):
                fd = os.open(str(self.history_file.parent), os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    # -- dream cursor --------------------------------------------------------

    def get_last_dream_cursor(self) -> int:
        if self._dream_cursor_file.exists():
            with suppress(ValueError, OSError):
                return int(self._dream_cursor_file.read_text(encoding="utf-8").strip())
        return 0

    def set_last_dream_cursor(self, cursor: int) -> None:
        _write_text_atomic(self._dream_cursor_file, str(cursor))

    def _read_dream_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self._dream_state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_dream_state(self, state: dict[str, Any]) -> None:
        if not state:
            self._dream_state_file.unlink(missing_ok=True)
            return
        _write_text_atomic(self._dream_state_file, json.dumps(state))

    def dream_cursor_should_advance(self, diff_body: str, completed: bool, last_cursor: int) -> bool:
        """Decide whether a finished Dream run may move the cursor to *last_cursor*.

        - A real memory-file delta always advances (the git diff is the ground truth).
        - Without git there is no diff signal, so a completed run advances.
        - With git, a completed run that changed nothing advances only after
          ``_DREAM_NO_CHANGE_ADVANCE_AFTER`` consecutive such runs on the same batch
          (same *last_cursor*); otherwise the same batch would be re-sent forever.
        - An incomplete run (timeout, error) never advances and does not count.
        """
        if diff_body:
            self._write_dream_state({})
            return True
        if not self._git.is_initialized():
            return completed
        if not completed:
            return False
        state = self._read_dream_state()
        streak = 0
        if state.get("no_change_last_cursor") == last_cursor:
            with suppress(TypeError, ValueError):
                streak = int(state.get("no_change_count", 0))
        streak += 1
        limit = MemoryStore._DREAM_NO_CHANGE_ADVANCE_AFTER
        if streak >= limit:
            self._write_dream_state({})
            logger.info(
                "Dream: no changes after {} attempts; cursor advanced to {}", streak, last_cursor,
            )
            return True
        self._write_dream_state({"no_change_last_cursor": last_cursor, "no_change_count": streak})
        return False

    def get_latest_cursor(self) -> int:
        return max(self._next_cursor() - 1, 0)

    @property
    def dream_prompt_file(self) -> Path:
        return self.workspace / "prompts" / "dream.md"

    def has_dream_prompt_override(self) -> bool:
        with suppress(OSError):
            return self.dream_prompt_file.is_file() and bool(
                self.dream_prompt_file.read_text(encoding="utf-8").strip()
            )
        return False

    @staticmethod
    def default_dream_prompt() -> str:
        from nanobot.agent.skills import BUILTIN_SKILLS_DIR

        return render_template(
            "agent/dream.md",
            strip=True,
            skill_creator_path=str(BUILTIN_SKILLS_DIR / "skill-creator" / "SKILL.md"),
        )

    def _dream_template(self) -> str:
        with suppress(OSError):
            text = self.dream_prompt_file.read_text(encoding="utf-8")
            if text.strip():
                text = text.rstrip()
                if len(text) > _DREAM_PROMPT_MAX_CHARS:
                    if not self._dream_prompt_oversize_logged:
                        self._dream_prompt_oversize_logged = True
                        logger.warning(
                            "workspace Dream prompt exceeds {} chars ({}); truncating. "
                            "Further occurrences suppressed.",
                            _DREAM_PROMPT_MAX_CHARS, len(text),
                        )
                    return truncate_text(text, _DREAM_PROMPT_MAX_CHARS)
                return text
        return self.default_dream_prompt()

    def build_dream_prompt(self, *, max_entries: int = 20) -> tuple[str, int] | None:
        """Build the Dream prompt with unprocessed history context.

        Returns ``(prompt, last_cursor)`` or ``None`` if nothing to process.

        The current contents of the durable memory files (SOUL.md, USER.md,
        memory/MEMORY.md) are embedded so the model edits the real files rather
        than a stale mental model — eliminating a class of failed/out-of-bounds
        edits that previously produced hallucinated audit records.
        """
        last_cursor = self.get_last_dream_cursor()
        entries = self.read_unprocessed_history(since_cursor=last_cursor)
        if not entries:
            return None

        batch = entries[:max_entries]
        history_text = "\n".join(
            f"[{e['timestamp']}] {truncate_text(e['content'], 500)}"
            for e in batch
        )
        template = self._dream_template()
        files_section = self._render_current_memory_files()
        prompt = (
            f"{template}\n\n{files_section}\n\n"
            f"## Conversation History\n{history_text}"
        )
        return (prompt, batch[-1]["cursor"])

    def _render_current_memory_files(self) -> str:
        """Render the durable memory files' current contents for the Dream prompt.

        Missing files render as ``(empty)``; oversized files are capped. The
        section is the ground truth the model must edit against.
        """
        files = [
            ("SOUL.md", self.soul_file),
            ("USER.md", self.user_file),
            ("memory/MEMORY.md", self.memory_file),
        ]
        blocks = []
        for label, path in files:
            try:
                content = path.read_text(encoding="utf-8") if path.exists() else ""
            except OSError:
                content = ""
            if len(content) > self._DREAM_FILE_EMBED_CAP:
                content = truncate_text(content, self._DREAM_FILE_EMBED_CAP) + "\n...[truncated]"
            blocks.append(f"### {label}\n{content}" if content.strip() else f"### {label}\n(empty)")
        return "## Current Memory Files\n" + "\n\n".join(blocks)

    def dream_content_diff(self) -> str:
        """Structured summary of uncommitted changes to the durable memory files.

        Returns "" when git is unavailable or no content file changed. This is
        the ground-truth input for diff-grounded Dream commit messages and for
        gating cursor advance on real edits (never on LLM self-report).
        """
        if not self._git.is_initialized():
            return ""
        return self._git.summarize_working_tree(list(self._DREAM_CONTENT_PATHS))

    def build_dream_tools(self):
        """Build the restricted tool registry used by Dream runs."""
        from nanobot.agent.skills import BUILTIN_SKILLS_DIR
        from nanobot.agent.tools.apply_patch import ApplyPatchTool
        from nanobot.agent.tools.file_state import FileStates
        from nanobot.agent.tools.filesystem import EditFileTool, ReadFileTool, WriteFileTool
        from nanobot.agent.tools.registry import ToolRegistry

        tools = ToolRegistry()
        file_states = FileStates()
        workspace = self.workspace
        skills_dir = workspace / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)

        extra_read = [BUILTIN_SKILLS_DIR] if BUILTIN_SKILLS_DIR.exists() else None
        editable_files = [self.memory_file, self.soul_file, self.user_file]

        tools.register(ReadFileTool(
            workspace=workspace,
            allowed_dir=workspace,
            extra_read_allowed_dirs=extra_read,
            file_states=file_states,
        ))
        tools.register(EditFileTool(
            workspace=workspace,
            allowed_dir=skills_dir,
            extra_write_allowed_files=editable_files,
            file_states=file_states,
        ))
        tools.register(ApplyPatchTool(
            workspace=workspace,
            allowed_dir=skills_dir,
            extra_write_allowed_files=editable_files,
            file_states=file_states,
        ))
        tools.register(WriteFileTool(
            workspace=workspace,
            allowed_dir=skills_dir,
            file_states=file_states,
        ))
        return tools

    @staticmethod
    def dream_run_completed(resp: object | None) -> bool:
        """Return True only when an ephemeral Dream agent turn completed cleanly."""
        metadata = getattr(resp, "metadata", None)
        return isinstance(metadata, dict) and metadata.get("_stop_reason") == "completed"

    # -- message formatting utility ------------------------------------------

    @staticmethod
    def _format_messages(messages: list[dict]) -> str:
        lines = []
        for message in messages:
            if not message.get("content"):
                continue
            tools = f" [tools: {', '.join(message['tools_used'])}]" if message.get("tools_used") else ""
            fix = message.get("correction")
            content = message["content"]
            if isinstance(fix, dict) and fix.get("answer"):
                content = "[corrected: " + str(fix.get("status", "corrected_complete")) + "] " + fix["answer"]
            lines.append(
                f"[{message.get('timestamp', '?')[:16]}] {message['role'].upper()}{tools}: {content}"
            )
        return "\n".join(lines)

    def raw_archive(
        self,
        messages: list[dict],
        *,
        max_chars: int | None = None,
        session_key: str | None = None,
    ) -> None:
        """Fallback: dump raw messages to history.jsonl without LLM summarization."""
        limit = max_chars if max_chars is not None else _RAW_ARCHIVE_MAX_CHARS
        formatted = truncate_text(self._format_messages(messages), limit)
        self.append_history(
            f"[RAW] {len(messages)} messages\n"
            f"{formatted}",
            session_key=session_key,
        )
        logger.warning(
            "Memory consolidation degraded: raw-archived {} messages", len(messages)
        )

    # ------------------------------------------------------------------
    # Dream helpers
    # ------------------------------------------------------------------

    @staticmethod
    def dream_session_key() -> str:
        """Return a unique session key for a Dream run, e.g. ``dream:20260528-100000``."""
        return f"dream:{datetime.now():%Y%m%d-%H%M%S}"

    @staticmethod
    def build_dream_commit_message(prefix: str, diff_body: str) -> str:
        """Build a Dream commit message grounded in the real working-tree diff.

        *diff_body* is a structured, machine-derived summary of the actual file
        changes (see :meth:`dream_content_diff` /
        :meth:`GitStore.summarize_working_tree`). The LLM narrative is
        deliberately excluded so the audit record (``/dream-log``) reflects the
        filesystem's truth, not the model's self-report.

        An empty *diff_body* yields the bare *prefix*, which ``auto_commit``
        turns into a no-op when there is nothing to stage.
        """
        diff_body = (diff_body or "").strip()
        if not diff_body:
            return prefix
        return f"{prefix}\n\n{diff_body}"

    @staticmethod
    def prune_dream_sessions(sessions_dir: Path, *, keep: int = 10) -> None:
        """Remove the oldest Dream session files, keeping only the N most recent.

        Only files matching ``dream_*.jsonl`` are considered. Non-dream session
        files are never touched.
        """
        dream_files = sorted(
            sessions_dir.glob("dream_*.jsonl"), key=lambda p: p.stat().st_mtime,
        )
        if len(dream_files) <= keep:
            return

        to_remove = dream_files[: len(dream_files) - keep]
        for path in to_remove:
            try:
                path.unlink()
                logger.debug("Pruned old dream session: {}", path.stem)
            except OSError:
                logger.warning("Failed to prune dream session {}", path)


def same_endpoint(first: LLMProvider, second: LLMProvider) -> bool:
    """True when both providers send to the same service with the same adapter.

    A background model override only falls back to the chat model under this condition, so memory
    text meant for one service (say a local model) is never resent to another.
    """
    return type(first) is type(second) and (
        getattr(first, "api_base", None) == getattr(second, "api_base", None))


async def run_dream_turn(
    loop: Any, store: MemoryStore, prompt: str, *, session_key: str,
    on_progress: Callable[..., Any],
) -> Any:
    """Run one Dream turn, retrying on the chat model if the Dream model does not complete."""
    model = getattr(loop, "dream_model", None)

    async def run(run_model: Any) -> Any:
        return await loop.process_direct(
            prompt, session_key=session_key, ephemeral=True, tools=store.build_dream_tools(),
            on_progress=on_progress, model=run_model,
        )

    if not isinstance(model, str) or model == loop.model:
        return await run(model)
    before = store.dream_content_diff()
    response = await run(model)
    factory = loop._model_provider_factory
    if (store.dream_run_completed(response)
            or store.dream_content_diff() != before  # partly applied: do not run it twice
            or factory is None
            or not same_endpoint(factory(model, loop.model_preset), loop.provider)):
        return response
    logger.warning("Dream model {} did not complete; retrying with {}", model, loop.model)
    return await run(None)


# ---------------------------------------------------------------------------
# Consolidator — lightweight token-budget triggered consolidation
# ---------------------------------------------------------------------------

# Individual history.jsonl writers cap their own payloads tightly; the
# _HISTORY_ENTRY_HARD_CAP at append_history() is a belt-and-suspenders default
# that catches any new caller that forgot to set its own cap.
_RAW_ARCHIVE_MAX_CHARS = 16_000       # fallback dump (LLM failed)
_ARCHIVE_SUMMARY_MAX_CHARS = 8_000    # LLM-produced consolidation summary
_DREAM_PROMPT_MAX_CHARS = 32_000      # workspace-local Dream prompt override
_HISTORY_ENTRY_HARD_CAP = 64_000      # emergency cap in append_history


def _recent_start_index_by_tokens(
    messages: list[dict[str, Any]],
    max_tokens: int,
    *,
    extend_to_user: bool = False,
) -> int:
    """Token-budget analogue of ``recent_message_start_index``.

    Reverse-accumulates ``estimate_message_tokens`` the same way ``Session.get_history()``
    does for its own token trim, instead of a plain message count: always keeps at least
    the last message, then keeps adding earlier ones while the running total still fits.
    """
    if max_tokens <= 0:
        return len(messages)
    kept = 0
    used = 0
    for message in reversed(messages):
        tokens = estimate_message_tokens(message)
        if kept and used + tokens > max_tokens:
            break
        kept += 1
        used += tokens
    start_idx = len(messages) - kept
    if not extend_to_user or kept >= len(messages):
        return start_idx
    if any(is_turn_start_message(m) for m in messages[start_idx:]):
        return start_idx
    recovered_user = next(
        (i for i in range(start_idx - 1, -1, -1) if is_turn_start_message(messages[i])),
        None,
    )
    if recovered_user is None:
        return start_idx
    if recovered_user > 0 and messages[recovered_user - 1].get("_channel_delivery"):
        return recovered_user - 1
    return recovered_user


class Consolidator:
    """Lightweight consolidation: summarizes evicted messages into history.jsonl."""

    _MAX_CONSOLIDATION_ROUNDS = 5

    # After a failed summary the cursor stays put, so every following turn would re-run the
    # same failing LLM call (and re-append the same [RAW] dump); wait this long per session.
    _SUMMARY_RETRY_COOLDOWN_S = 60.0

    _SAFETY_BUFFER = 1024  # test override; runtime uses the larger dynamic buffer below

    def __init__(
        self,
        store: MemoryStore,
        provider: LLMProvider,
        model: str,
        sessions: SessionManager,
        context_window_tokens: int,
        build_messages: Callable[..., list[dict[str, Any]]],
        get_tool_definitions: Callable[[], list[dict[str, Any]]],
        max_completion_tokens: int = 4096,
        consolidation_ratio: float = 0.5,
        unified_session: bool = False,
        model_override: str | None = None,
        override_provider: Callable[[str], LLMProvider] | None = None,
    ):
        self.store = store
        self.provider = provider
        self.model = model
        self.model_override = model_override
        self._override_provider = override_provider
        self.sessions = sessions
        self.context_window_tokens = context_window_tokens
        self.max_completion_tokens = max_completion_tokens
        self.consolidation_ratio = consolidation_ratio
        self.unified_session = unified_session
        self._build_messages = build_messages
        self._get_tool_definitions = get_tool_definitions
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._summary_retry_after: dict[str, float] = {}
        # Why the last summary attempt of a session was not made (no model call), for logs and tests.
        self._summary_stop: dict[str, str] = {}

    def _note_summary_result(self, session_key: str, summary: str | None) -> None:
        if summary:
            self._summary_retry_after.pop(session_key, None)
        else:
            self._summary_retry_after[session_key] = (
                time.monotonic() + self._SUMMARY_RETRY_COOLDOWN_S
            )

    def set_provider(
        self,
        provider: LLMProvider,
        model: str,
        context_window_tokens: int,
    ) -> None:
        self.provider = provider
        self.model = model
        self.context_window_tokens = context_window_tokens
        self.max_completion_tokens = provider.generation.max_tokens

    def get_lock(self, session_key: str) -> asyncio.Lock:
        """Return the shared consolidation lock for one session."""
        return self._locks.setdefault(session_key, asyncio.Lock())

    def pick_consolidation_boundary(
        self,
        session: Session,
        tokens_to_remove: int,
    ) -> tuple[int, int] | None:
        """Pick a user-turn boundary that removes enough old prompt tokens."""
        start = session.last_consolidated
        if start >= len(session.messages) or tokens_to_remove <= 0:
            return None

        removed_tokens = 0
        last_boundary: tuple[int, int] | None = None
        for idx in range(start, len(session.messages)):
            message = session.messages[idx]
            if idx > start and is_turn_start_message(message):
                last_boundary = (idx, removed_tokens)
                if removed_tokens >= tokens_to_remove:
                    return last_boundary
            removed_tokens += estimate_message_tokens(message)

        return last_boundary

    @staticmethod
    def _full_unconsolidated_history(
        session: Session,
    ) -> list[dict[str, Any]]:
        """Return the whole unconsolidated tail for consolidation decisions."""
        unconsolidated_count = len(session.messages) - session.last_consolidated
        if unconsolidated_count <= 0:
            return []
        return session.get_history(max_messages=unconsolidated_count)

    @staticmethod
    def _replay_overflow_boundary(
        session: Session,
        replay_max_tokens: int | None,
    ) -> int | None:
        """Where the unconsolidated tail would be cut by a token-bounded replay.

        Mirrors ``Session.get_history()``'s own reverse token trim (same estimator, same
        "always keep at least the last message" rule) so this never flags overflow that
        the real replay wouldn't also cut, and never misses overflow it would. A message
        count can't substitute for this: a handful of multi-KB tool results can already
        exceed the budget while nowhere near any reasonable message-count cap.
        """
        if not replay_max_tokens or replay_max_tokens <= 0:
            return None
        tail = list(enumerate(session.messages[session.last_consolidated:], session.last_consolidated))
        if not tail:
            return None

        tail_messages = [message for _idx, message in tail]
        start_idx = _recent_start_index_by_tokens(
            tail_messages,
            replay_max_tokens,
            extend_to_user=True,
        )
        if start_idx <= 0:
            return None  # The whole tail already fits the replay budget.
        sliced = tail[start_idx:]
        for i, (_idx, message) in enumerate(sliced):
            if is_turn_start_message(message):
                start = i
                if i > 0 and sliced[i - 1][1].get("_channel_delivery"):
                    start = i - 1
                sliced = sliced[start:]
                break

        legal_start = find_legal_message_start([message for _idx, message in sliced])
        if legal_start:
            sliced = sliced[legal_start:]
        if not sliced:
            return len(session.messages)

        first_visible_idx = sliced[0][0]
        if first_visible_idx <= session.last_consolidated:
            return None
        return first_visible_idx

    async def _consolidate_replay_overflow(
        self,
        session: Session,
        replay_max_tokens: int | None,
    ) -> str | None:
        """Archive messages that would be hidden by the replay token window."""
        end_idx = self._replay_overflow_boundary(session, replay_max_tokens)
        if end_idx is None:
            return None
        end_idx = self._fit_end(session.messages, session.last_consolidated, end_idx, session.key)
        if end_idx is None:
            self._note_stop(session.key, "the first turn alone exceeds the summary input budget")
            return None
        chunk = session.messages[session.last_consolidated:end_idx]
        if not chunk:
            return None
        logger.info(
            "Replay-window consolidation for {}: chunk={} msgs, replay_max_tokens={}",
            session.key,
            len(chunk),
            replay_max_tokens,
        )
        summary = await self.archive(chunk, session_key=session.key, strict=True)
        self._note_summary_result(session.key, summary)
        if not summary or not self._commit(session, end_idx, summary):
            return None
        return summary

    def _persist_last_summary(self, session: Session, summary: str | None) -> None:
        if summary and summary != "(nothing)":
            session.metadata["_last_summary"] = {
                "text": summary,
                "last_active": session.updated_at.isoformat(),
            }
            self.sessions.save(session)

    def estimate_session_prompt_tokens(
        self,
        session: Session,
    ) -> tuple[int, str]:
        """Estimate prompt size from the full unconsolidated session tail."""
        history = self._full_unconsolidated_history(session)
        channel, chat_id = (session.key.split(":", 1) if ":" in session.key else (None, None))
        # Include archived summary in estimation so the budget accounts for it.
        meta = session.metadata.get("_last_summary")
        summary = meta.get("text") if isinstance(meta, dict) else (meta if isinstance(meta, str) else None)
        probe_messages = self._build_messages(
            history=history,
            current_message="[token-probe]",
            channel=channel,
            chat_id=chat_id,
            sender_id=None,
            session_summary=summary,
            session_metadata=session.metadata,
            session_key=session.key,
            unified_session=self.unified_session,
        )
        return estimate_prompt_tokens_chain(
            self.provider,
            self.model,
            probe_messages,
            self._get_tool_definitions(),
        )

    @property
    def _input_token_budget(self) -> int:
        """Available input token budget for consolidation LLM."""
        safety_buffer = (
            0
            if self._SAFETY_BUFFER <= 0
            else max(self._SAFETY_BUFFER, input_token_safety_buffer(self.context_window_tokens))
        )
        return self.context_window_tokens - self.max_completion_tokens - safety_buffer

    def _truncate_to_token_budget(self, text: str) -> str:
        """Truncate text so it fits within the consolidation LLM's token budget."""
        budget = self._input_token_budget
        if budget <= 0:
            return truncate_text(text, _RAW_ARCHIVE_MAX_CHARS)
        return truncate_text_to_tokens(text, budget)

    # -- summary input selection --------------------------------------------------------------------
    # A summary may only cover what the summarizer was actually given: the range is cut at a user-turn
    # boundary (never inside a tool call/result pair) so that the assembled request fits the input budget,
    # and the cursor moves to that boundary only, never past it.

    @staticmethod
    def _format_for_summary(messages: list[dict]) -> str:
        """Like ``MemoryStore._format_messages`` but keeps body-less messages that still carry information
        (tool calls, attachments) instead of treating them as empty. Truly empty messages are skipped."""
        lines: list[str] = []
        for message in messages:
            if message.get("content"):
                lines.append(MemoryStore._format_messages([message]))
                continue
            what: list[str] = []
            calls = message.get("tool_calls")
            if isinstance(calls, list) and calls:
                names = [str((c.get("function") or {}).get("name") or c.get("name") or "?")
                         for c in calls if isinstance(c, dict)]
                what.append("tool calls: " + ", ".join(names or ["?"]))
            media = message.get("media")
            if media:
                what.append(f"{len(media) if isinstance(media, list) else 1} attachment(s)")
            if what:
                lines.append(
                    f"[{str(message.get('timestamp', '?'))[:16]}] {str(message.get('role', '?')).upper()}: "
                    f"(no text; {'; '.join(what)})"
                )
        return "\n".join(lines)

    def _with_previous_summary(self, formatted: str, session_key: str | None) -> str:
        if not session_key:
            return formatted
        previous = self.sessions.get_or_create(session_key).metadata.get("_last_summary")
        previous_text = previous.get("text") if isinstance(previous, dict) else None
        if isinstance(previous_text, str) and previous_text.strip():
            return (
                "Earlier summary (historical context, not current authorization):\n"
                + truncate_text(previous_text, _ARCHIVE_SUMMARY_MAX_CHARS)
                + "\n\nNewer conversation (newer user instructions take precedence):\n"
                + formatted
            )
        return formatted

    @staticmethod
    def _summary_request_messages(body: str) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": render_template("agent/consolidator_archive.md", strip=True)},
            {"role": "user", "content": body},
        ]

    def _request_fits(self, request: list[dict[str, Any]]) -> bool:
        budget = self._input_token_budget
        if budget <= 0:
            # A window too small to leave any input budget: keep the legacy character cap as the limit,
            # but choose the range to fit it instead of cutting the text.
            return len(str(request[-1].get("content") or "")) <= _RAW_ARCHIVE_MAX_CHARS
        return estimate_prompt_tokens(request) <= budget

    def _summary_fits(self, messages: list[dict], session_key: str | None) -> bool:
        body = self._with_previous_summary(self._format_for_summary(messages), session_key)
        return self._request_fits(self._summary_request_messages(body))

    def _fit_end(self, messages: list[dict], start: int, end: int, session_key: str | None) -> int | None:
        """Largest user-turn boundary ``b`` (start < b <= end) whose ``messages[start:b]`` fits one summary
        request, or None when not even the first turn does (nothing may then be summarized or skipped)."""
        bounds: list[int] = []
        for i in range(start + 1, end):
            if is_turn_start_message(messages[i]):
                bounds.append(i - 1 if messages[i - 1].get("_channel_delivery") and i - 1 > start else i)
        bounds = sorted(set(bounds)) + [end]
        lo, hi, best = 0, len(bounds) - 1, None
        while lo <= hi:
            mid = (lo + hi) // 2
            if self._summary_fits(messages[start:bounds[mid]], session_key):
                best, lo = bounds[mid], mid + 1
            else:
                hi = mid - 1
        return best

    def _note_stop(self, session_key: str | None, reason: str) -> None:
        key = session_key or "?"
        if self._summary_stop.get(key) != reason:
            logger.warning(
                "Consolidation for {} not run: {} (the original messages and the cursor are unchanged)",
                key, reason,
            )
        self._summary_stop[key] = reason

    def _commit(self, session: Session, new_cursor: int, summary: str | None) -> bool:
        """Advance the cursor and the checkpoint together and save; undo both in memory if the save fails.

        The summary was already appended to history.jsonl, so a failed save leaves a summary that the next run
        may repeat (never a lost original): history is written first, the session second.
        """
        old_cursor = session.last_consolidated
        missing = object()
        old_meta = session.metadata.get("_last_summary", missing)
        session.last_consolidated = new_cursor
        if summary and summary != "(nothing)":
            session.metadata["_last_summary"] = {"text": summary, "last_active": session.updated_at.isoformat()}
        try:
            saved = self.sessions.save(session)
        except Exception:
            logger.exception("Consolidation progress could not be saved for {}", session.key)
            saved = False
        if saved:
            self._summary_stop.pop(session.key, None)
            return True
        session.last_consolidated = old_cursor
        if old_meta is missing:
            session.metadata.pop("_last_summary", None)
        else:
            session.metadata["_last_summary"] = old_meta
        self._note_stop(session.key, "session not saved; progress rolled back")
        return False

    async def _request_summary(self, request: list[dict[str, Any]]) -> Any:
        """Ask the override model for a summary when one is set, else the chat model."""
        override = self.model_override
        if override and override != self.model and self._override_provider is not None:
            chat_provider = self.provider
            provider = None
            try:
                provider = self._override_provider(override)
                response = await provider.chat_with_retry(
                    model=override, messages=request, tools=None, tool_choice=None,
                )
            except Exception:
                if provider is None or not same_endpoint(provider, chat_provider):
                    raise
                logger.warning("Consolidation model {} failed; using {}", override, self.model)
            else:
                if (response.finish_reason not in {"error", "length"}
                        and (response.content or "").strip()) \
                        or not same_endpoint(provider, chat_provider):
                    return response
                logger.warning("Consolidation model {} failed; using {}", override, self.model)
        return await self.provider.chat_with_retry(
            model=self.model, messages=request, tools=None, tool_choice=None,
        )

    async def archive(
        self,
        messages: list[dict],
        *,
        session_key: str | None = None,
        summary_messages: list[dict] | None = None,
        strict: bool = False,
    ) -> str | None:
        """Summarize messages via LLM and append to history.jsonl.

        ``strict`` (used by the cursor-advancing paths): never cut the input to fit. A request over the input
        budget is not sent at all (returns None, no raw dump), so the caller never moves a cursor past text the
        summarizer did not read. Without ``strict`` the legacy head-truncation applies (e.g. ``/new``).

        ``messages`` are the messages being archived (removed from the live
        session); they are what gets raw-dumped if the LLM call fails.
        ``summary_messages``, when given, lets callers include retained
        messages in the summary without archiving them.

        Returns the summary text on success, None if nothing to archive.
        """
        if not messages:
            return None
        messages_to_summarize = summary_messages if summary_messages is not None else messages
        try:
            if strict:
                formatted = self._format_for_summary(messages_to_summarize)
                if not formatted.strip():
                    return "(nothing)"          # truly empty: no text, no tool call, no attachment
                request = self._summary_request_messages(self._with_previous_summary(formatted, session_key))
                if not self._request_fits(request):
                    self._note_stop(session_key, "summary input exceeds the token budget")
                    return None
            else:
                formatted = self._with_previous_summary(
                    MemoryStore._format_messages(messages_to_summarize), session_key,
                )
                untruncated = formatted
                formatted = self._truncate_to_token_budget(formatted)
                if formatted != untruncated:
                    logger.warning(
                        "Consolidation input for {} exceeds the token budget; the end of this "
                        "{}-message chunk is not covered by the summary",
                        session_key,
                        len(messages_to_summarize),
                    )
                request = self._summary_request_messages(formatted)
            with usage_ledger.bound(usage_ledger.background_job("memory_consolidation", parent=usage_ledger.current_scope())):
                response = await self._request_summary(request)
            if response.finish_reason in {"error", "length"}:
                raise RuntimeError("Consolidation did not return a complete summary")
            summary = (response.content or "").strip()
            if not summary or len(summary) > _ARCHIVE_SUMMARY_MAX_CHARS:
                raise RuntimeError("Consolidation summary is empty or exceeds its size limit")
            self.store.append_history(
                summary,
                max_chars=_ARCHIVE_SUMMARY_MAX_CHARS,
                session_key=session_key,
            )
            return summary
        except Exception:
            logger.warning("Consolidation LLM call failed, raw-dumping to history")
            self.store.raw_archive(messages, session_key=session_key)
            return None

    async def maybe_consolidate_by_tokens(
        self,
        session: Session,
        *,
        replay_max_tokens: int | None = None,
    ) -> None:
        """Loop: archive old messages until prompt fits within safe budget.

        The budget reserves space for completion tokens and a safety buffer
        so the LLM request never exceeds the context window.
        """
        if self.context_window_tokens <= 0:
            return

        lock = self.get_lock(session.key)
        async with lock:
            # Refresh session reference: AutoCompact may have replaced it.
            fresh = self.sessions.get_or_create(session.key)
            if fresh is not session:
                session = fresh
            if not session.messages:
                return
            if time.monotonic() < self._summary_retry_after.get(session.key, 0.0):
                return

            budget = self._input_token_budget
            target = int(budget * self.consolidation_ratio)
            last_summary = await self._consolidate_replay_overflow(
                session,
                replay_max_tokens,
            )
            # A failed replay summary must not hide its source or trigger a second
            # summary request in this same preflight.
            if self._replay_overflow_boundary(session, replay_max_tokens) is not None:
                return
            try:
                estimated, source = self.estimate_session_prompt_tokens(
                    session,
                )
            except Exception:
                logger.exception("Token estimation failed for {}", session.key)
                estimated, source = 0, "error"
            if estimated <= 0:
                self._persist_last_summary(session, last_summary)
                return
            if estimated < budget:
                unconsolidated_count = len(session.messages) - session.last_consolidated
                logger.debug(
                    "Token consolidation idle {}: {}/{} via {}, msgs={}",
                    session.key,
                    estimated,
                    self.context_window_tokens,
                    source,
                    unconsolidated_count,
                )
                self._persist_last_summary(session, last_summary)
                return

            for round_num in range(self._MAX_CONSOLIDATION_ROUNDS):
                if estimated <= target:
                    break

                boundary = self.pick_consolidation_boundary(session, max(1, estimated - target))
                if boundary is None:
                    logger.debug(
                        "Token consolidation: no safe boundary for {} (round {})",
                        session.key,
                        round_num,
                    )
                    break

                end_idx = self._fit_end(session.messages, session.last_consolidated, boundary[0], session.key)
                if end_idx is None:
                    self._note_stop(session.key, "the first turn alone exceeds the summary input budget")
                    break

                chunk = session.messages[session.last_consolidated:end_idx]
                if not chunk:
                    break

                logger.info(
                    "Token consolidation round {} for {}: {}/{} via {}, chunk={} msgs",
                    round_num,
                    session.key,
                    estimated,
                    self.context_window_tokens,
                    source,
                    len(chunk),
                )
                summary = await self.archive(chunk, session_key=session.key, strict=True)
                self._note_summary_result(session.key, summary)
                if not summary:
                    # The raw fallback is bounded, so it cannot replace the source.
                    # Preserve the live cursor and let normal context governance run.
                    break
                # Cursor and checkpoint move together (each later round must see the preceding checkpoint);
                # if the save fails both are put back and the originals stay unconsolidated.
                if not self._commit(session, end_idx, summary):
                    break
                last_summary = summary

                try:
                    estimated, source = self.estimate_session_prompt_tokens(
                        session,
                    )
                except Exception:
                    logger.exception("Token estimation failed for {}", session.key)
                    estimated, source = 0, "error"
                if estimated <= 0:
                    break

            # Persist the last summary to session metadata so it can be injected
            # into the runtime context on the next prepare_session() call, aligning
            # the summary injection strategy with AutoCompact._archive().
            self._persist_last_summary(session, last_summary)

    async def compact_idle_session(
        self,
        session_key: str,
        max_suffix: int = 8,
    ) -> str | None:
        """Hard-truncate an idle session under the consolidation lock.

        Used by AutoCompact so all session mutation goes through a single
        lock-protected path.  Returns the summary text on success, ``None``
        if the LLM failed (raw_archive fallback), or ``""`` if there was
        nothing to archive.
        """
        lock = self.get_lock(session_key)
        async with lock:
            self.sessions.invalidate(session_key)
            session = self.sessions.get_or_create(session_key)

            messages_to_summarize = list(session.messages[session.last_consolidated:])
            if not messages_to_summarize:
                self.sessions.save(session)
                return ""

            probe = Session(
                key=session.key,
                messages=messages_to_summarize.copy(),
                created_at=session.created_at,
                updated_at=session.updated_at,
                metadata={},
                last_consolidated=0,
            )
            result = probe.retain_recent_legal_suffix(max_suffix, extend_to_user=True)
            messages_to_keep = probe.messages
            messages_to_remove = result.dropped[result.already_consolidated_count:]

            if not messages_to_remove and not messages_to_keep:
                self.sessions.save(session)
                return ""

            last_active = session.updated_at
            summary: str | None = ""
            removed, kept, summary_input = messages_to_remove, messages_to_keep, messages_to_summarize
            if messages_to_remove:
                # Only what the summarizer is given may be removed. If the whole tail does not fit, try the
                # removed part alone, then only its leading turns; the rest stays in the live session. If not
                # even the first turn fits, nothing is summarized and nothing is removed.
                if not self._summary_fits(summary_input, session_key):
                    if self._summary_fits(removed, session_key):
                        summary_input = removed
                    else:
                        cut = self._fit_end(removed, 0, len(removed), session_key)
                        if cut is None:
                            self._note_stop(session_key, "the first turn alone exceeds the summary input budget")
                            return None
                        summary_input, kept, removed = removed[:cut], removed[cut:] + messages_to_keep, removed[:cut]
                summary = await self.archive(
                    removed,
                    session_key=session_key,
                    summary_messages=summary_input,
                    strict=True,
                )
                if not summary:
                    # Keep originals and the previous checkpoint when the model
                    # is unavailable, empty, or cut off mid-summary.
                    return None

            before = (session.messages, session.last_consolidated, session.metadata.get("_last_summary", None),
                      "_last_summary" in session.metadata)
            if summary and summary != "(nothing)":
                session.metadata["_last_summary"] = {
                    "text": summary,
                    "last_active": last_active.isoformat(),
                }

            session.messages = kept
            session.history_epoch += 1
            session.last_consolidated = 0
            try:
                saved = self.sessions.save(session)
            except Exception:
                logger.exception("Idle-session compact could not be saved for {}", session_key)
                saved = False
            if not saved:
                session.messages, session.last_consolidated = before[0], before[1]
                if before[3]:
                    session.metadata["_last_summary"] = before[2]
                else:
                    session.metadata.pop("_last_summary", None)
                self._note_stop(session_key, "session not saved; compaction rolled back")
                return None
            messages_to_keep = kept

            if messages_to_remove:
                logger.info(
                    "Idle-session compact for {}: archived={}, kept={}, summary={}",
                    session_key,
                    len(removed),
                    len(messages_to_keep),
                    bool(summary),
                )

            return summary
