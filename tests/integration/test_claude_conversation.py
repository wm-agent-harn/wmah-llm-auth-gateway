"""Conversations with tools: what Claude wrote goes back to it where it wrote it (#128).

The fake signs its thinking and refuses it in another place. That alone does not show thinking
that was lost altogether, so the answers' contents are compared with what comes back as well.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.claude_fake import Block, answer, assistant_contents, compared
from tests.conftest import chat_payload, v1_error
from tests.integration.claude_harness import ClaudeGateway

THOUGHT = {"type": "thinking", "thinking": ""}
HIDDEN = {"type": "redacted_thinking"}
TOOL = {
    "type": "function",
    "function": {
        "name": "lookup",
        "description": "looks it up",
        "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
    },
}
SYSTEM = {"role": "system", "content": "be brief"}


def _text(text: str) -> Block:
    return {"type": "text", "text": text}


def _use(call_id: str) -> Block:
    return {"type": "tool_use", "id": call_id, "name": "lookup", "input": {"q": call_id, "n": 1.0}}


class Conversation:
    """A caller who keeps every message and sends them all each time."""

    def __init__(self, gateway: ClaudeGateway, *said: dict[str, Any]) -> None:
        self.gateway = gateway
        self.messages = list(said)

    def ask(self, *blocks: Block, expect: int = 200) -> dict[str, Any]:
        """Send the conversation, which Claude answers with `blocks`. Returns the answer, whose
        message is in the conversation from then on."""
        stop_reason = "tool_use" if blocks[-1]["type"] == "tool_use" else "end_turn"
        self.gateway.claude.body = answer(*blocks, stop_reason=stop_reason)
        response = self.gateway.post({"messages": self.messages, "tools": [TOOL]})
        assert response.status_code == expect, response.text
        if expect == 200:
            self.messages.append(response.json()["choices"][0]["message"])
        return response.json()

    def answer_calls(self) -> None:
        for call in self.messages[-1]["tool_calls"]:
            self.messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": f"found {call['id']}"}
            )

    def say(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})


def test_every_request_holds_each_earlier_block_where_claude_wrote_it(
    claude_gateway: ClaudeGateway,
) -> None:
    talk = Conversation(claude_gateway, SYSTEM, {"role": "user", "content": "hello"})
    talk.ask(THOUGHT, _text("Let me look.\n"), _use("toolu_1"))
    talk.answer_calls()
    talk.messages.append({"role": "system", "content": "hurry"})
    two_calls = [_text("Two "), _use("toolu_2"), THOUGHT, _text("more."), _use("toolu_3")]
    talk.ask(THOUGHT, HIDDEN, *two_calls)
    talk.answer_calls()
    talk.ask(THOUGHT, _use("toolu_4"))
    talk.answer_calls()
    talk.ask(THOUGHT, _text("Here is "), THOUGHT, _text("the answer. "))
    talk.say("and now?")
    talk.ask(_text(" "), THOUGHT, _use("toolu_5"))
    talk.answer_calls()
    talk.ask(_text("Done."))

    claude = claude_gateway.claude
    assert len(claude.requests) == 6
    for number, request in enumerate(claude.requests):
        returned = [compared(content) for content in assistant_contents(request.body)]
        assert returned == [compared(content) for content in claude.written[:number]]


def _trimmed(message: dict[str, Any]) -> dict[str, Any]:
    return message | {"content": message["content"].strip()}


def _without_the_field(message: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in message.items() if name != "reasoning_details"}


@pytest.mark.parametrize(
    ("change", "blocks_back"),
    [
        (_trimmed, ["thinking", "text", "tool_use"]),
        (lambda message: message | {"audio": None, "x": 1}, ["thinking", "text", "tool_use"]),
        (_without_the_field, ["text", "tool_use"]),
        (lambda message: message | {"reasoning_details": []}, ["text", "tool_use"]),
    ],
    ids=["trimmed", "with more fields", "without the field", "with the field empty"],
)
def test_a_conversation_goes_on_after_what_callers_do_to_its_messages(
    claude_gateway: ClaudeGateway,
    change: Callable[[dict[str, Any]], dict[str, Any]],
    blocks_back: list[str],
) -> None:
    talk = Conversation(claude_gateway, SYSTEM, {"role": "user", "content": "hello"})
    talk.ask(THOUGHT, _text(" Let me look.\n"), _use("toolu_1"))
    talk.messages[-1] = change(talk.messages[-1])
    talk.answer_calls()
    # The thinking written from here on is bound to the message as it is now.
    talk.ask(THOUGHT, _use("toolu_2"))
    talk.answer_calls()
    talk.ask(_text("Done."))

    first, _second = assistant_contents(claude_gateway.claude.requests[-1].body)
    assert [block["type"] for block in first] == blocks_back


def _another_system(messages: list[dict[str, Any]]) -> None:
    messages[0] = SYSTEM | {"content": "be very brief"}


def _another_question(messages: list[dict[str, Any]]) -> None:
    messages[1] = {"role": "user", "content": "hello!"}


def _one_field_in_between_lost(messages: list[dict[str, Any]]) -> None:
    del messages[4]["reasoning_details"]


@pytest.mark.parametrize(
    "change", [_another_system, _another_question, _one_field_in_between_lost]
)
def test_a_change_before_the_thinking_is_a_400_that_says_what_to_do(
    claude_gateway: ClaudeGateway, change: Callable[[list[dict[str, Any]]], None]
) -> None:
    talk = Conversation(claude_gateway, SYSTEM, {"role": "user", "content": "hello"})
    for number in range(3):
        talk.ask(THOUGHT, _use(f"toolu_{number}"))
        talk.answer_calls()
    change(talk.messages)

    refused = talk.ask(_text("Done."), expect=400)

    assert refused["error"]["type"] == "reasoning_details_rejected"
    assert refused["error"]["param"] is None
    # What it says to do works, for a conversation that is kept somewhere as well.
    talk.messages = [_without_the_field(message) for message in talk.messages]
    talk.ask(_text("Done."))


def test_text_put_where_claude_wrote_none_is_a_400_and_reaches_no_provider(
    claude_gateway: ClaudeGateway,
) -> None:
    talk = Conversation(claude_gateway, {"role": "user", "content": "hello"})
    talk.ask(THOUGHT, _use("toolu_1"))
    talk.messages[-1]["content"] = "Calling a tool."
    talk.answer_calls()

    refused = talk.ask(_text("Done."), expect=400)

    correlation_id = refused["error"]["correlation_id"]
    expected = v1_error("reasoning_details_rejected", correlation_id) | {"param": "messages[1]"}
    assert refused == {"error": expected}
    assert len(claude_gateway.claude.requests) == 1


def test_arguments_too_deep_to_send_are_a_400(claude_gateway: ClaudeGateway) -> None:
    # Arguments are read by themselves and sent further down in the request, so a little below the
    # deepest that can be read are some that cannot be written. Where that is depends on how deep
    # the calls themselves are, so every depth around it is tried.
    refused_at = set()
    for nested in range(9_970, 10_000):
        arguments = '{"a": ' + "[" * nested + "]" * nested + "}"
        function = {"name": "lookup", "arguments": arguments}
        messages = [
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "tool_calls": [{"id": "toolu_1", "type": "function", "function": function}],
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "found"},
        ]
        sent_before = len(claude_gateway.claude.requests)
        response = claude_gateway.post({"messages": messages})
        if len(claude_gateway.claude.requests) == sent_before:
            assert response.status_code == 400, response.text
            assert response.json()["error"]["type"] == "unsupported_parameter"
            refused_at.add(response.json()["error"]["param"])
        else:
            assert response.status_code == 200, response.text

    assert refused_at == {"messages", "messages[1].tool_calls[0].function.arguments"}


def test_another_provider_never_sees_our_entry(
    claude_gateway: ClaudeGateway, capture_upstream
) -> None:
    talk = Conversation(claude_gateway, {"role": "user", "content": "hello"})
    talk.ask(THOUGHT, _use("toolu_1"))
    talk.answer_calls()
    talk.ask(THOUGHT, _text("Done."))
    first, second = talk.messages[1], talk.messages[3]
    theirs = {"type": "reasoning.text", "text": "because", "format": "other"}
    second["reasoning_details"].append(theirs)

    response = claude_gateway.post(chat_payload(messages=talk.messages))

    assert response.status_code == 200, response.text
    sent = capture_upstream.state.last_request
    assert "lag1." not in sent.raw_body
    assert sent.body["messages"] == [
        talk.messages[0],
        _without_the_field(first),
        talk.messages[2],
        second | {"reasoning_details": [theirs]},
    ]
