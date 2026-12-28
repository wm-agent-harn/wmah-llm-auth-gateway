"""A Claude model behind POST /v1/chat/completions (#128)."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from llm_auth_gateway.provider import RESPONSES_ROUTE
from tests.claude_fake import answer, error
from tests.conftest import SECOND_PROVIDER_NAME, SENTINEL_SECOND_PROVIDER_KEY, v1_error
from tests.integration.claude_harness import CLAUDE_MODEL, CLAUDE_PROVIDER_MODEL, ClaudeGateway

HELLO = {"messages": [{"role": "user", "content": "hello"}]}


# --- there and back ---------------------------------------------------------------------------


def test_a_text_answer_is_a_whole_chat_completion(claude_gateway: ClaudeGateway) -> None:
    claude_gateway.claude.body = answer(
        {"type": "text", "text": "안녕 \ud83d"},
        usage={
            "input_tokens": 10,
            "cache_creation_input_tokens": 20,
            "cache_read_input_tokens": 100,
            "output_tokens": 20,
            "output_tokens_details": {"thinking_tokens": 8},
        },
    )
    asked = {
        "messages": [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": [{"type": "text", "text": "안녕? \ud83d"}]},
        ],
        "max_tokens": 100,
    }

    before = int(time.time())
    response = claude_gateway.post(asked)
    after = int(time.time())

    assert response.status_code == 200, response.text
    completion = response.json()
    assert before <= completion.pop("created") <= after
    usage = {
        "prompt_tokens": 130,
        "completion_tokens": 20,
        "total_tokens": 150,
        "prompt_tokens_details": {"cached_tokens": 100, "cache_write_tokens": 20},
        "completion_tokens_details": {"reasoning_tokens": 8},
    }
    assert completion == {
        "id": "msg_demo",
        "object": "chat.completion",
        "model": CLAUDE_PROVIDER_MODEL,
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "logprobs": None,
                "message": {"role": "assistant", "content": "안녕 \ud83d", "refusal": None},
            }
        ],
        "usage": usage,
    }
    [request] = claude_gateway.claude.requests
    assert request.body == {
        "model": CLAUDE_PROVIDER_MODEL,
        "max_tokens": 100,
        "cache_control": {"type": "ephemeral"},
        "system": [
            {"type": "text", "text": "be brief", "cache_control": {"type": "ephemeral"}}
        ],
        "messages": [{"role": "user", "content": [{"type": "text", "text": "안녕? \ud83d"}]}],
    }
    outcome = claude_gateway.recorded(response)
    assert (outcome["result"], outcome["error_category"]) == ("success", None)
    assert (outcome["http_status"], outcome["provider_status_code"]) == (200, 200)
    assert outcome["provider_usage"] == usage


def test_the_messages_api_receives_only_the_gateways_own_headers(
    claude_gateway: ClaudeGateway,
) -> None:
    response = claude_gateway.post(HELLO)

    [request] = claude_gateway.claude.requests
    assert request.path == "/v1/messages"
    assert request.headers.pop("host")
    assert request.headers.pop("content-length")
    assert request.headers == {
        "authorization": f"Bearer {SENTINEL_SECOND_PROVIDER_KEY}",
        "anthropic-version": "2026-10-21",
        "content-type": "application/json",
        "accept": "application/json",
        "x-request-id": response.headers["x-request-id"],
    }


@pytest.mark.parametrize(
    ("in_the_table", "sent"), [(8_000, 8_000), (128_000, 21_333), (None, 21_333)]
)
def test_the_model_tables_output_limit_reaches_the_messages_api(
    claude_gateway: ClaudeGateway, in_the_table: int | None, sent: int
) -> None:
    claude_gateway.edit_model(max_output_tokens=in_the_table)

    claude_gateway.post(HELLO)

    assert claude_gateway.claude.requests[-1].body["max_tokens"] == sent


def test_a_json_schema_answer_is_json(claude_gateway: ClaudeGateway) -> None:
    schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}, "n": {"type": "integer", "minimum": 1}},
        "required": ["city", "n"],
        "additionalProperties": False,
    }
    claude_gateway.claude.body = answer({"type": "text", "text": '{"city": "서울", "n": 2}'})

    response = claude_gateway.post(
        HELLO
        | {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "city", "strict": True, "schema": schema},
            }
        }
    )

    assert response.status_code == 200, response.text
    [choice] = response.json()["choices"]
    assert choice["finish_reason"] == "stop"
    assert json.loads(choice["message"]["content"]) == {"city": "서울", "n": 2}
    [request] = claude_gateway.claude.requests
    assert request.body["output_config"] == {"format": {"type": "json_schema", "schema": schema}}


def test_a_call_that_broke_its_tools_schema_does_not_reach_the_caller(
    claude_gateway: ClaudeGateway,
) -> None:
    # A caller runs whatever is in tool_calls, and this refund has no amount.
    parameters = {
        "type": "object",
        "properties": {"order": {"type": "string"}, "amount": {"type": "integer"}},
        "required": ["order", "amount"],
        "additionalProperties": False,
    }
    refund = {"name": "refund", "parameters": parameters, "strict": True}
    claude_gateway.claude.body = answer(
        {"type": "thinking", "thinking": ""},
        {"type": "tool_use", "id": "toolu_1", "name": "refund", "input": {"order": "A-1"}},
        stop_reason="schema_enforcement_failed",
    )

    asked = HELLO | {"tools": [{"type": "function", "function": refund}]}
    response = claude_gateway.post(asked)

    assert response.status_code == 200, response.text
    [request] = claude_gateway.claude.requests
    assert request.body["tools"] == [
        {"name": "refund", "input_schema": parameters, "strict": True}
    ]
    [choice] = response.json()["choices"]
    assert choice["finish_reason"] == "length"
    assert "tool_calls" not in choice["message"]
    assert claude_gateway.recorded(response)["error_category"] == "schema_enforcement_failed"
    # The answer can still go back as it came, without a call that has no result.
    talk = [*HELLO["messages"], choice["message"], {"role": "user", "content": "again"}]
    assert claude_gateway.post(asked | {"messages": talk}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        b"<html>busy</html>",
        b"[]",
        answer(content="ok"),
        answer(id=None),
        answer(usage={"input_tokens": "3"}),
        b'{"content": ' + b"[" * 3_000 + b"]" * 3_000 + b"}",
        b'{"usage": {"input_tokens": 1e999}}',
    ],
    ids=["no JSON", "no object", "content", "id", "usage", "too deep", "not finite"],
)
def test_a_misshapen_answer_is_a_502_and_the_providers_status_is_recorded(
    claude_gateway: ClaudeGateway, body: dict[str, Any] | bytes
) -> None:
    claude_gateway.claude.body = body

    response = claude_gateway.post(HELLO)

    assert response.status_code == 502
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("invalid_provider_json", request_id)}
    outcome = claude_gateway.recorded(response)
    assert (outcome["result"], outcome["http_status"]) == ("provider_error", 502)
    assert outcome["provider_status_code"] == 200
    assert outcome["error_category"] == "invalid_provider_json"
    assert outcome["provider_usage"] is None


# --- what is recorded -------------------------------------------------------------------------

BOUND_ELSEWHERE = error(
    "invalid_request_error", "... The block is bound to a different conversation. Remove ..."
)


def _refused_because(category: str | None) -> dict[str, Any]:
    return answer(stop_reason="refusal", stop_details={"type": "refusal", "category": category})


@pytest.mark.parametrize(
    ("claude", "asked", "recorded"),
    [
        pytest.param(claude, asked, recorded, id=name)
        for name, (claude, asked, recorded) in {
            # result, http_status, provider_status_code, error_category, sent to it, has usage
            "a whole answer": (
                {}, HELLO, ("success", 200, 200, None, True, True),
            ),
            "cut short": (
                {"body": answer(stop_reason="max_tokens")},
                HELLO, ("success", 200, 200, "max_tokens", True, True),
            ),
            "not the schema's": (
                {"body": answer(stop_reason="schema_enforcement_failed")},
                HELLO, ("success", 200, 200, "schema_enforcement_failed", True, True),
            ),
            "an end nobody knows": (
                {"body": answer(stop_reason="brand_new")},
                HELLO, ("success", 200, 200, "brand_new", True, True),
            ),
            "an end that is no name": (
                {"body": answer(stop_reason="Brand new!")},
                HELLO, ("success", 200, 200, "unknown_stop_reason", True, True),
            ),
            "a refusal": (
                {"body": _refused_because("general_harms")},
                HELLO, ("success", 200, 200, "refusal:general_harms", True, True),
            ),
            "a refusal of no category": (
                {"body": _refused_because(None)},
                HELLO, ("success", 200, 200, "refusal", True, True),
            ),
            "a refusal whose category is no name": (
                {"body": _refused_because("Some words")},
                HELLO, ("success", 200, 200, "refusal", True, True),
            ),
            "refused before it was sent": (
                {}, HELLO | {"seed": 1},
                ("unsupported_parameter", 400, None, "unsupported_parameter", False, False),
            ),
            "thinking bound elsewhere": (
                {"status": 400, "body": BOUND_ELSEWHERE},
                HELLO, ("provider_error", 400, 400, "reasoning_details_rejected", True, False),
            ),
            "another error": (
                {"status": 529, "body": error("overloaded_error", "Later")},
                HELLO, ("provider_error", 529, 529, None, True, False),
            ),
            **{
                f"the gateway's own account, {status}": (
                    {"status": status, "body": error("permission_error", "No")},
                    HELLO, ("provider_error", 502, status, "upstream_auth_error", True, False),
                )
                for status in (401, 402, 403)
            },
            "a 200 that is no answer": (
                {"body": b"[]"},
                HELLO, ("provider_error", 502, 200, "invalid_provider_json", True, False),
            ),
            "a redirect": (
                {"status": 307, "body": b"", "headers": [("location", "/elsewhere")]},
                HELLO, ("provider_error", 502, 307, "invalid_provider_json", True, False),
            ),
            "no answer in time": (
                {"delay_seconds": 1.5},
                HELLO, ("upstream_timeout", 504, None, "upstream_timeout", True, False),
            ),
            "a lost connection": (
                {"hangs_up": True},
                HELLO,
                ("upstream_network_error", 502, None, "upstream_network_error", True, False),
            ),
        }.items()
    ],
)  # fmt: skip
def test_what_each_ending_records(
    connect_claude, claude: dict[str, Any], asked: dict[str, Any], recorded: tuple[Any, ...]
) -> None:
    gateway = connect_claude(upstream_timeout_seconds=1.0)
    for name, value in claude.items():
        setattr(gateway.claude, name, value)

    response = gateway.post(asked)

    outcome = gateway.recorded(response)
    result, http_status, provider_status_code, error_category, sent, has_usage = recorded
    assert response.status_code == http_status
    assert outcome["result"] == result
    assert outcome["http_status"] == http_status
    assert outcome["provider_status_code"] == provider_status_code
    assert outcome["error_category"] == error_category
    assert outcome["provider"] == (SECOND_PROVIDER_NAME if sent else None)
    assert outcome["provider_usage"] == (response.json()["usage"] if has_usage else None)
    assert len(gateway.claude.requests) == sent


# --- what is refused before anything is sent --------------------------------------------------


def test_a_claude_model_on_responses_is_refused_and_reaches_no_provider(
    claude_gateway: ClaudeGateway,
) -> None:
    response = claude_gateway.post({"input": "hello"}, RESPONSES_ROUTE)

    assert response.status_code == 400
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("responses_unsupported", request_id)}
    outcome = claude_gateway.recorded(response)
    assert outcome["result"] == outcome["error_category"] == "responses_unsupported"
    assert outcome["provider"] is None
    assert claude_gateway.claude.requests == []


def test_a_field_that_is_not_translated_is_named_in_a_400(claude_gateway: ClaudeGateway) -> None:
    response = claude_gateway.post(HELLO | {"seed": 7731})

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "message": (
                'This model does not accept the request\'s "seed" as sent: leave it out.'
            ),
            "type": "unsupported_parameter",
            "param": "seed",
            "code": "unsupported_parameter",
            "correlation_id": response.headers["x-request-id"],
        }
    }
    assert claude_gateway.claude.requests == []


def test_a_refused_request_is_recorded_without_a_provider(claude_gateway: ClaudeGateway) -> None:
    response = claude_gateway.post(HELLO | {"seed": 7731})

    outcome = claude_gateway.recorded(response)
    assert "7731" not in str(outcome)
    assert outcome["result"] == outcome["error_category"] == "unsupported_parameter"
    assert outcome["http_status"] == 400
    assert outcome["model"] == CLAUDE_MODEL
    assert outcome["provider"] is None
    assert outcome["provider_status_code"] is None
