from __future__ import annotations

import base64
import copy
import json
import random
import time
from typing import Any

import pytest

from llm_auth_gateway.claude_answer import chat_completion
from llm_auth_gateway.reasoning_details import (
    ReasoningDetailsRejected,
    make_reasoning_details,
    restore_blocks,
    without_own_reasoning_details,
)
from llm_auth_gateway.wire_json import write_json
from tests.conftest import (
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)

SETTINGS = make_settings(
    redis_url=UNUSED_REDIS_URL,
    redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
    provider_base_url=UNUSED_PROVIDER_BASE_URL,
)

THINKING = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}
REDACTED = {"type": "redacted_thinking", "data": "b3BhcXVl"}
BRAND_NEW = {"type": "brand_new", "parts": [{"text": "한글 😀", "n": 1.5, "none": None}]}


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _call(call_id: str) -> dict[str, Any]:
    return {"type": "tool_use", "id": call_id, "name": "lookup", "input": {"q": call_id}}


def _entry(places: Any, version: str = "lag1.") -> dict[str, Any]:
    raw = places if isinstance(places, bytes) else json.dumps(places).encode()
    return {"type": "reasoning.encrypted", "data": version + base64.b64encode(raw).decode()}


THEIRS = {"type": "reasoning.encrypted", "data": "b3BlbmFp", "id": "rs_1", "format": "other"}


# --- what Claude wrote ------------------------------------------------------------------------


def _sent_back(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blocks of the request that follows an answer of `blocks`, whose message the caller
    keeps as JSON and sends back as it came."""
    answer = {
        "id": "msg_demo",
        "model": "demo-claude-upstream",
        "content": blocks,
        "stop_reason": "end_turn",
    }
    completion = chat_completion(write_json(answer), settings=SETTINGS, created=0)
    message = json.loads(write_json(completion.body["choices"][0]["message"]))
    tool_uses = [
        {
            "type": "tool_use",
            "id": call["id"],
            "name": call["function"]["name"],
            "input": json.loads(call["function"]["arguments"]),
        }
        for call in message.get("tool_calls", [])
    ]
    return restore_blocks(message["content"] or "", tool_uses, message.get("reasoning_details"))


def _without_blank_texts(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [block for block in blocks if block["type"] != "text" or block["text"].strip()]


@pytest.mark.parametrize(
    "blocks",
    [
        [],
        [_text("Hello")],
        [_text(" Hello\n"), _call("a"), _call("b")],
        [THINKING],
        [THINKING, _call("a")],
        [THINKING, REDACTED, _text("Hello"), THINKING, _call("a"), THINKING, _call("b")],
        [_text("한글 😀"), THINKING, _text("\ud83d half"), _text("e\u0301 "), BRAND_NEW],
        [_call("a"), _text("after")],
        [_text(""), THINKING, _text("\n\n"), _call("a")],
        [THINKING, _text("lag1.not ours"), THINKING],
    ],
    ids=lambda blocks: " ".join(block["type"] for block in blocks) or "nothing",
)
def test_blocks_come_back_as_claude_wrote_them(blocks: list[dict[str, Any]]) -> None:
    assert _sent_back(blocks) == _without_blank_texts(blocks)


def test_blocks_come_back_as_claude_wrote_them_in_any_order() -> None:
    chance = random.Random(128)
    texts = ["", " ", "\n\n", "Hello", " Hello ", "한글 😀\n", "e\u0301\u2028", "12", "null", "[1]"]
    for _ in range(3_000):
        blocks: list[dict[str, Any]] = []
        for position in range(chance.randrange(9)):
            blocks.append(
                chance.choice(
                    [
                        _text(chance.choice(texts)),
                        _text(chance.choice(texts)),
                        _call(f"toolu_{position}"),
                        THINKING | {"signature": f"c2ln{position}"},
                        REDACTED,
                        BRAND_NEW,
                    ]
                )
            )
        assert _sent_back(blocks) == _without_blank_texts(blocks), blocks


@pytest.mark.parametrize(
    ("blocks", "there"),
    [
        ([], False),
        ([_text("a")], False),
        ([_call("a")], False),
        ([_text("a"), _call("a"), _call("b")], False),
        ([_text("a"), _text("b")], True),
        ([_call("a"), _text("a")], True),
        ([_text("a"), _call("a"), _text("b")], True),
        ([THINKING], True),
        ([THINKING, _text("a")], True),
        ([_text("a"), _call("a"), THINKING, _call("b")], True),
        ([BRAND_NEW], True),
    ],
    ids=lambda value: (
        " ".join(block["type"] for block in value) or "nothing" if isinstance(value, list) else None
    ),
)
def test_the_field_is_there_only_when_the_message_alone_would_lose_something(
    blocks: list[dict[str, Any]], there: bool
) -> None:
    entries = make_reasoning_details(blocks)

    assert len(entries) == there
    assert all(entry.keys() == {"type", "data"} for entry in entries)


# Callers keep conversations, so what one version wrote every later one has to read.
STORED = (
    "lag1.W3sidHlwZSI6InRoaW5raW5nIiwidGhpbmtpbmciOiIiLCJzaWduYXR1cmUiOiJjMmxuYm1GMGRYSmwifSw1LCJ0"
    "b29sdV9hIixudWxsXQ=="
)


def test_a_stored_conversation_reads_as_it_did() -> None:
    blocks = [THINKING, _text("Hello"), _call("toolu_a"), _text(" there")]

    assert make_reasoning_details(blocks) == [{"type": "reasoning.encrypted", "data": STORED}]
    assert restore_blocks("Hello there", [_call("toolu_a")], [{"data": STORED}]) == blocks


# --- what callers do to a message -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "calls", "details", "blocks"),
    [
        # Ours left out, all of it.
        ("Hi", ["a"], None, [_text("Hi"), _call("a")]),
        ("Hi", ["a"], [], [_text("Hi"), _call("a")]),
        ("", ["a"], None, [_call("a")]),
        (" \n", [], None, []),
        # Another provider's, or no list of entries at all.
        ("Hi", ["a"], [THEIRS], [_text("Hi"), _call("a")]),
        ("Hi", [], "lag1.", [_text("Hi")]),
        ("Hi", [], [None, "lag1.", {"data": None}, {"data": ["lag1."]}, {}], [_text("Hi")]),
        ("Hi", [], [{"data": "lag.W10="}, {"data": " lag1.W10="}], [_text("Hi")]),
        ("Hi", [], [THEIRS, _entry([THINKING, None])], [THINKING, _text("Hi")]),
        # The one text trimmed, or gone.
        ("Hi", ["a"], [_entry([THINKING, None, "a"])], [THINKING, _text("Hi"), _call("a")]),
        ("", ["a"], [_entry([THINKING, None, "a"])], [THINKING, _call("a")]),
        # A blank put where there was no text.
        (" \n", ["a"], [_entry([THINKING, "a"])], [THINKING, _call("a")]),
        # The calls in another order.
        ("", ["b", "a"], [_entry(["a", THINKING, "b"])], [_call("a"), THINKING, _call("b")]),
    ],
)
def test_what_a_caller_may_do_to_a_message(
    text: str, calls: list[str], details: Any, blocks: list[dict[str, Any]]
) -> None:
    assert restore_blocks(text, [_call(call_id) for call_id in calls], details) == blocks


@pytest.mark.parametrize(
    ("text", "calls", "details"),
    [
        pytest.param(text, calls, details, id=name)
        for name, (text, calls, details) in {
            "no base64": ("", [], [{"data": "lag1.***"}]),
            "no ASCII": ("", [], [{"data": "lag1.한글"}]),
            "base64 with a stray character": ("", [], [{"data": "lag1.W1*0="}]),
            "base64 cut short": ("", [], [{"data": STORED[:-3]}]),
            "nothing": ("", [], [{"data": "lag1."}]),
            "no JSON": ("", [], [_entry(b"[")]),
            "no UTF-8": ("", [], [_entry(b'["\xff"]')]),
            "too deep": ("", [], [_entry(b"[" * 100_000)]),
            "no list": ("", [], [_entry({"type": "thinking"})]),
            "a number and no list": ("Hello", [], [_entry(5)]),
            "a later version": ("", [], [_entry([], "lag2.")]),
            "a version spelled otherwise": ("", [], [_entry([], "lag01.")]),
            "ours twice": ("", [], [_entry([]), _entry([])]),
            "ours twice, one of a later version": ("", [], [_entry([]), _entry([], "lag2.")]),
            "more text than there is": ("Hell", [], [_entry([5, None])]),
            "text that was used": ("Hello", [], [_entry([3, 3, None])]),
            "a length below 0": ("Hello", [], [_entry([-1, None])]),
            "a length that is true": ("Hello", [], [_entry([True, None])]),
            "a length that is no integer": ("Hello", [], [_entry([1.0, None])]),
            "a length of 4,301 digits": ("Hello", [], [_entry(b"[" + b"1" * 4_301 + b"]")]),
            "a list": ("Hello", [], [_entry([[None]])]),
            "text put where there was none": ("Calling it.", ["a"], [_entry([THINKING, "a"])]),
            "text left over": ("Hello", [], [_entry([THINKING, 4])]),
            "a call that is not there": ("", [], [_entry([THINKING, "a"])]),
            "a call nobody made": ("", ["a", "b"], [_entry([THINKING, "a"])]),
            "a call with another id": ("", ["b"], [_entry([THINKING, "a"])]),
            "a call named twice": ("", ["a"], [_entry(["a", THINKING, "a"])]),
            "a call sent twice": ("", ["a", "a"], [_entry([THINKING, "a"])]),
            "a block without a type": ("", [], [_entry([{}])]),
            "a type that is no text": ("", [], [_entry([{"type": ["text"]}])]),
            "a cache mark": ("", [], [_entry([THINKING | {"cache_control": None}])]),
        }.items()
    ]
    + [
        pytest.param("", [], [_entry([{"type": kind}])], id=f"a block of type {kind}")
        for kind in (
            "text",
            "image",
            "document",
            "search_result",
            "tool_use",
            "tool_result",
            "server_tool_use",
            "web_search_tool_result",
            "web_fetch_tool_result",
            "code_execution_tool_result",
            "bash_code_execution_tool_result",
            "text_editor_code_execution_tool_result",
            "tool_search_tool_result",
            "container_upload",
        )
    ],
)
def test_what_does_not_fit_is_refused_by_place(text: str, calls: list[str], details: Any) -> None:
    # The place is the caller's own number for the message, which the translator adds.
    with pytest.raises(ReasoningDetailsRejected):
        restore_blocks(text, [_call(call_id) for call_id in calls], details)


def test_a_text_in_very_many_pieces_holds_nobody_up() -> None:
    # The gateway answers nobody else meanwhile. Copying what is left of the text at every piece
    # took this one most of a minute.
    text = "가" * 400_000 + "😀"
    details = [_entry([1] * 400_000 + [None])]

    started = time.process_time()
    blocks = restore_blocks(text, [], details)

    assert time.process_time() - started < 5
    assert len(blocks) == 400_001
    assert blocks[-1] == _text("😀")


# --- the same conversation at another provider ------------------------------------------------


def _conversation(*details: Any) -> dict[str, Any]:
    return {
        "model": "local-model",
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi", "reasoning_details": list(details), "x": 1},
            {"role": "user", "content": "Again"},
        ],
        "temperature": 0.5,
    }


def test_another_providers_entries_stay_when_ours_are_taken_out() -> None:
    body = _conversation(THEIRS, _entry([THINKING, None]), "text", _entry([]))
    before = copy.deepcopy(body)

    assert without_own_reasoning_details(body) == _conversation(THEIRS, "text")
    assert body == before


def test_the_field_goes_when_nothing_is_left_in_it() -> None:
    expected = _conversation()
    del expected["messages"][1]["reasoning_details"]

    assert without_own_reasoning_details(_conversation(_entry([THINKING, None]))) == expected


@pytest.mark.parametrize("version", ["lag2.", "lag10."])
def test_a_later_version_is_ours_too(version: str) -> None:
    later = _entry([THINKING, None], version)

    assert without_own_reasoning_details(_conversation(later, THEIRS)) == _conversation(THEIRS)
    with pytest.raises(ReasoningDetailsRejected):
        restore_blocks("Hi", [], [later])


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"messages": None},
        {"messages": "text"},
        {"messages": {"reasoning_details": [_entry([])]}},
        {"messages": [None, "text", 1, [_entry([])], {}]},
        {"messages": [{"reasoning_details": None}]},
        {"messages": [{"reasoning_details": "lag1.W10="}]},
        {"messages": [{"reasoning_details": _entry([])}]},
        {"messages": [{"reasoning_details": [None, "lag1.W10=", ["lag1."], {}]}]},
        {"messages": [{"reasoning_details": [{"data": None}, {"data": 1}, {"data": ["lag1."]}]}]},
        # Of the right shape, with nothing of ours in it.
        _conversation(),
        _conversation(THEIRS),
    ],
    ids=lambda body: json.dumps(body)[:60],
)
def test_what_is_not_shaped_like_a_conversation_goes_on_untouched(body: dict[str, Any]) -> None:
    assert without_own_reasoning_details(body) is body
