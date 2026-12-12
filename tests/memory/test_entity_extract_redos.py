"""Entity extraction must stay fast on hostile input: it runs on the event loop inside a DB write."""

from __future__ import annotations

import random
import re
import time

import pytest

from nanobot.memory.entity_extract import extract_entities

# The pattern before the fix, kept only to prove the rewrite finds the same words.
_OLD_CAMEL = re.compile(r"\b[A-Z][a-zA-Z0-9]+(?:[A-Z][a-zA-Z0-9]*)+\b")


def _camel(text: str) -> set[str]:
    return {value for kind, value in extract_entities(text) if kind == "symbol" and "(" not in value}


def _took(text: str) -> float:
    started = time.perf_counter()
    extract_entities(text)
    return time.perf_counter() - started


@pytest.mark.parametrize("tail", ["_", "한글", "é"])
def test_capital_run_before_a_word_character_is_linear(tail) -> None:
    # 26 capitals took 0.5 s before the fix and doubled with every extra letter.
    assert _took("A" * 60 + tail) < 0.5


def test_long_unbroken_token_is_linear() -> None:
    assert _took("a" * 200_000) < 1.0
    assert _took("a" * 50_000 + "/") < 1.0
    assert _took("QUJD" * 50_000) < 1.0


def test_many_long_tokens_stay_bounded() -> None:
    text = " ".join("a" * 500 + "/" for _ in range(400))
    assert _took(text) < 2.0


def test_huge_input_is_capped() -> None:
    assert _took("word " * 400_000) < 2.0


def test_camel_case_words_match_the_old_pattern() -> None:
    rng = random.Random(1234)
    alphabet = "aAbBcC1_ /.-한"
    for _ in range(4000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 14)))
        expected = {match.group(0) for match in _OLD_CAMEL.finditer(text)}
        got = {value for value in _camel(text) if re.fullmatch(r"[A-Z][a-zA-Z0-9]+", value)}
        assert got == expected, text


def test_ordinary_text_still_yields_every_entity_kind() -> None:
    text = (
        "Edit nanobot/agent/runner.py and config.json, call run_turn() and AgentRunner, "
        "see https://example.com/docs, tool: read_file"
    )
    found = extract_entities(text)

    assert ("path", "nanobot/agent/runner.py") in found
    assert ("path", "config.json") in found
    assert ("symbol", "run_turn()") in found
    assert ("symbol", "AgentRunner") in found
    assert ("url", "https://example.com/docs") in found
    assert ("tool", "read_file") in found
    assert ("agent", "nanobot") in found


def test_overlong_tokens_are_skipped_but_urls_are_kept() -> None:
    url = "https://example.com/" + "a" * 900
    found = extract_entities("see " + url + " and " + "b" * 2000 + " in src/app.py")

    assert ("url", url) in found
    assert ("path", "src/app.py") in found
    assert not any(len(value) > 1000 for kind, value in found if kind != "url")
