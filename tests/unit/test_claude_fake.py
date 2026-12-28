"""The fake Messages API is held to the documentation, or it would hold nobody to it (#128)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from tests.claude_fake import (
    MESSAGES_PATH,
    FakeClaude,
    answer,
    assistant_contents,
    compared,
    refusal,
)

SAID = {"role": "user", "content": [{"type": "text", "text": "hello"}]}
ANSWERED = {"role": "assistant", "content": [{"type": "text", "text": "hi"}]}
TOLD = {"role": "system", "content": [{"type": "text", "text": "be brief"}]}
CALLED = {
    "role": "assistant",
    "content": [{"type": "tool_use", "id": "toolu_demo", "name": "lookup", "input": {}}],
}
RESULT = {"type": "tool_result", "tool_use_id": "toolu_demo"}
RETURNED = {"role": "user", "content": [RESULT]}
UNANSWERED = "`tool_use` ids were found without `tool_result` blocks immediately after"


def _request(*messages: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {"model": "demo", "max_tokens": 9, "messages": list(messages or [SAID])} | changes


@pytest.mark.parametrize(
    "request_body",
    [
        _request(system=[{"type": "text", "text": "be brief"}]),
        _request(SAID, SAID, TOLD, TOLD),
        _request(SAID, TOLD, ANSWERED, SAID),
        _request(SAID, CALLED, RETURNED, TOLD),
        _request(SAID, CALLED, {"role": "user", "content": [RESULT, *SAID["content"]]}),
        _request(SAID, CALLED, RETURNED, SAID),
    ],
    ids=["system", "system at the end", "system between", "after results", "text after", "split"],
)
def test_a_request_that_keeps_the_rules_is_taken(request_body: dict[str, Any]) -> None:
    assert refusal(request_body) is None


@pytest.mark.parametrize(
    ("request_body", "said"),
    [
        (_request(temperature=1), "temperature: Extra inputs are not permitted"),
        (_request(response_format={}), "response_format: Extra inputs are not permitted"),
        ({"model": "demo", "messages": [SAID]}, "max_tokens: Field required"),
        (_request({"role": "user", "content": ""}), "messages.0.content.0.text"),
        (_request(system=[{"type": "text", "text": ""}]), "system.0.text"),
        (_request(TOLD, SAID), "`system`"),
        (_request(SAID, TOLD, SAID), "`system`"),
        (_request(SAID, ANSWERED, TOLD), "`system`"),
        (_request(SAID, CALLED), UNANSWERED),
        (_request(SAID, CALLED, SAID), UNANSWERED),
        (_request(SAID, CALLED, SAID | {"content": [*SAID["content"], RESULT]}), UNANSWERED),
        (_request(SAID, ANSWERED, RETURNED), "a `tool_result` block without"),
        (
            _request(SAID, CALLED, SAID | {"content": [RESULT, *SAID["content"], RESULT]}),
            "a `tool_result` block without",
        ),
    ],
)
def test_a_request_that_breaks_a_rule_is_refused(request_body: dict[str, Any], said: str) -> None:
    assert said in (refusal(request_body) or "")


# --- thinking ---------------------------------------------------------------------------------

THOUGHT = {"type": "thinking", "thinking": ""}
SECOND_CALL = CALLED["content"][0] | {"id": "toolu_second"}
WRITTEN = [
    THOUGHT,
    {"type": "text", "text": "Let me look. "},
    {"type": "redacted_thinking"},
    CALLED["content"][0],
    THOUGHT,
    SECOND_CALL,
]
SETTINGS = {
    "system": [{"type": "text", "text": "be brief"}],
    "tools": [{"name": "lookup", "input_schema": {"type": "object"}}],
}
RESULTS = {"role": "user", "content": [RESULT, RESULT | {"tool_use_id": "toolu_second"}]}


def _next_request(
    change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]], **changes: Any
) -> tuple[int, dict[str, Any], bool]:
    """The answer to the request after one that was answered with WRITTEN, whose blocks go back
    as `change` makes them; and whether they are what was written."""
    claude = FakeClaude(body=answer(*WRITTEN, stop_reason="tool_use"))

    def send(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        status, _headers, raw = claude.respond(MESSAGES_PATH, {}, json.dumps(body).encode())
        return status, json.loads(raw)

    status, first = send(_request(SAID, **SETTINGS))
    assert (status, first["content"]) == (200, claude.written[0])
    returned = {"role": "assistant", "content": change(first["content"])}
    status, said = send(_request(SAID, returned, RESULTS, **SETTINGS | changes))
    [content] = assistant_contents(claude.requests[-1].body)
    return status, said, compared(content) == compared(claude.written[0])


@pytest.mark.parametrize(
    "change",
    [
        lambda blocks: blocks,
        lambda blocks: [blocks[0], {"type": "text", "text": "\n"}, *blocks[1:]],
        lambda blocks: [blocks[0], blocks[1] | {"text": "Let me look."}, *blocks[2:]],
        lambda blocks: [*blocks[:-1], blocks[-1] | {"cache_control": {"type": "ephemeral"}}],
    ],
    ids=["as written", "with a blank text", "with the text trimmed", "marked for the cache"],
)
def test_thinking_that_comes_back_where_it_was_written_is_taken(change) -> None:
    status, said, is_what_was_written = _next_request(change)

    assert status == 200, said
    assert is_what_was_written


@pytest.mark.parametrize(
    "change",
    [
        lambda blocks: [blocks[1], blocks[0], *blocks[2:]],
        lambda blocks: [*blocks[:2], *blocks[3:5], blocks[2], blocks[5]],
        lambda blocks: [*blocks[:2], *blocks[3:]],
        lambda blocks: [*blocks[:3], blocks[4], blocks[3], blocks[5]],
    ],
    ids=["moved behind the text", "two exchanged", "one in between lost", "moved before a call"],
)
def test_the_fake_catches_a_translator_that_moves_or_loses_thinking(change) -> None:
    status, said, _ = _next_request(change)

    assert status == 400
    assert "The block is bound to a different conversation" in said["error"]["message"]


def test_the_fake_catches_a_translator_that_loses_all_thinking_only_by_what_it_wrote() -> None:
    status, _said, is_what_was_written = _next_request(
        lambda blocks: [block for block in blocks if "thinking" not in block["type"]]
    )

    assert status == 200
    assert not is_what_was_written


@pytest.mark.parametrize(
    "changes",
    [
        {"system": [{"type": "text", "text": "be very brief"}]},
        {"tools": [SETTINGS["tools"][0] | {"description": "looks it up"}]},
    ],
    ids=["system", "tools"],
)
def test_thinking_does_not_outlive_what_it_was_written_after(changes: dict[str, Any]) -> None:
    status, said, _ = _next_request(lambda blocks: blocks, **changes)

    assert status == 400
    assert "bound to a different conversation" in said["error"]["message"]
