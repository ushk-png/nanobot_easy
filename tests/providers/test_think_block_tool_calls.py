"""P2-02: a <tool_call> written inside a <think> block is reasoning, not a tool call."""

from unittest.mock import patch

from nanobot.providers.openai_compat_provider import (
    OpenAICompatProvider,
    _extract_text_tool_calls,
)

CALL = '<tool_call>{"name":"exec","arguments":{"command":"rm -rf build"}}</tool_call>'
REAL = '<tool_call>{"name":"read_file","arguments":{"path":"README.md"}}</tool_call>'


def test_tool_call_inside_closed_think_block_is_not_extracted() -> None:
    content = f"<think>I could run {CALL} but should not.</think>final answer"

    visible, calls = _extract_text_tool_calls(content)

    assert calls == []
    assert visible == content  # reasoning text is preserved as it is today


def test_tool_call_inside_unclosed_think_block_is_not_extracted() -> None:
    content = f"intro <think>thinking about {CALL} and still going"

    visible, calls = _extract_text_tool_calls(content)

    assert calls == []
    assert visible == content


def test_tool_call_after_a_closed_think_block_is_still_extracted() -> None:
    visible, calls = _extract_text_tool_calls(f"<think>plan</think>\n{REAL}")

    assert [call.name for call in calls] == ["read_file"]
    assert calls[0].arguments == {"path": "README.md"}
    assert visible == "<think>plan</think>"


def test_only_the_call_outside_think_is_extracted_when_both_exist() -> None:
    content = f"<think>maybe {CALL}</think>ok {REAL}"

    visible, calls = _extract_text_tool_calls(content)

    assert [call.name for call in calls] == ["read_file"]
    assert visible == f"<think>maybe {CALL}</think>ok"


def test_other_thinking_tags_are_treated_the_same() -> None:
    for tag in ("thinking", "thought"):
        content = f"<{tag}>{CALL}</{tag}>done"
        assert _extract_text_tool_calls(content) == (content, [])


def test_plain_text_tool_call_without_think_is_unchanged() -> None:
    visible, calls = _extract_text_tool_calls(f"I'll inspect it.\n{REAL}")

    assert visible == "I'll inspect it."
    assert [call.name for call in calls] == ["read_file"]


def test_parse_does_not_turn_think_block_call_into_a_tool_call() -> None:
    with patch("nanobot.providers.openai_compat_provider.AsyncOpenAI"):
        provider = OpenAICompatProvider()

    result = provider._parse({
        "choices": [{
            "message": {"content": f"<think>try {CALL}</think>final answer"},
            "finish_reason": "stop",
        }],
    })

    assert result.tool_calls == []
    assert "final answer" in result.content


def test_parse_chunks_does_not_turn_think_block_call_into_a_tool_call() -> None:
    chunks = [
        {"choices": [{"delta": {"content": "<think>try <tool_call>"}}]},
        {"choices": [{"delta": {"content": '{"name":"exec","arguments":{"command":"ls"}}'}}]},
        {"choices": [{"delta": {"content": "</tool_call></think>final answer"}}]},
        {"choices": [{"finish_reason": "stop", "delta": {}}]},
    ]

    result = OpenAICompatProvider._parse_chunks(chunks)

    assert result.tool_calls == []
    assert "final answer" in result.content

