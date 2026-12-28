from __future__ import annotations

import socket

from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


def test_provider_timeout_returns_sanitized_error_and_usage_outcome(make_client, capture_upstream) -> None:
    capture_upstream.state.delay_seconds = 0.3
    client, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        upstream_timeout_seconds=0.05,
    )
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )

    assert response.status_code == 504, response.text
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"] == v1_error("upstream_timeout", payload["error"]["correlation_id"])
    assert response.headers["x-request-id"] == payload["error"]["correlation_id"]
    assert isinstance(payload["error"]["correlation_id"], str)
    assert payload["error"]["correlation_id"]
    response_text = response.text
    assert SENTINEL_PROVIDER_KEY not in response_text
    assert SENTINEL_ADMIN_TOKEN not in response_text
    assert issued["secret"] not in response_text
    outcomes = [event for event in usage_events(client) if event["event_type"] == "outcome"]
    assert outcomes[-1]["result"] == "upstream_timeout"
    assert outcomes[-1]["error_category"] == "upstream_timeout"


def test_a_connection_that_is_never_made_is_a_provider_not_reached(make_client) -> None:
    # The kernel completes the TCP connection of a listening socket. Nobody accepts it, so the
    # TLS handshake, which is part of connecting, is never answered.
    with socket.create_server(("127.0.0.1", 0)) as silent:
        client, _settings = make_client(
            provider_base_url=f"https://127.0.0.1:{silent.getsockname()[1]}",
            upstream_timeout_seconds=0.2,
        )
        issued = issue_gateway_secret(client)

        response = client.post(
            "/v1/chat/completions",
            headers=gateway_headers(issued["secret"]),
            json=chat_payload(),
        )

    assert response.status_code == 502, response.text
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("upstream_network_error", request_id)}
    outcome = usage_events(client)[-1]
    assert (outcome["event_type"], outcome["correlation_id"]) == ("outcome", request_id)
    assert outcome["result"] == outcome["error_category"] == "upstream_network_error"
