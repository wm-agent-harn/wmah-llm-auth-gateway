"""A chat completions request becomes a Messages request, or is refused by its place (#128)."""

from __future__ import annotations

import copy
import json
import random
from typing import Any

import pytest

from llm_auth_gateway.claude_request import messages_request
from llm_auth_gateway.provider import RequestRefused
from llm_auth_gateway.wire_json import write_json
from tests.claude_fake import refusal

MODEL = "demo-claude-upstream"
CACHED = {"type": "ephemeral"}
USER = {"role": "user", "content": "hello"}
# Every field and shape that is translated: the starting point of the broken ones below.
WHOLE = {
    "model": MODEL,
    "max_completion_tokens": 100,
    "messages": [
        {"role": "system", "content": "be brief"},
        {"role": "developer", "content": [{"type": "text", "text": "answer in Korean"}]},
        {
            "role": "user",
            "content": [{"type": "text", "text": "hello"}, {"type": "text", "text": "!"}],
        },
        {"role": "system", "content": "be kind"},
        {"role": "user", "content": "are you there?"},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "Yes. "}, {"type": "refusal", "refusal": "No."}],
            "tool_calls": [
                {
                    "id": "toolu_a",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": '{"q": [1.50, null]}'},
                }
            ],
            "reasoning_details": [
                {"type": "reasoning.encrypted", "data": "lag1.WyJ0b29sdV9hIixudWxsXQ=="}
            ],
        },
        {"role": "tool", "tool_call_id": "toolu_a", "name": "lookup", "content": "found"},
    ],
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "lookup",
                "description": "looks it up",
                "parameters": {"type": "object", "properties": {"q": {"type": "array"}}},
                "strict": True,
            },
        }
    ],
    "tool_choice": {"type": "function", "function": {"name": "lookup"}},
    "parallel_tool_calls": False,
    "stop": ["END", "STOP"],
    "reasoning_effort": "xhigh",
    "response_format": {
        "type": "json_schema",
        "json_schema": {
            "name": "found",
            "description": "what was found",
            "schema": {"type": "object", "properties": {"a": {"const": None}}},
            "strict": True,
        },
    },
    "n": 1,
    "user": "somebody",
}


def _translated(body: dict[str, Any], max_output_tokens: int | None = None) -> dict[str, Any]:
    return messages_request(body, max_output_tokens=max_output_tokens)


def _refused(body: dict[str, Any]) -> RequestRefused:
    with pytest.raises(RequestRefused) as caught:
        _translated(body)
    return caught.value


def _text(text: str) -> dict[str, str]:
    return {"type": "text", "text": text}


def test_every_translated_field_at_once() -> None:
    request = _translated(WHOLE)

    call = {
        "type": "tool_use",
        "id": "toolu_a",
        "name": "lookup",
        "input": {"q": [1.5, None]},
    }
    assert request == {
        "model": MODEL,
        "max_tokens": 100,
        "cache_control": CACHED,
        "system": [_text("be brief"), _text("answer in Korean") | {"cache_control": CACHED}],
        "messages": [
            {"role": "user", "content": [_text("hello"), _text("!"), _text("are you there?")]},
            {"role": "system", "content": [_text("be kind")]},
            {"role": "assistant", "content": [call, _text("Yes. No.")]},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_a",
                        "content": [_text("found")],
                    }
                ],
            },
        ],
        "tools": [
            {
                "name": "lookup",
                "description": "looks it up",
                "input_schema": {"type": "object", "properties": {"q": {"type": "array"}}},
                "strict": True,
            }
        ],
        "tool_choice": {"type": "tool", "name": "lookup", "disable_parallel_tool_use": True},
        "stop_sequences": ["END", "STOP"],
        "output_config": {
            "effort": "xhigh",
            "format": {
                "type": "json_schema",
                "schema": {
                    "type": "object",
                    "properties": {"a": {"const": None}},
                    "description": "what was found",
                },
            },
        },
    }
    assert refusal(request) is None


def test_empty_text_is_left_out_before_it_is_decided_which_system_text_comes_first() -> None:
    request = _translated(
        {
            "messages": [
                {"role": "user", "content": ""},
                {"role": "system", "content": "be brief"},
                {"role": "system", "content": [_text("")]},
                {"role": "user", "content": [_text(""), _text(" ")]},
            ]
        }
    )

    assert request["system"] == [_text("be brief") | {"cache_control": CACHED}]
    # What is only blank is the provider's to judge.
    assert request["messages"] == [{"role": "user", "content": [_text(" ")]}]


# --- a conversation ---------------------------------------------------------------------------


def _call(call_id: str = "toolu_a", arguments: str = "{}", **function: Any) -> dict[str, Any]:
    named = {"name": "lookup", "arguments": arguments} | function
    return {"id": call_id, "type": "function", "function": named}


def _result(call_id: str = "toolu_a", content: Any = "found") -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _bound(request: dict[str, Any]) -> str:
    """What the signatures of a conversation's thinking are bound to, which cache marks are not."""

    def unmarked(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: unmarked(item) for k, item in value.items() if k != "cache_control"}
        return [unmarked(item) for item in value] if isinstance(value, list) else value

    bound = {name: unmarked(request[name]) for name in ("system", "tools", "messages")}
    return json.dumps(bound, ensure_ascii=False, sort_keys=True, indent=1)


KNOWN_CONVERSATION = {
    "model": MODEL,
    "messages": [
        {"role": "system", "content": "You are brief."},
        {"role": "developer", "content": [_text("Answer in Korean."), _text("")]},
        {"role": "user", "content": "둘 다 찾아 줘"},
        {
            "role": "assistant",
            "content": "둘 다 볼게요.\n\n",
            "refusal": None,
            "tool_calls": [
                _call(
                    "toolu_a", '{"q": 1.50, "deep": {"b": [null, true], "a": "\\ud55c"}, "q2": 1e2}'
                ),
                _call("toolu_b", ""),
            ],
            "reasoning_details": [
                {
                    "type": "reasoning.encrypted",
                    "data": (
                        "lag1."
                        "W3sidHlwZSI6InRoaW5raW5nIiwidGhpbmtpbmciOiIiLCJzaWduYXR1cmUiOiJjMmxuYm1GMGRYSmxM"
                        "VEU9In0sOCx7InR5cGUiOiJ0aGlua2luZyIsInRoaW5raW5nIjoiIiwic2lnbmF0dXJlIjoiYzJsbmJt"
                        "RjBkWEpsTFRJPSJ9LCJ0b29sdV9hIix7InR5cGUiOiJyZWRhY3RlZF90aGlua2luZyIsImRhdGEiOiJi"
                        "M0JoY1hWbCJ9LG51bGwsInRvb2x1X2IiXQ=="
                    ),
                }
            ],
        },
        {"role": "system", "content": "The user is in a hurry."},
        _result("toolu_b", [_text("하나"), _text(""), _text("둘 ")]),
        _result("toolu_a", ""),
        {"role": "user", "content": [_text(" 그리고 "), _text("\n")]},
        {"role": "assistant", "content": " 끝났어요.\n", "tool_calls": None},
        {"role": "user", "content": "고마워"},
    ],
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "lookup",
                "description": "looks it up",
                "parameters": {"type": "object", "properties": {"q": {"type": "number"}}},
                "strict": False,
            },
        },
        {"type": "function", "function": {"name": "stop"}},
    ],
}
KNOWN_TRANSLATION = {
    "system": [
        {"type": "text", "text": "You are brief."},
        {"type": "text", "text": "Answer in Korean."},
    ],
    "tools": [
        {
            "name": "lookup",
            "description": "looks it up",
            "input_schema": {"type": "object", "properties": {"q": {"type": "number"}}},
        },
        {"name": "stop", "input_schema": {"type": "object", "properties": {}}},
    ],
    "messages": [
        {"role": "user", "content": [{"type": "text", "text": "둘 다 찾아 줘"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJlLTE="},
                {"type": "text", "text": "둘 다 볼게요."},
                {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJlLTI="},
                {
                    "type": "tool_use",
                    "id": "toolu_a",
                    "name": "lookup",
                    "input": {"q": 1.5, "deep": {"b": [None, True], "a": "한"}, "q2": 100.0},
                },
                {"type": "redacted_thinking", "data": "b3BhcXVl"},
                {"type": "tool_use", "id": "toolu_b", "name": "lookup", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_b",
                    "content": [{"type": "text", "text": "하나"}, {"type": "text", "text": "둘 "}],
                },
                {"type": "tool_result", "tool_use_id": "toolu_a"},
                {"type": "text", "text": " 그리고 "},
                {"type": "text", "text": "\n"},
            ],
        },
        {"role": "system", "content": [{"type": "text", "text": "The user is in a hurry."}]},
        {"role": "assistant", "content": [{"type": "text", "text": " 끝났어요.\n"}]},
        {"role": "user", "content": [{"type": "text", "text": "고마워"}]},
    ],
}


def test_a_known_conversation_is_translated_exactly_as_before() -> None:
    # If this result changes, the thinking of every conversation in progress is void: Claude
    # refuses it, or goes on without it, from the moment of the deployment. Do not make the test
    # pass by changing what it expects.
    request = _translated(KNOWN_CONVERSATION)

    assert _bound(request) == _bound(KNOWN_TRANSLATION)
    assert refusal(_translated(WHOLE)) is None


def test_a_longer_conversation_begins_as_the_shorter_one_did() -> None:
    # What an answer's thinking was written after is sent again before it, however long the
    # conversation gets.
    chance = random.Random(128)
    texts = ["", " ", "a", "b "]
    for _ in range(500):
        messages = [
            {"role": chance.choice(["system", "user", "user", "assistant"]), "content": text}
            for text in chance.choices(texts, k=chance.randrange(1, 12))
        ]
        whole = _translated({"messages": messages})
        for at, message in enumerate(messages):
            if message["role"] == "assistant" and message["content"].strip():
                before = _translated({"messages": messages[:at]})
                assert before.get("system") == whole.get("system")
                assert before["messages"] == whole["messages"][: len(before["messages"])]


S, D, U, A = (
    {"role": role, "content": role[0]} for role in ("system", "developer", "user", "assistant")
)
CALLS = {"role": "assistant", "content": None, "tool_calls": [_call("toolu_a"), _call("toolu_b")]}


@pytest.mark.parametrize(
    ("messages", "first", "then"),
    [
        ([S, D, U], "sd", ["user: u"]),
        ([U, S], "", ["user: u", "system: s"]),
        ([U, S, A, U], "", ["user: u", "system: s", "assistant: a", "user: u"]),
        ([U, A, S, U], "", ["user: u", "assistant: a", "user: u", "system: s"]),
        ([U, A, D, U], "", ["user: u", "assistant: a", "user: u", "system: d"]),
        ([U, S, U, D, A], "", ["user: uu", "system: sd", "assistant: a"]),
        (
            [U, CALLS, S, _result("toolu_a"), D, _result("toolu_b")],
            "",
            ["user: u", "assistant: (toolu_a)(toolu_b)", "user: [toolu_a][toolu_b]", "system: sd"],
        ),
        (
            [U, CALLS, U, _result("toolu_b"), _result("toolu_a")],
            "",
            ["user: u", "assistant: (toolu_a)(toolu_b)", "user: [toolu_b][toolu_a]u"],
        ),
        # An answer that says nothing is not there, so the user's turn goes on.
        ([U, S, A | {"content": " "}, U], "", ["user: uu", "system: s"]),
        ([A | {"content": ""}, S, U], "s", ["user: u"]),
        # Nowhere else to go; whether it may stand there is the provider's to say.
        ([U, A, S], "", ["user: u", "assistant: a", "system: s"]),
        ([U, A, S, A], "", ["user: u", "assistant: a", "system: s", "assistant: a"]),
        ([S, A, S, U], "s", ["assistant: a", "user: u", "system: s"]),
    ],
)
def test_where_a_system_message_goes(
    messages: list[dict[str, Any]], first: str, then: list[str]
) -> None:
    def shown(block: dict[str, Any]) -> str:
        if block["type"] == "text":
            return block["text"]
        return f"({block['id']})" if block["type"] == "tool_use" else f"[{block['tool_use_id']}]"

    request = _translated({"messages": messages})

    assert "".join(map(shown, request.get("system", []))) == first
    assert [
        f"{message['role']}: {''.join(map(shown, message['content']))}"
        for message in request["messages"]
    ] == then


def test_what_is_empty_is_left_out_but_a_tool_result_is_not() -> None:
    request = _translated(
        {
            "model": MODEL,
            "messages": [
                U,
                CALLS,
                _result("toolu_a", ""),
                _result("toolu_b", [_text("")]),
                {"role": "user", "content": ""},
                {"role": "system", "content": ""},
                A | {"content": "\n"},
                {"role": "user", "content": []},
            ]
        }
    )

    assert [message["role"] for message in request["messages"]] == ["user", "assistant", "user"]
    assert request["messages"][-1]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_a"},
        {"type": "tool_result", "tool_use_id": "toolu_b"},
    ]
    assert refusal(request) is None


@pytest.mark.parametrize(
    ("message", "blocks"),
    [
        # What openai-python's model_dump() adds, and an answer that another model wrote.
        (
            {"content": "hi", "audio": None, "function_call": None, "tool_calls": None},
            [_text("hi")],
        ),
        (
            {"content": "hi", "annotations": [{"type": "url_citation"}], "reasoning_content": "x"},
            [_text("hi")],
        ),
        ({"content": [_text("a "), _text("b") | {"annotations": []}]}, [_text("a b")]),
        ({"content": None, "refusal": "No."}, [_text("No.")]),
        ({"content": [{"type": "refusal", "refusal": "No."}]}, [_text("No.")]),
        (
            {
                "tool_calls": [
                    _call("call_1", '{"a": 1, "a": 2}', extra=1) | {"index": 0, "extra": {}}
                ]
            },
            [{"type": "tool_use", "id": "call_1", "name": "lookup", "input": {"a": 2}}],
        ),
        (
            {"content": "hi", "reasoning_details": [{"type": "reasoning.text", "text": "x"}]},
            [_text("hi")],
        ),
    ],
    ids=[
        "nulls", "unknown fields", "parts", "refusal", "refusal as a part", "call",
        "another provider's reasoning",
    ],
)  # fmt: skip
def test_history_another_model_wrote(
    message: dict[str, Any], blocks: list[dict[str, Any]]
) -> None:
    request = _translated({"messages": [USER, {"role": "assistant"} | message]})

    assert request["messages"][1:] == [{"role": "assistant", "content": blocks}]


@pytest.mark.parametrize(
    ("message", "place"),
    [
        ({"content": 7}, "content"),
        ({"content": [{"type": "output_audio"}]}, "content[0].type"),
        ({"content": [{"type": "refusal"}]}, "content[0].refusal"),
        ({"refusal": 7}, "refusal"),
        ({"function_call": {"name": "lookup", "arguments": "{}"}}, "function_call"),
        ({"tool_calls": {}}, "tool_calls"),
        ({"tool_calls": [None]}, "tool_calls[0]"),
        ({"tool_calls": [_call(), {"id": "x", "type": "custom"}]}, "tool_calls[1].type"),
        ({"tool_calls": [_call() | {"id": None}]}, "tool_calls[0].id"),
        ({"tool_calls": [_call() | {"function": None}]}, "tool_calls[0].function"),
        ({"tool_calls": [_call(name=7)]}, "tool_calls[0].function.name"),
        *(
            ({"tool_calls": [_call(arguments=arguments)]}, "tool_calls[0].function.arguments")
            for arguments in ("{", "[]", "7", " ", '{"a": 1e999}', '{"a": NaN}', "[" * 100_000, {})
        ),
    ],
)
def test_history_that_would_lose_something_is_refused_by_its_place(
    message: dict[str, Any], place: str
) -> None:
    refused = _refused({"messages": [USER, {"role": "assistant"} | message]})

    assert (refused.error_type, refused.param) == ("unsupported_parameter", f"messages[1].{place}")


@pytest.mark.parametrize(
    ("message", "place"),
    [
        ({"tool_call_id": None}, "tool_call_id"),
        ({"tool_call_id": 7}, "tool_call_id"),
        ({"content": None}, "content"),
        ({"content": [{"type": "image_url"}]}, "content[0].type"),
        ({"is_error": True}, "is_error"),
    ],
)
def test_a_tool_message_of_another_shape_is_refused_by_its_place(
    message: dict[str, Any], place: str
) -> None:
    refused = _refused({"messages": [USER, CALLS, _result() | message]})

    assert refused.param == f"messages[2].{place}"


def test_reasoning_details_that_do_not_fit_are_refused_by_the_message_they_are_in() -> None:
    entries = KNOWN_CONVERSATION["messages"][3]["reasoning_details"]
    for data in ("lag2.W10=", "lag1.***", entries[0]["data"]):
        message = A | {"reasoning_details": [{"data": data}]}
        refused = _refused({"messages": [USER, A, message]})

        assert refused.error_type == "reasoning_details_rejected"
        assert (refused.param, refused.advice) == ("messages[2]", None)


# --- tools ------------------------------------------------------------------------------------


def _tool(**function: Any) -> dict[str, Any]:
    return {"type": "function", "function": {"name": "lookup"} | function}


@pytest.mark.parametrize(
    ("asked", "choice"),
    [
        ({}, None),
        ({"tool_choice": "auto"}, {"type": "auto"}),
        ({"tool_choice": "none"}, {"type": "none"}),
        ({"tool_choice": "required"}, {"type": "any"}),
        ({"tool_choice": _tool()}, {"type": "tool", "name": "lookup"}),
        ({"parallel_tool_calls": True}, None),
        (
            {"parallel_tool_calls": False},
            {"type": "auto", "disable_parallel_tool_use": True},
        ),
        (
            {"parallel_tool_calls": False, "tool_choice": "required"},
            {"type": "any", "disable_parallel_tool_use": True},
        ),
        ({"parallel_tool_calls": False, "tool_choice": "none"}, {"type": "none"}),
        ({"parallel_tool_calls": False, "tools": None}, None),
    ],
)
def test_tools_and_the_choice_among_them(
    asked: dict[str, Any], choice: dict[str, Any] | None
) -> None:
    body = {"messages": [USER], "tools": [_tool()]} | asked

    assert _translated(body).get("tool_choice") == choice
    # Whichever field comes first.
    assert _translated(dict(reversed(body.items()))) == _translated(body)


@pytest.mark.parametrize(
    ("function", "tool"),
    [
        ({}, {"input_schema": {"type": "object", "properties": {}}}),
        (
            {"description": "d", "parameters": {"type": "object", "x": None}, "strict": True},
            {"description": "d", "input_schema": {"type": "object", "x": None}, "strict": True},
        ),
        ({"strict": False}, {"input_schema": {"type": "object", "properties": {}}}),
        ({"strict": None}, {"input_schema": {"type": "object", "properties": {}}}),
    ],
)
def test_a_tool_is_described_as_the_messages_api_wants_it(
    function: dict[str, Any], tool: dict[str, Any]
) -> None:
    request = _translated({"messages": [USER], "tools": [_tool(**function)]})

    assert request["tools"] == [{"name": "lookup"} | tool]


@pytest.mark.parametrize(
    ("changes", "param"),
    [
        ({"tools": {}}, "tools"),
        ({"tools": [None]}, "tools[0]"),
        ({"tools": [_tool(), {"type": "custom", "custom": {}}]}, "tools[1].type"),
        ({"tools": [_tool() | {"cache_control": {}}]}, "tools[0].cache_control"),
        ({"tools": [{"type": "function"}]}, "tools[0].function"),
        ({"tools": [_tool(name=None)]}, "tools[0].function.name"),
        ({"tools": [_tool(description=7)]}, "tools[0].function.description"),
        ({"tools": [_tool(parameters=[])]}, "tools[0].function.parameters"),
        ({"tools": [_tool(strict="yes")]}, "tools[0].function.strict"),
        ({"tools": [_tool(examples=[])]}, "tools[0].function.examples"),
        ({"tool_choice": "any"}, "tool_choice"),
        ({"tool_choice": 7}, "tool_choice"),
        ({"tool_choice": {"type": "allowed_tools", "allowed_tools": {}}}, "tool_choice.type"),
        ({"tool_choice": {"type": "function"}}, "tool_choice.function"),
        ({"tool_choice": _tool(name=7)}, "tool_choice.function.name"),
        ({"tool_choice": _tool(x=1)}, "tool_choice.function.x"),
        ({"parallel_tool_calls": 0}, "parallel_tool_calls"),
    ],
)
def test_tools_of_another_shape_are_refused_by_their_place(
    changes: dict[str, Any], param: str
) -> None:
    refused = _refused({"messages": [USER]} | changes)

    assert (refused.error_type, refused.param) == ("unsupported_parameter", param)


# --- the output limit -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stated_in_the_table", "sent"), [(8_000, 8_000), (128_000, 21_333), (None, 21_333)]
)
def test_the_output_limit_when_the_caller_states_none(
    stated_in_the_table: int | None, sent: int
) -> None:
    for body in ({"messages": [USER]}, {"messages": [USER], "max_tokens": None}):
        assert _translated(body, stated_in_the_table)["max_tokens"] == sent


@pytest.mark.parametrize("name", ["max_tokens", "max_completion_tokens"])
def test_the_output_limit_the_caller_states_is_sent_whatever_the_table_says(name: str) -> None:
    assert _translated({"messages": [USER], name: 64_000}, 8_000)["max_tokens"] == 64_000


def test_both_output_limits_are_one_unless_they_differ() -> None:
    both = {"messages": [USER], "max_tokens": 50, "max_completion_tokens": 50}

    assert _translated(both)["max_tokens"] == 50
    refused = _refused(both | {"max_completion_tokens": 51})
    assert refused.param == "max_tokens"
    assert '"max_completion_tokens"' in refused.advice


# --- the other parameters ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("n", 1),
        ("stream", False),
        ("temperature", 1),
        ("temperature", 1.0),
        ("n", 1.0),
        ("top_p", 1),
        ("presence_penalty", 0),
        ("frequency_penalty", 0.0),
        ("logit_bias", {}),
        ("logprobs", False),
        ("store", False),
        ("service_tier", "auto"),
        ("service_tier", "default"),
        ("modalities", ["text"]),
        ("verbosity", "medium"),
        ("response_format", {"type": "text"}),
        ("user", "somebody"),
        ("safety_identifier", "somebody"),
        ("prompt_cache_key", "key"),
        ("metadata", {"job": "nightly"}),
    ],
)
def test_what_does_not_change_the_answer_is_accepted(name: str, value: Any) -> None:
    assert _translated({"messages": [USER], name: value}) == _translated({"messages": [USER]})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("n", 2),
        ("stream", True),
        ("temperature", 0),
        # Equal in Python to a value that is accepted, but no such value in JSON.
        ("n", True),
        ("stream", 0),
        ("temperature", True),
        ("top_p", True),
        ("presence_penalty", False),
        ("frequency_penalty", False),
        ("logprobs", 0),
        ("store", 0.0),
        ("top_p", 0.9),
        ("presence_penalty", 0.5),
        ("frequency_penalty", -1),
        ("logit_bias", {"50256": -100}),
        ("logprobs", True),
        ("store", True),
        ("service_tier", "flex"),
        ("modalities", ["text", "audio"]),
        ("verbosity", "low"),
        ("reasoning_effort", "minimal"),
        ("reasoning_effort", 3),
        ("seed", 7),
        ("top_logprobs", 0),
        ("prediction", {"type": "content", "content": "x"}),
        ("functions", []),
        ("function_call", "auto"),
        ("audio", {}),
        ("web_search_options", {}),
        ("stream_options", {"include_usage": True}),
        ("thinking", {"type": "disabled"}),
        ("system", "be brief"),
        ("cache_control", CACHED),
        ("stop_sequences", ["END"]),
        ("top_k", 5),
    ],
)
def test_what_claude_does_not_take_is_named(name: str, value: Any) -> None:
    refused = _refused({"messages": [USER], name: value})

    assert (refused.error_type, refused.param) == ("unsupported_parameter", name)
    assert refused.advice


@pytest.mark.parametrize(
    ("stop", "sent"), [("END", ["END"]), (["END", "\n"], ["END", "\n"]), ([], [])]
)
def test_where_an_answer_stops(stop: Any, sent: list[str]) -> None:
    assert _translated({"messages": [USER], "stop": stop})["stop_sequences"] == sent


@pytest.mark.parametrize(("stop", "param"), [(7, "stop"), (["END", 7], "stop[1]")])
def test_a_stop_of_another_shape_is_refused_by_its_place(stop: Any, param: str) -> None:
    assert _refused({"messages": [USER], "stop": stop}).param == param


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max", "none", None])
def test_each_reasoning_effort(effort: str | None) -> None:
    request = _translated({"messages": [USER], "reasoning_effort": effort})

    if effort == "none":
        assert request["thinking"] == {"type": "disabled"}
        assert "output_config" not in request
    else:
        assert request.get("output_config") == (effort and {"effort": effort})
        assert "thinking" not in request


def test_a_refused_effort_says_which_there_are() -> None:
    advice = _refused({"messages": [USER], "reasoning_effort": "minimal"}).advice

    for effort in ("none", "low", "medium", "high", "xhigh", "max"):
        assert f'"{effort}"' in advice


def test_where_the_cache_is_asked_for() -> None:
    system = [{"role": "system", "content": [_text("a"), _text("b")]}]

    without = _translated({"messages": [USER, *system]})
    request = _translated({"messages": [*system, USER, *system]})

    assert without["cache_control"] == request["cache_control"] == CACHED
    assert "system" not in without
    assert request["system"] == [_text("a"), _text("b") | {"cache_control": CACHED}]
    assert "cache_control" not in json.dumps([without["messages"], request["messages"]])


# --- JSON answers -----------------------------------------------------------------------------


def _format(**json_schema: Any) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": "found"} | json_schema}


# With what the API does not take, which is the provider's to say.
SCHEMA = {
    "$defs": {"n": {"type": ["integer", "null"], "minimum": 1.50, "default": None}},
    "type": "object",
    "properties": {"n": {"$ref": "#/$defs/n"}},
    "x-order": ["n"],
}


@pytest.mark.parametrize(
    ("json_schema", "schema"),
    [
        ({"schema": SCHEMA}, SCHEMA),
        ({"schema": SCHEMA, "strict": False, "description": None}, SCHEMA),
        ({"schema": SCHEMA, "strict": True, "description": ""}, SCHEMA),
        ({"schema": SCHEMA, "description": "all of it"}, SCHEMA | {"description": "all of it"}),
        (
            {"schema": SCHEMA | {"description": "one n"}, "description": "all of it"},
            SCHEMA | {"description": "all of it\none n"},
        ),
        ({"schema": {}}, {}),
    ],
)
def test_a_json_schema_goes_out_with_every_keyword(
    json_schema: dict[str, Any], schema: dict[str, Any]
) -> None:
    before = copy.deepcopy(json_schema)

    request = _translated({"messages": [USER], "response_format": _format(**json_schema)})

    assert request["output_config"] == {"format": {"type": "json_schema", "schema": schema}}
    assert json_schema == before


def test_json_object_asks_for_a_schema() -> None:
    refused = _refused({"messages": [USER], "response_format": {"type": "json_object"}})

    assert (refused.error_type, refused.param) == ("unsupported_parameter", "response_format")
    assert '"json_schema"' in refused.advice


@pytest.mark.parametrize(
    ("response_format", "place"),
    [
        ("json_schema", ""),
        ({}, ""),
        ({"type": "grammar"}, ""),
        ({"type": "text", "x": 1}, ".x"),
        ({"type": "json_schema"}, ".json_schema"),
        (_format(), ".json_schema.schema"),
        (_format(schema=[]), ".json_schema.schema"),
        (_format(schema={}, description=7), ".json_schema.description"),
        (_format(schema={"description": 7}, description="a"), ".json_schema.schema.description"),
        (_format(schema={}, x=1), ".json_schema.x"),
        (_format(schema={}) | {"x": 1}, ".x"),
    ],
)
def test_a_format_of_another_shape_is_refused_by_its_place(
    response_format: Any, place: str
) -> None:
    refused = _refused({"messages": [USER], "response_format": response_format})

    assert refused.param == f"response_format{place}"


# --- what is refused --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "param"),
    [
        ({"seed": 7}, "seed"),
        ({"a b": 7}, "unknown field"),
        ({"max_tokens": "7"}, "max_tokens"),
        ({"max_tokens": True}, "max_tokens"),
        ({"messages": None}, "messages"),
        ({"messages": "hello"}, "messages"),
        ({"messages": [None]}, "messages[0]"),
        ({"messages": [USER, {"content": "hello"}]}, "messages[1].role"),
        ({"messages": [USER, {"role": ["user"], "content": "hello"}]}, "messages[1].role"),
        ({"messages": [USER, {"role": "function", "content": "hi"}]}, "messages[1].role"),
        ({"messages": [USER | {"name": "alice"}]}, "messages[0].name"),
        ({"messages": [USER | {"role": "system", "name": "alice"}, USER]}, "messages[0].name"),
        ({"messages": [USER | {"a b": 1}]}, "messages[0].unknown field"),
        ({"messages": [{"role": "user"}]}, "messages[0].content"),
        ({"messages": [USER | {"content": 7}]}, "messages[0].content"),
        ({"messages": [USER | {"content": ["hello"]}]}, "messages[0].content[0]"),
        (
            {"messages": [USER | {"content": [_text("a"), {"type": "image_url"}]}]},
            "messages[0].content[1].type",
        ),
        ({"messages": [USER | {"content": [{"type": "text"}]}]}, "messages[0].content[0].text"),
        (
            {"messages": [USER | {"content": [_text("a") | {"cache_control": {}}]}]},
            "messages[0].content[0].cache_control",
        ),
    ],
)
def test_what_is_not_translated_is_refused_by_its_place(
    changes: dict[str, Any], param: str
) -> None:
    refused = _refused({"messages": [USER]} | changes)

    assert (refused.error_type, refused.param) == ("unsupported_parameter", param)
    assert refused.advice


def test_a_null_is_as_good_as_not_sent() -> None:
    body = {"messages": [USER | {"name": None}], "seed": None, "tools": None}

    assert _translated(body) == _translated({"messages": [USER]})


# What a mutation puts in the place of something else. The marked ones must not be repeated.
MARK = "VALUE-7731"
OTHER_VALUES = [
    None, True, 0, -1, 7731, 1.5, 10**400, "", " ", MARK, "\ud800", "user", "system", "text",
    [], {}, [None], [[]], {"role": MARK}, {"type": "text"}, {"type": "text", "text": 1},
    {MARK: MARK}, {"role": "user", "content": []}, [{"role": "user", "content": MARK}],
]  # fmt: skip


def _places(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """The way to `value` itself and to everything in it."""
    if not isinstance(value, dict | list):
        return [path]
    inner = value.items() if isinstance(value, dict) else enumerate(value)
    return [path, *(found for key, item in inner for found in _places(item, (*path, key)))]


def test_any_json_object_is_translated_or_refused_by_place() -> None:
    chance = random.Random(128)
    places = [path for path in _places(WHOLE) if path]
    translated = refused = 0
    for _ in range(2_000):
        body = copy.deepcopy(WHOLE)
        *parents, last = chance.choice(places)
        target: Any = body
        for key in parents:
            target = target[key]
        target[last] = copy.deepcopy(chance.choice(OTHER_VALUES))
        # As it would arrive.
        body = json.loads(json.dumps(body))
        try:
            request = _translated(body)
        except RequestRefused as exc:
            refused += 1
            assert exc.error_type in ("unsupported_parameter", "reasoning_details_rejected")
            assert exc.param.startswith([*parents, last][0])
            assert "7731" not in f"{exc} {exc.param} {exc.advice}"
        else:
            translated += 1
            assert json.loads(write_json(request)) == request

    assert translated > 200 and refused > 200
