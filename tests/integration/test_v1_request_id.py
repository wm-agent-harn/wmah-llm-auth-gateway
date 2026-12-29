"""Every /v1 answer carries x-request-id, and it is the one id the request is filed under (#106).

OpenAI SDKs expose the header as `_request_id` on a result and `request_id` on an error, so a
caller can quote it; an operator then finds the same id as the error body's `correlation_id`,
as the `X-Request-ID` the provider was sent, and on the request's usage events.
"""
from __future__ import annotations

from typing import Any

import pytest
from redis import Redis

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.usage import QUERY_BATCH_SIZE, UsageEvent, UsageEventPhase
from tests.conftest import (
    admin_headers,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
)


PROXY_ROUTES = [
    (CHAT_COMPLETIONS_ROUTE, chat_payload()),
    (RESPONSES_ROUTE, {"model": "local-model", "input": "hello"}),
]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_proxied_success_carries_the_id_sent_upstream_and_filed_in_the_ledger(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert response.status_code == 200, response.text
    request_id = response.headers["x-request-id"]
    assert request_id
    assert upstream.state.last_request.headers["x-request-id"] == request_id
    filed = [event for event in usage_events(client) if event["route"] == route]
    assert [event["event_type"] for event in filed] == ["attempt", "outcome"]
    assert {event["correlation_id"] for event in filed} == {request_id}


def test_the_header_finds_the_request_in_admin_usage(app_client, raw_redis: Redis) -> None:
    client, _upstream, _settings = app_client
    headers = gateway_headers(issue_gateway_secret(client)["secret"])
    asked, _later = (
        client.post(CHAT_COMPLETIONS_ROUTE, headers=headers, json=chat_payload()) for _ in range(2)
    )
    # More events after it than one read of the stream takes.
    other = UsageEvent(
        correlation_id="other", route=CHAT_COMPLETIONS_ROUTE, phase=UsageEventPhase.ATTEMPT
    )
    pipeline = raw_redis.pipeline(transaction=False)
    for _ in range(QUERY_BATCH_SIZE + 1):
        pipeline.xadd(client.app.state.usage_store.stream_key, other.to_redis_fields())
    pipeline.execute()
    request_id = asked.headers["x-request-id"]

    def found(**params: object) -> list[tuple[str, str]]:
        response = client.get("/admin/usage", headers=admin_headers(), params=params)
        assert response.status_code == 200, response.text
        return [(event["phase"], event["correlation_id"]) for event in response.json()["events"]]

    both = [("attempt", request_id), ("outcome", request_id)]
    assert found(correlation_id=request_id) == found(correlation_id=request_id, limit=2) == both
    assert found(correlation_id="no-such-request") == []


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_provider_error_passed_through_carries_the_id_sent_upstream(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = 400
    upstream.state.response_body = {
        "error": {"message": "bad model", "type": "invalid_request_error"}
    }
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert response.status_code == 400
    assert response.json() == upstream.state.response_body
    assert response.headers["x-request-id"] == upstream.state.last_request.headers["x-request-id"]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_the_providers_own_request_id_is_not_passed_on(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.response_headers = [("x-request-id", "provider-own-request-id")]
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert response.status_code == 200
    assert response.headers.get_list("x-request-id") == [
        upstream.state.last_request.headers["x-request-id"]
    ]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_gateway_error_carries_its_correlation_id_as_the_header(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    refused = client.post(route, json=payload)
    streaming = client.post(
        route, headers=gateway_headers(issued["secret"]), json={**payload, "stream": True}
    )

    for response in (refused, streaming):
        assert response.headers["x-request-id"] == response.json()["error"]["correlation_id"]
    assert refused.headers["x-request-id"] != streaming.headers["x-request-id"]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_non_json_provider_answer_carries_the_same_id_in_body_and_header(
    make_client, capture_upstream, route: str, payload: dict[str, Any]
) -> None:
    capture_upstream.state.response_body = []  # JSON, but not an object
    client, _settings = make_client(provider_base_url=capture_upstream.base_url)
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    error = response.json()["error"]
    assert error["type"] == error["code"] == "invalid_provider_json"
    assert response.headers["x-request-id"] == error["correlation_id"]
    assert error["correlation_id"] == capture_upstream.state.last_request.headers["x-request-id"]
