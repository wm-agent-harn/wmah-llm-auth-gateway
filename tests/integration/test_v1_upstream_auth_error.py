"""A provider that refuses the gateway's own credentials is not the caller's key problem (#110).

The provider's 401 or 403 used to reach the client as it was. OpenAI SDKs raise a 401 as
AuthenticationError and a 403 as PermissionDeniedError, so a developer whose gateway key had
just been accepted read it as "my key is wrong". A 402 is about the gateway's bill in the same
way. All three are answered as the gateway's own `upstream_auth_error` instead: a 502 that says
whose credentials were refused, carries nothing of the provider's body, and tells the SDK not to
send the request again.
"""
from __future__ import annotations

import logging
from typing import Any

import pytest

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PEPPER,
    SENTINEL_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


PROXY_ROUTES = [
    (CHAT_COMPLETIONS_ROUTE, chat_payload()),
    (RESPONSES_ROUTE, {"model": "local-model", "input": "hello"}),
]
PROVIDER_SENTENCE = "Access denied due to invalid subscription key or wrong API endpoint."
PROVIDER_REFUSAL = {
    "error": {"code": "401", "message": f"{PROVIDER_SENTENCE} {SENTINEL_PROVIDER_KEY}"}
}
# The headers the gateway sends on this answer: its own, and the word to SDKs not to retry.
ANSWER_HEADERS = {"content-length", "content-type", "x-request-id", "x-should-retry"}


@pytest.mark.parametrize("upstream_status", [401, 402, 403])
@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_refusal_of_the_gateways_credentials_is_a_502_that_names_the_gateway(
    app_client,
    caplog: pytest.LogCaptureFixture,
    route: str,
    payload: dict[str, Any],
    upstream_status: int,
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = upstream_status
    upstream.state.response_body = PROVIDER_REFUSAL
    issued = issue_gateway_secret(client)

    with caplog.at_level(logging.DEBUG):
        response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    request_id = response.headers["x-request-id"]
    assert response.status_code == 502
    assert response.json() == {"error": v1_error("upstream_auth_error", request_id)}
    assert upstream.state.last_request.headers["x-request-id"] == request_id
    # The log keeps the category too: its status alone reads as any other 502.
    (outcome,) = [
        record
        for record in caplog.records
        if record.message == "lag_usage_event" and record.lag_event_type == "outcome"
    ]
    assert (outcome.lag_http_status, outcome.lag_error_category) == ("502", "upstream_auth_error")
    logged = " ".join(str(vars(record)) for record in caplog.records)
    for absent in (
        PROVIDER_SENTENCE,
        SENTINEL_PROVIDER_KEY,
        SENTINEL_ADMIN_TOKEN,
        SENTINEL_PEPPER,
        issued["secret"],
    ):
        assert absent not in response.text
        assert absent not in logged


@pytest.mark.parametrize("upstream_status", [401, 402, 403])
@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_the_ledger_keeps_the_providers_status_beside_the_new_category(
    app_client, route: str, payload: dict[str, Any], upstream_status: int
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = upstream_status
    upstream.state.response_body = PROVIDER_REFUSAL
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    filed = [event for event in usage_events(client) if event["route"] == route]
    assert [event["event_type"] for event in filed] == ["attempt", "outcome"]
    outcome = filed[-1]
    assert outcome["correlation_id"] == response.headers["x-request-id"]
    assert outcome["result"] == "provider_error"
    assert outcome["error_category"] == "upstream_auth_error"
    assert outcome["provider_status_code"] == upstream_status
    # http_status is what the caller received, as on every other outcome.
    assert outcome["http_status"] == response.status_code == 502


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_the_answer_tells_sdks_not_to_retry_and_passes_no_provider_header_on(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    # OpenAI SDKs retry a 5xx twice by default; refused credentials would be refused again.
    client, upstream, _settings = app_client
    upstream.state.status_code = 401
    upstream.state.response_body = PROVIDER_REFUSAL
    upstream.state.response_headers = [
        ("retry-after", "7"),
        ("retry-after-ms", "1500"),
        ("x-should-retry", "true"),
        ("www-authenticate", "Bearer"),
    ]
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert set(response.headers) == ANSWER_HEADERS
    assert response.headers.get_list("x-should-retry") == ["false"]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_a_refusal_that_is_not_a_json_object_is_still_a_credentials_refusal(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = 401
    upstream.state.response_body = []  # JSON, but not an object
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert response.status_code == 502
    assert response.json()["error"]["type"] == "upstream_auth_error"


@pytest.mark.parametrize("upstream_status", [400, 404, 429, 500])
@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_any_other_provider_error_still_passes_through_as_it_is(
    app_client, route: str, payload: dict[str, Any], upstream_status: int
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = upstream_status
    upstream.state.response_body = {"error": {"message": "the provider's own", "code": "x"}}
    issued = issue_gateway_secret(client)

    response = client.post(route, headers=gateway_headers(issued["secret"]), json=payload)

    assert response.status_code == upstream_status
    assert response.json() == upstream.state.response_body
    assert "x-should-retry" not in response.headers
    outcome = [event for event in usage_events(client) if event["route"] == route][-1]
    assert outcome["result"] == "provider_error"
    assert outcome["error_category"] is None
    assert outcome["http_status"] == outcome["provider_status_code"] == upstream_status
