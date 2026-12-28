"""What the gateway sends to Claude and answers for it, held against the types of the two SDKs
(#128): a reading of both APIs that is not the gateway's own.

Neither package is a dependency, and nothing is called:
uv run --with anthropic==2.25.0 --with openai==3.76.1 pytest tests/e2e/test_claude_shapes.py
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any, get_args, get_type_hints

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from llm_auth_gateway.claude_answer import chat_completion
from llm_auth_gateway.claude_request import messages_request
from llm_auth_gateway.reasoning_details import _NOT_FROM_DATA
from tests.claude_fake import answer
from tests.conftest import (
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)
from tests.unit.test_claude_request import KNOWN_CONVERSATION, WHOLE

NOT_INSTALLED = "needs the packages anthropic and openai: see the command at the top of this file"
anthropic_types = pytest.importorskip("anthropic.types.message_create_params", reason=NOT_INSTALLED)
anthropic_blocks = pytest.importorskip("anthropic.types.content_block_param", reason=NOT_INSTALLED)
openai_chat = pytest.importorskip("openai.types.chat", reason=NOT_INSTALLED)

REQUEST = TypeAdapter(anthropic_types.MessageCreateParamsNonStreaming)
TEXT = {
    "model": "demo-claude-upstream",
    "max_tokens": 100,
    "messages": [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hello"},
        {"role": "system", "content": "be kind"},
    ],
}
REQUESTS = {
    "text": TEXT,
    "every field": WHOLE,
    "conversation": KNOWN_CONVERSATION,
    "no thinking": TEXT | {"reasoning_effort": "none"},
}
CALLS = [
    {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"},
    {"type": "text", "text": "Let me look."},
    {"type": "tool_use", "id": "toolu_a", "name": "lookup", "input": {"q": 1.5}},
]
ANSWERS = {
    "text": answer(),
    "tool calls": answer(*CALLS, stop_reason="tool_use"),
    "cut short": answer(stop_reason="max_tokens"),
    "refused": answer(stop_reason="refusal"),
}


def _read(value: Any) -> Any:
    """`value` as plain JSON, with every lazy list read to its end: only then does pydantic check
    the items."""
    if isinstance(value, BaseModel):
        # The types of an answer's blocks stand among a request's, and keep what they do not know.
        known = value.model_fields_set & type(value).model_fields.keys()
        return {name: _read(getattr(value, name)) for name in known}
    if isinstance(value, Mapping):
        return {name: _read(item) for name, item in value.items()}
    if isinstance(value, Iterable) and not isinstance(value, str | bytes):
        return [_read(item) for item in value]
    return value


def _assert_is_a_request(request: dict[str, Any]) -> None:
    # A field the types do not know is dropped without a word, so what comes out is compared.
    assert _read(REQUEST.validate_python(request)) == request


@pytest.mark.parametrize("body", REQUESTS.values(), ids=REQUESTS)
def test_a_translated_request_is_one_of_the_messages_api(body: dict[str, Any]) -> None:
    _assert_is_a_request(messages_request(body, max_output_tokens=None))


@pytest.mark.parametrize(
    "wrong",
    [
        {"max_tokens": None},
        {"max_completion_tokens": 100},
        {"messages": [{"role": "developer", "content": "hello"}]},
        {"messages": [{"role": "user", "content": [{"type": "text", "txt": "hello"}]}]},
        {"messages": [{"role": "user", "content": [{"type": "text", "text": "a", "name": "x"}]}]},
        {"system": [{"type": "text", "text": "be brief", "name": "x"}]},
        {"tool_choice": {"type": "none", "disable_parallel_tool_use": True}},
        {"disable_parallel_tool_use": True},
        {"stop_sequence": ["END"]},
        {"response_format": {"type": "text"}},
        {"output_config": {"effort": "highest"}},
        {"messages": [{"role": "assistant", "content": [CALLS[0] | {"signature": None}]}]},
        {"messages": [{"role": "user", "content": [{"type": "tool_result", "tool_call_id": "a"}]}]},
    ],
    ids=[
        "null", "field of the other API", "role", "misspelled", "extra", "extra in system",
        "choice", "choice in the wrong place", "stop", "format", "effort", "signature",
        "tool result",
    ],
)  # fmt: skip
def test_a_wrong_request_is_noticed(wrong: dict[str, Any]) -> None:
    with pytest.raises((ValidationError, AssertionError)):
        _assert_is_a_request(messages_request(TEXT, max_output_tokens=None) | wrong)


@pytest.mark.parametrize("body", ANSWERS.values(), ids=ANSWERS)
def test_a_translated_answer_is_a_chat_completion(body: dict[str, Any]) -> None:
    settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    completion = chat_completion(json.dumps(body).encode(), settings=settings, created=1893456000)

    openai_chat.ChatCompletion.model_validate(completion.body, strict=True)


def test_only_thinking_may_come_out_of_reasoning_details() -> None:
    # Of the blocks known today, that is: one the SDK does not know may be a new kind of thinking.
    known = {
        kind
        for block in get_args(anthropic_blocks.ContentBlockParam)
        for kind in get_args(get_type_hints(block)["type"])
    }

    assert known - set(_NOT_FROM_DATA) == {"thinking", "redacted_thinking"}
    assert set(_NOT_FROM_DATA) <= known
