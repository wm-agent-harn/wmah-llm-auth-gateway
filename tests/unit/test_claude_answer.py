from __future__ import annotations

import base64
import json
import logging
from typing import Any

import pytest

from llm_auth_gateway.claude_answer import ChatCompletion, MisshapenAnswer, chat_completion
from llm_auth_gateway.claude_request import messages_request
from llm_auth_gateway.wire_json import write_json
from tests.claude_fake import MESSAGES_PATH, FakeClaude, answer, assistant_contents
from tests.conftest import (
    SENTINEL_PROVIDER_KEY,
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
CREATED = 1893456000

# With a part that the rules for log lines would mask (#126).
SIGNATURE = "EqQB+/9CkYIBhgCKkDpassword=x0=="
THINKING = {"type": "thinking", "thinking": "", "signature": SIGNATURE}
TEXT = {"type": "text", "text": "Let me look."}
CALL = {"type": "tool_use", "id": "toolu_demo", "name": "lookup", "input": {"q": "a"}}
LATER_CALL = CALL | {"id": "toolu_later"}

ANSWER = {
    "id": "msg_demo",
    "type": "message",
    "role": "assistant",
    "model": "demo-claude-upstream",
    "content": [TEXT],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "stop_details": None,
    "usage": {"input_tokens": 10, "output_tokens": 20},
}


def _completion(raw: bytes) -> ChatCompletion:
    return chat_completion(raw, settings=SETTINGS, created=CREATED)


def _answered(**changes: Any) -> ChatCompletion:
    return _completion(write_json(ANSWER | changes))


def _choice(completion: ChatCompletion) -> dict[str, Any]:
    [choice] = completion.body["choices"]
    return choice


def _message(completion: ChatCompletion) -> dict[str, Any]:
    return _choice(completion)["message"]


def _in_data(message: dict[str, Any]) -> list[Any]:
    [entry] = message["reasoning_details"]
    return json.loads(base64.b64decode(entry["data"].removeprefix("lag1.")))


def _with_input(source: str) -> bytes:
    """An answer whose one tool call has `source`, letter for letter, as its input."""
    marked = write_json(ANSWER | {"content": [CALL | {"input": "INPUT"}]}).decode()
    return marked.replace('"INPUT"', source).encode()


def _arguments(raw: bytes) -> list[str]:
    return [call["function"]["arguments"] for call in _message(_completion(raw))["tool_calls"]]


# --- the whole answer -------------------------------------------------------------------------


def test_an_answer_becomes_a_whole_chat_completion() -> None:
    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 100,
        "output_tokens": 20,
        "output_tokens_details": {"thinking_tokens": 8},
        "service_tier": "standard",
    }

    completion = _answered(
        content=[THINKING, TEXT, CALL], stop_reason="tool_use", usage=usage, brand_new=True
    )

    data = base64.b64encode(write_json([THINKING, None, "toolu_demo"])).decode()
    assert completion == ChatCompletion(
        body={
            "id": "msg_demo",
            "object": "chat.completion",
            "created": CREATED,
            "model": "demo-claude-upstream",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "logprobs": None,
                    "message": {
                        "role": "assistant",
                        "content": "Let me look.",
                        "refusal": None,
                        "tool_calls": [
                            {
                                "id": "toolu_demo",
                                "type": "function",
                                "function": {"name": "lookup", "arguments": '{"q":"a"}'},
                            }
                        ],
                        "reasoning_details": [
                            {"type": "reasoning.encrypted", "data": f"lag1.{data}"}
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 130,
                "completion_tokens": 20,
                "total_tokens": 150,
                "prompt_tokens_details": {"cached_tokens": 100, "cache_write_tokens": 20},
                "completion_tokens_details": {"reasoning_tokens": 8},
            },
        },
        error_category=None,
    )


def test_a_message_has_only_the_fields_it_needs() -> None:
    assert _message(_answered()) == {
        "role": "assistant", "content": "Let me look.", "refusal": None,
    }


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(raw, id=name)
        for name, raw in {
            "no JSON": b"<html>",
            "no UTF-8": b'{"id": "\xff"}',
            "a list": b"[]",
            "null": b"null",
            "no object of ours": b'{"type": "error"}',
            "a depth nobody can read": b"[" * 100_000,
            "a depth nobody can mask": write_json(ANSWER).replace(
                b'"end_turn"', b"[" * 5_000 + b"]" * 5_000
            ),
            "tokens past any number": write_json(ANSWER).replace(
                b'"input_tokens":10', b'"input_tokens":1e999'
            ),
        }.items()
    ]
    + [
        pytest.param(
            write_json({key: item for key, item in ANSWER.items() if key != name}),
            id=f"no {name}",
        )
        for name in ("id", "model", "content")
    ]
    + [
        pytest.param(write_json(ANSWER | changes), id=json.dumps(changes))
        for changes in [
            {"id": None},
            {"model": 1},
            {"content": None},
            {"content": "text"},
            {"content": {"type": "text", "text": "a"}},
            {"content": ["text"]},
            {"content": [{"text": "a"}]},
            {"content": [{"type": ["text"], "text": "a"}]},
            {"content": [{"type": "text"}]},
            {"content": [{"type": "text", "text": None}]},
            {"content": [CALL | {"id": None}]},
            {"content": [CALL | {"name": 1}]},
            {"content": [CALL | {"input": None}]},
            {"content": [CALL | {"input": "{}"}]},
            {"usage": [1]},
            {"usage": {"input_tokens": "10"}},
            {"usage": {"input_tokens": 1.5}},
            {"usage": {"output_tokens": True}},
            {"usage": {"output_tokens_details": 8}},
        ]
    ],
)
def test_an_answer_of_another_shape_is_refused(raw: bytes) -> None:
    with pytest.raises(MisshapenAnswer):
        _completion(raw)


# --- text and tool calls ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("blocks", "content"),
    [
        ([], ""),
        ([THINKING], ""),
        ([CALL], None),
        ([THINKING, CALL], None),
        ([TEXT, THINKING, {"type": "text", "text": " Found\n"}, CALL], "Let me look. Found\n"),
    ],
    ids=["nothing", "thinking", "a call", "thinking and a call", "two texts"],
)
def test_an_answer_without_text(blocks: list[dict[str, Any]], content: str | None) -> None:
    # The last row is the control: texts are joined with nothing in between.
    assert _message(_answered(content=blocks))["content"] == content


@pytest.mark.parametrize(
    "source",
    [
        "{}",
        '{ "a" : [ 1.50 , 1e5, 1E+2, -0.0, 0.1000000000000000055, 12345678901234567890 ] }',
        '{"a": 1, "a": 2, "\\u0061": 3}',
        '{"path": "\\/tmp\\u002f\\ud55c \\" 한 \\\\", "half": "\\ud83d"}',
        '{"input": {"input": 1.0}, "type": "text", "content": [{"input": 2.0}]}',
        '{"text": "\\"input\\": {\\"q\\": 1.0}, }]"}',
        '{\n\t"a":\r\n null\n}',
    ],
)
def test_tool_arguments_are_the_providers_own_text(source: str) -> None:
    assert _arguments(_with_input(source)) == [source]


def test_the_arguments_are_found_wherever_the_answer_has_them() -> None:
    # Of a key given twice the last one counts, as everywhere else JSON is read.
    raw = rb"""
    { "content" : [ {"type": "tool_use", "id": "old", "name": "old", "input": {"old": 1.0}} ],
      "id": "msg_demo", "model": "demo-claude-upstream", "stop_reason": "tool_use",
      "content" : [
        { "type": "text", "text": "\"input\": {\"q\": 0.0}, \"content\": []" } ,
        { "type": "brand_new", "input": {"q": 0.00} },
        { "input": {"q": 1.0}, "type": "tool_use", "id": "a", "name": "one" , "in\u0070ut" :
          {"q": 1.10} },
        { "type": "thinking", "thinking": "", "signature": "x" },
        {"type":"tool_use","id":"b","name":"two","input":{"q":[]}}
      ] } """

    assert _arguments(raw) == ['{"q": 1.10}', '{"q":[]}']


ESCAPED_KEY = "".join(f"\\u{ord(character):04x}" for character in SENTINEL_PROVIDER_KEY)


@pytest.mark.parametrize(
    ("source", "arguments"),
    [
        (f'{{"a": "{SENTINEL_PROVIDER_KEY}", "n": 1}}', '{"a":"[REDACTED]","n":1}'),
        (f'{{"a": "x {ESCAPED_KEY}"}}', '{"a":"x [REDACTED]"}'),
        (f'{{"a": "{SENTINEL_PROVIDER_KEY}", "a": 1}}', '{"a":1}'),
        (f'{{"a": "{ESCAPED_KEY}", "a": 1}}', '{"a":1}'),
        (f'{{"a": {{"b": ["{ESCAPED_KEY}"]}}, "a": 1}}', '{"a":1}'),
        (f'{{"a": [{{"b": "{ESCAPED_KEY}", "b": 1}}]}}', '{"a":[{"b":1}]}'),
        (f'{{"{SENTINEL_PROVIDER_KEY}": 1}}', '{"[REDACTED]":1}'),
        (f'{{"{ESCAPED_KEY}": 1}}', '{"[REDACTED]":1}'),
        ('{"a": "lag\\u005fsk_abc_def"}', '{"a":"lag_sk_[REDACTED]"}'),
    ],
    ids=[
        "as it is",
        "escaped",
        "earlier value of a repeated key",
        "escaped, earlier value of a repeated key",
        "escaped, inside the earlier value of a repeated key",
        "escaped, earlier value of a repeated key further in",
        "a key's name",
        "a key's name, escaped",
        "a gateway key of any caller, escaped",
    ],
)
def test_a_secret_in_tool_arguments_is_masked_however_it_is_spelled(
    source: str, arguments: str
) -> None:
    assert _arguments(_with_input(source)) == [arguments]


def test_a_secret_in_thinking_is_masked_before_it_is_encoded() -> None:
    thinking = THINKING | {"thinking": f"the key is {SENTINEL_PROVIDER_KEY}"}
    texts = [{"type": "text", "text": f"{SENTINEL_PROVIDER_KEY}."}, TEXT]

    message = _message(_answered(content=[thinking, *texts]))

    # The length is that of the text the caller holds; the signature is as it was.
    assert _in_data(message) == [
        THINKING | {"thinking": "the key is [REDACTED]"}, len("[REDACTED]."), None,
    ]
    assert message["content"] == "[REDACTED].Let me look."


# --- how it ended -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "finish_reason", "error_category", "content", "calls"),
    [
        ({"stop_reason": "end_turn"}, "stop", None, "Let me look.", []),
        # The provider may or may not leave the string it stopped at in the text.
        (
            {"stop_reason": "stop_sequence", "stop_sequence": "look."},
            "stop", None, "Let me ", [],
        ),
        (
            {"stop_reason": "stop_sequence", "stop_sequence": "END"},
            "stop", None, "Let me look.", [],
        ),
        (
            {
                "stop_reason": "stop_sequence",
                "stop_sequence": "look.",
                "content": [TEXT, CALL],
            },
            "stop", None, "Let me look.", ["toolu_demo"],
        ),
        ({"stop_reason": "stop_sequence", "stop_sequence": None}, "stop", None, "Let me look.", []),
        ({"stop_reason": "stop_sequence", "content": []}, "stop", None, "", []),
        (
            {"stop_reason": "tool_use", "content": [CALL, LATER_CALL]},
            "tool_calls", None, None, ["toolu_demo", "toolu_later"],
        ),
        # A call cut short can look whole, so the last one is no call.
        (
            {"stop_reason": "max_tokens", "content": [CALL, LATER_CALL]},
            "length", "max_tokens", None, ["toolu_demo"],
        ),
        (
            {"stop_reason": "max_tokens", "content": [CALL, TEXT]},
            "length", "max_tokens", "Let me look.", ["toolu_demo"],
        ),
        (
            {"stop_reason": "model_context_window_exceeded", "content": [TEXT, CALL]},
            "length", "model_context_window_exceeded", "Let me look.", [],
        ),
        (
            {"stop_reason": "schema_enforcement_failed"},
            "length", "schema_enforcement_failed", "Let me look.", [],
        ),
        # None of the calls is to be run, and any of them may be the wrong one.
        (
            {"stop_reason": "schema_enforcement_failed", "content": [CALL, TEXT, LATER_CALL]},
            "length", "schema_enforcement_failed", "Let me look.", [],
        ),
        (
            {"stop_reason": "schema_enforcement_failed", "content": [CALL]},
            "length", "schema_enforcement_failed", "", [],
        ),
        ({"stop_reason": "brand_new", "content": [CALL, CALL]}, "length", "brand_new", "", []),
        ({"stop_reason": None, "content": [CALL]}, "length", "unknown_stop_reason", "", []),
        ({"stop_reason": "brand_new"}, "length", "brand_new", "Let me look.", []),
        ({"stop_reason": "Brand new"}, "length", "unknown_stop_reason", "Let me look.", []),
        ({"stop_reason": "a" * 65}, "length", "unknown_stop_reason", "Let me look.", []),
        ({"stop_reason": None}, "length", "unknown_stop_reason", "Let me look.", []),
        ({"stop_reason": ["end_turn"]}, "length", "unknown_stop_reason", "Let me look.", []),
    ],
)
def test_each_stop_reason(
    changes: dict[str, Any],
    finish_reason: str,
    error_category: str | None,
    content: str | None,
    calls: list[str],
) -> None:
    completion = _answered(**changes)

    assert _choice(completion)["finish_reason"] == finish_reason
    assert completion.error_category == error_category
    message = _message(completion)
    assert (message["content"], message["refusal"]) == (content, None)
    assert [call["id"] for call in message.get("tool_calls", [])] == calls


@pytest.mark.parametrize(
    ("details", "refusal", "error_category"),
    [
        ({"category": "cyber", "explanation": "Not this."}, "Not this.", "refusal:cyber"),
        ({"category": None, "explanation": None}, "The model declined to answer.", "refusal"),
        ({"category": "Not a name", "explanation": ""}, "The model declined to answer.", "refusal"),
        ({"category": ["cyber"], "explanation": 1}, "The model declined to answer.", "refusal"),
        (None, "The model declined to answer.", "refusal"),
    ],
)
def test_a_refusal_holds_nothing_of_the_answer_it_ended(
    details: dict[str, Any] | None, refusal: str, error_category: str
) -> None:
    completion = _answered(
        content=[THINKING, TEXT, CALL], stop_reason="refusal", stop_details=details
    )

    assert _choice(completion)["finish_reason"] == "content_filter"
    assert _message(completion) == {"role": "assistant", "content": None, "refusal": refusal}
    assert completion.error_category == error_category


def test_what_is_taken_off_an_answer_is_not_in_its_data() -> None:
    cut = _message(_answered(stop_reason="max_tokens", content=[THINKING, TEXT, CALL, LATER_CALL]))
    assert _in_data(cut) == [THINKING, None, "toolu_demo"]

    # Whether there was a call to take off or not, the thinking before it stays.
    for blocks in ([THINKING, TEXT, CALL], [THINKING, TEXT]):
        failed = _message(_answered(stop_reason="schema_enforcement_failed", content=blocks))
        assert _in_data(failed) == [THINKING, None]

    stopped = {"stop_reason": "stop_sequence", "stop_sequence": "look."}
    trimmed = _message(_answered(content=[TEXT, THINKING, TEXT], **stopped))
    assert (trimmed["content"], _in_data(trimmed)) == (
        "Let me look.Let me ", [len("Let me look."), THINKING, None],
    )


@pytest.mark.parametrize(
    ("stop_reason", "blocks_back"),
    [
        ("max_tokens", ["thinking", "text", "tool_use", "thinking", "text"]),
        # The second thinking was written after a call that is gone.
        ("schema_enforcement_failed", ["thinking", "text", "text"]),
        ("brand_new", ["thinking", "text", "text"]),
    ],
)
def test_what_is_left_of_an_answer_can_be_sent_back(
    stop_reason: str, blocks_back: list[str]
) -> None:
    more = {"type": "text", "text": "And more."}
    blocks = [THINKING, TEXT, CALL, THINKING, more, LATER_CALL]
    claude = FakeClaude(body=answer(*blocks, stop_reason=stop_reason))
    messages: list[dict[str, Any]] = [{"role": "user", "content": "hello"}]

    def ask() -> tuple[int, bytes]:
        request = messages_request({"model": "m", "messages": messages}, max_output_tokens=None)
        status, _headers, raw = claude.respond(MESSAGES_PATH, {}, write_json(request))
        return status, raw

    _status, raw = ask()
    message = json.loads(write_json(_message(_completion(raw))))
    messages.append(message)
    for call in message.get("tool_calls", []):
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": "found"})
    messages.append({"role": "user", "content": "go on"})

    status, raw = ask()

    assert status == 200, raw
    [sent_back] = assistant_contents(claude.requests[-1].body)
    assert [block["type"] for block in sent_back] == blocks_back


def test_an_ending_nobody_knows_is_logged_without_what_the_provider_wrote(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        _answered(stop_reason="end_turn")
        _answered(stop_reason="max_tokens")
        assert caplog.records == []
        _answered(stop_reason="brand_new")
        _answered(stop_reason="Brand new 7731")

    # The logger whose lines are masked.
    assert [(record.name, record.levelname) for record in caplog.records] == [
        ("llm_auth_gateway.audit", "WARNING")
    ] * 2
    assert [record.__dict__["lag_stop_reason"] for record in caplog.records] == [
        "brand_new", "unknown_stop_reason",
    ]
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert "7731" not in logged and "Let me look." not in logged


# --- what it cost -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("usage", "counted"),
    [
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 100,
                "output_tokens": 20,
                "output_tokens_details": {"thinking_tokens": 8},
            },
            (130, 20, 150, 100, 20, 8),
        ),
        ({"input_tokens": 10, "output_tokens": 20}, (10, 20, 30, 0, 0, 0)),
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": None,
                "cache_read_input_tokens": None,
                "output_tokens": 20,
                "output_tokens_details": None,
            },
            (10, 20, 30, 0, 0, 0),
        ),
        (
            {"input_tokens": 1, "output_tokens": 2, "output_tokens_details": {}},
            (1, 2, 3, 0, 0, 0),
        ),
        ({}, (0, 0, 0, 0, 0, 0)),
        (None, (0, 0, 0, 0, 0, 0)),
    ],
    ids=["all of it", "the least", "null", "no thinking", "empty", "none"],
)
def test_usage_counts_cached_and_written_tokens_as_input(
    usage: dict[str, Any] | None, counted: tuple[int, ...]
) -> None:
    prompt, completion, total, cached, written, reasoning = counted
    assert _answered(usage=usage).body["usage"] == {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "prompt_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written},
        "completion_tokens_details": {"reasoning_tokens": reasoning},
    }
