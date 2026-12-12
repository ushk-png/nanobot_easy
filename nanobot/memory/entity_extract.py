"""Deterministic entity extraction for Phase 1 conversation memory."""

from __future__ import annotations

import re
from collections.abc import Iterable

_PATH_RE = re.compile(
    r"(?P<path>(?:~|/|\.?\.?/)?[\w@.+-]+(?:/[\w@.+-]+)+(?:\.(?:py|json|ya?ml|md|toml|txt|sh|sql|js|ts|tsx|jsx|html|css))?)"
)
_FILE_RE = re.compile(r"(?<![\w./-])(?P<file>[\w@.+-]+\.(?:py|json|ya?ml|md|toml|txt|sh|sql|js|ts|tsx|jsx|html|css))(?![\w/-])")
_SNAKE_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\(\)?")
# Candidate CamelCase words. The "needs a second capital" rule is checked in code: folding it into
# the pattern as ``[a-zA-Z0-9]+(?:[A-Z][a-zA-Z0-9]*)+`` is ambiguous, and on a run of capitals
# followed by "_" or a Hangul letter it backtracks exponentially (26 capitals took half a second,
# 40 would take hours) while holding the event loop and the database transaction.
_CAMEL_RE = re.compile(r"\b[A-Z][a-zA-Z0-9]+\b")
_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
_TOOL_HINT_RE = re.compile(r"\b(?:tool|Tool|TOOL)[:= ]+([a-zA-Z_][a-zA-Z0-9_\-.]*)")
_AGENT_NAMES = ("nanobot", "AGENT_A", "AGENT_B")

# Tool results can hold minified code, base64 or other huge unbroken strings. The path and symbol
# patterns rescan such a run from every position (quadratic: 50,000 characters took 19 seconds),
# and no path, file or identifier is that long, so those runs are skipped. URLs are matched on the
# original text, whose pattern is linear.
_MAX_TOKEN_CHARS = 512
_MAX_SCAN_CHARS = 200_000
_NON_SPACE_RE = re.compile(r"\S+")


def _drop_overlong_tokens(text: str) -> str:
    return _NON_SPACE_RE.sub(
        lambda match: match.group(0) if len(match.group(0)) <= _MAX_TOKEN_CHARS else " ",
        text,
    )


def extract_entities(content: str | None, metadata_json: str | None = None) -> set[tuple[str, str]]:
    """Return ``(kind, value)`` pairs from raw text without LLM assistance."""
    text = "\n".join(part for part in (content or "", metadata_json or "") if part)
    if not text:
        return set()
    text = text[:_MAX_SCAN_CHARS]
    found: set[tuple[str, str]] = set()
    for match in _URL_RE.finditer(text):
        found.add(("url", match.group(0).rstrip(".,")))
    words = _drop_overlong_tokens(text)
    for regex, group in ((_PATH_RE, "path"), (_FILE_RE, "file")):
        for match in regex.finditer(words):
            value = match.group(group).strip("`'\".,;:)")
            if value and "/" in value or "." in value:
                found.add(("path", value))
    for match in _SNAKE_RE.finditer(words):
        value = match.group(0)
        if len(value) >= 3 and "__" not in value:
            found.add(("symbol", value))
    for match in _CAMEL_RE.finditer(words):
        word = match.group(0)
        if any(char.isupper() for char in word[2:]):  # a capital after the first two letters
            found.add(("symbol", word))
    for match in _TOOL_HINT_RE.finditer(words):
        found.add(("tool", match.group(1)))
    lowered = text.lower()
    for name in _AGENT_NAMES:
        if name.lower() in lowered:
            found.add(("agent", name))
    return found


def exact_terms_from_query(query: str, exact: Iterable[str] | None = None) -> set[str]:
    terms = {str(x).strip() for x in (exact or []) if str(x).strip()}
    for kind, value in extract_entities(query):
        if kind in {"path", "symbol", "tool", "agent", "url"}:
            terms.add(value)
    return terms
