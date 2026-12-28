"""JSON that a parser cannot hold, or a UTF-8 writer cannot spell, ends in an answer and a record.

A nesting too deep, an integer too long and a number no float holds are refused before anything
is sent. Half a surrogate pair is JSON that both sides can spell, so it is passed on as it came,
in either direction: whether it is acceptable text is the provider's to say.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from tests.conftest import (
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


# Deeper than sanitize_provider_json goes, though json.loads still reads it.
DEEP_FOR_MASKING = 3_000
UNREADABLE = {
    "nested too deeply": "[" * 100_000 + "]" * 100_000,
    "an integer of 4,301 digits": "1" * 4_301,
    "a number no float holds": "1e999",
    "NaN": "NaN",
    "Infinity": "-Infinity",
}


def _post(client, route: str, content: str):
    key = issue_gateway_secret(client)
    return client.post(
        route,
        headers=gateway_headers(key["secret"]) | {"content-type": "application/json"},
        content=content,
    )


@pytest.mark.parametrize("route", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
@pytest.mark.parametrize("value", UNREADABLE.values(), ids=UNREADABLE)
def test_a_body_the_gateway_cannot_read_is_a_422_and_reaches_no_provider(
    app_client, route: str, value: str
) -> None:
    client, upstream, _settings = app_client

    response = _post(client, route, f'{{"model": "local-model", "extra": {value}}}')

    assert response.status_code == 422
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("invalid_request_body", request_id)}
    assert upstream.state.requests == []


def test_half_a_surrogate_pair_reaches_the_provider_as_it_was_spelled(app_client) -> None:
    client, upstream, _settings = app_client
    body = chat_payload() | {"messages": [{"role": "user", "content": "한글 \ud83d"}]}

    response = _post(client, CHAT_COMPLETIONS_ROUTE, json.dumps(body))

    assert response.status_code == 200, response.text
    sent = upstream.state.last_request.raw_body
    assert "한글 \\ud83d" in sent
    assert json.loads(sent)["messages"] == body["messages"]


def test_half_a_surrogate_pair_in_an_answer_reaches_the_caller(app_client) -> None:
    client, upstream, _settings = app_client
    message = {"role": "assistant", "content": "잘린 이모지 \ud83d"}
    upstream.state.response_body = {"choices": [{"index": 0, "message": message}]}

    response = _post(client, CHAT_COMPLETIONS_ROUTE, json.dumps(chat_payload()))

    assert response.status_code == 200
    assert "잘린 이모지 \\ud83d" in response.text
    assert response.json() == upstream.state.response_body


def test_an_answer_too_deep_to_mask_is_not_passed_on(app_client) -> None:
    client, upstream, _settings = app_client
    nested: list[Any] = []
    for _ in range(DEEP_FOR_MASKING):
        nested = [nested]
    upstream.state.response_body = {"choices": nested, "usage": {"total_tokens": 3}}

    response = _post(client, CHAT_COMPLETIONS_ROUTE, json.dumps(chat_payload()))

    assert response.status_code == 200  # the provider's own, as for an answer that is no JSON
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("invalid_provider_json", request_id)}
    filed = [event for event in usage_events(client) if event["correlation_id"] == request_id]
    assert [event["event_type"] for event in filed] == ["attempt", "outcome"]
