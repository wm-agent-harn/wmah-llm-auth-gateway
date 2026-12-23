"""The provider's retry delay reaches the client, and no other provider header does (#106).

Before, the status code went through and every header was dropped, so an OpenAI SDK retrying a
429 fell back to its own backoff instead of the delay the provider asked for.
"""
from __future__ import annotations

from typing import Any

import pytest

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
)


PROXY_ROUTES = [
    (CHAT_COMPLETIONS_ROUTE, chat_payload()),
    (RESPONSES_ROUTE, {"model": "local-model", "input": "hello"}),
]
RATE_LIMITED_BODY = {"error": {"message": "Rate limit reached", "type": "rate_limit_exceeded"}}
# What a provider sends beside the delay: rate-limit counters of the shared account, its own
# request id and processing time, a cookie. None of it is the caller's.
OTHER_PROVIDER_HEADERS = [
    ("x-ratelimit-limit-requests", "100"),
    ("x-ratelimit-remaining-requests", "0"),
    ("x-ratelimit-remaining-tokens", "0"),
    ("x-ratelimit-reset-requests", "7s"),
    ("x-request-id", "provider-own-request-id"),
    ("openai-processing-ms", "12"),
    ("set-cookie", "provider-session=1"),
    ("x-provider-echo", SENTINEL_PROVIDER_KEY),
]
# The headers the gateway itself sends on a proxied answer.
GATEWAY_HEADERS = {"content-length", "content-type", "x-request-id"}


def _post(client, route: str, payload: dict[str, Any]):
    issued = issue_gateway_secret(client)
    return client.post(route, headers=gateway_headers(issued["secret"]), json=payload)


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_an_upstream_429_with_retry_after_reaches_the_client_as_a_429_with_retry_after(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = 429
    upstream.state.response_body = RATE_LIMITED_BODY
    upstream.state.response_headers = [("retry-after", "7"), *OTHER_PROVIDER_HEADERS]

    response = _post(client, route, payload)

    assert response.status_code == 429
    assert response.json() == RATE_LIMITED_BODY
    assert response.headers["retry-after"] == "7"
    # Server and Date come from the upstream's http.server as well; they stop here too.
    assert set(response.headers) == GATEWAY_HEADERS | {"retry-after"}
    assert response.headers["x-request-id"] == upstream.state.last_request.headers["x-request-id"]


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
def test_retry_after_ms_and_an_http_date_pass_through_on_any_status(
    app_client, route: str, payload: dict[str, Any]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = 503
    upstream.state.response_body = {"error": {"message": "overloaded", "type": "server_error"}}
    upstream.state.response_headers = [
        ("Retry-After", "Wed, 21 Oct 2026 07:28:00 GMT"),
        ("Retry-After-Ms", "1500"),
    ]

    headers = gateway_headers(issue_gateway_secret(client)["secret"])

    unavailable = client.post(route, headers=headers, json=payload)
    upstream.state.status_code = 200
    upstream.state.response_body = {"id": "ok", "object": "chat.completion", "choices": []}
    upstream.state.response_headers = [("retry-after", "0")]
    succeeded = client.post(route, headers=headers, json=payload)

    assert unavailable.status_code == 503
    assert unavailable.headers["retry-after"] == "Wed, 21 Oct 2026 07:28:00 GMT"
    assert unavailable.headers["retry-after-ms"] == "1500"
    assert succeeded.status_code == 200
    assert succeeded.headers["retry-after"] == "0"


@pytest.mark.parametrize(("route", "payload"), PROXY_ROUTES)
@pytest.mark.parametrize(
    "malformed",
    [
        [("retry-after", "-1")],
        [("retry-after", "1.5")],
        [("retry-after", f"7 {SENTINEL_ADMIN_TOKEN}")],
        [("retry-after", "7"), ("retry-after", "8")],
        [("retry-after-ms", "1e3")],
        [("retry-after", "Sun, 06 Nov 1994 08:49:37 +0100")],
    ],
    ids=["negative", "float", "trailing-text", "repeated", "exponent-ms", "not-imf-fixdate"],
)
def test_a_malformed_retry_delay_is_dropped_and_the_answer_still_passes(
    app_client, route: str, payload: dict[str, Any], malformed: list[tuple[str, str]]
) -> None:
    client, upstream, _settings = app_client
    upstream.state.status_code = 429
    upstream.state.response_body = RATE_LIMITED_BODY
    upstream.state.response_headers = malformed

    response = _post(client, route, payload)

    assert response.status_code == 429
    assert response.json() == RATE_LIMITED_BODY
    assert set(response.headers) == GATEWAY_HEADERS
    assert SENTINEL_ADMIN_TOKEN not in str(response.headers)
